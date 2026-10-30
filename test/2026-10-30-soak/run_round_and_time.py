"""A5：跑一轮手工采集并记墙钟（V7 §2.5.2 定 `P` 用）。

不改任何配置、不下发阻断（`ENFORCE_MODE=off`）。手工轮跑在 API 进程里，
与 beat 轮共用跨进程轮次锁；`round_busy` 时不重试，直接报出来。

用法（仓库根）：

    backend/.venv/bin/python -X utf8 test/2026-10-30-soak/run_round_and_time.py [token]

token 不传时读 `/tmp/np_token`（由 `verify_user.py on` + 登录得到）。
"""

from __future__ import annotations

import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = "http://127.0.0.1:8080"
TOKEN_FILE = Path("/tmp/np_token")


def call(method: str, path: str, body=None, token: str | None = None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def main() -> int:
    token = sys.argv[1] if len(sys.argv) > 1 else TOKEN_FILE.read_text().strip()
    print("W =", call("GET", "/api/v1/wizard/replicas/current", token=token)["data"])
    print("P =", call("GET", "/api/v1/wizard/period", token=token)["data"])

    started = time.monotonic()
    try:
        start = call("POST", "/api/v1/collect/round", {}, token=token)["data"]
    except urllib.error.HTTPError as exc:
        print("start failed:", exc.code, exc.read().decode()[:300])
        return 2
    print("round:", start)
    round_id = start.get("round_id")

    last = 0
    while True:
        time.sleep(2)
        st = call("GET", "/api/v1/collect/round", token=token)["data"]
        if st.get("done") != last:
            last = st.get("done")
            print(f"  ... {last}/{st.get('total')} phase={st.get('phase')} "
                  f"t={time.monotonic() - started:.1f}s")
        if not st.get("running"):
            break
        if time.monotonic() - started > 600:
            print("超过 600 秒仍未结束，停止等待")
            return 3
    wall = time.monotonic() - started
    print(f"\n墙钟 {wall:.1f}s（脚本口径，含 2 秒轮询粒度）")
    print("error:", st.get("error"))
    print("result:", json.dumps(st.get("result"), ensure_ascii=False))

    runs = call("GET", "/api/v1/task-runs?limit=5", token=token)["data"]
    mine = next((r for r in runs if r.get("message", {}).get("round_id") == round_id), None)
    if mine:
        msg = mine.get("message") or {}
        print(f"\ntask_run 口径 duration_sec = {msg.get('duration_sec')}  counts={msg.get('counts')}")
        per = msg.get("per_switch_sec") or {}
        totals = sorted((v.get("mac") or 0) + (v.get("side") or 0) for v in per.values())
        if totals:
            p95 = totals[max(0, int(round(len(totals) * 0.95)) - 1)]
            print(f"逐台 mac+side：台数 {len(totals)}  中位 {statistics.median(totals):.2f}s  "
                  f"p95 {p95:.2f}s  max {totals[-1]:.2f}s")
            print(f"若按 p95×1.2/30 取整 → P_candidate = "
                  f"{int(-(-p95 * 1.2 // 30)) * 30}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
