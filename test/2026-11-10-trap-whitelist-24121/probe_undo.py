"""实验①：`V100R006C05` 上 target-host 的**撤销 → 恢复**形态实测（2026-11-10）。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-whitelist-24121/probe_undo.py [switch_id]

为什么做这一条：`TRAP_TESTED_FIRMWARES` 只收「下发 → 读回 → 撤销/恢复」三段都
实测过的固件。241.21 的正向形态 2026-11-10 09:26 已跑通（`applied`，读回三项一致），
缺的就是**撤销形态**。撤销做不到，这条固件就永远进不了白名单。

纪律：
- **不 `save`**。实验在 running config 里做，做完恢复原状；启动配置本来就是
  目标状态（09:4x 已保存），所以「不 save」才是零残留的正确做法。
- 撤销/恢复都用产品自己的 `send_config_line`（进 system-view 并自校验），
  不用裸 `send_command`。
- **恢复写在 finally 里**：中途任何一步失败都要把 target-host 加回去，
  否则这台就收不到 trap。
- 前后各算一次 running config 的哈希：恢复后必须**逐字节回基线**，
  这才是「零残留」的证据，不是「看起来回来了」。
"""
from __future__ import annotations

import difflib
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
UNDO = "undo " + ADD

BAD = ("unrecognized", "wrong parameter", "error:", "failed", "too many parameters")


def target_host_lines(config: str) -> list[str]:
    return [line.strip() for line in config.splitlines()
            if line.strip().startswith("snmp-agent target-host")]


def main() -> int:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 319
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        name, firmware = switch.name, switch.firmware_version

    report: dict = {"switch_id": switch_id, "name": name, "firmware": firmware,
                    "add_command": ADD, "undo_command": UNDO, "saved": False}
    dev = DeviceSession(switch, keys, conn_timeout=30)
    restored = False
    try:
        before = dev.read_config()
        report["before_sha"] = checksum_of(before)
        report["before_targets"] = target_host_lines(before)
        report["before_display"] = dev.read_targets().strip()
        if not report["before_targets"]:
            print("前置不成立：这台现在没有 target-host，先补上再做撤销实验。")
            return 2

        # ---- 撤销 ----
        undo_out = dev.send_config_line(UNDO)
        report["undo_output"] = undo_out
        report["undo_error"] = [w for w in BAD if w in undo_out.lower()]
        after_undo = dev.read_config()
        report["after_undo_sha"] = checksum_of(after_undo)
        report["after_undo_targets"] = target_host_lines(after_undo)
        report["after_undo_display"] = dev.read_targets().strip()
        report["undo_removed"] = not report["after_undo_targets"]
        report["undo_diff"] = list(difflib.unified_diff(
            before.splitlines(), after_undo.splitlines(),
            fromfile="before", tofile="after-undo", lineterm="", n=1))

        # ---- 恢复（必须发生）----
        add_out = dev.send_config_line(ADD)
        restored = True
        report["add_output"] = add_out
        report["add_error"] = [w for w in BAD if w in add_out.lower()]
        after = dev.read_config()
        report["after_sha"] = checksum_of(after)
        report["after_targets"] = target_host_lines(after)
        report["after_display"] = dev.read_targets().strip()
        report["restored_to_baseline"] = checksum_of(after) == checksum_of(before)
    except Exception as exc:  # noqa: BLE001
        report["exception"] = f"{type(exc).__name__}: {exc}"
    finally:
        if not restored:
            try:
                report["rescue_output"] = dev.send_config_line(ADD)
                report["rescue_ok"] = True
            except Exception as exc:  # noqa: BLE001
                report["rescue_ok"] = False
                report["rescue_error"] = f"{type(exc).__name__}: {exc}"
        dev.close()

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if (report.get("undo_removed") and report.get("restored_to_baseline")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
