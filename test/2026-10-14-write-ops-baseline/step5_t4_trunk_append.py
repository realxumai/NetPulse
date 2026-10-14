"""T4：trunk 追加 VLAN（V7 §二十一），核心是确认「追加 vs 覆盖」语义。

**为什么这条最关键**：V7 §二十一 明写「华为部分 VRP 上，`port trunk allow-pass vlan <id>`
会覆盖整表。本节不把这串文字当成追加命令。§15.8 确认是追加语义时，才允许只提交这一个
VLAN；确认是替换语义时，提交的集合必须等于『本次读到的集合 ∪ {新 VLAN}』。
**确认不了的固件不得 apply**。」

也就是说 §二十一能不能落地、以哪种算法落地，全看这一条实测。
这轮就在实机上把它定死，并把结论回写 §15.8 与 §二十一。

端口用 **GE0/0/10**（基线：仅 `shutdown`，已是 *down，无链路）。
**绝不碰 GE0/0/48**——那是 `description uplink-trunk-to-26`，是到 .26 的真实上联，
在这条上做实验等于拿生产链路当小白鼠。

**红线**：不 save、不 write memory、不调 save_config()。跑完 GE0/0/10 必须回到基线。
"""

import json
import re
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


def port_cfg(conn, port: str = PORT) -> list[str]:
    raw = conn.send_command(f"display current-configuration interface {port}",
                            read_timeout=30)
    return [ln.rstrip() for ln in raw.splitlines()
            if ln.strip() and ln.strip() not in ("#", "return")]


def allowed_vlans(conn, port: str = PORT) -> list[int]:
    """从端口配置里解析 trunk 放行集合。**按数值排序，便于比对。**

    VRP 会把 `177 241 321` 压缩成区间形式输出（如 `177 241 321` 或 `1-10`），
    所以同时要处理 `a b c` 与 `a to b` / `a-b` 两种写法。
    """
    cfg = port_cfg(conn, port)
    joined = " ".join(cfg)
    m = re.search(r"port trunk allow-pass vlan (.+?)(?:\s*$|$)", joined)
    if not m:
        return []
    blob = m.group(1).strip()
    # 去掉可能的 comment-deny / disable 之类后缀
    blob = blob.split("comment")[0].strip()
    out: set[int] = set()
    for tok in blob.replace(" to ", "-").split():
        if "-" in tok:
            a, _, b = tok.partition("-")
            if a.isdigit() and b.isdigit():
                out.update(range(int(a), int(b) + 1))
        elif tok.isdigit():
            out.add(int(tok))
    return sorted(out)


def apply(conn, cmds: list[str]) -> str:
    return conn.send_config_set([f"interface {PORT}"] + cmds,
                                cmd_verify=True, read_timeout=30)


def show(title: str, raw: str) -> None:
    print(f"    {title} >>>")
    for ln in raw.splitlines():
        print("      |", ln)
    print("    <<<")


def main() -> None:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    conn = connect(keys)
    try:
        print(f"端口 {PORT}  起点：{port_cfg(conn)}")
        assert port_cfg(conn) == BASELINE, "起点不是基线，终止"

        # ---- T4.1 建立 trunk ----
        print("\n" + "=" * 78)
        print("T4.1 改 trunk 并设定一个明确的初始集合")
        print("=" * 78)
        raw = apply(conn, ["port link-type trunk",
                           "port trunk allow-pass vlan 177 241 321"])
        show("下发", raw)
        print(f"    读回端口段：{port_cfg(conn)}")
        got = allowed_vlans(conn)
        note("T4", "初始集合 {177,241,321} 写入成功", f"解析到 {got}",
             got == [177, 241, 321])

        # ---- T4.2 核心：add 是追加还是覆盖 ----
        print("\n" + "=" * 78)
        print("T4.2 核心问题：`port trunk allow-pass vlan add 13` 是追加还是覆盖？")
        print("=" * 78)
        raw = apply(conn, ["port trunk allow-pass vlan add 13"])
        show("下发 add 13", raw)
        cfg = port_cfg(conn)
        print(f"    读回端口段：{cfg}")
        got = allowed_vlans(conn)
        is_append = 13 in got and {177, 241, 321}.issubset(set(got))
        note("T4", "add 语义判定",
             f"解析到 {got}；追加语义 = {is_append}", is_append)
        (OUT / "t4_trunk_append.txt").write_text("\n".join(cfg), encoding="utf-8")

        # ---- T4.3 对照：不带 add 会怎样 ----
        print("\n" + "=" * 78)
        print("T4.3 对照组：不带 add 的 `port trunk allow-pass vlan 13`")
        print("=" * 78)
        raw = apply(conn, ["port trunk allow-pass vlan 13"])
        show("下发（无 add）", raw)
        got = allowed_vlans(conn)
        is_replace = got == [13]
        note("T4", "无 add 语义判定",
             f"解析到 {got}；覆盖语义 = {is_replace}", is_replace)

        # ---- T4.4 undo 移除 ----
        print("\n" + "=" * 78)
        print("T4.4 undo 单个 VLAN 的语义")
        print("=" * 78)
        # 先把集合设回 {177,241,321} 再移除 241，这样结果无歧义
        apply(conn, ["port trunk allow-pass vlan 177 241 321"])
        before = allowed_vlans(conn)
        raw = apply(conn, ["undo port trunk allow-pass vlan 241"])
        show("undo 241", raw)
        after = allowed_vlans(conn)
        note("T4", "undo 只移除指定 VLAN",
             f"{before} -> {after}",
             after == [177, 321])

        # ---- T4.5 恢复基线 ----
        print("\n" + "=" * 78)
        print("T4.5 恢复 GE0/0/10 到基线")
        print("=" * 78)
        # 先清 trunk 放行表，再回 access
        apply(conn, ["undo port trunk allow-pass vlan 177 241 321",
                     "port link-type access"])
        final = port_cfg(conn)
        print(f"    读回：{final}")
        note("T4", "恢复基线", f"{final} vs {BASELINE}", final == BASELINE)

        # ---- 结论 ----
        print()
        print("=" * 78)
        print("T4 结论（回写 V7 §15.8 / §二十一）")
        print("=" * 78)
        print(f"  add 语义    = {'追加' if is_append else '覆盖'}")
        print(f"  无 add 语义 = {'覆盖' if is_replace else '追加'}")
        if is_append and is_replace:
            print("  → apply 可以只提交这一个 VLAN（走 add）")
        elif is_replace:
            print("  → apply 必须提交『读到的集合 ∪ {新 VLAN}』，或强制走 add")
        else:
            print("  → 语义未确认，**按 §21.1 不得 apply**")

    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    (OUT / "step5_findings.json").write_text(
        json.dumps(FINDINGS, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n发现已落盘 step5_findings.json（{len(FINDINGS)} 条）")


if __name__ == "__main__":
    main()
