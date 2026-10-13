"""先把采集路径要读的那些**列**在设备上落实：哪些真有行、各有多少行。

为什么先做这一步：`T_snmp` 的口径是「一轮采集实际会发出去的 SNMP 请求」，
所以必须对着**列级 OID** 算，不能对着表、也不能对着 entry——
walk 一个 entry 会把该表所有列都拉一遍，那是 `T_snmp` 里不会发生的事。
上一轮实测用的基线层级就不一致（有的列、有的 entry），
还有两个用错了 OID（`hwL2IfPortIfIndex` 用了 `.41` 分支，`dot1dTpPort` 用了 `.17.1.4`），
所以那批数字整体要重测。

`ifName` 与 LLDP 的列不在 `vendor/mibs` 里，所以**不问设备就不算数**——
这里直接问：walk 子树，把设备真的供给的列列出来。

只读：只发 SNMP GETBULK / GETNEXT，不做任何 SET。
"""

import asyncio
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-13-measure-plan"
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402

# 全部来自 test/2026-10-13-measure-plan/resolve_oids.py 对 vendor/mibs 原文的解析。
# 「列」= 采集真正要用的那一列；「子树」= 用来让设备告诉我们有哪些列。
COLUMNS = [
    ("MAC  hwDynFdbPort",        "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4", "L2MAM-MIB:499"),
    ("MAC  dot1qTpFdbPort",      "1.3.6.1.2.1.17.7.1.2.2.1.2",         "Q-BRIDGE-MIB:411"),
    ("映射 hwL2IfPortIfIndex",   "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2", "L2IF-MIB:202"),
    ("映射 hwL2IfPortNum(索引)", "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.1", "L2IF-MIB:194"),
    ("PVID dot1qPvid",           "1.3.6.1.2.1.17.7.1.4.5.1.1",         "Q-BRIDGE-MIB:1323"),
    ("PVID hwL2IfPVID",          "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.4", "L2IF-MIB:230"),
    ("名   ifDescr",             "1.3.6.1.2.1.2.2.1.2",                "IF-MIB"),
    ("名   ifType",              "1.3.6.1.2.1.2.2.1.3",                "IF-MIB"),
    ("名   ifOperStatus",        "1.3.6.1.2.1.2.2.1.8",                "IF-MIB"),
    ("ARP  ipNetToMediaPhysAddr","1.3.6.1.2.1.4.22.1.2",              "RFC1213-MIB:1285"),
]
# 子树：用来问「这台设备真的供给哪些列」
SUBTREES = [
    ("ifXTable",   "1.3.6.1.2.1.31.1.1.1"),   # ifName / ifHighSpeed / ifAlias
    ("lldpRem",    "1.0.8802.1.1.2.1.4.1.1"),  # LLDP 远端表
    ("dot1dBase",  "1.3.6.1.2.1.17.1"),       # 上一轮把这里当成 dot1dBasePortTable
    ("dot1dTp",    "1.3.6.1.2.1.17.4"),       # 上一轮以为整棵被跳过
    ("hwL2IfTable","1.3.6.1.4.1.2011.5.25.42.1.1.1.3"),  # 私有二层接口表整体
]

TARGETS = [111, 320, 407]     # V200 有内容的 / V200R021 走 CLI 的 / V600


def columns_in(rows, root):
    """把一棵子树下的 varbind 按「相对 root 的列编号」归类。"""
    out = {}
    for oid, _val in rows:
        tail = oid[len(root) + 1:]
        parts = tail.split(".")
        if not parts:
            continue
        # 列 = 从后面数第一个「不在索引里」的段：索引段是变长的，
        # 所以这里只粗分「这一行属于哪一列」——按倒数第二段不够稳，
        # 干脆把所有行按前若干段的公共前缀归并，输出给人看。
        key = ".".join(parts[:max(1, len(parts) - 1)])
        out[key] = out.get(key, 0) + 1
    return out


async def discover(creds, base, label):
    rows, report = await walk_column(creds, _userdata(creds), base,
                                     method="bulk", timeout=25)
    by_col = {}
    for oid, _v in rows:
        tail = oid[len(base) + 1:]
        parts = tail.split(".")
        # 实例 = 去掉最后一列之后的公共前缀。这里只给人看归并结果，不做语义解析。
        key = ".".join(parts[:-1])
        by_col[key] = by_col.get(key, 0) + 1
    print(f"    {label:<22} 总行 {len(rows):>4}  "
          f"中途跨列 {report['crossed_mid_walk']}  "
          f"走完={'是' if report['completed'] else '否(' + report['stop_reason'] + ')'}  "
          f"实例 {len(by_col)}")
    # 只显示样本前 4 组，避免刷屏
    for key, n in list(sorted(by_col.items()))[:4]:
        print(f"        ..{key:<40} {n} 行")
    return {"label": label, "base": base, "rows": len(rows),
            "crossed_mid_walk": report["crossed_mid_walk"],
            "completed": report["completed"],
            "stop_reason": report["stop_reason"],
            "groups": by_col}


async def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        rows = s.scalars(select(Switch).where(Switch.id.in_(TARGETS))
                         .order_by(Switch.id)).all()
        targets = [(int(x.id), x.model, x.mac_source, _probe_credentials(keys, x))
                   for x in rows]

    out = {}
    for sid, model, mac_source, creds in targets:
        print(f"\n=== {sid} {model}  mac_source={mac_source} ===")
        rec = out.setdefault(str(sid), {"model": model, "mac_source": mac_source,
                                        "columns": {}, "subtrees": {}})
        for label, base, _src in COLUMNS:
            t0 = time.perf_counter()
            try:
                r, rep = await walk_column(creds, _userdata(creds), base,
                                           method="bulk", timeout=25)
                secs = time.perf_counter() - t0
            except Exception as exc:  # noqa: BLE001
                print(f"    {label:<22} 失败 {type(exc).__name__}: {exc}")
                continue
            flag = "" if r else "   0 行"
            if not rep["completed"]:
                flag += f"   **没走完：{rep['stop_reason']}**"
            print(f"    {label:<22} {len(r):>4} 行  {secs:>6.2f}s  "
                  f"中途跨列 {rep['crossed_mid_walk']}{flag}")
            rec["columns"][label] = {"base": base, "rows": len(r),
                                     "sec": round(secs, 2),
                                     "crossed_mid_walk": rep["crossed_mid_walk"],
                                     "completed": rep["completed"],
                                     "stop_reason": rep["stop_reason"]}
        for label, base in SUBTREES:
            rec["subtrees"][label] = await discover(creds, base, label)

    (HERE / "t_snmp_discovery.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n明细已落 t_snmp_discovery.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
