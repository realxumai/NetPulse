"""P0-3 / P0-4 的设备与端口筛选。**只读**：一个 SELECT 都不带写。

跑法（在 backend 下）：
    .venv/bin/python ../test/2026-10-28-p0-plan/pick_targets.py
"""

import io
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401  注册 dm 方言
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse.db import make_engine
from netpulse.models import (BlockPolicy, BlockRecord, DeviceLedger, Switch,
                             SwitchPort)


def password() -> str:
    import os
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


engine = make_engine(password())
with Session(engine) as s:
    print("=== P0-3 候选（CLI 模板已通过的两台）===")
    for sid in (2825, 822):
        sw = s.get(Switch, sid)
        if sw is None:
            print(f"  id={sid} 不存在")
            continue
        print(f"  id={sw.id} name={sw.name!r} ip={sw.ip_address} fw={sw.firmware_version!r} "
              f"vendor={sw.vendor} active={sw.is_active} mac_source={sw.mac_source!r} "
              f"ssh_profile={sw.ssh_profile_id} snmp_profile={sw.snmp_profile_id} "
              f"admission_exempt={sw.admission_exempt} ports={s.scalar(select(func.count()).select_from(SwitchPort).where(SwitchPort.switch_id == sid))}")

    print("\n=== 策略 ===")
    for p in s.scalars(select(BlockPolicy).order_by(BlockPolicy.id)):
        print(f"  id={p.id} name={p.name!r} action={p.action} scope={p.scope_type} "
              f"switch={p.switch_id} port_ifindex={p.port_ifindex} enabled={p.enabled} "
              f"scope_key={p.scope_key!r}")

    print("\n=== block_records ===")
    print("  total =", s.scalar(select(func.count()).select_from(BlockRecord)))

    print("\n=== P0-4 候选：role='user' 且带 trunk 特征的口 ===")
    rows = s.execute(
        select(SwitchPort, Switch)
        .join(Switch, Switch.id == SwitchPort.switch_id)
        .where(SwitchPort.role == "user")
        .where(SwitchPort.link_type.in_(("trunk", "hybrid")))
        .where(Switch.is_active == True)  # noqa: E712  达梦不许 is_(True)
        .order_by(SwitchPort.switch_id, SwitchPort.port_ifindex)
    ).all()
    for port, sw in rows:
        unauthorized = s.scalar(
            select(func.count()).select_from(DeviceLedger)
            .where(DeviceLedger.is_authorized == False)  # noqa: E712
            .where(DeviceLedger.current_switch_id == port.switch_id)
            .where(DeviceLedger.current_port_ifindex == port.port_ifindex)
        )
        total_mac = s.scalar(
            select(func.count()).select_from(DeviceLedger)
            .where(DeviceLedger.current_switch_id == port.switch_id)
            .where(DeviceLedger.current_port_ifindex == port.port_ifindex)
        )
        print(f"  sw={sw.id} {sw.name!r} fw={sw.firmware_version!r} port={port.port_name} "
              f"ifindex={port.port_ifindex} link_type={port.link_type!r} "
              f"allowed={port.allowed_vlans!r} voice={port.voice_vlan!r} "
              f"mac_count={port.mac_count} ledger={total_mac} unauthorized={unauthorized} "
              f"cascade={port.suspect_cascade} enriched={port.enforce_suppressed}")

    print("\n=== 补充：全库 role='user' 且 link_type 非空的分布 ===")
    for link_type, cnt in s.execute(
        select(SwitchPort.link_type, func.count()).where(SwitchPort.role == "user")
        .group_by(SwitchPort.link_type)
    ).all():
        print(f"  {link_type!r}: {cnt}")
