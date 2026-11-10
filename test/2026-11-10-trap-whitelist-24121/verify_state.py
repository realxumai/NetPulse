"""241.21 状态复核（只读）：确认上一轮 `--apply` 到底改没改设备（2026-11-10）。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-whitelist-24121/verify_state.py [switch_id]

为什么需要它：`probe_undo_ip.py --apply` 的读数自相矛盾——`undo … <ip>` 回
`Incomplete command`（被拒），紧接着读回却判 `removed=true`，加回去与救援都回空串，
最后重读又是基线。**在弄清设备到底怎样之前，任何「撤销成功/失败」的结论都不许下。**

只读四项，够了：
1. `display version` 的 uptime —— 设备中途**是不是重启过**（重启会回启动配置，
   而启动配置里本来就有 target-host，能同时解释「读到没有」和「最后又有了」）；
2. running config 的 `snmp-agent` 段；
3. `display snmp-agent target-host`（设备自己怎么认这条）；
4. saved config 的 `snmp-agent` 段。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                       # noqa: E402
from sqlalchemy.orm import Session                                  # noqa: E402

from netpulse.config_push import DeviceSession                      # noqa: E402
from netpulse.crypto import load_keys                               # noqa: E402
from netpulse.db import make_engine                                 # noqa: E402
from netpulse.main import load_master, load_password                # noqa: E402
from netpulse.models import Switch                                  # noqa: E402
from netpulse.running_config import checksum_of                     # noqa: E402

ADDRESS = "192.127.32.11"

UPTIME_RX = re.compile(r"uptime is\s+(.+?)\s*$", re.I | re.M)
#: 只留「是不是有 target-host」这一件事，别把整段配置（含 cipher / 管理 IP）带出来。
SNMP_RX = re.compile(r"^\s*(snmp-agent\b.*)$", re.M)


def snmp_lines(text: str) -> list[str]:
    return [m.group(1).strip() for m in SNMP_RX.finditer(text or "")]


def main() -> int:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 319
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        name, firmware = switch.name, switch.firmware_version

    dev = DeviceSession(switch, keys, conn_timeout=30)
    report: dict = {"switch_id": switch_id, "name": name, "firmware": firmware}
    try:
        version = str(dev.channel.conn.send_command("display version", read_timeout=30))
        found = UPTIME_RX.search(version)
        # 运行时长是第一判据：几分钟 = 刚重启过；几天/几年 = 没重启。
        report["uptime"] = found.group(1).strip() if found else None
        report["version_line"] = next(
            (line.strip() for line in version.splitlines()
             if "software" in line.lower() or "Version" in line), None)

        running = dev.read_config()
        report["running_sha"] = checksum_of(running)
        report["running_snmp"] = snmp_lines(running)
        report["running_has_target"] = ADDRESS in running

        report["display_targets"] = dev.read_targets().strip()

        saved = dev._display(
            "display saved-configuration | include snmp-agent", 90)
        report["saved_snmp"] = snmp_lines(saved)
        report["saved_has_target"] = ADDRESS in saved
        report["saved_sha_of_section"] = hashlib.sha256(
            "\n".join(sorted(report["saved_snmp"])).encode()).hexdigest()[:12]
    finally:
        dev.close()

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
