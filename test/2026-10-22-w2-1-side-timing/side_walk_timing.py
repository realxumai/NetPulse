"""量一次旁路列（SIDE_COLUMNS）逐列耗时。只读 SNMP，不写库、不下发。

为什么临时写在这里：3-1 真机复测发现 MAC 段只用 36 秒，整轮却被旁路列拖到 19 分钟。
先把「哪一列、哪台」量出来，再决定要不要把旁路列也放进工人池——**不按整轮耗时猜**。
"""

import asyncio
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session

from netpulse.collect_columns import SIDE_COLUMNS
from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.mac_probe import _userdata
from netpulse.main import load_master, load_password
from netpulse.models import Switch
from netpulse.services import _probe_credentials
from netpulse.snmp_walk import walk_column


async def time_columns(credentials, userdata):
    out = []
    for name, base in SIDE_COLUMNS:
        rows = []

        def capture(oid, value, sink=rows):
            sink.append(oid)

        started = time.monotonic()
        try:
            _rows, report = await walk_column(
                credentials, userdata, base, method="bulk", row_sink=capture)
            error = report.get("error")
        except Exception as exc:                       # noqa: BLE001
            report, error = {}, f"{type(exc).__name__}: {exc}"
        out.append({
            "column": name,
            "base": base,
            "seconds": round(time.monotonic() - started, 2),
            "rows": len(rows),
            "completed": bool(report.get("completed")),
            "stop_reason": report.get("stop_reason"),
            "error": error,
        })
    return out


def main(ids):
    keys = load_keys(load_master().decode("ascii"))
    engine = make_engine(load_password())
    try:
        with Session(engine) as session:
            for switch_id in ids:
                switch = session.get(Switch, switch_id)
                if switch is None:
                    print(f"switch {switch_id}: 不存在")
                    continue
                print(f"== {switch_id} {switch.name} {switch.firmware_version} "
                      f"{switch.mac_source}")
                credentials = _probe_credentials(keys, switch)
                started = time.monotonic()
                rows = asyncio.run(time_columns(credentials, _userdata(credentials)))
                for row in rows:
                    print(f"  {row['column']:16} {row['seconds']:6.2f}s "
                          f"rows={row['rows']:5} completed={row['completed']} "
                          f"stop={row['stop_reason']} {row['error'] or ''}")
                print(f"  total {time.monotonic() - started:.2f}s "
                      f"at {datetime.now(timezone.utc).isoformat()}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main([int(arg) for arg in sys.argv[1:]])
