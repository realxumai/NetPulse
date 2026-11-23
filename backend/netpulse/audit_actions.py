"""自动动作的审计出口 + 审计保留期清理（2026-11-23，批次 1）。

## 为什么单独一个模块

`audit_logs` 是全仓的「谁在什么时候做了什么」账本。人工动作（改白名单、
改策略、解除阻断、配置下发）一直有审计；**自动阻断下发（apply）此前没有**——
只在 `block_records` 留了命令与快照，审计页看不见。本模块把这条补齐，
并把「自动动作」的 detail 形状固定下来（V7 §8.8）。

## 两条硬约束

1. **审计写入失败绝不许回滚业务事务。** 自动阻断与 `block_records` 在同一个
   事务里（`poll_switch` 整任务一次 commit）；若审计 INSERT 在 flush/commit 时
   抛异常，整个事务会一起回滚——设备上的命令已经发了，库里却连阻断记录都没有。
   所以写入**必须包在 SAVEPOINT 里**（`begin_nested()`），失败只回滚 savepoint。
   **savepoint 必须在 `add` 之前开**：`begin_nested()` 自己会触发 autoflush，
   先 add 后开会让 INSERT 落在 savepoint 外（与 `services.py` 批量登记同一条坑）。
2. **不进审计的东西不要写。** `dry_run` / `skipped` / 前置拒绝（`firmware_not_tested`
   等）没有发生设备变更，留在 `detection_events` 与 `block_records(result=failed)`
   里；审计只接「真正尝试过写设备」的结果。

## action 口径

| 结果 | action |
|---|---|
| `success` / 历史残留的 `degraded` | `block.apply` |
| `failed` | `block.apply_failed` |

`degraded` 与 `enforce_service.outcome_events` 同口径按成功类记——降级本身
2026-10-21 已废除，这里只是防御历史枚举，**不按失败记**（否则事件层与审计层
会给出两个矛盾的事实）。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, delete, or_

from netpulse.db import iso
from netpulse.models import AuditLog, TaskRun

#: 自动阻断下发的动作主体。**触发者**（`system:collect` / `trap_probe` 等）
#: 写进 detail 的 `operator_source`，不进 username。
ACTOR_SYSTEM_ENFORCE = "system:enforce"
ACTION_BLOCK_APPLY = "block.apply"
ACTION_BLOCK_APPLY_FAILED = "block.apply_failed"

#: 审计保留期（用户 2026-11-23 拍板）。
RETENTION_DAYS = 180
TASK_PURGE = "audit_purge"

#: 写库的 detail 上限（CLOB，但别把一整轮命令堆进去）。
DETAIL_LIMIT = 4000

#: 审计主体的四类，按 `username` 前缀判定（V7 §8.8）。
ACTOR_KINDS = ("manual", "system", "cli", "client")
_ACTOR_PREFIX = {"system": "system:", "cli": "cli:", "client": "client:"}


def actor_kind_of(username: str | None) -> str:
    """`audit_logs.username` 的来源前缀 → 四类。

    **没有前缀的才是人**——反过来「列举已知的人」会把将来新增的账号漏成未知类。
    阻断记录里的 `operator` 用同一套前缀（`system:enforce` 等），所以这张表也复用它。
    """
    name = (username or "").strip().lower()
    for kind, prefix in _ACTOR_PREFIX.items():
        if name.startswith(prefix):
            return kind
    return "manual"


def actor_condition(column, kind: str):
    """SQL 侧的同一判据。`manual` 是「三种前缀都不命中」。

    `NULL` 在 SQL 里不命中任何 `LIKE`，但它与 `actor_kind_of(None)` 一样算人工，
    显式写进条件——否则「没有 username 的行」会从两个筛选里一起消失。
    """
    if kind == "manual":
        return or_(column.is_(None),
                   and_(*[~column.like(prefix + "%")
                          for prefix in _ACTOR_PREFIX.values()]))
    return column.like(_ACTOR_PREFIX[kind] + "%")


def _naive(value: datetime | None) -> datetime | None:
    """统一成 naive UTC：库里的时间列是 naive，aware 进来不做归一会撞
    `can't compare offset-naive and offset-aware`（V7 §26.9 第 4 条）。"""
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _detail(item: dict, *, operator_source: str, trigger: str,
            request_id: str | None) -> dict:
    return {
        "request_id": request_id,
        "trigger": trigger,
        "policy_id": item.get("policy_id"),
        "block_record_id": item.get("block_record_id"),
        "mac_address": item.get("mac"),
        "switch_id": item.get("switch_id"),
        "port_ifindex": item.get("port_ifindex"),
        "port_name": item.get("port_name"),
        "action_taken": item.get("action_taken"),
        "commands": list(item.get("commands") or ()),
        "snapshot_id": item.get("snapshot_id"),
        "result": item.get("result"),
        "reason": item.get("reason") or "",
        "operator_source": operator_source,
    }


def record_block_apply(session, item: dict, *, block_record_id,
                       operator_source: str, trigger: str = "periodic",
                       request_id: str | None = None, now: datetime,
                       seen=None) -> str | None:
    """写一条自动阻断审计。**返回错误串（成功返回 None），绝不抛出。**

    `seen` 是同一轮内的去重集合（键 `(request_id, action, block_record_id)`）：
    同一次任务对同一条记录只写一条。**跨轮不复用**——端口漂移后再次下发会
    更新同一条 `block_records`，那是新的一次动作，必须有新的审计行。
    """
    result = item.get("result")
    if result in ("success", "degraded"):
        action = ACTION_BLOCK_APPLY
    elif result == "failed":
        action = ACTION_BLOCK_APPLY_FAILED
    else:
        return None
    if session is None:
        return "no_session"
    key = (request_id, action, block_record_id)
    if seen is not None and key in seen:
        return None
    detail = _detail(item, operator_source=operator_source, trigger=trigger,
                     request_id=request_id)
    detail["block_record_id"] = (int(block_record_id)
                                 if block_record_id is not None else None)
    # SAVEPOINT 必须在 add 之前开（begin_nested 会 autoflush）。
    savepoint = session.begin_nested()
    try:
        session.add(AuditLog(
            username=ACTOR_SYSTEM_ENFORCE,
            action=action,
            target_type="block_record",
            target_id=str(block_record_id or "")[:64],
            detail=json.dumps(detail, ensure_ascii=False, default=str)[:DETAIL_LIMIT],
            ip_source=None,
            created_at=_naive(now),
        ))
        session.flush()
        savepoint.commit()
    except Exception as exc:                # noqa: BLE001 —— 审计失败不许拖垮业务
        savepoint.rollback()
        return f"{type(exc).__name__}: {exc}"[:300]
    if seen is not None:
        seen.add(key)
    return None


# ---------------------------------------------------------------- 保留期


def purge_before(session, cutoff: datetime) -> int:
    """删掉 `cutoff` 之前的审计行，返回条数。"""
    result = session.execute(
        delete(AuditLog).where(AuditLog.created_at < _naive(cutoff)))
    return int(result.rowcount or 0)


def run_audit_purge(session, *, now: datetime | None = None, clock=None) -> dict:
    """一次审计保留期清理，给 `celery_app.status_maintenance` 调用。

    **形态照抄 `trap_events.run_purge`**：函数自己写一行
    `task_runs(task_name='audit_purge')`，0 行删除也记——否则
    「确实没有过期行」与「清理根本没跑」在库里一模一样。
    失败先 rollback 再写失败行，**不抛异常给父任务**；调用方负责 commit。
    """
    clock = clock or (lambda: datetime.now(timezone.utc))
    started_at = clock()
    cutoff = _naive((now or clock()) - timedelta(days=RETENTION_DAYS))
    try:
        removed = purge_before(session, cutoff)
        status = "ok"
        payload = {"deleted": removed,
                   "cutoff": iso(cutoff)}
    except Exception as exc:                # noqa: BLE001
        session.rollback()
        removed = 0
        status = "failed"
        payload = {"deleted": 0,
                   "cutoff": iso(cutoff),
                   "error": f"{type(exc).__name__}: {exc}"[:300]}
    finished_at = clock()
    try:
        payload["duration_sec"] = round(
            (finished_at - started_at).total_seconds(), 3)
    except TypeError:                       # naive/aware 混用时不硬算
        pass
    session.add(TaskRun(
        task_name=TASK_PURGE,
        status=status,
        message=json.dumps(payload, ensure_ascii=False, default=str)[:4000],
        started_at=_naive(started_at),
        finished_at=_naive(finished_at),
    ))
    return {"task": TASK_PURGE, "status": status,
            "deleted": removed,
            "cutoff": payload["cutoff"],
            "duration_sec": payload.get("duration_sec"),
            **({"error": payload["error"]} if "error" in payload else {})}