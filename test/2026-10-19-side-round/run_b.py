"""重探四台 mac_source。只读。SNMP 没有行时才会开 SSH 跑 display mac-address。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401, E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.services import probe_mac_source  # noqa: E402

IDS = (2877, 2882, 2885, 2891)
OUT = Path(__file__).resolve().parent / "b_reprobe.json"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = []
    with Session(engine) as session:
        try:
            for switch_id in IDS:
                data = probe_mac_source(
                    session, operator="side-round", switch_id=switch_id, keys=keys, now=now,
                )
                session.commit()
                row = {
                    "switch_id": data["switch_id"],
                    "mac_source": data["mac_source"],
                    "probed": data.get("probed", True),
                    "reason": data.get("reason"),
                    "firmware": data.get("firmware"),
                    "name": data.get("name"),
                }
                rows.append(row)
                print(json.dumps(row, ensure_ascii=False), flush=True)
        except Exception:
            session.rollback()
            raise
    engine.dispose()
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
