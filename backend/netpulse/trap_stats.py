"""trap 接收端的计数与**对账**：把「没收到」和「收到了没解开」分开。

## 为什么必须有两层计数

2026-11-06 台架上「pcap 里有 9 个包、接收端 0 条」，而**六个 `usmStats*` 全是 0**。
读数与「设备一包没发」**完全同形**，于是整条路线的归因错了三次（12:20 那次把它写成
「timeline 缺失」）。真正能分开这件事的是两个**不同层**的计数：

| 计数 | 取在哪一层 | 它回答的问题 |
|---|---|---|
| `packets_seen` | UDP socket 收到就加（**在 USM 之前**） | 链路通了吗？包到主机了吗？ |
| `decoded_ok` | `NotificationReceiver` 回调真正触发 | 我们的栈把它解开了吗？ |

**`packets_seen - decoded_ok` 就是「收到了、但没解开」的包数**——这一条差值
**不需要捕获异常**、也不需要拿 `usmStats` 做减法，所以它是精确的。

## 为什么不做「捕获 `ProtocolError` 分桶」

计划 §3.4 原写「`rejected_protocol_error`（`ProtocolError`/`StatusInformation` 分桶）」。
**在 `pysnmp==7.1.30` 上拿不到**：接收路径在 `proto/mpmod/rfc3412.py` 内部
`except error.StatusInformation` / `except error.ProtocolError` 就地吞掉，
回调是 `loop.call_soon` 调的，异常进的是 asyncio 的 exception handler。
外部想在分桶上计数，只能改库或 monkey-patch——两者都不做。
⇒ 改用上面那条**差值**，语义相同（收到但没解开），且更可靠。

## 两条对账，缺一不可

1. `packets_seen = decoded_ok + rejected`
2. `decoded_ok = accepted + Σ(其余结局)`

第 1 条查「传输层到解码层有没有漏计」，第 2 条查「解码后有没有包没被任何结局认领」。
任何一条不平就是**观测接口漏计**，按故障处理——不是「大概没事」。
"""

from __future__ import annotations

import json
import logging
import threading

from netpulse import trap_throttle as tt

log = logging.getLogger(__name__)

#: 六个 `usmStats*`，**名字以 `SNMP-USER-BASED-SM-MIB` 原文为准**。
#:
#: 2026-11-06 曾在计划里按印象造过一个不存在的 `usmStatsReplays`——
#: 记住这条教训：名字抄错时 `import_symbols` 抛的是 `KeyError`，
#: 而它在 stats 接口里，**接口 500 比读数为 0 更难查**。
USM_STATS = (
    "usmStatsUnsupportedSecLevels",
    "usmStatsNotInTimeWindows",
    "usmStatsUnknownUserNames",
    "usmStatsUnknownEngineIDs",
    "usmStatsWrongDigests",
    "usmStatsDecryptionErrors",
)

#: 所有结局。**与 `trap_throttle` 的常量一一对应**，多一个少一个都会让对账不平。
ALL_RESULTS = (
    tt.ACCEPTED,
    tt.IGNORED_TYPE,
    tt.SELF_LOOP,
    tt.SUPPRESSED_UPLINK,
    tt.SUPPRESSED_RECENT_COLLECT,
    tt.SUPPRESSED_DEBOUNCE,
    tt.SUPPRESSED_QUEUE_FULL,
    tt.UNDECODED,
    tt.IFINDEX_MISMATCH,
    tt.MISCONFIGURED_MIBS,
)

COUNT_KEY_PREFIX = "netpulse:trap:count"
RECENT_KEY = "netpulse:trap:recent"
RECENT_LIMIT = 500

#: USM 注册摘要。**单独一个键，不进 `count:*` 那一族**。
#:
#: 2026-11-07 补：这份摘要在之前只存在于 listener 进程的内存与 journald 里
#: （`TrapListener.stats()` 有，但那个方法没有外部调用方），于是
#: 「77 台里到底注册上几台」在接口上根本读不到。而这正是 2026-11-06 之前
#: `missing_engine_id=76` 那条能潜伏一整天的原因——`packets_seen=0` 与
#: 「一台都注册不上」在页面上长得一模一样。
#:
#: 不复用 `read_published` 的 `mget` 位置：那串位置有 `zip(ALL_RESULTS, raw[3:])`
#: 与 `raw[-1] == published_at` 两个约定，插一个键进去会让「最后一个」不再是时刻。
REGISTRATION_KEY = "netpulse:trap:registration"

#: `ignored_type` 的**按源 IP 分桶**。单独一个键，理由同 `REGISTRATION_KEY`：
#: 不碰 `mget` 的位置约定。
#:
#: 为什么需要：2026-11-07 `.26` 单变量实验里，VTY 登录类通知被白名单判
#: `ignored_type`，它按设计不落 `trap_events`、也不进 `recent`（否则登录事件会刷屏）。
#: 于是「设备到底发没发」只能靠 `packets_seen` 猜，而按源 IP 数包时又因为
#: 一台设备会同时发多条而**误判成多个包**。少的就是这一层：
#: 总数仍在 `count:ignored_type`，但「哪台设备发了、各发几条」此前完全不可见。
IGNORED_BY_SOURCE_KEY = "netpulse:trap:ignored_by_source"

#: `ignored_type` 的**按 OID 分桶**（2026-11-10 补）。同样单独一个键、同样不动 `mget`。
#:
#: 为什么还要这一维：有了「来自哪台」，仍然答不出「是哪一类事件被挡的」。
#: 2026-11-10 241.21 每次链路实验都稳定产生 **2 条 `ignored_type` 伴生**，
#: 只知道「319 发了 2 条」，不知道是 MSTP 转发通知还是别的——而这两者的处置
#: 完全不同（前者该进白名单，后者该继续忽略）。OID 是唯一能定位到「那一类」的键。
#:
#: 结构：`{oid: {"count": n, "sources": {ip: n}}}`——一个键同时回答
#: 「哪一类、共几条、分别由谁发」。**只有 `ignored_type` 进这里**，
#: accepted / suppressed 都有 `trap_events` 或别的观测，再分桶就是重复计数。
IGNORED_BY_OID_KEY = "netpulse:trap:ignored_by_oid"

#: 分桶的 **OID 个数上限**。设备端 OID 空间是开放的（也就可以被刷），
#: 无上限的分桶会让内存与 Redis 值随一种畸形流量无限长——本项目的纪律是
#: 「事件多到处理不过来」的正确形状是**计数上升**，不是内存上涨（同 `queue_limit`）。
#: 64 个 OID 足够覆盖真实设备的通知种类（全库 13 种固件实测最多 9 类）。
IGNORED_OID_LIMIT = 64
#: 超出上限后统一落这个桶。**必须可见**：悄悄丢掉超限的 OID 会让
#: 「只有这几类」变成一句不知道漏了什么的话。
IGNORED_OID_OVERFLOW = "__other__"
#: §30.26：缺 `snmpTrapOID.0` 是**保留桶**，不是普通 OID。满额时不能被溢出判断
#: 改写成 `__other__`（V7 §30.23 判据 3），否则「设备发了非标准通知」这条独立
#: 证据会在 OID 刷满 64 个之后消失。
IGNORED_OID_MISSING = "缺少 snmpTrapOID.0"
#: OID 截断长度。与 `trap_events.trap_oid` 的 128 对齐，两处读同一个值时不会一个全一个截。
OID_MAX_LEN = 128


def usm_counters(snmp_engine) -> dict:
    """读六个 `usmStats*` 的**当前值**（累计，自引擎启动）。

    纯读取，不改任何状态。`usmStatsUnknownUserNames` 是「凭据找不到」的唯一读数
    ——单注册那次实测它从 0 走到 9，而其余五项一直是 0。
    """
    mib = snmp_engine.get_mib_builder()
    counters = {}
    for name in USM_STATS:
        try:
            (symbol,) = mib.import_symbols("__SNMP-USER-BASED-SM-MIB", name)
            counters[name] = int(symbol.syntax)
        except Exception:  # noqa: BLE001 —— 读不到单个计数器不许拖垮整个接口
            counters[name] = None
    return counters


class TrapCounters:
    """进程内的计数。**单实例部署**：不跨进程，也不跨重启。

    为什么不放 Redis 当权威：`packets_seen` 是 socket 层的事实，
    放 Redis 就有了两个写者、两次网络往返，而它每收一个包就要加一次。
    进程内计数 + 定时把快照写 Redis（给界面与其他进程看），权威只有一份。
    """

    def __init__(self):
        self._guard = threading.Lock()
        self._counts = {name: 0 for name in ALL_RESULTS}
        self._packets_seen = 0
        self._decoded_ok = 0
        #: 归一成功但被白名单/抑制挡掉的条数里，有多少是**自己造成的**
        #: （`self_loop_dropped`）。单独暴露，因为它回答「防护有没有生效」。
        self.started_at = None
        self.last_trap_at = None
        #: `ignored_type` 的按源 IP 分桶。**只在内存里**，快照发布时整份写 Redis；
        #: 它不参与 `reconcile()`（分桶是总数的细分，再算一次就是重复计数）。
        self._ignored_by_source: dict[str, int] = {}
        #: `ignored_type` 的按 OID 分桶：`{oid: {"count": n, "sources": {ip: n}}}`。
        #: 与按源 IP 分桶**并存不互替**：一个回答「哪一类」，一个回答「谁在发」，
        #: 排查时经常要先知道其中一边才问得对另一边。同样不参与 `reconcile()`。
        self._ignored_by_oid: dict[str, dict] = {}

    # —— 写入 ——

    def packet_seen(self) -> None:
        """socket 层收到一个 UDP 包就调。**在 USM 之前**，所以坏包也计。"""
        with self._guard:
            self._packets_seen += 1

    def decoded(self) -> None:
        """`NotificationReceiver` 回调触发（scopedPDU 已解开）。"""
        with self._guard:
            self._decoded_ok += 1

    def record(self, result: str, *, source_ip: str | None = None,
               trap_oid: str | None = None) -> None:
        """记一个**结局**。未知结局按 `undecoded` 记，**不许静默丢弃**。

        `source_ip` / `trap_oid` 只对 `ignored_type` 额外分桶：这类事件不落
        `trap_events`、不进 `recent`，没有分桶就完全看不出是哪台设备、哪一类事件
        （2026-11-07 `.26` 实验按源 IP 数包时误判过一次；2026-11-10 241.21
        每次实验稳定产生 2 条伴生忽略，却答不出是 MSTP 还是别的）。
        **不传只影响分桶，不影响总数与对账**——这也是既有两个参数的调用点
        不必同步改的原因。
        """
        with self._guard:
            key = result if result in self._counts else tt.UNDECODED
            self._counts[key] += 1
            if key != tt.IGNORED_TYPE:
                return
            if source_ip:
                self._ignored_by_source[source_ip] = (
                    self._ignored_by_source.get(source_ip, 0) + 1)
            self._bucket_oid(trap_oid, source_ip)

    def _bucket_oid(self, trap_oid: str | None, source_ip: str | None) -> None:
        """按 OID 分桶。**调用方已持锁**，这里不再加。

        `trap_oid` 为空时落 `"缺少 snmpTrapOID.0"`——它本身就是一个有意义的类别
        （设备发了非标准通知，与「发了某个已知但被忽略的 OID」处置不同），
        不能并进 `__other__`。
        """
        oid = (trap_oid or "").strip() or IGNORED_OID_MISSING
        oid = oid[:OID_MAX_LEN]
        bucket = self._ignored_by_oid.get(oid)
        if (bucket is None and oid != IGNORED_OID_MISSING
                and len(self._ignored_by_oid) >= IGNORED_OID_LIMIT):
            # 超限：并入溢出桶，**不丢计数**。溢出桶自己也记来源，
            # 这样「有 N 条落进了其它类」在界面上是一句能被追问的话。
            oid = IGNORED_OID_OVERFLOW
            bucket = self._ignored_by_oid.get(oid)
        if bucket is None:
            bucket = {"count": 0, "sources": {}}
            self._ignored_by_oid[oid] = bucket
        bucket["count"] += 1
        if source_ip:
            bucket["sources"][source_ip] = bucket["sources"].get(source_ip, 0) + 1

    def mark_trap_time(self, iso_ts: str) -> None:
        self.last_trap_at = iso_ts

    # —— 读取 ——

    def snapshot(self) -> dict:
        with self._guard:
            counts = dict(self._counts)
            packets_seen = self._packets_seen
            decoded_ok = self._decoded_ok
            ignored_by_source = dict(self._ignored_by_source)
            # **深拷贝**：值是嵌套 dict，只 `dict()` 一层的话调用方改
            # `sources` 就改了计数器本身（分桶是观测，不该被读者改）。
            ignored_by_oid = {
                oid: {"count": item["count"], "sources": dict(item["sources"])}
                for oid, item in self._ignored_by_oid.items()
            }

        rejected = packets_seen - decoded_ok
        counted = sum(counts.values())
        return {
            "packets_seen": packets_seen,
            "decoded_ok": decoded_ok,
            # 「收到但没解开」= USM 拒绝 + 协议错 + 解析失败。**推导值，不是捕获值。**
            "rejected": rejected,
            "counts": counts,
            "counted": counted,
            # `ignored_type` 的细分：总数在 counts 里，这里只回答「来自哪台」。
            # 空 dict 的语义是「上报了、但没有忽略事件」，不是「没上报」。
            "ignored_by_source": ignored_by_source,
            # `ignored_type` 的另一个维度：哪一类 OID。`{}` 同上语义。
            "ignored_by_oid": ignored_by_oid,
            "self_loop_dropped": counts.get(tt.SELF_LOOP, 0),
            "undecoded": counts.get(tt.UNDECODED, 0),
            "last_trap_at": self.last_trap_at,
            "reconcile": reconcile(packets_seen=packets_seen,
                                  decoded_ok=decoded_ok, counted=counted),
        }


def reconcile(*, packets_seen: int, decoded_ok: int, counted: int) -> dict:
    """两条对账。**返回 `ok=False` 就是观测接口漏计**，不是「大概没事」。

    - 第 1 条：`packets_seen >= decoded_ok`（收到的一定不少于解开的）。
    - 第 2 条：`decoded_ok == counted`（每个解开的包**恰好**一个结局）。

    第 2 条为什么必须相等而不是「≤」：解开了却没被任何结局认领，
    意味着有一条代码路径既没 `record(accepted)` 也没 `record(suppressed_*)`，
    它丢的包在界面上**完全不可见**——正是这次要消灭的形状。
    """
    gaps = []
    if decoded_ok > packets_seen:
        gaps.append(f"decoded_ok({decoded_ok}) > packets_seen({packets_seen})"
                    "：解码计数在入口计数之前，接线反了")
    if counted != decoded_ok:
        gaps.append(f"counted({counted}) != decoded_ok({decoded_ok})"
                    "：有解开的包没被任何结局认领")
    return {"ok": not gaps, "gaps": gaps}


# —— Redis：近期列表与计数副本 ——


def recent_push(client, entry: dict, *, limit: int = RECENT_LIMIT) -> bool:
    """`LPUSH` + `LTRIM` 写近期事件。**Redis 不可用就返回 False，不影响接收**。

    与告警摘要那条「Redis 不可用照发」同口径：重复/丢失几条近期事件的代价，
    小于因为 Redis 抖动而停止接收。
    """
    if client is None:
        return False
    try:
        client.lpush(RECENT_KEY, json.dumps(entry, ensure_ascii=False))
        client.ltrim(RECENT_KEY, 0, limit - 1)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("写近期事件失败（不影响接收）：%s", exc)
        return False


def recent_read(client, *, limit: int = 50) -> list[dict]:
    """读近期事件。**读不到返回空列表并让调用方标 `degraded`**，不抛。"""
    if client is None:
        return []
    try:
        raw = client.lrange(RECENT_KEY, 0, max(0, limit - 1))
    except Exception as exc:  # noqa: BLE001
        log.warning("读近期事件失败：%s", exc)
        return []
    out = []
    for item in raw:
        try:
            out.append(json.loads(item))
        except (ValueError, TypeError):
            continue
    return out


def publish_counts(client, snapshot: dict, *, registration: dict | None = None) -> bool:
    """把计数快照写进 Redis（`netpulse:trap:count:*`），给界面与其他进程读。

    **不参与对账**：对账只用进程内数字。这里写的是「副本」，
    多实例部署时各写各的会互相覆盖——本期单实例，注释写清免得以后误读。

    `registration` 是 `trap_usm.describe()` 的产物（`{'registered': {...}, 'skipped': {...}}`）。
    **`None` 与 `{}` 不是一回事**：`None` = 这次调用没打算写（保持旧值），
    `{}` = 真的注册了 0 条。所以只在不是 `None` 时才 `set`。
    """
    if client is None:
        return False
    try:
        pipe = client.pipeline()
        for name, value in snapshot.get("counts", {}).items():
            pipe.set(f"{COUNT_KEY_PREFIX}:{name}", int(value))
        pipe.set(f"{COUNT_KEY_PREFIX}:packets_seen", int(snapshot["packets_seen"]))
        pipe.set(f"{COUNT_KEY_PREFIX}:decoded_ok", int(snapshot["decoded_ok"]))
        pipe.set(f"{COUNT_KEY_PREFIX}:rejected", int(snapshot["rejected"]))
        # **快照必须自带时刻**（2026-11-06 补）。没有它，「进程停了」与
        # 「进程在跑但一包没收到」读出来是同一份旧数字——而这两件事在排障时
        # 处置完全相反。同 §26.3「陈旧与正常不许同形」。
        pipe.set(f"{COUNT_KEY_PREFIX}:published_at", _now_iso())
        if registration is not None:
            pipe.set(REGISTRATION_KEY, json.dumps(registration, ensure_ascii=False))
        # 旧版快照（手工构造 / 老进程）没有这个键 ⇒ 不写，读侧保持 `None`，
        # 与「上报了但一条忽略事件都没有」（`{}`）区分开。
        if "ignored_by_source" in snapshot:
            pipe.set(IGNORED_BY_SOURCE_KEY,
                     json.dumps(snapshot["ignored_by_source"], ensure_ascii=False,
                                sort_keys=True))
        # 同上：旧快照没有这个键 ⇒ 不写，读侧保持 `None`。
        if "ignored_by_oid" in snapshot:
            pipe.set(IGNORED_BY_OID_KEY,
                     json.dumps(snapshot["ignored_by_oid"], ensure_ascii=False,
                                sort_keys=True))
        pipe.execute()
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("写计数快照失败：%s", exc)
        return False


def _now_iso() -> str:
    from netpulse.db import iso, utcnow

    return iso(utcnow())


def read_published(client) -> dict | None:
    """读回 `publish_counts` 写的快照。**给另一个进程（api）用**。

    为什么必须走 Redis：listener 与 api 是**两个进程**，api 读不到 listener 的内存计数。
    这也是 `packets_seen - decoded_ok` 这条差值在接口侧仍然成立的原因——
    两个数来自同一份快照，不会一个新一个旧。

    读不到返回 `None`：调用方必须把它显示成「未上报」，**不许折成 0**
    （0 与「没上报」在观测上是两件事，同 `mark_released` 那条纪律）。
    """
    if client is None:
        return None
    try:
        raw = client.mget(
            f"{COUNT_KEY_PREFIX}:packets_seen",
            f"{COUNT_KEY_PREFIX}:decoded_ok",
            f"{COUNT_KEY_PREFIX}:rejected",
            *[f"{COUNT_KEY_PREFIX}:{name}" for name in ALL_RESULTS],
            f"{COUNT_KEY_PREFIX}:published_at",
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("读计数快照失败：%s", exc)
        return None
    if not raw or all(item is None for item in raw):
        return None

    def num(item):
        try:
            return int(item)
        except (TypeError, ValueError):
            return 0

    packets_seen, decoded_ok, rejected = (num(item) for item in raw[:3])
    counts = {name: num(item) for name, item in zip(ALL_RESULTS, raw[3:])}
    # 最后一个键是 `published_at`，**不是结局计数**：`zip` 会在 `ALL_RESULTS` 用完后
    # 自然停下，所以 `counts` 不会多出一个叫 published_at 的键。
    return {
        "packets_seen": packets_seen,
        "decoded_ok": decoded_ok,
        "rejected": rejected,
        "counts": counts,
        "counted": sum(counts.values()),
        # `None` = 旧版本进程写的快照（没有这个键）。**不许折成 0 或「刚刚」**：
        # 「不知道多久以前」与「刚刚上报过」在排障上是相反的结论。
        "published_at": raw[-1] or None,
        # `None` = 旧版本进程压根没写这一项（2026-11-07 之前的进程）。
        # **不许折成 `{'device': 0}`**：那会被读成「一台都注册不上」，
        # 而这正是本项要区分的两件事。
        "registration": read_registration(client),
        # 同样单独 `get`：`None` = 旧版进程没上报，`{}` = 上报了但没忽略事件。
        "ignored_by_source": read_ignored_by_source(client),
        # 另一个维度，同样三态（`None` / `{}` / 有内容）。
        "ignored_by_oid": read_ignored_by_oid(client),
        "reconcile": reconcile(packets_seen=packets_seen,
                               decoded_ok=decoded_ok, counted=sum(counts.values())),
    }


def read_registration(client) -> dict | None:
    """读 USM 注册摘要。**读不到就返回 `None`，不返回空摘要。**

    单独一次 `get` 而不是塞进上面那个 `mget`：那串位置被
    `zip(ALL_RESULTS, raw[3:])` 与 `raw[-1] == published_at` 两处约定占着，
    往里插一个键会让「最后一个」不再是时刻——**加一个键就悄悄改了别处的语义**。
    """
    if client is None:
        return None
    try:
        raw = client.get(REGISTRATION_KEY)
    except Exception as exc:  # noqa: BLE001
        log.warning("读注册摘要失败：%s", exc)
        return None
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        log.warning("注册摘要不是合法 JSON：%r", raw)
        return None
    return parsed if isinstance(parsed, dict) else None


def read_ignored_by_source(client) -> dict | None:
    """读 `ignored_type` 的按源 IP 分桶。**读不到/脏数据返回 `None`，不返回 `{}`。**

    与 `read_registration` 同口径：单独一次 `get`，不动 `mget` 的位置约定。
    `None` 与 `{}` 必须分开——前者是「旧进程没这项观测」，后者是
    「进程在跑、确实一条忽略事件都没收到」，排障时结论相反。
    """
    if client is None:
        return None
    try:
        raw = client.get(IGNORED_BY_SOURCE_KEY)
    except Exception as exc:  # noqa: BLE001
        log.warning("读忽略事件来源分桶失败：%s", exc)
        return None
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        log.warning("忽略事件来源分桶不是合法 JSON：%r", raw)
        return None
    if not isinstance(parsed, dict):
        return None
    out = {}
    for address, count in parsed.items():
        try:
            out[str(address)] = int(count)
        except (TypeError, ValueError):
            continue
    return out


def read_ignored_by_oid(client) -> dict | None:
    """读 `ignored_type` 的按 OID 分桶。**读不到/顶层脏数据返回 `None`，不返回 `{}`。**

    与另两个分桶同口径（单独 `get`、三态语义）。清洗规则：
    顶层不是 dict ⇒ `None`（不知道）；**单项**结构不对 ⇒ 跳过那一项，
    不因一个坏桶把整份可用的观测丢成「没上报」。
    """
    if client is None:
        return None
    try:
        raw = client.get(IGNORED_BY_OID_KEY)
    except Exception as exc:  # noqa: BLE001
        log.warning("读忽略事件 OID 分桶失败：%s", exc)
        return None
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        log.warning("忽略事件 OID 分桶不是合法 JSON：%r", raw)
        return None
    if not isinstance(parsed, dict):
        return None

    out: dict[str, dict] = {}
    for oid, item in parsed.items():
        if not isinstance(item, dict):
            continue
        try:
            count = int(item.get("count"))
        except (TypeError, ValueError):
            continue
        sources = {}
        raw_sources = item.get("sources")
        if isinstance(raw_sources, dict):
            for address, n in raw_sources.items():
                try:
                    sources[str(address)] = int(n)
                except (TypeError, ValueError):
                    continue
        out[str(oid)] = {"count": count, "sources": sources}
    return out


def record_ingest(session, summary: dict, *, started_at=None, finished_at=None) -> None:
    """每分钟落**一行** `task_runs(task_name='trap_ingest')`。

    **不是每包一行**：§4.3.8 记过「7.2 秒拖到 435.9 秒」那条教训，
    高频写库会与采集抢同一张表。这条汇总行是排查「昨天有没有收到 trap」的唯一落库证据
    （Redis 会被清、进程内存会丢）。
    """
    import json

    from netpulse.models import TaskRun

    session.add(TaskRun(
        task_name="trap_ingest",
        status="ok" if summary.get("reconcile", {}).get("ok") else "failed",
        message=json.dumps(summary, ensure_ascii=False, default=str)[:4000],
        started_at=started_at,
        finished_at=finished_at,
    ))
    session.commit()
