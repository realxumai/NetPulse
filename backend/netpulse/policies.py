"""策略与配置原文入库。保存策略不会下发阻断，也不会改交换机。"""

from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from netpulse.checks import BLOCK_ACTIONS
from netpulse.errors import ApiError
from netpulse.models import BlockPolicy, ConfigBackup, Switch

ACTIONS = frozenset(BLOCK_ACTIONS)
SCOPES = frozenset({"global", "switch", "port"})


ISOLATE_DEFAULT_VLAN = 3500


def _vlan_id(value) -> int:
    """严格整数 1–4094。`bool` 是 `int` 子类，必须显式排除。"""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 4094:
        raise ApiError(400, "isolate_vlan_id")
    return value


def _isolate_target(body: dict, action: str, current: int | None = None) -> int | None:
    """策略最终动作对应的隔离 VLAN 目标。

    - 非 isolate：该字段**必须为空**；出现非空值直接 400（不静默忽略）。
    - isolate：显式给出就校验；没给则沿用 `current`，再没有就取默认 3500（D10 拍板）。
    """
    if action != "isolate_vlan":
        if body.get("isolate_vlan_id") is not None:
            raise ApiError(400, "isolate_vlan_id")
        return None
    if "isolate_vlan_id" in body:
        return _vlan_id(body.get("isolate_vlan_id"))
    return current if current is not None else ISOLATE_DEFAULT_VLAN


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
    isolate_vlan_id = _isolate_target(body, action)
    auto_restore, escalate_after = _stage2_fields(body, action)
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
        isolate_vlan_id=isolate_vlan_id,
        auto_restore=auto_restore,
        escalate_after=escalate_after,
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
           {"name": row.name, "action": row.action, "scope_key": row.scope_key,
            "auto_restore": bool(row.auto_restore), "escalate_after": row.escalate_after,
            "sends": False},
           now, ip_source)
    return _policy_view(row)


def _stage2_fields(body: dict, action: str) -> tuple[bool, int | None]:
    """阶段 2 两个开关（2026-11-19 P5）：只有 `isolate_vlan` 策略允许设置。

    **默认都不开**：`auto_restore=False`、`escalate_after=None`。
    非隔离动作上带这两个字段直接 `400`——静默忽略会让运维以为打开过。
    """
    raw_restore = body.get("auto_restore")
    raw_escalate = body.get("escalate_after")
    if action != "isolate_vlan":
        if raw_restore not in (None, False):
            raise ApiError(400, "auto_restore")
        if raw_escalate is not None:
            raise ApiError(400, "escalate_after")
        return False, None
    if raw_restore is not None and not isinstance(raw_restore, bool):
        # `"false"` 的 `bool()` 是 True——静默接受会把「关」当成「开」。
        raise ApiError(400, "auto_restore")
    escalate = None
    if raw_escalate is not None:
        if isinstance(raw_escalate, bool):
            raise ApiError(400, "escalate_after")
        try:
            escalate = int(raw_escalate)
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "escalate_after") from exc
        if escalate < 1:
            raise ApiError(400, "escalate_after")
    return bool(raw_restore), escalate


UPDATABLE_FIELDS = ("action", "isolate_vlan_id", "max_consecutive_false",
                    "auto_restore", "escalate_after")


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
    final_action = row.action
    if "action" in body:
        action = body.get("action")
        if action not in ACTIONS:
            raise ApiError(400, "action")
        if action != row.action:
            pending["action"] = action
        final_action = action
    # 目标 VLAN 与最终动作必须一起校验：`action` 改成 shutdown 而 `isolate_vlan_id`
    # 还留着，是在一条非隔离策略上留下一个不会生效的值，属于静默忽略。
    target = _isolate_target(body, final_action, row.isolate_vlan_id)
    if target != row.isolate_vlan_id:
        pending["isolate_vlan_id"] = target
    if "max_consecutive_false" in body:
        try:
            value = int(body.get("max_consecutive_false"))
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "max_consecutive_false") from exc
        if value < 1:
            raise ApiError(400, "max_consecutive_false")
        if value != row.max_consecutive_false:
            pending["max_consecutive_false"] = value
    # 阶段 2（P5）：两个开关只属于隔离动作。动作被改成 alert/shutdown 时**一并清掉**，
    # 留下一个不会生效的值等于静默忽略（与本函数对 isolate_vlan_id 的处理同一口径）。
    if final_action != "isolate_vlan":
        if body.get("auto_restore") not in (None, False):
            raise ApiError(400, "auto_restore")
        if body.get("escalate_after") is not None:
            raise ApiError(400, "escalate_after")
        if row.auto_restore:
            pending["auto_restore"] = False
        if row.escalate_after is not None:
            pending["escalate_after"] = None
    if "auto_restore" in body and final_action == "isolate_vlan":
        raw = body.get("auto_restore")
        if not isinstance(raw, bool):
            raise ApiError(400, "auto_restore")
        if raw != bool(row.auto_restore):
            pending["auto_restore"] = raw
    if "escalate_after" in body and final_action == "isolate_vlan":
        raw = body.get("escalate_after")
        if raw is None:
            value = None
        elif isinstance(raw, bool):
            raise ApiError(400, "escalate_after")
        else:
            try:
                value = int(raw)
            except (TypeError, ValueError) as exc:
                raise ApiError(400, "escalate_after") from exc
            if value < 1:
                raise ApiError(400, "escalate_after")
        if value != row.escalate_after:
            pending["escalate_after"] = value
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
        "isolate_vlan_id": row.isolate_vlan_id,
        # 阶段 2（P5）：显式回读开关，界面不靠猜默认值。
        "auto_restore": bool(row.auto_restore),
        "escalate_after": row.escalate_after,
        "sends": False,
    }
