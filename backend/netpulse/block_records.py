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
        select(BlockRecord, Switch.name, Switch.ip_address)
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
            # IP 是离线卡片的关键：界面打不开时要靠它 SSH 上去。
            "switch_ip": switch_ip,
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
            "recovery": _recovery(record),
        }
        for record, switch_name, switch_ip in rows
    ]
