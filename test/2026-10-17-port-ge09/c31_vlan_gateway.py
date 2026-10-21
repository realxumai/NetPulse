"""档 C3.1 补充只读：隔离 VLAN 必须**没有三层网关**，否则改 PVID 不构成隔离。

本轮实测证明「改 PVID 保持链路 up」之后，还差一环才算真的隔离：
**终端被挪进那个 VLAN 之后，必须拿不到网关、不通三层**。
`.26` 的 `Vlanif` 只配了 241 与 300 两个（见 `dot26_running_config_1546.txt`），
所以 177 按理没有网关——**但那是「按理」，这里直接查。**

只读。不改任何配置。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_client import prepare as dm_prepare  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

SWITCH_ID = 111
EXPECT_SYSNAME = "241.26|4#3F_ICN"
TEST_VLAN = "177"
BASE_SHA = "5ee9137401ee58f9769859e92c31d15b9260b2cd11b902e04be0b94b0324c419"

DIR = Path(__file__).resolve().parent
EVID = DIR / "c31_vlan_gateway.txt"

QUERIES = [
    ("ip_interface_brief", "display ip interface brief"),
    ("vlan_177", "display vlan 177"),
    ("vlanif_list", "display current-configuration | include ^interface Vlanif"),
]


def raw(line: str = "") -> None:
    with EVID.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")


def creds() -> dict:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from netpulse.models import CredentialProfile, Switch

    dm_prepare()
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip())
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with engine.connect() as conn:
        sess = Session(bind=conn)
        sw = sess.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        prof = sess.scalars(select(CredentialProfile).where(CredentialProfile.id == sw.ssh_profile_id)).one()
        return {"ip": sw.ip_address, "username": prof.ssh_username,
                "password": decrypt(keys, prof.ssh_password_encrypted),
                "ssh_port": prof.ssh_port or 22}


def main() -> int:
    from netmiko import ConnectHandler

    if EVID.exists():
        EVID.unlink()
    c = creds()
    dev = ConnectHandler(device_type="huawei_vrp", host=c["ip"], username=c["username"],
                         password=c["password"], port=c["ssh_port"], conn_timeout=10, fast_cli=False)
    raw(f"# 档 C3.1 隔离 VLAN 网关核查  {datetime.now().isoformat(timespec='seconds')}")
    raw(f"# 目标：确认 VLAN {TEST_VLAN} 没有三层网关\n")
    out: dict = {}
    svif = ""
    try:
        sn = dev.send_command("display current-configuration | include sysname")
        m = re.search(r"^sysname\s+(\S+)", sn, re.M)
        if (m.group(1) if m else None) != EXPECT_SYSNAME:
            raise SystemExit("sysname 不符，停止。")
        for key, cmd in QUERIES:
            txt = dev.send_command(cmd)
            out[key] = txt
            if key == "ip_interface_brief":
                svif = txt
            raw(f"\n---- {key}: {cmd} ----\n{txt}")
        s1 = hashlib.sha256(
            dev.send_command("display current-configuration").encode("utf-8")).hexdigest()
        raw(f"\n# 后置哈希: {s1}  matches_base={s1 == BASE_SHA}")
        out["sha_unchanged"] = s1 == BASE_SHA
    finally:
        try:
            dev.disconnect()
        except Exception:  # noqa: BLE001
            pass
        print("证据:", EVID)

    # ⚠ 判定必须**只匹配 `^Vlanif<N>` 开头的行**。
    # 第一版写的是 `TEST_VLAN in svif`（整段子串），结果 `192.127.177.251/24`
    # 里的 "177" 命中了，得出「VLAN 177 有网关」——**而它其实没有**。
    # **子串匹配 IP 地址，就会拿到一个看起来合理的错误结论。**
    svif_lines = [ln.strip() for ln in svif.splitlines() if ln.strip().startswith("Vlanif")]
    has = any(ln.split()[0] == f"Vlanif{TEST_VLAN}" for ln in svif_lines)
    print(f"本机 SVI 列表: {[ln.split()[0] for ln in svif_lines]}")
    print(f"VLAN {TEST_VLAN} 有 SVI / 网关: {has}")
    print("（False = 该 VLAN 没有 SVI、没有网关，符合隔离前提）")
    return 0


if __name__ == "__main__":
    sys.exit(main())