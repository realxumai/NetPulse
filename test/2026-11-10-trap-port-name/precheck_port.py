"""验收前置：`port_name` 补名的真机预检（**纯只读**，2026-11-10）。

目的：在 shutdown 触发新 trap 之前，先把三件事核实清楚——

1. `Ethernet0/0/1`（ifIndex=5）当前是 **up**：空口 shutdown 不改变链路状态、
   不会产生 trap，只有 oper=up 的口才能验证端到端；
2. 管理 IP **不在**这个口上：否则 shutdown 会把自己踢下线，实验做不完；
3. running 哈希基线：实验后要比回来（本次全程不 `save`）。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-port-name/precheck_port.py [switch_id]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                    # noqa: E402
from sqlalchemy.orm import Session                               # noqa: E402

from netpulse.crypto import load_keys                            # noqa: E402
from netpulse.db import make_engine                              # noqa: E402
from netpulse.enforce_service import close_channel, connect      # noqa: E402
from netpulse.main import load_master, load_password             # noqa: E402
from netpulse.models import Switch                               # noqa: E402
from netpulse.running_config import checksum_of                  # noqa: E402

PORT = "Ethernet0/0/1"


def main() -> int:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 319
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        name, mgmt, fw = switch.name, switch.ip_address, switch.firmware_version

    report: dict = {"switch_id": switch_id, "name": name, "mgmt_ip": str(mgmt),
                    "firmware": fw, "port": PORT}
    channel = None
    try:
        channel = connect(switch, keys, conn_timeout=30)
        config = channel.conn.send_command("display current-configuration",
                                           read_timeout=90)
        report["running_sha"] = checksum_of(config)[:16]
        version = channel.conn.send_command("display version", read_timeout=30)
        report["uptime_line"] = next(
            (ln.strip() for ln in version.splitlines() if "uptime" in ln.lower()), None)

        oper = str(channel.read_port_oper_line(PORT) or "").strip()
        report["oper_line"] = oper[:160]

        ipbrief = str(channel.read_ip_interface_brief() or "")
        # 管理 IP 出现在哪一行 → 那个接口绝不能被 shutdown
        holders = [ln.strip() for ln in ipbrief.splitlines() if str(mgmt) in ln]
        report["mgmt_on_interfaces"] = holders
        report["mgmt_on_target_port"] = any(PORT.lower() in ln.lower() or
                                            PORT.replace("Ethernet", "Eth").lower() in ln.lower()
                                            for ln in holders)
    finally:
        if channel is not None:
            close_channel(channel)
        engine.dispose()

    print(json.dumps(report, ensure_ascii=False, indent=2))
    ok = ("up" in report.get("oper_line", "").lower()
          and not report.get("mgmt_on_target_port"))
    print("\n预检结论：", "可以触发（口 up 且管理 IP 不在该口）" if ok else "不宜触发（见上面两项）")
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())
