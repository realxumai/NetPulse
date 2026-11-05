"""拓扑版面校准基线：存储、替换与契约叠加（V7 §24.2 修订、§7.4 第 29 张表）。

## 三个入口

- `load_topology_layout(session)`：全量基线 `{switch_id: (x_in, y_in)}`；
- `replace_topology_layout(session, ...)`：**整份替换**（清旧写新）+ 审计。上传的文件
  代表整张版面，不是增量补丁——半份基线会让「没在文件里的台」回到算法位置，
  与上传者的直觉（「我整理过的图」）不符，所以替换是全量语义；
- `overlay_layout(session, payload)`：把基线叠加进拓扑契约（`layout` 块）。
  `topology_service.build()` 保持纯函数（测试不连库），叠加发生在 HTTP 层调用它之后。

## 匹配规则（谁的上传对应哪台交换机）

两级：**`User.switchId` 优先**（导出时写的机器可读标记，人工改不掉），
**节点文本里的 IP 兜底**（人工可能删掉 User 行、或拿旧文件改）。两级都必须
对着 `switches` 表核（在册、active）——文件里的 id/IP 是调用方输入，不可信。

坐标是 **Visio 原生英寸**。不在这里换算任何单位。
"""

from __future__ import annotations

import json
import math
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse import db
from netpulse import topology_schema as schema
from netpulse.errors import ApiError
from netpulse.models import AuditLog, Switch, TopologyNodeLayout

# 一份版面最多接受的节点数。现网 77 台在册 + 余量；超了说明传的不是拓扑文件。
MAX_LAYOUT_ROWS = 500


def load_topology_layout(session: Session) -> dict:
    """全量基线 `{switch_id: (x_in, y_in)}`。空表返回 `{}`。"""
    rows = session.execute(select(TopologyNodeLayout)).scalars().all()
    return {int(row.switch_id): (float(row.x_in), float(row.y_in)) for row in rows}


def layout_summary(session: Session) -> dict:
    """`GET /api/v1/topology/layout` 的响应体。"""
    rows = session.execute(select(TopologyNodeLayout)).scalars().all()
    stamps = [row.updated_at for row in rows if row.updated_at is not None]
    return {
        "count": len(rows),
        "positions": {
            str(row.switch_id): [float(row.x_in), float(row.y_in)] for row in rows
        },
        "updated_at": db.iso(max(stamps)) if stamps else None,
    }


def replace_topology_layout(
    session: Session,
    *,
    operator: str,
    positions: dict,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    """整份替换基线（清旧写新）并写审计。`positions` 的键必须已在 `switches` 核过。

    `{"saved": [switch_id], "cleared": N}`；`cleared` 是被清掉的旧行数——
    上传者要知道「这次校准替掉了上一份」。
    """
    if not isinstance(positions, dict) or not positions:
        raise ApiError(400, "positions")
    if len(positions) > MAX_LAYOUT_ROWS:
        raise ApiError(400, "positions")

    normalized = {}
    for key, value in positions.items():
        try:
            switch_id = int(key)
            x, y = float(value[0]), float(value[1])
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise ApiError(400, "positions") from exc
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ApiError(400, "positions")
        normalized[switch_id] = (x, y)

    for switch_id in normalized:
        switch = session.get(Switch, switch_id)
        if switch is None or not switch.is_active:
            raise ApiError(404, "switch")

    cleared = 0
    for row in session.execute(select(TopologyNodeLayout)).scalars().all():
        session.delete(row)
        cleared += 1
    # **必须先 flush**：SQLAlchemy 的 unit of work 默认把 INSERT 排在 DELETE 前面，
    # 同一台重校时会先撞上 `switch_id` 唯一约束（2026-10-30 单测实测，达梦同样会踩）。
    session.flush()
    for switch_id, (x, y) in normalized.items():
        session.add(TopologyNodeLayout(
            switch_id=switch_id, x_in=x, y_in=y, updated_by=operator,
        ))
    session.add(AuditLog(
        username=operator,
        action="topology.layout",
        target_type="topology",
        target_id="layout",
        detail=json.dumps(
            {"saved": sorted(normalized), "cleared": cleared}, ensure_ascii=False),
        ip_source=ip_source,
        created_at=now,
    ))
    return {"saved": sorted(normalized), "cleared": cleared}


def clear_topology_layout(
    session: Session,
    *,
    operator: str,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    """清除基线（回算法布局）+ 审计。空表也照样写审计——「清过」本身是操作事实。"""
    cleared = 0
    for row in session.execute(select(TopologyNodeLayout)).scalars().all():
        session.delete(row)
        cleared += 1
    session.add(AuditLog(
        username=operator,
        action="topology.layout.clear",
        target_type="topology",
        target_id="layout",
        detail=json.dumps({"cleared": cleared}, ensure_ascii=False),
        ip_source=ip_source,
        created_at=now,
    ))
    return {"cleared": cleared}


def overlay_layout(session: Session, payload: dict) -> dict:
    """把基线叠加进拓扑契约：`layout.positions` 的键是字符串（JSON 约定）。

    基线为空时**原样返回**——不带 `layout` 块就是「算法布局」，契约不出现该键。
    基线里不在本次图上的台照写不误（页面只按图上有的节点取坐标）。
    """
    baseline = load_topology_layout(session)
    if not baseline:
        return payload
    payload = dict(payload)
    payload["layout"] = {
        "source": schema.LAYOUT_SOURCE_CALIBRATED,
        "positions": {
            str(switch_id): [x, y] for switch_id, (x, y) in baseline.items()
        },
    }
    return payload


def match_upload(
    session: Session,
    *,
    entries: list,
) -> dict:
    """把解析出的形状条目对到在册交换机上，产出可直接入库的 `positions`。

    `entries` 来自 `topology_layout_io.parse_layout_vsdx`：
    `[{"switch_id": int|None, "ip": str|None, "x": float, "y": float, "label": str}]`。

    两级匹配：`switch_id`（User.switchId）优先，IP 兜底；都必须在 `switches`
    在册且 active。一台只认一次（重复形状取**最后一个**——人工整理后保存的文件里，
    后画的形状是新的）。返回 `{"positions": {...}, "matched": [...], "unmatched": [...],
    "ignored": [...]}`；`unmatched`/`ignored` 显式回报，不静默丢弃。
    """
    by_id: dict = {}
    by_ip: dict = {}
    ips_in_file: dict = {}
    for entry in entries:
        if entry["switch_id"] is not None:
            by_id[entry["switch_id"]] = entry
        elif entry["ip"]:
            by_ip[entry["ip"]] = entry
            ips_in_file.setdefault(entry["ip"], entry["label"])

    positions: dict = {}
    matched: list = []
    unmatched: list = []
    seen: set = set()

    for switch_id, entry in by_id.items():
        switch = session.get(Switch, switch_id)
        if switch is None or not switch.is_active:
            unmatched.append(f"id={switch_id}({entry['label']}) 不在册或已停用")
            continue
        positions[switch_id] = (entry["x"], entry["y"])
        matched.append(switch_id)
        seen.add(switch_id)

    known_ips = dict(
        session.execute(
            select(Switch.id, Switch.ip_address)
            .where(Switch.is_active == True)  # noqa: E712 - 达梦布尔必须 == True
        ).all()
    )
    ip_to_id = {ip: sid for sid, ip in known_ips.items() if ip}
    for ip, entry in by_ip.items():
        switch_id = ip_to_id.get(ip)
        if switch_id is None:
            unmatched.append(f"{ip}({entry['label']}) 不在册")
            continue
        if switch_id in seen:
            continue
        positions[switch_id] = (entry["x"], entry["y"])
        matched.append(switch_id)
        seen.add(switch_id)

    ignored = [
        f"{entry['label']!r} 无 User.switchId 也无 IP" for entry in entries
        if entry["switch_id"] is None and not entry["ip"]
    ]
    return {
        "positions": positions,
        "matched": sorted(matched),
        "unmatched": unmatched,
        "ignored": ignored,
    }
