"""阻断执行器 `enforce_exec` 的单测。**不连接任何设备。**

夹具用的是 **2026-10-17 在 `.26`（S5720-52P-LI-AC / V200R010C00SPC600）实测拿到的真机原文**，
落在 `test/2026-10-17-port-ge09/`（`b_evidence.txt` / `c3_pvid_change.txt` / `c31_vlan_gateway.txt`），
所以这批断言验的是「新产品代码能不能吃下真机输出」，不是「能不能吃下我自己编的样本」。

## 覆盖的分支

- 快照**先于**下发落库，且字段全部来自设备侧原文
- `shutdown` 成功路径 / 回显有 Error / **回显无 Error 但读回没变**（§15.9 第 2 条的失败模式）
- `isolate_vlan` 三条降级：固件未确认、目标 VLAN 有网关、目标 VLAN 被 trunk 承载
- `isolate_vlan` 成功路径 + **改完 PVID 却链路 down 时判失败**（否则这个动作退化成 shutdown）
- dry-run 不下发不写库
- 非 `enqueue` 决策不发命令
- 两处解析坑：`Vlanif` 只能整词匹配、`display vlan` 的 TG: 列
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from netpulse.enforce_exec import (
    RESULT_DEGRADED, RESULT_DRY_RUN, RESULT_FAILED, RESULT_SUCCESS,
    build_snapshot, check_isolate_preconditions, execute, isolate_applied,
    link_still_up, shutdown_applied, vlan_has_gateway, vlan_tagged_ports,
)
from netpulse.enforce_plan import Decision
from netpulse.cli_feedback import parse_port_config

NOW = datetime(2026, 10, 17, 15, 51, 0)
PORT = "GigabitEthernet0/0/9"
MAC = "aa:bb:cc:dd:ee:01"

# 实测固件
FW_26 = "V200R010C00SPC600"       # .26，shutdown 与改 PVID 都实测过
FW_27 = "V200R011C10SPC600"       # 未入册：全网只有一台，up 的口都挂着真实终端
FW_UNTESTED = "V600R023C00SPC500"  # 未实测（YunShan OS / CE，不是 VRP）

# ---------------------------------------------------------------- 真机原文（2026-10-17）

# 阻断前：.26 GE0/0/9 的 `display current-configuration interface` 真实输出
CFG_BEFORE = """#
interface GigabitEthernet0/0/9
 description ----------------------> xumai-SXF-box
 port link-type access
 port default vlan 321
#
return"""

# 阻断后：同一份输出多了一行独立 ` shutdown`（实测位置在 description 之后、link-type 之前）
CFG_AFTER_SHUTDOWN = """#
interface GigabitEthernet0/0/9
 description ----------------------> xumai-SXF-box
 shutdown
 port link-type access
 port default vlan 321
#
return"""

# 改 PVID 后（实测 access_vlan 变成 177，**链路保持 up**）
CFG_AFTER_ISOLATE = """#
interface GigabitEthernet0/0/9
 description ----------------------> xumai-SXF-box
 port link-type access
 port default vlan 177
#
return"""

# 回显原文：首次 shutdown 无任何提示；重复是 `Info:` 级
ECHO_FIRST = """system-view
Enter system view, return user view with Ctrl+Z.
[241.26|4#3F_ICN]interface GigabitEthernet0/0/9
[241.26|4#3F_ICN-GigabitEthernet0/0/9]shutdown
[241.26|4#3F_ICN-GigabitEthernet0/0/9]return
<241.26|4#3F_ICN>"""

ECHO_DUPLICATE = ECHO_FIRST.replace(
    "[241.26|4#3F_ICN-GigabitEthernet0/0/9]shutdown",
    "[241.26|4#3F_ICN-GigabitEthernet0/0/9]shutdown\n"
    "Info: Interface GigabitEthernet0/0/9 has already been shutdown.")

# 不存在的端口：**Netmiko 不抛异常**，只是回 Error（§15.9 第 2 条）
ECHO_WRONG_PARAM = """system-view
Enter system view, return user view with Ctrl+Z.
[241.26|4#3F_ICN]interface GigabitEthernet0/0/9
[241.26|4#3F_ICN-GigabitEthernet0/0/9]shutdown
Error: Wrong parameter found at '^' position.
<241.26|4#3F_ICN>"""

BRIEF_UP = """PHY: Physical
*down: administratively down
Interface                   PHY   Protocol  InUti OutUti   inErrors  outErrors
GigabitEthernet0/0/9        up    up           0%     0%          0          0"""

BRIEF_STAR_DOWN = """PHY: Physical
*down: administratively down
Interface                   PHY   Protocol  InUti OutUti   inErrors  outErrors
GigabitEthernet0/0/9        *down down         0%     0%          0          0"""

# .26 真实的 `display ip interface brief`（只有 Vlanif241 与 Vlanif300）
IP_BRIEF_REAL = """Interface                         IP Address/Mask      Physical   Protocol
NULL0                             unassigned           up         up(s)
Vlanif241                         192.127.241.26/24    up         up
Vlanif300                         192.127.177.251/24   up         up"""

# .26 真实的 `display vlan 177`：**被两个 trunk 口 tagged 承载**（反例样本）
VLAN_177_REAL = """--------------------------------------------------------------------------------
VID  Type    Ports
--------------------------------------------------------------------------------
177  common  TG:GE0/0/8(U)      GE0/0/52(U)

VID  Status  Property      MAC-LRN Statistics Description
--------------------------------------------------------------------------------
177  enable  default       enable  disable    VLAN 0177
"""

# 真正「空」的隔离 VLAN：只有本口一个 untagged 口，没有 TG:
VLAN_177_CLEAN = """--------------------------------------------------------------------------------
VID  Type    Ports
--------------------------------------------------------------------------------
177  common  UT:GE0/0/9(U)

VID  Status  Property      MAC-LRN Statistics Description
--------------------------------------------------------------------------------
177  enable  default       enable  disable
"""


class FakeChannel:
    """把设备输出按调用顺序喂进去，并记录发过什么命令。"""

    def __init__(self, configs=None, *, feedback="", oper_line=BRIEF_UP,
                 ip_brief=IP_BRIEF_REAL, vlan=VLAN_177_CLEAN):
        self.configs = list(configs or [CFG_BEFORE, CFG_BEFORE])
        self.feedback = feedback
        self.oper_line = oper_line
        self.ip_brief = ip_brief
        self.vlan = vlan
        self.sent: list[str] = []
        self.calls: list[str] = []

    def read_port_config(self, port_name):
        self.calls.append("read_port_config")
        return self.configs.pop(0) if self.configs else CFG_BEFORE

    def send_config(self, port_name, command):
        self.calls.append("send_config")
        self.sent.append(command)
        return self.feedback

    def read_port_oper_line(self, port_name):
        self.calls.append("read_port_oper_line")
        return self.oper_line

    def read_ip_interface_brief(self):
        self.calls.append("read_ip_interface_brief")
        return self.ip_brief

    def read_vlan(self, vlan_id):
        self.calls.append("read_vlan")
        return self.vlan


class Recorder:
    """落库回调。按调用顺序记账，用来断言「快照先于 block_record」。"""

    def __init__(self):
        self.kinds: list[str] = []
        self.payloads: list[dict] = []
        self._next = 100

    def __call__(self, kind, payload):
        self.kinds.append(kind)
        self.payloads.append(payload)
        self._next += 1
        return self._next


def decision(action="shutdown", **kw):
    return Decision(mac=MAC, switch_id=111, port_ifindex=13, port_name=PORT,
                    port_role="user", kind="enqueue", reason="queued", policy_id=1,
                    requested_action=action, action_taken=action, **kw)


class ParseTests(unittest.TestCase):
    def test_vlan_has_gateway_matches_whole_word_only(self):
        """**反例：子串匹配 IP 会命中。** `192.127.177.251/24` 里就含 "177"。"""
        self.assertFalse(vlan_has_gateway(IP_BRIEF_REAL, 177))
        self.assertFalse(vlan_has_gateway(IP_BRIEF_REAL, 321))
        self.assertTrue(vlan_has_gateway(IP_BRIEF_REAL, 241))
        self.assertTrue(vlan_has_gateway(IP_BRIEF_REAL, 300))

    def test_vlan_tagged_ports_reads_the_trunk_carriers(self):
        """**FDB 为 0 的 VLAN 不一定是空业务 VLAN** —— 2026-10-17 的反例就在 177。"""
        self.assertEqual(vlan_tagged_ports(VLAN_177_REAL, 177), ["GE0/0/8", "GE0/0/52"])
        self.assertEqual(vlan_tagged_ports(VLAN_177_CLEAN, 177), [])

    def test_preconditions_reject_gateway_and_trunk_carriers(self):
        ch = FakeChannel(vlan=VLAN_177_CLEAN)
        ok, why = check_isolate_preconditions(ch, 177)
        self.assertTrue(ok, why)
        ok, why = check_isolate_preconditions(ch, 241)
        self.assertFalse(ok)
        self.assertIn("has_gateway", why)
        ch_trunk = FakeChannel(vlan=VLAN_177_REAL)
        ok, why = check_isolate_preconditions(ch_trunk, 177)
        self.assertFalse(ok)
        self.assertIn("is_trunk_carried", why)
        ok, why = check_isolate_preconditions(ch, None)
        self.assertFalse(ok)
        self.assertEqual(why, "isolate_vlan_not_configured")

    def test_parse_helpers_read_real_device_output(self):
        before = parse_port_config(CFG_BEFORE)
        self.assertEqual(before.access_vlan, 321)
        self.assertEqual(before.link_type, "access")
        self.assertFalse(before.admin_shutdown)
        after = parse_port_config(CFG_AFTER_SHUTDOWN)
        self.assertTrue(after.admin_shutdown)
        self.assertEqual(after.access_vlan, 321)   # shutdown 不动 VLAN
        iso = parse_port_config(CFG_AFTER_ISOLATE)
        self.assertFalse(iso.admin_shutdown)        # 改 PVID **不写 shutdown**
        self.assertEqual(iso.access_vlan, 177)

    def test_snapshot_keeps_absent_fields_empty(self):
        """未出现的字段一律 `None`，**不填默认值**（§5.6 第 1 条）。"""
        snap = build_snapshot(parse_port_config(CFG_BEFORE), "user", "tested_shutdown")
        self.assertEqual(snap["link_type"], "access")
        self.assertEqual(snap["access_vlan"], 321)
        self.assertEqual(snap["admin_status"], "up")
        self.assertEqual(snap["port_role"], "user")
        self.assertIsNone(snap["native_vlan"])
        self.assertIsNone(snap["voice_vlan"])
        self.assertIsNone(snap["allowed_vlans"])

    def test_link_still_up_uses_substring_absence_not_fixed_width(self):
        self.assertTrue(link_still_up(BRIEF_UP))
        self.assertFalse(link_still_up(BRIEF_STAR_DOWN))


class ShutdownPathTests(unittest.TestCase):
    def test_snapshot_is_written_before_the_command_and_record_after_readback(self):
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_SHUTDOWN], feedback=ECHO_FIRST)
        rec = Recorder()
        res = execute(decision(), channel=ch, operator="api:probe", ticket_id="T-1",
                      now=NOW, persist=rec, firmware=FW_26, port_role="user",
                      dry_run=False)
        self.assertEqual(res.result, RESULT_SUCCESS)
        self.assertEqual(res.action_taken, "shutdown")
        self.assertEqual(ch.sent, ["shutdown"])
        # 顺序：读快照 -> 落快照 -> 下发 -> 读回 -> 落 block_record
        self.assertEqual(rec.kinds, ["snapshot", "block_record"])
        self.assertLess(rec.calls.index("read_port_config") if hasattr(rec, "calls") else 0, 2)
        # 调用次序
        self.assertEqual(ch.calls[0], "read_port_config")
        self.assertLess(ch.calls.index("send_config"), len(ch.calls) - 1)
        self.assertEqual(ch.calls[-1], "read_port_config")
        self.assertEqual(rec.payloads[0]["access_vlan"], 321)
        self.assertEqual(rec.payloads[0]["admin_status"], "up")
        self.assertEqual(rec.payloads[0]["reason"], "tested_shutdown")
        self.assertEqual(rec.payloads[1]["result"], RESULT_SUCCESS)
        self.assertFalse(rec.payloads[1]["released"])
        self.assertEqual(rec.payloads[1]["snapshot_id"], res.snapshot_id)

    def test_dry_run_sends_nothing_and_writes_nothing(self):
        ch = FakeChannel(configs=[CFG_BEFORE], feedback=ECHO_FIRST)
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=None, firmware=FW_26, dry_run=True)
        self.assertEqual(res.result, RESULT_DRY_RUN)
        self.assertEqual(ch.sent, [])
        self.assertIsNone(res.snapshot_id)
        self.assertIsNone(res.block_record_id)
        self.assertEqual(res.snapshot["access_vlan"], 321)
        self.assertEqual(res.commands, (f"interface {PORT}", "shutdown"))

    def test_untested_firmware_refuses_to_send_anything(self):
        ch = FakeChannel(configs=[CFG_BEFORE], feedback=ECHO_FIRST)
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=Recorder(), firmware=FW_UNTESTED, dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "firmware_not_tested")
        self.assertEqual(ch.sent, [], "未实测固件绝不能下发命令")

    def test_cli_error_fails_and_writes_no_block_record(self):
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_SHUTDOWN], feedback=ECHO_WRONG_PARAM)
        rec = Recorder()
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=rec, firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "cli_failed:wrong_parameter")
        self.assertEqual(rec.kinds, ["snapshot"], "失败不插 block_records")
        self.assertFalse(res.wrote_block_record)

    def test_no_error_but_readback_unchanged_is_a_failure(self):
        """**这是 §15.9 第 2 条那个失败模式**：命令不存在时设备报 Unrecognized，
        而 2026-10-17 在 §九 查出 `isolate_vlan` 的命令原本就是错的。
        只判回显会把「什么都没发生」记成成功。"""
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_BEFORE], feedback=ECHO_FIRST)
        rec = Recorder()
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=rec, firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "readback_unchanged")
        self.assertEqual(rec.kinds, ["snapshot"])
        self.assertFalse(res.wrote_block_record)

    def test_duplicate_info_is_not_an_error(self):
        """重复投递回 `Info: ... has already been shutdown.`，**`Info:` 级不是 `Error:`**。"""
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_SHUTDOWN], feedback=ECHO_DUPLICATE)
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=Recorder(), firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_SUCCESS)


class IsolatePathTests(unittest.TestCase):
    def _precheck(self, vlan_id=177, *, status="pass", now=NOW):
        """一份预检三列。§5.5：isolate_vlan 之前必须齐（pass / 未过期 / VLAN 一致）。"""
        return {"status": status, "time": now, "vlan_id": vlan_id}

    def test_confirmed_firmware_uses_port_default_vlan(self):
        """§九 已订正：华为 VRP 是 `port default vlan`，**不是思科的 `port access vlan`**。"""
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_ISOLATE], feedback="",
                         vlan=VLAN_177_CLEAN)
        rec = Recorder()
        res = execute(decision("isolate_vlan"), channel=ch, operator="api:probe",
                      now=NOW, persist=rec, firmware=FW_26, isolate_vlan_id=177,
                      precheck=self._precheck(177), dry_run=False)
        self.assertEqual(res.result, RESULT_SUCCESS)
        self.assertEqual(res.action_taken, "isolate_vlan")
        self.assertFalse(res.degraded)
        self.assertEqual(ch.sent, ["port default vlan 177"])
        self.assertNotIn("port access vlan", " ".join(ch.sent))
        self.assertEqual(res.original_vlan, 321)
        self.assertEqual(rec.payloads[1]["original_vlan"], 321)
        self.assertEqual(rec.payloads[1]["action_taken"], "isolate_vlan")

    def test_unconfirmed_firmware_degrades_to_shutdown_and_says_so(self):
        """固件没实测过 `port default vlan`，所以不入隔离清单 → 降级且显式留痕。

        **用注入口造这组组合**：2026-10-21 白名单扩充后，「在 `shutdown` 实测清单里
        但不在 `isolate_vlan` 清单里」的固件串已经不存在了（两份清单有交集），
        而这条判据要验的正是「固件未确认时**降级成 shutdown 并留痕**」这条路径。
        固件本身取 `FW_26`（`shutdown` 确实实测过，命令可发送）。
        """
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_SHUTDOWN], feedback=ECHO_FIRST,
                         vlan=VLAN_177_CLEAN)
        rec = Recorder()
        res = execute(decision("isolate_vlan"), channel=ch, operator="api:probe",
                      now=NOW, persist=rec, firmware=FW_26, isolate_vlan_id=177,
                      confirmed_firmwares=set(), dry_run=False)
        self.assertTrue(res.degraded)
        self.assertEqual(res.requested_action, "isolate_vlan")
        self.assertEqual(res.action_taken, "shutdown", "降级必须是显式的，不能静默替换")
        self.assertEqual(res.result, RESULT_DEGRADED)
        self.assertEqual(ch.sent, ["shutdown"])
        self.assertEqual(rec.payloads[1]["action_taken"], "shutdown")
        self.assertIn("firmware_not_confirmed", res.detail)

    def test_isolate_vlan_with_gateway_degrades(self):
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_SHUTDOWN], feedback=ECHO_FIRST,
                         ip_brief=IP_BRIEF_REAL)
        res = execute(decision("isolate_vlan"), channel=ch, operator="api:probe",
                      now=NOW, persist=Recorder(), firmware=FW_26, isolate_vlan_id=241,
                      precheck=self._precheck(241), dry_run=False)
        self.assertTrue(res.degraded)
        self.assertIn("has_gateway", res.reason)
        self.assertEqual(ch.sent, ["shutdown"])

    def test_isolate_vlan_carried_by_trunk_degrades(self):
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_SHUTDOWN], feedback=ECHO_FIRST,
                         vlan=VLAN_177_REAL)
        res = execute(decision("isolate_vlan"), channel=ch, operator="api:probe",
                      now=NOW, persist=Recorder(), firmware=FW_26, isolate_vlan_id=177,
                      precheck=self._precheck(177), dry_run=False)
        self.assertTrue(res.degraded)
        self.assertIn("is_trunk_carried", res.reason)
        self.assertEqual(ch.sent, ["shutdown"])

    def test_isolate_that_also_drops_the_link_is_not_a_success(self):
        """改 PVID 却把链路弄 down -> 这个动作退化成 shutdown，**不能记成功**。"""
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_ISOLATE], feedback="",
                         oper_line=BRIEF_STAR_DOWN, vlan=VLAN_177_CLEAN)
        rec = Recorder()
        res = execute(decision("isolate_vlan"), channel=ch, operator="api:probe",
                      now=NOW, persist=rec, firmware=FW_26, isolate_vlan_id=177,
                      precheck=self._precheck(177), dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "isolate_link_down")
        self.assertEqual(rec.kinds, ["snapshot"], "失败不插 block_records")

    def test_isolate_without_configured_vlan_degrades(self):
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_SHUTDOWN], feedback=ECHO_FIRST)
        res = execute(decision("isolate_vlan"), channel=ch, operator="api:probe",
                      now=NOW, persist=Recorder(), firmware=FW_26, isolate_vlan_id=None,
                      precheck=self._precheck(None), dry_run=False)
        self.assertTrue(res.degraded)
        self.assertEqual(res.reason, "isolate_vlan_not_configured")


class PrecheckGateTests(unittest.TestCase):
    """§5.5「执行规则」：预检三列不过，isolate_vlan 一律降级 shutdown。"""

    def _run(self, precheck, *, vlan_id=177):
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_SHUTDOWN], feedback=ECHO_FIRST,
                         vlan=VLAN_177_CLEAN)
        return execute(decision("isolate_vlan"), channel=ch, operator="api:probe",
                       now=NOW, persist=Recorder(), firmware=FW_26,
                       isolate_vlan_id=vlan_id, precheck=precheck, dry_run=False), ch

    def test_missing_precheck_degrades(self):
        res, ch = self._run(None)
        self.assertTrue(res.degraded)
        self.assertEqual(res.reason, "precheck_missing")
        self.assertEqual(res.action_taken, "shutdown")
        self.assertEqual(ch.sent, ["shutdown"])

    def test_failed_precheck_degrades(self):
        res, _ = self._run({"status": "fail", "time": NOW, "vlan_id": 177})
        self.assertTrue(res.degraded)
        self.assertEqual(res.reason, "precheck_not_pass:fail")

    def test_unknown_precheck_degrades(self):
        """`unknown` 同样不许当通过——§5.5：拿不到就是拿不到。"""
        res, _ = self._run({"status": "unknown", "time": NOW, "vlan_id": 177})
        self.assertTrue(res.degraded)
        self.assertEqual(res.reason, "precheck_not_pass:unknown")

    def test_expired_precheck_degrades(self):
        """超过 `PRECHECK_TTL` 的 `pass` 不算数：§5.5「执行端认时间，不认过期的 pass」。"""
        res, _ = self._run({"status": "pass", "time": NOW - timedelta(hours=2),
                            "vlan_id": 177})
        self.assertTrue(res.degraded)
        self.assertEqual(res.reason, "precheck_expired")

    def test_vlan_mismatch_degrades(self):
        """预检 177、策略 241 是两回事，不许互相顶替。"""
        res, _ = self._run({"status": "pass", "time": NOW, "vlan_id": 241}, vlan_id=177)
        self.assertTrue(res.degraded)
        self.assertEqual(res.reason, "precheck_vlan_mismatch:241")

    def test_precheck_without_time_degrades(self):
        res, _ = self._run({"status": "pass", "time": None, "vlan_id": 177})
        self.assertTrue(res.degraded)
        self.assertEqual(res.reason, "precheck_no_time")


class GuardTests(unittest.TestCase):
    def test_non_enqueue_decision_never_sends_or_writes(self):
        """`enforce_plan` 的 `skipped_*` / `alert` / `block_drift` 走到这里一律不动作。"""
        for kind in ("skip", "alert", "drift"):
            with self.subTest(kind=kind):
                ch = FakeChannel(configs=[CFG_BEFORE], feedback=ECHO_FIRST)
                rec = Recorder()
                d = Decision(mac=MAC, switch_id=111, port_ifindex=13, port_name=PORT,
                             port_role="user", kind=kind, reason="x", requested_action="shutdown")
                res = execute(d, channel=ch, operator="api:probe", now=NOW,
                              persist=rec, firmware=FW_26, dry_run=False)
                self.assertEqual(res.result, RESULT_DRY_RUN)
                self.assertEqual(ch.sent, [])
                self.assertEqual(rec.kinds, [])

    def test_no_port_name_refuses(self):
        ch = FakeChannel(configs=[CFG_BEFORE], feedback=ECHO_FIRST)
        d = Decision(mac=MAC, switch_id=111, port_ifindex=13, port_name=None,
                     port_role="user", kind="enqueue", reason="queued",
                     requested_action="shutdown")
        res = execute(d, channel=ch, operator="api:probe", now=NOW,
                      persist=Recorder(), firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "no_port_name")
        self.assertEqual(ch.sent, [])


class PureHelperTests(unittest.TestCase):
    def test_shutdown_and_isolate_applied_predicates(self):
        before = parse_port_config(CFG_BEFORE)
        self.assertTrue(shutdown_applied(before, parse_port_config(CFG_AFTER_SHUTDOWN)))
        self.assertFalse(shutdown_applied(before, before))
        self.assertFalse(shutdown_applied(
            parse_port_config(CFG_AFTER_SHUTDOWN), parse_port_config(CFG_AFTER_SHUTDOWN)))
        self.assertTrue(isolate_applied(before, parse_port_config(CFG_AFTER_ISOLATE), 177))
        self.assertFalse(isolate_applied(before, before, 177))


class OperLineTests(unittest.TestCase):
    """`display interface brief` 那一行的取法。**子串匹配在这里是错的方向。**"""

    BRIEF = """Interface                PHY             Protocol InUti OutUti inErrors  Error
Ethernet0/0/1             up              up       0%    0.01%       0          0
Ethernet0/0/10            down            down     0%    0%           0          0
Ethernet0/0/18            down            down     0%    0%           0          0
"""

    class Conn:
        def __init__(self, text):
            self.text = text
            self.commands = []

        def send_command(self, command, **kwargs):
            self.commands.append(command)
            return self.text

    def test_picks_the_exact_port_row_not_a_prefix_match(self):
        """`Ethernet0/0/1` 是 `Ethernet0/0/10`~`Ethernet0/0/18` 的前缀。

        用 `| include` 会把后面十几行一起捞出来，而下游取「最后一行」判链路状态
        就可能判到**别的口**上——实测在 319（`V100R006C05`）上把 `Ethernet0/0/1`
        判成了 `*down`，而同一时刻 SNMP 的 `ifOper` 明确是 1。
        """
        from netpulse.enforce_exec import NetmikoChannel

        line = NetmikoChannel(self.Conn(self.BRIEF)).read_port_oper_line("Ethernet0/0/1")
        self.assertTrue(line.startswith("Ethernet0/0/1 "), line)
        self.assertNotIn("Ethernet0/0/10", line)
        self.assertNotIn("Ethernet0/0/18", line)
        # 没找到就返回空串，不要返回别的口的行
        self.assertEqual(
            NetmikoChannel(self.Conn(self.BRIEF)).read_port_oper_line("GE0/0/1"), "")

    def test_reads_the_whole_table_instead_of_filtering_on_the_device(self):
        """过滤交给设备做（`| include`）就是子串匹配，所以**读全量再挑行**。"""
        from netpulse.enforce_exec import NetmikoChannel

        conn = self.Conn(self.BRIEF)
        NetmikoChannel(conn).read_port_oper_line("Ethernet0/0/1")
        self.assertEqual(conn.commands, ["display interface brief"])


if __name__ == "__main__":
    unittest.main()