#!/usr/bin/env python3
"""第一步：**只读**。向服务层要「解除结论 / 补偿草稿」。

`run_release` 按 §5.6.2 只从设备读当前配置，**一条命令都不发**：
- 配置与快照一致 → `released=true`；
- 不一致 → 只给草稿（`undo shutdown`），由人决定要不要下发。

用法（要 `ENFORCE_MODE` 不是 off，否则服务直接 409 enforce_off）：
    cd backend && .venv/bin/python ../test/2026-11-02-admission-pilot-3172/release_step1_draft.py
"""

import json
import os
import sys
from datetime import datetime, timezone

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse import db, main  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402  必须先注册达梦方言
from netpulse.release_service import run_release  # noqa: E402

RECORD_ID = int(os.environ.get("RECORD_ID", "476"))

engine = db.make_engine(main.load_password())
keys = load_keys(main.load_master().decode("ascii"))
with Session(engine) as session:
    out = run_release(session, RECORD_ID, operator="admin",
                      now=datetime.now(timezone.utc), keys=keys)
    session.commit()
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
engine.dispose()
