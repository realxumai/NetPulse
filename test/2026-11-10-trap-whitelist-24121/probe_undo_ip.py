"""实验①-d：`undo snmp-agent target-host` 的**语法定位**（`V100R006C05` / 241.21，2026-11-10）。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-whitelist-24121/probe_undo_ip.py [switch_id] [--apply]

## 为什么有这一轮

现场工程师在 console 上人工敲了（**人**用 `?` 是允许的，程序不许）：

```
undo snmp-agent target-host ?
  x.x.x.x  IP address or target host
```

⇒ 这个节点的**下一个参数是 IP**，不是 `trap` / `address` / `udp-domain`。
前六轮全被拒，是因为把关键字塞在了 IP 该在的位置——`^` 也一直钉在同一列，
说明「不是某个参数写错，是这一整段关键字都不该出现」。

## 怎么在不写设备的前提下继续问

用**故意写错的尾巴**（`zzz`）当语法探针：

- VRP 对**解析失败**的命令整条不生效（前六轮实测：六次拒绝前后 running config
  哈希 `79df24cd…dadb2ca` 一个字节没变）；
- `^` 落在哪个 token，就说明「它前面那段语法是合法的」。

所以这一段**零写入**，只读回显，却能把「IP 之后还有哪些参数」问出来。
（`?` 探针程序侧照旧禁用：对可 `<cr>` 的命令，某些版本会在补回车时真下发。）

## `--apply` 才动设备

默认**不做**真正的 `undo`。加 `--apply` 才按探针结论逐条实测「撤销 → 读回 →
恢复 → 比基线哈希」，且恢复写在 `finally` 里：中途任何失败都把 target-host 加回去，
否则这台就收不到 trap。全程**不 `save`**。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tests"))

from sqlalchemy import select                                       # noqa: E402
from sqlalchemy.orm import Session                                  # noqa: E402

from netpulse.config_push import DeviceSession                      # noqa: E402
from netpulse.crypto import load_keys                               # noqa: E402
from netpulse.db import make_engine                                 # noqa: E402
from netpulse.main import load_master, load_password                # noqa: E402
from netpulse.models import Switch                                  # noqa: E402
from netpulse.running_config import checksum_of                     # noqa: E402

ADDRESS = "192.127.32.11"
USER = "u2"
ADD = (f"snmp-agent target-host trap address udp-domain {ADDRESS} "
       f"params securityname {USER} v3 privacy")
HEAD = "undo snmp-agent target-host"

#: 零写入语法探针：尾巴全是 `zzz`，整条都不可能被执行。
PROBES = [
    f"{HEAD} {ADDRESS} zzz",                                  # IP 之后直接结束？
    f"{HEAD} {ADDRESS} params zzz",                           # 有 `params` 关键字？
    f"{HEAD} {ADDRESS} params securityname zzz",              # 有 `securityname`？
    f"{HEAD} {ADDRESS} params securityname {USER} zzz",       # `u2` 之后要 v3？
    f"{HEAD} {ADDRESS} params securityname {USER} v3 zzz",    # `v3` 之后要 privacy？
    f"{HEAD} {ADDRESS} trap zzz",                             # 复核：`trap` 仍不该在这
]

#: `--apply` 的候选顺序：按探针结论从最短往最长试，谁先真删掉谁就是答案。
APPLY = [
    f"{HEAD} {ADDRESS}",
    f"{HEAD} {ADDRESS} params securityname {USER}",
    f"{HEAD} {ADDRESS} params securityname {USER} v3",
    f"{HEAD} {ADDRESS} params securityname {USER} v3 privacy",
]


def caret_hint(output: str, command: str) -> dict:
    """从回显里把 `^` 换算成「命令的第几个字符」。换算不出来就只回原文。"""
    lines = str(output or "").splitlines()
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or set(stripped) != {"^"}:
            continue
        column = line.index("^")
        start = None
        for prev in range(idx - 1, -1, -1):
            pos = lines[prev].find("undo ")
            if pos >= 0:
                start = pos
                break
        if start is None:
            return {"caret_column": column, "offset": None, "token": None}
        offset = column - start
        token = command[offset:offset + 32] if offset >= 0 else None
        return {"caret_column": column, "offset": offset, "token": token}
    return {}


def target_lines(config: str) -> list[str]:
    return [line.strip() for line in config.splitlines()
            if line.strip().startswith("snmp-agent target-host")]


def has_target(dev) -> bool:
    return ADDRESS in target_lines(dev.read_config())


def main() -> int:
    argv = [a for a in sys.argv[1:] if not a.startswith("--")]
    apply_mode = "--apply" in sys.argv[1:]
    switch_id = int(argv[0]) if argv else 319

    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        name, firmware = switch.name, switch.firmware_version

    report: dict = {"switch_id": switch_id, "name": name, "firmware": firmware,
                    "mode": "apply" if apply_mode else "probe-only",
                    "address": ADDRESS, "user": USER,
                    "add_command": ADD, "probes": [], "applied": [], "winner": None}
    dev = DeviceSession(switch, keys, conn_timeout=30)
    restored = False
    try:
        before = dev.read_config()
        report["before_sha"] = checksum_of(before)
        report["before_targets"] = target_lines(before)
        if not report["before_targets"]:
            print("前置不成立：这台现在没有 target-host，先补上再做撤销实验。")
            return 2

        # ---- 第一段：零写入语法探针 ----
        for command in PROBES:
            entry = {"command": command}
            entry["output"] = dev.send_config_line(command)
            entry.update(caret_hint(entry["output"], command))
            report["probes"].append(entry)

        after_probe = dev.read_config()
        report["after_probe_sha"] = checksum_of(after_probe)
        report["probe_changed_config"] = report["after_probe_sha"] != report["before_sha"]
        if report["probe_changed_config"]:
            # 理论上不该发生。真发生了立刻恢复，并把这一轮判为无效。
            report["probe_diff_targets"] = target_lines(after_probe)
            dev.send_config_line(ADD)
            restored = has_target(dev)
            report["restored_after_probe"] = restored
            print(json.dumps(report, ensure_ascii=False, indent=2))
            print("\n!! 探针改动了配置，本轮结论作废，已把 target-host 加回。")
            return 3

        # ---- 第二段（仅 --apply）：真撤销 → 读回 → 恢复 ----
        if apply_mode:
            for command in APPLY:
                entry = {"command": command}
                entry["output"] = dev.send_config_line(command)
                entry.update(caret_hint(entry["output"], command))
                entry["removed"] = not has_target(dev)
                report["applied"].append(entry)
                if entry["removed"]:
                    report["winner"] = command
                    break
            if not has_target(dev):
                report["readd_output"] = dev.send_config_line(ADD)
                restored = has_target(dev)
            report["restored"] = restored
    finally:
        if not has_target(dev):
            try:
                report["rescue_output"] = dev.send_config_line(ADD)
                report["rescue_ok"] = has_target(dev)
            except Exception as exc:  # noqa: BLE001
                report["rescue_ok"] = False
                report["rescue_error"] = f"{type(exc).__name__}: {exc}"

        # 无论成败都回读一次基线：这是「零残留」唯一的证据。
        try:
            final = dev.read_config()
            report["final_sha"] = checksum_of(final)
            report["final_targets"] = target_lines(final)
            report["final_matches_baseline"] = (
                report.get("final_sha") == report.get("before_sha"))
        except Exception as exc:  # noqa: BLE001
            report["final_read_error"] = f"{type(exc).__name__}: {exc}"
        dev.close()

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
