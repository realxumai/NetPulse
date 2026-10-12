"""列出开发库里的登录用户，只列用户名与状态，不碰口令。"""

import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import text  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402


def main() -> int:
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with eng.connect() as conn:
        cols = [r[0] for r in conn.execute(text(
            "SELECT COLUMN_NAME FROM USER_TAB_COLUMNS "
            " WHERE TABLE_NAME = 'USERS' ORDER BY COLUMN_ID")).fetchall()]
        print("users 表列：", ", ".join(c.lower() for c in cols))
        rows = conn.execute(text(
            "SELECT username FROM users ORDER BY username")).fetchall()
    print(f"\n共 {len(rows)} 个用户：")
    for r in rows:
        print(f"   {r[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
