#!/usr/bin/env python
"""`write_67.py` 首跑被外层 `timeout 300` 以 SIGTERM 打断后的**补完 + 复核**。

## 为什么单独一个脚本

首跑每步都要读 `display current-configuration` 全文（7.7KB）与两次
1309 行的 `display snmp-agent trap all`，5 步累计超过 300s；外层 SIGTERM
不会给 Python 跑 `finally` 的机会（上一轮 `.26` 实验同一坑）。实测打断点在
第 4 个候选之后、第 5 个之前。独立只读复核确认：

- running hash `1bb335d5…` == 首跑 U1 之后的值 ⇒ 后两条被拒绝的命令
  **没有改动配置**，SIGTERM 时也没有半条命令挂在设备上；
- 多出 `undo snmp-agent trap enable feature-name IFNET`，语义 = 不启用；
- `trap all` 的 IFNET `linkDown/linkUp` 均 `off/off`，`saved` 无 trap 行
  ⇒ 设备不会发 trap、启动配置干净、重启可恢复。

本脚本只补最后两个候选中的 **U1_repeat**（复核「undo 撤不掉 undo」在
R021C01 是否同样成立），并把 U3 改成只读结论（W3 已被设备以
`Too many parameters` 拒绝，没有前置状态可撤，再发只会多一条被拒回显）。
全程 1 条写命令、3 条快读，不会撞外层超时。

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-trap-write-67/finish_67.py
```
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

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.main import load_keys, load_master  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.running_config import checksum_of  # noqa: E402

SWITCH_ID = 2819
EXPECT_SYSNAME = "241.67|4#1F_LT"
U1 = "undo snmp-agent trap enable feature-name IFNET"
BASELINE_SHA = "49a5f47ca65434180a7624e85f7f16325d66743e17f7ab50ca71ff9469e0108c"
AFTER_U1_SHA = "1bb335d5a624e029152b052916476df942aa0243dddbe30fa82dd0143aa5b1c7"

OUT = HERE / "finish-67.json"
_CIPHER_RX = re.compile(r"(cipher\s+)\S+", re.I)


def log(*parts) -> None:
    print(*parts, flush=True)


def snmp_lines(text: str) -> list[str]:
    return [_CIPHER_RX.sub(r"\1<REDACTED>", ln.strip())
            for ln in (text or "").splitlines() if "snmp-agent" in ln.lower()]


def read_state(channel) -> dict:
    cfg = str(channel.conn.send_command(
        "display current-configuration", read_timeout=45) or "")
    lines = snmp_lines(cfg)
    return {"sha256": checksum_of(cfg), "snmp_lines": lines,
            "trap_switch_lines": [ln for ln in lines if re.search(
                r"snmp-agent\s+trap\s+(enable|disable)|undo snmp-agent trap enable", ln, re.I)]}


def main() -> int:
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None:
            return 2

    result = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "switch_id": SWITCH_ID, "firmware": switch.firmware_version,
              "baseline_sha256": BASELINE_SHA, "writes_sent": 0}
    channel = None
    try:
        t0 = time.monotonic()
        channel = connect(switch, keys, conn_timeout=30)
        result["login_seconds"] = round(time.monotonic() - t0, 2)
        sysname = str(channel.conn.send_command(
            "display current-configuration | include sysname", read_timeout=30) or "")
        if EXPECT_SYSNAME not in sysname:
            result["error"] = f"sysname 不符：{sysname.strip()!r}"
            log(result["error"])
            return 2

        before = read_state(channel)
        result["before"] = before
        log(f"补跑前 hash={before['sha256']}")
        if before["sha256"] != AFTER_U1_SHA:
            result["error"] = "与首跑 U1 之后的 hash 不符，状态已变 ⇒ 拒绝补写"
            log(result["error"])
            return 2

        # 唯一一条写命令：再发一次 undo，复核「undo 撤不掉 undo」
        out = channel._timing("system-view", read_timeout=4)
        if "Enter system view" not in out:
            channel._timing("return", read_timeout=3)
            raise RuntimeError("进系统视图失败")
        try:
            echo = str(channel._timing(U1, read_timeout=8) or "").strip()
        finally:
            channel._timing("return", read_timeout=3)
            channel._timing("return", read_timeout=3)
        result["writes_sent"] = 1
        result["undo_repeat"] = {"command": U1, "echo": echo[:400]}
        log(f"  $ {U1}\n    {echo[:300] or '<无回显>'}")

        after = read_state(channel)
        result["after"] = after
        result["hash_unchanged"] = after["sha256"] == before["sha256"]
        result["undo_cannot_undo_undo"] = (
            result["hash_unchanged"] and any(
                ln.lower().startswith("undo snmp-agent trap enable")
                for ln in after["snmp_lines"]))
        log(f"补跑后 hash={after['sha256']} 未变={result['hash_unchanged']} "
            f"⇒ undo 撤不掉 undo={result['undo_cannot_undo_undo']}")

        saved = str(channel.conn.send_command(
            "display saved-configuration | include snmp-agent", read_timeout=45) or "")
        result["saved_trap_lines"] = [ln.strip() for ln in saved.splitlines()
                                     if re.search(r"trap\s+(enable|disable)", ln, re.I)]
        result["zero_residue"] = after["sha256"] == BASELINE_SHA
        result["residue"] = ([] if result["zero_residue"] else [
            ln for ln in after["snmp_lines"]
            if ln.lower().startswith("undo snmp-agent trap enable")])
        result["verdict"] = ("zero_residue_form_found" if result["zero_residue"]
                             else "no_zero_residue_form__feature_switch_excluded")
        result["recovery_options"] = [
            "不 save 的前提下重启设备 ⇒ 启动配置无 trap 行，running config 回基线",
            "保留残留行：语义等价（不启用 IFNET trap），但 running config 多 1 行",
        ]
        log(f"结论：{result['verdict']}；残留={result['residue']}；"
            f"启动配置 trap 行={result['saved_trap_lines']}")
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"[:300]
        log("异常：", result["error"])
    finally:
        try:
            close_channel(channel)
        except Exception:  # noqa: BLE001
            pass

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"留档：{OUT.relative_to(ROOT)}")
    return 0 if result.get("verdict") else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
