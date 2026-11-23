"""P2（2026-11-04，容量第 2 步）：维护班车的耗时埋点、一次读回与队列隔离。

**为什么有这份测试**：`status_maintenance` 这一班在过去是**不可观测**的——
库里 `status_rollup_1h` / `_1d` / `status_cleanup` / `alert_digest` 四行的
`started_at == finished_at`（恒等），所以「维护班车占了 worker 多久」只能去翻
`journalctl`；而它占的还是**采集队列的槽**，派发器的 `room = W − inflight`
只数 `poll_switch` 的 claim，看不见这个占用者。同时 `rollup_hours` 里有一处
N+1：每台每小时单独问一次已有桶（77 × 169 = **13,013 次 SELECT**）。

三件事各自的判据：

1. **一次读回**（2B-1）：判据不是「变快了」而是**问库次数不随桶数增长**，
   并且 `_bucket_row()` 在这两条路径上**一次都不该被调用**——改回去必红。
2. **真实起止**：`started_at != finished_at`，且 `duration_sec` 由这两个数算出来。
   只断言「不相等」不够：把 `finished_at` 写成 `started_at + 1µs` 也能过。
3. **队列隔离**：`task_routes` 与 beat 的 `options.queue` **必须是同一个值**——
   beat 投消息时带的队列**优先于路由表**，只改一处会出现
   「路由表说 maintenance、消息仍进 collect」，两边都不报错，隔离等于没做。

外加**重叠保护**：单槽 worker 上「排队」比「跳过」更坏（一排队后面每班越排越远），
所以拿不到 `netpulse:maintenance:busy` 就跳过，**但跳过必须写一行 `task_runs`**——
静默跳过与「这一班没跑」在库里长得一样。Redis 读不到时**照跑**（滚动幂等），
`state="degraded"` 显式写进那一行。

**全部离线**：不连库、不连 Redis（`make_engine` / `Session` / `redis_client` 都被替身接住）。
周期采集正在跑的时候也能单独跑这一份（V7 §4.3.8）。
"""

import itertools
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

from netpulse import alert_digest, celery_app, status_rollup
from netpulse.celery_app import (
    MAINTENANCE_BUSY_KEY,
    maintenance_acquire,
    maintenance_release,
)
from netpulse.models import SwitchStatusHistoryModel, TaskRun

NOW = datetime(2026, 11, 4, 8, 0, 0, tzinfo=timezone.utc)
NAIVE = NOW.replace(tzinfo=None)


def _history_row(switch_id: int, bucket_at: datetime, *, granularity: str = "5m",
                 **overrides):
    row = SimpleNamespace(
        switch_id=switch_id, bucket_at=bucket_at, granularity=granularity,
        samples=1, up_samples=1, snmp_down_samples=0, unreachable_samples=0,
        state_changes=0, rtt_sum_ms=10.0, rtt_samples=1,
        cpu_sum=5.0, cpu_samples=1, mem_sum=6.0, mem_samples=1,
    )
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


class _Scalars:
    """`session.execute(...)` 的返回物：真实代码走 `.scalars().all()`，
    `_bucket_row` 走 `session.scalars(...).one_or_none()`——两种形状都要接得住。"""

    def __init__(self, rows):
        self._rows = list(rows)

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def one_or_none(self):
        if len(self._rows) > 1:
            raise AssertionError("one_or_none 不该读到多行")
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


class RecordingSession:
    """只记账不连库。

    **`execute()` 按调用次序返回不同的预置行**：`rollup_hours` 先读 `5m` 行、
    再读已有的 `1h` 桶，两次查的是**同一张表**、只有绑定的 `granularity` 不同，
    而编译出的 SQL 里那个值是参数不是字面量，所以**不能按语句文本分派**——
    按次序分派才是确定性的。次序本身也是判据的一部分（多一次读 = 退回逐桶）。
    """

    def __init__(self, *, switch_ids=(), reads=()):
        self.switch_ids = list(switch_ids)
        self.reads = [list(rows) for rows in reads]
        self.statements = []
        self.added = []
        self.flushed = 0
        self._read_index = 0

    def scalars(self, statement):
        self.statements.append(str(statement))
        return _Scalars(self.switch_ids)

    def execute(self, statement):
        self.statements.append(str(statement))
        rows = (self.reads[self._read_index]
                if self._read_index < len(self.reads) else [])
        self._read_index += 1
        return _Scalars(rows)

    def add(self, item):
        self.added.append(item)

    def flush(self):
        self.flushed += 1


def _six_minutes(switch_id: int, hour: datetime):
    """一个小时内 6 个 5m 桶，每个 1 样本。整小时求和就是 6。"""
    return [_history_row(switch_id, hour + timedelta(minutes=5 * k)) for k in range(6)]


class OneReadBackTests(unittest.TestCase):
    """2B-1：已有桶一次读回。判据是**问库次数与桶数无关**。"""

    def test_statement_count_does_not_grow_with_bucket_count(self):
        """1 台 × 3 小时（3 个桶）与 3 台 × 24 小时（**72 个桶**）问库次数必须一样。

        反向验证：把 `_write_bucket` 改回逐桶 `_bucket_row()`，
        72 桶那份会变成 3 + 72 条语句，本条必红。
        """
        def rows_at(switch_id, hour):
            return _history_row(switch_id, hour + timedelta(minutes=5))

        small = RecordingSession(switch_ids=[7],
                                 reads=[[_history_row(7, status_rollup.hour_start(NAIVE))], []])
        status_rollup.rollup_hours(small, now=NAIVE, period_sec=150,
                                   horizon=timedelta(hours=2))
        big_first = status_rollup.hour_start(NAIVE) - timedelta(hours=23)
        big = RecordingSession(switch_ids=[7, 8, 9],
                               reads=[[rows_at(s, big_first) for s in (7, 8, 9)], []])
        result = status_rollup.rollup_hours(big, now=NAIVE, period_sec=150,
                                            horizon=timedelta(hours=23))
        self.assertEqual(len(small.statements), 3, small.statements)
        self.assertEqual(len(big.statements), 3, big.statements)
        self.assertEqual(result["buckets_checked"], 72,
                         "3 台 × 24 小时就该检查 72 个桶（判据要真的走满窗口）")

    def test_days_and_hours_each_read_exactly_three_times(self):
        """① 名单 ② 下层粒度行 ③ 已有桶——**没有第 4 条**。"""
        hour = status_rollup.hour_start(NAIVE)
        h = RecordingSession(switch_ids=[7], reads=[_six_minutes(7, hour), []])
        hours = status_rollup.rollup_hours(h, now=NAIVE, period_sec=150,
                                           horizon=timedelta(hours=5))
        d = RecordingSession(switch_ids=[7], reads=[_six_minutes(7, hour), []])
        days = status_rollup.rollup_days(d, now=NAIVE, period_sec=150,
                                         horizon=timedelta(days=3))
        self.assertEqual(len(h.statements), 3)
        self.assertEqual(len(d.statements), 3)
        # 有样本的最早小时是 8:00，窗口里只有它自己 >= 起点，所以各只检查 1 个桶
        self.assertEqual(hours["buckets_checked"], 1)
        self.assertEqual(days["buckets_checked"], 1)
        self.assertEqual(hours["rows_5m"], 6)
        self.assertEqual(days["rows_1h"], 6)

    def test_never_calls_the_per_bucket_lookup(self):
        """两条批量路径上 `_bucket_row()` 一次都不许被调用。"""
        hour = status_rollup.hour_start(NAIVE)
        with mock.patch.object(status_rollup, "_bucket_row",
                               side_effect=AssertionError("又退回逐桶 SELECT 了")) as probe:
            session = RecordingSession(switch_ids=[7, 8],
                                       reads=[_six_minutes(7, hour) + _six_minutes(8, hour), []])
            status_rollup.rollup_hours(session, now=NAIVE, period_sec=150,
                                       horizon=timedelta(hours=5))
            session2 = RecordingSession(switch_ids=[7], reads=[_six_minutes(7, hour), []])
            status_rollup.rollup_days(session2, now=NAIVE, period_sec=150,
                                      horizon=timedelta(days=3))
        self.assertEqual(probe.call_count, 0)

    def test_unchanged_bucket_from_the_prefetched_map_writes_nothing(self):
        """比对逻辑一行没改：prefetch 回来的行内容相同 → 不发 UPDATE、不新建。"""
        hour = status_rollup.hour_start(NAIVE)
        hourly = _history_row(7, hour, granularity="1h", samples=6, up_samples=6,
                              rtt_sum_ms=60.0, rtt_samples=6, cpu_sum=30.0,
                              cpu_samples=6, mem_sum=36.0, mem_samples=6)
        session = RecordingSession(switch_ids=[7], reads=[_six_minutes(7, hour), [hourly]])
        result = status_rollup.rollup_hours(session, now=NAIVE, period_sec=150,
                                            horizon=timedelta(hours=2))
        self.assertEqual(result["written"], 0, result)
        self.assertEqual(result["buckets_checked"], 1)
        self.assertEqual([row for row in session.added
                          if isinstance(row, SwitchStatusHistoryModel)], [])
        self.assertEqual(hourly.samples, 6)

    def test_prefetched_row_is_mutated_in_place_not_duplicated(self):
        """内容变了要 UPDATE 那**一个对象**，不许再 add 一行（重复桶 = 重复计数）。"""
        hour = status_rollup.hour_start(NAIVE)
        stale = _history_row(7, hour, granularity="1h", samples=3, up_samples=3,
                             rtt_sum_ms=30.0, rtt_samples=3, cpu_sum=15.0,
                             cpu_samples=3, mem_sum=18.0, mem_samples=3)
        session = RecordingSession(switch_ids=[7], reads=[_six_minutes(7, hour), [stale]])
        result = status_rollup.rollup_hours(session, now=NAIVE, period_sec=150,
                                            horizon=timedelta(hours=2))
        self.assertEqual(stale.samples, 6, "prefetch 回来的对象要被就地更新")
        self.assertEqual(result["written"], 1)
        self.assertEqual([row for row in session.added
                          if isinstance(row, SwitchStatusHistoryModel)], [],
                         "已有桶走 UPDATE，不该再插一行")

    def test_absent_bucket_still_creates_one_row(self):
        """prefetch 里没有这个桶时仍然新建——2B-1 不许把「首跑补零桶」改掉。"""
        hour = status_rollup.hour_start(NAIVE)
        session = RecordingSession(switch_ids=[7], reads=[_six_minutes(7, hour), []])
        result = status_rollup.rollup_hours(session, now=NAIVE, period_sec=150,
                                            horizon=timedelta(hours=2))
        self.assertEqual(result["written"], 1)
        added = [row for row in session.added if isinstance(row, SwitchStatusHistoryModel)]
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0].samples, 6)

    def test_result_carries_the_read_and_sum_split(self):
        """`read_sec` / `sum_sec` / `rows_5m` / `buckets_checked` 必须在返回值里——
        验收脚本判「2B-1 到底省下多少」吃的就是这几个数，没有它只能整班重新猜。"""
        for fn, horizon in ((status_rollup.rollup_hours, timedelta(hours=2)),
                            (status_rollup.rollup_days, timedelta(days=2))):
            session = RecordingSession(switch_ids=[7],
                                       reads=[_six_minutes(7, status_rollup.hour_start(NAIVE)), []])
            result = fn(session, now=NAIVE, period_sec=150, horizon=horizon)
            self.assertIn("read_sec", result, result)
            self.assertIn("sum_sec", result, result)


def _ticking_clock(start: datetime = NOW, step_sec: int = 10):
    """每次调用往前走 `step_sec` 秒——起止必然不同，且差值可预期。"""
    counter = itertools.count()

    def call():
        return start + timedelta(seconds=next(counter) * step_sec)
    return call


class RealDurationTests(unittest.TestCase):
    """起止不再是同一个时刻：库里那四行原来恒等。"""

    def _steps(self):
        return (mock.patch.object(status_rollup, "rollup_hours",
                                  lambda *_a, **_k: {"task": "status_rollup_1h"}),
                mock.patch.object(status_rollup, "rollup_days",
                                  lambda *_a, **_k: {"task": "status_rollup_1d"}),
                mock.patch.object(status_rollup, "cleanup",
                                  lambda *_a, **_k: {"task": "status_cleanup"}))

    def test_run_maintenance_records_a_distinct_start_and_finish(self):
        session = RecordingSession()
        with self._steps()[0], self._steps()[1], self._steps()[2]:
            status_rollup.run_maintenance(session, now=NOW, period_sec=150,
                                          clock=_ticking_clock())
        rows = [item for item in session.added if isinstance(item, TaskRun)]
        self.assertEqual([row.task_name for row in rows],
                         ["status_rollup_1h", "status_rollup_1d", "status_cleanup"])
        for row in rows:
            self.assertNotEqual(row.started_at, row.finished_at,
                                f"{row.task_name} 的起止又相等了")
            payload = json.loads(row.message)
            self.assertIn("duration_sec", payload, row.message)
            self.assertGreaterEqual(payload["duration_sec"], 0.0)

    def test_run_maintenance_passes_the_same_now_to_every_step(self):
        """`clock` 只影响落库时刻，**不能**把窗口的 `now` 也换掉：
        三个步骤必须看见同一个 `now`，否则 1h 与 1d 的窗口会错开一班。"""
        seen = []
        session = RecordingSession()

        def spy(name):
            def call(_session, **kwargs):
                seen.append((name, kwargs["now"]))
                return {"task": name}
            return call

        with mock.patch.object(status_rollup, "rollup_hours", spy("1h")), \
                mock.patch.object(status_rollup, "rollup_days", spy("1d")), \
                mock.patch.object(status_rollup, "cleanup", spy("clean")):
            status_rollup.run_maintenance(session, now=NOW, period_sec=150,
                                          clock=_ticking_clock())
        self.assertEqual([item[1] for item in seen], [NOW, NOW, NOW])

    def test_alert_digest_records_real_times_and_duration(self):
        """摘要这一路有网络 I/O（按常量上界 ≈19 秒），耗时必须落在库里。"""
        added = []
        session = SimpleNamespace(add=added.append)
        started = NOW
        alert_digest._record(session, status="ok", message={"channel_id": 1},
                             started_at=started, finished_at=started + timedelta(seconds=19))
        row = added[0]
        self.assertEqual(row.started_at, started)
        self.assertEqual(row.finished_at, started + timedelta(seconds=19))
        self.assertEqual(json.loads(row.message)["duration_sec"], 19.0)

    def test_alert_digest_run_uses_a_real_window_per_channel(self):
        """`run()` 里每个通道各记各的起止，不再是全班共用一个 `now`。"""
        added = []
        session = SimpleNamespace(add=added.append)
        channel = SimpleNamespace(id=11, name="c", config_json="x")
        clock = _ticking_clock(NOW, step_sec=1)
        with mock.patch.object(alert_digest, "collect_events",
                               return_value=([{"kind": "collect_stale"}], {"any": 1})), \
                mock.patch.object(alert_digest.alert_channels, "enabled_channels",
                                  return_value=[channel]), \
                mock.patch.object(alert_digest.alert_channels, "decode_config",
                                  side_effect=RuntimeError("换了 master.key")), \
                mock.patch.object(alert_digest, "_utcnow", clock):
            alert_digest.run(session, now=NOW, period_sec=150, keys={}, redis=None)
        self.assertEqual(len(added), 1, added)
        row = added[0]
        self.assertEqual(row.status, "failed")
        self.assertNotEqual(row.started_at, row.finished_at)
        self.assertEqual(json.loads(row.message)["reason"], "config_unreadable")

    def test_step_failure_is_still_timed_and_recorded(self):
        session = RecordingSession()

        def boom(*_a, **_k):
            raise RuntimeError("达梦断了")

        with mock.patch.object(status_rollup, "rollup_hours", boom), \
                mock.patch.object(status_rollup, "rollup_days",
                                  lambda *_a, **_k: {"task": "x"}), \
                mock.patch.object(status_rollup, "cleanup",
                                  lambda *_a, **_k: {"task": "x"}):
            out = status_rollup.run_maintenance(session, now=NOW, period_sec=150,
                                                clock=_ticking_clock())
        self.assertIn("error", out["status_rollup_1h"])
        self.assertIn("duration_sec", out["status_rollup_1h"])
        self.assertEqual(len([item for item in session.added
                              if isinstance(item, TaskRun)]), 3,
                         "失败那一步同样要留一行，否则库里只剩「这一班少一个任务」")


class _FakeRedis:
    """只实现 `set` / `eval`：够覆盖「拿到 / 拿不到 / 读不到」三种形状。"""

    def __init__(self, *, set_result=True, raise_on_set=False, raise_on_eval=False):
        self.set_result = set_result
        self.raise_on_set = raise_on_set
        self.raise_on_eval = raise_on_eval
        self.calls = []
        self.eval_args = []

    def set(self, key, value, *, nx=False, ex=None):
        self.calls.append(("set", key, value, nx, ex))
        if self.raise_on_set:
            raise OSError("Connection refused")
        return self.set_result

    def eval(self, script, numkeys, *args):
        self.eval_args.append(args)
        if self.raise_on_eval:
            raise OSError("Connection reset")
        return 1


class MaintenanceGuardTests(unittest.TestCase):
    """重叠保护：拿不到就跳过；Redis 读不到时照跑；释放必须比对 owner。"""

    def test_acquired_when_set_succeeds_and_owner_is_kept(self):
        client = _FakeRedis()
        handle = maintenance_acquire(client)
        self.assertTrue(handle["acquired"])
        self.assertEqual(handle["state"], "redis")
        self.assertTrue(handle["owner"])
        key, value, nx, ex = client.calls[0][1:]
        self.assertEqual(key, MAINTENANCE_BUSY_KEY)
        self.assertEqual(value, handle["owner"], "存进去的值必须就是返回的那个 owner")
        self.assertTrue(nx)
        self.assertGreaterEqual(ex, 600)

    def test_busy_when_key_already_held(self):
        client = _FakeRedis(set_result=None)
        handle = maintenance_acquire(client)
        self.assertFalse(handle["acquired"])
        self.assertEqual(handle["state"], "busy")

    def test_redis_down_runs_anyway_and_is_visible(self):
        """**降级不许是静默的**：`state="degraded"` 会进 `task_runs.message.guard`。"""
        handle = maintenance_acquire(_FakeRedis(raise_on_set=True))
        self.assertTrue(handle["acquired"], "滚动是幂等的，Redis 挂了也要滚")
        self.assertEqual(handle["state"], "degraded")
        self.assertIsNone(handle["owner"],
                          "没拿到 key 就不许有 owner，否则释放会删别人的锁")

    def test_no_client_at_all_is_also_degraded_not_busy(self):
        handle = maintenance_acquire(None)
        self.assertTrue(handle["acquired"])
        self.assertEqual(handle["state"], "degraded")

    def test_release_compares_owner(self):
        client = _FakeRedis()
        handle = maintenance_acquire(client)
        self.assertTrue(maintenance_release(client, handle))
        self.assertEqual(client.eval_args, [(MAINTENANCE_BUSY_KEY, handle["owner"])])

    def test_release_is_a_no_op_for_busy_and_degraded_handles(self):
        """**没拿到锁的一方 eval 一次都不该发**——那是拿 owner 之外的路径删别人的锁。"""
        for handle in (maintenance_acquire(_FakeRedis(set_result=None)),
                       maintenance_acquire(_FakeRedis(raise_on_set=True)),
                       maintenance_acquire(None)):
            untouched = _FakeRedis()
            self.assertFalse(maintenance_release(untouched, handle))
            self.assertEqual(untouched.eval_args, [], handle["state"])
            self.assertEqual(untouched.calls, [])

    def test_release_swallows_a_redis_error(self):
        client = _FakeRedis(raise_on_eval=True)
        handle = maintenance_acquire(client)
        self.assertFalse(maintenance_release(client, handle),
                         "释放失败要靠 TTL 兜底，不许盖掉任务结果")


class _Context:
    def __init__(self, sink):
        self.sink = sink

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def add(self, item):
        self.sink.append(item)

    def execute(self, statement):
        """`trap_events.purge_before()` 要 `session.execute(delete(...))`。

        2026-11-07 补：P0-1 把 90 天清理接进 `status_maintenance` 之后，
        本假 Session 缺这个方法 ⇒ `run_purge` 走失败分支、payload 带 `error`
        ⇒ 父任务把整班判成 `failed`，三条原本绿的用例一起变红。
        返回 0 行是「这班没有过期数据」，与维护任务的正常路径一致。
        """
        return SimpleNamespace(rowcount=0)

    def commit(self):
        pass

    def rollback(self):
        pass


class TaskRoutingTests(unittest.TestCase):
    """★ 队列隔离的判据是**两半相等**，不是各自等于 `maintenance`。"""

    def test_task_routes_and_beat_options_name_the_same_queue(self):
        routes = celery_app.app.conf.task_routes["netpulse.status_maintenance"]["queue"]
        beat = celery_app.app.conf.beat_schedule["status-maintenance"]["options"]["queue"]
        self.assertEqual(routes, beat,
                         "beat 的 options 优先于路由表，只改一处等于没改")
        self.assertEqual(routes, "maintenance")

    def test_collect_queue_no_longer_carries_the_maintenance_bus(self):
        on_collect = sorted(name for name, route
                            in celery_app.app.conf.task_routes.items()
                            if route["queue"] == "collect")
        self.assertEqual(on_collect, ["netpulse.collect_dispatch", "netpulse.poll_switch"],
                         "collect 队列只剩派发器与单台轮询")

    def test_maintenance_ttl_exceeds_one_measured_run_bound(self):
        """TTL 必须**大于单班上界**（实测 150.6 秒），否则锁先到期、重叠照旧发生。"""
        self.assertGreaterEqual(celery_app.MAINTENANCE_BUSY_TTL_SEC, 600)


class StatusMaintenanceTaskTests(unittest.TestCase):
    """任务体的三条路：正常跑完 / 被跳过 / 整班失败。三条都要留下父行。"""

    def setUp(self):
        self.rows = []
        self.rollup_calls = []
        self.digest_calls = []
        self.admission_calls = []
        self.client = None

    def _patches(self, *, mode="redis", run_side=None):
        """`mode`：`redis` 拿到锁 / `busy` 拿不到 / `degraded` Redis 读不到。"""
        if mode == "busy":
            self.client = _FakeRedis(set_result=None)
        elif mode == "degraded":
            self.client = _FakeRedis(raise_on_set=True)
        else:
            self.client = _FakeRedis()

        def fake_run_maintenance(session, **kwargs):
            self.rollup_calls.append(kwargs)
            if run_side is not None:
                raise run_side
            return {"status_rollup_1h": {"task": "status_rollup_1h", "duration_sec": 3.0},
                    "status_rollup_1d": {"task": "status_rollup_1d", "duration_sec": 1.0},
                    "status_cleanup": {"task": "status_cleanup", "duration_sec": 0.2}}

        def fake_digest(session, **kwargs):
            self.digest_calls.append(kwargs)
            return {"events": 0, "reason": "no_events", "channels": []}

        def fake_admission(session, **kwargs):
            self.admission_calls.append(kwargs)
            return {"events": 0, "reason": "no_events", "channels": []}

        return [
            mock.patch("netpulse.db.make_engine",
                       lambda *_a, **_k: SimpleNamespace(dispose=lambda: None)),
            mock.patch("sqlalchemy.orm.Session", lambda engine: _Context(self.rows)),
            mock.patch("netpulse.host_lock.redis_client", lambda *a, **k: self.client),
            mock.patch("netpulse.stores.configured_period", lambda: 150),
            mock.patch("netpulse.main.load_password", lambda: "x"),
            mock.patch("netpulse.main.load_master", lambda: b"k"),
            mock.patch("netpulse.crypto.load_keys", lambda *_a: {}),
            mock.patch("netpulse.status_rollup.run_maintenance", fake_run_maintenance),
            mock.patch("netpulse.alert_digest.run", fake_digest),
            mock.patch("netpulse.alert_digest.run_admission", fake_admission),
        ]

    def _run(self, *, mode="redis", run_side=None):
        patches = self._patches(mode=mode, run_side=run_side)
        with patches[0], patches[1], patches[2], patches[3], patches[4], \
                patches[5], patches[6], patches[7], patches[8], patches[9]:
            return celery_app.status_maintenance.run()

    def _parent_rows(self):
        return [row for row in self.rows
                if getattr(row, "task_name", "") == "status_maintenance"]

    def test_normal_run_writes_a_parent_row_with_real_times(self):
        result = self._run()
        self.assertTrue(result["ok"], result)
        parent = self._parent_rows()
        self.assertEqual(len(parent), 1, [getattr(r, "task_name", None) for r in self.rows])
        row = parent[0]
        self.assertNotEqual(row.started_at, row.finished_at)
        payload = json.loads(row.message)
        self.assertIn("duration_sec", payload)
        self.assertEqual(payload["guard"], "redis")
        # 2026-11-07 P0-1 接线后，这一班多了一步 90 天清理；
        # 2026-11-23 批 1 又加了审计 180 天清理（`audit_purge`）。
        # **多出来这两个键本身就是「接线生效」的证据**，不许为了凑旧断言把它们删掉；
        # 只把三个滚动步骤逐字钉住，清理各步单独判「存在且是数值」。
        from netpulse import audit_actions, trap_events
        steps = dict(payload["steps"])
        for step in (trap_events.TASK_PURGE, audit_actions.TASK_PURGE):
            self.assertIn(step, steps)
            self.assertIsInstance(steps.pop(step), (int, float))
        self.assertEqual(payload["audit_purge"]["status"], "ok")
        self.assertEqual(steps, {"status_rollup_1h": 3.0,
                                 "status_rollup_1d": 1.0,
                                 "status_cleanup": 0.2})
        self.assertEqual(result["guard"], "redis")
        self.assertEqual(self.client.eval_args, [(MAINTENANCE_BUSY_KEY,
                                                  self.client.calls[0][2])],
                         "跑完要释放自己那把锁，且用的是拿锁时那个 owner")

    def test_skipped_run_still_writes_a_visible_row(self):
        """★ 跳过不许静默：库里必须有一行 `status='skipped'` 说得清是「上一班还在跑」。"""
        result = self._run(mode="busy")
        self.assertEqual(result["skipped"], "previous_run_alive")
        self.assertEqual(self.rollup_calls, [], "被跳过时一个子任务都不该跑")
        self.assertEqual(self.digest_calls, [], "被跳过时摘要也不该跑")
        parent = self._parent_rows()
        self.assertEqual(len(parent), 1, "跳过也要留痕")
        self.assertEqual(parent[0].status, "skipped")
        self.assertEqual(json.loads(parent[0].message)["guard"], "busy")
        self.assertEqual(self.client.eval_args, [],
                         "没拿到锁的一方不许删 key")

    def test_redis_down_still_rolls(self):
        result = self._run(mode="degraded")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["guard"], "degraded")
        self.assertEqual(len(self.rollup_calls), 1)
        self.assertEqual(self.client.eval_args, [], "degraded 没有 owner，不许尝试释放")

    def test_whole_run_failure_is_recorded_as_failed_not_lost(self):
        """整班异常时父行记 `failed`。否则库里只剩「这一班根本没出现」，
        那与「maintenance worker 没起」在 `task_runs` 上完全一样。"""
        result = self._run(run_side=RuntimeError("达梦断了"))
        self.assertFalse(result["ok"])
        parent = self._parent_rows()
        self.assertEqual(len(parent), 1)
        self.assertEqual(parent[0].status, "failed")
        payload = json.loads(parent[0].message)
        self.assertEqual(payload["errors"], ["fatal"])
        self.assertIn("达梦断了", str(result["digest"]["error"]),
                      "异常原因要留在返回值里，不能只剩一个 failed")

    def test_digest_error_does_not_change_the_rollup_status(self):
        """摘要失败只进 `digest`，不许把已经滚好的桶报成失败（§27.2 的隔离）。"""
        with mock.patch("netpulse.db.make_engine",
                        lambda *_a, **_k: SimpleNamespace(dispose=lambda: None)), \
                mock.patch("sqlalchemy.orm.Session", lambda engine: _Context(self.rows)), \
                mock.patch("netpulse.host_lock.redis_client", lambda *a, **k: _FakeRedis()), \
                mock.patch("netpulse.stores.configured_period", lambda: 150), \
                mock.patch("netpulse.main.load_password", lambda: "x"), \
                mock.patch("netpulse.main.load_master", lambda: b"k"), \
                mock.patch("netpulse.crypto.load_keys", lambda *_a: {}), \
                mock.patch("netpulse.status_rollup.run_maintenance",
                           lambda *_a, **_k: {"status_rollup_1h": {"duration_sec": 1.0}}), \
                mock.patch("netpulse.alert_digest.run",
                           side_effect=RuntimeError("Webhook 炸了")), \
                mock.patch("netpulse.alert_digest.run_admission",
                           lambda *_a, **_k: {"events": 0, "reason": "no_events",
                                              "channels": []}):
            result = celery_app.status_maintenance.run()
        self.assertTrue(result["ok"], result)
        self.assertIn("Webhook", str(result["digest"]))
        self.assertEqual(self._parent_rows()[0].status, "ok")


if __name__ == "__main__":
    unittest.main()
