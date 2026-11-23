"""2026-11-10 阶段性体检：跨模块修复的回归钉子（V7 §30.26）。

这一批不是新功能，是把「修之前能复现、修之后必须不成立」的形状逐条钉住：

- 台账接口回 `snmp_user`（下发抽屉与能力页两个入口给出同一个用户名）；
- 并发首建 UI client 不许抛 `NoResultFound` 变成 500；
- 一键备份的审计必须写在**批次登记成功之后**，不留假发起记录；
- 前端三处：空态文案口径、轮询失败要重试、能力页缺字段不许打断整段渲染；
- listener 周期汇总用实例上的 `session_factory`。

全程只读源码 / 纯内存 / 假 Session，**不连设备、不写库、不碰 Redis**。
"""

import inspect
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy.exc import IntegrityError

from netpulse import httpapi_protected, services, trap_listener
from netpulse.errors import ApiError

ROOT = Path(__file__).resolve().parents[2]
APP_JS = (ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")


def _switch_row(**overrides):
    base = dict(
        id=1, name="241.21", ip_address="192.127.241.21",
        vendor="huawei", model="S2700", firmware_version="V100R006C05",
        serial_number="SN1", is_active=True, is_top=False,
        admission_exempt=False, collect_paused=False, collect_paused_at=None,
        collect_paused_note=None, snmp_profile_id=None, ssh_profile_id=None,
        snmp_profile_revision=None, credential_resolved_at=None,
        mac_source=None, mac_source_checked_at=None, last_collect_time=None,
        snmp_v3_user="u2",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


class SwitchPublicContractTests(unittest.TestCase):
    """台账页「Trap 下发」按 `row.snmp_user` 预填，接口原来根本不回这个字段。"""

    def test_switch_public_exposes_registered_snmp_user(self):
        payload = services.switch_public(_switch_row())
        self.assertEqual("u2", payload["snmp_user"])
        # 只回用户名，任何凭据形状都不许顺手带出去。
        for key in ("snmp_auth_password", "snmp_priv_password", "cipher", "password"):
            self.assertNotIn(key, payload)

    def test_capability_endpoint_uses_the_same_field_name(self):
        src = inspect.getsource(httpapi_protected)
        self.assertIn('"snmp_user": sw.snmp_v3_user', src)


class _Scalars:
    def __init__(self, results):
        self.results = list(results)

    def first(self):
        return self.results.pop(0) if self.results else None

    def one(self):
        raise AssertionError("不该再用 .one()：查不到就抛 NoResultFound")


class _FakeSession:
    def __init__(self, scalar_results, commit_error=None):
        self.scalar_results = list(scalar_results)
        self.commit_error = commit_error
        self.rolled_back = False
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def scalars(self, stmt):
        return _Scalars(self.scalar_results.pop(0))

    def add(self, row):
        pass

    def commit(self):
        self.commits += 1
        if self.commit_error is not None:
            raise self.commit_error

    def rollback(self):
        self.rolled_back = True


class UiClientConcurrencyTests(unittest.TestCase):
    """`_ui_client_id` 并发首建：对方还没提交时重查不到，不能变成 500。"""

    def _call(self, session):
        state = SimpleNamespace(engine=object(), clock=lambda: datetime(2026, 11, 10))
        with patch.object(httpapi_protected, "Session", return_value=session):
            return httpapi_protected._ui_client_id(state, datetime(2026, 11, 10))

    def test_existing_client_is_returned_without_insert(self):
        session = _FakeSession([[SimpleNamespace(id=7)]])
        self.assertEqual(7, self._call(session))
        self.assertEqual(0, session.commits)

    def test_race_winner_commits_in_the_retry_is_used(self):
        session = _FakeSession([[None], [SimpleNamespace(id=9)]],
                               commit_error=IntegrityError("INSERT", {}, Exception("dup")))
        self.assertEqual(9, self._call(session))
        self.assertTrue(session.rolled_back)

    def test_still_missing_after_rollback_is_retryable_503(self):
        session = _FakeSession([[None], [None]],
                               commit_error=IntegrityError("INSERT", {}, Exception("dup")))
        with self.assertRaises(ApiError) as ctx:
            self._call(session)
        self.assertEqual(503, ctx.exception.status)
        self.assertEqual("client_init", ctx.exception.message)


class BatchAuditOrderTests(unittest.TestCase):
    """两次判重之间的竞态：输的那个不许留下「什么都没做」的 start 审计。"""

    def test_audit_is_written_after_successful_registration(self):
        src = inspect.getsource(httpapi_protected.config_backup_batch)
        self.assertLess(src.index("running_id()"), src.index("backup_batch.start("))
        self.assertLess(src.index("backup_batch.start("), src.index("_audit(session"))


class ListenerSessionFactoryTests(unittest.TestCase):
    """构造时注入工厂、run() 不传参是合法启动形态。"""

    def test_run_uses_the_instance_factory(self):
        src = inspect.getsource(trap_listener.TrapListener.run)
        self.assertIn("factory = self.session_factory", src)
        self.assertNotIn("session_factory() if session_factory", src)


class FrontendRegressionTests(unittest.TestCase):
    """前端是静态文件，改完立刻生效——用源码 ratchet 钉住三处口径。"""

    def test_empty_text_does_not_claim_a_window_it_cannot_observe(self):
        self.assertIn("自启动以来累计忽略过", APP_JS)
        self.assertNotIn("这个窗口内只有非链路事件", APP_JS)

    def test_poll_failure_schedules_another_attempt(self):
        self.assertIn("轮询暂时失败，正在重试", APP_JS)
        self.assertIn("轮询连续失败", APP_JS)
        # 成功路径与 catch 路径各安排一次续轮询。
        self.assertEqual(2, APP_JS.count("trapPushPoll(attempt + 1)"))

    def test_capabilities_are_normalized_before_rendering(self):
        self.assertIn('for (const code of ["trap_send", "syslog_center", '
                      '"clock_timezone", "ntp_server", "isolate_vlan"])', APP_JS)
        self.assertIn("return { ...row, capabilities: caps }", APP_JS)


if __name__ == "__main__":
    unittest.main()
