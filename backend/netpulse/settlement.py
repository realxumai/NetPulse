"""一轮成功表到齐之后才结算。单台回调不得调用这里给缺席 MAC 加一。"""

import math
from dataclasses import dataclass, field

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


@dataclass
class SettleOutcome:
    rows: dict[str, LedgerRow]
    events: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    cascade: dict[tuple[int, int], bool] = field(default_factory=dict)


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
) -> SettleOutcome:
    """单台结算（2026-11-03，逐设备轮询）。**只处理这一台的行与 sighting。**

    与整轮 `settle()` 的差别只有跨设备部分：
    - `recent_switch_ids` 是这台的 sighting 里，**每个 MAC 在 2×P 窗口内出现过的
      其它交换机**（调用方从 Redis 窗口取）。非空 = 这次看到的不是"移动"，
      而是**跨设备抖动/漂移**：写 `mac_flap`、不改位置、不产生 `unauthorized`。
    - 缺席行只在**该行确实归属于这一台**时 +1；若这个 MAC 在窗口内出现在别的台，
      说明它只是刚搬走、另一台的结算还没轮到这里，**不计数**（否则先结算的那台
      会把在线终端打成离线——这是整轮取消后退化最隐蔽的一处）。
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
        if row is None:
            row = LedgerRow(mac=mac)
            outcome.rows[mac] = row
            outcome.history.append({"mac": mac, "change_type": "appear"})
        places = terminal_places(seen)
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
