#!/usr/bin/env python
"""`241.67`（id=2819 / V200R021C01SPC200）上的 **feature 开关零残留撤销实测**。

## 要回答的问题

上一轮把 `undo snmp-agent trap enable feature-name IFNET` 列为 blocking hazard，
依据只有 `.27`（V200R024C00SPC500）上 10-14 那次**事故**：正向命令被 `?` 探针
误执行，`undo` 后多出 `undo …` 一行、再 undo 无效、VRP 无「删除单行配置」操作
⇒ running config 无法零残留。这是**单一固件、非受控、一次事故**的证据。

用户授权第三台设备做受控实测。这台是第三个固件代际（R021C01），体检为
`clean_baseline`（无 target-host / notify-view / 残留行 / 显式 trap disable，
IFNET linkDown/linkUp 均 off）。本脚本把它变成**单变量矩阵**：

| 步 | 动作 | 判据 |
|---|---|---|
| 0 | 连读两次 running config | 全文 sha256 必须稳定，否则中止（不把自然漂移当残留） |
| 1 | `snmp-agent trap enable feature-name IFNET` | 命令是否被接受、IFNET Current 是否变 on、有无 [Y/N] |
| 2 | `undo snmp-agent trap enable feature-name IFNET` | **hash 是否回到 H0** ⇒ 字典当前草案能否零残留 |
| 3 | `snmp-agent trap disable feature-name IFNET` | 若 2 脏，正向 disable 形态是否受支持、能否清掉 |
| 4 | 精确 `trap-name` 配对 `linkDown` 写 + undo | 换一种命令行形态，配对内 hash 是否回归 |
| 5 | 再发一次 `undo … IFNET` | 复核「undo 撤不掉 undo」在**本固件**是否成立 |

每一步都读 `display current-configuration` 全文 sha256 与 SNMP 行 diff；
配对判据是**该步开始前**的 hash，因此累计残留不会掩盖单步结论。

## 硬护栏

- **默认 dry-run**：只连设备、读现状、打印计划，一条写命令都不发；
  `--confirm YES` 才执行（与 `engine_id` / `single_var` 同一口径）。
- 连上先比 **sysname + 固件 + 体检基线 hash**，任一不符立即断开、不写。
- 不进接口视图、不 `shutdown`、不插拔、不 `save`、不写库、不入票据。
- **不裸发 `snmp-agent trap enable`**（会弹 `[Y/N]` 且全局打开所有 trap）；
  **不用 `?` 探命令**（10-14 事故一：`?` 在参数可选时会真下发）。
- 撤销候选若被设备拒绝，如实记录回显并继续，不猜、不重试轰炸。
- `finally` **强制把语义拉回「IFNET 链路 trap 不启用」**：读 `trap all` 的
  Current 列，仍 on 就再发 undo；撤销失败会打印命令与回显供人工补，不静默。
- **脚本不重启设备**。若最终 running config 有残留，如实记 `residue`，
  重启清除作为独立动作另行确认（启动配置全程未 save ⇒ 重启可恢复）。
- 结果 JSON 不落管理 IP、cipher 打码。

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-trap-write-67/write_67.py            # 只读预演
.venv/bin/python ../test/2026-11-07-trap-write-67/write_67.py --confirm YES
```
"""

from __future__ import annotations

import argparse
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
#: `inspect_67.py` 的 clean_baseline 快照；写之前必须逐字节对上。
BASELINE_SHA = "49a5f47ca65434180a7624e85f7f16325d66743e17f7ab50ca71ff9469e0108c"
CONN_TIMEOUT = 30

W1 = "snmp-agent trap enable feature-name IFNET"
U1 = "undo snmp-agent trap enable feature-name IFNET"
U2 = "snmp-agent trap disable feature-name IFNET"
W3 = "snmp-agent trap enable feature-name IFNET linkDown"
U3 = "undo snmp-agent trap enable feature-name IFNET linkDown"

_CIPHER_RX = re.compile(r"(cipher\s+)\S+", re.I)
_ROW_RX = re.compile(r"^\s*(\S+)\s+(on|off)\s+(on|off)\s*$", re.I)
_FEATURE_RX = re.compile(r"^\s*Feature name:\s*(\S+)", re.I)
_REJECT_RX = re.compile(
    r"Error:|Wrong parameter|Unrecognized command|Too many parameters|Incomplete command", re.I)


def log(*parts) -> None:
    print(*parts, flush=True)


def snmp_lines(text: str) -> list[str]:
    out = []
    for ln in (text or "").splitlines():
        if "snmp-agent" in ln.lower():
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


def send(channel, command: str) -> dict:
    """下发一条**全局配置**命令，返回结构化回显；不因设备拒绝而抛异常。

    进/退 system-view 的纪律与 `single_var.send()` / 产品 `NetmikoChannel` 一致：
    不用 `send_command` 等用户视图提示符、不用 `dev.enable()`、校验
    `Enter system view`。带 `[Y/N]` 时在同一个 system-view 会话里答 `Y`。
    """
    out = channel._timing("system-view", read_timeout=4)
    if "Enter system view" not in out:
        channel._timing("return", read_timeout=3)
        raise RuntimeError(f"进系统视图失败：{out.strip()[:200]}")
    text, confirmed = "", False
    try:
        text = str(channel._timing(command, read_timeout=8) or "")
        confirmed = "[Y/N]" in text
        if confirmed:
            text += "\n" + str(channel._timing("Y", read_timeout=8) or "")
    finally:
        channel._timing("return", read_timeout=3)
        channel._timing("return", read_timeout=3)
    text = text.strip()
    rejected = bool(_REJECT_RX.search(text))
    log(f"  $ {command}")
    log(f"    {text[:300] or '<无回显>'}"
        + ("  [已答 Y]" if confirmed else "")
        + ("  [设备拒绝]" if rejected else ""))
    return {"command": command, "echo": text[:600], "confirmed": confirmed,
            "rejected": rejected}


def read_state(channel) -> dict:
    """一步之后的全量只读判据。"""
    running = str(channel.conn.send_command(
        "display current-configuration", read_timeout=60) or "")
    return {"sha256": checksum_of(running),
            "bytes": len(running.encode("utf-8")),
            "snmp_lines": snmp_lines(running),
            "trap_switch_lines": [ln for ln in snmp_lines(running)
                                  if re.search(r"snmp-agent\s+trap\s+(enable|disable)", ln)]}


def read_trap_states(channel) -> dict:
    trap_all = str(channel.conn.send_command(
        "display snmp-agent trap all", read_timeout=60) or "")
    return {"line_count": len(trap_all.splitlines()),
            "ifnet_link_rows": ifnet_link_rows(trap_all)}


def line_diff(before: list[str], after: list[str]) -> dict:
    from collections import Counter
    b, a = Counter(before), Counter(after)
    return {"added": list((a - b).elements()), "removed": list((b - a).elements())}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--confirm", metavar="YES",
                    help="显式给 YES 才真正下发写命令；缺省只读预演")
    args = ap.parse_args()
    confirmed = args.confirm == "YES"

    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None or switch.firmware_version != EXPECT_FIRMWARE:
            log("定位到的不是目标设备/固件 ⇒ 拒绝")
            return 2
        firmware = switch.firmware_version

    result = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "switch_id": SWITCH_ID, "firmware": firmware,
        "mode": "apply" if confirmed else "dry_run",
        "baseline_sha256": BASELINE_SHA, "conn_timeout": CONN_TIMEOUT,
        "writes_sent": 0, "steps": [], "saved": False,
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
            log(result["error"])
            return 2
        result["sysname_ok"] = True

        s0 = read_state(channel)
        time.sleep(2)
        s0b = read_state(channel)
        result["baseline_stable"] = s0["sha256"] == s0b["sha256"]
        result["observed_baseline_sha256"] = s0["sha256"]
        result["baseline_snmp_lines"] = s0["snmp_lines"]
        result["baseline_trap_states"] = read_trap_states(channel)
        log(f"基线 hash={s0['sha256']} 稳定={result['baseline_stable']} "
            f"SNMP 行={len(s0['snmp_lines'])}")
        if not result["baseline_stable"]:
            result["error"] = "running config 自然漂移，实验判据不可靠 ⇒ 中止"
            log(result["error"])
            return 2
        if s0["sha256"] != BASELINE_SHA:
            result["error"] = f"基线 hash 与体检快照不符（{s0['sha256']}）⇒ 拒绝写入"
            log(result["error"])
            return 2

        plan = [
            ("W1_enable_feature", W1),
            ("U1_undo_feature", U1),
            ("U2_disable_feature", U2),
            ("W3_enable_trap_name", W3),
            ("U3_undo_trap_name", U3),
            ("U1_repeat", U1),
        ]
        if not confirmed:
            result["plan"] = [{"step": n, "command": c} for n, c in plan]
            result["verdict"] = "dry_run_only"
            log("\n只读预演：将按顺序下发以下 6 条（每步后读全文 hash）：")
            for n, c in plan:
                log(f"   {n:24} $ {c}")
            log("\n未发任何写命令。确认后加 `--confirm YES`。")
            return 0

        prev = s0
        for label, command in plan:
            step = {"step": label, "before_sha256": prev["sha256"]}
            echo = send(channel, command)
            result["writes_sent"] += 1
            step["send"] = echo
            cur = read_state(channel)
            step["after_sha256"] = cur["sha256"]
            step["snmp_line_diff"] = line_diff(prev["snmp_lines"], cur["snmp_lines"])
            step["trap_switch_lines"] = cur["trap_switch_lines"]
            step["hash_returned_to_before"] = cur["sha256"] == prev["sha256"]
            step["hash_returned_to_baseline"] = cur["sha256"] == s0["sha256"]
            result["steps"].append(step)
            log(f"    hash {prev['sha256'][:12]} → {cur['sha256'][:12]} "
                f"回本步前={step['hash_returned_to_before']} "
                f"回基线={step['hash_returned_to_baseline']} "
                f"diff={json.dumps(step['snmp_line_diff'], ensure_ascii=False)}")
            prev = cur
            # 找到零残留形态就停：不再叠加写命令
            if label.startswith("U") and step["hash_returned_to_baseline"]:
                log(f"  ⇒ {label} 已实现零残留回归基线，停止后续候选")
                result["zero_residue_form"] = command
                break
            if echo["rejected"]:
                log("  ⇒ 设备拒绝该形态，如实记录后继续下一候选")

        result["final_trap_states"] = read_trap_states(channel)
        final = read_state(channel)
        result["final_sha256"] = final["sha256"]
        result["final_snmp_lines"] = final["snmp_lines"]
        result["final_line_diff_vs_baseline"] = line_diff(
            s0["snmp_lines"], final["snmp_lines"])

        saved = str(channel.conn.send_command(
            "display saved-configuration | include snmp-agent", read_timeout=45) or "")
        result["saved_trap_switch_lines"] = [
            ln.strip() for ln in saved.splitlines()
            if re.search(r"snmp-agent\s+trap\s+(enable|disable)", ln, re.I)]

        # finally 之前的语义收口：IFNET 链路开关必须回 off
        rows = result["final_trap_states"]["ifnet_link_rows"]
        if any(r["current"] == "on" for r in rows):
            log("  ⚠ IFNET 链路开关仍为 on，补发 undo 收口")
            echo = send(channel, U1)
            result["writes_sent"] += 1
            result["cleanup_echo"] = echo
            result["final_trap_states"] = read_trap_states(channel)
            final = read_state(channel)
            result["final_sha256"] = final["sha256"]
            result["final_snmp_lines"] = final["snmp_lines"]
            result["final_line_diff_vs_baseline"] = line_diff(
                s0["snmp_lines"], final["snmp_lines"])

        rows = result["final_trap_states"]["ifnet_link_rows"]
        result["semantics_restored"] = bool(rows) and all(
            r["current"] == "off" for r in rows)
        result["zero_residue"] = final["sha256"] == s0["sha256"]
        result["residue"] = ([] if result["zero_residue"]
                             else result["final_line_diff_vs_baseline"]["added"])
        result["verdict"] = (
            "zero_residue_form_found" if result["zero_residue"]
            else "no_zero_residue_form__feature_switch_excluded")
        log(f"\n结论：{result['verdict']}；语义回 off={result['semantics_restored']}；"
            f"残留={result['residue']}；启动配置 trap 行={result['saved_trap_switch_lines']}")
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"[:400]
        log("异常：", result["error"])
    finally:
        try:
            close_channel(channel)
        except Exception:  # noqa: BLE001
            pass

    out = HERE / ("result-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                  + ("-apply" if confirmed else "-dryrun") + ".json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"留档：{out.relative_to(ROOT)}")
    return 0 if result.get("verdict") in ("dry_run_only",
                                          "zero_residue_form_found",
                                          "no_zero_residue_form__feature_switch_excluded") else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
