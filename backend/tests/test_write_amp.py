"""写放大三项改造里**不落库**的那两层（2026-11-04）。

| 层 | 钉住什么 | 松了的后果 |
|---|---|---|
| `event_dedupe` | 只去重 `unauthorized` 一族；**settle 与 decision 各一把键**；非终端那类**塌成 `:0:` 一把键、TTL 6 小时**；Redis 坏了照写；占的键能整体退回 | 合成一把键会把判定侧整行吃掉，运维看不见「为什么这条没发下去」；回滚不删键 = 这一档窗口内这条告警永久丢失 |
| `collect_worker.remember_sightings` | **2×P 窗口只记终端位置**，判据复用 `terminal_places` 那一份 | 核心机干道上的 MAC 让接入机把在线终端判成 `mac_flap`：不定位、不告警、不阻断 |
| `runtime_flags` | 灰度是**名单**不是布尔；坏值跳过而不是丢掉整份；读不到一律按关 | 「以为开了其实没开」是这一层唯一会静默失效的形状 |

落库那两层（`persist_switch` 跳过 `not_a_place`、跨两台不判 flap）需要写库，
在 `tests/test_dm.py::WriteAmplificationTests`，**跑之前必须让周期采集停一下**
（AGENTS：同一库上别在采集运行时批量写）。
"""

import unittest

from netpulse import event_dedupe, runtime_flags
from netpulse.collect_worker import FLAP_KEY, recent_switch_ids, remember_sightings
from netpulse.settlement import Sighting, terminal_places


class FakeRedis:
    """只实现这三层用到的命令。`broken=True` 时全部抛，模拟 Redis 不可用。"""

    def __init__(self, broken=False):
        self.broken = broken
        self.strings: dict[str, str] = {}
        self.expiry: dict[str, int] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        self.z_ttl: dict[str, int] = {}
        self.calls: list[tuple] = []

    def _guard(self):
        if self.broken:
            raise ConnectionError("redis down")

    def set(self, key, value, nx=False, ex=None):
        self._guard()
        self.calls.append(("set", key))
        if nx and key in self.strings:
            return False
        self.strings[key] = str(value)
        if ex:
            self.expiry[key] = int(ex)
        return True

    def get(self, key):
        self._guard()
        return self.strings.get(key)

    def delete(self, *keys):
        self._guard()
        return sum(int(self.strings.pop(key, None) is not None) for key in keys)

    def zadd(self, key, mapping):
        self._guard()
        zset = self.zsets.setdefault(key, {})
        for member, score in mapping.items():
            zset[str(member)] = float(score)
        return len(mapping)

    def zremrangebyscore(self, key, minimum, maximum):
        self._guard()
        lo = float("-inf") if minimum == "-inf" else float(minimum)
        hi = float("inf") if maximum == "+inf" else float(maximum)
        zset = self.zsets.setdefault(key, {})
        gone = [m for m, s in zset.items() if lo <= s <= hi]
        for m in gone:
            del zset[m]
        return len(gone)

    def zrangebyscore(self, key, minimum, maximum):
        self._guard()
        lo = float("-inf") if minimum == "-inf" else float(minimum)
        hi = float("inf") if maximum == "+inf" else float(maximum)
        return sorted((m for m, s in self.zsets.get(key, {}).items() if lo <= s <= hi),
                      key=lambda m: self.zsets[key][m])

    def expire(self, key, ttl):
        self._guard()
        self.z_ttl[key] = int(ttl)
        return True

    def pipeline(self):
        return _Pipe(self)


class _Pipe:
    def __init__(self, owner):
        self.owner = owner
        self.queue: list = []

    def __getattr__(self, name):
        real = getattr(self.owner, name)

        def enqueue(*args, **kwargs):
            self.queue.append((real, args, kwargs))
        return enqueue

    def execute(self):
        return [fn(*args, **kwargs) for fn, args, kwargs in self.queue]


def _sighting(switch_id, mac, port=1, role="user", name="GE0/0/1"):
    return Sighting(switch_id=switch_id, port_ifindex=port, port_name=name,
                    role=role, mac=mac)


class KeyShapeTests(unittest.TestCase):
    def test_terminal_event_keys_on_port(self):
        key = event_dedupe.key_for("settle", 1, {
            "event_type": "unauthorized", "mac": "aa", "switch_id": 1, "port_ifindex": 7})
        self.assertEqual(key, "netpulse:evt:unauth:settle:1:aa:7")

    def test_non_terminal_event_ignores_polling_switch(self):
        """**无位置事件不再按台分键**（2026-11-24 翻转，见方案 §四）。

        旧口径用「本轮轮询的那一台」当台号段，理由是「否则跨台互相吞」；
        实际数据证明那个理由是错的：同一个未授权 MAC 在 N 台上做逐设备轮询，
        每台产出的一行**业务字段完全相同**（`switch_id` 从未落库），
        聚合掉的那些行与留下的那行在告警页上不可区分。
        """
        event = {"event_type": "unauthorized", "mac": "aa",
                 "port_role": "unknown", "reason": "uplink_only"}
        key = "netpulse:evt:unauth:settle:0:aa:uplink_only"
        self.assertEqual(event_dedupe.key_for("settle", 320, event), key)
        self.assertEqual(event_dedupe.key_for("settle", 406, event), key,
                         "换一台轮询也必须是同一把键，否则倍数链原样还在")

    def test_reason_still_splits_the_unlocated_key(self):
        """`reason` 仍是槽位：`uplink_only` 与 `multi_port_same_switch` 是两件事。"""
        base = {"event_type": "unauthorized", "mac": "aa"}
        self.assertNotEqual(
            event_dedupe.key_for("settle", 1, dict(base, reason="uplink_only")),
            event_dedupe.key_for("settle", 1,
                                 dict(base, reason="multi_port_same_switch")))

    def test_unlocated_key_gets_the_long_ttl(self):
        """**TTL 双档**：无位置 21600、有位置 3600，**两者必须不同**。"""
        self.assertEqual(event_dedupe.TTL_UNLOCATED_SEC, 21600)
        r = FakeRedis()
        located = {"event_type": "unauthorized", "mac": "aa", "switch_id": 1,
                   "port_ifindex": 7}
        unlocated = {"event_type": "unauthorized", "mac": "bb", "reason": "uplink_only"}
        event_dedupe.filter_events(r, 1, [located, unlocated], source="settle")
        self.assertEqual(r.expiry["netpulse:evt:unauth:settle:1:aa:7"], 3600)
        self.assertEqual(r.expiry["netpulse:evt:unauth:settle:0:bb:uplink_only"], 21600)

    def test_decision_unlocated_collapses_to_zero_too(self):
        """decision 侧的无位置事件同一条规则；有位置那批期望值不变。"""
        self.assertEqual(
            event_dedupe.key_for("decision", 320,
                                 {"event_type": "uplink_only", "mac": "aa"}),
            "netpulse:evt:unauth:decision:0:aa:uplink_only")
        self.assertEqual(
            event_dedupe.key_for("decision", 406,
                                 {"event_type": "uplink_only", "mac": "aa"}),
            "netpulse:evt:unauth:decision:0:aa:uplink_only")

    def test_settle_source_ignores_other_event_types(self):
        """settle 侧只去重 `unauthorized`；**多去重一类是漏报**。"""
        for et in ("mac_flap", "offline", "move"):
            self.assertIsNone(event_dedupe.key_for("settle", 1, {"event_type": et, "mac": "aa"}))

    def test_decision_source_keys_on_reason(self):
        """decision 侧的 `event_type` 本身就是判定原因，整批同一条规则。"""
        key = event_dedupe.key_for("decision", 1, {"event_type": "skipped_not_access",
                                                   "mac": "aa", "switch_id": 1,
                                                   "port_ifindex": 7})
        self.assertEqual(key, "netpulse:evt:unauth:decision:1:aa:7")

    def test_two_sources_never_share_a_key(self):
        """合成一把会把判定侧吃掉：settle 一行 + decision 一行，**每小时各一条**。"""
        event = {"event_type": "unauthorized", "mac": "aa", "switch_id": 1, "port_ifindex": 7}
        self.assertNotEqual(event_dedupe.key_for("settle", 1, event),
                            event_dedupe.key_for("decision", 1, event))

    def test_ttl_matches_the_alert_channel(self):
        """与 §27 的 `alert_digest.DEDUPE_TTL_SEC` 同值，不许一处 1 小时、一处每轮。"""
        from netpulse import alert_digest
        self.assertEqual(event_dedupe.TTL_SEC, alert_digest.DEDUPE_TTL_SEC)


class FilterTests(unittest.TestCase):
    def test_second_round_is_dropped(self):
        r = FakeRedis()
        events = [{"event_type": "unauthorized", "mac": "aa", "switch_id": 1,
                   "port_ifindex": 7}]
        claims: list[str] = []
        kept, dropped = event_dedupe.filter_events(
            r, 1, events, source="settle", claims=claims)
        self.assertEqual((len(kept), dropped), (1, 0))
        kept2, dropped2 = event_dedupe.filter_events(
            r, 1, events, source="settle", claims=claims)
        self.assertEqual((len(kept2), dropped2), (0, 1))
        self.assertEqual(claims, ["netpulse:evt:unauth:settle:1:aa:7"])
        self.assertEqual(r.expiry[claims[0]], 3600)

    def test_explicit_ttl_overrides_every_key(self):
        """显式 `ttl_sec` 覆盖**全部**键（两档都改）——观测/压测用的那个口子。"""
        r = FakeRedis()
        events = [{"event_type": "unauthorized", "mac": "aa", "switch_id": 1,
                   "port_ifindex": 7},
                  {"event_type": "unauthorized", "mac": "bb", "reason": "uplink_only"}]
        event_dedupe.filter_events(r, 1, events, source="settle", ttl_sec=60)
        self.assertEqual(set(r.expiry.values()), {60})

    def test_port_change_writes_again(self):
        r = FakeRedis()
        base = {"event_type": "unauthorized", "mac": "aa", "switch_id": 1}
        kept_a, _ = event_dedupe.filter_events(
            r, 1, [dict(base, port_ifindex=7)], source="settle")
        kept_b, _ = event_dedupe.filter_events(
            r, 1, [dict(base, port_ifindex=8)], source="settle")
        self.assertEqual(len(kept_a), 1)
        self.assertEqual(len(kept_b), 1, "换口就是另一件事，不许被上一口吃掉")

    def test_flap_and_offline_are_never_deduped(self):
        r = FakeRedis()
        events = [{"event_type": "mac_flap", "mac": "aa"},
                  {"event_type": "offline", "mac": "bb"}]
        kept, dropped = event_dedupe.filter_events(r, 1, events, source="settle")
        self.assertEqual((len(kept), dropped), (2, 0))

    def test_broken_redis_writes_anyway(self):
        """与 §27 同一口径：**重复的代价小于漏报**。"""
        r = FakeRedis(broken=True)
        events = [{"event_type": "unauthorized", "mac": "aa", "switch_id": 1,
                   "port_ifindex": 7}]
        claims: list[str] = []
        kept, dropped = event_dedupe.filter_events(r, 1, events, source="settle",
                                                   claims=claims)
        self.assertEqual((len(kept), dropped), (1, 0))
        self.assertEqual(claims, [])

    def test_no_redis_client_is_no_dedupe(self):
        events = [{"event_type": "unauthorized", "mac": "aa", "switch_id": 1,
                   "port_ifindex": 7}]
        self.assertEqual(event_dedupe.filter_events(None, 1, events, source="settle"),
                         (events, 0))

    def test_event_without_mac_is_kept(self):
        r = FakeRedis()
        events = [{"event_type": "unauthorized", "switch_id": 1, "port_ifindex": 7}]
        kept, dropped = event_dedupe.filter_events(r, 1, events, source="settle")
        self.assertEqual((len(kept), dropped), (1, 0))

    def test_release_is_the_rollback_path(self):
        """回滚时必须能整体退回——否则「键占了、行没落库」= 这一小时没有这条告警。"""
        r = FakeRedis()
        events = [{"event_type": "unauthorized", "mac": "aa", "switch_id": 1,
                   "port_ifindex": 7}]
        claims: list[str] = []
        event_dedupe.filter_events(r, 1, events, source="settle", claims=claims)
        self.assertEqual(event_dedupe.release(r, claims), 1)
        kept, dropped = event_dedupe.filter_events(r, 1, events, source="settle",
                                                   claims=claims)
        self.assertEqual((len(kept), dropped), (1, 0), "退回之后下一轮照常报")


class FlapWindowTests(unittest.TestCase):
    """任务 2：窗口只记终端位置（判据与 `settle_switch` 用的是同一份 `terminal_places`）。"""

    def test_trunk_sightings_are_not_recorded(self):
        r = FakeRedis()
        sightings = [_sighting(320, "aa", port=42, role="unknown", name="Eth-Trunk1"),
                     _sighting(320, "bb", port=7, role="user", name="GE0/0/7")]
        remember_sightings(r, sightings, window_sec=300.0, now=1000.0)
        self.assertEqual(r.zsets.get(FLAP_KEY.format(mac="aa")), None,
                         "干道 sighting 不进窗口")
        self.assertEqual(list(r.zsets[FLAP_KEY.format(mac="bb")]), ["320"])

    def test_the_access_switch_can_still_locate_the_mac(self):
        """**跨两台的正例**：核心机只有干道、接入机有接入口 → 接入机不该看到 `others`。

        这条是 P0-4 的最小形状。旧写法（全量进窗口）会让接入机读到 `{320}`、
        判成 `mac_flap`：不改位置、不出 `unauthorized`、不投递阻断。
        """
        r = FakeRedis()
        remember_sightings(r, [_sighting(320, "aa", port=42, role="unknown",
                                        name="Eth-Trunk1")], window_sec=300.0, now=1000.0)
        recent = recent_switch_ids(r, {"aa"}, window_sec=300.0, now=1010.0)
        self.assertEqual(recent, {}, "核心机的干道 sighting 不该让别人判它搬家")

    def test_real_move_still_shows_in_the_window(self):
        """反向用例：另一台是在**接入口**看到的 → 窗口必须照记，`mac_flap` 判据不许废。"""
        r = FakeRedis()
        remember_sightings(r, [_sighting(111, "aa", port=3, role="user", name="GE0/0/3")],
                           window_sec=300.0, now=1000.0)
        self.assertEqual(recent_switch_ids(r, {"aa"}, window_sec=300.0, now=1010.0),
                         {"aa": {111}})

    def test_off_flag_keeps_the_old_shape(self):
        r = FakeRedis()
        remember_sightings(r, [_sighting(320, "aa", port=42, role="unknown",
                                        name="Eth-Trunk1")],
                           window_sec=300.0, now=1000.0, terminal_only=False)
        self.assertIn(FLAP_KEY.format(mac="aa"), r.zsets)

    def test_filter_uses_the_same_predicate_as_settlement(self):
        """**不许在窗口这一层另写一份角色白名单**——两份判据走散就是 W3-4 的成因。"""
        sightings = [_sighting(1, "aa", port=42, role="unknown", name="Eth-Trunk1"),
                     _sighting(1, "bb", port=9, role="uplink", name="GE0/0/9"),
                     _sighting(1, "cc", port=7, role="user", name="GE0/0/7")]
        kept = {item.mac for item in terminal_places(sightings)}
        r = FakeRedis()
        remember_sightings(r, sightings, window_sec=300.0, now=1000.0)
        self.assertEqual({mac.split(":")[-1] for mac in r.zsets}, kept)

    def test_window_ttl_survives_the_filter(self):
        r = FakeRedis()
        remember_sightings(r, [_sighting(1, "cc", port=7, role="user", name="GE0/0/7")],
                           window_sec=300.0, now=1000.0)
        self.assertEqual(r.z_ttl[FLAP_KEY.format(mac="cc")], 360)


class RuntimeFlagTests(unittest.TestCase):
    def setUp(self):
        self.saved = {k: os_environ_get(k) for k in
                      (runtime_flags.TERMINAL_ONLY, runtime_flags.EVENT_DEDUPE)}
        self.touched: list[str] = []

    def tearDown(self):
        import os
        for name in self.touched:
            os.environ.pop(name, None)
        for name, value in self.saved.items():
            if value is not None:
                os.environ[name] = value

    def _set(self, name, value):
        import os
        os.environ[name] = value
        self.touched.append(name)

    def test_empty_is_off(self):
        self._set(runtime_flags.TERMINAL_ONLY, "")
        self.assertFalse(runtime_flags.enabled_for(runtime_flags.TERMINAL_ONLY, 320))
        self.assertEqual(runtime_flags.describe(runtime_flags.TERMINAL_ONLY), "off")

    def test_all_is_on_for_every_switch(self):
        self._set(runtime_flags.TERMINAL_ONLY, "all")
        self.assertTrue(runtime_flags.enabled_for(runtime_flags.TERMINAL_ONLY, 9999))

    def test_id_list_is_pilot(self):
        self._set(runtime_flags.TERMINAL_ONLY, "320,406")
        self.assertTrue(runtime_flags.enabled_for(runtime_flags.TERMINAL_ONLY, 320))
        self.assertFalse(runtime_flags.enabled_for(runtime_flags.TERMINAL_ONLY, 111))

    def test_bad_entry_does_not_drop_the_whole_list(self):
        """坏值跳过、好的照常生效。丢掉整份 = 「以为开了其实没开」，那是静默失效。"""
        self._set(runtime_flags.TERMINAL_ONLY, "320,oops,406")
        self.assertTrue(runtime_flags.enabled_for(runtime_flags.TERMINAL_ONLY, 406))

    def test_missing_variable_is_off(self):
        import os
        os.environ.pop(runtime_flags.EVENT_DEDUPE, None)
        self.assertFalse(runtime_flags.enabled_for(runtime_flags.EVENT_DEDUPE, 320))


def os_environ_get(name):
    import os
    return os.environ.get(name)


if __name__ == "__main__":
    unittest.main()
