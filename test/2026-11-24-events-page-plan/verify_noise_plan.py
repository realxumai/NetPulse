"""2026-11-24 复核证据：告警噪声治理方案的数字口径与验收判据核验。

**只读**，单个时间窗快照，所有数字来自同一次查询窗口，避免方案 §一/§二 那种
「不同时刻测量混用」造成的口径打架。

跑法：backend/.venv/bin/python test/2026-11-24-events-page-plan/verify_noise_plan.py
"""
import sys

sys.path.insert(0, "/opt/test/NetPulse/backend")

from datetime import datetime, timedelta, timezone

import netpulse.dm_dialect  # noqa: F401  注册达梦方言
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from netpulse.db import make_engine
from netpulse.models import DetectionEvent, DeviceLedger

TWO_REASONS = ("uplink_only", "multi_port_same_switch")

engine = make_engine(open("/opt/test/NetPulse/dm8/netpulse.pwd").read().strip())
NOW = datetime.now(timezone.utc).replace(tzinfo=None)
SINCE = NOW - timedelta(hours=24)
print(f"快照窗口（UTC-naive）: {SINCE} ~ {NOW}")

with Session(engine) as s:
    # ① 统一快照：总数 / 有位置 / 无位置（同一次窗口，口径自洽）
    # 达梦不接受 `SELECT col IS NOT NULL AS anon_1`（布尔表达式直接当列），
    # 所以这里用两次 COUNT 而非 GROUP BY 布尔表达式。
    total = s.scalar(select(func.count()).select_from(DetectionEvent).where(
        DetectionEvent.created_at >= SINCE))
    located = s.scalar(select(func.count()).select_from(DetectionEvent).where(
        DetectionEvent.created_at >= SINCE,
        DetectionEvent.switch_id.is_not(None)))
    unlocated = total - located
    print(f"\n① 24h 快照：总 {total}  有位置 {located} ({located / max(total, 1):.1%})  "
          f"无位置 {unlocated}")

    # ② 按 event_type × 有无位置（CASE WHEN 在达梦里可用，布尔表达式不可用）
    print("\n② 按 event_type 分组（前 14 行）：")
    loc_expr = case((DetectionEvent.switch_id.is_not(None), 1), else_=0)
    stmt = (select(DetectionEvent.event_type, loc_expr, func.count())
            .where(DetectionEvent.created_at >= SINCE)
            .group_by(DetectionEvent.event_type, loc_expr)
            .order_by(func.count().desc()))
    for et, loc, n in s.execute(stmt).fetchall()[:14]:
        # 达梦把 CASE 的结果回成字符串 '0'/'1'，bool('0') 恒真，必须 int() 后再判
        print(f"   {str(et):30s} {'有位置' if int(loc) else '无位置':6s} {n}")

    # ②b 无位置 unauthorized 的 detail 分布：确认「两类」是否真的都出现
    print("\n②b 无位置 unauthorized 的 detail 分布：")
    for detail, n in s.execute(
            select(DetectionEvent.detail, func.count())
            .where(DetectionEvent.created_at >= SINCE,
                   DetectionEvent.event_type == "unauthorized",
                   DetectionEvent.switch_id.is_(None))
            .group_by(DetectionEvent.detail)
            .order_by(func.count().desc())).all():
        print(f"   detail={str(detail):30s} {n}")
    n_mpss = s.scalar(select(func.count()).select_from(DetectionEvent).where(
        DetectionEvent.created_at >= SINCE,
        DetectionEvent.event_type == "multi_port_same_switch"))
    print(f"   multi_port_same_switch 类型 24h 行数 = {n_mpss}")

    # ③ P2 验收判据有效性：settle 侧生产路径是否真的写了 detail=reason
    p2_detail = s.scalar(select(func.count()).select_from(DetectionEvent).where(
        DetectionEvent.created_at >= SINCE,
        DetectionEvent.event_type == "unauthorized",
        DetectionEvent.detail == "uplink_only"))
    p2_null_sw = s.scalar(select(func.count()).select_from(DetectionEvent).where(
        DetectionEvent.created_at >= SINCE,
        DetectionEvent.event_type == "unauthorized",
        DetectionEvent.switch_id.is_(None)))
    print(f"\n③ P2 判据：unauthorized AND detail='uplink_only' = {p2_detail}")
    print(f"           unauthorized AND switch_id IS NULL    = {p2_null_sw}")
    print("   （两者都 >0 才说明「按 detail 判」与「按 switch_id 判」都可用；"
          "若前者为 0，方案 §八 的 P2 判据是坏的）")

    # ④ P3 目标：无位置 + 两类原因的行、MAC、其中台账已定位的比例
    homeless_macs = [m for m in s.scalars(
        select(DetectionEvent.mac_address).where(
            DetectionEvent.created_at >= SINCE,
            DetectionEvent.switch_id.is_(None),
            DetectionEvent.event_type.in_(TWO_REASONS)).distinct()) if m]
    located_macs = list(s.scalars(
        select(DeviceLedger.mac_address).where(
            DeviceLedger.mac_address.in_(homeless_macs),
            DeviceLedger.current_switch_id.is_not(None)))) if homeless_macs else []
    n_two = s.scalar(select(func.count()).select_from(DetectionEvent).where(
        DetectionEvent.created_at >= SINCE,
        DetectionEvent.switch_id.is_(None),
        DetectionEvent.event_type.in_(TWO_REASONS)))
    n_two_located = (s.scalar(select(func.count()).select_from(DetectionEvent).where(
        DetectionEvent.created_at >= SINCE,
        DetectionEvent.switch_id.is_(None),
        DetectionEvent.event_type.in_(TWO_REASONS),
        DetectionEvent.mac_address.in_(located_macs))) if located_macs else 0)
    print(f"\n④ P3 目标：两类无位置行 {n_two} 行，涉及 MAC {len(homeless_macs)} 个")
    print(f"   其中台账已有 current_switch_id 的 MAC {len(located_macs)} 个，"
          f"对应 {n_two_located} 行（{n_two_located / max(n_two, 1):.1%}）")

    # ⑤ 单 MAC 放大（无位置侧）
    print("\n⑤ 无位置行最多的 MAC（24h）：")
    for mac, n in s.execute(
            select(DetectionEvent.mac_address, func.count())
            .where(DetectionEvent.created_at >= SINCE,
                   DetectionEvent.switch_id.is_(None))
            .group_by(DetectionEvent.mac_address)
            .order_by(func.count().desc()).limit(3)).all():
        print(f"   {mac}  {n} 行")

    print("\n（本脚本只读，不改任何数据）")
