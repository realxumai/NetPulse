"""N1 对拍 —— 56813 组补读 `dot1dBasePort`（`…17.1.4.1.1`）与
`dot1dBasePortIfIndex`（`…17.1.4.1.2`）两列后，用三条判据关掉台账必采项 **N1**。

**只读盘，不连设备。**

## 为什么要这份对拍

`raw/` 里 56813 组那 55 份样本**从没读过真列**：`base_port_ifindex_std` 的 `oid_base`
是 `1.3.6.1.2.1.17.4.4.1.1`（真身 `dot1dTpPort`，值恒等于索引），于是落盘 verdict 的
对齐走的是**私有映射列反查**。V7 §4.3.1 因此多写了半句「56813 组 12,443 行经
`dot1dBasePortIfIndex` 对齐」——**已撤销**。本脚本把补来的两列合入后重新判。

## 三条判据

- **A（两条独立路径对撞，按 MAC）**：私有 `hwDynFdbPort` 的值（=ifIndex） vs
  标准 `dot1dTpFdbPort` 桥端口号 → **`dot1dBasePortIfIndex`** → ifIndex。
  这是 V7 §4.3.1 被撤销那半句的**正题**，56813 组到底成不成立由它判。
- **B（= 台账 B2，按同一索引）**：私有 `hwL2IfPortIfIndex`（l2if→ifIndex） vs
  **`dot1dBasePortIfIndex`**（桥端口号→ifIndex）逐值比。
  **索引空间不同不记为不一致**，只报差集（V7 §15.1 的判据口径）。
- **C（覆盖）**：哪台两份样本不齐 —— 不齐的不能算进 A/B 的分母。

## 两处刻意的写法

- **基址一律取列的 `oid_base` 字段**，不从记忆拼 OID。私有子树根不同（56813/2011）
  是事实，`oid_base` 是样本自带的自证。
- **`dot1dBasePort` 只当桥端口清单用**：它的 `INDEX { dot1dBasePort }`、值就是端口号，
  **恒等是结构使然**，拿它证明什么等于空转（10-14 那次「参照物恒等」就是这么白信一回）。
  本脚本只报它的行数与端口集合，不拿它当映射。

复用 `compare_56813_samples` 的解析函数（它有 `__main__` 保护，import 安全）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import compare_56813_samples as cmp  # noqa: E402  复用解析，不复写

RAW = HERE / "raw"
RAW_N1 = HERE / "raw_n1"
OUT = HERE / "compare_n1"


def load_latest(directory: Path) -> dict[int, tuple[str, dict]]:
    """每台取**最新的有效**样本。`valid is False` 的轮次跳过（11:28 那轮已标废）。"""
    best: dict[int, tuple[str, dict]] = {}
    for path in sorted(directory.glob("*.json")):
        sample = json.loads(path.read_text(encoding="utf-8"))
        if sample.get("valid") is False:
            continue
        sid = int(sample["switch_id"])
        stamp = path.name.rsplit("-", 1)[0]
        if sid not in best or stamp > best[sid][0]:
            best[sid] = (stamp, sample)
    return best


def pick(sample: dict | None, *names: str) -> tuple[str | None, dict | None]:
    """按候选名取列。**返回列自带的 `oid_base`**，不拼 OID。"""
    if not sample:
        return None, None
    cols = sample.get("columns") or {}
    for name in names:
        column = cols.get(name)
        if isinstance(column, dict) and column.get("values") is not None:
            return name, column
    return None, None


def judge(raw: dict | None, n1: dict | None) -> dict:
    verdict: dict = {}
    if raw is None:
        verdict["skip_reason"] = "raw/ 里没有这台的有效样本（被跳过或该轮已标废）"
        return verdict
    verdict.update({"ip": raw.get("ip"), "firmware": raw.get("db_firmware"),
                    "group": raw.get("group"), "stale": raw.get("timing", {}).get("stale")})

    priv_name, priv = pick(raw, "fdb_port_private", "fdb_port_56813")
    map_name, map_col = pick(raw, "map_ifindex_private", "map_ifindex_56813")
    _, std = pick(raw, "fdb_port_std")
    # **不能写成 `pick(n1, …) or pick(raw, …)`**：`pick` 找不到时返回 `(None, None)`，
    # 而**非空元组是真值**，于是 `or` 右半边永远不执行 —— 2011 组那 22 台会被误报
    # 「缺列：bridge_ifindex」（它们的列在 raw/ 里，只是第一版没走到那一步）。
    # 又一次「探针的错被当成数据的缺」，与先查设备不先查探针同型。
    bridge_name, bridge = pick(n1, "bridge_ifindex_std")
    bridge_source = "raw_n1" if bridge else None
    if bridge is None:
        bridge_name, bridge = pick(raw, "bridge_ifindex_std")
        bridge_source = "raw" if bridge else None
    port_name, port_col = pick(n1, "bridge_port_std")
    if port_col is None:
        port_name, port_col = pick(raw, "bridge_port_std")

    verdict["columns"] = {"private_fdb": priv_name, "private_map": map_name,
                          "standard_fdb": std and "fdb_port_std",
                          "bridge_ifindex": bridge_name, "bridge_port": port_name}
    verdict["bridge_source"] = bridge_source

    missing = [k for k, v in {"private_fdb": priv, "standard_fdb": std,
                              "bridge_ifindex": bridge}.items() if v is None]
    if missing:
        verdict["skip_reason"] = f"缺列：{', '.join(missing)}"
        return verdict

    # 列本身可信吗（残表不参与结论，AGENTS 铁律）
    reports, usable = {}, True
    for key, column in (("private_fdb", priv), ("bridge_ifindex", bridge),
                        ("standard_fdb", std), ("private_map", map_col)):
        if column is None:
            continue
        reports[key] = {"rows": column["rows"], "completed": column["completed"],
                        "stop_reason": column["stop_reason"],
                        "oid_base": column["oid_base"]}
        if not (column["completed"] and column["stop_reason"] == "end_of_column"):
            usable = False
    verdict["column_reports"] = reports
    verdict["usable"] = usable and not verdict.get("stale")

    private, fdb_shapes = cmp.parse_private_fdb(priv["values"], priv["oid_base"])
    standard, std_shapes = cmp.parse_standard_fdb(std["values"])
    bridge_map = cmp.parse_bridge_ports(bridge["values"])
    mapping, map_shapes = (cmp.parse_private_map(map_col["values"], map_col["oid_base"])
                           if map_col else ({}, {}))

    # ---- A：两条独立路径对撞（按 MAC） ------------------------------------
    common = sorted(set(private) & set(standard))
    a_aligned, a_mismatch, a_unaligned = [], [], []
    ifindex_to_l2if = {v: k for k, v in mapping.items()}
    for mac in common:
        got = private[mac]["ifindex"]
        std_port = standard[mac]
        expected = bridge_map.get(std_port)
        if expected is None:
            a_unaligned.append({"mac": mac, "private_value": got,
                                "standard_port": std_port,
                                "why": "标准 FDB 给了桥端口号，dot1dBasePortIfIndex 里没有它"})
        elif got != expected:
            a_mismatch.append({"mac": mac, "private_ifindex": got,
                               "standard_bridge_port": std_port,
                               "standard_ifindex": expected,
                               "private_l2if": ifindex_to_l2if.get(got)})
        else:
            a_aligned.append(mac)
    verdict["A_two_paths"] = {
        "alignment": "私有值=ifIndex；标准值=桥端口号 → dot1dBasePortIfIndex → ifIndex（独立双路径）",
        "private_macs": len(private), "standard_rows": len(standard),
        "standard_odd_rows": len(std_shapes["odd_rows"]),
        "common": len(common), "aligned": len(a_aligned),
        "value_mismatch": a_mismatch[:10], "value_mismatch_count": len(a_mismatch),
        "unaligned": a_unaligned[:10], "unaligned_count": len(a_unaligned),
        "multi_vlan_macs": sum(1 for e in private.values() if e["multi_vlan"]),
        "fdb_segment_histogram": fdb_shapes["segment_histogram"],
        "pass": usable and len(a_mismatch) == 0,
    }

    # ---- B（= 台账 B2）：映射两列按同一索引逐值 ---------------------------
    only_private = sorted(set(mapping) - set(bridge_map))
    only_std = sorted(set(bridge_map) - set(mapping))
    common_idx = sorted(set(mapping) & set(bridge_map))
    b_mismatch = [{"index": k, "private_ifindex": mapping[k],
                   "standard_ifindex": bridge_map[k]}
                  for k in common_idx if mapping[k] != bridge_map[k]]
    verdict["B_same_index"] = {
        "alignment": "索引=桥端口号/二层接口号，值=ifIndex；**索引空间不同只报差集，不算不一致**",
        "private_map_rows": len(mapping), "bridge_map_rows": len(bridge_map),
        "private_map_shapes": map_shapes.get("segment_histogram"),
        "map_unverified_rows": len(map_shapes.get("unverified_rows") or []),
        "common": len(common_idx), "equal": len(common_idx) - len(b_mismatch),
        "value_mismatch": b_mismatch[:10], "value_mismatch_count": len(b_mismatch),
        "only_in_private": len(only_private), "only_in_private_examples": only_private[:10],
        "only_in_bridge": len(only_std), "only_in_bridge_examples": only_std[:10],
        "pass": usable and len(b_mismatch) == 0,
    }

    # ---- 桥端口清单（只报集合，不拿恒等当证据） ---------------------------
    if port_col:
        ports = {int(o.split(".")[-1]): int(v) for o, v in port_col["values"]
                 if v.isdigit() and o.split(".")[-1].isdigit()}
        verdict["bridge_port_inventory"] = {
            "oid_base": port_col["oid_base"], "rows": port_col["rows"],
            "ports": len(ports),
            "note": "dot1dBasePort 的 INDEX 就是端口号、值=端号，**恒等是结构使然，不作证据**",
        }
    return verdict


def main() -> int:
    raw_latest = load_latest(RAW)
    n1_latest = load_latest(RAW_N1)
    OUT.mkdir(exist_ok=True)

    agg = {"raw_valid_devices": len(raw_latest), "raw_n1_devices": len(n1_latest),
           "judged": 0, "skipped": {},
           "A": {"devices_pass": 0, "common": 0, "aligned": 0,
                 "value_mismatch": 0, "unaligned": 0},
           "B": {"devices_pass": 0, "common": 0, "equal": 0,
                 "value_mismatch": 0, "only_private": 0, "only_bridge": 0}}
    rows = []
    for sid in sorted(set(raw_latest) | set(n1_latest)):
        raw = raw_latest.get(sid, (None, None))[1]
        n1 = n1_latest.get(sid, (None, None))[1]
        verdict = {"switch_id": sid, "n1_sample": n1_latest.get(sid, (None, None))[0]}
        verdict.update(judge(raw, n1))
        (OUT / f"{sid}.json").write_text(
            json.dumps(verdict, ensure_ascii=False, indent=2),
            encoding="utf-8", newline="\n")

        if verdict.get("skip_reason"):
            agg["skipped"][verdict["skip_reason"]] = \
                agg["skipped"].get(verdict["skip_reason"], 0) + 1
            rows.append((sid, verdict.get("firmware"), "-", verdict["skip_reason"]))
            continue
        agg["judged"] += 1
        a, b = verdict["A_two_paths"], verdict["B_same_index"]
        agg["A"]["common"] += a["common"]; agg["A"]["aligned"] += a["aligned"]
        agg["A"]["value_mismatch"] += a["value_mismatch_count"]
        agg["A"]["unaligned"] += a["unaligned_count"]
        agg["A"]["devices_pass"] += 1 if a["pass"] else 0
        agg["B"]["common"] += b["common"]; agg["B"]["equal"] += b["equal"]
        agg["B"]["value_mismatch"] += b["value_mismatch_count"]
        agg["B"]["only_private"] += b["only_in_private"]
        agg["B"]["only_bridge"] += b["only_in_bridge"]
        agg["B"]["devices_pass"] += 1 if b["pass"] else 0
        rows.append((sid, verdict.get("firmware"),
                     f"A {a['aligned']}/{a['common']} miss={a['value_mismatch_count']} | "
                     f"B {b['equal']}/{b['common']} miss={b['value_mismatch_count']} "
                     f"私有独有 {b['only_in_private']} 标准独有 {b['only_in_bridge']}",
                     "stale" if verdict.get("stale") else
                     ("" if a["pass"] and b["pass"] else "★需查")))

    (HERE / "compare_n1_summary.json").write_text(
        json.dumps(agg, ensure_ascii=False, indent=2),
        encoding="utf-8", newline="\n")

    print(f"{'id':>6} {'firmware':<22} A/B 判据与差集")
    print("-" * 104)
    for sid, fw, detail, flag in rows:
        print(f"{sid:>6} {str(fw):<22} {detail} {flag}")

    print("\n=== 汇总 ===")
    print(f"  raw 有效设备 {agg['raw_valid_devices']} / raw_n1 {agg['raw_n1_devices']} "
          f"/ 实际判定 {agg['judged']}")
    for reason, n in agg["skipped"].items():
        print(f"  ★ 未判定 {n} 台：{reason}")
    a = agg["A"]; b = agg["B"]
    print(f"  A 两条独立路径：过 {a['devices_pass']} 台，公共 MAC {a['common']}，"
          f"对齐 {a['aligned']}，**值不符 {a['value_mismatch']}**，"
          f"桥端口缺映射 {a['unaligned']}")
    print(f"  B 同索引逐值（=B2）：过 {b['devices_pass']} 台，公共索引 {b['common']}，"
          f"相等 {b['equal']}，**值不符 {b['value_mismatch']}**；"
          f"索引差集 只私有 {b['only_private']} / 只标准 {b['only_bridge']}")

    bad = (a["value_mismatch"] or b["value_mismatch"]
           or agg["skipped"])
    if bad:
        print("\n★ 存在值不符或未判定设备 —— 见 compare_n1/*.json")
        return 1
    print("\n★ 全部判定设备 A/B 无值不符、无缺列 → **N1 与 B2 闭合**。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
