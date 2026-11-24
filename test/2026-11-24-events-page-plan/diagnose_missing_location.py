"""告警页「新列全是 —」只读归因（2026-11-24）。

只读：全部 SELECT，不写库、不连设备。

判据：
  ① 近 24h 的 detection_events，各位置字段的非空率分别是多少；
  ② 按 event_type 分组，哪些类型根本不带 switch_id（写入侧缺字段 vs 派生没生效）；
  ③ 带 switch_id 的那批，switches 表里能不能 join 到（设备是否被删）；
  ④ 直接跑 page_events + switch_brief_map，看接口究竟会吐出什么。

跑法：backend/.venv/bin/python test/2026-11-24-events-page-plan/diagnose_missing_location.py
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.abspath(os.path.join(HERE, "..", "..", "backend"))
sys.path.insert(0, BACKEND)

from datetime import datetime, timedelta, timezone  # noqa: E402

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import netpulse.dm_dialect  # noqa: E402,F401  注册 dm.dmPython 方言
from netpulse.db import iso, make_engine  # noqa: E402
from netpulse.models import DetectionEvent, Switch  # noqa: E402

ROOT = os.path.abspath(os.path.join(BACKEND, ".."))
password = (os.environ.get("NETPULSE_PASSWORD")
            or open(os.path.join(ROOT, "dm8", "netpulse.pwd"), encoding="utf-8").read().strip())
engine = make_engine(password)

NOW = datetime.now(timezone.utc).replace(tzinfo=None)
SINCE = NOW - timedelta(hours=24)
print(f"窗口：{iso(SINCE)} → {iso(NOW)}（UTC）\n")

with Session(engine) as session:
    total = session.scalar(
        select(func.count()).select_from(DetectionEvent)
        .where(DetectionEvent.created_at >= SINCE))
    print(f"① 近 24h 告警总数：{total}")
    if not total:
        print("   窗口内没有告警，问题不在字段链路——是这 24h 真的没产生事件。")
        sys.exit(0)

    cols = ["switch_id", "port_ifindex", "port_name", "port_role",
            "ip_address", "ip_source", "source_channel", "mac_address", "detail"]
    print("\n② 各字段非空率：")
    for col in cols:
        attr = getattr(DetectionEvent, col)
        filled = session.scalar(
            select(func.count()).select_from(DetectionEvent)
            .where(DetectionEvent.created_at >= SINCE, attr.is_not(None)))
        print(f"   {col:14s} {filled:7d} / {total}  ({filled * 100.0 / total:5.1f}%)")

    print("\n③ 按 event_type 看位置字段（近 24h）：")
    stmt = (select(
                DetectionEvent.event_type,
                func.count(),
                func.count(DetectionEvent.switch_id),
                func.count(DetectionEvent.port_ifindex),
                func.count(DetectionEvent.port_name),
                func.count(DetectionEvent.ip_address))
            .where(DetectionEvent.created_at >= SINCE)
            .group_by(DetectionEvent.event_type)
            .order_by(func.count().desc()))
    print(f"   {'event_type':22s} {'行数':>7s} {'有sw':>7s} {'有if':>7s} {'有名字':>7s} {'有IP':>7s}")
    for et, n, nsw, nif, nname, nip in session.execute(stmt):
        print(f"   {str(et):22s} {n:7d} {nsw:7d} {nif:7d} {nname:7d} {nip:7d}")

    print("\n④ 有 switch_id 的行，能否 join 到 switches（设备是否已删）：")
    ids = [r for r in session.scalars(
        select(DetectionEvent.switch_id).where(
            DetectionEvent.created_at >= SINCE,
            DetectionEvent.switch_id.is_not(None)).distinct())]
    if not ids:
        print("   一条带 switch_id 的都没有 → 派生列必然全空，问题在写入侧。")
    else:
        alive = set(session.scalars(select(Switch.id).where(Switch.id.in_(ids))))
        missing = sorted(set(ids) - alive)
        print(f"   涉及 {len(ids)} 台；switches 表里找得到 {len(alive)} 台"
              f"{'；找不到：' + str(missing) if missing else ''}")

    print("\n⑤ switches 表本身（前 5 台，看 name/ip 有没有值）：")
    for sw in session.scalars(select(Switch).order_by(Switch.id).limit(5)):
        print(f"   id={sw.id} name={sw.name!r} ip={getattr(sw, 'ip_address', None)!r} "
              f"status={getattr(sw, 'status', None)!r}")

    print("\n⑥ 走一遍真实服务层 + 端点补名，看接口会吐什么：")
    from netpulse.services import page_events
    from netpulse.httpapi import switch_brief_map
    items, cnt = page_events(session, limit=5, since=SINCE)
    brief = switch_brief_map(session, [i["switch_id"] for i in items])
    for it in items:
        info = brief.get(it["switch_id"]) if it["switch_id"] else None
        print(f"   #{it['id']} {it['event_type'][:18]:18s} sw={it['switch_id']} "
              f"port={it['port_name']!r} ip={it['ip_address']!r} "
              f"→ name={(info or {}).get('name')!r} swip={(info or {}).get('ip_address')!r}")
