"""241.21 的 trap 事件补名验收（2026-11-10，V7 §30.22）。

用法：
  cd backend && .venv/bin/python ../test/2026-11-10-trap-port-name/verify_port_name.py [switch_id] [--since-id N]

## 为什么需要这个脚本

`V100R006C05` 的链路 trap **不发 `ifDescr`**，所以 241.21 的 `trap_events`
`port_name` 一直是 null（#59/#60 实测）。修法是按 `(switch_id, port_ifindex)`
从 `switch_ports` 反查补空——**判据是「新写入的行有没有名字」**，
而且要能说清名字是从哪来的，不能只看界面变好看了。

本脚本只读库，不连设备、不下发：
1. 打印 `switch_ports` 里这台设备的 ifIndex→名字映射（补名的数据源）；
2. 打印最近 N 条事件，逐条标**名字有没有、与台账一致不一致**；
3. `--since-id` 只看大于该 id 的新行——这是「修复生效」唯一干净的判据
   （旧行的 null 是历史事实，**不该被回填**，改数据库不是修 bug）。

**注意**：新代码要重启 `netpulse-trap-listener` 才生效（`Snapshot` 在进程内存里）。
重启后再做一次真实链路事件（或等下一次插拔），然后用本脚本核对。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                  # noqa: E402
from sqlalchemy.orm import Session                             # noqa: E402

from netpulse.db import make_engine                            # noqa: E402
from netpulse.main import load_password                        # noqa: E402
from netpulse.models import SwitchPort, TrapEvent              # noqa: E402


def main() -> int:
    argv = [a for a in sys.argv[1:] if not a.startswith("--")]
    switch_id = int(argv[0]) if argv else 319
    since_id = 0
    if "--since-id" in sys.argv:
        since_id = int(sys.argv[sys.argv.index("--since-id") + 1])

    report: dict = {"switch_id": switch_id, "since_id": since_id, "events": []}
    with Session(make_engine(load_password())) as session:
        ports = session.scalars(
            select(SwitchPort).where(SwitchPort.switch_id == switch_id)).all()
        ledger = {port.port_ifindex: port.port_name for port in ports}
        report["ledger_size"] = len(ledger)
        report["ledger_sample"] = {k: ledger[k] for k in sorted(ledger)[:5]}

        rows = session.scalars(
            select(TrapEvent).where(TrapEvent.switch_id == switch_id,
                                    TrapEvent.id > since_id)
            .order_by(TrapEvent.id.desc()).limit(10)).all()
        for row in rows:
            want = ledger.get(row.port_ifindex)
            report["events"].append({
                "id": row.id,
                "event_type": row.event_type,
                "outcome": row.outcome,
                "port_ifindex": row.port_ifindex,
                "port_name": row.port_name,
                "ledger_name": want,
                "filled": row.port_name is not None,
                "matches_ledger": want is not None and row.port_name == want,
                "received_at": row.received_at.isoformat() if row.received_at else None,
            })

    events = report["events"]
    report["summary"] = {
        "events": len(events),
        "filled": sum(1 for e in events if e["filled"]),
        "matches_ledger": sum(1 for e in events if e["matches_ledger"]),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
