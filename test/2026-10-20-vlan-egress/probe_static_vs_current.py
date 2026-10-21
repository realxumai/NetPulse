"""只读：同一台设备上 `dot1qVlanStatic*` 与 `dot1qVlanCurrent*` 两张表的对比。

## 起因

111 上 `display vlan 93` 给出的成员是 `UT:{13,14,15,16} TG:{8,52}`，
而 `dot1qVlanStaticEgressPorts.93` 解出来还多出 **16..46、48..51** 一大片。
两种可能：

1. 位序解错（但 `untagged` 那张叶与 `display vlan` 是逐口对上的，不太像）；
2. **`dot1qVlanStatic*` 是「已保存的静态表」，不等于运行态**。MIB 原文就写着
   *"All entries are permanent and will be restored after the device is reset."*
   ——静态表描述的是**重启后会恢复成什么**，不是现在是什么。

如果 2 成立，V7 §5.5 选的叶子（`dot1qVlanStaticEgressPorts`）在预检里是错的：
预检要回答「这条上联**现在**放不放行这个 VLAN」，该读 Current 表。

## 做法

`dot1qVlanCurrentEgressPorts` 的索引是 `(dot1qVlanTimeMark, dot1qVlanIndex)`，
所以先读 `dot1qVlanTimeMark.0` 拿到当期 TimeMark，再定点 GET
`dot1qVlanCurrentEgressPorts.<timeMark>.<vid>`。**这也是定点，不 walk。**

**只读。**
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.snmp_walk import get_instance  # noqa: E402

TIME_MARK = "1.3.6.1.2.1.17.7.1.4.2.1.1"
CURRENT_EGRESS = "1.3.6.1.2.1.17.7.1.4.2.1.4"
CURRENT_UNTAGGED = "1.3.6.1.2.1.17.7.1.4.2.1.5"
STATIC_EGRESS = "1.3.6.1.2.1.17.7.1.4.3.1.2"
STATIC_UNTAGGED = "1.3.6.1.2.1.17.7.1.4.3.1.4"


def bits(octets: bytes) -> list[int]:
    out = []
    for index, byte in enumerate(octets):
        for bit in range(8):
            if byte & (0x80 >> bit):
                out.append(index * 8 + bit)
    return out


async def main(switch_id: int, vlans: list[int]) -> int:
    keys = load_keys(load_master().decode("ascii"))
    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, switch_id)
        credentials = _probe_credentials(keys, switch)
        userdata = _userdata(credentials)
        engine_oid = f"{TIME_MARK}.0"
        read = await get_instance(credentials, userdata, engine_oid)
        print(f"switch {switch_id} fw={switch.firmware_version} "
              f"timeMark state={read['state']} value={read['value']!r}")
        timemarks = [0]
        if read["state"] == "value":
            try:
                timemarks = [int(read["value"])]
            except (TypeError, ValueError):
                pass

        report = {"switch_id": switch_id, "firmware": switch.firmware_version,
                  "time_marks": timemarks, "vlans": {}}
        for vlan in vlans:
            row = {}
            for label, base, index in (
                ("static_egress", STATIC_EGRESS, str(vlan)),
                ("static_untagged", STATIC_UNTAGGED, str(vlan)),
            ):
                got = await get_instance(credentials, userdata, f"{base}.{index}")
                row[label] = ({"state": got["state"],
                               "bits": bits(got["value"].asOctets())}
                              if got["state"] == "value" else {"state": got["state"]})
            for timemark in timemarks:
                for label, base in (("current_egress", CURRENT_EGRESS),
                                    ("current_untagged", CURRENT_UNTAGGED)):
                    got = await get_instance(
                        credentials, userdata, f"{base}.{timemark}.{vlan}")
                    item = ({"state": got["state"],
                             "bits": bits(got["value"].asOctets())}
                            if got["state"] == "value" else {"state": got["state"]})
                    row[f"{label}@{timemark}"] = item
            report["vlans"][str(vlan)] = row
            print(f"\nVLAN {vlan}")
            for label, item in row.items():
                print(f"  {label:22s} {item['state']:8s} "
                      f"{item.get('bits', '')}")

    out = Path(__file__).with_name(f"static_vs_current_{switch_id}.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n写入 {out}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(asyncio.run(main(int(sys.argv[1]),
                                      [int(v) for v in sys.argv[2:]])))
