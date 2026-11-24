"""一轮成功结算的落库。**只落「结算已经决定的事」，不做任何判断。**

## 分工：编排、判定、落库是三层，不是一层

    collect_round   时间顺序（谁在什么时候成功 / 失败 / 熔断）
    settlement      判定（miss_rounds / 状态 / mac_flap / suspect_cascade）
    **本模块**      落库（把判定结果写进达梦）

**本模块不重算任何一条规则。** 每出现一次「这里再判一次」，两处就会走散；
走散之后现象是「界面上的 MAC 数与是否标记级联对不上」这类**不报错**的矛盾。
所以计数走 `settlement.port_mac_counts`、级联走 `outcome.settled.cascade`，
这里只负责 `UPDATE`。

## 落库时**必须遵守**的五条（AGENTS.md 的不可回退约束）

1. **`miss_rounds` 只在成功轮更新。** 本模块拿到的 `outcome.settled.rows` 已经是
   按 `success_ids` 判过的；这里**只是把它写回去**。设备失败那一轮它原样不动。
2. **`last_collect_time` 只按 `success` 刷新**（`settlement.touch_last_collect`）。
   刷新了它，`2 × P` 的采集健康度就判错，界面会误报设备失联。
3. **`suspect_cascade` 每轮重算，小于或等于阈值必须清除**——标记不是粘住的。
   「上一轮标过就永远标着」会让那个端口**永久禁止自动阻断**（§5.4 第 2 条）。
4. **端口下发的变更不回写 `switch_ports` 配置列。** 本模块只写 `mac_count` 与
   `suspect_cascade` 这两个**判定结果**列；`admin_status` / `access_vlan` /
   `allowed_vlans` 等是设备侧真相，由**接口表轮询**回写（那条链路还没写）。
5. **白名单判定以联查为准，不以 `device_ledger.is_authorized` 缓存为准**（V7 §5.2 末）。
   所以 `is_authorized` 这一列本模块**照写**，但它只是缓存——
   读的时候不许拿它当判据。

## 明确**不做**的事，写在这里免得后来人以为漏了

- **本模块不创建 `switch_ports` 行。** 新建端口在 `apply_side_columns`，角色固定 `unknown`。
  `unknown` 永不阻断。不要在结算落库时为了能阻断而改角色。
- **不写 `device_ledger` 的 ip / hostname / vendor_oui / device_type /
  department / owner。** 那些由 IP 采集通道与人工维护，采集轮询覆盖它们会互相覆盖。
- **不投递 `enforce`。** 自动阻断晚于结算（AGENTS.md），投递是 worker 的下一步。
- **不写 `audit_logs`。** 审计是人工动作的追溯；采集的结果留三处：
  `detection_events`、`device_ledger`（含 `miss_rounds`）、`switches.last_collect_time`。
- **不做端口/交换机级白名单绑定（`bind_type != 'global'`）。** 一期只有全局白名单，
  §5.3 的 `binding_violation` 与其告警尚未落地；`effective_authorized_macs` 只认
  `bind_type='global'`，**并把非 global 的条数原样返回**（`bound_skipped`），
  好让调用方知道「有 N 条绑定白名单没被认」，而不是静默当它们不存在。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from netpulse.models import (
    DetectionEvent,
    DeviceLedger,
    DeviceLocationHistory,
    Switch,
    SwitchPort,
    Whitelist,
    WhitelistBinding,
)
from netpulse.settlement import (
    LedgerRow,
    PortState,
    Sighting,
    port_mac_counts,
    terminal_places,
    touch_last_collect,
)

# role 兜底值。**与 §5.2 护栏一致**：unknown 永不阻断、降级 alert。
ROLE_UNKNOWN = "unknown"

#: 「物理上没有接入位置」的两类原因（`settlement` 的 `place is None` 分支产出）。
#: **P2 / P3 共用这一份**：`persist_switch` 不写、`persist_decision_events` 在显式开关下
#: 也不写同一批（2026-11-24 告警噪声治理）。判据必须与 `settlement` 的产出串逐字一致——
#: 那边改字，这边就静默失效（不报错，只是噪声回来了）。
UNPLACED_REASONS = ("uplink_only", "multi_port_same_switch")


@dataclass
class RoundInputs:
    """结算要用的库内输入。**一次性取出，本轮不再查第二次。**"""

    ledger: list[LedgerRow] = field(default_factory=list)
    ports: list[PortState] = field(default_factory=list)
    authorized: set[str] = field(default_factory=set)
    bound_skipped: int = 0
    bindings: list[dict] = field(default_factory=list)


@dataclass
class PortView:
    """`switch_ports` 的只读投影。role 与 port_name **不在 SNMP 那侧**。

    `mac_count_threshold` 必须一起带出来：**§5.4 第 1 条说端口阈值优先于全局默认**，
    建 `PortState` 时漏掉它就会一律用 5——「办公区设为 3」这种配置会静默失效。
    """

    switch_id: int
    port_ifindex: int
    port_name: str | None
    role: str
    mac_count_threshold: int = 5
    enforce_suppressed: bool = False
    suspect_cascade: bool = False
    #: 旁路列回写的运行态，**只用于判断阻断效果是否还在**（§5.2 第 5 条）。
    admin_status: str | None = None
    #: 链路列，来自人工配置备份 / 配置解析，不由采集回写（§5.1 的端口类型护栏靠它）。
    access_vlan: int | None = None
    #: 链路类型与 trunk 放行集合。判定层用它们**排除被误标成 `user` 的 trunk**
    #: （`enforce_plan._is_access_port`）。**`None` 不等于 trunk**——VRP 上没写
    #: `port link-type` 的口就是 access，把它一律拒绝会误伤 917 个 NULL 端口。
    link_type: str | None = None
    allowed_vlans: str | None = None
    #: 实时 PVID（2026-11-19，P3）。`block_effect` 判 isolate 是否还在生效只认它；
    #: `access_vlan` 是配置备份值、隔离下发后不回写，不能用。
    pvid: int | None = None
    pvid_observed_at: datetime | None = None


@dataclass
class PersistSummary:
    ledger_inserted: int = 0
    ledger_updated: int = 0
    events: int = 0
    ports_touched: int = 0
    cascade_cleared: int = 0
    cascade_marked: int = 0
    last_collect_refreshed: int = 0
    unknown_ports: int = 0


# --------------------------------------------------------------------------- 读取
def collect_targets(session: Session) -> list[Switch]:
    """本轮该采的设备：**`vendor=huawei`、`is_active`、未人工停采**。

    这是 barrier 的分母口径（AGENTS.md / V7 §10.1）。**不要在这里按 `mac_source`
    过滤**：`unknown` 与 `cli` 的设备属于「还不采」，它们在 `run_round` 里记
    `drop`，由 worker 决定要不要排除——**过滤掉会让分母与实际投递的不一致**。

    `collect_paused` 是**唯一**的跨轮开关，且只能人工设置（§26.4）。停采的台
    不进分母、不投递、`miss_rounds` 不增不减。列可能为 NULL（016 加列不回填，
    NULL 与 0 同义），所以用 `== False OR IS NULL` 而不是 `!= True`——
    后者在 SQL 三值逻辑下会把 NULL 行整个漏掉，**表现为「停采开关一加，
    存量设备全不采了」**。
    """
    return list(session.scalars(
        select(Switch)
        .where(Switch.vendor == "huawei", Switch.is_active == True,  # noqa: E712
               or_(Switch.collect_paused == False,  # noqa: E712
                   Switch.collect_paused.is_(None)))
        .order_by(Switch.id)))


def load_ports(session: Session, switch_ids: list[int]) -> list[PortView]:
    if not switch_ids:
        return []
    return [PortView(switch_id=row.switch_id, port_ifindex=row.port_ifindex,
                     port_name=row.port_name, role=row.role or ROLE_UNKNOWN,
                     mac_count_threshold=row.mac_count_threshold
                     if row.mac_count_threshold is not None else 5,
                     enforce_suppressed=bool(row.enforce_suppressed),
                     suspect_cascade=bool(row.suspect_cascade),
                     admin_status=row.admin_status,
                     access_vlan=row.access_vlan,
                     link_type=row.link_type,
                     allowed_vlans=row.allowed_vlans,
                     pvid=row.pvid,
                     pvid_observed_at=row.pvid_observed_at)
            for row in session.scalars(
                select(SwitchPort).where(SwitchPort.switch_id.in_(switch_ids))
                .order_by(SwitchPort.switch_id, SwitchPort.port_ifindex))]


def effective_authorized_macs(session: Session, *, now: datetime) -> set[str]:
    """本轮**有效**的白名单 MAC 集合（只含 `bind_type='global'`）。

    `status='active'` **且**（`valid_to` 为空或尚未到期）——见 V7 §5.2 末那句：
    「白名单 `valid_to` 已过或 `status != active` 时，该 MAC 视为未授权」。

    **判定在库里做，不在 Python 里比字符串**——`valid_to` 的比较交给达梦。
    `valid_to` 用 `is_(None)` 而不是 `== None`：前者生成 `IS NULL`，后者靠 SQLAlchemy
    的等价改写，**生成的 SQL 不同就意味着这条判据的写法本身也要单独验**。
    ⚠ 但 `is_()` 不能用来比布尔：达梦那边 `DMBoolean` 只重写了 `bind_processor`、
    没重写 `literal_processor`，`is_(True)` 会生成 `= true` 而报 `[CODE:-2007]`，
    布尔一律写 `== True`（AGENTS.md 记着这条坑）。
    """
    rows = session.execute(
        select(Whitelist.mac_address).where(
            Whitelist.status == "active",
            Whitelist.bind_type == "global",
            Whitelist.valid_to.is_(None) | (Whitelist.valid_to > now),
        )).all()
    return {row[0] for row in rows}


def count_non_global_bindings(session: Session, *, now: datetime) -> int:
    """有效但**非 global** 的绑定白名单条数。

    非 global 的条数仍然报出来。端口不符的告警在 `binding_rules`，不在这里静默丢掉。
    """
    return int(session.scalar(
        select(func.count()).select_from(Whitelist).where(
            Whitelist.status == "active",
            Whitelist.bind_type != "global",
            Whitelist.valid_to.is_(None) | (Whitelist.valid_to > now),
        )) or 0)


def load_port_bindings(session: Session, *, now: datetime) -> list[dict]:
    """有效的端口绑定。global 白名单不在这里。"""
    rows = session.execute(
        select(Whitelist.mac_address, WhitelistBinding.switch_id, WhitelistBinding.port_ifindex)
        .join(WhitelistBinding, WhitelistBinding.whitelist_id == Whitelist.id)
        .where(
            Whitelist.status == "active",
            Whitelist.bind_type == "port",
            Whitelist.valid_to.is_(None) | (Whitelist.valid_to > now),
        )
    ).all()
    return [{"mac": row[0], "switch_id": row[1], "port_ifindex": row[2]} for row in rows]


def load_inputs(session: Session, switch_ids: list[int], *, now: datetime) -> RoundInputs:
    """把一轮结算需要的库内输入一次取齐。"""
    ledger = [LedgerRow(mac=row.mac_address, miss_rounds=row.miss_rounds or 0,
                        status=row.status or "online",
                        current_switch_id=row.current_switch_id,
                        current_port_ifindex=row.current_port_ifindex,
                        current_port_name=row.current_port_name)
              for row in session.scalars(select(DeviceLedger))]
    ports = [PortState(switch_id=view.switch_id, port_ifindex=view.port_ifindex,
                       role=view.role, port_name=view.port_name,
                       mac_count_threshold=view.mac_count_threshold,
                       enforce_suppressed=view.enforce_suppressed,
                       suspect_cascade=view.suspect_cascade,
                       # ★ 这两列必须带过去：`enforce_plan.is_access_port` 靠它们
                       # 排除 trunk / hybrid。漏掉的后果不是报错，是**护栏静默失效**
                       # （`None` 被当成 access，真 trunk 口照样进阻断候选）。
                       # 2026-10-28 实测：修复前 `load_ports` 有 `link_type='trunk'`，
                       # 到这里变成 `None`，`is_access_port` 返回 True。
                       link_type=view.link_type,
                       allowed_vlans=view.allowed_vlans,
                       # B3-3：整轮路径也要把阻断效果判据带过来（与逐设备路径同判据）。
                       admin_status=view.admin_status,
                       access_vlan=view.access_vlan,
                       pvid=view.pvid,
                       pvid_observed_at=view.pvid_observed_at)
             for view in load_ports(session, switch_ids)]
    return RoundInputs(ledger=ledger, ports=ports,
                       authorized=effective_authorized_macs(session, now=now),
                       bound_skipped=count_non_global_bindings(session, now=now),
                       bindings=load_port_bindings(session, now=now))


def bind_sightings(rows: list[dict], port_views: list[PortView]):
    """`walk` 的原始行 + `switch_ports` 投影 -> `(list[Sighting], unknown_port_count)`。

    **端口没登记过的不丢弃，记 `role='unknown'` 并计数。**
    丢弃的后果是那条 MAC 从表里消失，§4.5 会把它当成终端离线；
    而 `unknown` 端口本来就永不阻断（护栏），保留它没有阻断风险。
    """
    index = {(view.switch_id, view.port_ifindex): view for view in port_views}
    out: list[Sighting] = []
    unknown = 0
    for row in rows:
        key = (row.get("switch_id"), row.get("port_ifindex"))
        view = index.get(key)
        if view is None:
            unknown += 1
            role, name = ROLE_UNKNOWN, None
        else:
            role, name = view.role, view.port_name
        out.append(Sighting(switch_id=key[0], port_ifindex=key[1],
                            port_name=name, role=role, mac=row["mac"]))
    return out, unknown


# --------------------------------------------------------------------------- 落库
def persist_round(session: Session, outcome, *, now: datetime,
                  authorized: set[str] | None = None,
                  port_views: list[PortView] | None = None) -> PersistSummary:
    """把一轮结算结果写进库。**必须在 `run_round` 返回且 `settled` 非 None 之后调用。**

    `outcome.settled is None` 表示 barrier 没收齐（`RoundBusy` 或有任务没回音），
    这时**一个字都不写**——半轮落库会让台账出现「一半更新一半没更新」，
    下一轮再结算时基线就是错的。
    """
    settled = outcome.settled
    if settled is None:
        return PersistSummary()
    success_ids = outcome.success_ids
    summary = PersistSummary()

    seen_macs = {item.mac for item in outcome.sightings if item.switch_id in success_ids}
    authorized = authorized if authorized is not None else set()

    # ---- device_ledger
    existing = {row.mac_address: row for row in session.scalars(select(DeviceLedger))}
    for mac, row in settled.rows.items():
        target = existing.get(mac)
        if target is None:
            target = DeviceLedger(mac_address=mac)
            session.add(target)
            existing[mac] = target
            summary.ledger_inserted += 1
        else:
            summary.ledger_updated += 1
        target.miss_rounds = row.miss_rounds
        target.status = row.status
        # **归属只在本轮真的看到了它、且 settle 判出了归属时才写。**
        # mac_flap 的行 current_switch_id 是 None——那是刻意的「无归属」，
        # 拿 sightings 里的某一处去补回归属，等于把抖动写成了「确定在 X 端口」。
        if row.current_switch_id is not None:
            target.current_switch_id = row.current_switch_id
            target.current_port_ifindex = row.current_port_ifindex
            target.current_port_name = row.current_port_name
        elif getattr(row, "location_cleared", False):
            # **清空要单独走这一支**（2026-10-26，W3-4）：上面那支把「None」理解成
            # 「这轮不知道在哪，别动旧值」（mac_flap 的语义），所以清空没法靠 None 表达。
            # 走到这里说明 settle 判定「那个位置的口不是终端口（干道/上联/管理口）」，
            # 旧值必须抹掉，否则它会像 2895 那样永远停在一台汇聚交换机上。
            target.current_switch_id = None
            target.current_port_ifindex = None
            target.current_port_name = None
        target.is_authorized = mac in authorized
        if target.first_seen is None:
            target.first_seen = now
        if mac in seen_macs:
            target.last_seen = now

    # ---- detection_events
    for event in settled.events:
        if event.get("event_type") not in ("unauthorized", "mac_flap"):
            continue                      # 其余事件（skipped_* 等）由阻断投递侧产生
        # 与 `persist_switch` 同口径（2026-11-24 P2）：无位置的那两类不落库。
        # 这是整轮版、**已无生产调用**（仅 `test_dm` 连库用例引用），同步改是为了
        # 防止将来复用回潮。注意这一版不写 `detail`，但事件 dict 里 `reason` 键是有的。
        if (event.get("event_type") == "unauthorized"
                and event.get("switch_id") is None
                and event.get("reason") in UNPLACED_REASONS):
            continue
        session.add(DetectionEvent(
            event_type=event["event_type"],
            mac_address=event.get("mac"),
            switch_id=event.get("switch_id"),
            port_ifindex=event.get("port_ifindex"),
            port_name=event.get("port_name"),
            port_role=event.get("port_role"),
            source_channel="collect",
            severity="warning",
            created_at=now))
        summary.events += 1
    for entry in settled.history:
        # `located` 先算一次：offline 事件与紧随其后的 DeviceLocationHistory 必须
        # **用同一组表达式**取位置（2026-11-24 告警页字段链路 P2）。任何一侧改动
        # 取值来源，都会让事件表与位置历史表对同一次掉线各说一套。
        # `disappear` 的 entry 本身不带位置（settlement 只 append `mac`），所以这里
        # 实际走 `located.current_*`——语义是**最后已知位置**，不是掉线时刻实测；
        # 台账被 `unlocated` 自愈清空后为 NULL，**如实写 NULL 不猜**。
        located = settled.rows.get(entry.get("mac"))
        if entry.get("change_type") == "disappear":
            session.add(DetectionEvent(
                event_type="offline", mac_address=entry.get("mac"),
                switch_id=entry.get("switch_id", None if located is None else located.current_switch_id),
                port_ifindex=entry.get("port_ifindex", None if located is None else located.current_port_ifindex),
                port_name=entry.get("port_name", None if located is None else located.current_port_name),
                source_channel="collect", severity="info", created_at=now))
            summary.events += 1
        session.add(DeviceLocationHistory(
            mac_address=entry.get("mac"),
            switch_id=entry.get("switch_id", None if located is None else located.current_switch_id),
            port_ifindex=entry.get("port_ifindex", None if located is None else located.current_port_ifindex),
            port_name=entry.get("port_name", None if located is None else located.current_port_name),
            ip_address=None if located is None else getattr(located, "ip_address", None),
            change_type=entry.get("change_type"),
            changed_at=now,
        ))

    # ---- switch_ports：只写 mac_count 与 suspect_cascade
    counts = port_mac_counts(outcome.sightings, success_ids)
    cascade = settled.cascade
    for view in (port_views or []):
        if view.switch_id not in success_ids:
            continue                       # **失败的设备端口一律不碰**
        port = session.scalars(
            select(SwitchPort)
            .where(SwitchPort.switch_id == view.switch_id,
                   SwitchPort.port_ifindex == view.port_ifindex)).one_or_none()
        if port is None:
            continue
        key = (view.switch_id, view.port_ifindex)
        port.mac_count = counts.get(key, 0)
        want = cascade.get(key, False)
        if want and not port.suspect_cascade:
            summary.cascade_marked += 1
        elif port.suspect_cascade and not want:
            summary.cascade_cleared += 1
        port.suspect_cascade = want
        summary.ports_touched += 1

    # ---- switches.last_collect_time：只按 success
    for switch_id in sorted(touch_last_collect(outcome.terminals)):
        switch = session.get(Switch, switch_id)
        if switch is not None:
            switch.last_collect_time = now
            summary.last_collect_refreshed += 1

    session.flush()
    return summary


def persist_decision_events(session: Session, events: list[dict], *, now: datetime,
                            suppress_located_unplaced: bool = False) -> int:
    """把判定结果写成 `detection_events`。不写 `block_records`，也不写快照。

    `enqueue` 在 `ENFORCE_MODE=off` 时记成 `enforce_held`（已判定、未投递）；
    投递模式下由 `enforce_service.outcome_events` 写 `enforce_sent` / `enforce_failed`。

    ## `suppress_located_unplaced`（2026-11-24 告警噪声治理 P3，**默认关**）

    为真时，**台账已经定位在别台**的 MAC 不再写「无位置 + 那两类原因」的行：
    这类 MAC 在别的交换机的上联口被看到，是二层正常传播，不是未授权接入——
    它自己的接入位置台账里明明白白，这条无位置的告警不提供任何可处置信息。
    实测可降 27.7% 的无位置行。

    **为什么是显式开关而不是无条件过滤**：本函数有 4 处生产调用
    （`collect_worker` 的 `poll_switch` 主路径 / `outcome_events` / `extra`，
    以及 `celery_app.enforce_round_task`），各处的输入类型不同；
    无条件过滤会隐式牵动全部调用点，而且新调用点会被意外卷入。默认关 +
    只让周期采集主路径传 `True`，影响面是可枚举的。

    判据三条缺一不可：开关为真 + `switch_id is None` + `event_type` 是那两类。
    用 `in located_macs`（集合）而不是 `located.get(...)` 真值判断：
    `current_switch_id = 0` 是合法值，真值判断会漏判。
    """
    located_macs: set[str] = set()
    if suppress_located_unplaced:
        # 下面要把 events 走**两遍**（先收无位置的 MAC、再逐条写）。调用点现在传的都是 list，
        # 但原实现只走一遍、生成器也能用——先物化，免得将来有人传生成器时静默丢行。
        events = list(events)
        # 一次批量只读查询就够：先收「这批里无位置的 MAC」，再查台账有没有位置。
        homeless = {event.get("mac") for event in events
                    if event.get("mac")
                    and event.get("switch_id") is None
                    and event.get("event_type") in UNPLACED_REASONS}
        if homeless:
            located_macs = {
                mac for mac, in session.execute(
                    select(DeviceLedger.mac_address).where(
                        DeviceLedger.mac_address.in_(sorted(homeless)),
                        DeviceLedger.current_switch_id.is_not(None)))
            }
    written = 0
    for event in events:
        if (suppress_located_unplaced
                and event.get("switch_id") is None
                and event.get("event_type") in UNPLACED_REASONS
                and event.get("mac") in located_macs):
            continue
        session.add(DetectionEvent(
            event_type=event["event_type"],
            mac_address=event.get("mac"),
            switch_id=event.get("switch_id"),
            port_ifindex=event.get("port_ifindex"),
            port_name=event.get("port_name"),
            port_role=event.get("port_role"),
            source_channel="collect",
            severity=event.get("severity") or "warning",
            detail=event.get("detail"),
            created_at=now,
        ))
        written += 1
    session.flush()
    return written

# ---- 逐设备轮询（2026-11-03）：按台加载与落库 --------------------------------
#
# 原来的 `load_inputs` / `persist_round` 都是"整轮"口径：读全部台账、读全部端口、
# 回写所有行。逐设备下那样做是 O(N²)，而且两台并发会把彼此刚写的 `miss_rounds`
# 覆盖掉。所以这里只取"这一台当前归属的行 + 本次看到的 MAC 行"。


def ledger_for_switch(session: Session, switch_id: int,
                      macs: set[str] | None = None) -> list[LedgerRow]:
    """取这一台结算需要的台账行（**不加锁**，仅用于预读/测试）。"""
    wanted = set(macs or ())
    stmt = select(DeviceLedger).where(
        or_(DeviceLedger.current_switch_id == switch_id,
            DeviceLedger.mac_address.in_(sorted(wanted)) if wanted else False))
    return [LedgerRow(mac=row.mac_address, miss_rounds=row.miss_rounds or 0,
                      status=row.status or "online",
                      current_switch_id=row.current_switch_id,
                      current_port_ifindex=row.current_port_ifindex,
                      current_port_name=row.current_port_name)
            for row in session.scalars(stmt.order_by(DeviceLedger.mac_address))]


def ledger_rows_locked(session: Session, switch_id: int,
                       macs: set[str]) -> dict[str, DeviceLedger]:
    """锁住这一台的行与本次 sighting 的 MAC 行（按 `mac_address` 排序防死锁）。"""
    cond = DeviceLedger.current_switch_id == switch_id
    if macs:
        cond = or_(cond, DeviceLedger.mac_address.in_(sorted(macs)))
    rows = session.scalars(
        select(DeviceLedger).where(cond)
        .order_by(DeviceLedger.mac_address).with_for_update()).all()
    return {row.mac_address: row for row in rows}


class LedgerRace(Exception):
    """并发插入同一 MAC 撞了 `mac_address UNIQUE`。由调用方回滚、下一跳重试。"""


def persist_switch(
    session: Session,
    switch_id: int,
    settled,
    *,
    sightings: list[Sighting],
    terminal: str,
    token: str,
    now: datetime,
    port_views: list[PortState] | None = None,
    authorized: set[str] | None = None,
    event_filter=None,
    probe: bool = False,
) -> dict:
    """把**这一台**的结算结果落库。单事务；`token` 是幂等栅栏。

    栅栏：`switches.last_poll_token` 只接受"比上次新"的一次。同一 token 重试、
    或者任务被重复投递，第二次 `UPDATE` 命中 0 行 → 直接返回 `applied=False`，
    **不会把 `miss_rounds` 推进两次**（那会把在线终端误判离线）。

    `event_filter`（2026-11-04，任务 3）：`(events) -> (保留的 events, 被去重的条数)`，
    **只在栅栏判过之后**才调用。这个位置不是随手放的：去重占键如果早于栅栏，
    一次重复投递就会白吃掉这一小时的那条告警。不传就是不去重（整轮路径与测试夹具）。

    `probe=True`（2026-11-19 P4）：写 token、写台账与事件，但**不推进 `poll_seq`、
    不刷新 `last_collect_time`**——trap 探测只加速发现，不是一次周期采集。
    """
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError

    authorized = authorized or set()
    summary = {"applied": False, "ledger_inserted": 0, "ledger_updated": 0,
               "events": 0, "history": 0, "ports_touched": 0,
               "last_collect_refreshed": 0, "ignored_non_terminal": 0,
               "events_deduped": 0}

    values = {"last_poll_token": token}
    if not probe:
        # 探测与周期轮共用同一套单调 token 栅栏，但**不推进 `poll_seq`**：
        # 那一列是 T/负载降频与 P5 扫描计数的种子，被插拔推着走会让节奏失真。
        values["poll_seq"] = func.coalesce(Switch.poll_seq, 0) + 1
    fence = session.execute(
        update(Switch)
        # 2026-11-05 B3-2（H-02）：**单调比较**，不是 `!=`。token 现在是
        # 「13 位毫秒 epoch + 随机后缀」（`collect_schedule.claim`），可字典序比较；
        # 旧 token（被 reap 的慢任务）后到时 `last_poll_token < token` 为假，
        # 直接挡在栅栏外，不会把 `miss_rounds` / `poll_seq` 推进两次。
        # **例外：格式不一致的旧值不能参与字典序比较**（2026-11-20）。
        # 11-05 之前 token 是 `uuid4().hex`（32 位十六进制），`'f'`/`'9'`/`'6'`
        # 开头的旧串恒大于新的 `'1'` 开头毫秒前缀 → 全网 73 台从 11-05 起
        # 每轮 `applied=False`，台账与 `poll_seq` 停了 15 天（检测靠内存仍出事件，
        # 所以现象是静默的）。按长度识别旧格式，等价于「这台还没有可信 token」；
        # 写一次新 token 之后仍按 `<` 单调比较，**不放开同一/更旧 token 的重试**。
        .where(Switch.id == switch_id,
               or_(Switch.last_poll_token.is_(None),
                   Switch.last_poll_token < token,
                   func.length(Switch.last_poll_token) != len(token)))
        .values(**values))
    if fence.rowcount == 0:
        return summary
    summary["applied"] = True

    seen = {item.mac for item in sightings if item.switch_id == switch_id}
    # 任务 1（2026-11-04）：**锁集合只取「本台有终端位置」的 MAC**。
    # `ledger_rows_locked` 的另一支（`current_switch_id == 本台`）照旧在，所以
    # 「原本定位在本台、这一轮只在干道/上联被看到」的行**仍然会被读到并复位
    # `miss_rounds`**——那是 P0-1 的硬判据，漏了它三轮就把在线终端写成离线。
    # 收窄的意义在跨台：一个干道 MAC 被 5 台同时看到时，从前 5 台每轮都对**同一行**
    # 取 `FOR UPDATE`（实测非终端口承载 96.6% 的 MAC 数），现在只有位置那台碰它。
    seen_terminal = {item.mac for item in terminal_places(
        [item for item in sightings if item.switch_id == switch_id])}
    # **锁集合以「结算打算写的行」为准**，不是以「sighting」为准。
    # 两处调用点（另一处在 `collect_worker.poll_switch` 的预读）一旦谓词不一致，
    # 少锁的那一侧会走进 `target is None → session.add(新行)` 的分支，
    # 撞上 `mac_address UNIQUE` 抛 `LedgerRace`，**整台这一轮白跑**。
    # 用并集把这扇门焊死：结算要写的行一定被锁住，锁的行数由预读的宽度决定。
    to_write = {mac for mac, row in settled.rows.items()
                if not getattr(row, "not_a_place", False)}
    locked = ledger_rows_locked(session, switch_id, seen_terminal | to_write)
    summary["ignored_non_terminal"] = int(getattr(settled, "ignored_non_terminal", 0) or 0)

    for mac, row in settled.rows.items():
        if getattr(row, "not_a_place", False):
            # 本轮看到了、但不该写（见 `settle_switch` 任务 1 那一段）。
            # **不是**「本轮没看到」：那种行要走下面的缺席结算，两件事不许混。
            continue
        target = locked.get(mac)
        if target is None:
            target = DeviceLedger(mac_address=mac)
            session.add(target)
            locked[mac] = target
            summary["ledger_inserted"] += 1
        else:
            summary["ledger_updated"] += 1
        target.miss_rounds = row.miss_rounds
        target.status = row.status
        if row.current_switch_id is not None:
            target.current_switch_id = row.current_switch_id
            target.current_port_ifindex = row.current_port_ifindex
            target.current_port_name = row.current_port_name
        elif getattr(row, "location_cleared", False):
            target.current_switch_id = None
            target.current_port_ifindex = None
            target.current_port_name = None
        target.is_authorized = mac in authorized
        if target.first_seen is None:
            target.first_seen = now
        if mac in seen:
            target.last_seen = now

    settle_events = settled.events
    if event_filter is not None:
        settle_events, deduped = event_filter(list(settled.events))
        summary["events_deduped"] = int(deduped)
    for event in settle_events:
        if event.get("event_type") not in ("unauthorized", "mac_flap"):
            continue
        # P2（2026-11-24）：无位置、且原因是那两类的行**不再由 settle 侧写**。
        # 同一个未授权 MAC 的这件事，判定侧 `decision_events` 会写一行 `event_type=reason`
        # 的行（字段逐项相同，只有 `event_type` 不同），settle 侧这一行纯属第二份副本。
        # **只改落库、不改 `settled.events` 输入**：判定链（阻断时机 / 单台配额 / 护栏复核）
        # 拿的仍是全量，见 `collect_worker` 里 `persist_switch` 调用前的注释。
        # 被 `event_filter` 占过的键照样留着（`deduped_settle` 语义不变），
        # 不为省键把跳过提前到占键之前——那会让「回滚重报」失去依据。
        # **判据带 `event_type == "unauthorized"`**：`mac_flap` 现在不带 `reason`，
        # 但那是 `settlement` 的实现细节，不是本模块可以依赖的约定——
        # 少写一个条件，将来 `mac_flap` 一旦带上 `reason` 就会静默丢掉抖动告警。
        if (event.get("event_type") == "unauthorized"
                and event.get("switch_id") is None
                and event.get("reason") in UNPLACED_REASONS):
            continue
        session.add(DetectionEvent(
            event_type=event["event_type"], mac_address=event.get("mac"),
            switch_id=event.get("switch_id"), port_ifindex=event.get("port_ifindex"),
            port_name=event.get("port_name"), port_role=event.get("port_role"),
            source_channel="collect", severity="warning", created_at=now,
            # `reason` 以前不落库，导致历史行只能用「`switch_id IS NULL`」反推
            # 「这是 uplink_only / multi_port_same_switch」（本次归因就这么推的）。
            # 补上这一列之后，按 `event_type` + `detail` 就能直接分组（2026-11-04）。
            detail=event.get("reason")))
        summary["events"] += 1

    for entry in settled.history:
        # 与 `persist_round` 同口径（2026-11-24 P2）：先算 `located`，offline 事件
        # 与 DeviceLocationHistory 用**同一组表达式**——逐设备轮询是唯一生产路径，
        # 漏了这一处等于整批没生效。
        located = settled.rows.get(entry.get("mac"))
        if entry.get("change_type") == "disappear":
            session.add(DetectionEvent(
                event_type="offline", mac_address=entry.get("mac"),
                switch_id=entry.get("switch_id", None if located is None else located.current_switch_id),
                port_ifindex=entry.get("port_ifindex", None if located is None else located.current_port_ifindex),
                port_name=entry.get("port_name", None if located is None else located.current_port_name),
                source_channel="collect", severity="info", created_at=now))
            summary["events"] += 1
        session.add(DeviceLocationHistory(
            mac_address=entry.get("mac"),
            switch_id=entry.get("switch_id", None if located is None else located.current_switch_id),
            port_ifindex=entry.get("port_ifindex", None if located is None else located.current_port_ifindex),
            port_name=entry.get("port_name", None if located is None else located.current_port_name),
            change_type=entry.get("change_type"), changed_at=now))
        summary["history"] += 1

    counts = port_mac_counts(sightings, {switch_id})
    views_for_switch = [v for v in (port_views or []) if v.switch_id == switch_id]
    # 一次批查端口，建 `port_ifindex -> port` 字典（§30.28 D4）：原来每个 view
    # 一条 `select(...).one_or_none()`，端口视图多时是 N+1。
    view_ifindices = [v.port_ifindex for v in views_for_switch]
    ports_by_ifindex = {
        port.port_ifindex: port
        for port in session.scalars(select(SwitchPort).where(
            SwitchPort.switch_id == switch_id,
            SwitchPort.port_ifindex.in_(view_ifindices)))
    } if view_ifindices else {}
    for view in views_for_switch:
        port = ports_by_ifindex.get(view.port_ifindex)
        if port is None:
            continue
        key = (view.switch_id, view.port_ifindex)
        port.mac_count = counts.get(key, 0)
        port.suspect_cascade = settled.cascade.get(key, False)
        summary["ports_touched"] += 1

    # 只有成功终态刷新 last_collect_time（与整轮口径一致）。
    # 探测不刷新：那一列是停摆阈值与「新鲜度」的分母，插拔不能替周期轮作证。
    if terminal == "success" and not probe:
        switch = session.get(Switch, switch_id)
        if switch is not None:
            switch.last_collect_time = now
            summary["last_collect_refreshed"] = 1

    try:
        session.flush()
    except IntegrityError as exc:                       # 并发插入同一 MAC
        raise LedgerRace(str(exc)) from exc
    return summary
