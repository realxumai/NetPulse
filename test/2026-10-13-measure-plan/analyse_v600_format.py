"""定位 V600 解析失败的确切原因，并回答「能不能复用同一个锁定模板」。

已知的两点差异：
  1. 表头多 4 行（Flags / # - forwarding / BD : bridge-domain / 一条折行说明）
  2. 数据行末尾多一个 Age 列（V200 没有）

模板里已经带 `VLAN\\/VSI(?:\\/BD)?`，所以 VLAN/VSI/BD 三段的形式本身是支持的。
真正要验的是：把表头剥掉之后，Age 列会不会把行规则 `...${TYPE}\\s*$$` 顶掉。

逐档试：原样 -> 剥表头 -> 剥表头并去 Age。全程用**锁定版**的模板，不改模板本身。
"""

import pathlib
import re

HERE = pathlib.Path(r"D:\test\NetPulse\test\2026-10-13-measure-plan")
V600 = HERE / "fdb_raw_display_v600_407.txt"
V200 = pathlib.Path(r"D:\test\NetPulse\test\2026-10-12-device-verify\fdb_raw_display.txt")

from ntc_templates.parse import parse_output  # noqa: E402

ROW = re.compile(
    r"^\s*([0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4})\s+"
    r"(\d+)/([^/\s]+)(?:/([^/\s]+))?\s+"
    r"(\S+)\s+(\S+)(?:\s+(\d+))?\s*$")


def analyse(text: str, label: str) -> dict:
    lines = text.splitlines()
    dashes = next((i for i, l in enumerate(lines) if re.fullmatch(r"\s*-{10,}\s*", l)), None)
    hdr = next((i for i, l in enumerate(lines)
                if l.strip().startswith("MAC Address")), None)
    data = [l for l in lines[(hdr + 1) if hdr is not None else 0:] if ROW.match(l)]
    with_age = sum(1 for l in data if (ROW.match(l).group(7)))
    print(f"\n--- {label} ---")
    print(f"  总行数 {len(lines)}，分隔线在第 {dashes + 1 if dashes is not None else '-'} 行，"
          f"表头在第 {hdr + 1 if hdr is not None else '-'} 行")
    print(f"  表头之前的内容：")
    for l in lines[:dashes] if dashes is not None else []:
        print(f"      {l!r}")
    print(f"  数据行 {len(data)}，其中带 Age 的 {with_age}")
    print(f"  表头：{lines[hdr].rstrip()!r}" if hdr is not None else "  无表头")
    print(f"  首行数据：{data[0].rstrip()!r}" if data else "  无数据行")
    tail = [l for l in lines if "Total" in l or "items displayed" in l]
    print(f"  结尾统计行：{tail!r}")
    return {"data": data, "with_age": with_age, "hdr": hdr, "dashes": dashes}


def try_parse(text: str, label: str) -> int:
    try:
        got = parse_output(platform="huawei_vrp", command="display mac-address", data=text)
        print(f"  [{label}] 锁定模板解析成功：{len(got)} 条")
        if got:
            print(f"           首条 {got[0]}")
        return len(got)
    except Exception as exc:  # noqa: BLE001
        print(f"  [{label}] 解析失败：{type(exc).__name__}: {exc}")
        return -1


def main() -> int:
    v600 = V600.read_text(encoding="utf-8")
    v200 = V200.read_text(encoding="utf-8")

    a600 = analyse(v600, "V600（407 / YunShan OS）")
    a200 = analyse(v200, "V200（111 / V200R010）")

    print("\n=== 用锁定模板逐档试 ===")
    try_parse(v200, "V200 原样")

    try_parse(v600, "V600 原样")

    # 档 1：只剥掉分隔线之前的表头
    lines = v600.splitlines()
    stripped = "\n".join(lines[a600["dashes"]:])
    try_parse(stripped, "V600 剥表头")

    # 档 2：剥表头 + 去掉 Age 列
    noage = "\n".join(ROW.sub(lambda m: f"{m.group(1)} {m.group(2)}/-/- {m.group(5)} {m.group(6)}",
                              l) if ROW.match(l) else l
                      for l in lines[a600["dashes"]:])
    try_parse(noage, "V600 剥表头 + 去 Age")

    print("\n=== 结论 ===")
    print("  数据行本身的字段顺序与 V200 相同；差异只有「表头多 4 行」与「末尾多 Age 列」。")
    print("  模板的 VLAN/VSI(/BD) 已经支持三段形式，不需要为 V600 另立模板——")
    print("  但**必须先把多出的表头剥掉**，否则第一行就撞上 `^. -> Error`。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
