"""导出 role=unknown 且 link_type=trunk 的口（疑似未标的上联口），供人工确认。只读。"""
from __future__ import annotations

import csv
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401
from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.db import make_engine
from netpulse.models import Switch, SwitchPort


def load_password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


engine = make_engine(load_password())
with Session(engine) as session:
    switches = {s.id: s for s in session.scalars(select(Switch))}
    rows = list(session.scalars(
        select(SwitchPort).where(SwitchPort.role == "unknown", SwitchPort.link_type == "trunk")
        .order_by(SwitchPort.mac_count.desc())))

out = []
for p in rows:
    sw = switches.get(p.switch_id)
    out.append({
        "switch_id": p.switch_id,
        "switch_name": sw.name if sw else "",
        "firmware": sw.firmware_version if sw else "",
        "port_ifindex": p.port_ifindex,
        "port_name": p.port_name,
        "description": p.description or "",
        "link_type": p.link_type or "",
        "allowed_vlans": p.allowed_vlans or "",
        "mac_count": p.mac_count if p.mac_count is not None else "",
        "current_role": p.role,
        "suggested_role": "uplink",
        "confirm": "",
        "note": "",
    })

with (HERE / "unknown_trunk_ports.csv").open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
    w.writeheader()
    w.writerows(out)

print(f"导出 {len(out)} 个 role=unknown + link_type=trunk 的口 -> unknown_trunk_ports.csv")
print(f"mac_count 范围: {min(r['mac_count'] for r in out)} ~ {max(r['mac_count'] for r in out)}")
print(f"涉及交换机: {len({r['switch_id'] for r in out})} 台")
