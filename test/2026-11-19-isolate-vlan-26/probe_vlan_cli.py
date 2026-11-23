"""只读：从 `.26` 的 CLI 取真实 VLAN 列表，给 SNMP 存在性判据做对照。

`probe_vlan_oid.py` 显示 300 / 321 / 3500 / 3999 四个 VLAN 在
`dot1qVlanStaticName/RowStatus/EgressPorts` 上全部 `present`，rowStatus 全是 1。
在把「3999 不存在」当成前提之前，先要一份设备侧事实：

- `display vlan brief`：真实 VLAN 清单；
- `display vlan 3500` / `display vlan 3999`：不存在的 VLAN 在 VRP 上的回显形态。

全程只读（`display` 族），不 `save`，连上先比 sysname。
"""

from __future__ import annotations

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

SWITCH_ID = 111


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    keys = load_keys(load_master().decode("ascii"))
    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None:
            print(f"没有 id={SWITCH_ID}")
            return 1
        channel = None
        try:
            channel = connect(switch, keys)
            sn = channel.conn.send_command(
                "display current-configuration | include sysname")
            print(f"# sysname: {sn.strip()}")
            if switch.name and switch.name.strip() not in sn:
                print("sysname 与库不符，停止")
                return 1
            for vlan in (1, 300, 321, 3500, 3999, 5000):
                cmd = f"display vlan {vlan}"
                out = channel.conn.send_command(cmd)
                print(f"\n===== {cmd} =====")
                print(out)
        finally:
            if channel is not None:
                close_channel(channel)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
