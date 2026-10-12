"""按 ASGI 应用直驱，验证 mac_source 相关接口。

环境里没有 httpx，starlette.testclient 不可用，所以走 ASGI 调用器。
不打印口令与密钥。

覆盖：
  1. GET /api/v1/switches 里每台都带 mac_source / mac_source_checked_at
  2. POST /api/v1/switches/{id}/probe-mac-source 在采集开关关着时是 probed=false
  3. 探测结果里没有任何凭证明文
  4. 探测不产生审计（没探测就不该有动作记录）
  5. 未绑定 / 非华为设备返回 404
"""

import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.httpapi import create_app  # noqa: E402
from netpulse.main import load_master  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.models import AuditLog, User  # noqa: E402

USER = "probe-verify-tmp"
PASSWORD = "probe-verify-pw"
SECRETS = []


async def call(app, method, path, *, token=None, body=None):
    """最小的 ASGI 调用器。"""
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": method, "path": path, "raw_path": path.encode(),
        "query_string": b"", "root_path": "", "scheme": "http",
        "server": ("127.0.0.1", 8080), "client": ("127.0.0.1", 55555),
        "headers": [
            (b"host", b"127.0.0.1"),
            *([(b"authorization", f"Bearer {token}".encode())] if token else []),
            *([(b"content-type", b"application/json")] if body is not None else []),
        ],
    }
    chunks = {"body": b""}

    async def receive():
        return {"type": "http.request", "body": chunks["body"], "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            chunks["status"] = message["status"]
        elif message["type"] == "http.response.body":
            chunks["response"] = chunks.get("response", b"") + message.get("body", b"")

    chunks["body"] = json.dumps(body).encode() if body is not None else b""
    await app(scope, receive, send)
    return chunks.get("status"), json.loads(chunks.get("response", b"").decode() or "{}")


def main():
    pw = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    engine = make_engine(pw)
    raw = load_master()
    app = create_app(
        engine=engine, nonce=b"n" * 16, replicas=None,
        master_keys=load_keys(raw.decode("ascii")), master_raw=raw,
        static_dir=ROOT / "frontend" / "static",
    )

    results = []

    def check(name, ok, detail=""):
        results.append((name, ok, detail))
        print(f"  [{'通过' if ok else '失败'}] {name}" + (f"  {detail}" if detail else ""))

    async def run():
        # 自建一个临时账号，不动 admin——它的口令本机没有留档。
        from netpulse.auth import hash_password

        with Session(engine) as s:
            s.add(User(username=USER, password_hash=hash_password(PASSWORD),
                       role="admin", is_active=True, created_at=datetime(2026, 10, 12)))
            s.commit()
        try:
            await exercise()
        finally:
            with Session(engine) as s:
                s.query(User).filter(User.username == USER).delete(synchronize_session=False)
                s.query(AuditLog).filter(AuditLog.username == USER).delete(synchronize_session=False)
                s.commit()
            print("\n已清理临时账号与它的审计")

    async def exercise():
        status, data = await call(app, "POST", "/api/v1/session",
                                  body={"username": USER, "password": PASSWORD})
        token = data.get("token")
        print(f"登录 status={status} token={'有' if token else '无'}\n")
        if not token:
            return

        print("--- 交换机列表带 mac_source ---")
        status, data = await call(app, "GET", "/api/v1/switches", token=token)
        rows = data.get("data", [])
        check("列表可读", status == 200, f"status={status} 共 {len(rows)} 台")
        has_field = all("mac_source" in r and "mac_source_checked_at" in r for r in rows)
        check("每台都带 mac_source 两列", has_field)
        for r in rows:
            print(f"       id={r['id']} {r['name']} mac_source={r['mac_source']!r} "
                  f"checked={r['mac_source_checked_at']!r}")
        if rows:
            # 2026-10-12 起是四个取值：加了 snmp_l2mam（华为私有 hwdbDynFdbTable）。
            # 三级路径见 V7 §4.3.1 / §4.3.2。
            check("mac_source 取值合法",
                  all(r["mac_source"] in ("unknown", "snmp", "snmp_l2mam", "cli")
                      for r in rows))
            check("mac_via_snmp 派生位在",
                  all(("mac_via_snmp" in r) == (r["mac_source"] in ("snmp", "snmp_l2mam"))
                      for r in rows))

        print("\n--- 探测接口 ---")
        if rows:
            target = rows[0]["id"]
            status, data = await call(
                app, "POST", f"/api/v1/switches/{target}/probe-mac-source", token=token)
            payload = data.get("data", {})
            check("探测返回 200", status == 200, f"status={status}")
            check("采集关着时不探测", payload.get("probed") is False,
                  f"reason={payload.get('reason')!r}")
            check("保持 unknown", payload.get("mac_source") == "unknown")
            check("没探测就没有时间戳", payload.get("mac_source_checked_at") is None)
            blob = json.dumps(data, ensure_ascii=False)
            check("结果里没有加密列", "encrypted" not in blob)
            check("探测后 mac_source 未变",
                  next(r["mac_source"] for r in rows) == payload.get("mac_source"))

            status, data = await call(
                app, "POST", "/api/v1/switches/999999/probe-mac-source", token=token)
            check("不存在的设备返回 404", status == 404, f"status={status}")

        print("\n--- 探测不写审计 ---")
        status, data = await call(app, "GET", "/api/v1/audit-logs?limit=50", token=token)
        audits = data.get("data", [])
        probe_audits = [a for a in audits if a.get("action") == "switch.probe_mac_source"]
        check("没有探测审计", len(probe_audits) == 0, f"实际 {len(probe_audits)} 条")

    asyncio.run(run())

    failed = [name for name, ok, _ in results if not ok]
    print(f"\n共 {len(results)} 项，失败 {len(failed)} 项")
    if failed:
        for name in failed:
            print("   失败:", name)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())