"""真机冒烟：走**产品服务**跑一遍预检（只读设备，写端口三列 + 审计行）。

## 为什么单独写一个脚本

单测里的假 reader 证明的是**判据**，不是**接线**：真机上会碰到假 reader 碰不到的东西
（达梦的 `== None`、SNMP v3 的 USM 构造、77 台并发定点 GET、`_userdata` 对凭证不全的设备抛错）。

**只读设备**：全程只有 SNMP GET / walk，没有一条写命令。写库只有三列与审计行。

## 用法

```powershell
cd backend
.\.venv\Scripts\python.exe ..\test\2026-10-20-vlan-egress\live_precheck.py <switch_id> <port_ifindex> <vlan_id>
```
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch, SwitchPort  # noqa: E402
from netpulse.precheck_service import run_precheck  # noqa: E402


def main(switch_id: int, port_ifindex: int, vlan_id: int) -> int:
    keys = load_keys(load_master().decode("ascii"))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    started = time.time()
    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, switch_id)
        port = session.scalars(
            __import__("sqlalchemy").select(SwitchPort).where(
                SwitchPort.switch_id == switch_id,
                SwitchPort.port_ifindex == port_ifindex,
            )
        ).one()
        print(f"交换机 {switch_id} fw={switch.firmware_version} "
              f"{port.port_name} role={port.role} link_type={port.link_type} "
              f"access_vlan={port.access_vlan}")
        print(f"预检 VLAN {vlan_id}，开始…")
        result = run_precheck(
            session, operator="live-precheck", switch_id=switch_id,
            port_ifindex=port_ifindex, vlan_id=vlan_id, keys=keys, now=now)
        session.commit()
        row = session.scalars(
            __import__("sqlalchemy").select(SwitchPort).where(
                SwitchPort.switch_id == switch_id,
                SwitchPort.port_ifindex == port_ifindex,
            )
        ).one()
        print(f"\n结论：{result['status']} / {result['reason']}  "
              f"用时 {time.time() - started:.1f}s")
        print(f"路径：{result.get('paths')}")
        for edge in result.get("edges") or []:
            print(f"  {edge['src']} -> {edge['dst']}: {edge['status']} "
                  f"({edge['reason']})")
        if result.get("unread"):
            print(f"未读到的远端：{result['unread']}")
        print(f"落库：precheck_status={row.precheck_status} "
              f"isolate_vlan_id={row.isolate_vlan_id} "
              f"precheck_time={row.precheck_time}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])))
