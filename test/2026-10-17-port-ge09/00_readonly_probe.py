"""2026-10-17 只读探查：192.127.241.26 的 GigabitEthernet0/0/9 现状。

用法：
    python 00_readonly_probe.py --db-only     只查库，不连设备
    python 00_readonly_probe.py                查库 + SSH 只读探查

纪律（AGENTS.md / V7 §15.9）：
  - **按 switches.ip_address 精确定位**，不按 ssh_profile_id（151 是 76 台共用的共享档案，
    按它查出来的第一条是另一台生产设备，2026-10-14 已踩过）。
  - 连上先比 sysname，不符立即断开、一条命令都不跑。
  - 本脚本只发只读命令。不进 system-view，不 save，不调 save_config()。
  - 口令不出现在输出、不落盘。
  - running-config 只取 sha256，不落全文。
"""

from __future__ import annotations

import argparse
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
OUT = Path(__file__).resolve().parent / "probe_readonly.json"


def master_key() -> bytes:
    return (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip().encode("ascii")


def db_password() -> str:
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


def lookup() -> dict:
    """只返回非敏感字段。凭证只用来连，不回显。"""
    from sqlalchemy import select

    from netpulse.models import CredentialProfile, Switch

    dm_prepare()
    keys = load_keys(master_key().decode("ascii"))
    engine = make_engine(db_password())
    with engine.connect() as conn:
        sess = __import__("sqlalchemy.orm", fromlist=["Session"]).Session(bind=conn)
        sw = sess.scalars(select(Switch).where(Switch.ip_address == TARGET_IP)).one()
        out = {
            "id": sw.id,
            "name": sw.name,
            "ip_address": sw.ip_address,
            "vendor": sw.vendor,
            "model": sw.model,
            "firmware_version": sw.firmware_version,
            "is_active": sw.is_active,
            "mac_source": sw.mac_source,
            "snmp_profile_id": sw.snmp_profile_id,
            "ssh_profile_id": sw.ssh_profile_id,
            # 注意：switches.snmp_engine_id 在表里（sql/dm8/007_snmp_engine_id.sql），
            # 但 models.py 的 Switch 还没有这列 —— ORM 缺一个已建表的列，记为待办。
        }
        prof = sess.scalars(
            select(CredentialProfile).where(CredentialProfile.id == sw.ssh_profile_id)
        ).one()
        out["ssh_profile"] = {
            "id": prof.id,
            "name": prof.name,
            "kind": prof.kind,
            "enabled": prof.enabled,
            "revision": prof.revision,
            "ssh_port": prof.ssh_port,
            # 用户名不是秘密；口令不取
            "ssh_username": prof.ssh_username,
        }
        # 该档案被多少台引用 —— 提醒这是共享档案
        out["ssh_profile_shared_by"] = sess.scalars(
            select(Switch.id).where(Switch.ssh_profile_id == sw.ssh_profile_id)
        ).all()
        prof.ssh_password_encrypted = None
        return out


def probe(dev: dict) -> dict:
    from netmiko import ConnectHandler

    from sqlalchemy import select

    from netpulse.models import CredentialProfile

    dm_prepare()
    keys = load_keys(master_key().decode("ascii"))
    engine = make_engine(db_password())
    with engine.connect() as conn:
        sess = __import__("sqlalchemy.orm", fromlist=["Session"]).Session(bind=conn)
        prof = sess.scalars(
            select(CredentialProfile).where(CredentialProfile.id == dev["ssh_profile_id"])
        ).one()
        password = decrypt(keys, prof.ssh_password_encrypted)
        username = prof.ssh_username
        port = prof.ssh_port or 22

    expect_sysname = dev["name"]

    conn_obj = ConnectHandler(
        device_type="huawei_vrp",
        host=dev["ip_address"],
        username=username,
        password=password,
        port=port,
        conn_timeout=10,
        fast_cli=False,
    )
    result = {"ip": dev["ip_address"], "expect_sysname": expect_sysname}
    try:
        sysname_out = conn_obj.send_command("display current-configuration | include sysname")
        m = re.search(r"^sysname\s+(\S+)", sysname_out, re.M)
        actual = m.group(1) if m else None
        result["sysname_on_device"] = actual
        if actual != expect_sysname:
            # 护栏：不符立即断开，一条命令都不跑
            result["aborted"] = "sysname_mismatch"
            conn_obj.disconnect()
            return result

        cmds = [
            ("version", "display version"),
            ("interface_brief", f"display interface brief | include {PORT}"),
            ("port_config", f"display current-configuration interface {PORT}"),
            ("mac_on_port", f"display mac-address interface {PORT}"),
            ("lldp_on_port", f"display lldp neighbor interface {PORT}"),
            ("all_descriptions", "display interface brief | include description"),
            ("port_trunk_info", f"display port trunk-info {PORT}"),
            ("arp_entry_count", "display arp | include Total"),
        ]
        texts = {}
        for key, cmd in cmds:
            try:
                texts[key] = conn_obj.send_command(cmd)
            except Exception as exc:  # noqa: BLE001
                texts[key] = f"__ERROR__ {type(exc).__name__}: {exc}"
        full = conn_obj.send_command("display current-configuration")
        result["running_config_sha256"] = hashlib.sha256(full.encode("utf-8")).hexdigest()
        result["running_config_lines"] = len(full.splitlines())
        result["outputs"] = texts
        result["ok"] = True
    finally:
        conn_obj.disconnect()
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-only", action="store_true")
    args = ap.parse_args()

    dev = lookup()
    print(json.dumps(dev, ensure_ascii=False, indent=2))
    if args.db_only:
        return
    if not dev.get("ssh_profile", {}).get("enabled"):
        print("SSH 档案已停用，停止。")
        return
    res = probe(dev)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print("---- 探查结果 ----")
    print(json.dumps({k: v for k, v in res.items() if k != "outputs"}, ensure_ascii=False, indent=2))
    print("落盘:", OUT)


if __name__ == "__main__":
    main()