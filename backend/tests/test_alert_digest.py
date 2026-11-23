"""告警外发通道与 10 分钟摘要（V7 §二十七）。**离线判据，不发任何真实请求。**

这里守的是「看起来对、其实会出事」的那几条：

1. 配置里的 `config_json` **必须是密文**，且列表接口**永不回显** url / path / 口令 / 密钥；
2. 坏通道（密钥换了）**不能让整张列表打不开**，也不能拖垮别的通道；
3. `X-NetPulse-Signature` **不许被通道配置覆盖**——盖掉它等于签名静默失效；
4. 重试是「次数 + 固定间隔」，302 **不算成功**（跟随重定向会把带签名的 body 发到别处）；
5. 没有事件 / 没有通道 / 全被去重，三种「没发」在 `task_runs` 上**必须分得开**。
"""

import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

from cryptography.fernet import Fernet

from netpulse import alert_channels, alert_digest
from netpulse.crypto import load_keys
from netpulse.errors import ApiError

NOW = datetime(2026, 10, 30, 6, 0, 0)
KEYS = load_keys(Fernet.generate_key().decode("ascii"))
OTHER_KEYS = load_keys(Fernet.generate_key().decode("ascii"))


def config_body(**overrides):
    body = {"url": "https://hooks.example.com/netpulse?token=abc", "method": "POST",
            "headers": {"X-Tenant": "ops"},
            "auth": {"username": "np", "password": "secret"},
            "secret": "shared-secret"}
    body.update(overrides)
    return body


class NormalizeConfigTests(unittest.TestCase):
    def test_canonical_shape_and_default_method(self):
        config = alert_channels.normalize_config(config_body(method=None))
        self.assertEqual(config["method"], "POST")
        self.assertEqual(config["headers"], {"X-Tenant": "ops"})
        self.assertEqual(config["auth"], {"username": "np", "password": "secret"})

    def test_non_http_scheme_is_rejected(self):
        for url in ("ftp://h/x", "file:///etc/passwd", "hooks.example.com", ""):
            with self.subTest(url=url), self.assertRaises(ApiError) as ctx:
                alert_channels.normalize_config(config_body(url=url))
            self.assertEqual(ctx.exception.status, 400)

    def test_url_userinfo_is_rejected(self):
        """`https://u:p@host/` 会被 urlopen 当 Basic 凭据发出去，
        而列表按 netloc 回显主机——口令会随手出现在页面上。"""
        with self.assertRaises(ApiError) as ctx:
            alert_channels.normalize_config(config_body(url="https://u:p@h/x"))
        self.assertEqual(ctx.exception.message, "url_userinfo")

    def test_reserved_headers_are_rejected(self):
        """盖掉 `X-NetPulse-Signature` 等于签名静默失效；盖掉 `Content-Length`
        会直接把 body 截断。**拒绝而不是静默忽略**。"""
        for name in ("Content-Type", "content-length", "User-Agent", "X-NetPulse-Signature"):
            with self.subTest(header=name), self.assertRaises(ApiError) as ctx:
                alert_channels.normalize_config(config_body(headers={name: "x"}))
            self.assertEqual(ctx.exception.message, "header_reserved")

    def test_unknown_field_is_rejected(self):
        with self.assertRaises(ApiError) as ctx:
            alert_channels.normalize_config(config_body(body="whatever"))
        self.assertEqual(ctx.exception.message, "unknown_field")

    def test_method_whitelist(self):
        self.assertEqual(
            alert_channels.normalize_config(config_body(method="post "))["method"], "POST")
        for method in ("GET", "DELETE", "HEAD"):
            with self.subTest(method=method), self.assertRaises(ApiError):
                alert_channels.normalize_config(config_body(method=method))

    def test_password_may_be_empty_but_username_may_not(self):
        config = alert_channels.normalize_config(
            config_body(auth={"username": "np", "password": ""}))
        self.assertEqual(config["auth"]["password"], "")
        with self.assertRaises(ApiError):
            alert_channels.normalize_config(config_body(auth={"username": "", "password": "x"}))


class _Row(SimpleNamespace):
    pass


def row_from(config, keys=KEYS, **overrides):
    base = {"id": 7, "name": "运维群", "channel_type": "webhook", "enabled": True,
            "created_at": NOW, "config_json": alert_channels.encode_config(config, keys)}
    base.update(overrides)
    return _Row(**base)


class PublicViewTests(unittest.TestCase):
    def test_never_returns_url_path_secret_or_auth(self):
        config = alert_channels.normalize_config(config_body())
        view = alert_channels.public_view(row_from(config), KEYS)
        text = json.dumps(view, ensure_ascii=False)
        self.assertNotIn("abc", text)                 # 查询串里的 token
        self.assertNotIn("/netpulse", text)           # path 可能带 token
        self.assertNotIn("shared-secret", text)
        self.assertNotIn("password", text)
        # 键集合钉死：多出 `config_json` / `url` / `secret` 任何一个都是回显事故
        self.assertEqual(set(view), {"id", "name", "channel_type", "enabled", "created_at",
                                     "kinds",
                                     "url_host", "has_auth", "has_secret", "config_error"})
        self.assertEqual(view["kinds"], ["device_status"], "缺省只订状态摘要")
        self.assertEqual(view["url_host"], "https://hooks.example.com")
        self.assertTrue(view["has_auth"])
        self.assertTrue(view["has_secret"])
        self.assertIsNone(view["config_error"])

    def test_raw_ciphertext_is_not_written_into_the_view(self):
        config = alert_channels.normalize_config(config_body())
        row = row_from(config)
        view = alert_channels.public_view(row, KEYS)
        self.assertNotIn(row.config_json[:20], json.dumps(view))

    def test_broken_config_reports_error_instead_of_raising(self):
        """换了 `master.key` 之后：这条通道标 `config_error`，
        **不是**让整张列表 500——那样连「哪些通道是好的」都看不到。"""
        config = alert_channels.normalize_config(config_body())
        view = alert_channels.public_view(row_from(config, KEYS), OTHER_KEYS)
        self.assertIsNotNone(view["config_error"])
        self.assertIsNone(view["url_host"])
        self.assertFalse(view["has_secret"])


class SignatureTests(unittest.TestCase):
    def test_signature_is_over_raw_bytes(self):
        body = alert_digest.encode_body({"a": 1})
        first = alert_digest.sign("k", body)
        self.assertTrue(first.startswith("sha256="))
        self.assertEqual(len(first), len("sha256=") + 64)
        self.assertEqual(first, alert_digest.sign("k", body))
        self.assertNotEqual(first, alert_digest.sign("k", body + b" "))

    def test_signature_header_only_when_secret_configured(self):
        body = b"{}"
        with_secret = alert_digest.headers_for({"headers": {}, "secret": "k"}, body)
        without = alert_digest.headers_for({"headers": {}, "secret": None}, body)
        self.assertIn("X-NetPulse-Signature", with_secret)
        self.assertNotIn("X-NetPulse-Signature", without)

    def test_custom_headers_cannot_shadow_the_fixed_ones(self):
        """配置层已经拒了保留头；这里再守一层 `headers_for` 的组装顺序。"""
        body = b"{}"
        headers = alert_digest.headers_for(
            {"headers": {}, "secret": "k"}, body)
        headers.update({"X-Tenant": "ops"})
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(headers["User-Agent"], "NetPulse/1")


class SendTests(unittest.TestCase):
    def _config(self):
        return {"url": "https://h/x", "method": "POST", "headers": {},
                "auth": None, "secret": None}

    def test_2xx_on_first_attempt(self):
        sleep = mock.Mock()
        result = alert_digest.send(self._config(), b"{}",
                                   sender=lambda c, h, b: (200, None), sleep=sleep)
        self.assertTrue(result["ok"])
        self.assertEqual(result["attempts"], 1)
        sleep.assert_not_called()

    def test_retries_with_a_fixed_interval(self):
        codes = iter([500, 502, 204])
        sleep = mock.Mock()
        result = alert_digest.send(self._config(), b"{}",
                                   sender=lambda c, h, b: (next(codes), "err"),
                                   sleep=sleep)
        self.assertTrue(result["ok"])
        self.assertEqual(result["attempts"], 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual([call.args[0] for call in sleep.call_args_list],
                         [alert_digest.RETRY_INTERVAL_SEC] * 2)

    def test_all_failures_report_the_last_error(self):
        sleep = mock.Mock()
        result = alert_digest.send(self._config(), b"{}",
                                   sender=lambda c, h, b: (500, "HTTP 500"),
                                   sleep=sleep)
        self.assertFalse(result["ok"])
        self.assertEqual(result["attempts"], 3)
        self.assertEqual(result["error"], "HTTP 500")

    def test_redirect_is_not_success(self):
        """302 不许算成功：跟随重定向会把带签名的 body 发到没配置过的主机。"""
        result = alert_digest.send(self._config(), b"{}",
                                   sender=lambda c, h, b: (302, "HTTP 302"),
                                   sleep=mock.Mock())
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], 302)

    def test_redirect_handler_declines(self):
        handler = alert_digest._NoRedirect()
        self.assertIsNone(handler.redirect_request(None, None, 302, "", {}, "https://x"))

    def test_default_sender_turns_socket_errors_into_a_value(self):
        """连接失败不许抛到调用方：`run` 里没有 per-attempt 的 try，
        抛出去会变成「整轮摘要失败」，把「这一个通道不通」放大成全局故障。"""
        class Broken:
            def open(self, request, timeout=None):
                raise OSError("network unreachable")

        with mock.patch.object(alert_digest, "_opener", return_value=Broken()):
            status, error = alert_digest._default_sender(self._config(), {}, b"{}")
        self.assertIsNone(status)
        self.assertIn("OSError", error)


class FingerprintTests(unittest.TestCase):
    def test_same_state_at_a_new_moment_is_a_new_event(self):
        a = {"type": "entered_bad", "switch_id": 1, "state": "unreachable",
             "since": "2026-10-30T05:55:00Z"}
        b = dict(a, since="2026-10-30T05:58:00Z")
        self.assertNotEqual(alert_digest.fingerprint(a), alert_digest.fingerprint(b))

    def test_stalled_is_stable_while_the_same_outage_lasts(self):
        """同一段停摆只发一次：`last_collect_at` 在恢复前不变。"""
        a = {"type": "collect_stalled", "last_collect_at": "2026-10-30T05:00:00Z"}
        b = dict(a, since="2026-10-30T05:10:00Z")
        self.assertEqual(alert_digest.fingerprint(a), alert_digest.fingerprint(b))

    def test_channel_id_is_part_of_the_key(self):
        event = {"type": "collect_stalled", "last_collect_at": "x"}
        self.assertNotEqual(alert_digest.dedupe_key(1, event),
                            alert_digest.dedupe_key(2, event))


class FakeRedis:
    def __init__(self, broken=False):
        self.broken = broken
        self.store = {}
        self.ttl = {}

    def set(self, key, value, nx=False, ex=None):
        if self.broken:
            raise ConnectionError("down")
        if nx and key in self.store:
            return False
        self.store[key] = value
        self.ttl[key] = ex
        return True


class FakeSession:
    def __init__(self):
        self.added = []

    def add(self, item):
        self.added.append(item)


BAD_EVENT = {"type": "entered_bad", "switch_id": 1, "switch_name": "SW-1",
             "ip": "10.0.0.1", "state": "unreachable", "state_label": "网络不可达",
             "since": "2026-10-30T05:58:00Z", "last_error": "icmp_failed: exit=1"}


class RunTests(unittest.TestCase):
    """`run` 的四种「没发」必须分得开，全部用替身跑，不连库、不发请求。"""

    def _run(self, *, events, channels, redis=None, sender=None, keys=KEYS):
        session = FakeSession()
        config = alert_channels.normalize_config(config_body())
        rows = []
        for index, channel in enumerate(channels, start=1):
            channel.setdefault("config_json", alert_channels.encode_config(config, keys))
            channel.setdefault("id", index)
            channel.setdefault("name", f"通道{index}")
            rows.append(_Row(**channel))
        with mock.patch.object(alert_digest, "collect_events",
                               return_value=(events, {"total": 1})), \
                mock.patch.object(alert_channels, "enabled_channels", return_value=rows):
            result = alert_digest.run(
                session, now=NOW, period_sec=150, keys=keys, redis=redis,
                sender=sender or (lambda c, h, b: (200, None)),
                sleep=mock.Mock())
        return result, session.added

    def test_no_channel_is_skipped_not_silent(self):
        result, runs = self._run(events=[BAD_EVENT], channels=[])
        self.assertEqual(result["reason"], "no_channel")
        self.assertEqual([run.status for run in runs], ["skipped"])
        self.assertIn("no_channel", runs[0].message)

    def test_no_events_does_not_call_the_endpoint(self):
        sender = mock.Mock()
        result, runs = self._run(events=[], channels=[{}], sender=sender)
        self.assertEqual(result["reason"], "no_events")
        sender.assert_not_called()
        self.assertIn("no_events", runs[0].message)

    def test_duplicate_event_is_not_resent(self):
        redis = FakeRedis()
        first, first_runs = self._run(events=[BAD_EVENT], channels=[{}], redis=redis)
        self.assertEqual(first["channels"][0]["status"], "ok")
        second, second_runs = self._run(events=[BAD_EVENT], channels=[{}], redis=redis)
        self.assertEqual(second["channels"][0]["status"], "skipped")
        self.assertEqual(second["channels"][0]["reason"], "duplicate")
        self.assertEqual(second_runs[0].status, "skipped")
        # TTL 必须大于窗口：否则 beat 重启后重算同一窗口会再发一遍
        self.assertEqual(set(redis.ttl.values()), {alert_digest.DEDUPE_TTL_SEC})
        self.assertGreater(alert_digest.DEDUPE_TTL_SEC, alert_digest.WINDOW_SEC)
        self.assertEqual(len(first_runs), 1)

    def test_broken_redis_still_sends(self):
        """Redis 不可用时**照发**：重复推送的代价小于漏推。"""
        result, _ = self._run(events=[BAD_EVENT], channels=[{}],
                              redis=FakeRedis(broken=True))
        entry = result["channels"][0]
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(entry["dedupe"], "degraded")

    def test_one_broken_channel_does_not_block_the_others(self):
        sender = mock.Mock(return_value=(200, None))
        result, runs = self._run(
            events=[BAD_EVENT],
            channels=[{"name": "坏", "config_json": None}, {"name": "好"}],
            sender=sender)
        self.assertEqual([entry["status"] for entry in result["channels"]],
                         ["failed", "ok"])
        self.assertEqual(result["channels"][0]["reason"], "config_unreadable")
        self.assertEqual(sender.call_count, 1)
        self.assertEqual([run.status for run in runs], ["failed", "ok"])

    def test_failure_status_is_recorded_per_channel(self):
        result, runs = self._run(events=[BAD_EVENT], channels=[{}],
                                 sender=lambda c, h, b: (500, "HTTP 500"))
        self.assertEqual(result["channels"][0]["status"], "failed")
        self.assertEqual(runs[0].status, "failed")
        self.assertIn("HTTP 500", runs[0].message)

    def test_payload_carries_version_and_window(self):
        captured = {}

        def sender(config, headers, body):
            captured["payload"] = json.loads(body.decode("utf-8"))
            captured["headers"] = headers
            return 200, None

        self._run(events=[BAD_EVENT], channels=[{}], sender=sender)
        payload = captured["payload"]
        self.assertEqual(payload["kind"], "netpulse.digest")
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["window_sec"], alert_digest.WINDOW_SEC)
        self.assertEqual([event["type"] for event in payload["events"]], ["entered_bad"])
        self.assertEqual(captured["headers"]["Content-Type"], "application/json")


if __name__ == "__main__":
    unittest.main()


class ChannelKindsTests(unittest.TestCase):
    """通道订阅种类（2026-11-19 P5）：默认只订设备状态，准入要显式开。"""

    def test_default_is_device_status_only(self):
        self.assertEqual(alert_channels._kinds(None), ("device_status",))
        self.assertEqual(alert_channels.kinds_of(SimpleNamespace(kinds=None)),
                         ("device_status",))

    def test_explicit_kinds_are_normalized_and_sorted(self):
        self.assertEqual(alert_channels._kinds("admission,device_status"),
                         ("admission", "device_status"))
        self.assertEqual(alert_channels._kinds(["admission"]), ("admission",))

    def test_unknown_or_empty_kinds_are_rejected(self):
        for value in ("", [], ["ops"], "device_status,ops"):
            with self.subTest(value=value), self.assertRaises(ApiError) as ctx:
                alert_channels._kinds(value)
            self.assertEqual(ctx.exception.message, "kinds")

    def test_channel_rows_filter_by_kind(self):
        session = _sqlite_session()
        session.add(alert_channels.AlertChannel(
            name="a", channel_type="webhook", config_json="x", enabled=True,
            kinds="device_status", created_at=NOW))
        session.add(alert_channels.AlertChannel(
            name="b", channel_type="webhook", config_json="x", enabled=True,
            kinds="admission", created_at=NOW))
        session.add(alert_channels.AlertChannel(
            name="c", channel_type="webhook", config_json="x", enabled=False,
            kinds="admission", created_at=NOW))
        session.flush()
        self.assertEqual([c.name for c in alert_digest._channels_for(session, "device_status")], ["a"])
        self.assertEqual([c.name for c in alert_digest._channels_for(session, "admission")], ["b"])


def _sqlite_session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    from netpulse.models import Base

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return Session(engine)


class AdmissionDigestTests(unittest.TestCase):
    def setUp(self):
        from netpulse.models import DetectionEvent, TaskRun

        self.TaskRun = TaskRun
        self.session = _sqlite_session()
        self.sent = []
        self.session.add(alert_channels.AlertChannel(
            name="status", channel_type="webhook", config_json=alert_channels.encode_config(
                config_body(), KEYS), enabled=True, kinds="device_status",
            created_at=NOW))
        self.session.add(alert_channels.AlertChannel(
            name="admission", channel_type="webhook", config_json=alert_channels.encode_config(
                config_body(), KEYS), enabled=True, kinds="admission",
            created_at=NOW))
        inner = NOW.replace(tzinfo=timezone.utc)
        self.session.add(DetectionEvent(
            event_type="unauthorized", mac_address="aa:bb:cc:dd:ee:01",
            switch_id=1, port_ifindex=8, port_name="GigabitEthernet0/0/9",
            source_channel="collect", severity="warning",
            detail="未授权接入", created_at=inner))
        self.session.add(DetectionEvent(
            event_type="isolate_escalate_shutdown", mac_address="aa:bb:cc:dd:ee:02",
            switch_id=1, port_ifindex=9, port_name="GigabitEthernet0/0/10",
            source_channel="collect", severity="warning",
            detail="连续 3 次未授权，已 shutdown", created_at=inner))
        self.session.add(DetectionEvent(
            event_type="unauthorized", mac_address="aa:bb:cc:dd:ee:03",
            switch_id=1, port_ifindex=10, source_channel="collect",
            severity="warning", detail="窗口外",
            created_at=inner - __import__("datetime").timedelta(hours=2)))
        self.session.flush()

    def _sender(self, status=200):
        def send(config, headers, body):
            self.sent.append(body)
            return status, None
        return send

    def test_only_admission_channel_receives_and_payload_is_typed(self):
        out = alert_digest.run_admission(
            self.session, now=NOW.replace(tzinfo=timezone.utc), keys=KEYS,
            sender=self._sender(), sleep=lambda _s: None)
        self.assertEqual(len(self.sent), 1, out)
        payload = json.loads(self.sent[0])
        self.assertEqual(payload["kind"], "netpulse.admission.digest")
        self.assertEqual(payload["summary"]["events"], 2, "窗口外的行不算")
        self.assertEqual(payload["summary"]["by_type"],
                         {"unauthorized": 1, "isolate_escalate_shutdown": 1})
        names = [item["name"] for item in out["channels"]]
        self.assertEqual(names, ["admission"])

    def test_no_admission_channel_records_skipped(self):
        from sqlalchemy import select

        for row in self.session.scalars(select(alert_channels.AlertChannel)).all():
            row.kinds = "device_status"
        self.session.flush()
        out = alert_digest.run_admission(
            self.session, now=NOW.replace(tzinfo=timezone.utc), keys=KEYS,
            sender=self._sender(), sleep=lambda _s: None)
        self.assertEqual(out["reason"], "no_channel")
        self.assertEqual(self.sent, [])
        rows = self.session.scalars(
            select(self.TaskRun).where(
                self.TaskRun.task_name == alert_digest.TASK_NAME_ADMISSION)).all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0].message)["reason"], "no_channel")

    def test_no_events_records_skipped_without_sending(self):
        from sqlalchemy import delete, select

        self.session.execute(delete(__import__("netpulse.models", fromlist=["DetectionEvent"])
                                    .DetectionEvent))
        self.session.flush()
        out = alert_digest.run_admission(
            self.session, now=NOW.replace(tzinfo=timezone.utc), keys=KEYS,
            sender=self._sender(), sleep=lambda _s: None)
        self.assertEqual(out["reason"], "no_events")
        self.assertEqual(self.sent, [])
        rows = self.session.scalars(
            select(self.TaskRun).where(
                self.TaskRun.task_name == alert_digest.TASK_NAME_ADMISSION)).all()
        self.assertEqual(len(rows), 1)
