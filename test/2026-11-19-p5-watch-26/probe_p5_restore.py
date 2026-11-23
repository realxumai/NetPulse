"""P5 真机验证：`.26` 上让**阶段 2 的恢复路径**走真机。

要证明的是产品代码 `isolate_watch._restore` 本身：
VLAN 存在 → 设备侧护栏 → `port default vlan <授权 VLAN>` → 读回 → 链路 up
→ 记录 `released=True` / 看护 `restored` → 写事件与审计。

不证明的部分（明确留边界）：
- **不测自动升级 shutdown**：那会让测试口断链，风险大于收益，仍由离线用例覆盖；
- 不写生产库：事件/审计走内存 recorder；恢复目标取 `.26` 的基线 PVID 321。

安全纪律：只碰 `switches.id=111` 的 `GigabitEthernet0/0/9`；先比 sysname；
per-host Redis 锁；全程不 `save`；`finally` 恢复 PVID 并删除本次创建的 VLAN。

    cd backend && .venv/bin/python ../test/2026-11-19-p5-watch-26/probe_p5_restore.py
"""

from __future__ import annotations

import hashlib
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse import isolate_watch as iw  # noqa: E402
from netpulse.cli_feedback import parse_port_config  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.host_lock import RedisHostLock, redis_client  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402

SWITCH_ID = 111
PORT = "GigabitEthernet0/0/9"
IFINDEX = 13
AUTHORIZED = 321          # `.26` 该口的基线 PVID，本轮当「白名单授权 VLAN」
ISOLATE = 3500
FW = "V200R010C00SPC600"
MAC = "aa:bb:cc:dd:ee:01"
EVID = Path(__file__).resolve().parent / "evidence"

_lines: list[str] = []
_fh = None


def log(text: str) -> None:
    print(text)
    _lines.append(text)
    if _fh is not None:
        _fh.write(text + "\n")
        _fh.flush()


class RecorderSession:
    """`_restore` 只用 `session.add()` 写事件与审计；这里只收集，不落库。"""

    def __init__(self):
        self.rows: list = []

    def add(self, row) -> None:
        self.rows.append(row)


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


def _pvid(channel) -> int | None:
    parsed = parse_port_config(channel.read_port_config(PORT))
    return parsed.access_vlan


def main() -> int:
    global _fh
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    EVID.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    _fh = (EVID / f"p5-restore-{stamp}.log").open("w", encoding="utf-8")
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
        changed = False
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
            log(f"基线 sha256={baseline_sha}，当前 PVID={_pvid(channel)}")
            if _pvid(channel) != AUTHORIZED:
                log(f"基线 PVID 不是 {AUTHORIZED}，停止（不猜现场）")
                return 1

            # 1) 造出「已隔离」现场：VLAN 3500 + 端口 PVID
            if "does not exist" in channel.read_vlan(ISOLATE).lower():
                out = channel.send_config_line(f"vlan batch {ISOLATE}")
                vlan_created = True
                log(f"创建 VLAN {ISOLATE}：{out.strip()[:100]}")
            channel.send_config(PORT, f"port default vlan {ISOLATE}")
            changed = True
            now_pvid = _pvid(channel)
            log(f"隔离后 PVID={now_pvid}")
            if now_pvid != ISOLATE:
                log("隔离现场没造出来，停止")
                return 1

            # 2) 阶段 2 的产品恢复路径（不写生产库）
            record = SimpleNamespace(
                id=990001, switch_id=switch.id, port_ifindex=IFINDEX,
                port_name=PORT, action_taken="isolate_vlan",
                isolate_vlan_id=ISOLATE, mac_address=MAC,
                released=False, released_by=None, released_at=None)
            watch = SimpleNamespace(
                switch_id=switch.id, port_ifindex=IFINDEX,
                state=iw.STATE_ISOLATED, hold_enforce=False, updated_at=None)
            decision = iw.Decision(
                record=record, watch=watch, action=iw.ACTION_RESTORE,
                reason="whitelist_only", macs=(MAC,), unauthorized=(),
                authorized_vlan=AUTHORIZED, scans=0)
            recorder = RecorderSession()
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            result = iw._restore(recorder, switch, decision, channel, now)
            log(f"_restore: {result}")
            log(f"record.released={record.released} by={record.released_by}")
            log(f"watch.state={watch.state} hold={watch.hold_enforce}")
            log(f"recorder rows={[type(r).__name__ for r in recorder.rows]}")
            restored = _pvid(channel)
            oper = channel.read_port_oper_line(PORT)
            log(f"恢复后 PVID={restored} oper={oper.strip()}")
            ok = (result.get("result") == "success"
                  and record.released is True
                  and watch.state == iw.STATE_RESTORED
                  and restored == AUTHORIZED
                  and "down" not in oper.lower())
            log(f"判定={'PASS' if ok else 'FAIL'}")
            return 0 if ok else 1
        finally:
            if channel is not None:
                try:
                    if changed:
                        out = channel.send_config(PORT, f"port default vlan {AUTHORIZED}")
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
