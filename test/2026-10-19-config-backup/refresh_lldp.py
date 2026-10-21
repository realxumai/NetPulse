"""重读 LLDP，把邻居对上 ifIndex。只读 SNMP，不改端口角色，不改链路字段。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.collect_worker import refresh_lldp_neighbors  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401, E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        ids = [
            int(row)
            for row in session.scalars(
                select(Switch.id).where(Switch.vendor == "huawei", Switch.is_active == True).order_by(Switch.id)
            )
        ]
    failed = 0
    for switch_id in ids:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        with Session(engine) as session:
            switch = session.get(Switch, switch_id)
            try:
                data = refresh_lldp_neighbors(
                    session, switch_id, _probe_credentials(keys, switch), now,
                )
                if data.get("ok"):
                    session.commit()
                else:
                    session.rollback()
                    failed += 1
            except Exception as exc:
                session.rollback()
                failed += 1
                data = {"ok": False, "reason": exc.__class__.__name__}
        print(json.dumps({"switch_id": switch_id, **data}, ensure_ascii=False), flush=True)
    engine.dispose()
    print(f"done {len(ids)} failed {failed}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
