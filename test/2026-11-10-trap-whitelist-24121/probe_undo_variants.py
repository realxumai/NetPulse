"""实验①-b：找出 `V100R006C05` 上 target-host 的**正确 undo 形态**（2026-11-10）。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-whitelist-24121/probe_undo_variants.py [switch_id]

背景：整条反向的 `undo snmp-agent target-host trap address udp-domain <ip>
params securityname u2 v3 privacy` 在这一代上被拒（`Error: Wrong parameter`），
而配置一个字节没变——**拒绝是干净的**，但撤销也就没成功。

纪律：
- **不用 `?` 帮助探针**（对可 `<cr>` 的命令会真下发，§现场纪律）。
- 每个候选形态都靠**读回**判结果：`display snmp-agent target-host` 里
  还有没有 `<ip>`。报错就试下一个，绝不按「应该差不多」外推。
- 一旦某个形态真的删掉了，**立刻用正向命令加回来并读回确认**，
  然后停下（多试一次就多一次风险）。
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

#: 从「最接近整条反向」到「只到地址」，逐个试。顺序有讲究：
#: 先试仍带 `securityname` 的（作用域最窄），再试只到地址的（作用域最宽）。
VARIANTS = [
    f"undo snmp-agent target-host trap address udp-domain {ADDRESS} "
    f"params securityname {USER}",
    f"undo snmp-agent target-host trap address udp-domain {ADDRESS} "
    f"params securityname {USER} v3",
    f"undo snmp-agent target-host trap address udp-domain {ADDRESS}",
    f"undo snmp-agent target-host trap address {ADDRESS} "
    f"params securityname {USER} v3 privacy",
]


def has_target(dev) -> bool:
    return ADDRESS in dev.read_targets()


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
        if not has_target(dev):
            print("前置不成立：这台现在没有 target-host。")
            return 2

        for command in VARIANTS:
            entry = {"command": command}
            entry["output"] = dev.send_config_line(command)
            entry["removed"] = not has_target(dev)
            entry["config_sha"] = checksum_of(dev.read_config())
            report["tried"].append(entry)
            if entry["removed"]:
                report["winner"] = command
                break

        # 无论哪个形态赢，都要把 target-host 加回去（没有它这台就发不出 trap）。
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
