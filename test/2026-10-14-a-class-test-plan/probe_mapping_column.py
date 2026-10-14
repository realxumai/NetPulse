"""补测端口映射列 `hwL2IfPortIfIndex` 的两棵子树 —— 关闭 V7 §4.3.4 的「待复核」警告。

## 为什么必须单独测这一列

V7 §4.3.4 有一张六台实测表，写的是 320、362 的 `hwL2IfPortIfIndex`（**端口映射列**）
为 **0 行**，据此推出「两台同时缺私有列，兜底对它们正好有效」。同节紧跟着一条警告：
**「它们没有私有列」这个判断待复核，当时很可能只测了 2011 那一棵。**

前面几轮探查补的是 **MAC 列**（`hwDynFdbPort`，L2MAM MIB），320 在 56813 树下有
**305 行**、362 有 **8 行**。**但 MAC 列有行推不出映射列有行**——两者是不同 MIB 的
不同对象：

- `hwDynFdbPort`     属 HUAWEI-L2MAM-MIB，`…5.25.42.2.1.3.1.4`
- `hwL2IfPortIfIndex` 属 HUAWEI-L2IF-MIB，`…5.25.42.1.1.1.3.1.2`

拿前者的实测去改后者的结论，就是把「未测」写成「已测」。**所以这一列必须自己 walk。**

OID 均由 `test/2026-10-13-measure-plan/resolve_oids.py` 从 `vendor/mibs` 原文解析得到，
不靠记忆。

## 两种结局

- **56813 树下映射列有行** → §4.3.4 那张表的 `0` 是「只测 2011」造成的，
  警告可以关闭，表要按两棵树重写；
- **两棵都 0 行** → 320/362 确实没有映射列，但**注意这不影响取数**：§4.3.4 已定
  `mac_source = 'snmp_l2mam'` **不读**任何映射列（MAC 表自带 ifIndex），
  而 `snmp`（Q-BRIDGE）全网 75 台表空、根本进不去。**即映射列的选择规则在当前
  全网形态下是死代码路径**——这一点本身也要落进 §4.3.4。

只读，6 台 × 2 棵子树 × 1 列，串行（并发 1，杜绝上一轮挤掉 2612 那种误判）。
"""

import asyncio
import json
import pathlib
import sys

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-14-a-class-test-plan"
sys.path.insert(0, str(ROOT / "backend"))

sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402

# V7 §4.3.4 那张表的六台
TARGETS = [111, 319, 320, 362, 406, 407]

# resolve_oids.py 解析结果：hwL2IfPortIfIndex = { hwL2IfEntry 2 }，
# hwL2IfEntry = 1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1  ->  ….1.1.1.3.1.2
# 56813 那棵是同后缀镜像（实测私有 MAC 表就是这个结构）。
MAP_IFINDEX_2011 = "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2"
MAP_IFINDEX_56813 = "1.3.6.1.4.1.56813.5.25.42.1.1.1.3.1.2"

# 对照：MAC 列（hwDynFdbPort），确认同机两列的分布是否一致
MAC_2011 = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4"
MAC_56813 = "1.3.6.1.4.1.56813.5.25.42.2.1.3.1.4"

COLUMNS = [
    ("映射 2011", MAP_IFINDEX_2011),
    ("映射 56813", MAP_IFINDEX_56813),
    ("MAC 2011", MAC_2011),
    ("MAC 56813", MAC_56813),
]


async def walk_rows(creds, base, timeout=30.0):
    try:
        rows, rep = await walk_column(creds, _userdata(creds), base,
                                      method="bulk", timeout=timeout)
        # 抽样看值，用于确认这列确实是 ifIndex 而不是别的东西
        sample = [(str(o), str(v)) for o, v in list(rows.items())[:3]] if isinstance(rows, dict) else list(rows)[:3]
        return {"rows": len(rows), "completed": bool(rep["completed"]),
                "stop_reason": rep["stop_reason"], "sample": sample}
    except Exception as exc:  # noqa: BLE001
        return {"rows": None, "completed": False,
                "stop_reason": f"exception:{type(exc).__name__}", "sample": []}


async def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())

    cred_map, meta = {}, {}
    with Session(eng) as s:
        for sid in TARGETS:
            sw = s.scalars(select(Switch).where(Switch.id == sid)).one_or_none()
            if sw is None:
                continue
            cred_map[int(sw.id)] = _probe_credentials(keys, sw)
            meta[int(sw.id)] = {"name": sw.name, "model": sw.model,
                                "mac_source": sw.mac_source,
                                "ip": str(sw.ip_address)}

    # V7 §4.3.4 现表的值，用于并排对照
    V7_TABLE = {111: 52, 319: 18, 320: 0, 362: 0, 406: 58, 407: 28}

    results = {}
    for sid in TARGETS:                      # 串行：并发 1
        m = meta[sid]
        print(f"\n[{sid}] {m['ip']}  {m['name']}  库内 mac_source={m['mac_source']}")
        one = {}
        for label, oid in COLUMNS:
            r = await walk_rows(cred_map[sid], oid)
            one[label] = r
            mark = "completed" if r["completed"] else f"STOP:{r['stop_reason']}"
            print(f"    {label:<12}{str(r['rows']):>6} 行  {mark}")
            if r["sample"] and r["rows"]:
                print(f"        样例 {r['sample'][0]}")
        results[str(sid)] = one

    # 判定
    print("\n=== 判定 ===")
    print(f"{'id':<7}{'V7 现表':>9}{'映射2011':>10}{'映射56813':>11}{'MAC2011':>9}{'MAC56813':>10}   判定")
    print("-" * 84)
    verdict = {}
    for sid in TARGETS:
        r = results[str(sid)]
        m2011 = r["映射 2011"]["rows"] or 0
        m56813 = r["映射 56813"]["rows"] or 0
        c2011 = r["MAC 2011"]["rows"] or 0
        c56813 = r["MAC 56813"]["rows"] or 0

        if m2011 and not m56813:
            v = "只有 2011（与 V7 现表一致）"
        elif m56813 and not m2011:
            v = "**只有 56813 -> V7 现表的 0 是只测 2011 造成的**"
        elif m2011 and m56813:
            v = "**两棵都有行 -> 互斥性对映射列不成立**"
        else:
            v = "**映射列两棵都无行**（MAC 有行则记「MAC 有、映射无」）"
        verdict[str(sid)] = v
        print(f"{sid:<7}{V7_TABLE[sid]:>9}{m2011:>10}{m56813:>11}{c2011:>9}{c56813:>10}   {v}")

    # MAC 列与映射列的分布是否同树
    print("\nMAC 列与映射列是否落在同一棵子树：")
    for sid in TARGETS:
        r = results[str(sid)]
        mac_tree = "56813" if (r["MAC 56813"]["rows"] or 0) else ("2011" if (r["MAC 2011"]["rows"] or 0) else "无")
        map_tree = "56813" if (r["映射 56813"]["rows"] or 0) else ("2011" if (r["映射 2011"]["rows"] or 0) else "无")
        same = "一致" if mac_tree == map_tree else "**不一致**"
        print(f"    [{sid}]  MAC 在 {mac_tree:<6}  映射在 {map_tree:<6}  {same}")

    (HERE / "mapping_column_two_trees.json").write_text(
        json.dumps({"targets": TARGETS, "v7_table": V7_TABLE,
                    "columns": dict(COLUMNS), "results": results,
                    "verdict": verdict}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(f"\n明细已落 {HERE.name}/mapping_column_two_trees.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
