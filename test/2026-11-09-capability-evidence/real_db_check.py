"""§30.11 真库只读验收：能力自检页「配置证据」口径（2026-11-09）。

**完全只读**：用生产同款 app（`main.build()`）+ 真达梦库 + 临时会话，
GET 一次 `/api/v1/switch-capabilities`，不连设备、不写库、不发备份。

要证明的是用户报的那个现象被修掉：
一键备份后 76 台成功读取、只有 2 台配置变了（新版本行），其余台
`config_backups.created_at` 停在 21 天前但 `switches.last_backup_time`
是刚才。旧口径按版本时间判 → 74 台「超龄，能力读数不可当真」；
新口径按「证据时刻 = max(版本, 核实)」判 → 只剩真正没核对过的台。

用法：cd /opt/test/NetPulse/backend && .venv/bin/python \
    ../test/2026-11-09-capability-evidence/real_db_check.py
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend", "tests"))

from asgi_support import call  # noqa: E402
from netpulse.auth import issue_session  # noqa: E402
from netpulse.db import utcnow  # noqa: E402
from netpulse.main import build, load_master  # noqa: E402

app = build()
token = issue_session("admin", load_master(), datetime.now(timezone.utc))
status, _, body = call(app, method="GET", path="/api/v1/switch-capabilities",
                       headers={"authorization": "Bearer " + token})
assert status == 200, "端点没返回 200：%s %s" % (status, body[:300])
data = json.loads(body)["data"]
rows = data["rows"]
summary = data["summary"]
now = utcnow()

# 旧口径：只看 `backup_at`（版本时间）超过 7 天，或压根没备份。
def stale_by_version(row):
    if not row["backup_at"]:
        return True
    stamp = datetime.strptime(row["backup_at"], "%Y-%m-%dT%H:%M:%SZ")
    return now - stamp > timedelta(days=data["backup_stale_days"])

old_count = sum(1 for row in rows if stale_by_version(row))
verified = [row for row in rows if row["unchanged_verified"]]
cleared = [row for row in rows if stale_by_version(row) and not row["backup_stale"]]

print("在册 %d 台 | 阈值 %d 天" % (summary["total"], data["backup_stale_days"]))
print("旧口径（只看版本时间）超龄/缺失 : %d" % old_count)
print("新口径 summary.stale_backup     : %d" % summary["stale_backup"])
print("「版本旧但刚核对过」台数       : %d" % len(verified))
print("被纠正（旧口径超龄→不再超龄）  : %d" % len(cleared))
print()
print("抽查 3 台：")
for row in rows[:3]:
    print("  %-24s 版本=%s 核实=%s 证据=%s 未变已核对=%s 超龄=%s" % (
        row["name"][:24], row["backup_at"], row["verified_at"],
        row["evidence_at"], row["unchanged_verified"], row["backup_stale"]))
print()
for row in [r for r in rows if r["backup_stale"]][:4]:
    print("  仍超龄：%s 版本=%s 核实=%s 距证据 %s 天" % (
        row["name"], row["backup_at"], row["verified_at"],
        row["evidence_age_days"]))

checks = []
checks.append(("端点 200 且行数与汇总一致", status == 200 and len(rows) == summary["total"]))
checks.append(("新口径确实比旧口径少", summary["stale_backup"] < old_count))
checks.append(("确实存在「版本旧但已核对」的台", len(verified) > 0))
checks.append(("被纠正的台就是刚核对过的台", len(cleared) > 0 and
               all(r["unchanged_verified"] for r in cleared)))
checks.append(("所有「未变已核对」都不再标超龄",
               all(not r["backup_stale"] for r in verified)))
checks.append(("版本时间没被核实时刻覆盖",
               all(r["unchanged_verified"] is False or r["backup_at"] < r["verified_at"]
                   for r in rows)))
checks.append(("证据时刻 = 核实时刻（对已核对台）",
               all(r["evidence_at"] == r["verified_at"] for r in verified)))
checks.append(("无备份行仍算「缺失」",
               all(r["backup_stale"] is False and r["evidence_at"] is None
                   for r in rows if not r["backup_at"])))

failed = [name for name, ok in checks if not ok]
print()
for name, ok in checks:
    print(("OK   " if ok else "FAIL ") + name)
print("\n%s（真库只读，未连设备、未写库）" %
      ("全部通过" if not failed else "失败 %d 条：%s" % (len(failed), failed)))
sys.exit(1 if failed else 0)
