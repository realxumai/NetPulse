"""820（241.22）实测 pack-2 的 group 行：加 `notify-view` → 读回 → 撤销回基线（§30.25）。

## 只做一条，因为另一条撤不掉

pack-2 在这台上本来会发两条：

```
snmp-agent group v3 nms01 privacy  read-view HWview notify-view HWview   ← 本脚本
snmp-agent trap enable feature-name IFNET                                ← 不做（见下）
```

第二条的撤销形态在**两代固件上都已否证**（`undo … feature-name IFNET` 留不可再撤的行，
正向还原也没回基线），零残留只剩「不 save 重启」——生产交换机不能随手重启，
按纪律**不在干净台上重跑已否证的撤销**。所以本脚本只做第一条：
它可零残留、可逐字节验证，是这代固件能给出的最强证据。

第二条要不要做、什么时候做，由人单独决定（它会把 IFNET 打开，running 多出行）。

## 纪律

- **一步一条命令，每步换一条新登录再读回**：同一会话连发多条 + 长输出会让缓冲区错位，
  本项目为此误判过一次（V7 §30.21）。
- 撤销 = 正向下发**原 group 行**（`.26` 五次验证过这个语义），不是 `undo`。
- **不 save**：不动启动配置，最坏情况重启即回。
- `--apply` 才真写；不带参数只打印将要发的命令。

## 用法

    cd backend
    .venv/bin/python ../test/2026-11-10-trap-24122-why-refused/apply_group_notify_view.py 820          # 只打印
    .venv/bin/python ../test/2026-11-10-trap-24122-why-refused/apply_group_notify_view.py 820 --apply  # 真写
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                      # noqa: E402
from sqlalchemy.orm import Session                                 # noqa: E402

from netpulse.config_push import DeviceSession                     # noqa: E402
from netpulse.crypto import load_keys                              # noqa: E402
from netpulse.db import make_engine                                # noqa: E402
from netpulse.main import load_master, load_password               # noqa: E402
from netpulse.models import Switch                                 # noqa: E402
from netpulse.running_config import checksum_of                    # noqa: E402

UPTIME_RX = re.compile(r"uptime is\s+(.+?)\s*$", re.I | re.M)
GROUP_RX = re.compile(r"^\s*(snmp-agent group\b.*)$", re.M)
USER = "u2"


def group_lines(text: str) -> list[str]:
    return [m.group(1).strip() for m in GROUP_RX.finditer(text or "")]


def open_session(switch, keys):
    return DeviceSession(switch, keys, conn_timeout=30)


def read_state(switch, keys) -> dict:
    """**一次登录只读一次**：uptime + 整份 running 哈希 + group 行。"""
    dev = open_session(switch, keys)
    try:
        version = str(dev.channel.conn.send_command("display version", read_timeout=30))
        found = UPTIME_RX.search(version)
        text = dev.read_config()
        return {
            "uptime": found.group(1).strip() if found else None,
            "sha": checksum_of(text),
            "group_lines": group_lines(text),
        }
    finally:
        dev.close()


def rebooted(uptime: str | None) -> bool:
    """从 `uptime is …` 判「是不是刚重启过」。

    **不要拿 uptime 字符串直接比**：它按分钟走（`7 hours, 27 minutes` →
    `7 hours, 29 minutes`），一分钟的差就足以让「相等」判据为假，
    于是好端端的零残留被写成「重启过」。只看粗粒度：出现 week/day 就肯定没重启；
    只有分钟且 <10 才是重启嫌疑。
    """
    if not uptime:
        return False
    low = uptime.lower()
    if "week" in low or "day" in low:
        return False
    hours = re.search(r"(\d+)\s*hour", low)
    if hours and int(hours.group(1)) > 0:
        return False
    minutes = re.search(r"(\d+)\s*minute", low)
    return bool(minutes) and int(minutes.group(1)) < 10


def main() -> int:
    switch_id = int([a for a in sys.argv[1:] if a.isdigit()][0]) if any(
        a.isdigit() for a in sys.argv[1:]) else 820
    apply = "--apply" in sys.argv

    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        name, firmware = switch.name, switch.firmware_version

    base = read_state(switch, keys)
    # 原行 = 不带 `notify-view` 的那条（撤销就是把它原样重下发，不是 `undo`）。
    original = next((ln for ln in base["group_lines"] if "notify-view" not in ln), None)
    if original is None:
        print("该台的 group 行已经带 notify-view 或读不到 group 行，无事可做：",
              json.dumps(base, ensure_ascii=False))
        return 0
    with_view = next((ln for ln in base["group_lines"] if "notify-view" in ln), None)
    read_view = (re.search(r"read-view\s+(\S+)", original) or [None, None])[1]
    forward = f"{original} notify-view {read_view}"

    report: dict = {
        "switch_id": switch_id, "name": name, "firmware": firmware,
        "user": USER, "read_view": read_view,
        "baseline": base,
        "forward_command": forward,
        "undo_command": original,
        "applied": False, "steps": [],
    }

    if not apply:
        report["note"] = "只打印，未下发。加 --apply 才真写。"
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    # ---- 1. 正向下发（一条命令、一个会话）----
    dev = open_session(switch, keys)
    try:
        echo = dev.send_config_line(forward)
        report["forward_echo"] = (echo or "").strip()[-400:]
    finally:
        dev.close()
    report["applied"] = True

    # ---- 2. 新登录读回 ----
    after_fwd = read_state(switch, keys)
    report["steps"].append({"step": "after_forward", **after_fwd,
                            "has_notify_view": any("notify-view" in ln
                                                   for ln in after_fwd["group_lines"])})

    # ---- 3. 撤销：正向下发原 group 行（一条命令、一个会话）----
    dev = open_session(switch, keys)
    try:
        echo = dev.send_config_line(original)
        report["undo_echo"] = (echo or "").strip()[-400:]
    finally:
        dev.close()

    # ---- 4. 再新登录读回，与基线逐字节比 ----
    after_undo = read_state(switch, keys)
    report["steps"].append({"step": "after_undo", **after_undo,
                            "sha_equals_baseline": after_undo["sha"] == base["sha"],
                            "group_equals_baseline": (after_undo["group_lines"]
                                                      == base["group_lines"])})
    report["result"] = {
        "forward_took_effect": report["steps"][0]["has_notify_view"],
        "zero_residue": bool(after_undo["sha"] == base["sha"]),
        "rebooted_during_test": rebooted(after_undo["uptime"]),
        "uptime_before": base["uptime"],
        "uptime_after": after_undo["uptime"],
        "saved": False,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
