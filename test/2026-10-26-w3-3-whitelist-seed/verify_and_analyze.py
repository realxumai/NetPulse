"""验证白名单写入 + 查证 366 条未定位的成因。只读。"""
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
from netpulse.models import AuditLog, DetectionEvent, DeviceLocationHistory, DeviceLedger, Whitelist


def load_password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


with (HERE / "compare_detail.csv").open(encoding="utf-8-sig") as f:
    detail = list(csv.DictReader(f))

unlocated = [r["mac"] for r in detail if r["class"] == "D_台账未定位"]

engine = make_engine(load_password())
with Session(engine) as session:
    # ---------- 白名单验证 ----------
    total = int(session.scalar(select(func.count()).select_from(Whitelist)) or 0)
    by_source = session.execute(
        select(Whitelist.source, func.count()).group_by(Whitelist.source)).all()
    audits = int(session.scalar(
        select(func.count()).select_from(AuditLog)
        .where(AuditLog.action == "whitelist.create",
               AuditLog.username == "W3-3-import-20261026")) or 0)
    print("=== 白名单验证 ===")
    print(f"whitelists 总行数   : {total}")
    print(f"按 source 分组      : {dict(by_source)}")
    print(f"审计 whitelist.create（本次导入）: {audits}")
    sample = list(session.scalars(select(Whitelist).order_by(Whitelist.id).limit(3)))
    for r in sample:
        print(f"  样本: {r.mac_address}  owner={r.owner}  source={r.source}  status={r.status}")

    # ---------- 366 条成因 ----------
    print("\n=== 366 条未定位：detection_events 证据（最近 7 天）===")
    rows = session.execute(
        select(DetectionEvent.event_type, DetectionEvent.port_role,
               DetectionEvent.switch_id, DetectionEvent.port_ifindex,
               DetectionEvent.detail, DetectionEvent.mac_address)
        .where(DetectionEvent.mac_address.in_(unlocated))
        .order_by(DetectionEvent.created_at.desc())
        .limit(4000)).all()
    print(f"命中事件行数: {len(rows)}")
    et = Counter(r[0] for r in rows)
    print(f"事件类型分布: {dict(et)}")
    una = [r for r in rows if r[0] == "unauthorized"]
    print(f"unauthorized 行数: {len(una)}")
    print(f"  port_role 分布: {dict(Counter(r[1] for r in una))}")
    # detail 里找 reason
    reasons = Counter()
    for r in una:
        d = r[4] or ""
        for key in ("uplink_only", "multi_port_same_switch", "unknown"):
            if key in d:
                reasons[key] += 1
    print(f"  detail 中 reason 关键字: {dict(reasons)}")
    withloc = [r for r in una if r[2] is not None]
    print(f"  带 switch_id 的 unauthorized: {len(withloc)}")
    if withloc:
        print(f"    端口角色分布: {dict(Counter(r[1] for r in withloc))}")
        sw = Counter(r[2] for r in withloc)
        print(f"    涉及交换机数: {len(sw)}，top5: {sw.most_common(5)}")

    # ---------- 位置历史 ----------
    print("\n=== 366 条未定位：device_location_history 最近记录 ===")
    hist = session.execute(
        select(DeviceLocationHistory.mac_address, DeviceLocationHistory.change_type,
               DeviceLocationHistory.switch_id, DeviceLocationHistory.port_ifindex,
               DeviceLocationHistory.changed_at)
        .where(DeviceLocationHistory.mac_address.in_(unlocated))
        .order_by(DeviceLocationHistory.changed_at.desc())
        .limit(2000)).all()
    print(f"命中历史行数: {len(hist)}")
    print(f"  变更类型分布: {dict(Counter(h[1] for h in hist))}")
    withsw = [h for h in hist if h[2] is not None]
    print(f"  带 switch_id 的历史行: {len(withsw)}")
    if withsw:
        print(f"    涉及交换机数: {len({h[2] for h in withsw})}")
