"""人机界面的 trap 下发入口（2026-11-07 P3，V7 §21.6.4）。

外部路径那一套（HMAC + scope）由 `test_config_push.py` 钉；这里钉的是**另一条
入口上特有的东西**，每条都是一个会静默失效的判据：

1. **会话鉴权真的生效**——`protected` 的依赖不是装饰；
2. **上限只有一个来源**（`config_push.MAX_SWITCHES_PER_TICKET`），本模块不另立数；
3. **审计里的 `username` 是真人**，而票据的 `client_id` 是内部 client——两者混了
   之后「谁点的」就查不出来；
4. **内部 client 只建一行**（并发首调也不建第二行）；
5. 查票据的 `404` 与「票在、但结果还没出」是两件事。
"""

import json
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.pool import StaticPool

from netpulse import config_push, httpapi_protected
from netpulse.models import ApiClient, ApiIdempotency, Base

sys.path.insert(0, os.path.dirname(__file__))
from asgi_support import call  # noqa: E402


def _state(engine):
    return {
        "engine": engine,
        "keys": ["k"],
        "master_raw": b"raw",
        "clock": lambda: datetime(2026, 11, 7, 2, 0, tzinfo=timezone.utc),
        "redis": None,
    }


def _sqlite():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine


class UiClientIdTests(unittest.TestCase):
    """内部 client 只能有一行。**票据外键指向它，多一行就是两套票据空间。**"""

    def setUp(self):
        self.engine = _sqlite()
        self.state = mock.Mock(engine=self.engine)
        self.now = datetime(2026, 11, 7, 2, 0, 0)

    def tearDown(self):
        self.engine.dispose()

    def test_creates_once_then_reuses(self):
        first = httpapi_protected._ui_client_id(self.state, self.now)
        second = httpapi_protected._ui_client_id(self.state, self.now)
        self.assertEqual(first, second)
        with OrmSession(self.engine) as session:
            count = session.scalar(select(func.count()).select_from(ApiClient))
            name = session.scalar(select(ApiClient.client_name))
        self.assertEqual(count, 1)
        self.assertEqual(name, httpapi_protected.UI_CLIENT_NAME)

    def test_concurrent_first_call_reuses_the_existing_row(self):
        """并发首调：另一边先插进去了，这边回滚后必须拿到**同一个 id**。"""
        with OrmSession(self.engine) as session:
            session.add(ApiClient(client_name=httpapi_protected.UI_CLIENT_NAME,
                                  created_at=self.now))
            session.commit()
            existing = session.scalar(select(ApiClient.id))
        self.assertEqual(
            httpapi_protected._ui_client_id(self.state, self.now), existing)


class UiDryRunEndpointTests(unittest.TestCase):
    def _app(self, engine):
        app = httpapi_protected.protected  # 复用真实依赖，不复制
        from fastapi import FastAPI
        from fastapi.responses import JSONResponse

        from netpulse.errors import ApiError

        probe = FastAPI()

        @probe.exception_handler(ApiError)
        async def on_api_error(_request, exc):
            body = {"code": exc.status, "message": exc.message}
            if exc.data:
                body["data"] = exc.data
            return JSONResponse(body, status_code=exc.status)

        for key, value in _state(engine).items():
            setattr(probe.state, key, value)
        # **只把本模块那三条路由搬过来**：整个 router 搬来会让测试依赖
        # `trap_events` / `trap_stats` 的库形状，而这里要测的是下发入口。
        for route in app.routes:
            if getattr(route, "path", "").startswith("/api/v1/ops/trap-target"):
                probe.router.routes.append(route)
        return probe

    def _post(self, app, path, body, *, user="alice"):
        with mock.patch.object(httpapi_protected, "user_from_session",
                              return_value=mock.Mock(username=user)):
            return call(app, method="POST", path=path,
                        body=json.dumps(body).encode("utf-8"),
                        headers={"authorization": "Bearer t",
                                 "content-type": "application/json"})

    def test_missing_bearer_is_401_before_touching_the_service(self):
        app = self._app(_sqlite())
        with mock.patch.object(config_push, "dry_run") as service:
            status, _, _ = call(app, method="POST",
                                path="/api/v1/ops/trap-target:dry-run",
                                body=b'{"switch_ids":[1]}',
                                headers={"content-type": "application/json"})
        self.assertEqual(status, 401)
        service.assert_not_called()

    def test_limit_comes_from_config_push_not_a_local_constant(self):
        """**上限只有一个来源**：把 config_push 的常量调小，端点立刻跟着变。"""
        app = self._app(_sqlite())
        with mock.patch.object(config_push, "MAX_SWITCHES_PER_TICKET", 1), \
             mock.patch.object(config_push, "dry_run") as service:
            status, _, body = self._post(app, "/api/v1/ops/trap-target:dry-run",
                                         {"switch_ids": [1, 2]})
        payload = json.loads(body)
        self.assertEqual(status, 400)
        self.assertEqual(payload["message"], "too_many_switches")
        self.assertEqual(payload["data"]["limit"], 1)
        self.assertIn("拍板 5", payload["data"]["next"])
        # 早退必须**在连设备之前**：一条 SSH 都不许开。
        service.assert_not_called()

    def test_username_is_passed_as_client_name_for_audit(self):
        app = self._app(_sqlite())
        with mock.patch.object(config_push, "dry_run",
                              return_value={"items": [], "summary": {}}) as service:
            status, _, _ = self._post(app, "/api/v1/ops/trap-target:dry-run",
                                      {"switch_ids": [7], "target_address": "192.0.2.1",
                                       "security_name": "u1"}, user="alice")
        self.assertEqual(status, 200)
        kwargs = service.call_args.kwargs
        self.assertEqual(kwargs["client_name"], "alice")
        self.assertEqual(kwargs["switch_ids"], [7])
        # 票据的 client_id 是内部 client，不是人
        self.assertIsInstance(kwargs["client_id"], int)

    def test_missing_switch_ids_is_rejected(self):
        app = self._app(_sqlite())
        status, _, body = self._post(app, "/api/v1/ops/trap-target:dry-run", {})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["message"], "switch_ids")


class UiTicketEndpointTests(unittest.TestCase):
    def setUp(self):
        self.engine = _sqlite()
        self.state = mock.Mock(engine=self.engine)

    def tearDown(self):
        self.engine.dispose()

    def _app(self):
        from fastapi import FastAPI
        from fastapi.responses import JSONResponse

        from netpulse.errors import ApiError

        probe = FastAPI()

        @probe.exception_handler(ApiError)
        async def on_api_error(_request, exc):
            return JSONResponse({"code": exc.status, "message": exc.message},
                                status_code=exc.status)

        for key, value in _state(self.engine).items():
            setattr(probe.state, key, value)
        for route in httpapi_protected.protected.routes:
            if "tickets" in getattr(route, "path", ""):
                probe.router.routes.append(route)
        return probe

    def _seed(self, ticket_id, *, state_="applying", body=None):
        client_id = httpapi_protected._ui_client_id(self.state, datetime(2026, 11, 7))
        with OrmSession(self.engine) as session:
            session.add(ApiIdempotency(
                client_id=client_id, idem_key=ticket_id, op_state=state_,
                response_status=202, response_body=body,
                created_at=datetime(2026, 11, 7, 2, 0, 0)))
            session.commit()
        return client_id

    def _get(self, app, ticket_id):
        with mock.patch.object(httpapi_protected, "user_from_session",
                              return_value=mock.Mock(username="alice")):
            return call(app, method="GET",
                        path="/api/v1/ops/trap-target/tickets/" + ticket_id,
                        headers={"authorization": "Bearer t"})

    def test_unknown_ticket_is_404_not_empty_result(self):
        app = self._app()
        status, _, body = self._get(app, "ui-nope")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["message"], "ticket")

    def test_ticket_returns_op_state_and_result(self):
        plan = {"ticket_id": "ui-1", "items": [{"switch_id": 1, "state": "planned"}]}
        self._seed("ui-1", state_="planned", body=json.dumps(plan))
        app = self._app()
        status, _, body = self._get(app, "ui-1")
        data = json.loads(body)["data"]
        self.assertEqual(status, 200)
        self.assertEqual(data["op_state"], "planned")
        self.assertEqual(data["result"]["items"][0]["state"], "planned")

    def test_applying_without_body_is_null_result_not_an_error(self):
        """worker 还没接手时 `response_body` 可能为空——**这是「等」不是「错」**。"""
        self._seed("ui-2", state_="applying", body=None)
        app = self._app()
        status, _, body = self._get(app, "ui-2")
        data = json.loads(body)["data"]
        self.assertEqual(status, 200)
        self.assertEqual(data["op_state"], "applying")
        self.assertIsNone(data["result"])

    def test_corrupt_body_does_not_500(self):
        self._seed("ui-3", state_="applied", body="{not json")
        app = self._app()
        status, _, body = self._get(app, "ui-3")
        self.assertEqual(status, 200)
        self.assertIsNone(json.loads(body)["data"]["result"])


if __name__ == "__main__":
    unittest.main()
