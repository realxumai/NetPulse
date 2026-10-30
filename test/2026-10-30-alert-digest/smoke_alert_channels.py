"""告警通道端点的真请求冒烟（2026-10-30，V7 §27.7）。**只碰本机接收端，不连设备。**

为什么必须真发：本仓库没有 HTTP 层测试，端点函数体里的全局名只有请求到达那一刻
才解析。`scan_endpoint_names.py` 能扫出未 import 的名字，但扫不出「形状对不对、
审计写没写、列表有没有回显密文」——那只能用真请求验。

跑的是**真的服务进程**（默认 `http://127.0.0.1:8080`），验七件事：

1. 建通道后列表**不回显** url / path / token / 口令 / 密钥（只到 `scheme://host:port`）；
2. `POST /{id}/test` 真的打到接收端，`sample=true` 且**不含任何真实设备名**；
3. 签名头 `X-NetPulse-Signature` 对**收到的原始字节**验得过；
4. `PUT` 只改 `name`/`enabled`，改 url 一律 `400 immutable_field`；
5. 带 userinfo 的 URL `400 url_userinfo`；保留头 `400 header_reserved`；
6. 不存在的通道 `404 alert_channel`；未登录 `401`；
7. 建/改/试发各写一条 `audit_logs`，且审计里没有明文口令。

**收尾会删掉本脚本自己建的行**（按名字前缀 + 本脚本的随机后缀），
不收尾会在共享开发库里留下一条指向本机端口的死通道。

跑法：
    backend/.venv/bin/python test/2026-10-30-alert-digest/smoke_alert_channels.py
凭据：默认 `admin / admin`（本机开发库现状；`/api/v1/session` 回的是
**裸 `{"token": ...}`，不带 `code`/`data` 信封**，与其余接口不同），可用 `NP_USER` / `NP_PW` / `NP_BASE` 覆盖。
"""

import hashlib
import hmac
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.environ.get("NP_BASE", "http://127.0.0.1:8080")
USER = os.environ.get("NP_USER", "admin")
PW = os.environ.get("NP_PW", "admin")
PREFIX = "测试通道-smoke-"
SUFFIX = os.urandom(4).hex()
SECRET = "smoke-secret-" + SUFFIX
# URL 里的 token **必须与通道名里的后缀分开**：名字是调用方给的、本来就该回显，
# 拿它当「敏感项」去断言只会得到一条误报（第一版就是这么错的）。
URL_TOKEN = "url-" + os.urandom(6).hex()

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "backend"))

# 本机代理会拦截 127.0.0.1 并回 502，让「服务没起」与「代理插了一脚」长得一样。
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
results = []


def step(label, ok, extra=""):
    results.append((label, ok))
    print(("PASS " if ok else "FAIL ") + label + (" | " + extra if extra else ""))


def call(method, path, payload=None, token=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    try:
        with OPENER.open(request, timeout=60) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, {"raw": body}


class Sink(BaseHTTPRequestHandler):
    received = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        Sink.received.append({"path": self.path, "body": body,
                              "headers": dict(self.headers)})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *args):
        pass


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Sink)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/hook?token={URL_TOKEN}"

    try:
        status, data = call("POST", "/api/v1/session",
                            {"username": USER, "password": PW})
        # `/api/v1/session` 是**唯一不带信封**的端点：回 `{"token": ...}`
        token = data.get("token")
        step("登录", status == 200 and bool(token), f"http={status}")
        if not token:
            step("拿到会话令牌", False)
            return
        status, data = call("GET", "/api/v1/alert-channels", token=token)
        step("列表可读", status == 200 and isinstance(data.get("data"), list),
             f"http={status}")

        body = {"name": PREFIX + SUFFIX, "channel_type": "webhook", "url": url,
                "method": "POST", "headers": {"X-Tenant": "ops"},
                "auth": {"username": "np", "password": "pw-" + SUFFIX},
                "secret": SECRET}
        status, data = call("POST", "/api/v1/alert-channels", body, token)
        created = data.get("data") or {}
        channel_id = created.get("id")
        step("建通道", status == 200 and channel_id is not None, f"http={status} {data}")

        text = json.dumps(created, ensure_ascii=False)
        step("建通道的响应不回显敏感项",
             URL_TOKEN not in text and "pw-" + SUFFIX not in text and SECRET not in text,
             text[:160])
        step("url_host 只到 scheme://host:port",
             created.get("url_host") == f"http://127.0.0.1:{port}",
             str(created.get("url_host")))

        status, data = call("GET", "/api/v1/alert-channels", token=token)
        listed = [item for item in (data.get("data") or []) if item.get("id") == channel_id]
        text = json.dumps(listed, ensure_ascii=False)
        step("列表不回显敏感项",
             len(listed) == 1 and URL_TOKEN not in text and SECRET not in text)
        step("列表里 has_auth / has_secret 为真",
             bool(listed) and listed[0].get("has_auth") and listed[0].get("has_secret"))

        status, data = call("POST", f"/api/v1/alert-channels/{channel_id}/test",
                            {"note": "冒烟"}, token)
        result = data.get("data") or {}
        step("试发返回 ok", status == 200 and result.get("ok") is True, f"http={status} {data}")
        step("接收端真收到了", len(Sink.received) == 1, f"收到 {len(Sink.received)} 条")

        if Sink.received:
            got = Sink.received[0]
            payload = json.loads(got["body"].decode("utf-8"))
            step("试发载荷带 sample=true", payload.get("sample") is True)
            step("试发载荷不含真实设备名",
                 payload.get("events") == [{"type": "sample", "note": "冒烟"}],
                 json.dumps(payload, ensure_ascii=False)[:200])
            expected = "sha256=" + hmac.new(SECRET.encode(), got["body"],
                                            hashlib.sha256).hexdigest()
            # **头名按不区分大小写取**：urllib 会把 `X-NetPulse-Signature` 发成
            # `X-netpulse-signature`，而 HTTP 头本来就大小写无关。
            received = {key.lower(): value for key, value in got["headers"].items()}
            step("签名对原始字节验得过",
                 received.get("x-netpulse-signature") == expected,
                 str(received.get("x-netpulse-signature"))[:24])

        status, data = call("PUT", f"/api/v1/alert-channels/{channel_id}",
                            {"url": "http://127.0.0.1:1/x"}, token)
        step("PUT 改 url 被拒", status == 400 and data.get("message") == "immutable_field",
             f"http={status} {data.get('message')}")

        status, data = call("PUT", f"/api/v1/alert-channels/{channel_id}",
                            {"enabled": False}, token)
        step("PUT 改 enabled 成功",
             status == 200 and (data.get("data") or {}).get("enabled") is False,
             f"http={status}")

        status, data = call("POST", "/api/v1/alert-channels",
                            dict(body, url=f"http://u:p@127.0.0.1:{port}/x"), token)
        step("带 userinfo 的 URL 被拒",
             status == 400 and data.get("message") == "url_userinfo",
             f"http={status} {data.get('message')}")

        status, data = call("POST", "/api/v1/alert-channels",
                            dict(body, headers={"X-NetPulse-Signature": "x"}), token)
        step("保留头被拒",
             status == 400 and data.get("message") == "header_reserved",
             f"http={status} {data.get('message')}")

        status, data = call("POST", "/api/v1/alert-channels/99999999/test", {}, token)
        step("不存在的通道 404", status == 404 and data.get("message") == "alert_channel",
             f"http={status}")

        status, data = call("GET", "/api/v1/alert-channels")
        step("未登录 401", status == 401, f"http={status}")

        # 审计：三条都要有，且 detail 里没有明文口令 / 密钥
        from sqlalchemy import select
        from sqlalchemy.orm import Session

        from netpulse.db import make_engine
        from netpulse.main import load_password
        from netpulse.models import AuditLog, AlertChannel

        engine = make_engine(load_password())
        try:
            with Session(engine) as session:
                audits = list(session.scalars(select(AuditLog).where(
                    AuditLog.target_type == "alert_channel",
                    AuditLog.action.in_(["alert_channel.create",
                                         "alert_channel.update",
                                         "alert_channel.test"]),
                    AuditLog.target_id == str(channel_id))))
                step("建/改/试发各有一条审计",
                     {row.action for row in audits} == {"alert_channel.create",
                                                        "alert_channel.update",
                                                        "alert_channel.test"},
                     str(sorted(row.action for row in audits)))
                detail = json.dumps([row.detail for row in audits], ensure_ascii=False)
                step("审计里没有明文口令 / 密钥 / URL token",
                     "pw-" + SUFFIX not in detail and SECRET not in detail
                     and URL_TOKEN not in detail)
                # 收尾：删掉本脚本建的行（共享开发库里别留死通道）
                session.query(AlertChannel).filter(
                    AlertChannel.name == PREFIX + SUFFIX).delete(synchronize_session=False)
                session.query(AuditLog).filter(
                    AuditLog.target_type == "alert_channel",
                    AuditLog.target_id == str(channel_id)).delete(synchronize_session=False)
                session.commit()
                step("收尾：本脚本建的行已删除",
                     session.get(AlertChannel, channel_id) is None)
        finally:
            engine.dispose()
    finally:
        server.shutdown()

    failed = [label for label, ok in results if not ok]
    print()
    print(f"{len(results) - len(failed)}/{len(results)} 通过")
    if failed:
        print("未通过：" + "、".join(failed))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
