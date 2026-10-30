"""扫 `httpapi.create_app` 里所有端点函数的 **LOAD_GLOBAL 名字**，报出解析不出来的那些。

为什么写这个：`POST /api/v1/status/switches/{id}/probe` 在 P3 提交里就是坏的
（`NameError: name 'probe_switch_status' is not defined`，每次点「刷新」一个 500），
而 758 条单测全绿——**本仓库没有 HTTP 层测试**（没有 TestClient / httpx），
端点函数体里的名字错误只有真发一次请求才会暴露。

判据不是「编译通过」：`import netpulse.httpapi` 对这种错误完全无感，
因为端点函数体在请求到来时才执行。所以走 `dis`：把每个闭包里
`LOAD_GLOBAL` 的名字取出来，逐个查 `vars(httpapi)` + `builtins`。
属性名（`.get` 之类）不会进 LOAD_GLOBAL，因此没有假阳性。
"""

import builtins
import dis
import sys
from types import CodeType

sys.path.insert(0, "/opt/test/NetPulse/backend")

from netpulse import httpapi  # noqa: E402


def walk(code, out):
    for instr in dis.get_instructions(code):
        if instr.opname in ("LOAD_GLOBAL", "LOAD_NAME") and instr.argval:
            out.add(instr.argval)
    for const in code.co_consts:
        if isinstance(const, CodeType):
            walk(const, out)


names: set[str] = set()
walk(httpapi.create_app.__code__, names)

known = set(vars(httpapi)) | set(dir(builtins))
missing = sorted(n for n in names if n not in known)
print("扫描到的全局名:", len(names))
print("解析不出来的:", missing or "（无）")
sys.exit(1 if missing else 0)
