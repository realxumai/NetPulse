"""拿产品函数 `check_uplink_egress` 直接问真机：上联口到底放不放行某个 VLAN。

与 `probe_egress_bits.py` 的分工：那个用来**定位位序**（两种解码都打出来），
这个用来**验收产品实现**（走 `netpulse.vlan_egress`，只读、只出三态）。
两个都要留档：位序结论靠前者，代码对不对靠后者。

判据不是「跑通了」，而是**上联口自己的 `allowed_vlans` 与结果一致**：
`allowed_vlans` 来自 `display current-configuration`（CLI，不是 SNMP），
而 `check_uplink_egress` 读的是 `dot1qVlanStaticEgressPorts`（SNMP）。
两边是不同来源，一致才算验证。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch, SwitchPort  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.vlan_egress import check_uplink_egress  # noqa: E402

# (交换机, 端口 ifIndex, VLAN, 期望放行)  期望来自该口的 allowed_vlans
CASES = [
    (111, 56, 195, True),    # 上联 allowed_vlans 含 195
    (111, 56, 321, True),    # 含 321
    (111, 56, 4000, False),  # 不在 allowed_vlans 里
    (362, 53, 7, True),      # 上联 allowed_vlans 含 7
    (362, 53, 3000, False),  # 3000 只是某个 access 口的 VLAN，上联没放行
    (2825, 30, 192, True),   # V200R022C00SPC500，上联 allowed_vlans 含 192
    (2825, 30, 178, False),  # allowed_vlans 里有 178，但设备上没建这个 VLAN（实测）
]


async def main() -> int:
    keys = load_keys(load_master().decode("ascii"))
    out = []
    with Session(make_engine(load_password())) as session:
        for switch_id, port_ifindex, vlan_id, expect_pass in CASES:
            switch = session.get(Switch, switch_id)
            port = session.scalars(
                select(SwitchPort).where(
                    SwitchPort.switch_id == switch_id,
                    SwitchPort.port_ifindex == port_ifindex,
                )).one()
            credentials = _probe_credentials(keys, switch)
            userdata = _userdata(credentials)
            verdict = await check_uplink_egress(
                credentials, userdata,
                firmware=switch.firmware_version,
                vlan_id=vlan_id, port_ifindex=port_ifindex,
                port_link_type=port.link_type,
            )
            ok = (verdict["status"] == "pass") == expect_pass
            item = {
                "switch_id": switch_id,
                "firmware": switch.firmware_version,
                "port_ifindex": port_ifindex,
                "port_name": port.port_name,
                "port_link_type": port.link_type,
                "vlan": vlan_id,
                "expect_pass": expect_pass,
                "verdict": verdict,
                "ok": ok,
            }
            out.append(item)
            print(f"{switch_id} fw={switch.firmware_version} {port.port_name} "
                  f"vlan={vlan_id} -> {verdict['status']} ({verdict['reason']}) "
                  f"expect_pass={expect_pass} ok={ok}")
            if not ok:
                print(f"    detail={verdict}")

    path = Path(__file__).with_name("live_check.json")
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    passed = sum(1 for item in out if item["ok"])
    print(f"\n{passed}/{len(out)} 与 allowed_vlans 一致；写入 {path}")
    return 0 if passed == len(out) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(asyncio.run(main()))
