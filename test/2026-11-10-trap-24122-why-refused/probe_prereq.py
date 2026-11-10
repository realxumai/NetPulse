"""只读：为什么这台设备的 trap 预演被拒（逐条前置判据摊开）。

## 它做什么

`config_push.dry_run()` 会先写一张票据再逐台跑前置；诊断「为什么 refused」
不需要那张票，只要 `read_device()` 的三份原文 + 各包的 `plan()`。
所以本脚本**只读**：连一次设备读原文，**不写库、不写设备、不进 system-view**。

对 `trap-target`（pack 1）与 `snmp-link-trap`（pack 2）分别跑，
并对设备上每一个 `usm-user` 名字各跑一遍——拒因经常是「名字不匹配」，
只试一个名字会把「用户没选对」误判成「设备不支持」。

## 用法

    cd backend
    .venv/bin/python ../test/2026-11-10-trap-24122-why-refused/probe_prereq.py 820
    .venv/bin/python ../test/2026-11-10-trap-24122-why-refused/probe_prereq.py 820 --user u2
"""
from __future__ import annotations

import json
import re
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

_USM_RX = re.compile(r"^\s*snmp-agent\s+usm-user\s+v3\s+(\S+)", re.IGNORECASE | re.MULTILINE)


def usm_names(config_text: str) -> list[str]:
    out: list[str] = []
    for name in _USM_RX.findall(config_text or ""):
        if name not in out:
            out.append(name)
    return out


def main() -> int:
    ids = [int(a) for a in sys.argv[1:] if a.isdigit()] or [820]
    forced_user = None
    if "--user" in sys.argv:
        forced_user = sys.argv[sys.argv.index("--user") + 1]

    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    address = sc.receive_address()
    report: list[dict] = []

    for switch_id in ids:
        with Session(engine) as session:
            switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        facts = read_device(switch, keys)
        names = [forced_user] if forced_user else (usm_names(facts.config_text) or [None])
        entry = {
            "switch_id": switch.id,
            "name": switch.name,
            "firmware": facts.firmware,
            "ledger_firmware": switch.firmware_version,
            "receive_address": address,
            "usm_users_on_device": usm_names(facts.config_text),
            "engine_id_db": facts.engine_id_db,
            "live_engine_id": facts.live_engine_id,
            "target_hosts_now": sc.parse_target_hosts(facts.config_text),
            # 拒因经常就在这几行里（`missing_notify_view` 是 group 行的问题，
            # 不是固件的问题），所以原样贴出来，省得再连一次设备。
            "group_lines_now": [ln.strip() for ln in (facts.config_text or "").splitlines()
                                if ln.strip().startswith("snmp-agent group")],
            "mib_view_lines_now": [ln.strip() for ln in (facts.config_text or "").splitlines()
                                   if ln.strip().startswith("snmp-agent mib-view")],
            "packs": [],
        }
        for pack_id in ("trap-target", "snmp-link-trap"):
            pack = cp.get_pack(pack_id)
            for user in names:
                if user is None:
                    entry["packs"].append({"pack": pack_id, "user": None,
                                           "skipped": "设备上没有 usm-user"})
                    continue
                plan = pack.plan(facts, address=address or "", user=user)
                entry["packs"].append({
                    "pack": pack_id,
                    "user": user,
                    "prereq_ok": plan.prereq.ok,
                    "reason": plan.prereq.code,
                    "reason_text": cp.guidance(plan.prereq.code) if plan.prereq.code else "",
                    "detail": plan.prereq.detail,
                    "noop_reason": plan.noop_reason,
                    "commands": list(plan.commands),
                    "warnings": ([] if pack_id == "trap-target"
                                 else [cp.delivery_warning(plan.prereq.detail.get("delivery"))
                                       if plan.prereq.detail.get("delivery") else None]),
                })
        report.append(entry)

    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
