"""按列 walk 的唯一实现。见 V7 §4.3.1。

**为什么单独抽一个模块**：之前各处探测脚本各写一份 walk，行为不一致，
已经被坑过好几次（同一个 ``asyncio.run`` 里连走多张表后续全 0、
MAC 归一化没做、跨列响应被当成到头）。取数只有一个实现，才谈得上「逐表选方式」。

## 跨列响应：GETBULK 的一个真实陷阱

现场 YunShan / V600R023C00SPC500（407）的 ``hwdbDynFdbPort`` 在 GETBULK 下
会出现这种响应（实测，`max_repetitions=64` 的第 4 包）::

    第 4 包  返回 64 个 varbind，其中落在目标列的只有 13 个
            首个 OID …3.1.4.252.159.253.131.186.6.179.0    <- 列 4
            末个 OID …3.1.8.188.94.51.9.135.86.179.0      <- 列 8

agent 把**下一个列**的条目混进了同一个响应。按 RFC 3416，GETBULK 的响应应当限于
请求所给 OID 及其后继；「后继」在字典序上确实会走到下一列，所以这条更像是
**实现不完整**而不是严格违规——但无论怎么解释，客户端都必须能扛住。

天真的写法（「用整包最后一个 varbind 当游标，末个不在前缀内就 break」）在这里
会把同一包里那 13 行一起丢掉：该表 205 行被读成 192 行，少了 13 行，
看起来就像「设备少报了 13 条 MAC」。

**正确算法**：

1. 从响应里挑出**落在目标列**的 varbind；
2. 用其中**最后一个**的 OID 作下一包游标；
3. **只有整包一个目标列的 varbind 都没有**时，才判定到头。

## 走完没有，必须说出来

第 3 步只回答「设备说没有了」。但 walk 还有别的死法：**中途超时、设备报错、触到防御上限**。
这三种情况下 `rows` 都是**残表**，而残表和「表就这么小」在返回值上长得一模一样。

现场实测抓到过：407 上一次 GETNEXT 只取到 **47** 行，而整表约 **205** 行——
单包超时被静默 `break` 掉了。**把残表当整表，等于凭空造出一次「设备少报了 158 条 MAC」**，
与 §4.3.3 那个跨列 bug 是同一类后果，只是这次更隐蔽：它连 `crossed_packets` 都不会非零。

所以返回的 `report` 里 **`completed` 只在 `stop_reason == "end_of_column"` 时为真**。
**下游必须先看 `completed` 再用 `rows`**：
`completed` 为假时本轮按**采集失败**记，不更新 `last_collect_time`，
不拿残表推进 `miss_rounds`（§4.5）。这不是新规则，是 §4.5 既有纪律在取数层的落实。

## 跨列指标只算「中途」

现场 407 的 GETBULK 确实会把下一个列的条目混进响应——但**每一次成功 walk 的最后一个包
都会越过表尾**，那是 GETBULK 的正常行为。所以统计「有没有跨列的包」必然 ≥1，毫无信息量。
真正要报的是**中途跨列**：某个包越了列，而后面的包里又出现了本列的行。
这才是那种会让人静默少读数据的形态。

GETNEXT 一次只返回一个 varbind，天然不受影响，所以现有走 GETNEXT 的代码是对的——
只是慢 3 到 6 倍。**要用 GETBULK 提速就必须走这个模块。**
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
from typing import Iterable

# GETBULK 单次请求的 varbind 上限。现场 64 够用；报文过大时设备会自己截断。
DEFAULT_REPETITIONS = 64

# 防御上限：任何表都不该超过这么多行。触顶说明表选错了或设备在绕圈。
DEFAULT_ROW_CAP = 20000

# **PySNMP 的实际等待参数，与 `walk_column(timeout=…)` 不是一回事（见模块 docstring）。**
# 这两个才是「一个包等多久」的决定者；`timeout` 只是外层兜底上限。
# 2026-10-14 前它们硬编码在 `UdpTransportTarget.create` 里、无法调整，现已暴露。
# **2026-10-16 拍板：默认值 4/1 → 8/1**（用户确认，依据 A4′ 全网重测——4/1 口径下
# 1540 轮作废 108 轮（7.0%），放宽后作废降到 25 轮（1.6%），且零有效的设备复活；
# 不改则「慢台整台拿不到样本」在生产复现）。`snmp_retries` 仍为 1，只放宽单包等待。
DEFAULT_SNMP_TIMEOUT = 8.0
DEFAULT_SNMP_RETRIES = 1


def split_by_column(varbinds: Iterable, base: str) -> list[tuple[str, str]]:
    """从一次响应里挑出落在目标列的 (oid, value)，按响应原序保留。"""
    prefix = base + "."
    return [(str(o), str(v)) for o, v in varbinds if str(o).startswith(prefix)]


def supports_engine(walk_fn) -> bool:
    """`walk_fn` 是否接受 ``engine=``。

    存在的理由只有一个：``walk_fn`` 是本仓库的**注入点**，单测里的假 walk
    只认 ``(credentials, userdata, base, *, method=…)``，硬塞一个 ``engine``
    会把它们全打成 ``TypeError``。所以「要不要传」必须问签名，不能假定。
    ``**kwargs`` 也算接受（转发函数多半这么写）。
    """
    try:
        params = inspect.signature(walk_fn).parameters
    except (TypeError, ValueError):        # C 函数 / 内建的签名读不到
        return False
    if "engine" in params:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


@contextlib.contextmanager
def open_engine(enabled: bool = True):
    """在一个 ``asyncio.run`` 内共享的 ``SnmpEngine``；``enabled=False`` 时产出 ``None``。

    **只在同一个事件循环里用**：引擎的 dispatcher 绑在创建它时的 loop 上，
    跨 ``asyncio.run`` 复用是未定义行为。本仓库的复用范围因此正好是
    「一台设备一轮」——``collect_columns._walk_side`` 与
    ``snmp_source.MacSource._walk`` 各自就是一个 ``asyncio.run``。

    实测（2026-11-04，真机 848）：19 列从 24.84 秒降到 7.11 秒（3.49×），
    逐列行数与 ``completed`` 全部一致。``SnmpEngine()`` 本身 635 ms/个，
    19 列就是 12 秒纯构造开销，而这 12 秒在 GIL 下与走表抢同一个核。
    """
    if not enabled:
        yield None
        return
    from pysnmp.hlapi.v3arch.asyncio import SnmpEngine

    engine = SnmpEngine()
    try:
        yield engine
    finally:
        engine.close_dispatcher()


async def get_instance(credentials, userdata, oid: str, *, port: int = 161,
                       timeout: float = 15.0,
                       snmp_timeout: float = DEFAULT_SNMP_TIMEOUT,
                       snmp_retries: float = DEFAULT_SNMP_RETRIES,
                       transport=None, get_fn=None) -> dict:
    """**定点** GET 一个实例。不是 walk 的简写，两者在本仓库的用途相反。

    §5.5 的隔离预检只允许读**一个** VLAN 的那一个实例（`…EgressPorts.<vid>`）：
    S5720 上把整张 VLAN 表走一遍要 65–79 秒，定点读 1 个实例不到 1 秒。
    §4.3 也把「采集路径不许读 VLAN 表」写成硬约束。所以这里**只发一个 GET**，
    不提供「顺手走几步」的选项——那样早晚会被人拿来绕过上面两条。

    返回 ``{"state": ..., "value": <pyasn1 原对象|None>, "error": str|None}``：

    | state | 含义 | 预检怎么用 |
    |---|---|---|
    | ``value`` | 拿到了值（**原对象**，不是 ``str()``） | 继续解码 |
    | ``absent`` | `noSuchObject` / `noSuchInstance` / `endOfMibView` | VLAN 不存在 → `fail` |
    | ``timeout`` | 外层 `wait_for` 超时 | **`unknown`**，不是 `fail` |
    | ``error`` | 设备报错 / 没响应 / OSError | **`unknown`**，不是 `fail` |

    **`absent` 与 `timeout` 必须分开**：前者是设备明确说「没有这个实例」，
    后者是「没问到」。把没问到当成没有，会把一台暂时不响的设备判成
    「VLAN 不存在」——**这类结论一旦写进库就会留很久还有人看**
    （隔离 VLAN 预检退役前写的是 `precheck_status`，那一列已停用）。

    值**不做 `str()`**：`PortList` 是 OCTET STRING 位图，`str()` 会把它
    变成一串控制字符（现场 raw 里那些 ``\\x00`` 就是这么来的），位序再也复原不了。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, get_cmd,
    )
    from pysnmp.proto import rfc1905

    if get_fn is None:
        get_fn = get_cmd
    engine = SnmpEngine()
    try:
        transport = transport or await UdpTransportTarget.create(
            (credentials["ip_address"], port),
            timeout=snmp_timeout, retries=snmp_retries)
        try:
            ei, es, _i, vbs = await asyncio.wait_for(
                get_fn(engine, userdata, transport, ContextData(),
                       ObjectType(ObjectIdentity(oid))),
                timeout=timeout)
        except asyncio.TimeoutError:
            return {"state": "timeout", "value": None,
                    "error": f"单包超过 {timeout}s 未返回"}
        except OSError as exc:
            return {"state": "error", "value": None,
                    "error": f"{type(exc).__name__}: {exc}"}
        if ei:
            return {"state": "error", "value": None, "error": str(ei)}
        if es:
            return {"state": "error", "value": None, "error": es.prettyPrint()}
        if not vbs:
            # GET 回空与 walk 的「到头了」不是一回事：这里没有任何「正常空」的解释。
            return {"state": "error", "value": None, "error": "空响应"}
        value = vbs[0][1]
        if isinstance(value, (rfc1905.NoSuchObject, rfc1905.NoSuchInstance,
                              rfc1905.EndOfMibView)):
            return {"state": "absent", "value": None,
                    "error": type(value).__name__}
        return {"state": "value", "value": value, "error": None}
    finally:
        engine.close_dispatcher()


async def walk_column(credentials, userdata, base: str, *, method: str = "bulk",
                      port: int = 161, timeout: float = 15.0,
                      repetitions: int = DEFAULT_REPETITIONS,
                      row_cap: int = DEFAULT_ROW_CAP,
                      snmp_timeout: float = DEFAULT_SNMP_TIMEOUT,
                      snmp_retries: int = DEFAULT_SNMP_RETRIES,
                      row_sink=None, transport=None, cmd_fns=None,
                      engine=None):
    """按列走完一张表。``userdata`` 是 ``mac_probe._userdata(credentials)`` 的结果。

    返回 ``(rows, report)``，``report`` 是一个 dict：

    - ``rows`` 是 ``[(oid, value)]``，全部落在 ``base`` 这一列
    - ``report["completed"]`` —— **这一列是否真的走完了**。
      **这是本函数最重要的一个返回值**：walk 中途超时 / 出错而提前退出时，
      ``rows`` 是一张**残表**，把它当成整表就等于凭空造出一次「设备少报了 N 条 MAC」。
      现场实测抓到过：407 的 GETNEXT 一次只取到 47 行（整表约 205 行），
      而超时是被静默吞掉的。若不报出来，下游无从区分「表就这么小」与「没读完」。
      判据见 §4.5 的采集健康度：残表不能进结算。
    - ``report["stop_reason"]`` —— ``end_of_column``（正常到头）/ ``timeout`` /
      ``error``（**设备报错，或 PySNMP 没收到响应**）/ ``row_cap``
      （触顶，说明表选错了或设备在绕圈）。
      **只有 ``end_of_column`` 表示这是一张完整的表。**
      ``error`` 是混着的，至少三类（设备真报错 / PySNMP 没收到响应 / 解析异常），
      **定性前先读 ``report["error"]`` 原文**——见下面「两个超时层级」。
    - ``report["error"]`` —— 停在 ``timeout`` / ``error`` 时的原始指示信息，供审计。
    - ``report["crossed_mid_walk"]`` —— **中途跨列事件数**，**正常应当是 0**。
      一次「某包越了列 → 后面的包里又出现本列的行」记 1，越列状态随即复位；
      **不是「跨列之后又收到多少个包」**。GETBULK 的最后一个包必然越过表尾，
      那是正常的表尾探测、不是缺陷；把它算进来这个指标就恒 ≥1，携带不了任何信息
      （上一版就是这么废掉的）。非 0 说明设备的 GETBULK 实现不完整，
      **应当在采集结果里带着这个信号上报，而不是静默吞掉**——
      天真的 walk 会在这里静默少读数据，表现成「设备少报了 N 条 MAC」。
    - ``report["requests"]`` —— 发出的请求数，便于把耗时换算成每请求成本。
- ``report["cursors"]`` —— **每次发包用的游标**（2026-10-16 加）。
  它是「读少了行」的唯一现场证据：天真的实现拿**整包最后一个 varbind** 当游标，
  症状只有行数变少，而行数变少与「设备真的少报了 N 条」在返回值上长得一样。
  正常情况下**每个游标都应落在目标列内**，出现越列即说明游标取错了。

    ``method`` 取 ``"bulk"`` 或 ``"next"``。**按表选，不要全局一个开关**——
    现场实测逐表逐设备都不同（见 NOTES 2026-10-13）。

    ## ``row_sink``：要无损的原始值时用它（2026-10-16 加，默认 ``None``）

    ``rows`` 里的值是 ``str(value)``，**对 OctetString 是有损的**：6 字节 MAC、
    非 ASCII 的端口描述 / 设备名会被打成乱码——现场 raw 样本里那些 ``<Çª``
    与 ``Ä¸´Tgp`` **不是设备乱码，是客户端 ``str()`` 过的结果**。
    要把证据原样落盘（离线夹具、事后重新解码），传 ``row_sink=fn``：
    每命中一行目标列调 ``fn(oid_str, pyasn1_value)``，拿到未 ``str()`` 的原对象。

    **默认 ``None`` 时行为与从前完全一致**，产品路径（周期采集 / 主动探测）不传它。
    回调里抛异常会打断 walk——落盘脚本自己兜住，别让夹具的 IO 错误
    把一次采集打成「采集失败」。

    ## ``transport``：离线夹具的注入点（默认 ``None`，自己建 UDP）

    **盘上没有任何包级原始响应**——真机 raw 存的是 walk 之后的聚合结果，
    包边界已经丢了，所以「一个包里混进下一列」这件事**离线原本无从验**
    （而它正是 2026-10-13「205 行读成 192 行」那个坑的根因）。
    传一个假 transport 就能用 `fixtures/getbulk_boundary_synthetic.json`
    的包序列驱动本函数。

    **加了它不代表这个分支被真机验过**——夹具那四格是合成的，
    只证明代码走对分支，不证明设备真会那样回包。

    ## 两个超时层级，别只盯着 ``timeout``（2026-10-14 实测教训）

    ``timeout`` 只作用在 ``asyncio.wait_for(...)`` 上，**它是外层兜底上限，
    通常轮不到它**。真正决定「一个包等多久」的是 PySNMP 的传输参数
    ``snmp_timeout`` / ``snmp_retries``，**默认 8 秒 / 1 次重试（约 16 秒，
    2026-10-16 拍板；原默认 4/1）**。

    **后果是 ``stop_reason`` 会骗人**：PySNMP 等不到响应（4/1 口径下即 8 秒
    无响应）时返回的是
    ``errorIndication``（``No SNMP response received before timeout``），
    **不是**抛 ``asyncio.TimeoutError``，所以走的是 ``if ei:`` 分支、
    记成 ``error`` 而**不是** ``timeout``。现场证据（A4，4/1 口径）：全网 1540 轮里
    ``timeout`` 发生 **0 次**，而 error 108 次；专项复测 360 次 walk 的
    error 原文全部是 ``No SNMP response received before timeout``。

    **所以「设备响应慢导致失败」要调 ``snmp_timeout`` / ``snmp_retries``，
    调 ``timeout`` 没用。** 这两个参数在 2026-10-14 之前是硬编码的、调不了，
    现已暴露为关键字参数；**2026-10-16 已拍板把默认值改为 8/1**（A4′ 依据见
    §4.3.3 第九条：4/1 作废 7.0%、慢台整台拿不到样本，8/1 作废降到 1.6%），
    未显式传参的调用方（周期采集与主动探测）随之按新口径；显式传参的不受影响。

    ## 慢轮更容易被作废 →「样本数达标」本身就是选择偏差

    慢设备每轮读的列多、耗时长，任一列撞 ``snmp_timeout`` 就整轮作废，
    **有效轮于是只剩快轮**；慢台又更难凑满「每台 20 个成功样本」。
    实测 53 台满轮样本的 ``ΣT_p95`` 只有全量 76 台口径的 **23.7%**。
    **凡是按样本数筛过再汇总耗时的地方，先问一句被筛掉的是什么。**
    详见 V7 §4.3.3 第九条与 §2.5 的更正框。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd, next_cmd,
    )

    # **注入点**：`cmd_fns=(bulk_fn, next_fn)` 供离线夹具替换发包函数。
    # 不能靠「改模块属性」——`bulk_cmd` 是在上面这行**函数体内** import 的，
    # 局部名已经绑好了，替换 `pysnmp...` 的属性对这里无效（我先试过，没生效）。
    if cmd_fns is not None:
        bulk_fn, next_fn = cmd_fns
    else:
        bulk_fn, next_fn = bulk_cmd, next_cmd

    if method not in ("bulk", "next"):
        raise ValueError(f"method 只能是 bulk / next，收到 {method!r}")

    # **引擎复用（2026-11-04，容量第 1 步）**：默认（``engine=None``）仍是
    # 「一次 walk 一个引擎、用完即关」，与从前完全一致。
    # 传进来一个引擎就**只用不关**，由调用方在一个 ``asyncio.run`` 里统一关闭。
    #
    # 为什么要这个开关：``SnmpEngine()`` 实测 **635 ms/个**，而旁路 19 列 +
    # MAC 阶梯每列各建一次——单台光建引擎就 12 秒以上。它又是纯 Python 构造，
    # 在 GIL 下与走表抢同一个核，于是「建引擎」和「走表」互相拖慢，
    # 19 并发时单台撞上 60 秒超时、旁路列整块被丢（见 §2.5 容量分析）。
    #
    # **只能在同一个事件循环里复用**：引擎的 dispatcher 绑在创建它时的 loop 上，
    # 跨 ``asyncio.run`` 复用是未定义行为。``_walk_side`` / ``MacSource._walk``
    # 各自就是一个 ``asyncio.run``，所以复用范围正好是「一台设备一轮」。
    owns_engine = engine is None
    if owns_engine:
        engine = SnmpEngine()
    rows: list[tuple[str, str]] = []
    mid_cross = 0
    requests = 0
    stop_reason = "end_of_column"
    error = None
    pending_cross = False
    # **每次发包用的游标**。加它的理由不是给测试看：游标是「少读几行」的唯一
    # 现场证据——天真的实现拿整包最后一个 varbind 当游标，症状只有行数变少，
    # 而行数变少与「设备真的少报了」在返回值上长得一样。有了它就能事后分辨。
    cursors: list[str] = []
    try:
        transport = transport or await UdpTransportTarget.create(
            (credentials["ip_address"], port),
            timeout=snmp_timeout, retries=snmp_retries)
        ctx = ContextData()
        creds = userdata
        cursor = base
        while len(rows) < row_cap:
            try:
                if method == "bulk":
                    ei, es, _i, vbs = await asyncio.wait_for(
                        bulk_fn(engine, creds, transport, ctx, 0, repetitions,
                                ObjectType(ObjectIdentity(cursor)),
                                lexicographicMode=False),
                        timeout=timeout)
                else:
                    ei, es, _i, vbs = await asyncio.wait_for(
                        next_fn(engine, creds, transport, ctx,
                                ObjectType(ObjectIdentity(cursor))),
                        timeout=timeout)
            except asyncio.TimeoutError:
                stop_reason = "timeout"
                error = f"单包超过 {timeout}s 未返回"
                break
            except OSError as exc:
                stop_reason = "error"
                error = f"{type(exc).__name__}: {exc}"
                break
            requests += 1
            cursors.append(cursor)
            if ei:
                stop_reason = "error"
                error = str(ei)
                break
            if es:
                stop_reason = "error"
                error = es.prettyPrint()
                break
            if not vbs:
                stop_reason = "end_of_column"
                break
            inside_raw = [(str(o), v) for o, v in vbs if str(o).startswith(base + ".")]
            if not inside_raw:
                stop_reason = "end_of_column"
                break                      # 整包都没有目标列 -> 真的到头了
            inside = [(o, str(v)) for o, v in inside_raw]
            # **只有「越了列、而后面还有本列的行」才算中途跨列。**
            # GETBULK 的最后一个包必然越过表尾——那是正常的表尾探测，
            # 不是缺陷。把表尾也算进去的话这个指标恒 ≥1，携带不了任何信息。
            if len(inside) < len(vbs):
                pending_cross = True
            elif pending_cross:
                mid_cross += 1                # 一次「越列 → 回列」已完成
                pending_cross = False         # 复位：后面每个正常包不许再各记一次
            rows.extend(inside)
            if row_sink is not None:
                # **原始 pyasn1 值在这里交出去**，`rows` 里的 `str(v)` 是有损的
                # （OctetString 的 6 字节 MAC / 非 ASCII 端口名会被 str() 打成乱码，
                # 现场 raw 文件里那些 `<Çª` 就是这么来的）。落离线夹具要用这个。
                for oid, value in inside_raw:
                    row_sink(oid, value)
            cursor = inside[-1][0]
        else:
            stop_reason = "row_cap"
        return rows, {
            "completed": stop_reason == "end_of_column",
            "stop_reason": stop_reason,
            "error": error,
            "crossed_mid_walk": mid_cross,
            "requests": requests,
            "cursors": cursors,
        }
    finally:
        # 复用模式下由调用方关闭；这里关掉会把同一轮后续列的引擎一起废掉。
        if owns_engine:
            engine.close_dispatcher()
