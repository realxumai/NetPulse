"""2026-11-10 全仓体检：跨模块修复的离线回归钉子（V7 §30.27）。

**全部不连设备、不连库、不写 /etc**。每个用例都对应一条已修的确定性偏差；
改动前能复现、改动后才绿。与 `test_stage_audit_20261110.py` 的分工：那一批
钉 §30.26 的体检修复，这一批钉 §30.27。
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlsplit

from sqlalchemy.exc import SQLAlchemyError

from netpulse import (alert_channels, app_settings, auth, backup_batch,
                      collect_health, config_push, config_templates, db,
                      enforce_service, httpapi, status_rollup, stores)
from netpulse.enforce_plan import KIND_ENQUEUE, Decision
from netpulse.errors import ApiError
from netpulse.models import TaskRun

NOW = datetime(2026, 11, 10, 12, 0, 0)


class DefaultPeriodTests(unittest.TestCase):
    def test_collect_health_shares_the_one_default_period(self):
        """停摆阈值与 `configured_period()` 的回落值不许再各写一份。"""
        self.assertEqual(stores.DEFAULT_COLLECT_PERIOD_SEC, 90)
        self.assertEqual(collect_health.DEFAULT_PERIOD_SEC,
                         stores.DEFAULT_COLLECT_PERIOD_SEC)


class WebhookTargetTests(unittest.TestCase):
    def test_standard_private_ip_is_still_rejected(self):
        with self.assertRaises(ApiError) as ctx:
            alert_channels._check_webhook_target(urlsplit("http://127.0.0.1:6379/"))
        self.assertEqual(ctx.exception.status, 400)

    def test_non_standard_ipv4_literals_cannot_be_read_as_domains(self):
        """`ipaddress` 不认、`libc` 认：这四种都是回环，必须一样被拒。"""
        for host in ("127.1", "2130706433", "0x7f000001", "0177.0.0.1"):
            with self.subTest(host=host), self.assertRaises(ApiError):
                alert_channels._check_webhook_target(urlsplit(f"http://{host}:6379/"))

    def test_a_real_domain_is_still_left_to_the_firewall(self):
        alert_channels._check_webhook_target(urlsplit("https://alerts.example.com/hook"))

    def test_public_ip_is_allowed(self):
        alert_channels._check_webhook_target(urlsplit("https://8.8.8.8/hook"))


class InputValidationTests(unittest.TestCase):
    def test_idem_key_rejects_non_string_with_400_not_500(self):
        for bad in (123, ["x"], {"x": 1}):
            with self.subTest(bad=bad), self.assertRaises(ApiError):
                auth.idem_key(bad, {})
        self.assertEqual(auth.idem_key("TICKET-1", {}), "TICKET-1")

    def test_wizard_integer_fields_reject_garbage_with_400(self):
        with self.assertRaises(ApiError) as ctx:
            httpapi._int_or_400({"n": "abc"}, "n")
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(httpapi._int_or_400({"n": "8"}, "n"), 8)


class AppSettingsTests(unittest.TestCase):
    def test_timestamp_uses_the_single_db_iso_exit(self):
        moment = datetime(2026, 11, 10, 4, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(app_settings._timestamp(moment), db.iso(moment))
        self.assertTrue(app_settings._timestamp(moment).endswith("Z"))

    def test_two_warnings_are_both_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "app_settings.json"
            path.write_text("{broken", encoding="utf-8")
            with mock.patch.dict(os.environ, {app_settings.ENV_KEY: "not-an-ip"}):
                warning = app_settings.state(path)["warning"]
        self.assertIn(app_settings.WARN_CORRUPT, warning)
        self.assertIn(app_settings.WARN_ENV_INVALID, warning)


class BackupScopeTests(unittest.TestCase):
    def test_paused_is_reported_before_sample_age(self):
        """人工停采后样本必然变旧，跳过原因仍必须是 paused。"""
        switch = SimpleNamespace(id=1, name="s1", is_active=True,
                                 vendor="huawei", collect_paused=True)
        with mock.patch("netpulse.status_service.reach_of",
                        return_value=("paused", "stale", 9999)):
            excluded = backup_batch.select_online(
                [switch], {1: object()}, now=NOW, threshold_sec=300)["scope"]["excluded"]
        self.assertEqual(excluded["paused"], 1)
        self.assertEqual(excluded["status_unknown"], 0)


class SlowFirmwareTimeoutTests(unittest.TestCase):
    def test_read_device_passes_the_firmware_timeout(self):
        """dry-run 与 verify/save 必须用同一个建链超时，慢固件不能一半判定不可达。"""
        seen = {}

        class FakeSession:
            def __init__(self, switch, keys, *, conn_timeout=None):
                seen["conn_timeout"] = conn_timeout

            def read_facts(self, *, read_trap=True):
                seen["read_trap"] = read_trap
                return {"config_text": ""}

            def close(self):
                pass

        with mock.patch.object(config_push, "DeviceSession", FakeSession), \
                mock.patch.object(config_push, "fp_timeout", return_value=30):
            config_push.read_device(SimpleNamespace(firmware_version="slow"), object())
        self.assertEqual(seen["conn_timeout"], 30)


class TemplateHarvestTests(unittest.TestCase):
    def test_harvest_reuses_latest_backups_instead_of_loading_every_row(self):
        class FakeResult:
            def all(self):
                return []

        class FakeSession:
            def scalars(self, _stmt):
                return FakeResult()

        with mock.patch("netpulse.engine_id.latest_backups",
                        return_value={}) as latest:
            rows = config_templates.harvest_from_db(FakeSession())
        latest.assert_called_once()
        self.assertEqual(rows, [])


class MaintenanceRollbackTests(unittest.TestCase):
    def test_db_error_rolls_back_and_replays_earlier_task_runs(self):
        """第二步骤炸了不能吃掉整班次，也不能把第一步的记录一起回滚掉。"""
        class FakeSession:
            def __init__(self):
                self.added = []
                self.rolled_back = 0

            def add(self, obj):
                self.added.append(obj)

            def rollback(self):
                self.rolled_back += 1
                self.added.clear()

        session = FakeSession()
        calls = {"n": 0}

        def rollup_hours(*_a, **_k):
            calls["n"] += 1
            return {"task": "h"}

        def boom(*_a, **_k):
            calls["n"] += 1
            raise SQLAlchemyError("达梦断了")

        with mock.patch.object(status_rollup, "rollup_hours", rollup_hours), \
                mock.patch.object(status_rollup, "rollup_days", boom), \
                mock.patch.object(status_rollup, "cleanup",
                                  lambda *_a, **_k: {"task": "c"}):
            out = status_rollup.run_maintenance(session, now=NOW, period_sec=150)
        self.assertEqual(session.rolled_back, 1)
        self.assertEqual(len([x for x in session.added if isinstance(x, TaskRun)]), 3)
        self.assertIn("error", out["status_rollup_1d"])
        self.assertEqual(calls["n"], 2)


class AlreadyBlockedTests(unittest.TestCase):
    def test_already_blocked_is_a_skip_not_a_failure(self):
        """正常跳过不该计入 failed，更不该发 enforce_failed 告警。"""
        decision = Decision(
            mac="aa:bb:cc:dd:ee:01", switch_id=1, port_ifindex=7,
            port_name="GE0/0/7", port_role="user", kind=KIND_ENQUEUE,
            reason="unauthorized", requested_action="shutdown",
            action_taken="shutdown")
        context = enforce_service.EnforceContext(
            open_blocks={(1, 7): object()}, dry_run=False, now=NOW)
        def must_not_connect(_sid):
            raise AssertionError("已有未释放记录时不该连设备")

        summary = enforce_service.run_enforce(
            [decision], channel_for=must_not_connect, context=context)
        item = summary["results"][0]
        self.assertEqual(item["result"], "skipped")
        self.assertEqual(item["reason"], "already_blocked")
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(summary["skipped"], 1)
        self.assertEqual(
            [e["event_type"] for e in enforce_service.outcome_events(summary)],
            ["enforce_skipped"])


class FrontendRatchetTests(unittest.TestCase):
    """jsdom 验收之外的两处静态钉子（切页单次刷新 / 筛选不发请求）。"""
    ROOT = Path(__file__).resolve().parents[2] / "frontend" / "static"

    @classmethod
    def setUpClass(cls):
        cls.app_js = (cls.ROOT / "app.js").read_text(encoding="utf-8")
        cls.index_html = (cls.ROOT / "index.html").read_text(encoding="utf-8")

    def test_menu_navigation_refreshes_once(self):
        self.assertIn("由 hashchange 统一驱动 refresh", self.app_js)
        self.assertNotIn("location.hash = name\n      error.value = \"\"\n      refresh()",
                         self.app_js)

    def test_capability_filters_are_local_only(self):
        self.assertNotIn('capFilter.trapState" style="width: 170px" clearable placeholder="trap 能力：全部" @change',
                         self.index_html)
        self.assertIn("trapPushBusy.value = false", self.app_js)


class CrossColumnReportingTests(unittest.TestCase):
    """§30.28：V7 §4.3.3 承诺「非 0 时随采集结果上报」，旧实现没带这个字段。

    两条都走**假 walk**（不连设备）：只钉「report 里的事件数有没有进 blob」，
    不重复验证 `walk_column` 的计数分支（那是 `test_getbulk_boundary` 的职责）。
    """

    def test_side_column_blob_carries_crossed_mid_walk(self):
        from netpulse import collect_columns

        async def fake(credentials, userdata, base, *, method, row_sink):
            # 签名故意不含 `engine` / `**kwargs`：`supports_engine()` 才会判 False，
            # 不去开真的 SnmpEngine。
            return [], {"completed": True, "stop_reason": "end_of_column",
                        "crossed_mid_walk": 3, "requests": 1, "cursors": [base]}

        blob = collect_columns.walk_side_columns(
            {"ip_address": "198.51.100.1"}, walk_fn=fake,
            columns=[("if_name", "1.3.6.1.2.1.31.1.1.1.1")])
        self.assertEqual(blob["if_name"]["crossed_mid_walk"], 3)

    def test_serial_blob_carries_crossed_mid_walk(self):
        import asyncio

        from netpulse import collect_columns, mac_probe

        seen: dict = {}

        async def fake(credentials, userdata, base, **kwargs):
            return [], {"completed": True, "stop_reason": "end_of_column",
                        "crossed_mid_walk": 2}

        def capture(blob):
            seen.update(blob)
            return None

        # `_read_serial` 里的两处 import 都是函数内的，patch 模块属性即可。
        with mock.patch("netpulse.snmp_walk.walk_column", fake), \
                mock.patch.object(collect_columns, "parse_entity_serial", capture):
            asyncio.run(mac_probe._read_serial(
                {"ip_address": "198.51.100.1"}, 3.0, 0))
        self.assertTrue(seen, "假 walk 一列都没走到，契约测试空跑了")
        self.assertTrue(all(row["crossed_mid_walk"] == 2 for row in seen.values()))


if __name__ == "__main__":
    unittest.main()
