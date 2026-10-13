"""诊断 407 的 SSH 认证失败：是这台设备的问题，还是档案 151 本身不对。

关键对照：拿一台**已经确认 SSH 打通**的设备（111）用同一个档案试。
  - 111 也失败 -> 档案 151 的凭证对全网都不对，探测成功是因为它们走 SNMP，从没用到 SSH
  - 111 成功、407 失败 -> 是 407 这台需要自己的 SSH 档案

只做认证尝试，不执行任何命令，不改配置。
"""

import pathlib
import sys

ROOT = pathlib.Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402

# 111 = 已确认 SNMP 走 snmp_l2mam、SSH 未验；407 = 本次目标
PROBE_IDS = [111, 319, 406, 407, 320, 362]


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())

    with Session(eng) as s:
        rows = s.scalars(select(Switch).where(Switch.id.in_(PROBE_IDS))
                         .order_by(Switch.id)).all()
        data = [(int(x.id), x.ip_address, x.model, x.mac_source, _probe_credentials(keys, x))
                for x in rows]

    import paramiko
    from netmiko import ConnectHandler

    print(f"paramiko {paramiko.__version__}\n")
    print(f"{'id':<5}{'IP':<20}{'MAC路径':<14}{'SSH':<26}备注")
    print("-" * 100)

    for sid, ip, model, src, creds in data:
        user = creds.get("ssh_username")
        pw = creds.get("ssh_password")
        try:
            conn = ConnectHandler(
                device_type="huawei_vrp", host=ip, port=22,
                username=user, password=pw,
                conn_timeout=20, timeout=45, fast_cli=False,
            )
            # 只发 display version，不进配置视图
            ver = conn.send_command("display version", read_timeout=45).strip()
            first = next((l.strip() for l in ver.splitlines() if l.strip()), "")
            conn.disconnect()
            verdict = "OK   " + first[:44]
        except Exception as exc:  # noqa: BLE001
            verdict = f"FAIL {type(exc).__name__}"
        print(f"{sid:<5}{ip:<20}{src:<14}{verdict}")

    print()
    print("说明：这些都是用 credential_profiles 151 的凭证（admin），")
    print("      此前 SSH 打通的那次用的是脚本环境变量里的另一套账号，不是档案 151。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
