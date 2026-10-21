"""策略与配置原文入库。保存策略不会下发阻断，也不会改交换机。"""

from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from netpulse.errors import ApiError
from netpulse.models import BlockPolicy, ConfigBackup, Switch

ACTIONS = frozenset({"alert", "isolate_vlan", "shutdown"})
SCOPES = frozenset({"global", "switch", "port"})


def scope_key_for(scope_type: str, switch_id: int | None, port_ifindex: int | None, enabled: bool) -> str | None:
    if not enabled:
        return None
    if scope_type == "global":
        return "global"
    if scope_type == "switch":
        return f"switch:{switch_id}"
    return f"port:{switch_id}:{port_ifindex}"


def _check_scope(scope_type: str, switch_id, port_ifindex) -> None:
    if scope_type not in SCOPES:
        raise ApiError(400, "scope_type")
    if scope_type == "global" and (switch_id is not None or port_ifindex is not None):
        raise ApiError(400, "scope")
    if scope_type == "switch" and (switch_id is None or port_ifindex is not None):
        raise ApiError(400, "scope")
    if scope_type == "port" and (switch_id is None or port_ifindex is None):
        raise ApiError(400, "scope")


def list_policies(session: Session) -> list[dict]:
    rows = session.scalars(select(BlockPolicy).order_by(BlockPolicy.id)).all()
    return [_policy_view(row) for row in rows]


def enabled_policies(session: Session) -> list[BlockPolicy]:
    """判定层要的**已启用**策略（`§5.2` 第 3 条）。

    `enabled` 是布尔列，达梦上必须写 `== True`，不能写 `is_(True)`（AGENTS.md 的坑）。
    **停用的策略不传**：判定层只认传进来的，停用就该像没建过一样。
    """
    return list(session.scalars(
        select(BlockPolicy).where(BlockPolicy.enabled == True)  # noqa: E712
        .order_by(BlockPolicy.id)))


def create_policy(session: Session, *, operator: str, body: dict, now: datetime, ip_source: str | None = None) -> dict:
    name = (body.get("name") or "").strip()
    if not name:
        raise ApiError(400, "name")
    action = body.get("action") or "alert"
    if action not in ACTIONS:
        raise ApiError(400, "action")
    scope_type = body.get("scope_type") or "global"
    switch_id = body.get("switch_id")
    port_ifindex = body.get("port_ifindex")
    _check_scope(scope_type, switch_id, port_ifindex)
    enabled = body.get("enabled") is not False
    row = BlockPolicy(
        name=name[:300],
        scope_type=scope_type,
        switch_id=switch_id,
        port_ifindex=port_ifindex,
        action=action,
        isolate_vlan_id=body.get("isolate_vlan_id"),
        enabled=enabled,
        scope_key=scope_key_for(scope_type, switch_id, port_ifindex, enabled),
        max_consecutive_false=int(body.get("max_consecutive_false") or 3),
        created_at=now,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ApiError(409, "scope_key") from exc
    from netpulse.services import _audit

    _audit(session, operator, "policy.create", "block_policy", row.id,
           {"name": row.name, "action": row.action, "scope_key": row.scope_key, "sends": False},
           now, ip_source)
    return _policy_view(row)


UPDATABLE_FIELDS = ("action", "isolate_vlan_id", "max_consecutive_false")


def update_policy(session: Session, policy_id: int, *, operator: str, body: dict,
                  now: datetime, ip_source: str | None = None) -> dict:
    """原地改一条策略的动作参数。**作用域与启用状态都不接受**（V7 §5.2.1）。

    为什么不让改作用域：`scope_type` / `switch_id` / `port_ifindex` 一动就是另一条策略，
    而 `scope_key` 的唯一约束是用来保证「同一作用域只有一条」的。原地改会让审计看不出
    「这台交换机是什么时候从告警转成阻断的」——记录上只是同一条被改过。
    要换作用域就停用 + 新建（`scope_key` 会重新占位，唯一约束继续挡重复）。

    为什么不让改 `enabled`：停用会把 `scope_key` 置空，再启用必须重新占位，同样属于新建。
    停用走 `POST /policies/{policy_id}/disable`。

    **只写库，不连设备、不下发命令**：是否真的阻断由执行端在下一轮判定时决定。
    """
    row = session.get(BlockPolicy, policy_id)
    if row is None:
        raise ApiError(404, "policy")
    for key in body:
        if key not in UPDATABLE_FIELDS:
            raise ApiError(400, key)
    # 先全量校验，再落值：避免一半改了一半报 400，留下一个既不是旧值也不是新值的行。
    pending: dict[str, object] = {}
    if "action" in body:
        action = body.get("action")
        if action not in ACTIONS:
            raise ApiError(400, "action")
        if action != row.action:
            pending["action"] = action
    if "isolate_vlan_id" in body:
        raw = body.get("isolate_vlan_id")
        if raw is None:
            value = None
        else:
            try:
                value = int(raw)
            except (TypeError, ValueError) as exc:
                raise ApiError(400, "isolate_vlan_id") from exc
            if not 1 <= value <= 4094:
                raise ApiError(400, "isolate_vlan_id")
        if value != row.isolate_vlan_id:
            pending["isolate_vlan_id"] = value
    if "max_consecutive_false" in body:
        try:
            value = int(body.get("max_consecutive_false"))
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "max_consecutive_false") from exc
        if value < 1:
            raise ApiError(400, "max_consecutive_false")
        if value != row.max_consecutive_false:
            pending["max_consecutive_false"] = value
    if not pending:
        # 没有任何变化就不写审计：审计是用来回答「什么时候变的」，不是记每一次点击。
        return _policy_view(row)
    before = {key: getattr(row, key) for key in pending}
    for key, value in pending.items():
        setattr(row, key, value)
    from netpulse.services import _audit

    _audit(session, operator, "policy.update", "block_policy", row.id,
           {"before": before, "after": pending, "sends": False}, now, ip_source)
    return _policy_view(row)


def disable_policy(session: Session, policy_id: int, *, operator: str, now: datetime, ip_source: str | None = None) -> dict:
    row = session.get(BlockPolicy, policy_id)
    if row is None:
        raise ApiError(404, "policy")
    row.enabled = False
    row.scope_key = None
    from netpulse.services import _audit

    _audit(session, operator, "policy.disable", "block_policy", row.id,
           {"name": row.name}, now, ip_source)
    return _policy_view(row)


def store_config_text(session: Session, switch_id: int, content: str, *, now: datetime) -> dict:
    """保存调用方已经拿到的配置原文。不发起 SSH。"""
    text = content or ""
    if not text.strip():
        raise ApiError(400, "content")
    if session.get(Switch, switch_id) is None:
        raise ApiError(404, "switch")
    raw = text.encode("utf-8")
    row = ConfigBackup(
        switch_id=switch_id,
        content=text,
        size_bytes=len(raw),
        checksum=hashlib.sha256(raw).hexdigest(),
        created_at=now,
    )
    session.add(row)
    session.flush()
    switch = session.get(Switch, switch_id)
    switch.last_backup_time = now
    return {"id": row.id, "switch_id": switch_id, "size_bytes": row.size_bytes, "checksum": row.checksum}


def _policy_view(row: BlockPolicy) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "scope_type": row.scope_type,
        "switch_id": row.switch_id,
        "port_ifindex": row.port_ifindex,
        "action": row.action,
        "enabled": bool(row.enabled),
        "scope_key": row.scope_key,
        "max_consecutive_false": row.max_consecutive_false,
        "sends": False,
    }
