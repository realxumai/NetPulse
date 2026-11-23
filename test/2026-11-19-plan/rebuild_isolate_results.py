"""从 8 份 `c3_*.txt` 重建隔离 VLAN 固件白名单的 `results.json`。

**为什么需要重建**：`results.json` 只剩 3 条（848 / 2815 / 2892），而 `evidence/`
与 `NOTES.md` 是 8 条。P3 恢复 `isolate_vlan` 前必须先让证据文件与结果索引一致
（计划 2026-11-19 §P3「先修证据，再写代码」）。

**判据只从回显里取，不补造**：c3 记录里没有「最终哈希」这一行，所以
`final_sha` 一律写 `null`；`C3-5 哈希已变` 这一步记 `ok=null`（未记录），
`C3-8` 改为可用证据证明的「恢复后配置块与基线逐字一致」。`ok` 只由
**有证据的步骤**决定（`ok=null` 视为未记录、不参与）。

用法（只读源文件，重写 results.json）：

    cd backend && .venv/bin/python ../test/2026-11-19-plan/rebuild_isolate_results.py
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

DIR = Path(__file__).resolve().parents[1] / "2026-10-21-firmware-whitelist"
EVID = DIR / "evidence"
OUT = DIR / "results.json"

HEADER = re.compile(
    r"^# (?P<ip>\d+\.\d+\.\d+\.\d+)  firmware=(?P<fw>\S+)  "
    r"port=(?P<port>\S+) \(ifIndex (?P<ifindex>\d+)\)", re.M)
BASELINE = re.compile(r"^# 基线 VLAN=(?P<base>\d+) -> 测试 VLAN=(?P<test>\d+)", re.M)
SHA = re.compile(r"^# 基线 sha256=(?P<sha>[0-9a-f]{64})", re.M)
SNMP = re.compile(r"^# (?P<label>前置|隔离态|恢复态) SNMP: (?P<body>\{.*\})", re.M)
FIRST = re.compile(r"^# 3-5 PVID 变更实测  (?P<at>\S+)", re.M)


def _block_after(text: str, marker: str) -> str:
    """`---- marker ----` 之后的第一个 `#`/`----` 之前的配置块。"""
    idx = text.find(marker)
    if idx < 0:
        return ""
    start = text.find("\n", idx) + 1
    end = len(text)
    for token in ("\n---- ", "\n# "):
        pos = text.find(token, start)
        if pos >= 0:
            end = min(end, pos)
    return text[start:end].strip("\n")


def _pre_block(text: str) -> tuple[str, str]:
    """首个 `# sysname:` 行到 `---- display vlan` 之间的配置块与 sysname。"""
    start = text.find("# sysname:")
    if start < 0:
        return "", ""
    line_end = text.find("\n", start)
    sysname = text[start + len("# sysname:"):line_end].strip()
    end = text.find("---- display vlan", line_end)
    block = text[line_end + 1:end if end >= 0 else len(text)]
    return block.strip("\n"), sysname


def _port_line(body: str, port: str) -> list[str]:
    for line in body.splitlines():
        parts = line.split()
        if parts and parts[0] == port:
            return parts
    return []


def parse(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    first = FIRST.search(text)
    header = HEADER.search(text)
    base = BASELINE.search(text)
    sha = SHA.search(text)
    if not (header and base and sha):
        raise ValueError(f"{path.name}: 头部/基线缺字段")
    at = first.group("at") if first else ""
    switch_id = int(re.search(r"c3_(\d+)_", path.name).group(1))
    port = header.group("port")
    base_vlan = int(base.group("base"))
    test_vlan = int(base.group("test"))

    pre, sysname = _pre_block(text)
    disp_vlan = _block_after(text, f"---- display vlan {test_vlan} ----")
    ip_brief = _block_after(text, "---- display ip interface brief ----")
    c31 = _block_after(text, f"---- C3-1 下发：port default vlan {test_vlan} ----")
    c36 = _block_after(text, f"---- C3-6 改回：port default vlan {base_vlan} ----")
    snmp = {m.group("label"): ast.literal_eval(m.group("body"))
            for m in SNMP.finditer(text)}
    admin_ok = all(snmp.get(k, {}).get("if_admin") == 1
                   and snmp.get(k, {}).get("if_oper") == 1
                   for k in ("前置", "隔离态", "恢复态"))
    # PHY 行在 `display interface brief`（不是 ip brief）：`<port>  up  up ...`。
    phy = re.search(rf"^{re.escape(port)}\s+(\S+)", text, re.M)
    phy_up = bool(phy and phy.group(1) == "up")
    brief = [port, phy.group(1)] if phy else []
    vlan_exists = bool(disp_vlan) and "does not exist" not in disp_vlan.lower()
    no_svi = not re.search(rf"^Vlanif{test_vlan}\s", ip_brief, re.M)
    pre_access = "port link-type access" in pre and f"port default vlan {base_vlan}" in pre
    c31_ok = f"port default vlan {test_vlan}" in c31 and "Error" not in c31
    c36_ok = f"port default vlan {base_vlan}" in c36 and "Error" not in c36
    restored_same = c36.strip("\n") == pre.strip("\n") if pre and c36 else False
    no_shutdown = "shutdown" not in c31

    def step(name, ok, detail):
        return {"step": name, "ok": ok, "detail": detail,
                "at": at} if at else {"step": name, "ok": ok, "detail": detail}

    steps = [
        step("前置 sysname", bool(sysname), sysname),
        step("前置 access 口", pre_access,
             f"link_type=access access_vlan={base_vlan} admin_shutdown=False"),
        step("前置 原 PVID", f"port default vlan {base_vlan}" in pre, str(base_vlan)),
        step("只读 目标 VLAN 存在", vlan_exists, f"display vlan {test_vlan}"),
        step("只读 目标 VLAN 无网关", no_svi, f"Vlanif{test_vlan} 不存在"),
        step("前置 ifOper=up", snmp.get("前置", {}).get("if_oper") == 1,
             str(snmp.get("前置"))),
        step("C3-1 回显无 Error", c31_ok, "port default vlan " + str(test_vlan)),
        step("C3-2 access_vlan 已改", c31_ok, str(test_vlan)),
        step("C3-3 ★ ifOper 仍为 up(1)", snmp.get("隔离态", {}).get("if_oper") == 1,
             str(snmp.get("隔离态"))),
        step("C3-3b PHY 仍为 up", phy_up, brief[1] if len(brief) > 1 else ""),
        step("C3-3c 配置里没有 shutdown", no_shutdown, "隔离态配置块"),
        step("C3-5 哈希已变", None, "证据文件未记录隔离态哈希；见回显配置块"),
        step("C3-6 回显无 Error", c36_ok, "port default vlan " + str(base_vlan)),
        step("C3-7 access_vlan 已回", c36_ok, str(base_vlan)),
        step("C3-8 恢复后配置块与基线逐字一致", restored_same,
             "证据文件未记录最终哈希；按恢复块与前置块逐字比对"),
        step("C3-10 ifOper 回到 up", snmp.get("恢复态", {}).get("if_oper") == 1,
             str(snmp.get("恢复态"))),
    ]
    ok = all(s["ok"] is not False for s in steps) and admin_ok
    return {
        "switch_id": switch_id,
        "firmware": header.group("fw"),
        "ip": header.group("ip"),
        "port": port,
        "ifindex": int(header.group("ifindex")),
        "base_vlan": base_vlan,
        "test_vlan": test_vlan,
        "steps": steps,
        "ok": ok,
        "baseline_sha": sha.group("sha"),
        "final_sha": None,
        "evidence": path.name,
    }


def main() -> int:
    files = sorted(EVID.glob("c3_*.txt"))
    if len(files) != 8:
        print(f"期望 8 份证据，实际 {len(files)}")
        return 1
    rows = [parse(p) for p in files]
    rows.sort(key=lambda r: r["switch_id"])
    bad = [r for r in rows if not r["ok"]]
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print(f"写入 {OUT}：{len(rows)} 条")
    for r in rows:
        print(f"  {r['switch_id']:>5} {r['firmware']:<24} "
              f"VLAN {r['base_vlan']:>4} -> {r['test_vlan']:<4} ok={r['ok']}")
    if bad:
        print(f"有 {len(bad)} 条未通过判据")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
