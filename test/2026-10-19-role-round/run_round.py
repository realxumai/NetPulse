"""一轮只读 SNMP 采集。不注册 beat，不写交换机配置，不改副本数，不改端口角色。"""

from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.collect_shell import tick  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401, E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import BlockRecord, DetectionEvent, Switch, SwitchPort  # noqa: E402

OUT = Path(__file__).resolve().parent / "round-2.json"


def _hist(session, column) -> dict:
    rows = session.execute(
        select(column, func.count()).group_by(column)
    ).all()
    return {str(key): int(value) for key, value in rows}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    started = datetime.now(timezone.utc).replace(tzinfo=None)

    def progress(event: dict) -> None:
        line = f"{event['phase']} switch_id={event['switch_id']}"
        report = event.get("report")
        if report:
            line += " " + json.dumps(report, ensure_ascii=False)
        print(line, flush=True)

    with Session(engine) as session:
        before_blocks = session.scalar(select(func.count()).select_from(BlockRecord)) or 0
        max_event_id = session.scalar(select(func.max(DetectionEvent.id))) or 0
        roles_before = _hist(session, SwitchPort.role)
        links_before = _hist(session, SwitchPort.link_type)
        clocks = {
            int(row.id): None if row.last_collect_time is None else row.last_collect_time.isoformat()
            for row in session.scalars(
                select(Switch).where(Switch.vendor == "huawei", Switch.is_active == True)  # noqa: E712
            )
        }
        try:
            result = tick(session=session, enabled=True, keys=keys, on_progress=progress)
            session.commit()
        except Exception:
            session.rollback()
            raise
        outcome = result.get("outcome")
        terminals = {} if outcome is None else dict(outcome.terminals)
        skipped = {} if outcome is None else {
            str(sid): value.get("reason") for sid, value in outcome.skipped.items()
        }
        refreshed = []
        for row in session.scalars(select(Switch).where(Switch.id.in_(list(clocks)))):
            current = None if row.last_collect_time is None else row.last_collect_time.isoformat()
            if current != clocks[int(row.id)]:
                refreshed.append(int(row.id))
        new_events = list(session.scalars(
            select(DetectionEvent).where(DetectionEvent.id > max_event_id)
        ))
        event_types = Counter(row.event_type for row in new_events)
        after_blocks = session.scalar(select(func.count()).select_from(BlockRecord)) or 0
        summary = {
            "started": started.isoformat(),
            "reason": result.get("reason"),
            "round_id": result.get("round_id"),
            "targets": len(clocks),
            "terminals": {
                kind: sum(1 for value in terminals.values() if value == kind)
                for kind in sorted(set(terminals.values()))
            },
            "success_ids": sorted(sid for sid, kind in terminals.items() if kind == "success"),
            "failed": skipped,
            "refreshed_last_collect": sorted(refreshed),
            "roles_before": roles_before,
            "roles_after": _hist(session, SwitchPort.role),
            "link_types_before": links_before,
            "link_types_after": _hist(session, SwitchPort.link_type),
            "new_events": dict(event_types),
            "block_records_before": before_blocks,
            "block_records_after": after_blocks,
        }
    engine.dispose()
    OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "reason": summary["reason"],
        "terminals": summary["terminals"],
        "failed": summary["failed"],
        "new_events": summary["new_events"],
        "roles_changed": summary["roles_before"] != summary["roles_after"],
        "link_types_changed": summary["link_types_before"] != summary["link_types_after"],
        "block_records_after": summary["block_records_after"],
    }, ensure_ascii=False), flush=True)
    return 0 if summary["reason"] == "dispatched" else 1


if __name__ == "__main__":
    raise SystemExit(main())
