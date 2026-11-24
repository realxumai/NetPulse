"""补充归因：有位置的行能否解名 + 96% 无位置的行到底是什么（2026-11-24）。

只读。跑法同 diagnose_missing_location.py。
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.abspath(os.path.join(HERE, "..", "..", "backend"))
sys.path.insert(0, BACKEND)

from datetime import datetime, timedelta, timezone  # noqa: E402

import netpulse.dm_dialect  # noqa: E402,F401
from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.httpapi import switch_brief_map  # noqa: E402
from netpulse.models import DetectionEvent  # noqa: E402
from netpulse.services import page_events  # noqa: E402

ROOT = os.path.abspath(os.path.join(BACKEND, ".."))
password = (os.environ.get("NETPULSE_PASSWORD")
            or open(os.path.join(ROOT, "dm8", "netpulse.pwd"), encoding="utf-8").read().strip())
engine = make_engine(password)
NOW = datetime.now(timezone.utc).replace(tzinfo=None)
SINCE = NOW - timedelta(hours=24)

with Session(engine) as session:
    print("① 有位置的 unauthorized 行，接口能不能解出交换机名：")
    rows = session.scalars(
        select(DetectionEvent).where(
            DetectionEvent.created_at >= SINCE,
            DetectionEvent.event_type == "unauthorized",
            DetectionEvent.switch_id.is_not(None))
        .order_by(DetectionEvent.id.desc()).limit(5)).all()
    brief = switch_brief_map(session, [r.switch_id for r in rows])
    for r in rows:
        info = brief.get(r.switch_id) or {}
        print(f"   #{r.id} sw={r.switch_id} port={r.port_name!r} role={r.port_role!r}"
              f" → name={info.get('name')!r} ip={info.get('ip_address')!r}")

    print("\n② 无位置的那 96%，detail 里写的是什么（uplink_only / unauthorized 各 5 条）：")
    for et in ("uplink_only", "unauthorized"):
        for r in session.scalars(
                select(DetectionEvent).where(
                    DetectionEvent.created_at >= SINCE,
                    DetectionEvent.event_type == et,
                    DetectionEvent.switch_id.is_(None))
                .order_by(DetectionEvent.id.desc()).limit(5)):
            print(f"   {et:12s} #{r.id} mac={r.mac_address} role={r.port_role!r} detail={r.detail!r}")

    print("\n③ 无位置行里有多少个不同 MAC（同一 MAC 反复写 = 噪音）：")
    for et in ("uplink_only", "unauthorized"):
        n = session.scalar(select(func.count()).select_from(DetectionEvent).where(
            DetectionEvent.created_at >= SINCE, DetectionEvent.event_type == et,
            DetectionEvent.switch_id.is_(None)))
        m = session.scalar(select(func.count(func.distinct(DetectionEvent.mac_address))).where(
            DetectionEvent.created_at >= SINCE, DetectionEvent.event_type == et,
            DetectionEvent.switch_id.is_(None)))
        print(f"   {et:12s} 行数={n:7d} 不同 MAC={m:6d} 平均重复={n / m if m else 0:.1f} 次")

    print("\n④ 近 6 小时有位置 / 无位置的行数：")
    six = NOW - timedelta(hours=6)
    base = select(func.count()).select_from(DetectionEvent).where(
        DetectionEvent.created_at >= six)
    loc = session.scalar(base.where(DetectionEvent.switch_id.is_not(None)))
    nul = session.scalar(base.where(DetectionEvent.switch_id.is_(None)))
    print(f"   有位置 {loc} 条，无位置 {nul} 条")

    print("\n⑤ 页面默认视图（最近 24h、按时间倒序）前 10 条的位置填充：")
    items, total = page_events(session, limit=10, since=SINCE)
    for it in items:
        print(f"   #{it['id']} {it['event_type']:14s} sw={it['switch_id']} port={it['port_name']!r}")

print("\n环境变量 COLLECT_EVENT_DEDUPE =",
      os.environ.get("COLLECT_EVENT_DEDUPE", "(未设置)"))
