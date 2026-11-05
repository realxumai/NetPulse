"""端口面板的布局契约。**只读**：不连设备、不下发命令、不改库。

## 为什么布局在后端

端口名有 9 种前缀、同义缩写并存（`GE` 与 `GigabitEthernet`）、还有以数字开头的
（`10GE` / `40GE`），外加一台 5 舱异形（818，101 口，5 个 `unit/slot`）。把
「名字 → `(unit, slot, 序号)`」放前端，等于把领域逻辑放进没有单测的那一层。

类型判定**不在这里自建前缀表**，一律调 `collect_columns.port_kind()`：那是
「这个口算不算端口 / 聚合口 / SVI」的唯一口径，采集写库和本模块必须同源。

## 同一舱内按端口家族分组

一台设备常常在一个 `unit/slot` 里混着几族口（`GE` 24 + `XGE` 4 + `MEth` 1 是常态）。
**按序号混排会让两族都从 1 号开始的口挨在一起**（`GE0/0/1` 紧贴 `XGE0/0/1`），
人得靠前缀去分辨，看二十几格就眼花。所以舱内再按家族分块，顺序取行业惯例：
低速在前、高速在后，管理口单列放在最后。家族键**复用 `media_of()`**，
不另建第二张前缀表——分组与介质推断必须是同一个口径。

## 聚合口：成员与 trunk VLAN 从配置备份读

`Eth-Trunk` 这类聚合口有两个「面板画不出来」的事实：

1. **谁是它的成员**——`switch_ports` 里**没有这一列**。采集只写 ifIndex 与 ifName，
   `apply_link_fields` 只回写 `link_type` / `access_vlan` / `allowed_vlans` 三列。
   成员关系只存在于设备配置里：成员口的接口视图有一行 `eth-trunk N`。
2. **它的 trunk VLAN**——聚合口 2026-10-26 才进 `switch_ports`（W3-4），
   而现存的 77 份配置备份都是 2026-10-19 应用的那一批，那会儿库里还没有这些行，
   `apply_link_fields` 无处可写，于是 `link_type` / `allowed_vlans` 至今为空。

所以本模块**只读地**取该台最新一份 `config_backups`，从原文里补这两件事。
三条口径：

- **库里的值优先，备份只补空。** `switch_ports` 的链路列是判定层也在用的口径
  （`link_type` 决定 `skipped_not_access`），面板显示另一套值会让人以为判定用错了数据。
- **不知道就说不知道。** 没有备份 → `members=None`；配置里没有这个聚合口的块 →
  也是 `None`；块在但一条成员行都没有 → `[]`（「配置里没有成员」是事实，不是未知）。
- **`config_backup_at` 随契约返回**，界面必须把「这是哪天的配置」写出来——
  一份八天前的备份和此刻的设备是两件事。

## 三条不能违反的口径

1. **`short` 只用于显示。** 端口名的真相是 SNMP `ifName`（与配置块名全库逐字相等），
   阻断、快照、解除下发一律用 `name`。把 `short` 拿去下发，在 2815 / 407 那两台
   （一台只认全名、一台只认短名）上会直接发不出去，见 AGENTS.md 的 `interface X` 条。
2. **`admin` / `oper` 在 `last_poll_time` 为空时必须是 `None`。** 那两列有模型默认值
   （`up` / `down`），「没采过」会被画成「up」，运维据此去关口就是拿假数据做决定。
3. **不输出恒为空的字段。** `native_vlan` / `voice_vlan` / `poe_enabled` 全库从未写入。
   给一个永远 `null` 的键，前端迟早把它渲染成「没有」，这个错误比缺字段更难发现
   （V7 §25.2「空列陷阱」）。聚合成员原本也在此列，2026-10-28 起改为**从配置备份
   推导**（见上节），所以它不再是空列。
"""

from __future__ import annotations

import re
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.cli_feedback import parse_port_config
from netpulse.collect_columns import port_kind
from netpulse.collect_health import (
    DEFAULT_PERIOD_SEC,
    collect_stale_threshold_sec,
    interval_state,
    is_collect_stale,
)
from netpulse import db
from netpulse.db import utcnow
from netpulse.errors import ApiError
from netpulse.models import BlockRecord, ConfigBackup, LldpNeighbor, Switch, SwitchPort
from netpulse.running_config import interface_blocks, name_keys

#: 名字里的数字尾巴。**不能用「前缀白名单 + 数字」**：`10GE0/0/1` / `40GE0/0/1`
#: 以数字开头，白名单正则要么把 `10` 吃成序号，要么整条不认。反过来先用
#: `数字(/数字)+` 定位尾巴，前缀自然剩下，新前缀无需改这里。
_TAIL = re.compile(r"(\d+(?:/\d+)+)")
_TAIL_SINGLE = re.compile(r"(\d+)$")

#: 速度只从端口名推断，**不是读到的能力**（库里没有 `speed` 列）。
#: 顺序有意义：`XGigabitEthernet` 必须先于 `GigabitEthernet`，`100GE` 先于 `10GE`。
_MEDIA = (
    ("XGigabitEthernet", "xge"),
    ("TenGigabitEthernet", "10ge"),
    ("100GE", "100ge"),
    ("40GE", "40ge"),
    ("10GE", "10ge"),
    ("MultiGE", "multige"),
    ("GigabitEthernet", "ge"),
    ("MEth", "mgmt"),
    ("Ethernet", "fe"),
    ("XGE", "xge"),
    ("GE", "ge"),
)

#: 显示用缩写。同样是**推断**，只画不存。
_SHORT = (
    ("XGigabitEthernet", "XGE"),
    ("TenGigabitEthernet", "10GE"),
    ("GigabitEthernet", "GE"),
    ("Ethernet", "Eth"),
)

#: 舱内分组的家族顺序：`media_of()` 的返回值 → `(rank, 组标签)`。
#: **低速在前、高速在后、管理口最后**，与交换机前面板及 `display interface brief`
#: 的排列一致；运维按名找口的动作依赖这个顺序。`10GE` 与 `XGE` 同为 10G，
#: 给同一个 rank，再用家族键排，结果稳定（`10ge` 在前）。
#: **键必须是 `media_of()` 的输出**：另建一张前缀表就等于有了两套介质推断。
_FAMILY = {
    "fe": (10, "Eth"),
    "ge": (20, "GE"),
    "multige": (25, "MultiGE"),
    "10ge": (40, "10GE"),
    "xge": (40, "XGE"),
    "40ge": (50, "40GE"),
    "100ge": (60, "100GE"),
    "mgmt": (90, "MEth 管理口"),
}
#: 名字认不出介质时的兜底：不猜速率，单独一块放最后。
_OTHER_FAMILY = (999, "其他")


def _iso(value: datetime | None) -> str | None:
    """带 `Z` 的 UTC 时间。缺了 `Z`，浏览器会按**本地时间**解析，差出一个时区。"""
    return db.iso(value)


def parse_port_name(port_name: str | None) -> tuple[str, tuple[int, int, int]] | None:
    """`GigabitEthernet0/0/1` → `("GigabitEthernet", (0, 0, 1))`。认不出返回 `None`。

    两级名字（`GE0/1`）按「没有 unit」处理成 `(0, 0, 1)`？不：按 `(0, slot, 序号)`
    处理——两级形态的 `0` 是槽位号，`unit` 记 0 不会与三级名字串舱。
    子接口（`GE0/0/1.100`）只取前三级，`.100` 丢弃：它和父口同舱同序号，
    面板按线性顺序渲染，不会互相覆盖。
    """
    text = (port_name or "").strip()
    hit = _TAIL.search(text)
    if hit:
        parts = [int(part) for part in hit.group(1).split("/")]
        prefix = text[: hit.start()]
    else:
        hit = _TAIL_SINGLE.search(text)
        if hit is None:
            return None
        parts = [int(hit.group(1))]
        prefix = text[: hit.start()]
    if len(parts) >= 3:
        return prefix, (parts[0], parts[1], parts[2])
    if len(parts) == 2:
        return prefix, (0, parts[0], parts[1])
    return prefix, (0, 0, parts[0])


def _prefix_of(port_name: str) -> str | None:
    parsed = parse_port_name(port_name)
    return parsed[0] if parsed else None


def media_of(port_name: str | None) -> str | None:
    """按名字推断介质/速率档。认不出返回 `None`，**不猜**。"""
    prefix = _prefix_of(port_name or "") or ""
    for key, media in _MEDIA:
        if prefix == key:
            return media
    return None


def short_name(port_name: str | None) -> str:
    """显示用缩写。**不要拿去下发**（见模块说明第 1 条）。"""
    text = (port_name or "").strip()
    for long, short in _SHORT:
        if text.startswith(long):
            return short + text[len(long):]
    return text


def family_of(port_name: str | None) -> tuple[str, int, str]:
    """端口家族，`(family, rank, label)`。`family` 就是 `media_of()` 的值。

    认不出介质的归 `"other"`，**不按名字猜速率**——猜错的标签会让人按错误的
    带宽去找口，比一块「其他」更糟。
    """
    media = media_of(port_name)
    rank, label = _FAMILY.get(media or "", _OTHER_FAMILY)
    return media or "other", rank, label


#: 聚合口角标里的编号：`Eth-Trunk1` → `1`。只是画在格子角上，
#: 66px 的格子放不下 `Eth-Trunk1`；全名在 `aggregate.name` 与详情区里。
_BADGE_TAIL = re.compile(r"(\d+)\s*$")


def aggregate_badge(name: str | None) -> str:
    """聚合口角标。认不出编号时不猜，给「聚合」两个字。"""
    hit = _BADGE_TAIL.search(name or "")
    return f"T{hit.group(1)}" if hit else "聚合"


def _polled(row) -> bool:
    """这一行的状态是不是设备事实。采集之前手工建的行没有 `last_poll_time`。"""
    return row.last_poll_time is not None


def _admin_oper(row) -> tuple[str | None, str | None]:
    if not _polled(row):
        return None, None
    return row.admin_status, row.oper_status


def _peers_by_port(session: Session, switch_id: int) -> dict[int, list[dict]]:
    peers: dict[int, list[dict]] = {}
    rows = session.scalars(select(LldpNeighbor).where(LldpNeighbor.switch_id == switch_id)).all()
    for neighbor in rows:
        if neighbor.local_port_ifindex is None:
            continue
        peers.setdefault(int(neighbor.local_port_ifindex), []).append({
            "sys_name": neighbor.remote_sys_name,
            "switch_id": neighbor.matched_switch_id,
        })
    return peers


def _blocked_ports(session: Session, switch_id: int) -> set[int]:
    """有未释放阻断记录的端口。

    判据只用 `released == False`，不看 `result`：失败记录在写入时就标成
    `released=true`（AGENTS.md），所以这一条就等价于「未释放的阻断」。
    **`== False` 不能写成 `.is_(False)`**：达梦方言会生成 `= false` 报 `[CODE:-2007]`。
    """
    rows = session.execute(
        select(BlockRecord.port_ifindex).where(
            BlockRecord.switch_id == switch_id,
            BlockRecord.released == False,  # noqa: E712
        )
    ).all()
    return {int(row[0]) for row in rows if row[0] is not None}


def _member(row, name: str) -> dict:
    """聚合口的一个物理成员。`row is None` = 配置里有这行、端口表里没有这个口。

    没有行时 `admin` / `oper` 仍是 `None`：不知道就是不知道，不拿聚合口的状态顶替。
    """
    if row is None:
        return {
            "port_ifindex": None,
            "name": name,
            "short": short_name(name),
            "admin": None,
            "oper": None,
        }
    admin, oper = _admin_oper(row)
    return {
        "port_ifindex": int(row.port_ifindex),
        "name": row.port_name,
        "short": short_name(row.port_name),
        "admin": admin,
        "oper": oper,
    }


def _config_facts(session: Session, switch_id: int, rows) -> dict:
    """该台**最新一份**配置备份里的聚合关系与聚合口链路字段。只读。

    返回四个键：

    - `at`：这份备份的时间。没有备份（或里面解析不出接口块）时为 `None`；
    - `trunks`：**小写块名** → `PortConfig`，用来给逻辑口补 `link_type` / VLAN；
    - `members`：聚合口的**行名** → 成员清单（成员不在端口表时也在里面）；
    - `member_of`：成员口的 `port_ifindex` → 聚合口行名，给物理格子挂角标。

    **成员只认 `eth-trunk N`**：聚合口自己的视图里没有这行，所以「自己是成员」这种
    误判不会发生。块名与端口行按 `name_keys` 对齐（`GE` / `GigabitEthernet` 两种写法），
    对上多行或一行都对不上时不猜，成员照列但 `port_ifindex=None`。
    """
    backup = session.scalars(
        select(ConfigBackup)
        .where(ConfigBackup.switch_id == switch_id)
        .order_by(ConfigBackup.id.desc())
    ).first()
    blocks = interface_blocks(backup.content or "") if backup is not None else []
    if not blocks:
        return {"at": None, "trunks": {}, "members": {}, "member_of": {}}

    trunks = {}
    for name, body in blocks:
        if name.lower().startswith("eth-trunk"):
            trunks[name.lower()] = parse_port_config(body)

    by_key: dict[str, list] = {}
    for row in rows:
        if port_kind(row.port_name) != "port":
            continue
        for key in name_keys(row.port_name):
            by_key.setdefault(key, []).append(row)
    trunk_names = {
        (row.port_name or "").lower(): row.port_name
        for row in rows if port_kind(row.port_name) == "aggregate"
    }

    members: dict[str, list[dict]] = {}
    member_of: dict[int, str] = {}
    for name, body in blocks:
        number = parse_port_config(body).aggregate
        if number is None:
            continue
        trunk = trunk_names.get(f"eth-trunk{number}") or f"Eth-Trunk{number}"
        hits = {
            int(row.port_ifindex): row
            for block_key in name_keys(name) for row in by_key.get(block_key, [])
        }
        row = next(iter(hits.values())) if len(hits) == 1 else None
        members.setdefault(trunk, []).append(_member(row, name if row is None else row.port_name))
        if row is not None:
            member_of[int(row.port_ifindex)] = trunk
    # `at` 留 **datetime**：调用方 `build_port_panel` 用 `_iso(facts["at"])` 统一出口。
    # 这里若先序列化，下游会拿到 str 再进 `db.iso` —— `AttributeError: 'str' object
    # has no attribute 'tzinfo'`（2026-11-05 回归逮到）。
    return {"at": backup.created_at, "trunks": trunks, "members": members, "member_of": member_of}


def _cell(row, peers: dict[int, list[dict]], blocked: set[int],
          member_of: dict[int, str]) -> dict:
    ifindex = int(row.port_ifindex)
    admin, oper = _admin_oper(row)
    trunk = member_of.get(ifindex)
    return {
        "port_ifindex": ifindex,
        "name": row.port_name,
        "short": short_name(row.port_name),
        "kind": "port",
        "media": media_of(row.port_name),
        "admin": admin,
        "oper": oper,
        "role": row.role,
        "vlan": row.access_vlan,
        # `vlan_known=False` 是「没采到」，不是「无 VLAN」。trunk 口的 access VLAN
        # 本来就不作数，前端见到非空 `allowed_vlans` 就该改显示放行列表。
        "vlan_known": row.access_vlan is not None,
        "allowed_vlans": row.allowed_vlans,
        # 这个口是哪个聚合口的成员。**成员口的 `vlan` 不作数**（VLAN 由聚合口决定），
        # 前端据此把 VLAN 那一行换成聚合口说明。
        "aggregate": {"name": trunk, "badge": aggregate_badge(trunk)} if trunk else None,
        "mac_count": row.mac_count or 0,
        "blocked": ifindex in blocked,
        "neighbors": peers.get(ifindex, []),
        "flags": ["suspect_cascade"] if row.suspect_cascade else [],
    }


def _logical(row, blocked: set[int], facts: dict) -> dict:
    """不进网格的行：聚合/干道口，以及万一出现在端口表里的 SVI / 不认识的名字。

    **不静默丢弃**：端口表里的行全是采集写进来的，少画一行就是「界面看不见、
    库里却有」，那比画错更难发现。
    """
    ifindex = int(row.port_ifindex)
    admin, oper = _admin_oper(row)
    kind = port_kind(row.port_name)
    trunk = facts["trunks"].get((row.port_name or "").lower())
    # 库里有 `link_type` 就整组用库里的；否则整组用备份的。
    # **不逐字段各取一边**：这三列是同一次解析写进来的，混着取会拼出设备上
    # 不存在的状态（例如「access」配着备份里的 trunk 放行列表）。
    if row.link_type is not None:
        link_type, vlan, allowed = row.link_type, row.access_vlan, row.allowed_vlans
    elif trunk is not None:
        link_type, vlan, allowed = trunk.link_type, trunk.access_vlan, trunk.allowed_vlans
    else:
        link_type, vlan, allowed = None, row.access_vlan, row.allowed_vlans
    # 只有「聚合口 + 配置里有这个聚合口的块」才谈得上成员清单；
    # 否则 `None` = 不知道（没有备份 / 配置里没这一段），不是「没有成员」。
    members = facts["members"].get(row.port_name, []) if kind == "aggregate" and trunk else None
    return {
        "port_ifindex": ifindex,
        "name": row.port_name,
        "short": short_name(row.port_name),
        "kind": kind,
        "role": row.role,
        "admin": admin,
        "oper": oper,
        "link_type": link_type,
        "vlan": vlan,
        "vlan_known": vlan is not None,
        "allowed_vlans": allowed,
        "members": members,
        "mac_count": row.mac_count or 0,
        "blocked": ifindex in blocked,
    }


def build_port_panel(
    session: Session,
    switch_id: int,
    *,
    now: datetime | None = None,
    period_sec: int = DEFAULT_PERIOD_SEC,
) -> dict:
    """一台交换机的端口面板契约。见 V7 §二十五。

    `stale` 用**设备上次成功采集**判（`switch.last_collect_time` 超过停摆阈值
    `2 × max(P, 实测间隔)`），
    不是用端口行的 `last_poll_time`：端口行停在旧轮次而整台还在采，说明这台
    这一轮没采到端口列，面板同样是旧数据，但只有 `last_collect_time` 能反映
    「采集整体停摆」这件事（10-27 / 10-28 两次停 16 小时）。
    """
    switch = session.get(Switch, switch_id)
    if switch is None:
        raise ApiError(404, "switch")
    rows = session.scalars(
        select(SwitchPort).where(SwitchPort.switch_id == switch_id).order_by(SwitchPort.port_ifindex)
    ).all()
    peers = _peers_by_port(session, switch_id)
    blocked = _blocked_ports(session, switch_id)
    facts = _config_facts(session, switch_id, rows)

    grouped: dict[tuple[int, int], dict[str, dict]] = {}
    logical: list[dict] = []
    polled_at: list[datetime] = []
    for row in rows:
        if row.last_poll_time is not None:
            polled_at.append(row.last_poll_time)
        if port_kind(row.port_name) != "port":
            logical.append(_logical(row, blocked, facts))
            continue
        parsed = parse_port_name(row.port_name)
        if parsed is None:
            # 认不出名字也不丢：落进 0/0 舱的末尾，名字本身还在。
            unit, slot, index = 0, 0, int(row.port_ifindex)
        else:
            unit, slot, index = parsed[1]
        family, rank, label = family_of(row.port_name)
        bay_groups = grouped.setdefault((unit, slot), {})
        group = bay_groups.setdefault(family, {"rank": rank, "label": label, "cells": []})
        group["cells"].append(
            (index, int(row.port_ifindex), _cell(row, peers, blocked, facts["member_of"])))

    bays = []
    for (unit, slot) in sorted(grouped):
        groups = []
        # 家族之间按 (rank, family) 排：同 rank 的 `10ge` / `xge` 也有稳定次序。
        for family, group in sorted(grouped[(unit, slot)].items(),
                                    key=lambda item: (item[1]["rank"], item[0])):
            groups.append({
                "family": family,
                "label": group["label"],
                "cells": [cell for _, _, cell in sorted(group["cells"], key=lambda item: item[:2])],
            })
        bays.append({
            "unit": unit,
            "slot": slot,
            "label": "前面板" if len(grouped) == 1 else f"unit {unit} / slot {slot}",
            "groups": groups,
        })

    # 统计一律从摊平的格子算，避免「按组/按舱」两套循环各算一遍而漏掉一族。
    all_cells = [cell for bay in bays for group in bay["groups"] for cell in group["cells"]]
    stats = {
        "physical": len(all_cells),
        "logical": len(logical),
        "up": sum(1 for cell in all_cells if cell["oper"] == "up"),
        "down": sum(1 for cell in all_cells if cell["oper"] == "down"),
        "not_polled": sum(1 for cell in all_cells if cell["admin"] is None),
        "blocked": sum(1 for cell in all_cells if cell["blocked"])
                   + sum(1 for item in logical if item["blocked"]),
        "unknown_role": sum(1 for cell in all_cells if (cell["role"] or "unknown") == "unknown"),
        "bays": len(bays),
    }

    moment = now or utcnow()
    return {
        "switch": {
            "id": int(switch.id),
            "name": switch.name,
            "ip_address": switch.ip_address,
            "model": switch.model,
            "firmware_version": switch.firmware_version,
        },
        "collected_at": _iso(max(polled_at)) if polled_at else _iso(switch.last_collect_time),
        # 聚合成员与聚合口的 trunk VLAN 读自这份备份。**必须随契约返回**：
        # 八天前的配置与此刻的设备是两件事，界面要能把这句话说出来。
        "config_backup_at": _iso(facts["at"]),
        # 阈值与横幅/逐行过期**同一把尺子**（`2 × max(P, 实测间隔)`，2026-11-03）。
        # 面板这里以前直接吃 `2×P`：锚定排程之后一轮实测 435~630 秒，
        # 于是「整轮还在正常跑」的面板也被标成过期。
        "stale": is_collect_stale(switch.last_collect_time, moment,
                                  threshold_sec=collect_stale_threshold_sec(
                                      period_sec,
                                      interval_state(period_sec, session=session)
                                      ["interval_sec"])),
        "bays": bays,
        "logical": logical,
        "stats": stats,
    }
