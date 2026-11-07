"""钉住 `trap_listener` 的归一口径、五个结局与**对账必须平**。

## 三条最容易写错的判据

1. **`ifIndex` 取列实例后缀**：真机是 `…2.2.1.1.8 = 8`。照 `ifIndex.1` 实现，
   8 号口要么取不到、要么永远读成 1（V7 §4.2 已更正）。这里用 8 号口测，
   **故意不用 1 号**——用 1 号的话错法也能过。
2. **`admin` / `oper` 必须留下**：`admin=2` 是我们自己 `shutdown`，`admin=1+oper=2`
   才是物理断链。只存 `trap_type` 就区分不了，将来接采集会把自身阻断当外部事件。
3. **每个解开的包恰好一个结局**：`reconcile()` 第 2 条。漏一条路径，
   那个包在界面上永久不可见——这正是本轮要消灭的形状。

## 端到端那条测试真起 UDP 环回

它同时验证三件接线：`CountingUdpTransport` 数到了入口包、observer 拿到了源 IP、
`NotificationReceiver` 的回调真的被调用。三者任一没接上，`packets_seen`、
`accepted`、`reconcile.ok` 会立刻有一个不对。
"""

import asyncio
import socket
import unittest

from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.entity import config, engine
from pysnmp.hlapi.v3arch.asyncio.auth import UsmUserData
from pysnmp.hlapi.v3arch.asyncio.context import ContextData
from pysnmp.hlapi.v3arch.asyncio.ntforg import send_notification
from pysnmp.hlapi.v3arch.asyncio.transport import UdpTransportTarget
from pysnmp.proto import rfc1902
from pysnmp.smi.rfc1902 import NotificationType, ObjectIdentity, ObjectType

from netpulse import trap_listener as tl
from netpulse import trap_stats, trap_throttle as tt, trap_usm

IFINDEX = 8
SOURCE = "192.127.241.27"
DEVICE_ENGINE_ID_HEX = "8000DDED033CC786D87450"
USER = "u1"
AUTH_KEY = "looptest-auth-key-0123456789"
PRIV_KEY = "looptest-priv-key-0123456789"


class FakeValue:
    """最小可用的值对象：`prettyPrint()` + 可比较。与 pysnmp 的 `Integer` 同形。"""

    def __init__(self, text):
        self._text = str(text)

    def prettyPrint(self):
        return self._text

    def __repr__(self):
        return f"FakeValue({self._text!r})"


_UNSET = object()


def varbinds(*, trap_oid=tt.LINK_DOWN,
             ifindex=IFINDEX, admin=1, oper=2, descr="GigabitEthernet0/0/2",
             oid_suffix=None, ifindex_value=_UNSET):
    """按**真机顺序与形态**造 varbind：列 OID 带自己的实例后缀。

    `ifindex_value` 用 sentinel 区分「不传」（取 `ifindex`）与「显式 None」（不造这行）。
    """
    suffix = ifindex if oid_suffix is None else oid_suffix
    value = ifindex if ifindex_value is _UNSET else ifindex_value
    rows = [(tl.TRAP_OID, FakeValue(trap_oid))]
    if value is not None:
        rows.append((f"{tl.IF_INDEX_COL}.{suffix}", FakeValue(value)))
    if descr is not None:
        rows.append((f"{tl.IF_DESCR_COL}.{suffix}", FakeValue(descr)))
    if admin is not None:
        rows.append((f"{tl.IF_ADMIN_COL}.{suffix}", FakeValue(admin)))
    if oper is not None:
        rows.append((f"{tl.IF_OPER_COL}.{suffix}", FakeValue(oper)))
    return rows


class NormalizeTests(unittest.TestCase):
    def test_real_device_shape_is_decoded_with_every_field(self):
        normalized = tl.normalize(varbinds())

        self.assertTrue(normalized.ok, normalized)
        self.assertEqual(normalized.trap_oid, tt.LINK_DOWN)
        self.assertEqual(normalized.ifindex, IFINDEX)
        self.assertEqual(normalized.if_descr, "GigabitEthernet0/0/2")
        self.assertEqual(normalized.if_admin_status, 1)
        self.assertEqual(normalized.if_oper_status, 2)

    def test_ifindex_comes_from_the_instance_suffix(self):
        """**不是 `ifIndex.1`**。用 8 号口测，用 1 号的话错法也能过。"""
        normalized = tl.normalize(varbinds(ifindex=8))
        self.assertEqual(normalized.ifindex, 8)

        # 反例：只给 `…1.1.1` 但值写 8（后缀与值不一致）⇒ 丢弃，不猜
        mismatch = tl.normalize(varbinds(ifindex=1, ifindex_value=8))
        self.assertFalse(mismatch.ok)
        self.assertEqual(mismatch.reason, tt.IFINDEX_MISMATCH)

    def test_missing_ifindex_is_tolerated_but_not_invented(self):
        """没有 ifIndex 列时**不许补一个 1**：`ifindex=None` 比错值安全。"""
        normalized = tl.normalize(varbinds(ifindex_value=None))
        self.assertTrue(normalized.ok)
        self.assertIsNone(normalized.ifindex)

    def test_missing_snmp_trap_oid_is_undecoded(self):
        normalized = tl.normalize([(f"{tl.IF_INDEX_COL}.8", FakeValue(8))])
        self.assertFalse(normalized.ok)
        self.assertEqual(normalized.reason, tt.UNDECODED)

    def test_untranslated_oid_means_our_mibs_are_broken(self):
        """`iso.3.6...` 是**接收端 MIB 没装好**，不是设备发了怪 trap（V7:1156）。"""
        rows = [("iso.3.6.1.6.3.1.1.4.1.0", FakeValue(tt.LINK_DOWN))]
        normalized = tl.normalize(rows)
        self.assertFalse(normalized.ok)
        self.assertEqual(normalized.reason, tt.MISCONFIGURED_MIBS)

    def test_admin_down_is_kept_because_it_is_our_own_shutdown(self):
        """`admin=2`（配置性 down）必须能读出来——那是我们自己的阻断动作。"""
        normalized = tl.normalize(varbinds(admin=2, oper=2))
        self.assertEqual(normalized.if_admin_status, 2)


class FakeRedis:
    def __init__(self):
        self.entries = []
        self.sets = {}

    def lpush(self, key, value):
        self.entries.insert(0, value)

    def ltrim(self, key, start, end):
        pass

    def lrange(self, key, start, end):
        return list(self.entries)

    def pipeline(self):
        redis = self

        class Pipe:
            def set(self, key, value):
                redis.sets[key] = value

            def execute(self):
                return []

        return Pipe()

    # `read_published` / `read_registration` 走的是读侧，两个方法都要有；
    # 只实现 `pipeline()` 的假 Redis 会让「写进去、读回来」这条链测不到。
    def get(self, key):
        return self.sets.get(key)

    def mget(self, *keys):
        return [self.sets.get(key) for key in keys]


class Snapshot:
    def __init__(self, *, ip_by_switch=None, roles=None, last_collect=None):
        self.ip_by_switch = ip_by_switch or {3172: SOURCE}
        self.switch_by_ip = {ip: sid for sid, ip in self.ip_by_switch.items()}
        self.role_by_port = roles or {}
        self.last_collect_by_switch = last_collect or {}

    def switch_id(self, source_ip):
        return self.switch_by_ip.get(source_ip)

    def port_role(self, switch_id, ifindex):
        if switch_id is None or ifindex is None:
            return None
        return self.role_by_port.get((switch_id, ifindex))

    def last_collect_at(self, switch_id):
        return self.last_collect_by_switch.get(switch_id)


class Guard:
    def __init__(self, ids=(), degraded=False):
        self._ids = set(ids)
        self._degraded = degraded

    def ids(self):
        return self._ids, self._degraded


class HandleTests(unittest.TestCase):
    def setUp(self):
        self.engine = engine.SnmpEngine()
        self.counters = trap_stats.TrapCounters()
        self.redis = FakeRedis()

    def tearDown(self):
        self.engine.close_dispatcher()

    def _deliver(self, listener, rows, source=SOURCE):
        """模拟一次真实投递：**入口先计数，再进回调**（与 `datagram_received` 同序）。"""
        self.counters.packet_seen()
        return listener.handle_varbinds(rows, source)

    def _listener(self, *, snapshot=None, guard=None, clock=None):
        return tl.TrapListener(
            self.engine,
            counters=self.counters,
            client=self.redis,
            snapshot=snapshot or Snapshot(),
            guard=guard or Guard(),
            clock=clock or (lambda: 1_000_000.0),
        )

    def test_accepted_trap_is_counted_and_remembered(self):
        listener = self._listener()
        decision = self._deliver(listener, varbinds())

        self.assertTrue(decision.accepted, decision)
        snapshot = self.counters.snapshot()
        self.assertEqual(snapshot["counts"][tt.ACCEPTED], 1)
        self.assertEqual(snapshot["decoded_ok"], 1)
        self.assertTrue(snapshot["reconcile"]["ok"], snapshot["reconcile"])
        self.assertEqual(len(self.redis.entries), 1)

    def test_second_event_on_the_same_port_is_debounced(self):
        listener = self._listener()
        self._deliver(listener, varbinds())
        second = self._deliver(listener, varbinds())

        self.assertEqual(second.reason, tt.SUPPRESSED_DEBOUNCE)
        snapshot = self.counters.snapshot()
        self.assertEqual(snapshot["counts"][tt.ACCEPTED], 1)
        self.assertEqual(snapshot["counts"][tt.SUPPRESSED_DEBOUNCE], 1)
        self.assertEqual(len(self.redis.entries), 1, "被抑制的不许进近期列表")

    def test_same_ifindex_on_another_switch_is_not_debounced(self):
        """**反向**：两台设备的 8 号口同一秒 up，是两件事。"""
        snapshot = Snapshot(ip_by_switch={3172: SOURCE, 850: "192.127.241.34"})
        listener = self._listener(snapshot=snapshot)
        self._deliver(listener, varbinds())
        other = self._deliver(listener, varbinds(), "192.127.241.34")

        self.assertTrue(other.accepted)

    def test_uplink_port_is_dropped(self):
        snapshot = Snapshot(roles={(3172, IFINDEX): "uplink"})
        decision = self._deliver(self._listener(snapshot=snapshot), varbinds())
        self.assertEqual(decision.reason, tt.SUPPRESSED_UPLINK)

    def test_our_own_shutdown_is_attributed_to_self_loop(self):
        """源设备正持锁 ⇒ 这条是我自己刚发的命令产生的。"""
        decision = self._deliver(self._listener(guard=Guard({3172})), varbinds())
        self.assertEqual(decision.reason, tt.SELF_LOOP)
        self.assertEqual(self.counters.snapshot()["self_loop_dropped"], 1)

    def test_ignored_type_is_counted_but_not_listed(self):
        decision = self._deliver(
            self._listener(), varbinds(trap_oid="1.3.6.1.4.1.2011.5.25.207.2.2"))
        self.assertEqual(decision.reason, tt.IGNORED_TYPE)
        self.assertEqual(len(self.redis.entries), 0)

    def test_every_decoded_trap_lands_in_exactly_one_bucket(self):
        """对账第 2 条：`decoded_ok == Σcounts`。

        混着跑六种形状，任何一种漏记都会让这条红。
        """
        listener = self._listener(guard=Guard())
        self._deliver(listener, varbinds())                                    # accepted
        self._deliver(listener, varbinds())                                    # debounce
        self._deliver(listener, varbinds(trap_oid="1.3.6.1.1.5.1"))            # ignored
        self._deliver(listener, [])                                            # undecoded
        self._deliver(listener, varbinds(oid_suffix=1, ifindex_value=8))       # mismatch
        self._deliver(listener, [("iso.3.6.1.1.0", FakeValue("x"))])           # mibs

        snapshot = self.counters.snapshot()
        self.assertEqual(snapshot["decoded_ok"], 6)
        self.assertEqual(snapshot["counted"], 6)
        self.assertTrue(snapshot["reconcile"]["ok"], snapshot["reconcile"])

    def test_stats_exposes_the_three_readings(self):
        listener = self._listener()
        self._deliver(listener, varbinds())
        stats = listener.stats()

        self.assertEqual(stats["listener"]["packets_seen"], 1)
        self.assertEqual(stats["listener"]["decoded_ok"], 1)
        self.assertEqual(stats["listener"]["rejected"], 0)
        self.assertEqual(stats["listener"]["device_side_suppression"], "not_implemented")
        self.assertEqual(set(stats["usm"]), set(trap_stats.USM_STATS))


class RejectedDeferralTests(unittest.TestCase):
    """`packets_seen - decoded_ok` 必须能把「收到了没解开」单独显示出来。"""

    def test_packet_without_a_callback_shows_up_as_rejected(self):
        counters = trap_stats.TrapCounters()
        counters.packet_seen()   # 收到
        counters.packet_seen()   # 收到
        counters.decoded()       # 只解开一个
        counters.record(tt.ACCEPTED)
        snapshot = counters.snapshot()

        self.assertEqual(snapshot["packets_seen"], 2)
        self.assertEqual(snapshot["decoded_ok"], 1)
        self.assertEqual(snapshot["rejected"], 1,
                         "这条差值就是「链路通了、我们没解开」，不能为 0")
        self.assertTrue(snapshot["reconcile"]["ok"])

    def test_counts_past_decoded_are_reported_as_unbalanced(self):
        counters = trap_stats.TrapCounters()
        counters.packet_seen()
        counters.decoded()
        counters.record(tt.ACCEPTED)
        counters.record(tt.ACCEPTED)   # 多记了一次，任何真实路径都不该发生
        snapshot = counters.snapshot()

        self.assertFalse(snapshot["reconcile"]["ok"])
        self.assertIn("没被任何结局认领", snapshot["reconcile"]["gaps"][0])


class EnvTests(unittest.TestCase):
    def setUp(self):
        import os
        self._saved = {k: os.environ.get(k) for k in (tl.ENABLED_ENV, tl.PORT_ENV)}
        for key in self._saved:
            os.environ.pop(key, None)

    def tearDown(self):
        import os
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_listener_is_off_unless_explicitly_enabled(self):
        """**默认关**，与 `snmp_enabled()` 同口径：只认显式 `=1`。"""
        import os
        self.assertFalse(tl.enabled())
        os.environ[tl.ENABLED_ENV] = "true"
        self.assertFalse(tl.enabled(), "`true` 不算开——与采集开关同一条规矩")
        os.environ[tl.ENABLED_ENV] = "1"
        self.assertTrue(tl.enabled())

    def test_port_defaults_and_rejects_garbage(self):
        import os
        self.assertEqual(tl.listen_port(), 162)
        os.environ[tl.PORT_ENV] = "4162"
        self.assertEqual(tl.listen_port(), 4162)
        os.environ[tl.PORT_ENV] = "not-a-port"
        self.assertEqual(tl.listen_port(), 162)
        os.environ[tl.PORT_ENV] = "70000"
        self.assertEqual(tl.listen_port(), 162)


def _free_udp_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


class EndToEndTests(unittest.IsolatedAsyncioTestCase):
    """真 UDP 环回：入口计数、observer 取源 IP、回调解码三者都要接上。"""

    async def test_one_trap_walks_the_whole_path(self):
        port = _free_udp_port()
        counters = trap_stats.TrapCounters()
        snapshot = Snapshot(ip_by_switch={3172: "127.0.0.1"})
        rx = tl.build_engine()
        listener = tl.TrapListener(
            rx, counters=counters, client=None, snapshot=snapshot, guard=Guard())

        registrations, skips = trap_usm.plan_registrations([{
            "switch_id": 3172, "snmp_version": "v3", "snmp_v3_user": USER,
            "snmp_auth_protocol": "SHA", "auth_key": AUTH_KEY,
            "snmp_priv_protocol": "AES-128", "priv_key": PRIV_KEY,
            "snmp_engine_id": DEVICE_ENGINE_ID_HEX,
        }])
        self.assertEqual(skips, [])
        trap_usm.register_all(rx, registrations)
        listener.start(port, host="127.0.0.1")
        await asyncio.sleep(0.2)

        device_eid = rfc1902.OctetString(hexValue=DEVICE_ENGINE_ID_HEX)
        tx = engine.SnmpEngine(snmpEngineID=device_eid)
        config.add_transport(tx, udp.DOMAIN_NAME,
                             udp.UdpTransport().open_server_mode(("0.0.0.0", 0)))
        config.add_v3_user(tx, USER, config.USM_AUTH_HMAC96_SHA, AUTH_KEY,
                           config.USM_PRIV_CFB128_AES, PRIV_KEY,
                           securityEngineId=device_eid)
        target = await UdpTransportTarget.create(("127.0.0.1", port),
                                                 timeout=3, retries=0)
        notification = NotificationType(ObjectIdentity(tt.LINK_DOWN))
        notification.add_varbinds(
            ObjectType(ObjectIdentity(f"{tl.IF_INDEX_COL}.{IFINDEX}"),
                       rfc1902.Integer(IFINDEX)),
            ObjectType(ObjectIdentity(f"{tl.IF_DESCR_COL}.{IFINDEX}"),
                       rfc1902.OctetString("GigabitEthernet0/0/2")),
            ObjectType(ObjectIdentity(f"{tl.IF_ADMIN_COL}.{IFINDEX}"),
                       rfc1902.Integer(1)),
            ObjectType(ObjectIdentity(f"{tl.IF_OPER_COL}.{IFINDEX}"),
                       rfc1902.Integer(2)),
        )

        try:
            await send_notification(
                tx, UsmUserData(USER, AUTH_KEY, PRIV_KEY,
                                config.USM_AUTH_HMAC96_SHA,
                                config.USM_PRIV_CFB128_AES),
                target, ContextData(), "trap", notification)
            for _ in range(40):
                await asyncio.sleep(0.05)
                if counters.snapshot()["decoded_ok"]:
                    break
            snapshot_after = counters.snapshot()
        finally:
            tx.close_dispatcher()
            rx.close_dispatcher()

        self.assertEqual(snapshot_after["packets_seen"], 1,
                         "入口计数没接上（`CountingUdpTransport` 没生效）")
        self.assertEqual(snapshot_after["decoded_ok"], 1,
                         "回调没被触发（`NotificationReceiver` 没接上）")
        self.assertEqual(snapshot_after["counts"][tt.ACCEPTED], 1,
                         f"源 IP 没取到 ⇒ 落不进白名单口径；{snapshot_after}")
        self.assertTrue(snapshot_after["reconcile"]["ok"], snapshot_after["reconcile"])


class FlushTests(unittest.TestCase):
    """计数必须落到两个地方：Redis（给 api 进程读）与 `task_runs`（给事后查）。"""

    class Session:
        def __init__(self):
            self.added = []
            self.commits = 0

        def add(self, obj):
            self.added.append(obj)

        def commit(self):
            self.commits += 1

        def rollback(self):
            pass

    def test_flush_writes_one_task_run_row_not_one_per_trap(self):
        engine_ = engine.SnmpEngine()
        counters = trap_stats.TrapCounters()
        redis = FakeRedis()
        listener = tl.TrapListener(engine_, counters=counters, client=redis,
                                   snapshot=Snapshot(), guard=Guard())
        try:
            for _ in range(3):
                counters.packet_seen()
                counters.decoded()
                counters.record(tt.ACCEPTED)
            session = self.Session()
            snapshot = listener.flush(session)
        finally:
            engine_.close_dispatcher()

        self.assertEqual(len(session.added), 1, "三包也只能落**一行**汇总")
        self.assertEqual(session.added[0].task_name, "trap_ingest")
        self.assertEqual(session.added[0].status, "ok")
        self.assertEqual(session.commits, 1)
        self.assertEqual(snapshot["packets_seen"], 3)
        self.assertEqual(redis.sets["netpulse:trap:count:packets_seen"], 3)

    def test_flush_marks_failed_when_reconcile_is_unbalanced(self):
        """对账不平要落 `failed`——这是「接口漏计」唯一会留下痕迹的地方。"""
        engine_ = engine.SnmpEngine()
        counters = trap_stats.TrapCounters()
        listener = tl.TrapListener(engine_, counters=counters, client=None,
                                   snapshot=Snapshot(), guard=Guard())
        try:
            counters.packet_seen()
            counters.decoded()          # 解开了，却没有任何结局
            session = self.Session()
            listener.flush(session)
        finally:
            engine_.close_dispatcher()

        self.assertEqual(session.added[0].status, "failed")

    def test_read_published_returns_none_when_nothing_was_published(self):
        """**读不到必须是 `None`，不许折成 0**：0 与「未上报」是两件事。"""
        class Empty:
            def mget(self, *keys):
                return [None] * len(keys)

        self.assertIsNone(trap_stats.read_published(Empty()))
        self.assertIsNone(trap_stats.read_published(None))


class RegistrationPublishTests(unittest.TestCase):
    """「77 台里注册上几台」必须能从**接口**读到，不是只在 journald 里。

    2026-11-07 之前 `TrapListener.stats()` 里有这一项，但那个方法没有外部调用方，
    `publish_counts()` 也不写它 ⇒ 回填完 76 台的 engineID 之后，页面上唯一的变化
    是「一包没收到」。**注册数 77 与注册数 0 在页面上同形**，这就是这条测试的来源。
    """

    SUMMARY = {"registered": {"local": 2, "device": 77}, "skipped": {}}

    def _snapshot(self):
        return {"packets_seen": 0, "decoded_ok": 0, "rejected": 0,
                "counts": {tt.ACCEPTED: 0}}

    def test_round_trip(self):
        redis = FakeRedis()
        self.assertTrue(trap_stats.publish_counts(redis, self._snapshot(),
                                                  registration=self.SUMMARY))
        published = trap_stats.read_published(redis)
        self.assertEqual(published["registration"], self.SUMMARY)

    def test_none_does_not_write_the_key(self):
        """`None` = 这次不打算写（保持旧值），**不是**「注册了 0 条」。

        新建的 listener 还没跑过 `plan_registrations` 时就是 `None`；
        若把它写成 `{}`，读侧会把「还没算」显示成「一台都没注册上」。
        """
        redis = FakeRedis()
        trap_stats.publish_counts(redis, self._snapshot(), registration=None)
        self.assertNotIn(trap_stats.REGISTRATION_KEY, redis.sets)
        self.assertIsNone(trap_stats.read_published(redis)["registration"])

    def test_old_snapshot_reads_registration_as_none(self):
        """旧进程写的快照没有这个键 ⇒ `None`，**不许折成 `{'device': 0}`**。"""
        redis = FakeRedis()
        trap_stats.publish_counts(redis, self._snapshot())      # 不带 registration
        self.assertIsNone(trap_stats.read_published(redis)["registration"])

    def test_garbage_in_the_key_reads_as_none(self):
        redis = FakeRedis()
        trap_stats.publish_counts(redis, self._snapshot())
        redis.sets[trap_stats.REGISTRATION_KEY] = "not json"
        self.assertIsNone(trap_stats.read_published(redis)["registration"])

    def test_registration_does_not_disturb_published_at(self):
        """`published_at` 是 `raw[-1]`。注册摘要必须走**另一个键**，
        塞进同一个 `mget` 会让「最后一个」不再是时刻——那是静默改语义。"""
        redis = FakeRedis()
        trap_stats.publish_counts(redis, self._snapshot(), registration=self.SUMMARY)
        published = trap_stats.read_published(redis)
        self.assertIsNotNone(published["published_at"])
        self.assertIsInstance(published["published_at"], str)

    def test_flush_publishes_the_listener_registration(self):
        engine_ = engine.SnmpEngine()
        counters = trap_stats.TrapCounters()
        redis = FakeRedis()
        listener = tl.TrapListener(engine_, counters=counters, client=redis,
                                   snapshot=Snapshot(), guard=Guard())
        listener.registration = self.SUMMARY
        try:
            listener.flush()
        finally:
            engine_.close_dispatcher()
        self.assertEqual(trap_stats.read_registration(redis), self.SUMMARY)

    def test_main_assigns_describe_result_before_run(self):
        """`publish_counts` 用 `getattr(self, "registration", None)` 取摘要。

        漏掉 `main()` 里那行赋值**不会报错**：Redis 只是永远没有这个键，
        接口一直显示「未上报」——和「一台都没注册上」分不开。同
        `PurgeWiringTests` 的「函数存在、测试通过、线上不生效」形状。
        赋值还必须在 `run()` 之前，否则首个周期的快照是 `None`。
        """
        import inspect

        source = inspect.getsource(tl.main)
        self.assertIn("describe(", source)
        self.assertIn("listener.registration =", source)
        self.assertLess(source.index("listener.registration ="),
                        source.index("asyncio.run("))

    def test_both_publish_sites_pass_registration(self):
        """`flush()` 与 `run()` 各有一处 publish_counts，两处都要带 registration。

        只改前者 ⇒ 进程长期运行时每 10 秒那次会漏；只改后者 ⇒ 首个 flush 漏。
        两处漏掉都不抛异常，所以只能靠源码判据钉住。
        """
        import inspect

        for method in (tl.TrapListener.flush, tl.TrapListener.run):
            source = inspect.getsource(method)
            self.assertIn("trap_stats.publish_counts(", source)
            self.assertIn("registration=", source)


class IgnoredBySourceTests(unittest.TestCase):
    """`ignored_type` 按源 IP 分桶：补上「不落库、不进 recent」留下的观测空白。

    2026-11-07 `.26` 单变量实验里，VTY 登录通知被 `ignored_type` 挡掉后，
    `trap_events` 与 `recent` 里什么都没有，只能拿 `packets_seen` 猜设备发没发；
    按源 IP 数包又因为一台设备发多条而误判成「多个包」。总数一直有，
    缺的是「哪台设备、各几条」这一层。分桶**不参与对账**（它是总数的细分）。
    """

    @staticmethod
    def _snapshot(**extra):
        snap = trap_stats.TrapCounters().snapshot()
        snap.update(extra)
        return snap

    def test_counters_bucket_by_source_without_changing_reconcile(self):
        counters = trap_stats.TrapCounters()
        for _ in range(3):
            counters.packet_seen()
            counters.decoded()
        counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.1")
        counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.1")
        counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.2")

        snap = counters.snapshot()
        self.assertEqual({"10.0.0.1": 2, "10.0.0.2": 1}, snap["ignored_by_source"])
        self.assertEqual(3, snap["counts"][tt.IGNORED_TYPE])
        self.assertEqual(3, snap["counted"])
        self.assertTrue(snap["reconcile"]["ok"])

    def test_only_ignored_type_is_bucketed(self):
        counters = trap_stats.TrapCounters()
        counters.record(tt.ACCEPTED, source_ip="10.0.0.1")
        counters.record(tt.SUPPRESSED_UPLINK, source_ip="10.0.0.2")
        counters.record(tt.IGNORED_TYPE)              # 没传 IP：总数仍要加
        snap = counters.snapshot()
        self.assertEqual({}, snap["ignored_by_source"])
        self.assertEqual(1, snap["counts"][tt.IGNORED_TYPE])

    def test_publish_round_trip(self):
        redis = FakeRedis()
        bucket = {"10.0.0.1": 2, "10.0.0.2": 1}
        self.assertTrue(trap_stats.publish_counts(
            redis, self._snapshot(ignored_by_source=bucket)))
        self.assertEqual(bucket, trap_stats.read_published(redis)["ignored_by_source"])

    def test_old_snapshot_reads_none_not_empty_dict(self):
        """旧版进程没写这个键 ⇒ `None`（不知道），不是 `{}`（一条都没忽略）。"""
        redis = FakeRedis()
        snap = {"packets_seen": 0, "decoded_ok": 0, "rejected": 0,
                "counts": {tt.ACCEPTED: 0}}
        trap_stats.publish_counts(redis, snap)
        self.assertNotIn(trap_stats.IGNORED_BY_SOURCE_KEY, redis.sets)
        self.assertIsNone(trap_stats.read_published(redis)["ignored_by_source"])

    def test_empty_bucket_is_reported_as_empty_dict(self):
        redis = FakeRedis()
        trap_stats.publish_counts(redis, self._snapshot(ignored_by_source={}))
        self.assertEqual({}, trap_stats.read_published(redis)["ignored_by_source"])

    def test_garbage_reads_as_none(self):
        redis = FakeRedis()
        # 先写一份有效快照：只有计数键、其它全 None 时 read_published 会整体返回 None。
        trap_stats.publish_counts(redis, self._snapshot(ignored_by_source={}))
        redis.sets[trap_stats.IGNORED_BY_SOURCE_KEY] = "not-json"
        self.assertIsNone(trap_stats.read_ignored_by_source(redis))
        self.assertIsNone(trap_stats.read_published(redis)["ignored_by_source"])

    def test_real_delivery_is_bucketed(self):
        """不是只测计数器：`handle_varbinds` 那条路径也要把 source_ip 带进去。"""
        engine_ = engine.SnmpEngine()
        counters = trap_stats.TrapCounters()
        listener = tl.TrapListener(engine_, counters=counters, client=None,
                                   snapshot=Snapshot(), guard=Guard())
        try:
            counters.packet_seen()
            decision = listener.handle_varbinds(
                varbinds(trap_oid="1.3.6.1.4.1.2011.5.25.207.2.2"), SOURCE)
            self.assertEqual(tt.IGNORED_TYPE, decision.reason)
            self.assertEqual({SOURCE: 1}, counters.snapshot()["ignored_by_source"])
        finally:
            engine_.close_dispatcher()

    def test_all_three_record_sites_pass_source_ip(self):
        """三处 `record()` 漏一处就会出现「总数有、来源空」，且不会报错。"""
        import inspect
        import re

        source = inspect.getsource(tl.TrapListener.handle_varbinds)
        self.assertEqual(3, source.count("self.counters.record("))
        self.assertEqual(3, len(re.findall(
            r"self\.counters\.record\([^)]*source_ip=source_ip", source)))


if __name__ == "__main__":
    unittest.main()
