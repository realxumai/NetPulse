"""T7：重启动态验证「不保存配置 → 重启后端口自动恢复」。

V7 的硬约束原文：「准入的 `shutdown` 与 `isolate_vlan` 绝不下发保存命令。
不执行 `write memory` / `save`。设备重启后端口必须自动恢复——这是最后一道兜底。」

**此前只有静态证明**（T2.5：shutdown 在 running、不在 saved）。静态证明的弱点是
它只说明「启动配置文件里没有这条」，没有说明「设备重启后确实会丢掉这条」。
中间还隔着：配置有没有被隐式落盘、saved-configuration 读到的到底是不是
真正会被加载的那份、以及 VRP 的 running/saved 双轨在重启时怎么合流。
这些只能靠一次真的重启来回答。

**交互的关键点**：`reboot` 时 VRP 会问两次——
    Configuration has been modified, save or not? [Y/N]:
    This system will reboot! Continue? [Y/N]:
第一次**必须答 N**。答 Y 等于 save_config()，会把 shutdown 写进启动配置，
整个实验的前提当场作废，还会留下一个「重启后端口仍是 down」的假象。

实验端口 GE0/0/6（基线：access + vlan 13，无 shutdown）。
**红线**：全程不 save、不 write memory、不调 save_config()。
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
FINDINGS: list[dict] = []


def note(item: str, detail: str, ok=None) -> None:
    FINDINGS.append({"item": item, "detail": detail,
                     **({"ok": ok} if ok is not None else {})})
    mark = {True: "OK  ", False: "FAIL", None: "    "}[ok]
    print(f"  [{mark}] {item}\n         {detail}")


def creds_for(keys):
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
        return ConnectHandler(device_type="huawei_vrp", host=TARGET,
                              port=int(creds.get("ssh_port") or 22),
                              username=creds["ssh_username"],
                              password=creds["ssh_password"],
                              conn_timeout=15, timeout=30, fast_cli=False)
    return connect


def port_cfg(conn, port: str = PORT) -> list[str]:
    raw = conn.send_command(f"display current-configuration interface {port}",
                            read_timeout=30)
    return [ln.rstrip() for ln in raw.splitlines()
            if ln.strip() and ln.strip() not in ("#", "return")]


def segment(text: str, port: str) -> str:
    """段落边界是行首 `#`，不是 `return`（step4 已经在这上面栽过一次）。"""
    out, grab = [], False
    for ln in text.splitlines():
        s = ln.strip()
        if s == f"interface {port}":
            grab = True
            out.append(ln.rstrip())
            continue
        if grab:
            if s == "#" or s.startswith("interface "):
                break
            out.append(ln.rstrip())
    return "\n".join(out)


def main() -> None:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    connect = creds_for(keys)

    conn = connect()
    try:
        print("=" * 78)
        print(f"T7.1 在 {PORT} 下发 shutdown，并确认它不在 saved 里")
        print("=" * 78)
        print(f"    起点：{port_cfg(conn)}")
        assert port_cfg(conn) == BASELINE, "起点不是基线，终止"

        conn.send_config_set([f"interface {PORT}", "shutdown"],
                             cmd_verify=True, read_timeout=30)
        print(f"    下发后：{port_cfg(conn)}")

        running = conn.send_command("display current-configuration", read_timeout=120)
        saved = conn.send_command("display saved-configuration", read_timeout=120)
        (OUT / "t7_running_before_reboot.txt").write_text(running, encoding="utf-8")
        (OUT / "t7_saved_before_reboot.txt").write_text(saved, encoding="utf-8")

        r_seg = segment(running, PORT)
        s_seg = segment(saved, PORT)
        r_has = any(ln.strip() == "shutdown" for ln in r_seg.splitlines())
        s_has = any(ln.strip() == "shutdown" for ln in s_seg.splitlines())
        print(f"    running 段：{r_seg.splitlines()}")
        print(f"    saved   段：{s_seg.splitlines()}")
        note("shutdown 在 running 中", str(r_has), r_has)
        note("shutdown 不在 saved 中", str(s_has), not s_has)

        # ---- T7.2 reboot ----
        print()
        print("=" * 78)
        print("T7.2 reboot（第一次提问必须答 N，答 Y 等于 save_config）")
        print("=" * 78)
        try:
            out = conn.send_command("reboot", expect_string=r"save or not",
                                    read_timeout=20)
            print("    第一问 >>>")
            for ln in out.splitlines():
                print("      |", ln)
            print("    <<<  → 答 N")
            conn.write_channel("N\n")
            out2 = conn.read_until_pattern(pattern=r"Continue\?", timeout=20)
            print("    第二问 >>>")
            print("      |", out2.strip())
            print("    <<<  → 答 Y")
            conn.write_channel("Y\n")
            time.sleep(3)
            print("    已发出重启指令")
        except Exception as exc:  # noqa: BLE001
            note("reboot 交互", f"{type(exc).__name__}: {exc}", False)
        finally:
            try:
                conn.disconnect()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        note("下发阶段", f"{type(exc).__name__}: {exc}", False)
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    # ---- T7.3 等设备回来 ----
    print()
    print("=" * 78)
    print("T7.3 等待设备重启完成（轮询 SSH，最长 10 分钟）")
    print("=" * 78)
    up_at = None
    for i in range(60):
        time.sleep(10)
        try:
            c2 = connect()
            up_at = time.monotonic() - (time.monotonic() - 10 * (i + 1))
            print(f"    第 {(i+1)*10} 秒 SSH 恢复")
            c2.disconnect()
            break
        except Exception:  # noqa: BLE001
            print(f"    第 {(i+1)*10} 秒 仍未启动")
            continue

    if up_at is None:
        note("设备重启完成", "10 分钟内未恢复 SSH，需人工检查", False)
    else:
        # ---- T7.4 读回验证 ----
        print()
        print("=" * 78)
        print("T7.4 重启后读回：端口必须已自动回到基线")
        print("=" * 78)
        # 启动后可能需要一点时间才稳定
        time.sleep(20)
        conn2 = connect()
        try:
            got = port_cfg(conn2)
            print(f"    {PORT} = {got}")
            note("重启后端口自动恢复", f"{got} vs 基线 {BASELINE}", got == BASELINE)

            running2 = conn2.send_command("display current-configuration",
                                          read_timeout=120)
            (OUT / "t7_running_after_reboot.txt").write_text(running2, encoding="utf-8")
            seg2 = segment(running2, PORT)
            has2 = any(ln.strip() == "shutdown" for ln in seg2.splitlines())
            note("重启后 running 中无 shutdown", f"{seg2.splitlines()}", not has2)

            # 顺带确认设备整体没被重启搞坏
            brief = conn2.send_command("display interface brief", read_timeout=90)
            up_ports = [ln.split()[0] for ln in brief.splitlines()
                        if ln.strip() and len(ln.split()) >= 3
                        and ln.split()[0].startswith("GigabitEthernet")
                        and ln.split()[1] == "up"]
            note("重启后仍有端口在线", f"{up_ports[:5]} … 共 {len(up_ports)} 个 GE 口 PHY=up", None)
        finally:
            try:
                conn2.disconnect()
            except Exception:  # noqa: BLE001
                pass

    (OUT / "step7_findings.json").write_text(
        json.dumps(FINDINGS, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n发现已落盘 step7_findings.json（{len(FINDINGS)} 条）")


if __name__ == "__main__":
    main()
