"""钉住 `engine_id`：从配置备份取设备 `local-engineid` 回填 `switches.snmp_engine_id`。

## 这个文件存在的理由

回填这件事**错了是静默的**：`trap_usm.plan_registrations()` 按
`(engineID, securityName)` 注册，值写错一个字符，那台设备的 trap 会以
`usmStatsUnknownUserNames` 被拒，而界面上只显示「没收到」。所以下面每条都对着
一个具体的误读，而不是「测一下能跑」：

- `parse_values()` 的**行首缩进**：第一版把 `^` 锚在顶格，三台老 VRP
  （`192.127.241.21/22/25`，`V100R006C05`）被读成「备份里没有这一行」。
  它们的 engineID 形态（12 字节 `0000…`）与另外 74 台（11 字节 `8000…`）本来就不同，
  死法正好是「反正是少数，大概是那几台不支持」——**这就是这条测试的来源**。
- `latest_backups()` 用 `max(id)` 而不是 `max(created_at)`：与
  `services.store_config_backup()` 的「上一份」口径必须一致，否则
  「checksum 相同不插行」与「哪份是最新」会指向两份不同的行。
- `plan()` 的 `conflict`：`.27` 的值在 10-27 06:04~07:26 之间**真的变过**
  （`…D87450` → `…DE2240`），所以「库里已有不同值」不能默默改掉。
- 存进库的值要能被 `trap_usm.plan_registrations()` **认下来并注册成 device 那条**，
  否则「校验通过」只是自我安慰。

库这一侧用 sqlite（同 `test_trap_events` 那批的形态），**不连达梦**。
"""

import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from netpulse import engine_id, trap_usm
from netpulse.models import AuditLog, ConfigBackup, Switch

NOW = datetime(2026, 11, 7, 3, 0, tzinfo=timezone.utc)

#: `.27` 的实测值。四份备份里有三份是这个。
LIVE_27 = "8000DDED033CC786DE2240"

#: 三台老 VRP（`V100R006C05`）的形态：行首有空格、12 字节、`0000…` 开头。
OLD_VRP_CONFIG = """#
 sysname 241.21|4#1F_LT
#
 snmp-agent
 snmp-agent local-engineid 000007DB7F00000100000FA1
 snmp-agent sys-info version v3
#"""

NORMAL_CONFIG = """#
 sysname 241.12|17#_SBJ_HJ
#
snmp-agent local-engineid 8000DDED033CC786AA8682
 snmp-agent sys-info version v3
#"""


class ParseTests(unittest.TestCase):
    def test_finds_line_with_leading_space(self):
        """老 VRP 的行首有缩进。读不到就会被当成「这几台没有 engineID」。"""
        self.assertEqual(engine_id.parse_values(OLD_VRP_CONFIG),
                         ["000007DB7F00000100000FA1"])

    def test_finds_line_without_leading_space(self):
        self.assertEqual(engine_id.parse_values(NORMAL_CONFIG),
                         ["8000DDED033CC786AA8682"])

    def test_no_line_returns_empty(self):
        self.assertEqual(engine_id.parse_values("#\n sysname x\n#"), [])

    def test_none_content_returns_empty(self):
        """`content` 是 TEXT 且允许 NULL；别让 `None` 抛出去。"""
        self.assertEqual(engine_id.parse_values(None), [])

    def test_two_different_values_are_both_returned(self):
        """同一份配置里两个不同值 = 自相矛盾，调用方必须能看见、并且跳过。"""
        text = NORMAL_CONFIG + "\n snmp-agent local-engineid 8000DDED033CC786000000\n"
        self.assertEqual(len(engine_id.parse_values(text)), 2)

    def test_same_value_twice_is_one(self):
        """重复同一行不算冲突——VRP 里同一行出现两次仍是一个值。"""
        text = NORMAL_CONFIG + "\n snmp-agent local-engineid 8000DDED033CC786AA8682\n"
        self.assertEqual(engine_id.parse_values(text), ["8000DDED033CC786AA8682"])

    def test_uppercases(self):
        self.assertEqual(engine_id.parse_values(" snmp-agent local-engineid 8000aaBBcc\n"),
                         ["8000AABBCC"])

    def test_ignores_commented_or_partial_like_lines(self):
        """`undo snmp-agent local-engineid`、`#snmp-agent …` 都不该被当成值。"""
        for text in (" undo snmp-agent local-engineid 8000AABBCCDD\n",
                     "#snmp-agent local-engineid 8000AABBCCDD\n",
                     " snmp-agent local-engineid 8000AABBCCDD extra\n"):
            self.assertEqual(engine_id.parse_values(text), [], text)


class ValidateTests(unittest.TestCase):
    def test_accepts_live_value(self):
        self.assertEqual(engine_id.validate(LIVE_27), LIVE_27)

    def test_accepts_old_vrp_12_byte_value(self):
        self.assertEqual(engine_id.validate("000007DB7F00000100000FA1"),
                         "000007DB7F00000100000FA1")

    def test_strips_0x_and_separators(self):
        """`display` 输出与人工抄录各有写法，归一化交给 `trap_usm` 那一份。"""
        self.assertEqual(engine_id.validate("0x80:00:dd:ed:03:3c:c7:86:de:22:40"),
                         LIVE_27)

    def test_rejects_odd_length(self):
        with self.assertRaises(ValueError):
            engine_id.validate("8000DDED033CC786DE224")

    def test_rejects_non_hex(self):
        with self.assertRaises(ValueError):
            engine_id.validate("8000DDED033CC786DE22ZZ")

    def test_rejects_too_short(self):
        """RFC 3411 §5 下限 5 字节。短于此不可能是设备发出来的。"""
        with self.assertRaises(ValueError):
            engine_id.validate("8000DD")

    def test_rejects_too_long(self):
        with self.assertRaises(ValueError):
            engine_id.validate("80" * 40)

    def test_rejects_pysnmp_local_eid(self):
        """填成接收端自己的 EID = 把所有设备指到同一条注册上，且不报错。"""
        with self.assertRaises(ValueError):
            engine_id.validate("80004FB8056C6F63616C")


class _DbCase(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        for table in (Switch.__table__, ConfigBackup.__table__, AuditLog.__table__):
            table.create(self.engine)
        self.factory = sessionmaker(bind=self.engine)

    def tearDown(self):
        self.engine.dispose()

    def _switch(self, session, sid, name="sw", ip=None, engine=None):
        row = Switch(id=sid, name=name, ip_address=ip or f"10.0.0.{sid}",
                     snmp_engine_id=engine, is_active=True)
        session.add(row)
        session.flush()
        return row

    def _backup(self, session, sid, content, *, minutes_ago=0, bid=None):
        row = ConfigBackup(switch_id=sid, content=content, size_bytes=len(content),
                           checksum=f"c{sid}-{minutes_ago}",
                           created_at=NOW - timedelta(minutes=minutes_ago))
        if bid is not None:
            row.id = bid
        session.add(row)
        session.flush()
        return row


class LatestBackupTests(_DbCase):
    def test_picks_highest_id_not_latest_timestamp(self):
        """口径必须与 `store_config_backup()` 一致（它按 `id.desc()` 取上一份）。

        这里让**时间顺序与 id 顺序相反**：新值在 id 大但时间早的那一份上。
        如果按 `created_at` 取最新，会读到旧值——而两条路径指向不同行这件事
        在单表上看不出来，只有把两种排序都摆出来才测得到。
        """
        with self.factory() as session:
            self._switch(session, 1)
            self._backup(session, 1, NORMAL_CONFIG, minutes_ago=0, bid=10)
            self._backup(session, 1, OLD_VRP_CONFIG, minutes_ago=60, bid=11)
            session.commit()
            latest = engine_id.latest_backups(session)
            self.assertEqual(latest[1].id, 11)
            self.assertIn("000007DB7F00000100000FA1", latest[1].content)


class CollectTests(_DbCase):
    def test_missing_backup_is_a_skip_with_reason(self):
        with self.factory() as session:
            self._switch(session, 1, "nobackup")
            session.commit()
            candidates, skips = engine_id.collect(session)
            self.assertEqual(candidates, [])
            self.assertEqual(skips[0].reason, engine_id.SKIP_NO_BACKUP)

    def test_backup_without_line_is_a_skip_with_reason(self):
        with self.factory() as session:
            self._switch(session, 1)
            self._backup(session, 1, "#\n sysname x\n#")
            session.commit()
            candidates, skips = engine_id.collect(session)
            self.assertEqual(candidates, [])
            self.assertEqual(skips[0].reason, engine_id.SKIP_NO_ENGINE_ID_LINE)

    def test_conflicting_lines_are_a_skip_not_a_guess(self):
        with self.factory() as session:
            self._switch(session, 1)
            self._backup(session, 1, NORMAL_CONFIG
                         + "\n snmp-agent local-engineid 8000DDED033CC786000000\n")
            session.commit()
            candidates, skips = engine_id.collect(session)
            self.assertEqual(candidates, [])
            self.assertEqual(skips[0].reason, engine_id.SKIP_CONFLICTING_LINES)

    def test_pysnmp_value_is_a_skip_not_written(self):
        with self.factory() as session:
            self._switch(session, 1)
            self._backup(session, 1, " snmp-agent local-engineid 80004FB8056C6F63616C\n")
            session.commit()
            candidates, skips = engine_id.collect(session)
            self.assertEqual(candidates, [])
            self.assertEqual(skips[0].reason, engine_id.SKIP_BAD_ENGINE_ID)

    def test_carries_backup_time_so_the_operator_can_judge_age(self):
        """备份是三周前的，界面/日志必须能把「几时的备份」摆出来。

        sqlite 不保留 `timestamptz` 的时区，所以这里只比墙上时间；达梦那侧
        由 `install_utc_time()` 保证写进去的就是 UTC，不在这一层测。
        """
        with self.factory() as session:
            self._switch(session, 1)
            self._backup(session, 1, NORMAL_CONFIG, minutes_ago=90)
            session.commit()
            candidates, _ = engine_id.collect(session)
            expected = (NOW - timedelta(minutes=90)).replace(tzinfo=None)
            self.assertEqual(candidates[0].backup_at.replace(tzinfo=None), expected)

    def test_switch_ids_filter(self):
        with self.factory() as session:
            self._switch(session, 1)
            self._switch(session, 2, "b")
            self._backup(session, 1, NORMAL_CONFIG)
            self._backup(session, 2, OLD_VRP_CONFIG)
            session.commit()
            candidates, _ = engine_id.collect(session, switch_ids=[2])
            self.assertEqual([c.switch_id for c in candidates], [2])


class PlanTests(_DbCase):
    def _one(self, session, *, engine=None, content=NORMAL_CONFIG):
        self._switch(session, 1, engine=engine)
        self._backup(session, 1, content)
        session.commit()

    def test_empty_column_is_fill(self):
        with self.factory() as session:
            self._one(session)
            result = engine_id.plan(session)
            self.assertEqual(result.changes[0].action, engine_id.ACTION_FILL)
            self.assertEqual(len(result.writes), 1)

    def test_same_value_is_noop_and_not_written(self):
        with self.factory() as session:
            self._one(session, engine="8000DDED033CC786AA8682")
            result = engine_id.plan(session)
            self.assertEqual(result.changes[0].action, engine_id.ACTION_NOOP)
            self.assertEqual(result.writes, [])

    def test_different_existing_value_is_conflict_and_untouched(self):
        """`.27` 的值真的变过。默认只报冲突，**不许默默改掉**。"""
        with self.factory() as session:
            self._one(session, engine="8000DDED033CC786D87450")
            result = engine_id.plan(session)
            self.assertEqual(result.changes[0].action, engine_id.ACTION_CONFLICT)
            self.assertEqual(result.writes, [])
            self.assertEqual(result.changes[0].before, "8000DDED033CC786D87450")

    def test_overwrite_flag_turns_conflict_into_write(self):
        with self.factory() as session:
            self._one(session, engine="8000DDED033CC786D87450")
            result = engine_id.plan(session, overwrite=True)
            self.assertEqual(result.changes[0].action, engine_id.ACTION_OVERWRITE)
            self.assertEqual(len(result.writes), 1)

    def test_case_difference_is_not_a_conflict(self):
        """库里存小写也算同一个值——`normalize_engine_id` 是同一个判据。"""
        with self.factory() as session:
            self._one(session, engine="8000dded033cc786aa8682")
            result = engine_id.plan(session)
            self.assertEqual(result.changes[0].action, engine_id.ACTION_NOOP)

    def test_plan_does_not_write(self):
        """预演必须**真的**不写：这是默认路径，天天被跑。"""
        with self.factory() as session:
            self._one(session)
            engine_id.plan(session)
            session.rollback()
            self.assertIsNone(session.get(Switch, 1).snmp_engine_id)


class ApplyPlanTests(_DbCase):
    def test_writes_only_fill_and_overwrite(self):
        with self.factory() as session:
            self._switch(session, 1, "fill")
            self._switch(session, 2, "noop", engine="8000DDED033CC786AA8682")
            self._switch(session, 3, "conflict", engine="8000DDED033CC786D87450")
            for sid in (1, 2, 3):
                self._backup(session, sid, NORMAL_CONFIG)
            session.commit()

            result = engine_id.plan(session)
            written = engine_id.apply_plan(session, result, operator="tester", now=NOW)

            self.assertEqual(written, 1)
            self.assertEqual(session.get(Switch, 1).snmp_engine_id, "8000DDED033CC786AA8682")
            self.assertEqual(session.get(Switch, 2).snmp_engine_id, "8000DDED033CC786AA8682")
            self.assertEqual(session.get(Switch, 3).snmp_engine_id, "8000DDED033CC786D87450")

    def test_writes_one_audit_row_per_written_switch(self):
        """值是从哪份备份来的，事后必须查得到——否则这 76 行只是一次无声的修改。"""
        with self.factory() as session:
            self._switch(session, 1)
            self._backup(session, 1, NORMAL_CONFIG, minutes_ago=30)
            session.commit()

            engine_id.apply_plan(session, engine_id.plan(session), operator="tester", now=NOW)

            rows = session.query(AuditLog).all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].action, "engine_id_backfill")
            self.assertEqual(rows[0].target_id, "1")
            self.assertIn("config_backup", rows[0].detail)
            self.assertIn("8000DDED033CC786AA8682", rows[0].detail)


class DescribeTests(_DbCase):
    def test_counts_each_action_separately(self):
        """四个动作分别计数，不折成一个 `ok`——「冲突几台」是这次要看的数。"""
        with self.factory() as session:
            self._switch(session, 1)
            self._switch(session, 2, "b", engine="8000DDED033CC786AA8682")
            self._switch(session, 3, "c", engine="8000DDED033CC786D87450")
            self._switch(session, 4, "d")
            for sid in (1, 2, 3):
                self._backup(session, sid, NORMAL_CONFIG)
            session.commit()

            summary = engine_id.describe(engine_id.plan(session))
            self.assertEqual(summary["counts"], {"fill": 1, "noop": 1, "conflict": 1})
            self.assertEqual(summary["skipped"], 1)
            self.assertEqual(summary["skip_reasons"], {engine_id.SKIP_NO_BACKUP: 1})


class RegistrationWiringTests(unittest.TestCase):
    """存进库的值必须**真的**被 USM 注册成 `device` 那条。

    「校验通过」不等于「能用」：`plan_registrations()` 自己还会跳一次
    （`missing_engine_id` / `bad_engine_id`）。这一条把两段接在一起，
    免得回填了 76 行、注册数还是 0，而两边各自的单测全绿。
    """

    def _row(self, engine):
        return {
            "switch_id": 1, "snmp_version": "v3", "snmp_v3_user": "u1",
            "snmp_auth_protocol": "SHA", "auth_key": "authpass123",
            "snmp_priv_protocol": "DES", "priv_key": "privpass123",
            "snmp_engine_id": engine,
        }

    def test_backfilled_value_produces_a_device_registration(self):
        for raw in (LIVE_27, "000007DB7F00000100000FA1"):
            with self.subTest(raw=raw):
                value = engine_id.validate(raw)
                registrations, skips = trap_usm.plan_registrations([self._row(value)])
                self.assertEqual(skips, [])
                device = [r for r in registrations if r.scope == trap_usm.SCOPE_DEVICE]
                self.assertEqual(len(device), 1)
                self.assertEqual(device[0].engine_id_hex, value.upper())

    def test_pysnmp_eid_is_stopped_by_validate(self):
        """接收端自己的 EID 必须在校验这一步就拦掉。

        这是**唯一**拦得住它的地方：`plan_registrations()` 不知道接收端自己的 engineID
        （`SCOPE_LOCAL` 那条是空的，EID 要到 `register_all` 才由 `SnmpEngine` 给出），
        所以它只查 `missing` / `bad`，**不会**发现设备那条和本地那条撞了索引。
        结论：以后凡是往 `snmp_engine_id` 写值的路径，都必须先过 `engine_id.validate()`。
        """
        with self.assertRaises(ValueError):
            engine_id.validate("80004FB8056C6F63616C")


if __name__ == "__main__":
    unittest.main()
