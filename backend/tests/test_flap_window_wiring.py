"""B3-4（H-14）：flap 窗口必须与 commit 同生死（2026-11-05）。

原形状：`poll_switch` 在 `persist_switch` 之后就直接 `remember_sightings()`，
而整个任务可能在后面 `-6403` 死锁 / `LedgerRace` 上**整单回滚**。台账行没了、
2P 窗口却留着，下一轮把刚搬走的 MAC 判成 `mac_flap`，准入判定静默偏掉。

现在 `poll_switch` 只把待写 sightings **登记到 runtime**，真正的 Redis 写放在
`celery_app.poll_switch_task._attempt()` 的 `session.commit()` 之后。
回滚路径走不到那一行，窗口自然不被污染。
"""

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse.collect_worker import CollectRuntime, poll_switch
from netpulse.models import Base, Switch

NOW = datetime(2026, 11, 5, 7, 0, tzinfo=timezone.utc)


class FlapWindowWiringTests(unittest.TestCase):
    def _session(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        session = Session(engine)
        self.addCleanup(session.close)
        sw = Switch(name="flap", ip_address="10.2.2.2", vendor="huawei",
                    is_active=True, mac_source="snmp", poll_seq=0)
        session.add(sw)
        session.commit()
        return session, sw.id

    def test_failed_poll_registers_nothing(self):
        """取数失败（B1-1）时窗口一点都不许动。"""
        session, sid = self._session()
        runtime = CollectRuntime()
        with mock.patch("netpulse.collect_worker.fetch_switch",
                        side_effect=TimeoutError("timeout")), \
             mock.patch("netpulse.collect_worker.remember_sightings") as remember:
            poll_switch(SimpleNamespace(switch_id=sid, token="t"), session=session,
                        schedule=SimpleNamespace(remove=lambda _sid: None),
                        runtime=runtime, now=NOW, walk_fn=lambda *a, **k: [],
                        cli_text_fn=lambda *a, **k: "")
        self.assertEqual(runtime.pending_sightings, [])
        self.assertFalse(remember.called)

    def test_successful_poll_registers_window_but_does_not_write_it(self):
        """★ 接线断言：成功且 `applied=True` 时登记，但**不在 poll_switch 里写 Redis**。"""
        session, sid = self._session()
        runtime = CollectRuntime()
        sightings = [SimpleNamespace(mac="aa:bb:cc:00:00:01", switch_id=sid)]
        outcome = SimpleNamespace(settled=object(), sightings=sightings)
        with mock.patch("netpulse.collect_worker.fetch_switch", return_value=[]), \
             mock.patch("netpulse.collect_worker.assemble_round",
                        return_value={"outcome": outcome, "plan": None}), \
             mock.patch("netpulse.collect_store.persist_switch",
                        return_value={"applied": True}), \
             mock.patch("netpulse.binding_rules.binding_violation_events", return_value=[]), \
             mock.patch("netpulse.collect_worker.remember_sightings") as remember:
            poll_switch(SimpleNamespace(switch_id=sid, token="t"), session=session,
                        schedule=SimpleNamespace(remove=lambda _sid: None),
                        runtime=runtime, now=NOW, walk_fn=lambda *a, **k: [],
                        cli_text_fn=lambda *a, **k: "")
        self.assertEqual(runtime.pending_sightings, sightings)
        self.assertGreater(runtime.flap_window_sec, 0)
        self.assertFalse(remember.called,
                         "窗口只能由调用方在 commit 成功后写，poll_switch 里不许再调")

    def test_runtime_defaults_are_empty(self):
        runtime = CollectRuntime()
        self.assertEqual(runtime.pending_sightings, [])
        self.assertEqual(runtime.flap_window_sec, 0.0)


class NotEligibleAbortTests(unittest.TestCase):
    """§30.28 B2：停采 / 下架 / 非华为设备在 `remove()` 后必须 `abort()` 释放 inflight。"""

    def _session_with(self, *, vendor="huawei", is_active=True, collect_paused=False):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        session = Session(engine)
        self.addCleanup(session.close)
        sw = Switch(name="ne", ip_address="10.3.3.3", vendor=vendor,
                    is_active=is_active, mac_source="snmp", poll_seq=0,
                    collect_paused=collect_paused)
        session.add(sw)
        session.commit()
        return session, sw.id

    def test_not_eligible_releases_inflight_via_abort(self):
        """非华为设备：`remove` 之后必须 `abort`，否则 inflight 等租约过期才释放。"""
        session, sid = self._session_with(vendor="cisco")
        calls = []
        schedule = SimpleNamespace(
            remove=lambda _sid: calls.append("remove"),
            abort=lambda _job: calls.append("abort"),
        )
        result = poll_switch(SimpleNamespace(switch_id=sid, token="t"),
                             session=session, schedule=schedule,
                             runtime=CollectRuntime(), now=NOW,
                             walk_fn=lambda *a, **k: [], cli_text_fn=lambda *a, **k: "")
        self.assertEqual(result.get("reason"), "not_eligible")
        self.assertFalse(result.get("reschedule"))
        self.assertEqual(calls, ["remove", "abort"],
                         "停采/下架/非华为必须 remove 后立即 abort 释放 inflight")

    def test_paused_switch_releases_inflight_via_abort(self):
        """停采设备同样走 not_eligible → abort。"""
        session, sid = self._session_with(collect_paused=True)
        calls = []
        schedule = SimpleNamespace(
            remove=lambda _sid: calls.append("remove"),
            abort=lambda _job: calls.append("abort"),
        )
        result = poll_switch(SimpleNamespace(switch_id=sid, token="t"),
                             session=session, schedule=schedule,
                             runtime=CollectRuntime(), now=NOW,
                             walk_fn=lambda *a, **k: [], cli_text_fn=lambda *a, **k: "")
        self.assertEqual(result.get("reason"), "not_eligible")
        self.assertEqual(calls, ["remove", "abort"])


if __name__ == "__main__":
    unittest.main()
