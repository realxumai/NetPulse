"""T2 剩余项 + T3：shutdown 的状态观察与「不保存」证明，以及 isolate VLAN。

T1/T5 已经确认了 driver 行为与失败模式，这一轮补 T2 剩下两件必须有实测的事：

  T2.2  shutdown 下发后，`display interface` 的 PHY 到底怎么变。
       采集侧的 `admin_status` 就是从这来的（V7 §5.6 快照字段之一），
       而 §5.2 第 5 条的「shutdown 看 admin_status 仍是 down」这条阻断生效判据，
       依赖的正是这个读数。**没实测过就不知道判据能不能成立。**

  T2.5 「不保存」的静态证明。V7 硬约束写的是「设备重启后端口必须自动恢复」，
       T8 会给动态证明；这里给的是同一命题的静态形式——**下发之后、
       保存之前，running 与 saved 必须不一致，且不一致的正是那一条**。
       如果这条都做不到，重启验证就没有意义。

T3 先解决一个悬而未决的问题：V7 通篇写的是语义 `isolate_vlan`，**没有落到命令**。
华为 VRP 上到底是 `isolate-port vlan` 还是 `port isolate vlan`，只能实测。
本仓库已经因为照抄外部资料错过 5 次 OID，命令名同样不许凭印象。

实验端口：T2 用 GE0/0/2，T3 用 GE0/0/4。两者都是「管理 up / 物理 down」，
做完立即恢复。

**红线**：不 save、不 write memory、不调 save_config()。
"""

import json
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
T2_PORT = "GigabitEthernet0/0/2"
T3_PORT = "GigabitEthernet0/0/4"
BASE = {  # step2 存档，保留前导空格
    T2_PORT: ["interface GigabitEthernet0/0/2",
              " port link-type access", " port default vlan 13"],
    T3_PORT: ["interface GigabitEthernet0/0/4",
              " port link-type access", " port default vlan 13"],
}
OUT = Path(__file__).resolve().parent
FINDINGS: list[dict] = []


def note(section: str, item: str, detail: str, ok=None) -> None:
    FINDINGS.append({"section": section, "item": item, "detail": detail,
                     **({"ok": ok} if ok is not None else {})})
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
    return ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"],
                          password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)


def port_cfg(conn, port: str) -> list[str]:
    raw = conn.send_command(f"display current-configuration interface {port}",
                            read_timeout=30)
    return [ln.rstrip() for ln in raw.splitlines()
            if ln.strip() and ln.strip() not in ("#", "return")]


def phy_of(conn, port: str) -> str:
    """从 display interface brief 抓指定端口那一行，只看前两列（PHY / Protocol）。"""
    raw = conn.send_command("display interface brief", read_timeout=90)
    for ln in raw.splitlines():
        if ln.strip().startswith(port + " "):
            cols = ln.split()
            # cols = [Interface, PHY, Protocol, ...]
            return f"PHY={cols[1]} Protocol={cols[2]}"
    return "未找到该端口"


def apply(conn, port: str, cmds: list[str]) -> str:
    return conn.send_config_set([f"interface {port}"] + cmds,
                                cmd_verify=True, read_timeout=30)


def main() -> None:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    conn = connect(keys)
    try:
        print("=" * 78)
        print("T2.2 shutdown 前后 PHY / Protocol 变化（采集侧 admin_status 的来源）")
        print("=" * 78)
        before = phy_of(conn, T2_PORT)
        print(f"    下发前：{before}")
        raw = apply(conn, T2_PORT, ["shutdown"])
        (OUT / "t2_shutdown_raw.txt").write_text(raw, encoding="utf-8")
        during = phy_of(conn, T2_PORT)
        print(f"    下发后：{during}")
        note("T2", "shutdown 使 PHY 进入 *down",
             f"{before} -> {during}", "*down" in during)

        cfg = port_cfg(conn, T2_PORT)
        note("T2", "running-config 出现 shutdown", f"{cfg}", " shutdown" in cfg)

        # ---- T2.5 不保存的静态证明 ----
        print()
        print("=" * 78)
        print("T2.5 「不保存」的静态证明：running 与 saved 必须不一致")
        print("=" * 78)
        running = conn.send_command("display current-configuration", read_timeout=120)
        saved = conn.send_command("display saved-configuration", read_timeout=120)
        (OUT / "t2_running_with_shutdown.txt").write_text(running, encoding="utf-8")
        (OUT / "t2_saved.txt").write_text(saved, encoding="utf-8")

        # 只比这一段：shutdown 必须在 running 里、不在 saved 里
        def segment(text: str, port: str) -> str:
            """抓整份配置里某端口的段落。

            **边界是行首单独的 `#`，不是 `return`。** `display current-configuration
            interface X` 的输出以 `return` 结尾，而整份 `display current-configuration`
            与 `display saved-configuration` 用行首 `#` 分隔段落，整份**只在最末尾**
            有一个 `return`。

            第 1 版按 `return` 判边界，于是从 GE0/0/2 那行一路抓到文件末尾，
            把 XGigabitEthernet0/0/1~4 的 shutdown 全算进了 GE0/0/2，得出
            「shutdown 也进了 saved」的**错误结论**。设备是无辜的，是探针错了。
            """
            lines = text.splitlines()
            out, grab = [], False
            for ln in lines:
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

        r_seg = segment(running, T2_PORT)
        s_seg = segment(saved, T2_PORT)
        print("    running 中该端口段 >>>")
        for ln in r_seg.splitlines():
            print("      |", ln)
        print("    <<<")
        print("    saved 中该端口段 >>>")
        for ln in s_seg.splitlines():
            print("      |", ln)
        print("    <<<")

        r_has = any(ln.strip() == "shutdown" for ln in r_seg.splitlines())
        s_has = any(ln.strip() == "shutdown" for ln in s_seg.splitlines())
        note("T2", "shutdown 在 running 中", f"{r_has}", r_has)
        note("T2", "shutdown 不在 saved 中", f"{s_has}（应为 False）", not s_has)

        # ---- 恢复 T2 端口 ----
        print("\n--- 恢复 GE0/0/2 ---")
        apply(conn, T2_PORT, ["undo shutdown"])
        after = phy_of(conn, T2_PORT)
        note("T2", "undo shutdown 后 PHY 回落",
             f"{after}", "*down" not in after)

        # ---- T3：先确认命令名 ----
        print()
        print("=" * 78)
        print("T3 隔离 VLAN：先确认命令名（V7 只写了语义 isolate_vlan）")
        print("=" * 78)
        print(f"    T3 端口 {T3_PORT} 基线：{port_cfg(conn, T3_PORT)}")

        candidates = [
            ("isolate-port vlan 13", "isolate-port vlan <id>"),
            ("port isolate vlan 13", "port isolate vlan <id>"),
            ("isolate-port enable", "isolate-port enable"),
            ("port-isolate enable", "port-isolate enable"),
        ]
        accepted = []
        for cmd, label in candidates:
            try:
                raw = conn.send_config_set([f"interface {T3_PORT}", cmd],
                                           cmd_verify=True, read_timeout=25)
            except Exception as exc:  # noqa: BLE001
                note("T3", f"候选命令 {label}", f"抛异常 {type(exc).__name__}: {exc}", None)
                continue
            err = "Error:" in raw
            print(f"    {label:<28} -> {'报错' if err else '被接受'}")
            if not err:
                accepted.append(cmd)
            # 立刻撤销，避免候选命令之间互相污染
            conn.send_config_set([f"interface {T3_PORT}", f"undo {cmd}"],
                                 cmd_verify=True, read_timeout=25)

        note("T3", "被设备接受的隔离命令",
             f"{accepted if accepted else '（无，需换思路）'}", bool(accepted))

        # ---- T3.2~T3.5 对真正可用的那条命令做完整验证 ----
        if accepted:
            cmd = accepted[0]
            print()
            print("=" * 78)
            print(f"T3.2~T3.5 完整验证：`{cmd}`")
            print("=" * 78)
            raw = apply(conn, T3_PORT, [cmd])
            (OUT / "t3_isolate_raw.txt").write_text(raw, encoding="utf-8")
            print("    回显 >>>")
            for ln in raw.splitlines():
                print("      |", ln)
            print("    <<<")

            cfg = port_cfg(conn, T3_PORT)
            print(f"    读回端口段：{cfg}")
            note("T3", "隔离命令进了 running-config",
                 f"{cfg}", any(cmd.split()[0] in ln or "isolate" in ln for ln in cfg))

            # T3.5 与 access vlan 的关系
            note("T3", "access VLAN 是否被连带改动",
                 f"port default vlan 仍为 13 = "
                 f"{any('port default vlan 13' in ln for ln in cfg)}",
                 any("port default vlan 13" in ln for ln in cfg))

            # 恢复
            conn.send_config_set([f"interface {T3_PORT}", f"undo {cmd}"],
                                 cmd_verify=True, read_timeout=30)
            restored = port_cfg(conn, T3_PORT)
            note("T3", "undo 后回到基线",
                 f"{restored} vs {BASE[T3_PORT]}", restored == BASE[T3_PORT])

        # ---- 收尾校验 ----
        print()
        print("=" * 78)
        print("收尾校验")
        print("=" * 78)
        for p in (T2_PORT, T3_PORT):
            got, want = port_cfg(conn, p), BASE[p]
            note("T2/T3", f"{p} 已恢复基线", f"{got}", got == want)

        # 顺便确认整份 running-config 没留下别的痕迹
        final = conn.send_command("display current-configuration", read_timeout=120)
        (OUT / "step4_final_running_config.txt").write_text(final, encoding="utf-8")
        print(f"\n    整份 running-config 已存档：{len(final)} 字符")

    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    (OUT / "step4_findings.json").write_text(
        json.dumps(FINDINGS, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"发现已落盘 step4_findings.json（{len(FINDINGS)} 条）")


if __name__ == "__main__":
    main()
