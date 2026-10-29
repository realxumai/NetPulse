"""达梦布尔字面量探针：`.is_(True)` 到底编译成什么、真库认不认。

只做只读 `SELECT … LIMIT 1`，不写任何表、不下发任何设备命令。

跑法（在 `backend/` 下，用生产同一套 venv）：
    ../backend/.venv/bin/python ../test/2026-10-28-p0-plan/dm_boolean_literal.py
"""

from __future__ import annotations

import pathlib
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BACKEND = pathlib.Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select  # noqa: E402

from netpulse import models as m  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: E402


def password() -> str:
    return (BACKEND.parent / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


CASES = (
    ("is_(True)", select(m.Switch.id).where(m.Switch.is_active.is_(True)).limit(1)),
    ("== True", select(m.Switch.id).where(m.Switch.is_active == True).limit(1)),  # noqa: E712
    ("is_(False)", select(m.Switch.id).where(m.Switch.admission_exempt.is_(False)).limit(1)),
    ("== False", select(m.Switch.id).where(m.Switch.admission_exempt == False).limit(1)),  # noqa: E712
    ("is_(None) DateTime", select(m.Whitelist.id).where(m.Whitelist.valid_to.is_(None)).limit(1)),
)


def main() -> int:
    dialect = DMDialect()
    print(f"supports_native_boolean = {dialect.supports_native_boolean}")
    engine = make_engine(password())
    with engine.connect() as conn:
        for label, stmt in CASES:
            sql = str(stmt.compile(dialect=dialect))
            tail = sql.split("WHERE", 1)[-1].strip().splitlines()[0]
            try:
                rows = len(conn.execute(stmt).fetchall())
                print(f"{label:18s} | {tail:44s} | 通过 rows={rows}")
            except Exception as exc:  # noqa: BLE001 - 探针要把原始报错留着
                print(f"{label:18s} | {tail:44s} | 报错 {str(exc).splitlines()[0][:90]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
