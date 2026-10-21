"""只读：`display vlan <id>` 的 untagged / tagged 端口清单，用来核对 SNMP 位图。

## 为什么需要它

`check_live.py` 在 111 上出现一个对不上的结果：上联口 `GE0/0/52`（ifIndex 56，
`allowed_vlans` 含 195）在 `dot1qVlanStaticEgressPorts.195` 里找不到
（偏移 0 解出来最大到桥端口 51）。两种可能：

1. 位图偏移用错了；
2. 这台设备的 `dot1qVlanStatic*` 表与运行配置本来就不一致（静态表 ≠ 运行态）。

`display vlan` 给的是**运行态**的 untagged / tagged 清单，是设备自己的答案。
拿它和位图逐口对，就能分清是「我读错」还是「设备那一列不是运行态」。
**先查探针再查设备**——但这次要查的正是「探针读的这张表到底是什么」。

**纯 `display`，没有副作用。**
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


def main(switch_id: int, vlans: list[int]) -> int:
    keys = load_keys(load_master().decode("ascii"))
    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, switch_id)
        channel = connect(switch, keys)
        try:
            for vlan in vlans:
                print(f"===== switch {switch_id} {switch.name} fw={switch.firmware_version} "
                      f"VLAN {vlan}")
                print(channel.read_vlan(vlan))
        finally:
            close_channel(channel)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(int(sys.argv[1]), [int(v) for v in sys.argv[2:]]))
