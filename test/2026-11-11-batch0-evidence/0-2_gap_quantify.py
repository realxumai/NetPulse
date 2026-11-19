"""批次 0-2：B1 排队量化 —— 从 task_runs 墙钟差 vs 纯执行时长，量化排队+调度开销（只读）。

问题（清单 B1）：`celery_app.py:474` 调 `schedule.finish(job, period_sec=period)`
**不传 `interval_sec`**；`finish()` 内部用 `started_mono`（worker 任务真正开始的
时刻）算 elapsed，而 `Claim.started_wall` 是**派发时刻**，中间的排队时间 Q 不计入。
当 `Q + 执行时长 > P` 时 `next_at < now`，due 被排到过去，10 秒内用新 token
再投同一台。

修正取证方向（复核发现）：`finish()` 的返回值（含 `gap_sec`）在
`celery_app.py:474` 被**直接丢弃、没落库**，所以 `gap_sec` 无法从库里查。
真正能从库里量化的是：
  - `started_at` = 派发时刻（= started_wall）
  - `finished_at` = 完成时刻
  - `message.poll_length_sec` = 纯执行时长（mono 差值）
  => `wall_delta = finished_at - started_at` 是「排队 + 执行 + 调度」总墙钟；
     `overhead = wall_delta - poll_length_sec` 近似排队 + 调度开销。

本脚本读近 N 条（缺省 200）`task_runs`（task_name='poll_switch'），统计
overhead 分布、>0 占比、最坏值，作为 B1 修法（传 interval_sec）的证据。
不写库、不连真机。
"""

import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))

from sqlalchemy import text

from netpulse.main import load_password
from netpulse.db import make_engine

POLL_TASK = "collect_switch"


def parse_dt(v):
    if v is None:
        return None
    if hasattr(v, "tzinfo") and v.tzinfo is not None:
        return v
    return v.replace(tzinfo=timezone.utc)


def main() -> int:
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    engine = make_engine(load_password())
    with engine.connect() as conn:
        rows = conn.execute(
            text("""
            SELECT switch_id, started_at, finished_at, message
            FROM task_runs
            WHERE task_name = :t
            ORDER BY started_at DESC
            LIMIT :n
            """),
            {"t": POLL_TASK, "n": limit},
        ).fetchall()

    overheads = []       # 非负、非缺失的 overhead（秒）
    negative = 0         # 时钟异常（finished < started 或 poll_length 缺失）
    missing = 0
    worst = None
    for switch_id, started_at, finished_at, message in rows:
        st = parse_dt(started_at)
        ft = parse_dt(finished_at)
        if st is None or ft is None:
            missing += 1
            continue
        wall_delta = (ft - st).total_seconds()
        if wall_delta < 0:
            negative += 1
            continue
        poll_len = None
        try:
            msg = json.loads(message or "{}")
            poll_len = msg.get("poll_length_sec")
        except Exception:
            poll_len = None
        if poll_len is None:
            # 没有 poll_length_sec 就用 wall_delta 本身（无法分离）
            overhead = wall_delta
        else:
            overhead = max(0.0, wall_delta - float(poll_len))
        overheads.append(overhead)
        if worst is None or overhead > worst[0]:
            worst = (overhead, switch_id, wall_delta, poll_len)

    overheads.sort()
    n = len(overheads)
    result = {
        "task_name": POLL_TASK,
        "rows_read": len(rows),
        "usable": n,
        "missing_or_negative": missing + negative,
        "overhead_gt_0": sum(1 for o in overheads if o > 0.001),
        "overhead_gt_0_pct": round(100.0 * sum(1 for o in overheads if o > 0.001) / n, 2) if n else 0.0,
        "overhead_p50": round(overheads[n // 2], 3) if n else None,
        "overhead_p90": round(overheads[int(n * 0.9)], 3) if n else None,
        "overhead_max": round(overheads[-1], 3) if n else None,
        "worst_case": (
            {
                "overhead_sec": round(worst[0], 3),
                "switch_id": worst[1],
                "wall_delta_sec": round(worst[2], 3),
                "poll_length_sec": worst[3],
            }
            if worst else None
        ),
    }
    out = os.path.join(os.path.dirname(__file__), "0-2_gap_quantify.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"\n[written] {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
