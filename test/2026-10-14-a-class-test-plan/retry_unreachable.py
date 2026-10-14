"""复验上一轮 3 台超时的设备：先查探针，再查设备。

## 为什么必须做这一步

`probe_qbridge_and_trees.py` 全网 77 台时，822 / 2612 / 2797 三台报
`No SNMP response received before timeout`，于是那一轮把它们记成
「两棵私有子树都无行」「Q-BRIDGE 落点出错」。

**但那一轮的超时参数是 `timeout=3, retries=1`**，也就是每台最多等 6 秒就放弃。
而 §4.3.3 已经确立：**walk 中途超时拿到的是残表**，残表与「表就这么小」在返回值上
长得一模一样。同一条纪律对 GET 同样成立——**一次超时回答不了「这台在不在」**。

按 AGENTS.md「探针报的数字在归因到设备之前，先查探针」，本脚本用更宽的
`timeout=8, retries=2`（每台最多 24 秒）重试，并把两轮结果并排放。

## 三种结局各自的含义

- **重试通了**：上一轮是**探针太急**，不是设备不可达。那么「两棵都无行 3 台」这个
  统计要改写，全网私有子树的互斥性统计也要跟着改；
- **重试仍不通，但 ICMP 通**：设备在线、SNMP 服务有问题，是设备侧事实；
- **两轮都不通**：才允许记为「当前不可达」，并且**不能写成「设备不支持」**——
  不可达与不支持是两回事，样本要单独排除，不能并进分母。

只读。三台分别试，不做 walk，只 GET 标量——先回答「在不在」，别一上来就 walk。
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

UNREACHABLE = [822, 2612, 2797]

SYSDESCR = "1.3.6.1.2.1.1.1.0"
SYSUPTIME = "1.3.6.1.2.1.1.3.0"

# 上一轮的参数，用来并排对照
LAZY = dict(timeout=3, retries=1)
WIDE = dict(timeout=8, retries=2)


async def get_scalars(creds, oids, timeout, retries, wait):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, get_cmd,
    )
    engine = SnmpEngine()
    try:
        t = await UdpTransportTarget.create((creds["ip_address"], 161),
                                            timeout=timeout, retries=retries)
        ei, es, _i, vbs = await asyncio.wait_for(
            get_cmd(engine, _userdata(creds), t, ContextData(),
                    *[ObjectType(ObjectIdentity(o)) for o in oids]),
            timeout=wait)
        if ei or es:
            return {"ok": False, "error": str(ei or es.prettyPrint())}
        return {"ok": True,
                "values": {str(o): str(v) for o, v in vbs}}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        engine.close_dispatcher()


async def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())

    cred_map, meta = {}, {}
    with Session(eng) as s:
        for sid in UNREACHABLE:
            sw = s.scalars(select(Switch).where(Switch.id == sid)).one_or_none()
            if sw is None:
                continue
            cred_map[int(sw.id)] = _probe_credentials(keys, sw)
            meta[int(sw.id)] = {"name": sw.name, "model": sw.model,
                                "mac_source": sw.mac_source,
                                "profile": sw.snmp_profile_id,
                                "ip": str(sw.ip_address)}

    report = {}
    for sid, creds in cred_map.items():
        m = meta[sid]
        print(f"\n[{sid}] {m['ip']}  {m['name']}  档案 {m['profile']}")

        # 第一轮：照抄上一轮的窄参数，确认能复现
        t0 = time.perf_counter()
        lazy = await get_scalars(creds, [SYSDESCR, SYSUPTIME],
                                 **LAZY, wait=LAZY["timeout"] * (LAZY["retries"] + 1) + 4)
        dl = time.perf_counter() - t0

        # 第二轮：放宽
        t1 = time.perf_counter()
        wide = await get_scalars(creds, [SYSDESCR, SYSUPTIME],
                                 **WIDE, wait=WIDE["timeout"] * (WIDE["retries"] + 1) + 6)
        dw = time.perf_counter() - t1

        print(f"    窄参数(timeout=3,retries=1): "
              f"{'✅ ' + str(lazy.get('values', {}).get(SYSDESCR, ''))[:50] if lazy['ok'] else '❌ ' + lazy['error'][:60]}"
              f"   [{dl:.1f}s]")
        print(f"    宽参数(timeout=8,retries=2): "
              f"{'✅ ' + str(wide.get('values', {}).get(SYSDESCR, ''))[:50] if wide['ok'] else '❌ ' + wide['error'][:60]}"
              f"   [{dw:.1f}s]")

        if wide["ok"]:
            up = wide["values"].get(SYSUPTIME, "")
            print(f"    sysUpTime={up}  ->  **设备在线，上一轮是探针太急**")
        elif lazy["ok"]:
            print(f"    -> 窄参数能通、宽参数不通（异常，需再查）")
        else:
            print(f"    -> 两轮都不通；按纪律只能记「当前不可达」，"
                  f"**不得写成「设备不支持该表」**")

        report[str(sid)] = {"meta": m, "lazy": lazy, "wide": wide,
                            "lazy_seconds": round(dl, 2),
                            "wide_seconds": round(dw, 2)}

    ok = [s for s, r in report.items() if r["wide"]["ok"]]
    print(f"\n宽参数下通的：{len(ok)} / {len(report)} 台  {sorted(ok)}")

    # 与上一轮的统计对照
    prev = json.loads((HERE / "qbridge_landing_fleet.json").read_text(encoding="utf-8"))
    print("\n对上一轮统计的影响：")
    print(f"  上一轮「两棵私有子树都无行」= {prev['tree_distribution'].get('两棵都无行', [])}")
    print(f"  上一轮「Q-BRIDGE 落点出错」  = {prev['landing_distribution'].get('出错', [])}")
    print(f"  本轮宽参数恢复的            = {sorted(ok)}")

    (HERE / "retry_unreachable.json").write_text(
        json.dumps({"lazy": LAZY, "wide": WIDE, "report": report,
                    "recovered": sorted(ok)},
                   ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(f"\n明细已落 {HERE.name}/retry_unreachable.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
