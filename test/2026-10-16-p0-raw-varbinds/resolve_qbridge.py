"""按 Q-BRIDGE-MIB **原文里的名字**解出 PVID 与 VLAN 出端口两列的真 OID。"""
import importlib.util, sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(r"D:\test\NetPulse")
spec = importlib.util.spec_from_file_location(
    "ro", ROOT / "test" / "2026-10-13-measure-plan" / "resolve_oids.py")
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)
defs = ro.load()

for name in ("dot1qPvid", "dot1qTpPvid", "dot1qVlanCurrentEgressPorts",
             "dot1qVlanCurrentEgressPort", "dot1qVlanStaticName",
             "dot1qVlanStaticEgressPorts", "dot1qTpFdbPort",
             "dot1qVlanCurrentTable", "dot1qTpPvidTable", "dot1qPriorityTable",
             "dot1qVlanTable", "dot1qTpFdbTable"):
    r = ro.resolve(name, defs)
    got = r[0] if isinstance(r, tuple) else r
    why = r[1] if isinstance(r, tuple) and len(r) > 1 else ""
    print(f"{name:<32} {str(got):<34} {why[:60] if isinstance(why, str) else ''}")