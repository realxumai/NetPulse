"""临时探针：查 change_password 审计行来源，确认测试失败是否为历史残留。用后即删。"""

from pathlib import Path

from sqlalchemy import text

from netpulse.db import make_engine
from netpulse.dm_dialect import DMDialect  # noqa: F401

pw = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip()
engine = make_engine(pw)
with engine.connect() as conn:
    rows = conn.execute(
        text(
            "select id, action, username, detail, created_at "
            "from audit_logs where action = 'change_password' order by id"
        )
    ).all()
    print("change_password 行数:", len(rows))
    for r in rows:
        print(" ", tuple(r))
    users = conn.execute(text("select id, username, is_active from users order by id")).all()
    print("users:", [tuple(u) for u in users])
