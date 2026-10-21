"""全网读一次 display current-configuration。

只读。不进 system-view，不保存。成功的台写入 config_backups，并按原文修正链路字段。
不改 role。原文不落盘。
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401, E402
from netpulse.errors import ApiError  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import backup_switch_config  # noqa: E402

OUT = Path(__file__).resolve().parent / "fleet.json"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    rows = []
    with Session(engine) as session:
        ids = list(session.scalars(
            select(Switch.id).where(Switch.vendor == "huawei", Switch.is_active == True).order_by(Switch.id)
        ))
    print(f"targets {len(ids)}", flush=True)
    for switch_id in ids:
        started = time.monotonic()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        row = {"switch_id": int(switch_id)}
        with Session(engine) as session:
            try:
                data = backup_switch_config(
                    session,
                    operator="config-backup",
                    switch_id=int(switch_id),
                    keys=keys,
                    now=now,
                )
                session.commit()
                row.update({
                    "name": data["name"],
                    "stored": data["stored"],
                    "checksum": data["checksum"],
                    "size_bytes": data["size_bytes"],
                    "ports_updated": data["ports_updated"],
                    "ports_unmatched": data["ports_unmatched"],
                    "link_counts": data["link_counts"],
                })
            except ApiError as exc:
                session.rollback()
                row["error"] = exc.message
            except Exception as exc:
                session.rollback()
                row["error"] = exc.__class__.__name__
        row["seconds"] = round(time.monotonic() - started, 2)
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    engine.dispose()
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    failed = sum(1 for row in rows if row.get("error"))
    print(f"done {len(rows)} failed {failed}", flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
