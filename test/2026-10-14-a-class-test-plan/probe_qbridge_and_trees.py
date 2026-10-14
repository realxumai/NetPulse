"""补两件事：① 6 台的 Q-BRIDGE 0 行到底是「子树不存在」还是「表存在但空」；
② 两棵私有子树在**更多**设备上的分布，确认「互斥」是不是通则。

## ① 为什么要判落点

B4 在 .27 上查明：Q-BRIDGE `dot1qTpFdbPort` 走完 0 行，但 GETNEXT 落点仍在 `…17.7` 内，
即**子树实装、表存在但空**。§4.3.3 因此立了「`completed=True, rows=0` 回答不了表在不在」这条约束。

那 6 台的 0 行属于哪一种，直接决定 A1 这条缺口的**性质**：

- 若 6 台都是「**表存在但空**」，说明这批设备**实装了 Q-BRIDGE 但 FDB 表不收敛**——
  取数阶梯第①级在该批次上永远进不去，但不是「MIB 缺失」，而是「实装了没数据」。
- 若 6 台都是「**子树不存在**」，则第①级是 MIB 覆盖问题，与 .27 那台性质不同。
- 若**混合**，则必须按设备区分，`mac_source` 探测的前缀匹配判据要能同时处理两种。

**只有落点能分。** walk 的行数分不出来——这正是 §4.3.3 刚写的那条。

## ② 两棵树的互斥性

`_any_l2mam_fdb` 的注释明说「实测两棵树在设备上互斥，但那是两点拟合、不是规律」。
上一次探查在 6 台 + .27 上成立（每台只有一棵有行）。**这次扩到 21 台全网**，
看它是不是通则。若通则成立，`mac_source` 探测「两棵都试」的顺序就无所谓；
若不成立（出现两棵都有行、或都无行但 dot1d 有行的设备），那就是新的分叉条件。

只读。并发 4，不打满生产网。
"""

import asyncio
import json
import pathlib
import sys
import time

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

DOT1D_TP_FDB = "1.3.6.1.2.1.17.4.3.1.2"
QBRIDGE_TREE = "1.3.6.1.2.1.17.7"          # Q-BRIDGE 子树根，判落点用
CONCURRENCY = 4


async def getnext(creds, oid, timeout=8.0):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    engine = SnmpEngine()
    try:
        t = await UdpTransportTarget.create((creds["ip_address"], 161),
                                            timeout=3, retries=1)
        ei, es, _i, vbs = await asyncio.wait_for(
            next_cmd(engine, _userdata(creds), t, ContextData(),
                     ObjectType(ObjectIdentity(oid))), timeout=timeout)
        if ei or es:
            return {"error": str(ei or es.prettyPrint())}
        return {"next_oid": str(vbs[0][0]) if vbs else None,
                "value": str(vbs[0][1]) if vbs else None}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        engine.close_dispatcher()


async def walk_rows(creds, base, timeout=25.0):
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

    # ① Q-BRIDGE 落点
    gn = await getnext(creds, QBRIDGE_FDB_PORT)
    nxt = gn.get("next_oid")
    if gn.get("error"):
        out["qbridge_landing"] = {"verdict": "出错", "error": gn["error"]}
    elif nxt and nxt.startswith(QBRIDGE_TREE + "."):
        out["qbridge_landing"] = {"verdict": "子树在、表空", "next_oid": nxt}
    else:
        out["qbridge_landing"] = {"verdict": "子树不在", "next_oid": nxt}

    # ② 两棵私有子树 + BRIDGE 兜底
    for label, base in (("mac_private_2011", L2MAM_FDB_PORTS[0]),
                        ("mac_private_56813", L2MAM_FDB_PORTS[1]),
                        ("mac_dot1d", DOT1D_TP_FDB)):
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
        # 不加 `WHERE ... IS TRUE`：达梦方言对该写法报语法分析出错（实测 -2007）。
        # 全量取出后在 Python 侧筛，查询语句保持各方言都能跑的形式。
        rows = s.scalars(select(Switch).order_by(Switch.id)).all()
        for sw in rows:
            if not sw.is_active:
                continue
            cred_map[int(sw.id)] = _probe_credentials(keys, sw)
            meta[int(sw.id)] = {"name": sw.name, "model": sw.model,
                                "db_mac_source": sw.mac_source,
                                "ip_last_octet": str(sw.ip_address).rsplit(".", 1)[-1]}

    print(f"在册 active 台数 = {len(cred_map)}\n")
    sem = asyncio.Semaphore(CONCURRENCY)
    t0 = time.perf_counter()

    async def run(sid):
        async with sem:
            return sid, await probe_one(cred_map[sid])

    results = dict(await asyncio.gather(*[run(s) for s in cred_map]))
    wall = time.perf_counter() - t0

    land: dict[str, list[int]] = {}
    pat: dict[str, list[int]] = {}
    for sid, r in results.items():
        land.setdefault(r["qbridge_landing"]["verdict"], []).append(sid)
        pat.setdefault(r["tree_pattern"], []).append(sid)

    print(f"并发 {CONCURRENCY}，墙钟 {wall:.1f}s\n")

    print("① Q-BRIDGE 那 0 行的落点分布：")
    for k, ids in sorted(land.items(), key=lambda x: -len(x[1])):
        print(f"   {k:<14}{len(ids):>3} 台   {sorted(ids)}")

    print("\n② 两棵私有子树的分布形态：")
    for k, ids in sorted(pat.items(), key=lambda x: -len(x[1])):
        print(f"   {k:<14}{len(ids):>3} 台   {sorted(ids)}")

    # 逐台明细表
    print("\n逐台：")
    print(f"{'id':<7}{'型号':<22}{'库内':<14}{'Q-BRIDGE':<14}"
          f"{'2011':>6}{'56813':>8}{'dot1d':>7}")
    print("-" * 78)
    for sid in sorted(results):
        r, m = results[sid], meta[sid]
        v = r["qbridge_landing"]["verdict"]
        print(f"{sid:<7}{str(m['model'])[:20]:<22}{m['db_mac_source']:<14}{v:<14}"
              f"{str(r['mac_private_2011']['rows']):>6}"
              f"{str(r['mac_private_56813']['rows']):>8}"
              f"{str(r['mac_dot1d']['rows']):>7}")

    # BRIDGE 兜底列的覆盖面 —— 直接关系取数阶梯第③级的实用性
    with_d1 = [s for s in results if (results[s]["mac_dot1d"]["rows"] or 0) > 0]
    print(f"\n③ BRIDGE 兜底列 `dot1dTpFdbPort` 有行的：{len(with_d1)} / {len(results)} 台")

    HERE.mkdir(parents=True, exist_ok=True)
    (HERE / "qbridge_landing_fleet.json").write_text(
        json.dumps({"concurrency": CONCURRENCY, "wall_seconds": round(wall, 2),
                    "meta": meta, "results": results,
                    "landing_distribution": land, "tree_distribution": pat,
                    "dot1d_with_rows": with_d1}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(f"\n明细已落 {HERE.name}/qbridge_landing_fleet.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
