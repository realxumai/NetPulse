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
from typing import Iterable

# GETBULK 单次请求的 varbind 上限。现场 64 够用；报文过大时设备会自己截断。
DEFAULT_REPETITIONS = 64

# 防御上限：任何表都不该超过这么多行。触顶说明表选错了或设备在绕圈。
DEFAULT_ROW_CAP = 20000


def split_by_column(varbinds: Iterable, base: str) -> list[tuple[str, str]]:
    """从一次响应里挑出落在目标列的 (oid, value)，按响应原序保留。"""
    prefix = base + "."
    return [(str(o), str(v)) for o, v in varbinds if str(o).startswith(prefix)]


async def walk_column(credentials, userdata, base: str, *, method: str = "bulk",
                      port: int = 161, timeout: float = 15.0,
                      repetitions: int = DEFAULT_REPETITIONS,
                      row_cap: int = DEFAULT_ROW_CAP):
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
      ``error``（设备报错）/ ``row_cap``（触顶，说明表选错了或设备在绕圈）。
      **只有 ``end_of_column`` 表示这是一张完整的表。**
    - ``report["error"]`` —— 停在 ``timeout`` / ``error`` 时的原始指示信息，供审计。
    - ``report["crossed_mid_walk"]`` —— **中途**混进别的列的次数，**正常应当是 0**。
      只算「某个包越了列、而后面还有本列的行」这种情况。GETBULK 的最后一个包必然越过表尾，
      那是正常的表尾探测、不是缺陷；把它算进来这个指标就恒 ≥1，携带不了任何信息
      （上一版就是这么废掉的）。非 0 说明设备的 GETBULK 实现不完整，
      **应当在采集结果里带着这个信号上报，而不是静默吞掉**——
      天真的 walk 会在这里静默少读数据，表现成「设备少报了 N 条 MAC」。
    - ``report["requests"]`` —— 发出的请求数，便于把耗时换算成每请求成本。

    ``method`` 取 ``"bulk"`` 或 ``"next"``。**按表选，不要全局一个开关**——
    现场实测逐表逐设备都不同（见 NOTES 2026-10-13）。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd, next_cmd,
    )

    if method not in ("bulk", "next"):
        raise ValueError(f"method 只能是 bulk / next，收到 {method!r}")

    engine = SnmpEngine()
    rows: list[tuple[str, str]] = []
    mid_cross = 0
    requests = 0
    stop_reason = "end_of_column"
    error = None
    pending_cross = False
    try:
        transport = await UdpTransportTarget.create(
            (credentials["ip_address"], port), timeout=4, retries=1)
        ctx = ContextData()
        creds = userdata
        cursor = base
        while len(rows) < row_cap:
            try:
                if method == "bulk":
                    ei, es, _i, vbs = await asyncio.wait_for(
                        bulk_cmd(engine, creds, transport, ctx, 0, repetitions,
                                 ObjectType(ObjectIdentity(cursor)),
                                 lexicographicMode=False),
                        timeout=timeout)
                else:
                    ei, es, _i, vbs = await asyncio.wait_for(
                        next_cmd(engine, creds, transport, ctx,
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
            inside = split_by_column(vbs, base)
            if not inside:
                stop_reason = "end_of_column"
                break                      # 整包都没有目标列 -> 真的到头了
            # **只有「越了列、而后面还有本列的行」才算中途跨列。**
            # GETBULK 的最后一个包必然越过表尾——那是正常的表尾探测，
            # 不是缺陷。把表尾也算进去的话这个指标恒 ≥1，携带不了任何信息。
            if len(inside) < len(vbs):
                pending_cross = True
            elif pending_cross:
                mid_cross += 1                # 上一包越了列，这一包又回到本列
            rows.extend(inside)
            cursor = inside[-1][0]
        else:
            stop_reason = "row_cap"
        return rows, {
            "completed": stop_reason == "end_of_column",
            "stop_reason": stop_reason,
            "error": error,
            "crossed_mid_walk": mid_cross,
            "requests": requests,
        }
    finally:
        engine.close_dispatcher()
