"""B3-2（H-02）：落库幂等栅栏必须**单调**，不能只判「不等于当前 token」（2026-11-05）。

事故形状：A 慢任务租约到期被 reap → B 抢到新 token 并完成 → A 后到。
原栅栏 `last_poll_token != token` 对 A 也放行，`miss_rounds` / `poll_seq`
被推进两次。现在 token 是「13 位毫秒 epoch + 12 位随机后缀」，栅栏用 `<`。
"""

import os
import sys
import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse.collect_schedule import DUE_KEY, Scheduler
from netpulse.collect_store import persist_switch
from netpulse.models import Base, Switch
from netpulse.settlement import SettleOutcome

sys.path.insert(0, os.path.dirname(__file__))
from test_collect_schedule import FakeRedis, _Clock  # noqa: E402

NOW = datetime(2026, 11, 5, 7, 0, tzinfo=timezone.utc)


class TokenMonotonicTests(unittest.TestCase):
    def test_claim_token_is_sortable_and_fits_the_column(self):
        redis = FakeRedis()
        clock = _Clock()
        sched = Scheduler(redis, clock=clock.now, monotonic=lambda: clock.mono)
        redis.zadd(DUE_KEY, {"1": 900, "2": 900})
        first = sched.claim(1, lease_sec=300)
        clock.wait(2)
        second = sched.claim(2, lease_sec=300)
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(len(first.token), 26)
        self.assertRegex(first.token, r"^\d{13}-[0-9a-f]{12}$")
        self.assertLess(first.token, second.token, "后一次 claim 的 token 必须字典序更大")
        self.assertLessEqual(len(first.token), 64, "`switches.last_poll_token VARCHAR(64)`")

    def test_fence_rejects_an_older_cross_token_retry(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            switch = Switch(name="fence", ip_address="10.1.1.1", vendor="huawei",
                            is_active=True)
            session.add(switch)
            session.commit()
            sid = switch.id

            newer = "0000001000000-aaaaaaaaaaaa"
            older = "0000000900000-bbbbbbbbbbbb"
            kwargs = dict(settled=SettleOutcome(rows={}), sightings=[],
                          terminal="success", now=NOW)
            ok = persist_switch(session, sid, token=newer, **kwargs)
            self.assertTrue(ok["applied"])
            stale = persist_switch(session, sid, token=older, **kwargs)
            self.assertFalse(stale["applied"], "慢任务 A 后到时不能被放行")

            row = session.get(Switch, sid)
            self.assertEqual(row.last_poll_token, newer)
            self.assertEqual(row.poll_seq, 1, "poll_seq 只准 +1")

    def test_legacy_token_format_does_not_block_forever(self):
        """11-05 前的 32 位十六进制 token 在字典序上大于新 token，不能当有效栅栏。

        实测全网 73/77 台因此从 11-05 起每轮 `applied=False`（2026-11-20）。
        格式不一致的值按「没有可信 token」处理：本次放行，写入后恢复单调比较。
        """
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            switch = Switch(name="legacy", ip_address="10.1.1.3", vendor="huawei",
                            is_active=True,
                            last_poll_token="6f71c82b96bc4a068a0bae8876570cc6",
                            poll_seq=462)
            session.add(switch)
            session.commit()
            sid = switch.id

            token = "1795000000000-aaaaaaaaaaaa"
            kwargs = dict(settled=SettleOutcome(rows={}), sightings=[],
                          terminal="success", now=NOW, token=token)
            self.assertTrue(persist_switch(session, sid, **kwargs)["applied"])
            self.assertFalse(persist_switch(session, sid, **kwargs)["applied"],
                             "写入新 token 后同一 token 重试必须仍被挡住")
            row = session.get(Switch, sid)
            self.assertEqual(row.last_poll_token, token)
            self.assertEqual(row.poll_seq, 463)

    def test_same_token_retry_is_still_blocked(self):
        """单调化不能把原有的「同一 token 重试」防护弄丢。"""
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            switch = Switch(name="fence", ip_address="10.1.1.2", vendor="huawei",
                            is_active=True)
            session.add(switch)
            session.commit()
            sid = switch.id
            kwargs = dict(settled=SettleOutcome(rows={}), sightings=[],
                          terminal="success", now=NOW, token="0000001000000-cccccccccccc")
            self.assertTrue(persist_switch(session, sid, **kwargs)["applied"])
            self.assertFalse(persist_switch(session, sid, **kwargs)["applied"])


if __name__ == "__main__":
    unittest.main()
