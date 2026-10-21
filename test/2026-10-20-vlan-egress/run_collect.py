"""跑一轮真机采集（刷新 `mac_count` / 端口运行态）。

## 为什么需要

3-5 选口时用的 `mac_count` 是 **03:47** 那轮采集的结果，已经过了 13 小时。
「这个口上有没有终端」是**能不能动它**的唯一硬条件，不能拿旧数据定。

**只跑采集本身**：默认 `ENFORCE_MODE=off` → 只判定、记 `enforce_held`、**不开 SSH**。
所以这一轮不会碰任何设备的配置。
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.collect_worker import run_collect_round  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402


def main() -> int:
    keys = load_keys(load_master().decode("ascii"))
    now = datetime.now(timezone.utc)
    started = time.time()
    with Session(make_engine(load_password())) as session:
        outcome = run_collect_round(session, now=now, keys=keys)
        session.commit()
    print(f"用时 {time.time() - started:.1f}s")
    for key in ("status", "succeeded", "failed", "duration_sec", "side_skipped"):
        if key in outcome:
            print(f"  {key} = {outcome[key]}")
    message = outcome.get("message") or {}
    if isinstance(message, dict):
        for key in ("duration_sec", "side_skipped", "per_switch_sec"):
            if key in message:
                print(f"  message.{key} = {message[key]}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
