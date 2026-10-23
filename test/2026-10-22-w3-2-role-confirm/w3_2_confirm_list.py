"""W3-2 第一步：逐台确认角色的**可开工底稿**（纯导出，不改库、不连设备）。

## 为什么不是「清 161 个误标」

2026-10-22 起，先把那 161 个口定位出来，**五条取证路径全部走完，结论是定位不了**：

| 路径 | 结果 |
|---|---|
| 逐口 `port.role` 审计 | 530 条全在 10-19 03:01~08:10，**事故后零条** |
| 事故那条汇总审计（`updated=163`） | **不存在**（现存唯一汇总审计是 `updated=1957`，属 10-19 那次正常全网标记） |
| 端口行创建时间 | `switch_ports` **没有** created_at/updated_at，无法定时间锚点 |
| 07:25 之后新增的端口 | 无新交换机（`created_at` 全在 10-19 前）；两次 `batch_register` 都是 `registered: 0, failed: 4` |
| `link_type` 从 trunk 变 access | **否定**：配置原文侧 2054 个 user 口全为 access(1283)/NULL(771)，trunk **0 个** |

**10-20 CHANGELOG 的判断（「无法逐一定位，不做猜测性回滚」）经今日复核确认是对的**：
猜错会把 10-19 已确认的 1893 个口一起降级，而没有任何证据能划出那 161 个的边界。

## 取证过程里挖出的更大事实

事故那次（161 个）与 10-19 07:25 那次全网标记（1957 个）**用的是同一个函数
（`mark_access_ports_user`），同样只写一条汇总审计、不写逐口审计**。
所以真正的问题不是「161 个错口」，而是：

**2054 个 `user` 口里，1888 个从未被人工逐口确认过**（只有 166 个有逐口 role 审计）。
161 只是这 1888 里的一小部分，而且和其余 1727 个**在数据上无法区分**——
它们都是「机器批量设置」的产物。

## 结构性验证：事故最坏场景在当前数据里不存在

V7 §5.1 记的最坏场景是「一条 `global` 的 `shutdown` 策略遇上被误标成 `user`
的下联 trunk，关掉就是整段下游断网」。**实测这条前提不成立**：

- `user` 口里 `link_type` 为 trunk/hybrid 的：**0 个**
- `user` 口里带 trunk 特征（`allowed_vlans` 非空）的：**0 个**
- 47 个 `uplink` + 47 个 `downlink` **全是 trunk，且一个都没混进 `user`**

所以那 161 个即使全是误标，也**不可能是下联 trunk**——最坏场景的载体不存在。
真正的风险面是另一件事：**634 个机器设置的 `user` 口上挂着终端**（见下）。

## 底稿新增的三列（相对 W3-1 的 21 列）

| 列 | 含义 | 为什么要有 |
|---|---|---|
| `human_confirmed` | 该口有没有逐口 `port.role` 审计 | **「人工确认过」的唯一凭据**。机器批量设置不写逐口审计，所以这一列为空 = 从没被人工确认过 |
| `last_role_audit_at` | 最后一条逐口审计的时间 | 让人看出「上次确认是什么时候」，陈旧的确认该重看 |
| `review_priority` | 复核优先级 | **P1 = 机器设置且口上有终端**（切了会切到人，最该先看）；P2 = 机器设置但口上没终端；P3 = 已人工确认 |

## 优先级口径与实测数字

**口径**：优先级对**全部 2469 口（所有角色）**计算，不只 `user`。
理由是复核的对象是「每个口的角色该是什么」，而不只是「`user` 里有没有混进错的」。
**但只有 `user` 口可能被阻断**，所以汇总里单独拆出了 `user` 那一列。

- **P1：机器设置 + `mac_count > 0`** → **680 个口**（其中 **634 个是 `role='user'`**，
  即真正可能被阻断且从没被人工确认、口上还挂着终端的）。
- **P2：机器设置 + 口上无终端** → **1271 个口**（`user` 口里 1254 个）。
- **P3：已有人工逐口审计** → **518 个口**（其中 **166 个是 `role='user'`**）。

**三个数的口径差异要在复核时记住**：518/1951 是**全角色**，
166/1888 是**只看 `user` 口**。之前 10-20 CHANGELOG 里说的「161 个误标」属于
`user` 口那一档，而**这 1888 个 `user` 口在数据上无法彼此区分**——它们都是机器批量设置的产物。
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
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.models import (  # noqa: E402
    ConfigBackup,
    LldpNeighbor,
    Switch,
    SwitchPort,
)
from netpulse.running_config import (  # noqa: E402
    interface_blocks,
    port_fields_from_config,
)

OUT_DIR = Path(r"D:\test\NetPulse\test\2026-10-22-w3-2-role-confirm")

FIELDS = [
    "review_priority", "human_confirmed", "last_role_audit_at",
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
    `interface_blocks` 返回 `list[tuple[名, 正文]]`。
    """
    hits = set()
    for name, body in interface_blocks(content):
        for line in (body or "").splitlines():
            if line.strip().startswith("voice-vlan"):
                hits.add(name)
                break
    return hits


def main() -> None:
    engine = make_engine(load_password())
    with Session(engine) as session:
        switches = {s.id: s for s in session.query(Switch).all()}
        ports = list(
            session.query(SwitchPort)
            .order_by(SwitchPort.switch_id, SwitchPort.port_ifindex)
            .all()
        )

        neighbors = defaultdict(list)
        for row in session.query(LldpNeighbor).all():
            if row.local_port_ifindex is None:
                continue
            label = " / ".join(
                filter(None, [row.remote_sys_name, row.remote_port_id, row.remote_chassis_id])
            )
            neighbors[(row.switch_id, row.local_port_ifindex)].append(label)

        live = defaultdict(int)
        for row in session.execute(text(
            "select current_switch_id, current_port_ifindex, count(*) from device_ledger "
            "where current_switch_id is not null and current_port_ifindex is not null "
            "group by current_switch_id, current_port_ifindex"
        )).all():
            live[(int(row[0]), int(row[1]))] = int(row[2])

        # ★ 逐口 role 审计：「人工确认过」的唯一凭据（机器批量设置不写逐口审计）
        role_audit = {}
        for target_id, last_at in session.execute(text(
            "select target_id, max(to_char(created_at,'yyyy-mm-dd hh24:mi:ss')) from audit_logs "
            "where action='port.role' and target_id like '%:%' group by target_id"
        )).all():
            role_audit[target_id] = last_at

        configs = {}
        for switch_id, content in session.execute(text(
            "select switch_id, content from config_backups where id in "
            "(select max(id) from config_backups group by switch_id)"
        )).all():
            configs[int(switch_id)] = content or ""
        voice = {sid: voice_vlan_ports(content) for sid, content in configs.items()}

    rows = []
    for port in ports:
        switch = switches.get(port.switch_id)
        key = (port.switch_id, port.port_ifindex)
        peers = neighbors.get(key) or []
        has_mac = bool(port.mac_count and port.mac_count > 0)
        audited_at = role_audit.get(f"{port.switch_id}:{port.port_ifindex}")

        if audited_at:
            priority, human = "P3", "yes"
        elif has_mac:
            priority, human = "P1", ""
        else:
            priority, human = "P2", ""

        rows.append({
            "review_priority": priority,
            "human_confirmed": human,
            "last_role_audit_at": audited_at or "",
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

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    by_dir = OUT_DIR / "by_switch"
    by_dir.mkdir(exist_ok=True)

    def write(path: Path, items) -> None:
        with path.open("w", encoding="utf-8-sig", newline="\n") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(items)

    write(OUT_DIR / "confirm_all.csv", rows)

    grouped = defaultdict(list)
    for row in rows:
        grouped[row["switch_id"]].append(row)
    for switch_id, items in grouped.items():
        write(by_dir / f"switch_{switch_id}.csv", items)

    # ---- 汇总 ----
    print(f"输出目录: {OUT_DIR}")
    print(f"  confirm_all.csv  {len(rows)} 行")
    print(f"  by_switch/  {len(grouped)} 个文件")
    print()

    def count(pred):
        return sum(1 for r in rows if pred(r))

    print("=== 复核优先级（全角色 2469 口）===")
    for p in ("P1", "P2", "P3"):
        n = count(lambda r, p=p: r["review_priority"] == p)
        nu = count(lambda r, p=p: r["review_priority"] == p and r["role"] == "user")
        print(f"  {p}  共 {n:>5}   其中 role=user {nu:>5}")
    print()
    print("=== 关键拆分 ===")
    human = count(lambda r: r["human_confirmed"] == "yes")
    machine = len(rows) - human
    print(f"  人工逐口确认过（有 role 审计）: {human}")
    print(f"  机器批量设置（无 role 审计）:   {machine}  ← 这是 W3-2 要逐台确认的全集")
    hu = count(lambda r: r["human_confirmed"] == "yes" and r["role"] == "user")
    mu = count(lambda r: not r["human_confirmed"] and r["role"] == "user")
    print(f"    └ 只看 user 口：人工确认 {hu} / 机器设置 {mu}")
    print(f"    └ 机器设置的 user 口里，口上有终端: "
          f"{count(lambda r: not r['human_confirmed'] and r['role']=='user' and r['mac_count'])}")
    print(f"    └ 机器设置的 user 口里，oper_status=up: "
          f"{count(lambda r: not r['human_confirmed'] and r['role']=='user' and r['oper_status']=='up')}")
    print()
    print("=== 按角色 × 来源 的交叉表 ===")
    print(f"  {'role':<12} {'人工确认':>8} {'机器设置':>8} {'合计':>6}")
    for role in ("user", "trusted", "uplink", "downlink", "management", "unknown"):
        h = count(lambda r, role=role: r["role"] == role and r["human_confirmed"] == "yes")
        m = count(lambda r, role=role: r["role"] == role and not r["human_confirmed"])
        print(f"  {role:<12} {h:>8} {m:>8} {h+m:>6}")
    print()
    print("=== P1 清单：机器设置且口上有终端（最该先看的）按台分布 ===")
    p1_by_switch = defaultdict(lambda: [0, 0])
    for r in rows:
        if r["review_priority"] == "P1":
            p1_by_switch[(r["switch_id"], r["switch_name"])][0] += 1
            p1_by_switch[(r["switch_id"], r["switch_name"])][1] += int(r["mac_count_now"] or 0)
    print(f"  {'switch':<8} {'name':<28} {'P1口数':>6} {'现挂MAC':>8}")
    for (sid, name), (n, mac) in sorted(p1_by_switch.items(), key=lambda kv: -kv[1][0])[:20]:
        print(f"  {sid:<8} {str(name)[:26]:<28} {n:>6} {mac:>8}")
    print()
    print("=== 结构性验证：事故最坏场景是否存在 ===")
    trunk_user = count(lambda r: r["role"] == "user" and r["link_type"] in ("trunk", "hybrid"))
    trunk_feat = count(lambda r: r["role"] == "user" and str(r["allowed_vlans"]).strip() not in ("", "None"))
    print(f"  user 且 link_type 为 trunk/hybrid: {trunk_user}   （应为 0）")
    print(f"  user 且 allowed_vlans 非空:        {trunk_feat}   （应为 0）")
    print(f"  uplink 全为 trunk: "
          f"{count(lambda r: r['role']=='uplink' and r['link_type']=='trunk')}/47")
    print(f"  downlink 全为 trunk: "
          f"{count(lambda r: r['role']=='downlink' and r['link_type']=='trunk')}/47")
    print()
    print("=== 数据缺口 ===")
    print(f"  缺配置原文的台（voice_vlan 判不了）: "
          f"{len([s for s in switches.values() if s.id not in configs])}")
    print(f"  user 口里描述为空的: "
          f"{count(lambda r: r['role']=='user' and not r['description'])}")
    engine.dispose()


if __name__ == "__main__":
    main()
