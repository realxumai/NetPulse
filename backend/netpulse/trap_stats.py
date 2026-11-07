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

    # —— 写入 ——

    def packet_seen(self) -> None:
        """socket 层收到一个 UDP 包就调。**在 USM 之前**，所以坏包也计。"""
        with self._guard:
            self._packets_seen += 1

    def decoded(self) -> None:
        """`NotificationReceiver` 回调触发（scopedPDU 已解开）。"""
        with self._guard:
            self._decoded_ok += 1

    def record(self, result: str) -> None:
        """记一个**结局**。未知结局按 `undecoded` 记，**不许静默丢弃**。"""
        with self._guard:
            key = result if result in self._counts else tt.UNDECODED
            self._counts[key] += 1

    def mark_trap_time(self, iso_ts: str) -> None:
        self.last_trap_at = iso_ts

    # —— 读取 ——

    def snapshot(self) -> dict:
        with self._guard:
            counts = dict(self._counts)
            packets_seen = self._packets_seen
            decoded_ok = self._decoded_ok

        rejected = packets_seen - decoded_ok
        counted = sum(counts.values())
        return {
            "packets_seen": packets_seen,
            "decoded_ok": decoded_ok,
            # 「收到但没解开」= USM 拒绝 + 协议错 + 解析失败。**推导值，不是捕获值。**
            "rejected": rejected,
            "counts": counts,
            "counted": counted,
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
