#!/usr/bin/env python
"""`.26` 基线只读复核（2026-11-07 第四轮）：**一条写命令都不发**。

## 为什么这一轮不做写验证

上一轮结论里把「逐代验证 `snmp-agent trap enable feature-name IFNET` 能否撤销」
列为下一步。回查 `test/2026-10-14-trap-readonly/NOTES.md` 后发现，这个问题在
`.27`（V200R024C00SPC500）上**已经由一次事故实证回答过了**：

- `?` 探针误执行 `snmp-agent trap enable feature-name IFNET` ⇒ 命令**被接受**，
  running config 多出该行；
- `undo snmp-agent trap enable feature-name IFNET` ⇒ 原行消失，但**多出
  `undo …` 这一行本身**；
- 再发一次同样的 `undo` 回显为空、无任何效果（undo 撤不掉 undo）；
- VRP 全局视图没有「删除某行配置」的操作 ⇒ **running config 无法零残留**。
  启动配置干净（未 save），设备重启后残留自然消失，但生产交换机不能为做实验重启。

`.26` 是目前唯一一台「running config 逐字节回基线、零残留」的干净实验台
（V7 §21.6.9），在它身上重复一次只会永久留下同一条 `undo …` 残留，且得不到
任何新信息。⇒ 本轮改为：① 只读复核基线仍干净；② 把「不可安全撤销」作为
**否证结论**写进固件字典与能力自查报告；③ 写命令验证留给有维护窗口的第三台设备。

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-firmware-probe/recheck_baseline.py
```
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "test" / "2026-11-07-trap-single-var"))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_keys, load_master  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.running_config import checksum_of  # noqa: E402
from single_var import (  # noqa: E402
    EXPECT_IP, EXPECT_SYSNAME, SWITCH_ID, close_channel, connect,
    read_running, snmp_lines,
)

OUT = HERE / "recheck-baseline.json"
#: `test/2026-11-07-trap-single-var/NOTES.md` §4 五次实跑的共同基线。
BASELINE_SHA = "ae6e9018bdf1f85b75de342a9af871872ef0d468a72a259757437e5d347eea39"

#: 只读白名单。**没有 `system-view`、没有 `?`、没有 `undo`、没有 `save`。**
READ_COMMANDS = (
    "display current-configuration",
    "display snmp-agent target-host",
    "display snmp-agent trap all",
)

_ROW_RX = re.compile(r"^\s*(\S+)\s+(on|off)\s+(on|off)\s*$", re.I)
_FEATURE_RX = re.compile(r"^\s*Feature name:\s*(\S+)", re.I)


def ifnet_link_rows(trap_all_text: str) -> list[dict]:
    """本地按 feature 分段（**不赌 `| include`**，V7 §21.6.10）。"""
    feature = None
    rows = []
    for line in (trap_all_text or "").splitlines():
        hit = _FEATURE_RX.match(line)
        if hit:
            feature = hit.group(1)
            continue
        if (feature or "").upper() != "IFNET":
            continue
        matched = _ROW_RX.match(line)
        if matched and matched.group(1).lower() in ("linkup", "linkdown"):
            rows.append({"feature": feature, "name": matched.group(1),
                         "default": matched.group(2).lower(),
                         "current": matched.group(3).lower()})
    return rows


def main() -> int:
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None or switch.ip_address != EXPECT_IP:
            print("定位到的不是 .26 ⇒ 拒绝")
            return 2
        firmware = switch.firmware_version

    channel = None
    result = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "switch_id": SWITCH_ID, "firmware": firmware,
              "baseline_sha256": BASELINE_SHA,
              "commands": list(READ_COMMANDS), "writes_sent": 0}
    try:
        channel = connect(switch, keys, conn_timeout=30)
        sysname = channel.conn.send_command(
            "display current-configuration | include sysname", read_timeout=30).strip()
        if EXPECT_SYSNAME not in sysname:
            result["error"] = f"sysname 不符：{sysname!r}"
            print(result["error"])
            return 2
        result["sysname_ok"] = True

        running = read_running(channel)
        result["running_sha256"] = checksum_of(running)
        result["running_bytes"] = len(running.encode("utf-8"))
        lines = snmp_lines(running)
        result["snmp_lines"] = lines
        result["snmp_line_count"] = len(lines)
        result["trap_switch_lines"] = [
            ln for ln in lines
            if re.search(r"snmp-agent\s+trap\s+(enable|disable)", ln)]
        result["has_target_host_in_config"] = any(
            "target-host" in ln for ln in lines)
        result["has_notify_view"] = any("notify-view" in ln for ln in lines)

        target_host = str(channel.conn.send_command(
            "display snmp-agent target-host", read_timeout=30) or "")
        result["target_host_empty"] = "target-host" not in target_host.lower() or \
            not re.search(r"\budp-domain\b", target_host)

        trap_all = str(channel.conn.send_command(
            "display snmp-agent trap all", read_timeout=60) or "")
        result["trap_all_sha256"] = hashlib.sha256(
            trap_all.encode("utf-8")).hexdigest()
        result["trap_all_line_count"] = len(trap_all.splitlines())
        result["ifnet_link_rows"] = ifnet_link_rows(trap_all)

        result["sha_matches_baseline"] = result["running_sha256"] == BASELINE_SHA
        result["verdict"] = ("baseline_intact" if all((
            result["sha_matches_baseline"], result["snmp_line_count"] == 11,
            result["target_host_empty"], not result["has_notify_view"],
            result["trap_switch_lines"] == ["snmp-agent trap disable"],
            len(result["ifnet_link_rows"]) == 2,
            all(row["current"] == "off" for row in result["ifnet_link_rows"]),
        )) else "baseline_drifted")
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"[:300]
    finally:
        try:
            close_channel(channel)
        except Exception:  # noqa: BLE001
            pass

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items()
                      if k not in ("snmp_lines", "commands")},
                     ensure_ascii=False, indent=2))
    print(f"\n留档：{OUT.relative_to(ROOT)}")
    return 0 if result.get("verdict") == "baseline_intact" else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
