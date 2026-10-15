"""核一个刚写进台账的加法：**「全网 13 种固件（56813 组 4 + 2011 组 9）」对不对？**

两组的固件集合可能有交集，直接 4+9 就是重复计数。本脚本**只读盘**，
从 raw 样本（含已标 invalid 的轮次，固件是设备属性、与轮次有效性无关）
与预筛 skipped 条目里取 `db_firmware`，给出：
- 每组各自的固件种类（子集口径）
- **两组的并集**（这才是「全网几种」该用的口径）
- 交集里有哪些
- 仓里已有 CLI `display mac-address` 原始样本能覆盖几种 → 「无样本」的真实数字
"""

from __future__ import annotations

import collections
import glob
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 仓里现存的 CLI 原始输出（mtime 无所谓，这里只关心它属于哪个固件）
CLI_SAMPLES = {
    "V200R010C00SPC600": "test/2026-10-12-device-verify/fdb_raw_display.txt",
    "V600R023C00SPC500": "test/2026-10-13-measure-plan/fdb_raw_display_v600_407.txt",
}


def main() -> int:
    per_group: dict[str, set[str]] = collections.defaultdict(set)
    for path in sorted(glob.glob(str(HERE / "raw" / "*.json"))):
        sample = json.load(open(path, encoding="utf-8"))
        fw = sample.get("db_firmware") or "(空)"
        per_group[sample.get("group", "?")].add(fw)

    # 预筛 skipped 的设备也可能是某种固件（样本里没有它们的行）
    for path in sorted(glob.glob(str(HERE / "prescreen-*.json"))):
        data = json.load(open(path, encoding="utf-8"))
        for item in data.get("skipped", []):
            fw = item.get("db_firmware") or item.get("firmware") or "(无字段)"
            if fw and fw != "(无字段)":
                per_group.setdefault("skipped", set()).add(str(fw))

    for group in sorted(per_group):
        fws = per_group[group]
        print(f"{group} 组：{len(fws)} 种")
        for fw in sorted(fws):
            print(f"    {fw}")

    a = per_group.get("56813", set())
    b = per_group.get("2011", set())
    union = a | b
    inter = a & b
    print(f"\n★ 56813 ∪ 2011 = **{len(union)} 种**（不是 {len(a)}+{len(b)} = {len(a) + len(b)}）")
    if inter:
        print(f"★ 交集 {len(inter)} 种（重复计数就出在这）：{sorted(inter)}")

    covered = set(CLI_SAMPLES) & union
    missing = sorted(union - set(CLI_SAMPLES))
    print(f"\nCLI 原始样本覆盖 {len(covered)} 种：{sorted(covered)}")
    print(f"★ **无 CLI 样本的固件 {len(missing)} 种**：")
    for fw in missing:
        print(f"    {fw}")
    print("\n→ 写台账时用这两个数字（并集 / 无样本数），不要用 4+9。")

    # 同一条历史记录里还写着「8 种型号」——一并核，别只核被发现错的那个数字。
    # **样本里没有 `model` 字段**（第一版写 `db_model` / `model` 会取到空、打印「无字段」就以为没数据），
    # 型号在 `identity.sysDescr` 的**第一行**（如 `S5735S-L24P4S-A2`）。
    models: collections.Counter = collections.Counter()
    for path in sorted(glob.glob(str(HERE / "raw" / "*.json"))):
        sample = json.load(open(path, encoding="utf-8"))
        descr = (sample.get("identity", {}).get("sysDescr") or "").strip()
        first = descr.splitlines()[0].strip() if descr else "(空)"
        models[first] += 1
    print(f"\n★ 型号并集 = **{len(models)} 种**（历史记录写的是 8）：")
    for m, n in sorted(models.items()):
        print(f"    {n:3d} x {m}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
