"""只读对比：两台同固件设备的 trap 就绪度与「预选下发入口」为什么不同。

## 它回答什么

用户问「241.22 固件和 241.21 一样，为什么点 trap 下发预演被拒绝」。
固件相同 ⇒ 白名单这一层**不是**原因；差异只能出在**这台设备的配置现状**
（`missing` 不同 ⇒ 预选到不同的包 ⇒ 包的白名单不认这个固件 ⇒ `firmware_not_tested`）。

脚本把两台的 `trap_capability()` 逐项摊开：`missing` / `unverified` /
`push.order` / `push.uncovered` / `state` / `pushable`。**不连设备、不写库**，
只用最新一份配置备份（离线判据，与能力自检页同一把尺子）。

## 用法

    cd backend
    .venv/bin/python ../test/2026-11-10-trap-24122-why-refused/compare_capability.py 319 820
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                   # noqa: E402
from sqlalchemy.orm import Session                              # noqa: E402

from netpulse import config_pack as cp                          # noqa: E402
from netpulse import switch_capability as sc                    # noqa: E402
from netpulse.db import make_engine                             # noqa: E402
from netpulse.main import load_password                         # noqa: E402
from netpulse.models import ConfigBackup, Switch                # noqa: E402


def newest_backups(session) -> dict[int, ConfigBackup]:
    """每台设备最新的一份备份。**先取全表再按 switch_id 归并**——
    用 `ORDER BY … LIMIT` 配 `Join` 会生成笛卡尔积（本项目踩过），
    漏掉 `Switch.id == newest.c.switch_id` 那次就是这么错的。
    """
    out: dict[int, ConfigBackup] = {}
    for row in session.scalars(
            select(ConfigBackup).order_by(ConfigBackup.switch_id, ConfigBackup.created_at.desc())):
        out.setdefault(row.switch_id, row)
    return out


def describe(switch: Switch, backup: ConfigBackup | None) -> dict:
    info = {
        "switch_id": switch.id,
        "name": switch.name,
        "firmware": switch.firmware_version,
        "has_backup": backup is not None,
        # 列名是 `created_at`（`ConfigBackup` 里没有 `backup_at`；
        # 「证据时刻」是另一个概念，别混）。
        "backup_created_at": (backup.created_at.isoformat()
                              if backup and backup.created_at else None),
    }
    if backup is None:
        info["note"] = "没有配置备份 ⇒ 离线判据全部落空，能力页会读成「无」"
        return info
    text = backup.content
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    cap = sc.trap_capability(text or "", firmware=switch.firmware_version)
    push = cap.detail["push"]
    info.update({
        "state": cap.state,
        "pushable": cap.pushable,
        "summary": cap.summary,
        "missing": cap.detail["missing"],
        "unverified": cap.detail["unverified"],
        "push_order": push["order"],
        "push_packs": [{"id": p["id"], "items": p["items"],
                        "requires_risk_confirmation": p["requires_risk_confirmation"]}
                       for p in push["packs"]],
        "uncovered": push["uncovered"],
        "receive_address": cap.detail.get("receive_address"),
        "target_hosts": cap.detail.get("target_hosts"),
        "view_covers_trap": cap.detail.get("view_covers_trap"),
        "global_switch": cap.detail.get("global_switch"),
        # 关键：把「预选到的包 × 该包认不认这个固件」摆在一起，
        # 一眼看出是不是 selected_pack_does_not_recognise_firmware。
        "pack_accepts_firmware": {
            pid: (switch.firmware_version or "") in cp.PACKS[pid].tested_firmwares
            for pid in cp.PACKS
        },
    })
    return info


def main() -> int:
    ids = [int(x) for x in sys.argv[1:]] or [319, 820]
    engine = make_engine(load_password())
    with Session(engine) as session:
        newest = newest_backups(session)
        out = []
        for switch_id in ids:
            switch = session.get(Switch, switch_id)
            if switch is None:
                out.append({"switch_id": switch_id, "error": "not found"})
                continue
            out.append(describe(switch, newest.get(switch_id)))
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
