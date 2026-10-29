# -*- coding: utf-8 -*-
"""在开发库（dm8-NetPulse）上执行 sql/dm8/016_switch_status.sql。

逐句拆分执行；达梦的增量脚本没有过程块，`;` 在行尾即可安全切分。
只做加法（两张新表 + switches 三列 + 一个索引），不动任何既有列与数据。
"""
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, "backend")

import netpulse.dm_dialect  # noqa: F401,E402  方言靠 import 注册
from sqlalchemy import text  # noqa: E402

from netpulse.db import make_engine  # noqa: E402

from pathlib import Path  # noqa: E402



PASSWORD = Path("dm8/netpulse.pwd").read_text(encoding="utf-8").strip()
SQL = Path("sql/dm8/016_switch_status.sql").read_text(encoding="utf-8")

engine = make_engine(PASSWORD)
statements = []
buffer = []
for line in SQL.splitlines():
    if line.strip().startswith("--"):
        continue
    buffer.append(line)
    if line.rstrip().endswith(";"):
        statements.append("\n".join(buffer).strip().rstrip(";"))
        buffer = []
if buffer and "\n".join(buffer).strip():
    statements.append("\n".join(buffer).strip())

print(f"statements: {len(statements)}")
with engine.connect() as conn:
    for index, statement in enumerate(statements, 1):
        head = " ".join(statement.split())[:70]
        try:
            conn.exec_driver_sql(statement)
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            if "已存在" in message or "already exists" in message or "-2116" in message:
                print(f"[{index}] skip {head} (已存在)")
                continue
            print(f"[{index}] FAIL {head} -> {type(exc).__name__}: {exc}")
            raise
        print(f"[{index}] ok   {head}")
    conn.commit()

with engine.connect() as conn:
    tables = conn.execute(text(
        "SELECT COUNT(*) FROM user_tables WHERE table_name IN "
        "('SWITCH_STATUS','SWITCH_STATUS_HISTORY')")).scalar()
    columns = conn.execute(text(
        "SELECT COUNT(*) FROM user_tab_columns WHERE table_name='SWITCHES' AND "
        "column_name IN ('COLLECT_PAUSED','COLLECT_PAUSED_AT','COLLECT_PAUSED_NOTE')")).scalar()
    print(f"tables={tables} columns={columns}")
