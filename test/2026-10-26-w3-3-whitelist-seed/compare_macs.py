"""W3-3 白名单种子：用户名单 vs 库内台账的只读比对。

只读：只 SELECT，不写库、不连设备、不 commit。
用法：backend/.venv/Scripts/python.exe compare_macs.py
"""
from __future__ import annotations

import csv
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # D:\test\NetPulse
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401  注册 dm dialect
from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.db import make_engine
from netpulse.mac import normalize_mac
from netpulse.models import DeviceLedger, Switch, SwitchPort, Whitelist


def load_password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


def main() -> None:
    raw_lines = (HERE / "user_macs_raw.txt").read_text(encoding="utf-8").splitlines()
    rows = []
    for i, line in enumerate(raw_lines, 1):
        s = line.strip()
        if not s:
            continue
        try:
            norm = normalize_mac(s)
            err = None
        except ValueError:
            norm = None
            err = "格式非法"
        rows.append({"line_no": i, "raw": s, "norm": norm, "error": err})

    total = len(rows)
    bad = [r for r in rows if r["norm"] is None]
    valid = [r for r in rows if r["norm"] is not None]

    # 归一化后的重复统计 + 原始形态汇总
    counts: dict[str, int] = {}
    raw_forms: dict[str, list[str]] = {}
    for r in valid:
        counts[r["norm"]] = counts.get(r["norm"], 0) + 1
        raw_forms.setdefault(r["norm"], []).append(r["raw"])

    engine = make_engine(load_password())
    with Session(engine) as session:
        wl_macs = {r.mac_address for r in session.scalars(select(Whitelist))}
        ledger = {r.mac_address: r for r in session.scalars(select(DeviceLedger))}
        ports = {(r.switch_id, r.port_ifindex): r for r in session.scalars(select(SwitchPort))}
        switches = {r.id: r for r in session.scalars(select(Switch))}

    out = []
    for mac in sorted(counts):
        dup = counts[mac]
        forms = raw_forms[mac]
        L = ledger.get(mac)
        rec = {
            "mac": mac,
            "raw_forms": "|".join(forms),
            "dup_count": dup,
            "class": "",
            "switch_id": "",
            "switch_name": "",
            "port_ifindex": "",
            "port_name": "",
            "role": "",
            "ledger_status": "",
            "miss_rounds": "",
            "first_seen": "",
            "last_seen": "",
            "ip": "",
            "hostname": "",
            "vendor_oui": "",
            "note": "",
        }
        if mac in wl_macs:
            rec["class"] = "B_已存在"
            rec["note"] = "已在 whitelists，跳过"
        elif L is None:
            rec["class"] = "C_台账查无"
            rec["note"] = "台账无此 MAC：新设备未采到 / 录错 / 已下线，需确认"
        else:
            rec["ledger_status"] = L.status or ""
            rec["miss_rounds"] = L.miss_rounds if L.miss_rounds is not None else ""
            rec["first_seen"] = L.first_seen.strftime("%Y-%m-%d %H:%M") if L.first_seen else ""
            rec["last_seen"] = L.last_seen.strftime("%Y-%m-%d %H:%M") if L.last_seen else ""
            rec["ip"] = L.ip_address or ""
            rec["hostname"] = L.hostname or ""
            rec["vendor_oui"] = L.vendor_oui or ""
            rec["switch_id"] = L.current_switch_id if L.current_switch_id is not None else ""
            if L.current_switch_id is not None:
                sw = switches.get(L.current_switch_id)
                rec["switch_name"] = (sw.name if sw else "")
                rec["port_ifindex"] = L.current_port_ifindex if L.current_port_ifindex is not None else ""
                rec["port_name"] = L.current_port_name or ""
                p = ports.get((L.current_switch_id, L.current_port_ifindex))
                role = (p.role if p else "unknown") or "unknown"
                rec["role"] = role
                if role == "user":
                    rec["class"] = "A_可直接建"
                    rec["note"] = "台账在 + 绑 user 口 + 未在白名单"
                    if (L.status or "") != "online":
                        rec["note"] += "；当前台账状态非 online"
                else:
                    rec["class"] = "D_非user口"
                    rec["note"] = f"台账在，但端口角色={role}，加白不产生阻断豁免意义"
            else:
                rec["class"] = "D_台账未定位"
                rec["note"] = "台账有但 current_switch_id 为空（当前不在任何已采端口）"
        out.append(rec)

    # 写全量明细
    cols = list(out[0].keys()) if out else []
    with (HERE / "compare_detail.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(out)

    # 待确认（C + D）
    confirm = [r for r in out if r["class"].startswith(("C_", "D_"))]
    with (HERE / "to_confirm.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(confirm)

    # 可直接建（A）
    buildable = [r for r in out if r["class"] == "A_可直接建"]
    with (HERE / "buildable.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(buildable)

    # 格式非法
    with (HERE / "format_invalid.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["line_no", "raw", "reason"])
        for r in bad:
            w.writerow([r["line_no"], r["raw"], r["error"]])

    from collections import Counter
    cc = Counter(r["class"] for r in out)
    print(f"原始非空行      : {total}")
    print(f"格式非法        : {len(bad)}")
    print(f"有效归一化      : {len(valid)}")
    print(f"去重后唯一 MAC  : {len(out)}")
    print(f"重复行(多出)    : {len(valid) - len(out)}")
    print("-" * 40)
    for k in sorted(cc):
        print(f"{k:14s}: {cc[k]}")
    print("-" * 40)
    if bad:
        print("格式非法明细:")
        for r in bad:
            print(f"  line {r['line_no']}: {r['raw']}")


if __name__ == "__main__":
    main()
