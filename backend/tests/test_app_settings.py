"""trap 接收地址的网页设置（V7 §30.14，2026-11-09）。

钉住四条不能退的判据：

1. **优先级**：网页设置 > env > 未配置；清除网页设置能回落到 env；
2. **回落可见**：文件坏 / 值非法 / env 非法都不静默顶替，`warning` 说得出是哪一种；
3. **写路径**：非法 IPv4 不落盘；写入原子、保留其它键；清除留痕；
4. **端点**：GET 只读、POST 必须 confirm、非法值 400、写入落审计、未登录 401，
   且 `switch_capability.receive_address()` 与端点读到的是同一个值。

全部用临时文件 + SQLite 内存库，不碰 `.runtime/app_settings.json`、不碰真库、
不连设备。
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse import app_settings, auth, switch_capability as sc

sys.path.insert(0, os.path.dirname(__file__))
from asgi_support import call  # noqa: E402

from netpulse.httpapi import create_app  # noqa: E402
from netpulse.models import AuditLog, Base, User  # noqa: E402
from netpulse.stores import FileReplicaStore, MemoryNonce  # noqa: E402

NOW = datetime(2026, 11, 9, 8, 0, tzinfo=timezone.utc)
PATH = "/api/v1/settings/trap-receive-address"


class _Isolated(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "app_settings.json"
        patcher = mock.patch.object(app_settings, "SETTINGS_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {app_settings.ENV_KEY: ""})
        env.start()
        self.addCleanup(env.stop)


class NormalizeTests(_Isolated):
    def test_accepts_plain_ipv4_and_strips_spaces(self):
        self.assertEqual(app_settings.normalize_address(" 192.127.32.11 "),
                         "192.127.32.11")

    def test_rejects_non_ipv4_and_unusable_destinations(self):
        for bad in (None, 123, "", "   ", "192.127.32.999", "192.127.32.11/24",
                    "nac.example.com", "::1", "0.0.0.0", "127.0.0.1",
                    "224.0.0.1", "255.255.255.255", "240.0.0.1"):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as ctx:
                app_settings.normalize_address(bad)
            self.assertEqual(str(ctx.exception), "receive_address")


class StateTests(_Isolated):
    def _write(self, payload):
        self.path.write_text(json.dumps(payload), encoding="utf-8")

    def test_unset_is_explicit(self):
        st = app_settings.state()
        self.assertIsNone(st["address"])
        self.assertEqual(st["source"], app_settings.SOURCE_UNSET)
        self.assertIsNone(st["warning"])

    def test_env_is_the_fallback(self):
        os.environ[app_settings.ENV_KEY] = "192.127.32.11"
        st = app_settings.state()
        self.assertEqual(st["address"], "192.127.32.11")
        self.assertEqual(st["source"], app_settings.SOURCE_ENV)
        self.assertEqual(st["env_address"], "192.127.32.11")

    def test_web_setting_wins_over_env_and_conflict_is_visible(self):
        os.environ[app_settings.ENV_KEY] = "192.127.32.11"
        app_settings.save("192.127.32.99", operator="admin", now=NOW)
        st = app_settings.state()
        self.assertEqual(st["address"], "192.127.32.99")
        self.assertEqual(st["source"], app_settings.SOURCE_WEB)
        self.assertTrue(st["env_conflict"])
        self.assertEqual(st["updated_by"], "admin")
        self.assertTrue(st["updated_at"].endswith("Z"))

    def test_clear_falls_back_to_env_and_leaves_a_trace(self):
        os.environ[app_settings.ENV_KEY] = "192.127.32.11"
        app_settings.save("192.127.32.99", operator="admin", now=NOW)
        st = app_settings.clear(operator="admin", now=NOW)
        self.assertEqual(st["source"], app_settings.SOURCE_ENV)
        self.assertEqual(st["address"], "192.127.32.11")
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertNotIn(app_settings.KEY, payload)
        self.assertEqual(payload[app_settings.KEY + "_last_clear"]["by"], "admin")

    def test_other_keys_survive_save_and_clear(self):
        self._write({"future_setting": {"value": 7}})
        app_settings.save("192.127.32.11", operator="admin", now=NOW)
        app_settings.clear(operator="admin", now=NOW)
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(payload["future_setting"], {"value": 7})

    def test_invalid_stored_value_is_ignored_but_reported(self):
        os.environ[app_settings.ENV_KEY] = "192.127.32.11"
        self._write({app_settings.KEY: {"value": "not-an-ip"}})
        st = app_settings.state()
        self.assertEqual(st["source"], app_settings.SOURCE_ENV)
        self.assertEqual(st["warning"], app_settings.WARN_STORED_INVALID)

    def test_corrupt_and_unreadable_files_are_reported(self):
        self.path.write_text("{ this is not json", encoding="utf-8")
        self.assertEqual(app_settings.state()["warning"], app_settings.WARN_CORRUPT)
        self._write([])  # 顶层不是对象
        self.assertEqual(app_settings.state()["warning"], app_settings.WARN_CORRUPT)

    def test_invalid_env_is_reported(self):
        os.environ[app_settings.ENV_KEY] = "999.1.1.1"
        st = app_settings.state()
        self.assertIsNone(st["address"])
        self.assertEqual(st["warning"], app_settings.WARN_ENV_INVALID)

    def test_atomic_write_leaves_no_tmp_file(self):
        app_settings.save("192.127.32.11", operator="admin", now=NOW)
        self.assertFalse(self.path.with_name(self.path.name + ".tmp").exists())

    def test_judge_reads_the_same_effective_address(self):
        os.environ[app_settings.ENV_KEY] = "192.127.32.11"
        self.assertEqual(sc.receive_address(), "192.127.32.11")
        app_settings.save("192.127.32.99", operator="admin", now=NOW)
        self.assertEqual(sc.receive_address(), "192.127.32.99")
        app_settings.clear(operator="admin", now=NOW)
        self.assertEqual(sc.receive_address(), "192.127.32.11")


class EndpointTests(_Isolated):
    def setUp(self):
        super().setUp()
        self.key = Fernet.generate_key()
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as session:
            session.add(User(username="tester", password_hash="x",
                             role="admin", is_active=True))
            session.commit()
        self.app = create_app(
            engine=self.engine, nonce=MemoryNonce(),
            replicas=FileReplicaStore(os.devnull),
            master_keys=[Fernet(self.key)], master_raw=self.key,
            clock=lambda: NOW)
        self.token = auth.issue_session("tester", self.key, NOW)

    def _request(self, method, body=None, *, authed=True):
        headers = {"authorization": "Bearer " + self.token} if authed else {}
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        status, _, payload = call(self.app, method=method, path=PATH,
                                  body=raw, headers=headers)
        return status, json.loads(payload or b"{}")

    def test_get_is_readonly_and_describes_both_sources(self):
        os.environ[app_settings.ENV_KEY] = "192.127.32.11"
        status, body = self._request("GET")
        self.assertEqual(status, 200)
        data = body["data"]
        self.assertEqual(data["address"], "192.127.32.11")
        self.assertEqual(data["source"], app_settings.SOURCE_ENV)
        self.assertEqual(data["env_key"], "TRAP_RECEIVE_ADDRESS")
        self.assertFalse(self.path.exists(), "GET 不许创建设置文件")

    def test_post_requires_confirm(self):
        status, body = self._request("POST", {"address": "192.127.32.11"})
        self.assertEqual(status, 400)
        self.assertEqual(body["message"], "settings_confirm")
        self.assertFalse(self.path.exists())

    def test_post_rejects_bad_address_without_writing(self):
        status, body = self._request(
            "POST", {"address": "192.127.32.999", "confirm": True})
        self.assertEqual(status, 400)
        self.assertEqual(body["message"], "receive_address")
        self.assertFalse(self.path.exists())

    def test_post_writes_setting_and_audit(self):
        os.environ[app_settings.ENV_KEY] = "192.127.32.11"
        status, body = self._request(
            "POST", {"address": "192.127.32.99", "confirm": True})
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["source"], app_settings.SOURCE_WEB)
        with Session(self.engine) as session:
            rows = session.scalars(select(AuditLog)).all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].username, "tester")
        self.assertEqual(rows[0].action, "settings.trap_receive_address.set")
        detail = json.loads(rows[0].detail)
        self.assertEqual(detail["old"], "192.127.32.11")
        self.assertEqual(detail["new"], "192.127.32.99")

    def test_post_clear_falls_back_to_env(self):
        os.environ[app_settings.ENV_KEY] = "192.127.32.11"
        self._request("POST", {"address": "192.127.32.99", "confirm": True})
        status, body = self._request("POST", {"address": "", "confirm": True})
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["source"], app_settings.SOURCE_ENV)
        with Session(self.engine) as session:
            actions = [row.action for row in session.scalars(select(AuditLog))]
        self.assertIn("settings.trap_receive_address.clear", actions)

    def test_unauthenticated_is_401(self):
        status, _ = self._request("GET", authed=False)
        self.assertEqual(status, 401)
        status, _ = self._request(
            "POST", {"address": "192.127.32.11", "confirm": True}, authed=False)
        self.assertEqual(status, 401)
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
