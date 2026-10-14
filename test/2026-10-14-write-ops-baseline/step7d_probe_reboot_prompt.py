"""探测 reboot 的真实交互文本。**看完就答 N 取消，不会重启设备。**

阶段一用 `expect_string="save or not"` 抓不到模式，两种可能：
  (a) 提示文本与我预期的不同；
  (b) Netmiko 的 read_until_pattern 等不到——VRP 的确认提示没有标准 prompt 形态。

要分清是哪一种，只能先把设备实际打印什么读出来。**直接读、不猜**——
本仓库已经因为照抄外部资料错过 5 次 OID，命令提示同样不许凭印象。

安全：两次提问都答 N，reboot 被取消，设备不重启。
"""

import sys
import time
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
    try:
        # **不能用 send_command**：它默认等 `<test>` prompt，而 reboot 一发出去
        # 设备就停在确认提示上、不返回 prompt，于是必然 ReadTimeout。
        # 用 write_channel 直接写、再从缓冲区读，跳过模式匹配。
        print("发送 reboot，6 秒后读取设备实际输出 …", flush=True)
        conn.write_channel("reboot\n")
        time.sleep(6)
        out = conn.read_channel()
        print("=" * 70)
        print("设备实际打印 >>>")
        print(repr(out))
        print("<<<")
        print("=" * 70)
        for ln in out.splitlines():
            print("  |", ln)

        # 答 N，取消重启
        print("\n→ 答 N（取消，不重启）")
        conn.write_channel("N\n")
        time.sleep(4)
        out2 = conn.read_channel()
        print("第二次提问 >>>")
        for ln in out2.splitlines():
            print("  |", ln)
        print("<<<")
        print("\n→ 再答 N（取消，不重启）")
        conn.write_channel("N\n")
        time.sleep(3)
        out3 = conn.read_channel()
        print("之后 >>>")
        for ln in out3.splitlines():
            print("  |", ln)
        print("<<<")

        # 确认设备还在
        chk = conn.send_command("display current-configuration interface "
                                "GigabitEthernet0/0/6", read_timeout=30)
        print("\n设备仍在，GE0/0/6 配置：")
        for ln in chk.splitlines():
            if ln.strip():
                print("  |", ln)
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    main()
