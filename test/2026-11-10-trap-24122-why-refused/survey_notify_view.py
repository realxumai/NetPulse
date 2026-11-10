"""只读统计：有多少台设备的「可下发」角标是虚报的（§30.25 影响面）。

## 判据

`push_route()` 给出可下发角标的前提是「缺的件有包能补」。但 pack-1
（`trap-target`）的前置里有一条**离线判据不看**的硬要求：group 行必须已经有
`notify-view`（缺了就 `missing_notify_view`，因为补它是改 group、不是 pack-1 的动作）。

离线 `trap_capability()` 的 `view_covers_trap` 只看 `snmp-agent mib-view` 覆盖不覆盖
trap OID（`iso` 一挂就过），**不看 group 行有没有 `notify-view`**
⇒ 两者不一致时，能力页会给出可为空的 `pushable`。

本脚本按最新备份逐台列出：`missing` / `pushable` / group 行有没有 notify-view，
把「说可下发但其实会被 missing_notify_view 拒」的台数点清。

**离线、只读**：不连设备、不写库。备份可能是旧的，读数只作影响面参考，
具体某台以 `probe_prereq.py` 实时读数为准。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                    # noqa: E402
from sqlalchemy.orm import Session                               # noqa: E402

from netpulse import switch_capability as sc                     # noqa: E402
from netpulse.db import make_engine                              # noqa: E402
from netpulse.main import load_password                          # noqa: E402
from netpulse.models import ConfigBackup, Switch                 # noqa: E402


def newest_backups(session) -> dict[int, ConfigBackup]:
    out: dict[int, ConfigBackup] = {}
    for row in session.scalars(
            select(ConfigBackup).order_by(ConfigBackup.switch_id,
                                          ConfigBackup.created_at.desc())):
        out.setdefault(row.switch_id, row)
    return out


def main() -> int:
    engine = make_engine(load_password())
    rows = []
    with Session(engine) as session:
        newest = newest_backups(session)
        for switch in session.scalars(select(Switch).order_by(Switch.id)):
            backup = newest.get(switch.id)
            if backup is None:
                continue
            text = backup.content
            if isinstance(text, bytes):
                text = text.decode("utf-8", "replace")
            cap = sc.trap_capability(text or "", firmware=switch.firmware_version)
            group_lines = [ln.strip() for ln in (text or "").splitlines()
                           if ln.strip().startswith("snmp-agent group")]
            has_notify_view = any("notify-view" in ln for ln in group_lines)
            rows.append({
                "switch_id": switch.id,
                "firmware": switch.firmware_version,
                "state": cap.state,
                "pushable": cap.pushable,
                "missing": cap.detail["missing"],
                "uncovered": cap.detail["push"]["uncovered"],
                "group_has_notify_view": has_notify_view,
                "group_lines": group_lines,
                # 虚报 = 页面说可下发，但真正点下去会先撞 missing_notify_view
                "overpromised": bool(cap.pushable and group_lines and not has_notify_view),
            })

    bad = [r for r in rows if r["overpromised"]]
    summary = {
        "switches_with_backup": len(rows),
        "pushable": sum(1 for r in rows if r["pushable"]),
        "group_missing_notify_view": sum(1 for r in rows if r["group_lines"]
                                        and not r["group_has_notify_view"]),
        "overpromised": len(bad),
        "by_firmware": {},
    }
    for r in bad:
        key = r["firmware"] or "(空)"
        summary["by_firmware"][key] = summary["by_firmware"].get(key, 0) + 1

    if "--json" in sys.argv:
        print(json.dumps({"summary": summary, "rows": rows, "bad": bad},
                         ensure_ascii=False, indent=2, default=str))
        return 0

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("\n虚报「可下发」的设备（会被 missing_notify_view 拒）：")
    for r in bad:
        print("  #%-4s %-24s %-18s missing=%s" % (
            r["switch_id"], (r["firmware"] or "")[:18], r["state"], r["missing"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
