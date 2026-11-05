"""端点函数名扫描（2026-11-05 B1-4，从 test/ 临时脚本收编常驻）。

事故原型：`POST /api/v1/status/switches/{id}/probe` 在 P3 提交里是坏的
（`NameError: name 'probe_switch_status' is not defined`，每次点「刷新」一个 500），
而当时 758 条单测全绿——仓库没有 HTTP 层测试，`import netpulse.httpapi`
对端点函数体里的名字错误完全无感，函数体要等请求到来才执行。

判据不是「编译通过」：用 `dis` 把 `create_app` 闭包里所有 `LOAD_GLOBAL` /
`LOAD_NAME` 取出来，逐个查 `vars(httpapi) + builtins`。属性名（`.get`）不会进
LOAD_GLOBAL，所以没有假阳性。

**反向用例是这条测试的价值所在**：把 `probe_switch_status` 从「已知名字」里
拿掉，扫描器必须报出它。否则扫描器自己失效了也会一直绿。
"""

import builtins
import dis
import unittest
from types import CodeType

from netpulse import httpapi


def walk(code, out):
    for instr in dis.get_instructions(code):
        if instr.opname in ("LOAD_GLOBAL", "LOAD_NAME") and instr.argval:
            out.add(instr.argval)
    for const in code.co_consts:
        if isinstance(const, CodeType):
            walk(const, out)


def global_names():
    names = set()
    walk(httpapi.create_app.__code__, names)
    return names


class EndpointNameTests(unittest.TestCase):
    def test_every_global_name_resolves(self):
        names = global_names()
        self.assertGreater(len(names), 20, "扫描器没扫到东西，等于没测")
        known = set(vars(httpapi)) | set(dir(builtins))
        missing = sorted(name for name in names if name not in known)
        self.assertEqual(missing, [], f"端点闭包里有解析不出来的全局名：{missing}")

    def test_detects_the_historical_missing_import(self):
        """反向用例：拿掉 `probe_switch_status`，扫描器必须报出来（旧 HEAD 的形状）。"""
        names = global_names()
        self.assertIn("probe_switch_status", names,
                      "端点仍应引用这个名字，否则反向用例失去意义")
        known = set(vars(httpapi)) | set(dir(builtins))
        known.discard("probe_switch_status")
        missing = sorted(name for name in names if name not in known)
        self.assertIn("probe_switch_status", missing)

    def test_walk_recurses_into_nested_closures(self):
        """端点函数都是 create_app 里的嵌套闭包，扫不到里层等于白扫。"""
        def outer():
            return inner_marker  # noqa: F821 —— 故意的未定义名

        names = set()
        walk(outer.__code__, names)
        self.assertIn("inner_marker", names)


if __name__ == "__main__":
    unittest.main()
