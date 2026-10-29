"""一轮采集的编排时序：逐台回调只入缓冲，五种终态收齐才结算一次。

## 判据为什么贴着真机夹具写

`fixtures/rounds_sequence_observed.json` 是**真机派生的相邻抓取**（5 台 × 2–3 个时间点，
进出 MAC 不是造的）。用它当两轮的输入，断言「上一轮还在、这一轮真机已经不在这张表里的
MAC」正好推进 `miss_rounds`——**验的是「演进对得上」，不是「我造的时序能跑通」**。

⚠ 那份夹具的 `caveat` 写明**间隔 3.5–9.5 分钟，不能用来标定 `MAC_AGING_SEC`**，
所以这里**只断言 miss_rounds 推进了 1 次**，不碰阈值公式；阈值由
`rounds_sequence.json`（synthetic 8 轮）那条线验。

## 这里守的是七条会「静默错」的时序

| # | 判据 | 违反后果 |
|---|---|---|
| 1 | 失败的交换机**不推进** `miss_rounds` | 一台 SNMP 超时就把全网终端推进离线 |
| 2 | 熔断设备**投递前已是终态**，且**不被取数** | 重复投递同一台，或永远等一台熔断的回来 |
| 3 | 上一轮没收齐 → `RoundBusy`，**不做任何取数** | 两轮结果混在一起结算 |
| 4 | 一台失败**不连坐**其余设备 | 一台坏设备拖垮整轮 |
| 5 | 结算**只吃本轮** sightings | 跨轮累积 → 已离线的 MAC 被判「在线」 |
| 6 | `not_ready` 归 `drop` **不归** `failure` | 探测覆盖率问题看起来像设备故障 |
| 7 | `last_collect_time` 只按 `success` 刷新 | 采集健康度（`2 × P`）判错 |
"""

import json
import unittest
from pathlib import Path

from netpulse.barrier import RoundBusy, RoundGate
from netpulse.collect_round import (
    FetchNotReady,
    RoundOutcome,
    run_round,
    start_round,
    terminal_of,
)
from netpulse.settlement import LedgerRow, Sighting, touch_last_collect
from netpulse.snmp_source import CollectionFailed

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "backend" / "tests" / "fixtures"
OBSERVED = "rounds_sequence_observed"


def load(name: str) -> dict:
    with open(FIXTURES / f"{name}.json", encoding="utf-8") as handle:
        return json.load(handle)


def sightings_of(snap: dict, switch_id: int, role: str = "user") -> list[Sighting]:
    """把一份真机抓取转成 sightings。**MAC 与 ifIndex 都取自原始 varbind**，不编。"""
    return [Sighting(switch_id=switch_id,
                     port_ifindex=int(entry["ifindex"]),
                     port_name=f"GE0/0/{entry['ifindex']}",
                     role=role,
                     mac=entry["mac"])
            for entry in snap["entries"]]


class Boom(Exception):
    """采集失败的替身。**不带 `reason`**——归类时按「未知即 failure」处理。

    刻意不写成 `Timeout` / `PartialWalk` 之类的类名：第一版实现就是拿
    `type(exc).__name__` 去查一张按 `reason` 建的表，结果全落进 `failure`，
    **超时被记成失败**。这条替身守住「没有 `reason` 就不猜」。
    """


def scripted(success: dict[int, list[Sighting]], calls: list[int]):
    """按 `switch_id` 返回预设 sightings；不在表里的抛 `Boom`。"""

    def fetch(switch_id: int) -> list[Sighting]:
        calls.append(switch_id)
        if switch_id not in success:
            raise Boom(f"device {switch_id}")
        return success[switch_id]

    return fetch


class TerminalTests(unittest.TestCase):
    """五种终态的归类与隔离。"""

    def test_a_failed_switch_does_not_advance_miss_rounds(self):
        """**本模块最要紧的一条**（判据 1）。

        台账行由上一轮成功建立，本轮这台采集失败 →
        它的 `miss_rounds` 必须**保持原值**，且状态不变。
        违反的话，一台交换机一次超时就会把它下面的终端推进离线。
        """
        seen = [Sighting(switch_id=1, port_ifindex=7, port_name="GE0/0/7",
                         role="user", mac="aa:bb:cc:dd:ee:01")]
        gate = RoundGate()
        ledger = [LedgerRow(mac="aa:bb:cc:dd:ee:01", current_switch_id=1,
                            current_port_ifindex=7)]

        first = run_round(start_round(gate, "r1", {1}),
                          fetch=scripted({1: seen}, []), ledger=ledger, period_sec=60,
                          whitelisted={"aa:bb:cc:dd:ee:01"})
        self.assertEqual(first.success_ids, {1})

        # 第二轮：设备采不到了，而且它**采失败**（不是「成功但表里没有这个 MAC」）
        failed = run_round(start_round(gate, "r2", {1}),
                           fetch=scripted({}, []), ledger=[LedgerRow(**r.__dict__)
                                                            for r in first.settled.rows.values()],
                           period_sec=60, whitelisted={"aa:bb:cc:dd:ee:01"})
        self.assertEqual(failed.terminals, {1: "failure"})
        row = failed.settled.rows["aa:bb:cc:dd:ee:01"]
        self.assertEqual(row.miss_rounds, 0, "采集失败的交换机把终端推进离线了")
        self.assertEqual(row.status, "online")

    def test_a_successful_empty_table_does_advance_miss_rounds(self):
        """与上一条**成对**：失败不推进，**成功但表里没有就推进**。

        两者只差「这一轮有没有读成功」。把它们混成一条，判据 1 就失去意义。
        """
        gate = RoundGate()
        ledger = [LedgerRow(mac="aa:bb:cc:dd:ee:01", current_switch_id=1,
                            current_port_ifindex=7)]
        outcome = run_round(start_round(gate, "r1", {1}), fetch=scripted({1: []}, []),
                            ledger=ledger, period_sec=60)
        self.assertEqual(outcome.terminals, {1: "success"})
        self.assertEqual(outcome.settled.rows["aa:bb:cc:dd:ee:01"].miss_rounds, 1)

    def test_one_failure_does_not_take_the_others_down(self):
        """判据 4。"""
        gate = RoundGate()
        calls: list[int] = []
        good = [Sighting(switch_id=2, port_ifindex=7, port_name="GE0/0/7",
                         role="user", mac="aa:bb:cc:dd:ee:02")]
        outcome = run_round(start_round(gate, "r1", {1, 2, 3}),
                            fetch=scripted({2: good}, calls), ledger=[], period_sec=60,
                            whitelisted={"aa:bb:cc:dd:ee:02"})
        self.assertEqual(outcome.terminals, {1: "failure", 2: "success", 3: "failure"})
        self.assertEqual(outcome.success_ids, {2})
        self.assertEqual(sorted(calls), [1, 2, 3], "有一台没被取数")

    def test_failure_types_are_classified_and_kept(self):
        """归类按异常自带的 **`reason`**，且 `skipped` 里要留原文（§4.3.3 三种失败长得一样）。

        这里用**真实的 `CollectionFailed`**（`snmp_source` 抛的），
        不造同款替身——替身会把「类名与 reason 的错配」藏起来。
        """
        def fetch(switch_id: int):
            if switch_id == 1:
                raise CollectionFailed("partial_walk", "② stop_reason=timeout")
            if switch_id == 2:
                raise CollectionFailed("timeout", "单包超过 30.0s 未返回")
            raise FetchNotReady("mac_source=unknown")

        outcome = run_round(start_round(RoundGate(), "r1", {1, 2, 3}),
                            fetch=fetch, ledger=[], period_sec=60)
        self.assertEqual(outcome.terminals,
                         {1: "failure", 2: "timeout", 3: "drop"})
        self.assertIn("stop_reason=timeout", outcome.skipped[1]["detail"])
        self.assertEqual(outcome.skipped[1]["reason"], "partial_walk")

    def test_terminal_classification_reads_reason_not_the_class_name(self):
        """**判据本身**：类名不参与归类。

        改个类名就静默改了终态归类，是最难发现的那类缺陷——
        `TimeoutError` 改名成 `DeviceTimeout`，所有超时瞬间变成「失败」，
        而没有任何测试会红。
        """
        class Timeout(Exception):
            pass

        self.assertEqual(terminal_of(Timeout("x")), "failure")
        self.assertEqual(terminal_of(CollectionFailed("timeout", "x")), "timeout")
        self.assertEqual(terminal_of(CollectionFailed("partial_walk", "x")), "failure")
        self.assertEqual(terminal_of(FetchNotReady("x")), "drop")
        self.assertEqual(terminal_of(CollectionFailed("brand_new_reason", "x")),
                         "failure", "表里没有的理由不许被当成 timeout")
        # 门控的两种不可达（§10.1）：**必须分开**，页面上是两句不同的话。
        self.assertEqual(terminal_of(CollectionFailed("unreachable", "x")), "unreachable")
        self.assertEqual(terminal_of(CollectionFailed("unreachable_snmp", "x")),
                         "unreachable_snmp")

    def test_not_ready_is_drop_not_failure(self):
        """判据 6：`not_ready` 说的是「我们还没准备好采它」，不是「采了没成」。"""
        outcome = run_round(start_round(RoundGate(), "r1", {1}),
                            fetch=lambda s: (_ for _ in ()).throw(
                                FetchNotReady("mac_source=unknown")),
                            ledger=[], period_sec=60)
        self.assertEqual(outcome.terminals, {1: "drop"})
        self.assertEqual(outcome.skipped[1]["reason"], "not_ready")

    def test_only_success_refreshes_last_collect_time(self):
        """判据 7。采集健康度看 `last_collect_time` 是否超过 `2 × P`，判错就误报离线。"""
        outcome = RoundOutcome(round_id="r1", terminals={
            1: "success", 2: "failure", 3: "drop", 4: "timeout", 5: "unreachable"})
        self.assertEqual(touch_last_collect(outcome.terminals), {1})
        self.assertEqual(outcome.counts(),
                         {"success": 1, "failure": 1, "drop": 1, "timeout": 1,
                          "unreachable": 1})


class UnreachableTests(unittest.TestCase):
    """判据 2（2026-10-29 改写）：自动熔断已撤销，**没有投递前预置的终态**。

    每一台都要真的走一次门控：不可达是 `fetch` 抛 `CollectionFailed` 得来的终态，
    不是谁提前写好的。旧的 `CircuitTests` 守的是「熔断设备不被再取数」——
    那条判据随 §10.1 一并作废，这里守它的反面：**关机的台每轮都被试探**。
    """

    def test_unreachable_is_a_real_terminal_earned_by_the_gate(self):
        calls: list[int] = []

        def fetch(switch_id: int):
            calls.append(switch_id)
            if switch_id == 2:
                raise CollectionFailed("unreachable", "icmp_failed: exit=1")
            return [Sighting(switch_id=1, port_ifindex=7, port_name="GE0/0/7",
                             role="user", mac="aa:bb:cc:dd:ee:01")]

        outcome = run_round(start_round(RoundGate(), "r1", {1, 2}), fetch=fetch,
                            ledger=[], period_sec=60)
        self.assertEqual(calls, [1, 2], "门控不通过的台也必须被试探一次")
        self.assertEqual(outcome.terminals, {1: "success", 2: "unreachable"})
        self.assertEqual(outcome.success_ids, {1}, "不可达不是成功")
        self.assertTrue(outcome.ready)

    def test_an_all_unreachable_round_settles_with_nobody_advancing(self):
        """全网都不可达：sightings 为空，谁也不该推进 miss_rounds。"""
        def fetch(_switch_id):
            raise CollectionFailed("unreachable", "icmp_failed: exit=1")

        outcome = run_round(start_round(RoundGate(), "r1", {1, 2}), fetch=fetch,
                            ledger=[LedgerRow(mac="aa:bb:cc:dd:ee:01",
                                              current_switch_id=1,
                                              current_port_ifindex=7)],
                            period_sec=60)
        self.assertTrue(outcome.ready)
        self.assertEqual(outcome.settled.rows["aa:bb:cc:dd:ee:01"].miss_rounds, 0)

    def test_unknown_terminal_is_rejected(self):
        """`circuit` 已随熔断删除；终态集合之外的值一律拒绝。"""
        barrier = start_round(RoundGate(), "r1", {1})
        with self.assertRaises(ValueError):
            barrier.mark(1, "circuit")


class GateTests(unittest.TestCase):
    """判据 3：上一轮没收齐就不投下一轮，且**一步都不做**。"""

    def test_busy_gate_raises_before_any_fetch(self):
        gate = RoundGate()
        open_round = start_round(gate, "r1", {1, 2})
        open_round.mark(1, "success")
        with self.assertRaises(RoundBusy):
            start_round(gate, "r2", {1, 2})
        self.assertEqual(gate.current.round_id, "r1", "被拒的一轮却顶掉了当前轮")

    def test_a_settled_round_lets_the_next_one_start(self):
        gate = RoundGate()
        first = start_round(gate, "r1", {1})
        first.mark(1, "success")
        second = start_round(gate, "r2", {1})
        self.assertEqual(second.round_id, "r2")


class ObservedSequenceTests(unittest.TestCase):
    """真机多轮：**演进对得上**，不是「我造的时序能跑通」。"""

    def setUp(self):
        self.observed = load(OBSERVED)
        self.devices = self.observed["devices"]
        self.period = 60

    def _round(self, gate, snap_index, *, succeed=True):
        """按真机抓取跑一轮：所有设备读 `snaps[snap_index]`。"""
        data = {}
        for device in self.devices:
            snaps = device["snaps"]
            if snap_index >= len(snaps):
                continue
            data[device["switch_id"]] = sightings_of(snaps[snap_index],
                                                      device["switch_id"])

        def fetch(switch_id: int):
            if not succeed:
                raise Boom("device down")
            return data[switch_id]

        ids = set(data)
        ledger = getattr(self, "_ledger", [])
        outcome = run_round(start_round(gate, f"r{snap_index}", ids),
                            fetch=fetch, ledger=ledger, period_sec=self.period,
                            whitelisted={item.mac for items in data.values()
                                         for item in items})
        self._ledger = [LedgerRow(**row.__dict__)
                        for row in outcome.settled.rows.values()]
        return outcome

    def test_the_second_observed_snapshot_advances_exactly_the_placed_removed_macs(self):
        gate = RoundGate()
        self._ledger = []
        first = self._round(gate, 0)
        second = self._round(gate, 1)

        removed = set()
        for device in self.devices:
            if len(device["snaps"]) >= 2:
                removed.update(device["diffs"][0]["removed"])
        self.assertTrue(removed, "夹具里没有 removed，真机相邻抓取不可能一条都不变")

        # 推进需要三个条件同时成立：
        #   ① 真机观察到它离开了它原来那台；② 上一轮**有归属**（没被 mac_flap 吞掉）；
        #   ③ 本轮**全网都看不到它**（离开 A 但出现在 B 上，属于移动，不推进）。
        placed = {mac for mac, row in first.settled.rows.items()
                  if row.current_switch_id is not None}
        still_seen = {item.mac for item in second.sightings}
        expected = (removed & placed) - still_seen
        self.assertTrue(expected, "这条夹具里没有「有归属且本轮消失」的样本，判据落空")

        advanced = {mac for mac, row in second.settled.rows.items()
                    if row.miss_rounds == 1}
        self.assertEqual(advanced, expected,
                         "推进的 MAC 集合与「真机观察到消失且有归属」的集合不一致")

        # 仍在表里的，一个都不许推进
        still_there = {item.mac for item in second.sightings}
        for mac in still_there:
            self.assertEqual(second.settled.rows[mac].miss_rounds, 0, mac)
            self.assertEqual(second.settled.rows[mac].status, "online")

    def test_absent_macs_seen_on_two_switches_get_no_owner_and_never_go_offline(self):
        """**真机上 31 条离开的 MAC 里 29 条属于这一类**（2026-10-16 实测分布）。

        `settle` 对「同时出现在 ≥2 台交换机」的 MAC 写 `mac_flap` 事件后
        **直接 `continue`，不给它 `current_switch_id`**。于是下一轮它不在任何表里时，
        推进循环的 `row.current_switch_id not in success_ids` 成立 → **跳过**。

        这不是缺陷，是「没有归属就没有离线判定」；但它有一条必须钉住的后果：
        **flap MAC 永远不会变成 `offline`**——它每一轮要么被看到（`miss_rounds` 清零、
        写 `mac_flap`），要么因为无归属而完全不推进。**离线判定与抖动告警是两条独立出口。**

        写成用例是因为真机数据里这一类占绝对多数（29/31）：把它当边角情况，
        判据就会在生产上大面积落空。
        """
        gate = RoundGate()
        self._ledger = []
        first = self._round(gate, 0)
        second = self._round(gate, 1)

        removed = set()
        for device in self.devices:
            if len(device["snaps"]) >= 2:
                removed.update(device["diffs"][0]["removed"])
        flapped = {event["mac"] for event in first.settled.events
                   if event["event_type"] == "mac_flap"}
        unowned = removed - {mac for mac, row in first.settled.rows.items()
                             if row.current_switch_id is not None}
        self.assertTrue(unowned, "夹具里没有「消失且无归属」的样本")
        self.assertLessEqual(unowned, flapped, "无归属的 MAC 不全是 flap 来的")
        self.assertGreater(len(unowned), len(removed) // 2,
                            "真机上这一类若不是多数，这条分布结论就该重写")
        for mac in unowned:
            self.assertEqual(second.settled.rows[mac].miss_rounds, 0,
                             "无归属的 MAC 被推进了")
            self.assertEqual(second.settled.rows[mac].status, "online")

    def test_macs_added_by_the_device_show_up_as_appear(self):
        gate = RoundGate()
        self._ledger = []
        self._round(gate, 0)
        second = self._round(gate, 1)
        added = set()
        for device in self.devices:
            if len(device["snaps"]) >= 2:
                added.update(device["diffs"][0]["added"])
        appeared = {h["mac"] for h in second.settled.history
                    if h["change_type"] == "appear"}
        self.assertTrue(appeared & added, "真机新出现的 MAC 没被记成 appear")

    def test_three_snapshot_devices_stay_in_every_rounds_denominator(self):
        """三段快照那台（2612）在**每一轮**都在分母里。

        这里只钉住分母：`miss_rounds` 的累计与阈值由 `SyntheticSequenceTests` 验。
        之所以单独钉这一条，是因为 `_round` **只把有那一段快照的设备放进本轮**——
        分母算错时它会静默变成「这轮没采它」，而现象只是「某些 MAC 不推进」。
        """
        gate = RoundGate()
        self._ledger = []
        for index in range(3):
            outcome = self._round(gate, index)
        three_snap = {d["switch_id"] for d in self.devices if len(d["snaps"]) >= 3}
        self.assertTrue(three_snap, "夹具里没有三段快照的设备")
        self.assertEqual(set(outcome.terminals) & three_snap, three_snap)


class SyntheticSequenceTests(unittest.TestCase):
    """阈值与累计：用 `rounds_sequence.json`（synthetic 8 轮）。

    那份夹具的 `caveat` 写明「MAC/VLAN/端口取自真机，**轮的进出是造出来的**」，
    所以它只用来验**阈值与累计**；「真机就是这样演进的」由 `ObservedSequenceTests`
    负责。**两条线互补，不要互换**——拿 observed 那份验阈值会在第 3.5 分钟就错。

    8 轮的场景是：1–4 稳定，5–6 一个 MAC 连续缺席，7 它又回来，**8 本轮采集失败**。
    """

    def setUp(self):
        fixture = load("rounds_sequence")
        self.rounds = fixture["rounds"]
        self.leaver = fixture["leaver"]
        self.period = fixture["threshold_hint"]["period_sec"]
        self.limit = fixture["threshold_hint"]["offline_rounds"]
        self.ledger: list[LedgerRow] = []

    def _sightings(self, index: int) -> list[Sighting]:
        return [Sighting(switch_id=1, port_ifindex=row["port"],
                         port_name=f"GE0/0/{row['port']}", role="user", mac=row["mac"])
                for row in self.rounds[index]["rows"]]

    def _play(self, gate, index: int):
        """按夹具跑第 index 轮；`completed=False` 的那轮**当失败**，不给 sightings。"""
        spec = self.rounds[index]
        round_id = f"r{spec['round']}"
        if spec["completed"]:
            outcome = run_round(start_round(gate, round_id, {1}),
                                fetch=scripted({1: self._sightings(index)}, []),
                                ledger=self.ledger, period_sec=self.period,
                                whitelisted={row["mac"] for row in spec["rows"]})
        else:
            outcome = run_round(start_round(gate, round_id, {1}),
                                fetch=scripted({}, []), ledger=self.ledger,
                                period_sec=self.period)
        # **两个分支都要把台账传下去**：第一版只在失败分支写了这一行，
        # 于是「成功轮」的台账永远是空的——`miss_rounds` 从 0 起步，
        # 累计类判据全部落空，而失败轮反倒「看起来对」。
        self.ledger = [LedgerRow(**row.__dict__)
                       for row in outcome.settled.rows.values()]
        return outcome

    def test_two_absences_accumulate_and_a_return_resets_them(self):
        gate = RoundGate()
        self.ledger = []
        for index in range(4):
            self._play(gate, index)
        self.assertEqual(self._play(gate, 4).settled.rows[self.leaver].miss_rounds, 1)
        sixth = self._play(gate, 5)
        self.assertEqual(sixth.settled.rows[self.leaver].miss_rounds, 2)
        self.assertEqual(sixth.settled.rows[self.leaver].status, "online",
                         "两轮不该判离线")
        seventh = self._play(gate, 6)
        self.assertEqual(seventh.settled.rows[self.leaver].miss_rounds, 0)
        self.assertEqual(seventh.settled.rows[self.leaver].status, "online")

    def test_a_failed_round_changes_nothing_at_all(self):
        """第 8 轮是 `completed=False`（残表）——**不增不减、不刷新 `last_collect_time`**。

        这是 AGENTS.md 第一条不可回退约束的落点：
        把残表当失败之外的东西，会让一台超时的交换机把它下面的终端推进离线。
        """
        gate = RoundGate()
        self.ledger = []
        last_ok = None
        for index in range(7):
            last_ok = self._play(gate, index)
        before = {mac: (row.miss_rounds, row.status,
                        row.current_switch_id, row.current_port_ifindex)
                  for mac, row in last_ok.settled.rows.items()}

        failed = self._play(gate, 7)
        self.assertEqual(failed.terminals, {1: "failure"})
        after = {mac: (row.miss_rounds, row.status, row.current_switch_id,
                       row.current_port_ifindex)
                 for mac, row in failed.settled.rows.items()}
        self.assertEqual(after, before, "采集失败的一轮改了台账")
        self.assertEqual(touch_last_collect(failed.terminals), set(),
                         "失败的轮次也刷新了 last_collect_time")

    def test_offline_needs_the_full_six_rounds(self):
        """阈值 = `ceil(300/60)+1 = 6`（夹具 `threshold_hint`）。第 5 轮不进离线，第 6 轮进。"""
        gate = RoundGate()
        self.ledger = []
        self._play(gate, 0)
        absent_rows = self._sightings(5)          # 第 6 轮的表：leaver 不在里面
        state: list = []
        for _ in range(5):
            outcome = run_round(start_round(gate, "absent", {1}),
                                fetch=scripted({1: absent_rows}, []),
                                ledger=self.ledger, period_sec=self.period,
                                whitelisted={item.mac for item in absent_rows})
            # **台账必须一轮一轮往下传**：只传第一轮的结果时，每轮都是从
            # 「0 次缺席」的台账重新开始，`miss_rounds` 永远是 1。
            self.ledger = [LedgerRow(**row.__dict__)
                           for row in outcome.settled.rows.values()]
            state.append((outcome.settled.rows[self.leaver].miss_rounds,
                          outcome.settled.rows[self.leaver].status))
        self.assertEqual([count for count, _ in state], [1, 2, 3, 4, 5])
        self.assertTrue(all(status == "online" for _, status in state),
                        "不到阈值就判离线了")

        last = run_round(start_round(gate, "absent6", {1}),
                         fetch=scripted({1: absent_rows}, []),
                         ledger=self.ledger, period_sec=self.period,
                         whitelisted={item.mac for item in absent_rows})
        self.assertEqual(last.settled.rows[self.leaver].miss_rounds, 6)
        self.assertEqual(last.settled.rows[self.leaver].status, "offline")
        self.assertIn({"mac": self.leaver, "change_type": "disappear"},
                      last.settled.history)

    def test_a_failed_round_after_several_good_ones_advances_nothing(self):
        """连着几轮正常之后**读失败**那一轮：一条都不许推进。"""
        gate = RoundGate()
        self.ledger = []
        for index in range(4):
            self._play(gate, index)
        failed = self._play(gate, 7)          # 第 8 轮是 `completed=False`
        self.assertEqual(failed.terminals, {1: "failure"})
        self.assertTrue(
            all(row.miss_rounds == 0 for row in failed.settled.rows.values()),
            "这一轮全失败，却仍有台账行被推进")


class BoundarySettlementTests(unittest.TestCase):
    """判据 5：结算只吃**本轮** sightings，不跨轮累积。"""

    def test_this_rounds_sightings_only(self):
        gate = RoundGate()
        first = [Sighting(switch_id=1, port_ifindex=7, port_name="GE0/0/7",
                          role="user", mac="aa:bb:cc:dd:ee:01")]
        run_round(start_round(gate, "r1", {1}), fetch=scripted({1: first}, []),
                  ledger=[], period_sec=60, whitelisted={"aa:bb:cc:dd:ee:01"})
        second = run_round(start_round(gate, "r2", {1}), fetch=scripted({1: []}, []),
                           ledger=[LedgerRow(mac="aa:bb:cc:dd:ee:01",
                                             current_switch_id=1,
                                             current_port_ifindex=7)],
                           period_sec=60)
        self.assertEqual(second.sightings, [], "第二轮的 sightings 里混进了上一轮的东西")
        self.assertEqual(second.settled.rows["aa:bb:cc:dd:ee:01"].miss_rounds, 1)

    def test_run_round_never_enqueues_enforcement(self):
        """**自动阻断必须晚于结算**（AGENTS.md）。本模块不投递，只交出结果。"""
        outcome = run_round(start_round(RoundGate(), "r1", {1}),
                            fetch=scripted({1: [
                                Sighting(switch_id=1, port_ifindex=7,
                                         port_name="GE0/0/7", role="user",
                                         mac="aa:bb:cc:dd:ee:01")]}, []),
                            ledger=[], period_sec=60)
        self.assertTrue(outcome.settled.events)
        self.assertTrue(all(event["enqueue_enforce"] is False
                            for event in outcome.settled.events),
                        "settle 里出现了可入队的阻断事件；投递必须由调用方在结算后决定")


if __name__ == "__main__":
    unittest.main()