"""把 snmp_raw.json 裁剪成可入仓的体积。

原始文件 4.8 MB，其中 4094 行 VLAN 位图占了绝大部分，且是设备真实配置。
保留：全部标量、57 行接口表、42 行 ARP、FDB 与 LLDP 的行数与样本、
VLAN 表的行数与首尾样本、全部计时。丢掉 VLAN 位图全文。
"""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
raw = json.loads((HERE / "snmp_raw.json").read_text(encoding="utf-8"))

KEEP_FULL = [
    "ifName", "ifDescr", "ifAlias", "ifType", "ifAdminStatus", "ifOperStatus",
    "ipNetToMediaPhysAddress", "ipNetToMediaIfIndex",
]
TRIM_HEAD, TRIM_TAIL = 12, 4

trimmed = {"scalars": raw["scalars"], "errors": raw["errors"], "timing": raw["timing"], "tables": {}}

for name, rows in raw["tables"].items():
    if rows is None:
        trimmed["tables"][name] = {"rows": None, "error": raw["errors"].get(name)}
    elif name in KEEP_FULL:
        trimmed["tables"][name] = {"rows": len(rows), "data": rows}
    else:
        trimmed["tables"][name] = {
            "rows": len(rows),
            "note": "只保留首尾样本，完整内容见报告",
            "head": rows[:TRIM_HEAD],
            "tail": rows[-TRIM_TAIL:] if len(rows) > TRIM_HEAD else [],
        }

out = HERE / "snmp_raw_trimmed.json"
out.write_text(json.dumps(trimmed, ensure_ascii=False, indent=1), encoding="utf-8")

before = (HERE / "snmp_raw.json").stat().st_size
after = out.stat().st_size
print(f"snmp_raw.json            {before:>10,} bytes")
print(f"snmp_raw_trimmed.json    {after:>10,} bytes")
print()
print("保留行数明细：")
for name, info in trimmed["tables"].items():
    if "rows" in info and info["rows"] is not None and "data" not in info and "head" not in info:
        pass
    print(f"  {name:32} rows={info['rows']}")