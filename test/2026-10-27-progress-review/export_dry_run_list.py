"""N1-3 的前置产出：导出「最激进情景下将下发什么」的完整清单。

真机 dry_run 需要先定试点范围（D10）——现有 2 条策略都 `enabled=0`，指向的
319:5 / 111:13 当前也没有未授权事件，直接开 dry_run 只会得到一份空清单，
等于什么都没验证。所以这里先用真实判定层把**全量候选**算出来，作为选试点的输入。

清单口径 = 情景 B（5 条全启用 + 每台一条 switch 级 shutdown），也就是理论上限；
实际试点只会取其中几台，所以这是「最多会是什么样」，不是「要做什么」。
"""

from __future__ import annotations

import collections
import copy
import csv
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import select, text  # noqa: E402

from netpulse import db, main, models  # noqa: E402
from netpulse.db import utcnow  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.enforce_draft import draft_shutdown, draft_view  # noqa: E402
from netpulse.enforce_plan import plan_round  # noqa: E402
from netpulse.services import latest_config_block_names  # noqa: E402
from netpulse.settlement import PortState  # noqa: E402

ROUND = "2026-10-27 02:35:15.203327"
OUT_DIR = Path(r"D:\test\NetPulse\test\2026-10-27-progress-review")


def main_() -> None:
    engine = db.make_engine(main.load_password())
    with db.Session(engine) as session:
        switches = list(session.scalars(select(models.Switch)))
        ports = list(session.scalars(select(models.SwitchPort)))
        policies = list(session.scalars(select(models.BlockPolicy)))
        sw = {x.id: x for x in switches}
        port_of = {(p.switch_id, p.port_ifindex): p for p in ports}

        events = [
            {"event_type": "unauthorized", "mac": r[1], "switch_id": r[2],
             "port_ifindex": r[3], "port_name": r[4]}
            for r in session.execute(text("""
                select event_type, mac_address, switch_id, port_ifindex, port_name
                from detection_events where created_at = :t and event_type = 'unauthorized'
            """), {"t": ROUND}).all()
        ]

        keyed = {
            (p.switch_id, p.port_ifindex): PortState(
                switch_id=p.switch_id, port_ifindex=p.port_ifindex, role=p.role,
                mac_count_threshold=getattr(p, "mac_count_threshold", 5),
                suspect_cascade=getattr(p, "suspect_cascade", False),
                enforce_suppressed=getattr(p, "enforce_suppressed", False),
                link_type=p.link_type, allowed_vlans=p.allowed_vlans,
            ) for p in ports
        }
        exempt = {x.id for x in switches if getattr(x, "admission_exempt", False)}
        cfg = {}
        for x in switches:
            try:
                cfg[x.id] = frozenset(latest_config_block_names(session, x.id) or [])
            except Exception:
                cfg[x.id] = frozenset()

        pols = [copy.copy(p) for p in policies]
        for p in pols:
            p.enabled = True
        for x in switches:
            pols.append(models.BlockPolicy(
                id=900000 + x.id, switch_id=x.id, port_ifindex=None,
                scope_type="switch", action="shutdown", enabled=True, max_consecutive_false=3))

        plan = plan_round(events, ports=keyed, policies=pols, open_blocks={},
                          block_effect={}, drift_announced=set(),
                          admission_exempt=exempt, config_names=cfg)
        queued = [d for d in plan.decisions if d.kind == "enqueue"]

        rows = []
        for d in queued:
            switch = sw.get(d.switch_id)
            port = port_of.get((d.switch_id, d.port_ifindex))
            draft = draft_view(draft_shutdown(d.port_name or "", getattr(switch, "firmware_version", None)))
            rows.append({
                "switch_id": d.switch_id,
                "switch_name": getattr(switch, "name", None),
                "switch_ip": getattr(switch, "ip_address", None),
                "firmware": getattr(switch, "firmware_version", None),
                "port_ifindex": d.port_ifindex,
                "port_name": d.port_name,
                "port_role": getattr(port, "role", None),
                "action": d.action_taken,
                "mac": d.mac,
                "cmds": " ; ".join(c for s in draft.get("steps", []) for c in s.get("commands", [])),
                "sendable": draft.get("sendable"),
            })

        per_switch = collections.Counter(r["switch_name"] for r in rows)
        summary = {
            "generated_at": utcnow().isoformat(),
            "source_round": ROUND,
            "scenario": "5 条策略全启用 + 每台一条 switch 级 shutdown（理论上限）",
            "unauthorized_events": len(events),
            "queued_ports": len(rows),
            "switches_involved": len(per_switch),
            "detail": rows,
            "per_switch": dict(per_switch.most_common()),
            "excluded_switch_3172": "名为 test 的实验机在候选中，试点前必须排除或标 admission_exempt",
        }
        (OUT_DIR / "dry_run_candidate_list.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

        with (OUT_DIR / "dry_run_candidate_list.csv").open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["switch_id"])
            writer.writeheader()
            writer.writerows(rows)

        print(f"候选端口 {len(rows)} 个，涉及 {len(per_switch)} 台")
        for name, n in per_switch.most_common():
            print(f"  {n:3}  {name}")
        print("\n已写：dry_run_candidate_list.json / dry_run_candidate_list.csv")


if __name__ == "__main__":
    main_()
