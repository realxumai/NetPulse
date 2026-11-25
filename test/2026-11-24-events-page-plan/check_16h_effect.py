"""降噪上线满 16 小时后的窗口对比（2026-11-25 早）。

只看两段**等长**窗口：生效后（worker 重启 2026-11-24 16:02:33 本地 = 08:02:33 UTC 至今）
与生效前同样长的一段。分组维度是 `event_type` + `source_channel`，
每行同时给 `COUNT(*)` 与 `COUNT(switch_id)`（非空计数）——**不用布尔表达式当列**，
达梦不接受（`SELECT col IS NOT NULL AS x` 直接 -2007）。

只读：三条 GROUP BY，不写库、不扫 Redis。

跑法：backend/.venv/bin/python test/2026-11-24-events-page-plan/check_16h_effect.py
"""
import sys
from datetime import datetime, timezone

sys.path.insert(0, "/opt/test/NetPulse/backend")

import netpulse.dm_dialect  # noqa: F401  注册达梦方言
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse.collect_store import UNPLACED_REASONS
from netpulse.db import make_engine
from netpulse.models import DetectionEvent

# worker 重启时刻：本地 2026-11-24 16:02:33 → UTC-naive（库里 created_at 的基准）
SINCE = datetime(2026, 11, 24, 8, 2, 33)
NOW = datetime.now(timezone.utc).replace(tzinfo=None)
SPAN = NOW - SINCE
BEFORE_FROM = SINCE - SPAN

engine = make_engine(open("/opt/test/NetPulse/dm8/netpulse.pwd").read().strip())
print(f"生效后窗口：{SINCE:%m-%d %H:%M} ~ {NOW:%m-%d %H:%M} UTC（{SPAN.total_seconds()/3600:.1f} 小时）")
print(f"生效前窗口：{BEFORE_FROM:%m-%d %H:%M} ~ {SINCE:%m-%d %H:%M} UTC（等长）")
print(f"「无位置」两类原因（代码常量）：{UNPLACED_REASONS}\n")


def dump(session, start, end, title):
    total = session.scalar(
        select(func.count()).select_from(DetectionEvent)
        .where(DetectionEvent.created_at >= start, DetectionEvent.created_at < end)) or 0
    located = session.scalar(
        select(func.count(DetectionEvent.switch_id)).select_from(DetectionEvent)
        .where(DetectionEvent.created_at >= start, DetectionEvent.created_at < end)) or 0
    print(f"== {title}：总 {total}  有位置 {located}  无位置 {total - located}")
    rows = session.execute(
        select(DetectionEvent.event_type,
               func.count(),
               func.count(DetectionEvent.switch_id))
        .where(DetectionEvent.created_at >= start, DetectionEvent.created_at < end)
        .group_by(DetectionEvent.event_type)
        .order_by(func.count().desc())).all()
    for event_type, count, with_pos in rows:
        print(f"   {str(event_type):24} 总 {count:7}  有位置 {with_pos:7}  无位置 {count - with_pos:7}")
    print()
    return total, located


with Session(engine) as session:
    before_total, before_located = dump(session, BEFORE_FROM, SINCE, "生效前（等长窗口）")
    after_total, after_located = dump(session, SINCE, NOW, "生效后（16 小时）")
    ratio_b = (before_total - before_located) / max(SPAN.total_seconds() / 3600, 1)
    ratio_a = (after_total - after_located) / max(SPAN.total_seconds() / 3600, 1)
    print(f"无位置行速率：生效前 {ratio_b:.1f} 行/小时 → 生效后 {ratio_a:.1f} 行/小时"
          f"（{ratio_a / ratio_b * 100 if ratio_b else 0:.1f}%）")
    print(f"有位置行速率：生效前 {before_located / (SPAN.total_seconds()/3600):.1f} 行/小时"
          f" → 生效后 {after_located / (SPAN.total_seconds()/3600):.1f} 行/小时")
