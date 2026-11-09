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

    def test_summary_bar_reads_endpoint_summary(self):
        """汇总条的数来自端点 `summary`，别在模板里现算。"""
        self.assertRegex(
            self.js,
            r"const capSummary = computed\(\(\) => \(capData\.value && capData\.value\.summary\)",
            "capSummary 必须由端点 summary 派生（页面不再逐行现算）")


if __name__ == "__main__":
    unittest.main()
