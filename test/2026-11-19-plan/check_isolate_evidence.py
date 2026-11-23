"""校验隔离 VLAN 固件证据：9 个固件串 ⇔ 9 份 `c3_*.txt` ⇔ `results.json`。

判据（任一不满足退出码 1）：
1. `evidence/c3_*.txt` 恰 9 份（2026-11-20 追加 `.27` 的 R024）；
2. `results.json` 恰 9 条，`ok` 全为 true；
3. 固件串、switch_id 互不重复，且与证据文件一一对应；
4. 每条的 `base_vlan` / `test_vlan` / `port` / `baseline_sha` 与文件头一致；
5. 若 `netpulse.checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES` 存在，则与结果集的固件串相等
   （P3 加回该常量后这条才生效）。

用法：

    cd backend && .venv/bin/python ../test/2026-11-19-plan/check_isolate_evidence.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DIR = HERE.parent / "2026-10-21-firmware-whitelist"
EVID = DIR / "evidence"
RESULTS = DIR / "results.json"
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

HEADER = re.compile(
    r"^# (?P<ip>\d+\.\d+\.\d+\.\d+)  firmware=(?P<fw>\S+)  "
    r"port=(?P<port>\S+) \(ifIndex (?P<ifindex>\d+)\)", re.M)
BASE = re.compile(r"^# 基线 VLAN=(?P<base>\d+) -> 测试 VLAN=(?P<test>\d+)", re.M)
SHA = re.compile(r"^# 基线 sha256=(?P<sha>[0-9a-f]{64})", re.M)


def main() -> int:
    errors: list[str] = []
    files = sorted(EVID.glob("c3_*.txt"))
    if len(files) != 9:
        errors.append(f"证据文件应为 9 份，实际 {len(files)}")
    try:
        rows = json.loads(RESULTS.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"读 results.json 失败：{exc}")
        return 1
    if len(rows) != 9:
        errors.append(f"results.json 应为 9 条，实际 {len(rows)}")

    by_file = {p.name: p for p in files}
    seen_fw: dict[str, int] = {}
    seen_id: dict[int, str] = {}
    result_fw: set[str] = set()
    for row in rows:
        fw = row.get("firmware") or ""
        sid = row.get("switch_id")
        if not row.get("ok"):
            errors.append(f"{sid}: ok 不是 true")
        if fw in seen_fw:
            errors.append(f"固件重复：{fw}（{seen_fw[fw]} / {sid}）")
        seen_fw[fw] = sid
        if sid in seen_id:
            errors.append(f"switch_id 重复：{sid}")
        seen_id[sid] = fw
        result_fw.add(fw)

        name = row.get("evidence")
        path = by_file.get(name) if name else next(
            (p for p in files if p.name.startswith(f"c3_{sid}_")), None)
        if path is None:
            errors.append(f"{sid}: 找不到证据文件")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        h, b, s = HEADER.search(text), BASE.search(text), SHA.search(text)
        if not (h and b and s):
            errors.append(f"{path.name}: 头部/基线缺字段")
            continue
        if h.group("fw") != fw:
            errors.append(f"{sid}: 固件串与文件不符 {fw} != {h.group('fw')}")
        if int(h.group("ifindex")) != row.get("ifindex"):
            errors.append(f"{sid}: ifIndex 与文件不符")
        if h.group("port") != row.get("port"):
            errors.append(f"{sid}: port 与文件不符")
        if int(b.group("base")) != row.get("base_vlan"):
            errors.append(f"{sid}: base_vlan 与文件不符")
        if int(b.group("test")) != row.get("test_vlan"):
            errors.append(f"{sid}: test_vlan 与文件不符")
        if s.group("sha") != row.get("baseline_sha"):
            errors.append(f"{sid}: baseline_sha 与文件不符")

    file_fw = set()
    for p in files:
        h = HEADER.search(p.read_text(encoding="utf-8", errors="replace"))
        if not h:
            errors.append(f"{p.name}: 没有固件头")
            continue
        file_fw.add(h.group("fw"))
    if file_fw != result_fw:
        errors.append(f"固件集合不相等：仅文件 {sorted(file_fw - result_fw)}；"
                      f"仅结果 {sorted(result_fw - file_fw)}")

    try:
        from netpulse import checks

        expected = getattr(checks, "ISOLATE_VLAN_CONFIRMED_FIRMWARES", None)
        if expected is not None and set(expected) != result_fw:
            errors.append(
                "checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES 与结果集不相等："
                f"仅常量 {sorted(set(expected) - result_fw)}；"
                f"仅结果 {sorted(result_fw - set(expected))}")
    except Exception as exc:  # noqa: BLE001
        print(f"提示：未能导入 checks（{type(exc).__name__}），跳过常量比对")

    if errors:
        print("FAIL：")
        for item in errors:
            print("  -", item)
        return 1
    print(f"PASS：{len(rows)} 条固件、{len(files)} 份证据，一一对应且全部 ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
