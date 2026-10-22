"""W3-1：角色复核报表（**纯导出，不改库、不连设备**）。

**为什么不用连设备**：需要的三样东西库里都有——
① 接口与角色：`switch_ports`；
② 端口上的 MAC 数：`switch_ports.mac_count`（采集轮回写）与 `device_ledger`（现算）；
③ LLDP 邻居：`lldp_neighbors`；
④ **voice VLAN 特征**：`config_backups.content`（`display current-configuration` 原文）
   ——**`voice-vlan` 行只能从设备原文看**，`switch_ports.voice_vlan` 全库为空
   （没有解析器写它），所以这一列必须从备份原文里现解析。

**输出两份**：
- `role_review_all.csv`：全部 2469 口，一行一口（排序：switch_id, port_ifindex）；
- `by_switch/switch_<id>.csv`：按台切分（单台最多 51 行，便于人工逐台过）。

**为什么「voice_vlan」这一列必须在这里给出**：`shutdown` 的四道护栏里有一道是
「带 voice VLAN 的口不自动阻断」（V7 §5.1）——**判据只能读设备原文**，
而库里那一列恒为空。**不把它摆到人工面前，复核的人就看不到一个必须人工排除的口。**

**CSV 用 UTF-8 BOM**：Excel 打开中文不乱码。
"""

from __future__ import annotations

import csv
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.models import (  # noqa: E402
    ConfigBackup,
    DeviceLedger,
    LldpNeighbor,
    Switch,
    SwitchPort,
)
from netpulse.running_config import block_for, interface_blocks  # noqa: E402

OUT_DIR = Path(r"D:\test\NetPulse\test\2026-10-22-w3-1-role-review")

FIELDS = [
    "switch_id", "switch_name", "ip_address", "firmware_version",
    "port_ifindex", "port_name", "role", "link_type",
    "access_vlan", "native_vlan", "allowed_vlans",
    "description", "admin_status", "oper_status",
    "mac_count", "mac_count_now", "lldp_peer",
    "voice_vlan_in_config", "suspect_cascade", "enforce_suppressed",
    "last_poll_time",
]


def voice_vlan_ports(content: str) -> set[str]:
    """配置原文里带 `voice-vlan` 的接口块名集合。

    **只认接口块里的 `voice-vlan` 行**——`undo voice-vlan` 不算（那是撤销）。
    `interface_blocks` 返回的是 `list[tuple[名, 正文]]`，不是字典。
    """
    hits = set()
    for name, body in interface_blocks(content):
        for line in (body or "").splitlines():
            stripped = line.strip()
            if stripped.startswith("voice-vlan"):
                hits.add(name)
                break
    return hits


def main() -> None:
    engine = make_engine(load_password())
    with Session(engine) as session:
        switches = {s.id: s for s in session.query(Switch).all()}
        ports = list(session.query(SwitchPort).order_by(
            SwitchPort.switch_id, SwitchPort.port_ifindex).all())
        neighbors = defaultdict(list)
        for row in session.query(LldpNeighbor).all():
            if row.local_port_ifindex is None:
                continue
            label = " / ".join(filter(None, [
                row.remote_sys_name, row.remote_port_id, row.remote_chassis_id]))
            neighbors[(row.switch_id, row.local_port_ifindex)].append(label)
        # 现算的 MAC 数（`switch_ports.mac_count` 是采集轮回写的，可能滞后）
        live = defaultdict(int)
        for row in session.execute(text(
                "select current_switch_id, current_port_ifindex, count(*)"
                " from device_ledger"
                " where current_switch_id is not null and current_port_ifindex is not null"
                " group by current_switch_id, current_port_ifindex")).all():
            live[(int(row[0]), int(row[1]))] = int(row[2])
        # 每台最新一份配置原文
        configs = {}
        for switch_id, content in session.execute(text(
                "select switch_id, content from config_backups"
                " where id in (select max(id) from config_backups group by switch_id)")).all():
            configs[int(switch_id)] = content or ""
        voice = {sid: voice_vlan_ports(content) for sid, content in configs.items()}

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    by_dir = OUT_DIR / "by_switch"
    by_dir.mkdir(exist_ok=True)

    rows = []
    for port in ports:
        switch = switches.get(port.switch_id)
        key = (port.switch_id, port.port_ifindex)
        peers = neighbors.get(key) or []
        rows.append({
            "switch_id": port.switch_id,
            "switch_name": switch.name if switch else "",
            "ip_address": switch.ip_address if switch else "",
            "firmware_version": switch.firmware_version if switch else "",
            "port_ifindex": port.port_ifindex,
            "port_name": port.port_name,
            "role": port.role or "",
            "link_type": port.link_type or "",
            "access_vlan": port.access_vlan if port.access_vlan is not None else "",
            "native_vlan": port.native_vlan if port.native_vlan is not None else "",
            "allowed_vlans": port.allowed_vlans or "",
            "description": port.description or "",
            "admin_status": port.admin_status or "",
            "oper_status": port.oper_status or "",
            "mac_count": port.mac_count if port.mac_count is not None else "",
            "mac_count_now": live.get(key, 0),
            "lldp_peer": " | ".join(peers),
            "voice_vlan_in_config": "1" if port.port_name in voice.get(port.switch_id, set()) else "",
            "suspect_cascade": "1" if port.suspect_cascade else "",
            "enforce_suppressed": "1" if port.enforce_suppressed else "",
            "last_poll_time": port.last_poll_time.isoformat() if port.last_poll_time else "",
        })

    def write(path: Path, items) -> None:
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(items)

    write(OUT_DIR / "role_review_all.csv", rows)

    grouped = defaultdict(list)
    for row in rows:
        grouped[row["switch_id"]].append(row)
    for switch_id, items in grouped.items():
        write(by_dir / f"switch_{switch_id}.csv", items)

    # ---- 汇总 ----
    def count(field, want=None):
        total = len(rows)
        if want is None:
            return sum(1 for r in rows if str(r[field]).strip() != "")
        return sum(1 for r in rows if str(r[field]).strip() == want)

    print(f"输出目录: {OUT_DIR}")
    print(f"  role_review_all.csv  {len(rows)} 行")
    print(f"  by_switch/  {len(grouped)} 个文件")
    print()
    print("=== 角色分布 ===")
    by_role = defaultdict(int)
    for row in rows:
        by_role[row["role"] or "(空)"] += 1
    for role, n in sorted(by_role.items(), key=lambda kv: -kv[1]):
        print(f"  {role:<12} {n}")
    print()
    print("=== 链路类型分布 ===")
    by_link = defaultdict(int)
    for row in rows:
        by_link[row["link_type"] or "(NULL)"] += 1
    for link, n in sorted(by_link.items(), key=lambda kv: -kv[1]):
        print(f"  {link:<12} {n}")
    print()
    print("=== 人工必须重点看的口 ===")
    print(f"  user 角色（可能被阻断）: {count('role', 'user')}")
    print(f"  其中带 voice-vlan（护栏不自动阻断）: "
          f"{sum(1 for r in rows if r['role'] == 'user' and r['voice_vlan_in_config'] == '1')}")
    print(f"  其中有 LLDP 邻居（可能是互联口）: "
          f"{sum(1 for r in rows if r['role'] == 'user' and r['lldp_peer'])}")
    print(f"  其中 mac_count_now > 0（口上有终端）: "
          f"{sum(1 for r in rows if r['role'] == 'user' and r['mac_count_now'])}")
    print(f"  端口数最多的台: ", end="")
    top = sorted(grouped.items(), key=lambda kv: -len(kv[1]))[:5]
    for switch_id, items in top:
        name = items[0]["switch_name"]
        print(f"{switch_id}({name})={len(items)} ", end="")
    print()
    print()
    print("=== 数据来源的缺口（复核时要知道的） ===")
    print(f"  缺配置原文的台（voice_vlan 判不了）: "
          f"{len([s for s in switches.values() if s.id not in configs])}")
    print(f"  link_type 为 NULL 的口: {count('link_type', '')}"
          f"（VRP 对默认 access 口不打印 `port link-type`，**不是缺陷**）")
    print(f"  描述为空的 user 口: "
          f"{sum(1 for r in rows if r['role'] == 'user' and not r['description'])}")
    engine.dispose()


if __name__ == "__main__":
    main()
