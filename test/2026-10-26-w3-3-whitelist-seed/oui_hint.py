"""C_台账查无 按 OUI 分组，附台账同 OUI 的样本，帮助人工快速识别厂商/用途。只读。"""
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
from netpulse.models import DeviceLedger


def load_password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


with (HERE / "compare_detail.csv").open(encoding="utf-8-sig") as f:
    detail = list(csv.DictReader(f))

c_rows = [r for r in detail if r["class"] == "C_台账查无"]

engine = make_engine(load_password())
with Session(engine) as session:
    ledger = list(session.scalars(select(DeviceLedger)))

# OUI -> 台账样本
oui_samples: dict[str, list[DeviceLedger]] = defaultdict(list)
for row in ledger:
    oui_samples[row.mac_address[:8]].append(row)

groups: dict[str, list[dict]] = defaultdict(list)
for r in c_rows:
    groups[r["mac"][:8]].append(r)

print(f"C_台账查无 共 {len(c_rows)} 条，{len(groups)} 个 OUI\n")
print(f"{'OUI':10s} {'条数':>4s}  台账同 OUI 样本")
print("-" * 78)
for oui, items in sorted(groups.items(), key=lambda x: -len(x[1])):
    samples = oui_samples.get(oui, [])
    names = []
    seen = set()
    for s in samples:
        tag = (s.vendor_oui or "").strip() or (s.hostname or "").strip() or (s.device_type or "").strip()
        if tag and tag not in seen:
            seen.add(tag)
            names.append(tag)
        if len(names) >= 3:
            break
    if not samples:
        hint = "(台账零记录)"
    elif names:
        hint = f"台账{len(samples)}条: " + " / ".join(names)
    else:
        hint = f"台账{len(samples)}条，厂商/主机名字段全空"
    print(f"{oui:10s} {len(items):>4d}  {hint}")

# 写出分组明细
with (HERE / "c_oui_group.csv").open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f)
    w.writerow(["oui", "count", "ledger_same_oui_samples", "macs"])
    for oui, items in sorted(groups.items(), key=lambda x: -len(x[1])):
        samples = oui_samples.get(oui, [])
        names, seen = [], set()
        for s in samples:
            tag = (s.vendor_oui or "").strip() or (s.hostname or "").strip() or (s.device_type or "").strip()
            if tag and tag not in seen:
                seen.add(tag)
                names.append(tag)
        w.writerow([oui, len(items), " / ".join(names), " ".join(i["mac"] for i in items)])
print("\n已写 c_oui_group.csv")
