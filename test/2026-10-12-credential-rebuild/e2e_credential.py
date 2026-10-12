"""端到端走一遍界面用的接口：登录 → 建档案 → 登记交换机 → 改档案 → resolve → 改绑 → 停用。

用真实的 FastAPI 应用与达梦，走会话 Token，不打 HMAC。
只写入测试专用行，跑完删掉。
"""

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from cryptography.fernet import Fernet  # noqa: E402
from sqlalchemy import select  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.httpapi import create_app  # noqa: E402
from netpulse.models import AuditLog, CredentialProfile, Switch, SwitchDeleted, SwitchPort, User  # noqa: E402
from netpulse.stores import FileReplicaStore, MemoryNonce  # noqa: E402

USER = "e2e-phase1"
PWD = "e2e-password"
NAME = "e2e档案A"
SSH_NAME = "e2e档案SSH"
IP = "10.255.7.11"
IP2 = "10.255.7.12"
NOW = None

results = []
_dumps = json.dumps
_loads = json.loads


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))


def wipe(engine):
    from sqlalchemy import text

    with engine.begin() as conn:
        for sql in (
            "DELETE FROM switch_ports",
            "DELETE FROM switches_deleted_log",
            "DELETE FROM switches",
            "DELETE FROM credential_profiles",
            "DELETE FROM audit_logs WHERE username = :u",
            "DELETE FROM users WHERE username = :u",
        ):
            conn.execute(text(sql), {"u": USER} if ":u" in sql else {})


class Response:
    def __init__(self, status: int, text: str):
        self.status_code = status
        self.text = text

    def json(self):
        return _loads(self.text)


class AsgiClient:
    """最小 ASGI 调用器。

    环境里没有 httpx，starlette.testclient 用不了，而本仓库只做离线安装，
    不为此新增依赖。这里直接按 ASGI 3 协议驱动应用，仍能拿到真实的状态码与响应体。
    调用方式与 TestClient 保持一致，读同一批断言不用改。
    """

    def __init__(self, app):
        self.app = app

    def request(self, method, path, *, headers=None, json=None):
        import asyncio

        dumps = _dumps  # 参数名 json 遮住了模块名，这里提前取好
        raw = b"" if json is None else dumps(json, ensure_ascii=False).encode("utf-8")
        head = [(b"host", b"127.0.0.1"), (b"content-type", b"application/json")]
        for key, value in (headers or {}).items():
            head.append((key.lower().encode("latin-1"), str(value).encode("latin-1")))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "path": path,
            "raw_path": path.encode("utf-8"),
            "query_string": b"",
            "root_path": "",
            "scheme": "http",
            "headers": head,
            "client": ("127.0.0.1", 51234),
            "server": ("127.0.0.1", 8080),
        }
        state = {"sent": False}
        out = {"status": None, "body": b""}

        async def receive():
            if state["sent"]:
                return {"type": "http.disconnect"}
            state["sent"] = True
            return {"type": "http.request", "body": raw, "more_body": False}

        async def send(message):
            if message["type"] == "http.response.start":
                out["status"] = message["status"]
            elif message["type"] == "http.response.body":
                out["body"] += message.get("body", b"")

        asyncio.run(self.app(scope, receive, send))
        return Response(out["status"], out["body"].decode("utf-8", "replace"))

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)

    def put(self, path, **kw):
        return self.request("PUT", path, **kw)


def main():
    global NOW
    from datetime import datetime

    NOW = datetime(2026, 10, 12, 10, 0, 0)
    pw = os.environ.get("NETPULSE_PASSWORD") or (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    engine = make_engine(pw)
    wipe(engine)
    from netpulse.auth import hash_password
    from sqlalchemy.orm import Session

    with Session(engine) as session:
        session.add(User(username=USER, password_hash=hash_password(PWD, iterations=1000), is_active=True))
        session.commit()

    raw_key = Fernet.generate_key()
    from netpulse.crypto import load_keys

    keys = load_keys(raw_key.decode("ascii"))
    with tempfile.TemporaryDirectory() as folder:
        app = create_app(
            engine=engine,
            nonce=MemoryNonce(),
            replicas=FileReplicaStore(os.path.join(folder, "replicas.json")),
            master_keys=keys,
            master_raw=raw_key,
            clock=lambda: NOW,
            static_dir=None,
        )
        client = AsgiClient(app)
        token = client.post("/api/v1/session", json={"username": USER, "password": PWD})
        check("登录", token.status_code == 200, token.text[:120])
        # /api/v1/session 直接返回 token，不走统一包装
        auth = {"Authorization": "Bearer " + token.json()["token"]}

        made = client.post(
            "/api/v1/credential-profiles",
            headers=auth,
            json={"kind": "snmp", "name": NAME, "vendor": "huawei", "version": "v2c", "community": "e2e-community"},
        )
        check("建 SNMP 档案", made.status_code == 200, made.text[:200])
        profile = made.json()["data"]
        check("档案不回显 community", "e2e-community" not in made.text, made.text[:200])
        check("has_read_community 为真", profile["has_read_community"] is True)

        made_ssh = client.post(
            "/api/v1/credential-profiles",
            headers=auth,
            json={"kind": "ssh", "name": SSH_NAME, "vendor": "huawei", "ssh_port": 22,
                  "ssh_username": "dev", "password": "e2e-ssh-secret"},
        )
        check("建 SSH 档案", made_ssh.status_code == 200, made_ssh.text[:200])
        ssh_profile = made_ssh.json()["data"]

        # 枚举与互斥
        bad = client.post("/api/v1/credential-profiles", headers=auth,
                          json={"kind": "snmp", "name": "e2e坏算法", "version": "v3", "v3_user": "u",
                                "auth_protocol": "SHA-256", "auth_key": "12345678"})
        check("拒绝 SHA-256", bad.status_code == 400 and bad.json()["message"] == "snmp_auth_protocol", bad.text[:160])

        priv_no_auth = client.post("/api/v1/credential-profiles", headers=auth,
                                   json={"kind": "snmp", "name": "e2e只priv", "version": "v3", "v3_user": "u",
                                         "priv_protocol": "AES-128", "priv_key": "12345678"})
        check("拒绝有 priv 无 auth", priv_no_auth.status_code == 400, priv_no_auth.text[:160])

        short_key = client.post("/api/v1/credential-profiles", headers=auth,
                                json={"kind": "snmp", "name": "e2e短密钥", "version": "v3", "v3_user": "u",
                                      "auth_protocol": "SHA", "auth_key": "1234567"})
        check("拒绝 7 位密钥", short_key.status_code == 400, short_key.text[:160])

        v3 = client.post("/api/v1/credential-profiles", headers=auth,
                         json={"kind": "snmp", "name": "e2e-v3", "version": "v3", "v3_user": "netops",
                               "auth_protocol": "SHA", "auth_key": "authkey123",
                               "priv_protocol": "AES-128", "priv_key": "privkey123"})
        check("建 v3 档案", v3.status_code == 200, v3.text[:200])
        if v3.status_code == 200:
            check("v3 推导 authPriv", v3.json()["data"]["security_level"] == "authPriv", v3.text[:160])

        v3_bad = client.post("/api/v1/credential-profiles", headers=auth,
                             json={"kind": "snmp", "name": "e2e-v3-写", "version": "v3", "v3_user": "u",
                                   "community": "x", "auth_protocol": "SHA", "auth_key": "authkey123"})
        check("v3 带 community 被拒", v3_bad.status_code == 400, v3_bad.text[:160])

        # 登记
        registered = client.post("/api/v1/switches", headers=auth,
                                 json={"name": "接入交换机", "ip_address": IP, "vendor": "huawei",
                                       "model": "S5735", "snmp_profile_id": profile["id"],
                                       "ssh_profile_id": ssh_profile["id"]})
        check("按档案登记交换机", registered.status_code == 200, registered.text[:200])
        switch = registered.json()["data"]

        no_profile = client.post("/api/v1/switches", headers=auth,
                                 json={"name": "无档案", "ip_address": IP2, "vendor": "huawei"})
        check("缺 SNMP 档案被拒", no_profile.status_code == 400
              and no_profile.json()["message"] == "snmp_profile_id", no_profile.text[:160])

        dup = client.post("/api/v1/switches", headers=auth,
                          json={"name": "重复IP", "ip_address": IP, "vendor": "huawei",
                                "snmp_profile_id": profile["id"]})
        check("IP 重复 409", dup.status_code == 409, dup.text[:160])

        # 改档案 -> 待生效 -> resolve -> 已生效
        edited = client.put(f"/api/v1/credential-profiles/{profile['id']}", headers=auth,
                            json={"community": "e2e-rotated"})
        check("改档案 revision+1", edited.status_code == 200 and edited.json()["data"]["revision"] == 2,
              edited.text[:160])
        described = client.put(f"/api/v1/credential-profiles/{profile['id']}", headers=auth,
                               json={"description": "只改说明"})
        check("只改说明不涨版本", described.json()["data"]["revision"] == 2, described.text[:160])

        listed = client.get("/api/v1/switches", headers=auth).json()["data"]
        row = next(r for r in listed if r["ip_address"] == IP)
        check("改档案后标待生效", row["credential_state"] == "stale", json.dumps(row, ensure_ascii=False)[:200])

        resolved = client.post(f"/api/v1/credential-profiles/{profile['id']}/resolve", headers=auth)
        check("resolve 成功", resolved.status_code == 200 and resolved.json()["data"]["resolved"] == 1,
              resolved.text[:200])
        listed = client.get("/api/v1/switches", headers=auth).json()["data"]
        row = next(r for r in listed if r["ip_address"] == IP)
        check("resolve 后标已生效", row["credential_state"] == "active", json.dumps(row, ensure_ascii=False)[:200])
        check("列表不返回密文", "encrypted" not in json.dumps(listed, ensure_ascii=False))

        # 停用被引用 -> 409 带清单
        busy = client.post(f"/api/v1/credential-profiles/{profile['id']}/deactivate", headers=auth)
        check("被引用的档案拒绝停用", busy.status_code == 409 and "referenced_switches" in busy.json().get("data", {}),
              busy.text[:200])

        # 改绑
        rebound = client.put(f"/api/v1/switches/{switch['id']}/credentials", headers=auth,
                             json={"snmp_profile_id": v3.json()["data"]["id"]})
        check("改绑到 v3 档案", rebound.status_code == 200, rebound.text[:200])
        with Session(engine) as session:
            fresh = session.get(Switch, switch["id"])
            check("快照已是 v3", fresh.snmp_v3_user == "netops", str(fresh.snmp_v3_user))
            check("快照 priv 算法已跟", fresh.snmp_priv_protocol == "AES-128", str(fresh.snmp_priv_protocol))

        retired = client.post(f"/api/v1/switches/{switch['id']}/deactivate", headers=auth,
                              json={"reason": "e2e"})
        check("交换机停用", retired.status_code == 200, retired.text[:160])

        # 审计里没有明文
        with Session(engine) as session:
            audits = list(session.scalars(select(AuditLog).where(AuditLog.username == USER)))
            blob = " ".join((a.detail or "") for a in audits)
            actions = sorted({a.action for a in audits})
        check("审计含档案四类动作",
              {"credential_profile.create", "credential_profile.update", "credential_profile.resolve",
               "switch.create"} <= set(actions), str(actions))
        for secret in ("e2e-community", "e2e-rotated", "e2e-ssh-secret", "authkey123", "privkey123"):
            check(f"审计不含 {secret}", secret not in blob, blob[:200])

    wipe(engine)
    bad_count = [r for r in results if not r[1]]
    for name, ok, detail in results:
        print(("[ok]  " if ok else "[FAIL]") + name + ("" if ok else "  -> " + detail[:200]))
    print(f"\n{len(results) - len(bad_count)}/{len(results)} passed")
    return 1 if bad_count else 0


if __name__ == "__main__":
    raise SystemExit(main())