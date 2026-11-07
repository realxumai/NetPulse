"""`if_change_readiness` 的判据测试。

## 守的是什么

2026-11-07 上一轮把下一步写成「用已有样本算逐台 K 分布」。查完留档发现
**这个提法不成立**，两处都必须有测试钉住，否则下次还会照着旧话再排一次计划：

1. 全网 77 台的 `ifLastChange` 值**从未落盘**（10-16/10-17 波次文件只有耗时统计），
   所以「逐台分布」是 0 台不是 77 台；
2. 就算有列值，**单份离线快照也标不出 K**（`age = K + 距变化时长`，
   一个方程两个未知数），必须每台一次已知时刻的可控事件。

另一组守「不许把推测写成实测」：trap 事件里「拔 A 插 B」的交替实验
会让 down→up 配对跨了别的口，这种时长不是单变量实测，必须单独标出来。

最后一条是**只读边界**：本模块不许出现任何写库路径（没有 `--confirm`）。
"""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from netpulse import if_change_readiness as icr
from netpulse.models import Switch, TaskRun, TrapEvent

NOW = datetime(2026, 11, 7, 3, 0, tzinfo=timezone.utc)


def _series(rows):
    """造一份与 `iflc-*.json` 同形的留档。"""
    return {"rows": rows}


class KObservationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, rows):
        import json
        (self.dir / name).write_text(json.dumps(_series(rows)), encoding="utf-8")

    def test_only_age_after_a_stamp_bump_is_an_observation(self):
        """静止期的 50900 秒不是 K，只有 stamp 前进后的复位值才是。"""
        self._write(icr.SAMPLE_FILES[0], [
            {"at_utc": "t0", "sys_up": 84088218, "if_last_change": 78998216,
             "age_sec": 50900.0},
            {"at_utc": "t1", "sys_up": 84170173, "if_last_change": 84141552,
             "age_sec": 286.2},
            {"at_utc": "t2", "sys_up": 84170373, "if_last_change": 84141552,
             "age_sec": 288.2},   # 冻结期，age 在涨，不参与标定
            {"at_utc": "t3", "sys_up": 84173792, "if_last_change": 84145219,
             "age_sec": 285.7},
        ])
        ages, rows = icr.read_k_observations(self.dir)
        self.assertEqual(rows, 4)
        self.assertEqual(ages, [286.2, 285.7])

    def test_missing_files_yield_no_observations_not_a_guess(self):
        ages, rows = icr.read_k_observations(self.dir)
        self.assertEqual((ages, rows), ([], 0))

    def test_k_bound_is_the_minimum_not_the_median(self):
        """age = K + 检测延迟 ⇒ 观测是 K 的上界，取中位会系统性高估。"""
        self._write(icr.SAMPLE_FILES[1], [
            {"sys_up": 0, "if_last_change": 0, "age_sec": 50900.0},  # 静止基线
            {"sys_up": 1, "if_last_change": 1, "age_sec": 285.3},
            {"sys_up": 2, "if_last_change": 2, "age_sec": 286.5},
            {"sys_up": 3, "if_last_change": 3, "age_sec": 288.1},
            {"sys_up": 4, "if_last_change": 4, "age_sec": 286.9},
        ])
        ages, _ = icr.read_k_observations(self.dir)
        self.assertEqual(ages, [285.3, 286.5, 288.1, 286.9])
        self.assertEqual(icr.if_change.observed_k_upper_bound(ages), 285.3)

    def test_a_stale_snapshot_cannot_be_mistaken_for_a_measurement(self):
        """14 小时静止的口：`age` 只给相对量，标定不出来（换算器那侧的三态）。"""
        out = icr.if_change.decode_if_last_change(8, "78998216", 84088218, NOW)
        self.assertTrue(out.uncalibrated)
        self.assertIsNone(out.changed_at)
        self.assertAlmostEqual(out.raw_age_seconds, 50900.02, places=2)


class CalibratableTests(unittest.TestCase):
    def test_current_model_has_no_column_so_nobody_is_calibratable(self):
        self.assertFalse(icr.column_present_in_model())
        with self.db() as session:
            self.assertEqual(icr.calibratable_switches(session, Path("/nonexistent")),
                             set())

    def test_even_with_a_column_no_event_sample_means_no_calibration(self):
        """「有列值」不等于「能标定」——单份快照标不出 K。"""
        with patch.object(icr, "column_present_in_model", return_value=True):
            with self.db() as session:
                self.assertEqual(
                    icr.calibratable_switches(session, Path("/nonexistent")), set())

    def test_only_the_switch_with_a_known_event_can_be_calibrated(self):
        with tempfile.TemporaryDirectory() as tmp:
            import json
            (Path(tmp) / icr.SAMPLE_FILES[0]).write_text(json.dumps(_series([
                {"sys_up": 1, "if_last_change": 1, "age_sec": 285.3},
                {"sys_up": 2, "if_last_change": 2, "age_sec": 285.7},
            ])), encoding="utf-8")
            with patch.object(icr, "column_present_in_model", return_value=True):
                with self.db() as session:
                    self.assertEqual(
                        icr.calibratable_switches(session, Path(tmp)),
                        {icr.SAMPLE_SWITCH_ID})

    def db(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                               poolclass=StaticPool)
        Switch.__table__.create(engine)
        self.addCleanup(engine.dispose)
        return sessionmaker(bind=engine)()


class _DbCase(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        for table in (Switch.__table__, TaskRun.__table__, TrapEvent.__table__):
            table.create(self.engine)
        self.factory = sessionmaker(bind=self.engine)

    def tearDown(self):
        self.engine.dispose()

    def _event(self, session, seconds, kind, ifindex):
        row = TrapEvent(received_at=NOW + timedelta(seconds=seconds),
                        source_ip="192.127.32.27", switch_id=icr.SAMPLE_SWITCH_ID,
                        event_type=kind, port_ifindex=ifindex, outcome="accepted")
        session.add(row)
        session.flush()
        return row

    def _round(self, session, seconds):
        row = TaskRun(task_name=icr.COLLECT_TASK, switch_id=icr.SAMPLE_SWITCH_ID,
                      status="ok", started_at=NOW + timedelta(seconds=seconds))
        session.add(row)
        session.flush()
        return row


class PairingTests(_DbCase):
    def test_clean_pair_has_no_cross_port_event(self):
        with self.factory() as session:
            self._event(session, 0, "link_down", 8)
            self._event(session, 13, "link_up", 8)
            paired, unmatched, total = icr.pair_down_up(session)
        self.assertEqual(total, 2)
        self.assertEqual(unmatched, 0)
        self.assertEqual(paired, [(13.0, False)])

    def test_a_pair_with_another_port_in_between_is_flagged(self):
        """「拔 A 插 B」交替实验：这对的时长不是单变量实测。"""
        with self.factory() as session:
            self._event(session, 0, "link_down", 9)
            self._event(session, 8, "link_up", 17)
            self._event(session, 30, "link_down", 17)
            self._event(session, 66, "link_up", 9)
            paired, unmatched, _ = icr.pair_down_up(session)
        self.assertEqual(len(paired), 1)
        self.assertTrue(paired[0][1])          # dirty
        self.assertEqual(unmatched, 1)          # if17 的 down 配不上

    def test_different_ifindex_are_never_paired(self):
        with self.factory() as session:
            self._event(session, 0, "link_down", 9)
            self._event(session, 9, "link_up", 17)
            paired, unmatched, _ = icr.pair_down_up(session)
        self.assertEqual(paired, [])
        self.assertEqual(unmatched, 1)

    def test_pair_beyond_the_window_is_not_a_disconnection(self):
        with self.factory() as session:
            self._event(session, 0, "link_down", 8)
            self._event(session, icr.PAIR_MAX_SECONDS + 1, "link_up", 8)
            paired, unmatched, _ = icr.pair_down_up(session)
        self.assertEqual(paired, [])
        self.assertEqual(unmatched, 1)

    def test_orphan_up_and_double_down_are_not_invented_pairs(self):
        with self.factory() as session:
            self._event(session, 0, "link_up", 8)      # 没有前置 down
            self._event(session, 1, "link_down", 8)
            self._event(session, 2, "link_down", 8)    # 覆盖前一个
            paired, unmatched, _ = icr.pair_down_up(session)
        self.assertEqual(paired, [])
        self.assertEqual(unmatched, 2)


class AssessTests(_DbCase):
    def test_short_disconnects_are_all_inside_the_polling_blind_zone(self):
        with self.factory() as session:
            self._round(session, -480)
            self._round(session, -320)
            self._round(session, -160)
            self._round(session, 0)
            for base in (100, 200, 300, 400):
                self._event(session, base, "link_down", 8)
                self._event(session, base + 13, "link_up", 8)
            result = icr.assess(session, Path("/nonexistent"))
        self.assertAlmostEqual(result.poll_gap_median, 160.0, places=3)
        self.assertEqual(result.down_up_pairs, 4)
        self.assertEqual(result.cross_port_pairs, 0)
        self.assertEqual(result.blind_pairs, 4)
        self.assertEqual(result.clean_blind_pairs, 4)
        self.assertFalse(result.column_present_in_model)
        self.assertEqual(result.fleet_calibratable, 0)
        self.assertIsNone(result.k_upper_bound)   # 没留档就不编 K

    def test_notes_carry_the_two_hard_reasons(self):
        with self.factory() as session:
            result = icr.assess(session, Path("/nonexistent"))
        joined = " ".join(result.notes)
        self.assertIn("从未落盘", joined)
        self.assertIn("一个方程两个未知数", joined)
        self.assertIn("覆盖", joined)

    def test_no_poll_rounds_does_not_invent_a_gap(self):
        with self.factory() as session:
            result = icr.assess(session, Path("/nonexistent"))
        self.assertIsNone(result.poll_gap_median)
        self.assertEqual(result.blind_pairs, 0)
        self.assertTrue(any("轮次" in n for n in result.notes))


class ReadOnlyTests(unittest.TestCase):
    """源码级判据：这个模块**不许有写路径**。

    与 `PurgeWiringTests` 同族——「漏接一行不报错、只是永远没效果」是本项目
    反复踩的坑；这里反过来钉「多写一行就不再是只读评估」。
    """

    def setUp(self):
        import ast
        self.source = Path(icr.__file__).read_text(encoding="utf-8")
        # 只判**可执行代码**：docstring 里为了说明「没有 commit()」会写出
        # `commit()` 这个字面量，连文档一起 grep 会自己误报。
        tree = ast.parse(self.source)
        for node in ast.walk(tree):
            body = getattr(node, "body", None)
            if (isinstance(body, list) and body
                    and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                body.pop(0)
        self.code = ast.unparse(tree)

    def test_no_commit_or_add_or_confirm(self):
        for forbidden in ("commit(", ".add(", ".delete(", "--confirm", "update("):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.code)

    def test_assess_is_documented_as_read_only(self):
        self.assertIn("不写库", self.source)


if __name__ == "__main__":
    unittest.main()
