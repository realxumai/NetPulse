"""查 role=user/trusted 且 mac_count 高（疑似上联口被误标）的口；并看 125 条的 OUI 在已定位记录中的分布。只读。"""
from __future__ import annotations

import csv
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401
from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.db import make_engine
from netpulse.models import DeviceLedger, Switch, SwitchPort


def load_password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


engine = make_engine(load_password())
with Session(engine) as session:
    switches = {s.id: s for s in session.scalars(select(Switch))}
    print("=== role=user/trusted 且 mac_count>=20 的口（疑似上联口误标，会污染定位且可能被阻断）===")
    rows = list(session.scalars(
        select(SwitchPort).where(SwitchPort.role.in_(("user", "trusted")),
                                 SwitchPort.mac_count >= 20)
        .order_by(SwitchPort.mac_count.desc())))
    print(f"共 {len(rows)} 个")
    for p in rows[:20]:
        sw = switches.get(p.switch_id)
        print(f"  {p.role:8s} {p.link_type or 'NULL':7s} {(sw.name if sw else p.switch_id):28s} {p.port_name:22s} mac_count={p.mac_count}")
    if not rows:
        print("  （无）")

    # 125 条的 OUI 在台账里的分布（vendor_oui 是否有值）
    with (HERE / "relocate_after.csv").open(encoding="utf-8-sig") as f:
        no = [r["mac"] for r in csv.DictReader(f) if r["located"] == "no"]
    led = {r.mac_address: r for r in session.scalars(
        select(DeviceLedger).where(DeviceLedger.mac_address.in_(no)))}
    print("\n=== 125 条按 OUI 的台账字段有值率 ===")
    by_oui = defaultdict(list)
    for m in no:
        by_oui[m[:8]].append(m)
    for oui, ms in sorted(by_oui.items(), key=lambda x: -len(x[1]))[:6]:
        withvendor = sum(1 for m in ms if led.get(m) and (led[m].vendor_oui or "").strip())
        withhost = sum(1 for m in ms if led.get(m) and (led[m].hostname or "").strip())
        print(f"  {oui}  n={len(ms):3d}  vendor_oui有值={withvendor}  hostname有值={withhost}")
