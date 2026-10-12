"""C / D 组：SSH 只读取证。

命令白名单里只有 display 开头的只读命令。不下发任何配置命令，
不调用 save_config，不下发 write memory / save。
"""

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

from netmiko import ConnectHandler  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.crypto import decrypt, load_keys  # noqa: E402
from sqlalchemy import text  # noqa: E402

# 白名单：只允许只读 display 命令。任何不在表里的命令都不发。
COMMANDS = [
    "display version",
    "display current-configuration | include snmp-agent",
    "display mac-address",
    "display vlan",
    "display ip interface brief",
    "display arp",
    "display lldp neighbor brief",
]


def load_device():
    key = os.environ.get("APP_MASTER_KEY")
    if not key:
        key = (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip()
    keys = load_keys(key)
    eng = make_engine(password())
    with eng.connect() as conn:
        row = conn.execute(text(
            'SELECT s.ip_address, p.ssh_port, p.ssh_username, p.ssh_password_encrypted '
            "FROM switches s JOIN credential_profiles p ON p.id = s.ssh_profile_id "
            "WHERE s.is_active = 1 AND s.ssh_profile_id IS NOT NULL ORDER BY s.id LIMIT 1"
        )).fetchone()
    if row is None:
        raise SystemExit("没有绑定 SSH 档案的启用交换机")
    return {
        "ip": row[0],
        "port": row[1] or 22,
        "username": row[2],
        "password": decrypt(keys, row[3]) if row[3] else None,
    }


def password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


def run():
    dev = load_device()
    conn = ConnectHandler(
        device_type="huawei",
        host=dev["ip"],
        port=dev["port"],
        username=dev["username"],
        password=dev["password"],
        conn_timeout=15,
        auth_timeout=20,
        banner_timeout=20,
        fast_cli=False,
    )
    collected = {}
    try:
        for cmd in COMMANDS:
            if not cmd.strip().lower().startswith("display"):
                raise RuntimeError("白名单外的命令，拒绝下发: " + cmd)
            start = time.perf_counter()
            try:
                out = conn.send_command(cmd, read_timeout=120)
            except Exception as exc:  # noqa: BLE001
                collected[cmd] = {"error": f"{exc.__class__.__name__}: {str(exc)[:120]}"}
                continue
            collected[cmd] = {
                "seconds": round(time.perf_counter() - start, 2),
                "lines": len(out.splitlines()),
                "raw": out,
            }
    finally:
        # 只断开，不保存。disconnect 不会把任何东西写回设备。
        conn.disconnect()
    return collected


if __name__ == "__main__":
    data = run()
    (OUT / "ssh_raw.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for cmd, info in data.items():
        if "error" in info:
            print(f"[ERR ] {cmd}  -> {info['error']}")
        else:
            first = next((ln for ln in info["raw"].splitlines() if ln.strip()), "")
            print(f"[ok  ] {cmd:52} {info['seconds']:>7.2f}s  {info['lines']:>5} 行  | {first[:60]}")