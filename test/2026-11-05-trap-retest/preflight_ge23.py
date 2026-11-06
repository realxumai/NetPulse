"""A/B 两臂的**前置只读预检**：GE0/0/2 与 GE0/0/3 能不能拔、拔了会不会切断接收链路。

用户指定用 `.27` 的 GE2 与 GE3 口做插拔。拔线前先核四件事，**任何一条不过就不拔**：

1. **口上有没有真实终端**——`display mac-address` 里这两个口学到的 MAC 数。
   有终端就等于我把别人的网断了（AGENTS 测 `shutdown` 能力时用的就是
   「`oper_status='up'` 且 `mac_count=0`」那两条硬条件，拔线同理）。
   **两张表端口名形态不同**：`display interface brief` 给**全名** `GigabitEthernet0/0/2`，
   `display mac-address` 的 `Learned-From` 给**短名** `GE0/0/2`（10-16 踩过），
   所以按**整列相等**挑行、两种形态都试，**不用 `| include`**（`GE0/0/2` 会连
   `GE0/0/20`~`29` 一起捞出来）。
2. **这两个口在不在 Vlanif241 里**——默认路由 `0.0.0.0/0 → 192.127.241.254` 走 `Vlanif241`，
   若拔的口是它的成员，**拔线会切断接收链路本身**，零包就是假结论（10-16 为这条立了
   `route_risk` 判据，当时结论是 false，但口不同必须重判）。
3. **台账里的角色**——`role` 是 `uplink`/`downlink` 的口不能碰（AGENTS 白名单式护栏）。
4. **设备到 `192.127.32.11`（NAT 入口）通不通**——VRP `ping`。不通就先把路由问题排掉，
   别拿「设备不发」当结论。

顺带取**本轮起点读数**：`display snmp-agent target-host`（应为空）、
`display snmp-agent statistics` 的 Trap/Inform 计数、`display current-configuration` 的
sha256（应等于 15:30 取的新基线 `310fe78f…`；**不等于就说明这半小时里设备又被动过**）。

全程只读：一条写命令都不发，`system-view` 都不进。
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from netmiko import ConnectHandler  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch, SwitchPort  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

TARGET = "192.127.241.27"
SWITCH_ID = 3172
EXPECT_SYSNAME = "test"
HYPERVISOR = "192.127.32.11"
BASELINE_SHA_PREFIX = "310fe78f"          # 2026-11-05 15:30 本轮新取的基线
MGMT_VLAN = "241"                          # 默认路由所在 SVI
PORTS = [("GigabitEthernet0/0/2", "GE0/0/2"), ("GigabitEthernet0/0/3", "GE0/0/3")]

BANNER = ("Info: The max number of VTY", "of current VTY users on line",
          "The current login time is")
FORBIDDEN_MARKS = ("system-view", "config", "undo", "save", "reset")


def _clean(raw: str) -> str:
    return "\n".join(ln for ln in raw.splitlines()
                     if not any(ln.strip().startswith(m) for m in BANNER)).strip()


def read_only(cmd: str) -> str:
    """守卫：本脚本只允许 `display` / `ping` 开头。"""
    head = cmd.strip().split()[0].lower()
    if head not in ("display", "ping"):
        raise RuntimeError(f"预检脚本拒绝发送非只读命令：{cmd!r}")
    for bad in FORBIDDEN_MARKS:
        if bad in cmd.lower() and head != "display":
            raise RuntimeError(f"预检脚本拒绝含 {bad!r} 的命令：{cmd!r}")
    return cmd


def rows_for(text: str, names: tuple[str, ...]) -> list[str]:
    """按**整列相等**挑行（两列都试：全名与短名），不做子串匹配。"""
    hit = []
    for ln in text.splitlines():
        cols = ln.split()
        if not cols:
            continue
        if cols[0] in names or (len(cols) > 1 and cols[1] in names):
            hit.append(ln.strip())
    return hit


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    with Session(make_engine(pwd)) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        assert sw.ip_address == TARGET, "定位到的不是 .27"
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, sshp)
        ports = s.scalars(select(SwitchPort).where(SwitchPort.switch_id == SWITCH_ID)).all()
        ledger = {}
        for full, short in PORTS:
            for sp in ports:
                if (sp.port_name or "").strip() in (full, short):
                    ledger[full] = {"ifindex": sp.port_ifindex, "role": sp.role,
                                    "oper": sp.oper_status, "admin": sp.admin_status,
                                    "link_type": sp.link_type, "mac_count": sp.mac_count,
                                    "suspect_cascade": bool(sp.suspect_cascade)}
    out = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "ledger": ledger, "checks": {}}

    print("=" * 78)
    print("① 台账侧（库里最后一次采集的读数，**不能当现状**，只作对照）")
    print("=" * 78)
    for k, v in ledger.items():
        print(f"  {k}: {v}")
    for full, _ in PORTS:
        v = ledger.get(full)
        if v and v["role"] in ("uplink", "downlink", "management"):
            print(f"  !! {full} 的 role={v['role']} —— **这个口不能拔**")
            return 2

    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=15, timeout=40, fast_cli=False)
    try:
        ns = _clean(conn.send_command(read_only(
            "display current-configuration | include sysname"), read_timeout=30))
        print(f"\n  sysname 核对：期望 {EXPECT_SYSNAME!r} 实得 {ns!r}")
        if EXPECT_SYSNAME not in ns:
            print("  !! 不符 —— 断开"); return 2

        print("\n" + "=" * 78)
        print("② 设备侧现状：这两个口的链路与管理 VLAN 成员")
        print("=" * 78)
        brief = _clean(conn.send_command(read_only("display interface brief"),
                                         read_timeout=60))
        macs = _clean(conn.send_command(read_only("display mac-address"), read_timeout=90))
        vlan_mgmt = _clean(conn.send_command(read_only(f"display vlan {MGMT_VLAN}"),
                                             read_timeout=60))
        out["checks"]["interface_brief"] = {}
        out["checks"]["mac_on_port"] = {}
        for full, short in PORTS:
            b = rows_for(brief, (full, short))
            m = rows_for(macs, (full, short))
            out["checks"]["interface_brief"][full] = b
            out["checks"]["mac_on_port"][full] = m
            print(f"\n  $ display interface brief → {full}")
            for ln in b or ["<没有匹配行>"]:
                print(f"      {ln[:120]}")
            print(f"  $ display mac-address → {full} 上学到 {len(m)} 条 MAC")
            for ln in m[:6]:
                print(f"      {ln[:120]}")
            if len(m) > 0:
                print(f"      ★ 口上有 {len(m)} 条 MAC —— 拔它会把它们的流量打断，"
                      f"请人工确认这些是不是可断的测试终端")

        print(f"\n  $ display vlan {MGMT_VLAN}（管理/默认路由所在 SVI）")
        # **按整列 token 相等**判成员，不做子串匹配（`GE0/0/2` 会命中 `GE0/0/20`~`29`）
        names = {n for pair in PORTS for n in pair}
        member_hit = [ln.strip() for ln in vlan_mgmt.splitlines()
                      if any(tok.strip(":,()") in names for tok in ln.split())]
        out["checks"]["vlan_241"] = {"lines": vlan_mgmt.count("\n") + 1,
                                     "target_ports_in_mgmt_vlan": member_hit}
        for ln in member_hit or ["      （GE2/GE3 **不在** Vlanif241 的成员里）"]:
            print(f"      {ln[:120]}")
        if member_hit:
            print("  !! ★ 拔这两个口会切断设备到接收端的链路 —— **实验作废，换一个口**")
            return 3

        print("\n" + "=" * 78)
        print(f"③ 设备 → NAT 入口 {HYPERVISOR} 的可达性")
        print("=" * 78)
        ping = _clean(conn.send_command(read_only(f"ping -c 3 {HYPERVISOR}"),
                                        read_timeout=60))
        out["checks"]["ping_hypervisor"] = ping
        print(f"  {ping[:400]}")

        print("\n" + "=" * 78)
        print("④ 起点读数（target-host / 计数 / 基线哈希）")
        print("=" * 78)
        start = {}
        for cmd in ("display snmp-agent target-host", "display snmp-agent statistics",
                    "display snmp-agent inform", "display snmp-agent sys-info version",
                    "display current-configuration"):
            t = _clean(conn.send_command(read_only(cmd), read_timeout=180))
            if cmd == "display current-configuration":
                dg = hashlib.sha256(t.encode("utf-8", "replace")).hexdigest()
                start["config_sha256"] = dg
                start["baseline_matches_1530"] = dg.startswith(BASELINE_SHA_PREFIX)
                print(f"  config sha256 {dg[:16]}… · 与 15:30 新基线一致："
                      f"{start['baseline_matches_1530']}")
            else:
                keep = [ln.strip() for ln in t.splitlines()
                        if any(k in ln for k in ("PDU", "notification", "Target-host",
                                                 "IP-address", "Trap", "count"))]
                start[cmd] = keep
                print(f"  $ {cmd}")
                for ln in (keep or ["      <空>"])[:8]:
                    print(f"      {ln[:100]}")
        out["start"] = start
        if not start["baseline_matches_1530"]:
            print("  ⚠ 基线已变（这半小时里有人动过设备）——**写臂要以本轮这份为新基线**")

        print("\n结论行：见 stdout 上方 ★ / !! 标记；JSON 留档供 A/B 两臂引用")
        return 0
    finally:
        conn.disconnect()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        p = HERE / f"preflight-ge23-{stamp}.json"
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"留档：{p.relative_to(ROOT)}")


if __name__ == "__main__":
    raise SystemExit(main())
