"""查清一件事：**56813 私有 FDB 列的值到底是什么编号**（2026-10-15 试点带出的问题）。

## 为什么必须查

试点三台的对拍里，`fdb_port_56813` 与标准 `dot1dTpFdbPort` **100% 不相等**，
而且差值**恒定**：`.50` 私有 29 / 标准桥端口 24，`.12` 私有 31 / 标准 26，`.10` 私有 11 / 标准 6。
**恒定偏移说明两列在用两套编号，而不是数据不一致。**
而私有映射列显示 `二层接口号 24 → ifIndex 29`（即 ifIndex = 接口号 + 5）。

于是有三个候选解释，**必须用原文 + 端口名来定，不能挑一个顺眼的**：

| 假设 | 含义 |
|---|---|
| H1 | 私有 FDB 列的值是 **ifIndex**（V7 现在的说法） |
| H2 | 私有 FDB 列的值是 **二层接口号 `hwL2IfPortNum`**（要经映射列换 ifIndex） |
| H3 | 值是**桥端口号**（与标准表同义，只是设备不认 `dot1dBasePort`） |

**判据**：`hwL2IfPortName`（`hwL2IfEntry` 的第 **19** 列，原文 SEQUENCE 顺序数出来的）
能给出**每个二层接口号的端口名**。把「私有 FDB 值 → 端口名」与
「标准桥端口 → ifIndex → `ifName`」两条链并排打印，**哪个假设对上端口名，就是哪个**。

**只读**：只 walk 三列，不发 SET。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402

from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402

sys.path.insert(0, str(HERE))
from collect_56813_samples import (  # noqa: E402
    COL_FDB_PORT, COL_MAP_IFINDEX, FMI, STD_BASE_IFINDEX, load_switches,
)
from netpulse.services import _switch_probe_credentials  # noqa: E402

# hwL2IfEntry 的 SEQUENCE 顺序（对着 HUAWEI-L2IF-MIB 原文数）：
# 1 hwL2IfPortNum / 2 hwL2IfPortIfIndex / 3 hwL2IfPortType / 4 hwL2IfPVID / …
# 19 hwL2IfPortName
COL_L2IF_NAME = f"{FMI}.1.1.1.3.1.19"
IFNAME = "1.3.6.1.2.1.31.1.1.1.1"      # ifXTable.ifName（IF-MIB，落盘后已可核）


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
        print(f"  {label:<26} rows={len(rows):<5} completed={report['completed']} "
              f"stop={report['stop_reason']}")
        return rows

    print(f"{ip} (id={item['id']}, fw={item['firmware']}) 读三列：\n")
    fdb = await walk(COL_FDB_PORT, "私有 FDB 端口列")
    l2map = await walk(COL_MAP_IFINDEX, "私有映射 l2if→ifIndex")
    l2name = await walk(COL_L2IF_NAME, "私有端口名列（列 19）")
    bridge = await walk(STD_BASE_IFINDEX, "标准 dot1dBasePortIfIndex")
    ifname = await walk(IFNAME, "标准 ifXTable.ifName")

    def index_map(rows, base):
        out = {}
        for oid, value in rows:
            tail = oid[len(base) + 1:]
            if tail and tail.split(".")[0].isdigit() and value.isdigit():
                out[int(tail.split(".")[0])] = int(value)
        return out

    def text_map(rows, base):
        out = {}
        for oid, value in rows:
            tail = oid[len(base) + 1:]
            if tail and tail.split(".")[0].isdigit():
                out[int(tail.split(".")[0])] = value
        return out

    l2if_to_ifindex = index_map(l2map, COL_MAP_IFINDEX)
    ifindex_to_l2if = {v: k for k, v in l2if_to_ifindex.items()}
    l2if_to_name = text_map(l2name, COL_L2IF_NAME)
    bridge_to_ifindex = index_map(bridge, STD_BASE_IFINDEX)
    ifindex_to_name = text_map(ifname, IFNAME)

    # 取几个私有 FDB 的值，看看它们各自像什么
    samples = []
    for oid, value in fdb[:6]:
        samples.append((int(value) if value.isdigit() else None, oid))
    print("\n私有 FDB 列前 6 行的值，与三套编号对拍：")
    print("%-8s %-12s %-14s %-18s %s" % ("私有值", "像 l2if?", "该 l2if 的端口名",
                                         "像 ifIndex?", "该 ifIndex 的 ifName"))
    for value, _oid in samples:
        as_l2if = l2if_to_name.get(value)
        as_ifindex = ifindex_to_name.get(value)
        print("%-8s %-12s %-14s %-18s %s" % (
            value,
            "是" if as_l2if else "否",
            (as_l2if or "")[:14],
            "是" if as_ifindex else "否",
            (as_ifindex or "")[:18]))

    print("\n三条链并排（私有接口号 → ifIndex / 端口名 ‖ 标准桥端口 → ifIndex / 端口名）：")
    print("%-6s %-10s %-20s ‖ %-8s %-8s %s" % ("l2if", "ifIndex", "私有端口名",
                                              "桥端口", "ifIndex", "标准 ifName"))
    for l2if in sorted(l2if_to_ifindex)[:12]:
        ifindex = l2if_to_ifindex[l2if]
        bport = next((b for b, i in bridge_to_ifindex.items() if i == ifindex), None)
        print("%-6s %-10s %-20s ‖ %-8s %-8s %s" % (
            l2if, ifindex, (l2if_to_name.get(l2if) or "")[:20],
            bport if bport is not None else "-",
            bridge_to_ifindex.get(bport, "-"),
            (ifindex_to_name.get(ifindex) or "")[:20]))

    # 统计：私有 FDB 值落在哪套编号里
    values = [int(v) for _o, v in fdb if v.isdigit()]
    in_l2if = sum(1 for v in values if v in l2if_to_name)
    in_ifindex = sum(1 for v in values if v in ifindex_to_name)
    in_bridge = sum(1 for v in values if v in bridge_to_ifindex)
    print(f"\n私有 FDB 值共 {len(values)} 个：")
    print(f"  落在「二层接口号」集合里 : {in_l2if}/{len(values)}")
    print(f"  落在「ifIndex」集合里     : {in_ifindex}/{len(values)}")
    print(f"  落在「桥端口号」集合里   : {in_bridge}/{len(values)}")
    print("  **三个比例都接近 100% 时，说明编号空间重叠，单靠集合无法分辨**——")
    print("  真正的判据是上面那张并排表：同一个物理端口在两套编号里分别叫什么。")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
