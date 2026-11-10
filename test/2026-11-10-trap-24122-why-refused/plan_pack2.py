"""只读：pack-2 在这台设备上**会发哪些命令**（豁免固件闸，只看计划不执行）。

## 为什么单独算

入册 pack-2 的条件是「该包自己的命令形态跑通下发 → 读回 → 撤销/恢复」。
开工前必须先知道**这一代会发几条、分别是什么**——`snmp-agent trap enable
feature-name X` 这条**没有已验证的撤销形态**（两代否证），若 820 的 IFNET
Current 列已经是 on，它就不会出现在计划里，实验就只剩 group 行一条，干净得多。

所以本脚本用 `skip_firmware_gate=True` 调 `pack.plan()`：**只算计划，不执行**。
连一次设备读三份原文，不写库、不写设备、不进 `system-view`。

## 用法

    cd backend
    .venv/bin/python ../test/2026-11-10-trap-24122-why-refused/plan_pack2.py 820 --user u2
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                     # noqa: E402
from sqlalchemy.orm import Session                                # noqa: E402

from netpulse import config_pack as cp                            # noqa: E402
from netpulse import switch_capability as sc                      # noqa: E402
from netpulse.config_push import read_device                      # noqa: E402
from netpulse.crypto import load_keys                             # noqa: E402
from netpulse.db import make_engine                               # noqa: E402
from netpulse.main import load_master, load_password              # noqa: E402
from netpulse.models import Switch                                # noqa: E402


def main() -> int:
    ids = [int(a) for a in sys.argv[1:] if a.isdigit()] or [820]
    user = "u2"
    if "--user" in sys.argv:
        user = sys.argv[sys.argv.index("--user") + 1]
    address = sc.receive_address() or ""

    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    out = []
    for switch_id in ids:
        with Session(engine) as session:
            switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        facts = read_device(switch, keys)
        pack = cp.get_pack("snmp-link-trap")
        plan = pack.plan(facts, address=address, user=user, skip_firmware_gate=True)
        out.append({
            "switch_id": switch.id,
            "name": switch.name,
            "firmware": facts.firmware,
            "user": user,
            "prereq_ok": plan.prereq.ok,
            "reason": plan.prereq.code,
            "noop_reason": plan.noop_reason,
            # **这两项是实验的全部内容**，逐字不加工（下发时照抄）
            "commands": list(plan.commands),
            "undo_commands": list(plan.undo_commands),
            "missing": plan.prereq.detail.get("missing"),
            "global_switch": plan.prereq.detail.get("global_switch"),
            "group_line": plan.prereq.detail.get("group_line"),
            "read_view": plan.prereq.detail.get("read_view"),
            "delivery": plan.prereq.detail.get("delivery"),
            "has_undo_for_every_write": len(plan.undo_commands) == len(plan.commands),
        })
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
