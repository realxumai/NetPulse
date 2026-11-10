"""§30.12/§30.15（2026-11-09）：IFNET 的证据边界 + 下发入口就地化。

起因：`.27`（192.127.241.27）实测发过 trap（11-06 的 9 条里含 4 条链路
up/down，GE0/0/2 拔插的 link_down/link_up 还进了 `trap_events`），能力自检页
却判「缺 IFNET 开关」，抽屉还把人指到「交换机」页去做下发。查清后是两件事：

- IFNET 只管 IFNET 段的接口类通知，整机送达看 target-host / notify-view /
  全局 `snmp-agent trap enable`；设备真实开关在 `display snmp-agent trap all`
  的 **Current 列**，配置备份根本没有这份读数。真库 77/77 台配置都没有
  显式 `feature-name IFNET` 行 ⇒ 这一项零区分度。
- 下发对话框挂在 `v-show="page === 'switches'"` 的 section 里，所以历史上
  只能先跳页再开；这是组件渲染位置的约束，不是产品刻意要人跑一趟。

§30.15 又补了一层——**口径拍板**：既然离线证明不了，就不该把它当缺件。
旧口径下 `.26`（R010，只缺这一项）列表显示「可下发」，点进去连设备读
`trap all` 却是三块全就绪 ⇒ `noop`；同一条事实，离线与在线两套判据打架。
现在 IFNET 进 `detail.unverified`，不影响 state / pushable / 下发归属。

三组钉子：判据侧不许把 `^…$` 的 MULTILINE 再弄丢、不许把「未证实」写回
「设备没开」、也不许把 IFNET 重新塞回 `missing`；界面侧不许重新引入跳页
或绕过 dry-run → apply 的闸门，且「核对」与「下发」必须点得开、说得清。
"""
import inspect
import os
import re
import unittest
from unittest.mock import patch

from netpulse import config_pack as cp
from netpulse import switch_capability as sc

_HERE = os.path.dirname(os.path.abspath(__file__))
_STATIC = os.path.join(_HERE, "..", "..", "frontend", "static")


def _read(name):
    with open(os.path.join(_STATIC, name), encoding="utf-8") as fh:
        return fh.read()


#: `.27` 真机 running config 的脱敏骨架（去掉 cipher 与无关段）。三件套齐：
#: group 带 notify-view、target-host 指向 NetPulse、mib-view 覆盖 internet。
_BASE = """sysname sw-27
#
snmp-agent
snmp-agent local-engineid 800007DB038896DE2240
snmp-agent sys-info version v3
snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview
snmp-agent target-host trap address udp-domain 192.127.32.11 params securityname u1 v3 privacy
snmp-agent mib-view included HWview internet
snmp-agent mib-view included HWview lldpRemEntry
snmp-agent usm-user v3 u1
snmp-agent usm-user v3 u1 group nms01
snmp-agent protocol source-status all-interface
__SWITCH_LINE__
#
return
"""


def _config(switch_line: str) -> str:
    return _BASE.replace("__SWITCH_LINE__", switch_line)


class GlobalSwitchReadsTests(unittest.TestCase):
    """全局开关正则必须逐行锚定：原来缺 MULTILINE，77/77 台全读成 default。"""

    def test_bare_trap_enable_is_read_from_multiline_config(self):
        parts = sc._trap_parts(_config("snmp-agent trap enable"))
        self.assertEqual(parts["global_switch"], "enable")
        self.assertTrue(parts["view_covers_trap"], "测试骨架三件套必须齐，否则用例失去意义")

    def test_bare_trap_disable_is_read(self):
        parts = sc._trap_parts(_config("snmp-agent trap disable"))
        self.assertEqual(parts["global_switch"], "disable")
        cap = sc.trap_capability(_config("snmp-agent trap disable"))
        self.assertIn("全局开关在 disable", cap.detail["missing"])

    def test_no_bare_switch_is_default(self):
        self.assertEqual(sc._trap_parts(_config("#"))["global_switch"], "default")

    def test_feature_line_is_not_the_global_switch(self):
        """`snmp-agent trap enable feature-name IFNET` 是另一条配置，不算裸开关。"""
        parts = sc._trap_parts(_config("snmp-agent trap enable feature-name IFNET"))
        self.assertEqual(parts["global_switch"], "default")
        self.assertTrue(parts["ifnet_feature_on"])

    def test_multiline_flag_is_not_dropped(self):
        src = inspect.getsource(sc)
        block = src[src.index("_GLOBAL_TRAP_ON_RX"):src.index("_FEATURE_TRAP_RX")]
        self.assertEqual(block.count("re.MULTILINE"), 2,
                         "两条正则都要逐行锚定；丢一个就会把开关读成 default")


class IfnetEvidenceTests(unittest.TestCase):
    """IFNET 项 = 配置未见显式行（未证实），不是设备开关 off，更不是发不出 trap。"""

    def test_missing_explicit_line_is_evidence_gap_not_device_off(self):
        parts = sc._trap_parts(_config("snmp-agent trap enable"))
        self.assertFalse(parts["ifnet_feature_on"])
        self.assertEqual(parts["feature_lines"], [])
        # 真机 .27 就是这个形状：三件套齐、全局 enable、配置里没有该行，
        # 而 `display snmp-agent trap all` 的 IFNET linkUp/linkDown Current=on。
        self.assertEqual(parts["global_switch"], "enable")
        self.assertEqual(parts["target_hosts"], ["192.127.32.11"])
        self.assertTrue(parts["view_covers_trap"])
        self.assertIn("不是设备开关状态", sc._trap_parts.__doc__)
        self.assertIn("证据不足", sc._trap_parts.__doc__)

    def test_explicit_ifnet_line_turns_the_flag_on(self):
        self.assertTrue(sc._trap_parts(
            _config("snmp-agent trap enable feature-name IFNET"))["ifnet_feature_on"])

    def test_ifnet_is_unverified_not_missing(self):
        """§30.15（2026-11-09 拍板）：IFNET 从「缺件」降为「离线未证实」。

        旧口径把「配置里没有显式行」当缺件：`.26`（R010）因此显示「可下发」，
        点进去连设备读 `trap all` 却是三块全就绪 —— 列表说缺、走查说够，
        同一条事实两套判据必然打架。现在三件套齐即判「具备」，IFNET 单列
        `unverified`，**不影响 state / pushable / 下发归属**。
        """
        cap = sc.trap_capability(_config("snmp-agent trap enable"),
                                 firmware="V200R024C00SPC500")
        self.assertEqual(cap.state, "ok")
        self.assertEqual(cap.summary, "具备")
        self.assertEqual(cap.detail["missing"], [])
        self.assertEqual(cap.detail["unverified"], ["IFNET 开关"])
        self.assertFalse(cap.pushable)
        self.assertEqual(cap.detail["push"]["order"], [])
        self.assertEqual(cap.detail["push"]["uncovered"], [])

    def test_real_missing_piece_still_makes_partial(self):
        """真正的缺件照旧：没有 target-host 仍是 partial，且给出可下发归属。"""
        text = _config("snmp-agent trap enable").replace(
            "snmp-agent target-host trap address udp-domain 192.127.32.11"
            " params securityname u1 v3 privacy\n", "")
        # R024 在 `trap-target` 的实测白名单内，缺 target-host 才给得出归属；
        # R010 不在那份白名单，同样的缺件只会进 `uncovered`（这是另一条纪律）。
        cap = sc.trap_capability(text, firmware="V200R024C00SPC500")
        self.assertEqual(cap.state, "partial")
        self.assertIn("target-host", cap.detail["missing"])
        self.assertEqual(cap.detail["push"]["order"], ["trap-target"])
        self.assertTrue(cap.pushable)

    def test_missing_string_stays_stable_for_both_mappings(self):
        """后端中文串被 `_TRAP_DRAFT_MAP`（逐字）与 `push_route`（前缀）共用。

        §30.15 之后离线判据不再产出它，但映射**必须留着**：将来把在线核对
        结果（`trap all` 的 Current=off）接进缺件时，这两处就是唯一能给出
        命令与归属的地方。改这个串会同时断两处映射，所以逐字钉住。
        """
        self.assertIn("IFNET 开关", sc._TRAP_DRAFT_MAP)
        self.assertIn(("IFNET 开关", "snmp-link-trap"), sc._PUSH_ROUTES)
        self.assertEqual(
            sc.trap_capability(_config("snmp-agent trap enable")).detail["unverified"],
            ["IFNET 开关"])


class TrapAllParsingTests(unittest.TestCase):
    """`display snmp-agent trap all` 的两种列写法都要读对（§30.15）。"""

    def test_real_device_format_without_colons(self):
        text = "linkDown                        off                     on\n"
        self.assertEqual(cp.trap_feature_state(text, "linkDown"), ("off", "on"))

    def test_colon_separated_fixture_format(self):
        """文档/夹具里写成 `linkDown : off : on` 时，冒号不能被当成一列。

        旧实现 `split()` 得到 `['linkDown', ':', 'off', ':', 'on']`，
        `parts[2]` 是 Default 列 —— 于是「出厂 off、此刻 on」被读成 off，
        进而多发一条 feature enable（真机上就是一次多余的写）。
        """
        text = "linkDown           : off                   : on\n"
        self.assertEqual(cp.trap_feature_state(text, "linkDown"), ("off", "on"))

    def test_lowercase_line_names(self):
        """V600R023 的 YunShan 把名字印成全小写，也要能匹配。"""
        text = "linkdown                        off                     on\n"
        self.assertEqual(cp.trap_feature_state(text, "linkDown"), ("off", "on"))

    def test_missing_feature_returns_none(self):
        self.assertIsNone(cp.trap_feature_state("linkUp off on\n", "linkDown"))


class OfflineOnlineAgreementTests(unittest.TestCase):
    """离线判据与指令包 plan 必须给出同一个结论（§30.15 的回归钉）。

    `.26` 的事故形状：能力页说「缺 IFNET、可下发」，点进去连设备读 `trap all`
    却是三块全就绪 ⇒ `noop`。修法不是把两句话都改委婉，而是让它们**同源**：
    离线看不到 Current 列，就不许拿它判缺件。
    """

    def _facts(self) -> cp.DeviceFacts:
        return cp.DeviceFacts(
            switch_id=126,
            name="241.26",
            ip_address="192.127.241.26",
            vendor="huawei",
            firmware="V200R010C00SPC600",
            engine_id_db="800007DB038896DE2240",
            # 三件套齐：group 行带 notify-view、全局 enable、target-host 指向本机。
            config_text=_config("snmp-agent trap enable"),
            # 设备侧 Current 列 on —— 这正是配置备份里没有、却决定真假的那份读数。
            # 格式照真机（`test/2026-10-17-p0-plan/trap_all.txt`）：三列空格分隔、
            # **没有冒号**。旧夹具用 `linkDown : off : off` 会让 `split()` 把冒号
            # 当成一列，parts[2] 落在 Default 上——default=off / current=on 时读反。
            trap_all_text=(
                "linkDown                        off                     on\n"
                "linkUp                          off                     on\n"),
            live_engine_id="SNMP local EngineID: 800007DB038896DE2240",
        )

    def test_offline_ok_means_pack_has_nothing_to_write(self):
        facts = self._facts()
        with patch.dict("os.environ", {"TRAP_RECEIVE_ADDRESS": "192.127.32.11"}):
            cap = sc.trap_capability(facts.config_text, firmware=facts.firmware)
        self.assertEqual(cap.state, "ok", "三件套齐就该判具备，不该被 IFNET 拖成残缺")
        plan = cp.get_pack("snmp-link-trap").plan(facts, address="", user="u1")
        self.assertTrue(plan.prereq.ok, plan.prereq.code)
        self.assertEqual(plan.noop_reason, cp.ALREADY_CONFIGURED)
        self.assertEqual(plan.commands, ())
        self.assertEqual(plan.prereq.detail["missing"]["feature_switch"], False)

    def test_device_side_off_would_be_the_only_path_to_need_writing(self):
        """反证：只有设备侧 Current=off 时，这个包才真有写动作。

        也就是说「要不要下发 IFNET」这个问题**只能由在线读数回答**；离线判据
        无论怎么读配置文本都答不了。这条钉住的是因果，不是文案。
        """
        facts = self._facts()
        facts = cp.DeviceFacts(**{**facts.__dict__, "trap_all_text": (
            "linkDown                        off                     off\n"
            "linkUp                          off                     off\n")})
        plan = cp.get_pack("snmp-link-trap").plan(facts, address="", user="u1")
        self.assertIsNone(plan.noop_reason)
        self.assertIn("snmp-agent trap enable feature-name IFNET", plan.commands)


class FrontendEntryTests(unittest.TestCase):
    """下发入口留在能力自检抽屉：不跳页、不绕过 dry-run → apply 闸门。"""

    @classmethod
    def setUpClass(cls):
        cls.html = _read("index.html")
        cls.js = _read("app.js")

    def _goto_source(self):
        src = self.js
        return src[src.index("function capGotoTrapPush"):src.index("async function releaseBlock")]

    def test_dialog_teleports_to_body(self):
        """Element Plus 默认把 Teleport 关掉（appendToBody=false），弹层会跟着
        `v-show` section 一起 display:none；入口不跳页的前提就是这个属性。"""
        dialog = self.html[self.html.index('v-model="trapPushVisible"'):]
        dialog = dialog[:dialog.index(">")]
        self.assertIn("append-to-body", dialog)

    def test_no_switch_page_instruction_left(self):
        self.assertNotIn("下发入口：交换机", self.html)
        self.assertNotIn("会切到「交换机」页", self.html)
        self.assertNotIn("去下发（预填这台）", self.html)

    def test_cap_goto_does_not_change_page(self):
        src = self._goto_source()
        self.assertNotIn('location.hash = "switches"', src)
        # §30.15：readonly 由「有没有缺件」推出来，不再是一个写死的取反。
        self.assertIn("readonly: verify", src)
        self.assertIn('intent: verify ? "verify" : "push"', src)
        # 核对固定用 snmp-link-trap：只有它的 plan 会读 trap all 的 Current 列。
        self.assertIn('pack: verify ? "snmp-link-trap"', src)
        # §30.16：行对象合并了能力行（台账安全名 + 备份候选），所以是对象字面量。
        self.assertIn("openTrapPush({", src)
        # 抽屉保持打开：关掉对话框还要能回到这台设备的证据。
        self.assertNotIn("visible: false", src)

    def test_readonly_explains_instead_of_silently_blocking_apply(self):
        """§30.16：确认下发按钮**只**因「没勾确认」禁用。

        旧实现把 `trapPushReadonly` 也叠进 disabled，于是 `241.22` 那种「从核对
        进来、预演真的算出待下发项」的场景里，按钮灰着、点了也不动，界面还
        说不出原因。前端不该替后端做「这台不能下发」的判断——白名单、风险确认、
        票据指纹都在后端，前端只负责把「勾了才发」这一步做成硬要求。
        """
        self.assertIn(':disabled="!trapPushAck"', self.html)
        self.assertNotIn("|| trapPushReadonly", self.html)
        apply_src = self.js[self.js.index("async function trapPushApply"):]
        apply_src = apply_src[:apply_src.index("trapPushBusy.value = true")]
        self.assertNotIn("trapPushReadonly.value", apply_src,
                         "前端不许用 readonly 偷偷挡住 apply")
        self.assertIn("trapPushAck.value", apply_src)
        # readonly 仍然要能从入口传进来（文案与默认意图靠它），只是不拦 apply。
        self.assertIn("trapPushReadonly.value = !!options.readonly", self.js)
        # 灰按钮必须有解释：从核对进来的那次要说清「勾了才会真的写」。
        self.assertIn("这次是从「连设备核对」进来的", self.html)

    def test_ifnet_explanation_is_present(self):
        self.assertIn("capIfnetUnverified", self.html)
        # §30.15：结论从「缺件」改成「离线证据覆盖不到」。
        self.assertIn("离线证据覆盖不到，不是缺件", self.html)
        self.assertIn("display snmp-agent trap all", self.html)
        self.assertIn("不计入残缺、也不驱动下发", self.html)
        self.assertIn("IFNET 待核", self.html)
        self.assertIn("IFNET 开关（未证实）", self.js)     # 旧 API 兼容
        self.assertIn("配置里有 IFNET 显式开启行", self.js)
        # 旧结论句必须消失：抽屉里不该还有一段在替「缺件」辩护。
        self.assertNotIn("关于「缺 IFNET 开关」", self.html)

    def test_column_and_labels_say_offline_config(self):
        self.assertIn('label="trap 配置（离线）"', self.html)
        self.assertIn("它只管链路 up/down", self.html)

    def test_readonly_entry_and_warning_exist(self):
        # §30.15：两个入口语义分开——有缺件才给「在此下发」，核对永远有。
        self.assertIn("连设备核对（只读预演）", self.html)
        self.assertIn("在此下发（预填这台）", self.html)
        self.assertIn("产品不放行确认下发", self.html)
        self.assertIn("一条写命令都不会发", self.html)
        # 「走查」这个词已经换掉（用户明确问过「走查是什么意思」）。
        self.assertNotIn("只读走查", self.html)

    def test_legacy_api_state_is_explicit(self):
        """旧 API 仍把 IFNET 算缺件时，页面必须直说是旧进程。

        前端读磁盘即时生效、后端要重启。这个窗口里如果不解释，用户会同时看到
        「离线证据覆盖不到，不是缺件」和「可下发」——正是本次要消灭的矛盾。
        """
        self.assertIn("function capLegacyIfnetJudge", self.js)
        self.assertIn("capLegacyIfnetJudge(capDrawer.cap)", self.html)
        self.assertIn("这台的判据来自旧版 API", self.html)
        self.assertIn("重启 netpulse-api 后这条提示会消失", self.html)
        self.assertIn("capLegacyIfnetJudge,", self.js, "要挂到 setup 导出")

    def test_remediation_warns_before_writing(self):
        self.assertIn("配置未见显式行 ≠ 设备开关没开", self.html)


if __name__ == "__main__":
    unittest.main()
