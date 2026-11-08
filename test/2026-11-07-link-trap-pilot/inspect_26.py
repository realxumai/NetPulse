"""`.26` 试点的只读复核探针（2026-11-08）。

背景：pack-2（notify-view + 全局/IFNET 开关）与 pack-1（target-host）先后
`applied`，但 listener 计数里出现 2 个来自 .26 的 `ignored_type` 包，
类型没有落盘（`ignored_type` 按设计不进 `trap_events` / `recent`）。
本探针只发 `display`，从设备端 `trapbuffer` 看它到底发过什么、有没有
linkUp/linkDown——判据与 `inspect_67.py` 同款：只读、不进 system-view、
cipher 打码、结果落盘。

用法（在 backend/ 下）：

    .venv/bin/python ../test/2026-11-07-link-trap-pilot/inspect_26.py
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.main import load_keys, load_master  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.running_config import checksum_of  # noqa: E402

SWITCH_ID = 111
EXPECT_SYSNAME = "241.26|4#3F_ICN"
EXPECT_FIRMWARE = "V200R010C00SPC600"
CONN_TIMEOUT = 30  # R010 建链慢，30s 起步（firmware_profiles.min_conn_timeout_for）

OUT = HERE / "inspect-26.json"
_CIPHER_RX = re.compile(r"(cipher\s+)\S+", re.I)


def redact(text: str) -> list[str]:
    out = []
    for ln in (text or "").splitlines():
        if ln.strip():
            out.append(_CIPHER_RX.sub(r"\1<REDACTED>", ln.rstrip()))
    return out


def main() -> int:
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None or switch.firmware_version != EXPECT_FIRMWARE:
            print(f"定位到的不是目标设备/固件 ⇒ 拒绝：{switch}")
            return 2

    result = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "switch_id": SWITCH_ID, "firmware": EXPECT_FIRMWARE,
        "writes_sent": 0,
        "commands": ["display current-configuration | include sysname",
                     "display trapbuffer",
                     "display snmp-agent target-host",
                     "display snmp-agent trap all | include IFNET|link"],
    }
    channel = None
    try:
        t0 = time.monotonic()
        channel = connect(switch, keys, conn_timeout=CONN_TIMEOUT)
        result["login_seconds"] = round(time.monotonic() - t0, 2)

        sysname = str(channel.conn.send_command(
            "display current-configuration | include sysname", read_timeout=30) or "").strip()
        if EXPECT_SYSNAME not in sysname:
            result["error"] = f"sysname 不符：{sysname!r}"
            print(result["error"])
            return 2

        tb = str(channel.conn.send_command("display trapbuffer", read_timeout=30) or "")
        result["trapbuffer_lines"] = redact(tb)
        result["trapbuffer_trap_count"] = len(
            [ln for ln in tb.splitlines() if re.search(r"\btrap\b|notification", ln, re.I)])

        th = str(channel.conn.send_command(
            "display snmp-agent target-host", read_timeout=30) or "")
        result["target_host_lines"] = redact(th)

        ta = str(channel.conn.send_command(
            "display snmp-agent trap all", read_timeout=60) or "")
        rows = []
        feature = None
        for ln in ta.splitlines():
            m = re.match(r"^\s*Feature name:\s*(\S+)", ln)
            if m:
                feature = m.group(1)
            if feature and feature.upper() == "IFNET" and re.match(
                    r"^\s*link(up|down)\b", ln, re.I):
                rows.append(ln.strip())
        result["ifnet_trap_rows"] = rows

        running_snmp = str(channel.conn.send_command(
            "display current-configuration configuration snmp", read_timeout=45) or "")
        result["snmp_config_lines"] = redact(running_snmp)
        result["snmp_sha256_note"] = "running 全文哈希不打（本探针不比基线，.26 基线已按 B 拍板退役）"
    finally:
        if channel is not None:
            close_channel(channel)

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved:", OUT)
    print("trapbuffer 行数:", result["trapbuffer_trap_count"])
    print("target-host:", result["target_host_lines"][:6])
    print("ifnet rows:", result["ifnet_trap_rows"][:6])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
