"""对 compare_detail.csv 做交叉分析，供人工判断。只读 CSV。"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name):
    with (HERE / name).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


detail = load("compare_detail.csv")

by_class = defaultdict(list)
for r in detail:
    by_class[r["class"]].append(r)

print("=== 分类 × 台账状态 ===")
for cls in sorted(by_class):
    rows = by_class[cls]
    st = Counter(r["ledger_status"] or "(无台账)" for r in rows)
    print(f"{cls:14s} n={len(rows):4d}  status={dict(st)}")

print()
print("=== D_台账未定位：first_seen / last_seen 缺失 ===")
d = by_class.get("D_台账未定位", [])
no_first = [r for r in d if not r["first_seen"]]
no_last = [r for r in d if not r["last_seen"]]
print(f"总数 {len(d)}，first_seen 空 {len(no_first)}，last_seen 空 {len(no_last)}")
mr = Counter(r["miss_rounds"] for r in d)
print("miss_rounds 分布:", dict(sorted(mr.items(), key=lambda x: int(x[0] or 0))[:12]))

print()
print("=== D_非user口 明细 ===")
for r in by_class.get("D_非user口", []):
    print(f"  {r['mac']}  {r['switch_name']}({r['switch_id']}) {r['port_name']}  role={r['role']}  status={r['ledger_status']}")

print()
print("=== C_台账查无：OUI 前 3 字节 top 12 ===")
c = by_class.get("C_台账查无", [])
oui = Counter(r["mac"][:8] for r in c)
for k, v in oui.most_common(12):
    print(f"  {k}  {v}")

print()
print("=== A_可直接建：status 非 online ===")
a = by_class.get("A_可直接建", [])
bad = [r for r in a if r["ledger_status"] and r["ledger_status"] != "online"]
print(f"A 总数 {len(a)}，其中非 online {len(bad)}")
for r in bad[:10]:
    print(f"  {r['mac']}  {r['switch_name']} {r['port_name']}  status={r['ledger_status']}")
