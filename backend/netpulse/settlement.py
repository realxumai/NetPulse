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
    mac_count_threshold: int = 5
    suspect_cascade: bool = False


@dataclass
class SettleOutcome:
    rows: dict[str, LedgerRow]
    events: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    cascade: dict[tuple[int, int], bool] = field(default_factory=dict)


def _non_uplink(items: list[Sighting]) -> list[Sighting]:
    return [item for item in items if item.role != "uplink"]


def recompute_cascade(ports: list[PortState], sightings: list[Sighting], success_ids: set[int]) -> dict[tuple[int, int], bool]:
    grouped: dict[tuple[int, int], list[Sighting]] = {}
    for item in sightings:
        if item.switch_id in success_ids:
            grouped.setdefault((item.switch_id, item.port_ifindex), []).append(item)
    result = {}
    for port in ports:
        if port.switch_id not in success_ids:
            continue
        key = (port.switch_id, port.port_ifindex)
        count = len({item.mac for item in grouped.get(key, [])})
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
            outcome.events.append({"event_type": "unauthorized", "mac": mac, "enqueue_enforce": False})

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
