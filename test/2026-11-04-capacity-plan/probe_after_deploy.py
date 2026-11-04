"""部署后验收：prefork 到底有没有把单台耗时压下来（NOTES §8.7）。

只读，不写任何业务表。读三样东西：
  1. 近 N 分钟 `poll_switch` 的 `phase_sec` 中位（fetch + side）
  2. 同窗口 `status=timeout` 的条数
  3. `switch_status.observed_at` 的年龄中位（= 采样间隔的实测值）

用法：
    cd backend && PYTHONPATH=. .venv/bin/python \
        ../test/2026-11-04-capacity-plan/probe_after_deploy.py [分钟数]
"""

import json
import statistics
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from netpulse.db import make_engine
from netpulse.main import load_password


def pct(values, q):
    if not values:
        return None
    xs = sorted(values)
    idx = min(len(xs) - 1, int(round((len(xs) - 1) * q)))
    return xs[idx]


def fmt(v, unit="s"):
    return "—" if v is None else f"{v:.1f}{unit}"


def main() -> int:
    minutes = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    # **必须用 UTC**：`task_runs.started_at` / `switch_status.observed_at` 存的是
    # `datetime.now(timezone.utc)`，而 DM 的 `sysdate` 是本地时间（东八区）。
    # 拿本地时间去比，会得到「8 小时前刚采过」这种假结论。
    utc_now = datetime.now(timezone.utc).replace(tzinfo=None)
    since = utc_now - timedelta(minutes=minutes)
    engine = make_engine(load_password())
    try:
        with Session(engine) as s:
            rows = s.execute(text(
                "select id, switch_id, status, message, started_at, finished_at "
                "from task_runs where task_name = 'collect_switch' "
                "and started_at >= :since order by id desc"), {"since": since}).fetchall()

            fetch, side, task, mac = [], [], [], []
            statuses = {}
            for _id, _sw, st, msg, _a, _b in rows:
                statuses[st] = statuses.get(st, 0) + 1
                if not msg:
                    continue
                try:
                    doc = json.loads(msg if isinstance(msg, str) else str(msg))
                except Exception:
                    continue
                ph = doc.get("phase_sec") or {}
                if isinstance(ph.get("fetch"), (int, float)):
                    fetch.append(float(ph["fetch"]))
                if isinstance(ph.get("side"), (int, float)):
                    side.append(float(ph["side"]))
                if isinstance(doc.get("task_seconds"), (int, float)):
                    task.append(float(doc["task_seconds"]))
                if isinstance(doc.get("mac_seconds"), (int, float)):
                    mac.append(float(doc["mac_seconds"]))

            print(f"窗口：近 {minutes} 分钟   任务条数：{len(rows)}   status 分布：{statuses}")
            for label, xs in (("fetch", fetch), ("side", side),
                              ("fetch+side", [a + b for a, b in zip(fetch, side)]),
                              ("mac", mac), ("task_seconds(墙钟)", task)):
                print(f"  {label:20s} n={len(xs):4d}  中位 {fmt(pct(xs, .5)):>9s}  "
                      f"p90 {fmt(pct(xs, .9)):>9s}  max {fmt(max(xs) if xs else None):>9s}")

            seen = s.execute(text(
                "select switch_id, observed_at from switch_status")).fetchall()
            ages = [ (utc_now - ob).total_seconds() for _sw, ob in seen if ob is not None ]
            print(f"\n采样间隔（observed_at 年龄，n={len(ages)}）："
                  f"中位 {fmt(statistics.median(ages) if ages else None)}  "
                  f"p90 {fmt(pct(ages, .9))}  max {fmt(max(ages) if ages else None)}")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
