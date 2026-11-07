#!/usr/bin/env python
"""`241.67` 重启清除实验残留（**不保存配置**）+ 重启后只读复核。

## 用户授权

实验在 running config 留下 1 行 `undo snmp-agent trap enable feature-name IFNET`
（VRP 无删除单行操作，再 `undo` 无效）。用户明确授权在维护窗口重启清除。
启动配置全程 `save` 未执行、`display saved-configuration | include snmp-agent trap`
为空、`display startup` 的 next startup 是 `flash:/vrpcfg.zip`。

## 为什么必须是 `reboot fast`

华为 S300/S500/S5700/S6700 **V200R021C00/C01 命令参考**（本设备正是
V200R021C01SPC200）写明：

- `reboot [ fast | save diagnostic-information ]`
- `fast`：**"Fast restarts the device. In fast restart mode, the configuration
  file is not saved."** 且 "restart quickly without displaying any message"
- 普通 `reboot` 在 running 与 saved 不一致时会提示
  `Warning: All the configuration will be saved to the next startup
  configuration. Continue? [y/n]:` —— **答 Y 会把残留写进启动配置**，
  从此永久固化。这正是本次必须避开的坑。

脚本对 `reboot fast` 的首批回显做严格判读：出现任何「保存配置」语义立即
答 `n` 取消并中止；出现 `Continue? [y/n]` 才答 `y`；出现 Error/Unrecognized
立即中止。**绝不向普通 `reboot` 的保存提示答 Y。**

## 护栏

- `--confirm REBOOT` 才执行（用户已授权，脚本仍自保护）。
- 重启前只读复核：hash 必须等于实验后 `1bb335d5…`、残留有且仅有那一行、
  saved 无 trap 行、sysname 正确。任一不符立即拒绝。
- 只用 `reboot fast`，**不执行 `save`**、不执行 `reset saved-configuration`、
  不碰端口、不改任何其它配置。
- 重启后只读复核：running hash 必须回到体检基线 `49a5f47c…`、
  12 行 SNMP、无残留、无 target-host/notify-view、IFNET link 开关 off/off、
  saved 干净。
- 结果 JSON 不落管理 IP，cipher 打码；重启等待期间的探测 IP 只在内存里。

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-trap-write-67/reboot_67.py                  # 只读预演
.venv/bin/python ../test/2026-11-07-trap-write-67/reboot_67.py --confirm REBOOT
```
"""

from __future__ import annotations

import argparse
import json
import re
import socket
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
BASELINE_SHA = "49a5f47ca65434180a7624e85f7f16325d66743e17f7ab50ca71ff9469e0108c"
RESIDUE_SHA = "1bb335d5a624e029152b052916476df942aa0243dddbe30fa82dd0143aa5b1c7"
RESIDUE_LINE = "undo snmp-agent trap enable feature-name IFNET"

OUT = HERE / "reboot-67.json"
_CIPHER_RX = re.compile(r"(cipher\s+)\S+", re.I)
_SAVE_HINT_RX = re.compile(
    r"will be saved|save the configuration|save configuration|saved to the next startup", re.I)
_REJECT_RX = re.compile(r"Error:|Unrecognized command|Wrong parameter|Too many parameters", re.I)


def log(*parts) -> None:
    print(*parts, flush=True)


def snmp_lines(text: str) -> list[str]:
    return [_CIPHER_RX.sub(r"\1<REDACTED>", ln.strip())
            for ln in (text or "").splitlines() if "snmp-agent" in ln.lower()]


def read_state(channel) -> dict:
    cfg = str(channel.conn.send_command(
        "display current-configuration", read_timeout=50) or "")
    lines = snmp_lines(cfg)
    return {"sha256": checksum_of(cfg), "bytes": len(cfg.encode("utf-8")),
            "snmp_lines": lines,
            "residue_lines": [ln for ln in lines
                              if ln.lower().startswith("undo snmp-agent trap enable")],
            "has_target_host": any("target-host" in ln for ln in lines),
            "has_notify_view": any("notify-view" in ln for ln in lines)}


def read_trap_states(channel) -> list[dict]:
    ta = str(channel.conn.send_command(
        "display snmp-agent trap all", read_timeout=90) or "")
    feature, rows = None, []
    for ln in ta.splitlines():
        m = re.match(r"^\s*Feature name:\s*(\S+)", ln, re.I)
        if m:
            feature = m.group(1)
            continue
        if (feature or "").upper() != "IFNET":
            continue
        r = re.match(r"^\s*(\S+)\s+(on|off)\s+(on|off)\s*$", ln, re.I)
        if r and r.group(1).lower() in ("linkup", "linkdown"):
            rows.append({"name": r.group(1), "default": r.group(2).lower(),
                         "current": r.group(3).lower()})
    return rows


def wait_for_ssh(ip: str, deadline_sec: int = 360) -> dict:
    """重启期间轮询 TCP 22；通了再等 SSH 服务就绪，不在留档里写 IP。"""
    started = time.monotonic()
    attempts = 0
    tcp_open_at = None
    while time.monotonic() - started < deadline_sec:
        attempts += 1
        sk = socket.socket()
        sk.settimeout(3)
        try:
            sk.connect((ip, 22))
            if tcp_open_at is None:
                tcp_open_at = round(time.monotonic() - started, 1)
                log(f"  TCP 22 恢复（第 {attempts} 次探测，{tcp_open_at}s）")
                time.sleep(20)  # 给 SSH 服务与配置加载留时间
                return {"tcp_open_at_sec": tcp_open_at, "attempts": attempts,
                        "elapsed_sec": round(time.monotonic() - started, 1)}
        except Exception:  # noqa: BLE001
            pass
        finally:
            sk.close()
        time.sleep(10)
    return {"tcp_open_at_sec": None, "attempts": attempts,
            "elapsed_sec": round(time.monotonic() - started, 1)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--confirm", metavar="REBOOT",
                    help="显式给 REBOOT 才真正重启；缺省只读预演")
    args = ap.parse_args()
    confirmed = args.confirm == "REBOOT"

    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None or switch.firmware_version != EXPECT_FIRMWARE:
            log("定位到的不是目标设备/固件 ⇒ 拒绝")
            return 2
        ip_address = switch.ip_address  # 只在内存里用，不写留档
        firmware = switch.firmware_version

    result = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "switch_id": SWITCH_ID, "firmware": firmware,
              "mode": "reboot" if confirmed else "dry_run",
              "command": "reboot fast", "save_executed": False,
              "expected_baseline_sha256": BASELINE_SHA}
    channel = None
    try:
        channel = connect(switch, keys, conn_timeout=30)
        sysname = str(channel.conn.send_command(
            "display current-configuration | include sysname", read_timeout=30) or "")
        if EXPECT_SYSNAME not in sysname:
            result["error"] = f"sysname 不符：{sysname.strip()!r}"
            log(result["error"])
            return 2

        before = read_state(channel)
        result["before"] = before
        saved = str(channel.conn.send_command(
            "display saved-configuration | include snmp-agent trap", read_timeout=45) or "")
        result["saved_trap_lines_before"] = [ln.strip() for ln in saved.splitlines()
                                             if "snmp-agent" in ln.lower()]
        startup = str(channel.conn.send_command("display startup", read_timeout=30) or "")
        result["next_startup_config"] = [
            ln.strip() for ln in startup.splitlines()
            if "Next startup saved-configuration file" in ln]

        guards = {
            "hash_is_experiment_residue": before["sha256"] == RESIDUE_SHA,
            "only_expected_residue": before["residue_lines"] == [RESIDUE_LINE],
            "saved_clean": not result["saved_trap_lines_before"],
            "no_target_host": not before["has_target_host"],
            "no_notify_view": not before["has_notify_view"],
        }
        result["guards"] = guards
        log(f"重启前：hash={before['sha256'][:12]} 残留={before['residue_lines']} "
            f"saved={result['saved_trap_lines_before']} 护栏={guards}")
        if not all(guards.values()):
            result["error"] = "重启前护栏不全过 ⇒ 拒绝重启"
            log(result["error"])
            return 2
        if not confirmed:
            result["verdict"] = "dry_run_only"
            log("\n只读预演：确认后将发 `reboot fast`（不保存配置），"
                "答 `Continue? [y/n]` 的 y，然后等 SSH 恢复并复核 hash。")
            log("未执行任何重启。")
            return 0

        # ---- 唯一一条动作命令：`reboot fast`，绝不发普通 `reboot` ----
        conn = channel.conn
        conn.write_channel("reboot fast\n")
        buf = ""
        answered = False
        aborted = None
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            time.sleep(0.5)
            try:
                buf += conn.read_channel() or ""
            except Exception:  # noqa: BLE001
                break
            low = buf.lower()
            if _SAVE_HINT_RX.search(buf):
                try:
                    conn.write_channel("n\n")
                except Exception:  # noqa: BLE001
                    pass
                aborted = "设备提示将保存配置 ⇒ 已答 n 取消，fast 未生效，中止"
                break
            if _REJECT_RX.search(buf):
                aborted = f"设备拒绝 `reboot fast`：{buf.strip()[:200]}"
                break
            if "[y/n]" in low and not answered:
                conn.write_channel("y\n")
                answered = True
                log("  设备要求 Continue? [y/n]，已答 y（未出现保存提示）")
                break
        result["reboot_echo"] = buf.strip()[:800]
        result["continue_answered_y"] = answered
        if aborted:
            result["error"] = aborted
            log("中止：", aborted)
            return 2
        log(f"  reboot fast 回显：{result['reboot_echo'][:300] or '<无回显>'}")
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"[:400]
        log("异常：", result["error"])
    finally:
        try:
            close_channel(channel)
        except Exception:  # noqa: BLE001
            pass

    if not confirmed:
        result["verdict"] = "dry_run_only"
    elif result.get("error"):
        pass  # 已在上面中止
    else:
        result["wait"] = wait_for_ssh(ip_address)
        if result["wait"]["tcp_open_at_sec"] is None:
            result["error"] = "等待 360s 后 TCP 22 仍未恢复 ⇒ 需现场检查"
            log(result["error"])
        else:
            # 重启后复核：新建连接，只在内存里用 IP
            for attempt in range(1, 4):
                ch2 = None
                try:
                    ch2 = connect(switch, keys, conn_timeout=30)
                    after = read_state(ch2)
                    rows = read_trap_states(ch2)
                    saved2 = str(ch2.conn.send_command(
                        "display saved-configuration | include snmp-agent trap",
                        read_timeout=45) or "")
                    result["after"] = after
                    result["ifnet_link_rows_after"] = rows
                    result["saved_trap_lines_after"] = [
                        ln.strip() for ln in saved2.splitlines()
                        if "snmp-agent" in ln.lower()]
                    result["hash_back_to_baseline"] = after["sha256"] == BASELINE_SHA
                    result["residue_cleared"] = not after["residue_lines"]
                    result["semantics_off"] = bool(rows) and all(
                        r["current"] == "off" for r in rows)
                    result["verdict"] = (
                        "baseline_restored" if all((
                            result["hash_back_to_baseline"],
                            result["residue_cleared"],
                            len(after["snmp_lines"]) == 12,
                            not after["has_target_host"],
                            not after["has_notify_view"],
                            result["semantics_off"],
                            not result["saved_trap_lines_after"],
                        )) else "post_reboot_drift")
                    log(f"重启后 hash={after['sha256'][:12]} "
                        f"回基线={result['hash_back_to_baseline']} "
                        f"残留={after['residue_lines']} IFNET={rows} "
                        f"⇒ {result['verdict']}")
                    break
                except Exception as exc:  # noqa: BLE001
                    log(f"  重启后第 {attempt} 次复核连接失败：{type(exc).__name__}")
                    time.sleep(20)
                finally:
                    try:
                        close_channel(ch2)
                    except Exception:  # noqa: BLE001
                        pass
            else:
                result["error"] = "重启后三次复核连接均失败 ⇒ 需现场检查"

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"留档：{OUT.relative_to(ROOT)}")
    return 0 if result.get("verdict") in ("dry_run_only", "baseline_restored") else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
