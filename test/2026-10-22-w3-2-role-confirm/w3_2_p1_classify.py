"""W3-2 第二步：给 634 个 P1 口做**证据分类**，把「逐行看 634 行」压成「只盯有争议的几行」。

## 为什么需要这一步

`confirm_all.csv` 的 P1（机器批量设置 + 口上有终端的 `user` 口）共 634 个。
**逐台确认是人工判断**，但 634 行里绝大多数行**没有任何可区分的证据**
（描述只有 59/634 有、`device_type` / `vendor_oui` 全为 null）——
对这些行做「人工判断」只能是走过场。真正值得人盯的是**证据与 `user` 相互矛盾**的少数口。

## 证据面（实测，2026-10-23）

| 证据 | 可用性 |
|---|---|
| `lldp_neighbors.matched_switch_id` | **唯一强证据**：对端是不是已登记交换机 |
| 邻居 `remote_sys_name` / `remote_port_desc` | 能认出「对端是交换机型号」或「西门子 PLC」这类 |
| `description` | 只有 59/634 有值，弱证据 |
| `device_ledger.device_type` / `vendor_oui` | **321 条全 null，不可用** |

## 三档分类（`evidence_class`）

| 档 | 判据 | 含义 | 动作 |
|---|---|---|---|
| `A_role_wrong` | LLDP `matched_switch_id` 非空 | **对端是已登记交换机 → 这是互联口，`user` 标错了** | **不要确认为 user**，改 `uplink`/`downlink`/`trusted` |
| `B_interconnect_unregistered` | 邻居 sysname/desc 像交换机（`to_` 描述、对端型号串）且**未**匹配登记 | 通往下挂未登记交换机，关它会切掉它后面所有设备 | **不要确认为 user**，人工定 |
| `C_terminal_evidence` | 有 LLDP 但对端明显是终端（PLC / MiniPC / 网关） | 证据支持 `user` | 可确认 |
| `D_no_evidence` | 无 LLDP | 无任何可区分证据 | 按台用现场知识人工看 |

**A/B 两档是本次的产出重点**：它们是「证据明确反对 `user`」的口，
把它们摘出去之后，剩下的人工确认才可能是有意义的判断而不是盖章。
"""
from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402

OUT_DIR = Path(r"D:\test\NetPulse\test\2026-10-22-w3-2-role-confirm")

# 机器批量设置 = 没有逐口 role 审计
MACHINE_SET = (
    "not exists (select 1 from audit_logs a where a.action='port.role' "
    "  and a.target_id=(sp.switch_id||':'||sp.port_ifindex))"
)

# 对端像一台交换机：型号串特征 / 通向某处的描述
_SWITCHISH_MODEL = re.compile(
    r"(DS-\d|S\d{3,4}[A-Z]|WS-\d|EWS-|RG-|CAM-|H3C|Huawei|Switch|GE\d+/|Gi\d+/)",
    re.IGNORECASE,
)
_TO_DESC = re.compile(r"^to[_\s-]", re.IGNORECASE)

# 对端明显是终端
_TERMINALISH = re.compile(
    r"(Siemens|SIMATIC|MiniPC|PC-|IPC|Printer|Camera|AP-|Phone|Gateway|-GW|WMS)",
    re.IGNORECASE,
)


def classify(row: dict) -> tuple[str, str, str]:
    """返回 (evidence_class, evidence_detail, suggested_action)。"""
    # 左连接下，无 LLDP 行时这些列全为 None；任一有值即说明有邻居
    has_lldp = any(
        row[k] is not None
        for k in ("lldp_sys_name", "lldp_chassis", "lldp_remote_port", "lldp_remote_port_desc", "lldp_at")
    )
    matched = row["matched_switch_id"]
    detail = []

    if has_lldp:
        if matched:
            detail.append(f"LLDP 对上已登记交换机 {matched}")
            detail.append(f"对端 {row['lldp_remote_port']}")
            return (
                "A_role_wrong",
                "；".join(detail),
                f"不要确认为 user：改 uplink/downlink/trusted（或跑 orient-links）",
            )
        sysname = row["lldp_sys_name"] or ""
        rdesc = row["lldp_remote_port_desc"] or ""
        blob = f"{sysname} {rdesc} {row['description'] or ''}"
        if _SWITCHISH_MODEL.search(sysname) or _TO_DESC.match(row["description"] or ""):
            detail.append(f"对端未登记：sys={sysname or '-'} desc={rdesc or '-'}")
            detail.append(f"本口描述={row['description'] or '-'}")
            return (
                "B_interconnect_unregistered",
                "；".join(detail),
                "不要确认为 user：对端像未登记交换机/链路，关它会切掉其后所有设备",
            )
        if _TERMINALISH.search(blob):
            detail.append(f"对端是终端：{sysname or rdesc or '-'}")
            return ("C_terminal_evidence", "；".join(detail), "证据支持 user，可确认")
        detail.append(f"有 LLDP 但对端无法归类：sys={sysname or '-'} chassis={row['lldp_chassis']}")
        return ("C_terminal_evidence", "；".join(detail), "有邻居但非交换机，人工看一眼")

    # 无 LLDP —— 描述是仅剩的弱证据
    desc = (row["description"] or "").strip()
    if desc and _SWITCHISH_MODEL.search(desc):
        return (
            "B_interconnect_unregistered",
            f"无 LLDP 但描述像链路：{desc}",
            "不要确认为 user：描述像通向别的设备，人工核实",
        )
    if desc:
        return ("D_no_evidence", f"无 LLDP，描述={desc}", "按现场知识人工确认")
    return ("D_no_evidence", "无 LLDP、无描述、无 device_type", "按现场知识人工确认")


def main() -> None:
    engine = make_engine(load_password())
    with Session(engine) as s:
        rows = s.execute(text(
            "select sp.switch_id sid, sw.name sname, sp.port_ifindex ifx, sp.port_name pname, "
            "       sp.role, sp.link_type, sp.mac_count, sp.oper_status, sp.description, "
            "       sp.suspect_cascade, sp.mac_count_threshold, "
            "       l.remote_sys_name lldp_sys_name, l.remote_chassis_id lldp_chassis, "
            "       l.remote_port_id lldp_remote_port, l.remote_port_desc lldp_remote_port_desc, "
            "       l.matched_switch_id, l.collected_at lldp_at "
            "from switch_ports sp "
            "join switches sw on sw.id = sp.switch_id "
            "left join lldp_neighbors l on l.switch_id = sp.switch_id "
            "     and l.local_port_ifindex = sp.port_ifindex "
            "where sp.role = 'user' and nvl(sp.mac_count,0) > 0 and " + MACHINE_SET +
            " order by sp.switch_id, sp.port_ifindex"
        )).mappings().all()
        # DM8 把未加引号的 SQL 别名统一存成大写键，这里归一成小写
        rows = [{k.lower(): v for k, v in dict(r).items()} for r in rows]

    out = []
    for row in rows:
        cls, detail, action = classify(row)
        out.append({
            "evidence_class": cls,
            "suggested_action": action,
            "evidence_detail": detail,
            "switch_id": row["sid"],
            "switch_name": row["sname"],
            "port_ifindex": row["ifx"],
            "port_name": row["pname"],
            "link_type": row["link_type"] or "",
            "mac_count": row["mac_count"],
            "oper_status": row["oper_status"] or "",
            "description": row["description"] or "",
            "suspect_cascade": row["suspect_cascade"] or 0,
            "lldp_peer": (row["lldp_sys_name"] or row["lldp_chassis"] or ""),
            "lldp_matched_switch_id": row["matched_switch_id"] or "",
            "lldp_collected_at": str(row["lldp_at"] or ""),
        })

    path = OUT_DIR / "p1_decision.csv"
    with path.open("w", encoding="utf-8-sig", newline="\n") as h:
        w = csv.DictWriter(h, fieldnames=list(out[0].keys()), lineterminator="\n")
        w.writeheader()
        w.writerows(out)

    from collections import Counter, defaultdict
    cnt = Counter(r["evidence_class"] for r in out)
    print(f"输出: {path}  ({len(out)} 行)")
    print("\n=== P1 证据分类 ===")
    for k in ("A_role_wrong", "B_interconnect_unregistered", "C_terminal_evidence", "D_no_evidence"):
        print(f"  {k:<32} {cnt.get(k, 0)}")

    print("\n=== A/B 档（证据反对 user，必须先摘出来）===")
    for r in out:
        if r["evidence_class"] in ("A_role_wrong", "B_interconnect_unregistered"):
            print(f"  [{r['evidence_class']}] sw={r['switch_id']} {r['port_name']} "
                  f"mac={r['mac_count']} suspect={r['suspect_cascade']}")
            print(f"      {r['evidence_detail']}")
            print(f"      建议: {r['suggested_action']}")

    print("\n=== C 档（证据支持 user）===")
    for r in out:
        if r["evidence_class"] == "C_terminal_evidence":
            print(f"  sw={r['switch_id']} {r['port_name']} -> {r['lldp_peer'][:40]}")

    print("\n=== D 档按台分布（现场知识人工确认的工作量）===")
    d_by = defaultdict(lambda: [0, 0])
    for r in out:
        if r["evidence_class"] == "D_no_evidence":
            d_by[(r["switch_id"], r["switch_name"])][0] += 1
            if r["description"]:
                d_by[(r["switch_id"], r["switch_name"])][1] += 1
    print(f"  {'switch':<8} {'name':<28} {'D档口数':>7} {'其中有描述':>9}")
    for (sid, name), (n, dn) in sorted(d_by.items(), key=lambda kv: -kv[1][0])[:15]:
        print(f"  {sid:<8} {str(name)[:26]:<28} {n:>7} {dn:>9}")
    print(f"\n  D 档合计 {sum(v[0] for v in d_by.values())}，分布于 {len(d_by)} 台")
    engine.dispose()


if __name__ == "__main__":
    main()
