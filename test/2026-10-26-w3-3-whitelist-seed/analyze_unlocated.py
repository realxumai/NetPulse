"""分析 125 条仍未定位的成因。只读。"""
from __future__ import annotations

import csv
import os
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401
from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.db import make_engine
from netpulse.models import DetectionEvent, DeviceLocationHistory, DeviceLedger, Switch


def load_password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


with (HERE / "relocate_after.csv").open(encoding="utf-8-sig") as f:
    rows = list(csv.DictReader(f))
no = [r for r in rows if r["located"] == "no"]
yes = [r for r in rows if r["located"] == "yes"]
print(f"已定位 {len(yes)}，未定位 {len(no)}")

print("\n=== 未定位 125 条的台账状态 ===")
print(f"status: {dict(Counter(r['status'] for r in no))}")
print(f"miss_rounds: {dict(Counter(r['miss_rounds'] for r in no))}")
print(f"OUI top8: {dict(Counter(r['mac'][:8] for r in no).most_common(8))}")

mails = [r["mac"] for r in no]
engine = make_engine(load_password())
with Session(engine) as session:
    hist = session.execute(
        select(DeviceLocationHistory.mac_address, DeviceLocationHistory.change_type,
               DeviceLocationHistory.switch_id, DeviceLocationHistory.changed_at)
        .where(DeviceLocationHistory.mac_address.in_(mails))
        .order_by(DeviceLocationHistory.changed_at.desc())).all()
    print(f"\n=== 位置历史（{len(hist)} 行）===")
    print(f"change_type: {dict(Counter(h[1] for h in hist))}")
    sw = Counter(h[2] for h in hist if h[2] is not None)
    switches = {s.id: s for s in session.scalars(select(Switch))}
    print(f"涉及交换机 {len(sw)} 台，top: " + ", ".join(
        f"{switches.get(k).name if switches.get(k) else k}={v}" for k, v in sw.most_common(8)))

    ev = session.execute(
        select(DetectionEvent.event_type, DetectionEvent.created_at)
        .where(DetectionEvent.mac_address.in_(mails))
        .order_by(DetectionEvent.created_at.desc()).limit(3000)).all()
    print(f"\n=== 事件（最近 3000 行）===")
    print(f"event_type: {dict(Counter(e[0] for e in ev))}")
    if ev:
        print(f"最新事件时间: {ev[0][1]}")

    # 已定位的台账 status 对比
    led_yes = {r.mac_address: r for r in session.scalars(
        select(DeviceLedger).where(DeviceLedger.mac_address.in_([r["mac"] for r in yes])))}
    print(f"\n=== 已定位 241 条的 status ===")
    print(f"status: {dict(Counter((led_yes[m].status or '') for m in led_yes))}")
