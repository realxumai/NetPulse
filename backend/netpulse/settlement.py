"""一轮成功表到齐之后才结算。单台回调不得调用这里给缺席 MAC 加一。"""

import math
from dataclasses import dataclass, field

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


# 上联朝核心，下联朝下游交换机。两端都不是终端位置。
_SWITCH_LINKS = frozenset({"uplink", "downlink"})


def _non_uplink(items: list[Sighting]) -> list[Sighting]:
    return [item for item in items if item.role not in _SWITCH_LINKS]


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
        places = _non_uplink(seen)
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
            #   ①  sightings 全在 uplink 上（`_non_uplink` 滤空）→ reason=uplink_only；
            #   ②  同一台交换机上多个非 uplink 端口同时出现 → reason=multi_port_same_switch。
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

    outcome.cascade = recompute_cascade(ports or [], sightings, success_ids)
    return outcome


def touch_last_collect(outcomes: dict[int, str]) -> set[int]:
    """只有成功终态刷新 last_collect_time。"""
    return {switch_id for switch_id, kind in outcomes.items() if kind == "success"}
