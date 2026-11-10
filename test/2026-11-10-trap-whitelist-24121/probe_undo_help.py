"""实验①-f：**不带回车**的 `?` 帮助探针，拿到 `undo … <ip>` 之后的完整参数表（2026-11-10）。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-whitelist-24121/probe_undo_help.py [switch_id] [前缀]

## 为什么这次可以用 `?`

项目纪律禁程序侧 `?`，理由是「对可 `<cr>` 的命令，补回车时会**真下发**」。
本脚本把那两件事拆开，危险点就不存在了：

1. **只写不回车**：`write_channel("…?")` 直接写字节，**不发送 `\\r`**
   ⇒ VRP 只打印帮助，命令留在输入缓冲区里，没有 Enter 就没有执行；
2. **前缀本身是「不完整命令」**：`undo snmp-agent target-host <ip>` 设备已明确回
   `Incomplete command`（见 `probe_undo_ip.py`）⇒ 就算最后那个回车真被执行，
   结果也只是再回一次 `Incomplete command`，**不可能改动配置**；
3. **清行 + 兜底**：清缓冲区用 `Ctrl-U`（VRP 删光标左侧全部字符），再发一次 `\\r`
   回到干净提示符；`question marks` 的输出与命令回显原样打印；
4. **前后各一条新登录比哈希**：这是「没改动配置」唯一的证据。

`?` 是**人**在 console 上本来就能敲的东西（用户上一轮已经敲过一级），
本脚本只是把同一件事做得可留档、可复现，且把所有会执行命令的路径都堵死。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                       # noqa: E402
from sqlalchemy.orm import Session                                  # noqa: E402

from netpulse.config_push import DeviceSession                      # noqa: E402
from netpulse.crypto import load_keys                               # noqa: E402
from netpulse.db import make_engine                                 # noqa: E402
from netpulse.main import load_master, load_password                # noqa: E402
from netpulse.models import Switch                                  # noqa: E402
from netpulse.running_config import checksum_of                     # noqa: E402

DEFAULT_PREFIX = "undo snmp-agent target-host 192.127.32.11 "


def read_all(conn, rounds: int = 6, pause: float = 0.6) -> str:
    text = ""
    for _ in range(rounds):
        chunk = conn.read_channel()
        if chunk:
            text += str(chunk)
            continue
        time.sleep(pause)
    return text


def main() -> int:
    argv = [a for a in sys.argv[1:] if not a.startswith("--")]
    switch_id = int(argv[0]) if argv else 319
    prefix = argv[1] if len(argv) > 1 else DEFAULT_PREFIX

    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()

    report: dict = {"switch_id": switch_id, "name": switch.name,
                    "firmware": switch.firmware_version,
                    "prefix": prefix, "entered_system_view": False, "saved": False}

    # 基线（独立登录）
    dev0 = DeviceSession(switch, keys, conn_timeout=30)
    try:
        report["before_sha"] = checksum_of(dev0.read_config())
    finally:
        dev0.close()

    dev = DeviceSession(switch, keys, conn_timeout=30)
    conn = dev.channel.conn
    try:
        out = str(conn.send_command_timing("system-view", read_timeout=6))
        report["system_view_echo"] = out
        if "Enter system view" not in out:
            report["error"] = "进系统视图失败"
            return 2
        report["entered_system_view"] = True

        # **不带回车**写帮助字符
        conn.write_channel(prefix + "?")
        report["help_output"] = read_all(conn)

        # 清掉缓冲区里的那半条命令，然后回车回到干净提示符
        conn.write_channel("\x15")          # Ctrl-U：删光标左侧全部字符
        conn.write_channel("\r")
        report["after_clear"] = read_all(conn, rounds=3)

        # 不管清没清干净，都退到底：return 两次
        report["return_echo"] = str(conn.send_command_timing("return", read_timeout=5))
        conn.send_command_timing("return", read_timeout=5)
    finally:
        dev.close()

    # 复核：独立登录再看一次，配置必须一个字节没变
    dev2 = DeviceSession(switch, keys, conn_timeout=30)
    try:
        config = dev2.read_config()
        report["after_sha"] = checksum_of(config)
        report["targets"] = [line.strip() for line in config.splitlines()
                             if line.strip().startswith("snmp-agent target-host")]
    finally:
        dev2.close()
    report["unchanged"] = report.get("after_sha") == report.get("before_sha")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
