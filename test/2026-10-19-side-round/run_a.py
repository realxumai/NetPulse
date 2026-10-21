"""一轮只读采集。不注册 beat，不写交换机，不改副本数。"""

from __future__ import annotations

import json
import sys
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

OUT = Path(__file__).resolve().parent / "a_round.json"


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
        before_events = session.scalar(select(func.count()).select_from(DetectionEvent)) or 0
        before_ports = session.scalar(select(func.count()).select_from(SwitchPort)) or 0
        max_port_id = session.scalar(select(func.max(SwitchPort.id))) or 0
        clocks = {
            int(row.id): None if row.last_collect_time is None else row.last_collect_time.isoformat()
            for row in session.scalars(select(Switch).where(Switch.vendor == "huawei", Switch.is_active == True))
        }
        try:
            result = tick(session=session, enabled=True, keys=keys, on_progress=progress)
            session.commit()
        except Exception:
            session.rollback()
            raise
        outcome = result.get("outcome")
        terminals = {} if outcome is None else dict(outcome.terminals)
        refreshed = []
        for row in session.scalars(select(Switch).where(Switch.id.in_(clocks))):
            current = None if row.last_collect_time is None else row.last_collect_time.isoformat()
            if current != clocks[int(row.id)]:
                refreshed.append(int(row.id))
        new_ports = list(session.scalars(select(SwitchPort).where(SwitchPort.id > max_port_id)))
        roles = sorted({row.role for row in new_ports})
        after_blocks = session.scalar(select(func.count()).select_from(BlockRecord)) or 0
        after_events = session.scalar(select(func.count()).select_from(DetectionEvent)) or 0
        summary = {
            "started": started.isoformat(),
            "reason": result.get("reason"),
            "round_id": result.get("round_id"),
            "targets": len(clocks),
            "terminals": {kind: sum(1 for value in terminals.values() if value == kind) for kind in sorted(set(terminals.values()))},
            "success_ids": sorted(sid for sid, kind in terminals.items() if kind == "success"),
            "refreshed_last_collect": sorted(refreshed),
            "side": {str(key): value for key, value in (result.get("side") or {}).items()},
            "new_ports": len(new_ports),
            "new_port_roles": roles,
            "ports_before": before_ports,
            "block_records_before": before_blocks,
            "block_records_after": after_blocks,
            "events_before": before_events,
            "events_after": after_events,
        }
    engine.dispose()
    OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: summary[key] for key in ("reason", "terminals", "new_ports", "new_port_roles", "block_records_before", "block_records_after")}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
