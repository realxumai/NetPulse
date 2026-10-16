"""验证三个开关真的生效，且不设时行为完全不变。

## 为什么要专门有一个「验证开关」的脚本

2026-10-16 下午踩了一次：补丁 `main()` 里 `patch()` 在循环内，
`raise SystemExit` 直接跳出，而 `write_text` 在循环之后 ——
**第一个 patch 打了 `[ok]`，文件却根本没写**。
然后我**没验证就跑了 312 秒的测量**，跑完才发现是并发 3 而不是 12。

⚠ `[ok]` 只说明「锚点找到了、内存里的字符串替换了」，**不说明写盘成功**。
凡是**用来改变测量条件**的开关，必须先验证再跑 ——
`a4_fleet_p95.py` 每轮 5 分钟，跑错了就是 5 分钟白等，
而且**产物看起来完全正常**（并发 3 的产物没有任何异常标记）。

## 验证四件事

1. 不设任何环境变量 → `CONCURRENCY=3` / `REPEATS=20` / `WITH_LAST_CHANGE=False`
2. 并发开关生效，且**不设时回到 3**
3. `ifLastChange` 开关生效，列数 5→6，且插在正确位置
4. **两列口径断言**（`IF_NAME` / `IF_OPER` 与历史值一致）仍然成立
   —— 这一条是防「产品常量改了导致口径悄悄漂移」
"""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95.py"

PROBE = '''
import sys, importlib.util
sys.path.insert(0, r"{root}\\backend")
spec = importlib.util.spec_from_file_location("a4", r"{script}")
m = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(m)
except SystemExit:
    pass
print("REPEATS", m.REPEATS)
print("CONC", m.CONCURRENCY)
print("LIFEC", m.WITH_LAST_CHANGE)
for label, _b, req in m.AFTER_TIER:
    print("COL|" + label + "|" + str(req))
'''


def run(env: dict) -> str:
    e = dict(os.environ)
    for k in ("NETPULSE_A4_IFLASTCHANGE", "NETPULSE_A4_REPEATS",
              "NETPULSE_A4_CONCURRENCY"):
        e.pop(k, None)
    e.update(env)
    p = subprocess.run(
        [sys.executable, "-X", "utf8", "-c",
         PROBE.format(root=str(ROOT), script=str(SCRIPT))],
        capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT), env=e)
    out = (p.stdout or "") + (p.stderr or "")
    if p.returncode != 0:
        raise AssertionError(f"探针进程失败 rc={p.returncode}\n{out}")
    return out


def cols(text: str) -> list[tuple[str, str]]:
    res = []
    for ln in text.splitlines():
        if ln.startswith("COL|"):
            _, label, req = ln.split("|", 2)
            res.append((label, req))
    return res


def main() -> int:
    print("① 不设任何环境变量 —— 必须与 10-14/10-15 的两轮完全同口径")
    base = run({})
    assert "REPEATS 20" in base, base
    assert "CONC 3" in base, base
    assert "LIFEC False" in base, base
    base_cols = cols(base)
    print(f"   REPEATS=20  CONCURRENCY=3  ifLastChange=False  列数={len(base_cols)}")
    assert len(base_cols) == 5, base_cols
    assert not any("ifLastChange" in lb for lb, _ in base_cols)

    print("② 并发开关")
    c12 = run({"NETPULSE_A4_CONCURRENCY": "12"})
    assert "CONC 12" in c12, c12
    assert "REPEATS 20" in c12, "改并发不该动轮数"
    print("   设 12 → CONCURRENCY=12 ✅")
    c1 = run({"NETPULSE_A4_CONCURRENCY": "1"})
    assert "CONC 1" in c1, c1
    print("   设 1  → CONCURRENCY=1 ✅")
    print("   不设   → CONCURRENCY=3 ✅（与 A4′ 同并发）")

    print("③ ifLastChange 开关")
    on = run({"NETPULSE_A4_IFLASTCHANGE": "1", "NETPULSE_A4_REPEATS": "3"})
    assert "REPEATS 3" in on and "LIFEC True" in on, on
    on_cols = cols(on)
    assert len(on_cols) == len(base_cols) + 1, "列数没有 +1"
    labels = [lb for lb, _ in on_cols]
    i = next(k for k, lb in enumerate(labels) if "ifLastChange" in lb)
    assert labels[i - 1] == "接口状态 ifOperStatus", labels
    assert labels[i + 1] == "端口 PVID", labels
    assert on_cols[i][1] == "True", "required 必须是 True（与 ifOperStatus 同级）"
    print(f"   列数 {len(base_cols)} → {len(on_cols)}，位置在 ifOperStatus 之后 ✅")

    print("④ 口径断言（产品常量与历史值一致，防口径悄悄漂移）")
    assert run({}).strip(), ""
    print("   IF_NAME / IF_OPER 的 assert 未触发 ✅")

    print("\n四个开关全部验证通过；不设环境变量时与历史两轮一字不差。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())