"""对拍 56813 私有列与标准表，逐条判 J1–J6（计划见同目录 `NOTES.md`）。

**输入**：`raw/<stamp>-<id>.json`（采集脚本落的原始 varbind）
**输出**：`compare/<stamp>-<id>.json`（每台一份判据结果）+ 终端汇总

## 为什么要「对拍」而不是「比行数」

现场已经看到行数不一致的实例：`.12`（id=320）私有列 **396 行**、标准表 **394 行**。
**行数不一致既可能是设备布局不同，也可能是两次读之间 MAC 漂移/老化**，
而**行数一致也不代表逐行一致**（全网那 3 次「行数一致」的映射列从未逐值核过）。
所以本脚本**只做逐行键值比对**，并把差异分成三类分别报告：

| 分类 | 含义 | 归属 |
|---|---|---|
| `only_private` / `only_standard` | 某一侧多出来的 (MAC, VLAN) 键 | **先查探针与时间窗**，再谈设备 |
| `value_mismatch` | 同一个键，私有列的 ifIndex 与标准列经映射后不等 | **布局/语义被证伪** |
| `unverified` | 索引解码用的假设不成立（例如把索引首段当二层接口号解不通） | **是我的推断不成立，不是设备的错** |

> **最后一行是本脚本存在的关键**：`unverified` 与 `mismatch` 必须分开。
> 把「我解不出来」写成「设备不一致」，就是本仓库反复犯的那类错
> （`completed=True` ≠ 走完了表、跨列指标恒 ≥1、探针的错写成设备的缺陷）。
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "raw"
OUT = HERE / "compare"

FDB_SUFFIX = ".2.1.3.1.4"                 # FDB 的端口列（值即 ifIndex）
MAP_SUFFIX = ".1.1.1.3.1.2"               # hwL2IfPortIfIndex：二层接口号 → ifIndex
STD_FDB_PORT = "1.3.6.1.2.1.17.4.3.1.2"  # dot1dTpFdbPort：索引=只有 MAC，值=桥端口号
STD_BRIDGE_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"   # **dot1dBasePortIfIndex**（桥端口 → ifIndex）
STD_BRIDGE_PORT = "1.3.6.1.2.1.17.1.4.1.1"      # dot1dBasePort（索引=桥端口，值=桥端口号）

# 索引形态的**已见集合**（J1）。新增形态 = 发现新东西，不是「不通过」。
KNOWN_FDB_SEGMENTS = (8, 9)          # 8 段=空 VSI 名，9 段=1.48（即 '0'）
KNOWN_MAP_SEGMENTS = (1,)            # hwL2IfPortNum 单段索引


def mac_key(segments: list[str]) -> str:
    return ":".join(f"{int(s):02x}" for s in segments[:6])


def parse_private_fdb(rows: list[list[str]], base: str) -> tuple[dict, dict]:
    """私有 FDB 端口列 -> `{mac: {...}}` 与形态统计。

    **键用 MAC 而不是 (MAC, VLAN)** —— 这是 2026-10-15 实测改的：
    我第一版按 `(mac, vlan)` 建键，结果三台设备全部「标准表 0 行」。
    查原始 OID 才发现**标准表那边根本没有 VLAN**：
    `dot1dTpFdbEntry` 的原文是 `INDEX { dot1dTpFdbAddress }`（BRIDGE-MIB 第 807 行），
    索引只有 6 段 MAC；私有列是 `MAC + VLAN + VSI名长度 + VSI名`（9 段）。
    **两边的键空间不同，按 (mac, vlan) 对拍在结构上就不可能成立。**

    代价是：**同一个 MAC 出现在多个 VLAN 时，私有侧会有多行、标准侧只有一行**，
    所以行数不等是**正常的**，必须记 `multi_vlan` 而不是当成差异。
    """
    table: dict[str, dict] = {}
    shapes: Counter = Counter()
    unknown: list[dict] = []
    for oid, value in rows:
        tail = oid[len(base) + 1:]
        segments = tail.split(".") if tail else []
        shapes[len(segments)] += 1
        if len(segments) < 7:
            unknown.append({"oid": oid, "value": value,
                            "why": f"索引只有 {len(segments)} 段，不足 7 段（MAC6+VLAN）"})
            continue
        mac = mac_key(segments)
        vlan = int(segments[6])
        entry = table.setdefault(mac, {"ifindex": None, "vlans": [], "tails": []})
        entry["vlans"].append(vlan)
        entry["tails"].append(segments[7:])
        # 同一 MAC 落在不同 VLAN 却给出不同 ifIndex，是**真问题**，留给 J2 判
        if entry["ifindex"] is None:
            entry["ifindex"] = int(value) if value.isdigit() else value
        elif entry["ifindex"] != (int(value) if value.isdigit() else value):
            entry.setdefault("ifindex_conflict", []).append(
                {"vlan": vlan, "ifindex": value})
    for entry in table.values():
        entry["multi_vlan"] = len(entry["vlans"]) > 1
    return table, {"segment_histogram": dict(sorted(shapes.items())),
                   "unknown_rows": unknown}


def parse_standard_fdb(rows: list[list[str]]) -> tuple[dict[str, int], dict]:
    """标准 `dot1dTpFdbPort`：索引 = **只有 MAC 6 字节**（原文 `INDEX { dot1dTpFdbAddress }`），
    值 = **桥端口号**。段数不是 6 的行单独记 `odd_rows`，不静默丢掉。"""
    table: dict[str, int] = {}
    odd: list[dict] = []
    for oid, value in rows:
        tail = oid[len(STD_FDB_PORT) + 1:]
        segments = tail.split(".") if tail else []
        if len(segments) != 6 or not value.isdigit():
            odd.append({"oid": oid, "value": value, "segments": len(segments)})
            continue
        table[mac_key(segments)] = int(value)
    return table, {"odd_rows": odd}


def parse_bridge_ports(rows: list[list[str]]) -> dict[int, int]:
    """**`dot1dBasePortIfIndex`（`1.3.6.1.2.1.17.1.4.1.2`）**：索引 = 桥端口号，值 = ifIndex。

    **这个 OID 我先前标错过两次**，两次都是「凭印象」而不是查原文：
    把 `…17.4.4.1.1`（真身 `dot1dTpPort`，值本来就是 ifIndex，所以看起来「恒等」）
    当成了它，又把 `…17.4.4.1.2`（真身 `dot1dTpPortMaxInfo`，1500 是上限值）当成了 `dot1dBasePort`。
    **两次都靠 `resolve_oids.py` 核出真身才纠正。**
    真正的映射表在 `dot1Base` 子树（`.17.1.4`）下，`dot1dBridge`（`.17.4`）里没有。
    """
    out: dict[int, int] = {}
    for oid, value in rows:
        tail = oid[len(STD_BRIDGE_IFINDEX) + 1:]
        segments = tail.split(".") if tail else []
        if len(segments) == 1 and segments[0].isdigit() and value.isdigit():
            out[int(segments[0])] = int(value)
    return out


def parse_private_map(rows: list[list[str]], base: str) -> tuple[dict[int, int], dict]:
    """私有映射列：索引首段当作 `hwL2IfPortNum`（二层接口号），值 = ifIndex。

    **`hwL2IfPortNum` 是 `not-accessible` 的索引列，agent 不供实例**，
    所以接口号只能从可读列的 OID 索引里解析 —— 与 `hwdbDynFdbMac` 同一个坑。
    **若解析不出单段索引，返回 `unverified` 而不是 mismatch**。
    """
    mapping: dict[int, int] = {}
    shapes: Counter = Counter()
    unverified: list[dict] = []
    for oid, value in rows:
        tail = oid[len(base) + 1:]
        segments = tail.split(".") if tail else []
        shapes[len(segments)] += 1
        if len(segments) != 1 or not segments[0].isdigit() or not value.isdigit():
            unverified.append({"oid": oid, "value": value,
                               "why": f"索引 {len(segments)} 段 / 值非数字，"
                                      f"「索引首段=二层接口号」这个假设不成立"})
            continue
        mapping[int(segments[0])] = int(value)
    return mapping, {"segment_histogram": dict(sorted(shapes.items())),
                     "unverified_rows": unverified}


def compare(sample: dict) -> dict:
    verdict: dict = {"switch_id": sample["switch_id"], "ip": sample["ip"],
                     "firmware": sample["db_firmware"],
                     "stale": sample["timing"]["stale"]}
    columns = sample["columns"]

    # J5 / J6 —— 先看表本身可不可信，再谈内容
    for name, column in columns.items():
        verdict.setdefault("column_reports", {})[name] = {
            "rows": column["rows"], "completed": column["completed"],
            "stop_reason": column["stop_reason"],
            "crossed_mid_walk": column["crossed_mid_walk"]}
    verdict["J5_complete"] = all(c.get("completed") is True
                                 and c.get("stop_reason") == "end_of_column"
                                 for c in columns.values())
    verdict["J6_no_cross"] = all(c.get("crossed_mid_walk") == 0
                                 for c in columns.values())
    verdict["usable"] = verdict["J5_complete"] and not sample["timing"]["stale"]

    root = sample["private_root"]
    col_fdb = root + FDB_SUFFIX
    col_map = root + MAP_SUFFIX
    private, fdb_shapes = parse_private_fdb(columns["fdb_port_private"]["values"], col_fdb)
    standard, std_shapes = parse_standard_fdb(columns["fdb_port_std"]["values"])
    bridge = parse_bridge_ports(columns["bridge_ifindex_std"]["values"])
    bridge_port_col = {}
    for oid, value in columns.get("bridge_port_std", {}).get("values", []):
        tail = oid[len(STD_BRIDGE_PORT) + 1:]
        head = tail.split(".")[0] if tail else ""
        if head.isdigit() and value.isdigit():
            bridge_port_col[int(head)] = int(value)

    # J1 —— 索引形态
    new_shapes = sorted(set(fdb_shapes["segment_histogram"]) - set(KNOWN_FDB_SEGMENTS))
    verdict["J1_index_shapes"] = {
        "histogram": fdb_shapes["segment_histogram"],
        "known": list(KNOWN_FDB_SEGMENTS), "new": new_shapes,
        "pass": not new_shapes and not fdb_shapes["unknown_rows"],
        "unknown_rows": fdb_shapes["unknown_rows"][:5]}

    # J2 —— 逐行比对：**标准表经 `dot1dBasePortIfIndex` 映射后，应与私有列的值（ifIndex）相等**
    #
    # **这一版换掉了参照物，换的依据是「先核 OID 真身」**：
    # 前一版拿 `…17.4.4.1.1`（真身 `dot1dTpPort`）当映射表，得出 100% 不符、恒定差 5，
    # 差点把**探针用错 OID** 写成「56813 布局与 2011 不同」。
    # 现在用的是 `dot1dBasePortIfIndex`（`…17.1.4.1.2`）—— **标准 BRIDGE 表**，
    # 于是这条判据是**两条独立路径对撞**（标准 BRIDGE 表 vs 厂商私有表），不是私有表自证。
    only_private = sorted(set(private) - set(standard))
    only_standard = sorted(set(standard) - set(private))
    common = sorted(set(private) & set(standard))
    mapping, map_shapes = parse_private_map(columns["map_ifindex_private"]["values"], col_map)
    ifindex_to_l2if = {ifindex: num for num, ifindex in mapping.items()}
    aligned, unaligned, value_mismatch = [], [], []
    for mac in common:
        got = private[mac]["ifindex"]
        std_port = standard[mac]
        expected = bridge.get(std_port)          # ← 标准表的换算结果
        if expected is None:
            unaligned.append({"mac": mac, "private_value": got, "standard_port": std_port,
                              "why": "标准 FDB 给了桥端口号，但 dot1dBasePortIfIndex 里没有它"})
        elif got != expected:
            value_mismatch.append({"mac": mac, "private_ifindex": got,
                                   "standard_bridge_port": std_port,
                                   "standard_ifindex": expected,
                                   "private_l2if": ifindex_to_l2if.get(got)})
        else:
            aligned.append({"mac": mac, "private_ifindex": got,
                            "standard_bridge_port": std_port,
                            "standard_ifindex": expected,
                            "private_l2if": ifindex_to_l2if.get(got)})
    multi_vlan = [mac for mac, entry in private.items() if entry["multi_vlan"]]
    conflicts = [{"mac": mac, "detail": entry["ifindex_conflict"]}
                 for mac, entry in private.items() if "ifindex_conflict" in entry]
    in_ifindex_set = sum(1 for e in private.values()
                         if isinstance(e["ifindex"], int) and e["ifindex"] in set(bridge.values()))
    verdict["J2_row_compare"] = {
        "key": "mac（两侧键空间不同：私有含 VLAN，标准表不含）",
        "alignment": "私有值=ifIndex；标准值=桥端口号 → dot1dBasePortIfIndex → ifIndex。"
                     "**两条独立路径对撞，不是私有表自证**",
        "private_rows": sum(len(e["vlans"]) for e in private.values()),
        "private_macs": len(private),
        "standard_rows": len(standard),
        "standard_odd_rows": len(std_shapes["odd_rows"]),
        "common": len(common),
        "private_values_inside_standard_ifindex_set": f"{in_ifindex_set}/{len(private)}",
        "multi_vlan_macs": len(multi_vlan),
        "multi_vlan_examples": [{"mac": mac, "vlans": private[mac]["vlans"],
                                 "ifindex": private[mac]["ifindex"]}
                                for mac in multi_vlan[:5]],
        "ifindex_conflicts": conflicts[:5],
        "only_private": only_private[:20], "only_private_count": len(only_private),
        "only_standard": only_standard[:20], "only_standard_count": len(only_standard),
        "aligned_count": len(aligned),
        "aligned_examples": aligned[:3],
        "value_mismatch": value_mismatch[:20], "value_mismatch_count": len(value_mismatch),
        "unaligned": unaligned[:10], "unaligned_count": len(unaligned),
        "pass": (not only_private and not only_standard and not value_mismatch
                 and not unaligned and not conflicts and not std_shapes["odd_rows"])}

    # 参照物可信度 —— **这一项不是「设备对不对」，是「我们拿来比的东西对不对」**
    identity = all(b == i for b, i in bridge_port_col.items()) if bridge_port_col else None
    verdict["reference_quality"] = {
        "dot1dBasePort_equals_its_index": identity,
        "dot1dBasePortIfIndex_sample": dict(list(bridge.items())[:6]),
        "note": "**这一项以前写的是「恒等即不可信」，是错的**——"
                "我当时把 `…17.4.4.1.1`（真身 dot1dTpPort，值本来就是 ifIndex）当成了映射表。"
                "真映射表在 `dot1Base` 子树 `…17.1.4` 下，与 `dot1dTpPort` 无关。"}

    # J3 / J4 —— 私有映射列
    verdict["J3_map_values"] = {
        "rows": len(mapping), "shapes": map_shapes["segment_histogram"],
        "unverified_rows": len(map_shapes["unverified_rows"]),
        "pass": not map_shapes["unverified_rows"]
                and set(map_shapes["segment_histogram"]) <= set(KNOWN_MAP_SEGMENTS),
        "note": "私有映射列只判「索引形态是否已知」——"
                "**上一版拿标准桥端口表当「合法 ifIndex 集合」是判据本身的错**"
                "（桥端口表覆盖不到 GE0/0/24 这类口，于是报出 5 个「孤儿」，而它们是好的）。"
                "**参照物的覆盖范围不能当值域合法性的判据。**"}
    verdict["J4_map_shape"] = {
        "shapes": map_shapes["segment_histogram"],
        "known": list(KNOWN_MAP_SEGMENTS),
        "pass": set(map_shapes["segment_histogram"]) <= set(KNOWN_MAP_SEGMENTS),
        "unverified": map_shapes["unverified_rows"][:5],
        "note": "同机 2011 树与 56813 树互斥，J4 的「与 2011 同构」只能跨设备比；"
                "本项只判「索引形态是否已知」"}
    verdict["pass_all"] = all(verdict[key]["pass"] for key in
                              ("J1_index_shapes", "J2_row_compare",
                               "J3_map_values", "J4_map_shape"))
    return verdict


def main() -> int:
    if not RAW.exists():
        print("还没有 raw/ 样本，先跑 collect_56813_samples.py")
        return 1
    OUT.mkdir(exist_ok=True)
    samples = sorted(RAW.glob("*.json"), key=lambda p: p.stat().st_mtime)
    if not samples:
        print("raw/ 是空的")
        return 1

    # 样本文件名是 `<YYYYMMDD-HHMMSS>-<switch_id>.json`。
    # **去掉最后一段 `-<id>.json` 才是轮次戳**（`rsplit("-", 1)`）。
    # 我在这里错过两次：第一次写 `split("-")[0]` 拿到日期，第二次写 `rsplit("-", 2)[0]`
    # 也还是日期 —— 两次的后果都是「只对最新一轮出判据」这句失效、把历史轮次一起算进来，
    # **而输出里看不出异常**。轮次戳必须能被人一眼核对，所以按文件名分割后要在打印里回显。
    latest_stamp = samples[-1].name.rsplit("-", 1)[0]      # 20261015-112401
    print(f"raw/ 共 {len(samples)} 份样本，只对最新一轮 `{latest_stamp}` 出判据\n")
    verdicts = []
    for path in samples:
        if path.name.rsplit("-", 1)[0] != latest_stamp:
            continue
        sample = json.loads(path.read_text(encoding="utf-8"))
        verdict = compare(sample)
        verdicts.append(verdict)
        (OUT / path.name).write_text(json.dumps(verdict, ensure_ascii=False, indent=2),
                                     encoding="utf-8", newline="\n")  # 行尾：见 collect 的注释
        flag = "PASS" if verdict["pass_all"] else "FAIL"
        usable = "" if verdict["usable"] else "  ★样本降级（没走完或 stale）"
        print(f"[{flag}] id={verdict['switch_id']:<5} {verdict['ip']:<16} "
              f"{verdict['firmware']}{usable}")
        print(f"       J1 索引形态 {verdict['J1_index_shapes']['histogram']} "
              f"新形态={verdict['J1_index_shapes']['new'] or '无'}")
        j2 = verdict["J2_row_compare"]
        print(f"       J2 逐行(键=MAC) 私有行={j2['private_rows']} 标准行={j2['standard_rows']} "
              f"共同={j2['common']}")
        print(f"          经 dot1dBasePortIfIndex 对齐成功={j2['aligned_count']} "
              f"不符={j2['value_mismatch_count']} 解不出={j2['unaligned_count']} "
              f"仅私有={j2['only_private_count']} 仅标准={j2['only_standard_count']} "
              f"多VLAN的MAC={j2['multi_vlan_macs']}")
        j3 = verdict["J3_map_values"]
        print(f"       J3 映射列 rows={j3['rows']} 形态={j3['shapes']} "
              f"解不出的行={j3['unverified_rows']}")
        rq = verdict["reference_quality"]
        print(f"       参照物  dot1dBasePortIfIndex 样例={list(rq['dot1dBasePortIfIndex_sample'].items())[:3]}")
        print(f"       J5 全部走完={verdict['J5_complete']} "
              f"J6 中途跨列=0 → {verdict['J6_no_cross']} "
              f"读间隔={sample['timing']['read_span_seconds']}s")
        if j2["value_mismatch"]:
            print(f"       不符样例：{j2['value_mismatch'][:3]}")
        if j2["only_private"] or j2["only_standard"]:
            print(f"       差异 MAC：仅私有={j2['only_private'][:4]} "
                  f"仅标准={j2['only_standard'][:4]}")
        print()

    ok = sum(1 for v in verdicts if v["pass_all"])
    print(f"合计：{ok}/{len(verdicts)} 台 J1–J4 全过")
    if ok != len(verdicts):
        print("**有不过的项时，先查探针与时间窗，再谈设备**（AGENTS 铁律）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
