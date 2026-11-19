"""全路由 ASGI 冒烟（2026-11-05 B1-4）：每个注册点真发一次请求。

**为什么不用 httpx / TestClient**：项目锁定 wheel、离线部署，不新增依赖。
用标准库直接 `await app(scope, receive, send)`，走完整中间件与异常处理器链。

判据是「不抛 500」：401 / 404 / 400 / 405 都算通过——鉴权挡在前面本来就是
期望行为。这条测试专治两类静默失效：① 端点函数里缺 import / 名字写错；
② 新增路由漏挂鉴权（后者由 `test_protected_router.py` 补充断言）。

不连设备、不连达梦（engine=object()，任何真要查库的请求会先被 bearer 挡下）。
"""

import os
import re
import sys
import unittest

from cryptography.fernet import Fernet

from netpulse.httpapi import create_app
from netpulse.stores import FileReplicaStore, MemoryNonce

sys.path.insert(0, os.path.dirname(__file__))
from asgi_support import call  # noqa: E402

try:  # FastAPI 0.143+ 才有的懒路由；老版本照旧直读 app.routes
    from fastapi.routing import _IncludedRouter
except ImportError:  # pragma: no cover —— 只在旧 FastAPI 上走
    _IncludedRouter = ()


def _effective_routes(app):
    """把 `include_router` 挂进来的路由**展开**后再给冒烟 / 鉴权判据看。

    FastAPI 0.143 起 `app.include_router(protected)` 不再把 10 条 APIRoute
    直接塞进 `app.routes`，而是只放一个 `_IncludedRouter` 懒占位，到请求时
    才展开。结果就是：`test_new_api_routes_must_declare_auth_dependency` 与
    `test_every_api_route_responds_without_500` 遍历 `app.routes` 时**一条
    protected 路由都看不到**——端点里缺 import、漏挂鉴权都能全绿上线。
    2026-11-09 加一键备份端点时发现这个洞，顺手补上。
    """
    out = []
    for route in app.routes:
        if _IncludedRouter and isinstance(route, _IncludedRouter):
            out.extend(ctx.original_route for ctx in route.effective_route_contexts())
        else:
            out.append(route)
    return out


def _app():
    key = Fernet.generate_key()
    return create_app(
        engine=object(),
        nonce=MemoryNonce(),
        replicas=FileReplicaStore(os.devnull),
        master_keys=[Fernet(key)],
        master_raw=key,
    )


def _concrete_path(path):
    return re.sub(r"\{[^}]+\}", "1", path)


#: B2-5 路径基线（2026-11-05 快照，58 条唯一 path / 73 个注册点）。
#: **只增不减**：本期不迁移老端点的手写鉴权，但此后新增的 `/api/v1/` 路径
#: 若不在基线里，就必须挂在 `httpapi_protected.protected` 上（带 dependencies）。
#: 想加新端点又不想挂鉴权 → 这条测试会红，逼你显式说明理由并更新基线。
BASELINE_API_PATHS = frozenset({
    '/api/v1/alert-channels',
    '/api/v1/alert-channels/{channel_id}',
    '/api/v1/alert-channels/{channel_id}/test',
    '/api/v1/api-clients',
    '/api/v1/api-clients/{client_id}/tokens',
    '/api/v1/audit-logs',
    '/api/v1/block-records',
    '/api/v1/block-records/{record_id}/false-positive',
    '/api/v1/block-records/{record_id}/release',
    '/api/v1/collect/freshness',
    '/api/v1/collect/round',
    '/api/v1/config-backups',
    '/api/v1/config-backups/{backup_id}',
    '/api/v1/credential-profiles',
    '/api/v1/credential-profiles/{profile_id}',
    '/api/v1/credential-profiles/{profile_id}/deactivate',
    '/api/v1/credential-profiles/{profile_id}/resolve',
    '/api/v1/devices',
    '/api/v1/events',
    '/api/v1/external/devices/{mac}',
    '/api/v1/external/whitelists',
    '/api/v1/external/whitelists/{mac}/status',
    '/api/v1/policies',
    '/api/v1/policies/{policy_id}',
    '/api/v1/policies/{policy_id}/disable',
    '/api/v1/port-roles/mark-access-users',
    '/api/v1/port-roles/orient-links',
    '/api/v1/session',
    '/api/v1/session/password',
    '/api/v1/status/refresh',
    '/api/v1/status/switches',
    '/api/v1/status/switches/{switch_id}',
    '/api/v1/status/switches/{switch_id}/probe',
    '/api/v1/status/switches/{switch_id}/series',
    '/api/v1/switches',
    '/api/v1/switches/batch',
    '/api/v1/switches/batch-probe',
    '/api/v1/switches/mark-admission-exempt',
    '/api/v1/switches/mark-top',
    '/api/v1/switches/{switch_id}/collect-pause',
    '/api/v1/switches/{switch_id}/config-backup',
    '/api/v1/switches/{switch_id}/credentials',
    '/api/v1/switches/{switch_id}/deactivate',
    '/api/v1/switches/{switch_id}/port-panel',
    '/api/v1/switches/{switch_id}/port-roles',
    '/api/v1/switches/{switch_id}/ports',
    '/api/v1/switches/{switch_id}/probe-mac-source',
    '/api/v1/task-runs',
    '/api/v1/topology',
    '/api/v1/topology/export.vsdx',
    '/api/v1/topology/layout',
    '/api/v1/topology/schema',
    '/api/v1/whitelists',
    '/api/v1/whitelists/{mac}',
    '/api/v1/whitelists/{mac}/status',
    '/api/v1/wizard/period',
    '/api/v1/wizard/replicas',
    '/api/v1/wizard/replicas/current',
})


class AsgiSmokeTests(unittest.TestCase):
    def test_new_api_routes_must_declare_auth_dependency(self):
        """B2-5 ratchet：基线之外的新端点不许再手写鉴权。

        **`/api/v1/external/` 例外**：那批端点面向机器调用方，鉴权是
        `principal_from_token()` + `verify_hmac()` + `require_scope()`，**不是会话**。
        把它们也塞进 `protected`（会话依赖）反而会长出第二条鉴权路径：一条要求
        Bearer 会话、一条要求 Token 签名，两条都写着「已鉴权」，出事时分不清是哪条
        放的行。所以这里只豁免前缀，**不放宽「未挂鉴权」的判据**——前缀内的端点若
        漏了 `verify_hmac`，由 `test_config_push.py` 的端点用例打。
        """
        app = _app()
        offenders = []
        for route in _effective_routes(app):
            path = getattr(route, "path", "")
            if not path.startswith("/api/v1/") or path in BASELINE_API_PATHS:
                continue
            if path.startswith("/api/v1/external/"):
                continue
            if not (getattr(route, "dependencies", None)
                    or getattr(route, "dependant", None)
                    and getattr(route.dependant, "dependencies", None)):
                offenders.append(path)
        self.assertEqual(offenders, [],
                         "新增端点必须挂在 httpapi_protected.protected 上：" + ", ".join(offenders))

    def test_logout_endpoint_is_registered(self):
        """B2-2 接线：会话撤销不能只有 auth.py 里的函数，得有 HTTP 入口。"""
        app = _app()
        found = [route for route in app.routes
                 if getattr(route, "path", "") == "/api/v1/session"
                 and "DELETE" in getattr(route, "methods", set())]
        self.assertEqual(len(found), 1)
    def test_every_api_route_responds_without_500(self):
        app = _app()
        api_routes = [route for route in _effective_routes(app)
                      if getattr(route, "path", "").startswith("/api/v1/")]
        self.assertGreaterEqual(len(api_routes), 70,
                                "注册点数量骤减，检查是否漏注册或路由重构")
        failures = []
        for route in api_routes:
            path = _concrete_path(route.path)
            methods = sorted(getattr(route, "methods", set()) or {"GET"})
            method = methods[0]
            # 登录端点用空 body：parse_json 会先给 400，不会真去连库。
            body = b"{}" if method in ("POST", "PUT", "PATCH") else b""
            if path == "/api/v1/session":
                body = b""
            try:
                status, _, _ = call(app, method=method, path=path, body=body)
            except Exception as exc:  # noqa: BLE001 —— 冒烟就是要把异常报出来
                failures.append(f"{method} {path}: 抛异常 {type(exc).__name__}: {exc}")
                continue
            if status >= 500:
                failures.append(f"{method} {path}: HTTP {status}")
        self.assertEqual(failures, [], "以下注册点冒烟失败：\n" + "\n".join(failures))

    def test_openapi_schema_still_available_without_http_docs(self):
        """关掉 /docs 是为了收敛暴露面，不是砍掉契约（B0-5）。"""
        app = _app()
        schema = app.openapi()
        self.assertIn("paths", schema)
        self.assertGreaterEqual(len(schema["paths"]), 50)

    def test_security_headers_present_on_smoke_responses(self):
        """安全头在**所有** API 响应上都得有，不只首页（B0-5 的中间件的落点）。"""
        app = _app()
        _, headers, _ = call(app, path="/api/v1/switches")
        self.assertEqual(headers.get("x-frame-options"), "DENY")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")

    def test_chunked_body_over_limit_gets_413(self):
        """C3（2026-11-11）：无 Content-Length 的分块大 body 也要被流式限长拦住。

        原来只查 `Content-Length`，chunked 请求没有长度头，1MB 上限形同虚设。
        这里分块发超过 `MAX_BODY_BYTES` 的 body（不带 content-length），断言：
        ① 返回 413；② 安全头仍在（413 早返回也走 apply_security_headers）。
        """
        app = _app()
        from netpulse.httpapi import MAX_BODY_BYTES
        chunk = b"x" * (64 * 1024)
        n = MAX_BODY_BYTES // len(chunk) + 2  # 超过上限两个分块
        chunks = [chunk] * n
        status, headers, payload = call(app, method="POST", path="/api/v1/session",
                                        chunks=chunks)
        self.assertEqual(status, 413)
        self.assertEqual(headers.get("x-frame-options"), "DENY")
        import json
        decoded = json.loads(payload.decode("utf-8"))
        self.assertEqual(decoded.get("code"), 413)

    def test_chunked_body_over_limit_stops_reading(self):
        """C3（2026-11-11）：越过上限后**不再读后续分块**（不把超大 body 整块读进来）。"""
        app = _app()
        from netpulse.httpapi import MAX_BODY_BYTES
        chunk = b"y" * (128 * 1024)
        # 分块总长远超上限，若中间件不停，会读满所有分块。
        chunks = [chunk] * (MAX_BODY_BYTES // len(chunk) + 50)

        import asyncio

        read_count = 0
        raw_headers = [(b"host", b"testserver")]
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1", "method": "POST", "scheme": "http",
            "path": "/api/v1/session", "raw_path": b"/api/v1/session",
            "query_string": b"", "root_path": "", "headers": raw_headers,
            "client": ["127.0.0.1", 12345], "server": ["testserver", 80],
        }
        incoming = [
            {"type": "http.request", "body": c, "more_body": i < len(chunks) - 1}
            for i, c in enumerate(chunks)
        ] + [{"type": "http.disconnect"}]

        async def drive():
            nonlocal read_count

            async def receive():
                nonlocal read_count
                read_count += 1
                return incoming.pop(0) if incoming else {"type": "http.disconnect"}

            sent = []

            async def send(message):
                sent.append(message)

            await app(scope, receive, send)
            status = 500
            for m in sent:
                if m["type"] == "http.response.start":
                    status = m["status"]
            return status

        status = asyncio.run(drive())
        self.assertEqual(status, 413)
        # 越过上限即停：读到的分块数应远小于总块数（还剩大量 chunk 未读）。
        self.assertLess(read_count, len(chunks))


if __name__ == "__main__":
    unittest.main()
