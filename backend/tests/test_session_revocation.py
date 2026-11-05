"""B2-1 / B2-2：nonce 接线与会话撤销（2026-11-05）。

原缺陷：token 是 4 段、无 jti，服务端没有撤销入口；`logout()` 只清前端
`sessionStorage`，token 在过期前一直有效（泄露后无法止血）。
`MemoryNonce` 让 api 重启后 5 分钟窗口内的外部请求可重放。
"""

import os
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

from cryptography.fernet import Fernet

from netpulse import auth
from netpulse.errors import ApiError
from netpulse.httpapi import create_app
from netpulse.stores import FileReplicaStore, MemoryNonce, RedisNonce

sys.path.insert(0, os.path.dirname(__file__))
from asgi_support import call  # noqa: E402

NOW = datetime(2026, 11, 5, 7, 0, tzinfo=timezone.utc)


class FakeRedis:
    def __init__(self):
        self.strings = {}
        self.expiry = {}

    def get(self, key):
        return self.strings.get(key)

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.strings:
            return False
        self.strings[key] = str(value)
        if ex:
            self.expiry[key] = int(ex)
        return True


class TokenFormatTests(unittest.TestCase):
    def test_token_has_five_signed_parts(self):
        master = b"k" * 32
        token = auth.issue_session("alice", master, NOW)
        parts = token.split(".")
        self.assertEqual(len(parts), 5)
        self.assertEqual(parts[0], "s1")
        self.assertTrue(parts[3], "jti 不能为空")
        self.assertEqual(auth.read_session(token, master, NOW), "alice")

    def test_tampered_jti_is_rejected(self):
        master = b"k" * 32
        token = auth.issue_session("alice", master, NOW)
        parts = token.split(".")
        parts[3] = "attacker-jti"
        with self.assertRaises(ApiError) as ctx:
            auth.read_session(".".join(parts), master, NOW)
        self.assertEqual(ctx.exception.status, 401)

    def test_old_four_part_token_is_rejected(self):
        """格式变更让所有旧会话失效——部署需在维护窗口通知重新登录。"""
        master = b"k" * 32
        parts = auth.issue_session("alice", master, NOW).split(".")[:4]
        with self.assertRaises(ApiError):
            auth.read_session(".".join(parts), master, NOW)

    def test_expired_token_is_rejected(self):
        master = b"k" * 32
        token = auth.issue_session("alice", master, NOW, ttl_sec=60)
        later = datetime(2026, 11, 5, 8, 0, tzinfo=timezone.utc)
        with self.assertRaises(ApiError) as ctx:
            auth.read_session(token, master, later)
        self.assertEqual(ctx.exception.message, "session expired")


class RevocationTests(unittest.TestCase):
    def test_revoke_then_read_is_401(self):
        master = b"k" * 32
        token = auth.issue_session("alice", master, NOW, ttl_sec=600)
        _, exp, jti = auth.session_parts(token, master, NOW)
        fake = FakeRedis()
        with mock.patch("netpulse.host_lock.redis_client", return_value=fake):
            auth.revoke_session(jti, exp, NOW, client=fake)
            with self.assertRaises(ApiError) as ctx:
                auth.read_session(token, master, NOW)
        self.assertEqual(ctx.exception.message, "session revoked")
        self.assertEqual(fake.strings[auth.REVOKED_KEY.format(jti=jti)], "1")

    def test_revocation_ttl_does_not_outlive_token(self):
        master = b"k" * 32
        expired_soon = datetime(2026, 11, 5, 7, 9, tzinfo=timezone.utc)
        token = auth.issue_session("alice", master, NOW, ttl_sec=600)
        _, exp, jti = auth.session_parts(token, master, NOW)
        fake = FakeRedis()
        auth.revoke_session(jti, exp, expired_soon, client=fake)
        self.assertEqual(fake.expiry[auth.REVOKED_KEY.format(jti=jti)], 60)

    def test_lookup_failure_fails_closed(self):
        """Redis 读失败不能放行，否则让 Redis 不可用就能绕过撤销。"""
        class Broken:
            def get(self, _key):
                raise OSError("redis down")

        master = b"k" * 32
        token = auth.issue_session("alice", master, NOW)
        with mock.patch("netpulse.host_lock.redis_client", return_value=Broken()):
            with self.assertRaises(ApiError) as ctx:
                auth.read_session(token, master, NOW)
        self.assertEqual(ctx.exception.message, "session revoked")

    def test_logout_endpoint_revokes_the_token(self):
        """完整接线：DELETE /session → 黑名单 → 同一 token 再请求变 401。"""
        key = Fernet.generate_key()
        fake = FakeRedis()
        with mock.patch("netpulse.host_lock.redis_client", return_value=fake):
            app = create_app(engine=object(), nonce=MemoryNonce(),
                             replicas=FileReplicaStore(os.devnull),
                             master_keys=[Fernet(key)], master_raw=key,
                             clock=lambda: NOW)
            token = auth.issue_session("alice", key, NOW)
            headers = {"Authorization": f"Bearer {token}"}
            status, _, _ = call(app, method="DELETE", path="/api/v1/session", headers=headers)
            self.assertEqual(status, 200)
            with self.assertRaises(ApiError):
                auth.read_session(token, key, NOW)
            # 已撤销的 token 再调一次 logout 也应被拒
            status, _, _ = call(app, method="DELETE", path="/api/v1/session", headers=headers)
            self.assertEqual(status, 401)


class NonceStoreTests(unittest.TestCase):
    def test_redis_nonce_rejects_replay_across_instances(self):
        fake = FakeRedis()
        first = RedisNonce(fake, ttl_sec=600)
        second = RedisNonce(fake, ttl_sec=600)   # 模拟 api 进程重启
        self.assertTrue(first.claim(7, "nonce-1"))
        self.assertFalse(second.claim(7, "nonce-1"))
        self.assertEqual(fake.expiry["netpulse:nonce:7:nonce-1"], 600)


if __name__ == "__main__":
    unittest.main()
