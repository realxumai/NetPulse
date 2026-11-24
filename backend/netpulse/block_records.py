"""阻断记录查询。**只读**：不连设备、不下发命令、不改库。

为什么要有这个模块：`release` 与 `false-positive` 两个 POST 早就存在，但**没有列表接口**——
运维要看「这台被关过几次、现在放没放、当时发了什么命令」只能查库。
二期实测闭环那 4 条记录就是这么看的。补偿命令原文（`cmd_sent`）也在这一层给出：
它是事后核对「设备上应该是什么样」的唯一依据，不能只在写入时存在。

字段与 `models.BlockRecord` 一一对应，**不合并三态**：`released` 是库里的状态，
`mark_released` 是解除接口的判定结果（`dry_run` 下可能是 `true` 而库一行没动），
两者不在这一层混用——它们本来就不是一个东西（V7 §5.6 第 5 条）。
"""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse import audit_actions, db
from netpulse.errors import ApiError
from netpulse.models import (
    AuditLog, BlockPolicy, BlockRecord, IsolateWatch, Switch, SwitchPort,
)

DEFAULT_LIMIT = 200
#: 界面页长上限 500（2026-11-23 列表口径统一）；这里保留 1000 的余量，
#: 脚本与导入仍可一次取更多。
MAX_LIMIT = 1000

#: 表头排序白名单（2026-11-23）。非法值给 400，不悄悄回落。
BLOCK_SORT_COLUMNS = {
    "created_at": BlockRecord.created_at,
    "switch_name": Switch.name,
    "switch_id": BlockRecord.switch_id,
    "port_name": BlockRecord.port_name,
    "mac_address": BlockRecord.mac_address,
    "action_taken": BlockRecord.action_taken,
    "result": BlockRecord.result,
    "operator": BlockRecord.operator,
    "released": BlockRecord.released,
    "cmd_sent": BlockRecord.cmd_sent,
}


def _iso(value: datetime | None) -> str | None:
    return db.iso(value)


def _size(limit, default: int = DEFAULT_LIMIT) -> int:
    """`limit` 给下限与上限，**不报 400**：它是一个翻页参数，不是业务字段。

    与 `task_runs.recent_runs` 同一口径——调用方传 0 或 -1 时得到 1 条，
    传 99999 时得到上限，比让界面收到一个 400 更省事。
    """
    try:
        value = int(limit)
    except (TypeError, ValueError):
        value = default
    return max(1, min(value, MAX_LIMIT))


def _recovery(record) -> dict:
    """离线恢复命令。**纯静态拼装**：不连设备、不读当前配置、不碰网络。

    这张卡片的用途是「界面打不开、SSH 还连得上」——`release` 接口要读设备配置
    比对快照，恰恰在最需要恢复的时候（服务挂了 / 达梦连不上）用不了。所以这里
    只按记录里已经发生过的事反推命令，命令对不对取决于记录本身，不取决于现场。

    **不 `save`，这是硬要求**：`enforce_exec` 下发时明确不保存配置，设备重启
    会自动恢复。卡片若让运维顺手 `save`，就把这个唯一的兜底手段固化成故障了。
    所以命令里不带 `save`，`note` 里还要再说一遍。
    """
    action = (record.action_taken or "").strip().lower()
    port = record.port_name
    if not port:
        return {
            "ok": False,
            "text": None,
            "note": "这条记录没有存端口名，只能按 ifIndex "
                    f"{record.port_ifindex} 在设备上自己找口。",
        }
    if action == "shutdown":
        text = "\n".join([
            "system-view",
            f"interface {port}",
            "undo shutdown",
            "quit",
            "quit",
        ])
        return {"ok": True, "text": text, "note": _NO_SAVE}
    if action == "isolate_vlan":
        if record.original_vlan is None:
            return {
                "ok": False,
                "text": None,
                "note": "隔离 VLAN 的历史记录缺 original_vlan，无法推出原 VLAN，"
                        "请查快照后手工恢复。",
            }
        text = "\n".join([
            "system-view",
            f"interface {port}",
            f"port default vlan {record.original_vlan}",
            "quit",
            "quit",
        ])
        return {"ok": True, "text": text, "note": _NO_SAVE}
    if action == "alert":
        return {"ok": False, "text": None, "note": "只告警的记录没有改动过设备，无需恢复。"}
    return {
        "ok": False,
        "text": None,
        "note": f"动作 `{record.action_taken}` 没有内置恢复命令，"
                f"请按 `cmd_sent`（{record.cmd_sent or '未记录'}）反向操作。",
    }


_NO_SAVE = (
    "不要执行 save / write memory。这套阻断从不保存配置，设备重启后端口会自动恢复；"
    "一旦保存，就把它固化成真故障了。"
)


def list_block_records(
    session: Session,
    *,
    released: bool | None = None,
    switch_id: int | None = None,
    operator_kind: str | None = None,
    limit=DEFAULT_LIMIT,
    offset: int = 0,
    sort: str | None = None,
    order: str | None = None,
    with_total: bool = False,
):
    """最近的阻断记录，新的在前。

    - `released=None` 不过滤；`True` / `False` 按库里的释放状态过滤。
      **不要用 `released=False` 去判「设备还关着」**：它只表示这条记录没被标记释放，
      端口是否真的还关着要看 `block_effect`（执行端的事），这里不猜。
    - `switch_id` 精确匹配；`None` 为全部。
    - `operator_kind` 按 `operator` 前缀分成 `manual` / `system` / `cli` / `client`
      （V7 §8.8）。取值非法给 400——它是个筛选项，和 `limit` 的「夹到区间」不是一回事。
    """
    if operator_kind:
        kind = str(operator_kind).strip().lower()
        if kind not in audit_actions.ACTOR_KINDS:
            raise ApiError(400, "operator_kind")
    else:
        kind = None
    stmt = (
        select(BlockRecord, Switch.name, Switch.ip_address)
        .outerjoin(Switch, BlockRecord.switch_id == Switch.id)
    )
    if released is not None:
        stmt = stmt.where(BlockRecord.released == released)
    if switch_id is not None:
        stmt = stmt.where(BlockRecord.switch_id == switch_id)
    if kind:
        stmt = stmt.where(
            audit_actions.actor_condition(BlockRecord.operator, kind))
    try:
        skip = max(0, int(offset))
    except (TypeError, ValueError):
        skip = 0
    # 表头排序（2026-11-23）：字段走白名单，非法值给 400 不回落。
    sort_key = (sort or "").strip()
    column = BLOCK_SORT_COLUMNS.get(sort_key)
    if sort_key and column is None:
        raise ApiError(400, "sort")
    descending = str(order or "").strip().lower() == "descending"
    if column is not None:
        stmt = stmt.order_by(
            column.desc() if descending else column.asc(),
            BlockRecord.id.desc() if descending else BlockRecord.id.asc(),
        )
    else:
        stmt = stmt.order_by(BlockRecord.created_at.desc(), BlockRecord.id.desc())
    total = None
    if with_total:
        # `total` 是**过滤后的全集条数**，必须排完序再清排序计数：
        # 带 ORDER BY 的子查询在达梦里不进 count 的语义，也白排一次。
        total = session.scalar(
            select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    stmt = stmt.offset(skip).limit(_size(limit))
    rows = session.execute(stmt).all()
    watches = _watch_map(session, [record.id for record, _, _ in rows])
    policies = _policy_map(session, [record.policy_id for record, _, _ in rows])
    mac_counts = _mac_counts(session, [(record.switch_id, record.port_ifindex)
                                       for record, _, _ in rows])
    audits = _audit_map(session, [record.id for record, _, _ in rows])
    items = [
        _record_view(record, switch_name, switch_ip, audits.get(record.id),
                     watches, policies, mac_counts)
        for record, switch_name, switch_ip in rows
    ]
    if with_total:
        return items, int(total or 0)
    return items


def _record_view(record, switch_name, switch_ip, audit, watches, policies,
                 mac_counts) -> dict:
    # 新记录（2026-11-23 起）operator 恒为 `system:enforce`，真正的触发者
    # （`system:collect` / `system:isolate_watch` / `trap_probe`）在审计 detail 里；
    # 历史行没有审计，operator 本身就是触发者（`system:isolate_watch` 那种）。
    kind = audit_actions.actor_kind_of(record.operator)
    source = None
    trigger = None
    audit_id = None
    if audit is not None:
        audit_id = int(audit.id) if audit.id is not None else None
        detail = _audit_detail(audit)
        source = detail.get("operator_source")
        trigger = detail.get("trigger")
    elif kind != "manual" and record.operator != audit_actions.ACTOR_SYSTEM_ENFORCE:
        # 历史行的 `operator` 就是触发者（`system:isolate_watch` 那种）；
        # `system:enforce` 是本批新增的固定主体，**它本身不说明是谁触发的**。
        source = record.operator
    return {
        "id": int(record.id),
        "policy_id": record.policy_id,
        "mac_address": record.mac_address,
        "switch_id": record.switch_id,
        # `outerjoin`：交换机被停用后仍要能读出这条记录，名称缺失就是 None。
        "switch_name": switch_name,
        # IP 是离线卡片的关键：界面打不开时要靠它 SSH 上去。
        "switch_ip": switch_ip,
        "port_ifindex": record.port_ifindex,
        "port_name": record.port_name,
        "action_taken": record.action_taken,
        "cmd_sent": record.cmd_sent,
        "original_vlan": record.original_vlan,
        "isolate_vlan_id": record.isolate_vlan_id,
        "snapshot_id": record.snapshot_id,
        "result": record.result,
        "is_false_positive": bool(record.is_false_positive),
        "operator": record.operator,
        "operator_kind": kind,
        # `system:enforce` 记录里，审计没写成功时这里是 None = 「不知道」，
        # **不是「没有触发者」**（审计有 180 天保留期，记录没有）。
        "operator_source": source,
        "trigger": trigger,
        "related": {"snapshot_id": record.snapshot_id, "audit_id": audit_id},
        "ticket_id": record.ticket_id,
        "released": bool(record.released),
        "released_by": record.released_by,
        "released_at": _iso(record.released_at),
        "created_at": _iso(record.created_at),
        "recovery": _recovery(record),
        # 阶段 2（P5）：隔离口看护状态。**只对隔离记录有值**，
        # `None` = 这条记录不走阶段 2（shutdown / alert / 历史行）。
        "watch": _watch_view(
            record, watches.get(record.id), policies.get(record.policy_id),
            mac_counts.get((record.switch_id, record.port_ifindex))),
    }


def _audit_detail(audit) -> dict:
    try:
        data = json.loads(audit.detail or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _audit_map(session: Session, record_ids) -> dict:
    """一次查完这一页记录的审计行，取**最新**那条。

    同一条 `block_records` 可以有多条审计（再次下发 / 漂移后重发），卡片上要的是
    最近一次。按 `target_id IN (...)` 批量取，不做逐条查询（N+1）。
    `audit_logs` 没有 `switch_id` 列，只能按 `target_type + target_id` 关联。
    """
    ids = [str(int(rid)) for rid in record_ids if rid is not None]
    if not ids:
        return {}
    rows = session.scalars(
        select(AuditLog)
        .where(AuditLog.target_type == "block_record",
               AuditLog.target_id.in_(ids))
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())).all()
    found = {}
    for row in rows:
        try:
            key = int(row.target_id)
        except (TypeError, ValueError):
            continue
        found.setdefault(key, row)
    return found


def _watch_map(session: Session, record_ids) -> dict:
    ids = [rid for rid in record_ids if rid is not None]
    if not ids:
        return {}
    rows = session.scalars(
        select(IsolateWatch).where(IsolateWatch.block_record_id.in_(ids))).all()
    return {int(row.block_record_id): row for row in rows}


def _policy_map(session: Session, policy_ids) -> dict:
    ids = {pid for pid in policy_ids if pid is not None}
    if not ids:
        return {}
    rows = session.scalars(select(BlockPolicy).where(BlockPolicy.id.in_(ids))).all()
    return {int(row.id): row for row in rows}


def _mac_counts(session: Session, ports) -> dict:
    """`switch_ports.mac_count`，按 `(switch_id, port_ifindex)` 索引。

    按交换机批量读再在内存里过滤：达梦不保证支持元组 `IN`，一页最多 200 条记录、
    涉及的交换机数远小于端口数。这个数是**上一轮采集**的端口 MAC 数，
    不是「此刻」，界面上与看护状态一起读时要按这个口径解释。
    """
    wanted = {(sid, int(idx)) for sid, idx in ports
              if sid is not None and idx is not None}
    if not wanted:
        return {}
    ids = {sid for sid, _ in wanted}
    rows = session.execute(
        select(SwitchPort.switch_id, SwitchPort.port_ifindex, SwitchPort.mac_count)
        .where(SwitchPort.switch_id.in_(ids))).all()
    # **NULL 保留成 None**：它是「这一列还没采到」，不是「口上 0 个 MAC」。
    return {(sid, int(idx)): (None if count is None else int(count))
            for sid, idx, count in rows if (sid, int(idx)) in wanted}


def _watch_view(record, watch, policy, mac_count=None) -> dict | None:
    """把 `isolate_watch` 摊成一张卡片要的字段，并给出「下一步」的**固定文案**。

    文案三态不能合并：`restored`（已自动恢复）与 `manual_wait`（等人工）与
    `isolated`（保持隔离）对运维是三种完全不同的处置，合并成「未释放」就白做了。
    """
    if watch is None:
        return None
    # 策略停用 = 自动动作关闭（与 `collect_decisions` 同口径），界面不能显示一个不会发生的下一步。
    policy_on = bool(policy is not None and getattr(policy, "enabled", False))
    escalate = getattr(policy, "escalate_after", None) if policy_on else None
    auto_restore = bool(getattr(policy, "auto_restore", False)) and policy_on
    scans = int(watch.consecutive_scans or 0)
    if watch.state == "restored":
        step = "已按白名单恢复（自动），无需处理"
    elif watch.state == "manual_wait":
        step = "已转人工：端口保持现状，人工确认后再解除或复位看护"
    elif escalate:
        step = f"保持隔离；未授权连续 {scans}/{int(escalate)} 次成功后尝试 shutdown"
    elif auto_restore:
        step = "保持隔离；只剩白名单设备时按授权 VLAN 自动恢复"
    else:
        step = "保持隔离（自动恢复与自动升级均未启用）"
    return {
        "state": watch.state,
        "consecutive_scans": scans,
        # 上一轮采集该口的 MAC 数（不是此刻）。`None` = 端口行还没有这列的值。
        "mac_count": mac_count,
        "hold_enforce": bool(watch.hold_enforce),
        "last_unauthorized_mac": watch.last_unauthorized_mac,
        "last_seen": _iso(watch.last_seen),
        "auto_restore": auto_restore,
        "escalate_after": escalate,
        "next_step": step,
        "record_released": bool(record.released),
    }
