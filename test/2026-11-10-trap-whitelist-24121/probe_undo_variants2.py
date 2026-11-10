"""实验①-c：`undo snmp-agent target-host` 的第二轮形态（2026-11-10）。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-whitelist-24121/probe_undo_variants2.py [switch_id]

第一轮四种形态全被拒，且 `^` 都落在**同一列**——换算成命令里的位置正好是
`trap` 这个 token（回显行带 `[sysname]` 前缀）。所以这一轮试「不带 `trap`」
与「完全不带参数（删全部）」。**都靠读回判**，不猜。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tests"))

from sqlalchemy import select                                       # noqa: E402
from sqlalchemy.orm import Session                                  # noqa: E402

from netpulse.config_push import DeviceSession                      # noqa: E402
from netpulse.crypto import load_keys                               # noqa: E402
from netpulse.db import make_engine                                 # noqa: E402
from netpulse.main import load_master, load_password                # noqa: E402
from netpulse.models import Switch                                  # noqa: E402
from netpulse.running_config import checksum_of                     # noqa: E402

ADDRESS = "192.127.32.11"
USER = "u2"
ADD = (f"snmp-agent target-host trap address udp-domain {ADDRESS} "
       f"params securityname {USER} v3 privacy")

#: 第二轮：去掉 `trap`，以及完全不带参数（删掉该设备**全部** target-host）。
#: 这台只有一条，所以「删全部」与「删这条」等价；换到多条的设备上不能用它。
VARIANTS = [
    f"undo snmp-agent target-host address udp-domain {ADDRESS} "
    f"params securityname {USER} v3 privacy",
    "undo snmp-agent target-host",
]


def targets_text(dev) -> str:
    return dev.read_targets()


def has_target(dev) -> bool:
    return ADDRESS in targets_text(dev)


def main() -> int:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 319
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        name, firmware = switch.name, switch.firmware_version

    report: dict = {"switch_id": switch_id, "name": name, "firmware": firmware,
                    "tried": [], "winner": None}
    dev = DeviceSession(switch, keys, conn_timeout=30)
    try:
        before_sha = checksum_of(dev.read_config())
        report["before_sha"] = before_sha
        report["before_targets"] = targets_text(dev).strip()
        if not has_target(dev):
            print("前置不成立：这台现在没有 target-host。")
            return 2

        for command in VARIANTS:
            entry = {"command": command}
            entry["output"] = dev.send_config_line(command)
            entry["removed"] = not has_target(dev)
            entry["config_sha"] = checksum_of(dev.read_config())
            entry["display_after"] = targets_text(dev).strip()[:200]
            report["tried"].append(entry)
            if entry["removed"]:
                report["winner"] = command
                break

        report["restore_output"] = dev.send_config_line(ADD)
        report["restored"] = has_target(dev)
        report["restored_sha"] = checksum_of(dev.read_config())
        report["restored_to_baseline"] = report["restored_sha"] == before_sha
    finally:
        if not has_target(dev):
            try:
                report["rescue_output"] = dev.send_config_line(ADD)
                report["rescue_ok"] = has_target(dev)
            except Exception as exc:  # noqa: BLE001
                report["rescue_ok"] = False
                report["rescue_error"] = f"{type(exc).__name__}: {exc}"
        dev.close()

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("winner") and report.get("restored") else 1


if __name__ == "__main__":
    raise SystemExit(main())
