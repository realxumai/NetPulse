#!/usr/bin/env python
"""固件命令字典 · **离线半张表**：77 份最新配置备份按 13 种固件归类语法代际。

与 `probe.py` 的分工：

| | `probe.py` | 本脚本 |
|---|---|---|
| 数据源 | 真机 `display` 回显（本轮实测） | `config_backups` 每台最后一份（截至 10-19/10-28） |
| 能回答 | 哪条 `display` 被接受、链路 trap 叫什么、Current 列 | 配置行怎么写（usm-user / mib-view / 全局开关 / 视图根） |
| 不能回答 | 写命令是否被接受（不进 system-view） | 「此刻」设备状态（备份是三周前快照） |

**解析函数直接复用 `probe.parse_snmp_config()`**，不复制第二份——两份正则走散
正是 11-07 修过的那类 bug（老 VRP 省略 `group`、`iso` 别名）。

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-firmware-probe/offline_backup_matrix.py
```
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(HERE))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.models import ConfigBackup, Switch  # noqa: E402
from probe import parse_snmp_config  # noqa: E402


def collect(session: Session) -> list[dict]:
    """与 `trap_readiness.audit_all()` / `engine_id.collect()` 同口径：按 `max(id)` 取最新备份。

    **注意 join 条件**：11-07 首版查询漏了 `Switch.id == newest.c.switch_id`，
    得到 77×77 笛卡尔积（5929 行），抽样内容全同。这里用「先建 switch_id → backup
    映射，再用 `.get()` 配对」的写法，从根上避免笛卡尔积。
    """
    newest = (select(ConfigBackup.switch_id,
                     func.max(ConfigBackup.id).label("bid"))
              .group_by(ConfigBackup.switch_id).subquery())
    backups = {
        row.switch_id: row for row in session.scalars(
            select(ConfigBackup).join(newest, ConfigBackup.id == newest.c.bid))
    }
    out = []
    for switch in session.scalars(
            select(Switch).where(Switch.is_active == True)):  # noqa: E712
        backup = backups.get(switch.id)
        if backup is None:
            continue
        out.append({
            "switch_id": switch.id,
            "model": switch.model,
            "firmware": switch.firmware_version,
            "backup_at": str(backup.created_at)[:19],
            "dialect": parse_snmp_config(backup.content or ""),
        })
    return out


def matrix(rows: list[dict]) -> dict:
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        groups[row["firmware"] or "<none>"].append(row)

    profiles = {}
    for firmware in sorted(groups):
        items = groups[firmware]
        first = items[0]
        base = first["dialect"]
        # 同一固件内语法是否一致：不一致要显式列出，不能拿第一台外推整组。
        varying = {}
        for key in ("usm_single_line_params", "usm_explicit_group",
                    "global_trap_switch", "cipher_dialect",
                    "has_protocol_source_status", "has_proxy_source_status",
                    "mib_view_roots", "security_names", "indented_lines"):
            values = {json.dumps(item["dialect"].get(key), ensure_ascii=False,
                                 sort_keys=True) for item in items}
            if len(values) > 1:
                # 值可能是 None / str / list，不能直接 sorted（混合类型会 TypeError）。
                varying[key] = [json.loads(v) for v in sorted(values)]
        profiles[firmware] = {
            "device_count": len(items),
            "sample": {"switch_id": first["switch_id"],
                       "model": first["model"]},
            "backup_dates": dict(Counter(item["backup_at"][:10] for item in items)),
            "config_dialect": base,
            "dialect_varies_within_firmware": varying,
            "models": dict(Counter(item["model"] for item in items)),
        }
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "config_backups: max(id) per switch_id (read-only)",
        "evidence_level": "backup",
        "time_caveat": "结论一律带「截至最后一份备份」；备份停在 2026-10-19/10-28，不是此刻。",
        "device_count": len(rows),
        "firmware_count": len(profiles),
        "profiles": profiles,
    }


def main() -> int:
    engine = make_engine(load_password())
    with Session(engine) as session:
        rows = collect(session)
    payload = matrix(rows)
    out = HERE / "backup-matrix.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "device_count": payload["device_count"],
        "firmware_count": payload["firmware_count"],
        "varying_firmwares": {k: list(v) for k, v in
                              ((k, p["dialect_varies_within_firmware"])
                               for k, p in payload["profiles"].items()) if v},
    }, ensure_ascii=False, indent=2))
    print(f"\n留档：{out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
