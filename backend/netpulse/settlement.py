"""一轮成功表到齐之后才结算。单台回调不得调用这里给缺席 MAC 加一。"""

import math
from dataclasses import dataclass, field
from datetime import datetime

from netpulse.portname import is_aggregate_port

MAC_AGING_SEC = 300


def offline_miss_rounds(period_sec: int, aging_sec: int = MAC_AGING_SEC) -> int:
    if period_sec <= 0 or aging_sec <= 0:
        raise ValueError("bad period")
    return math.ceil(aging_sec / period_sec) + 1


@dataclass
class Sighting:
    switch_id: int
    port_ifindex: int
    port_name: str
    role: str
    mac: str


@dataclass
class LedgerRow:
    mac: str
    miss_rounds: int = 0
    status: str = "online"
    current_switch_id: int | None = None
    current_port_ifindex: int | None = None
    current_port_name: str | None = None
    #: 「这一轮把旧位置清掉了，要写进库」。
    #: **不能靠「三个位置列都是 `None`」表达清空**——`persist_round` 对 `current_switch_id
    #: 为 `None` 的处理是「不动」（那是 `mac_flap` 的语义：不知道在哪，但别抹掉上次知道的）。
    #: 清空是**另一个意思**：那个位置被证明不成立（口是干道/上联/管理口），必须抹掉。
    #: 两者混成一个 `None` 会让「清空」永远落不了库。
    location_cleared: bool = False
    #: 「这一轮不该写台账」——由 `settle_switch` 在**非终端且不属于本台**时置位（2026-11-04，任务 1）。
    #: 之所以做成行上的标记而不是「根本不放进 `rows`」：`persist_switch` 要能区分
    #: 「本轮没看到的行（要推进 `miss_rounds`）」与「本轮看到了但不该写」，
    #: 少了这个标记就只能靠 `rows` 的键集合猜，而猜错的那一类是把在线终端推进离线。
    #: **注意与 `location_cleared` 不是一件事**：清空是「位置被证明不成立」，这里是「不新增无位置的行」。
    not_a_place: bool = False


@dataclass
class PortState:
    switch_id: int
    port_ifindex: int
    role: str
    port_name: str | None = None
    mac_count_threshold: int = 5
    suspect_cascade: bool = False
    # 人工设的抑制位（V7 §5.7 的连续误判达到 max_consecutive_false 后由应用置真）。
    # **`settle` 不看它**，它只给阻断判定层用；放在这里是因为它本来就是端口状态，
    # 另造一个端口 dataclass 会让两处对同一个端口的口径迟早走散。
    enforce_suppressed: bool = False
    #: 阻断护栏用：`trunk` / `hybrid` 或带 trunk 放行集合的口一律不自动阻断。
    #: `None` 按 access 处理（VRP 默认），理由见 `enforce_plan._is_access_port`。
    link_type: str | None = None
    allowed_vlans: str | None = None
    #: 2026-11-05 B3-3（H-03）：旁路列回写的运行态，`load_block_effect` 靠它
    #: 判断 `shutdown` 是否还生效。原来 `PortState` 丢掉这两列，导致
    #: `getattr(port, "admin_status", None)` 恒为 None → 按「仍在阻断」处理，
    #: 端口被人工恢复后系统**永久不知情**，`block_drift` 再也发现不了。
    #: 放在最后带默认值，不破坏现有构造点。
    admin_status: str | None = None
    access_vlan: int | None = None
    #: 实时 PVID（2026-11-19，P3）：`block_effect` 判 isolate 的唯一运行态。
    #: `None` / 超龄 → 未知，**不当成 False 反复重投**。
    pvid: int | None = None
    pvid_observed_at: datetime | None = None


@dataclass
class SettleOutcome:
    rows: dict[str, LedgerRow]
    events: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    cascade: dict[tuple[int, int], bool] = field(default_factory=dict)
    #: 本轮「只在非终端口（上联/下联/管理/聚合干道）被看到、且不归属本台」的 MAC 数。
    #: **计数代替写入**（2026-11-04，任务 1）：这些 MAC 不再产生台账行，但运维要能看出
    #: 「这台设备下面看到了多少个不是终端的东西」——由 `poll_switch` 带进 `task_runs.message`。
    #: 整轮 `settle()` 不填它（那是逐设备路径的判据），默认 0 而不是 None：
    #: 「没有这一类」与「没统计」在界面上要分开，这里没有没统计这一档。
    ignored_non_terminal: int = 0


# 朝上游 / 朝下游 / 管理口：**三种都不是终端位置**。
# 上联朝核心，下联朝下游交换机，管理口是设备自己的带外口（`MEth`）。
_NON_TERMINAL_ROLES = frozenset({"uplink", "downlink", "management"})


def is_terminal_place(*, role: str | None, port_name: str | None) -> bool:
    """这个口能不能当终端接入口（`device_ledger.current_port_*` 的候选）。

    **两条判据，缺一不可**：

    ① **角色**：`uplink` / `downlink` / `management` 一律不是。
       `management` 是 2026-10-26 补的——此前它不在排除集里，`MEth0/0/1` 上的
       MAC（设备自己的带外口邻居）会被当成终端位置写进台账。
    ② **名字**：聚合/干道口（`Eth-Trunk<N>` / `Bridge-Aggregation<N>` …）一律不是。
       理由见 `portname.py`：干道会把成百上千个下游 MAC 学在自己名下，
       2895 一条 `Eth-Trunk1` 上就有 218 个。**这一类口此前连端口表都没有行**，
       所以只能按名字判——`role` 那一路对它永远返回 `unknown`。

    **`unknown` 仍然算终端位置**，这是刻意的：纳管新交换机的第一轮，端口角色一个
    都还没标，按 `unknown` 拒绝等于「新设备第一轮一律无位置」。真正的上联口在
    `unknown` 状态下确实会误判，那是 §5.2「端口角色标注完整率」的问题，
    由人工标角色解决（实测：标完之后同一批 MAC 有 66% 定位成功），
    不能用「`unknown` 一律不算」来掩盖——那会把 766 个 `link_type IS NULL` 的
    默认 access 口一起废掉。

    **不判断 `trusted`**：`trusted` 是「不做准入的接入端口」，终端真的接在那儿
    （2895 的 `GE0/0/1~4` 挂着 4 台视频存储），它必须是合法位置。
    """
    if (role or "unknown") in _NON_TERMINAL_ROLES:
        return False
    return not is_aggregate_port(port_name)


def terminal_places(items: list["Sighting"]) -> list["Sighting"]:
    """一批 sightings 里能当终端位置的。**同一 MAC 的候选只剩一个才算定位成功。**"""
    return [item for item in items if is_terminal_place(role=item.role, port_name=item.port_name)]



def port_mac_counts(sightings: list[Sighting], success_ids: set[int]) -> dict[tuple[int, int], int]:
    """(switch_id, port_ifindex) -> 去重后的 MAC 数。**只数本轮成功的设备。**

    抽出来是因为**计数只能有一份实现**：落库要写 `switch_ports.mac_count`，
    判定要写 `suspect_cascade`，两处各数一次必然会走散——
    走散之后表现是「界面上的 MAC 数与是否标记级联对不上」，而且不报错。
    """
    grouped: dict[tuple[int, int], set[str]] = {}
    for item in sightings:
        if item.switch_id in success_ids:
            grouped.setdefault((item.switch_id, item.port_ifindex), set()).add(item.mac)
    return {key: len(macs) for key, macs in grouped.items()}


def recompute_cascade(ports: list[PortState], sightings: list[Sighting], success_ids: set[int]) -> dict[tuple[int, int], bool]:
    counts = port_mac_counts(sightings, success_ids)
    result = {}
    for port in ports:
        if port.switch_id not in success_ids:
            continue
        key = (port.switch_id, port.port_ifindex)
        count = counts.get(key, 0)
        if port.role != "user":
            result[key] = False
        else:
            result[key] = count > port.mac_count_threshold
    return result


def settle(
    rows: list[LedgerRow],
    sightings: list[Sighting],
    success_ids: set[int],
    *,
    period_sec: int,
    whitelisted: set[str] | None = None,
    ports: list[PortState] | None = None,
) -> SettleOutcome:
    """success_ids 只含本轮终态为成功的交换机。失败、丢弃、超时、熔断不在里面。"""
    allowed = whitelisted or set()
    by_mac: dict[str, list[Sighting]] = {}
    for item in sightings:
        if item.switch_id not in success_ids:
            continue
        by_mac.setdefault(item.mac, []).append(item)

    outcome = SettleOutcome(rows={row.mac: LedgerRow(**row.__dict__) for row in rows})
    limit = offline_miss_rounds(period_sec)

    for mac, seen in by_mac.items():
        row = outcome.rows.get(mac)
        if row is None:
            row = LedgerRow(mac=mac)
            outcome.rows[mac] = row
            outcome.history.append({"mac": mac, "change_type": "appear"})
        places = terminal_places(seen)
        switches = {item.switch_id for item in places}
        row.miss_rounds = 0
        row.status = "online"
        if len(switches) >= 2:
            outcome.events.append({"event_type": "mac_flap", "mac": mac, "enqueue_enforce": False})
            continue
        place = None
        if len(places) == 1:
            place = places[0]
            moved = (
                row.current_switch_id != place.switch_id
                or row.current_port_ifindex != place.port_ifindex
            )
            if moved and row.current_switch_id is not None:
                outcome.history.append({"mac": mac, "change_type": "move", "switch_id": place.switch_id, "port_ifindex": place.port_ifindex})
            row.current_switch_id = place.switch_id
            row.current_port_ifindex = place.port_ifindex
            row.current_port_name = place.port_name
        if mac not in allowed:
            # **端口信息必须带在事件里**：`settle` 只知道 sightings，不知道阻断。
            # 不带的话判定层拿不到「哪个端口」，而端口恰恰是判定的第一道护栏
            # （只有 role='user' 才可能阻断），缺了它整条链就只能整体放行。
            #
            # `place` 为 None 有两种情形，**都不可阻断**，由判定层分别记原因：
            #   ①  sightings 全在「非终端口」上（`terminal_places` 滤空）→ reason=uplink_only；
            #       「非终端口」= 上联 / 下联 / 管理口 / 聚合干道（判据 `is_terminal_place`）。
            #       干道那一路 2026-10-26 才补：2895 的 `Eth-Trunk1` 上压着 218 个 MAC，
            #       在此之前它们既被当成终端位置（写错台账），又被判 `mac_flap`（不准阻断）。
            #   ②  同一台交换机上多个终端端口同时出现 → reason=multi_port_same_switch。
            # 早先 `enqueue_enforce` 一律写 False，而**没有一个非 uplink 端口的 MAC
            # 会因此被判定层看见**，等于「uplink 上的未授权 MAC 只写告警」这条
            # 语义压根没人执行。现在把位置交出去，由判定层按角色分流。
            event = {"event_type": "unauthorized", "mac": mac, "enqueue_enforce": False}
            if place is not None:
                event.update({
                    "switch_id": place.switch_id,
                    "port_ifindex": place.port_ifindex,
                    "port_name": place.port_name,
                    "port_role": place.role,
                })
            else:
                event["port_role"] = "unknown"
                event["reason"] = (
                    "uplink_only" if not places else "multi_port_same_switch")
            outcome.events.append(event)

    for row in outcome.rows.values():
        if row.mac in by_mac:
            continue
        if row.current_switch_id not in success_ids:
            continue
        row.miss_rounds += 1
        if row.miss_rounds >= limit and row.status != "offline":
            row.status = "offline"
            outcome.history.append({"mac": row.mac, "change_type": "disappear"})
        elif row.miss_rounds >= limit:
            row.status = "offline"

    # ---- 自愈：位置指向一个「不可能是终端口」的口，就把它抹掉
    #
    # **为什么必须做**：`mac_flap` 分支刻意「不改 `current_port_*`」，而「只在干道上
    # 被看到」的 MAC 也一样不改——于是**一旦写错过，那个错值不会再被任何一轮覆盖**。
    # 现场就是这样：2895 的 `Eth-Trunk1` 上 98 条白名单设备停在「汇聚交换机」，
    # 后续每一轮都因为「干道 + 接入口两处都看到」判成 `mac_flap` 而保持旧值。
    #
    # **放在两个循环之后**：`miss_rounds` 那一段要用「本轮之前的位置」判断该不该
    # 推进离线计数，先清掉会让这些行悄悄退出离线判定。
    #
    # **只清「明确不是终端口」的**（上联/下联/管理口/干道），不动 `unknown`：
    # 角色临时读不到时把位置清掉，下一次又要等一轮才写回来，界面会一闪一闪。
    port_index = {(item.switch_id, item.port_ifindex): item for item in (ports or [])}
    if port_index:
        for row in outcome.rows.values():
            if row.current_switch_id is None:
                continue
            port = port_index.get((row.current_switch_id, row.current_port_ifindex))
            if port is None:
                # 端口行不存在 → **不猜**。可能只是这台设备的端口表还没采到，
                # 拿「查不到」当「不是终端口」会把正常位置清掉。
                continue
            if is_terminal_place(role=port.role, port_name=port.port_name):
                continue
            outcome.history.append({
                "mac": row.mac, "change_type": "unlocated",
                "switch_id": row.current_switch_id,
                "port_ifindex": row.current_port_ifindex,
                "port_name": row.current_port_name,
            })
            row.current_switch_id = None
            row.current_port_ifindex = None
            row.current_port_name = None
            row.location_cleared = True

    outcome.cascade = recompute_cascade(ports or [], sightings, success_ids)
    return outcome


def touch_last_collect(outcomes: dict[int, str]) -> set[int]:
    """只有成功终态刷新 last_collect_time。"""
    return {switch_id for switch_id, kind in outcomes.items() if kind == "success"}


def settle_switch(
    rows: list[LedgerRow],
    sightings: list[Sighting],
    switch_id: int,
    *,
    period_sec: int,
    whitelisted: set[str] | None = None,
    ports: list[PortState] | None = None,
    recent_switch_ids: dict[str, set[int]] | None = None,
    terminal_only: bool = True,
) -> SettleOutcome:
    """单台结算（2026-11-03，逐设备轮询）。**只处理这一台的行与 sighting。**

    与整轮 `settle()` 的差别只有跨设备部分：
    - `recent_switch_ids` 是这台的 sighting 里，**每个 MAC 在 2×P 窗口内出现过的
      其它交换机**（调用方从 Redis 窗口取）。非空 = 这次看到的不是"移动"，
      而是**跨设备抖动/漂移**：写 `mac_flap`、不改位置、不产生 `unauthorized`。
      **窗口只记终端位置**（2026-11-04，任务 2，见 `collect_worker.remember_sightings`）——
      否则核心机干道上的 MAC 会把接入机上同一 MAC 永久冻在这里那一支。
    - 缺席行只在**该行确实归属于这一台**时 +1；若这个 MAC 在窗口内出现在别的台，
      说明它只是刚搬走、另一台的结算还没轮到这里，**不计数**（否则先结算的那台
      会把在线终端打成离线——这是整轮取消后退化最隐蔽的一处）。
    - **本轮全在非终端口看到、且这一行不归属本台** → 不建行、不改已有行、不写历史，
      只累加 `ignored_non_terminal`（2026-11-04，任务 1）。**`unauthorized` 事件照发**，
      告警口径与端口角色无关。
      这一支由 `terminal_only` 控制（灰度开关 `COLLECT_TERMINAL_ONLY_LEDGER`，
      见 `netpulse/runtime_flags.py`）；**置 `False` 就回到 2026-11-03 的行为**，
      用来在「台账少了」与「告警少了」之间做二分定位，不是长期形态。
    """
    allowed = whitelisted or set()
    recent = recent_switch_ids or {}
    by_mac: dict[str, list[Sighting]] = {}
    for item in sightings:
        if item.switch_id != switch_id:
            continue
        by_mac.setdefault(item.mac, []).append(item)

    outcome = SettleOutcome(rows={row.mac: LedgerRow(**row.__dict__) for row in rows})
    limit = offline_miss_rounds(period_sec)

    for mac, seen in by_mac.items():
        row = outcome.rows.get(mac)
        places = terminal_places(seen)
        if terminal_only and not places and (
                row is None or row.current_switch_id != switch_id):
            # ---- 任务 1（2026-11-04）：非终端 sighting 不产生台账写入 ----
            # 判据只有一条：本台这一轮**一个终端位置都没有**，而且这一行**不归属本台**
            # （新 MAC，或位置在别的台上）。上联/下联/管理口/聚合干道看到的 MAC
            # 不回答「终端在哪」，实测占全部 sighting 的 96.6%（`switch_ports.mac_count`
            # 口径，终端口 700 / 非终端口 20160），却每台每轮都被重写一次
            # `miss_rounds=0`/`status=online`/`last_seen`，并被多台同时锁在同一行上。
            #
            # **为什么放在 `others` 判定之前**（这条是实测定的，不是风格）：
            # 窗口里记的是全部 sighting，所以「核心机干道看到 + 接入机接入口看到」的
            # 每一个 MAC 都会先在别的台上留一条记录，再让本台把它判成 `mac_flap`——
            # `detection_events` 的 `mac_flap` 近 24 小时 289845 行、占全部事件 73.3%，
            # 而 `unauthorized` 只有 51890 行。**先判「根本不定位」，就不发 flap 事件**，
            # 位置本来就不动，阻断本来也不该由一个干道 MAC 触发。
            #
            # **告警一条不少**（AGENTS：`unauthorized` 只看白名单，与 `port.role` 无关）：
            # 事件照发，`reason=uplink_only` 的形状与原来逐字一致，
            # 所以 `test_settle_switch.py::test_uplink_only_is_not_a_location` 与
            # `test_enforce_plan.py` 那组护栏用例仍然全绿；降量交给按小时的 TTL 去重。
            #
            # **不动已有行**：不建行、不改 `miss_rounds`/`status`/位置、不写 `appear` 历史。
            # 已存在的行**不删不清零**（V7 §4.5 的位置历史要留着回答「这台下面有哪些终端」）。
            outcome.ignored_non_terminal += 1
            if row is not None:
                # 调用方把行读进来了（锁集合比终端 MAC 宽时会这样）——标记出来让 `persist_switch`
                # 跳过，否则它会带着旧的 `miss_rounds` 被原样写回，还额外刷一次 `last_seen`。
                row.not_a_place = True
            if mac not in allowed:
                outcome.events.append({
                    "event_type": "unauthorized", "mac": mac, "enqueue_enforce": False,
                    "port_role": "unknown", "reason": "uplink_only"})
            continue
        if row is None:
            row = LedgerRow(mac=mac)
            outcome.rows[mac] = row
            outcome.history.append({"mac": mac, "change_type": "appear"})
        others = recent.get(mac, set()) - {switch_id}
        row.miss_rounds = 0
        row.status = "online"
        if others:
            # 2P 窗口内出现在另一台：按跨设备漂移处理。**位置与阻断都不动**，
            # 等窗口过去后下一次轮询再按真实位置落。
            outcome.events.append({"event_type": "mac_flap", "mac": mac,
                                   "enqueue_enforce": False})
            continue
        place = None
        if len(places) == 1:
            place = places[0]
            moved = (
                row.current_switch_id != place.switch_id
                or row.current_port_ifindex != place.port_ifindex
            )
            if moved and row.current_switch_id is not None:
                outcome.history.append({"mac": mac, "change_type": "move",
                                        "switch_id": place.switch_id,
                                        "port_ifindex": place.port_ifindex})
            row.current_switch_id = place.switch_id
            row.current_port_ifindex = place.port_ifindex
            row.current_port_name = place.port_name
        if mac not in allowed:
            event = {"event_type": "unauthorized", "mac": mac, "enqueue_enforce": False}
            if place is not None:
                event.update({
                    "switch_id": place.switch_id,
                    "port_ifindex": place.port_ifindex,
                    "port_name": place.port_name,
                    "port_role": place.role,
                })
            else:
                event["port_role"] = "unknown"
                event["reason"] = (
                    "uplink_only" if not places else "multi_port_same_switch")
            outcome.events.append(event)

    for mac, row in outcome.rows.items():
        if mac in by_mac:
            continue
        if row.current_switch_id != switch_id:
            continue
        if recent.get(mac):
            # 窗口内它在别的台上被看到过：这是一次"移动尚未落地"，不是缺席。
            continue
        row.miss_rounds += 1
        if row.miss_rounds >= limit:
            row.status = "offline"
            if row.miss_rounds == limit:
                outcome.history.append({"mac": mac, "change_type": "disappear"})

    port_index = {(item.switch_id, item.port_ifindex): item for item in (ports or [])}
    if port_index:
        for row in outcome.rows.values():
            if row.current_switch_id != switch_id:
                continue
            port = port_index.get((row.current_switch_id, row.current_port_ifindex))
            if port is None:
                continue
            if is_terminal_place(role=port.role, port_name=port.port_name):
                continue
            outcome.history.append({
                "mac": row.mac, "change_type": "unlocated",
                "switch_id": row.current_switch_id,
                "port_ifindex": row.current_port_ifindex,
                "port_name": row.current_port_name,
            })
            row.current_switch_id = None
            row.current_port_ifindex = None
            row.current_port_name = None
            row.location_cleared = True

    outcome.cascade = recompute_cascade(ports or [], sightings, {switch_id})
    return outcome
