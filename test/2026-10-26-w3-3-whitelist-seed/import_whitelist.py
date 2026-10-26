"""W3-3：把 A 类（可直接建）写入全局白名单。走服务层，不直插库。

用法：
  python import_whitelist.py --dry-run   # 只校验，逐条 rollback，不写库
  python import_whitelist.py             # 真写（逐条 commit）
"""
from __future__ import annotations

import csv
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse.db import make_engine, utcnow
from netpulse.errors import ApiError
from netpulse.models import Whitelist
from netpulse.services import create_manual_whitelist

OPERATOR = "W3-3-import-20261026"
OWNER = "W3-3 用户名单 2026-10-26"


def load_password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


def count_whitelist(session) -> int:
    return int(session.scalar(select(func.count()).select_from(Whitelist)) or 0)


def main() -> None:
    dry_run = "--dry-run" in sys.argv
    with (HERE / "buildable.csv").open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r["class"] == "A_可直接建"]

    engine = make_engine(load_password())
    now = utcnow()
    ok = skip = fail = 0
    report = []
    with Session(engine) as session:
        before = count_whitelist(session)
        for r in rows:
            mac = r["mac"]
            body = {"mac_address": mac, "owner": OWNER}
            if (r.get("hostname") or "").strip():
                body["device_name"] = r["hostname"].strip()
            try:
                data = create_manual_whitelist(session, operator=OPERATOR, body=body, now=now)
                if dry_run:
                    session.rollback()
                else:
                    session.commit()
                ok += 1
                report.append({"mac": mac, "result": "ok", "id": data.get("id", ""), "detail": ""})
            except ApiError as exc:
                session.rollback()
                if exc.status == 409:
                    skip += 1
                    report.append({"mac": mac, "result": "skip_exists", "id": "", "detail": exc.message})
                else:
                    fail += 1
                    report.append({"mac": mac, "result": "fail", "id": "", "detail": f"{exc.status}:{exc.message}"})
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                fail += 1
                report.append({"mac": mac, "result": "error", "id": "", "detail": repr(exc)})
        after = count_whitelist(session)

    with (HERE / "import_report.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["mac", "result", "id", "detail"])
        w.writeheader()
        w.writerows(report)

    mode = "DRY-RUN（未写库）" if dry_run else "已写库"
    print(f"模式            : {mode}")
    print(f"待导入 A 类     : {len(rows)}")
    print(f"成功            : {ok}")
    print(f"已存在跳过(409) : {skip}")
    print(f"失败            : {fail}")
    print(f"白名单行数      : {before} -> {after}")
    if fail:
        print("\n失败明细:")
        for r in report:
            if r["result"] in ("fail", "error"):
                print(f"  {r['mac']}  {r['detail']}")


if __name__ == "__main__":
    main()
