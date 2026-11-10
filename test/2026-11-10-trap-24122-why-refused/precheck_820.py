"""只读预检：820（241.22）上做 pack-2 实测前的基线（2026-11-10，§30.25）。

## 它取什么

1. `display version` 的 uptime —— 中途有没有重启过（重启会回启动配置，
   让「哈希变了」有两种解释，必须先有这个锚）；
2. running config 的整份哈希 + `snmp-agent` 段原文；
3. `display snmp-agent trap all` 里 linkUp / linkDown 的 **Current 列**
   （IFNET 是否已开——这决定实验里会不会出现那条**没有撤销形态**的命令）；
4. saved config 的 group 行（判断「不 save 的话重启会回到哪」）。

## 用法

    cd backend
    .venv/bin/python ../test/2026-11-10-trap-24122-why-refused/precheck_820.py [switch_id]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                      # noqa: E402
from sqlalchemy.orm import Session                                 # noqa: E402

from netpulse import config_pack as cp                             # noqa: E402
from netpulse.config_push import DeviceSession                     # noqa: E402
from netpulse.crypto import load_keys                              # noqa: E402
from netpulse.db import make_engine                                # noqa: E402
from netpulse.main import load_master, load_password               # noqa: E402
from netpulse.models import Switch                                 # noqa: E402
from netpulse.running_config import checksum_of                    # noqa: E402

UPTIME_RX = re.compile(r"uptime is\s+(.+?)\s*$", re.I | re.M)
SNMP_RX = re.compile(r"^\s*(snmp-agent\b.*)$", re.M)


def snmp_lines(text: str) -> list[str]:
    return [m.group(1).strip() for m in SNMP_RX.finditer(text or "")]


def main() -> int:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 820
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()

    dev = DeviceSession(switch, keys, conn_timeout=30)
    report: dict = {"switch_id": switch_id, "name": switch.name,
                    "firmware": switch.firmware_version}
    try:
        version = str(dev.channel.conn.send_command("display version", read_timeout=30))
        found = UPTIME_RX.search(version)
        report["uptime"] = found.group(1).strip() if found else None

        facts = dev.read_facts()
        report["running_sha"] = checksum_of(facts.config_text)
        report["group_lines"] = [ln.strip() for ln in facts.config_text.splitlines()
                                 if ln.strip().startswith("snmp-agent group")]
        report["target_hosts"] = [ln.strip() for ln in facts.config_text.splitlines()
                                  if ln.strip().startswith("snmp-agent target-host")]
        # IFNET 的 Current 列：决定实验里会不会出现「无撤销形态」的那条命令
        feature = cp.fp.link_trap_feature_for(facts.firmware)
        names = cp.fp.link_trap_names_for(facts.firmware)
        report["link_trap_feature"] = feature
        report["link_trap_names"] = {n: cp.trap_feature_state(facts.trap_all_text, n)
                                    for n in (names or [])}
        report["engine_id_db"] = facts.engine_id_db
        report["live_engine_id"] = (facts.live_engine_id or "").strip()

        saved = dev._display("display saved-configuration | include snmp-agent", 90)
        report["saved_group_lines"] = [ln.strip() for ln in (saved or "").splitlines()
                                       if "snmp-agent group" in ln]
    finally:
        dev.close()

    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
