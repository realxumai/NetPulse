"""按交换机的操作时间线（V7 §8.8，2026-11-23 批次 2）。**只读**。

台账详情抽屉里的「这台发生过什么」。三个来源，各自有各自的边界：

| source | 从哪来 | 边界 |
|---|---|---|
| `block` | `block_records`（按 `switch_id`） | 记录本身没有保留期 |
| `audit` | 上述记录的审计行（`target_type='block_record' AND target_id IN`） | 审计只留 180 天，缺了不代表没发生 |
| `event` | `detection_events`（四类阻断相关事件） | 只取时间线窗口内的行 |

**`audit_logs` 没有 `switch_id` 列**，所以审计只能经阻断记录关联进来；
policy 级审计（如 `policy.update`）首版不进时间线——它没有可靠的办法归到某一台。
`detection_events` 有 840 万行，这里除了 `event_type` 还必须给 `created_at` 下界，
下界取本页阻断记录里最早的那一刻（没有记录时退回最近 30 天）。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse import db
from netpulse.models import AuditLog, BlockRecord, DetectionEvent, Switch

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
EVENT_TYPES = ("isolate_applied", "enforce_sent", "enforce_failed", "block_drift")
EVENT_TITLES = {
    "isolate_applied": "隔离已生效",
    "enforce_sent": "阻断命令已下发",
    "enforce_failed": "阻断下发失败",
    "block_drift": "阻断漂移（端口已回启动配置）",
}
FALLBACK_DAYS = 30


def _naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _detail(text) -> dict:
    try:
        data = json.loads(text or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _block_entry(record) -> dict:
    action = (record.action_taken or "").strip()
    if action == "isolate_vlan":
        title = f"隔离到 VLAN {record.isolate_vlan_id or '?'}"
    elif action == "shutdown":
        title = "端口 shutdown"
    else:
        title = action or "阻断"
    state = "已释放" if record.released else "未释放"
    detail = f"结果 {record.result} · {state}"
    if record.released and record.released_at is not None:
        detail += f" · {db.iso(record.released_at)}"
    return {
        "at": record.created_at,
        "source": "block",
        "action": action,
        "title": title,
        "detail": detail,
        "block_record_id": int(record.id) if record.id is not None else None,
        "mac_address": record.mac_address,
        "port_ifindex": record.port_ifindex,
        "port_name": record.port_name,
    }


def _audit_entry(row) -> dict:
    payload = _detail(row.detail)
    trigger = payload.get("trigger")
    source = payload.get("operator_source")
    suffix = " · ".join(str(part) for part in (trigger, source) if part)
    return {
        "at": row.created_at,
        "source": "audit",
        "action": row.action,
        "title": f"审计 {row.action}",
        "detail": f"{row.username}" + (f" · {suffix}" if suffix else ""),
        "audit_id": int(row.id) if row.id is not None else None,
        "block_record_id": payload.get("block_record_id"),
    }


def _event_entry(row) -> dict:
    return {
        "at": row.created_at,
        "source": "event",
        "action": row.event_type,
        "title": EVENT_TITLES.get(row.event_type, row.event_type),
        "detail": row.detail or "",
        "event_id": int(row.id) if row.id is not None else None,
        "mac_address": row.mac_address,
        "port_ifindex": row.port_ifindex,
        "port_name": row.port_name,
    }


def switch_timeline(
    session: Session,
    *,
    switch_id: int,
    port_ifindex: int | None = None,
    limit=DEFAULT_LIMIT,
    now: datetime | None = None,
) -> dict:
    """一台（或一台的一个端口）的倒序时间线。

    `port_ifindex` 只收窄 `block` 与 `event` 两类；审计是经阻断记录关联进来的，
    跟着记录一起窄。**不合并三态**：`source` 原样下发，界面按来源标注。
    """
    try:
        take = max(1, min(int(limit), MAX_LIMIT))
    except (TypeError, ValueError):
        take = DEFAULT_LIMIT
    if port_ifindex is not None:
        try:
            port_ifindex = int(port_ifindex)
        except (TypeError, ValueError):
            port_ifindex = None
    stmt = select(BlockRecord).where(BlockRecord.switch_id == switch_id)
    if port_ifindex is not None:
        stmt = stmt.where(BlockRecord.port_ifindex == port_ifindex)
    records = session.scalars(
        stmt.order_by(BlockRecord.created_at.desc(), BlockRecord.id.desc())
        .limit(take)).all()
    record_ids = [str(int(row.id)) for row in records if row.id is not None]

    audits = []
    if record_ids:
        audits = session.scalars(
            select(AuditLog)
            .where(AuditLog.target_type == "block_record",
                   AuditLog.target_id.in_(record_ids))
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(take)).all()

    start = None
    stamps = [row.created_at for row in records] + [row.created_at for row in audits]
    stamps = [stamp for stamp in stamps if stamp is not None]
    if stamps:
        start = min(stamps)
    else:
        start = _naive(now or datetime.now(timezone.utc)) - timedelta(days=FALLBACK_DAYS)

    event_stmt = (
        select(DetectionEvent)
        .where(DetectionEvent.switch_id == switch_id,
               DetectionEvent.event_type.in_(EVENT_TYPES),
               DetectionEvent.created_at >= start)
    )
    if port_ifindex is not None:
        event_stmt = event_stmt.where(DetectionEvent.port_ifindex == port_ifindex)
    events = session.scalars(
        event_stmt.order_by(DetectionEvent.created_at.desc(),
                            DetectionEvent.id.desc()).limit(take)).all()

    entries = ([_block_entry(row) for row in records]
               + [_audit_entry(row) for row in audits]
               + [_event_entry(row) for row in events])
    # 库里的时间列是 naive UTC；统一按它排序，最后再格式化成带 Z 的串。
    entries.sort(key=lambda item: item["at"] or datetime.min, reverse=True)
    entries = entries[:take]
    rows = []
    for item in entries:
        item = dict(item)
        item["at"] = db.iso(item["at"])
        rows.append(item)
    switch = session.get(Switch, switch_id)
    return {
        "switch_id": switch_id,
        "switch_name": getattr(switch, "name", None),
        "port_ifindex": port_ifindex,
        "window_start": db.iso(start),
        "items": rows,
    }