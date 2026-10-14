"""A 类测试计划的前置探查：断连前窗口还在不在，以及 10-13 的两个旧结论要不要改。

## 为什么要先探、再写计划

A 类清单的前提是「除 .27 外其余设备连接将断开」。**这个前提是否已经生效，直接决定
A 类 9 项里有几项还有真机窗口**——如果 21 台现在还可达，那么凡是**纯读**的项
（A1 的 Q-BRIDGE、A6 的 LLDP 多台视角、A8 的 v3 路径）都可以在断连前补；
如果已经断了，就只能走仿真与「未验证分支」的记录。**这不能靠印象，要实测。**

## 顺带要查的一件事：320 的 `mac_source` 可能已经变了

`t_snmp_fleet.json`（10-13）里 320 是 `cli`，且「端口映射（私有）」= **0 行**；
而 10-14 早上的库快照里 **77 台全是 `snmp_l2mam`**。V7 §15.1 还写着
「V200R021 那台两条 SNMP 路径都没有」。

这两句现在互相矛盾，而 B 类已经查明**私有 MIB 分两棵子树**（2011 / 56813）。
**最可能的解释是 10-13 只测了 2011 那棵**，于是把「子树不在」误读成「没有私有表」，
判成 `cli`；10-14 的批量重探两棵都试，判成 `snmp_l2mam` 就对了。

按 AGENTS.md「探针报的数字在归因到设备之前，先查探针」，本脚本**两棵树都 walk**，
把结果摆在同一张表上，让这个矛盾自己说话。**在查清之前，不要拿 §15.1 那句话当定论。**

## 只读

每台只发 GET 标量 + 几次 GETBULK walk，不下发任何配置命令。并发压到 4，
避免把这批设备同时打满——它们是生产网设备，不是测试台。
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

# 只探这些。320 与 362 是「私有列 0 行」的旧结论所在，重点复核；
# 其余四台是 §4.3.4 六台表里有行数的代表。
TARGETS = [320, 362, 111, 319, 406, 407]

DOT1D_TP_FDB = "1.3.6.1.2.1.17.4.3.1.2"          # BRIDGE 兜底 MAC 列
DOT1D_MAP = "1.3.6.1.2.1.17.1.4.1.2"             # dot1dBasePortIfIndex
LLDP_REM_PORTID = "1.0.8802.1.1.2.1.4.1.1.4"     # 行数即邻居数，推导见 §十二
SYSDESCR = "1.3.6.1.2.1.1.1.0"
SYSOBJECTID = "1.3.6.1.2.1.1.2.0"

CONCURRENCY = 4
PER_WALK_TIMEOUT = 25.0


async def get_scalars(creds, oids, timeout=8.0):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, get_cmd,
    )
    engine = SnmpEngine()
    try:
        t = await UdpTransportTarget.create((creds["ip_address"], 161),
                                            timeout=3, retries=1)
        ei, es, _i, vbs = await asyncio.wait_for(
            get_cmd(engine, _userdata(creds), t, ContextData(),
                    *[ObjectType(ObjectIdentity(o)) for o in oids]),
            timeout=timeout)
        if ei or es:
            return {"error": str(ei or es.prettyPrint())}
        return {str(o): str(v) for o, v in vbs}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        engine.close_dispatcher()


async def walk_rows(creds, base, timeout=PER_WALK_TIMEOUT):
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
    sc = await get_scalars(creds, [SYSDESCR, SYSOBJECTID])
    if "error" in sc:
        return {"reachable": False, "error": sc["error"]}
    out["reachable"] = True
    out["sys_object_id"] = sc.get(SYSOBJECTID)
    tail = (sc.get(SYSOBJECTID) or "").split("1.3.6.1.4.1.")[-1]
    out["enterprise_id"] = tail.split(".")[0] if tail else None
    out["sysdescr"] = (sc.get(SYSDESCR) or "").replace("\r\n", " ").strip()[:90]

    # 两棵树的 MAC 列都 walk —— 这是本次探查的核心
    out["mac_qbridge"] = await walk_rows(creds, QBRIDGE_FDB_PORT)
    out["mac_private_2011"] = await walk_rows(creds, L2MAM_FDB_PORTS[0])
    out["mac_private_56813"] = await walk_rows(creds, L2MAM_FDB_PORTS[1])
    out["mac_dot1d"] = await walk_rows(creds, DOT1D_TP_FDB)
    out["map_dot1d"] = await walk_rows(creds, DOT1D_MAP)
    out["lldp"] = await walk_rows(creds, LLDP_REM_PORTID)
    return out


async def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    cred_map: dict[int, dict] = {}
    meta: dict[int, dict] = {}
    with Session(eng) as s:
        for sid in TARGETS:
            sw = s.scalars(select(Switch).where(Switch.id == sid)).one_or_none()
            if sw is None:
                continue
            cred_map[int(sw.id)] = _probe_credentials(keys, sw)
            meta[int(sw.id)] = {"name": sw.name, "model": sw.model,
                                "db_mac_source": sw.mac_source,
                                "db_firmware": sw.firmware_version,
                                "ip_last_octet": str(sw.ip_address).rsplit(".", 1)[-1]}

    sem = asyncio.Semaphore(CONCURRENCY)
    t0 = time.perf_counter()

    async def run(sid):
        async with sem:
            return sid, await probe_one(cred_map[sid])

    results = dict(await asyncio.gather(*[run(s) for s in TARGETS]))
    wall = time.perf_counter() - t0

    print(f"探查 {len(results)} 台，并发 {CONCURRENCY}，墙钟 {wall:.1f}s\n")
    hdr = ("id", "型号", "库内来源", "可达", "企业号", "Q-BR", "私2011", "私56813",
           "dot1d", "映射", "LLDP")
    print(f"{hdr[0]:<6}{hdr[1]:<20}{hdr[2]:<13}{hdr[3]:<5}{hdr[4]:<8}"
          f"{hdr[5]:>7}{hdr[6]:>8}{hdr[7]:>9}{hdr[8]:>8}{hdr[9]:>7}{hdr[10]:>7}")
    print("-" * 96)

    def cell(v):
        if v is None:
            return "-"
        if not v.get("completed"):
            return "x"
        return str(v["rows"])

    for sid in TARGETS:
        r = results.get(sid)
        m = meta.get(sid, {})
        if not r or not r.get("reachable"):
            print(f"{sid:<6}{m.get('model','?'):<20}{m.get('db_mac_source','?'):<13}"
                  f"{'否':<5}  -> {(r or {}).get('error','无记录')[:60]}")
            continue
        print(f"{sid:<6}{m.get('model',''):<20}{m.get('db_mac_source',''):<13}"
              f"{'是':<5}{str(r['enterprise_id']):<8}"
              f"{cell(r['mac_qbridge']):>7}{cell(r['mac_private_2011']):>8}"
              f"{cell(r['mac_private_56813']):>9}{cell(r['mac_dot1d']):>8}"
              f"{cell(r['map_dot1d']):>7}{cell(r['lldp']):>7}")

    print("\n逐台明细：")
    for sid in TARGETS:
        r = results.get(sid, {})
        m = meta.get(sid, {})
        print(f"\n  [{sid}] {m.get('name')}  {m.get('model')}  "
              f"库内 mac_source={m.get('db_mac_source')}")
        if not r.get("reachable"):
            print(f"      不可达：{r.get('error')}")
            continue
        print(f"      sysObjectID={r['sys_object_id']}  企业号={r['enterprise_id']}")
        print(f"      {r['sysdescr'][:80]}")
        for label, k in (("Q-BRIDGE", "mac_qbridge"), ("私有 2011", "mac_private_2011"),
                         ("私有 56813", "mac_private_56813"), ("BRIDGE 兜底", "mac_dot1d"),
                         ("映射(dot1d)", "map_dot1d"), ("LLDP 邻居", "lldp")):
            v = r[k]
            done = "✅" if v["completed"] else f"❌{v['stop_reason']}"
            print(f"      {label:<12}{str(v['rows']):>6} 行  {done}")

    HERE.mkdir(parents=True, exist_ok=True)
    (HERE / "reachability.json").write_text(
        json.dumps({"targets": TARGETS, "concurrency": CONCURRENCY,
                    "wall_seconds": round(wall, 2), "meta": meta,
                    "results": results}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(f"\n明细已落 {HERE.name}/reachability.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
