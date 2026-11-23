"""P3 真机验证：`.26` 上跑产品执行器做一次「划入隔离 VLAN → 读回 → 恢复」。

**目的不是再造一遍设备实验**，而是让 2026-11-19 恢复的产品代码走真机：

1. `enforce_exec.execute(..., requested_action='isolate_vlan', target_vlan=3500)`
   读到 `.26` 的端口原文 → 下发 `port default vlan 3500` → 回显 → 读回
   `access_vlan=3500` → 判链路仍 up → 返回 success（落库走内存 recorder，不写库）；
2. 用**产品采集解析器**（`walk_side_columns` + `parse_bridge_ifindex/parse_pvid`）
   读回实时 PVID，确认是 3500；
3. 恢复原 PVID、删除本次创建的 VLAN 3500，running-config 哈希回基线。

安全纪律（照 `test/2026-11-19-isolate-vlan-26/probe_isolate.py`）：

- **不 `save`**：没保存的配置重启即失效；
- 只碰 `switches.id=111`（`.26`）的 `GigabitEthernet0/0/9`；
- 连上先比 sysname；
- 任何一步失败都 `finally` 恢复 PVID 与 VLAN；
- 全程取 per-host Redis 锁，避开采集。

    cd backend && .venv/bin/python ../test/2026-11-19-p3-isolate-26/probe_p3.py
"""

from __future__ import annotations

import hashlib
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.checks import DOT1Q_PVID  # noqa: E402
from netpulse.collect_columns import (  # noqa: E402
    parse_bridge_ifindex, parse_pvid, walk_side_columns,
)
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_exec import execute  # noqa: E402
from netpulse.enforce_plan import Decision  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.host_lock import RedisHostLock, redis_client  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.snmp_source import BRIDGE_BASE_PORT_IFINDEX  # noqa: E402

SWITCH_ID = 111
PORT = "GigabitEthernet0/0/9"
IFINDEX = 13
ORIGINAL = 321
ISOLATE = 3500
FW = "V200R010C00SPC600"
EVID = Path(__file__).resolve().parent / "evidence"

_lines: list[str] = []
_fh = None


def log(text: str) -> None:
    print(text)
    _lines.append(text)
    if _fh is not None:
        _fh.write(text + "\n")
        _fh.flush()


class Recorder:
    """`execute` 的落库回调：只记录，不写库。"""

    def __init__(self):
        self.kinds: list[str] = []
        self.payloads: list[dict] = []

    def __call__(self, kind: str, payload: dict):
        self.kinds.append(kind)
        self.payloads.append(dict(payload))
        return len(self.kinds)


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _acquire(lock, switch_id: int, seconds: float = 120.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            if lock.try_acquire(switch_id):
                return True
        except Exception:  # noqa: BLE001
            return False
        time.sleep(2)
    return False


def _read_pvid(switch, keys) -> tuple[int | None, dict]:
    creds = _probe_credentials(keys, switch)
    blob = walk_side_columns(
        creds, columns=(
            ("pvid_qbridge", DOT1Q_PVID),
            ("bridge_ifindex", BRIDGE_BASE_PORT_IFINDEX),
        ))
    bridges = parse_bridge_ifindex(blob)
    rows = parse_pvid(blob, bridges)
    item = next((row for row in rows if row["port_ifindex"] == IFINDEX), None)
    return (item["pvid"] if item else None), {"bridge": len(bridges), "rows": len(rows)}


def main() -> int:
    global _fh
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    EVID.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    _fh = (EVID / f"p3-{stamp}.log").open("w", encoding="utf-8")
    keys = load_keys(load_master().decode("ascii"))
    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None:
            log("没有 id=111")
            return 1
        if (switch.firmware_version or "") != FW:
            log(f"固件已变：{switch.firmware_version}，本脚本基于 {FW}，停止")
            return 1
        client = redis_client()
        lock = RedisHostLock(client) if client is not None else None
        if lock is not None and not _acquire(lock, switch.id):
            log("拿不到 per-host 锁（采集正忙），停止")
            return 1
        channel = None
        baseline_sha = ""
        pvid_changed = False
        attempted = False
        vlan_created = False
        try:
            channel = connect(switch, keys)
            sn = channel.conn.send_command(
                "display current-configuration | include sysname")
            log(f"# sysname: {sn.strip()}")
            if switch.name and switch.name.strip() not in sn:
                log("sysname 与库不符，停止")
                return 1
            baseline = channel.conn.send_command("display current-configuration")
            baseline_sha = _sha(baseline)
            log(f"基线 sha256={baseline_sha}")

            decision = Decision(
                mac="aa:bb:cc:dd:ee:01", switch_id=switch.id,
                port_ifindex=IFINDEX, port_name=PORT, port_role="user",
                kind="enqueue", reason="queued", policy_id=1,
                requested_action="isolate_vlan", action_taken="isolate_vlan",
                target_vlan=ISOLATE)

            # 1) VLAN 3500：不存在才创建（不 save）
            vlan_text = channel.read_vlan(ISOLATE)
            if "does not exist" in vlan_text.lower():
                out = channel.send_config_line(f"vlan batch {ISOLATE}")
                vlan_created = True
                log(f"创建 VLAN {ISOLATE}：{out.strip()[:120]}")
            else:
                log(f"VLAN {ISOLATE} 已存在（本次不删除它）")
            after = channel.read_vlan(ISOLATE)
            if "does not exist" in after.lower():
                log("VLAN 创建后仍不存在，停止")
                return 1

            # 2) 产品执行器：隔离
            rec = Recorder()
            attempted = True
            result = execute(decision, channel=channel, operator="p3-probe",
                             now=datetime.now(timezone.utc).replace(tzinfo=None),
                             persist=rec, firmware=switch.firmware_version,
                             port_role="user", dry_run=False)
            pvid_changed = result.result == "success"
            log(f"execute: result={result.result} reason={result.reason} "
                f"commands={result.commands}")
            log(f"recorder: {rec.kinds} {rec.payloads[-1] if rec.payloads else ''}")
            if result.result != "success":
                log("隔离未成功，进入恢复")
                return 1

            # 3) 链路 + 实时 PVID（产品解析器）
            oper = channel.read_port_oper_line(PORT)
            log(f"oper line: {oper.strip()}")
            pvid, meta = _read_pvid(switch, keys)
            log(f"SNMP PVID: {pvid} (bridge={meta['bridge']}, rows={meta['rows']})")
            if pvid != ISOLATE:
                log(f"PVID 读回 {pvid} != {ISOLATE}，判失败")
                return 1
            return 0
        finally:
            if channel is not None:
                try:
                    if attempted or pvid_changed:
                        out = channel.send_config(PORT, f"port default vlan {ORIGINAL}")
                        log(f"恢复 PVID：{out.strip()[:100]}")
                    if vlan_created:
                        out = channel.send_config_line(
                            f"undo vlan batch {ISOLATE}",
                            confirm_prompt="Continue?", confirm_answer="Y")
                        log(f"删除 VLAN {ISOLATE}：{out.strip()[:100]}")
                    final = channel.conn.send_command("display current-configuration")
                    final_sha = _sha(final)
                    log(f"最终 sha256={final_sha} baseline={baseline_sha} "
                        f"match={final_sha == baseline_sha}")
                finally:
                    close_channel(channel)
            if lock is not None:
                try:
                    lock.release(int(switch.id))
                except Exception:  # noqa: BLE001
                    pass
            _fh.close()


if __name__ == "__main__":
    raise SystemExit(main())
