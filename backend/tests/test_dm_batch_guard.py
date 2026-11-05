"""批量写闸门的离线判据（2026-11-04 事故的直接产物）。

`test_dm.py` 每个用例 `tearDown` 按「`setUp` 时的 `MAX(id)` 水位线」删 `task_runs`。
在静止的单用户库里够用；**周期采集正在写同一个库时，那把尺子量的是别人的行**。
18:52~18:58（CST）我用 `unittest discover` 跑全量单测把它卷了进去，
实测那三分钟少约 **55 行**（正常 24~35 行/分钟，实际 20 / 5 / 4），
而采集本身没停——**丢的只是历史行**，这正是「界面上看不见的丢失」。

判据两条：

1. **纯函数那一半**（`dm_batch_guard.batch_write_allowed`）：窗口内还有写入就拒绝，
   `NETPULSE_ALLOW_DM_BATCH=1` 才放行。**开关必须是 `1` 而不是「非空」**——
   `export NETPULSE_ALLOW_DM_BATCH=0` 与不设这个变量是两件事，不能混。
2. **接没接线那一半**：真的调用 `DmFixture.setUpClass()`，替身只接住库，
   断言它在该跳的时候抛 `SkipTest`。**只 `grep` 源码文本不算**——
   把 `if not allowed: raise` 那两行删掉，源码里仍然留着 `batch_write_allowed` 这个词。
"""

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import dm_batch_guard as guard
import test_dm



def _ago(seconds: int) -> datetime:
    """**相对真实现在**的 naive UTC 时刻。

    `_latest_write_age_sec` 拿真实时钟做差，所以夹具里造的时刻也必须相对真实时刻造——
    用写死的常量当「20 秒前」，跑出来的年龄是「常量到此刻的距离」（实测 1021 秒），
    闸门会因为「看起来很久没写」而放行。这条本身就是那个口径的教训。
    """
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).replace(tzinfo=None)


class PureDecisionTests(unittest.TestCase):
    def test_recent_write_blocks_the_batch_suite(self):
        allowed, reason = guard.batch_write_allowed(30)
        self.assertFalse(allowed)
        self.assertEqual(reason, "live")

    def test_quiet_library_is_allowed(self):
        self.assertEqual(guard.batch_write_allowed(3600), (True, "quiet"))

    def test_empty_table_is_allowed_not_blocked(self):
        """一行都没有 = 没有「别人的行」可删，放行；**不许把读不到判成活跃**。"""
        self.assertEqual(guard.batch_write_allowed(None), (True, "empty"))

    def test_override_must_be_exactly_one(self):
        self.assertEqual(guard.batch_write_allowed(10, "1"), (True, "override"))
        for value in ("0", "", None, "true"):
            self.assertFalse(guard.batch_write_allowed(10, value)[0], value)

    def test_window_is_at_least_two_periods(self):
        """窗口必须 **> 两台设备之间的正常间隔**（`P=150`、实测中位 160 秒），
        否则采集刚落地一台就被判成「静止」而放行。"""
        self.assertGreaterEqual(guard.LIVE_WINDOW_SEC, 300)

    def test_boundary_is_not_off_by_a_second(self):
        self.assertFalse(guard.batch_write_allowed(guard.LIVE_WINDOW_SEC)[0])
        self.assertTrue(guard.batch_write_allowed(guard.LIVE_WINDOW_SEC + 1)[0])

    def test_skip_reason_names_a_way_out(self):
        """SKIP 的话必须**给出路**，否则那行黄字会被当成环境问题划过去。"""
        text = guard.skip_reason(42)
        self.assertIn("SKIP", text)
        self.assertIn("stop", text)
        self.assertIn(guard.OVERRIDE_ENV, text)


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar(self):
        return self._value


class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, *_a, **_k):
        return None

    def commit(self):
        return None


class _Engine:
    def connect(self):
        return _Conn()


class _SessionContext:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, *_a, **_k):
        return _Result(self.value)


def _patched(latest):
    """把夹具的两次「读库」接住：连库检查 + `MAX(started_at)`。"""
    return [
        mock.patch.object(test_dm, "make_engine", lambda *_a: _Engine()),
        mock.patch.object(test_dm, "Session", lambda _engine: _SessionContext(latest)),
    ]


class FixtureWiringTests(unittest.TestCase):
    """★ 判的是 `DmFixture.setUpClass` **真的调了闸门**，不是源码里有没有那个词。"""

    def test_setUpClass_skips_when_the_library_is_being_written(self):
        latest = _ago(20)
        first, second = _patched(latest)
        with first, second:
            with self.assertRaises(unittest.SkipTest) as caught:
                test_dm.DmFixture.setUpClass()
        self.assertIn("SKIP", str(caught.exception))
        self.assertIn(guard.OVERRIDE_ENV, str(caught.exception))

    def test_setUpClass_runs_when_the_library_is_quiet(self):
        latest = _ago(3 * 3600)
        with mock.patch.object(test_dm, "make_engine", lambda *_a: _Engine()), \
                mock.patch.object(test_dm, "Session", lambda _e: _SessionContext(latest)), \
                mock.patch.dict("os.environ", {"NETPULSE_PASSWORD": "x"}):
            test_dm.DmFixture.setUpClass()          # 不许抛
        self.assertTrue(hasattr(test_dm.DmFixture, "keys"))

    def test_setUpClass_honours_the_explicit_override(self):
        latest = _ago(5)
        with mock.patch.object(test_dm, "make_engine", lambda *_a: _Engine()), \
                mock.patch.object(test_dm, "Session", lambda _e: _SessionContext(latest)), \
                mock.patch.dict("os.environ", {guard.OVERRIDE_ENV: "1"}):
            test_dm.DmFixture.setUpClass()          # 开了开关就放行

    def test_age_is_measured_against_naive_utc(self):
        """库里那列是 **naive UTC**。按本地时区减会得出 8 小时的假年龄 → 恒判「静止」，
        闸门形同虚设。这条把口径钉住。"""
        moment = _ago(90)
        with mock.patch.object(test_dm, "Session", lambda _e: _SessionContext(moment)):
            age = test_dm.DmFixture._latest_write_age_sec(_Engine())
        self.assertIsNotNone(age)
        self.assertTrue(85 <= age <= 95, f"按 naive UTC 应该是 90 秒上下，实际 {age}")
        aware = moment.replace(tzinfo=timezone.utc)
        with mock.patch.object(test_dm, "Session", lambda _e: _SessionContext(aware)):
            self.assertTrue(85 <= test_dm.DmFixture._latest_write_age_sec(_Engine()) <= 95,
                            "读到 aware 值时也必须归到同一个 UTC 口径")

    def test_empty_table_reads_as_none_not_as_huge_age(self):
        with mock.patch.object(test_dm, "Session", lambda _e: _SessionContext(None)):
            self.assertIsNone(test_dm.DmFixture._latest_write_age_sec(_Engine()))


if __name__ == "__main__":
    unittest.main()
