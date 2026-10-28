"""N1-1：跑一轮新鲜采集（只读 SNMP），跑完自动汇总。

安全前提：
  - `ENFORCE_MODE` 不设置 → 默认 `off`，`_dispatch_enforce` 不会被调用（见
    `collect_worker` 里那句「只在 mode != 'off' 时调用」），所以本轮**不下发任何命令**。
  - `SNMP_COLLECT_ENABLED` 与本脚本无关：那是 beat 周期开关，本脚本直接调一轮。

用法：backend/.venv/bin/python test/2026-10-27-progress-review/run_collect_once.py
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]  # 仓库根（与 main.ROOT 同口径）
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import text  # noqa: E402

from netpulse import main  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.manual_collect import ManualCollector  # noqa: E402


def snapshot(engine, tag: str) -> dict:
    """采集前后各取一次关键计数，用来看这一轮改变了什么。"""
    out: dict = {}
    with engine.connect() as c:
        def one(sql: str):
            try:
                return c.execute(text(sql)).scalar()
            except Exception as exc:  # 列名不对不该让整个脚本挂掉
                return f"ERR:{str(exc)[:60]}"
        out["events_total"] = one("select count(*) from detection_events")
        out["unauth_total"] = one("select count(*) from detection_events where event_type='unauthorized'")
        out["flap_total"] = one("select count(*) from detection_events where event_type='mac_flap'")
        out["flap_macs"] = one("select count(distinct mac_address) from detection_events where event_type='mac_flap'")
        out["last_event"] = one("select max(created_at) from detection_events")
        out["last_poll"] = one("select max(last_poll_time) from switch_ports")
        out["last_collect"] = one("select max(last_collect_time) from switches")
        out["ledger"] = one("select count(*) from device_ledger")
        out["ledger_located"] = one("select count(*) from device_ledger where current_switch_id is not null")
        out["switches"] = one("select count(*) from switches where is_active=1")
        out["ports"] = one("select count(*) from switch_ports")
        out["svis"] = one("select count(*) from switch_svis")
        out["lldp"] = one("select count(*) from lldp_neighbors")
        out["unknown_role"] = one("select count(*) from switch_ports where role='unknown'")
    print(f"\n########## {tag} ##########")
    for k, v in out.items():
        print(f"  {k:16} {v}")
    return out


def main_() -> int:
    master = main.load_master()
    keys = load_keys(master.decode("ascii"))
    engine = make_engine(main.load_password())

    before = snapshot(engine, "采集前")

    collector = ManualCollector(engine, keys)
    started = collector.start(operator="n1-fresh-collect", now=datetime.now(timezone.utc))
    print(f"\n已启动：{started}")

    deadline = time.monotonic() + 30 * 60
    last_print = 0.0
    while time.monotonic() < deadline:
        time.sleep(2)
        state = collector.status()
        phase, done, total = state.get("phase"), state.get("done"), state.get("total")
        if time.monotonic() - last_print > 10:
            print(f"  [{phase}] {done}/{total} 台", flush=True)
            last_print = time.monotonic()
        if not state.get("running"):
            print(f"\n本轮结束：phase={phase} error={state.get('error')}")
            print(f"result = {state.get('result')}")
            break
    else:
        print("\n!! 超过 30 分钟仍未结束，脚本退出（采集线程随进程结束）")
        return 2

    after = snapshot(engine, "采集后")

    print("\n########## 变化 ##########")
    for k in before:
        b, a = before[k], after[k]
        if b != a:
            print(f"  {k:16} {b}  ->  {a}")
    print("  （未列出的项无变化）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_())
