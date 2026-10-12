"""把 ifAlias 的真实描述按 ifIndex 写回上一轮被占位替换的落盘文件。

上一轮把姓名标识换成了 p-描述-NN 并删了备份。本次决定「端口描述不脱敏」——
`switch_ports.description` 是给运维查归属用的，姓名本身就是有效信息。
以 recover_ifalias.py 从设备取回的 ifalias_from_device.json 为准逐条写回。

注意：上一轮用的占位号与真实值的对应关系算错了（手算，不是程序算的），
所以不能反向替换，只能按 ifIndex 重新写。

纯文本处理，不连设备。
"""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

IF_ALIAS_PREFIX = "1.3.6.1.2.1.31.1.1.1.18."


def main() -> int:
    alias = json.loads((HERE / "ifalias_from_device.json").read_text(encoding="utf-8"))
    if not alias:
        print("ifalias_from_device.json 为空，未改动任何文件")
        return 1

    raw_path = HERE / "snmp_raw_trimmed.json"
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    data = raw["tables"]["ifAlias"]["data"]
    restored = 0
    for row in data:
        oid, value = row[0], row[1]
        if not oid.startswith(IF_ALIAS_PREFIX):
            continue
        idx = oid[len(IF_ALIAS_PREFIX):]
        if idx in alias and value != alias[idx]:
            row[1] = alias[idx]
            restored += 1
    raw_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"snmp_raw_trimmed.json  还原 {restored} 条 ifAlias 描述")

    # snmp_summary.json 里 ifAlias 是行数统计，不需要还原；这里只确认它没被占位符污染
    summary_path = HERE / "snmp_summary.json"
    summary_text = summary_path.read_text(encoding="utf-8")
    if "p-描述-" in summary_text:
        print(f"  注意：{summary_path.name} 仍含占位符，需人工确认")

    print("\n当前 ifAlias（按 ifIndex）：")
    for idx in sorted(alias, key=int):
        print(f"  ifIndex {idx:>3}  {alias[idx]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())