#!/usr/bin/env python3
"""只读：新阈值口径在这台机器上实际算出什么，以及界面会显示成什么。

不写库、不下发命令、不改 P。`list_status` / `freshness` / `interval_state` /
`_schedule_state` 全是读路径（§26 的看板接口本来就不连设备）。
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone

sys.path.insert(0, "/opt/test/NetPulse/backend")

import netpulse.dm_dialect  # noqa: E402,F401
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.collect_health import freshness, interval_state  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.status_service import _schedule_state, list_status  # noqa: E402
from netpulse.stores import configured_period  # noqa: E402

engine = make_engine(load_password())
now = datetime.now(timezone.utc)
period = configured_period()

with Session(engine) as s:
    st = interval_state(period, session=s, use_cache=False)
    print(f"P={period}s  有效轮样本 {st['rounds_sampled']} 轮  "
          f"最长 {st['max_round_sec']}  中位 {st['median_round_sec']}")
    print(f"interval_sec={st['interval_sec']}（来源 {st['interval_source']}）→ 阈值 "
          f"{2 * st['interval_sec']}s；cadence_sec={st['cadence_sec']}"
          f"（来源 {st['cadence_source']}）→ 24h 应有轮次 {round(86400 / st['cadence_sec'])}")
    health = freshness(s, now.replace(tzinfo=None), period_sec=period)
    print(f"freshness: age={health['age_sec']}s threshold={health['threshold_sec']}s "
          f"stale={health['stale']} 过期台数={health['stale_count']}/{health['active_count']}")
    sched = _schedule_state()
    print(f"schedule: available={sched['available']} due_in={sched['due_in_sec']} "
          f"inflight={sched['inflight']} stalled={sched['stalled']} reason={sched['reason']}")
    data = list_status(s, now=now, period_sec=period)
    sm = data["summary"]
    print(f"summary: stalled={sm['stalled']} threshold={sm['stall_threshold_sec']} "
          f"interval_source={sm['interval_source']} "
          f"last_round={ (sm['last_round'] or {}).get('success')}/"
          f"{(sm['last_round'] or {}).get('attempted')}")
    counts = sm["counts"]
    print(f"逐行状态分布: {counts}")
    row = data["switches"][0]
    win = row["availability"]["24h"]
    print(f"样例台 {row['name']}: display={row['display_state']} 24h samples={win['samples']} "
          f"coverage={win['coverage']:.1%} availability={win['availability']} "
          f"displayable={win['displayable']}")
