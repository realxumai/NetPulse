"""3-5 清单的补充查询：某个设备上所有 **access 口** 的明细（不限 role）。

用途：有的固件一个「role=user 且空闲」的 access 口都没有（`access_user=0`），
但设备上其实有 access 口——**那只是人工标注没做**（§5.1：role 由人工标，
不由设备推断）。这种情况只需要在库里补一个 role，不用动设备。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.models import Switch, SwitchPort  # noqa: E402


def main(switch_ids: list[int]) -> int:
    with Session(make_engine(load_password())) as session:
        for switch_id in switch_ids:
            switch = session.get(Switch, switch_id)
            if switch is None:
                print(f"{switch_id} 不在库里")
                continue
            print(f"\n===== {switch_id} {switch.name} {switch.ip_address} "
                  f"fw={switch.firmware_version} model={switch.model}")
            rows = list(session.scalars(
                select(SwitchPort).where(SwitchPort.switch_id == switch_id)
                .order_by(SwitchPort.port_ifindex)))
            for port in rows:
                if (port.link_type or "") not in ("access", "hybrid"):
                    continue
                print(f"  if={port.port_ifindex:3d} {port.port_name:24s} "
                      f"lt={port.link_type:6s} role={str(port.role):8s} "
                      f"acc={str(port.access_vlan):5s} "
                      f"voice={str(port.voice_vlan):5s} "
                      f"mac={port.mac_count} oper={str(port.oper_status):5s} "
                      f"desc={port.description!r}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main([int(item) for item in sys.argv[1:]]))
