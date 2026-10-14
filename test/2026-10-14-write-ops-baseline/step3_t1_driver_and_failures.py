"""T1 + T5：配置下发基础（视图 / driver）与失败模式。

**为什么这两个先做**：T1 是其余全部的前提。V7 §4.3.2 只用 Netmiko 跑过 `send_command`
（只读），**写入路径一次都没验证过**——`send_config_set` 会不会自动 `system-view`、
回显长什么样、失败时是什么形态，全是空白。不摸清这些，后面 T2~T7 的「成功」都可能是假的。

T5 的价值在「没有设备时」最高：正常路径可以照文档写，异常路径只能靠实测。

实验端口：GE0/0/2（shutdown 实验组，管理 up / 物理 down，做完立即恢复）。

**红线**：不 save、不 write memory、不调 save_config()。本脚本跑完 GE0/0/2 必须回到基线。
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
PORT = "GigabitEthernet0/0/2"          # T1 用，做完恢复
BASELINE_PORT_CFG = [                  # step2 存档的基线，**保留前导空格**，逐字节比对
    "interface GigabitEthernet0/0/2",
    " port link-type access",
    " port default vlan 13",
]
OUT = Path(__file__).resolve().parent
FINDINGS: list[dict] = []


def note(section: str, item: str, detail: str, ok=None) -> None:
    FINDINGS.append({"section": section, "item": item,
                     "detail": detail, **({"ok": ok} if ok is not None else {})})
    mark = {True: "OK  ", False: "FAIL", None: "    "}[ok]
    print(f"  [{mark}] {item}\n         {detail}")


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
    return ConnectHandler(
        device_type="huawei_vrp", host=TARGET,
        port=int(creds.get("ssh_port") or 22),
        username=creds["ssh_username"], password=creds["ssh_password"],
        conn_timeout=15, timeout=30, fast_cli=False,
    )


def port_cfg(conn, port: str) -> list[str]:
    """读单端口配置，去掉空行 / 分隔符 / return，只留真正的配置行。"""
    raw = conn.send_command(f"display current-configuration interface {port}",
                            read_timeout=30)
    keep = [ln for ln in raw.splitlines()
            if ln.strip() and ln.strip() not in ("#", "return")]
    return [ln.rstrip() for ln in keep]


def main() -> None:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    conn = connect(keys)
    try:
        print("=" * 78)
        print("T1 配置下发基础：视图与 driver")
        print("=" * 78)

        print("\n--- 起点：确认 GE0/0/2 仍是基线 ---")
        start = port_cfg(conn, PORT)
        print(f"    {start}")
        assert start == BASELINE_PORT_CFG, f"基线不符: {start}"

        # T1.1 / T1.2 —— 不手工 system-view，直接下发。
        # Netmiko 的 send_config_set 理论上会自己 config_mode()，但 huawei_vrp
        # 这个 driver 从没在本仓库验证过。
        print(f"\n--- T1.1 直接 send_config_set，不手工进 system-view ---")
        t0 = time.monotonic()
        try:
            raw = conn.send_config_set(
                [f"interface {PORT}", "shutdown"],
                cmd_verify=True, read_timeout=30)
            dt = time.monotonic() - t0
            print("    回显原文 >>>")
            for ln in raw.splitlines():
                print("      |", ln)
            print("    <<<")
            note("T1", "send_config_set 自动切视图", f"{dt:.2f}s 返回，未抛异常", True)
            (OUT / "t1_send_config_set_raw.txt").write_text(raw, encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            note("T1", "send_config_set 自动切视图",
                 f"{type(exc).__name__}: {exc}", False)

        # T1.2 —— 真的进了 running-config 吗？回显好看不代表配置生效。
        print("\n--- T1.2 读回 running-config 验证 ---")
        after = port_cfg(conn, PORT)
        print(f"    {after}")
        wrote = any(ln.strip() == "shutdown" for ln in after)
        note("T1", "shutdown 真的进了 running-config",
             f"读回 = {after}", wrote)

        # 当前视图：driver 有没有退出 config mode
        print("\n--- T1.3 会话当前视图 ---")
        try:
            prompt_probe = conn.send_command("display current-configuration interface "
                                             f"{PORT} | include shutdown", read_timeout=20)
            note("T1", "会话仍可用",
                 f"读回 = {prompt_probe.strip()!r}", True)
        except Exception as exc:  # noqa: BLE001
            note("T1", "会话仍可用", f"{type(exc).__name__}: {exc}", False)

        # T2.4 的前置观察：幂等
        print("\n--- T5.4 / T2.4 幂等性：再发一次同样的 shutdown ---")
        try:
            raw2 = conn.send_config_set(
                [f"interface {PORT}", "shutdown"], cmd_verify=True, read_timeout=30)
            print("    回显 >>>")
            for ln in raw2.splitlines():
                print("      |", ln)
            print("    <<<")
            after2 = port_cfg(conn, PORT)
            dup = [ln for ln in after2 if ln.strip() == "shutdown"]
            note("T5", "重复下发 shutdown 幂等",
                 f"第二次读回 {after2}；shutdown 行数 = {len(dup)}", len(dup) == 1)
            (OUT / "t5_idempotent_raw.txt").write_text(raw2, encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            note("T5", "重复下发 shutdown 幂等", f"{type(exc).__name__}: {exc}", False)

        # 恢复，给后面几个 T 一个干净的起点
        print("\n--- 恢复 GE0/0/2 到基线 ---")
        conn.send_config_set(
            [f"interface {PORT}", "undo shutdown"], cmd_verify=True, read_timeout=30)
        restored = port_cfg(conn, PORT)
        print(f"    {restored}")
        note("T1", "undo shutdown 后回到基线",
             f"读回 {restored} vs 基线 {BASELINE_PORT_CFG}",
             restored == BASELINE_PORT_CFG)

        # ---- T5.1 对不存在的端口下发 ----
        print("\n" + "=" * 78)
        print("T5.1 对不存在的端口下发")
        print("=" * 78)
        for bad in ("GigabitEthernet0/0/99", "GigabitEthernet9/9/99"):
            try:
                raw = conn.send_config_set(
                    [f"interface {bad}", "shutdown"], cmd_verify=True, read_timeout=25)
                print(f"    {bad} 未抛异常，回显 >>>")
                for ln in raw.splitlines():
                    print("      |", ln)
                print("    <<<")
                note("T5", f"不存在端口 {bad} 的回显形态",
                     "未抛异常，需按回显文本判定失败", None)
                (OUT / f"t5_bad_port_{bad.replace('/', '_')}.txt").write_text(
                    raw, encoding="utf-8")
            except Exception as exc:  # noqa: BLE001
                note("T5", f"不存在端口 {bad}",
                     f"{type(exc).__name__}: {exc}", None)

        # ---- T5.2 视图外直接下发（不带 interface 行）----
        print("\n" + "=" * 78)
        print("T5.2 视图外直接下发（不带 interface 行，落点是 system-view）")
        print("=" * 78)
        try:
            # 用一条无害的命令试探：改一个不存在的 vlan 描述不合适，
            # 改用 display 级别无副作用的写入——直接撤销自己，形成自愈。
            raw = conn.send_config_set(["undo shutdown"], cmd_verify=True, read_timeout=25)
            print("    回显 >>>")
            for ln in raw.splitlines():
                print("      |", ln)
            print("    <<<")
            note("T5", "视图外下发行为",
                 "在 system-view 下发 undo shutdown（对默认端口无副作用）", None)
            (OUT / "t5_viewlevel_raw.txt").write_text(raw, encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            note("T5", "视图外下发行为", f"{type(exc).__name__}: {exc}", None)

        # ---- T5.3 大输出的耗时（定 read_timeout 用）----
        print("\n" + "=" * 78)
        print("T5.3 大输出耗时（后续写 enforce 定 read_timeout 的依据）")
        print("=" * 78)
        for cmd, timeout in (("display current-configuration", 120),
                             ("display interface brief", 90),
                             ("display mac-address", 60)):
            t0 = time.monotonic()
            try:
                raw = conn.send_command(cmd, read_timeout=timeout)
                dt = time.monotonic() - t0
                note("T5", f"`{cmd}` 耗时",
                     f"{dt:.2f}s，{len(raw)} 字符 / {len(raw.splitlines())} 行", None)
            except Exception as exc:  # noqa: BLE001
                note("T5", f"`{cmd}` 耗时",
                     f"{time.monotonic()-t0:.2f}s 后失败 {type(exc).__name__}: {exc}", False)

        # ---- 收尾：确认 GE0/0/2 已回到基线 ----
        print("\n" + "=" * 78)
        print("收尾校验：GE0/0/2 必须等于基线")
        print("=" * 78)
        final = port_cfg(conn, PORT)
        clean = final == BASELINE_PORT_CFG
        note("T1", "GE0/0/2 已恢复基线",
             f"读回 {final}", clean)
        if not clean:
            print("    **未恢复！手工介入：undo shutdown / port default vlan 13**")

    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    (OUT / "step3_findings.json").write_text(
        json.dumps(FINDINGS, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n发现已落盘 step3_findings.json（{len(FINDINGS)} 条）")


if __name__ == "__main__":
    main()
