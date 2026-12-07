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
import json
import socket
import unittest
from unittest import mock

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


def fault_varbinds(*, trap_oid=tt.HW_ENTITY_INVALID,
                   entity="GigabitEthernet0/0/2",
                   reason="Optical module exception, RX power too low.",
                   cause=67697):
    """按 241.21 的**真实形状**造实体故障通知：没有 ifIndex，只有 `entPhysicalName`。

    真机 varbind 顺序（`display trapbuffer` 的括号里就是这些）：
    `hwBaseTrapSeverity` / `hwBaseTrapProbableCause` / `hwBaseTrapEventType` /
    `entPhysicalContainedIn` / `entPhysicalName` / `hwBaseTrapRelativeResource` /
    `hwBaseTrapReasonDescr`。这里只造我们真正读的三列。
    """
    rows = [(tl.TRAP_OID, FakeValue(trap_oid))]
    if entity is not None:
        rows.append((f"{tl.ENT_PHYS_NAME_COL}.0", FakeValue(entity)))
    if reason is not None:
        rows.append((f"{tl.HW_TRAP_REASON_COL}.0", FakeValue(reason)))
    if cause is not None:
        rows.append((f"{tl.HW_TRAP_CAUSE_COL}.0", FakeValue(cause)))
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

    def test_entity_fault_columns_are_captured(self):
        """实体故障没有 ifIndex，**不许凭空补一个**；三列设备原文必须读出来。"""
        normalized = tl.normalize(fault_varbinds())
        self.assertTrue(normalized.ok, normalized)
        self.assertIsNone(normalized.ifindex)
        self.assertEqual(normalized.entity_name, "GigabitEthernet0/0/2")
        self.assertEqual(normalized.reason_descr,
                         "Optical module exception, RX power too low.")
        self.assertEqual(normalized.probable_cause, 67697)

    def test_link_trap_has_no_entity_fields_instead_of_fake_ones(self):
        """反向用例：链路报文里没有这几列，就该是 None——**不许跨报文串数据**。"""
        normalized = tl.normalize(varbinds())
        self.assertIsNone(normalized.entity_name)
        self.assertIsNone(normalized.reason_descr)
        self.assertIsNone(normalized.probable_cause)


class FakeRedis:
    def __init__(self):
        self.entries = []
        self.sets = {}
        self.values = {}
        self.zsets = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.values:
            return False
        self.values[key] = str(value)
        return True

    def zadd(self, key, mapping):
        self.zsets.setdefault(key, {}).update(
            {str(m): float(s) for m, s in mapping.items()})
        return 1

    def zcount(self, key, minimum, maximum):
        lo = float("-inf") if minimum == "-inf" else float(minimum)
        hi = float("inf") if maximum == "+inf" else float(maximum)
        return sum(1 for score in self.zsets.get(key, {}).values()
                   if lo <= float(score) <= hi)

    def zrangebyscore(self, key, minimum, maximum, withscores=False):
        lo = float("-inf") if minimum == "-inf" else float(minimum)
        hi = float("inf") if maximum == "+inf" else float(maximum)
        rows = sorted((float(score), m) for m, score
                      in self.zsets.get(key, {}).items() if lo <= float(score) <= hi)
        return [(m, score) for score, m in rows] if withscores \
            else [m for _, m in rows]

    def zrem(self, key, member):
        return int(self.zsets.get(key, {}).pop(str(member), None) is not None)

    def sadd(self, key, member):
        self.sets.setdefault(key, set()).add(str(member))
        return 1

    def srem(self, key, member):
        self.sets.get(key, set()).discard(str(member))
        return 1

    def sismember(self, key, member):
        return int(str(member) in self.sets.get(key, set()))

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
    def __init__(self, *, ip_by_switch=None, roles=None, last_collect=None,
                 names=None):
        self.ip_by_switch = ip_by_switch or {3172: SOURCE}
        self.switch_by_ip = {ip: sid for sid, ip in self.ip_by_switch.items()}
        self.role_by_port = roles or {}
        self.name_by_port = names or {}
        self.last_collect_by_switch = last_collect or {}

    def switch_id(self, source_ip):
        return self.switch_by_ip.get(source_ip)

    def port_role(self, switch_id, ifindex):
        if switch_id is None or ifindex is None:
            return None
        return self.role_by_port.get((switch_id, ifindex))

    def port_name(self, switch_id, ifindex):
        if switch_id is None or ifindex is None:
            return None
        return self.name_by_port.get((switch_id, ifindex))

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

    def test_accepted_link_event_writes_one_probe_request_when_enabled(self):
        listener = self._listener()
        with mock.patch.dict("os.environ", {"TRAP_TRIGGERED_PROBE": "1"}):
            self._deliver(listener, varbinds())
        from netpulse import trap_probe

        self.assertEqual(listener.client.zsets[trap_probe.PROBE_KEY],
                         {"3172": 1_000_000.0 + trap_probe.PROBE_TTL_SEC})

    def test_suppressed_event_does_not_write_probe_request(self):
        listener = self._listener()
        with mock.patch.dict("os.environ", {"TRAP_TRIGGERED_PROBE": "1"}):
            self._deliver(listener, varbinds())
            second = self._deliver(listener, varbinds())
        from netpulse import trap_probe

        self.assertEqual(second.reason, tt.SUPPRESSED_DEBOUNCE)
        self.assertEqual(listener.client.zsets[trap_probe.PROBE_KEY],
                         {"3172": 1_000_000.0 + trap_probe.PROBE_TTL_SEC})

    def test_uplink_and_recent_collect_suppression_write_no_probe(self):
        """§3.3 第 2、3 条：uplink 与「刚采过」都不该再叠一次采集。

        2026-11-20 打开联动前修：请求原先写在 `_record_event` 里、对所有结局都写，
        等于把这两条抑制绕开了。
        """
        from netpulse import trap_probe

        with mock.patch.dict("os.environ", {"TRAP_TRIGGERED_PROBE": "1"}):
            uplink = self._listener(snapshot=Snapshot(roles={(3172, 8): "uplink"}))
            uplink_decision = self._deliver(uplink, varbinds())
            self.assertEqual(uplink_decision.reason, tt.SUPPRESSED_UPLINK)
            self.assertEqual(uplink.client.zsets, {})

            recent = self._listener(
                snapshot=Snapshot(last_collect={3172: 1_000_000.0 - 30}))
            recent_decision = self._deliver(recent, varbinds())
            self.assertEqual(recent_decision.reason, tt.SUPPRESSED_RECENT_COLLECT)
            self.assertEqual(recent.client.zsets, {})
            self.assertNotIn(trap_probe.PROBE_KEY, recent.client.zsets)

    def test_recent_collect_is_exempt_for_an_isolated_port(self):
        """P4：隔离口「刚隔离完就插拔」不能被 60 秒 recent-collect 吞掉。"""
        from netpulse import trap_probe

        self.redis.sadd(trap_probe.ISOLATE_PORTS_KEY, "3172|8")
        listener = self._listener(
            snapshot=Snapshot(last_collect={3172: 1_000_000.0 - 30}))
        decision = self._deliver(listener, varbinds())
        self.assertTrue(decision.accepted)

    def test_second_event_on_the_same_port_is_debounced(self):
        listener = self._listener()
        self._deliver(listener, varbinds())
        second = self._deliver(listener, varbinds())

        self.assertEqual(second.reason, tt.SUPPRESSED_DEBOUNCE)
        snapshot = self.counters.snapshot()
        self.assertEqual(snapshot["counts"][tt.ACCEPTED], 1)
        self.assertEqual(snapshot["counts"][tt.SUPPRESSED_DEBOUNCE], 1)
        self.assertEqual(len(self.redis.entries), 1, "被抑制的不许进近期列表")

    def test_link_down_then_link_up_two_seconds_later_are_both_accepted(self):
        """生产接线回归：`.27` 快速拔插不许把恢复事件按端口并掉。"""
        now = [1_000_000.0]
        listener = self._listener(clock=lambda: now[0])
        down = self._deliver(listener, varbinds())
        now[0] += 2.0
        up = self._deliver(listener, varbinds(trap_oid=tt.LINK_UP, admin=1, oper=1))

        self.assertTrue(down.accepted, down)
        self.assertTrue(up.accepted, up)
        self.assertEqual([json.loads(entry)["trap_type"]
                          for entry in reversed(self.redis.entries)],
                         ["link_down", "link_up"])
        snapshot = self.counters.snapshot()
        self.assertEqual(snapshot["counts"][tt.ACCEPTED], 2)
        self.assertEqual(snapshot["counts"][tt.SUPPRESSED_DEBOUNCE], 0)

    def test_repeated_link_up_two_seconds_later_is_still_debounced(self):
        """反向：accepted 的 up 要占自己的槽，重复 up 仍合并。"""
        now = [1_000_000.0]
        listener = self._listener(clock=lambda: now[0])
        self._deliver(listener, varbinds())
        now[0] += 2.0
        up = self._deliver(listener, varbinds(trap_oid=tt.LINK_UP, admin=1, oper=1))
        now[0] += 2.0
        repeated_up = self._deliver(
            listener, varbinds(trap_oid=tt.LINK_UP, admin=1, oper=1))

        self.assertTrue(up.accepted, up)
        self.assertEqual(repeated_up.reason, tt.SUPPRESSED_DEBOUNCE)
        self.assertEqual(self.counters.snapshot()["counts"][tt.ACCEPTED], 2)

    def test_link_up_then_link_down_two_seconds_later_are_both_accepted(self):
        now = [1_000_000.0]
        listener = self._listener(clock=lambda: now[0])
        up = self._deliver(listener, varbinds(trap_oid=tt.LINK_UP, admin=1, oper=1))
        now[0] += 2.0
        down = self._deliver(listener, varbinds())

        self.assertTrue(up.accepted, up)
        self.assertTrue(down.accepted, down)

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


class IgnoredByOidTests(unittest.TestCase):
    """`ignored_type` 按 **OID** 分桶（§30.23）：补上「是哪一类事件被挡的」。

    按源 IP 的分桶回答「谁在发」，回答不了「发的是什么」。2026-11-10 241.21
    每次链路实验稳定产生 2 条伴生忽略，只知道「319 发了 2 条」——
    是 MSTP 转发通知还是别的，处置完全不同。OID 是唯一能定位到类别的键。
    """

    MSTP = "1.3.6.1.4.1.2011.5.25.207.2.2"
    VTY = "1.3.6.1.4.1.2011.5.25.207.1.1"

    def test_counters_bucket_by_oid_with_sources(self):
        counters = trap_stats.TrapCounters()
        for _ in range(3):
            counters.packet_seen()
            counters.decoded()
        counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.1", trap_oid=self.MSTP)
        counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.1", trap_oid=self.MSTP)
        counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.2", trap_oid=self.VTY)

        snap = counters.snapshot()
        self.assertEqual(
            {self.MSTP: {"count": 2, "sources": {"10.0.0.1": 2}},
             self.VTY: {"count": 1, "sources": {"10.0.0.2": 1}}},
            snap["ignored_by_oid"])
        # 两个维度并存：分桶是总数的细分，**不许**改变总数与对账
        self.assertEqual(3, snap["counts"][tt.IGNORED_TYPE])
        self.assertTrue(snap["reconcile"]["ok"])

    def test_only_ignored_type_is_bucketed_by_oid(self):
        counters = trap_stats.TrapCounters()
        counters.record(tt.ACCEPTED, source_ip="10.0.0.1", trap_oid=self.MSTP)
        counters.record(tt.SUPPRESSED_UPLINK, source_ip="10.0.0.1", trap_oid=self.MSTP)
        counters.record(tt.IGNORED_TYPE, trap_oid=self.MSTP)   # 没 IP：OID 仍要记
        self.assertEqual({self.MSTP: {"count": 1, "sources": {}}},
                         counters.snapshot()["ignored_by_oid"])

    def test_missing_oid_is_its_own_bucket(self):
        """缺 `snmpTrapOID.0` 是一个**有意义的类别**，不许并进溢出桶。"""
        counters = trap_stats.TrapCounters()
        counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.1", trap_oid=None)
        counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.1", trap_oid="")
        bucket = counters.snapshot()["ignored_by_oid"]
        self.assertEqual(["缺少 snmpTrapOID.0"], list(bucket))
        self.assertEqual(2, bucket["缺少 snmpTrapOID.0"]["count"])

    def test_missing_oid_stays_its_own_bucket_after_overflow(self):
        """§30.26：64 个桶满了之后，「缺 snmpTrapOID.0」仍不许被挤进 `__other__`。

        原来先赋特殊值、再判溢出，满额时 `oid` 被改写成 `__other__` ⇒
        V7 §30.23 判据 3 在 OID 刷满之后失效。计数仍要一条不丢。
        """
        counters = trap_stats.TrapCounters()
        for i in range(trap_stats.IGNORED_OID_LIMIT):
            counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.9",
                            trap_oid=f"1.3.6.1.4.1.9999.{i}")
        counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.9", trap_oid=None)
        snap = counters.snapshot()
        bucket = snap["ignored_by_oid"]
        self.assertEqual(1, bucket[trap_stats.IGNORED_OID_MISSING]["count"])
        self.assertNotIn(trap_stats.IGNORED_OID_OVERFLOW, bucket)
        self.assertEqual(trap_stats.IGNORED_OID_LIMIT + 1,
                         snap["counts"][tt.IGNORED_TYPE])

    def test_oid_count_is_bounded_and_overflow_is_visible(self):
        """OID 空间是开放的（可以刷）：**必须有上限**，且溢出要可见、不丢计数。"""
        counters = trap_stats.TrapCounters()
        total = trap_stats.IGNORED_OID_LIMIT + 5
        for i in range(total):
            counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.1",
                            trap_oid=f"1.3.6.1.4.1.9999.{i}")
        snap = counters.snapshot()
        bucket = snap["ignored_by_oid"]
        self.assertEqual(trap_stats.IGNORED_OID_LIMIT + 1, len(bucket))
        self.assertIn(trap_stats.IGNORED_OID_OVERFLOW, bucket)
        self.assertEqual(5, bucket[trap_stats.IGNORED_OID_OVERFLOW]["count"])
        # 关键：一条都不许丢——总数仍然对得上
        self.assertEqual(total, snap["counts"][tt.IGNORED_TYPE])

    def test_known_oid_is_not_merged_into_overflow(self):
        """已经建过桶的 OID 在满额后仍继续记自己，不被挤进溢出桶。"""
        counters = trap_stats.TrapCounters()
        counters.record(tt.IGNORED_TYPE, trap_oid=self.MSTP)
        counters.record(tt.IGNORED_TYPE, trap_oid=self.MSTP)
        for i in range(trap_stats.IGNORED_OID_LIMIT + 3):
            counters.record(tt.IGNORED_TYPE, trap_oid=f"1.3.6.1.4.1.9999.{i}")
        counters.record(tt.IGNORED_TYPE, trap_oid=self.MSTP)   # 满额之后再来一条
        bucket = counters.snapshot()["ignored_by_oid"]
        self.assertEqual(3, bucket[self.MSTP]["count"])

    def test_long_oid_is_clipped(self):
        counters = trap_stats.TrapCounters()
        counters.record(tt.IGNORED_TYPE, trap_oid="1." + "9" * 400)
        (oid,) = counters.snapshot()["ignored_by_oid"]
        self.assertEqual(trap_stats.OID_MAX_LEN, len(oid))

    def test_snapshot_is_deep_copied(self):
        """分桶是观测：读者改返回值不许改到计数器本身。"""
        counters = trap_stats.TrapCounters()
        counters.record(tt.IGNORED_TYPE, source_ip="10.0.0.1", trap_oid=self.MSTP)
        snap = counters.snapshot()
        snap["ignored_by_oid"][self.MSTP]["sources"]["10.0.0.1"] = 999
        snap["ignored_by_oid"][self.MSTP]["count"] = 999
        again = counters.snapshot()["ignored_by_oid"][self.MSTP]
        self.assertEqual({"count": 1, "sources": {"10.0.0.1": 1}}, again)

    def test_publish_round_trip(self):
        redis = FakeRedis()
        bucket = {self.MSTP: {"count": 2, "sources": {"10.0.0.1": 2}}}
        snap = trap_stats.TrapCounters().snapshot()
        snap["ignored_by_oid"] = bucket
        self.assertTrue(trap_stats.publish_counts(redis, snap))
        self.assertEqual(bucket, trap_stats.read_published(redis)["ignored_by_oid"])

    def test_old_snapshot_reads_none_not_empty_dict(self):
        """旧版进程没写这个键 ⇒ `None`（不知道），不是 `{}`（一条都没忽略）。"""
        redis = FakeRedis()
        snap = {"packets_seen": 0, "decoded_ok": 0, "rejected": 0,
                "counts": {tt.ACCEPTED: 0}}
        trap_stats.publish_counts(redis, snap)
        self.assertNotIn(trap_stats.IGNORED_BY_OID_KEY, redis.sets)
        self.assertIsNone(trap_stats.read_published(redis)["ignored_by_oid"])

    def test_empty_bucket_is_reported_as_empty_dict(self):
        redis = FakeRedis()
        snap = trap_stats.TrapCounters().snapshot()
        snap["ignored_by_oid"] = {}
        trap_stats.publish_counts(redis, snap)
        self.assertEqual({}, trap_stats.read_published(redis)["ignored_by_oid"])

    def test_garbage_reads_as_none(self):
        redis = FakeRedis()
        snap = trap_stats.TrapCounters().snapshot()
        snap["ignored_by_oid"] = {}
        trap_stats.publish_counts(redis, snap)
        redis.sets[trap_stats.IGNORED_BY_OID_KEY] = "not-json"
        self.assertIsNone(trap_stats.read_ignored_by_oid(redis))
        self.assertIsNone(trap_stats.read_published(redis)["ignored_by_oid"])

    def test_one_broken_entry_does_not_drop_the_rest(self):
        """单项结构坏了跳那一项；一个坏桶不该把整份可用观测变成「没上报」。"""
        redis = FakeRedis()
        redis.sets[trap_stats.IGNORED_BY_OID_KEY] = json.dumps({
            "1.2.3": {"count": 2, "sources": {"10.0.0.1": 2}},
            "1.2.4": "broken",
            "1.2.5": {"count": "x"},
        })
        self.assertEqual({"1.2.3": {"count": 2, "sources": {"10.0.0.1": 2}}},
                         trap_stats.read_ignored_by_oid(redis))

    def test_real_delivery_records_oid(self):
        """不是只测计数器：`handle_varbinds` 那条路径也要把 OID 带进去。"""
        engine_ = engine.SnmpEngine()
        counters = trap_stats.TrapCounters()
        listener = tl.TrapListener(engine_, counters=counters, client=None,
                                   snapshot=Snapshot(), guard=Guard())
        try:
            counters.packet_seen()
            decision = listener.handle_varbinds(varbinds(trap_oid=self.MSTP), SOURCE)
            self.assertEqual(tt.IGNORED_TYPE, decision.reason)
            self.assertEqual({self.MSTP: {"count": 1, "sources": {SOURCE: 1}}},
                             counters.snapshot()["ignored_by_oid"])
        finally:
            engine_.close_dispatcher()


class LedgerPortNameTests(unittest.TestCase):
    """老固件不发 `ifDescr` 时，事件行按端口台账补名（V7 §30.22）。

    现场（2026-11-10，241.21 / `V100R006C05`）：真的收到了 link_down / link_up
    （`trap_events` #59 / #60，`accepted`），但 `port_name` 是 null——
    名字取自 varbind 的 `ifDescr`，这代固件**根本不发**。界面上只能显示「端口 —」。
    设备给的是 ifIndex，台账里有 ifIndex→名字，按它补是读已入库的事实。
    """

    def setUp(self):
        self.engine = engine.SnmpEngine()
        self.counters = trap_stats.TrapCounters()

    def tearDown(self):
        self.engine.close_dispatcher()

    def _listener(self, snapshot):
        return tl.TrapListener(
            self.engine, counters=self.counters, client=FakeRedis(),
            snapshot=snapshot, guard=Guard(), clock=lambda: 1_000_000.0)

    def _only_row(self, listener):
        rows = listener.events.drain()
        self.assertEqual(1, len(rows))
        return rows[0]

    def test_missing_if_descr_is_filled_from_ledger(self):
        listener = self._listener(Snapshot(names={(3172, IFINDEX): "Ethernet0/0/1"}))
        decision = listener.handle_varbinds(varbinds(descr=None), SOURCE)
        self.assertEqual(tt.ACCEPTED, decision.reason)
        row = self._only_row(listener)
        self.assertEqual("Ethernet0/0/1", row["port_name"])
        self.assertEqual(IFINDEX, row["port_ifindex"])

    def test_ledger_does_not_override_device_name(self):
        listener = self._listener(Snapshot(names={(3172, IFINDEX): "Ethernet0/0/1"}))
        listener.handle_varbinds(varbinds(descr="GigabitEthernet0/0/2"), SOURCE)
        self.assertEqual("GigabitEthernet0/0/2", self._only_row(listener)["port_name"])

    def test_unknown_port_keeps_null_instead_of_guessing(self):
        """台账里没有这个口（没采过/新插的口）就留空——**不许拿别的口凑**。"""
        listener = self._listener(Snapshot(names={(3172, 99): "Ethernet0/0/9"}))
        listener.handle_varbinds(varbinds(descr=None), SOURCE)
        self.assertIsNone(self._only_row(listener)["port_name"])

    def test_minimal_snapshot_without_lookup_does_not_drop_the_row(self):
        """最小快照（没有 `port_name` 方法）也要落行：漏行会被读成「设备没发」。"""

        class Bare:
            ip_by_switch = {3172: SOURCE}
            switch_by_ip = {SOURCE: 3172}
            role_by_port = {}
            last_collect_by_switch = {}

            def switch_id(self, source_ip):
                return self.switch_by_ip.get(source_ip)

            def port_role(self, switch_id, ifindex):
                return None

            def last_collect_at(self, switch_id):
                return None

        listener = self._listener(Bare())
        listener.handle_varbinds(varbinds(descr=None), SOURCE)
        row = self._only_row(listener)
        self.assertIsNone(row["port_name"])
        self.assertEqual(IFINDEX, row["port_ifindex"])


class EntityFaultPathTests(unittest.TestCase):
    """实体故障的完整处置（V7 §30.24）。

    现场事实（2026-11-10，241.21）：`129.2.1.9` 从 08:08 起**每 10 分钟**一条
    「光模块收光功率过低」，以前全被 `ignored_type` 挡掉。现在的契约是：
    **收下、落一行带设备原文原因的 `entity_fault`、30 分钟内同类只记一次**。
    """

    def setUp(self):
        self.engine = engine.SnmpEngine()
        self.counters = trap_stats.TrapCounters()
        self.now = [1_000_000.0]

    def tearDown(self):
        self.engine.close_dispatcher()

    def _listener(self):
        return tl.TrapListener(
            self.engine, counters=self.counters, client=FakeRedis(),
            snapshot=Snapshot(), guard=Guard(), clock=lambda: self.now[0])

    def test_first_fault_is_recorded_with_device_text(self):
        listener = self._listener()
        decision = listener.handle_varbinds(fault_varbinds(), SOURCE)
        self.assertEqual(tt.ACCEPTED, decision.reason)
        self.assertEqual("entity_fault", decision.detail)

        rows = listener.events.drain()
        self.assertEqual(1, len(rows))
        row = rows[0]
        self.assertEqual("entity_fault", row["event_type"])
        self.assertEqual("GigabitEthernet0/0/2", row["port_name"])
        self.assertIn("Optical module exception", row["reason"])
        self.assertIsNone(row["port_ifindex"], "故障报文没有 ifIndex，不许编一个")

    def test_repeat_within_window_is_counted_but_not_written(self):
        """每 10 分钟的重发：**计数留、行不留**。否则一天 144 行全同。"""
        listener = self._listener()
        listener.handle_varbinds(fault_varbinds(), SOURCE)
        listener.events.drain()

        self.now[0] += 600           # 10 分钟后，同一台同一实体同一条
        decision = listener.handle_varbinds(fault_varbinds(), SOURCE)
        self.assertFalse(decision.accepted)
        self.assertEqual(tt.SUPPRESSED_DEBOUNCE, decision.reason)
        self.assertEqual([], listener.events.drain(), "重复告警不该再写一行")

        counts = self.counters.snapshot()["counts"]
        self.assertEqual(1, counts[tt.ACCEPTED])
        self.assertEqual(1, counts[tt.SUPPRESSED_DEBOUNCE])

    def test_after_window_it_is_written_again(self):
        """过了 30 分钟再收 ⇒ 新的一行。**「它还在报」必须能表达**。"""
        listener = self._listener()
        listener.handle_varbinds(fault_varbinds(), SOURCE)
        listener.events.drain()

        self.now[0] += tt.FAULT_DEDUPE_SEC
        self.assertEqual(tt.ACCEPTED,
                         listener.handle_varbinds(fault_varbinds(), SOURCE).reason)
        self.assertEqual(1, len(listener.events.drain()))

    def test_different_entity_is_not_merged(self):
        """同一台设备的两个口同时光衰，是**两件事**——去重键必须带实体名。"""
        listener = self._listener()
        listener.handle_varbinds(fault_varbinds(entity="GigabitEthernet0/0/2"), SOURCE)
        decision = listener.handle_varbinds(
            fault_varbinds(entity="GigabitEthernet0/0/3"), SOURCE)
        self.assertEqual(tt.ACCEPTED, decision.reason)
        self.assertEqual(2, len(listener.events.drain()))

    def test_different_cause_is_not_merged_into_the_same_fault(self):
        """§30.26：同一 OID、同一实体，光功率告警与温度告警是**两件事**。

        `129.2.1.9` 是通用 `hwEntityInvalid`（V7 §30.24 认知 1）。去重键原来只有
        「来源 + 实体名 + OID」，第二条会落 `suppressed_debounce`，而故障类抑制
        又不落行 ⇒ 一条真实硬件告警在系统里连一行都没有。原因码入键后各留一行。
        """
        listener = self._listener()
        listener.handle_varbinds(fault_varbinds(), SOURCE)
        self.now[0] += 600
        decision = listener.handle_varbinds(
            fault_varbinds(cause=67698, reason="Temperature too high."), SOURCE)
        self.assertEqual(tt.ACCEPTED, decision.reason)
        rows = listener.events.drain()
        self.assertEqual(2, len(rows))
        self.assertIn("probable_cause=67697", rows[0]["reason"])
        self.assertIn("probable_cause=67698", rows[1]["reason"])

    def test_padded_oid_still_counts_as_fault_and_is_deduped(self):
        """§30.26：OID 值带空白时，类型与抑制结论不许与 `decide()` 分家。"""
        listener = self._listener()
        padded = "  " + tt.HW_ENTITY_INVALID + "  "
        listener.handle_varbinds(fault_varbinds(trap_oid=padded), SOURCE)
        rows = listener.events.drain()
        self.assertEqual(1, len(rows))
        self.assertEqual("entity_fault", rows[0]["event_type"])
        self.assertEqual(tt.HW_ENTITY_INVALID, rows[0]["trap_oid"])

        self.now[0] += 600
        decision = listener.handle_varbinds(fault_varbinds(trap_oid=padded), SOURCE)
        self.assertEqual(tt.SUPPRESSED_DEBOUNCE, decision.reason)
        self.assertEqual([], listener.events.drain())

    def test_fault_does_not_occupy_the_link_debounce_slot(self):
        """故障与链路各有各的时间槽：一条光衰不该把紧接着的 link_down 吃掉。"""
        listener = self._listener()
        listener.handle_varbinds(fault_varbinds(), SOURCE)
        decision = listener.handle_varbinds(varbinds(), SOURCE)
        self.assertEqual(tt.ACCEPTED, decision.reason)
        self.assertEqual(2, len(listener.events.drain()))


class SnapshotLoadTests(unittest.TestCase):
    """`load_snapshot()` 必须**同一趟**把端口名字也读出来。

    分开读会多一次全表扫（3700+ 行），而且两张表之间有一瞬间不同步的空窗——
    那条路径上读到「有角色没名字」就会又退回「端口 —」。
    """

    def setUp(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from sqlalchemy.pool import StaticPool

        from netpulse.models import Base, Switch, SwitchPort

        self.Session = Session
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as session:
            switch = Switch(name="241.21|4#1F_LT", ip_address="192.127.241.21",
                            is_active=True)
            session.add(switch)
            session.flush()
            session.add(SwitchPort(switch_id=switch.id, port_ifindex=5,
                                   port_name="Ethernet0/0/1", role="user"))
            # 没有角色的口也要有名字：只按 role 过滤会把大量普通口漏掉。
            session.add(SwitchPort(switch_id=switch.id, port_ifindex=6,
                                   port_name="Ethernet0/0/2"))
            session.commit()
            self.switch_id = switch.id

    def tearDown(self):
        self.engine.dispose()

    def test_names_and_roles_are_loaded(self):
        with self.Session(self.engine) as session:
            snapshot = tl.load_snapshot(session)
        self.assertEqual("Ethernet0/0/1", snapshot.port_name(self.switch_id, 5))
        self.assertEqual("user", snapshot.port_role(self.switch_id, 5))
        self.assertEqual("Ethernet0/0/2", snapshot.port_name(self.switch_id, 6))
        self.assertIsNone(snapshot.port_name(self.switch_id, 77))

    def test_unknown_switch_serial_or_port_is_null(self):
        """查不到就 null：`switch_id`/`ifindex` 任一为空都不许抛（`undecoded` 时会走到）。"""
        with self.Session(self.engine) as session:
            snapshot = tl.load_snapshot(session)
        self.assertIsNone(snapshot.port_name(None, 5))
        self.assertIsNone(snapshot.port_name(self.switch_id, None))


if __name__ == "__main__":
    unittest.main()
