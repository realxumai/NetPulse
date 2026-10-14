"""补测 2612：上一轮它被并发挤掉了，那一行数据不可信，不能进 V7 的统计。

## 背景

`probe_qbridge_and_trees.py`（并发 4，全网 77 台）把 2612 记成
「两棵私有子树都无行」「Q-BRIDGE 落点出错」。`retry_unreachable.py` 随后发现
**2612 用更窄的参数都能通，而且只花 0.1 秒**——所以那个「无行」不是设备事实，
是**并发下的瞬时丢包**。

这正是 AGENTS.md 说的「探针报的数字在归因到设备之前，先查探针」：
**77 台里被挤掉的可能不止一台**，只是另外两台（822、2797）在宽参数下仍然不通，
所以只有 2612 这一处统计错误被显式暴露出来。

## 本脚本做什么

对 2612 单台、**串行**（并发 1，杜绝争抢），跑与全网那轮完全相同的探测项，
把结果覆盖进同一份 JSON 的语义里。同时把 822、2797 标成「当前不可达」——
它们要从 Q-BRIDGE / 私有子树的分母里**排除**，而不是算成「支持 = 否」。

## 判据

- 2612 若补出私有表行数 > 0 → 全网互斥性统计的「两棵都无行」清零，
  改成「74 台可达样本，只 56813 / 只 2011 两种形态」；
- 2612 若确实是 0 行且 Q-BRIDGE 落点在 `…17.7` 内 → 它就是「表存在但空」的又一例，
  与全网模式一致；
- 无论哪种，**822 / 2797 都不进分母**。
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
from netpulse.checks import L2MAM_FDB_PORTS, QBRIDGE_FDB_PORT  # noqa: E402

RECHECK = [2612]
STILL_DOWN = [822, 2797]

DOT1D_TP_FDB = "1.3.6.1.2.1.17.4.3.1.2"
QBRIDGE_TREE = "1.3.6.1.2.1.17.7"
LLDP_REM_PORTID = "1.0.8802.1.1.2.1.4.1.1.4"


async def getnext(creds, oid, timeout=10.0):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    engine = SnmpEngine()
    try:
        t = await UdpTransportTarget.create((creds["ip_address"], 161),
                                            timeout=4, retries=2)
        ei, es, _i, vbs = await asyncio.wait_for(
            next_cmd(engine, _userdata(creds), t, ContextData(),
                     ObjectType(ObjectIdentity(oid))), timeout=timeout)
        if ei or es:
            return {"error": str(ei or es.prettyPrint())}
        return {"next_oid": str(vbs[0][0]) if vbs else None}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        engine.close_dispatcher()


async def walk_rows(creds, base, timeout=30.0):
    try:
        rows, rep = await walk_column(creds, _userdata(creds), base,
                                      method="bulk", timeout=timeout)
        return {"rows": len(rows), "completed": bool(rep["completed"]),
                "stop_reason": rep["stop_reason"]}
    except Exception as exc:  # noqa: BLE001
        return {"rows": None, "completed": False,
                "stop_reason": f"exception:{type(exc).__name__}"}


async def probe_one(creds) -> dict:
    out: dict = {}
    gn = await getnext(creds, QBRIDGE_FDB_PORT)
    nxt = gn.get("next_oid")
    if gn.get("error"):
        out["qbridge_landing"] = {"verdict": "出错", "error": gn["error"]}
    elif nxt and nxt.startswith(QBRIDGE_TREE + "."):
        out["qbridge_landing"] = {"verdict": "子树在、表空", "next_oid": nxt}
    else:
        out["qbridge_landing"] = {"verdict": "子树不在", "next_oid": nxt}

    for label, base in (("mac_private_2011", L2MAM_FDB_PORTS[0]),
                        ("mac_private_56813", L2MAM_FDB_PORTS[1]),
                        ("mac_dot1d", DOT1D_TP_FDB),
                        ("lldp", LLDP_REM_PORTID)):
        out[label] = await walk_rows(creds, base)

    p2011 = out["mac_private_2011"]["rows"] or 0
    p56813 = out["mac_private_56813"]["rows"] or 0
    if p2011 and p56813:
        out["tree_pattern"] = "两棵都有行"
    elif p2011:
        out["tree_pattern"] = "只有 2011"
    elif p56813:
        out["tree_pattern"] = "只有 56813"
    else:
        out["tree_pattern"] = "两棵都无行"
    return out


async def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    cred_map, meta = {}, {}
    with Session(eng) as s:
        for sid in RECHECK + STILL_DOWN:
            sw = s.scalars(select(Switch).where(Switch.id == sid)).one_or_none()
            if sw is None:
                continue
            cred_map[int(sw.id)] = _probe_credentials(keys, sw)
            meta[int(sw.id)] = {"name": sw.name, "model": sw.model,
                                "mac_source": sw.mac_source,
                                "ip": str(sw.ip_address)}

    # 串行：并发 1，杜绝上一轮的争抢
    results = {}
    for sid in RECHECK:
        print(f"[{sid}] {meta[sid]['ip']} 串行补测 …")
        r = await probe_one(cred_map[sid])
        results[str(sid)] = r
        print(f"    Q-BRIDGE 落点: {r['qbridge_landing']}")
        for label in ("mac_private_2011", "mac_private_56813", "mac_dot1d", "lldp"):
            v = r[label]
            done = "completed" if v["completed"] else f"STOP:{v['stop_reason']}"
            print(f"    {label:<20}{str(v['rows']):>6} 行  {done}")
        print(f"    形态: {r['tree_pattern']}")

    for sid in STILL_DOWN:
        results[str(sid)] = {"qbridge_landing": {"verdict": "当前不可达"},
                             "tree_pattern": "当前不可达",
                             "excluded_from_denominator": True}
        print(f"\n[{sid}] {meta[sid]['ip']} 两轮 GET 均超时"
              f"（窄 6.8s / 宽 26.3s）-> 记「当前不可达」，排除出分母")

    # 与全网那轮并排，给出更正后的统计
    prev = json.loads((HERE / "qbridge_landing_fleet.json").read_text(encoding="utf-8"))
    print("\n=== 更正全网统计 ===")
    reach = {k: v for k, v in prev["results"].items()
             if k not in {"822", "2612", "2797"}}
    print(f"  上一轮分母 77 台 -> 可复核分母 {len(reach)} + 本机补测 {len(RECHECK)}"
          f" + 不可达排除 {len(STILL_DOWN)}")

    land, pat = {}, {}
    for k, v in reach.items():
        land.setdefault(v["qbridge_landing"]["verdict"], []).append(int(k))
        pat.setdefault(v["tree_pattern"], []).append(int(k))
    for k, v in results.items():
        if v.get("excluded_from_denominator"):
            continue
        land.setdefault(v["qbridge_landing"]["verdict"], []).append(int(k))
        pat.setdefault(v["tree_pattern"], []).append(int(k))

    print("\n  Q-BRIDGE 落点（更正后）：")
    for kk, ids in sorted(land.items(), key=lambda x: -len(x[1])):
        print(f"    {kk:<16}{len(ids):>3} 台")
    print("  私有子树形态（更正后）：")
    for kk, ids in sorted(pat.items(), key=lambda x: -len(x[1])):
        print(f"    {kk:<16}{len(ids):>3} 台")
    print(f"  不可达（排除）：{sorted(int(x) for x in STILL_DOWN)}")

    (HERE / "recheck_2612.json").write_text(
        json.dumps({"recheck": results, "still_down": STILL_DOWN,
                    "corrected_landing": land, "corrected_pattern": pat,
                    "denominator": len(reach) + len(RECHECK)},
                   ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(f"\n明细已落 {HERE.name}/recheck_2612.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
