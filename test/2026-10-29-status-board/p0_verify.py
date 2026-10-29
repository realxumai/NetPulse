"""P0 真机验证：ICMP 自检四项 + CPU/内存 OID 实测（V7 §15.11.1 / §15.11.2）。

纯只读：不写库、不改设备配置、不 `save`。SNMP 只 GET / Walk 两列。

用法（在仓库根跑）：

    cd backend && ../backend/.venv/bin/python -X utf8 ../test/2026-10-29-status-board/p0_verify.py

目标设备按 `switches.id` **精确指定**，不按 SSH 档案找（AGENTS.md 那条：`ssh_profile_id`
是共享档案，一个档案绑 76 台）。本脚本只发 SNMP，不开 SSH。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401  注册 dm 方言
from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse import icmp_probe, status_probe
from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.models import Switch
from netpulse.services import _probe_credentials

# 两台固件不同：3172 是 §15.9 的实验机（实测后要回写 sysname 与型号），
# 2612 是 V200R021C10SPC600——与 3172 差两个大版本，用来看老固件有没有这张表。
WANTED_IDS = (3172, 2612)


def main() -> int:
    password = os.environ.get("NETPULSE_PASSWORD") or (
        ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    engine = make_engine(password)
    with Session(engine) as session:
        rows = session.execute(
            select(Switch).where(Switch.id.in_(WANTED_IDS))).scalars().all()

    if not rows:
        print("库里没有目标设备，无法做真机验证。")
        return 2

    print("目标设备（按 switches.id 精确指定）：")
    for s in rows:
        print(f"  id={s.id} ip={s.ip_address} model={s.model} fw={s.firmware_version}")
    print()

    ips = [s.ip_address for s in rows]

    print("=== ① ICMP 自检四项（V7 §15.11.2）===")
    channel = icmp_probe.self_check(ips)
    for name, result in channel.checks.items():
        print(f"  {name}: {result}")
    print(f"  → enabled={channel.enabled}  reason={channel.reason}")
    print()

    print("=== ② 每轮门控（ping + sysUpTime.0）===")
    for s in rows:
        creds = _probe_credentials(keys, s)
        result = status_probe.gate(creds, icmp=channel)
        print(f"  id={s.id} state={result.state} icmp_ok={result.icmp_ok} "
              f"rtt_ms={result.icmp_rtt_ms} snmp_ok={result.snmp_ok} "
              f"uptime_s={result.uptime_seconds} reason={result.reason}")
    print()

    print("=== ③ CPU / 内存（LOAD_POLL_ENABLED=1）===")
    os.environ["LOAD_POLL_ENABLED"] = "1"
    for s in rows:
        creds = _probe_credentials(keys, s)
        result = status_probe.read_load(creds)
        print(f"  id={s.id} {result}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
