#!/usr/bin/env python
"""用正确的 `conn_timeout` 补测 2 种「假失联」固件（2026-11-07 第三轮）。

## 为什么有这一轮

首轮 `probe-13.json` 与换机补测 `probe-retry.json` 里，
`V200R019C10SPC500`(5 台) / `V200R020C10SPC500`(4 台) 全数报
`NetmikoTimeoutException`，一度被记成「全网段不可达、只能标 backup_only」。

随后两项证据推翻了这个结论：

1. TCP 层：9 台的 22 端口 **全通**，且都回 `SSH-2.0--` banner ⇒ 不是路由/ACL；
2. 参数归因：对 id=405 逐组试 netmiko 参数，**只有 `conn_timeout` 起作用**。
   `timeout=60 + banner_timeout=30 + auth_timeout=30 + global_delay_factor=2`
   仍在第 10.1 秒抛 `No existing session`；`conn_timeout=25` 则 15.9 秒登录成功。

⇒ 这两代设备建 SSH transport 要 15~17 秒，而普查用了 10/12 秒。
本轮不改任何产品连接代码，只用 `probe.probe_one(conn_timeout=30)` 重读一遍，
把 13/13 的证据补齐。**仍然只读白名单、不进 system-view、不写配置不写库。**

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-firmware-probe/slow_retry.py
```
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(HERE))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_keys, load_master  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from probe import log, probe_one, selfcheck_guard  # noqa: E402

RETRY = HERE / "probe-retry.json"
OUT = HERE / "probe-slow.json"
CONN_TIMEOUT = 30


def main() -> int:
    if not selfcheck_guard():
        return 2
    previous = json.loads(RETRY.read_text(encoding="utf-8"))
    missing = [it["firmware"] for it in previous["items"]
               if it["status"] not in ("ok", "partial")]
    if not missing:
        log("补测结果里已无失败固件，无需慢登录复测")
        return 0

    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switches = list(session.scalars(
            select(Switch).where(Switch.is_active == True)))  # noqa: E712
    counts = Counter(s.firmware_version for s in switches)

    items, attempts = [], []
    for firmware in sorted(missing):
        # 首轮那台的 TCP/banner 已验过，直接复用；不按网段瞎换。
        first = next((it for it in json.loads(
            (HERE / "probe-13.json").read_text(encoding="utf-8"))["items"]
            if it["firmware"] == firmware), None)
        preferred = first["switch_id"] if first else None
        candidates = sorted(
            (s for s in switches if s.firmware_version == firmware),
            key=lambda s: (s.id != preferred, s.id))
        log(f"\n{firmware}（全网 {counts[firmware]} 台，改用 conn_timeout={CONN_TIMEOUT}s）")
        for switch in candidates[:2]:
            log(f"  try id={switch.id} {switch.name} …", end=" ")
            item = probe_one(switch, keys, conn_timeout=CONN_TIMEOUT)
            item["firmware_device_count"] = counts[firmware]
            attempts.append({"firmware": firmware, "switch_id": switch.id,
                             "status": item["status"], "error": item.get("error"),
                             "login_seconds": item.get("login_seconds")})
            log(f"{item['status']} login={item.get('login_seconds')}s")
            if item["status"] in ("ok", "partial"):
                items.append(item)
                break
        else:
            items.append({"firmware": firmware, "status": "unreachable",
                          "firmware_device_count": counts[firmware],
                          "error": f"conn_timeout={CONN_TIMEOUT}s 下仍不可达"})

    payload = {
        "probed_at": datetime.now(timezone.utc).isoformat(),
        "script": str(Path(__file__).relative_to(ROOT)),
        "evidence_level": "live_probe",
        "note": "前两轮的 unreachable 是 conn_timeout=10/12 太短导致的假失联；"
                "本轮 30s 重读，仍是只读白名单。",
        "conn_timeout": CONN_TIMEOUT,
        "items": items,
        "attempts": attempts,
        "status_counts": dict(Counter(it["status"] for it in items)),
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"\n结果留档：{OUT.relative_to(ROOT)}")
    log(json.dumps(payload["status_counts"], ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
