"""LLDP 到底是真的没有邻居，还是我从 lldpRemSysName(.9) 起 walk 漏掉了。

sysName 为空的邻居不会出现在 .9 的列里——而 §15.5 恰好要覆盖
「sysName 不匹配场景」。所以这个锚点本身就选错了。
改成从 lldpRemTable 整表起走，按索引去重计数。
"""

import asyncio
import json
import pathlib
import sys

ROOT = pathlib.Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402

LLDP_REMTABLE = "1.0.8802.1.1.2.1.4.1.1"   # lldpRemTable 整表
LLDP_SYSNAME = "1.0.8802.1.1.2.1.4.1.1.9"   # 只看 sysName（原来的锚点）
LLDP_PORTID = "1.0.8802.1.1.2.1.4.1.1.7"    # lldpRemPortId
LLDP_CHASSIS = "1.0.8802.1.1.2.1.4.1.1.5"   # lldpRemChassisId
LLDP_PORTDESC = "1.0.8802.1.1.2.1.4.1.1.8"  # lldpRemPortDesc


async def walk(creds, base, cap=4000):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd,
    )
    engine = SnmpEngine()
    got = []
    try:
        target = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=4, retries=1)
        cursor = base
        while len(got) < cap:
            try:
                ei, es, _i, vbs = await asyncio.wait_for(
                    bulk_cmd(engine, _userdata(creds), target, ContextData(), 0, 64,
                             ObjectType(ObjectIdentity(cursor)), lexicographicMode=False),
                    timeout=20)
            except asyncio.TimeoutError:
                break
            if ei or es or not vbs:
                break
            last = str(vbs[-1][0])
            if not last.startswith(base + "."):
                break
            got.extend((str(o), str(v)) for o, v in vbs)
            cursor = last
    finally:
        engine.close_dispatcher()
    return got


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        targets = [(int(x.id), x.name, x.model, _probe_credentials(keys, x))
                   for x in s.scalars(select(Switch).where(Switch.is_active == 1)
                                      .order_by(Switch.id)).all()]

    async def one(sid, name, model, creds):
        full = await walk(creds, LLDP_REMTABLE)
        # 索引 = lldpRemTimeMark.lldpRemLocalIndex.lldpRemIndex
        idx = {}
        for oid, val in full:
            tail = oid[len(LLDP_REMTABLE) + 1:].split(".")
            if len(tail) >= 3:
                key = ".".join(tail[-2:])
                idx.setdefault(key, {})[tail[-3]] = val
        by_col = {}
        for oid, val in full:
            tail = oid[len(LLDP_REMTABLE) + 1:].split(".")
            by_col.setdefault(tail[0], []).append(val)
        return {
            "id": sid, "name": name, "model": model,
            "rem_entries": len(idx),
            "col_5_chassis": len(by_col.get("5", [])),
            "col_7_portid": len(by_col.get("7", [])),
            "col_8_portdesc": len(by_col.get("8", [])),
            "col_9_sysname": len(by_col.get("9", [])),
            "sysnames": [v for v in by_col.get("9", [])][:6],
            "chassis": [v for v in by_col.get("5", [])][:6],
        }

    print(f"{'id':<5}{'型号':<20}{'整表邻居':>9}{'chassis':>9}{'portId':>8}{'portDesc':>10}{'sysName':>9}")
    print("-" * 76)
    results = []
    for sid, name, model, creds in targets:
        r = asyncio.run(one(sid, name, model, creds))
        results.append(r)
        print(f"{sid:<5}{(model or '—'):<20}{r['rem_entries']:>9}{r['col_5_chassis']:>9}"
              f"{r['col_7_portid']:>8}{r['col_8_portdesc']:>10}{r['col_9_sysname']:>9}")
        if r["rem_entries"]:
            print(f"      chassis={r['chassis']}")
            print(f"      sysName={r['sysnames']}")

    (ROOT / "test" / "2026-10-12-device-verify" / "lldp_probe.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

    total = sum(r["rem_entries"] for r in results)
    print()
    print(f"全网 LLDP 邻居合计 {total} 条")
    print("对比：按 sysName(.9) 起 walk 得到的行数 ——",
          {r["id"]: r["col_9_sysname"] for r in results})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
