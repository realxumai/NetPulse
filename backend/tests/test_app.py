"""不连设备、不连达梦的骨架检查。"""

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet

from netpulse.auth import verify_hmac
from netpulse.celery_app import app as celery_app
from netpulse.celery_app import beat_schedule
from netpulse.collect_shell import tick
from netpulse.errors import ApiError
from netpulse.httpapi import create_app
from netpulse.services import preview_replicas
from netpulse.sign import sign
from netpulse.snmp_source import MacSource
from netpulse.stores import FileReplicaStore, MemoryNonce


class AppTests(unittest.TestCase):
    def test_routes_stay_in_phase1(self):
        key = Fernet.generate_key()
        app = create_app(
            engine=object(),
            nonce=MemoryNonce(),
            replicas=FileReplicaStore(os.devnull),
            master_keys=[Fernet(key)],
            master_raw=key,
        )
        paths = {getattr(route, "path", "") for route in app.routes}
        self.assertIn("/api/v1/external/whitelists", paths)
        self.assertIn("/api/v1/switches", paths)
        self.assertIn("/api/v1/devices", paths)
        self.assertIn("/api/v1/events", paths)
        self.assertIn("/api/v1/audit-logs", paths)
        self.assertIn("/api/v1/session/password", paths)
        self.assertNotIn("/api/v1/external/ports/unblock", paths)
        self.assertNotIn("/api/v1/external/ops/trunk-vlan:apply", paths)

    def test_collect_queue_only(self):
        self.assertEqual(list(celery_app.conf.task_routes), ["netpulse.collect_tick"])
        self.assertEqual(celery_app.conf.task_routes["netpulse.collect_tick"]["queue"], "collect")
        old = os.environ.pop("SNMP_COLLECT_ENABLED", None)
        try:
            self.assertEqual(beat_schedule(), {})
        finally:
            if old is not None:
                os.environ["SNMP_COLLECT_ENABLED"] = old

    def test_tick_does_not_poll(self):
        """**开关关着不是失败**，打开也不会立刻采集（worker 还没接）。

        原断言是 `collection_not_ready`（那时靠 `MacSource.walk` 抛异常表达
        「一期不采集」）。实现落地后把那两件事分开：
        开关在 `collect_shell`，取数在 `snmp_source`。
        """
        self.assertEqual(tick(enabled=False)["reason"], "snmp_collect_disabled")
        self.assertEqual(tick(MacSource(), enabled=True)["reason"], "worker_not_wired")

    def test_preview_does_not_write_replicas(self):
        with tempfile.TemporaryDirectory() as folder:
            store = FileReplicaStore(os.path.join(folder, "replicas.json"))
            preview = preview_replicas(20, 60)
            self.assertEqual(preview["w_init"], 8)
            self.assertFalse(preview["writes_collect_replicas"])
            self.assertIsNone(store.get())

    def test_hmac_and_nonce(self):
        secret = b"top-secret"
        now = datetime(2026, 10, 11, 8, 0, tzinfo=timezone.utc)
        stamp = str(int(now.timestamp()))
        body = b'{"approval_ticket_id":"OA-1"}'
        signature = sign(secret, "POST", "/api/v1/external/whitelists", stamp, "n1", body)
        headers = {"X-Timestamp": stamp, "X-Nonce": "n1", "X-Signature": signature}
        store = MemoryNonce()
        verify_hmac(secret, "POST", "/api/v1/external/whitelists", headers, body, now, store, 7)
        with self.assertRaises(ApiError) as replay:
            verify_hmac(secret, "POST", "/api/v1/external/whitelists", headers, body, now, store, 7)
        self.assertEqual(replay.exception.status, 401)
        late = now + timedelta(minutes=6)
        headers["X-Nonce"] = "n2"
        with self.assertRaises(ApiError) as expired:
            verify_hmac(secret, "POST", "/api/v1/external/whitelists", headers, body, late, store, 7)
        self.assertEqual(expired.exception.message, "timestamp")


if __name__ == "__main__":
    unittest.main()
