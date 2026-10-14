"""恢复 GE0/0/6 到基线，并把设备状态整体复查一遍。

上一次 step7 在 `note()` 处崩溃，但 `shutdown` 那条 `send_config_set`
**已经在崩溃点之前发出去了**，于是端口停在 shutdown 没恢复。
教训：**写入动作与记录动作必须分离**——先写、读回、再记录，
不能把「记录」放在「写」和「恢复」中间，否则记录一崩就留下半个状态。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import netpulse.dm_dialect  # noqa: F401,E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

TARGET = "192.127.241.27"
BASE = {
    "GigabitEthernet0/0/2": ["interface GigabitEthernet0/0/2",
                             " port link-type access", " port default vlan 13"],
    "GigabitEthernet0/0/3": ["interface GigabitEthernet0/0/3",
                             " port link-type access", " port default vlan 13"],
    "GigabitEthernet0/0/4": ["interface GigabitEthernet0/0/4",
                             " port link-type access", " port default vlan 13"],
    "GigabitEthernet0/0/5": ["interface GigabitEthernet0/0/5",
                             " port link-type access", " port default vlan 13"],
    "GigabitEthernet0/0/6": ["interface GigabitEthernet0/0/6",
                             " port link-type access", " port default vlan 13"],
    "GigabitEthernet0/0/10": ["interface GigabitEthernet0/0/10", " shutdown"],
    "GigabitEthernet0/0/11": ["interface GigabitEthernet0/0/11", " shutdown"],
    "GigabitEthernet0/0/12": ["interface GigabitEthernet0/0/12", " shutdown"],
}


def main() -> None:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    from netmiko import ConnectHandler
    with Session(make_engine(Path(r"D:\test\NetPulse\dm8\netpulse.pwd")
                             .read_text(encoding="utf-8").strip())) as s:
        sw = s.scalars(select(Switch).where(Switch.ip_address == TARGET)).one()
        snmp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        ssh = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, TARGET, snmp, ssh)

    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET, port=22,
                          username=creds["ssh_username"],
                          password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)

    def cfg(p):
        raw = conn.send_command(f"display current-configuration interface {p}",
                                read_timeout=30)
        return [ln.rstrip() for ln in raw.splitlines()
                if ln.strip() and ln.strip() not in ("#", "return")]

    try:
        print("恢复前：")
        for p in BASE:
            print(f"    {p:<24} {cfg(p)}")

        # 只对 GE0/0/6 下发 undo shutdown（上一轮留下的）
        print("\n撤销 GE0/0/6 的 shutdown …")
        conn.send_config_set(["interface GigabitEthernet0/0/6", "undo shutdown"],
                             cmd_verify=True, read_timeout=30)

        print("\n复查全部实验端口：")
        ok = True
        for p, want in BASE.items():
            got = cfg(p)
            mark = "OK " if got == want else "!! "
            if got != want:
                ok = False
            print(f"    [{mark}] {p:<24} {got}")
            if got != want:
                print(f"           预期 {want}")
        print()
        print("  全部端口均在基线" if ok else "  **存在偏离基线的端口，需人工处理**")
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    main()
