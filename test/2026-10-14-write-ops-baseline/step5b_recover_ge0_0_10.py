"""紧急恢复：把 GE0/0/10 从 trunk 状态带回基线（access + shutdown）。

step5 在 T4.5 崩了——`undo port trunk allow-pass vlan 177 241 321` 一次撤多个
触发了 Netmiko ReadTimeout，于是端口留在 trunk + allow-pass 状态没有恢复。
**恢复是当前优先级最高的事**：留一个 trunk 端口在测试机上，后面每一步实验的
基线都不再可信。

逐条撤、每条之间读回确认，不用一批命令——大批量撤正是刚才超时的原因。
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
PORT = "GigabitEthernet0/0/10"
BASELINE = ["interface GigabitEthernet0/0/10", " shutdown"]


def connect(keys):
    from netmiko import ConnectHandler
    with Session(make_engine(Path(r"D:\test\NetPulse\dm8\netpulse.pwd")
                             .read_text(encoding="utf-8").strip())) as s:
        sw = s.scalars(select(Switch).where(Switch.ip_address == TARGET)).one()
        snmp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        ssh = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, TARGET, snmp, ssh)
    return ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"],
                          password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)


def port_cfg(conn) -> list[str]:
    raw = conn.send_command(f"display current-configuration interface {PORT}",
                            read_timeout=30)
    return [ln.rstrip() for ln in raw.splitlines()
            if ln.strip() and ln.strip() not in ("#", "return")]


def main() -> None:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    conn = connect(keys)
    try:
        print(f"恢复前：{port_cfg(conn)}")

        # 逐条撤，每条之间读回。**不要一次撤多个**——刚才就是这么超时的。
        steps = [
            ["undo port trunk allow-pass vlan 13"],
            ["undo port trunk allow-pass vlan 177"],
            ["undo port trunk allow-pass vlan 241"],
            ["undo port trunk allow-pass vlan 321"],
            ["port link-type access"],
        ]
        for cmds in steps:
            try:
                raw = conn.send_config_set([f"interface {PORT}"] + cmds,
                                           cmd_verify=True, read_timeout=40)
                err = "Error:" in raw or "Wrong parameter" in raw
                print(f"  {'!! ' if err else '   '}{' '.join(cmds)}")
                if err:
                    for ln in raw.splitlines():
                        if "Error" in ln or "^" in ln:
                            print("        ", ln)
            except Exception as exc:  # noqa: BLE001
                print(f"  !! {' '.join(cmds)}  {type(exc).__name__}: {exc}")
            print(f"       读回：{port_cfg(conn)}")

        final = port_cfg(conn)
        print()
        print(f"恢复后：{final}")
        if final == BASELINE:
            print("  [OK] 已回到基线")
        else:
            print("  [!! ] **仍未回到基线，需要人工介入**")
            print("        预期：['interface GigabitEthernet0/0/10', ' shutdown']")
            print("        依次尝试：")
            print("          undo port trunk allow-pass vlan <逐个>")
            print("          port link-type access")
            print("          shutdown")
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    main()
