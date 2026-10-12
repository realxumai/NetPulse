"""临时探针：删除本次验证前用 PowerShell 建出的乱码交换机行。用后即删。"""

from pathlib import Path

from sqlalchemy import text

from netpulse.db import make_engine
from netpulse.dm_dialect import DMDialect  # noqa: F401

pw = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip()
engine = make_engine(pw)
with engine.begin() as conn:
    rows = conn.execute(
        text("select id, name, ip_address from switches where ip_address like '10.255.9.%'")
    ).all()
    print("待清理:", [tuple(r) for r in rows])
    conn.execute(text("delete from switch_ports where switch_id in "
                      "(select id from switches where ip_address like '10.255.9.%')"))
    conn.execute(text("delete from switches where ip_address like '10.255.9.%'"))
    left = conn.execute(
        text("select count(*) from switches where ip_address like '10.255.9.%'")
    ).scalar()
    print("剩余:", left)
