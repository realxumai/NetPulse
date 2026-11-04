"""采样在飞任务，估算单台轮询实际耗时（只读 Redis，不改任何状态）。

用法：
    cd backend && PYTHONPATH=. .venv/bin/python ../test/2026-11-04-capacity-plan/probe_poll.py 110

判据说明：
  `netpulse:collect:inflight` 的值是 `token|started|lease_until`，`started` 是
  **本轮轮询真正开始的时刻**。某台在两帧之间从有到无，说明它跑完了；
  退出时刻取「最后一次看到它的采样时刻」，因此 duration 是**下限**（最多低估 3 秒）。
"""

import json
import sys
import time
from pathlib import Path

from netpulse.host_lock import redis_client

WINDOW = int(sys.argv[1]) if len(sys.argv) > 1 else 110
OUT = Path(__file__).with_name("poll_sample.json")


def main() -> int:
    client = redis_client()
    if client is None:
        print("Redis 不可用，无法采样")
        return 1
    seen: dict[str, list[float]] = {}
    done: list[tuple[str, float]] = []
    started_at = time.time()
    while time.time() - started_at < WINDOW:
        now = time.time()
        cur = {k.decode(): v.decode()
               for k, v in client.hgetall("netpulse:collect:inflight").items()}
        for switch_id, raw in cur.items():
            try:
                _token, began, _lease = raw.split("|")
                began = float(began)
            except ValueError:
                continue
            if switch_id in seen:
                seen[switch_id][2] = now
            else:
                seen[switch_id] = [began, now, now]
        for switch_id in list(seen):
            if switch_id not in cur:
                began, _first, last = seen.pop(switch_id)
                done.append((switch_id, round(last - began, 1)))
        time.sleep(3)

    durations = sorted(d for _, d in done)
    still = {k: round(v[2] - v[0], 1) for k, v in seen.items()}
    payload = {
        "window_sec": round(time.time() - started_at, 1),
        "finished": len(done),
        "durations": durations,
        "still_running": still,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    if durations:
        mid = durations[len(durations) // 2]
        print(f"窗口 {payload['window_sec']}s 内完成 {len(done)} 台")
        print(f"单台耗时 最短 {durations[0]}s 中位 {mid}s 最长 {durations[-1]}s")
    print(f"仍在跑 {len(still)} 台，已跑秒数 {sorted(still.values())[:5]}...")
    if durations:
        print(f"吞吐 ≈ {len(done) / (payload['window_sec'] / 60):.1f} 台/分钟")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
