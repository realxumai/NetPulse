"""查端口角色分布 + trunk/unknown 口，验证 366 条 mac_flap 的根因。只读。"""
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
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse.db import make_engine
from netpulse.models import DetectionEvent, Switch, SwitchPort


def load_password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


engine = make_engine(load_password())
with Session(engine) as session:
    print("=== 端口 role 分布 ===")
    rows = session.execute(select(SwitchPort.role, func.count()).group_by(SwitchPort.role)).all()
    print(dict(rows))

    print("\n=== role=unknown 的端口（按 link_type）===")
    uk = list(session.scalars(select(SwitchPort).where(SwitchPort.role == "unknown")))
    print(f"unknown 总数 {len(uk)}，link_type 分布 {dict(Counter(p.link_type for p in uk))}")

    print("\n=== unknown + trunk 的口（疑似未标的上联口）===")
    trunk_unknown = [p for p in uk if p.link_type == "trunk"]
    switches = {s.id: s for s in session.scalars(select(Switch))}
    print(f"共 {len(trunk_unknown)} 个")
    for p in sorted(trunk_unknown, key=lambda x: -(x.mac_count or 0))[:20]:
        sw = switches.get(p.switch_id)
        print(f"  {sw.name if sw else p.switch_id:30s} {p.port_name:22s} mac_count={p.mac_count}")

    print("\n=== 每个 'mac_count 很高' 的端口（>=20，疑似上联/级联）===")
    high = list(session.scalars(
        select(SwitchPort).where(SwitchPort.mac_count >= 20)
        .order_by(SwitchPort.mac_count.desc())))
    print(f"共 {len(high)} 个")
    for p in high[:25]:
        sw = switches.get(p.switch_id)
        print(f"  {p.role:8s} {p.link_type or 'NULL':7s} {(sw.name if sw else p.switch_id):28s} {p.port_name:22s} mac_count={p.mac_count}")

    print("\n=== mac_flap 事件按天分布（全库）===")
    rows = session.execute(
        select(func.date(DetectionEvent.created_at), func.count())
        .where(DetectionEvent.event_type == "mac_flap")
        .group_by(func.date(DetectionEvent.created_at))
        .order_by(func.date(DetectionEvent.created_at).desc())
        .limit(10)).all()
    for d, c in rows:
        print(f"  {d}  {c}")
