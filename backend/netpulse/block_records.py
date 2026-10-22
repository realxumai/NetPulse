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

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.models import BlockRecord, Switch

DEFAULT_LIMIT = 200
MAX_LIMIT = 1000


def _iso(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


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


def list_block_records(
    session: Session,
    *,
    released: bool | None = None,
    switch_id: int | None = None,
    limit=DEFAULT_LIMIT,
    offset: int = 0,
) -> list[dict]:
    """最近的阻断记录，新的在前。

    - `released=None` 不过滤；`True` / `False` 按库里的释放状态过滤。
      **不要用 `released=False` 去判「设备还关着」**：它只表示这条记录没被标记释放，
      端口是否真的还关着要看 `block_effect`（执行端的事），这里不猜。
    - `switch_id` 精确匹配；`None` 为全部。
    """
    stmt = (
        select(BlockRecord, Switch.name)
        .outerjoin(Switch, BlockRecord.switch_id == Switch.id)
        .order_by(BlockRecord.created_at.desc(), BlockRecord.id.desc())
    )
    if released is not None:
        stmt = stmt.where(BlockRecord.released == released)
    if switch_id is not None:
        stmt = stmt.where(BlockRecord.switch_id == switch_id)
    try:
        skip = max(0, int(offset))
    except (TypeError, ValueError):
        skip = 0
    stmt = stmt.offset(skip).limit(_size(limit))
    rows = session.execute(stmt).all()
    return [
        {
            "id": int(record.id),
            "policy_id": record.policy_id,
            "mac_address": record.mac_address,
            "switch_id": record.switch_id,
            # `outerjoin`：交换机被停用后仍要能读出这条记录，名称缺失就是 None。
            "switch_name": switch_name,
            "port_ifindex": record.port_ifindex,
            "port_name": record.port_name,
            "action_taken": record.action_taken,
            "cmd_sent": record.cmd_sent,
            "original_vlan": record.original_vlan,
            "snapshot_id": record.snapshot_id,
            "result": record.result,
            "is_false_positive": bool(record.is_false_positive),
            "operator": record.operator,
            "ticket_id": record.ticket_id,
            "released": bool(record.released),
            "released_by": record.released_by,
            "released_at": _iso(record.released_at),
            "created_at": _iso(record.created_at),
        }
        for record, switch_name in rows
    ]
