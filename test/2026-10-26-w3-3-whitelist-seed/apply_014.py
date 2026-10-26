"""执行 sql/dm8/014_whitelist_attrs.sql（一次性）。逐条执行并打印结果。"""

import sys

sys.path.insert(0, r"D:\test\NetPulse\backend")

import netpulse.dm_dialect  # noqa: F401  注册达梦方言
from sqlalchemy import text

from netpulse.db import make_engine
from netpulse.main import load_password


STATEMENTS = [
    "ALTER TABLE whitelists ADD COLUMN device_model VARCHAR(300)",
    "ALTER TABLE whitelists ADD COLUMN location VARCHAR(300)",
    "ALTER TABLE whitelists ADD COLUMN asset_code VARCHAR(150)",
    "ALTER TABLE whitelists ADD COLUMN remark VARCHAR(600)",
]


def main() -> int:
    engine = make_engine(load_password())
    with engine.connect() as conn:
        existing = {
            row[0].lower()
            for row in conn.execute(
                text(
                    "SELECT COLUMN_NAME FROM ALL_TAB_COLUMNS "
                    "WHERE TABLE_NAME = 'whitelists'"
                )
            )
        }
        print("现有列:", sorted(existing))
        for stmt in STATEMENTS:
            col = stmt.split()[-2].lower()
            if col in existing:
                print(f"跳过（已存在）: {col}")
                continue
            try:
                conn.execute(text(stmt))
                conn.commit()
                print(f"已添加: {col}")
            except Exception as exc:  # noqa: BLE001
                conn.rollback()
                print(f"失败: {col} -> {exc.__class__.__name__}: {exc}")
                return 1
        total = conn.execute(text("SELECT COUNT(*) FROM whitelists")).scalar()
        cols = conn.execute(
            text(
                "SELECT COLUMN_NAME, DATA_TYPE, DATA_LENGTH FROM ALL_TAB_COLUMNS "
                "WHERE TABLE_NAME = 'whitelists' ORDER BY COLUMN_ID"
            )
        ).all()
        print(f"\nwhitelists 行数 = {total}")
        for name, dtype, length in cols:
            print(f"  {name:22s} {dtype:12s} {length}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
