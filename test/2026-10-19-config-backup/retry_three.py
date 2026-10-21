"""补读 V100 上 sysname 缩进的三台。只读。"""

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
from netpulse.errors import ApiError  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.services import backup_switch_config  # noqa: E402

IDS = (319, 820, 822)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    failed = 0
    for switch_id in IDS:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        with Session(engine) as session:
            try:
                data = backup_switch_config(
                    session, operator="config-backup", switch_id=switch_id, keys=keys, now=now,
                )
                session.commit()
                row = {
                    "switch_id": switch_id,
                    "name": data["name"],
                    "stored": data["stored"],
                    "ports_updated": data["ports_updated"],
                    "link_counts": data["link_counts"],
                }
            except ApiError as exc:
                session.rollback()
                failed += 1
                row = {"switch_id": switch_id, "error": exc.message}
        print(json.dumps(row, ensure_ascii=False), flush=True)
    engine.dispose()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
