"""2026-10-17 只读探查（第三轮）：逐端口描述 + 短格式 FDB 查询。

**第二轮自己踩的探针错**：`display mac-address | include GigabitEthernet0/0/9` 返回 0 行，
但同一次会话里 GE0/0/9 明明有 LLDP 邻居、有流量。原因是那张表的 `Learned-From` 列用
**短格式**（`GE0/0/9`），不是全名 `GigabitEthernet0/0/9`，所以 include 一个字都没匹配上。
**0 行的原因在探针，不在设备。** 本轮改用短格式，并加一条正向对照（已知有 MAC 的口）。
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
OUT = Path(__file__).resolve().parent / "probe_readonly_3.json"

CMDS = [
    ("per_port_description", "display interface description"),
    ("mac_on_ge0_0_9", "display mac-address | include GE0/0/9"),
    ("mac_on_ge0_0_8", "display mac-address | include GE0/0/8"),
    ("mac_on_ge0_0_10", "display mac-address | include GE0/0/10"),
    ("port_9_10_12_config", "display current-configuration interface GigabitEthernet0/0/9"),
    ("port_8_config", "display current-configuration interface GigabitEthernet0/0/8"),
    ("vlan_321_macs", "display mac-address vlan 321"),
    ("all_trunks", "display current-configuration | include port link-type"),
    ("port_default_vlan", "display current-configuration | include port default vlan"),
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
        prof = sess.scalars(select(CredentialProfile).where(CredentialProfile.id == sw.ssh_profile_id)).one()
        return {"expect_sysname": sw.name, "username": prof.ssh_username,
                "password": decrypt(keys, prof.ssh_password_encrypted), "port": prof.ssh_port or 22}


def main() -> None:
    from netmiko import ConnectHandler

    c = creds()
    dev = ConnectHandler(device_type="huawei_vrp", host=TARGET_IP, username=c["username"],
                         password=c["password"], port=c["port"], conn_timeout=10, fast_cli=False)
    out = {"ip": TARGET_IP}
    try:
        sn = dev.send_command("display current-configuration | include sysname")
        m = re.search(r"^sysname\s+(\S+)", sn, re.M)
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