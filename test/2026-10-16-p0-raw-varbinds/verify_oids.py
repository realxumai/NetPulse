"""核对我这轮要采的每一个 OID：**对着 vendor/mibs 原文解，不靠记忆。**

复用 `test/2026-10-13-measure-plan/resolve_oids.py`（项目自己的 MIB 解析器）。
LLDP 九列另有一道现成的关：`backend/tests/test_lldp_columns.py` 逐条对着
IEEE 802.1AB-2005 原文验列号——那 9 个不用在这里重核。
"""
import importlib.util, json, sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "test" / "2026-10-16-p0-raw-varbinds"))
spec = importlib.util.spec_from_file_location(
    "collector", ROOT / "test" / "2026-10-16-p0-raw-varbinds" / "collect_raw_varbinds.py")
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)

rspec = importlib.util.spec_from_file_location(
    "resolve_oids", ROOT / "test" / "2026-10-13-measure-plan" / "resolve_oids.py")
ro = importlib.util.module_from_spec(rspec)
rspec.loader.exec_module(ro)

defs = ro.load()
print(f"解析到 {len(defs)} 个定义；样本目录 {ro.D}")
print()
bad = 0
for key, (label, oid) in collector.COLUMNS.items():
    if oid.startswith("1.0.8802"):
        print(f"{key:<14} {label:<28} {oid}  (LLDP：由 test_lldp_columns.py 对原文验)")
        continue
    r = ro.resolve(label, defs)
    got = r[0] if isinstance(r, tuple) else r
    if got == oid:
        print(f"OK   {key:<14} {label:<28} {oid}")
    else:
        bad += 1
        print(f"DIFF {key:<14} {label:<28} 脚本写 {oid} / 解析器 {got}")
print(f"\n不一致 {bad} 条")