"""2026-10-17 只读：开发库现状盘点（表、列、行数、固件分布）。

**为什么要查**：`switches.snmp_engine_id` 在 `sql/dm8/007_snmp_engine_id.sql` 里建了，
但 `models.py` 的 `Switch` 没有这一列（`00_readonly_probe.py` 实测抛
`AttributeError: 'Switch' object has no attribute 'snmp_engine_id'`）。
要分清是「脚本没建表」还是「ORM 落后于表」。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.dm_client import prepare as dm_prepare  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.db import make_engine  # noqa: E402

WATCH = [
    "BLOCK_RECORDS",
    "PORT_CONFIG_SNAPSHOTS",
    "DETECTION_EVENTS",
    "BLOCK_POLICIES",
    "SWITCH_PORTS",
    "DEVICE_LOCATION_HISTORY",
    "SWITCH_SVIS",
]


def main() -> None:
    from sqlalchemy import text

    dm_prepare()
    pw = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    engine = make_engine(pw)
    out: dict = {}
    with engine.connect() as c:
        tables = [r[0].upper() for r in c.execute(text("select table_name from user_tables")).fetchall()]
        out["table_count"] = len(tables)
        cols = [
            r[0].upper()
            for r in c.execute(
                text("select column_name from user_tab_columns where table_name='SWITCHES'")
            ).fetchall()
        ]
        out["switches_column_count"] = len(cols)
        out["snmp_engine_id_in_table"] = "SNMP_ENGINE_ID" in cols
        out["watch"] = {}
        for t in WATCH:
            if t in tables:
                out["watch"][t] = c.execute(text(f"select count(*) from {t}")).scalar()
            else:
                out["watch"][t] = "缺表"
        out["switch_count"] = c.execute(text("select count(*) from SWITCHES")).scalar()
        out["firmware"] = [
            [r[0], r[1]]
            for r in c.execute(
                text(
                    "select firmware_version, count(*) from SWITCHES "
                    "group by firmware_version order by 2 desc"
                )
            ).fetchall()
        ]
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()