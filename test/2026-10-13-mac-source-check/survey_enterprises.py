"""盘点「以后新设备登记还可能踩的坑」。

不写「不会出问题了」这种话——**没人能保证新厂商、新固件、新卡型不出问题**。
能做的是：把「出问题时要先查哪里」列清楚，并给出每一条的现状与查法。
"""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys  # noqa: E402
from sqlalchemy import select
from sqlalchemy.orm import Session

import netpulse.dm_dialect  # noqa: F401,E402
from netpulse.checks import (  # noqa: E402
    FUTUREMATRIX_ENTERPRISE,
    HUAWEI_L2MAM_ENTERPRISE,
    L2MAM_FDB_PORTS,
)
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import _read_identity  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402


async def main():
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip()
    engine = make_engine(pwd)

    print("=" * 72)
    print("1. 在册设备的 sysObjectID 分布 —— 看有没有第三、第四个企业号")
    print("=" * 72)
    roots = {}
    with Session(engine) as s:
        snmp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.kind == "snmp", CredentialProfile.enabled == True)).first()
        rows = s.scalars(select(Switch).where(Switch.is_active == True)).all()

    from netpulse.mac_probe import _get_scalars
    for row in rows:
        creds = _switch_probe_credentials(keys, row.ip_address, snmp, None)
        raw = await _get_scalars(creds, ("1.3.6.1.2.1.1.2.0",))
        oid = (raw.get("1.3.6.1.2.1.1.2.0") or "").lstrip(".")
        # **不再自己切段。** `1.3.6.1.4.1.2011.2.23.425` 里企业号在第 **7** 段
        # （前缀 `1.3.6.1.4.1` 占 5 段）。我凭印象取 4 段、再取 5 段、再取 6 段，
        # **连着错三次**——每次都把 72 台不同厂商的设备归成同一类。
        # 正确做法是拿已验证的根去前缀匹配，段数让代码里的常量说话。
        enterprise = "(无)"
        if oid:
            for root in (HUAWEI_L2MAM_ENTERPRISE, FUTUREMATRIX_ENTERPRISE):
                if oid.startswith(root + "."):
                    enterprise = root
                    break
            else:
                enterprise = "其它: " + ".".join(oid.split(".")[:7])
        roots.setdefault(enterprise, []).append((row.ip_address, row.model))

    for ent in sorted(roots):
        print("  %-20s %3d 台   例：%s %s"
              % (ent, len(roots[ent]), roots[ent][0][0], roots[ent][0][1]))

    print()
    print("  已支持的企业号（FDB 判据会查）：")
    for oid in L2MAM_FDB_PORTS:
        print("    %s" % oid)

    print()
    print("=" * 72)
    print("2. 每个企业号根下，各自实际有 FDB 表吗")
    print("=" * 72)
    from netpulse.mac_probe import _any_l2mam_fdb
    for ent in sorted(roots):
        ip, model = roots[ent][0]
        with Session(engine) as s:
            snmp = s.scalars(select(CredentialProfile).where(
                CredentialProfile.kind == "snmp", CredentialProfile.enabled == True)).first()
            creds = _switch_probe_credentials(keys, ip, snmp, None)
        hit, found = await _any_l2mam_fdb(creds)
        print("  %-20s %-16s %s" % (ent, ip, "有 FDB 表" if found else "**没查到，走 CLI**"))
        if found:
            print("      命中 OID: %s" % hit)

    print()
    print("=" * 72)
    print("3. 已知仍存在的风险（不是「已解决」，是「知道在哪」）")
    print("=" * 72)
    print("  a) 只验证过 FDB 一张表。ARP/接口/VLAN/LLDP 各通道仍按 2011 取数，")
    print("     56813 设备上这些表若也在 56813 下，则采集会拿不到 —— 未查证。")
    print("  b) 遇到第三个企业号（别的华为智选/OEM 厂商）仍会走 CLI。")
    print("     判据是硬编码的两棵树，不做自动发现。")
    print("  c) walk 丢包时结果是残表，与「设备真的少报」无法区分。")
    print("     V600 实测同一台同一凭证波动 129/185/210/211/212 行。")


if __name__ == "__main__":
    asyncio.run(main())
