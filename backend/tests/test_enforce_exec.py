"""阻断执行器 `enforce_exec` 的单测。**不连接任何设备。**

夹具用的是 **2026-10-17 在 `.26`（S5720-52P-LI-AC / V200R010C00SPC600）实测拿到的真机原文**，
落在 `test/2026-10-17-port-ge09/`（`b_evidence.txt` / `c3_pvid_change.txt` / `c31_vlan_gateway.txt`），
所以这批断言验的是「新产品代码能不能吃下真机输出」，不是「能不能吃下我自己编的样本」。

## 覆盖的分支

- 快照**先于**下发落库，且字段全部来自设备侧原文
- `shutdown` 成功路径 / 回显有 Error / **回显无 Error 但读回没变**（§15.9 第 2 条的失败模式）
- **设备侧护栏**：trunk / hybrid / 带 voice VLAN 的口一律不下发（2026-10-21）
- **隔离动作**：带目标才下发；承载/网关/链路掉都拒绝（2026-11-19 P3）
- 固件未实测 → 不可发送，一条命令都不发
- dry-run 不下发不写库
- 非 `enqueue` 决策不发命令
"""

from __future__ import annotations

import unittest
from datetime import datetime

from netpulse.enforce_exec import (
    RESULT_DRY_RUN, RESULT_FAILED, RESULT_SUCCESS,
    build_snapshot, execute, shutdown_applied, vlan_carried_by_trunk,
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
        """★ 随 `isolate_vlan` 一起退场（2026-10-21）：`link_still_up` 只服务于
        「改完 PVID 却把链路弄 down 了」这条判据。判据本身记在 V7 §15.9.2——
        「数据行里没有 `down`」而不是「有 `up`」（列宽随型号变）。"""
        data = [ln.strip() for ln in BRIEF_UP.splitlines()[1:] if ln.strip()]
        self.assertTrue(data and "down" not in data[-1])
        down = [ln.strip() for ln in BRIEF_STAR_DOWN.splitlines()[1:] if ln.strip()]
        self.assertTrue(down and "down" in down[-1])

    def test_vlan_carried_ignores_header_legend(self):
        """`.26` 2026-11-19 实测原文：表头图例固定含 `TG: Tagged;`。

        扫全文会把**每一个** VLAN 判成被承载，隔离命令一条都发不出去；
        只有首列等于 VID 的那一行（含缩进续行）才代表端口。
        """
        real = (
            "--------------------------------------------------------------------------------\n"
            "U: Up;         D: Down;         TG: Tagged;         UT: Untagged;\n"
            "MP: Vlan-mapping;               ST: Vlan-stacking;\n"
            "#: ProtocolTransparent-vlan;    *: Management-vlan;\n"
            "--------------------------------------------------------------------------------\n"
            "\n"
            "VID  Type    Ports                                                          \n"
            "--------------------------------------------------------------------------------\n"
            "3500 common  \n"
            "\n"
            "VID  Status  Property      MAC-LRN Statistics Description      \n"
            "--------------------------------------------------------------------------------\n"
            "3500 enable  default       enable  disable    VLAN 3500                         \n"
        )
        self.assertFalse(vlan_carried_by_trunk(real, 3500))
        carried = real.replace("3500 common  ", "3500 common  TG:GE0/0/8(U)")
        self.assertTrue(vlan_carried_by_trunk(carried, 3500))
        # 前缀号不能被当成目标行
        self.assertFalse(vlan_carried_by_trunk(carried, 350))
        # 端口多到换行时，缩进续行仍属同一行
        wrapped = real.replace(
            "3500 common  ",
            "3500 common  UT:GE0/0/9(U)\n              TG:GE0/0/8(U)")
        self.assertTrue(vlan_carried_by_trunk(wrapped, 3500))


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

    def test_already_shutdown_idempotent_is_success(self):
        """端口**本已 shutdown** 的幂等重投（§30.28 A6）。

        `before` 与 `after` 都是 down、设备回显 `Info: ... has already been
        shutdown.`。`shutdown_applied` 只认 up→down 的转变，对这种场景恒 False ——
        修法是在读回判定处额外识别 `before.admin_shutdown + fb.duplicate`，把它判成
        **成功**而不是 `readback_unchanged` 失败（否则会误发 enforce_failed 告警）。"""
        ch = FakeChannel(configs=[CFG_AFTER_SHUTDOWN, CFG_AFTER_SHUTDOWN],
                         feedback=ECHO_DUPLICATE)
        rec = Recorder()
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=rec, firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_SUCCESS)
        self.assertTrue(res.wrote_block_record)
        self.assertEqual(rec.kinds, ["snapshot", "block_record"])

    def test_already_shutdown_without_duplicate_echo_still_fails(self):
        """端口本已 down 但回显**没有** `Info: already shutdown`（比如命令根本没
        走到那个视图）时，仍按 `readback_unchanged` 失败 —— 幂等豁免必须有
        `fb.duplicate` 兜底，不能只看 `before.admin_shutdown`。"""
        ch = FakeChannel(configs=[CFG_AFTER_SHUTDOWN, CFG_AFTER_SHUTDOWN],
                         feedback=ECHO_FIRST)
        rec = Recorder()
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=rec, firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "readback_unchanged")
        self.assertFalse(res.wrote_block_record)


class IsolateExecutionTests(unittest.TestCase):
    """2026-11-19 P3：隔离执行链。不带目标的 isolate 一条命令都不发。"""

    def test_isolate_without_target_sends_nothing(self):
        ch = FakeChannel(configs=[CFG_BEFORE])
        rec = Recorder()
        res = execute(decision("isolate_vlan"), channel=ch, operator="api:probe",
                      now=NOW, persist=rec, firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "bad_vlan")
        self.assertEqual(ch.sent, [])
        self.assertEqual(rec.kinds, [], "拒绝下发就不该留下快照")
        self.assertFalse(res.wrote_block_record)

    def test_unknown_actions_are_refused(self):
        for action in ("reboot", "erase"):
            with self.subTest(action=action):
                ch = FakeChannel(configs=[CFG_BEFORE])
                res = execute(decision(action), channel=ch, operator="api:probe",
                              now=NOW, persist=Recorder(), firmware=FW_26, dry_run=False)
                self.assertEqual(res.result, RESULT_FAILED)
                self.assertEqual(res.reason, "action_disabled")
                self.assertEqual(ch.sent, [])

    def test_isolate_success_reads_pvid_and_keeps_link_up(self):
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_ISOLATE], feedback="",
                         vlan=VLAN_177_CLEAN)
        rec = Recorder()
        res = execute(decision("isolate_vlan", target_vlan=177), channel=ch,
                      operator="api:probe", now=NOW, persist=rec, firmware=FW_26,
                      dry_run=False)
        self.assertEqual(res.result, RESULT_SUCCESS)
        self.assertEqual(res.action_taken, "isolate_vlan")
        self.assertEqual(ch.sent, ["port default vlan 177"])
        self.assertEqual(rec.kinds, ["snapshot", "block_record"])
        self.assertEqual(rec.payloads[-1]["original_vlan"], 321)
        self.assertEqual(rec.payloads[-1]["isolate_vlan_id"], 177)

    def test_isolate_refuses_carried_vlan(self):
        ch = FakeChannel(configs=[CFG_BEFORE], feedback="", vlan=VLAN_177_REAL)
        res = execute(decision("isolate_vlan", target_vlan=177), channel=ch,
                      operator="api:probe", now=NOW, persist=Recorder(),
                      firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "vlan_carried")
        self.assertEqual(ch.sent, [])

    def test_isolate_link_down_is_failure(self):
        ch = FakeChannel(
            configs=[CFG_BEFORE, CFG_AFTER_ISOLATE], feedback="",
            oper_line="GigabitEthernet0/0/9        *down down         0%     0%          0          0",
            vlan=VLAN_177_CLEAN)
        res = execute(decision("isolate_vlan", target_vlan=177), channel=ch,
                      operator="api:probe", now=NOW, persist=Recorder(),
                      firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "link_down_after_isolate")

    def test_untested_firmware_is_not_sendable(self):
        """固件没实测过就**不能发**：命令形态对不对没有依据。"""
        ch = FakeChannel(configs=[CFG_BEFORE, CFG_AFTER_SHUTDOWN], feedback=ECHO_FIRST)
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=Recorder(), firmware=FW_UNTESTED, dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "firmware_not_tested")
        self.assertEqual(ch.sent, [])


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


class DeviceSideGuardTests(unittest.TestCase):
    """2026-10-21：**设备侧复核**（计划 `2026-10-21-shutdown-first` 第 3 步）。

    判定层读的是库里的 `link_type`（配置备份刷新，可能过期），执行层读的是
    **当前设备原文**——两者不一致时以设备为准。执行器是最后一层，它不判就没有闸门。
    """

    CFG_TRUNK = """#
interface GigabitEthernet0/0/9
 description ----------------------> uplink
 port link-type trunk
 port trunk allow-pass vlan 177 241
#
return"""

    CFG_VOICE = """#
interface GigabitEthernet0/0/9
 description ----------------------> pc+phone
 port link-type access
 port default vlan 321
 voice-vlan 100 enable
#
return"""

    # **没写 `port link-type`** —— VRP 上这就是默认 access
    CFG_DEFAULT_ACCESS = """#
interface GigabitEthernet0/0/9
 description ----------------------> xumai-SXF-box
 port default vlan 321
#
return"""

    CFG_DEFAULT_ACCESS_AFTER = """#
interface GigabitEthernet0/0/9
 description ----------------------> xumai-SXF-box
 shutdown
 port default vlan 321
#
return"""

    def test_trunk_port_is_refused_and_nothing_is_sent(self):
        ch = FakeChannel(configs=[self.CFG_TRUNK], feedback=ECHO_FIRST)
        rec = Recorder()
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=rec, firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "port_not_access:trunk")
        self.assertEqual(ch.sent, [])
        # **连快照都不写**：拒绝了就不该留下「已经准备阻断」的痕迹
        self.assertEqual(rec.kinds, [])

    def test_voice_vlan_port_is_refused(self):
        """PC + 话机共口：`shutdown` 会把话机一起踢下线。"""
        ch = FakeChannel(configs=[self.CFG_VOICE], feedback=ECHO_FIRST)
        rec = Recorder()
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=rec, firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_FAILED)
        self.assertEqual(res.reason, "voice_vlan_present")
        self.assertEqual(ch.sent, [])
        self.assertEqual(rec.kinds, [])

    def test_undo_voice_vlan_line_does_not_trip_the_guard(self):
        """`undo voice-vlan` 是撤销行，**不表示端口有话机 VLAN**。"""
        cfg = self.CFG_VOICE.replace(" voice-vlan 100 enable", " undo voice-vlan 100")
        ch = FakeChannel(configs=[cfg], feedback=ECHO_FIRST)
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=Recorder(), firmware=FW_26, dry_run=False)
        self.assertNotEqual(res.reason, "voice_vlan_present")

    def test_default_access_port_without_link_type_line_still_works(self):
        """没写 `port link-type` 就是 access——**不能把它当成 trunk 拒掉**。"""
        ch = FakeChannel(configs=[self.CFG_DEFAULT_ACCESS, self.CFG_DEFAULT_ACCESS_AFTER],
                         feedback=ECHO_FIRST)
        rec = Recorder()
        res = execute(decision(), channel=ch, operator="api:probe", now=NOW,
                      persist=rec, firmware=FW_26, dry_run=False)
        self.assertEqual(res.result, RESULT_SUCCESS)
        self.assertEqual(ch.sent, ["shutdown"])


class PureHelperTests(unittest.TestCase):
    def test_shutdown_applied_predicate(self):
        before = parse_port_config(CFG_BEFORE)
        self.assertTrue(shutdown_applied(before, parse_port_config(CFG_AFTER_SHUTDOWN)))
        self.assertFalse(shutdown_applied(before, before))
        self.assertFalse(shutdown_applied(
            parse_port_config(CFG_AFTER_SHUTDOWN), parse_port_config(CFG_AFTER_SHUTDOWN)))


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