#!/usr/bin/env python3
"""只读：锚定排程落地后，「采集已停摆」横幅与 2×P 判据的真实形状。

不写业务库、不下发命令、不改 P。取数口径复用 `../2026-11-02-collect-stall-diagnosis/rounds_lib.py`
（有效轮三判据、时间窗、CST/UTC 双标），**不另写一份**。
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, "/opt/test/NetPulse/backend")
sys.path.insert(0, "/opt/test/NetPulse/test/2026-11-02-collect-stall-diagnosis")

from sqlalchemy import text  # noqa: E402

import netpulse.dm_dialect  # noqa: E402,F401
from rounds_lib import CST_OFFSET, effective  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.stores import configured_period  # noqa: E402

ENGINE = make_engine(load_password())


def one(sql: str, **params):
    """DM 驱动一个连接只稳一次结果集 —— 单查单连。"""
    with ENGINE.connect() as conn:
        return conn.execute(text(sql), params).fetchall()


def main() -> int:
    period = configured_period()
    thr = 2 * max(1, period)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    print(f"P={period}s  阈值 2×P={thr}s  采样时刻 UTC {now} = CST {now + CST_OFFSET}")

    rounds = effective(tail=14)
    print("\n=== 近 14 个有效轮（起 CST / 轮长 / 与下轮起间隔 / scheduling.gap / 成功台数）===")
    prev = None
    gaps = []
    for r in rounds:
        gap = None
        if prev is not None:
            gap = (r["started"] - prev).total_seconds()
            gaps.append(gap)
        sc = _sched(r["id"])
        succ = (r["counts"] or {}).get("success")
        tot = sum(int(v or 0) for v in (r["counts"] or {}).values())
        print(f"  {r['started'] + CST_OFFSET:%H:%M:%S}  轮长={r['dur']:7.1f}  "
              f"间隔={'-' if gap is None else f'{gap:7.1f}'}  "
              f"gap_sec={sc.get('gap_sec')}  period={sc.get('period_sec')}  "
              f"成功={succ}/{tot}")
        prev = r["started"]
    if gaps:
        print(f"  间隔：最小 {min(gaps):.0f}s  最大 {max(gaps):.0f}s  "
              f"中位 {sorted(gaps)[len(gaps)//2]:.0f}s   阈值 {thr}s")
        print(f"  → 间隔 > 2×P 的轮次：{sum(1 for g in gaps if g > thr)}/{len(gaps)}")

    print("\n=== collect_stale 事件的量（近 24h 按小时，横幅同一判据的下游）===")
    rows = one("select to_char(created_at,'YYYY-MM-DD HH24') hh, count(*) c "
               "from detection_events where event_type='collect_stale' "
               "and created_at >= :since group by to_char(created_at,'YYYY-MM-DD HH24') "
               "order by hh", since=now - timedelta(hours=24))
    total_stale = 0
    for hh, c in rows:
        total_stale += int(c)
        print(f"  {hh} CST-{int(CST_OFFSET.total_seconds()//60):02d}h  {c} 条")
    allc = one("select count(*) from detection_events where created_at >= :since",
               since=now - timedelta(hours=24))
    print(f"  近 24h：collect_stale={total_stale} / 全部事件={int(allc[0][0])} "
          f"（占比 {100.0*total_stale/max(1,int(allc[0][0])):.1f}%）")

    print("\n=== 逐台 age 分布（采样过期那一列的判据同一条）===")
    rows = one("select count(*) n, min(:now - last_collect_time) mn, max(:now - last_collect_time) mx "
               "from switches where vendor='huawei' and is_active=1 and last_collect_time is not null",
               now=now)
    print(f"  {rows[0]}")
    print(f"  阈值 {thr}s = {thr/86400:.6f} 天；上面 min/max 同单位（天）")
    return 0


def _sched(task_run_id: int) -> dict:
    import json
    rows = one("select message from task_runs where id=:i", i=task_run_id)
    if not rows:
        return {}
    blob = rows[0][0]
    msg = blob if isinstance(blob, dict) else (json.loads(blob) if blob else {})
    return msg.get("scheduling") or {}


if __name__ == "__main__":
    raise SystemExit(main())
