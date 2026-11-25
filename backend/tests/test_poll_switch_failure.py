"""B1-1（S-02）：**逐设备路径**取数失败不得结算台账（2026-11-05）。

⚠ 为什么必须新建这个文件：现有 `test_collect_round.py` 与 `test_dm.py` 的
「失败不推进」用例走的是 `run_round(fetch=raising)` **整轮**路径，而生产现在是
逐设备 `poll_switch`——那两条路径的异常处理完全不同。旧测试全绿也测不到这里，
设备连续超时几轮就会把这台下所有在线终端写成 `offline`。

这里用真实 sqlite 会话 + 真实台账行，断言的是**库里的数值没变**，不是
`inspect.getsource` 里的文本。
"""

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse.collect_worker import CollectRuntime, poll_switch
from netpulse.models import Base, DetectionEvent, DeviceLedger, Switch


class PollSwitchFailureTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        self.session = Session(engine)
        self.switch = Switch(
            name="failure-fixture", ip_address="10.99.0.1", vendor="huawei",
            is_active=True, mac_source="snmp", poll_seq=0,
        )
        self.session.add(self.switch)
        self.session.flush()
        for idx in range(3):
            self.session.add(DeviceLedger(
                mac_address=f"aa:bb:cc:00:00:{idx:02d}",
                current_switch_id=self.switch.id,
                current_port_ifindex=10 + idx,
                status="online", miss_rounds=0,
            ))
        self.session.commit()
        self.addCleanup(self.session.close)
        self.job = SimpleNamespace(switch_id=self.switch.id, token="tok-failure-1")
        self.schedule = SimpleNamespace(remove=lambda sid: None)
        self.now = datetime(2026, 11, 5, 7, 0, tzinfo=timezone.utc)

    def _ledgers(self):
        return self.session.scalars(select(DeviceLedger).order_by(DeviceLedger.id)).all()

    def _run_failed_poll(self, exc=None):
        # `walk_fn` 非空 + `keys=None` → fixture_mode，不解密凭证、不连设备。
        with mock.patch("netpulse.collect_worker.fetch_switch",
                        side_effect=exc or TimeoutError("snmp timeout")):
            return poll_switch(
                self.job, session=self.session, schedule=self.schedule,
                runtime=CollectRuntime(), now=self.now,
                walk_fn=lambda *a, **k: [], cli_text_fn=lambda *a, **k: "",
            )

    def _assert_ledger_untouched(self):
        rows = self._ledgers()
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertEqual(row.miss_rounds, 0, f"{row.mac_address} 被推进了 miss_rounds")
            self.assertEqual(row.status, "online", f"{row.mac_address} 被写成离线")
            self.assertEqual(row.current_switch_id, self.switch.id)

    def test_fetch_failure_does_not_advance_miss_rounds(self):
        summary = self._run_failed_poll()
        self.assertNotEqual(summary["terminal"], "success")
        self.assertEqual(summary["terminal"], "failure")
        self._assert_ledger_untouched()
        # 失败路径不该产生台账结算、不该写台账、不该记 flap 窗口、不该产 plan。
        self.assertIsNone(summary["settle"])
        # `events` 计的是「这一轮一共写了多少事件行」，包含旁路（`stale` / `binding` /
        # 2026-11-25 起的 `collect_failed`）——**所以 `== 0` 不再是「没有结算产出」的替身**。
        # 直接查库看落下来的都是些什么类型：失败轮只该有那一条采集失败。
        types = {row for row in self.session.scalars(
            select(DetectionEvent.event_type)).all()}
        self.assertEqual(types, {"collect_failed"},
                         "失败轮只该留一条采集失败，不许有结算/决策产出")
        self.assertIsNone(summary["enforce"])
        disappear = self.session.scalars(
            select(DetectionEvent).where(DetectionEvent.event_type.in_(("disappear", "offline")))
        ).all()
        self.assertEqual(disappear, [])

    def test_fetch_failure_still_writes_status_and_task_summary(self):
        """不能把整轮抹掉：状态、阶段计时、任务摘要照常写，运维看得见失败。"""
        summary = self._run_failed_poll()
        self.assertTrue(summary["dispatched"])
        self.assertIsInstance(summary["status"], dict)
        self.assertIn("fetch", summary["phase_sec"])
        self.assertIn("status", summary["phase_sec"])
        self.assertGreater(summary["task_seconds"], 0)
        self.assertEqual(summary["switch_id"], self.switch.id)
        self.assertIn("write_amp", summary)

    def test_three_consecutive_failures_keep_online(self):
        for attempt in range(3):
            with self.subTest(attempt=attempt + 1):
                self._run_failed_poll()
                self._assert_ledger_untouched()
        self.assertIsNone(self.switch.last_collect_time)

    def test_different_failure_terminals_all_skip_settlement(self):
        """drop / timeout / failure 三种终态都不许结算。"""
        class NotReady(Exception):
            pass

        for exc in (NotReady("not ready"), TimeoutError("timeout"), OSError("socket")):
            with self.subTest(exc=type(exc).__name__):
                self._run_failed_poll(exc)
                self._assert_ledger_untouched()

    def test_success_path_still_enters_settlement(self):
        """反向断言：不能因为修失败路径，把成功路径的结算也关掉。"""
        with mock.patch("netpulse.collect_worker.fetch_switch", return_value=[]), \
             mock.patch("netpulse.collect_worker.assemble_round",
                        return_value={"outcome": None, "plan": None}) as assemble:
            summary = poll_switch(
                self.job, session=self.session, schedule=self.schedule,
                runtime=CollectRuntime(), now=self.now,
                walk_fn=lambda *a, **k: [], cli_text_fn=lambda *a, **k: "",
            )
        self.assertTrue(assemble.called, "取数成功时必须进入结算段")
        self.assertEqual(summary["terminal"], "success")

    def test_probe_success_does_not_write_periodic_status_or_last_collect(self):
        """P4：trap 探测成功也不许推进周期样本 / poll_seq / last_collect_time。"""
        from netpulse.collect_worker import _write_status
        from netpulse.models import IsolateWatch

        # P5 二次复核：探测轮不求值，但 `manual_wait` 的口必须继续 held，
        # 否则人工 undo shutdown 后的一次 trap 探测会把它再关回去。
        self.session.add(IsolateWatch(
            switch_id=self.switch.id, port_ifindex=7, block_record_id=1,
            state="manual_wait", created_at=self.now, updated_at=self.now))
        self.session.flush()

        with mock.patch("netpulse.collect_worker.fetch_switch", return_value=[]), \
             mock.patch("netpulse.collect_worker.assemble_round",
                        return_value={"outcome": None, "plan": None}) as assemble, \
             mock.patch("netpulse.collect_worker._write_status",
                        side_effect=_write_status) as status:
            summary = poll_switch(
                self.job, session=self.session, schedule=self.schedule,
                runtime=CollectRuntime(), now=self.now,
                walk_fn=lambda *a, **k: [], cli_text_fn=lambda *a, **k: "",
                probe=True,
            )
        self.assertFalse(status.called, "探测不写状态/可用性样本")
        self.assertEqual(summary["status"], {"skipped": ["probe"]})
        self.assertEqual(summary["side_tiers"], [])
        self.assertEqual(int(self.switch.poll_seq or 0), 0)
        self.assertIsNone(self.switch.last_collect_time)
        kwargs = assemble.call_args.kwargs
        self.assertIsNone(kwargs["isolate_fn"], "探测轮不求值、不推进扫描")
        self.assertEqual(kwargs["held_ports"], {(self.switch.id, 7)})


if __name__ == "__main__":
    unittest.main()
