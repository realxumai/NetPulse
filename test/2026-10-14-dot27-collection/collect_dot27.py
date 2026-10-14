"""断连前在可写测试台（库内 id=3172，S5735S-S48T4X-A / V200R022C00SPC500）上的
纯读采集。**本脚本全程只发读请求，不下发任何配置命令。**

覆盖缺口清单 `test/2026-10-14-gap-list/NOTES.md` 的四项：

- **B4** Q-BRIDGE 标准表探测 —— `dot1qTpFdbPort` 在这台有没有行（21 台全网零样本，
  这可能是第一个），顺带读 `sysObjectID` 定企业号、`sysDescr` 定型号与固件串。
- **B2** 端口映射两列 ifIndex **逐值**比对 —— `hwL2IfPortIfIndex` vs `dot1dBasePortIfIndex`。
  此前现场只比了行数（§15.1 遗留项）。
- **B5** ARP / 接口 / VLAN / LLDP 四通道在本机的可读性。
- **B1** 20 轮 `T_snmp` —— `t_snmp_fleet.json` 的 21 台里没有本机，检测侧是零样本。
  20 轮是 §2.5 要求的样本量，也是缺口 A4 口径修订里「轮间波动」那一半的数据来源。

## OID 的出处（AGENTS.md：必须对着 vendor/mibs 原文核）

`python test/2026-10-13-measure-plan/resolve_oids.py` 的解析结果，括号里是原文行号：

    hwL2IfPortIfIndex     1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2   HUAWEI-L2IF-MIB:202
    hwL2IfPVID            1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.4   HUAWEI-L2IF-MIB:230
    hwDynFdbPort          1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4     HUAWEI-L2MAM-MIB:499
    dot1qTpFdbPort        1.3.6.1.2.1.17.7.1.2.2.1.2             Q-BRIDGE-MIB:411
    dot1qPvid             1.3.6.1.2.1.17.7.1.4.5.1.1             Q-BRIDGE-MIB:1323
    ipNetToMediaPhysAddr  1.3.6.1.2.1.4.22.1.2                   RFC1213-MIB:1285
    dot1dBasePortIfIndex  1.3.6.1.2.1.17.1.4.1.2                 BRIDGE-MIB:264
    dot1dTpFdbTable       1.3.6.1.2.1.17.4.3                     BRIDGE-MIB:797
    dot1dTpFdbPort        1.3.6.1.2.1.17.4.3.1.2                 同上（列 2）

**注意 `dot1dBasePortIfIndex` 是 `…17.1.4.1.2`**，不是 V7 一度误记的 `…17.1.1.1`
（那是 `dot1dBaseBridgeAddress.1`，是桥 MAC 不是端口表）。本仓库已因此栽过一次。

## 不在 vendor/mibs 里的几个，按外部 MIB 手工拼（AGENTS.md 允许，要求写推导）

- `ifName` = IF-MIB::ifXTable 列 1 = `1.3.6.1.2.1.31.1.1.1.1`（RFC 2863）
- `ifOperStatus` = RFC1213-MIB::interfaces.ifTable 列 8 = `1.3.6.1.2.1.2.2.1.8`
- `sysDescr` / `sysObjectID` = SNMPv2-MIB::system 标量 = `1.3.6.1.2.1.1.1.0` / `.2.0`（RFC 3418）
- LLDP：`lldpMIB` 根 `1.0.8802.1.1.2`（IEEE 802.1AB）。
  `lldpRemTable` = `…2.1.4.1`，`lldpRemEntry` = `…2.1.4.1.1`，
  列 `lldpRemPortId` 是 entry 的**第 4 列**（TimeMark=1 / LocalPortNum=2 / Index=3 / PortId=4），
  所以取 `1.0.8802.1.1.2.1.4.1.1.4`，**行数即邻居数**。
  上一版测量脚本用的是 entry 基址 `…2.1.4.1.1`，那会把整行 6+ 列全拉回来，
  行数是 varbind 数而不是邻居数——口径不同，不要直接比。

## walk 的实现

只用 `backend/netpulse/snmp_walk.py` 的 `walk_column()`（AGENTS.md：walk 只有一份实现）。
每张表都看 `report["completed"]`：**为假时这张表是残表，不能当整表用**。
"""

import asyncio
import json
import math
import pathlib
import statistics
import sys
import time

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-14-dot27-collection"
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

# Windows 上 Python 的 stdout 默认 GBK，本脚本要打 ✅ 与中文，先改成 UTF-8。
sys.stdout.reconfigure(encoding="utf-8")

SWITCH_ID = 3172

# ---- 列定义。OID 出处见模块 docstring ----
COLUMNS = {
    "mac_l2mam": ("1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4", "MAC（私有 hwDynFdbPort）"),
    "mac_qbridge": ("1.3.6.1.2.1.17.7.1.2.2.1.2", "MAC（Q-BRIDGE dot1qTpFdbPort）"),
    "mac_dot1d": ("1.3.6.1.2.1.17.4.3.1.2", "MAC（BRIDGE 兜底 dot1dTpFdbPort）"),
    "arp": ("1.3.6.1.2.1.4.22.1.2", "ARP"),
    "if_name": ("1.3.6.1.2.1.31.1.1.1.1", "接口名 ifName"),
    "if_oper": ("1.3.6.1.2.1.2.2.1.8", "接口状态 ifOperStatus"),
    "pvid_qbridge": ("1.3.6.1.2.1.17.7.1.4.5.1.1", "端口 PVID（Q-BRIDGE）"),
    "pvid_private": ("1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.4", "端口 PVID（私有）"),
    "lldp": ("1.0.8802.1.1.2.1.4.1.1.4", "LLDP 邻居（lldpRemPortId）"),
    "map_private": ("1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2", "端口映射（私有 hwL2IfPortIfIndex）"),
    "map_dot1d": ("1.3.6.1.2.1.17.1.4.1.2", "端口映射（BRIDGE dot1dBasePortIfIndex）"),
}

SYSDESCR = "1.3.6.1.2.1.1.1.0"
SYSOBJECTID = "1.3.6.1.2.1.1.2.0"

# B1 的一轮会读哪几列 —— 与产品的实际采集口径一致：
# mac_source=snmp_l2mam 时 MAC 走私有表，Q-BRIDGE 与 BRIDGE 兜底都不读；
# 端口 PVID 私有列与 dot1qPvid 互为备份，不同时读；端口映射优先私有列。
ROUND_KEYS = ["mac_l2mam", "arp", "if_name", "if_oper", "pvid_qbridge",
              "lldp", "map_private"]
ROUND_LABEL = {k: COLUMNS[k][1] for k in ROUND_KEYS}

REPEATS = 20          # B1：§2.5 要的就是每台 20 个成功样本
METHOD = "bulk"       # GETBULK 是默认取数方式（V7 §4.3.3）


async def get_scalars(creds, oids, timeout=10.0):
    """读几个标量。**这不是 walk**，所以不违反「walk 只有一份实现」。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, get_cmd,
    )
    engine = SnmpEngine()
    try:
        transport = await UdpTransportTarget.create(
            (creds["ip_address"], 161), timeout=4, retries=1)
        ei, es, _i, vbs = await asyncio.wait_for(
            get_cmd(engine, _userdata(creds), transport, ContextData(),
                    *[ObjectType(ObjectIdentity(o)) for o in oids]),
            timeout=timeout)
        if ei or es:
            return {"error": str(ei or es.prettyPrint())}
        return {str(o): str(v) for o, v in vbs}
    finally:
        engine.close_dispatcher()


async def walk_one(creds, key, method=METHOD, timeout=30.0):
    """walk 一列，返回带 rows 的结构。completed 为假时 rows 是残表。"""
    base, label = COLUMNS[key]
    t0 = time.perf_counter()
    try:
        rows, rep = await walk_column(creds, _userdata(creds), base,
                                      method=method, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 — 单列失败不该拖垮整轮
        return {"key": key, "label": label, "base": base,
                "completed": False, "stop_reason": "exception",
                "error": f"{type(exc).__name__}: {exc}", "rows": 0}
    return {"key": key, "label": label, "base": base,
            "completed": bool(rep["completed"]),
            "stop_reason": rep["stop_reason"], "error": rep["error"],
            "crossed_mid_walk": rep["crossed_mid_walk"],
            "requests": rep["requests"], "rows": len(rows),
            "seconds": round(time.perf_counter() - t0, 3),
            # 存**完整 OID**，不是索引段：索引可能是两级（dot1dTpFdb 是
            # dot1dBasePort.mac），只留最后一段会把 MAC 切碎。取索引交给 index_of。
            "_pairs": [(o, v) for o, v in rows]}


def index_of(oid: str, base: str) -> str:
    """列 OID 之后的索引部分。索引可能是两级（dot1dTpFdb 是 dot1dBasePort.mac）。"""
    return oid[len(base) + 1:]


async def getnext_one(creds, oid, timeout=10.0):
    """从 oid 出发走一步 GETNEXT，只看返回的**第一个 OID** 落在哪棵子树里。

    用途只有一个：**先查探针**。三张私有表同时 0 行而三张标准表都有行，
    这个模式要么是「华为私有子树在这台 agent 里根本不存在」，
    要么是「v3 用户的 VACM 视图不含 2011」——两种原因的处理完全不同，
    只看 walk 的行数分不出来。走一步看落点才能分。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    engine = SnmpEngine()
    try:
        transport = await UdpTransportTarget.create(
            (creds["ip_address"], 161), timeout=4, retries=1)
        ei, es, _i, vbs = await asyncio.wait_for(
            next_cmd(engine, _userdata(creds), transport, ContextData(),
                     ObjectType(ObjectIdentity(oid))),
            timeout=timeout)
        if ei or es:
            return {"from": oid, "error": str(ei or es.prettyPrint())}
        got = str(vbs[0][0]) if vbs else None
        return {"from": oid, "next_oid": got,
                "still_under_2011": bool(got and got.startswith("1.3.6.1.4.1.2011.")),
                "value": str(vbs[0][1]) if vbs else None}
    finally:
        engine.close_dispatcher()


async def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        creds = _probe_credentials(keys, sw)

    result: dict = {"switch_id": SWITCH_ID, "model": sw.model,
                    "mac_source": sw.mac_source, "snmp_version": sw.snmp_version,
                    "method": METHOD}

    # ---- 身份（B4 的一半）----
    scalars = await get_scalars(creds, [SYSDESCR, SYSOBJECTID])
    result["scalars"] = scalars
    so = scalars.get(SYSOBJECTID, "")
    # sysObjectID = iso.org.dod.internet.private.enterprises.<厂商号>....
    # `1.3.6.1.4.1` 之后紧跟的那一段才是企业号。**不要取倒数第二段**——
    # 那是厂商自己的子层编号，本机 sysObjectID 是 …56813.2.23.796，
    # 倒数第二段是 23，跟厂商号毫无关系。第一版就取错了。
    tail = so.split("1.3.6.1.4.1.")[-1]
    result["sys_object_id"] = so
    result["enterprise_id"] = tail.split(".")[0] if tail != so else None
    print(f"sysObjectID = {so}   企业号 = {result['enterprise_id']}")

    # ---- 单列探测：B4 / B2 / B5 都靠它 ----
    print("\n逐列 walk（GETBULK，一次走完，看 completed）")
    print(f"{'列':<28}{'行数':>7}{'包数':>6}{'秒':>8}  完成  停因")
    print("-" * 76)
    probed: dict[str, dict] = {}
    for key in COLUMNS:
        r = await walk_one(creds, key)
        probed[key] = r
        done = "✅" if r["completed"] else "❌"
        print(f"{r['label']:<28}{r['rows']:>7}{r.get('requests', 0):>6}"
              f"{r.get('seconds', 0):>8.3f}  {done}   {r['stop_reason']}")
    result["columns"] = {k: {kk: vv for kk, vv in v.items() if kk != "_pairs"}
                         for k, v in probed.items()}

    # ---- 先查探针：三张私有表同时 0 行、三张标准表都有行 ----
    # 这个模式有两种完全不同的成因——私有子树不在 agent 里，或 v3 视图不含 2011。
    # AGENTS.md 记了四次「把探针的错当成设备的缺陷」的教训，这里不重蹈。
    print("\n" + "=" * 76)
    print("自检：华为私有子树到底在不在 agent 里（GETNEXT 走一步看落点）")
    print("=" * 76)
    probes = {}
    for name, oid in (
            ("私有 MAC 列", COLUMNS["mac_l2mam"][0]),
            ("私有 PVID 列", COLUMNS["pvid_private"][0]),
            ("私有映射列", COLUMNS["map_private"][0]),
            ("私有 FDB entry 前一格", "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.1"),
            ("私有 L2IF entry 前一格", "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.1"),
    ):
        r = await getnext_one(creds, oid)
        probes[name] = r
        where = ("仍在 2011 树内" if r.get("still_under_2011")
                 else ("**跳出了 2011 树**" if r.get("next_oid") else "出错"))
        print(f"  {name:<24} {oid}")
        print(f"  {'':<24} -> {r.get('next_oid') or r.get('error')}   {where}")
    # 再用 v2c 试一次：若档案里另有 community，可排除「v3 视图限制」这个成因
    if creds.get("community"):
        v2 = dict(creds, snmp_version="v2c")
        r = await walk_one(v2, "mac_l2mam")
        probes["私有 MAC 列（改用 v2c）"] = {"rows": r["rows"],
                                          "completed": r["completed"],
                                          "stop_reason": r["stop_reason"]}
        print(f"  {'私有 MAC 列（改用 v2c）':<24} {r['rows']} 行  "
              f"completed={r['completed']} {r['stop_reason']}")
    else:
        print("  档案里没有 community，无法用 v2c 交叉验证视图限制")
    result["private_tree_selfcheck"] = probes

    # ---- B2：端口映射两列逐值比对 ----
    print("\n" + "=" * 76)
    print("B2 端口映射两列 ifIndex 逐值比对")
    print("=" * 76)
    priv = {index_of(o, COLUMNS["map_private"][0]): v
            for o, v in probed["map_private"].get("_pairs", [])}
    dot1d = {index_of(o, COLUMNS["map_dot1d"][0]): v
             for o, v in probed["map_dot1d"].get("_pairs", [])}
    both_ok = probed["map_private"]["completed"] and probed["map_dot1d"]["completed"]
    diff_index = {k: (priv.get(k), dot1d.get(k))
                  for k in sorted(set(priv) | set(dot1d), key=lambda x: int(x))
                  if priv.get(k) != dot1d.get(k)}
    only_priv = sorted(set(priv) - set(dot1d), key=lambda x: int(x))
    only_dot1d = sorted(set(dot1d) - set(priv), key=lambda x: int(x))
    same_values = sorted(set(priv.values()) & set(dot1d.values()), key=lambda x: int(x))
    print(f"  私有列 {len(priv)} 行    BRIDGE 列 {len(dot1d)} 行    "
          f"两边都完整走完 = {both_ok}")
    print(f"  逐索引不同的条目 {len(diff_index)}    只在私有 {len(only_priv)}"
          f"    只在 BRIDGE {len(only_dot1d)}")
    print(f"  两列**值集合**的交集大小 = {len(same_values)}"
          f"（值集合相同才说明两张表映射到同一批 ifIndex）")
    for k, (a, b) in list(diff_index.items())[:12]:
        print(f"    索引 {k:>4}:  私有 ifIndex={a}   BRIDGE ifIndex={b}")
    result["port_map_compare"] = {
        "private_rows": len(priv), "dot1d_rows": len(dot1d),
        "both_completed": both_ok,
        "diff_by_index": {k: {"private": a, "dot1d": b} for k, (a, b) in diff_index.items()},
        "only_private": only_priv, "only_dot1d": only_dot1d,
        "shared_values": len(same_values),
    }

    # ---- B5：四通道可读性小结 ----
    print("\n" + "=" * 76)
    print("B5 四通道可读性")
    print("=" * 76)
    for chan, ks in (("ARP", ["arp"]), ("接口", ["if_name", "if_oper"]),
                     ("VLAN", ["pvid_qbridge", "pvid_private"]),
                     ("LLDP", ["lldp"])):
        for k in ks:
            r = probed[k]
            mark = "✅ 可读" if r["completed"] and r["rows"] > 0 else (
                "⚠ 走完但 0 行" if r["completed"] else "❌ 没走完")
            print(f"  {chan:<6}{r['label']:<28}{r['rows']:>6} 行   {mark}")

    # ---- B4：Q-BRIDGE / BRIDGE 两张 MAC 表 ----
    print("\n" + "=" * 76)
    print("B4 MAC 表取数阶梯在这台上的实际表现")
    print("=" * 76)
    for k, rung in (("mac_qbridge", "① Q-BRIDGE dot1qTpFdbPort"),
                    ("mac_l2mam", "② 私有 hwDynFdbPort"),
                    ("mac_dot1d", "③ BRIDGE dot1dTpFdbPort")):
        r = probed[k]
        mark = (f"✅ {r['rows']} 行" if r["completed"] and r["rows"] > 0
                else ("⚠ 走完 0 行" if r["completed"] else f"❌ {r['stop_reason']}"))
        print(f"  {rung:<34}{mark}")

    # ---- B1：20 轮 T_snmp ----
    print("\n" + "=" * 76)
    print(f"B1 20 轮 T_snmp（{METHOD.upper()}，{len(ROUND_KEYS)} 列口径，"
          f"与 mac_source={sw.mac_source} 的实际采集路径一致）")
    print("=" * 76)
    secs, bad, rows_seen = [], [], {}
    for i in range(REPEATS):
        t0 = time.perf_counter()
        incomplete, rb = [], {}
        for k in ROUND_KEYS:
            r = await walk_one(creds, k)
            if not r["completed"]:
                incomplete.append(f"{k}:{r['stop_reason']}")
                continue
            rb[k] = r["rows"]
        sec = time.perf_counter() - t0
        if incomplete:
            bad.append({"round": i + 1, "seconds": round(sec, 3),
                        "incomplete": incomplete})
            print(f"  第 {i + 1:>2} 轮  {sec:6.2f}s  **作废** {incomplete}")
            continue
        secs.append(sec)
        rows_seen[i + 1] = rb
        print(f"  第 {i + 1:>2} 轮  {sec:6.2f}s  {rb}")
    result["t_snmp"] = {
        "repeats": REPEATS, "method": METHOD, "round_keys": ROUND_KEYS,
        "valid_samples": len(secs), "rejected_rounds": bad,
        "samples": [round(x, 3) for x in secs],
        "rows_by_round": rows_seen,
    }
    if secs:
        ordered = sorted(secs)
        p95 = ordered[math.ceil(0.95 * len(ordered)) - 1]
        result["t_snmp"].update({
            "min": round(min(secs), 3), "median": round(statistics.median(secs), 3),
            "p95": round(p95, 3), "max": round(max(secs), 3),
            "mean": round(statistics.fmean(secs), 3),
        })
        print(f"\n  有效 {len(secs)}/{REPEATS} 轮"
              f"   最小 {min(secs):.2f}s  中位 {statistics.median(secs):.2f}s"
              f"   **P95 {p95:.2f}s**  最大 {max(secs):.2f}s")
        print("  每轮行数一致性："
              + ("一致" if len({json.dumps(v, sort_keys=True)
                                for v in rows_seen.values()}) == 1 else "**有波动**（见 JSON）"))

    # ---- 落盘时去掉成对明细里的原始 OID，只留索引与值 ----
    HERE.mkdir(parents=True, exist_ok=True)
    out = {k: v for k, v in result.items()}
    out["pairs_sample"] = {
        k: probed[k]["_pairs"][:8] for k in ("map_private", "map_dot1d", "lldp")
        if k in probed and probed[k].get("_pairs")}
    (HERE / "snmp_collect.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细已落 {HERE.name}/snmp_collect.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
