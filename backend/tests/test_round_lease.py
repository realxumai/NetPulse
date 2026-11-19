"""2026-11-02 轮次锁修复的回归（V7 §5.6 ① / §2.4 第 3·4 条 / §11.1）。

三条改动、三组判据，全部**不连设备、不连达梦**（用内存 SQLite，与
`test_port_panel.py` 同一套夹具写法）：

- **C1** 事件侧的 `collect_stale` 吃的是配置的 `P`，不是 `DEFAULT_PERIOD_SEC=60`。
  这条 bug 的后果是「一轮 400 秒」被记成「采集坏了」（实测 6 小时 385 条）。
- **C2** `round_lease_sec()` 现算租约：**必须挡住单台探针轮把 `max` 顶到上限**，
  且**读不到时退回 `max(180, 2×P)` 而不是抛**——读上界是加分项，不是这一轮的前提。
- **C3** `enforce_dispatch_decision()`：续租失败 → 不下发；
  **但 `ENFORCE_MODE=off` 时不许报「被锁挡住」**（那是「开关关着」，两回事）。

每个正向判据都配一条反向用例：只验正向等于没验（AGENTS.md 明令）。
"""

import ast
import datetime
import json
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from netpulse.collect_health import (
    DEFAULT_PERIOD_SEC,
    round_lease_sec,
    stale_collect_events,
)
from netpulse.collect_worker import (
    DISPATCH_ENFORCE,
    HELD_BY_ROUND_LOCK,
    SKIP_ENFORCE,
    enforce_dispatch_decision,
)
from netpulse.models import Base, Switch, TaskRun
from netpulse.task_runs import ROUND_TASK

NOW = datetime.datetime(2026, 11, 2, 12, 0, 0)          # 库里是 naive UTC
TARGETS = 4                                             # 在册目标 4 台 → 覆盖下限 2 台


def make_session() -> Session:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def seed_switches(session: Session, count: int = TARGETS) -> list[int]:
    ids = []
    for i in range(1, count + 1):
        row = Switch(id=i, name=f"sw{i}", ip_address=f"10.0.0.{i}", vendor="huawei",
                     is_active=True, last_collect_time=NOW - datetime.timedelta(hours=3))
        session.add(row)
        ids.append(i)
    session.flush()
    return ids


def add_round(session: Session, *, round_id: str, duration: float,
              settled: bool = True, covered: int = TARGETS, failure: int = 0,
              success: int | None = None) -> None:
    """按 `record_round` 真实写出的字段形状造一行（`message` 是 JSON 文本）。"""
    message = {
        "round_id": round_id,
        "settled": settled,
        "counts": {"success": success if success is not None else covered - failure,
                   "failure": failure},
        "failed": [],
        "duration_sec": duration,
        "sends": False,
        "per_switch_sec": {str(i): {"mac": 1.0, "side": 2.0} for i in range(1, covered + 1)},
    }
    session.add(TaskRun(
        task_name=ROUND_TASK, switch_id=None, status="ok" if settled else "incomplete",
        message=json.dumps(message, ensure_ascii=False),
        started_at=NOW, finished_at=NOW + datetime.timedelta(seconds=duration),
    ))
    session.flush()


class LeaseFromRoundsTests(unittest.TestCase):
    """C2：租约从 `task_runs` 现算。"""

    def setUp(self):
        self.session = make_session()
        self.ids = seed_switches(self.session)

    def tearDown(self):
        self.session.close()

    def test_no_session_and_no_engine_fall_back_to_the_floor(self):
        """没给会话也没给引擎 → `max(180, 2×P)`，**不抛**。"""
        self.assertEqual(round_lease_sec(150), 300)
        self.assertEqual(round_lease_sec(60), 180)

    def test_empty_history_falls_back_to_the_floor(self):
        """库里一行历史都没有（首轮 / 刚建库）→ 用下界，不阻塞这一轮。"""
        self.assertEqual(round_lease_sec(150, session=self.session), 300)

    def test_longest_valid_round_becomes_the_lease(self):
        add_round(self.session, round_id="r-1", duration=517.936)
        self.assertEqual(round_lease_sec(150, session=self.session), 518)

    def test_a_shorter_history_does_not_shrink_the_floor(self):
        """历史里只有 90 秒的轮 → 租约仍是 `2×P=300`。
        **租约只往上取，不因历史好看就缩**——缩了等于把旧写法改得更危险。"""
        add_round(self.session, round_id="r-1", duration=90)
        self.assertEqual(round_lease_sec(150, session=self.session), 300)

    def test_single_switch_probe_round_does_not_move_the_lease(self):
        """**★ 反向用例（方案自审时查出的缺陷）**：`task_runs` 里混着单台探针轮
        （P0-3 对账、手工复核某一台）。取的是 `max` 不是中位，所以一台 900 秒的
        慢探针轮就能把租约顶上去——**被污染的方向是危险的方向**。"""
        add_round(self.session, round_id="probe", duration=900, covered=1)
        self.assertEqual(round_lease_sec(150, session=self.session), 300,
                         "单台探针轮不该决定全局租约")

    def test_coverage_floor_is_relative_not_absolute(self):
        """覆盖下限按**在册目标的比例**算（`dispatch_order` 同一条口径），
        5 台的部署与 77 台用同一个比例，不写死绝对台数。"""
        add_round(self.session, round_id="r-half", duration=700, covered=2)
        self.assertEqual(round_lease_sec(150, session=self.session), 700,
                         "刚好等于一半（4 台里 2 台）应当算有效轮")

    def test_unsettled_round_is_not_a_round(self):
        """barrier 没收齐 → `settled=false`，它的"轮长"没有意义（§2.5.3）。"""
        add_round(self.session, round_id="r-x", duration=1200, settled=False)
        self.assertEqual(round_lease_sec(150, session=self.session), 300)

    def test_all_failed_round_is_not_representative(self):
        """全部失败（设备都在关机）的轮走的是门控快路径，约 9 秒一台，
        拿它当上界会把租约算小；拿 1200 秒的这种轮当上界更荒谬。"""
        add_round(self.session, round_id="r-all-fail", duration=1200,
                  failure=TARGETS, success=0)
        self.assertEqual(round_lease_sec(150, session=self.session), 300)

    def test_cap_only_clamps_the_history_not_two_p(self):
        """`cap_sec` 夹的是**历史观测**那一段。`2×P` 是运维拍的数，
        不能被一个默认上限悄悄削掉（削了等于把互斥改回比轮还短）。"""
        add_round(self.session, round_id="r-huge", duration=9000)
        self.assertEqual(round_lease_sec(150, session=self.session), 1800)
        self.assertEqual(round_lease_sec(3000, session=self.session), 6000)

    def test_window_limits_how_far_back_it_looks(self):
        """窗口之外的长轮不进判据：`window=1` 只看最近一轮（最近一轮是 100 秒）。
        这条同时钉住「先取够行数再按窗口截」的实现方向——不是把整表读出来。"""
        add_round(self.session, round_id="r-old", duration=1500)
        add_round(self.session, round_id="r-new", duration=100)
        self.assertEqual(round_lease_sec(150, session=self.session, window=1), 300)
        self.assertEqual(round_lease_sec(150, session=self.session, window=2), 1500)

    def test_broken_engine_falls_back_instead_of_blocking_the_round(self):
        """**读上界绝不能变成新的故障面**：手工入口是「先拿锁、再开 Session」，
        这里 DB 抖一下如果抛异常，整轮就跑不起来了。"""
        class Boom:
            def connect(self, *a, **k):
                raise RuntimeError("db down")

        self.assertEqual(round_lease_sec(150, engine=Boom()), 300)

    def test_engine_only_path_opens_its_own_session(self):
        """手工入口只有 `engine`：函数要自己临时开一个只读会话并关掉。"""
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        with Session(engine) as s:
            seed_switches(s)
            add_round(s, round_id="r-1", duration=600)
            # 别的用例共用一个未提交的会话；这里函数**自己另开一个会话**，
            # 所以必须提交，否则新会话看不到数据、测的就不再是 engine 分支。
            s.commit()
        self.assertEqual(round_lease_sec(150, engine=engine), 600)


class StaleEventPeriodTests(unittest.TestCase):
    """C1：事件侧的阈值与横幅用同一把尺子。"""

    def setUp(self):
        self.session = make_session()
        self.ids = seed_switches(self.session)

    def tearDown(self):
        self.session.close()

    def test_age_under_two_p_is_not_stale_when_the_period_is_passed(self):
        """`P=150` → 阈值 300 秒。离线 250 秒**不该**记「采集过期」。
        修复前这里吃默认 60（阈值 120 秒）→ 每台每小时白记一条。"""
        for sid in self.ids:
            switch = self.session.get(Switch, sid)
            switch.last_collect_time = NOW - datetime.timedelta(seconds=250)
        self.session.flush()
        self.assertEqual(stale_collect_events(self.session, self.ids, NOW,
                                              period_sec=150), [])

    def test_the_same_age_is_stale_with_the_default_period(self):
        """**反向用例**：同样的 250 秒，不传 `period_sec`（吃默认 P=90）就产出事件。
        少了这条，上一个用例在「函数根本没看 period」时也会绿。"""
        for sid in self.ids:
            switch = self.session.get(Switch, sid)
            switch.last_collect_time = NOW - datetime.timedelta(seconds=250)
        self.session.flush()
        self.assertEqual(len(stale_collect_events(self.session, self.ids, NOW)), len(self.ids))
        # 与 stores.configured_period() 的回落值同源（§30.27）。
        self.assertEqual(DEFAULT_PERIOD_SEC, 90)

    def test_age_over_two_p_is_stale_even_with_the_configured_period(self):
        for sid in self.ids:
            switch = self.session.get(Switch, sid)
            switch.last_collect_time = NOW - datetime.timedelta(seconds=400)
        self.session.flush()
        self.assertEqual(len(stale_collect_events(self.session, self.ids, NOW,
                                                  period_sec=150)), len(self.ids))

    def test_call_site_passes_the_period(self):
        """**接线检查**：`run_collect_round` 里那一处调用必须把 `period_sec` 传进去。
        上面三条测的是函数本身，挡不住「调用点漏传参数」——那正是这条 bug 的成因，
        与 2026-10-29「`load_inputs` 漏搬 trunk 列、护栏静默失效而单测全绿」同一形状。"""
        import pathlib

        source = (pathlib.Path(__file__).resolve().parents[1] / "netpulse" /
                  "collect_worker.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        calls = [node for node in ast.walk(tree)
                 if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name)
                 and node.func.id == "stale_collect_events"]
        self.assertGreaterEqual(len(calls), 1, "调用点数量变了，这条检查要跟着改")
        for index, call in enumerate(calls):
            kwargs = {kw.arg for kw in call.keywords}
            self.assertIn("period_sec", kwargs,
                          f"第 {index} 处调用漏传 period_sec，事件侧会退回 120 秒阈值")


class EnforceDispatchTests(unittest.TestCase):
    """C3：轮次锁续租失败 → 本轮不投递 `enforce`。"""

    class Lock:
        def __init__(self, failed: bool):
            self._failed = failed

        def renew_failed(self) -> bool:
            return self._failed

    def test_holds_when_the_lease_renewal_failed(self):
        decision = enforce_dispatch_decision(execute_mode="apply", has_enqueue=True,
                                            round_lock=self.Lock(True))
        self.assertEqual(decision, HELD_BY_ROUND_LOCK)

    def test_dispatches_while_the_lease_is_still_ours(self):
        decision = enforce_dispatch_decision(execute_mode="apply", has_enqueue=True,
                                            round_lock=self.Lock(False))
        self.assertEqual(decision, DISPATCH_ENFORCE)

    def test_off_mode_is_not_reported_as_held_by_the_lock(self):
        """`ENFORCE_MODE=off` 本来就一条命令都不发。
        这时**不许**报「被轮次锁挡住」——把「开关关着」说成「锁坏了」是新增误诊，
        与「人工停采不进异常事件」「决定 ≠ 故障」是同一条口径。"""
        self.assertEqual(enforce_dispatch_decision(execute_mode="off", has_enqueue=True,
                                                  round_lock=self.Lock(True)),
                         SKIP_ENFORCE)

    def test_nothing_to_enqueue_skips(self):
        self.assertEqual(enforce_dispatch_decision(execute_mode="apply", has_enqueue=False,
                                                   round_lock=self.Lock(True)),
                         SKIP_ENFORCE)

    def test_missing_round_lock_does_not_invent_a_block(self):
        """`round_lock=None`（离线夹具、旧调用）→ 这道闸不生效，照常下发判定。"""
        self.assertEqual(enforce_dispatch_decision(execute_mode="apply", has_enqueue=True,
                                                   round_lock=None),
                         DISPATCH_ENFORCE)


class RecordRoundSignalTests(unittest.TestCase):
    """轮次记录里的**新键只在为真时写入**（与既有 `lock_degraded` 同一套写法）。

    这一条测的是「运维能不能看出本轮为什么没下发」：`round_lock_renew_failed`
    与 `enforce_held_round_lock` 缺省即假，全都写 `False` 会把每轮记录刷肥，
    而**只在假时不写**才能让「这轮没写这个键」等于「没事发生」。
    """

    class Outcome:
        def __init__(self):
            self.settled = object()
            self.skipped = {}

        def counts(self):
            return {"success": 4}

    def _message(self, **extra):
        from netpulse.task_runs import record_round

        session = make_session()
        seed_switches(session)
        result = {"outcome": self.Outcome(), "round_id": "r-1", **extra}
        try:
            self.assertIsNotNone(record_round(
                session, round_id="r-1", started_at=NOW, finished_at=NOW,
                result=result))
            session.flush()
            row = session.query(TaskRun).order_by(TaskRun.id.desc()).first()
            return json.loads(row.message)
        finally:
            session.close()

    def test_no_extra_keys_when_everything_is_fine(self):
        message = self._message()
        for key in ("lock_degraded", "round_lock_degraded",
                    "round_lock_renew_failed", "enforce_held_round_lock"):
            self.assertNotIn(key, message)

    def test_the_new_signals_are_written_when_true(self):
        message = self._message(round_lock_degraded=True,
                                round_lock_renew_failed=True,
                                enforce_held_round_lock=True)
        self.assertTrue(message["round_lock_degraded"])
        self.assertTrue(message["round_lock_renew_failed"])
        self.assertTrue(message["enforce_held_round_lock"])

    def test_false_is_not_written_as_false(self):
        """**反向用例**：显式传 False 也不许写出 `false`——写出来就分不清
        「这轮没事」与「这轮报了个假」，而界面/排查按「键不存在 = 没发生」读。"""
        message = self._message(round_lock_degraded=False,
                                round_lock_renew_failed=False)
        self.assertNotIn("round_lock_degraded", message)
        self.assertNotIn("round_lock_renew_failed", message)


if __name__ == "__main__":
    unittest.main()
