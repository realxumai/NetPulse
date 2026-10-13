"""GETBULK 实测：8 台在册设备的 FDB 规模与耗时。

一份数据同时回答三个问题：
  1. §15.1 的 `T_snmp` 到底是多少（之前只有链式 GETNEXT 的 7.4 秒，不能当设计值）
  2. 哪台设备的 FDB 够大，能提供「超过 5000 条」这条验收项的样本
  3. 有没有哪台是空表——「空表」也是 §15.1 明写要验的一项

只读：只发 SNMP GETBULK，不做任何 SET，不碰设备配置。
用产品自己的凭证与 MAC 采集路径判定（snmp_l2mam / cli 走哪张表），
不自己另选表，免得测出来的数跟产品实际走的路径对不上。
"""

import asyncio
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import SYSDESCR, parse_sysdescr, _userdata, _get_scalar  # noqa: E402
from netpulse.checks import L2MAM_DYN_FDB_PORT  # noqa: E402

QBRIDGE = "1.3.6.1.2.1.17.5.1.4.1.2"
# LLDP 远端表，第一版只验 SNMP 这一路（§15.5）
LLDP_REM = "1.0.8802.1.1.2.1.4.1.1.9"

BULK_MAX = 64
# 数到这么多就够判断量级了，不必走完；真正的 T_snmp 由 full_walk 那一步给出
COUNT_CAP = 6000


async def count_rows(creds: dict, base: str, cap: int = COUNT_CAP):
    """GETBULK 走到底，返回 (行数, 墙钟秒)。走到 cap 就停。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd,
    )

    engine = SnmpEngine()
    rows = 0
    t0 = time.perf_counter()
    try:
        target = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=4, retries=1)
        ctx = ContextData()
        creds_data = _userdata(creds)
        cursor = base
        while rows < cap:
            try:
                err_i, err_s, _i, varbinds = await asyncio.wait_for(
                    bulk_cmd(engine, creds_data, target, ctx,
                             0, BULK_MAX,
                             ObjectType(ObjectIdentity(cursor)),
                             lexicographicMode=False), timeout=20)
            except asyncio.TimeoutError:
                break
            if err_i or err_s or not varbinds:
                break
            last = str(varbinds[-1][0])
            # 越出子树说明到头了
            if not last.startswith(base + "."):
                break
            rows += len(varbinds)
            cursor = last
    finally:
        engine.close_dispatcher()
    return rows, time.perf_counter() - t0


async def probe_one(creds: dict, base: str):
    sd = await _get_scalar(creds, SYSDESCR)
    model, firmware = parse_sysdescr(sd or "")
    rows, secs = await count_rows(creds, base)
    lldp, lldp_secs = await count_rows(creds, LLDP_REM, cap=3000)
    return model, firmware, rows, secs, lldp, lldp_secs


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())

    with Session(eng) as s:
        rows = s.scalars(select(Switch).where(Switch.is_active == 1)
                          .order_by(Switch.id)).all()
        targets = [(int(x.id), x.name, x.model, x.mac_source, _probe_credentials(keys, x))
                   for x in rows]

    print(f"GETBULK(max_repetitions={BULK_MAX}) 实测，行数上限 {COUNT_CAP}\n")
    print(f"{'id':<5}{'型号':<20}{'固件':<20}{'路径':<13}{'FDB行':>7}{'耗时s':>8}{'LLDP邻居':>9}{'LLDP s':>8}")
    print("-" * 96)

    out = []
    for sid, name, model, mac_source, creds in targets:
        base = QBRIDGE if mac_source == "snmp" else L2MAM_DYN_FDB_PORT
        m, fw, n, secs, ln, lsecs = asyncio.run(probe_one(creds, base))
        out.append({"id": sid, "name": name, "model": m or model, "firmware": fw,
                    "mac_source": mac_source, "base": base, "fdb_rows": n,
                    "fdb_sec": round(secs, 2), "lldp": ln, "lldp_sec": round(lsecs, 2)})
        print(f"{sid:<5}{(m or model or '—'):<20}{(fw or '—'):<20}{mac_source:<13}"
              f"{n:>7}{secs:>8.2f}{ln:>9}{lsecs:>8.2f}")

    (ROOT / "test" / "2026-10-12-device-verify" / "getbulk_timing.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    print()
    rows_n = [x["fdb_rows"] for x in out]
    secs_n = [x["fdb_sec"] for x in out]
    print(f"FDB 行数：最小 {min(rows_n)}，最大 {max(rows_n)}，中位 {sorted(rows_n)[len(rows_n)//2]}")
    print(f"耗时：最小 {min(secs_n):.2f}s，最大 {max(secs_n):.2f}s")
    print(f"空表设备：{[x['id'] for x in out if x['fdb_rows'] == 0] or '无'}")
    print(f"超过 5000 条的设备：{[x['id'] for x in out if x['fdb_rows'] > 5000] or '无'}")
    print(f"有 LLDP 邻居的设备：{[x['id'] for x in out if x['lldp'] > 0] or '无（第一版记成功空表）'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
