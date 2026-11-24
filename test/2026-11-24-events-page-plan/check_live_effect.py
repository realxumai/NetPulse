"""重启后现场体检：判据是否生效 + 三条安全绳（2026-11-24 噪声治理 P1~P3）。

只读：查库（两次 COUNT，达梦不接受布尔表达式当列）+ 扫 Redis（`SCAN`，不用 `KEYS`）。

跑法：backend/.venv/bin/python test/2026-11-24-events-page-plan/check_live_effect.py [重启时刻]
不给参数就按"最近 1 小时"看，给 `16:02:33` 这种就按该时刻之后的新行看。
"""
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

sys.path.insert(0, "/opt/test/NetPulse/backend")

import netpulse.dm_dialect  # noqa: F401  注册达梦方言
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse.collect_store import UNPLACED_REASONS
from netpulse.db import make_engine
from netpulse.host_lock import redis_client
from netpulse.models import DetectionEvent

engine = make_engine(open("/opt/test/NetPulse/dm8/netpulse.pwd").read().strip())
# **库里是 UTC-naive**（`persist_*` 传的是 `datetime.now(timezone.utc)`），
# 拿本地时间比会整整差 8 小时、窗口落到未来、结果全是 0（第一次就踩了）。
NOW = datetime.now(timezone.utc).replace(tzinfo=None)
LOCAL_NOW = datetime.now()


def window_start(argv):
    if len(argv) > 1:
        # 命令行给的是**本地时间**（人读的），换算成 UTC-naive 再比库
        local = datetime.strptime(f"{LOCAL_NOW:%Y-%m-%d} {argv[1]}", "%Y-%m-%d %H:%M:%S")
        return local.astimezone(timezone.utc).replace(tzinfo=None)
    return NOW - timedelta(hours=1)


SINCE = window_start(sys.argv)
print(f"现在（本地）：{LOCAL_NOW:%F %T}    库内时间基准（UTC）：{NOW:%F %T}")
print(f"窗口起点（UTC）：{SINCE:%F %T}")

with Session(engine) as s:
    def count(*where):
        return s.scalar(select(func.count()).select_from(DetectionEvent)
                        .where(DetectionEvent.created_at >= SINCE, *where))

    total = count()
    located = count(DetectionEvent.switch_id.is_not(None))
    unlocated = total - located
    print(f"\n① 窗口内新行：总 {total}  有位置 {located}  无位置 {unlocated}")

    print("\n② 按 event_type 拆（窗口内）：")
    rows = s.execute(
        select(DetectionEvent.event_type, func.count())
        .where(DetectionEvent.created_at >= SINCE)
        .group_by(DetectionEvent.event_type)
        .order_by(func.count().desc())).fetchall()
    for et, n in rows[:12]:
        print(f"   {str(et):26s} {n}")

    # P2 判据：无位置 + unauthorized 应该不再出现（只剩 P2 之前就写进去的旧行）
    p2 = count(DetectionEvent.event_type == "unauthorized",
               DetectionEvent.switch_id.is_(None))
    print(f"\n③ P2 判据：无位置 unauthorized 新行 = {p2}（应为 0；非 0 说明 worker 还是旧代码）")

    # P3 判据：uplink_only 还在（P2 不动它），但「台账有位置」那批该消失
    uplink = count(DetectionEvent.event_type == "uplink_only")
    print(f"④ P3 判据：uplink_only 新行 = {uplink}（这类仍应出现，只是被 P1 压到 6 小时一次）")

print("\n⑤ Redis 去重键形态：")
c = redis_client()
shapes = Counter()
ttls: dict[str, list[int]] = {}
samples: dict[str, list[str]] = {}
for raw in c.scan_iter(match="netpulse:evt:unauth:*", count=1000):
    key = raw.decode()
    parts = key.split(":")
    source, switch_seg = parts[3], parts[4]
    slot = parts[-1]
    kind = "有位置(port)" if slot.isdigit() and switch_seg != "0" else (
        "无位置:0:" if switch_seg == "0" else "旧口径(台号+reason)")
    shapes[kind] += 1
    ttl = int(c.ttl(raw))
    if ttl > 0:
        ttls.setdefault(kind, []).append(ttl)
        samples.setdefault(kind, []).append(f"{key} ttl={ttl}")

for kind, n in shapes.most_common():
    bucket = ttls.get(kind) or []
    span = f"TTL {min(bucket)}~{max(bucket)}" if bucket else "TTL 未取到"
    print(f"   {kind:22s} {n:6d} 把   {span}")

print("\n   无位置键样例：")
for line in (samples.get("无位置:0:") or [])[:3]:
    print(f"     {line}")
print("\n   旧口径键（有就说明还在 1 小时自然过期中，属预期）：")
for line in (samples.get("旧口径(台号+reason)") or [])[:3]:
    print(f"     {line}")

print(f"\n两类原因常量：{UNPLACED_REASONS}")
