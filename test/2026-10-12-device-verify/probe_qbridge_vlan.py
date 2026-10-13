"""dot1qPvid 全 8 台 0 行——是设备没实现，还是我的 OID / 视图不对。

§4.4 判定「接入 VLAN」靠 dot1qPvid，§15.7 的 ARP VLAN context 也靠它。
这条要是拿不到数据，§4.4 与 §15.7 都没有地基，所以必须查清楚而不是记成「0 行」。

手段：先 GETNEXT 精确探边界，再顺着 `.17.7` 整棵子树数一遍，看看停在哪个 OID 上。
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

PROBES = [
    ("dot1qPvid 表根",        "1.3.6.1.2.1.17.7.1.4.5.1"),
    ("dot1qPvid 叶子",        "1.3.6.1.2.1.17.7.1.4.5.1.1"),
    ("dot1qPortVlanTable 根", "1.3.6.1.2.1.17.7.1.4.5"),
    ("dot1qVlanStaticName",   "1.3.6.1.2.1.17.7.1.4.3.1.1.1"),
    ("dot1dBasePortIfIndex",  "1.3.6.1.2.1.17.1.1.0"),
    ("dot1dTpFdbPort(标准)",   "1.3.6.1.2.1.17.4.3.2.1.2"),
    ("dot1qTpFdbPort(标准)",   "1.3.6.1.2.1.17.5.1.4.1.2"),
    ("hwL2IfPortIfIndex",     "1.3.6.1.4.1.2011.5.25.41.1.1.1.1"),
    ("ifType",                "1.3.6.1.2.1.2.2.1.2"),
    ("dot1qVlanCurrentEgressPorts", "1.3.6.1.2.1.17.7.1.4.2.1.4"),
]


async def getnext(creds, oid, n=3):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    engine = SnmpEngine()
    out = []
    try:
        target = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=4, retries=1)
        cursor = oid
        for _ in range(n):
            try:
                ei, es, _i, vbs = await asyncio.wait_for(
                    next_cmd(engine, _userdata(creds), target, ContextData(),
                             ObjectType(ObjectIdentity(cursor))), timeout=10)
            except asyncio.TimeoutError:
                out.append("(超时)")
                break
            if ei or es:
                out.append(f"({ei or es.prettyPrint()})")
                break
            if not vbs:
                break
            o, v = str(vbs[0][0]), str(vbs[0][1])
            out.append(f"{o} = {v[:36]}")
            cursor = o
    finally:
        engine.close_dispatcher()
    return out


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        targets = [(int(x.id), x.model or "—", _probe_credentials(keys, x))
                   for x in s.scalars(select(Switch).where(Switch.is_active == 1)
                                      .order_by(Switch.id)).all()]

    # 只挑 111（V200R010，之前验证过 .17 子树可读）与 406（汇聚，ARP 512 条）
    targets = [t for t in targets if t[0] in (111, 406)]

    for sid, model, creds in targets:
        print("=" * 100)
        print(f"[{sid}] {model}")
        print("=" * 100)
        for label, oid in PROBES:
            res = asyncio.run(getnext(creds, oid, 2))
            hit = res[0] if res else "(无)"
            same = hit.startswith(oid + ".")
            mark = "有行" if same else "→ 跳过 / 空"
            print(f"  {label:<28} {mark:<12} {hit[:64]}")
        print()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
