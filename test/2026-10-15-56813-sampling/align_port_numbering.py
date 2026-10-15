"""把三套编号一次对齐，定案「56813 私有 FDB 列的值是什么」。

## 现场已知（试点三台）

- 私有 FDB 列的值 **294/294 落在 ifIndex 集合**，只有 7 个落在二层接口号集合；
- 值分布是**退化的**：`.50` 上 297/304 行都是同一个值 29；
- 标准 `dot1dTpFdbPort` 的值 297/304 都是 24，而 `dot1dBasePortIfIndex` 在这台是**恒等**（桥 N → ifIndex N）；
- 私有映射列 `hwL2IfPortIfIndex`：`l2if 1→ifIndex 6`、`l2if 24→ifIndex 29`（即 ifIndex = l2if + 5）；
- 每一行都是「私有值 = 标准值 + 5」。

**恒定 +5 有两种解释，含义完全相反**：

| 解释 | 说法 | 若成立意味着 |
|---|---|---|
| E1 | 私有列给的是 **ifIndex**，标准列给的是**桥端口号**，而这台设备上「桥端口号 + 5 = 该口的 ifIndex」 | **两表一致**，采集侧不需要改 |
| E2 | 私有列给的是**二层接口号**，标准列给的是**桥端口号**，两者在这台设备上恰好差 5 | **私有列不是 ifIndex**，V7「值即 ifIndex」要改 |

**判据只有一个**：把 `l2if → ifIndex → 端口名` 与 `桥端口 → ifIndex → ifName`
两条链**并排打全**，看**同一个物理端口**在两套编号里分别是几号。
端口名是设备自己给的，**不含任何我们的假设**。

**只读**：四列 walk，不发 SET。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(HERE))

import netpulse.dm_dialect  # noqa: F401,E402

from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402

from collect_56813_samples import (  # noqa: E402
    COL_FDB_PORT, COL_MAP_IFINDEX, FMI, STD_BASE_IFINDEX, load_switches,
)

COL_L2IF_NAME = f"{FMI}.1.1.1.3.1.19"       # hwL2IfPortName（SEQUENCE 第 19 列）
IFNAME = "1.3.6.1.2.1.31.1.1.1.1"          # ifXTable.ifName
IFDESCR = "1.3.6.1.2.1.2.2.1.2"            # ifTable.ifDescr（更老的固件也答）


async def main() -> int:
    ip = sys.argv[1] if len(sys.argv) > 1 else "192.127.241.50"
    keys, switches = load_switches()
    item = next((s for s in switches if s["ip"] == ip), None)
    if item is None:
        print(f"台账里没有 {ip}")
        return 1
    creds = _switch_probe_credentials(keys, ip, item["profile"], None)
    userdata = _userdata(creds)

    async def walk(base: str, label: str) -> list:
        rows, report = await walk_column(creds, userdata, base, method="bulk",
                                        timeout=8, snmp_timeout=2, snmp_retries=0)
        print(f"  {label:<24} rows={len(rows):<5} completed={report['completed']} "
              f"stop={report['stop_reason']}")
        return rows

    print(f"{ip} (id={item['id']}, fw={item['firmware']})\n")
    fdb = await walk(COL_FDB_PORT, "私有 FDB 端口列")
    l2map = await walk(COL_MAP_IFINDEX, "私有 l2if→ifIndex")
    l2name = await walk(COL_L2IF_NAME, "私有端口名（列 19）")
    bridge = await walk(STD_BASE_IFINDEX, "标准 桥端口→ifIndex")
    ifname = await walk(IFNAME, "ifXTable.ifName")
    ifdescr = await walk(IFDESCR, "ifTable.ifDescr")

    def by_first_segment(rows, base, cast=int):
        out = {}
        for oid, value in rows:
            tail = oid[len(base) + 1:]
            head = tail.split(".")[0] if tail else ""
            if head.isdigit():
                try:
                    out[int(head)] = cast(value)
                except (TypeError, ValueError):
                    out[int(head)] = value
        return out

    l2if_to_ifindex = by_first_segment(l2map, COL_MAP_IFINDEX)
    l2if_to_name = by_first_segment(l2name, COL_L2IF_NAME, str)
    bridge_to_ifindex = by_first_segment(bridge, STD_BASE_IFINDEX)
    ifindex_to_name = by_first_segment(ifname, IFNAME, str) or \
        by_first_segment(ifdescr, IFDESCR, str)
    ifindex_to_l2if = {v: k for k, v in l2if_to_ifindex.items()}

    print("\n=== 三套编号并排（按 ifIndex 排序）===")
    print("%-9s %-8s %-22s %-9s %-22s" % ("ifIndex", "l2if", "私有端口名",
                                          "桥端口", "ifName/ifDescr"))
    for ifindex in sorted(ifindex_to_name):
        print("%-9s %-8s %-22s %-9s %-22s" % (
            ifindex,
            ifindex_to_l2if.get(ifindex, "-"),
            (l2if_to_name.get(ifindex_to_l2if.get(ifindex, -1)) or "-")[:22],
            next((b for b, i in bridge_to_ifindex.items() if i == ifindex), "-"),
            str(ifindex_to_name[ifindex])[:22]))

    values = [int(v) for _o, v in fdb if v.isdigit()]
    std_values = []
    for _o, v in fdb[:0]:
        std_values.append(v)
    dominant = max(set(values), key=values.count)
    print(f"\n私有 FDB  dominant value = {dominant}（{values.count(dominant)}/"
          f"{len(values)} 行）")
    print(f"  ifName[{dominant}]            = {ifindex_to_name.get(dominant, '★表里没有')}")
    print(f"  它的 l2if 号                 = {ifindex_to_l2if.get(dominant, '★不是二层接口号')}")
    print(f"  那个 l2if 的私有端口名       = "
          f"{l2if_to_name.get(ifindex_to_l2if.get(dominant, -1), '—')}")
    bridge_same = next((b for b, i in bridge_to_ifindex.items() if i == dominant), None)
    print(f"  恒等假设下它对应的桥端口号   = {dominant}")
    print(f"  dot1dBasePortIfIndex[{dominant}] = {bridge_to_ifindex.get(dominant, '★表里没有')}")
    print(f"  ifName[{bridge_to_ifindex.get(dominant, -1)}] = "
          f"{ifindex_to_name.get(bridge_to_ifindex.get(dominant, -1), '—')}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
