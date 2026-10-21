"""2026-10-17 只读探查（第二轮）：GE0/0/9 的占用情况与 .26 的上联拓扑。

前提：第一轮已确认 sysname 匹配、当前哈希 `0b634be8…f58c5ab`。
本脚本仍只发只读命令，不进 system-view、不 save。
口令不出现在输出、不落盘。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.dm_client import prepare as dm_prepare  # noqa: E402

TARGET_IP = "192.127.241.26"
PORT = "GigabitEthernet0/0/9"
OUT = Path(__file__).resolve().parent / "probe_readonly_2.json"

CMDS = [
    ("mac_all_on_port", f"display mac-address | include {PORT}"),
    ("descriptions", "display current-configuration | include description"),
    ("interface_brief_all", "display interface brief"),
    ("vlan321", "display vlan 321"),
    ("interface_detail", f"display interface {PORT}"),
    ("lldp_brief", "display lldp neighbor brief"),
    ("engine_id", "display snmp-agent local-engineid"),
    ("route_default", "display ip routing-table 0.0.0.0"),
    ("port_isolate", "display current-configuration | include isolate"),
    ("stp_ports", "display stp brief"),
    ("traffic_port", f"display interface {PORT} | include rate"),
]


def creds():
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from netpulse.models import CredentialProfile, Switch

    dm_prepare()
    keys = load_keys(
        (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip().encode("ascii").decode("ascii")
    )
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with engine.connect() as conn:
        sess = Session(bind=conn)
        sw = sess.scalars(select(Switch).where(Switch.ip_address == TARGET_IP)).one()
        prof = sess.scalars(
            select(CredentialProfile).where(CredentialProfile.id == sw.ssh_profile_id)
        ).one()
        return {
            "expect_sysname": sw.name,
            "username": prof.ssh_username,
            "password": decrypt(keys, prof.ssh_password_encrypted),
            "port": prof.ssh_port or 22,
        }


def main() -> None:
    from netmiko import ConnectHandler

    c = creds()
    dev = ConnectHandler(
        device_type="huawei_vrp",
        host=TARGET_IP,
        username=c["username"],
        password=c["password"],
        port=c["port"],
        conn_timeout=10,
        fast_cli=False,
    )
    out = {"ip": TARGET_IP}
    try:
        sysname_out = dev.send_command("display current-configuration | include sysname")
        m = re.search(r"^sysname\s+(\S+)", sysname_out, re.M)
        out["sysname_on_device"] = m.group(1) if m else None
        if out["sysname_on_device"] != c["expect_sysname"]:
            dev.disconnect()
            raise SystemExit("sysname 不符，停止。")

        texts = {}
        for key, cmd in CMDS:
            try:
                texts[key] = dev.send_command(cmd)
            except Exception as exc:  # noqa: BLE001
                texts[key] = f"__ERROR__ {type(exc).__name__}: {exc}"
        full = dev.send_command("display current-configuration")
        out["running_config_sha256"] = hashlib.sha256(full.encode("utf-8")).hexdigest()
        out["outputs"] = texts
    finally:
        dev.disconnect()

    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("hash:", out["running_config_sha256"])
    print("落盘:", OUT)


if __name__ == "__main__":
    main()