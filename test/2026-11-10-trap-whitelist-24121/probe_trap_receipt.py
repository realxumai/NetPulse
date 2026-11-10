"""实验②：`V100R006C05` 上的 trap 能不能**真的送到本机**（2026-11-10）。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-whitelist-24121/probe_trap_receipt.py [switch_id] [port]

为什么做这一条：`TRAP_TESTED_FIRMWARES` 的注释是「只认实测过 trap 下发 + 读回 +
**真机发出**的那一条」。正向下发和读回 2026-11-10 09:26 已经跑通，缺的是
「设备真的把 trap 发出来、本机真的收到」。

纪律：
- **先查口上有没有终端**：`display mac-address` 里该口有 MAC 就换口。
  选 `oper=up` 且无 MAC 的口——`oper=down` 的空口 shutdown 不产生 trap
  （2026-11-08 已踩过），而挂着终端的口不能动。
- **不 `save`**：shutdown/undo 是成对的临时动作，跑完就回原状。
- **undo 写在 finally 里**，中途失败也要把口打开。
- 「收到没收到」查 `trap_events` 表，不靠设备侧的「已发送」计数——
  设备说发了、本机没收到，正是要分辨的那件事。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tests"))

from sqlalchemy import desc, func, select                            # noqa: E402
from sqlalchemy.orm import Session                                   # noqa: E402

from netpulse.config_push import DeviceSession                       # noqa: E402
from netpulse.crypto import load_keys                                # noqa: E402
from netpulse.db import make_engine                                  # noqa: E402
from netpulse.main import load_master, load_password                 # noqa: E402
from netpulse.models import Switch, TrapEvent                        # noqa: E402


def macs_on_port(dev, port: str) -> list[str]:
    """该口学到的 MAC（整列相等，不用 `| include` 子串匹配）。"""
    text = dev.channel.conn.send_command("display mac-address")
    found = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[3] == port and ":" in parts[0]:
            found.append(parts[0])
    return found


def new_events(engine, after_id: int) -> list[dict]:
    with Session(engine) as session:
        rows = session.scalars(
            select(TrapEvent).where(TrapEvent.id > after_id)
            .order_by(TrapEvent.id)).all()
        return [{"id": r.id, "at": str(r.received_at), "src": r.source_ip,
                 "switch_id": r.switch_id, "oid": r.trap_oid,
                 "type": r.event_type, "port": r.port_name,
                 "admin": r.admin_status, "oper": r.oper_status,
                 "outcome": r.outcome, "reason": r.reason,
                 "user": r.security_name} for r in rows]


def main() -> int:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 319
    port = sys.argv[2] if len(sys.argv) > 2 else "Ethernet0/0/1"
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        name, firmware = switch.name, switch.firmware_version
        last_id = session.scalar(select(func.max(TrapEvent.id))) or 0

    report: dict = {"switch_id": switch_id, "name": name, "firmware": firmware,
                    "port": port, "trap_events_before": last_id}
    dev = DeviceSession(switch, keys, conn_timeout=30)
    reopened = False
    try:
        macs = macs_on_port(dev, port)
        report["macs_on_port"] = macs
        before = dev.channel.read_port_oper_line(port)
        report["line_before"] = before.strip()
        if macs:
            print(json.dumps({**report, "abort": "口上有终端，换一个口"},
                             ensure_ascii=False, indent=2))
            return 2

        report["shutdown_output"] = dev.channel.send_config(port, "shutdown")
        time.sleep(3)
        report["line_after_down"] = dev.channel.read_port_oper_line(port).strip()

        report["undo_output"] = dev.channel.send_config(port, "undo shutdown")
        reopened = True
        time.sleep(6)
        report["line_after_up"] = dev.channel.read_port_oper_line(port).strip()
    finally:
        if not reopened:
            try:
                report["rescue_output"] = dev.channel.send_config(port, "undo shutdown")
                report["rescue_ok"] = True
            except Exception as exc:  # noqa: BLE001
                report["rescue_ok"] = False
                report["rescue_error"] = f"{type(exc).__name__}: {exc}"
        dev.close()

    time.sleep(3)      # 给 listener 落库留点余量
    events = new_events(engine, last_id)
    report["trap_events_after"] = events
    report["got_link_down"] = any(e["type"] == "link_down" and e["port"] == port
                                  for e in events)
    report["got_link_up"] = any(e["type"] == "link_up" and e["port"] == port
                                for e in events)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("got_link_down") else 1


if __name__ == "__main__":
    raise SystemExit(main())
