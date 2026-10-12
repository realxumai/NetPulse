"""临时探针：确认当前库里 credential_profiles 与 switches 新列是否已就位。用后即删。"""

from pathlib import Path

from sqlalchemy import text

from netpulse.db import make_engine
from netpulse.dm_dialect import DMDialect  # noqa: F401

pw = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip()
engine = make_engine(pw)
with engine.connect() as conn:
    has_table = conn.execute(
        text("select count(*) from user_tables where table_name = 'CREDENTIAL_PROFILES'")
    ).scalar()
    print("credential_profiles 表存在:", has_table)
    if has_table:
        print("档案行数:", conn.execute(text("select count(*) from credential_profiles")).scalar())
        cols = conn.execute(
            text("select column_name from user_tab_columns where table_name = 'CREDENTIAL_PROFILES' "
                 "order by column_id")
        ).all()
        print("档案列:", [c[0] for c in cols])
    sw_cols = [c[0] for c in conn.execute(
        text("select column_name from user_tab_columns where table_name = 'SWITCHES' order by column_id")
    ).all()]
    for name in ("SNMP_PROFILE_ID", "SSH_PROFILE_ID", "SNMP_PROFILE_REVISION",
                 "SSH_PROFILE_REVISION", "CREDENTIAL_RESOLVED_AT"):
        print(f"switches.{name}:", name in sw_cols)
    print("switches 行数:", conn.execute(text("select count(*) from switches")).scalar())
