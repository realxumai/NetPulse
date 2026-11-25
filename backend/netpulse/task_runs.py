"""轮次收尾记录。见 V7 §2.5.3 与 §7.4 第 25 张表。

**只写库，不碰设备、不下发命令、不写 `COLLECT_REPLICAS`。**
一轮一行（`switch_id` 为空），失败台按台列在 `message` 的 JSON 里——
这样「最近 N 轮发生了什么」用一次查询就能答，不用再去翻日志。

为什么不一台一行：`task_runs` 的索引是 `(task_name, started_at)`，按轮查是主用法；
一台一行会让 77 台 × 每轮 = 每天数万行，而单台的耗时已经有 `last_collect_time`
与检测事件在别处记，重复存没有收益。**§2.5.3 里按台算 P95 需要的是每台的
`started_at / finished_at`，那一步等并发改造（3-1）把每台墙钟记下来再加列。**
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse import db
from netpulse.models import TaskRun

ROUND_TASK = "collect_snmp"

# barrier 没收齐时本轮没有结算。**不能记成 ok**：没结算意味着台账还是上一轮的，
# 把它当成功会让「轮次成功率」这个指标失真。
STATUS_NOT_SETTLED = "incomplete"


def _duration(started_at: datetime, finished_at: datetime) -> float:
    """秒数。测试里 `now` 是固定时刻、`finished_at` 是真实时钟，
    两者相减可能是负数——**负时长比没有时长更容易误导**，按 0 处理。

    **时区混用也要归一化**：HTTP 入口的 `clock()` 是 naive UTC（`utcnow()` 去掉了
    tzinfo），而轮次收尾用的是 aware UTC。2026-10-20 真机复测就撞上这条——
    相减抛 `TypeError` 被这里吞成 0.0，`duration_sec` 在库里一直是 **0.0**，
    而 `started_at` / `finished_at` 两列是对的。**「两列对、算出来是 0」比没有时长更难发现**。
    """
    if started_at.tzinfo is None and finished_at.tzinfo is not None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    elif started_at.tzinfo is not None and finished_at.tzinfo is None:
        finished_at = finished_at.replace(tzinfo=timezone.utc)
    try:
        value = (finished_at - started_at).total_seconds()
    except TypeError:
        return 0.0
    return round(max(0.0, value), 3)


def record_round(session: Session, *, round_id: str, started_at: datetime,
                 finished_at: datetime, result: dict,
                 task_name: str = ROUND_TASK) -> dict | None:
    """记一轮。**没有真正投递（`round_busy` / 没有交换机）时不写**。

    返回写入后的摘要；未写返回 `None`。
    """
    outcome = result.get("outcome")
    if outcome is None:
        return None
    counts = outcome.counts()
    settled = outcome.settled is not None
    failed = [
        {
            "switch_id": switch_id,
            "terminal": info.get("terminal"),
            "reason": info.get("reason"),
            # `detail` 是**归因的唯一线索**，不能再丢掉：同一个 `partial_walk`
            # 可以是「哪一列、stop_reason 是什么、error 原文是什么」的任意一种，
            # 而 `walk_column` 的三种失败（超时 / 设备报错 / 触到 row_cap）在
            # 只有 reason 时长得一模一样（§4.3.3）。
            # 2026-10-21 的 5 轮里 3172 一直是 `partial_walk`，就因为这里只存了
            # reason，事后完全查不出是哪一列残了——只能再开探针去猜。
            # `collect_round._one` 已经把它截到 300 字符，这里原样带出。
            "detail": info.get("detail"),
        }
        for switch_id, info in sorted(outcome.skipped.items())
    ]
    if not settled:
        status = STATUS_NOT_SETTLED
    elif failed:
        status = "partial"
    else:
        status = "ok"
    message = {
        "round_id": round_id,
        "settled": settled,
        "counts": counts,
        "failed": failed,
        "duration_sec": _duration(started_at, finished_at),
        # 轮次记录本身也不下发任何东西，写清楚省得后人误会。
        "sends": False,
    }
    # **逐台墙钟**。§2.5.3 的「按台 P95」要的是每台自己的耗时，不是整轮均摊；
    # 不新增表，放在这一轮的 `message` 里（77 台约 4KB），建议值按窗口现算。
    timings = result.get("timings")
    if timings:
        message["per_switch_sec"] = timings
    # 旁路列被截断（超时 / 读不回）的台数。**不失败整轮**，但要能看见「失的是哪几台」——
    # 只记台数的话，同一台每轮都被截断也看不出来。
    if result.get("side_skipped"):
        message["side_skipped"] = int(result["side_skipped"])
        if result.get("side_skipped_ids"):
            message["side_skipped_ids"] = [int(item) for item in result["side_skipped_ids"]]
    # **旁路列的档位分配**（W2-1）。降频之后「这轮每台采了哪几档」就成了
    # **唯一能证明降频按设计发生的凭据**——只看墙钟看不出「是没采」还是「采得快」。
    # 77 台 × 档位名约 1 KB，与 `per_switch_sec` 同一量级。
    if result.get("side_round_no") is not None:
        message["side_round_no"] = int(result["side_round_no"])
    if result.get("side_tiers"):
        message["side_tiers"] = {str(k): list(v)
                                 for k, v in sorted(result["side_tiers"].items())}
    # **锁模式与降级标记**（W2-2）。「这轮丢了一半设备」时，运维要能一眼看出
    # 是锁降级 / Redis 抖动，还是设备真的有问题——否则只能逐台查 detail。
    if result.get("lock_mode"):
        message["lock_mode"] = str(result["lock_mode"])
    if result.get("lock_degraded"):
        message["lock_degraded"] = True
    # **轮次锁那两半**（2026-11-02，V7 §2.4）。与上面同一套写法：**只在为真时写入**，
    # 缺省即假——`round_busy` 与降级都不该被读成「一切正常」。
    # `round_lock_renew_failed` 为真时本轮**没有投递 enforce**，运维要能在轮次记录里
    # 看到这个因果，否则「策略命中却没下发」又是一次逐台翻日志的排查。
    if result.get("round_lock_degraded"):
        message["round_lock_degraded"] = True
    if result.get("round_lock_renew_failed"):
        message["round_lock_renew_failed"] = True
    if result.get("enforce_held_round_lock"):
        message["enforce_held_round_lock"] = True
    if not settled:
        message["reason"] = "barrier_not_ready"
    row = TaskRun(
        task_name=task_name,
        switch_id=None,
        status=status,
        message=json.dumps(message, ensure_ascii=False),
        started_at=started_at,
        finished_at=finished_at,
    )
    session.add(row)
    session.flush()
    return {
        "id": row.id,
        "round_id": round_id,
        "status": status,
        "counts": counts,
        "failed": failed,
    }


def annotate_round(session: Session, run_id: int | None, extra: dict) -> bool:
    """给**已写入**的轮次记录补字段（2026-11-03，锚定排程）。

    `scheduling`（轮长 / P / 间隔 / 是否催采）要等轮子跑完、`finish` 算完
    才知道，而 `record_round` 在轮内就已经写盘了——所以只能事后合并。
    **只增不改**：`message` 里已有键原样保留；行不存在返回 False，不抛。
    """
    if not run_id or not extra:
        return False
    row = session.get(TaskRun, int(run_id))
    if row is None:
        return False
    try:
        message = json.loads(row.message or "{}")
    except ValueError:
        message = {"raw": row.message}
    message.update(extra)
    row.message = json.dumps(message, ensure_ascii=False)
    return True


def recent_runs(session: Session, limit: int = 20) -> list[dict]:
    """最近 N 轮，新的在前。`limit` 有上下界，避免一次把整表拉出来。"""
    try:
        size = int(limit)
    except (TypeError, ValueError):
        size = 20
    size = max(1, min(size, 200))
    rows = session.scalars(
        select(TaskRun).order_by(TaskRun.id.desc()).limit(size)
    ).all()
    out = []
    for row in rows:
        try:
            message = json.loads(row.message or "{}")
        except ValueError:
            message = {"raw": row.message}
        out.append({
            "id": row.id,
            "task_name": row.task_name,
            "switch_id": row.switch_id,
            "status": row.status,
            "started_at": db.iso(row.started_at),
            "finished_at": db.iso(row.finished_at),
            "message": message,
        })
    return out


#: 逐设备轮询（2026-11-03）。与 `collect_snmp`（整轮）分开命名：
#: 按 `task_name` 聚合的旧查询不会被 4.4 万行/天的设备行污染。
POLL_TASK = "collect_switch"


def record_poll(session: Session, *, switch_id: int, started_at: datetime,
                finished_at: datetime, result: dict,
                probe: bool = False) -> dict | None:
    """一次设备轮询一行。**成功也写**（180 天保留由 `status_maintenance` 清理）。

    行数：77 台 × 576 次/天 ≈ 4.4 万行/天。索引 `(switch_id, started_at)`
    见 `sql/dm8/018_per_device_polling.sql`；没有它，按台查历史会扫全表。

    `probe=True` 是 trap 触发的即时探测（2026-11-19 P4）：`message` 里带
    `probe=True / probe_reason='trap'`，**P5 的扫描计数读这两项排除它**；
    `poll_seq` 为 `None`（探测不推进种子）。
    """
    terminal = result.get("terminal") or "unknown"
    failed = terminal != "success"
    status = "ok" if not failed else str(terminal)[:20]
    message = {
        "switch_id": switch_id,
        "poll_seq": result.get("poll_seq"),
        "terminal": terminal,
        # **失败现场**（2026-11-25 P1）：形状 `{switch_id: {terminal, reason, detail}}`，
        # 失败时才有内容。以前这一列只说得出「失败了」——`terminal` 是粗分类，
        # 说不出 SNMP 超时 / 凭证错 / 引擎 ID 不匹配，17 台设备的事只能靠猜。
        "skipped": result.get("skipped") or None,
        "poll_length_sec": result.get("task_seconds", result.get("mac_seconds")),
        # **阶段拆分**（2026-11-04，容量整改第 0 步）。总数说明不了「该改哪儿」：
        # 实测中位 101 秒里，19 列 SNMP 走表只要 31 秒，其余花在结算/落库/旁路落库。
        # 键名由 `collect_worker.poll_switch` 固定为 pre/fetch/settle/persist/side/
        # status/events，**改动要同步容量脚本**，否则历史断档。
        "phase_sec": result.get("phase_sec"),
        "side_seconds": result.get("side_seconds"),
        "side_tiers": list(result.get("side_tiers") or []),
        "side_skipped": [k for k, v in (result.get("side") or {}).items()
                         if v.get("error")],
        "lock_mode": result.get("lock_mode"),
        "lock_degraded": bool(result.get("lock_degraded")),
        "settle": result.get("settle"),
        "events": result.get("events"),
        # 灰度位与去重计数（2026-11-04）。**没有这一项就无法区分「台账行少了」与
        # 「判定坏了」**——开关是名单原文（`all`/`off`/`320,406`），不是布尔。
        "write_amp": result.get("write_amp"),
        # 阶段 2（2026-11-19 P5）：恢复 / 升级 / 保持。**没动作时是 None**，
        # 「这轮没有隔离口」与「有隔离口、全部 keep」在读数上要分得开。
        "isolate": result.get("isolate"),
        "sends": False,
    }
    if result.get("reason") and result.get("reason") != "dispatched":
        message["reason"] = result["reason"]
    if probe:
        message["probe"] = True
        message["probe_reason"] = "trap"
    row = TaskRun(
        task_name=POLL_TASK,
        switch_id=int(switch_id),
        status=status,
        message=json.dumps(message, ensure_ascii=False),
        started_at=started_at,
        finished_at=finished_at,
    )
    session.add(row)
    session.flush()
    return {"id": row.id, "status": status, "terminal": terminal}
