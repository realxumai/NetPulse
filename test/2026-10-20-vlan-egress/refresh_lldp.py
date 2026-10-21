"""只读刷新某几台的 LLDP 邻居（`collect_worker.refresh_lldp_neighbors`）。

**为什么需要它**：预检第 2 条要求路径上的边 `collected_at` 在 60 分钟内
（V7 §5.5）。库里最后一次采集是 03:47，已经过期，于是边全部不可用、
预检必然 `fail / no_path_or_too_long`——**这是规则在起作用，不是缺陷**。

这个脚本只做**采集侧本来就会做的事**（SNMP walk LLDP 表 → 写 `lldp_neighbors`），
不碰设备配置。

```powershell
cd backend
.\.venv\Scripts\python.exe ..\test\2026-10-20-vlan-egress\refresh_lldp.py 111 3172 406
```
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.collect_worker import refresh_lldp_neighbors  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402


def main(switch_ids: list[int]) -> int:
    keys = load_keys(load_master().decode("ascii"))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with Session(make_engine(load_password())) as session:
        for switch_id in switch_ids:
            switch = session.get(Switch, switch_id)
            if switch is None:
                print(f"{switch_id} 不在库里")
                continue
            credentials = _probe_credentials(keys, switch)
            report = refresh_lldp_neighbors(session, switch_id, credentials, now)
            session.commit()
            print(f"{switch_id} {switch.name} fw={switch.firmware_version} -> {report}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main([int(item) for item in sys.argv[1:]]))
