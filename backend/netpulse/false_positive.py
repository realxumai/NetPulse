"""连续误判。达到阈值只把端口标成 `enforce_suppressed`，不改策略动作。"""

from __future__ import annotations

from sqlalchemy import select

from netpulse.models import BlockPolicy, BlockRecord, DetectionEvent, SwitchPort


def consecutive_false_positives(records) -> int:
    """`records` 按时间新到旧。遇到一条成功且未标误判的记录，连续计数清零。"""
    streak = 0
    for record in records:
        if record.result != "success":
            continue
        if record.is_false_positive:
            streak += 1
            continue
        break
    return streak


def mark_false_positive(session, record_id: int, *, now) -> dict:
    """标一条已有记录。没有设备确认过的记录不会在这里被创建。"""
    record = session.get(BlockRecord, record_id)
    if record is None:
        return {"updated": False}
    record.is_false_positive = True
    siblings = list(session.scalars(
        select(BlockRecord).where(
            BlockRecord.policy_id == record.policy_id,
            BlockRecord.switch_id == record.switch_id,
            BlockRecord.port_ifindex == record.port_ifindex,
        ).order_by(BlockRecord.created_at.desc())
    ))
    limit = 3
    if record.policy_id is not None:
        policy = session.get(BlockPolicy, record.policy_id)
        if policy is not None and policy.max_consecutive_false:
            limit = int(policy.max_consecutive_false)
    streak = consecutive_false_positives(siblings)
    suppressed = False
    if streak >= limit and record.switch_id is not None and record.port_ifindex is not None:
        port = session.scalars(
            select(SwitchPort).where(
                SwitchPort.switch_id == record.switch_id,
                SwitchPort.port_ifindex == record.port_ifindex,
            )
        ).one_or_none()
        if port is not None and not port.enforce_suppressed:
            port.enforce_suppressed = True
            suppressed = True
            session.add(DetectionEvent(
                event_type="fp_suppress",
                mac_address=record.mac_address,
                switch_id=record.switch_id,
                port_ifindex=record.port_ifindex,
                port_name=record.port_name,
                source_channel="collect",
                severity="warning",
                detail=f"连续误判 {streak} 次，端口只告警。策略动作未改。",
                created_at=now,
            ))
    return {"updated": True, "streak": streak, "suppressed": suppressed}
