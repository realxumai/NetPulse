#!/usr/bin/env python
"""`241.67`（id=2819）**只读体检**：确认它是不是可做写命令实测的干净台。

## 为什么先体检

用户授权第三台实测设备，用来回答上一轮留下的否证问题：
`snmp-agent trap enable feature-name IFNET` 的撤销能否零残留。
在 `.27`（V200R024C00SPC500）上已由 10-14 事故实证「`undo` 会留下不可再撤
的一行」；`.26` 是唯一逐字节干净的台，不能动。这台是 **V200R021C01SPC200**
（第三个固件代际），字典里 `verified_writes=()`，正好能做代际外验证。

**本脚本一条写命令都不发**：没有 `system-view`、没有 `?`、没有 `save`、
没有 `undo`，只发 `display`。IP 从台账取、不写进本文件（按 `switch_id` 查），
连上先比 sysname 防连错设备（10-14 事故二的护栏）。

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-trap-write-67/inspect_67.py
```
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.main import load_keys, load_master  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.running_config import checksum_of  # noqa: E402

SWITCH_ID = 2819
EXPECT_SYSNAME = "241.67|4#1F_LT"
EXPECT_FIRMWARE = "V200R021C01SPC200"
CONN_TIMEOUT = 30

OUT = HERE / "inspect-67.json"

_ROW_RX = re.compile(r"^\s*(\S+)\s+(on|off)\s+(on|off)\s*$", re.I)
_FEATURE_RX = re.compile(r"^\s*Feature name:\s*(\S+)", re.I)
_CIPHER_RX = re.compile(r"(cipher\s+)\S+", re.I)


def snmp_lines(text: str) -> list[str]:
    """SNMP 行，cipher 一律打码——结果要落盘进仓库。"""
    out = []
    for ln in (text or "").splitlines():
        if "snmp-agent" not in ln.lower():
            continue
        out.append(_CIPHER_RX.sub(r"\1<REDACTED>", ln.strip()))
    return out


def ifnet_link_rows(trap_all_text: str) -> list[dict]:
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
            rows.append({"name": matched.group(1), "default": matched.group(2).lower(),
                         "current": matched.group(3).lower()})
    return rows


def main() -> int:
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None or switch.firmware_version != EXPECT_FIRMWARE:
            print(f"定位到的不是目标设备/固件 ⇒ 拒绝：{switch}")
            return 2
        firmware = switch.firmware_version
        model = switch.model
        name = switch.name
        ip_address = switch.ip_address

    result = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "switch_id": SWITCH_ID, "firmware": firmware, "model": model,
        "name": name, "conn_timeout": CONN_TIMEOUT, "writes_sent": 0,
        "commands": ["display current-configuration | include sysname",
                     "display current-configuration",
                     "display saved-configuration | include snmp-agent",
                     "display snmp-agent trap all",
                     "display snmp-agent target-host"],
    }
    channel = None
    try:
        t0 = time.monotonic()
        channel = connect(switch, keys, conn_timeout=CONN_TIMEOUT)
        result["login_seconds"] = round(time.monotonic() - t0, 2)

        sysname = str(channel.conn.send_command(
            "display current-configuration | include sysname", read_timeout=30) or "").strip()
        result["sysname_ok"] = EXPECT_SYSNAME in sysname
        if not result["sysname_ok"]:
            result["error"] = f"sysname 不符：{sysname!r}"
            print(result["error"])
            return 2

        running = str(channel.conn.send_command(
            "display current-configuration", read_timeout=60) or "")
        result["running_sha256"] = checksum_of(running)
        result["running_bytes"] = len(running.encode("utf-8"))
        lines = snmp_lines(running)
        result["snmp_lines"] = lines
        result["snmp_line_count"] = len(lines)
        result["trap_switch_lines"] = [
            ln for ln in lines if re.search(r"snmp-agent\s+trap\s+(enable|disable)", ln)]
        result["undo_residue_lines"] = [
            ln for ln in lines if ln.lower().startswith("undo snmp-agent trap enable")]
        result["has_target_host_in_config"] = any("target-host" in ln for ln in lines)
        result["has_notify_view"] = any("notify-view" in ln for ln in lines)

        saved = str(channel.conn.send_command(
            "display saved-configuration | include snmp-agent", read_timeout=45) or "")
        result["saved_trap_switch_lines"] = [
            ln.strip() for ln in saved.splitlines()
            if re.search(r"snmp-agent\s+trap\s+(enable|disable)", ln, re.I)]
        result["saved_has_undo_residue"] = any(
            ln.strip().lower().startswith("undo snmp-agent trap enable")
            for ln in saved.splitlines())

        th = str(channel.conn.send_command(
            "display snmp-agent target-host", read_timeout=30) or "")
        result["target_host_empty"] = not bool(re.search(r"\budp-domain\b", th, re.I))

        trap_all = str(channel.conn.send_command(
            "display snmp-agent trap all", read_timeout=60) or "")
        result["trap_all_line_count"] = len(trap_all.splitlines())
        result["trap_all_sha256"] = hashlib.sha256(trap_all.encode("utf-8")).hexdigest()
        result["ifnet_link_rows"] = ifnet_link_rows(trap_all)
        result["has_help_or_error"] = bool(re.search(
            r"Unrecognized command|Wrong parameter|Error:", trap_all, re.I))

        clean = all((
            result["sysname_ok"],
            not result["undo_residue_lines"],
            not result["has_target_host_in_config"],
            not result["has_notify_view"],
            result["target_host_empty"],
            not result["saved_trap_switch_lines"],
            not result["saved_has_undo_residue"],
            len(result["ifnet_link_rows"]) == 2,
            all(row["current"] == "off" for row in result["ifnet_link_rows"]),
        ))
        result["verdict"] = "clean_baseline" if clean else "needs_review"
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"[:300]
    finally:
        try:
            close_channel(channel)
        except Exception:  # noqa: BLE001
            pass

    # 任何路径都不把管理 IP 写进留档
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in ("snmp_lines", "commands")},
                     ensure_ascii=False, indent=2))
    print("\nSNMP 行：")
    for ln in result.get("snmp_lines", []):
        print("   ", ln)
    print(f"\n留档：{OUT.relative_to(ROOT)}")
    return 0 if result.get("verdict") == "clean_baseline" else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
