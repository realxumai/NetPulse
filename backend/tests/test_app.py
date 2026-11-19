"""不连设备、不连达梦的骨架检查。"""

import os
import pathlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet

from netpulse.auth import ALLOWED_SCOPES, parse_scopes, require_scope, verify_hmac
from netpulse.celery_app import app as celery_app
from netpulse.celery_app import beat_schedule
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
        # B3（2026-11-06）：trap destination 的 dry-run 与 apply 都已落地；apply 走 ops 队列。
        self.assertIn("/api/v1/external/ops/trap-target:dry-run", paths)
        self.assertIn("/api/v1/external/ops/trap-target:apply", paths)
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
        """四条队列路由：采集（`collect_dispatch` + `poll_switch`）、阻断、状态维护、配置下发。

        **阻断单独一个**，免得 SSH 把采集轮拖住；
        **状态维护也单独一个**（2026-11-04，容量第 2 步）——它原来叫「低频轻任务」，
        实测整班 55.8~150.6 秒且每 600 秒一班，占的还是采集槽。
        **配置下发（B3，2026-11-06）也单独一个 `ops`**：它同样开 SSH 写设备，
        不能与 `enforce` 混队列，更不能进 `collect`（V7 §21.6.7）。
        「`task_routes` 与 beat 的 `options.queue` 必须同值」这条判据在
        `tests/test_maintenance_queue.py::TaskRoutingTests`，两条不重复。
        """
        self.assertEqual(list(celery_app.conf.task_routes),
                         ["netpulse.collect_dispatch", "netpulse.poll_switch",
                          "netpulse.enforce_round", "netpulse.status_maintenance",
                          "netpulse.trap_target_apply"])
        self.assertEqual(celery_app.conf.task_routes["netpulse.collect_dispatch"]["queue"], "collect")
        self.assertEqual(celery_app.conf.task_routes["netpulse.poll_switch"]["queue"], "collect")
        self.assertEqual(celery_app.conf.task_routes["netpulse.enforce_round"]["queue"], "enforce")
        self.assertEqual(
            celery_app.conf.task_routes["netpulse.status_maintenance"]["queue"], "maintenance")
        self.assertEqual(
            celery_app.conf.task_routes["netpulse.trap_target_apply"]["queue"], "ops")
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

    def test_removed_scopes_are_rejected_but_legacy_tokens_unaffected(self):
        """C2（2026-11-11）：`block:write` 等 4 个无端点 scope 已从 ALLOWED_SCOPES 移除。

        - 新签发的 token 申请这些 scope 必须 400（`parse_scopes` 对未知值本就拒绝）；
        - 库里既有 token 若已带这些 scope，`require_scope` 只查交集、不查 ALLOWED_SCOPES，
          存量 token 不受影响。
        """
        removed = {"block:write", "ops:trunk-vlan", "policy:write", "credential:write"}
        self.assertTrue(removed.isdisjoint(ALLOWED_SCOPES))
        for scope in sorted(removed):
            with self.assertRaises(ApiError) as caught:
                parse_scopes([scope])
            self.assertEqual(caught.exception.status, 400)
        # 存量 token 兼容：require_scope 只看「该 token 自己的 scope 集合」，与 ALLOWED_SCOPES 无关。
        legacy_scopes = {"device:read", "block:write"}
        require_scope(legacy_scopes, "block:write")  # 不抛
        require_scope(legacy_scopes, "device:read")  # 不抛
        with self.assertRaises(ApiError) as caught:
            require_scope(legacy_scopes, "ops:trap-target")
        self.assertEqual(caught.exception.status, 403)


if __name__ == "__main__":
    unittest.main()
