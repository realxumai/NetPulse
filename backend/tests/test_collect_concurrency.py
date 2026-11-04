"""一轮之内的并发（计划 3-1）：工人池、结算一次、顺序可复现、异常不连坐。

## 为什么这些判据不能只靠真机轮次

真机只能告诉你「这轮快了多少」，看不出「结算被调了两次」「sightings 顺序
跟着完成先后变」。而后两条**在真机上通常也看不出来**——`mac_flap` 只是少一条
归属，不报错。所以这里全部用注入延时的离线样本，把「不变量」钉住：

| # | 判据 | 违反后果 |
|---|---|---|
| 1 | 并发真的发生（同时在飞的取数 > 1），且**不超过 W** | 工人池没接上，或没设上限把设备压垮 |
| 2 | `W` 台同时跑，墙钟接近 `ΣT/W` | 3-1 白做，SLA 仍然差一个量级 |
| 3 | 结算**只做一次**，且在全部终态之后 | 半轮结算把没回来的设备写成失败 |
| 4 | `sightings` 顺序**只由 switch_id 决定** | 同一 MAC 出现在两台时的 `mac_flap` 判定随调度漂移 |
| 5 | 一台失败/超时**不连坐**其余设备 | 一台坏设备拖垮整轮 |
| 6 | barrier 从多线程 `mark` 不丢终态 | 上一轮永远 `ready()==False`，下一轮全被 `RoundBusy` 挡掉 |

**不要用「sleep 总时长」当唯一判据**：机器负载会让它抖。这里同时断言
「最大同时在飞数」与「总墙钟上界」，后者留了 5 倍余量。
"""

import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from netpulse.barrier import RoundGate
from netpulse.collect_round import FetchNotReady, run_round, start_round
from netpulse.collect_worker import collect_loads, collect_side_blobs, load_read_targets
from netpulse.errors import StoreDown
from netpulse.settlement import SettleOutcome, Sighting
from netpulse.snmp_source import CollectionFailed
from netpulse.stores import DEFAULT_COLLECT_WORKERS, configured_workers


class InFlight:
    """记录同时在飞的取数数与峰值。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.now = 0
        self.peak = 0

    def __enter__(self):
        with self.lock:
            self.now += 1
            self.peak = max(self.peak, self.now)
        return self

    def __exit__(self, *exc):
        with self.lock:
            self.now -= 1
        return False


class WorkerPoolTests(unittest.TestCase):
    def test_fetching_is_parallel_and_capped_by_workers(self):
        """判据 1、2：W=8 时同时在飞不应超过 8，且确实超过 1。"""
        ids = list(range(1, 41))
        gauge = InFlight()

        def fetch(switch_id):
            with gauge:
                time.sleep(0.02)
            return []

        started = time.monotonic()
        outcome = run_round(start_round(RoundGate(), "r1", set(ids)),
                            fetch=fetch, ledger=[], period_sec=60, workers=8)
        elapsed = time.monotonic() - started

        self.assertEqual(outcome.terminals, {switch_id: "success" for switch_id in ids})
        self.assertGreater(gauge.peak, 1, "取数没有并发，工人池没接上")
        self.assertLessEqual(gauge.peak, 8, "同时在飞的取数超过了 W")
        # 墙钟判据**不能写死绝对秒数**（原来写 0.5s）。2026-11-04 的回归里这条红了：
        # 40 台 W=8 用了 0.60s——而那一刻机器上正跑着 10 个 prefork 采集进程。
        # **红的不是「并发没生效」，是机器在忙**。绝对阈值把「环境噪声」与
        # 「池子退化成串行」混成了同一个信号，于是它时而红时而绿，红了也没人敢信。
        # 改成同一进程内先量一遍同样负载的串行耗时，再比比值：真并行约 1/W，
        # 退化成串行约 1.0。两边随机器忙闲一起缩放，比值才稳。
        serial_started = time.monotonic()
        run_round(start_round(RoundGate(), "r0", set(ids)),
                  fetch=fetch, ledger=[], period_sec=60, workers=0)
        serial_elapsed = time.monotonic() - serial_started
        self.assertLess(
            elapsed, serial_elapsed * 0.75,
            f"40 台 W=8 用了 {elapsed:.2f}s，本机串行基准 {serial_elapsed:.2f}s，"
            "比值没降下来：池子接近串行")

    def test_workers_below_one_is_serial(self):
        calls = []

        def fetch(switch_id):
            calls.append(switch_id)
            return []

        outcome = run_round(start_round(RoundGate(), "r1", {3, 1, 2}),
                            fetch=fetch, ledger=[], period_sec=60, workers=0)
        self.assertEqual(outcome.terminals, {1: "success", 2: "success", 3: "success"})
        self.assertEqual(calls, [1, 2, 3], "串行分支也应按 switch_id 顺序取数")

    def test_settlement_runs_exactly_once_after_every_terminal(self):
        """判据 3：池子 join 完才结算，且只结算一次。"""
        seen_fetch = []
        fetch_lock = threading.Lock()

        def fetch(switch_id):
            time.sleep(0.01)
            with fetch_lock:
                seen_fetch.append(switch_id)
            return []

        calls = []

        def fake_settle(**kwargs):
            calls.append(dict(kwargs))
            return SettleOutcome(rows={})

        ids = set(range(1, 13))
        with patch("netpulse.collect_round.settle", side_effect=fake_settle):
            run_round(start_round(RoundGate(), "r1", ids),
                      fetch=fetch, ledger=[], period_sec=60, workers=4)

        self.assertEqual(len(calls), 1, "结算被调了不止一次")
        self.assertEqual(sorted(seen_fetch), sorted(ids))
        self.assertEqual(calls[0]["success_ids"], ids,
                         "结算拿到的成功集合不完整——说明有取数还没回就结算了")

    def test_sightings_order_follows_switch_id_not_completion(self):
        """判据 4：让大号先完成，归并顺序仍按 switch_id 升序。"""
        ids = [1, 2, 3, 4, 5, 6]

        def fetch(switch_id):
            # 大号睡得更短，确保完成顺序与小号相反。
            time.sleep((7 - switch_id) * 0.01)
            return [Sighting(switch_id=switch_id, port_ifindex=1,
                             port_name="GE0/0/1", role="user",
                             mac=f"aa:bb:cc:dd:ee:0{switch_id}")]

        outcome = run_round(start_round(RoundGate(), "r1", set(ids)),
                            fetch=fetch, ledger=[], period_sec=60, workers=6)
        self.assertEqual([item.switch_id for item in outcome.sightings], ids)

    def test_failures_stay_isolated_under_concurrency(self):
        """判据 5：并发不改变终态归类，也不连坐。"""
        def fetch(switch_id):
            time.sleep(0.01)
            if switch_id == 1:
                raise CollectionFailed("timeout", "单包超过 8.0s 未返回")
            if switch_id == 2:
                raise FetchNotReady("mac_source=unknown")
            if switch_id == 3:
                raise CollectionFailed("partial_walk", "stop_reason=timeout")
            return []

        ids = {1, 2, 3, 4, 5}
        outcome = run_round(start_round(RoundGate(), "r1", ids),
                            fetch=fetch, ledger=[], period_sec=60, workers=5)
        self.assertEqual(outcome.terminals,
                         {1: "timeout", 2: "drop", 3: "failure", 4: "success",
                          5: "success"})
        self.assertEqual(outcome.skipped[1]["reason"], "timeout")
        self.assertEqual(outcome.skipped[2]["reason"], "not_ready")

    def test_an_unreachable_switch_is_fetched_and_does_not_block_the_pool(self):
        """§10.1（2026-10-29）：没有「投递前预置终态」，每台都进池子。

        旧的 `already_open={2}` 让熔断设备完全不进 barrier——那个入口已随
        自动熔断删除。现在门控失败的台由 `fetch` 自己抛终态，工人位照占、
        其余设备照常成功。
        """
        from netpulse.snmp_source import CollectionFailed

        calls = []

        def fetch(switch_id):
            calls.append(switch_id)
            if switch_id == 2:
                raise CollectionFailed("unreachable", "icmp_failed: exit=1")
            return []

        outcome = run_round(start_round(RoundGate(), "r1", {1, 2}),
                            fetch=fetch, ledger=[], period_sec=60, workers=4)
        self.assertEqual(calls, [1, 2], "门控不通过的台也要被试探一次")
        self.assertEqual(outcome.terminals, {1: "success", 2: "unreachable"})


class SideBlobTests(unittest.TestCase):
    """旁路列（IF-MIB / ARP / LLDP）也走工人池，且**一台读不回不拖整轮**。"""

    def _switches(self, count):
        return [SimpleNamespace(id=index, ip_address="198.51.100.7",
                                snmp_version="v2c") for index in range(1, count + 1)]

    def test_side_walks_run_in_parallel_and_keep_switch_order(self):
        gauge = InFlight()

        def walker(switch, credentials):
            with gauge:
                time.sleep(0.02)
            return {"if_name": {"completed": True, "values": []}}

        started = time.monotonic()
        rows = collect_side_blobs(self._switches(40), walker=walker,
                                  credentials_for=lambda switch: {},
                                  timeout_sec=5, workers=8, lock=None)
        elapsed = time.monotonic() - started

        self.assertEqual([row[0] for row in rows], list(range(1, 41)))
        self.assertGreater(gauge.peak, 1, "旁路列还是串行")
        self.assertLessEqual(gauge.peak, 8)
        # 同 `WorkerPoolTests`：改成本机串行基准的比值，不再写死 0.5s。
        serial_started = time.monotonic()
        collect_side_blobs(self._switches(40), walker=walker,
                           credentials_for=lambda switch: {},
                           timeout_sec=5, workers=0, lock=None)
        serial_elapsed = time.monotonic() - serial_started
        self.assertLess(
            elapsed, serial_elapsed * 0.75,
            f"40 台 W=8 用了 {elapsed:.2f}s，本机串行基准 {serial_elapsed:.2f}s，"
            "比值没降下来：旁路列接近串行")

    def test_one_dead_device_is_skipped_not_fatal(self):
        def walker(switch, credentials):
            if switch.id == 3:
                raise RuntimeError("boom")
            return {"if_name": {"completed": True, "values": []}}

        rows = collect_side_blobs(self._switches(4), walker=walker,
                                  credentials_for=lambda switch: {},
                                  timeout_sec=5, workers=4, lock=None)
        failed = [row for row in rows if row[0] == 3][0]
        self.assertIsNone(failed[1])
        self.assertIn("RuntimeError", failed[2])
        self.assertTrue(all(row[2] is None for row in rows if row[0] != 3))

    def test_a_hung_side_walk_is_cut_by_the_timeout(self):
        """一台读不回在 16 列上各等单包超时，真机实测 4 分钟——必须整台截断。"""

        def walker(switch, credentials):
            if switch.id == 2:
                time.sleep(0.5)
            return {}

        started = time.monotonic()
        rows = collect_side_blobs(self._switches(3), walker=walker,
                                  credentials_for=lambda switch: {},
                                  timeout_sec=0.05, workers=3, lock=None)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.4, f"超时没有截断，用了 {elapsed:.2f}s")
        self.assertIn("timeout", rows[1][2].lower())

    def test_side_walk_takes_the_host_lock(self):
        """D18：旁路列段也要拿 per-host 锁。

        以前只锁 MAC 段，而 W2-1 降频后旁路列才是 `T_round` 的大头——
        锁没盖住大头等于护栏只护了尾巴。
        """
        from netpulse.host_lock import MemoryHostLock

        lock = MemoryHostLock()
        lock.try_acquire(2)          # 另一条路径正占着这台
        walked = []

        def walker(switch, credentials):
            walked.append(switch.id)
            return {}

        rows = collect_side_blobs(self._switches(3), walker=walker,
                                  credentials_for=lambda switch: {},
                                  timeout_sec=5, workers=3, lock=lock)
        busy = [row for row in rows if row[0] == 2][0]
        self.assertIn("lock busy", busy[2])
        self.assertNotIn(2, walked, "锁被占用时仍然去读了设备")
        self.assertTrue(all(row[2] is None for row in rows if row[0] != 2))
        for switch_id in (1, 3):
            self.assertTrue(lock.try_acquire(switch_id),
                            f"switch {switch_id} 的锁没有释放")

    def test_side_walk_fails_when_the_lease_was_lost(self):
        """续租失败就不落这一台的结果——锁已经不是自己的了。"""
        from netpulse.host_lock import MemoryHostLock

        class _Lost(MemoryHostLock):
            def renew_failed(self, switch_id):
                return True

        class _Track:
            def track(self, switch_id):
                pass

            def untrack(self, switch_id):
                pass

        rows = collect_side_blobs(self._switches(2), walker=lambda s, c: {},
                                  credentials_for=lambda switch: {},
                                  timeout_sec=5, workers=2, lock=_Lost(),
                                  renewer=_Track())
        self.assertTrue(all("renew failed" in row[2] for row in rows))


class LoadPollTests(unittest.TestCase):
    """P4：CPU / 内存两列接进采集轮（V7 §26.6）。

    这一段**在真机上跑之前只能离线钉**（`LOAD_POLL_ENABLED` 于 2026-10-29 拍板默认开，
    但整条链路还没有过一次真机轮次），而它最容易出的三类错都不报错：

    | # | 判据 | 违反后果 |
    |---|---|---|
    | 1 | 只把**到点的台**放进取数段 | 77 台 × 2 次 bulk walk 加回每轮，W2-1 的降频白做 |
    | 2 | 没到点的台**不在返回值里**（而不是值为 `None`） | `record_sample` 收到 `None` 才保留旧值；收到一条 `{}` 就把真读数抹成 NULL |
    | 3 | 读失败写成 `cpu=None` + `reason`，**不写成 0** | 界面把「没读到」画成「这台很闲」 |
    | 4 | 取数段在同一把 per-host 锁里（D18） | 与 mac / 旁路列段同时连同一台，agent 被打满 |
    | 5 | 凭证解析不出来也要有一条失败记录，不抛 | 一个档案没配好的台把整轮的负载段打掉 |
    | 6 | 只有**门控通过且 MAC 采成功**的台才进候选（`load_read_targets`） | 给一台 SNMP 都答不上的台再补两列 walk，整轮只多不少 |
    """

    def _switches(self, ids):
        return [SimpleNamespace(id=index, ip_address="198.51.100.7",
                                snmp_version="v2c") for index in ids]

    def _runtime(self, lock=None, renewer=None, timeout_sec=5.0):
        # 离线夹具：`lock` 显式传 None 才允许（`collect_side_blobs` 的必填关键字）。
        return SimpleNamespace(timeout_sec=timeout_sec, lock=lock, renewer=renewer,
                               redis=None)

    @staticmethod
    def _credentials(switch):
        return {"id": switch.id, "ip_address": switch.ip_address}

    def test_only_the_due_switches_enter_the_pool(self):
        seen = []

        def read_fn(credentials):
            seen.append(credentials["id"])
            return {"enabled": True, "cpu": 10, "mem": 20, "entity": 9}

        with patch.dict(os.environ, {"LOAD_POLL_EVERY": "5"}):
            loads, report = collect_loads(
                self._switches(range(1, 11)), credentials_for=self._credentials,
                runtime=self._runtime(), workers=4, round_no=10, read_fn=read_fn)

        self.assertEqual(sorted(seen), [5, 10], "到点判据不是 round % N == id % N")
        self.assertEqual(sorted(loads), [5, 10], "没到点的台也写出了负载条目")
        self.assertEqual(report["attempted"], 2)
        self.assertEqual(report["every"], 5)
        self.assertEqual(report["failed"], 0)

    def test_a_round_without_a_number_reads_nothing(self):
        """`LOAD_POLL_EVERY=1` 是最激进的档位，也不能绕过「没有轮次号就不读」。"""
        seen = []
        with patch.dict(os.environ, {"LOAD_POLL_EVERY": "1"}):
            loads, report = collect_loads(
                self._switches(range(1, 6)), credentials_for=self._credentials,
                runtime=self._runtime(), workers=2, round_no=None,
                read_fn=lambda creds: seen.append(creds["id"]) or {})
        self.assertEqual(seen, [], "取号失败退化成每轮全读")
        self.assertEqual(loads, {})
        self.assertEqual(report["attempted"], 0)

    def test_a_failed_read_is_none_with_a_reason_not_zero(self):
        def read_fn(credentials):
            if credentials["id"] == 5:
                raise RuntimeError("No Such Instance")
            return {"enabled": True, "cpu": 0, "mem": 30, "entity": 9}

        with patch.dict(os.environ, {"LOAD_POLL_EVERY": "5"}):
            loads, report = collect_loads(
                self._switches(range(1, 11)), credentials_for=self._credentials,
                runtime=self._runtime(), workers=2, round_no=10, read_fn=read_fn)

        self.assertIsNone(loads[5]["cpu"], "读失败被写成了数字")
        self.assertEqual(loads[5]["reason"], "load_walk_failed")
        self.assertTrue(loads[5]["enabled"], "「开关开着但这台没读到」不能写成「未启用」")
        self.assertEqual(loads[10]["cpu"], 0, "0 是「闲着」，不许与「没读到」混成一个值")
        self.assertEqual(report["failed"], 1)
        self.assertIn("RuntimeError", report["errors"]["5"])

    def test_a_switch_without_credentials_is_recorded_not_fatal(self):
        """档案解析不出来（配置错）不能让整轮的负载段崩掉，也不能静默少一台。"""
        def credentials_for(switch):
            return None if switch.id == 5 else self._credentials(switch)

        with patch.dict(os.environ, {"LOAD_POLL_EVERY": "5"}):
            loads, report = collect_loads(
                self._switches(range(1, 11)), credentials_for=credentials_for,
                runtime=self._runtime(), workers=2, round_no=10,
                read_fn=lambda creds: {"enabled": True, "cpu": 7, "mem": 8,
                                       "entity": 9})
        self.assertEqual(loads[5]["cpu"], None)
        self.assertEqual(loads[5]["reason"], "load_walk_failed")
        self.assertIn("load_no_credentials", report["errors"]["5"])
        self.assertEqual(loads[10]["cpu"], 7)
        self.assertEqual(report["failed"], 1)

    def test_load_read_runs_inside_the_host_lock(self):
        """D18：这一段和 mac / 旁路列段共用同一把 per-host 锁。"""
        from netpulse.host_lock import MemoryHostLock

        lock = MemoryHostLock()
        lock.try_acquire(5)                   # 另一条路径正占着这台
        seen = []

        def read_fn(credentials):
            seen.append(credentials["id"])
            return {"enabled": True, "cpu": 1, "mem": 2, "entity": 9}

        with patch.dict(os.environ, {"LOAD_POLL_EVERY": "5"}):
            loads, report = collect_loads(
                self._switches(range(1, 11)), credentials_for=self._credentials,
                runtime=self._runtime(lock=lock), workers=2, round_no=10,
                read_fn=read_fn)

        self.assertEqual(seen, [10], "锁被占用时仍然去读了设备")
        self.assertEqual(loads[5]["reason"], "load_walk_failed")
        self.assertIn("lock busy", report["errors"]["5"])
        # 没拿到锁的那一台**不许把别人的锁释放掉**，拿到的那一台必须归还。
        self.assertFalse(lock.try_acquire(5), "抢锁失败的一台释放了持有者的锁")
        self.assertTrue(lock.try_acquire(10), "到点的台跑完没有释放锁")

    def test_only_gated_and_collected_switches_are_candidates(self):
        """这层过滤原先住在 `run_collect_round` 的 `if load_poll_enabled()` 分支里，
        不开开关就没有任何测试能跑到它（抽成函数才有地方钉）。

        不可达 / walk 失败的台不进候选：基础列都答不上，再走两次 bulk walk
        只会把单包超时加进整轮，读回来还是 0 行。
        """
        switches = self._switches([1, 2, 3, 4])
        outcome = SimpleNamespace(terminals={1: "success", 2: "failure",
                                             3: "unreachable", 4: "timeout"})
        self.assertEqual([s.id for s in load_read_targets(switches, outcome)], [1])
        self.assertEqual(load_read_targets(switches, None), [])
        # 台不在终态表里（派发前就被挡掉）也不进候选
        self.assertEqual(load_read_targets(self._switches([9]), outcome), [])


class ThreadSafeBarrierTests(unittest.TestCase):
    def test_mark_from_many_threads_keeps_every_terminal(self):
        """判据 6：200 台从 12 个线程标记，一台都不丢、也不抛 KeyError。"""
        ids = set(range(1, 201))
        barrier = start_round(RoundGate(), "r1", ids)
        errors = []

        def worker(chunk):
            try:
                for switch_id in chunk:
                    barrier.mark(switch_id, "success")
            except Exception as exc:                     # noqa: BLE001
                errors.append(exc)

        chunks = [sorted(ids)[index::12] for index in range(12)]
        threads = [threading.Thread(target=worker, args=(chunk,)) for chunk in chunks]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        self.assertTrue(barrier.ready(), "waiting 没清空——有终态丢了")
        self.assertEqual(barrier.success_ids(), ids)

    def test_double_mark_still_raises(self):
        """加锁不能顺手把「同一台标两次」也放过。"""
        barrier = start_round(RoundGate(), "r1", {1})
        barrier.mark(1, "success")
        with self.assertRaises(KeyError):
            barrier.mark(1, "failure")


class ConfiguredWorkersTests(unittest.TestCase):
    def test_reads_the_store(self):
        class Store:
            def get(self):
                return 13

        self.assertEqual(configured_workers(Store()), 13)

    def test_missing_value_falls_back_to_default(self):
        class Store:
            def get(self):
                return None

        self.assertEqual(configured_workers(Store()), DEFAULT_COLLECT_WORKERS)

    def test_zero_or_negative_falls_back(self):
        class Store:
            def __init__(self, value):
                self.value = value

            def get(self):
                return self.value

        self.assertEqual(configured_workers(Store(0)), DEFAULT_COLLECT_WORKERS)
        self.assertEqual(configured_workers(Store(-3)), DEFAULT_COLLECT_WORKERS)

    def test_store_down_does_not_fail_the_round(self):
        """副本数读不到只影响快慢，不该把采集变成失败。"""
        class Store:
            def get(self):
                raise StoreDown("redis down")

        self.assertEqual(configured_workers(Store()), DEFAULT_COLLECT_WORKERS)


class DispatchOrderTests(unittest.TestCase):
    """D19：派发顺序按历史耗时降序（LPT），且结算顺序不跟着变。"""

    def _session(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from sqlalchemy.pool import StaticPool

        from netpulse.models import Base

        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        return Session(engine)

    def _round(self, session, timings, *, task_name="collect_snmp"):
        import json

        from netpulse.models import TaskRun

        session.add(TaskRun(task_name=task_name, switch_id=None, status="ok",
                            message=json.dumps({"per_switch_sec": timings})))
        session.commit()

    def test_slow_switches_are_dispatched_first(self):
        from netpulse.collect_worker import dispatch_order

        session = self._session()
        self._round(session, {"1": {"mac": 1.0, "side": 0.5},
                              "2": {"mac": 10.0, "side": 5.0},
                              "3": {"mac": 3.0, "side": 2.0}})
        self.assertEqual(dispatch_order(session, [1, 2, 3]), [2, 3, 1])

    def test_switch_without_history_lands_at_the_median_not_the_tail(self):
        """缺历史的台不能排最后——那会把它变成新的尾部空转。"""
        from netpulse.collect_worker import dispatch_order

        session = self._session()
        self._round(session, {"1": {"mac": 1.0}, "2": {"mac": 10.0},
                              "3": {"mac": 5.0}})
        self.assertEqual(dispatch_order(session, [1, 2, 3, 4]), [2, 3, 4, 1])

    def test_median_ignores_a_single_outlier_round(self):
        from netpulse.collect_worker import dispatch_order

        session = self._session()
        for mac in (2.0, 2.0, 2.0, 90.0):
            self._round(session, {"1": {"mac": mac}, "2": {"mac": 1.0}})
        self.assertEqual(dispatch_order(session, [1, 2]), [1, 2])

    def test_zero_rounds_and_empty_history_keep_the_input_order(self):
        from netpulse.collect_worker import dispatch_order

        session = self._session()
        self.assertEqual(dispatch_order(session, [3, 1, 2], rounds=0), [3, 1, 2])
        self.assertEqual(dispatch_order(session, [3, 1, 2]), [3, 1, 2])

    def test_single_switch_probe_rounds_are_not_used_as_history(self):
        """P0 探针轮只有 1 台，不能让它把其余 3 台判成「没历史」。"""
        from netpulse.collect_worker import dispatch_order

        session = self._session()
        for _ in range(5):
            self._round(session, {"1": {"mac": 30.0}})
        self.assertEqual(dispatch_order(session, [1, 2, 3, 4]), [1, 2, 3, 4])

    def test_run_round_dispatches_in_order_but_settles_by_switch_id(self):
        calls = []

        def fetch(switch_id):
            calls.append(switch_id)
            return [Sighting(switch_id=switch_id, port_ifindex=1, port_name="GE0/0/1",
                             role="user", mac=f"aa:bb:cc:dd:ee:0{switch_id}")]

        outcome = run_round(start_round(RoundGate(), "r1", {1, 2, 3}), fetch=fetch,
                            ledger=[], period_sec=60, workers=1, order=[3, 1, 2])
        self.assertEqual(calls, [3, 1, 2], "投递顺序没有按 order 走")
        self.assertEqual([s.switch_id for s in outcome.sightings], [1, 2, 3],
                         "归并顺序不该跟着投递顺序变")


if __name__ == "__main__":
    unittest.main()
