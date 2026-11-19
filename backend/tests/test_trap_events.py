"""钉住 `trap_events`：哪些结局进表、字段怎么摊、缓冲怎么刷、查得到什么。

## 为什么这一层必须有测试

界面「最近收到了什么」的判据是**库里的行**。这一层错了，页面会把
「收到了但被抑制」显示成「什么都没有」——与 §15.10.1.4 那四轮误判同一个形状，
只是错的地方从接收端挪到了落库端。所以下面每条都对着一个具体的误读：

- `should_persist()`：`ignored_type` 落进来，一次 VTY 登录就能把现场事件冲掉；
- `build_row()`：字段漏一个，页面上那一列就永远空着，而空着看起来像「设备没给」；
- `EventBuffer.requeue()`：写失败不还回去，那一批事件就永久消失且没人知道；
- `query()`：`total` 用 `len(items)` 算，翻页会少一半；
- 时间：aware 直接写进去，界面上每条都差 8 小时。

库这一侧用 sqlite（同 `test_dup_reconcile` 那批的形态）。
**不连达梦**：本文件测的是判据与 SQL 形状，不是达梦方言。
"""

import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from netpulse import trap_events, trap_throttle as tt
from netpulse.models import TrapEvent
from netpulse.trap_listener import Normalized


def _normalized(**overrides):
    base = dict(
        ok=True,
        trap_oid=tt.LINK_DOWN,
        ifindex=8,
        if_descr="GigabitEthernet0/0/2",
        if_admin_status=1,
        if_oper_status=2,
        sys_uptime=123456789,
    )
    base.update(overrides)
    return Normalized(**base)


def _row(**overrides):
    args = dict(
        received_at=datetime(2026, 11, 6, 6, 42, 11, tzinfo=timezone.utc),
        source_ip="192.127.241.27",
        outcome=tt.ACCEPTED,
        normalized=_normalized(),
        switch_id=3172,
        detail="",
        security_name="u1",
        engine_id="8000DDED033CC786DE2240",
        msg_id=8123,
    )
    args.update(overrides)
    return trap_events.build_row(**args)


class PersistencePolicyTests(unittest.TestCase):
    """`ignored_type` 不落行，其余全落——**这一条决定了页面会不会被登录事件刷满**。"""

    def test_ignored_type_is_not_persisted(self):
        self.assertFalse(trap_events.should_persist(tt.IGNORED_TYPE))
        self.assertIsNone(_row(outcome=tt.IGNORED_TYPE))

    def test_link_events_are_persisted(self):
        self.assertTrue(trap_events.should_persist(tt.ACCEPTED))

    def test_fault_outcomes_are_persisted(self):
        """`undecoded` / `ifindex_mismatch` 是**故障证据**，比事件本身更值得留。"""
        for outcome in (tt.UNDECODED, tt.IFINDEX_MISMATCH, tt.MISCONFIGURED_MIBS):
            with self.subTest(outcome=outcome):
                self.assertTrue(trap_events.should_persist(outcome))

    def test_suppressed_outcomes_are_persisted(self):
        """抑制不是丢弃：库里有行、界面默认折叠，才能回答「收到了但被我挡了」。"""
        for outcome in trap_events.SUPPRESSED_OUTCOMES:
            with self.subTest(outcome=outcome):
                self.assertTrue(trap_events.should_persist(outcome))

    def test_unknown_outcome_is_persisted(self):
        """没见过的结局照留。**宁可多留一行，不要静默丢**。"""
        self.assertTrue(trap_events.should_persist("something_new"))

    def test_repeated_fault_suppression_does_not_write_a_row(self):
        """设备每 10 分钟重发同一条告警 ⇒ **计数留、行不留**。

        241.21 的光功率告警从 08:08 到 10:27 发了 15 条同因告警。按「抑制也落行」
        的规矩写进去，一天就是一个实体 144 行**内容完全相同**的记录；而「它还在报」
        由 30 分钟后的下一行 `accepted` 表达。**计数一条不丢**（`ignored_type` 之外
        的唯一一处例外，所以必须有这条反向用例守着：链路事件的抑制照旧落行）。
        """
        fault = _normalized(trap_oid=tt.HW_ENTITY_INVALID, ifindex=None, if_descr=None)
        self.assertIsNone(_row(outcome=tt.SUPPRESSED_DEBOUNCE, normalized=fault))
        self.assertIsNotNone(_row(outcome=tt.SUPPRESSED_DEBOUNCE))


class EventTypeTests(unittest.TestCase):
    def test_whitelisted_oids_map_to_names(self):
        self.assertEqual(trap_events.event_type_of(tt.LINK_DOWN), "link_down")
        self.assertEqual(trap_events.event_type_of(tt.LINK_UP), "link_up")

    def test_other_oid_is_other(self):
        self.assertEqual(trap_events.event_type_of("1.3.6.1.4.1.2011.5.25.207.2.2"), "other")

    def test_entity_fault_oids_have_their_own_types(self):
        """故障类不是 `other`：界面要能一眼分出「链路变了」与「设备坏了」。"""
        self.assertEqual(trap_events.event_type_of(tt.HW_ENTITY_INVALID), "entity_fault")
        self.assertEqual(trap_events.event_type_of(tt.HW_ENTITY_RESUME), "entity_resume")

    def test_whitespace_around_oid_is_stripped_like_classify_trap(self):
        """§30.26：`classify_trap()` 会 strip，本函数原来不会。

        带空白的 OID ⇒ `decide()` 判 `entity_fault`、这里给 `other`，
        `should_persist()` 于是按 other 分支照旧落行，30 分钟内的重发会刷屏。
        同一条 OID 在两处必须得到同一个类型。
        """
        for oid in (tt.HW_ENTITY_INVALID, tt.LINK_DOWN):
            with self.subTest(oid=oid):
                padded = "  " + oid + "  "
                self.assertEqual(trap_events.event_type_of(padded),
                                 tt.classify_trap(padded))
                self.assertEqual(trap_events.event_type_of(padded),
                                 trap_events.event_type_of(oid))
        self.assertIsNone(trap_events.event_type_of("   "))


class FaultRowTests(unittest.TestCase):
    """故障事件的 `reason` 列必须存**设备原文**，不是类型串。

    同一条 OID（`129.2.1.9` = `hwEntityInvalid`）承载光功率、温度、电源等多种告警，
    只有 `hwBaseTrapReasonDescr` 说得出是哪一种。存 `entity_fault` 等于把事实换成标签。
    """

    def _fault(self, **overrides):
        base = dict(
            trap_oid=tt.HW_ENTITY_INVALID,
            ifindex=None,
            if_descr=None,
            if_admin_status=None,
            if_oper_status=None,
            entity_name="GigabitEthernet0/0/2",
            reason_descr="Optical module exception, RX power too low.",
            probable_cause=67697,
        )
        base.update(overrides)
        return _normalized(**base)

    def test_reason_is_device_text_not_a_type_label(self):
        row = _row(outcome=tt.ACCEPTED, normalized=self._fault(), detail="entity_fault")
        self.assertEqual(row["event_type"], "entity_fault")
        self.assertIn("Optical module exception", row["reason"])
        self.assertIn("67697", row["reason"])
        self.assertNotEqual(row["reason"], "entity_fault")

    def test_port_name_comes_from_ent_physical_name(self):
        """故障报文的实体名在 `entPhysicalName` 里（不是 `ifDescr`），要能落到 `port_name`。"""
        row = _row(outcome=tt.ACCEPTED, normalized=self._fault(), detail="entity_fault")
        self.assertEqual(row["port_name"], "GigabitEthernet0/0/2")

    def test_ledger_fallback_still_wins_when_device_gives_nothing(self):
        """设备一个名字都没给时才用台账补名；**设备说了就不许盖**（反向用例）。"""
        bare = self._fault(entity_name=None, reason_descr=None, probable_cause=None)
        row = _row(outcome=tt.ACCEPTED, normalized=bare, detail="entity_fault",
                   port_name_fallback="台账名")
        self.assertEqual(row["port_name"], "台账名")

        named = _row(outcome=tt.ACCEPTED, normalized=self._fault(), detail="entity_fault",
                     port_name_fallback="台账名")
        self.assertEqual(named["port_name"], "GigabitEthernet0/0/2")

    def test_long_device_reason_is_clipped(self):
        """达梦超长是整条命令报错，而这里是批量写——截断必须在写入前。"""
        long_text = "原因" * 400
        row = _row(outcome=tt.ACCEPTED,
                   normalized=self._fault(reason_descr=long_text), detail="entity_fault")
        self.assertEqual(len(row["reason"]), 255)

    def test_missing_oid_is_none(self):
        """NULL 与 `other` 不同：前者是「没解开」，后者是「解开了但不是链路」。"""
        self.assertIsNone(trap_events.event_type_of(None))
        self.assertIsNone(trap_events.event_type_of(""))


class BuildRowTests(unittest.TestCase):
    def test_all_fields_are_mapped(self):
        row = _row()
        self.assertEqual(row["source_ip"], "192.127.241.27")
        self.assertEqual(row["switch_id"], 3172)
        self.assertEqual(row["trap_oid"], tt.LINK_DOWN)
        self.assertEqual(row["event_type"], "link_down")
        self.assertEqual(row["port_ifindex"], 8)
        self.assertEqual(row["port_name"], "GigabitEthernet0/0/2")
        self.assertEqual(row["admin_status"], 1)
        self.assertEqual(row["oper_status"], 2)
        self.assertEqual(row["outcome"], tt.ACCEPTED)
        self.assertEqual(row["security_name"], "u1")
        self.assertEqual(row["engine_id"], "8000DDED033CC786DE2240")
        self.assertEqual(row["msg_id"], 8123)
        self.assertEqual(row["sys_uptime_ticks"], 123456789)

    def test_aware_time_becomes_naive_utc(self):
        """库列不带时区。`+08:00` 直接写进去，界面上每条都会差 8 小时。"""
        aware = datetime(2026, 11, 6, 14, 42, 11, tzinfo=timezone(timedelta(hours=8)))
        row = _row(received_at=aware)
        self.assertIsNone(row["received_at"].tzinfo)
        self.assertEqual(row["received_at"], datetime(2026, 11, 6, 6, 42, 11))

    def test_missing_normalized_keeps_the_row(self):
        """`undecoded` 时没有归一结果，但**这一行必须留**——它就是故障证据。"""
        row = _row(outcome=tt.UNDECODED, normalized=None, detail="缺少 snmpTrapOID.0")
        self.assertIsNotNone(row)
        self.assertIsNone(row["trap_oid"])
        self.assertIsNone(row["event_type"])
        self.assertIsNone(row["port_ifindex"])
        self.assertEqual(row["reason"], "缺少 snmpTrapOID.0")

    def test_long_strings_are_clipped(self):
        """达梦超长是**整条命令报错**，而这里是批量写——一条超长会带走同批的 49 条。"""
        row = _row(normalized=_normalized(if_descr="X" * 300), detail="Y" * 400)
        self.assertEqual(len(row["port_name"]), 192)
        self.assertEqual(len(row["reason"]), 255)

    def test_reason_falls_back_to_normalized_detail(self):
        """归一失败时原因在 `normalized.detail` 里（如 `ifindex_mismatch` 的具体值）。"""
        normalized = Normalized(False, tt.IFINDEX_MISMATCH, "后缀 9 != 值 8")
        row = _row(outcome=tt.IFINDEX_MISMATCH, normalized=normalized, detail="")
        self.assertEqual(row["reason"], "后缀 9 != 值 8")


class PortNameTests(unittest.TestCase):
    """`port_name` 的两个来源（V7 §30.22）。

    241.21（`V100R006C05`）的链路 trap **不发 `ifDescr`**，事件表里 `port_name`
    一直是 null，界面上只能显示「端口 —（5）」。修法是按 `(switch_id, ifIndex)`
    从端口台账反查补空——所以这里要钉住三件事：**缺了就补、有就不盖、补的也截断**。
    """

    def test_falls_back_when_device_omits_if_descr(self):
        row = _row(normalized=_normalized(if_descr=None),
                   port_name_fallback="Ethernet0/0/1")
        self.assertEqual(row["port_name"], "Ethernet0/0/1")
        # ifIndex 是设备的原话，**不许**因为补名而丢掉它（页面要显示「名字（5）」）。
        self.assertEqual(row["port_ifindex"], 8)

    def test_empty_string_counts_as_missing(self):
        """有的固件不发该 varbind，有的发一个空串——两种都是「没给名字」。"""
        row = _row(normalized=_normalized(if_descr=""),
                   port_name_fallback="Ethernet0/0/1")
        self.assertEqual(row["port_name"], "Ethernet0/0/1")

    def test_device_name_wins_over_ledger(self):
        """设备说的是事实、台账是采集快照。**补名只补空**，永不覆盖设备。"""
        row = _row(normalized=_normalized(if_descr="Eth-Trunk1"),
                   port_name_fallback="GigabitEthernet0/0/9")
        self.assertEqual(row["port_name"], "Eth-Trunk1")

    def test_no_fallback_and_no_if_descr_stays_null(self):
        """补不出来就是 null，**不许编**：页面上「—」比一个错名字安全。"""
        row = _row(normalized=_normalized(if_descr=None))
        self.assertIsNone(row["port_name"])

    def test_fallback_is_clipped_too(self):
        row = _row(normalized=_normalized(if_descr=None),
                   port_name_fallback="E" * 300)
        self.assertEqual(len(row["port_name"]), 192)


class EventBufferTests(unittest.TestCase):
    def test_drain_keeps_arrival_order(self):
        buffer = trap_events.EventBuffer()
        for index in range(3):
            buffer.add({"i": index})
        self.assertEqual([item["i"] for item in buffer.drain(3)], [0, 1, 2])
        self.assertEqual(buffer.pending(), 0)

    def test_full_buffer_drops_new_and_counts(self):
        """满了丢**新的**并计数——静默丢是最坏的形状，所以 `dropped` 必须可见。"""
        buffer = trap_events.EventBuffer(limit=2)
        self.assertTrue(buffer.add({"i": 1}))
        self.assertTrue(buffer.add({"i": 2}))
        self.assertFalse(buffer.add({"i": 3}))
        self.assertEqual(buffer.stats()["dropped"], 1)
        self.assertEqual(buffer.pending(), 2)

    def test_none_is_ignored_without_counting_as_dropped(self):
        """调用方不必先判 `should_persist`；`None` 不是「丢包」。"""
        buffer = trap_events.EventBuffer()
        self.assertFalse(buffer.add(None))
        self.assertEqual(buffer.stats()["dropped"], 0)
        self.assertEqual(buffer.pending(), 0)

    def test_requeue_puts_the_failed_batch_back_in_front(self):
        buffer = trap_events.EventBuffer()
        for index in range(3):
            buffer.add({"i": index})
        batch = buffer.drain(2)
        buffer.add({"i": 9})
        buffer.requeue(batch)
        # 失败的这一批回到**队首**（先失败的先重试），9 是失败之后再进来的，排在后面。
        self.assertEqual([item["i"] for item in buffer.drain(4)], [0, 1, 2, 9])

    def test_requeue_over_limit_drops_the_newest(self):
        buffer = trap_events.EventBuffer(limit=2)
        buffer.add({"i": 1})
        buffer.requeue([{"i": 0}, {"i": 2}])
        self.assertEqual(buffer.pending(), 2)
        self.assertEqual(buffer.stats()["dropped"], 1)


class FlushTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        TrapEvent.__table__.create(self.engine)
        self.factory = sessionmaker(bind=self.engine)

    def tearDown(self):
        self.engine.dispose()

    def _count(self):
        with self.factory() as session:
            return session.query(TrapEvent).count()

    def test_flush_writes_the_batch_and_marks(self):
        buffer = trap_events.EventBuffer()
        buffer.add(_row())
        buffer.add(_row(normalized=_normalized(trap_oid=tt.LINK_UP, if_oper_status=1)))
        self.assertEqual(trap_events.flush_once(buffer, self.factory), 2)
        self.assertEqual(self._count(), 2)
        self.assertEqual(buffer.pending(), 0)
        self.assertEqual(buffer.stats()["written"], 2)

    def test_flush_returns_zero_on_empty_buffer(self):
        buffer = trap_events.EventBuffer()
        self.assertEqual(trap_events.flush_once(buffer, self.factory), 0)

    def test_flush_failure_keeps_the_rows_and_does_not_raise(self):
        """写库失败**不许掀掉接收端**：一批 3 条要原样还回缓冲，并留下失败读数。"""
        buffer = trap_events.EventBuffer()
        for _ in range(3):
            buffer.add(_row())

        def broken():
            raise RuntimeError("库不可用")

        self.assertEqual(trap_events.flush_once(buffer, broken), 0)
        self.assertEqual(buffer.pending(), 3)
        stats = buffer.stats()
        self.assertEqual(stats["failed_batches"], 1)
        self.assertIn("库不可用", stats["last_error"])
        self.assertEqual(self._count(), 0)


class QueryTests(unittest.TestCase):
    """列表接口的三条口径：默认折叠抑制、`total` 是全集、排序稳定。"""

    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        TrapEvent.__table__.create(self.engine)
        self.factory = sessionmaker(bind=self.engine)
        base = datetime(2026, 11, 6, 6, 0, 0)
        with self.factory() as session:
            for index in range(5):
                session.add(TrapEvent(**_row(received_at=base + timedelta(minutes=index))))
            session.add(TrapEvent(**_row(
                outcome=tt.SUPPRESSED_DEBOUNCE, received_at=base + timedelta(minutes=10))))
            session.commit()

    def tearDown(self):
        self.engine.dispose()

    def test_suppressed_rows_are_hidden_by_default(self):
        with self.factory() as session:
            rows, total = trap_events.query(session)
        self.assertEqual(total, 5)
        self.assertNotIn(tt.SUPPRESSED_DEBOUNCE, [row.outcome for row in rows])

    def test_include_suppressed_shows_them(self):
        with self.factory() as session:
            rows, total = trap_events.query(session, include_suppressed=True)
        self.assertEqual(total, 6)
        self.assertIn(tt.SUPPRESSED_DEBOUNCE, [row.outcome for row in rows])

    def test_total_is_the_whole_result_not_the_page(self):
        """用 `len(items)` 当总数，翻页会少一半——台账 2026-10-27 踩过同一个坑。"""
        with self.factory() as session:
            rows, total = trap_events.query(session, limit=2)
        self.assertEqual(len(rows), 2)
        self.assertEqual(total, 5)

    def test_newest_first(self):
        with self.factory() as session:
            rows, _ = trap_events.query(session, limit=3)
        self.assertGreater(rows[0].received_at, rows[-1].received_at)

    def test_filter_by_port_and_type(self):
        with self.factory() as session:
            _, total = trap_events.query(session, port_ifindex=8, event_type="link_down")
            self.assertEqual(total, 5)
            _, none = trap_events.query(session, port_ifindex=99)
            self.assertEqual(none, 0)

    def test_count_by_outcome(self):
        with self.factory() as session:
            counts = trap_events.count_by_outcome(session)
        self.assertEqual(counts[tt.ACCEPTED], 5)
        self.assertEqual(counts[tt.SUPPRESSED_DEBOUNCE], 1)


class ListenerFlushWiringTests(unittest.TestCase):
    """`TrapListener.flush_events()` 的三条纪律。

    **不建 snmpEngine、不起 socket**：这个类测的是「缓冲到库」那一段接线，
    摆好属性直接调即可。真收发在 `test_trap_receive_path.py` 里，两件事分开。
    """

    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        TrapEvent.__table__.create(self.engine)
        self.factory = sessionmaker(bind=self.engine)

    def tearDown(self):
        self.engine.dispose()

    def _count(self):
        with self.factory() as session:
            return session.query(TrapEvent).count()

    def _listener(self, factory):
        from netpulse.trap_listener import TrapListener

        listener = TrapListener.__new__(TrapListener)
        listener.events = trap_events.EventBuffer()
        listener.session_factory = factory
        listener._flushing = False
        return listener

    def test_without_session_factory_it_only_buffers(self):
        """没给工厂时只进缓冲。`pending` 会一直涨，`stats()` 里看得见——不许静默丢。"""
        import asyncio

        listener = self._listener(None)
        listener.events.add(_row())
        self.assertEqual(asyncio.run(listener.flush_events()), 0)
        self.assertEqual(listener.events.pending(), 1)

    def test_flush_events_drains_every_batch(self):
        import asyncio

        listener = self._listener(self.factory)
        for _ in range(3):
            listener.events.add(_row())
        self.assertEqual(asyncio.run(listener.flush_events()), 3)
        self.assertEqual(self._count(), 3)
        self.assertEqual(listener.events.pending(), 0)

    def test_in_flight_guard_skips_the_tick(self):
        """上一次没写完就跳过——库慢时不该并行开写把连接池吃光。"""
        import asyncio

        listener = self._listener(self.factory)
        listener.events.add(_row())
        listener._flushing = True
        self.assertEqual(asyncio.run(listener.flush_events()), 0)
        self.assertEqual(listener.events.pending(), 1)


class PurgeTests(unittest.TestCase):
    def test_purge_removes_only_older_rows(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        TrapEvent.__table__.create(engine)
        factory = sessionmaker(bind=engine)
        old = datetime(2026, 1, 1, 0, 0, 0)
        new = datetime(2026, 11, 6, 0, 0, 0)
        with factory() as session:
            session.add(TrapEvent(**_row(received_at=old)))
            session.add(TrapEvent(**_row(received_at=new)))
            session.commit()
            removed = trap_events.purge_before(session, datetime(2026, 6, 1))
            session.commit()
            remaining = session.query(TrapEvent).count()
        self.assertEqual(removed, 1)
        self.assertEqual(remaining, 1)
        engine.dispose()


class PurgeWiringTests(unittest.TestCase):
    """90 天清理**必须真的被维护任务调用**，不能只存在于模块里。

    ## 为什么单独立一组

    `purge_before()` 初版就写好了、单测也绿，但**生产零调用点**——
    与「`beat_schedule()` 从来没被调用」是同一个形状：函数存在、测试通过、
    线上不生效，而且一行错都不报（表只是慢慢变长）。
    所以本组钉两件事：① `run_purge()` 自己会落 `task_runs`（0 行删除也落）；
    ② `status_maintenance` 的任务体里**真的有这个调用**。
    """

    def setUp(self):
        from netpulse.models import TaskRun

        self.TaskRun = TaskRun
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        TrapEvent.__table__.create(self.engine)
        TaskRun.__table__.create(self.engine)
        self.factory = sessionmaker(bind=self.engine)

    def tearDown(self):
        self.engine.dispose()

    def test_run_purge_deletes_and_records_a_task_run(self):
        with self.factory() as session:
            session.add(TrapEvent(**_row(received_at=datetime(2025, 1, 1))))
            session.add(TrapEvent(**_row(received_at=datetime(2026, 11, 6))))
            session.commit()
            out = trap_events.run_purge(session, now=datetime(2026, 11, 7))
            session.commit()
            self.assertEqual(out["status"], "ok")
            self.assertEqual(out["deleted"], 1)
            self.assertEqual(session.query(TrapEvent).count(), 1)
            runs = session.query(self.TaskRun).all()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].task_name, trap_events.TASK_PURGE)
        self.assertEqual(runs[0].status, "ok")
        self.assertIn('"deleted": 1', runs[0].message)
        self.assertIn("duration_sec", runs[0].message)

    def test_zero_rows_still_records_a_run(self):
        """**0 行删除也要留痕**：否则「没有过期行」与「清理没跑」在库里一样。"""
        with self.factory() as session:
            session.add(TrapEvent(**_row(received_at=datetime(2026, 11, 6))))
            session.commit()
            out = trap_events.run_purge(session, now=datetime(2026, 11, 7))
            session.commit()
            runs = session.query(self.TaskRun).all()
        self.assertEqual(out["deleted"], 0)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].status, "ok")

    def test_purge_failure_is_recorded_and_does_not_raise(self):
        with self.factory() as session:
            original = trap_events.purge_before
            trap_events.purge_before = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
            try:
                out = trap_events.run_purge(session, now=datetime(2026, 11, 7))
                session.commit()
            finally:
                trap_events.purge_before = original
            runs = session.query(self.TaskRun).all()
        self.assertEqual(out["status"], "failed")
        self.assertIn("boom", out["error"])
        self.assertEqual(runs[0].status, "failed")

    def test_purge_never_raises_to_its_parent_without_flush(self):
        """★ 2026-11-07：函数末尾那句 `session.flush()` 在 `try` 之外。

        flush 抛异常 ⇒ 违背「不抛异常给父任务」的契约；父任务 catch 后
        `rollback()` 还会把刚 `add` 的 `task_runs` 一起回滚 ⇒ **清理失败零留痕**。
        用一个**没有 `flush` 方法**的最小会话跑失败分支，必须仍能写完失败行并返回。
        """
        import ast
        import inspect

        class _MinimalSession:
            def __init__(self):
                self.rows = []

            def execute(self, statement):
                raise RuntimeError("库坏了")

            def rollback(self):
                pass

            def add(self, item):
                self.rows.append(item)

        # 只判**可执行代码**：docstring 里为了说明这次修了什么，会写出
        # `session.flush()` 这个字面量，连文档一起 grep 就是自己喂饱自己。
        tree = ast.parse(inspect.getsource(trap_events.run_purge))
        body = tree.body[0].body
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            body.pop(0)
        source = ast.unparse(tree)
        self.assertNotIn("session.flush()", source,
                         "flush 在 try 外会破坏『不抛异常给父任务』，父任务负责 commit")
        session = _MinimalSession()
        out = trap_events.run_purge(session, now=datetime(2026, 11, 7))
        self.assertEqual(out["status"], "failed")
        self.assertIn("库坏了", out["error"])
        self.assertEqual(len(session.rows), 1)
        self.assertEqual(session.rows[0].status, "failed")

    def test_status_maintenance_actually_calls_it(self):
        """**调用点判据**：任务体源码里必须出现 `run_purge`。

        行为级测试要起 Celery + 达梦，成本远大于这条判据能挡住的东西；
        而漏掉这行的失效恰恰是**静默**的：表只是不再变短。
        """
        import inspect

        from netpulse import celery_app

        source = inspect.getsource(celery_app.status_maintenance)
        self.assertIn("trap_events.run_purge", source)
        # 0 行删除那条判据也靠它自己写 task_runs，别把 run_purge 换成裸 purge_before。
        self.assertNotIn("trap_events.purge_before(", source)


class TrapEndpointShapeTests(unittest.TestCase):
    """两个只读端点的**返回形状**，用真处理器函数跑，不用 HTTP。

    ## 为什么必须有这一层

    2026-11-06 真库联调发现 `/api/v1/trap/stats` 直接 **500**：
    代码写的是 `trap_stats.DEVICE_SIDE_SUPPRESSION`，而那个常量在 `trap_throttle`。
    它躲过了三处检查——`test_asgi_smoke` 的路径基线只看「挂没挂鉴权」、
    真接口在未登录时先返 401（鉴权在处理器之前）、`test_trap_events` 只测到
    `should_persist` / `query` 这一层。

    **教训不是「补一个常量 import」，而是「路由挂上了 ≠ 处理器跑得通」**：
    401 和 500 都长得像「打不开」，只有真调一次处理器才分得出来。
    """

    def setUp(self):
        from netpulse.models import Switch, TaskRun

        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        TrapEvent.__table__.create(self.engine)
        TaskRun.__table__.create(self.engine)
        Switch.__table__.create(self.engine)
        self.factory = sessionmaker(bind=self.engine)
        # ★ 2026-11-07 修：**事件时刻必须相对「现在」**。
        # `trap_stats_view` 用真实 `utcnow()` 算 24 小时窗口，而原来的 fixture
        # 写死 2026-11-06 06:42:11Z —— 到 11-07 06:43Z 之后刚好超窗 49 秒，
        # 测试从绿变红，且**代码一行没改**。这种「随时间自然失效」的用例
        # 与 §26.3「陈旧与正常不许同形」同族：不修的话以后每次跑全量都可能
        # 看到一个和本次改动毫无关系的红。
        fresh = datetime.now(timezone.utc) - timedelta(minutes=5)
        with self.factory() as session:
            session.add(Switch(
                id=3172, name="test", ip_address="192.127.241.27",
                vendor="huawei", firmware_version="V200R024C00SPC500", is_active=True))
            session.add(TrapEvent(**_row(received_at=fresh)))
            session.commit()

    def tearDown(self):
        self.engine.dispose()

    def _request(self, redis_client=None):
        import types

        state = types.SimpleNamespace(
            engine=self.engine, redis=redis_client, clock=lambda: datetime(2026, 11, 6, 9, 0),
            master_raw=b"x" * 32)
        return types.SimpleNamespace(app=types.SimpleNamespace(state=state))

    def test_events_endpoint_returns_rows_and_total(self):
        import asyncio

        from netpulse.httpapi_protected import trap_event_list

        payload = asyncio.run(trap_event_list(self._request(), limit=15, offset=0))
        data = payload["data"]
        self.assertEqual(payload["code"], 0)
        self.assertEqual(data["total"], 1)
        self.assertEqual(len(data["items"]), 1)
        item = data["items"][0]
        self.assertEqual(item["event_type"], trap_events.event_type_of(tt.LINK_DOWN))
        self.assertEqual(item["port_name"], "GigabitEthernet0/0/2")
        # 列表要能显示设备的 sysname 与管理 IP（2026-11-06 追加）。
        self.assertEqual(item["switch_name"], "test")
        self.assertEqual(item["switch_ip"], "192.127.241.27")
        # 跨线时间串必须带 Z（不带会被浏览器按本地时区解析，早 8 小时）
        self.assertTrue(item["received_at"].endswith("Z"), item["received_at"])
        # §30.28 D2：`/trap/events` 不再返回 `counts`（每次翻页全库 GROUP BY 白跑，
        # 前端 0 引用）。结局分布走 `/trap/stats`。
        self.assertNotIn("counts", data)

    def test_deleted_switch_leaves_name_and_ip_null_but_keeps_the_row(self):
        """设备退网后审计证据仍在：名称/IP 为 `null`，前端退回显示 trap 源地址。"""
        import asyncio

        from netpulse.httpapi_protected import trap_event_list
        from netpulse.models import Switch

        with self.factory() as session:
            session.query(Switch).delete()
            session.commit()
        data = asyncio.run(trap_event_list(self._request(), limit=15, offset=0))["data"]
        self.assertEqual(len(data["items"]), 1)
        item = data["items"][0]
        self.assertIsNone(item["switch_name"])
        self.assertIsNone(item["switch_ip"])
        self.assertEqual(item["source_ip"], "192.127.241.27")

    def test_stats_endpoint_reads_the_constant_from_trap_throttle(self):
        """`device_side_suppression` 的取值来源是 `trap_throttle`，不是 `trap_stats`。

        这条断言的真正作用是**让 AttributeError 变成红测**：只要有人把 import
        改回 `trap_stats`，这里立刻报错，而不是等运维点开页面看到 500。
        """
        import asyncio

        from netpulse.httpapi_protected import trap_stats_view

        data = asyncio.run(trap_stats_view(self._request(), hours=24))["data"]
        self.assertEqual(data["device_side_suppression"], tt.DEVICE_SIDE_SUPPRESSION)
        self.assertEqual(data["counts"], {tt.ACCEPTED: 1})
        self.assertEqual(data["window_hours"], 24)
        # Redis 不可用 ⇒ `published` 必须是 None（「未上报」），**不许折成 0**
        self.assertIsNone(data["published"])

    def test_stats_endpoint_reports_published_snapshot(self):
        """有快照时如实透出，`packets_seen` 与 `decoded_ok` 的差值能算出来。

        2026-11-07 补：注册摘要走的是**单独的 `get`**（不进 `mget` 那串位置），
        测试桩原来只有 `mget` ⇒ `read_registration` 被 `except` 兜成 None，
        日志里那句「读注册摘要失败」被当成噪声忽略了。**不报错但字段永远是空**
        正是本项目反复踩的形状，所以这里把桩补齐并断言字段真的有值。
        """
        import json

        from netpulse import trap_stats

        class _Redis:
            def mget(self, *keys):
                mapping = {
                    "netpulse:trap:count:packets_seen": "3",
                    "netpulse:trap:count:decoded_ok": "3",
                    "netpulse:trap:count:rejected": "0",
                    "netpulse:trap:count:accepted": "2",
                    "netpulse:trap:count:ignored_type": "1",
                    "netpulse:trap:count:published_at": "2026-11-06T08:59:14Z",
                }
                return [mapping.get(key) for key in keys]

            def get(self, key):
                if key == trap_stats.REGISTRATION_KEY:
                    return json.dumps({
                        "registered": {"local": 2, "device": 77},
                        "skipped": {}, "devices_without_engine_id": 0})
                return None

        import asyncio

        from netpulse.httpapi_protected import trap_stats_view

        published = asyncio.run(trap_stats_view(self._request(_Redis()), hours=24))["data"]["published"]
        self.assertIsNotNone(published)
        self.assertEqual(published["packets_seen"], 3)
        self.assertEqual(published["counts"][tt.ACCEPTED], 2)
        self.assertEqual(published["published_at"], "2026-11-06T08:59:14Z")
        self.assertEqual(published["registration"]["registered"]["device"], 77)
        self.assertEqual(published["registration"]["devices_without_engine_id"], 0)

    def test_missing_registration_key_is_none_not_zero(self):
        """旧进程没写注册键 ⇒ `None`（「不知道」），不是 `{'device': 0}`（「一台都没注册上」）。"""
        class _OldRedis:
            def mget(self, *keys):
                return ["1", "1", "0"] + ["0"] * (len(keys) - 4) + ["2026-11-06T08:59:14Z"]

            def get(self, key):
                return None

        import asyncio

        from netpulse.httpapi_protected import trap_stats_view

        published = asyncio.run(
            trap_stats_view(self._request(_OldRedis()), hours=24))["data"]["published"]
        self.assertIsNotNone(published)
        self.assertIsNone(published["registration"])
        self.assertIsNotNone(published["published_at"])


if __name__ == "__main__":
    unittest.main()
