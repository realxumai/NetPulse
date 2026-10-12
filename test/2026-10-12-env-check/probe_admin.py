"""临时探针：确认 admin 账号口令是否仍是初始值。用后即删。不打印口令原文。"""

from pathlib import Path

from sqlalchemy import text

from netpulse.auth import verify_password
from netpulse.db import make_engine
from netpulse.dm_dialect import DMDialect  # noqa: F401

pw = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip()
engine = make_engine(pw)
with engine.connect() as conn:
    row = conn.execute(
        text("select username, is_active, password_hash from users where username = 'admin'")
    ).one()
    print("username:", row[0], "| is_active:", row[1])
    print("scheme:", row[2].split("$")[0], "| rounds:", row[2].split("$")[1])
    print("验证 admin/admin :", verify_password("admin", row[2]))
    changes = conn.execute(
        text("select id, to_char(created_at), detail from audit_logs where action = 'change_password' order by id")
    ).all()
    print("change_password 审计行:", [tuple(c) for c in changes])
