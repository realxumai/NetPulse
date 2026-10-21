"""端口绑定。出现在绑定口以外只告警，不阻断。"""

from __future__ import annotations


def binding_violation_events(sightings, bindings, *, success_ids: set[int]) -> list[dict]:
    allowed: dict[str, set[tuple[int, int]]] = {}
    for item in bindings or []:
        allowed.setdefault(item["mac"], set()).add((item["switch_id"], item["port_ifindex"]))
    events = []
    seen = set()
    for sighting in sightings or []:
        if sighting.switch_id not in success_ids:
            continue
        ports = allowed.get(sighting.mac)
        if not ports or (sighting.switch_id, sighting.port_ifindex) in ports:
            continue
        key = (sighting.mac, sighting.switch_id, sighting.port_ifindex)
        if key in seen:
            continue
        seen.add(key)
        events.append({
            "event_type": "binding_violation",
            "mac": sighting.mac,
            "switch_id": sighting.switch_id,
            "port_ifindex": sighting.port_ifindex,
            "port_name": sighting.port_name,
            "port_role": sighting.role,
            "severity": "warning",
            "detail": "bind_type=port 出现在绑定端口以外，放行并告警",
        })
    return events
