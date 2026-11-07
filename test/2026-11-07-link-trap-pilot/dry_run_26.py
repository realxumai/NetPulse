#!/usr/bin/env python
"""`.26`（id=111 / V200R010C00SPC600）上的 `snmp-link-trap` **dry-run**（只读）。

与 HTTP 会话端点共用 `config_push.dry_run` 同一函数：读设备三份原文、跑包前置、
写 `planned` / `noop` / `refused` 票据与审计；**一条写命令都不发**。
`CONFIG_PUSH_ENABLED` 在本进程内显式置 1（不改 /etc/netpulse.env）。

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-link-trap-pilot/dry_run_26.py
```
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

os.environ["CONFIG_PUSH_ENABLED"] = "1"  # 仅本进程；api/worker 的开关不受影响

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse import config_push  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_keys, load_master  # noqa: E402
from netpulse.models import ApiClient, Switch  # noqa: E402

SWITCH_ID = 111
TICKET_ID = "pilot-link-26-dryrun-1"


def main() -> int:
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))

    from sqlalchemy.orm import Session
    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None:
            print(f"switch {SWITCH_ID} 不存在")
            return 2
        print(f"试点台：id={switch.id} {switch.name} fw={switch.firmware_version} "
              f"engine_id={switch.snmp_engine_id}")
        client = session.query(ApiClient).filter_by(client_name="ui-console").first()
        client_id = client.id if client else None
    if client_id is None:
        print("ui-console client 不存在；先从界面触发一次 dry-run 建档")
        return 2

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    plan = config_push.dry_run(
        engine, client_id=client_id, client_name="pilot-script", ticket_id=TICKET_ID,
        switch_ids=[SWITCH_ID], address="192.127.32.11", user="u1", keys=keys,
        now=now, pack_id="snmp-link-trap", risk_confirmed=True,
    )
    out = HERE / "dry-run-26.json"
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"留档：{out}")
    print(f"summary: {plan['summary']}")
    for item in plan["items"]:
        print(f"  [{item['state']}] {item['name']} reason={item['reason']}")
        for command in item.get("commands", []):
            print(f"    $ {command}")
        for command in item.get("undo_commands", []):
            print(f"    (undo) {command}")
    return 0 if plan["summary"]["planned"] or plan["summary"]["noop"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
