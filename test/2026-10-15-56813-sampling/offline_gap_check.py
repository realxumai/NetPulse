"""离线回答一个问题：**今天的样本里，还有哪些「原本必须连设备才能拿到」的数据其实已经拿到了？**

背景：缺口台账 `test/2026-10-14-gap-list/NOTES.md` 是按「断连后还缺什么」写的，
而 2026-10-15 上午这轮采样把 **72 台设备的多列样本**落了盘 —— 台账里标着
「断连前窗口才能做、现已永久失去」的条目，**有可能其实已经在盘上、只差算一遍**。

本脚本做三件事，**全部只读盘、不碰任何设备**：

1. **设备清单**：预筛里两组的固件分布 —— 决定「按固件各采一份 CLI 样本」这类
   计划要覆盖几种、其中 56813 组有没有 V600（关系到 8 段索引形态能否被证伪）；
2. **列覆盖与完成度**：今天 5 列各采了多少台、有没有 `completed=False` 的残表
   （残表不能参与结论）；
3. **★ B2 的全网逐值比对**：台账 B2 写着「`hwL2IfPortIfIndex` vs `dot1dBasePortIfIndex`
   全网逐值比对仍未做，**行数一致 ≠ 值一致**」—— 而今天两列**都采了**，
   于是这项可以**离线闭合**：逐台按同一索引比两个映射列的值，报「公共索引 / 只有一侧 /
   值不一致」三类。

判据说明（第 3 项）：两列**索引语义不同**（私有是二层接口号、标准是桥端口号），
本脚本**不假设它们索引空间相同**，而是如实报差异；只有「公共索引上的值不一致」
才记为真正的不一致。
"""

from __future__ import annotations

import collections
import glob
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = sorted(glob.glob(str(HERE / "raw" / "*.json")))

COL_PRIVATE = "map_ifindex_private"      # hwL2IfPortIfIndex：二层接口号 → ifIndex
COL_STD = "bridge_ifindex_std"           # dot1dBasePortIfIndex：桥端口号 → ifIndex


def prescreen_summary() -> None:
    files = sorted(glob.glob(str(HERE / "prescreen-*.json")))
    if not files:
        print("★ 找不到预筛文件")
        return
    data = json.load(open(files[0], encoding="utf-8"))
    cands = data.get("candidates", [])
    print(f"=== 1. 设备清单（预筛 {len(cands)} 台，跳过 {len(data.get('skipped', []))} 台）===")
    # **固件从 `db_firmware` 取，不从 `sysDescr` 解析**：第一版从 sysDescr 里找
    # "Version " 这个串，实际一台都没匹配上、全显示成「(未取到)」——
    # **解析失败显示成「没有数据」**，差点让我得出「两组都没有 V600」的错结论。
    by_group: dict[str, dict[str, int]] = collections.defaultdict(collections.Counter)
    for path in RAW:
        sample = json.load(open(path, encoding="utf-8"))
        if sample.get("valid") is False:
            continue
        group = sample.get("group", "?")
        by_group[group][sample.get("db_firmware") or "(空)"] += 1
    for group in sorted(by_group):
        counter = by_group[group]
        print(f"  {group} 组：{sum(counter.values())} 台 / {len(counter)} 种固件")
        for fw, count in counter.most_common():
            print(f"      {count:3d} x {fw}")
    for group in sorted(by_group):
        has_v600 = any(str(fw).startswith("V600") for fw in by_group[group])
        print(f"  {group} 组有无 V600 固件：{has_v600}"
              f"{'  ← 8 段索引形态可在本组被证伪' if has_v600 else '  ← 8 段形态本组无从验证'}")
    print()

    # ★ 顺带把「两套列名 + 错 OID」这件事钉死：56813 早期样本里的
    #   `base_port_ifindex_std` 到底读的是哪个 OID。
    print("=== 1b. ★ 列的 oid_base（谁是真 dot1dBasePortIfIndex，谁是标错的那列）===")
    seen: dict[str, set[str]] = collections.defaultdict(set)
    for path in RAW:
        sample = json.load(open(path, encoding="utf-8"))
        if sample.get("valid") is False:
            continue
        for name, col in sample["columns"].items():
            seen[name].add(col.get("oid_base", "?"))
    for name in sorted(seen):
        for oid in sorted(seen[name]):
            mark = ""
            if oid == "1.3.6.1.2.1.17.1.4.1.2":
                mark = "   ← 真 dot1dBasePortIfIndex（③ 级换算用的）"
            elif oid == "1.3.6.1.2.1.17.4.4.1.1":
                mark = "   ← ★ dot1dTpPort，**曾被标成 dot1dBasePortIfIndex**"
            print(f"    {name:<24} {oid}{mark}")
    print()


def column_coverage() -> None:
    print("=== 2. 列覆盖与完成度（只统计未标 invalid 的样本）===")
    per_column: collections.Counter = collections.Counter()
    not_completed: list[tuple[str, str, str]] = []
    rounds = collections.Counter()
    for path in RAW:
        sample = json.load(open(path, encoding="utf-8"))
        if sample.get("valid") is False:
            rounds["invalid"] += 1
            continue
        rounds[sample.get("group", "?")] += 1
        for name, col in sample["columns"].items():
            per_column[name] += 1
            if not col.get("completed"):
                not_completed.append((Path(path).name, name, str(col.get("stop_reason"))))
    print(f"  有效样本：56813={rounds['56813']} 台 / 2011={rounds['2011']} 台 "
          f"/ 已标无效={rounds['invalid']} 台")
    for name, count in per_column.most_common():
        print(f"      {name:<22} {count:3d} 份")
    if not_completed:
        print(f"  ★ 未走完的列 {len(not_completed)} 处（**残表不得参与结论**）：")
        for fname, name, stop in not_completed[:10]:
            print(f"      {fname} / {name} / {stop}")
    else:
        print("  所有列 completed=True，0 处残表。")
    print()


def parse_single_index(rows: list[list[str]], base: str) -> dict[int, int]:
    """把「单段索引」的列解析成 {索引: 值}；索引不是单段就跳过（形态不符的行单报）。"""
    out: dict[int, int] = {}
    for oid, value in rows:
        tail = oid[len(base) + 1:] if oid.startswith(base + ".") else ""
        segments = tail.split(".") if tail else []
        if len(segments) == 1 and segments[0].isdigit() and str(value).isdigit():
            out[int(segments[0])] = int(value)
    return out


def b2_fleet_value_compare() -> None:
    print("=== 3. ★ B2 全网逐值比对：hwL2IfPortIfIndex vs dot1dBasePortIfIndex ===")
    print("   判据：**按同一索引比值**；公共索引上值不同才算不一致。")
    print("   索引空间不同（二层接口号 vs 桥端口号）**不记为不一致**，只如实报差集。\n")
    same_index_mismatch = 0
    devices_with_data = 0
    devices_missing_std: list[str] = []   # ★ 只有私有列、缺真标准列 = B2 关不掉的那部分
    only_private_total = only_std_total = common_total = 0
    shapes: collections.Counter = collections.Counter()
    detail: list[str] = []
    for path in RAW:
        sample = json.load(open(path, encoding="utf-8"))
        if sample.get("valid") is False:
            continue
        cols = sample["columns"]
        if COL_PRIVATE not in cols:
            continue
        if COL_STD not in cols:
            # 有私有列却没真标准列 —— 这批样本只读了标错的 `base_port_ifindex_std`
            devices_missing_std.append(f"{sample['ip']} (id={sample['switch_id']})")
            continue
        priv = parse_single_index(cols[COL_PRIVATE]["values"], cols[COL_PRIVATE]["oid_base"])
        std = parse_single_index(cols[COL_STD]["values"], cols[COL_STD]["oid_base"])
        if not priv and not std:
            continue
        devices_with_data += 1
        common = set(priv) & set(std)
        only_priv = set(priv) - set(std)
        only_std = set(std) - set(priv)
        common_total += len(common)
        only_private_total += len(only_priv)
        only_std_total += len(only_std)
        mism = [i for i in sorted(common) if priv[i] != std[i]]
        shapes["索引空间相同" if set(priv) == set(std) else "索引空间不同"] += 1
        if mism:
            same_index_mismatch += 1
            detail.append(f"    {sample['ip']} (id={sample['switch_id']}, {sample.get('db_firmware')}): "
                          f"公共 {len(common)}，**值不一致 {len(mism)}**，"
                          f"例: " + ", ".join(f"{i}: 私有{priv[i]} vs 标准{std[i]}" for i in mism[:3]))
    print(f"  两列**都有**样本的设备：{devices_with_data} 台")
    print(f"  公共索引合计 {common_total}，只在私有侧 {only_private_total}，只在标准侧 {only_std_total}")
    print(f"  索引空间分布：{dict(shapes)}")
    if same_index_mismatch:
        print(f"  ★★ 有 {same_index_mismatch} 台在公共索引上值不一致 —— 这是真差异，必须看：")
        for line in detail:
            print(line)
    else:
        print(f"  ✓ **公共索引 {common_total} 个、0 处值不一致** —— "
              f"两列在有交集的索引上给出同一 ifIndex。")
        if only_private_total or only_std_total:
            print(f"    （另有只在一侧出现的索引 {only_private_total} + {only_std_total}，"
                  f"属**索引空间差异**，不是值冲突）")
    if devices_missing_std:
        print(f"\n  ★ **{len(devices_missing_std)} 台只有私有映射列、没有真 `dot1dBasePortIfIndex`** ——")
        print("    B2 在这些设备上**关不掉**：样本里 `base_port_ifindex_std` 读的是")
        print("    标错的 `1.3.6.1.2.1.17.4.4.1.1`（真身 `dot1dTpPort`），不是 `…17.1.4.1.2`。")
        print(f"    前 5 台：{devices_missing_std[:5]}")
        print("    **补采成本：每台 2 列（`…17.1.4.1.1` + `…17.1.4.1.2`），纯只读、约 0.4 秒/台。**")
    print()


def timing_availability() -> None:
    """E2 / 逐列耗时：今天每列都记了秒数，看能不能当离线数据用。"""
    print("=== 4. 逐列耗时（E2「空表 walk 时长」口径是否已覆盖）===")
    per_column: dict[str, list[float]] = collections.defaultdict(list)
    zero_row: dict[str, int] = collections.Counter()
    for path in RAW:
        sample = json.load(open(path, encoding="utf-8"))
        if sample.get("valid") is False:
            continue
        for name, col in sample["columns"].items():
            if isinstance(col.get("seconds"), (int, float)):
                per_column[name].append(col["seconds"])
            if col.get("rows") == 0:
                zero_row[name] += 1
    for name, values in sorted(per_column.items()):
        values.sort()
        if not values:
            continue
        p95 = values[min(len(values) - 1, int(len(values) * 0.95))]
        print(f"    {name:<22} n={len(values):3d} 中位={sorted(values)[len(values)//2]:.3f}s "
              f"P95={p95:.3f}s 最大={values[-1]:.3f}s  0行的台数={zero_row.get(name, 0)}")
    empty = [name for name, n in zero_row.items() if n]
    if empty:
        print(f"  有空表的列：{empty} —— **空表耗时已按列记下**（E2 口径可离线用）")
    else:
        print("  ★ 今天这 5 列**没有一列出现空表** —— E2「空表 walk 时长」"
              "在本轮样本里**没有天然样本**（Q-BRIDGE 空表列今天没采）。")
    print()


def main() -> int:
    if not RAW:
        print("raw/ 是空的")
        return 1
    prescreen_summary()
    column_coverage()
    b2_fleet_value_compare()
    timing_availability()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
