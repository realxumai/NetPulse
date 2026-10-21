"""3-5 固件白名单扩充的**选台选口清单**（只读）。

## 口径

- 每种固件只选**一台**（V7 §5.6 第 2 条：「只解 1 台，不是解一个族」）。
- 候选端口必须同时满足：
  - `role='user'`（§5.2 护栏：只有 user 口才可能被阻断）；
  - `link_type='access'`（`port default vlan` 只对 access 有意义，trunk/hybrid 不行）；
  - `voice_vlan IS NULL`（§5.5：带 voice VLAN 的口不做 isolate）；
  - `oper_status='up'`（要验「链路保持 up」，口本来就得是 up 的）；
  - **`mac_count = 0`**（端口上没有终端——这是「不打扰用户」的硬条件）。
- 目标 VLAN（隔离目标）必须**无三层网关**：本机 SVI 里没有它。
  另注：它是否被 trunk 承载写在清单里（被承载不影响「改 access 口 PVID」的测试本身，
  但生产隔离时 §5.6 第 2 条要求目标 VLAN 不被 trunk 携带）。
"""

from __future__ import annotations

import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.models import Switch, SwitchPort, SwitchSvi  # noqa: E402


def main() -> int:
    with Session(make_engine(load_password())) as session:
        switches = list(session.scalars(
            select(Switch).where(
                Switch.is_active == True,  # noqa: E712
                Switch.vendor == "huawei",
            ).order_by(Switch.firmware_version, Switch.id)))
        ports = list(session.scalars(select(SwitchPort)))
        svis = list(session.scalars(select(SwitchSvi)))

        by_switch = defaultdict(list)
        for port in ports:
            by_switch[port.switch_id].append(port)
        svi_by_switch = defaultdict(set)
        for svi in svis:
            svi_by_switch[svi.switch_id].add(int(svi.vlan_id))

        grouped = defaultdict(list)
        for switch in switches:
            grouped[switch.firmware_version].append(switch)

        for firmware in sorted(grouped):
            members = grouped[firmware]
            print(f"\n===== 固件 {firmware}（{len(members)} 台）")
            for switch in members:
                rows = by_switch.get(switch.id, [])
                trunks = [p for p in rows if (p.link_type or "") == "trunk"]
                access = [p for p in rows if p.link_type == "access"
                          and p.role == "user" and p.voice_vlan is None]
                idle = [p for p in access if (p.oper_status or "").lower() == "up"
                        and (p.mac_count or 0) == 0]
                busy = [p for p in access if p not in idle]
                print(f"  id={switch.id} {switch.name} {switch.ip_address} "
                      f"model={switch.model} ports={len(rows)} "
                      f"trunk={len(trunks)} access_user={len(access)} "
                      f"空闲候选={len(idle)}")
                for port in idle[:3]:
                    print(f"      候选 if={port.port_ifindex} {port.port_name} "
                          f"acc={port.access_vlan} mac={port.mac_count} "
                          f"desc={port.description!r}")
                if not idle and access:
                    for port in busy[:3]:
                        print(f"      占用 if={port.port_ifindex} {port.port_name} "
                              f"acc={port.access_vlan} mac={port.mac_count} "
                              f"oper={port.oper_status} desc={port.description!r}")
                # 目标 VLAN 候选：本机 SVI 里没有的、且有 access 口在用的
                used_vlans = sorted({int(p.access_vlan) for p in rows
                                     if p.access_vlan})
                trunk_vlans = set()
                for trunk in trunks:
                    for token in (trunk.allowed_vlans or "").replace(
                            " to ", " ").split():
                        try:
                            trunk_vlans.add(int(token))
                        except ValueError:
                            continue
                free = [v for v in used_vlans if v not in svi_by_switch[switch.id]]
                print(f"      SVI={sorted(svi_by_switch[switch.id])} "
                      f"access VLAN={used_vlans} 无网关的={free}")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        print(f"\n（查询时刻 {now.isoformat()}）")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
