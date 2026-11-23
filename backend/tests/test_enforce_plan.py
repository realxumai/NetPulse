"""阻断判定的判据：**护栏、降级、跳过理由**。不连设备、不写库。

## 每条判据的形状

enforce 这条链最容易出的错是**静默放过**而不是误阻断：漏判护栏会下发一条不该下的命令，
而判据写不出来。下面的用例按「**它拦住的是什么**」组织：

| 判据 | 拦住的事 |
|---|---|
| 只有 `role='user'` 能进队列 | `uplink`/`trusted`/`phone`/`ap`/`unknown` 被下发 |
| 策略查不到端口时 `role` 记 `unknown` | 「库里查不到端口」被当成 `user` |
| 端口行缺失不放过 | 同上 |
| `suspect_cascade` / `enforce_suppressed` / `mac_flap` 分别跳过 | 级联误伤、抖动期误阻断 |
| 端口名与该台配置块名都不互认时跳过 | 名字进不了接口视图还去下发（`Wrong parameter`，一条命令都发不出去） |
| 护栏在策略之前 | `global` 策略先把 `uplink` 排进队列 |
| 停用的动作（`isolate_vlan`）**不下发任何命令** | 把「停用」悄悄执行成断链路 |
| 已有未释放成功记录且仍有效 | 重复下发 |
| 同一记录但运行态已回启动配置 | 漂移被当成「已阻断」而不写 `block_drift` |
| 全部 uplink / 同台多口 | 被当成「位置不明就不管」 |
| **本模块不写 `block_records`** | 没有设备确认却插了记录 |

## 「不写 `block_records`」怎么验

不验「它没调某个函数」（那是白盒，且改个函数名就失真），
而是验**接口面上有没有能写记录的入口**：全模块导出的东西里没有 store/session 参数。
`dir()` 那一行会在有人后来加上落库时判红。
"""

import unittest

from netpulse.enforce_plan import (
    BLOCKABLE_ROLE,
    Decision,
    EnforcePlan,
    plan_round,
    resolve_policy,
)
from netpulse.settlement import PortState, Sighting, settle


def unauthorized(mac, switch_id=1, ifindex=7, role="user", **extra):
    event = {"event_type": "unauthorized", "mac": mac, "enqueue_enforce": False,
             "port_role": role}
    if switch_id is not None:
        event.update({"switch_id": switch_id, "port_ifindex": ifindex})
    event.update(extra)
    return event


class Policy:
    """策略替身。只带判定用到的列。"""

    def __init__(self, scope_type, action="shutdown", switch_id=None,
                 port_ifindex=None, policy_id=1, isolate_vlan_id=None):
        self.id = policy_id
        self.scope_type = scope_type
        self.action = action
        self.switch_id = switch_id
        self.port_ifindex = port_ifindex
        self.isolate_vlan_id = isolate_vlan_id


def port(switch_id=1, ifindex=7, role="user", *, cascade=False, suppressed=False,
         threshold=5, link_type=None, allowed_vlans=None, name=None):
    return PortState(switch_id=switch_id, port_ifindex=ifindex, role=role,
                     port_name=name, mac_count_threshold=threshold,
                     suspect_cascade=cascade,
                     enforce_suppressed=suppressed,
                     link_type=link_type, allowed_vlans=allowed_vlans)


def plan(events, **kwargs):
    kwargs.setdefault("ports", [port()])
    kwargs.setdefault("policies", [Policy("global", "shutdown")])
    return plan_round(events, **kwargs)


class GuardrailTests(unittest.TestCase):
    """护栏：白名单式，只有 `user` 能进队列。"""

    def test_only_user_ports_can_reach_the_queue(self):
        """非 user 角色一个都不许进队列（V5-P0-4 引入的白名单式护栏）。"""
        for role in ("uplink", "downlink", "trusted", "phone", "ap", "unknown", "management"):
            with self.subTest(role=role):
                decision = plan([unauthorized("aa:bb:cc:dd:ee:01", role=role)],
                                ports=[port(role=role)]).for_mac("aa:bb:cc:dd:ee:01")
                self.assertFalse(decision.enqueues)
                self.assertEqual(decision.reason, "skipped_protected")

    def test_the_guardrail_runs_before_policy_selection(self):
        """护栏必须**在策略之前**。

        否则一个 `isolate_vlan` 的 global 策略会在角色检查之前把 `uplink` 排进队列
        ——策略是配置，角色是现场事实，**现场事实优先**。
        """
        events = [unauthorized("aa:bb:cc:dd:ee:01", role="uplink")]
        decision = plan(events, ports=[port(role="uplink")],
                        policies=[Policy("global", "isolate_vlan")]).for_mac(
                            "aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.reason, "skipped_protected")
        self.assertIsNone(decision.policy_id, "被护栏拦下的却已经选好了策略")

    def test_a_missing_port_row_is_treated_as_unknown_never_user(self):
        """**库里查不到这个端口 != 这是个 user 口。**

        写成 `role = port.role if port else "user"` 的话，端口表没登记过的那些
        端口会**整体获得阻断资格**——而护栏的全部作用就是「没确认的默认不给」。
        """
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01", role="user")],
                        ports=[]).for_mac("aa:bb:cc:dd:ee:01")
        self.assertFalse(decision.enqueues)
        self.assertEqual(decision.reason, "skipped_protected")
        self.assertEqual(decision.port_role, "unknown")

    def test_nested_port_dict_keys_are_rejected(self):
        """传 `switch_id -> {ifindex: PortState}` 这种嵌套字典要**当场报错**。

        静默落空的后果很隐蔽：每个端口都变成「查不到」→ 按 `unknown` 全部放过，
        **护栏整体失效且不报错**——正是 V4-P0-4 引入护栏要防的那类。
        """
        with self.assertRaises(ValueError):
            plan([unauthorized("aa:bb:cc:dd:ee:01")],
                 ports={1: {7: port()}})


class SuppressionTests(unittest.TestCase):
    def test_suspect_cascade_blocks_the_queue(self):
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        ports=[port(cascade=True)]).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.reason, "skipped_cascade")
        self.assertIn("suspect_cascade", decision.detail)

    def test_enforce_suppressed_blocks_the_queue(self):
        """§5.7 的人工抑制位。**它与级联是两条独立的抑制**，都要过。"""
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        ports=[port(suppressed=True)]).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.reason, "skipped_cascade")
        self.assertIn("enforce_suppressed", decision.detail)

    def test_a_flapping_mac_is_never_blocked(self):
        """抖动期**不允许阻断**：它到底在哪个端口都不确定，按某一处下发就是把不确定当确定。"""
        events = [unauthorized("aa:bb:cc:dd:ee:01"),
                  {"event_type": "mac_flap", "mac": "aa:bb:cc:dd:ee:01"}]
        decision = plan(events).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.reason, "skipped_flap")

    def test_another_macs_flap_does_not_protect_this_one(self):
        """护栏是**按 MAC** 的，不是按端口的——一整台交换机都在抖不等于这端口安全。"""
        events = [unauthorized("aa:bb:cc:dd:ee:01"),
                  {"event_type": "mac_flap", "mac": "aa:bb:cc:dd:ee:02"}]
        decision = plan(events).for_mac("aa:bb:cc:dd:ee:01")
        self.assertTrue(decision.enqueues)


class PolicySelectionTests(unittest.TestCase):
    """V7 §5.2 第 1–3 条。"""

    def test_port_beats_switch_beats_global(self):
        policies = [Policy("global", "shutdown", policy_id=1),
                    Policy("switch", "shutdown", switch_id=1, policy_id=2),
                    Policy("port", "shutdown", switch_id=1, port_ifindex=7, policy_id=3)]
        self.assertEqual(resolve_policy(policies, 1, 7).id, 3)
        self.assertEqual(resolve_policy(policies, 1, 9).id, 2)
        self.assertEqual(resolve_policy(policies, 99, 9).id, 1)

    def test_no_policy_means_alert_not_block(self):
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        policies=[]).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.kind, "alert")
        self.assertEqual(decision.reason, "no_policy")

    def test_action_alert_never_enqueues(self):
        """默认动作是 `alert`。**没有策略显式要求阻断时，绝不能自己阻断。**"""
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        policies=[Policy("global", "alert")]).for_mac(
                            "aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.kind, "alert")
        self.assertEqual(decision.action_taken, None)

    def test_disabled_policies_must_not_reach_the_selector(self):
        """`enabled=false` 的策略不进 `policies` 入参。

        钉在调用方而不是判定层：判定层只认传进来的那条，**若在这里再判一次 enabled，
        就是第二次判定**——两处各判一次迟早走散。
        """
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        policies=[]).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.reason, "no_policy")


class IsolateActionTests(unittest.TestCase):
    """★ `isolate_vlan` 2026-11-19 恢复（P3，V7 §5.2 恢复条件②）。

    恢复不等于放行一切：目标 VLAN 必须有效；不在 `BLOCK_ACTIONS` 的动作仍一律跳过。
    """

    def test_isolate_policy_with_target_is_queued(self):
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        policies=[Policy("global", "isolate_vlan",
                                         isolate_vlan_id=3500)]).for_mac(
                            "aa:bb:cc:dd:ee:01")
        self.assertTrue(decision.enqueues)
        self.assertEqual(decision.requested_action, "isolate_vlan")
        self.assertEqual(decision.action_taken, "isolate_vlan")

    def test_isolate_without_valid_target_is_skipped(self):
        for target in (None, 0, 4095, "3500", True):
            with self.subTest(target=target):
                decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                                policies=[Policy("global", "isolate_vlan",
                                                 isolate_vlan_id=target)]).for_mac(
                                    "aa:bb:cc:dd:ee:01")
                self.assertFalse(decision.enqueues)
                self.assertEqual(decision.reason, "isolate_vlan_missing")

    def test_unknown_actions_are_still_skipped(self):
        for action in ("reboot", "erase"):
            with self.subTest(action=action):
                decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                                policies=[Policy("global", action)]).for_mac(
                                    "aa:bb:cc:dd:ee:01")
                self.assertFalse(decision.enqueues)
                self.assertEqual(decision.reason, "action_disabled")

    def test_shutdown_is_still_queued(self):
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        policies=[Policy("global", "shutdown")]).for_mac(
                            "aa:bb:cc:dd:ee:01")
        self.assertTrue(decision.enqueues)
        self.assertEqual(decision.action_taken, "shutdown")
        self.assertEqual(decision.requested_action, "shutdown")

    def test_the_action_whitelist_holds_alert_shutdown_and_isolate(self):
        from netpulse.checks import BLOCK_ACTIONS

        # 2026-11-19 恢复 isolate（P3）；默认动作仍是 alert，shutdown 仍只在
        # 有策略命中且过完护栏时才发。
        self.assertEqual(set(BLOCK_ACTIONS), {"alert", "shutdown", "isolate_vlan"})


class PortTypeGuardTests(unittest.TestCase):
    """2026-10-21：**trunk / hybrid 端口不自动阻断**（计划 `2026-10-21-shutdown-first` 第 3 步）。

    起因：`shutdown` 路径原先只认 `role='user'`，而 `isolate_vlan` 的预检里
    才查 `link_type='access'`。一条 `global` 的 shutdown 策略遇上**被误标成
    `user` 的下联 trunk**，后果是整段下游断网。
    """

    def test_trunk_and_hybrid_never_reach_the_queue(self):
        for link_type in ("trunk", "hybrid"):
            with self.subTest(link_type=link_type):
                decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                                ports=[port(link_type=link_type)]).for_mac(
                                    "aa:bb:cc:dd:ee:01")
                self.assertFalse(decision.enqueues)
                self.assertEqual(decision.reason, "skipped_not_access")

    def test_trunk_allow_pass_also_holds_it_back(self):
        """`port trunk allow-pass vlan` 出现就说明是 trunk，即使 link-type 那行没打印。"""
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        ports=[port(allowed_vlans="177 241")]).for_mac(
                            "aa:bb:cc:dd:ee:01")
        self.assertFalse(decision.enqueues)
        self.assertEqual(decision.reason, "skipped_not_access")

    def test_missing_link_type_is_treated_as_access(self):
        """VRP 上**没写 `port link-type` 就是 access**，不能要求显式 `access`。

        全库 917 个 `link_type IS NULL`，绝大多数就是这种默认 access 口；
        按「不是 access 就拒绝」会把它们全误伤。
        """
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        ports=[port(link_type=None)]).for_mac("aa:bb:cc:dd:ee:01")
        self.assertTrue(decision.enqueues)

    def test_the_guard_runs_before_policy_selection(self):
        """护栏在策略之前：**现场事实优先于策略配置**。"""
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        ports=[port(link_type="trunk")],
                        policies=[Policy("global", "shutdown")]).for_mac(
                            "aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.reason, "skipped_not_access")

    def test_a_port_row_that_is_missing_is_never_blocked(self):
        """端口行缺失 = 没纳管，**没有阻断资格**。"""
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")], ports=[]).for_mac(
            "aa:bb:cc:dd:ee:01")
        self.assertFalse(decision.enqueues)
        self.assertEqual(decision.reason, "skipped_protected")

    def test_an_aggregate_port_is_never_blocked(self):
        """聚合/干道口永不下发（2026-10-26，W3-4）。

        `Eth-Trunk<N>` 的 `link_type` 我们从来没采过（恒 `NULL`），上面那两条 trunk
        判据对它**完全失效**；而一条干道上压着几十上百个下游 MAC（2895 的
        `Eth-Trunk1` 上是 218 个）。**即使有人把它标成 `user`，也一条命令都不发。**
        """
        for name in ("Eth-Trunk1", "Bridge-Aggregation12"):
            with self.subTest(name=name):
                decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                                ports=[port(link_type=None, name=name)]).for_mac(
                                    "aa:bb:cc:dd:ee:01")
                self.assertFalse(decision.enqueues)
                self.assertEqual(decision.reason, "skipped_not_access")


class PortNameGuardTests(unittest.TestCase):
    """2026-10-21：**下发用的端口名必须进得了这台设备的接口视图**（§5.1 端口名自检）。

    起因是两台真机实测方向**相反**：

    - 2815（`V200R021C10SPC600`）：`interface GE0/0/18` → `Wrong parameter`，**要全名**；
    - 407（`V600R023C00SPC500`）：`interface GigabitEthernet1/0/1` → `Wrong parameter`，**要短名**。

    所以判据是**设备配置原文里的块名**（`display current-configuration` 下那行 `interface X`），
    **不是「全名」**——把任一方归一化成全名都会把另一方改坏。
    名字匹配用 `name_keys` 长短互认，这样「设备改名、备份还没刷新」能放行，
    而人工填的无关名字才拦得住。
    """

    def _plan(self, port_name, config_names, **kwargs):
        kwargs.setdefault("ports", [port()])
        kwargs.setdefault("policies", [Policy("global", "shutdown")])
        plan = plan_round(
            [unauthorized("aa:bb:cc:dd:ee:01", **({"port_name": port_name}
                                                  if port_name is not None else {}))],
            config_names=config_names, **kwargs)
        return plan.for_mac("aa:bb:cc:dd:ee:01")

    def test_no_block_names_at_all_means_no_check(self):
        """**没传块名就不校验**（缺数据不判）。

        本函数不碰库，数据由有 session 的调用方给；离线单测、离线重放、
        还没做过配置备份的台都落在这一支。**宁可少拦一层**：名字真错时执行器
        会响亮失败（回显解析记 `result=failed`），而误拒的代价是**本该阻断的口没被阻断**。
        """
        self.assertTrue(self._plan("GE0/0/5", None).enqueues)
        self.assertTrue(self._plan("GE0/0/5", {}).enqueues)

    def test_a_switch_without_a_backup_is_not_checked(self):
        """这台没有备份（块名集合缺项）= 不校验，别拿别的台的备份顶。"""
        decision = self._plan("GE0/0/5", {99: frozenset(["GigabitEthernet0/0/5"])})
        self.assertTrue(decision.enqueues)

    def test_an_exact_match_reaches_the_queue(self):
        """名字与块名逐字相等 → 放行（全库体检 2469/2469 就是这一支）。"""
        decision = self._plan("GigabitEthernet0/0/5",
                              {1: frozenset(["GigabitEthernet0/0/5"])})
        self.assertTrue(decision.enqueues)

    def test_a_short_name_matching_its_long_form_is_accepted(self):
        """**库里是全名、备份块名是短名** → 放行（设备改名、备份还没刷新的那一轮）。"""
        decision = self._plan("GigabitEthernet0/0/5", {1: frozenset(["GE0/0/5"])})
        self.assertTrue(decision.enqueues)

    def test_a_long_name_matching_its_short_form_is_accepted(self):
        """**库里是短名、备份块名是全名** → 同样放行（判据是互认，不是方向）。"""
        decision = self._plan("GE0/0/5", {1: frozenset(["GigabitEthernet0/0/5"])})
        self.assertTrue(decision.enqueues)

    def test_the_407_shape_is_accepted_because_short_is_correct_there(self):
        """**407（V600R023）上短名才是对的**——真机实测：短名读回 9 行配置，
        全名报 `Wrong parameter`。这条用例防的是「按 2815 的经验把 407 改成全名」。"""
        decision = self._plan("GE1/0/1",
                              {407: frozenset(["Vlanif1", "GE1/0/1", "GE1/0/24"])})
        self.assertTrue(decision.enqueues)

    def test_a_name_that_matches_no_block_is_held_back(self):
        """与所有块名都不互认（比如登记时手滑填的名字）→ 拦住，不投递。"""
        decision = self._plan("port_five",
                              {1: frozenset(["GigabitEthernet0/0/5", "Vlanif1"])})
        self.assertFalse(decision.enqueues)
        self.assertEqual(decision.reason, "skipped_port_name_mismatch")
        self.assertIsNone(decision.policy_id, "被名字校验拦下却已经选好了策略")
        self.assertIn("port_five", decision.detail)

    def test_an_empty_port_name_is_left_to_the_executor(self):
        """名字为空**不在这里判**：执行器有专门的 `no_port_name`，
        在两处各判一次会让「谁负责」变模糊。"""
        decision = self._plan("", {1: frozenset(["GigabitEthernet0/0/5"])})
        self.assertTrue(decision.enqueues)

    def test_the_guard_runs_before_policy_selection(self):
        """校验在策略之前：名字都用不了，就不该选好策略再作废。"""
        decision = self._plan("port_five", {1: frozenset(["GigabitEthernet0/0/5"])})
        self.assertEqual(decision.reason, "skipped_port_name_mismatch")
        self.assertIsNone(decision.policy_id)


class QuotaTests(unittest.TestCase):
    """单台单轮上限：超出部分**只记告警，不投递**（2026-10-21 新增）。"""

    def _events(self, count, switch_id=1):
        return [unauthorized(f"aa:bb:cc:dd:ee:{i:02x}", switch_id=switch_id,
                             ifindex=7 + i) for i in range(count)]

    def _ports(self, count, switch_id=1):
        return [port(switch_id=switch_id, ifindex=7 + i) for i in range(count)]

    def test_the_sixth_port_on_one_switch_is_held_back(self):
        result = plan_round(self._events(6), ports=self._ports(6),
                            policies=[Policy("global", "shutdown")])
        self.assertEqual(len(result.enqueue), 5)
        held = [d for d in result.decisions if d.reason == "skipped_quota"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].kind, "skip")
        self.assertIsNone(held[0].action_taken)

    def test_the_quota_is_counted_per_switch(self):
        result = plan_round(self._events(6, 1) + self._events(6, 2),
                            ports=self._ports(6, 1) + self._ports(6, 2),
                            policies=[Policy("global", "shutdown")])
        self.assertEqual(len(result.enqueue), 10)

    def test_the_quota_does_not_swallow_the_alert(self):
        """超限的端口**仍要出现在告警里**——`decision_events` 不看 kind。"""
        from netpulse.collect_worker import decision_events

        result = plan_round(self._events(6), ports=self._ports(6),
                            policies=[Policy("global", "shutdown")])
        rows = decision_events(result)
        self.assertEqual(len(rows), 6)
        self.assertTrue(any(row["event_type"] == "skipped_quota" for row in rows))


class AlreadyBlockedTests(unittest.TestCase):
    """V7 §5.2 第 5 条。"""

    KEY = (1, 7)

    def test_already_blocked_means_do_not_send_again(self):
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        open_blocks={self.KEY: True},
                        block_effect={self.KEY: True}).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.kind, "skip")
        self.assertEqual(decision.reason, "already_blocked")

    def test_drift_is_reported_and_the_record_stays_unreleased(self):
        """运行态已回启动配置 = `block_drift`，**不是「已阻断」**。

        把它算成 `already_blocked` 的后果：有人手工把端口带回来了，
        系统却认为阻断仍然生效而不再下发，**用户一直在线且没有任何告警**。
        """
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        open_blocks={self.KEY: True},
                        block_effect={self.KEY: False}).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.kind, "drift")
        self.assertEqual(decision.reason, "block_drift")

    def test_block_effect_absent_is_treated_as_still_blocked(self):
        """查不到阻断效果时按「仍在阻断」处理：**多发一次比少发现一次漂移安全**。

        反过来（缺省当没阻断）会在每轮重复下发同一条命令。
        """
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                        open_blocks={self.KEY: True}).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.reason, "already_blocked")

    def test_drift_is_only_announced_once_then_reblock_is_allowed(self):
        """§5.2 第 5 条：漂移「下一轮允许再入队」。

        **不传 `drift_announced` 就会每轮都报漂移、永远不重投**——
        端口被人手工带回启动配置后，系统只会一直告警，不会恢复阻断。
        """
        first = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                     open_blocks={self.KEY: True},
                     block_effect={self.KEY: False}).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(first.kind, "drift")
        again = plan([unauthorized("aa:bb:cc:dd:ee:01")],
                     open_blocks={self.KEY: True},
                     block_effect={self.KEY: False},
                     drift_announced={self.KEY}).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(again.kind, "enqueue")
        self.assertEqual(again.action_taken, "shutdown")


class NoPositionTests(unittest.TestCase):
    """事件带不了位置的两种情形，**原因必须分开记**。"""

    def test_uplink_only_sightings(self):
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01", switch_id=None,
                                      role="unknown", reason="uplink_only")],
                        ports=[]).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.reason, "uplink_only")
        self.assertFalse(decision.enqueues)

    def test_several_non_uplink_ports_on_one_switch(self):
        decision = plan([unauthorized("aa:bb:cc:dd:ee:01", switch_id=None,
                                      role="unknown", reason="multi_port_same_switch")],
                        ports=[]).for_mac("aa:bb:cc:dd:ee:01")
        self.assertEqual(decision.reason, "multi_port_same_switch")

    def test_settle_reports_which_of_the_two_it_was(self):
        """**从 `settle` 一路验到判定层**，不手工造事件。

        `settle` 产出的事件以前不带位置，判定层根本看不到端口——
        「uplink 上的未授权 MAC 只写告警」这条语义压根没人执行过。
        """
        uplink_only = settle(
            rows=[], sightings=[Sighting(switch_id=1, port_ifindex=1, port_name="X",
                                         role="uplink", mac="aa:bb:cc:dd:ee:01")],
            success_ids={1}, period_sec=60)
        event = uplink_only.events[0]
        self.assertEqual(event["event_type"], "unauthorized")
        self.assertIsNone(event.get("switch_id"))
        self.assertEqual(event["reason"], "uplink_only")
        self.assertEqual(
            plan_round(event and [event]).for_mac("aa:bb:cc:dd:ee:01").reason,
            "uplink_only")
        downlink_only = settle(
            rows=[], sightings=[Sighting(switch_id=1, port_ifindex=2, port_name="D",
                                         role="downlink", mac="aa:bb:cc:dd:ee:02")],
            success_ids={1}, period_sec=60)
        self.assertEqual(downlink_only.events[0]["reason"], "uplink_only")

        same_switch = settle(
            rows=[], sightings=[
                Sighting(switch_id=1, port_ifindex=7, port_name="A", role="user",
                         mac="aa:bb:cc:dd:ee:01"),
                Sighting(switch_id=1, port_ifindex=8, port_name="B", role="user",
                         mac="aa:bb:cc:dd:ee:01"),
            ], success_ids={1}, period_sec=60)
        event = next(e for e in same_switch.events
                     if e["event_type"] == "unauthorized")
        self.assertEqual(event["reason"], "multi_port_same_switch")
        self.assertIsNone(event.get("switch_id"))

    def test_a_normal_single_port_event_carries_the_port(self):
        settled = settle(
            rows=[], sightings=[Sighting(switch_id=1, port_ifindex=7, port_name="GE0/0/7",
                                         role="user", mac="aa:bb:cc:dd:ee:01")],
            success_ids={1}, period_sec=60)
        event = next(e for e in settled.events if e["event_type"] == "unauthorized")
        self.assertEqual((event["switch_id"], event["port_ifindex"]), (1, 7))
        self.assertEqual(event["port_role"], "user")
        self.assertEqual(event["port_name"], "GE0/0/7")


class NoBlockRecordTests(unittest.TestCase):
    """V7 §5.6 第 3 条：**没有设备确认就不写 `block_records`。**

    不验「它没调某个函数」（改个函数名就失真），而是验**接口面上没有落库入口**。
    """

    def test_the_module_offers_no_way_to_write_a_block_record(self):
        import netpulse.enforce_plan as module

        for name in dir(module):
            lowered = name.lower()
            self.assertNotIn("session", lowered, f"{name} 看起来能落库")
            self.assertNotIn("store", lowered, f"{name} 看起来能落库")
            self.assertNotIn("persist", lowered, f"{name} 看起来能落库")
            self.assertNotIn("commit", lowered, f"{name} 看起来能落库")

    def test_alert_and_skip_have_no_action_taken(self):
        """纯告警与 `skipped_*` **连动作都不该有**。

        有 `action_taken` 就意味着有东西会拿它去下发，而 §5.6 第 3 条明确
        「纯告警、`skipped_*` 和 `block_drift` 不写 `block_records`」。

        四个出口各造一个（第一版只造了两个，而其中一个其实会入队——
        断言挂在错误的出口上，**红灯看着对、其实没验到**）。

        `no_policy` 用**另一台交换机**来造：第一版传的是 global 策略，
        它匹配所有端口，那个出口**压根没被造出来**，
        结果 counts 少一项、报错指向"某个出口的判定变了"，把真病因指错了方向。
        """
        result = plan_round([
            unauthorized("aa:bb:cc:dd:ee:01", role="uplink"),        # skipped_protected
            unauthorized("aa:bb:cc:dd:ee:02", ifindex=8),             # skipped_cascade
            unauthorized("aa:bb:cc:dd:ee:03", switch_id=2, ifindex=9),  # no_policy
            unauthorized("aa:bb:cc:dd:ee:04", ifindex=10),            # already_blocked
            unauthorized("aa:bb:cc:dd:ee:05", ifindex=11),            # block_drift
        ], ports=[port(role="uplink"), port(ifindex=8, cascade=True),
                  port(switch_id=2, ifindex=9), port(ifindex=10),
                  port(ifindex=11)],
            policies=[Policy("switch", "shutdown", switch_id=1)],
            open_blocks={(1, 10): True, (1, 11): True},
            block_effect={(1, 10): True, (1, 11): False})
        self.assertEqual(result.counts(),
                         {"skip": 3, "alert": 1, "drift": 1},
                         "四个出口没各造到一个，或某个出口的判定变了")
        for mac in ("aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02", "aa:bb:cc:dd:ee:03",
                    "aa:bb:cc:dd:ee:04", "aa:bb:cc:dd:ee:05"):
            self.assertIsNone(result.for_mac(mac).action_taken, mac)
        self.assertEqual(result.enqueue, [])


class PlanShapeTests(unittest.TestCase):
    def test_every_unauthorized_event_yields_exactly_one_decision(self):
        """**一条不多一条不少**——漏掉的那些就是静默放过。"""
        events = [unauthorized(f"aa:bb:cc:dd:ee:0{n}", ifindex=n)
                  for n in range(1, 6)]
        result = plan_round(events, ports=[port(ifindex=n) for n in range(1, 6)],
                            policies=[Policy("global", "shutdown")])
        self.assertEqual(len(result.decisions), len(events))
        self.assertEqual(len(result.enqueue), 5)
        self.assertEqual(result.counts(), {"enqueue": 5})

    def test_admission_exempt_switch_is_not_enqueued_even_if_role_is_user(self):
        result = plan_round(
            [unauthorized("aa:bb:cc:dd:ee:01")],
            ports=[port()],
            policies=[Policy("global", "shutdown")],
            admission_exempt={1},
        )
        self.assertEqual(result.enqueue, [])
        self.assertEqual(result.for_mac("aa:bb:cc:dd:ee:01").reason, "skipped_protected")
        self.assertEqual(result.for_mac("aa:bb:cc:dd:ee:01").detail, "admission_exempt=1")

    def test_mac_flap_events_never_become_decisions(self):
        result = plan_round([{"event_type": "mac_flap", "mac": "aa:bb:cc:dd:ee:01"}],
                            policies=[Policy("global", "shutdown")])
        self.assertEqual(result.decisions, [])

    def test_empty_events_give_an_empty_plan(self):
        """空表**不是错误**，也不是「全网无事」——它就是没有候选。"""
        result = plan_round([], policies=[Policy("global", "shutdown")])
        self.assertIsInstance(result, EnforcePlan)
        self.assertEqual(result.decisions, [])
        self.assertEqual(result.enqueue, [])


if __name__ == "__main__":
    unittest.main()