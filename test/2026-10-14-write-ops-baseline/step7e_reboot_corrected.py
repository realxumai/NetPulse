"""T7 阶段一（修正版）：执行真正的 reboot。

上一版用 `expect_string="save or not"` 抓不到模式。step7d 探明了真实交互：

    reboot
    Info: The system is now comparing the configuration, please wait..
    Warning: The configuration has been modified, and it will be saved to the
    next startup saved-configuration file flash:/vrpcfg.zip. Continue? [Y/N]:
    → 答 N
    Info: If want to reboot with saving diagnostic information, input 'N' and
    then execute 'reboot save diagnostic-information'.
    System will reboot! Continue?[Y/N]:
    → 答 Y

**两次提问的语义必须分开看**，这是这一步最容易做错的地方：
  第一次 `Continue? [Y/N]`  —— 「配置已修改，要不要**保存**再重启」。
                              **答 Y 等于 save_config()**，会把 shutdown 写进
                              flash:/vrpcfg.zip，整个实验前提当场作废。
  第二次 `System will reboot! Continue?[Y/N]` —— 「是否真的重启」。答 Y 才重启。

**不能用 send_command**：它默认等 `<test>` prompt，而 reboot 一发出去设备就停在
确认提示上、不返回 prompt，于是必然 ReadTimeout（step7 与 step7d 各撞了一次）。
用 `write_channel` 直接写、再 `read_channel` 读缓冲区，跳过模式匹配。

当前设备状态：GE0/0/6 已带 shutdown（阶段一那次下发成功了，崩溃点在 reboot 之前），
running 有、saved 无，正是做重启验证的正确起点。

**红线**：第一次提问必须答 N。
"""

import json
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
PORT = "GigabitEthernet0/0/6"
BASELINE = ["interface GigabitEthernet0/0/6",
            " port link-type access", " port default vlan 13"]
OUT = Path(__file__).resolve().parent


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
    return ConnectHandler(device_type="huawei_vrp", host=TARGET, port=22,
                          username=creds["ssh_username"],
                          password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    conn = connect(keys)

    def cfg():
        raw = conn.send_command(f"display current-configuration interface {PORT}",
                                read_timeout=30)
        return [ln.rstrip() for ln in raw.splitlines()
                if ln.strip() and ln.strip() not in ("#", "return")]

    start = cfg()
    print(f"起点：{start}", flush=True)
    if " shutdown" not in start:
        print("  起点没有 shutdown，先跑 step7b 阶段一的下发部分，中止")
        conn.disconnect()
        return 1

    print("\n→ 发送 reboot", flush=True)
    conn.write_channel("reboot\n")
    time.sleep(8)
    first = conn.read_channel()
    print("  第一次提问 >>>")
    for ln in first.splitlines():
        print("    |", ln)
    print("  <<<")

    if "Continue? [Y/N]:" not in first and "Continue?[Y/N]:" not in first:
        print("  **没看到确认提示，取消操作**")
        conn.disconnect()
        return 1

    print("\n→ 答 N（**不保存**，这是红线）", flush=True)
    conn.write_channel("N\n")
    time.sleep(5)
    second = conn.read_channel()
    print("  第二次提问 >>>")
    for ln in second.splitlines():
        print("    |", ln)
    print("  <<<")

    if "Continue?[Y/N]:" not in second and "Continue? [Y/N]:" not in second:
        print("  **没看到第二次确认，取消重启**")
        conn.write_channel("N\n")
        time.sleep(3)
        conn.disconnect()
        return 1

    print("\n→ 答 Y（**这次是真的重启**）", flush=True)
    conn.write_channel("Y\n")
    time.sleep(5)
    tail = conn.read_channel()
    for ln in tail.splitlines():
        print("    |", ln)

    (OUT / "step7e_reboot_transcript.txt").write_bytes(
        (first + "\n---\n" + second + "\n---\n" + tail).encode("utf-8"))
    print("\n重启指令已发出，会话即将断开。")
    print("下一步：运行 step7c_phase2_verify.py 等设备回来并验证。")

    try:
        conn.disconnect()
    except Exception:  # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
