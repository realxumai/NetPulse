"""P1（2026-11-04）：达梦 `-6403` 死锁止血。

**为什么有这份测试**：`-6403` 在近 12 小时里发生 32 次（`journalctl -u netpulse-worker`），
每次的后果是**整台那一轮全部回滚、连 `task_runs` 一行都不留**——界面上与「这台没采到」
长得一模一样。根因是同一张 `device_ledger` 被两种顺序加锁：

- `collect_store.ledger_rows_locked()`：**按 `mac_address` 排序 `FOR UPDATE`**；
- `collect_worker._fill_arp_ips()`（改前）：按 **ARP 表行序逐条无锁 `SELECT` 再 `UPDATE`**。

所以这里的第一判据不是「有没有重试」，而是**两个入口的加锁顺序必须是同一个键**——
把它改成「按 `id` 排序」只是把死锁换个方向，那条用例必须变红。

第二组判据是重试的形状：只对错误码 `-6403` 重试、每次回滚都放掉去重键、中间那次不
`abort`、用尽才留一行看得见的 `deadlock`、本轮自建的续租线程要停。

**全部离线**：不连库、不连设备、不碰 Redis（`make_engine` / `Session` / `redis_client`
都由替身接住）。周期采集正在跑的时候也能单独跑这一份（V7 §4.3.8：同一库上别和采集同时批量写）。
"""

import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

from sqlalchemy.exc import DatabaseError

from netpulse import celery_app
from netpulse.collect_store import LedgerRace, ledger_rows_locked
from netpulse.collect_worker import _fill_arp_ips
from netpulse.models import DeviceLedger

NOW = datetime(2026, 11, 4, 8, 0, 0, tzinfo=timezone.utc)
MAC_1 = "aa:bb:cc:00:00:01"
MAC_2 = "aa:bb:cc:00:00:02"
MAC_3 = "aa:bb:cc:00:00:03"


class _ScalarsResult:
    """`session.scalars(...)` 的返回物：可迭代，也兼容旧写法的 `.all()`。"""

    def __init__(self, rows):
        self._rows = list(rows)

    def __iter__(self):
        return iter(self._rows)

    def all(self):
        return list(self._rows)


class RecordingSession:
    """只记账不连库：记下每条语句，返回预置的行。"""

    def __init__(self, rows=()):
        self.rows = list(rows)
        self.statements = []

    def scalars(self, statement):
        self.statements.append(str(statement))
        return _ScalarsResult(self.rows)


def _ledger(mac, ip=None, switch_id=None):
    return DeviceLedger(mac_address=mac, ip_address=ip, current_switch_id=switch_id)


def _order_column(statement: str) -> str:
    """从编译出来的 SQL 里取 `ORDER BY` 的第一个排序项。"""
    return statement.split("ORDER BY", 1)[1].split(",")[0].strip()


def _deadlock(message="[CODE:-6403]死锁") -> DatabaseError:
    class Orig(Exception):
        pass

    orig = Orig()
    orig.args = (message,)
    return DatabaseError("UPDATE device_ledger SET ip_observed_at=? WHERE id=?", {}, orig)


class ArpBackfillLockShapeTests(unittest.TestCase):
    """台账 ARP 回填：一次取、按 `mac_address` 加锁，**与 `ledger_rows_locked` 同序**。"""

    def test_three_macs_use_one_locked_select(self):
        rows = [_ledger(MAC_1), _ledger(MAC_2), _ledger(MAC_3)]
        session = RecordingSession(rows)
        arp = [{"mac": row.mac_address, "ip": "10.0.0.1"} for row in rows]
        self.assertEqual(_fill_arp_ips(session, 7, arp, [], NOW), 3)
        self.assertEqual(len(session.statements), 1,
                         f"N 个 MAC 应一次取完，实际 {len(session.statements)} 条语句")
        statement = session.statements[0].upper()
        self.assertIn("FOR UPDATE", statement)
        self.assertIn("ORDER BY", statement)

    def test_lock_order_is_the_same_column_as_the_persist_path(self):
        """★ 死锁的真正判据：两个入口排序的必须是**同一个键**。

        反向验证：把 `_fill_arp_ips` 改成按 `id` 排序，这条必须变红——
        那正是「把死锁换个方向」的写法。
        """
        session = RecordingSession([_ledger(MAC_1)])
        _fill_arp_ips(session, 7, [{"mac": MAC_1, "ip": "10.0.0.9"}], [], NOW)
        arp_order = _order_column(session.statements[0])

        other = RecordingSession([])
        ledger_rows_locked(other, 7, {MAC_1})
        persist_order = _order_column(other.statements[0])

        self.assertEqual(arp_order, persist_order,
                         "两处台账加锁顺序必须同一个键（现定 `mac_address`）")
        self.assertIn("device_ledger.mac_address", arp_order)

    def test_both_paths_request_row_locks(self):
        session = RecordingSession([_ledger(MAC_1)])
        _fill_arp_ips(session, 7, [{"mac": MAC_1, "ip": "10.0.0.10"}], [], NOW)
        other = RecordingSession([])
        ledger_rows_locked(other, 7, {MAC_1})
        self.assertIn("FOR UPDATE", session.statements[0].upper())
        self.assertIn("FOR UPDATE", other.statements[0].upper())

    def test_chunks_keep_the_same_order(self):
        macs = [f"aa:bb:cc:{index // 256:02x}:{index % 256:02x}:00" for index in range(5)]
        session = RecordingSession([])
        arp = [{"mac": mac, "ip": "10.0.0.1"} for mac in macs]
        with mock.patch("netpulse.collect_worker.ARP_LEDGER_LOCK_CHUNK", 2):
            _fill_arp_ips(session, 7, arp, [], NOW)
        self.assertEqual(len(session.statements), 3, "5 个 MAC 按每块 2 个应该是 3 块")
        self.assertEqual(len({_order_column(text) for text in session.statements}), 1,
                         "分块的排序键必须一致，否则块与块之间又能对撞")

    def test_conflicting_multi_ip_mac_is_not_queried_at_all(self):
        """「同一 MAC 多 IP 不选边」这条规则不能因为改批量而丢。"""
        session = RecordingSession([_ledger(MAC_1)])
        arp = [{"mac": MAC_1, "ip": "10.0.0.1"}, {"mac": MAC_1, "ip": "10.0.0.2"}]
        self.assertEqual(_fill_arp_ips(session, 7, arp, [], NOW), 0)
        self.assertEqual(session.statements, [], "多 IP 的 MAC 不该进候选，一条都不该问")

    def test_conflicted_ip_is_dropped_before_the_query(self):
        session = RecordingSession([_ledger(MAC_1)])
        arp = [{"mac": MAC_1, "ip": "10.0.0.3"}]
        conflicts = [{"ip": "10.0.0.3", "macs": [MAC_1]}]
        self.assertEqual(_fill_arp_ips(session, 7, arp, conflicts, NOW), 0)

    def test_other_switch_with_a_different_ip_is_not_overwritten(self):
        row = _ledger(MAC_2, ip="10.9.9.9", switch_id=99)
        session = RecordingSession([row])
        self.assertEqual(_fill_arp_ips(session, 7, [{"mac": MAC_2, "ip": "10.0.0.4"}], [], NOW), 0)
        self.assertEqual(row.ip_address, "10.9.9.9")

    def test_row_located_here_updates_and_marks_source_snmp(self):
        row = _ledger(MAC_3, ip="10.0.0.5", switch_id=7)
        session = RecordingSession([row])
        self.assertEqual(_fill_arp_ips(session, 7, [{"mac": MAC_3, "ip": "10.0.0.6"}], [], NOW), 1)
        self.assertEqual(row.ip_address, "10.0.0.6")
        self.assertEqual(row.ip_source, "snmp")
        self.assertEqual(row.ip_observed_at, NOW)

    def test_row_elsewhere_without_ip_takes_l3_reverse(self):
        """`current_switch_id` 不是本台、但原来没有 IP → 仍回填，来源标 `l3_reverse`。"""
        row = _ledger(MAC_3, ip=None, switch_id=99)
        session = RecordingSession([row])
        self.assertEqual(_fill_arp_ips(session, 7, [{"mac": MAC_3, "ip": "10.0.0.7"}], [], NOW), 1)
        self.assertEqual(row.ip_source, "l3_reverse")

    def test_absent_mac_is_skipped_without_error(self):
        """旧写法靠逐条 `one_or_none()` 跳过，批量写法靠「查不到就没这行」——结果必须一样。"""
        session = RecordingSession([])
        self.assertEqual(_fill_arp_ips(session, 7, [{"mac": MAC_1, "ip": "10.0.0.8"}], [], NOW), 0)

    def test_no_session_means_no_query(self):
        self.assertEqual(_fill_arp_ips(None, 7, [{"mac": MAC_1, "ip": "1"}], [], NOW), 0)


class DeadlockRecognitionTests(unittest.TestCase):
    """只认错误码 `-6403`。文案里出现「死锁」两个字**不算**。"""

    def test_code_6403_is_deadlock(self):
        self.assertTrue(celery_app._is_deadlock(_deadlock()))

    def test_other_dm_code_is_not_deadlock(self):
        self.assertFalse(celery_app._is_deadlock(_deadlock("[CODE:-2007] 语法分析出错")))

    def test_plain_exception_mentioning_the_word_is_not_deadlock(self):
        self.assertFalse(celery_app._is_deadlock(RuntimeError("死锁 但没带错误码")))

    def test_retry_budget_is_two_attempts(self):
        """上限是**判据**不是口味：两次还失败就该让这一轮显式失败，
        而不是在 150 秒的周期里反复重跑把这台钉住。"""
        self.assertEqual(celery_app.DEADLOCK_ATTEMPTS, 2)


class RetryShapeTests(unittest.TestCase):
    """`run_with_deadlock_retry` 的调用序列——真跑那个函数，不查文本。"""

    def _harness(self, failures, **kwargs):
        seen = {"attempt": 0, "rollback": [], "final": [], "slept": []}

        def attempt():
            seen["attempt"] += 1
            error = failures[seen["attempt"] - 1]
            if error is not None:
                raise error
            return {"terminal": "success", "reschedule": True}

        def call():
            return celery_app.run_with_deadlock_retry(
                attempt=attempt,
                on_rollback=lambda exc, is_deadlock, tries: seen["rollback"].append(
                    (is_deadlock, tries)),
                on_final=lambda exc, is_deadlock, tries: seen["final"].append(
                    (is_deadlock, tries)),
                sleep=lambda seconds: seen["slept"].append(seconds),
                uniform=lambda low, high: 1.5,
                **kwargs)

        return seen, call

    def test_success_first_try_does_not_retry(self):
        seen, call = self._harness([None])
        self.assertEqual(call()["terminal"], "success")
        self.assertEqual(seen["attempt"], 1)
        self.assertEqual(seen["rollback"], [])
        self.assertEqual(seen["final"], [])
        self.assertEqual(seen["slept"], [])

    def test_deadlock_then_success_retries_once_without_aborting(self):
        seen, call = self._harness([_deadlock(), None])
        self.assertEqual(call()["terminal"], "success")
        self.assertEqual(seen["attempt"], 2, "死锁后应该重试一次")
        self.assertEqual(seen["rollback"], [(True, 1)], "第一次失败要放去重键")
        self.assertEqual(seen["final"], [],
                         "中间那次不 abort：abort 会把 due 写回过去并清掉 inflight，"
                         "派发器 10 秒一跳就能把同一台再投一次，与本次重试并发——自己再造一次死锁")
        self.assertEqual(seen["slept"], [1.5])

    def test_deadlock_twice_gives_up_and_reports(self):
        seen, call = self._harness([_deadlock(), _deadlock()])
        with self.assertRaises(DatabaseError):
            call()
        self.assertEqual(seen["attempt"], celery_app.DEADLOCK_ATTEMPTS)
        self.assertEqual(seen["rollback"], [(True, 1), (True, 2)], "两次回滚各放一次键")
        self.assertEqual(seen["final"], [(True, 2)], "用尽时要 abort 并留一行")

    def test_non_deadlock_database_error_is_not_retried(self):
        seen, call = self._harness([_deadlock("[CODE:-2007] 语法分析出错")])
        with self.assertRaises(DatabaseError):
            call()
        self.assertEqual(seen["attempt"], 1, "真故障不该被拖成两次 9 秒")
        self.assertEqual(seen["final"], [(False, 1)], "不是死锁也要走 abort 那条路")
        self.assertEqual(seen["slept"], [])

    def test_ledger_race_is_not_retried(self):
        seen, call = self._harness([LedgerRace("dup"), None])
        with self.assertRaises(LedgerRace):
            call()
        self.assertEqual(seen["attempt"], 1, "LedgerRace 有自己的路径，不吃死锁重试")

    def test_release_happens_before_the_sleep(self):
        """顺序判据：**先放键再睡**。反过来睡的这 1~3 秒里那一小时的告警是缺的。"""
        events = []

        def attempt():
            raise _deadlock()

        with self.assertRaises(DatabaseError):
            celery_app.run_with_deadlock_retry(
                attempt=attempt,
                on_rollback=lambda *args: events.append("release"),
                on_final=lambda *args: events.append("final"),
                sleep=lambda seconds: events.append("sleep"),
                uniform=lambda low, high: 1.0)
        self.assertEqual(events, ["release", "sleep", "release", "final"],
                         "两次死锁各放一次键，中间只睡一次")
        self.assertEqual(events[:2], ["release", "sleep"], "先放键再睡")

    def test_wait_stays_inside_the_configured_backoff(self):
        """抖动区间的上界就是「这一台最多晚多久」——超过 3 秒会把 `P` 的锚点推远。"""
        slept = []

        def attempt():
            raise _deadlock()

        with self.assertRaises(DatabaseError):
            celery_app.run_with_deadlock_retry(attempt=attempt,
                                               sleep=lambda seconds: slept.append(seconds))
        self.assertEqual(len(slept), 1)
        low, high = celery_app.DEADLOCK_BACKOFF_SEC
        self.assertTrue(low <= slept[0] <= high, f"抖动 {slept[0]} 不在 [{low}, {high}] 内")


class DeadlockRowTests(unittest.TestCase):
    """失败留痕：`status='deadlock'` 那一行写得出、看得懂、盖不住原异常。"""

    class _Session:
        def __init__(self, sink, fail_commit=False):
            self.sink = sink
            self.fail_commit = fail_commit

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def add(self, item):
            self.sink.append(item)

        def commit(self):
            if self.fail_commit:
                raise RuntimeError("库又抖了一下")

    def test_row_shape(self):
        added = []
        celery_app._record_deadlock(
            None, switch_id=7, started_at=NOW, error=_deadlock(), attempts=2,
            session_factory=lambda engine: self._Session(added))
        self.assertEqual(len(added), 1)
        row = added[0]
        self.assertEqual(row.task_name, "collect_switch")
        self.assertEqual(row.status, "deadlock")
        self.assertEqual(row.switch_id, 7)
        payload = json.loads(row.message)
        self.assertEqual(payload["error_code"], "-6403")
        self.assertEqual(payload["attempts"], 2)
        self.assertTrue(payload["rolled_back"])
        self.assertIn("-6403", payload["error"])

    def test_a_failed_marker_does_not_become_a_new_fault(self):
        """留痕写不进去只是少一行记录，**不能盖掉原异常**——这一句不该抛。"""
        added = []
        celery_app._record_deadlock(
            None, switch_id=7, started_at=NOW, error=_deadlock(), attempts=2,
            session_factory=lambda engine: self._Session(added, fail_commit=True))
        self.assertEqual(len(added), 1, "add 发生了、commit 失败——整行随会话一起丢掉")


class PollTaskWiringTests(unittest.TestCase):
    """把真任务跑一遍（全替身）：续租线程每次尝试各自停、成功那次只记一行。

    这一组防的是「漏传一个参数就静默失效、单测还全绿」那同款形状：
    `_poll_runtime()` 只在 `runtime.renewer is None` 时新建并 `start()`，
    所以**必须由调用方传一个空运行时**并负责停——不传也没错，只是没人停，
    而重试会把线程数翻倍。
    """

    def setUp(self):
        self.attempts = []
        self.stopped = []
        self.released = []
        self.abort_calls = []
        self.finish_calls = []
        self.recorded = []

    def _fake_poll_switch(self, failures):
        def run(job, *, session, schedule, keys=None, dedupe_claims=None, runtime=None, **_kw):
            index = len(self.attempts) + 1
            self.attempts.append(index)
            dedupe_claims.append(f"key-{index}")
            runtime.renewer = SimpleNamespace(
                stop=lambda: self.stopped.append(index))
            error = failures[index - 1]
            if error is not None:
                raise error
            return {"terminal": "success", "reschedule": True, "poll_seq": index}
        return run

    def _run_task(self, failures):
        class FakeSession:
            def __init__(self, engine):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def add(self, item):
                pass

            def commit(self):
                pass

        def fake_record_poll(session, **kwargs):
            self.recorded.append(kwargs)
            return {"id": 1, "status": "ok", "terminal": "success"}

        schedule = SimpleNamespace(
            abort=lambda job: self.abort_calls.append(job.switch_id),
            finish=lambda job, **kwargs: self.finish_calls.append(job.switch_id))

        with mock.patch("netpulse.collect_worker.poll_switch", self._fake_poll_switch(failures)), \
                mock.patch("netpulse.task_runs.record_poll", fake_record_poll), \
                mock.patch("netpulse.db.make_engine",
                           lambda *args, **kwargs: SimpleNamespace(dispose=lambda: None)), \
                mock.patch("sqlalchemy.orm.Session", FakeSession), \
                mock.patch("netpulse.host_lock.redis_client", lambda *args, **kwargs: object()), \
                mock.patch("netpulse.collect_schedule.Scheduler", lambda client: schedule), \
                mock.patch("netpulse.stores.configured_period", lambda: 150), \
                mock.patch("netpulse.main.load_password", lambda: "x"), \
                mock.patch("netpulse.main.load_master", lambda: b"k"), \
                mock.patch("netpulse.crypto.load_keys", lambda *args: {}), \
                mock.patch("netpulse.event_dedupe.release",
                           lambda client, claims: self.released.append(list(claims))), \
                mock.patch("time.sleep", lambda seconds: None):
            return celery_app.poll_switch_task.run(7, "tok", 1_760_000_000.0)

    def test_deadlock_then_success_stops_each_renewer_and_writes_one_row(self):
        result = self._run_task([_deadlock(), None])
        self.assertEqual(len(self.attempts), 2, "死锁后应重试一次")
        self.assertEqual(self.stopped, [1, 2],
                         "两次尝试各自的续租线程都要被停掉（重试会把线程翻倍）")
        self.assertEqual(len(self.recorded), 1, "只有成功那次写 `collect_switch`")
        self.assertEqual(self.released, [["key-1"]], "回滚那次放键，且只放那一批")
        self.assertEqual(self.abort_calls, [], "中间那次不 abort")
        self.assertEqual(self.finish_calls, [7], "成功那次要排下一轮")
        # `_public()` 只回「这一轮有没有跑完」+ `terminal`（2026-11-25 P1 起必须回
        # terminal，否则 Celery 日志里成败长得一样）。假 `poll_switch` 返回的是
        # `{"terminal": "success", ...}`，所以这里能读到 success——恰好是这个改动的判据。
        self.assertIsNone(result.get("reason"), f"返回值不该带失败原因：{result}")
        self.assertEqual(result.get("terminal"), "success",
                         "terminal 必须透到任务返回值，否则日志分不清成败")

    def test_repeated_deadlock_aborts_once_and_does_not_reschedule(self):
        with self.assertRaises(DatabaseError):
            self._run_task([_deadlock(), _deadlock()])
        self.assertEqual(len(self.attempts), celery_app.DEADLOCK_ATTEMPTS)
        self.assertEqual(self.abort_calls, [7], "用尽才 abort，且只 abort 一次")
        self.assertEqual(self.finish_calls, [], "失败轮不许再排下一轮")
        self.assertEqual(self.released, [["key-1"], ["key-2"]])
        self.assertEqual(self.stopped, [1, 2], "异常路径也要停续租线程")

    def test_ledger_race_still_releases_and_aborts_without_retry(self):
        result = self._run_task([LedgerRace("dup")])
        self.assertEqual(len(self.attempts), 1)
        self.assertEqual(self.released, [["key-1"]])
        self.assertEqual(self.abort_calls, [7])
        self.assertEqual(result.get("reason"), "ledger_race")

    def test_success_does_not_touch_the_deadlock_marker(self):
        with mock.patch("netpulse.celery_app._record_deadlock",
                        side_effect=AssertionError("成功轮不许留死锁行")) as marker:
            self._run_task([None])
        self.assertEqual(marker.call_count, 0)


if __name__ == "__main__":
    unittest.main()
