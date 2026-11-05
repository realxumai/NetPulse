"""B2-5：新增端点的统一鉴权依赖必须**真的生效**（2026-11-05）。

`protected` 是模块级全局 router，测试不能往它上面挂临时路由（会污染其它用例），
所以这里复制它的 `dependencies` 到一个局部 router 上再打一次真实 ASGI 请求。
"""

import os
import sys
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

from cryptography.fernet import Fernet
from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse

from netpulse import httpapi_protected
from netpulse.errors import ApiError

sys.path.insert(0, os.path.dirname(__file__))
from asgi_support import call  # noqa: E402


class ProtectedRouterTests(unittest.TestCase):
    def _app(self):
        app = FastAPI()

        @app.exception_handler(ApiError)
        async def on_api_error(_request, exc):
            # 与生产 `create_app` 同一个处理器：裸 FastAPI 会把 ApiError 当 500。
            return JSONResponse({"code": exc.status, "message": exc.message},
                                status_code=exc.status)

        app.state.engine = object()
        app.state.master_raw = Fernet.generate_key()
        app.state.clock = lambda: datetime(2026, 11, 5, 7, 0, tzinfo=timezone.utc)
        probe = APIRouter(dependencies=list(httpapi_protected.protected.dependencies))

        @probe.get("/api/v1/__protected_probe")
        def endpoint():
            return {"ok": True}

        app.include_router(probe)
        return app

    def test_router_declares_a_dependency(self):
        self.assertTrue(httpapi_protected.protected.dependencies)

    def test_missing_bearer_is_rejected_before_endpoint(self):
        status, _, _ = call(self._app(), path="/api/v1/__protected_probe")
        self.assertEqual(status, 401)

    def test_valid_session_reaches_endpoint(self):
        app = self._app()
        with mock.patch("netpulse.httpapi_protected.Session") as session_cls, \
             mock.patch("netpulse.httpapi_protected.user_from_session",
                        return_value=SimpleNamespace(username="alice")) as verify:
            session_cls.return_value.__enter__.return_value = object()
            session_cls.return_value.__exit__.return_value = False
            status, _, body = call(
                app, path="/api/v1/__protected_probe",
                headers={"Authorization": "Bearer fake-token"},
            )
        self.assertEqual(status, 200, body)
        self.assertEqual(verify.call_count, 1)


if __name__ == "__main__":
    unittest.main()
