"""GETBULK 与 GETNEXT 对同一张表，结果不一致 —— 逐表定性。

现象：dot1qPvid 用 GETNEXT 探到有行（111=321、406=1），用 GETBULK 走却是 0 行；
而 hwdbDynFdbTable 的 GETBULK 正常（111 = 384 行）。

这说明「用 GETBULK 还是 GETNEXT」是**逐表**的，不是全局一个选择。§15.1 要的
`T_snmp` 口径必须按表分别测，否则会拿一张表的最优值冒充全网的采集耗时。

本脚本对每张表分别用两种方式走一遍，报告行数与耗时，差异一目了然。
"""

import asyncio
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
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.checks import L2MAM_DYN_FDB_PORT  # noqa: E402

TABLES = [
    ("dot1qPvid",            "1.3.6.1.2.1.17.7.1.4.5.1.1"),
    ("dot1dBasePortIfIndex", "1.3.6.1.2.1.17.1.1.0"),
    ("hwL2IfPortIfIndex",    "1.3.6.1.4.1.2011.5.25.41.1.1.1.1"),
    ("hwdbDynFdbPort(列4)",   L2MAM_DYN_FDB_PORT),
    ("ipNetToMediaPhysAddr", "1.3.6.1.2.1.4.22.1.2"),
    ("ifDescr",              "1.3.6.1.2.1.2.2.1.2"),
    ("lldpRemTable",         "1.0.8802.1.1.2.1.4.1.1"),
]
CAP = 6000


async def _walk(creds, base, mode):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd, next_cmd,
    )
    engine = SnmpEngine()
    rows = 0
    t0 = time.perf_counter()
    first_oid, first_n = "", 0
    try:
        target = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=4, retries=1)
        cursor = base
        while rows < CAP:
            try:
                if mode == "bulk":
                    ei, es, _i, vbs = await asyncio.wait_for(
                        bulk_cmd(engine, _userdata(creds), target, ContextData(), 0, 64,
                                 ObjectType(ObjectIdentity(cursor)), lexicographicMode=False),
                        timeout=25)
                else:
                    ei, es, _i, vbs = await asyncio.wait_for(
                        next_cmd(engine, _userdata(creds), target, ContextData(),
                                 ObjectType(ObjectIdentity(cursor))), timeout=15)
            except asyncio.TimeoutError:
                break
            if ei or es or not vbs:
                break
            last = str(vbs[-1][0])
            if not last.startswith(base + "."):
                break
            if not first_oid:
                first_oid, first_n = last, len(vbs)
            rows += len(vbs)
            cursor = last
    finally:
        engine.close_dispatcher()
    return rows, time.perf_counter() - t0, first_oid, first_n


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        allrows = s.scalars(select(Switch).where(Switch.is_active == 1)
                            .order_by(Switch.id)).all()
        targets = [(int(x.id), x.model or "—", _probe_credentials(keys, x)) for x in allrows]

    for sid, model, creds in targets[:3] + targets[-1:]:
        print("=" * 104)
        print(f"[{sid}] {model}")
        print(f"{'表':<24}{'GETBULK行':>10}{'耗时s':>8}{'GETNEXT行':>10}{'耗时s':>8}  {'判定'}")
        print("-" * 104)
        for label, oid in TABLES:
            bn, bs, fo, fn = asyncio.run(_walk(creds, oid, "bulk"))
            nn, ns, _, _ = asyncio.run(_walk(creds, oid, "next"))
            if bn == 0 and nn > 0:
                verdict = "**GETBULK 坏了，只能 GETNEXT**"
            elif bn > 0 and nn == 0:
                verdict = "**GETNEXT 坏了**"
            elif bn == 0 and nn == 0:
                verdict = "两张都没有（表不存在或空）"
            else:
                verdict = f"一致，BULK 快 {ns / bs:.1f}×" if bs else "一致"
            print(f"{label:<24}{bn:>10}{bs:>8.2f}{nn:>10}{ns:>8.2f}  {verdict}")
            if bn == 0 and nn > 0 and fo:
                print(f"{'':<24}BULK 首包 OID={fo[:50]} varbind={fn}")
        print()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
