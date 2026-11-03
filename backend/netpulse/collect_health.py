"""采集健康度。只看上次成功时间是否超过 2 × P。从未采集过的不算过期。

本模块是「周期 `P` 与新鲜度」的家，所以**轮次锁的租约口径也放这里**（`round_lease_sec`）：
它读的是 `task_runs` 的实测轮长，而 `host_lock.py` 不该知道 `task_runs` 的存在。
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta

from sqlalchemy import select

from netpulse.models import DetectionEvent, Switch

DEFAULT_PERIOD_SEC = 60

# 轮次锁租约的下界与上界（2026-11-02，V7 §5.6 ①）。
LEASE_MIN_SEC = 180          # 与旧写法 `max(180, 2×P)` 的常数一致
LEASE_CAP_SEC = 1800         # 30 分钟硬上限：残锁的代价由它封顶（见 §11.1）
LEASE_WINDOW_ROUNDS = 40     # 与诊断窗口一致


def is_collect_stale(last_collect_time, now: datetime, period_sec: int = DEFAULT_PERIOD_SEC) -> bool:
    if last_collect_time is None or period_sec <= 0:
        return False
    moment = now
    if last_collect_time.tzinfo is None and moment.tzinfo is not None:
        moment = moment.replace(tzinfo=None)
    elif last_collect_time.tzinfo is not None and moment.tzinfo is None:
        moment = moment.replace(tzinfo=last_collect_time.tzinfo)
    return moment - last_collect_time > timedelta(seconds=2 * period_sec)


def freshness(session, now: datetime, period_sec: int = DEFAULT_PERIOD_SEC,
              params_source: str | None = None) -> dict:
    """页面横幅用的采集新鲜度。**只读**：不连设备、不改库。

    为什么会有一条「静默失效」缺口：`stale_collect_events` 只在**跑采集的时候**
    判过期，所以采集一旦停摆，它自己永远不会被触发——库里最后一条 `collect_stale`
    就停在停摆前那一轮（2026-10-27 实测：采集停了 18 小时，页面上没有任何迹象）。
    横幅换了个方向问同一个问题：**距离上一次成功采集过了多久**，与有没有人在跑无关。

    `last_collect_at` 取所有在册设备的 `max(last_collect_time)`：那是设备真的被
    采到的标记。全部为空时 `never_collected=True`，此时不算过期（首次部署不该报警）。

    `params_source` 透传 `P` 的来源（`stored` / `default_fallback`）。**阈值是
    `2 × P` 算出来的**，`P` 若是回落值，横幅上的「阈值 180 秒」就是一个没人确认过的
    数——不标出来，运维没法判断该改 `P` 还是该查采集。

    `is_active` 用 `== True` 而不是 `is_(True)`：达梦的 `DMBoolean` 只重写了
    `bind_processor`，`is_(True)` 会生成 `= true` 而报 `[CODE:-2007]`（AGENTS.md）。
    """
    rows = session.execute(
        select(Switch.name, Switch.last_collect_time).where(Switch.is_active == True)  # noqa: E712
    ).all()
    stamps = [last for _, last in rows if last is not None]
    last = max(stamps) if stamps else None

    stale_names = [
        name for name, stamp in rows
        if stamp is not None and is_collect_stale(stamp, now, period_sec)
    ]
    age_sec = None
    if last is not None:
        moment = now
        if last.tzinfo is None and moment.tzinfo is not None:
            moment = moment.replace(tzinfo=None)
        elif last.tzinfo is not None and moment.tzinfo is None:
            moment = moment.replace(tzinfo=last.tzinfo)
        age_sec = max(0, int((moment - last).total_seconds()))

    stale = bool(age_sec is not None and age_sec > 2 * max(1, period_sec))
    return {
        "period_sec": period_sec,
        "params_source": params_source,
        "threshold_sec": 2 * max(1, period_sec),
        "last_collect_at": last.strftime("%Y-%m-%dT%H:%M:%SZ") if last else None,
        "age_sec": age_sec,
        "stale": stale,
        "never_collected": last is None,
        "active_count": len(rows),
        "stale_count": len(stale_names),
        "stale_switches": stale_names[:8],
    }


def stale_collect_events(session, switch_ids: list[int], now: datetime,
                         period_sec: int = DEFAULT_PERIOD_SEC) -> list[dict]:
    """在刷新 `last_collect_time` 之前调用。本轮成功的那台也会在刷新前被看到。

    **每台每小时最多一条**（V7 §26.4）：去重键 `(switch_id, hour)`。旧的写法
    「每轮每台一条」在 20 台规模上一夜能造上万行，`detection_events` 灌满之后
    真正的检测事件就被埋掉了。去重查的是**本小时内已写下的行**，不另存状态——
    多一列/一张表就多一处会和事实走散的地方。
    """
    if session is None or not switch_ids:
        return []
    rows = session.execute(
        select(Switch.id, Switch.last_collect_time).where(Switch.id.in_(switch_ids))
    ).all()
    hour_start = now.replace(minute=0, second=0, microsecond=0)
    already = set(session.scalars(
        select(DetectionEvent.switch_id).where(
            DetectionEvent.event_type == "collect_stale",
            DetectionEvent.switch_id.in_(switch_ids),
            DetectionEvent.created_at >= hour_start,
        )).all())
    events = []
    for switch_id, last in rows:
        if switch_id in already:
            continue
        if not is_collect_stale(last, now, period_sec):
            continue
        events.append({
            "event_type": "collect_stale",
            "switch_id": switch_id,
            "severity": "warning",
            "detail": f"last_collect_time 超过 2×P（P={period_sec}s）",
        })
    return events


def round_lease_sec(period_sec: int, *, session=None, engine=None,
                    window: int = LEASE_WINDOW_ROUNDS,
                    cap_sec: int = LEASE_CAP_SEC) -> int:
    """轮次锁的租约 = `max(180, 2×P, 近 window 个有效轮的最长轮长)`，夹在 `cap_sec` 以下。

    **为什么要改**（2026-11-02，V7 §5.6 ①）：原来两个入口各写一份
    `max(180, 2 * configured_period())`，`P=150` 时租约 300 秒，而实测轮长上界
    **517.9 秒**——轮次锁**没有续租**（per-host 锁有），租约一到 key 就消失，
    下一轮照样拿到锁，于是两轮真并行。同一批 40 个有效轮实测 **19 次重叠、
    最大 190.6 秒**，并行轮当场丢 39 台（`reason=not_ready`）。

    **上界现算、不写死 518**：那个数是这台开发机那批轮的观测值，换设备数、
    换旁路列档位、换墙钟口径都会变；写死等于把一次实测当永久结论。

    **有效轮的判据**（三条都必要）：
    ① `settled=true` 且 `duration_sec > 0`——没收齐的轮不算一轮；
    ② **覆盖在册目标的一半以上**（口径与 `collect_worker.dispatch_order` 逐字一致，
       两处不许分叉）——`task_runs` 里混着**单台探针轮**（P0-3 对账、手工复核某一台），
       而这里取的是 `max` 不是中位，**被污染的方向是「租约被顶到上限」**，
       一台慢探针轮就能把整条互斥拖成半小时；
    ③ `counts.failure` 不等于在册目标——全失败的轮（设备都在关机）耗时没有代表性。

    **兜底是硬要求**：读不到（首轮、库里没有、DB 出错）一律退回
    `max(180, 2×P)`，**绝不因为「算不出上界」把整轮挡住**——那等于新增一个故障面。
    `cap_sec` 只夹历史那一段，不夹 `2×P`：租约下界由配置决定，是运维拍的数。

    `session` / `engine` 二者给其一即可：**采集入口是先拿锁再开 Session**
    （`collect_shell.tick()`），需要先估租约的地方只有 `engine`（HTTP 侧催采与
    向导）。
    """
    base = max(LEASE_MIN_SEC, 2 * max(1, int(period_sec or 0)))
    try:
        size = max(1, min(int(window) * 4, 200))
    except (TypeError, ValueError):
        size = 200
    if session is None and engine is None:
        return base
    from netpulse.models import TaskRun
    from netpulse.task_runs import ROUND_TASK

    own_session = None
    try:
        if session is None:
            from sqlalchemy.orm import Session

            own_session = Session(engine)
            session = own_session
        from netpulse.collect_store import collect_targets

        targets = len(collect_targets(session))
        minimum = max(1, targets // 2)
        rows = session.scalars(
            select(TaskRun)
            .where(TaskRun.task_name == ROUND_TASK)
            .order_by(TaskRun.id.desc())
            .limit(size)
        ).all()
        observed = 0.0
        considered = 0
        for row in rows:
            try:
                message = json.loads(row.message or "{}")
            except ValueError:
                continue
            if not message.get("settled"):
                continue
            duration = message.get("duration_sec")
            if not isinstance(duration, (int, float)) or duration <= 0:
                continue
            if len(message.get("per_switch_sec") or {}) < minimum:
                continue
            counts = message.get("counts") or {}
            if targets and int(counts.get("failure") or 0) >= targets:
                continue
            observed = max(observed, float(duration))
            considered += 1
            if considered >= max(1, int(window)):
                break
    except Exception:  # noqa: BLE001 —— 读不出上界就用下界，**不阻塞这一轮**
        return base
    finally:
        if own_session is not None:
            own_session.close()
    if observed <= 0:
        return base
    # `ceil` 就够，**不额外加安全余量**：「未来的轮比历史最长轮还长」这件事由 C3 的
    # 续租兜（租约每 10 秒被延长一次），不需要租约自己猜得偏大。
    # 反过来，多留余量会把残锁时间线性拉长——那是这条改动唯一的代价。
    return max(base, min(math.ceil(observed), int(cap_sec)))

