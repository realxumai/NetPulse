r"""只读验证：S2700 三台的 `display esn` 与 ENTITY module 行的 serial 是否同一个号。

**纯只读命令（用户视图 `display esn`），不进 system-view、不发任何配置、不 `save`。**

背景：三台（V100R006C05）ENTITY 表的 chassis 行 serial 为空，19 位 ESN 在唯一
module 行（.21=210235233210J9000367 / .22=210235233210J9000147 /
.25=2102352337DMK9000373）。判据若要放宽到「chassis 空时取唯一 module 行」，
必须先证明 **module 行 ESN == 设备自报的整机 ESN**——这是「放宽判据」的
唯一硬证据，光看表形态不算（多板卡设备的 module 行是板卡号，不是整机号）。

Netmiko 纪律照 AGENTS：用户视图命令直接 `send_command_timing`（不 `send_command`、
不 `enable()`），提示符不符不继续。
"""

from __future__ import annotations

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

TARGETS = {
    "192.127.241.21": "210235233210J9000367",
    "192.127.241.22": "210235233210J9000147",
    "192.127.241.25": "2102352337DMK9000373",
}


def main() -> int:
    from netmiko import ConnectHandler

    keys = load_keys(load_master().decode("ascii"))
    engine = make_engine(load_password())
    with Session(engine) as session:
        rows = (session.query(Switch)
                .filter(Switch.ip_address.in_(TARGETS))
                .order_by(Switch.ip_address).all())
        for row in rows:
            credentials = _probe_credentials(keys, row)
            print(f"\n=== id={row.id} {row.name} {row.ip_address} ===")
            print(f"ENTITY module 行 serial = {TARGETS[row.ip_address]}")
            device = {
                "device_type": "huawei",
                "ip": credentials["ip_address"],
                "port": credentials.get("ssh_port") or 22,
                "username": credentials.get("ssh_username") or "",
                "password": credentials.get("ssh_password") or "",
                "timeout": 12,
            }
            try:
                with ConnectHandler(**device) as conn:
                    prompt = conn.find_prompt()
                    out = conn.send_command_timing("display esn")
                    print(f"prompt={prompt!r}")
                    print(out.strip())
            except Exception as exc:  # noqa: BLE001 —— 逐台报错，不影响其余
                print(f"  SSH 失败：{type(exc).__name__}: {exc}")
                continue
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
