"""跑一轮只读采集（ENFORCE_MODE=off，不下发命令），采集后检查 366 条定位结果。"""
from __future__ import annotations

import csv
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401
from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.main import load_master, load_password
from netpulse.manual_collect import ManualCollector
from netpulse.models import DeviceLedger, Switch


with (HERE / "compare_detail.csv").open(encoding="utf-8-sig") as f:
    detail = list(csv.DictReader(f))
unlocated = [r["mac"] for r in detail if r["class"] == "D_台账未定位"]

engine = make_engine(load_password())
keys = load_keys(load_master().decode("ascii"))
collector = ManualCollector(engine, keys)
res = collector.start(operator="W3-3-verify-round")
print("started:", res, flush=True)

last = None
while True:
    st = collector.status()
    line = f"phase={st['phase']} done={st['done']}/{st['total']}"
    if line != last:
        print(line, flush=True)
        last = line
    if not st["running"]:
        print("result:", st["result"], flush=True)
        print("error:", st["error"], flush=True)
        break
    time.sleep(5)

print("\n=== 采集后：366 条定位结果 ===", flush=True)
with Session(engine) as session:
    led = {r.mac_address: r for r in session.scalars(
        select(DeviceLedger).where(DeviceLedger.mac_address.in_(unlocated)))}
    located = [m for m in unlocated if led.get(m) and led[m].current_switch_id is not None]
    not_located = [m for m in unlocated if not (led.get(m) and led[m].current_switch_id is not None)]
    print(f"总 {len(unlocated)}，已定位 {len(located)}，未定位 {len(not_located)}")
    swc = Counter(led[m].current_switch_id for m in located)
    switches = {s.id: s for s in session.scalars(select(Switch))}
    print(f"已定位涉及 {len(swc)} 台交换机")
    print("已定位样本:")
    for m in located[:10]:
        L = led[m]
        sw = switches.get(L.current_switch_id)
        print(f"  {m}  {sw.name if sw else L.current_switch_id}  {L.current_port_name}")
    # 写出结果
    with (HERE / "relocate_after.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["mac", "located", "switch_id", "switch_name", "port_ifindex", "port_name", "status", "miss_rounds"])
        for m in unlocated:
            L = led.get(m)
            if L and L.current_switch_id is not None:
                sw = switches.get(L.current_switch_id)
                w.writerow([m, "yes", L.current_switch_id, sw.name if sw else "", L.current_port_ifindex, L.current_port_name, L.status, L.miss_rounds])
            else:
                w.writerow([m, "no", "", "", "", "", L.status if L else "", L.miss_rounds if L else ""])
    print("已写 relocate_after.csv")
