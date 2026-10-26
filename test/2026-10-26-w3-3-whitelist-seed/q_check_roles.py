"""核对 59 个口的新角色 + 366 条的当前定位基线。只读。"""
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
from netpulse.models import DeviceLedger, Switch, SwitchPort


def load_password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


with (HERE / "unknown_trunk_ports.csv").open(encoding="utf-8-sig") as f:
    targets = list(csv.DictReader(f))

with (HERE / "compare_detail.csv").open(encoding="utf-8-sig") as f:
    detail = list(csv.DictReader(f))
unlocated = [r["mac"] for r in detail if r["class"] == "D_台账未定位"]

engine = make_engine(load_password())
with Session(engine) as session:
    ports = {(p.switch_id, p.port_ifindex): p for p in session.scalars(select(SwitchPort))}
    switches = {s.id: s for s in session.scalars(select(Switch))}

    print("=== 59 个口的新角色 ===")
    still_unknown = []
    changed = []
    for t in targets:
        key = (int(t["switch_id"]), int(t["port_ifindex"]))
        p = ports.get(key)
        cur = p.role if p else "(口不存在)"
        if cur == "unknown":
            still_unknown.append(t)
        else:
            changed.append((t, cur))
    print(f"已改角色: {len(changed)}")
    print(f"仍为 unknown: {len(still_unknown)}")
    print(f"新角色分布: {dict(Counter(c for _, c in changed))}")
    if still_unknown:
        print("  仍 unknown 的口:")
        for t in still_unknown[:20]:
            print(f"    {t['switch_name']} {t['port_name']} mac_count={t['mac_count']}")
        if len(still_unknown) > 20:
            print(f"    ... 共 {len(still_unknown)}")

    print("\n=== 366 条当前定位基线（采集前）===")
    led = {r.mac_address: r for r in session.scalars(
        select(DeviceLedger).where(DeviceLedger.mac_address.in_(unlocated)))}
    located = [m for m in unlocated if led.get(m) and led[m].current_switch_id is not None]
    not_located = [m for m in unlocated if not (led.get(m) and led[m].current_switch_id is not None)]
    print(f"总 {len(unlocated)}，已定位 {len(located)}，未定位 {len(not_located)}")
    # 分布
    swc = Counter(led[m].current_switch_id for m in located)
    print(f"已定位涉及的交换机数: {len(swc)}")
