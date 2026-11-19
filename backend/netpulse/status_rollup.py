"""历史桶滚动与清理（V7 §26.6）。**纯 SQL，不联网，独立于采集。**

## 三条设计决定

1. **重算整桶，不做增量加法**：把一个 1h 桶所属的 6 个 5m 桶从头 SUM 一遍再覆盖。
   任务重跑、补跑、并发都不会重复计数——这条比「写入时原子累加」简单得多，
   也更容易验证（再跑一遍结果必须一样）。
2. **空桶要补出来（`samples=0`）**：应用整段没跑的那几个小时，如果一行都不写，
   覆盖率会在读时被静默抬高（分母变小）。补出 `samples=0` 的行，「这段没采到」
   才是显式事实。**但只对「有过至少一个 5m 样本」的设备补**——从未采样过的设备
   写 0 行等于把「从未启用」伪装成「采了 0 次」。
3. **`180 天` 是硬上限**（§26.6，用户口径：只保留最近半年），写成常量，
   **不提供把它配大的入口**。5m 7 天 / 1h 30 天同理，都是定案不是调参。

## 人工停采的历史窗口

停采期间没有 5m 样本，滚动会把那几个小时补成 `samples=0`。读侧对**当前**停采的
设备不显示百分比（§26.4）；历史窗口里停采造成的 0 是事实（那段时间确实没采），
不回填、不抹平——抹平就是编造数据。
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from netpulse import db
from netpulse.models import Switch, SwitchStatusHistoryModel, TaskRun

GRAN_5M = "5m"
GRAN_1H = "1h"
GRAN_1D = "1d"

RETENTION = {
    GRAN_5M: timedelta(days=7),
    GRAN_1H: timedelta(days=30),
    GRAN_1D: timedelta(days=180),   # **硬上限**，不允许配大
}

#: 回填窗口。比保留期短得多：更早的缺口反正没有数据，补 0 行没有信息量，
#: 只会让首跑把几十万行 0 写进库。
HOUR_BACKFILL = timedelta(days=7)
DAY_BACKFILL = timedelta(days=31)

#: 单批删除上限（§26.6）：避免一次长事务把库锁住。
CLEAN_BATCH = 5000

# 三个任务的 task_name。**与 V7 §26.6 的名字一致**，运维按名字查 `task_runs`。
TASK_ROLLUP_1H = "status_rollup_1h"
TASK_ROLLUP_1D = "status_rollup_1d"
TASK_CLEANUP = "status_cleanup"


def _naive(moment: datetime) -> datetime:
    """归一到 **naive UTC** 再参与比较。与 `status_service._naive` 同一口径。

    **读侧那条实测结论在这里同样成立**（§26.5）：DM8 的 TIMESTAMP 没有时区，
    绑定 aware 参数做范围比较会被静默比丢。滚动的入口是 celery beat，
    它传的是 `datetime.now(timezone.utc)`（aware），而库里 `bucket_at` 读出来
    是 naive——不做这一步，`max(first, hour_start(origin))` 直接抛
    `TypeError: can't compare offset-naive and offset-aware datetimes`，
    整条 1h 滚动每天 144 次全失败，而单测传的是 naive 常量，看不出来。
    """
    if moment.tzinfo is None:
        return moment
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def hour_start(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


def day_start(moment: datetime) -> datetime:
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def _eligible_switch_ids(session: Session) -> list[int]:
    """参与滚动的设备：`vendor=huawei`、`is_active`、未人工停采。

    与 `collect_targets` 同一口径，但**不要求有凭证**——有过 5m 样本就说明
    曾经采过，滚动看的是历史数据，不看现在的凭证。
    """
    return list(session.scalars(
        select(Switch.id).where(
            Switch.vendor == "huawei",
            Switch.is_active == True,  # noqa: E712
            (Switch.collect_paused == False) | (Switch.collect_paused.is_(None)),  # noqa: E712
        )))


def _sums_from(rows: list) -> dict:
    """把一组桶行 SUM 成滚动值。空列表 → 全 0（samples=0 的空桶）。"""
    if not rows:
        return {"samples": 0, "up_samples": 0, "snmp_down_samples": 0,
                "unreachable_samples": 0, "state_changes": 0,
                "rtt_sum_ms": None, "rtt_samples": None,
                "cpu_sum": None, "cpu_samples": None,
                "mem_sum": None, "mem_samples": None}
    return {
        "samples": sum(r.samples for r in rows),
        "up_samples": sum(r.up_samples for r in rows),
        "snmp_down_samples": sum(r.snmp_down_samples for r in rows),
        "unreachable_samples": sum(r.unreachable_samples for r in rows),
        "state_changes": sum(r.state_changes for r in rows),
        "rtt_sum_ms": sum((r.rtt_sum_ms or 0) for r in rows) or None,
        "rtt_samples": (sum((r.rtt_samples or 0) for r in rows) or None),
        "cpu_sum": sum((r.cpu_sum or 0) for r in rows) or None,
        "cpu_samples": (sum((r.cpu_samples or 0) for r in rows) or None),
        "mem_sum": sum((r.mem_sum or 0) for r in rows) or None,
        "mem_samples": (sum((r.mem_samples or 0) for r in rows) or None),
    }


def _bucket_row(session: Session, switch_id: int, granularity: str, bucket_at: datetime):
    return session.scalars(
        select(SwitchStatusHistoryModel).where(
            SwitchStatusHistoryModel.switch_id == switch_id,
            SwitchStatusHistoryModel.granularity == granularity,
            SwitchStatusHistoryModel.bucket_at == bucket_at,
        )).one_or_none()


def _existing_buckets(session: Session, switch_ids: list[int], granularity: str,
                      first: datetime) -> dict[tuple[int, datetime], SwitchStatusHistoryModel]:
    """一次读回窗口内**已有的**桶，供 `_write_bucket` 在内存里比对。

    **★ 2B-1（2026-11-04，容量整改 P2）**：原来每台每小时都要单独问一次
    （77 台 × 169 小时 = **13,013 次 SELECT**），按达梦单条往返 6.75 ms 算 **≈88 秒**，
    与整班实测的 55.8~150.6 秒同量级——**这是算术推断，不是实测归因**。
    真正的判据是改完之后 `rollup_hours` 返回的 `read_sec` / `sum_sec` 两个数
    （本次埋点就是为了把它们读出来），验收口径见 `test/2026-11-04-next-steps-plan` §5.5。
    改成一次读回之后，比较逻辑（「内容没变的行不动」）**一行没改**。
    """
    rows = session.execute(
        select(SwitchStatusHistoryModel).where(
            SwitchStatusHistoryModel.granularity == granularity,
            SwitchStatusHistoryModel.switch_id.in_(switch_ids),
            SwitchStatusHistoryModel.bucket_at >= first,
        )).scalars().all()
    return {(row.switch_id, row.bucket_at): row for row in rows}


def _write_bucket(session: Session, switch_id: int, granularity: str,
                  bucket_at: datetime, values: dict, period_sec: int, *,
                  existing: dict[tuple[int, datetime], SwitchStatusHistoryModel] | None = None) -> bool:
    """写一个滚动桶。返回是否真的写了（内容没变的行不动，省一次 UPDATE）。

    `existing` 是 `_existing_buckets()` 批量读回的那份；传了就不再逐桶查库。
    **不传时仍走 `_bucket_row`**——那是给窗口外的零星写入留的退路，
    不是「两套落库路径」：两条路径比的是同一个对象、写的是同一张表。
    """
    row = (existing.get((switch_id, bucket_at)) if existing is not None
           else _bucket_row(session, switch_id, granularity, bucket_at))
    if row is None:
        session.add(SwitchStatusHistoryModel(
            switch_id=switch_id, granularity=granularity, bucket_at=bucket_at,
            period_sec=max(1, int(period_sec)), **values))
        return True
    changed = any(getattr(row, key) != value for key, value in values.items())
    if not changed:
        return False
    for key, value in values.items():
        setattr(row, key, value)
    return True


def rollup_hours(session: Session, *, now: datetime, period_sec: int,
                 horizon: timedelta = HOUR_BACKFILL) -> dict:
    """把窗口内每个小时的 6 个 5m 桶重算求和，覆盖 1h 桶。

    每小时第一跑会新建/更新；之后 59 分钟里只有内容变化的行会被写。
    首跑把回填窗口的空桶一次补齐（有样本历史的设备才补）。
    """
    switch_ids = _eligible_switch_ids(session)
    if not switch_ids:
        return {"task": TASK_ROLLUP_1H, "written": 0, "hours": 0, "switches": 0}
    now = _naive(now)
    current = hour_start(now)
    first = current - horizon
    hours = [first + timedelta(hours=k)
             for k in range(int(horizon.total_seconds() // 3600) + 1)]
    read_started = time.monotonic()
    grouped: dict[tuple[int, datetime], list] = {}
    # 每台有样本的最早小时（决定零桶从哪里开始补；见模块头第 2 条）
    earliest = {}
    data_rows = session.execute(
        select(SwitchStatusHistoryModel).where(
            SwitchStatusHistoryModel.granularity == GRAN_5M,
            SwitchStatusHistoryModel.switch_id.in_(switch_ids),
            SwitchStatusHistoryModel.bucket_at >= first,
        )).scalars().all()
    for row in data_rows:
        key = (row.switch_id, hour_start(row.bucket_at))
        grouped.setdefault(key, []).append(row)
        if row.switch_id not in earliest or row.bucket_at < earliest[row.switch_id]:
            earliest[row.switch_id] = row.bucket_at
    # **2B-1**：已有的 1h 桶一次读回，不再逐桶查库
    existing = _existing_buckets(session, switch_ids, GRAN_1H, first)
    read_sec = round(time.monotonic() - read_started, 3)

    loop_started = time.monotonic()
    written = 0
    touched_hours = 0
    for switch_id in switch_ids:
        origin = earliest.get(switch_id)
        if origin is None:
            continue                      # 从未采样过：不补零桶（见模块头第 2 条）
        start = max(first, hour_start(origin))
        for hour in hours:
            if hour < start:
                continue
            touched_hours += 1
            rows = [row for row in grouped.get((switch_id, hour), [])]
            values = _sums_from(rows)
            if _write_bucket(session, switch_id, GRAN_1H, hour, values, period_sec,
                             existing=existing):
                written += 1
    session.flush()
    return {"task": TASK_ROLLUP_1H, "written": written,
            "hours": len(hours), "switches": len(switch_ids),
            # **耗时拆分（2026-11-04 P2 的判据）**：`read_sec` 是「一次读回 5m + 一次读回已有 1h」，
            # `sum_sec` 是「内存里求和 + 比对 + 发 UPDATE」。上一轮就是靠这两个数才确认
            # 「90 秒的大头是 13,013 次逐桶 SELECT」而不是 cleanup，**改名要同步容量脚本**。
            "read_sec": read_sec,
            "sum_sec": round(time.monotonic() - loop_started, 3),
            "rows_5m": len(data_rows), "buckets_checked": touched_hours}


def rollup_days(session: Session, *, now: datetime, period_sec: int,
                horizon: timedelta = DAY_BACKFILL) -> dict:
    """把窗口内每天的 24 个 1h 桶重算求和，覆盖 1d 桶。与 `rollup_hours` 同构。"""
    switch_ids = _eligible_switch_ids(session)
    if not switch_ids:
        return {"task": TASK_ROLLUP_1D, "written": 0, "days": 0, "switches": 0}
    now = _naive(now)
    today = day_start(now)
    first = today - horizon
    days = [first + timedelta(days=k)
            for k in range(int(horizon.total_seconds() // 86400) + 1)]
    read_started = time.monotonic()
    data_rows = session.execute(
        select(SwitchStatusHistoryModel).where(
            SwitchStatusHistoryModel.granularity == GRAN_1H,
            SwitchStatusHistoryModel.switch_id.in_(switch_ids),
            SwitchStatusHistoryModel.bucket_at >= first,
        )).scalars().all()
    grouped: dict[tuple[int, datetime], list] = {}
    earliest = {}
    for row in data_rows:
        key = (row.switch_id, day_start(row.bucket_at))
        grouped.setdefault(key, []).append(row)
        if row.switch_id not in earliest or row.bucket_at < earliest[row.switch_id]:
            earliest[row.switch_id] = row.bucket_at
    # **2B-1**：已有的 1d 桶一次读回（与 `rollup_hours` 同一个写法）
    existing = _existing_buckets(session, switch_ids, GRAN_1D, first)
    read_sec = round(time.monotonic() - read_started, 3)
    loop_started = time.monotonic()
    written = 0
    touched = 0
    for switch_id in switch_ids:
        origin = earliest.get(switch_id)
        if origin is None:
            continue
        start = max(first, day_start(origin))
        for day in days:
            if day < start:
                continue
            touched += 1
            values = _sums_from(grouped.get((switch_id, day), []))
            if _write_bucket(session, switch_id, GRAN_1D, day, values, period_sec,
                             existing=existing):
                written += 1
    session.flush()
    # `read_sec` / `sum_sec` 与 `rollup_hours` 同口径（键名改动要同步容量脚本）：
    # 1h 降到地板之后，**这一路可能变成新的瓶颈**，没有拆分就只能整班重新猜。
    return {"task": TASK_ROLLUP_1D, "written": written,
            "days": len(days), "switches": len(switch_ids),
            "rows_1h": len(data_rows), "buckets_existing": len(existing),
            "buckets_checked": touched,
            "read_sec": read_sec,
            "sum_sec": round(time.monotonic() - loop_started, 3)}


def cleanup(session: Session, *, now: datetime, batch: int = CLEAN_BATCH) -> dict:
    """按保留期删过期桶。**分批**，每批 ≤ `batch` 行，删完为止。

    **不用 `DROP PARTITION`**：同一张表里三种粒度混放，整月 DROP 会把还没到
    180 天的 `1d` 行一起带走（§26.6）。
    """
    now = _naive(now)
    deleted: dict[str, int] = {}
    for granularity, keep in RETENTION.items():
        cut = now - keep
        total = 0
        while True:
            result = session.execute(text(
                "DELETE FROM switch_status_history "
                "WHERE granularity = :g AND bucket_at < :cut "
                "AND ROWNUM <= :batch"
            ), {"g": granularity, "cut": cut, "batch": max(1, int(batch))})
            count = result.rowcount or 0
            total += count
            if count < batch:
                break
        deleted[granularity] = total
    session.flush()
    return {"task": TASK_CLEANUP, "deleted": deleted,
            "cut": {g: db.iso(now - keep)
                    for g, keep in RETENTION.items()}}


def _record_task_run(session: Session, task_name: str, started_at: datetime,
                     finished_at: datetime, ok: bool, summary: dict) -> None:
    """滚动 / 清理也写 `task_runs`（§26.6）：排查「数据为什么没滚上去」就靠它。"""
    session.add(TaskRun(
        task_name=task_name,
        status="ok" if ok else "failed",
        message=_message(summary),
        started_at=started_at,
        finished_at=finished_at,
    ))


def _message(summary: dict) -> str | None:
    import json

    text_json = json.dumps(summary, ensure_ascii=False, default=str)
    return text_json[:4000] or None


#: 父任务的 `task_name`。三个子步骤各写一行，父行只记「这一班总共花了多久、有没有跳过」。
TASK_MAINTENANCE = "status_maintenance"


def run_maintenance(session: Session, *, now: datetime, period_sec: int,
                    clock=None) -> dict:
    """三个任务按顺序跑一遍，各记一条 `task_runs`，**用真实起止**。

    **★ 2026-11-04 P2 撤掉了原来那句注释**（「`finished_at` 就用 `now`：任务本身是纯 SQL，
    用真实时钟算出的耗时只反映机器负载，不反映任何有用的东西」）。那句话在这轮被实测推翻：
    正因为库里这四行的耗时恒为 0，排查「维护任务是不是抢走了采集槽」只能去翻 `journalctl`，
    而**耗时恰恰就是这里唯一有用的东西**——它反映的正是这一班占了 worker 多久。

    `clock` 只为离线测试存在（生产用 `datetime.now(timezone.utc)`）。
    """
    real_clock = clock or (lambda: datetime.now(timezone.utc))
    out = {}
    recorded: list[tuple] = []
    steps = (
        (TASK_ROLLUP_1H, lambda: rollup_hours(session, now=now, period_sec=period_sec)),
        (TASK_ROLLUP_1D, lambda: rollup_days(session, now=now, period_sec=period_sec)),
        (TASK_CLEANUP, lambda: cleanup(session, now=now)),
    )
    for name, step in steps:
        step_started = time.monotonic()
        started_at = real_clock()
        try:
            result = step()
            ok = True
        except Exception as exc:                   # noqa: BLE001
            # 步骤抛 DB 异常后 session 会进入需回滚状态：不回滚，后面两步、
            # 三行 task_runs 与父任务的 commit 会一起失效（§30.27）。
            # 回滚会丢掉本班前面已 flush 的行，所以按原值重放成功步骤的记录。
            from sqlalchemy.exc import SQLAlchemyError
            if isinstance(exc, SQLAlchemyError):
                rollback = getattr(session, "rollback", None)
                if callable(rollback):
                    rollback()
                    for row in recorded:
                        _record_task_run(session, *row)
            result = {"task": name, "error": f"{type(exc).__name__}: {exc}"[:300]}
            ok = False
        finished_at = real_clock()
        # **`duration_sec` 进 `message`**：库里那两列是时刻，读侧要自己减；
        # 容量脚本与界面都直接吃这个数（同 `collect_switch` 的 `phase_sec` 口径）。
        result = dict(result)
        result["duration_sec"] = round(time.monotonic() - step_started, 3)
        _record_task_run(session, name, started_at, finished_at, ok, result)
        recorded.append((name, started_at, finished_at, ok, result))
        out[name] = result
    return out
