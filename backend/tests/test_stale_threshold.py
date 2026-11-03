"""2026-11-03 停摆阈值改按实测间隔的回归（V7 §2.5.2 / §26 / §26.8）。

背景读数在 `test/2026-11-03-schedule-stale-copy/`：排程改锚定之后一轮实际
`max(P, 轮长)`（本机 234~630 秒），而阈值仍是 `2×P=300` 秒，且 `age` 相对的是
**轮次起始**时刻——于是横幅 100% 常亮、77/77 行降成「采样过期」、
`collect_stale` 每小时 77 条、Webhook 每小时推一条假停摆。

四组判据，全部**不连设备、不连达梦**（内存 SQLite，与 `test_round_lease.py` 同一套夹具，
`NOW` / `TARGETS` / `make_session` / `seed_switches` / `add_round` 直接复用，不留第二份）：

- **A** `interval_state()`：阈值用**最长轮**（保守上界），覆盖率分母用**中位轮**
  ——两个统计量不许互填（AGENTS 记过「P95 与中位混用差一个数量级」）。
- **A** 读不到实测轮长时退回 `2×P`，且 `interval_source=fallback` **必须能看出来**。
- **C** `schedule_stall_decision()`：正在跑一轮长轮时 `due` 必然过期，
  这时**不许**报停摆；只有「过期超过宽限 + 无轮在跑」才报。
- **接线**：`is_collect_stale` 的生产调用点必须显式传 `threshold_sec`，
  漏传的那一侧会静默退回 `2×P` —— 与 2026-10-29「护栏静默失效而单测全绿」同一形状。
"""

import ast
import datetime
import pathlib
import unittest

from test_round_lease import (  # noqa: F401  复用夹具，不另写一份
    NOW,
    TARGETS,
    add_round,
    make_session,
    seed_switches,
)

from netpulse.collect_health import (
    STALL_INTERVAL_CAP_SEC,
    collect_stale_threshold_sec,
    freshness,
    interval_state,
    is_collect_stale,
    reset_interval_cache,
    stale_collect_events,
)
from netpulse.status_service import schedule_stall_decision
from netpulse.models import Switch, TaskRun


class IntervalStateTests(unittest.TestCase):
    """A：阈值与覆盖率分母的两个统计量。"""

    def setUp(self):
        reset_interval_cache()
        self.session = make_session()
        self.ids = seed_switches(self.session)

    def tearDown(self):
        self.session.close()
        reset_interval_cache()

    def test_no_session_falls_back_to_the_period(self):
        state = interval_state(150)
        self.assertEqual(state["interval_sec"], 150)
        self.assertEqual(state["interval_source"], "fallback")
        self.assertEqual(collect_stale_threshold_sec(150, state["interval_sec"]), 300)

    def test_long_round_moves_the_threshold_above_two_p(self):
        """**本次的病**：一轮 620 秒、`P=150` → 阈值该是 `2×620=1240`，不是 300。"""
        add_round(self.session, round_id="r-1", duration=620.4)
        state = interval_state(150, session=self.session)
        self.assertEqual(state["interval_sec"], 621)          # ceil
        self.assertEqual(state["interval_source"], "measured")
        self.assertEqual(collect_stale_threshold_sec(150, state["interval_sec"]), 1242)

    def test_threshold_uses_max_while_cadence_uses_median(self):
        """**两个统计量不许互填**：阈值要保守上界（别因一轮偶发地长就误报），
        覆盖率分母要典型节奏（用上界会把应有轮次算少、把覆盖率抬成恒 100%）。"""
        add_round(self.session, round_id="r-fast", duration=200)
        add_round(self.session, round_id="r-slow", duration=620)
        state = interval_state(150, session=self.session)
        self.assertEqual(state["max_round_sec"], 620)
        self.assertEqual(state["median_round_sec"], 410)       # (200+620)/2
        self.assertEqual(state["interval_sec"], 620)
        self.assertEqual(state["cadence_sec"], 410)

    def test_probe_round_does_not_move_the_threshold(self):
        """**反向用例**：单台探针轮（覆盖不到在册目标一半）不许把阈值顶上去。
        顶上去的后果与租约那边不同但同样糟——停摆检出被拖到半小时外。"""
        add_round(self.session, round_id="probe", duration=900, covered=1)
        state = interval_state(150, session=self.session)
        self.assertEqual(state["interval_sec"], 150)
        self.assertIn(state["interval_source"], ("period", "fallback"))

    def test_short_rounds_keep_the_period_as_the_floor(self):
        """历史里全是 90 秒的轮 → 间隔仍是 `P=150`，来源 `period`。
        **锚定排程给的是 `max(P, 轮长)`，不是「轮长说了算」**。"""
        add_round(self.session, round_id="r-1", duration=90)
        state = interval_state(150, session=self.session)
        self.assertEqual(state["interval_sec"], 150)
        self.assertEqual(state["interval_source"], "period")

    def test_cap_clamps_history_but_not_the_period(self):
        add_round(self.session, round_id="r-huge", duration=9000)
        self.assertEqual(interval_state(150, session=self.session)["interval_sec"],
                         STALL_INTERVAL_CAP_SEC)
        # `P` 本身比上界大时**不夹**：那是运维拍的数，悄悄削掉等于把阈值算得比一轮还短。
        self.assertEqual(interval_state(3000, session=self.session)["interval_sec"], 3000)

    def test_broken_engine_falls_back_instead_of_raising(self):
        """判定用的数读不出来时**不许把整页判停**：回 `fallback` 用 `2×P`。"""
        class Boom:
            def connect(self, *a, **k):
                raise RuntimeError("db down")

        state = interval_state(150, engine=Boom())
        self.assertEqual(state["interval_source"], "fallback")
        self.assertEqual(state["interval_sec"], 150)

    def test_cache_is_reused_and_can_be_reset(self):
        """缓存是给读请求省 `task_runs` 的；**写路径（租约、事件文案）绕过它**，
        所以这里要能显式清掉，否则「新写的轮」要等 60 秒才生效、测试也会串味。"""
        add_round(self.session, round_id="r-1", duration=400)
        self.assertEqual(interval_state(150, session=self.session)["interval_sec"], 400)
        add_round(self.session, round_id="r-2", duration=700)
        self.assertEqual(interval_state(150, session=self.session)["interval_sec"], 400,
                         "60 秒内应当命中缓存")
        reset_interval_cache()
        self.assertEqual(interval_state(150, session=self.session)["interval_sec"], 700)
        self.assertEqual(interval_state(150, session=self.session, use_cache=False)
                         ["interval_sec"], 700)

    def test_cache_hit_does_not_leak_another_caller_s_period(self):
        """**写这条时真测到的缺陷**：缓存如果整个 dict 一起存，
        `P=3000` 的调用会拿到 `P=150` 那次算好的 1800——两个调用方的下界不同，
        答案就不同。所以缓存里只许存「读到的轮长」，`P` 与上界由调用方现算。"""
        add_round(self.session, round_id="r-1", duration=400)
        self.assertEqual(interval_state(150, session=self.session)["interval_sec"], 400)
        state = interval_state(3000, session=self.session)     # 命中同一份轮长缓存
        self.assertEqual(state["interval_sec"], 3000, "缓存把别的调用方的 P 串过来了")
        self.assertEqual(state["period_sec"], 3000)
        self.assertEqual(state["cadence_sec"], 3000)


class FreshnessBannerTests(unittest.TestCase):
    """A 的落点：横幅在**正常运行**时不再报停摆，真停了仍然报。"""

    def setUp(self):
        reset_interval_cache()
        self.session = make_session()
        self.ids = seed_switches(self.session)
        add_round(self.session, round_id="r-1", duration=620.4)   # 实测一轮 620 秒

    def tearDown(self):
        self.session.close()
        reset_interval_cache()

    def _set_age(self, sec: int) -> None:
        for sid in self.ids:
            self.session.get(Switch, sid).last_collect_time = NOW - datetime.timedelta(seconds=sec)
        self.session.flush()

    def test_a_normal_long_round_is_not_stalled(self):
        """**本次报的警就是这个**：`age=464` 秒（> 旧阈值 300，< 新阈值 1242）
        是「一轮正在跑」，不是停摆。"""
        self._set_age(464)
        data = freshness(self.session, NOW, period_sec=150)
        self.assertEqual(data["threshold_sec"], 1242)
        self.assertFalse(data["stale"], "长轮正常运行不该报停摆")
        self.assertEqual(data["stale_count"], 0)
        self.assertEqual(data["interval_source"], "measured")

    def test_the_same_age_is_stalled_when_the_history_is_unreadable(self):
        """**反向用例**：把实测来源打掉（库里没有有效轮）→ 阈值退回 300，
        同一个 464 秒就报停摆。少了这条，上一条在「阈值根本没算」时也会绿。"""
        self.session.query(TaskRun).delete()
        self.session.flush()
        reset_interval_cache()
        self._set_age(464)
        data = freshness(self.session, NOW, period_sec=150)
        self.assertEqual(data["threshold_sec"], 300)
        self.assertEqual(data["interval_source"], "fallback")
        self.assertTrue(data["stale"])

    def test_age_over_the_new_threshold_is_stalled(self):
        self._set_age(1300)
        self.assertTrue(freshness(self.session, NOW, period_sec=150)["stale"])


class StaleEventTextTests(unittest.TestCase):
    """事件文案里印的必须是**真正用过的那两个数**（文案是线上跑哪份判据的唯一硬证据）。"""

    def setUp(self):
        reset_interval_cache()
        self.session = make_session()
        self.ids = seed_switches(self.session)
        add_round(self.session, round_id="r-1", duration=620.4)

    def tearDown(self):
        self.session.close()
        reset_interval_cache()

    def test_detail_carries_the_threshold_and_its_basis(self):
        for sid in self.ids:
            self.session.get(Switch, sid).last_collect_time = NOW - datetime.timedelta(seconds=1300)
        self.session.flush()
        events = stale_collect_events(self.session, self.ids, NOW, period_sec=150)
        self.assertEqual(len(events), TARGETS)
        detail = events[0]["detail"]
        self.assertIn("1242s", detail)          # 阈值
        self.assertIn("621s", detail)           # 间隔
        self.assertIn("measured", detail)       # 来源
        self.assertNotIn("2×P（P=150s）", detail, "不许再印一个与真实阈值不符的口径")

    def test_no_events_while_the_round_is_healthy(self):
        for sid in self.ids:
            self.session.get(Switch, sid).last_collect_time = NOW - datetime.timedelta(seconds=464)
        self.session.flush()
        self.assertEqual(stale_collect_events(self.session, self.ids, NOW, period_sec=150), [])


class ScheduleStallTests(unittest.TestCase):
    """C：排程侧那条判据。"""

    def test_overdue_without_a_round_in_flight_is_stalled(self):
        self.assertTrue(schedule_stall_decision(-200, False, 180))

    def test_a_round_in_flight_is_never_stalled(self):
        """**反向用例，也是本次修的病**：一轮正在跑时 `due` 必然在过去，
        这时报停摆等于把「正在跑一轮长轮」说成「轮子停了」。"""
        self.assertFalse(schedule_stall_decision(-5000, True, 180))

    def test_overdue_within_the_grace_is_not_stalled(self):
        """看门狗 10 秒一跳、`status_maintenance` 能占住一个 worker 槽 100 秒以上，
        宽限之内不算停摆——否则每 10 分钟白报一次。"""
        self.assertFalse(schedule_stall_decision(-100, False, 180))

    def test_unknown_is_not_reported_as_stalled(self):
        """`None` = 读不到（Redis 挂了 / 键没写过）。**不知道不许画成停摆**。"""
        self.assertIsNone(schedule_stall_decision(None, False, 180))
        self.assertIsNone(schedule_stall_decision(-200, None, 180))


class ThresholdWiringTests(unittest.TestCase):
    """**接线检查**：漏传 `threshold_sec` 的那一侧会静默退回 `2×P`，函数级用例测不到。"""

    ROOT = pathlib.Path(__file__).resolve().parents[1] / "netpulse"

    def _calls(self, filename: str):
        tree = ast.parse((self.ROOT / filename).read_text(encoding="utf-8"))
        return [node for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "is_collect_stale"]

    def test_external_call_sites_pass_the_threshold(self):
        found = 0
        for path in sorted(self.ROOT.glob("*.py")):
            if path.name == "collect_health.py":
                continue
            for call in self._calls(path.name):
                found += 1
                kwargs = {kw.arg for kw in call.keywords}
                self.assertIn("threshold_sec", kwargs,
                              f"{path.name} 里 {ast.dump(call.func)} 没传 threshold_sec，"
                              "那一处会退回 2×P 并重新常亮")
        self.assertGreaterEqual(found, 1, "调用点没了也要说明——这条判据的消费方面变了")

    def test_consumers_read_the_threshold_from_freshness(self):
        """`status_service` 的逐行过期与摘要阈值必须同源于 `freshness()`。"""
        source = (self.ROOT / "status_service.py").read_text(encoding="utf-8")
        self.assertIn('threshold = int(stall.get("threshold_sec")', source)
        self.assertIn("threshold_sec=threshold", source,
                      "逐行过期不跟横幅用同一把尺子，就会出现「横幅没红、77 行全灰」")


if __name__ == "__main__":
    unittest.main()
