"""核对 dot1dBasePortIfIndex 的 OID —— V7 记的相对路径拼出来不是有效位置。

V7 §4.3.1 与 §十五两处都写「`dot1dBasePortTable`（`.1.4.1.1`）」，
拼成绝对 OID 是 1.3.6.1.2.1.17.1.4.1.1。但 BRIDGE-MIB 里
  dot1dBase     = .17.1
  dot1dBasePort = .17.1.1        <- 端口表在这一层
  dot1dTp       = .17.1.4        <- .1.4.1 是 LearnedEntryDiscards，.1.4.2 是 AgingTime，.1.4.3 是 FdbTable
所以 .17.1.4.1.1 指向一个标量，压根不会有行。

本脚本按 MIB 结构枚举 .17.1 下真实存在的对象，并对比「错误 OID」与「正确 OID」。
"""

import asyncio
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

CANDIDATES = [
    ("V7 记的 .1.4.1.1（疑似错）", "1.3.6.1.2.1.17.1.4.1.1"),
    ("dot1dBasePortEntry .1.1",  "1.3.6.1.2.1.17.1.1.1"),
    ("dot1dBasePortIfIndex .1.1.1", "1.3.6.1.2.1.17.1.1.1.1"),
    ("dot1dBasePortIfIndex .1.1.1（表根下枚举）", "1.3.6.1.2.1.17.1.1"),
]


async def walk(creds, base, cap=400):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    engine = SnmpEngine()
    got = []
    try:
        target = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=4, retries=1)
        cursor = base
        while len(got) < cap:
            try:
                ei, es, _i, vbs = await asyncio.wait_for(
                    next_cmd(engine, _userdata(creds), target, ContextData(),
                             ObjectType(ObjectIdentity(cursor))), timeout=10)
            except asyncio.TimeoutError:
                break
            if ei or es or not vbs:
                break
            o = str(vbs[0][0])
            if not o.startswith(base + "."):
                break
            got.append((o, str(vbs[0][1])))
            cursor = o
    finally:
        engine.close_dispatcher()
    return got


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        targets = [(int(x.id), x.model or "—", _probe_credentials(keys, x))
                   for x in s.scalars(select(Switch).where(Switch.is_active == 1)
                                      .order_by(Switch.id)).all()]

    for sid, model, creds in targets[:2] + targets[-1:]:
        print(f"[{sid}] {model}")
        for label, oid in CANDIDATES:
            res = asyncio.run(walk(creds, oid))
            first = f"{res[0][0]} = {res[0][1][:20]}" if res else "(无行)"
            print(f"   {label:<38} {len(res):>4} 行   {first[:60]}")
        print()

    print("结论依据 BRIDGE-MIB 的对象层级：")
    print("   dot1dBase        .17.1")
    print("   dot1dBasePort    .17.1.1     <- 端口表在这一层，条目是 dot1dBasePortEntry .17.1.1.1")
    print("   dot1dBasePortIfIndex  .17.1.1.1.1")
    print("   dot1dTp          .17.1.4")
    print("       dot1dTpLearnedEntryDiscards .17.1.4.1")
    print("       dot1dTpAgingTime            .17.1.4.2")
    print("       dot1dTpFdbTable             .17.1.4.3   <- MAC 表在标准 BRIDGE-MIB 下是它")
    print("   所以 V7 写的 '.1.4.1.1' 落在 LearnedEntryDiscards 之下，标量，不会有行。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
