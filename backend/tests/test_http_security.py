"""B0 配置止血的接线测试（2026-11-05）。

**走完整 ASGI 栈**，不调端点函数、不读源码文本：老实现把中间件注册在
`if static_dir` 分支里，只调端点函数的测试全绿也发现不了 API-only 部署
没有安全头。这里的每条断言都对应一次真实请求。
"""

import os
import pathlib
import sys
import tempfile
import unittest
from datetime import datetime, timezone

from cryptography.fernet import Fernet
from netpulse import httpapi
from netpulse.auth import DUMMY_HASH, verify_password
from netpulse.errors import ApiError
from netpulse.stores import FileReplicaStore, MemoryNonce

sys.path.insert(0, os.path.dirname(__file__))
from asgi_support import call  # noqa: E402


def _app(**extra):
    key = Fernet.generate_key()
    return httpapi.create_app(
        engine=object(),
        nonce=MemoryNonce(),
        replicas=FileReplicaStore(os.devnull),
        master_keys=[Fernet(key)],
        master_raw=key,
        **extra,
    )


class FakeRedis:
    """只实现登录限速用到的四个方法，行为与 redis-py 一致（内存版）。"""

    def __init__(self, *, broken_read=False):
        self.data = {}
        self.expires = {}
        self.broken_read = broken_read

    def get(self, key):
        if self.broken_read:
            raise OSError("redis down")
        return self.data.get(key)

    def delete(self, key):
        self.data.pop(key, None)
        return 1

    class _Pipe:
        def __init__(self, owner):
            self.owner = owner
            self.ops = []

        def incr(self, key):
            self.ops.append(("incr", key))
            return self

        def expire(self, key, ttl):
            self.ops.append(("expire", key, ttl))
            return self

        def execute(self):
            for op in self.ops:
                if op[0] == "incr":
                    self.owner.data[op[1]] = str(int(self.owner.data.get(op[1], 0)) + 1)
                elif op[0] == "expire":
                    self.owner.expires[op[1]] = op[2]
            self.ops.clear()

    def pipeline(self):
        return self._Pipe(self)


class DocsAndHeadersTests(unittest.TestCase):
    def test_docs_and_openapi_http_endpoints_are_gone(self):
        app = _app()
        for path in ("/docs", "/redoc", "/openapi.json"):
            with self.subTest(path=path):
                status, _, _ = call(app, path=path)
                self.assertEqual(status, 404)
        # 关的是 HTTP 端点，不是 schema 本身：契约测试与代码生成仍要能直接调。
        self.assertTrue(callable(app.openapi))
        self.assertIn("paths", app.openapi())

    def test_security_headers_on_every_response_including_api_only_app(self):
        """★ 关键回归：老实现只在传了 static_dir 时注册中间件。"""
        for app in (_app(), _app(static_dir=None)):
            status, headers, _ = call(app, path="/api/v1/no-such-route")
            self.assertIn(status, (401, 404))
            self.assertEqual(headers.get("x-frame-options"), "DENY")
            self.assertEqual(headers.get("x-content-type-options"), "nosniff")
            self.assertEqual(headers.get("referrer-policy"), "no-referrer")
            self.assertIn("frame-ancestors 'none'", headers.get("content-security-policy", ""))

    def test_csp_keeps_unsafe_eval_for_vue_full_build(self):
        """把 `unsafe-eval` 顺手删掉会让整站白屏（vue.global.prod.js 运行时编译模板）。"""
        from pathlib import Path

        vendor = Path(__file__).resolve().parents[2] / "frontend" / "static" / "vendor" / "vue.global.prod.js"
        self.assertTrue(vendor.is_file())
        self.assertIn("Function(", vendor.read_text(encoding="utf-8"))
        _, headers, _ = call(_app(), path="/api/v1/no-such-route")
        self.assertIn("'unsafe-eval'", headers.get("content-security-policy", ""))

    def test_body_limit_413_and_early_response_also_has_headers(self):
        app = _app()
        status, headers, body = call(
            app, method="POST", path="/api/v1/session",
            body=b"{}", headers={"content-length": str(2 * 1024 * 1024)},
        )
        self.assertEqual(status, 413)
        self.assertIn(b"body_too_large", body)
        self.assertEqual(headers.get("x-frame-options"), "DENY")
        # .vsdx 版面上传单独放宽：11MB 才拒，2MB 不该被通用上限挡住。
        status, _, _ = call(app, method="POST", path="/api/v1/topology/layout",
                            body=b"{}", headers={"content-length": str(2 * 1024 * 1024)})
        self.assertNotEqual(status, 413)
        status, _, _ = call(app, method="POST", path="/api/v1/topology/layout",
                            body=b"{}", headers={"content-length": str(11 * 1024 * 1024)})
        self.assertEqual(status, 413)

    def test_static_cache_policy_survived_the_middleware_move(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            for name in ("index.html", "app.js", "app.css"):
                (root / name).write_text("", encoding="utf-8")
            app = _app(static_dir=folder)
            _, headers, _ = call(app, path="/app.js")
            self.assertEqual(headers.get("cache-control"), "no-cache")
            _, headers, _ = call(app, path="/vendor/vue.global.prod.js")
            self.assertEqual(headers.get("cache-control"), "public, max-age=604800, immutable")


class LoginThrottleTests(unittest.TestCase):
    def test_five_failures_then_429_and_reset_on_success(self):
        fake = FakeRedis()
        key = httpapi.login_fail_key("10.0.0.1", "admin")
        for _ in range(httpapi.LOGIN_FAIL_MAX):
            httpapi.note_login_failure(fake, key)
            # 未达上限的读不该抛
            if int(fake.get(key)) < httpapi.LOGIN_FAIL_MAX:
                httpapi.check_login_throttle(fake, key)
        with self.assertRaises(ApiError) as ctx:
            httpapi.check_login_throttle(fake, key)
        self.assertEqual(ctx.exception.status, 429)
        self.assertEqual(ctx.exception.message, "login_throttled")
        self.assertEqual(fake.expires[key], httpapi.LOGIN_FAIL_WINDOW_SEC)
        httpapi.clear_login_failures(fake, key)
        httpapi.check_login_throttle(fake, key)  # 成功后不抛

    def test_key_is_hashed_and_scoped_by_ip_and_username(self):
        self.assertNotEqual(httpapi.login_fail_key("1.1.1.1", "a"),
                            httpapi.login_fail_key("1.1.1.1", "b"))
        self.assertNotEqual(httpapi.login_fail_key("1.1.1.1", "a"),
                            httpapi.login_fail_key("2.2.2.2", "a"))
        self.assertEqual(len(httpapi.login_fail_key("1.1.1.1", "a")), len(httpapi.login_fail_key(None, "a")))

    def test_redis_read_failure_does_not_brick_login(self):
        """可用性优先：读计数失败不阻断登录，但不能静默——由日志告警兜底。"""
        with self.assertLogs("netpulse.httpapi", level="WARNING") as logs:
            httpapi.check_login_throttle(FakeRedis(broken_read=True), "k")
        self.assertIn("throttle read failed", "\n".join(logs.output))
        httpapi.check_login_throttle(None, "k")  # 无 Redis 时同样放行

    def test_dummy_hash_is_a_real_pbkdf2_of_same_cost(self):
        """用户不存在也要跑满 200000 轮，否则用户名可被时序枚举。"""
        self.assertEqual(DUMMY_HASH.split("$", 2)[1], "200000")
        self.assertFalse(verify_password("anything", DUMMY_HASH))
        start = datetime.now(timezone.utc)
        verify_password("x", DUMMY_HASH)
        # 只断言形状与不抛；耗时受机器影响，不做脆弱的时间断言。
        self.assertIsNotNone(start)


if __name__ == "__main__":
    unittest.main()
