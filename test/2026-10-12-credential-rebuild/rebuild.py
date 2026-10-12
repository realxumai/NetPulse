"""重建空库：先删全部表，再逐句执行 sql/dm8/001_schema.sql，然后验证。

不经过 disql，直接用 dmPython 执行语句，因此不受 GBK 预扫描影响。
只删 NETPULSE 用户自己 schema 下的表，不碰 SYSDBA。
"""

import os
import re
import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from sqlalchemy import text  # noqa: E402


def password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


def strip_comments(sql: str) -> str:
    """去掉整行与行尾的 -- 注释。脚本里的字符串不含 --，安全。"""
    out = []
    for line in sql.splitlines():
        cut = line.find("--")
        out.append(line[:cut] if cut >= 0 else line)
    return "\n".join(out)


def split_statements(sql: str) -> list[str]:
    body = strip_comments(sql)
    return [part.strip() for part in body.split(";") if part.strip()]


def drop_all(engine) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT TABLE_NAME FROM USER_TABLES")).fetchall()
        conn.commit()
    names = [str(r[0]) for r in rows]
    for name in names:
        with engine.connect() as conn:
            conn.execute(text(f'DROP TABLE "{name}" CASCADE'))
            conn.commit()
    return names


def create_all(engine, statements: list[str]) -> None:
    for index, statement in enumerate(statements, start=1):
        with engine.connect() as conn:
            conn.execute(text(statement))
            conn.commit()
        head = " ".join(statement.split())[:70]
        print(f"  [{index:>2}/{len(statements)}] {head}")


def verify(engine) -> list[str]:
    with engine.connect() as conn:
        tables = [str(r[0]).lower() for r in conn.execute(
            text("SELECT TABLE_NAME FROM USER_TABLES ORDER BY TABLE_NAME")).fetchall()]
        admin = conn.execute(
            text("SELECT COUNT(*) FROM users WHERE username = 'admin'")).fetchone()
        conn.commit()
    print(f"tables = {len(tables)}")
    print(f"admin rows = {int(admin[0])}")
    return tables


def main() -> int:
    engine = make_engine(password())
    script = (ROOT / "sql" / "dm8" / "001_schema.sql").read_text(encoding="utf-8")
    statements = split_statements(script)
    print(f"statements = {len(statements)}")

    dropped = drop_all(engine)
    print(f"dropped {len(dropped)} tables")

    create_all(engine, statements)
    tables = verify(engine)

    required = {"credential_profiles", "switches", "users"}
    missing = required - set(tables)
    if missing or len(tables) != 26:
        print("FAIL: unexpected table set", sorted(missing), len(tables))
        return 1
    print("OK: 26 tables, credential_profiles present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())