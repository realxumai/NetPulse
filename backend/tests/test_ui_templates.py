"""模板引用的 ratchet：**模板里用到的名字必须在 setup 里存在**（2026-11-09）。

起因是真实事故：能力自检页的汇总条用了 `capSummary.total` 等 6 处，
而 `capSummary` 在 `app.js` 的 setup 里**从来没有定义**。Vue 不会因此报错
停下——它抛出 `TypeError: Cannot read properties of undefined (reading
'total')`，渲染在那一行中断，整页只剩页头那段导语。用户看到的症状是
「这一页只有一大段文本」，没有任何一处指向真正的原因；服务、接口、缓存
都是好的。

这类漏法（模板里引用了不存在/未导出的名字）在 Python 侧完全不可见，
只能靠结构比对钉住。判据：

- 模板表达式里的**根标识符**（不是 `.foo` 之后的属性名、不是对象字面量的
  键、不是箭头函数形参、不是 `v-for`/插槽局部量）必须能在 `app.js` 里找到
  `const/let/var/function` 定义，**且**出现在 setup 的 `return {…}` 里——
  只定义不导出同样拿不到。
- `#pp-body`（`<script type="text/x-template">`）是独立子组件，有自己的
  `methods` 作用域，不属于主 setup，扫描时整块排除。
"""
import os
import re
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_STATIC = os.path.join(_HERE, "..", "..", "frontend", "static")

#: 表达式里允许出现的 JS 内置与语法词。
_JS_BUILTINS = frozenset({
    "if", "else", "return", "true", "false", "null", "undefined", "typeof",
    "in", "of", "new", "instanceof", "void", "delete", "await",
    "Array", "Object", "JSON", "Math", "Date", "String", "Number", "Boolean",
    "parseInt", "parseFloat", "length",
})

_DIRECTIVE_RX = re.compile(
    r'(?:v-if|v-else-if|v-show|v-for|v-model|v-model:\w+|:[\w\-.]+|@[\w\-.]+)="([^"]*)"')


def _read(name: str) -> str:
    with open(os.path.join(_STATIC, name), encoding="utf-8") as fh:
        return fh.read()


def _strip_js_literals(expr: str) -> str:
    """去掉字符串字面量、箭头函数形参、对象字面量的键。"""
    out = re.sub(r"'[^']*'|\"[^\"]*\"|`[^`]*`", "", expr)
    out = re.sub(r"\(?\s*[\w$]+(\s*,\s*[\w$]+)*\s*\)?\s*=>", "", out)
    # `{ on: … }` / `, warn: …` 里的 `on`/`warn` 是键，不是引用。
    return re.sub(r"[{,]\s*([A-Za-z_$][\w$]*)\s*:", "{", out)


def template_identifiers(html: str) -> set[str]:
    """模板表达式里出现的根标识符（已剔除局部量与字面量）。"""
    body = re.sub(r'<script type="text/x-template".*?</script>', "", html, flags=re.S)

    exprs = list(re.findall(r"\{\{(.*?)\}\}", body, re.S))
    exprs += [m.group(1) for m in _DIRECTIVE_RX.finditer(body)]

    locals_: set[str] = set()
    for m in re.finditer(r'v-for="\(?([^)"]*?)\)?\s+in\s', body):
        locals_.update(n.strip() for n in re.split(r"[,\s]+", m.group(1)) if n.strip())
    for m in re.finditer(r'#default(?:="([^"]*)")?|v-slot:?[\w\-]*="([^"]*)"', body):
        v = (m.group(1) or m.group(2) or "").strip("{} ")
        locals_.update(n.strip() for n in re.split(r"[,\s]+", v) if n.strip())

    names: set[str] = set()
    for expr in exprs:
        for name in re.findall(r"(?<![\w.$])([A-Za-z_$][\w$]*)", _strip_js_literals(expr)):
            names.add(name)
    return {n for n in names if n not in _JS_BUILTINS and n not in locals_}


def setup_bindings(js: str) -> tuple[set[str], set[str]]:
    """`app.js` 里定义的名字，以及 setup 的 `return {…}` 里导出的名字。"""
    defined = set(re.findall(r"(?:const|let|var|function)\s+([A-Za-z_$][\w$]*)", js))
    tail = js[js.rindex("return {"):]
    exported = set(re.findall(r"\b([A-Za-z_$][\w$]*)\b", tail))
    return defined, exported


class TemplateReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = _read("index.html")
        cls.js = _read("app.js")

    def test_every_template_identifier_is_defined_and_exported(self):
        """模板里引用的每个名字都要在 setup 里定义**并**导出。

        修 `capSummary` 之前这条是红的——它正是「整页只剩一段文本」的原因。
        """
        defined, exported = setup_bindings(self.js)
        missing = sorted(
            n for n in template_identifiers(self.html)
            if n not in defined or n not in exported)
        self.assertEqual(
            missing, [],
            "模板引用了 app.js 未定义/未导出的名字：%s\n"
            "Vue 会抛 TypeError 并中断渲染，整页只剩页头——"
            "补定义（并在 setup 的 return 里导出）而不是删模板引用。" % missing)

    def test_scan_actually_sees_the_capabilities_page(self):
        """防扫描器空转：必须能扫到能力页的已知名字。"""
        names = template_identifiers(self.html)
        for probe in ("capRows", "capDrawer", "capFilter", "loadCapabilities"):
            self.assertIn(probe, names, "扫描器没扫到 %s，判据可能失效" % probe)

    def test_page_size_constants_defined_before_first_use(self):
        """2026-11-23：分页常量必须定义在 setup 最前面。

        `blockPageSize` / `trapPageSize` 在 setup 开头就 `ref(LIST_DEFAULT_PAGE_SIZE)`；
        常量若落到后面，会抛 `Cannot access 'LIST_DEFAULT_PAGE_SIZE' before
        initialization`——`setup()` 直接失败，**整站白屏**。而「已定义 + 已导出」的
        模板棘轮看不见这种错（这正是当天冒烟抓到的真实事故）。
        """
        js = self.js
        default_def = js.index("const LIST_DEFAULT_PAGE_SIZE =")
        sizes_def = js.index("const listPageSizes =")
        ref_uses = [m.start() for m in re.finditer(r"ref\(LIST_DEFAULT_PAGE_SIZE\)", js)]
        alias_uses = [m.start() for m in re.finditer(r"=\s*listPageSizes\b", js)]
        self.assertTrue(ref_uses, "没扫到 LIST_DEFAULT_PAGE_SIZE 的 ref() 使用点")
        self.assertTrue(alias_uses, "没扫到 listPageSizes 的别名使用点")
        self.assertGreater(min(ref_uses), default_def,
                           "LIST_DEFAULT_PAGE_SIZE 有使用点定义在它前面（TDZ，整站白屏）")
        self.assertGreater(min(alias_uses), sizes_def,
                           "listPageSizes 有使用点定义在它前面（TDZ）")

    def test_summary_bar_reads_endpoint_summary(self):
        """汇总条的数来自端点 `summary`，别在模板里现算。"""
        self.assertRegex(
            self.js,
            r"const capSummary = computed\(\(\) => \(capData\.value && capData\.value\.summary\)",
            "capSummary 必须由端点 summary 派生（页面不再逐行现算）")

    def test_capability_evidence_shows_version_and_verification(self):
        """§30.11：不许再把「版本行很旧」一句话说成「读数不可当真」。

        一键备份内容未变的台没有新备份行，页面必须同时给出核实时刻，
        否则用户只会看到一个 21 天前的日期却不知道它刚刚被核对过。
        """
        self.assertNotIn("能力读数不可当真", self.html)
        self.assertIn("scope.row.verified_at", self.html)
        self.assertIn("scope.row.unchanged_verified", self.html)
        self.assertIn("scope.row.evidence_age_days", self.html)
        self.assertIn("配置版本 / 核实", self.html)
        # `backup_at` 仍要单独展示，不能被核实时刻替换掉。
        self.assertIn("fmtTime(scope.row.backup_at)", self.html)

    def test_trap_push_error_codes_have_human_messages(self):
        """§30.13：后端把内部字段名当错误码抛，前端必须逐条翻成人话。

        `config_pack.validate_target()` 抛 `ValueError("target_address")`，
        `config_push._normalize_inputs()` 转成 `ApiError(400, "target_address")`；
        `explain()` 对未登记的码 `return code`，于是红条里只印一个英文标签。
        """
        for code in (
            "target_address", "security_name", "ticket_id", "pack", "form",
            "risk_confirmation_required", "config_push_disabled",
            "switch_ids", "ticket", "nothing_to_apply",
            "fingerprint", "in_progress", "ticket_state", "dry_run_digest",
            "ops_enqueue",
        ):
            self.assertRegex(
                self.js, r"\b" + re.escape(code) + r":\s*\"[^\"]+\"",
                "错误码 %s 没登记人话文案，界面会露出英文字段名" % code)
        # 这两个走 `explain()` 的 data 分支（后端带 count/limit/next），
        # 故意不在 messages 表里；判据改成「分支还在」。
        self.assertIn('code === "too_many_switches"', self.js)
        self.assertIn('code === "ip_range"', self.js)

    def test_target_pack_validates_address_before_posting(self):
        """提交前本地校验：只拦要写 target-host 的包，且对齐 IPv4 判据。"""
        self.assertIn('if (trapPushPack.value === "trap-target")', self.js)
        self.assertIn("String(Number(part)) === part", self.js)
        self.assertIn('trapPushError.value = explain("target_address")', self.js)

    def test_receive_address_hint_is_honest_about_missing_env(self):
        self.assertIn("TRAP_RECEIVE_ADDRESS", self.html)
        self.assertIn("!capData.receive_address && !trapPushAddress", self.html)
        # 旧文案说「地址预填为 NetPulse 接收地址」，未配置 env 时是假的。
        self.assertNotIn("地址预填为 NetPulse 接收地址", self.html)

    def test_old_api_transition_does_not_point_at_a_missing_input(self):
        """§30.13：后端要重启、前端即时生效；重启窗口里要能分辨两个含义。

        旧 API 对 `snmp-link-trap` 也报 `target_address`，而这个包的界面
        根本没有地址框——照通用文案叫人「请填接收端地址」是误导。
        """
        self.assertIn("err.code = body && body.message", self.js)
        self.assertIn('exc.code === "target_address"', self.js)
        self.assertIn("旧版 API 仍在强制校验这个参数", self.js)

    def test_trap_address_settings_card_is_wired(self):
        """§30.14：地址要能在网页里设，且说清来源优先级与「不改设备」。"""
        for needle in ("cap-addr-card", "trapAddrSupported", "trapAddrSourceText",
                       "saveTrapAddress(false)", "clearTrapAddress",
                       "loadTrapAddressSettings", "网页设置 &gt; 环境变量",
                       "不需要重启 netpulse-api", "不向设备下发任何命令"):
            self.assertIn(needle, self.html, "设置卡缺 %s" % needle)
        self.assertIn("/api/v1/settings/trap-receive-address", self.js)

    def test_settings_error_codes_have_chinese_explanations(self):
        """新端点四个错误码不登记，界面就又露出英文字段名（§30.13 同款坑）。"""
        for code in ("settings_confirm", "receive_address",
                     "settings_write_failed", "settings_audit_failed"):
            self.assertRegex(
                self.js, r"\b" + re.escape(code) + r":\s*\"[^\"]+\"",
                "错误码 %s 没登记人话文案" % code)

    def test_old_api_settings_endpoint_degrades_explicitly(self):
        """新前端 + 旧 API：404/405 要指向「重启」，不能伪装成「地址没配」。"""
        self.assertIn("err.status = response.status", self.js)
        self.assertIn("exc.status === 404 || exc.status === 405", self.js)
        self.assertIn("netpulse-api 还是旧进程", self.html)


if __name__ == "__main__":
    unittest.main()
