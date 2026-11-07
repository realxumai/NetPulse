#!/usr/bin/env python
"""补测 `probe-13.json` 里 SSH 不可达的固件：换同固件的**其它设备**再试。

首轮 13 台抽样里 5 台 `NetmikoTimeoutException`，恰好覆盖 58/77 台主力设备。
这 5 台都落在 `192.127.241.x` 的中段；而首轮**可达**的两台在另一网段，
说明该网段是通的。所以补测按「网段优先级」挑机，而不是随便换一台再撞一次。

**仍然只用 `probe.probe_one()` 的只读白名单**，不进 system-view、不写配置。
每种固件最多试 `--per-firmware` 台，成功即停；全失败就如实留 `unreachable`，
字典里该固件标 `evidence_level=backup_only`，**不从同代固件外推**。

**★ 2026-11-07 18:0x 订正**：本脚本留下的 2 种「全数不可达」结论**是错的**。
TCP 复核显示 9 台 22 端口全通、banner 正常；逐组参数归因确认只有
`conn_timeout` 起作用（这两代建链要 15~17s），`timeout` / `banner_timeout` /
`auth_timeout` / `global_delay_factor` 全无效。⇒ 本脚本现在用 30s 复跑，
真机结果以 `slow_retry.py` / `probe-slow.json` 为准（13/13 全覆盖）。
`probe-retry.json` 作为「误判是怎么发生的」的原始留档保留，不回改。

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-firmware-probe/retry.py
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

FIRST_PASS = HERE / "probe-13.json"


def network_rank(ip: str) -> tuple:
    """首轮实测：`192.128.241.x` 可达，`192.127.241.x` 中段大量超时。"""
    if ip.startswith("192.128.241."):
        return (0, ip)
    if ip.startswith("10.51."):
        return (1, ip)
    if ip.startswith("192.127.8."):
        return (2, ip)
    return (3, ip)


def main() -> int:
    if not selfcheck_guard():
        return 2
    first = json.loads(FIRST_PASS.read_text(encoding="utf-8"))
    missing = {
        item["firmware"]: item["switch_id"]
        for item in first["items"]
        if item["status"] not in ("ok", "partial")
    }
    if not missing:
        log("首轮 13 种固件全部实测成功，无需补测")
        return 0

    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switches = list(session.scalars(
            select(Switch).where(Switch.is_active == True)))  # noqa: E712
    counts = Counter(s.firmware_version for s in switches)

    results, attempts = [], []
    for firmware, tried_id in sorted(missing.items()):
        candidates = sorted(
            (s for s in switches
             if s.firmware_version == firmware and s.id != tried_id),
            key=lambda s: network_rank(s.ip_address or ""))
        log(f"\n{firmware}（全网 {counts[firmware]} 台，首轮 id={tried_id} 不可达）"
            f" → 候选 {len(candidates)} 台")
        for switch in candidates[:3]:
            log(f"  try id={switch.id} {switch.name} …", end=" ")
            item = probe_one(switch, keys, conn_timeout=30)
            item["firmware_device_count"] = counts[firmware]
            attempts.append({"firmware": firmware, "switch_id": switch.id,
                             "status": item["status"], "error": item.get("error")})
            log(item["status"])
            if item["status"] in ("ok", "partial"):
                results.append(item)
                break
        else:
            results.append({
                "firmware": firmware, "switch_id": tried_id,
                "status": "unreachable", "firmware_device_count": counts[firmware],
                "error": f"3 台候选均不可达（首轮 id={tried_id} 亦不可达）",
            })

    payload = {
        "probed_at": datetime.now(timezone.utc).isoformat(),
        "script": str(Path(__file__).relative_to(ROOT)),
        "evidence_level": "live_probe",
        "note": "对 probe-13.json 中不可达固件换机补测；仍是只读白名单。",
        "items": results,
        "attempts": attempts,
        "status_counts": dict(Counter(r["status"] for r in results)),
    }
    out = HERE / "probe-retry.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"\n结果留档：{out.relative_to(ROOT)}")
    log(json.dumps(payload["status_counts"], ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
