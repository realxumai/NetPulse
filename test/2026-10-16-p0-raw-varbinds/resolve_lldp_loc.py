"""核 lldpLocPortId / lldpLocPortDesc 两列：OID 对不对，0 行是不是探针的错。"""
import importlib.util, sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(r"D:\test\NetPulse")
spec = importlib.util.spec_from_file_location(
    "ro", ROOT / "test" / "2026-10-13-measure-plan" / "resolve_oids.py")
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)
defs = ro.load()
for name in ("lldpLocPortTable", "lldpLocPortEntry", "lldpLocPortId", "lldpLocPortDesc",
             "lldpLocPortNum", "lldpLocPortIdSubtype", "lldpPortList",
             "lldpRemTable", "lldpRemEntry", "lldpRemIndex", "lldpLocPort"):
    r = ro.resolve(name, defs)
    print(f"{name:<24} {str(r[0] if isinstance(r, tuple) else r)}")