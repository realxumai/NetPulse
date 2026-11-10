"""§30.16 真库只读端到端：安全名预填字段 + 两个新端点的闸门。

**只读，不连设备**：
- 能力端点读的是真库里的 `switches.snmp_v3_user` 与最新一份配置备份；
- `:verify` 用一个不存在的票号，必须在「找票」这一步就 404，绝不进设备分支；
- `:save` 不带 `confirm` 必须 400；带 confirm 但 switch_id 不存在必须 404，
  同样在连接设备之前拒绝。

用法（backend 目录）：
    .venv/bin/python ../test/2026-11-09-trap-post-apply/backend_e2e.py
"""

import json
import os
import sys
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend", "tests"))

from asgi_support import call  # noqa: E402
from netpulse.auth import issue_session  # noqa: E402
from netpulse.main import build, load_master  # noqa: E402

OK = 0
BAD = 0


def check(name, ok, extra=""):
    global OK, BAD
    if ok:
        OK += 1
        print(f"OK   {name}")
    else:
        BAD += 1
        print(f"FAIL {name} — {extra}")


def main():
    app = build()
    token = issue_session("admin", load_master(), datetime.now(timezone.utc))
    headers = {"authorization": "Bearer " + token}

    # ① 能力端点：安全名预填的两个来源都在行里
    status, _, payload = call(app, method="GET", path="/api/v1/switch-capabilities",
                              body=b"", headers=headers)
    data = json.loads(payload)["data"]
    rows = {row.get("ip_address"): row for row in data["rows"]}
    check("能力端点 200", status == 200)
    check("每行都带 snmp_user 字段（可为 null）",
          all("snmp_user" in row for row in data["rows"]))
    check("每行都带 trap_users 候选数组",
          all(isinstance(row.get("trap_users"), list) for row in data["rows"]))

    row22 = rows.get("192.127.241.22")
    if row22 is not None:
        check("241.22 的台账用户是 u2（不是 u1）",
              (row22.get("snmp_user") or "").lower() == "u2",
              repr(row22.get("snmp_user")))
        check("241.22 的备份候选里含 u2",
              "u2" in [u.lower() for u in (row22.get("trap_users") or [])],
              repr(row22.get("trap_users")))
    else:
        check("真库里能读到 192.127.241.22", False, "行不存在")

    have_candidates = [row for row in data["rows"] if row.get("trap_users")]
    check("多数在册设备都能给出候选（备份里有 usm-user 行）",
          len(have_candidates) >= len(data["rows"]) // 2,
          f"{len(have_candidates)}/{len(data['rows'])}")

    # ② 两个新端点都在（FastAPI 0.143 起 `app.routes` 里是懒占位，看 openapi）
    paths = app.openapi().get("paths", {})
    check(":verify 端点已注册", "/api/v1/ops/trap-target:verify" in paths)
    check(":save 端点已注册", "/api/v1/ops/trap-target:save" in paths)

    with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
        # ③ verify：不存在的票 → 404，且不连设备
        status, _, payload = call(
            app, method="POST", path="/api/v1/ops/trap-target:verify",
            body=json.dumps({"ticket_id": "e2e-not-a-ticket"}).encode(),
            headers=headers)
        body = json.loads(payload)
        check("verify 对不存在的票是 404 ticket",
              status == 404 and body.get("message") == "ticket",
              f"{status} {body.get('message')}")

        # ④ verify：票号非法 → 400，不猜
        status, _, payload = call(
            app, method="POST", path="/api/v1/ops/trap-target:verify",
            body=b"{}", headers=headers)
        check("verify 缺 ticket_id 是 400",
              status == 400 and json.loads(payload).get("message") == "ticket_id",
              str(status))

        # ⑤ save：没有 confirm → 400（一次真实的写，必须显式确认）
        status, _, payload = call(
            app, method="POST", path="/api/v1/ops/trap-target:save",
            body=json.dumps({"switch_id": 820}).encode(), headers=headers)
        check("save 不带 confirm 是 400",
              status == 400 and json.loads(payload).get("message") == "confirm",
              str(status))

        # ⑥ save：设备不存在 → 404，在连接之前拒绝
        status, _, payload = call(
            app, method="POST", path="/api/v1/ops/trap-target:save",
            body=json.dumps({"switch_id": 999999, "confirm": True}).encode(),
            headers=headers)
        check("save 对不存在的设备是 404 switch",
              status == 404 and json.loads(payload).get("message") == "switch",
              str(status))

    print(f"\n合计 {OK + BAD} 条，失败 {BAD} 条")
    return 1 if BAD else 0


if __name__ == "__main__":
    sys.exit(main())
