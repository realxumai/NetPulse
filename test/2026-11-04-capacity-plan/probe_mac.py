"""对真机做**只读** MAC 表计时（FDB 阶梯），配合 probe_columns.py 拼出单台总耗时。

只发 SNMP walk，不结算、不写库。

用法：
    cd backend && PYTHONPATH=. .venv/bin/python ../test/2026-11-04-capacity-plan/probe_mac.py <switch_id> [...]
"""

import asyncio
import sys
import time

from sqlalchemy.orm import Session

from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.main import load_master, load_password
from netpulse.mac_probe import _userdata
from netpulse.models import Switch
from netpulse.services import _probe_credentials
from netpulse.snmp_source import TIERS
from netpulse.snmp_walk import walk_column


async def time_tier(credentials: dict, bases, label: str):
    userdata = _userdata(credentials)
    for base in bases:
        sink: list = []
        started = time.monotonic()
        try:
            rows, report = await walk_column(
                credentials, userdata, base, method="bulk",
                row_sink=lambda oid, value, sink=sink: sink.append(1))
            reason = report.get("stop_reason") or "completed"
            count = len(rows) if rows is not None else len(sink)
        except Exception as exc:                     # noqa: BLE001
            reason, count = f"exception {type(exc).__name__}", 0
        print(f"  {label:14s} {base:30s} {time.monotonic() - started:7.2f}s "
              f"{count:6d} 行  {reason}", flush=True)


def main(ids):
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        for switch_id in ids:
            switch = session.get(Switch, switch_id)
            if switch is None:
                continue
            credentials = _probe_credentials(keys, switch)
            print(f"\n== switch {switch.id} {switch.name} "
                  f"(mac_source={switch.mac_source}) ==", flush=True)
            began = time.monotonic()
            for label, bases, _kind in TIERS:
                asyncio.run(time_tier(credentials, bases, label))
            print(f"  MAC 段合计 {time.monotonic() - began:.1f}s", flush=True)
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main([int(x) for x in sys.argv[1:]] or [1]))
