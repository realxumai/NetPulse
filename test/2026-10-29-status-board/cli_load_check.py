"""P0 判据三：SNMP 负载与 `display cpu-usage` / `display memory-usage` 是否同量级。

**只读**：用户视图跑两条 `display`，不发任何配置命令，**全程不 save**。
按 `switches.id` 精确定位，连上先比 sysname（`base_prompt`），不符立即断开、一条命令都不跑。

用法：
    backend/.venv/bin/python -X utf8 test/2026-10-29-status-board/cli_load_check.py 3172 111
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401
from sqlalchemy.orm import Session

from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.mac_probe import _userdata, read_mac_text  # noqa: F401
from netpulse.models import Switch
from netpulse.services import _probe_credentials
from netpulse.snmp_walk import walk_column


def cli_read(credentials: dict, expected_name: str, commands: list[str]) -> dict[str, str]:
    from netmiko import ConnectHandler

    conn = ConnectHandler(
        device_type="huawei_vrp",
        host=credentials["ip_address"],
        port=int(credentials.get("ssh_port") or 22),
        username=credentials["ssh_username"],
        password=credentials["ssh_password"],
        conn_timeout=15,
        timeout=20,
        fast_cli=False,
    )
    out: dict[str, str] = {}
    try:
        prompt = (conn.base_prompt or "").strip()
        if prompt != expected_name:
            raise SystemExit(f"sysname 不符：设备说 {prompt!r}，库里是 {expected_name!r}，已断开")
        for cmd in commands:
            out[cmd] = str(conn.send_command(cmd, read_timeout=20))
    finally:
        conn.disconnect()
    return out


def snmp_load(credentials: dict, base_cpu: str, base_mem: str) -> tuple[dict, dict]:
    ud = _userdata(credentials)
    parsed = {}
    for key, base in (("cpu", base_cpu), ("mem", base_mem)):
        rows, _rep = asyncio.run(
            walk_column(credentials, ud, base, method="bulk", row_cap=400))
        prefix = base + "."
        parsed[key] = {int(str(o)[len(prefix):]): v
                       for o, v in rows if str(o).startswith(prefix)}
    return parsed["cpu"], parsed["mem"]


def main(ids: list[int]) -> int:
    password = os.environ.get("NETPULSE_PASSWORD") or (
        ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    engine = make_engine(password)
    with Session(engine) as session:
        for sid in ids:
            sw = session.get(Switch, sid)
            if sw is None:
                print(f"id={sid} 不存在"); continue
            creds = _probe_credentials(keys, sw)
            print(f"=== id={sid} {sw.ip_address} {sw.model} {sw.firmware_version}")
            # 2011 与 56813 两棵都试：FutureMatrix 只认 56813（本项目 50/76 台是它）
            cpu2011, mem2011 = snmp_load(
                creds, "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.5",
                "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.7")
            if not cpu2011:
                cpu2011, mem2011 = snmp_load(
                    creds, "1.3.6.1.4.1.56813.5.25.31.1.1.1.1.5",
                    "1.3.6.1.4.1.56813.5.25.31.1.1.1.1.7")
            nonzero = {k: (cpu2011[k], mem2011.get(k))
                       for k in cpu2011 if cpu2011[k] not in ("0",) or mem2011.get(k) not in ("0",)}
            print(f"  SNMP 非零行：{nonzero}")
            try:
                out = cli_read(creds, sw.name,
                               ["display cpu-usage", "display memory-usage"])
            except Exception as exc:
                print(f"  CLI 读取失败：{type(exc).__name__}: {exc}")
                continue
            for cmd, text in out.items():
                print(f"  --- {cmd} ---")
                for line in text.splitlines()[:14]:
                    print("   ", line)
    return 0


if __name__ == "__main__":
    sys.exit(main([int(a) for a in sys.argv[1:]] or [3172, 111]))
