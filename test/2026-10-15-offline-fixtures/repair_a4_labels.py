"""修 `a4_fleet_p95.json` 的两个毛病：列名乱码 + CRLF 行尾。

**标签不是「丢了」，是「错了」**：文件里没有 U+FFFD（替换字符数为 0），
说明写盘时中文走了错误的编码往返，**ASCII 部分完好**——`ARP`、`ifName`、`ifOperStatus`、
`PVID`、`LLDP`、`Q-BRIDGE`、`2011`、`56813`、`BRIDGE` 这些记号都还在。
所以不需要猜，按记号定标签；定不了的宁可报错，也不猜一个像样的中文上去。

**正确标签的权威来源是脚本自己的常量**（`a4_fleet_p95.py` 的 `TIER_COLUMNS` / `AFTER_TIER`），
不是重打一遍——又一次「先读代码、再改数据」。

**为什么不能直接按位置映射**：每个设备的 `column_seconds` 只有它**实际走到的列**
（本批是 7 个，不是 9 个：`② 私有 56813` 只在 56813 设备上出现，`③ BRIDGE 兜底` 只在 4 台上出现），
按固定顺序映射会把标签贴错行，而贴错之后**数字还各自成立**，更没人会发现。

行尾：原文件是 CRLF（19215 个 CR），`.gitattributes` 只保证**入库**归一化，
工作区里就是 CRLF。AGENTS.md 已经因此踩过两次，所以这里统一写回 LF。

用法：
    backend\\.venv\\Scripts\\python.exe test\\2026-10-15-offline-fixtures\\repair_a4_labels.py
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95.json"
SCRIPT = ROOT / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95.py"

# 权威标签直接抄脚本常量，不要凭记忆重打
TIER_LABELS = ("① Q-BRIDGE", "② 私有 2011", "② 私有 56813", "③ BRIDGE 兜底")
AFTER_LABELS = ("ARP", "接口名 ifName", "接口状态 ifOperStatus",
                "端口 PVID", "LLDP 邻居")

# 记号 → 标签。**匹配用「最长记号优先」，不是「恰好命中一个」**：
# `① Q-BRIDGE` 这一列名里同时含 `Q-BRIDGE` 和 `BRIDGE`，按顺序判会贴成兜底那一列，
# 而**贴错之后数字还各自成立**，比没贴更难发现。
MARKERS = (
    ("Q-BRIDGE", TIER_LABELS[0]),
    ("ifOperStatus", AFTER_LABELS[2]),
    ("56813", TIER_LABELS[2]),
    ("2011", TIER_LABELS[1]),
    ("BRIDGE", TIER_LABELS[3]),
    ("ifName", AFTER_LABELS[1]),
    ("PVID", AFTER_LABELS[3]),
    ("LLDP", AFTER_LABELS[4]),
    ("ARP", AFTER_LABELS[0]),
)


def label_for(key: str) -> str:
    hits = [(len(token), label) for token, label in MARKERS if token in key]
    if not hits:
        raise SystemExit(f"认不出列名 {key!r}：没有任何记号命中。"
                         f"宁可报错也不要猜一个像样的中文上去。")
    hits.sort(reverse=True)
    if len(hits) > 1 and hits[0][0] == hits[1][0]:
        raise SystemExit(f"列名 {key!r} 命中两个等长记号：{hits[:2]}，无法判定")
    return hits[0][1]


def main() -> int:
    # 1) 先确认脚本常量与本脚本抄的一致——抄错的话这里就炸
    source = io.open(SCRIPT, encoding="utf-8").read()
    for label in TIER_LABELS + AFTER_LABELS:
        if f'"{label}"' not in source:
            raise SystemExit(f"脚本常量里没有 {label!r}，本脚本抄错了")

    raw = io.open(TARGET, encoding="utf-8", newline="").read()
    data = json.loads(raw)

    # 2) 收集所有乱码列名
    broken: set[str] = set()
    for entry in data["switches"]:
        broken |= set(entry["column_seconds"]) | set(entry["column_rows"])
    for label, _oid, _src in data["tier_columns"]:
        broken.add(label)

    mapping = {}
    for key in sorted(broken):
        mapping[key] = label_for(key)

    # 3) 文本级替换，保留其余字节。tier_columns 里标签是数组元素（后面跟逗号），
    #    所以只按完整的 JSON 字符串记号替换，不带冒号。
    replaced = {}
    for broken_key, good in mapping.items():
        token = f'"{broken_key}"'
        count = raw.count(token)
        if count == 0:
            raise SystemExit(f"{broken_key!r} 在原文里找不到，先查解析器")
        raw = raw.replace(token, f'"{good}"')
        replaced[broken_key] = count

    # 4) 行尾归一为 LF
    crlf = raw.count("\r\n")
    raw = raw.replace("\r\n", "\n")

    # 5) 落盘前重新解析一遍，并核对标签与 OID 的对应关系没被贴错
    check = json.loads(raw)
    by_oid = {oid: label for label, oid, _src in check["tier_columns"]}
    expected = {
        "1.3.6.1.2.1.17.7.1.2.2.1.2": TIER_LABELS[0],
        "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4": TIER_LABELS[1],
        "1.3.6.1.4.1.56813.5.25.42.2.1.3.1.4": TIER_LABELS[2],
        "1.3.6.1.2.1.17.4.3.1.2": TIER_LABELS[3],
    }
    if by_oid != expected:
        raise SystemExit(f"标签与 OID 的对应关系不对：{by_oid}")
    for entry in check["switches"]:
        for column in ("column_seconds", "column_rows"):
            for key in entry[column]:
                if key not in TIER_LABELS + AFTER_LABELS:
                    raise SystemExit(f"{entry['id']} 的 {column} 里还有乱码列名 {key!r}")

    with io.open(TARGET, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(raw)

    print(f"列名修复 {len(mapping)} 种，替换 {sum(replaced.values())} 处：")
    for broken_key, count in sorted(replaced.items()):
        print(f"  {broken_key!r} -> {mapping[broken_key]!r}  ×{count}")
    print(f"行尾 CRLF -> LF：{crlf} 处")
    print(f"落盘：{TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())