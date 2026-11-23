"""`.27` 隔离 VLAN 下发包入册证据：创建 → 读回 → 撤除 → 哈希回基线。

只为 `config_pack.ISOLATE_VLAN_TESTED_FIRMWARES` 添加 `V200R024C00SPC500`。
**只创建/删除 VLAN 3500，不碰任何端口，不 save**；连上先比 sysname。
全程取 per-host Redis 锁，避开周期采集。

    cd backend && .venv/bin/python ../test/2026-11-20-isolate-vlan-27/probe_create.py
"""

from __future__ import annotations

import hashlib
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.host_lock import RedisHostLock, redis_client  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402

SWITCH_ID = 3172
VLAN = 3500
EXPECT_FW = "V200R024C00SPC500"
EVID = Path(__file__).resolve().parent / "evidence"

_lines: list[str] = []
_fh = None


def log(text: str) -> None:
    print(text)
    _lines.append(text)
    if _fh is not None:
        _fh.write(text + "\n")
        _fh.flush()


def sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def acquire(lock, switch_id: int, seconds: float = 150.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            if lock.try_acquire(switch_id):
                return True
        except Exception:  # noqa: BLE001
            return False
        time.sleep(2)
    return False


def main() -> int:
    global _fh
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    EVID.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    _fh = (EVID / f"c3-pack-{SWITCH_ID}-{stamp}.log").open("w", encoding="utf-8")
    keys = load_keys(load_master().decode("ascii"))
    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None:
            log("没有该交换机")
            return 1
        log(f"# {switch.ip_address}  firmware={switch.firmware_version}  sysname={switch.name}")
        log(f"# 基线 VLAN=0 -> 测试 VLAN={VLAN}  (只创建 VLAN，不碰端口)")
        if (switch.firmware_version or "") != EXPECT_FW:
            log(f"固件不符：{switch.firmware_version} != {EXPECT_FW}")
            return 1
        client = redis_client()
        lock = RedisHostLock(client) if client is not None else None
        if lock is not None and not acquire(lock, switch.id):
            log("拿不到 per-host 锁，停止")
            return 1
        channel = None
        baseline = ""
        created = False
        try:
            channel = connect(switch, keys)
            sn = channel.conn.send_command(
                "display current-configuration | include sysname").strip()
            log(f"# sysname: {sn}")
            if switch.name and switch.name.strip() not in sn:
                log("sysname 与库不符，停止")
                return 1
            baseline_text = channel.conn.send_command("display current-configuration")
            baseline = sha(baseline_text)
            log(f"# 基线 sha256={baseline}")
            before = channel.read_vlan(VLAN)
            log(f"# 创建前 display vlan {VLAN}: {'does not exist' in before.lower()}")
            saved_before = channel.conn.send_command(
                "display saved-configuration | include 3500")
            log(f"# 创建前 启动配置含 3500: {bool(saved_before.strip())}")

            out = channel.send_config_line(f"vlan batch {VLAN}")
            created = True
            log(f"# 下发 vlan batch {VLAN}: {out.strip()[:200]}")

            after = channel.read_vlan(VLAN)
            present = "does not exist" not in after.lower()
            ports_empty = "3500 common" in after and "\n3500 " in after
            log(f"# 读回 display vlan {VLAN}: present={present}")
            log(after.strip())
            mid = sha(channel.conn.send_command("display current-configuration"))
            log(f"# 创建后 sha256={mid}  changed={mid != baseline}")
            if not present or mid == baseline:
                log("创建未生效，停止")
                return 1

            out = channel.send_config_line(
                f"undo vlan batch {VLAN}", confirm_prompt="Continue?", confirm_answer="Y")
            log(f"# 撤除 undo vlan batch {VLAN}: {out.strip()[:200]}")
            created = False

            gone = "does not exist" in channel.read_vlan(VLAN).lower()
            final = sha(channel.conn.send_command("display current-configuration"))
            saved_after = channel.conn.send_command(
                "display saved-configuration | include 3500")
            log(f"# 撤除后 display vlan 不存在: {gone}")
            log(f"# 最终 sha256={final}  baseline={baseline}  match={final == baseline}")
            log(f"# 启动配置含 3500: {bool(saved_after.strip())}")
            if not gone or final != baseline or saved_after.strip():
                log("撤除后未回基线，判失败")
                return 1
            log("# 结论：创建/读回/撤除通过，哈希回基线，未 save")
            return 0
        finally:
            if channel is not None:
                try:
                    if created:
                        out = channel.send_config_line(
                            f"undo vlan batch {VLAN}",
                            confirm_prompt="Continue?", confirm_answer="Y")
                        log(f"# 兜底撤除：{out.strip()[:120]}")
                finally:
                    close_channel(channel)
            if lock is not None:
                try:
                    lock.release(switch.id)
                except Exception:  # noqa: BLE001
                    pass
            _fh.close()


if __name__ == "__main__":
    raise SystemExit(main())
