"""定位 dry_run 崩溃点：只对 3172 的两个口各跑一次 `execute(dry_run=True)`，打全 traceback。

`d10_dry_run.py` 那一轮以 `AttributeError: 'str' object has no attribute 'get'` 结束，
并且整轮被回滚（`events_total` 一行都没加）。这里把链路拆开单跑，看它是断在
「判定层 → 执行器」的哪一步。**只读**：dry_run 不写库、不发命令。
"""

from __future__ import annotations

import os
import sys
import traceback

os.environ["ENFORCE_MODE"] = "dry_run"

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import select  # noqa: E402

from netpulse import db, main, models  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import utcnow  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse import enforce_service  # noqa: E402
from netpulse.enforce_plan import KIND_ENQUEUE, Decision  # noqa: E402

TARGETS = [
    ("GigabitEthernet0/0/2", 8, "a8:4a:63:0f:d5:1a"),
    ("GigabitEthernet0/0/3", 9, "24:97:ed:1b:d3:29"),
]


def main_() -> int:
    engine = db.make_engine(main.load_password())
    keys = load_keys(main.load_master().decode("ascii"))
    with db.Session(engine) as s:
        sw = s.scalars(select(models.Switch).where(models.Switch.ip_address == "192.127.241.27")).one()
        pool = enforce_service.ChannelPool([sw], keys=keys)
        ctx = enforce_service.EnforceContext(
            session=s, open_blocks={},
            firmware_by_switch={sw.id: sw.firmware_version},
            operator="d10-dry-probe", now=utcnow(), dry_run=True,
        )
        for port_name, ifx, mac in TARGETS:
            decision = Decision(
                mac=mac, switch_id=sw.id, port_ifindex=ifx, port_name=port_name,
                port_role="user", kind=KIND_ENQUEUE, reason="unauthorized",
                policy_id=454, requested_action="shutdown", action_taken="shutdown",
            )
            print(f"\n===== {port_name} =====")
            try:
                out = enforce_service.run_enforce([decision], channel_for=pool, context=ctx)
                print("outcome:", out["mode"], out["dry_run"], out["failed"])
                for item in out["results"]:
                    print("  result=", item["result"], "reason=", item["reason"])
                    print("  detail=", item["detail"])
                    print("  commands=", item["commands"])
                    snap = item.get("snapshot")
                    print("  snapshot=", (snap if not isinstance(snap, dict)
                                          else {k: snap[k] for k in list(snap)[:8]}))
                print("  events:", [e.get("event_type") for e in
                                    enforce_service.outcome_events(out)])
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        pool.close()
        s.rollback()   # 什么都不留
    return 0


if __name__ == "__main__":
    raise SystemExit(main_())
