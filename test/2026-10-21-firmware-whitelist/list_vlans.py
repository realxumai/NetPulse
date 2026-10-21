"""只读：某台设备上有哪些 VLAN 可用作 3-5 的测试目标。

**为什么需要**：目标 VLAN 必须**存在**且**无三层网关**（`port default vlan` 指向
不存在的 VLAN 会被设备拒绝，而有网关的 VLAN 谈不上「隔离」）。库里的
`switch_ports.access_vlan` 只反映「哪些 VLAN 有 access 口在用」，不是全部 VLAN——
848 就是例子：库里只有 300，实际 `display vlan 190` 直接报不存在。

只读：`display vlan` + `display ip interface brief`。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402


def main(switch_ids: list[int]) -> int:
    keys = load_keys(load_master().decode("ascii"))
    with Session(make_engine(load_password())) as session:
        for switch_id in switch_ids:
            switch = session.get(Switch, switch_id)
            print(f"\n===== {switch_id} {switch.name} {switch.ip_address} "
                  f"fw={switch.firmware_version}")
            channel = None
            try:
                channel = connect(switch, keys)
                text = channel.conn.send_command("display vlan", read_timeout=40)
                vlan_ids = sorted({int(item) for item in
                                   re.findall(r"^\s*(\d+)\s+\w", text, re.M)})
                brief = channel.read_ip_interface_brief()
                gateways = sorted({int(item) for item in
                                   re.findall(r"^Vlanif(\d+)", brief, re.M)})
                print(f"  VLAN 总数 {len(vlan_ids)}  范围 "
                      f"{vlan_ids[:5]}...{vlan_ids[-5:] if vlan_ids else []}")
                print(f"  有网关的（Vlanif）: {gateways}")
                usable = [v for v in vlan_ids if v not in gateways]
                print(f"  无网关的 VLAN 数: {len(usable)}  前 30 个: {usable[:30]}")
            except Exception as exc:  # noqa: BLE001
                print(f"  读取失败：{type(exc).__name__}: {exc}")
            finally:
                if channel is not None:
                    close_channel(channel)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main([int(item) for item in sys.argv[1:]]))
