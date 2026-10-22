r"""在 V100R006C05 上找「查看 ESN」的正确命令（`display esn` 实测 Unrecognized）。

**全程 `display` 帮助族 + `screen-length 0 temporary`（会话级临时分页设置，
不落 running config），零配置副作用、不 `save`。**

流程（一台探明，三台复用）：
1. `screen-length 0 temporary` —— 关分页，防 `--More--` 截断；
2. `display ?` —— 找含 esn / serial / entity / device 的关键字；
3. 按帮助结果跑候选命令（脚本内按命中自动选）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy.orm import Session  # noqa: E402

import netpulse.dm_dialect  # noqa: E402,F401
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402

TARGET = "192.127.241.21"


def read_all(conn, cmd: str) -> str:
    """发一条命令并把 `--More--` 走完（空格续页）。"""
    out = conn.send_command_timing(cmd)
    while "-- More --" in out or "--More--" in out:
        out += conn.send_command_timing(" ")
    return out


def main() -> int:
    from netmiko import ConnectHandler

    keys = load_keys(load_master().decode("ascii"))
    engine = make_engine(load_password())
    with Session(engine) as session:
        row = session.query(Switch).filter(Switch.ip_address == TARGET).one()
        credentials = _probe_credentials(keys, row)
    device = {
        "device_type": "huawei",
        "ip": credentials["ip_address"],
        "port": credentials.get("ssh_port") or 22,
        "username": credentials.get("ssh_username") or "",
        "password": credentials.get("ssh_password") or "",
        "timeout": 12,
    }
    with ConnectHandler(**device) as conn:
        print("prompt:", conn.find_prompt())
        print("[screen-length]", read_all(conn, "screen-length 0 temporary").strip()[:200])
        help_text = read_all(conn, "display ?")
        # 帮助里筛可能承载 ESN 的关键字
        hits = [line.strip() for line in help_text.splitlines()
                if re.search(r"(?i)esn|serial|entity|device|version|mainboard", line)]
        print("[display ? 命中行]")
        for line in hits:
            print("   ", line)
        # 自动跑命中的候选（都属于 display 族，无副作用）
        for cmd in ("display device", "display version"):
            print(f"\n[{cmd}]")
            print(read_all(conn, cmd).strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
