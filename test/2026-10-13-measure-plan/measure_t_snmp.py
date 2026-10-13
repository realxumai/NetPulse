"""定 `T_snmp` 的口径（第 1 批 1.2），并给 `hwL2IfPortIfIndex` 定论（第 1 批 1.7）。

## 为什么上一轮的数不能用

`T_snmp` 是「**一轮周期采集实际发出去的 SNMP 请求**」，所以口径必须对着**列级 OID**：
walk 一个 entry 会把该表所有列都拉一遍，那是采集里不会发生的事。
上一轮的基线层级就不一致（有的列、有的 entry），而且有两个 OID 直接用错了：

- `hwL2IfPortIfIndex` 用了 `…2011.5.25.41.1.1.1.1`。按 `vendor/mibs` 原文，
  `hwL2IfMib` 是 `…5.25.42.1`，正确列是 **`…5.25.42.1.1.1.3.1.2`**。
  那个数「768 行 / 4.90 秒」量的不是这张表。
- `dot1dTpPort` 用了 `…17.1.4.1.1.1`。原文里 `dot1dTpPort ::= {dot1dTpPortEntry 1}`，
  `dot1dTpPortEntry ::= {dot1dTpTable 1}`，`dot1dTpTable ::= {dot1dMIB 4}`，
  所以是 **`1.3.6.1.2.1.17.4.4.1.1`**。

此外上一轮全部用有跨列 bug 的 walk（见 V7 §4.3.3），所以「标准表 GETBULK 0 行」那一整张表
也要重测。**OID 先用 `resolve_oids.py` 对着原文核实，再测。**

## 这一轮测两件事

**1.2  `T_snmp` 的口径。** 一轮采集读哪几列、每列用哪种方式、每列多久。
逐列测量而不是整轮测，因为整轮的耗时是各列相加，相加的东西必须先各自可靠。
样本量：`n = 5`（FDB 因为慢，用 3）。**§2.5 要的是每台 20 个成功样本的 P95，
这里达不到，所以只报中位数与最大值，并明确写出「这不是 P95」。**
不把中位数当 P95 写进容量表。

**1.7  `hwL2IfPortIfIndex` 是否每轮读。** 关键不是它多贵，而是**谁在消费它**。
规格里三处用到它：① Q-BRIDGE 路径的桥端口号→ifIndex 映射；② §5.5 的 trunk 预检；
③ §九 的通用端口映射。而 `hwdbDynFdbTable` 的 `hwDynFdbPort` 列**本身就是 ifIndex**
（407 上已用它对过账，`names.get(ifindex)` 与 CLI 端口名 205/205 吻合），
所以 L2MAM 路径**不需要映射表**。这一轮把「含映射表」与「不含映射表」两种组成都测出来，
差别就是 1.7 的收益上限。

只读：只发 SNMP GETBULK / GETNEXT，不 SET，不碰配置。
"""

import asyncio
import json
import pathlib
import statistics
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
from netpulse.checks import L2MAM_DYN_FDB_PORT  # noqa: E402

# 全部来自 resolve_oids.py 对 vendor/mibs 原文的解析；出处写在每行末尾。
L2MAM_FDB = L2MAM_DYN_FDB_PORT                     # L2MAM-MIB:499  hwDynFdbPort
QBRIDGE_FDB = "1.3.6.1.2.1.17.7.1.2.2.1.2"         # Q-BRIDGE-MIB:411 dot1qTpFdbPort
HW_L2_IFINDEX = "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2"   # L2IF-MIB:202 hwL2IfPortIfIndex
HW_L2_PVID = "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.4"       # L2IF-MIB:230 hwL2IfPVID
DOT1Q_PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"          # Q-BRIDGE-MIB:1323 dot1qPvid
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"                 # IF-MIB ifName（设备实测：ifXTable 第 1 列）
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"                  # IF-MIB ifDescr
IF_OPER = "1.3.6.1.2.1.2.2.1.8"                   # IF-MIB ifOperStatus
ARP_MAC = "1.3.6.1.2.1.4.22.1.2"                  # RFC1213-MIB:1285（该文件里就是 RFC2863 的位置）
LLDP_REM = "1.0.8802.1.1.2.1.4.1.1"               # LLDP-MIB 远端表条目
DOT1D_BASEPORT_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"  # BRIDGE-MIB:264 —— V7 写的兜底
DOT1D_TP_FDB_PORT = "1.3.6.1.2.1.17.4.3.1.1.2"    # BRIDGE-MIB:797 起 —— 不用采 MAC，但要确认存不存在

REPEATS = 5
REPEATS_SLOW = 3

# 一轮采集的组成。purpose 决定它算不算进 T_snmp。
ROUND = [
    ("mac",    L2MAM_FDB,     "MAC 地址表（L2MAM 路径）", "slow"),
    ("mac",    QBRIDGE_FDB,   "MAC 地址表（Q-BRIDGE 路径）", "slow"),
    ("arp",    ARP_MAC,       "ARP 的 MAC 列（§4.4）", "fast"),
    ("port",   IF_NAME,       "接口名（§4.3 端口展示）", "fast"),
    ("port",   IF_OPER,       "接口运行状态（§4.3 在线判定）", "fast"),
    ("port",   DOT1Q_PVID,    "端口 PVID（§4.3 接入 VLAN）", "fast"),
    ("port",   HW_L2_PVID,    "端口 PVID（私有列，与上一条互为备份）", "fast"),
    ("lldp",   LLDP_REM,      "LLDP 远端表条目（§九）", "fast"),
    ("map",    HW_L2_IFINDEX, "端口→ifIndex 映射（§4.3 / §九）", "fast"),
]
# 只用来核实 V7 那句兜底与「被跳过」的旧结论，不进 T_snmp。
CHECK_ONLY = [
    ("chk", DOT1D_BASEPORT_IFINDEX, "V7 写的兜底 dot1dBasePortIfIndex", "fast"),
    ("chk", DOT1D_TP_FDB_PORT, "dot1dTpFdbPort（旧结论称整棵子树被跳过）", "fast"),
    ("chk", IF_DESCR, "ifDescr（端口名的备份列）", "fast"),
]

TARGETS = [111, 319, 320, 362, 406, 407]


async def time_once(creds, base, method):
    t0 = time.perf_counter()
    rows, report = await walk_column(creds, _userdata(creds), base,
                                     method=method, timeout=30)
    return len(rows), report, time.perf_counter() - t0


async def measure_column(creds, base, repeats):
    """两种方式各测 repeats 次。

    **只统计走完了的样本。** 走不完的（`completed=False`，即中途超时或设备报错）
    拿出来单列并计数：它们的 `rows` 是残表，拿来算耗时会得到一个偏小的假数，
    拿来比行数会得出「这个方式读得少」的假结论。MAC 表在样本之间本来就会老化，
    所以行数小幅波动是正常的，**要分辨的是「残表」与「老化」，不是把两者都当不一致。**
    """
    res = {}
    for method in ("bulk", "next"):
        secs, rows_seen, crossed, requests = [], set(), 0, 0
        aborted = []
        for _ in range(repeats):
            n, rep, sec = await time_once(creds, base, method)
            if not rep["completed"]:
                aborted.append({"rows": n, "stop": rep["stop_reason"],
                                "error": rep["error"]})
                continue
            secs.append(sec)
            rows_seen.add(n)
            crossed = max(crossed, rep["crossed_mid_walk"])
            requests = max(requests, rep["requests"])
        if not secs:
            res[method] = {"ok": False, "aborted": aborted}
            return res
        res[method] = {
            "ok": True,
            "rows": sorted(rows_seen),
            "min": round(min(secs), 2),
            "median": round(statistics.median(secs), 2),
            "max": round(max(secs), 2),
            "samples": [round(s, 2) for s in secs],
            "crossed_mid_walk": crossed,
            "requests": requests,
            "aborted": aborted,
        }

    b, n_ = res["bulk"], res["next"]
    # 行数差异只在「两边样本数都稳定」时才当成硬伤。
    # 单边只有 1 个样本时，那个数可能正好落在老化窗口的边界上。
    res["rows_agree"] = (b["rows"] == n_["rows"])
    res["rows_stable"] = len(b["rows"]) == 1 and len(n_["rows"]) == 1
    # **GETNEXT 是基准**：它一次只返回一个 varbind，结构上不可能跳行。
    res["best"] = "bulk" if b["median"] <= n_["median"] else "next"
    res["best_median"] = min(b["median"], n_["median"])
    res["next_is_reference"] = True
    return res


async def run_one(sid, model, mac_source, creds):
    print(f"\n=== {sid}  {model}  mac_source={mac_source} ===")
    out = {"model": model, "mac_source": mac_source, "cols": {}, "check": {}}

    for purpose, base, label, speed in ROUND + CHECK_ONLY:
        reps = REPEATS_SLOW if speed == "slow" else REPEATS
        try:
            r = await measure_column(creds, base, reps)
        except Exception as exc:  # noqa: BLE001
            print(f"    {label:<40} 失败 {type(exc).__name__}: {exc}")
            continue
        r["purpose"] = purpose
        r["label"] = label
        r["base"] = base
        r["repeats"] = reps
        (out["cols"] if purpose != "chk" else out["check"])[label] = r

        if not (r["bulk"]["ok"] and r["next"]["ok"]):
            bad = "bulk" if not r["bulk"]["ok"] else "next"
            print(f"    {label:<40} **{bad} 侧全部样本都没走完**"
                  f"（{r[bad].get('aborted')}）——本表不可用，不能进 T_snmp")
            r["usable"] = False
            continue
        r["usable"] = True

        rows_b = "/".join(str(x) for x in r["bulk"]["rows"])
        rows_n = "/".join(str(x) for x in r["next"]["rows"])
        rows_s = rows_b if rows_b == rows_n else f"bulk {rows_b} / next {rows_n}"
        aborted = sum(len(r[m]["aborted"]) for m in ("bulk", "next"))
        mark = ""
        if not r["rows_agree"]:
            mark = ("  ·行数有差（GETNEXT 为基准，MAC 表会老化）"
                    if r["rows_stable"] else "  ⚠ 两侧行数各自都在动")
        if aborted:
            mark += f"  ·{aborted} 次残表已剔除"
        print(f"    {label:<40} {rows_s:<22} "
              f"bulk {r['bulk']['median']:>6.2f}s({r['bulk']['requests']:>3}包) / "
              f"next {r['next']['median']:>6.2f}s({r['next']['requests']:>4}包)"
              f" -> 取 {r['best']:<4} {r['best_median']:>6.2f}s"
              f"  中途跨列 {max(r['bulk']['crossed_mid_walk'], r['next']['crossed_mid_walk'])}{mark}")

    # ---- 1.2 的核心：两种轮次组成的合计 ----
    def total(include_map: bool) -> float:
        s = 0.0
        for label, r in out["cols"].items():
            if not r.get("usable"):
                continue
            if r["purpose"] == "mac":
                # 两条 MAC 路径只走实际那条
                if mac_source == "snmp_l2mam" and "L2MAM" not in label:
                    continue
                if mac_source == "snmp" and "Q-BRIDGE" not in label:
                    continue
                if mac_source == "cli":
                    continue
            if r["purpose"] == "map" and not include_map:
                continue
            if r["purpose"] == "port" and "私有列" in label:
                continue          # 与 dot1qPvid 互为备份，不同时读
            s += r["best_median"]
        return s

    with_map = total(True)
    without_map = total(False)
    out["t_snmp_with_map"] = round(with_map, 2)
    out["t_snmp_without_map"] = round(without_map, 2)
    out["map_saving"] = round(with_map - without_map, 2)
    out["map_share"] = (round((with_map - without_map) / with_map, 3)
                        if with_map else None)
    print(f"    {'一轮合计（含端口映射表）':<40} {with_map:>18.2f}s")
    print(f"    {'一轮合计（不含端口映射表）':<40} {without_map:>18.2f}s"
          f"   映射表占 {with_map - without_map:.2f}s")
    return out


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
        out[str(sid)] = await run_one(sid, model, mac_source, creds)

    print("\n" + "=" * 78)
    print(f"{'设备':<6}{'型号':<22}{'路径':<13}"
          f"{'含映射 s':>10}{'不含映射 s':>12}{'映射占':>9}")
    for sid, r in out.items():
        share = (f"{r['map_share']:.0%}" if r["map_share"] is not None else "—")
        print(f"{sid:<6}{(r['model'] or '—'):<22}{r['mac_source']:<13}"
              f"{r['t_snmp_with_map']:>10.2f}{r['t_snmp_without_map']:>12.2f}{share:>9}")

    (HERE / "t_snmp_timing.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n明细已落 t_snmp_timing.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
