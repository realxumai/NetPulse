"""不连设备、不连达梦的骨架检查。"""

import os
import pathlib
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
        # 2-4：Token 的录入路径。签发响应里才有明文，列表永不回密钥。
        self.assertIn("/api/v1/api-clients", paths)
        self.assertIn("/api/v1/api-clients/{client_id}/tokens", paths)
        self.assertNotIn("/api/v1/external/ports/unblock", paths)
        self.assertNotIn("/api/v1/external/ops/trunk-vlan:apply", paths)
        # 3-3：解除阻断在**内部**接口上（走会话），外部 `unblock` 仍不开——
        # 那要 §8.3 的 scope 与幂等键，不是这一版。
        self.assertIn("/api/v1/block-records/{record_id}/release", paths)
        # W1-1（2026-10-22）：阻断记录**列表**。在这之前只有 `release` 与
        # `false-positive` 两个 POST——`apply` 之后运维既核对不了「发了什么命令」，
        # 也拿不到记录号去解除，只能查库。
        self.assertIn("/api/v1/block-records", paths)

    def test_policy_update_route_is_put(self):
        """2-5：动作升级走 `PUT /policies/{id}`；停用仍是独立的 `POST .../disable`。

        两者不能合并：停用会把 `scope_key` 置空，再启用必须重新占位（V7 §5.2.1）。
        """
        key = Fernet.generate_key()
        app = create_app(
            engine=object(),
            nonce=MemoryNonce(),
            replicas=FileReplicaStore(os.devnull),
            master_keys=[Fernet(key)],
            master_raw=key,
        )
        verbs = {}
        for route in app.routes:
            path = getattr(route, "path", "")
            if path.startswith("/api/v1/policies"):
                verbs[path] = set(getattr(route, "methods", set()))
        self.assertIn("PUT", verbs.get("/api/v1/policies/{policy_id}", set()))
        self.assertNotIn("PUT", verbs.get("/api/v1/policies", set()))
        self.assertIn("POST", verbs.get("/api/v1/policies/{policy_id}/disable", set()))

    def test_index_links_carry_a_file_stamp(self):
        """首页必须把 `app.js` / `app.css` 的引用改写成带时间戳的 URL。

        起因是白名单加「IP 地址」列之后，服务端已经是对的、用户那边仍然看不到：
        `no-cache` 只保证「请求了就要回源校验」，管不了「根本不发请求」（已开的
        标签页、前进后退、恢复会话都不发）。带时间戳的 URL 让文件一改 URL 就变，
        浏览器手里没有新 URL 的副本，绕不过去。

        同时守一条边界：**`/vendor/` 下的引用不许动**。那是锁定版本的第三方库，
        跟着时间戳变就等于每次都全量重下，把长缓存的意义抹掉。
        """
        import asyncio

        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            (root / "index.html").write_text(
                '<link rel="stylesheet" href="/app.css">'
                '<script src="/app.js"></script>'
                '<script src="/vendor/vue.global.prod.js"></script>',
                encoding="utf-8",
            )
            (root / "app.css").write_text("", encoding="utf-8")
            (root / "app.js").write_text("", encoding="utf-8")

            key = Fernet.generate_key()
            app = create_app(
                engine=object(),
                nonce=MemoryNonce(),
                replicas=FileReplicaStore(os.devnull),
                master_keys=[Fernet(key)],
                master_raw=key,
                static_dir=folder,
            )
            handler = next(
                route.endpoint
                for route in app.routes
                if getattr(route, "path", "") == "/" and "GET" in getattr(route, "methods", set())
            )
            body = asyncio.run(handler()).body.decode("utf-8")

        self.assertIn("/app.css?v=", body)
        self.assertIn("/app.js?v=", body)
        self.assertIn('src="/vendor/vue.global.prod.js"', body)
        self.assertNotIn("/vendor/vue.global.prod.js?v=", body)

    def test_collect_queue_only(self):
        """三个队列路由：采集、阻断、状态滚动。**阻断单独一个**，免得 SSH 把采集轮拖住。"""
        self.assertEqual(list(celery_app.conf.task_routes),
                         ["netpulse.collect_tick", "netpulse.enforce_round",
                          "netpulse.status_maintenance"])
        self.assertEqual(celery_app.conf.task_routes["netpulse.collect_tick"]["queue"], "collect")
        self.assertEqual(celery_app.conf.task_routes["netpulse.enforce_round"]["queue"], "enforce")
        self.assertEqual(
            celery_app.conf.task_routes["netpulse.status_maintenance"]["queue"], "collect")
        old = os.environ.pop("SNMP_COLLECT_ENABLED", None)
        try:
            # §26.2：滚动与清理是纯 SQL 任务，**不依赖采集开关**，开关关着也登记。
            schedule = beat_schedule()
            self.assertEqual(list(schedule), ["status-maintenance"])
            self.assertEqual(schedule["status-maintenance"]["task"],
                             "netpulse.status_maintenance")
            self.assertEqual(schedule["status-maintenance"]["schedule"], 600.0)
        finally:
            if old is not None:
                os.environ["SNMP_COLLECT_ENABLED"] = old

    def test_tick_does_not_poll(self):
        """开关关着不是失败。开着但没有数据库会话也不取数。"""
        walked = []

        def walk_fn(*_args, **_kwargs):
            walked.append(1)
            raise AssertionError("walked")

        self.assertEqual(tick(enabled=False)["reason"], "snmp_collect_disabled")
        opened = tick(MacSource(), enabled=True, walk_fn=walk_fn)
        self.assertEqual(opened["reason"], "needs_session")
        self.assertEqual(opened["dispatched"], False)
        self.assertEqual(walked, [])

    def test_preview_does_not_write_replicas(self):
        """预览**只算不写**：`w_init` 是占位初值，`capacity` 给建议，运行值不动。

        ⚠ 2026-10-17 改过这里的断言：原来断言 `suggested_w is None`
        （那时只有 2 批，规则不出数）。第三批落地后规则**本来就该出数**，
        所以真正要守的不变式是 **「预览永远不写 `COLLECT_REPLICAS`」**，
        那一条对 2 批和 3 批都成立。**别把「当前样本够不够」写成不变量。**
        """
        with tempfile.TemporaryDirectory() as folder:
            store = FileReplicaStore(os.path.join(folder, "replicas.json"))
            preview = preview_replicas(20, 60)
            self.assertEqual(preview["w_init"], 8)
            # **不变式**：预览不写运行值
            self.assertFalse(preview["writes_collect_replicas"])
            self.assertIsNone(store.get())
            # 三批齐了之后建议值与 min/中位/max 要一起给
            capacity = preview["capacity"]
            self.assertTrue(capacity["sufficient"])
            self.assertEqual(capacity["suggested_w"], 19)
            self.assertAlmostEqual(capacity["spread"]["load_median"], 12.810, places=3)
            self.assertEqual(capacity["spread"]["w_rec_max"], 28)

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
