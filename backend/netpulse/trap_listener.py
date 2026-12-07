"""trap 接收端（B2）：归一、判定、计数、近期列表。

## 一条 trap 的完整路径

```
UDP socket ──► packets_seen（入口计数，USM 之前）
   │
   ├─ USM 失败 ──► 不进本模块的任何代码（计数只能看 usmStats 与
   │                 packets_seen - decoded_ok 这条差值）
   │
   └─ NotificationReceiver ──► decoded_ok
          │
          ├─ normalize() 失败 ──► undecoded / ifindex_mismatch / misconfigured_mibs
          └─ decide() ──► accepted（写近期列表） / suppressed_* / self_loop_dropped / ignored_type
```

**每个 `decoded_ok` 的包必须恰好落一个结局**，这是 `trap_stats.reconcile()` 的第 2 条。
所以回调里任何一个 `return` 之前都要 `record()`——漏一条路径，
那个包在界面上就永久不可见，正是本轮要消灭的形状。

## trap 驱动即时探测（2026-11-19 P4；开关 `TRAP_TRIGGERED_PROBE` 默认关）

`accepted` 做四件事：计数、写 Redis 近期列表、按分钟落一行 `task_runs`，
以及（开关打开时）为**链路类**事件写一条按台探测请求
（`netpulse.collect:trap_probe`）。listener **仍不直接投 `poll_switch`、不改 due、
不进判定、不加 `miss_rounds`**：它只表达「这台请尽快采一次」，是否派发由派发器
按 `W − inflight` 与 30 秒请求寿命决定。

`queue_depth` 从探测 ZSET 现读（`ZCARD`），`queue_limit = W`；Redis 读不到时
深度按 0、**且不写新请求**（写路径 fail-close）。`TRAP_TRIGGERED_PROBE` 关着时
仍是固定 0 / 不检查，与 P4 之前一致。

## 归一必须取「列实例后缀」

真机 `linkDown` 的 varbind 是 `1.3.6.1.2.1.2.2.1.1.8 = 8`，不是 `…2.2.1.1.1`。
照 `ifIndex.1` 实现，8 号口要么取不到、要么永远读成 1。
`normalize()` 因此做两件事：取列实例后缀，并**断言后缀 == 该 varbind 的值**；
不一致记 `ifindex_mismatch` 丢弃——那种报文说明列和实例都对不上，猜一个比丢掉更糟。
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone

# 与 §3.2 一致：只用 `ntfrcv.NotificationReceiver` + `open_server_mode`。
# `hlapi/v3arch/asyncio/` **没有接收接口**（`ntforg` 是发的）。
from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.entity import config, engine
from pysnmp.entity.rfc3413 import ntfrcv

from netpulse import trap_events, trap_probe, trap_stats, trap_throttle as tt, trap_usm
from netpulse.db import iso

log = logging.getLogger(__name__)

TRAP_OID = "1.3.6.1.6.3.1.1.4.1.0"
IF_INDEX_COL = "1.3.6.1.2.1.2.2.1.1"
IF_DESCR_COL = "1.3.6.1.2.1.2.2.1.2"
IF_ADMIN_COL = "1.3.6.1.2.1.2.2.1.7"
IF_OPER_COL = "1.3.6.1.2.1.2.2.1.8"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"

#: 实体故障类通知带的是这几列（§30.24）。名字必须与 MIB 原文一致——
#: `1.3.6.1.2.1.47.1.1.1.1.7` = `entPhysicalName`（ENTITY-MIB），
#: 另外两列在 `HUAWEI-BASE-TRAP-MIB` 的 `hwBaseTrapObject` 下（`129.1.2` / `129.1.5`）。
ENT_PHYS_NAME_COL = "1.3.6.1.2.1.47.1.1.1.1.7"
HW_TRAP_CAUSE_COL = "1.3.6.1.4.1.2011.5.25.129.1.2"
HW_TRAP_REASON_COL = "1.3.6.1.4.1.2011.5.25.129.1.5"

ENABLED_ENV = "TRAP_LISTENER_ENABLED"
PORT_ENV = "TRAP_LISTEN_PORT"
DEFAULT_PORT = 162

#: 锁名单缓存秒数。**每包都 scan 一次 Redis 不行**（一次插拔三条、批量下发时每秒几十条），
#: 但缓存太久会让「刚下的命令产生的 trap」逃过自激判定。2 秒是折中：
#: 我们 shutdown 之后设备发通知的延迟远大于 2 秒。
LOCK_CACHE_SEC = 2.0

#: 每分钟落一行 `task_runs(task_name='trap_ingest')`，**不是每包一行**。
#: 参照 §4.3.8：高频写库会把一轮 7.2 秒拖到 435.9 秒。
FLUSH_INTERVAL_SEC = 60.0

#: 计数快照写 Redis 的间隔。**与落库分开**：Redis 一次 pipeline 十几个 SET 很便宜，
#: 而 60 秒才更新一次会让「刚发了一条、页面上还是 0」——排查时最容易被误读的一刻。
#: 落库仍按 60 秒，两条时间轴互不隶属。
PUBLISH_INTERVAL_SEC = 10.0


def enabled() -> bool:
    """**默认关**，只认显式 `=1`（与 `snmp_enabled()` 同口径）。

    默认关的理由与采集开关相同：没配过的机器上不该有一个常驻进程占着 UDP/162。
    """
    return os.environ.get(ENABLED_ENV) == "1"


def listen_port() -> int:
    raw = os.environ.get(PORT_ENV)
    if not raw:
        return DEFAULT_PORT
    try:
        port = int(raw)
    except ValueError:
        log.warning("%s=%r 不是整数，回落到 %s", PORT_ENV, raw, DEFAULT_PORT)
        return DEFAULT_PORT
    if not 1 <= port <= 65535:
        log.warning("%s=%s 超出范围，回落到 %s", PORT_ENV, port, DEFAULT_PORT)
        return DEFAULT_PORT
    return port


# —— 归一 ——


@dataclass(frozen=True)
class Normalized:
    """一条 trap 归一后的字段。`ok=False` 时 `reason` 是计数键。"""

    ok: bool
    reason: str = ""
    detail: str = ""
    trap_oid: str | None = None
    ifindex: int | None = None
    if_descr: str | None = None
    if_admin_status: int | None = None
    if_oper_status: int | None = None
    sys_uptime: int | None = None
    #: 实体故障类（§30.24）。`entity_name` 是设备原文的实体名（`GigabitEthernet0/0/2`
    #: 这种），`reason_descr` 是设备原文告警原因——**同一条 OID 会承载多种告警**，
    #: 不做这两列的话「129.2.1.9 被忽略 15 次」永远说不出是什么坏了。
    entity_name: str | None = None
    reason_descr: str | None = None
    probable_cause: int | None = None


def _oid_str(name) -> str:
    """`ObjectName` → 点分字符串。未装载 MIB 时 `prettyPrint()` 给 `iso.3.6...`。"""
    if hasattr(name, "prettyPrint"):
        return name.prettyPrint()
    return str(name)


def _as_int(value):
    """取值里的整数。`Integer32` / 字符串 / python int 都要能处理。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    text = value.prettyPrint() if hasattr(value, "prettyPrint") else str(value)
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


def _as_text(value):
    if value is None:
        return None
    if hasattr(value, "prettyPrint"):
        return value.prettyPrint()
    return str(value)


def normalize(varbinds) -> Normalized:
    """把 varbind 列表归一成 `{trap_oid, ifindex, if_descr, admin, oper, uptime}`。

    纯函数：不读库、不碰 Redis、不看时钟。单测直接喂 varbind 元组。
    """
    trap_oid = None
    uptime = None
    #: 列 OID → {实例后缀: 值}
    columns: dict[str, dict[str, object]] = {
        IF_INDEX_COL: {}, IF_DESCR_COL: {}, IF_ADMIN_COL: {}, IF_OPER_COL: {},
        ENT_PHYS_NAME_COL: {}, HW_TRAP_CAUSE_COL: {}, HW_TRAP_REASON_COL: {},
    }

    for name, value in varbinds:
        oid = _oid_str(name)
        if oid.startswith("iso."):
            # MIB 没装载好：符号名解析不出来。**这是接收端故障，不是设备发了怪 trap**
            # （§3.2 / V7:1156）。若放任它过去，「近期事件」里会出现一串 `iso.3.6...`，
            # 而现场会去查设备。
            return Normalized(False, tt.MISCONFIGURED_MIBS, oid)

        if oid == TRAP_OID:
            # §30.26：OID 值在源头 strip 一次，让 decide / event_type_of /
            # 忽略分桶 / 入库四处同源。设备侧 varbind 是字符串，pysnmp 的
            # prettyPrint() 可能带空白；不 strip 时同一条报文会在
            # `classify_trap()`（会 strip）与 `event_type_of()`（当时不会）之间
            # 得到两个不同结论。
            trap_oid = _as_text(value)
            if isinstance(trap_oid, str):
                trap_oid = trap_oid.strip() or None
            continue
        if oid == SYS_UPTIME:
            uptime = _as_int(value)
            continue
        for base, bucket in columns.items():
            prefix = base + "."
            if oid.startswith(prefix):
                bucket[oid[len(prefix):]] = value
                break

    if not trap_oid:
        return Normalized(False, tt.UNDECODED, "缺少 snmpTrapOID.0")

    # ifIndex：**取列实例后缀**，并断言后缀 == 值。
    ifindex = None
    if columns[IF_INDEX_COL]:
        suffix, raw_value = next(iter(columns[IF_INDEX_COL].items()))
        value_int = _as_int(raw_value)
        if value_int is None:
            return Normalized(False, tt.UNDECODED, f"ifIndex 不可读：{raw_value!r}")
        try:
            suffix_int = int(suffix)
        except ValueError:
            return Normalized(False, tt.IFINDEX_MISMATCH, f"实例后缀 {suffix!r} 不是整数")
        if suffix_int != value_int:
            # 真机形态是 `…1.1.8 = 8`（后缀 == 值）。不一致说明不是 IF-MIB 的标准 varbind，
            # 此时**丢弃**而不是猜：猜错会把 8 号口的事件记到别的口上。
            return Normalized(False, tt.IFINDEX_MISMATCH,
                              f"后缀 {suffix_int} != 值 {value_int}")
        ifindex = value_int

    def column(column_map, index):
        if index is None:
            return None
        return column_map.get(str(index))

    def scalar(column_map):
        """单实例列（`…1.1.1.1.7.0` 这种）取唯一那个值；一条都没有返回 None。"""
        if not column_map:
            return None
        return next(iter(column_map.values()))

    return Normalized(
        True,
        trap_oid=trap_oid,
        ifindex=ifindex,
        if_descr=_as_text(column(columns[IF_DESCR_COL], ifindex)),
        # **`admin` 与 `oper` 必须存**：`admin=2` 是配置 shutdown（我们自己的阻断），
        # `admin=1 + oper=2` 才是物理断链。只存 `trap_type` 就区分不了这两件事。
        if_admin_status=_as_int(column(columns[IF_ADMIN_COL], ifindex)),
        if_oper_status=_as_int(column(columns[IF_OPER_COL], ifindex)),
        sys_uptime=uptime,
        # 故障类才有这三列；链路事件的报文里没有，取到就是 None（**不猜**）。
        entity_name=_as_text(scalar(columns[ENT_PHYS_NAME_COL])),
        reason_descr=_as_text(scalar(columns[HW_TRAP_REASON_COL])),
        probable_cause=_as_int(scalar(columns[HW_TRAP_CAUSE_COL])),
    )


# —— 传输层：在 USM 之前数包 ——


class CountingUdpTransport(udp.UdpTransport):
    """在 `datagram_received` 里加一次计数，其余行为与父类完全一致。

    **这是唯一能数到「进了 USM 之前」的位置**：dispatcher 的
    `receiveMessage` 在 secmod 内部就把坏包吞了（见 `trap_stats` 模块注释），
    再往下没有任何可挂的钩子。

    父类 `datagram_received` 只做 `loop.call_soon(cb, self, addr, datagram)`，
    所以这里加计数**不改变报文内容与顺序**，也不拖慢事件循环。
    """

    def __init__(self, *args, on_datagram=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._on_datagram = on_datagram

    def datagram_received(self, datagram, transportAddress):
        callback = self._on_datagram
        if callback is not None:
            try:
                callback(datagram, transportAddress)
            except Exception:  # noqa: BLE001 —— 计数失败绝不许丢包
                log.exception("入口计数失败（报文照常交给下层）")
        super().datagram_received(datagram, transportAddress)


# —— 自激防护的锁名单缓存 ——


class SelfLoopGuard:
    """缓存 per-host 锁名单，避免每包一次 `scan_iter`。

    `degraded` **要下发出去**：`ok` 与 `degraded` 是两件事。
    本期降级只意味着「可能多记几条自己的通知」；**接采集那一轮必须 fail-close**
    （拿不到锁名单就不许触发采集），这句跟着本类走。
    """

    def __init__(self, client, *, ttl: float = LOCK_CACHE_SEC, clock=time.monotonic):
        self._client = client
        self._ttl = ttl
        self._clock = clock
        self._ids: set[int] = set()
        self._degraded = True
        self._at = 0.0

    def ids(self) -> tuple[set[int], bool]:
        now = self._clock()
        if now - self._at < self._ttl:
            return self._ids, self._degraded
        self._ids, self._degraded = tt.locked_switch_ids(self._client)
        self._at = now
        return self._ids, self._degraded


# —— 设备与端口的只读视图 ——


@dataclass
class Snapshot:
    """从库里读来的一份只读视图：**只在进程启动时读一次**，回调只读内存。

    改 `Snapshot` 口径后必须重启 `netpulse-trap-listener` 才会生效；没有 `refresh()`。
    """

    ip_by_switch: dict[int, str] = None
    switch_by_ip: dict[str, int] = None
    role_by_port: dict[tuple[int, int], str] = None
    name_by_port: dict[tuple[int, int], str] = None
    last_collect_by_switch: dict[int, float] = None

    def __post_init__(self):
        self.ip_by_switch = self.ip_by_switch or {}
        self.switch_by_ip = self.switch_by_ip or {}
        self.role_by_port = self.role_by_port or {}
        self.name_by_port = self.name_by_port or {}
        self.last_collect_by_switch = self.last_collect_by_switch or {}

    def switch_id(self, source_ip: str):
        return self.switch_by_ip.get(source_ip)

    def port_role(self, switch_id, ifindex) -> str | None:
        if switch_id is None or ifindex is None:
            return None
        return self.role_by_port.get((switch_id, ifindex))

    def port_name(self, switch_id, ifindex) -> str | None:
        """`(switch_id, ifIndex)` → 端口台账里的名字。**只用于补空**。

        为什么需要它：老固件（`V100R006C05` / 241.21）的链路 trap **不发 `ifDescr`**，
        事件表里 `port_name` 因此一直是 null，界面上只能显示「端口 —（5）」。
        设备给的是 ifIndex，台账里有 ifIndex→名字的映射（`switch_ports` 由每轮采集刷新），
        按它补名是**读已入库的事实**，不是猜。

        它不参与任何判定（位置只看 ifIndex；链路去抖另按来源与事件类型分槽）：台账是采集快照，
        设备重编号端口时会短暂过期，拿它做判据等于把过期数据变成结论。
        """
        if switch_id is None or ifindex is None:
            return None
        return self.name_by_port.get((switch_id, ifindex))

    def last_collect_at(self, switch_id) -> float | None:
        if switch_id is None:
            return None
        return self.last_collect_by_switch.get(switch_id)


def _epoch(value) -> float | None:
    """naive UTC（`db.utcnow()` 的口径）→ epoch 秒。

    **不许直接 `.timestamp()`**：naive 会被按本机时区解释，`P` 是 90 秒的量级，
    差 8 小时会让「距上次采集 <60s」永远为真或永远为假。
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def load_snapshot(session) -> Snapshot:
    """从库里读在册设备、端口角色与名字、最后采集时间。**只读**，不改任何状态。"""
    from sqlalchemy import select

    from netpulse.models import Switch, SwitchPort

    snapshot = Snapshot()
    # **`== True` 不是 `is_(True)`**：达梦的布尔列必须写等值比较，
    # `IS TRUE` 会直接 `[CODE:-2007] 语法分析出错`（同 `collect_health.py:196` 那条）。
    for switch in session.execute(
            select(Switch).where(Switch.is_active == True)).scalars():  # noqa: E712
        if not switch.ip_address:
            continue
        snapshot.ip_by_switch[switch.id] = switch.ip_address
        snapshot.switch_by_ip[switch.ip_address] = switch.id
        epoch = _epoch(switch.last_collect_time)
        if epoch is not None:
            snapshot.last_collect_by_switch[switch.id] = epoch
    for port in session.execute(select(SwitchPort)).scalars():
        if port.role:
            snapshot.role_by_port[(port.switch_id, port.port_ifindex)] = port.role
        # 名字与角色同一趟读：`switch_ports.port_name` 是每轮采集刷新的真实口名，
        # 老固件的 trap 不带 `ifDescr`，事件表只能靠它补（见 `Snapshot.port_name`）。
        if port.port_name:
            snapshot.name_by_port[(port.switch_id, port.port_ifindex)] = port.port_name
    return snapshot


# —— 监听器 ——


class TrapListener:
    """把传输层、归一、判定、计数接在一起。**核心是 `handle_varbinds()`**。

    它不自己起 socket（`start()` 才起），也不自己读库（外部给 `snapshot`），
    所以单测可以直接调 `handle_varbinds()` 验证每一种结局。
    """

    def __init__(self, snmp_engine, *, counters=None, client=None,
                 snapshot=None, guard=None, clock=time.time,
                 events=None, session_factory=None):
        self.snmp_engine = snmp_engine
        self.counters = counters or trap_stats.TrapCounters()
        self.client = client
        self.snapshot = snapshot or Snapshot()
        self.guard = guard or SelfLoopGuard(client)
        self.clock = clock
        #: 事件落库缓冲（第 30 张表）。**没有 `session_factory` 时只进缓冲不写库**——
        #: 单测与「只验接收」的场景不该被迫连库，但那条路径要在 `stats()` 里看得见
        #: （`pending` 会一直涨），不能表现成「一切正常」。
        self.events = events or trap_events.EventBuffer()
        self.session_factory = session_factory
        self._flushing = False
        self.last_guard_degraded = True
        #: 本期恒为 0 且不检查上限：不投递采集任务就没有队列（见模块注释）。
        self.queue_depth = 0
        self.queue_limit = None
        #: 去抖时间戳与「最近一条报文的来源」。**实例属性，不是类属性**——
        #: 类属性会被多个 listener 共享，单测里连开两个就会互相污染。
        self._seen: dict[str, float] = {}
        #: 故障去重的「上次落库时刻」，键 = `(来源, 实体名, OID)`。与 `_seen` 分开：
        #: 链路那套键是 `(来源, ifIndex, 事件类型)`、窗口 10 秒，两件事量级差 180 倍。
        self._fault_seen: dict[str, float] = {}
        self._pending: dict = {}
        self._last_flush = None

    def handle_varbinds(self, varbinds, source_ip: str, meta=None) -> tt.Decision:
        """一条已解开的 trap 的全部处置。**每个入口恰好一次 `record()`。**

        `meta` 是这一条报文的封装层信息（`security_name` / `engine_id` / `msg_id`），
        由 `_on_notification` 从 observer 抓下的 `_pending` 传进来。
        **默认 `None`**：既有单测只传两个参数，不该为了落库被迫改签名。
        `switch_id` 在归一之前就用内存里的 `switch_by_ip` 查——它是纯 dict，
        不产生库访问，所以「解析失败」与「查不到设备」不会混成一个形状。
        """
        self.counters.decoded()
        switch_id = self.snapshot.switch_id(source_ip)
        try:
            normalized = normalize(varbinds)
            if not normalized.ok:
                self.counters.record(normalized.reason, source_ip=source_ip)
                self._record_event(source_ip, normalized, normalized.reason,
                                   normalized.detail, switch_id=switch_id, meta=meta)
                return tt.Decision(False, normalized.reason, normalized.detail)

            locked, degraded = self.guard.ids()
            self.last_guard_degraded = degraded
            queue_depth, queue_limit = self._queue_state(self.clock())

            decision = tt.decide(
                trap_oid=normalized.trap_oid or "",
                source_ip=source_ip,
                ifindex=normalized.ifindex,
                now=self.clock(),
                last_seen_at=self._last_seen(source_ip, normalized),
                last_collect_at=self.snapshot.last_collect_at(switch_id),
                port_role=self.snapshot.port_role(switch_id, normalized.ifindex),
                # 只有未释放隔离口跳过「刚采过」这条；其余抑制照旧。
                isolate_port=trap_probe.is_isolated(
                    self.client, switch_id, normalized.ifindex),
                locked_switch_ids=locked,
                ip_by_switch=self.snapshot.ip_by_switch,
                queue_depth=queue_depth,
                queue_limit=queue_limit,
                fault_seen_at=self._fault_seen_at(source_ip, normalized),
            )
        except Exception as exc:  # noqa: BLE001
            # 归一或判定里冒出异常：**必须记一个结局**，否则对账第 2 条立刻不平。
            log.exception("trap 处理异常，按 undecoded 记")
            self.counters.record(tt.UNDECODED, source_ip=source_ip)
            self._record_event(source_ip, None, tt.UNDECODED,
                               f"{type(exc).__name__}: {exc}",
                               switch_id=switch_id, meta=meta)
            return tt.Decision(False, tt.UNDECODED, f"{type(exc).__name__}: {exc}")

        # `trap_oid` 只被 `ignored_type` 用来分桶（哪一类事件被挡的），
        # 其余结局照旧只按 count 记——多传一个参数不该改变任何既有语义。
        # 另两处 `record()` 不传：第 421 行是归一失败（结局是 undecoded 系），
        # 第 445 行连 `normalized` 都没有，传了也只会是个假的 `None`。
        self.counters.record(decision.reason, source_ip=source_ip,
                             trap_oid=normalized.trap_oid)
        # **每个结局都尝试落一行**（`ignored_type` 由 `should_persist()` 挡掉）：
        # 只落 accepted 的话，「收到了但被抑制」在界面上就与「设备没发」同形。
        self._record_event(source_ip, normalized, decision.reason,
                           decision.detail, switch_id=switch_id, meta=meta)
        # 链路类事件 → 请尽快采这一台（P4）。**只对 accepted 写请求**：
        # `suppressed_uplink` / `suppressed_recent_collect` / `suppressed_debounce`
        # 都不该再叠一次采集（§3.3 第 1–3 条）；写路径的 fail-close 在
        # `trap_probe.request` 里，失败只丢这一次加速。
        if (decision.accepted and switch_id is not None
                and tt.classify_trap(normalized.trap_oid or "")
                in ("link_down", "link_up")):
            trap_probe.request(self.client, switch_id, now=self.clock())
        if decision.accepted:
            self._remember(source_ip, normalized, switch_id, decision)
        return decision

    def _queue_state(self, now: float) -> tuple[int, int | None]:
        """探测队列深度与上限。开关关着时保持「0 / 不检查」。

        Redis 不可用时深度按 0（不触发 `suppressed_queue_full`），但写请求那一侧
        是 fail-close（`trap_probe.request`），所以不会出现「队列满了却还在写」。
        """
        if not trap_probe.enabled():
            self.queue_depth, self.queue_limit = 0, None
            return 0, None
        depth = trap_probe.depth(self.client, now=now)
        self.queue_depth = 0 if depth is None else depth
        try:
            from netpulse.stores import configured_workers

            self.queue_limit = max(1, int(configured_workers()))
        except Exception:  # noqa: BLE001 —— 读不到上限就不按队列满丢弃
            self.queue_limit = None
        return self.queue_depth, self.queue_limit

    def _port_name(self, switch_id, ifindex) -> str | None:
        """按 `(switch_id, ifIndex)` 从快照反查端口名。**只用来补空**。

        `getattr` + `callable` 而不是直接调用：单测与「只验接收」的场景会传最小快照，
        缺这个方法不该让整行事件丢掉（`_record_event` 的契约是「不抛」）。
        """
        lookup = getattr(self.snapshot, "port_name", None)
        if not callable(lookup):
            return None
        return lookup(switch_id, ifindex)

    def _record_event(self, source_ip, normalized, outcome, detail="", *,
                      switch_id=None, meta=None):
        """摊成一行塞进缓冲。**这里不碰库、不抛**——落库在 `flush_events()` 里。"""
        meta = meta or {}
        try:
            self.events.add(trap_events.build_row(
                received_at=datetime.fromtimestamp(self.clock(), timezone.utc),
                source_ip=source_ip,
                outcome=outcome,
                normalized=normalized,
                switch_id=switch_id,
                detail=detail,
                security_name=meta.get("security_name"),
                engine_id=meta.get("security_engine_id"),
                msg_id=meta.get("msg_id"),
                # 老固件（241.21 / `V100R006C05`）不发 `ifDescr`：设备能给的就只有
                # ifIndex，名字按端口台账补——否则界面上永远是「端口 —」。
                port_name_fallback=self._port_name(
                    switch_id, getattr(normalized, "ifindex", None)),
            ))
        except Exception:  # noqa: BLE001 —— 落库准备失败绝不许影响接收
            log.exception("构造 trap 事件行失败（接收与计数不受影响）")

    # —— 去抖时间戳（进程内，**不跨重启**） ——

    def _last_seen(self, source_ip: str, normalized) -> float | None:
        if normalized.ifindex is None:
            return None
        trap_type = tt.classify_trap(normalized.trap_oid or "")
        if trap_type is None:
            return None
        return self._seen.get(tt.debounce_key(source_ip, normalized.ifindex, trap_type))

    @staticmethod
    def _fault_key(source_ip: str, normalized) -> str:
        """故障去重键：**来源 + 实体名 + OID + 原因码**（§30.26）。

        为什么不用 ifIndex：故障报文里的 `entPhysicalName` 是 `GigabitEthernet0/0/2`
        这种名字，未必给得出 ifIndex。而同一台设备上两个口同时光衰必须各记一行，
        所以实体名不能省；取不到实体名时退化成 OID 级（仍按设备分开）。

        **原因码为什么必须入键**：`129.2.1.9` 是通用的 `hwEntityInvalid`，同一个
        OID 承载光功率、温度、电源等多种告警（V7 §30.24 认知 1）。只用前三项时，
        同一实体先报光功率、再报温度，第二条会被 30 分钟窗口合并成
        `suppressed_debounce`，而故障类抑制又不落行 ⇒ 一条真实硬件告警在系统里
        毫无痕迹。优先取设备给的 `probable_cause`（稳定的数值码，同码 = 同类故障），
        取不到才退回设备原文原因；两者都无时仍是原来的 OID 级退化，
        不会让重发变成「每 10 分钟一行」。
        """
        entity = getattr(normalized, "entity_name", None) or "-"
        cause = (getattr(normalized, "probable_cause", None)
                 or getattr(normalized, "reason_descr", None) or "-")
        return (f"{source_ip}|{entity}|"
                f"{getattr(normalized, 'trap_oid', None) or '-'}|{cause}")

    def _fault_seen_at(self, source_ip, normalized) -> float | None:
        """这条故障上一次落库的时刻；不是故障类就返回 None（不参与去重）。"""
        if tt.classify_trap(getattr(normalized, "trap_oid", "") or "") not in tt.FAULT_TYPES:
            return None
        return self._fault_seen.get(self._fault_key(source_ip, normalized))

    def _remember(self, source_ip, normalized, switch_id, decision):
        now = self.clock()
        trap_type = tt.classify_trap(normalized.trap_oid or "")
        if normalized.ifindex is not None and trap_type is not None:
            key = tt.debounce_key(source_ip, normalized.ifindex, trap_type)
            self._seen[key] = now
            # 没有清理会随设备数×端口数缓慢增长；本期按 4096 条截断（77 台 × 48 口已足够）。
            if len(self._seen) > 4096:
                for stale in sorted(self._seen, key=self._seen.get)[:1024]:
                    self._seen.pop(stale, None)

        if tt.classify_trap(normalized.trap_oid or "") in tt.FAULT_TYPES:
            # 记下「这条告警刚落过一行」，把设备每 10 分钟的重发合并成一条。
            # **只在 accepted 路径调用本方法**，所以被抑制的重发不会刷新时间戳——
            # 否则一直重发就永远只有第一行，反过来说「一直没恢复」也看不出来了。
            self._fault_seen[self._fault_key(source_ip, normalized)] = now
            if len(self._fault_seen) > 1024:
                for stale in sorted(self._fault_seen, key=self._fault_seen.get)[:256]:
                    self._fault_seen.pop(stale, None)

        # **时间串只有一个出口**（V7 §3240 的 T1/T5 纪律）：`db.iso()` 负责
        # aware→UTC→带 `Z`。这里原先自己拼时间串，是树里的第二份实现——
        # `test_utc_timestamps` 会在全量回归里抓到它（**连注释里的格式串也算**，
        # 所以这段说明里不能出现那个字面量）。
        iso_now = iso(datetime.fromtimestamp(now, timezone.utc))
        self.counters.mark_trap_time(iso_now)
        entry = {
            "received_at": iso_now,
            "source_ip": source_ip,
            "switch_id": switch_id,
            "trap_type": decision.detail,
            "trap_oid": normalized.trap_oid,
            "ifindex": normalized.ifindex,
            "if_descr": normalized.if_descr,
            # 故障类才有（§30.24）：设备原文的实体名与原因。链路事件的这两项是 None，
            # 与「设备没发」同形也没关系——事件表里 `event_type` 已经把两类分开了。
            "entity_name": getattr(normalized, "entity_name", None),
            "reason_descr": getattr(normalized, "reason_descr", None),
            # 这两个字段必须在：`admin=2` 是我们自己 shutdown，`admin=1+oper=2` 才是断链。
            "if_admin_status": normalized.if_admin_status,
            "if_oper_status": normalized.if_oper_status,
            "sys_uptime_ticks": normalized.sys_uptime,
            "device_side_suppression": tt.DEVICE_SIDE_SUPPRESSION,
        }
        trap_stats.recent_push(self.client, entry)

    # —— 统计 ——

    def stats(self) -> dict:
        snapshot = self.counters.snapshot()
        return {
            "listener": {
                "port": getattr(self, "port", None),
                "packets_seen": snapshot["packets_seen"],
                "decoded_ok": snapshot["decoded_ok"],
                "rejected": snapshot["rejected"],
                "reconcile": snapshot["reconcile"],
                "self_loop_guard": "degraded" if self.last_guard_degraded else "ok",
                "device_side_suppression": tt.DEVICE_SIDE_SUPPRESSION,
            },
            "counts": snapshot["counts"],
            "usm": trap_stats.usm_counters(self.snmp_engine),
            "registration": getattr(self, "registration", {}),
            # 落库缓冲的读数。`pending` 一直涨 = 库写不进去，**这不是「一切正常」**，
            # 所以它必须出现在同一个接口里，而不是只留在日志。
            "events": self.events.stats(),
            "recent": trap_stats.recent_read(self.client),
        }

    # —— 起停 ——

    def flush(self, session=None) -> dict:
        """把计数快照写 Redis + 落一行 `task_runs`。**每分钟一次，不是每包一次。**

        为什么必须落库：Redis 会被清、进程内存会丢，而「昨天到底有没有收到 trap」
        这个问题只能靠 `task_runs` 回答——与 §26.6 那条「排查数据为什么没滚上去
        就靠它」同一个理由。
        """
        snapshot = self.counters.snapshot()
        # 注册摘要跟着快照一起走：它是「77 台里注册上几台」的唯一外部读数，
        # 只留在 journald 里等于没有（2026-11-07 之前就是这样）。
        trap_stats.publish_counts(self.client, snapshot,
                                  registration=getattr(self, "registration", None))
        if session is not None:
            now = datetime.now(timezone.utc)
            try:
                trap_stats.record_ingest(
                    session,
                    {
                        "packets_seen": snapshot["packets_seen"],
                        "decoded_ok": snapshot["decoded_ok"],
                        "rejected": snapshot["rejected"],
                        "counts": snapshot["counts"],
                        "reconcile": snapshot["reconcile"],
                        "self_loop_guard": "degraded" if self.last_guard_degraded else "ok",
                    },
                    started_at=self._last_flush or now,
                    finished_at=now,
                )
            except Exception:  # noqa: BLE001 —— 落库失败不许拖垮接收
                log.exception("写 trap_ingest 汇总失败（接收不受影响）")
                try:
                    session.rollback()
                except Exception:  # noqa: BLE001
                    pass
        self._last_flush = datetime.now(timezone.utc)
        return snapshot

    async def run(self, port: int, *, host: str = "0.0.0.0",
                  session_factory=None,
                  publish_interval: float = PUBLISH_INTERVAL_SEC,
                  flush_interval: float = FLUSH_INTERVAL_SEC):
        """起监听并周期刷新。`session_factory` 每次 flush 新建会话——
        **不许长期持有一个会话**：达梦连接会被服务端踢掉，下一轮第一个包就失败。

        **两条时间轴分开**：快照每 10 秒写 Redis（接口要实时），
        `task_runs` 每 60 秒一行（写库要克制）。合成一条会让其中一个总要迁就另一个。
        """
        self.port = port
        self.session_factory = session_factory or self.session_factory
        self.start(port, host=host)
        self._last_flush = datetime.now(timezone.utc)
        # **启动即发布一次**（只写 Redis，不落 `task_runs`）。
        # 否则开盘那几秒里 `read_published()` 一直是 `None`，而 `None` 的语义是
        # 「listener 从未上报」——那会让「刚部署、正在跑」看起来和「进程没起」一样。
        # 不写 `task_runs` 是因为它记的是「这一分钟的汇总」，启动这一秒还不是一分钟。
        self.flush(None)

        loop = asyncio.get_running_loop()
        last_publish = loop.time()
        last_flush = loop.time()
        while True:
            await asyncio.sleep(1.0)
            now = loop.time()
            if now - last_publish >= publish_interval:
                trap_stats.publish_counts(self.client, self.counters.snapshot(),
                                          registration=getattr(self, "registration", None))
                last_publish = now
            # 事件落库**每秒一次**，与上面 10 秒的计数快照、下面 60 秒的 task_runs
            # 是三条互不隶属的时间轴：界面要「刚插的线马上出现」，写库要克制。
            await self.flush_events()
            if now - last_flush < flush_interval:
                continue
            last_flush = now
            session = None
            try:
                # §30.26：用实例上的工厂，不是形参。构造时注入、run() 不传参是
                # 合法启动形态（__init__ 已存到 self），原来这里取形参会得到 None
                # ⇒ 60 秒的 `task_runs` 汇总整段不落库，界面短期还看不出来。
                factory = self.session_factory
                session = factory() if factory else None
                self.flush(session)
            except Exception:  # noqa: BLE001
                log.exception("周期刷新失败")
            finally:
                if session is not None:
                    try:
                        session.close()
                    except Exception:  # noqa: BLE001
                        pass

    async def flush_events(self, max_batches: int = 10) -> int:
        """把缓冲里的事件写进库。返回本次写入行数。

        三条纪律：

        ① **上一次没写完就跳过这一次**（`_flushing`）：库慢时不是「多开几个任务并行写」，
           那会把连接池吃光并把慢升级成不可用。
        ② **一批失败就停手**，等下个 tick 重试——失败的那批已经放回队首，
           连续重打只会把库压得更死。
        ③ 单次最多 `max_batches` × `BATCH_LIMIT`（默认 500 条），防止一次长时间占住线程。
        """
        if self.session_factory is None or self._flushing:
            return 0
        self._flushing = True
        written = 0
        try:
            for _ in range(max(1, max_batches)):
                if self.events.pending() == 0:
                    break
                n = await asyncio.to_thread(
                    trap_events.flush_once, self.events, self.session_factory)
                written += n
                if n == 0:  # 写失败，别连打
                    break
        finally:
            self._flushing = False
        return written

    def start(self, port: int, *, host: str = "0.0.0.0"):
        """绑定并开始收。`host` 默认全网卡（trap 来自设备，不是本机）。"""
        self.port = port
        transport = CountingUdpTransport(
            on_datagram=lambda *_: self.counters.packet_seen())
        config.add_transport(
            self.snmp_engine, udp.DOMAIN_NAME,
            transport.open_server_mode((host, port)))
        # **源 IP 只能从这里拿**：`NotificationReceiver` 的回调签名里**没有传输地址**，
        # PySNMP 也不提供按 `stateReference` 回查的公开接口（`Cache` 只有 `pop_*`）。
        # 这不是我发明的钩子——`ntfrcv.py` 自己就是用 `observer.register_observer
        # ("rfc2576.processIncomingMsg")` 把 community 存下来给回调用的，同一个模式。
        self.snmp_engine.observer.register_observer(
            self._observe_transport,
            "rfc3412.prepareDataElements:unconfirmed",
            "rfc3412.prepareDataElements:confirmed",
        )
        ntfrcv.NotificationReceiver(self.snmp_engine, self._on_notification)
        return self

    def _observe_transport(self, _engine, _execpoint, variables, _ctx):
        """在 `prepareDataElements` 处抓下这一条报文的来源。

        `transportAddress` 是 `(ip, port)`；`securityEngineId` 顺便留一份，
        它是「这台设备的 engineID」——万一 IP 对不上（改过地址），
        还能靠它反查（本期不用，但不许丢，§7.6.9.7 的过滤规则要它）。
        """
        address = variables.get("transportAddress")
        self._pending = {
            "source_ip": address[0] if address else "",
            "security_engine_id": _as_text(variables.get("securityEngineId")),
            # 这两个只用于落库与排查：`security_name` 回答「是哪组凭据收下的」
            # （现场 77 台用了两组凭据，界面看不出是哪一组就无法归因），
            # `msg_id` 回答「有没有空洞」——`trap` 不等应答，丢了就是丢了（§7）。
            "security_name": _as_text(variables.get("securityName")),
            "msg_id": _as_int(variables.get("msgID")),
        }

    def _on_notification(self, _engine, _state, _ctx_eid, _ctx_name, varbinds, _ctx):
        """`NotificationReceiver` 回调。每个进入这里的包**恰好一次** `record()`。"""
        pending = getattr(self, "_pending", None) or {}
        # 取完就清：下一条若是 USM 被拒（不会有回调），这一份旧值不会被错用。
        self._pending = {}
        try:
            self.handle_varbinds(varbinds, pending.get("source_ip", ""), meta=pending)
        except Exception:  # noqa: BLE001
            # **这里不 `record()`**：`handle_varbinds` 内部已保证「进来就记一个结局」，
            # 若它自己抛出来而这里补一个假结局，对账第 2 条就永远不会红——
            # 那正是「有路径静默丢包」最舒服的藏身处。
            log.exception("处理通知失败（对账会因此不平，这是故意的）")


def build_engine() -> engine.SnmpEngine:
    """建引擎并装载 `vendor/mibs`（含子目录；未装载时 `prettyPrint()` 给 `iso.…`）。

    装载失败不许让进程起不来：`normalize()` 会把未翻译 OID 记成 `misconfigured_mibs`
    并丢弃，那**比进程退出更容易被发现**——但它必须计数，不能静默。
    """
    snmp_engine = engine.SnmpEngine()
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    mib_root = os.path.join(root, "vendor", "mibs")
    try:
        from pysnmp.smi import builder

        sources = []
        if os.path.isdir(mib_root):
            sources.append(builder.DirMibSource(mib_root))
            # `vendor/mibs/huawei/*` 是子目录，`DirMibSource` **不递归**，
            # 少加一层就会出现「MIB 文件在、符号名仍解析不出来」。
            for name in sorted(os.listdir(mib_root)):
                path = os.path.join(mib_root, name)
                if os.path.isdir(path):
                    sources.append(builder.DirMibSource(path))
        if not sources:
            log.warning("找不到 %s，未翻译 OID 会记 misconfigured_mibs", mib_root)
            return snmp_engine
        snmp_engine.get_mib_builder().add_mib_sources(*sources)
    except Exception:  # noqa: BLE001
        log.exception("装载 vendor/mibs 失败，未翻译 OID 会记 misconfigured_mibs")
    return snmp_engine


def main() -> int:  # pragma: no cover —— 进程入口，单测走 `TrapListener`
    from netpulse.logsetup import configure_root, install_utc_time

    install_utc_time()
    configure_root()

    if not enabled():
        log.info("%s 未开启（只认显式 =1），退出", ENABLED_ENV)
        return 0

    from netpulse.db import make_engine
    from netpulse.host_lock import redis_client
    from netpulse.main import load_master, load_password
    from netpulse.crypto import load_keys
    from sqlalchemy.orm import Session

    port = listen_port()
    snmp_engine = build_engine()
    client = redis_client()
    db_engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))

    with Session(db_engine) as session:
        snapshot = load_snapshot(session)
        rows = []
        from netpulse.models import CredentialProfile, Switch
        from sqlalchemy import select

        for switch in session.execute(
                select(Switch).where(Switch.is_active == True)).scalars():  # noqa: E712
            profile = (session.get(CredentialProfile, switch.snmp_profile_id)
                       if switch.snmp_profile_id else None)
            rows.append(trap_usm.snmp_credential(switch, profile, keys))

    registrations, skips = trap_usm.plan_registrations(rows)
    result = trap_usm.register_all(snmp_engine, registrations)
    summary = trap_usm.describe(registrations, skips)
    log.info("USM 注册：%s；跳过：%s；失败：%d",
             summary["registered"], summary["skipped"], result.failed_count)
    for registration, reason in result.failed:
        log.warning("注册失败 switch=%s scope=%s：%s",
                    registration.switch_id, registration.scope, reason)

    listener = TrapListener(snmp_engine, client=client, snapshot=snapshot)
    listener.registration = summary
    log.info("trap listener 监听 UDP/%s", port)
    asyncio.run(listener.run(
        port,
        session_factory=lambda: Session(db_engine),
    ))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
