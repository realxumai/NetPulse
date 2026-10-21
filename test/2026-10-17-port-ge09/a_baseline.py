"""档 A：写实验前的只读确认。

A1 重取 `.26` running-config sha256，必须仍是 `0b634be8…f58c5ab`
A2 确认 `.27` 已调通（22 通、sysname = `test`）并取它的配置哈希基线
A3 留 `.26` 的 GE0/0/9 写前四份原文
A4 的 SNMP 部分在 `a4_snmp_iflastchange.py`

纪律：按 `switches.id` 定位（`.26`=111 / `.27`=3172），不按 `ssh_profile_id`；
sysname 不符立即断开；只读命令；不 save；口令不落盘。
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
from netpulse.dm_client import prepare as dm_prepare  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

TARGETS = {
    111: {"tag": "dot26", "port": "GigabitEthernet0/0/9"},
    3172: {"tag": "dot27", "port": "GigabitEthernet0/0/1"},
}
OUT = Path(__file__).resolve().parent / "a_baseline.json"

GE9_READS = [
    ("port_config", "display current-configuration interface GigabitEthernet0/0/9"),
    ("mac_on_port", "display mac-address | include GE0/0/9"),
    ("lldp_brief", "display lldp neighbor brief"),
    ("brief_line", "display interface brief | include GE0/0/9"),
    ("interface_detail", "display interface GigabitEthernet0/0/9"),
]


def creds(switch_id: int) -> dict:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from netpulse.models import CredentialProfile, Switch

    dm_prepare()
    # load_keys 收 str。read_text 已经给了 str，**不要再 .decode()**。
    keys = load_keys(
        (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip()
    )
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with engine.connect() as conn:
        sess = Session(bind=conn)
        sw = sess.scalars(select(Switch).where(Switch.id == switch_id)).one()
        prof = sess.scalars(select(CredentialProfile).where(CredentialProfile.id == sw.ssh_profile_id)).one()
        return {
            "id": sw.id,
            "ip": sw.ip_address,
            "expect_sysname": sw.name,
            "firmware_version": sw.firmware_version,
            "username": prof.ssh_username,
            "password": decrypt(keys, prof.ssh_password_encrypted),
            "ssh_port": prof.ssh_port or 22,
        }


def run(switch_id: int) -> dict:
    from netmiko import ConnectHandler

    meta = TARGETS[switch_id]
    c = creds(switch_id)
    dev = ConnectHandler(
        device_type="huawei_vrp", host=c["ip"], username=c["username"],
        password=c["password"], port=c["ssh_port"], conn_timeout=10, fast_cli=False,
    )
    out = {
        "id": c["id"], "ip": c["ip"], "expect_sysname": c["expect_sysname"],
        "firmware_version": c["firmware_version"],
    }
    try:
        sn = dev.send_command("display current-configuration | include sysname")
        m = re.search(r"^sysname\s+(\S+)", sn, re.M)
        out["sysname_on_device"] = m.group(1) if m else None
        if out["sysname_on_device"] != c["expect_sysname"]:
            dev.disconnect()
            out["aborted"] = "sysname_mismatch"
            return out
        full = dev.send_command("display current-configuration")
        out["running_config_sha256"] = hashlib.sha256(full.encode("utf-8")).hexdigest()
        out["running_config_lines"] = len(full.splitlines())
        texts = {}
        reads = (
            GE9_READS if meta["tag"] == "dot26"
            else [("version", "display version"),
                  ("lab_ports", "display current-configuration interface GigabitEthernet0/0/1"),
                  ("brief_all", "display interface brief")]
        )
        for key, cmd in reads:
            try:
                texts[key] = dev.send_command(cmd)
            except Exception as exc:  # noqa: BLE001
                texts[key] = f"__ERROR__ {type(exc).__name__}: {exc}"
        out["outputs"] = texts
        out["ok"] = True
    finally:
        try:
            dev.disconnect()
        except Exception:  # noqa: BLE001
            pass
    return out


def main() -> None:
    result = {}
    for sid in TARGETS:
        try:
            result[TARGETS[sid]["tag"]] = run(sid)
        except Exception as exc:  # noqa: BLE001
            result[TARGETS[sid]["tag"]] = {"id": sid, "unreachable": f"{type(exc).__name__}: {exc}"}
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    # ⚠ 这个常量在 2026-10-17 15:46 变过一次：用户把 GE0/0/8 从 access 321 改成 trunk
    # （为调通 .27），258 行。**初测时那个 0b634be8…/257 行已作废**，
    # 留着它会让每次跑都误报「基线不一致」。变更归因见 NOTES §5.1。
    base = "5ee9137401ee58f9769859e92c31d15b9260b2cd11b902e04be0b94b0324c419"
    d26 = result.get("dot26", {})
    d27 = result.get("dot27", {})
    print("A1 .26 哈希:", d26.get("running_config_sha256"),
          "| 与基线一致:", d26.get("running_config_sha256") == base)
    print("A2 .27 sysname:", d27.get("sysname_on_device"),
          "| 哈希:", (d27.get("running_config_sha256") or "")[:16],
          "| ok:", d27.get("ok"), "|", d27.get("unreachable", ""))
    print("落盘:", OUT)


if __name__ == "__main__":
    main()