"""`.26` 试点端到端验证：真实链路事件（2026-11-08）。

**前置授权**：用户 2026-11-08 10:40 明确授权「.26 上 access 口都可以 shutdown
或 undo shutdown」。本脚本对 **G0/0/48（weixiujian，唯一的 oper=up user 口，
5 个 MAC）**做一次 `shutdown → undo shutdown`，中断窗口约 10 秒——
空口（oper=down）shutdown 不改变链路状态、不会产生 trap，只有这个口能
验证端到端。uplink（317 MAC）绝不触碰。

判据：
- listener 计数 `accepted` 与 `trap_events` 各 +2（link_down ifIndex=48、
  link_up ifIndex=48），`source_ip=192.127.241.26`；
- undo 后口回到 up（`read_port_oper_line`）；
- 复核 IFNET feature 开关仍 on（本次操作不该影响 snmp 段）。

用法（在 backend/ 下）：

    .venv/bin/python ../test/2026-11-07-link-trap-pilot/link_event_26.py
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

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.host_lock import redis_client  # noqa: E402
from netpulse.main import load_keys, load_master  # noqa: E402
from netpulse.models import Switch  # noqa: E402

SWITCH_ID = 111
EXPECT_SYSNAME = "241.26|4#3F_ICN"
EXPECT_FIRMWARE = "V200R010C00SPC600"
PORT = "GigabitEthernet0/0/48"
EXPECT_IFINDEX = 48
CONN_TIMEOUT = 30
WAIT_DOWN_SEC = 12   # link_down trap 到达窗口
WAIT_UP_SEC = 15     # undo 后链路重新协商 + link_up 到达窗口

OUT = HERE / "link-event-26.json"


def log(*parts) -> None:
    print(*parts, flush=True)


def db_snapshot():
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with engine.connect() as c:
        last_id = c.execute(text(
            "SELECT MAX(ID) FROM trap_events")).scalar() or 0
        rows = c.execute(text(
            "SELECT ID, EVENT_TYPE, PORT_IFINDEX, PORT_NAME, OUTCOME, SOURCE_IP "
            "FROM (SELECT * FROM trap_events WHERE SOURCE_IP = '192.127.241.26' "
            f"AND ID > {last_id} ORDER BY ID) WHERE ROWNUM <= 10")).mappings().fetchall() \
            if False else []
    engine.dispose()
    return last_id, rows


def listener_counts():
    r = redis_client()
    out = {}
    for k in ("packets_seen", "decoded_ok", "accepted", "ignored_type"):
        v = r.get(f"netpulse:trap:count:{k}")
        out[k] = int(v) if v else 0
    return out


def main() -> int:
    result = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "switch_id": SWITCH_ID, "port": PORT,
              "writes_sent": 0, "authorized_by": "user 2026-11-08 10:40 access 口授权"}

    # 1. 快照：trap_events 当前最大 ID + listener 计数
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with engine.connect() as c:
        base_event_id = c.execute(text("SELECT MAX(ID) FROM trap_events")).scalar() or 0
    result["base_event_id"] = base_event_id
    result["counts_before"] = listener_counts()
    log("baseline: event_id <", base_event_id, "counts:", result["counts_before"])

    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None or switch.firmware_version != EXPECT_FIRMWARE:
            print(f"定位到的不是目标设备/固件 ⇒ 拒绝：{switch}")
            return 2

    channel = None
    try:
        channel = connect(switch, keys, conn_timeout=CONN_TIMEOUT)
        sysname = str(channel.conn.send_command(
            "display current-configuration | include sysname", read_timeout=30) or "")
        if EXPECT_SYSNAME not in sysname:
            result["error"] = f"sysname 不符：{sysname!r}"
            log(result["error"])
            return 2

        oper_before = str(channel.read_port_oper_line(PORT) or "").strip()
        result["oper_before"] = oper_before[:120]
        log("口状态（before）:", oper_before[:100])

        # 2. shutdown —— 期待 link_down
        out = str(channel.send_config(PORT, "shutdown") or "")
        result["shutdown_echo"] = out.strip()[:200]
        result["writes_sent"] += 1
        bad = [m for m in ("Error", "Unrecognized", "Wrong parameter") if m in out]
        if bad:
            result["error"] = f"shutdown 被拒：{out.strip()[:200]}"
            log(result["error"])
            return 2
        log("shutdown 已发，等待", WAIT_DOWN_SEC, "秒……")
        time.sleep(WAIT_DOWN_SEC)
        result["counts_after_down"] = listener_counts()
        log("counts:", result["counts_after_down"])

        # 3. undo shutdown —— 期待 link_up；中断窗口到此为止
        out = str(channel.send_config(PORT, "undo shutdown") or "")
        result["undo_echo"] = out.strip()[:200]
        result["writes_sent"] += 1
        bad = [m for m in ("Error", "Unrecognized", "Wrong parameter") if m in out]
        if bad:
            result["error"] = f"undo shutdown 被拒：{out.strip()[:200]}"
            log(result["error"])
            return 2
        log("undo shutdown 已发，等待", WAIT_UP_SEC, "秒……")
        time.sleep(WAIT_UP_SEC)
        result["counts_after_up"] = listener_counts()
        log("counts:", result["counts_after_up"])

        oper_after = str(channel.read_port_oper_line(PORT) or "").strip()
        result["oper_after"] = oper_after[:120]
        log("口状态（after）:", oper_after[:100])

        # 4. 复核 IFNET 开关未被本次操作影响
        ta = str(channel.conn.send_command(
            "display snmp-agent trap all", read_timeout=60) or "")
        rows, feature = [], None
        for ln in ta.splitlines():
            m = re.match(r"^\s*Feature name:\s*(\S+)", ln)
            if m:
                feature = m.group(1)
            if feature and feature.upper() == "IFNET" and re.match(
                    r"^\s*link(up|down)\b", ln, re.I):
                rows.append(ln.strip())
        result["ifnet_trap_rows"] = rows
    finally:
        if channel is not None:
            close_channel(channel)

    # 5. trap_events：本脚本基线之后的新行
    with engine.connect() as c:
        new_rows = c.execute(text(
            "SELECT ID, RECEIVED_AT, EVENT_TYPE, PORT_IFINDEX, PORT_NAME, "
            "OUTCOME, REASON FROM (SELECT * FROM trap_events "
            f"WHERE ID > {base_event_id} AND SOURCE_IP = '192.127.241.26' "
            "ORDER BY ID) WHERE ROWNUM <= 10")).mappings().fetchall()
    result["new_trap_events"] = [
        {k: str(v) for k, v in r.items()} for r in new_rows]
    engine.dispose()

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved:", OUT)
    print("new trap_events:")
    for r in result["new_trap_events"]:
        print(" ", r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
