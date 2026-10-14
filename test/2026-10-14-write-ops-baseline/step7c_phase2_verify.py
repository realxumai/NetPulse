"""T7 阶段二：等设备重启完成，读回验证端口是否自动恢复。

**独立成脚本**，可以反复跑——设备没回来就继续等，回来了就验证一次。
不把等待塞进阶段一，是因为阶段一崩了会连设备状态一起留下半个状态。

验证的命题：V7 硬约束「准入的 `shutdown` 与 `isolate_vlan` 绝不下发保存命令。
设备重启后端口必须自动恢复——这是最后一道兜底。」

静态证明（阶段一）只说明「启动配置文件里没有这条」；这里回答的是
「设备重启后确实丢掉了这条」。中间隔着配置有没有被隐式落盘、
saved-configuration 读到的到底是不是真正会被加载的那份、
以及 VRP 的 running/saved 双轨在重启时怎么合流——只能靠真的重启一次。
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


def main() -> int:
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

    def connect():
        return ConnectHandler(device_type="huawei_vrp", host=TARGET, port=22,
                              username=creds["ssh_username"],
                              password=creds["ssh_password"],
                              conn_timeout=15, timeout=30, fast_cli=False)

    print("=" * 78)
    print("等设备重启完成（每 15 秒试一次 SSH，最长 15 分钟）")
    print("=" * 78, flush=True)
    conn = None
    for i in range(60):
        time.sleep(15)
        try:
            conn = connect()
            print(f"    第 {(i+1)*15} 秒  SSH 已恢复")
            break
        except Exception:  # noqa: BLE001
            print(f"    第 {(i+1)*15} 秒  仍未启动", flush=True)

    if conn is None:
        print("\n  15 分钟内未恢复 SSH，**需人工检查设备**")
        return 1

    events = []
    try:
        # 启动后给设备一点时间稳定，避免读到启动中途的配置
        print("    等 30 秒让配置稳定 …")
        time.sleep(30)

        raw = conn.send_command(f"display current-configuration interface {PORT}",
                                read_timeout=40)
        got = [ln.rstrip() for ln in raw.splitlines()
               if ln.strip() and ln.strip() not in ("#", "return")]
        print()
        print("=" * 78)
        print("验证")
        print("=" * 78)
        print(f"    重启前（下发后）  : ['interface GigabitEthernet0/0/6', ' shutdown',"
              f" ' port link-type access', ' port default vlan 13']")
        print(f"    重启后            : {got}")
        print(f"    基线              : {BASELINE}")
        ok = got == BASELINE
        print()
        print(f"    [{'OK  ' if ok else 'FAIL'}] 重启后端口自动恢复")
        events.append({"item": "重启后端口自动恢复", "detail": f"{got}", "ok": ok})

        # 整份 running 再看一眼，确认 shutdown 彻底消失
        running = conn.send_command("display current-configuration", read_timeout=120)
        (OUT / "t7_running_after_reboot.txt").write_bytes(running.encode("utf-8"))
        lines, grab, seg = running.splitlines(), False, []
        for ln in lines:
            s = ln.strip()
            if s == f"interface {PORT}":
                grab = True
            if grab:
                seg.append(ln.rstrip())
                if s == "#" or (seg and s.startswith("interface ") and len(seg) > 1):
                    break
        has = any(ln.strip() == "shutdown" for ln in seg)
        print(f"    重启后 running 段：{seg}")
        print(f"    [{'OK  ' if not has else 'FAIL'}] running 中已无 shutdown")
        events.append({"item": "重启后 running 中已无 shutdown",
                       "detail": f"{seg}", "ok": not has})

        # 设备没被重启搞坏：端口仍然在线
        brief = conn.send_command("display interface brief", read_timeout=90)
        up = [ln.split()[0] for ln in brief.splitlines()
              if ln.strip() and len(ln.split()) >= 3
              and ln.split()[0].startswith("GigabitEthernet")
              and ln.split()[1] == "up"]
        print(f"    重启后 PHY=up 的 GE 口：{up}")
        events.append({"item": "重启后设备仍在线", "detail": f"{up}", "ok": bool(up)})

        # 顺带：Vlanif241 是否还在（设备自身可达性的前提）
        vlanif = [ln.strip() for ln in lines if ln.strip() == "interface Vlanif241"]
        print(f"    Vlanif241 仍在配置中：{bool(vlanif)}")
        events.append({"item": "Vlanif241 仍在", "detail": f"{bool(vlanif)}",
                       "ok": bool(vlanif)})

    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    (OUT / "step7c_findings.json").write_bytes(
        json.dumps(events, ensure_ascii=False, indent=2).encode("utf-8"))
    print(f"\n发现已落盘 step7c_findings.json（{len(events)} 条）")
    return 0 if all(e["ok"] for e in events if e["ok"] is not None) else 1


if __name__ == "__main__":
    raise SystemExit(main())
