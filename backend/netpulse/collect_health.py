"""采集健康度。停摆阈值 = `2 × 有效间隔`，有效间隔 = `max(P, 实测轮长)`。

本模块是「周期 `P`、实测间隔与新鲜度」的家，所以**轮次锁的租约口径也放这里**
（`round_lease_sec`）：它读的是 `task_runs` 的实测轮长，而 `host_lock.py` 不该知道
`task_runs` 的存在。

**为什么阈值不再直接写 `2×P`（2026-11-03，V7 §2.5.2 / §26）**：排程改成锚定以后
一轮的间隔是 `max(P, 轮长)`，本机 `P=150` 而实测轮长 234~630 秒，**阈值比一轮本身还短**；
又因为 `switches.last_collect_time` 写的是**轮次起始**时刻（`collect_worker.persist_round(now=moment)`），
`age` 的谷底不是 0 而是一个间隔。两者相加的结果是「正常运行时常红」：横幅 100% 亮、
77/77 行降成「采样过期」、`collect_stale` 每小时 77 条、Webhook 每小时推一条假停摆
（读数见 `test/2026-11-03-schedule-stale-copy/`）。常亮的告警等于没有告警，
而 §26 判据 ③ 的「停摆时全部降为采样过期」被长期占用，运维就分不清「这次是真停了」。
**判据本身不变（还是「比一个完整周期还久没有成功」），变的是那个周期的来源**：
从配置里的 `P` 改成实测间隔，`P` 仍是下界。
"""

from __future__ import annotations

import json
import math
import statistics
import threading
import time as _time
from datetime import datetime, timedelta

from sqlalchemy import select

from netpulse import db
from netpulse.models import DetectionEvent, Switch
from netpulse.stores import DEFAULT_COLLECT_PERIOD_SEC

# 与 `stores.configured_period()` 的回落值同源（P=90，V7 §2.5.2）。
# 原来这里另写一份 60，任何漏传 period_sec 的新调用方都会按错的周期算停摆阈值。
DEFAULT_PERIOD_SEC = DEFAULT_COLLECT_PERIOD_SEC

# 轮次锁租约的下界与上界（2026-11-02，V7 §5.6 ①）。
LEASE_MIN_SEC = 180          # 与旧写法 `max(180, 2×P)` 的常数一致
LEASE_CAP_SEC = 1800         # 30 分钟硬上限：残锁的代价由它封顶（见 §11.1）
LEASE_WINDOW_ROUNDS = 40     # 与诊断窗口一致

#: 停摆阈值用的间隔上界（2026-11-03 人工拍板：**与轮次租约同一个数**）。
#: 夹上界只夹「实测轮长」那一段，**不夹 `P`**：`P` 是运维拍的数，
#: 悄悄削掉等于把阈值算得比一轮还短——那正是本次要修的病。
STALL_INTERVAL_CAP_SEC = 1800

#: 实测轮长的进程内缓存（**只缓存读到的轮长，不缓存算好的阈值**）。
#: 间隔最多每轮才变一次，而 `freshness()` 是每次读请求都调，
#: 一次要翻 `task_runs` 最近若干行的 JSON（77 台的 `per_switch_sec` 每行约 1 KB）。
#: 60 秒的滞后对「几个间隔才算停摆」的判据没有影响。
#: ★ **写路径不许用缓存**（`round_lease_sec` 与 `stale_collect_events` 显式 `use_cache=False`）：
#: 租约必须在拿锁那一刻现算，而事件一旦落库就改不了文案。
INTERVAL_CACHE_TTL_SEC = 60.0

_lengths_cache: tuple[float, list[float]] | None = None
_interval_cache_lock = threading.Lock()


def reset_interval_cache() -> None:
    """清掉实测轮长的缓存。测试与「人工确认过新的 `P`」之后用。"""
    global _lengths_cache
    with _interval_cache_lock:
        _lengths_cache = None


def collect_stale_threshold_sec(period_sec: int, interval_sec: int | None = None) -> int:
    """停摆阈值 = `2 × max(P, 有效间隔)`。**阈值只在这一处算**。

    `interval_sec` 不知道（读不到实测轮长）时退回 `2×P`——**与锚定排程之前的行为一致**，
    宁可退回旧尺子，也不许因为算不出间隔而停掉判定（同 `round_lease_sec` 的兜底纪律）。
    """
    interval = max(1, int(period_sec or 0), int(interval_sec or 0))
    return 2 * interval


def is_collect_stale(last_collect_time, now: datetime, period_sec: int = DEFAULT_PERIOD_SEC,
                     *, interval_sec: int | None = None,
                     threshold_sec: int | None = None) -> bool:
    """`last_collect_time` 是否已超停摆阈值。

    阈值有三个来源，优先级从高到低：显式 `threshold_sec`（调用方已经算过，**不要重复查库**）、
    `interval_sec`（实测间隔）、`period_sec`（退回 `2×P`）。
    """
    if last_collect_time is None or period_sec <= 0:
        return False
    if threshold_sec is None:
        threshold_sec = collect_stale_threshold_sec(period_sec, interval_sec)
    moment = now
    if last_collect_time.tzinfo is None and moment.tzinfo is not None:
        moment = moment.replace(tzinfo=None)
    elif last_collect_time.tzinfo is not None and moment.tzinfo is None:
        moment = moment.replace(tzinfo=last_collect_time.tzinfo)
    return moment - last_collect_time > timedelta(seconds=threshold_sec)


def interval_state(period_sec: int, *, session=None, engine=None,
                   window: int = LEASE_WINDOW_ROUNDS,
                   cap_sec: int = STALL_INTERVAL_CAP_SEC,
                   use_cache: bool = True) -> dict:
    """**现在一轮实际多久**。两个数、两种用途，不许混用：

    ```
    interval_sec = max(P, min(ceil(最长有效轮), cap))   # 停摆阈值用：保守上界
    cadence_sec  = max(P, min(ceil(中位有效轮), cap))   # 覆盖率分母用：典型节奏
    ```

    **为什么阈值用 `max` 而覆盖率用中位**：停摆是「别再报了」的方向，取上界才不会因为
    一轮偶发地长就误报；覆盖率是「应有多少样本」的方向，取上界会把应有轮次**算少**、
    于是覆盖率被抬高——§26 判据 ② 明确防的就是「覆盖率恒 100%」。
    同一批数字里取两个不同统计量，是因为这两条判据的**误报方向相反**。
    （统计量口径也不许混：中位是第 `n/2` 位，不是 nearest-rank 的 P95——AGENTS 记过一次差一个数量级。）

    返回值里的 `interval_source` / `cadence_source` 三态，**界面必须分得开**
    （「回落必须可见」是 2026-10-30 A6 立的规矩）：

    | 值 | 含义 | 界面该怎么写 |
    |---|---|---|
    | `measured` | 实测轮长 > `P`，由**轮长**决定 | 「阈值按实测一轮 X 秒算」 |
    | `period` | 有历史但轮长都短于 `P`，由 **`P`** 决定 | 「阈值按采集周期 P 算」 |
    | `fallback` | **读不到实测轮长**（没会话、首轮、库里没有、DB 抖） | 「按 2×P 判（读不到实测轮长）」 |

    有效轮的三条判据与 `round_lease_sec()` **共用同一段取数**（`_valid_round_lengths`），
    两处不许分叉——那里已经踩过一次：`task_runs` 里混着单台探针轮，
    不过滤「覆盖在册目标一半以上」就会让一台慢探针轮把整条判据顶到上限。
    """
    global _lengths_cache
    period = max(1, int(period_sec or 0))
    lengths: list[float] | None = None
    if use_cache:
        with _interval_cache_lock:
            if _lengths_cache is not None and _lengths_cache[0] > _time.monotonic():
                lengths = list(_lengths_cache[1])
    if lengths is None and (session is not None or engine is not None):
        own_session = None
        try:
            if session is None:
                from sqlalchemy.orm import Session

                own_session = Session(engine)
                session = own_session
            lengths = _valid_round_lengths(session, window=window)
        except Exception:  # noqa: BLE001 —— 读不到就用 `P`，**判定不能因此停摆**
            lengths = []
        finally:
            if own_session is not None:
                own_session.close()
        if lengths is not None and use_cache:
            with _interval_cache_lock:
                # **缓存里只存「读到的轮长」，不存算好的阈值**：
                # `period_sec` 与 `cap_sec` 是会变的入参，缓存整个 dict 会把
                # 一次调用用的 `P` 串给另一次调用（写这条时真测到：`P=3000` 拿到了
                # `P=150` 那次算出的 1800）。轮长与 `P` 无关，怎么算都由调用方现算。
                _lengths_cache = (_time.monotonic() + INTERVAL_CACHE_TTL_SEC, list(lengths))
    lengths = lengths or []

    def _bound(value: float | None) -> tuple[int, str]:
        if value is None:
            return period, "fallback"
        bounded = min(math.ceil(value), int(cap_sec))
        return (bounded, "measured") if bounded > period else (period, "period")

    interval_sec, interval_source = _bound(max(lengths) if lengths else None)
    cadence_sec, cadence_source = _bound(
        float(statistics.median(lengths)) if lengths else None)
    state = {
        "period_sec": period,
        "interval_sec": interval_sec,
        "interval_source": interval_source,
        "cadence_sec": cadence_sec,
        "cadence_source": cadence_source,
        "max_round_sec": max(lengths) if lengths else None,
        "median_round_sec": float(statistics.median(lengths)) if lengths else None,
        "rounds_sampled": len(lengths),
        "cap_sec": int(cap_sec),
    }
    return state


def freshness(session, now: datetime, period_sec: int = DEFAULT_PERIOD_SEC,
              params_source: str | None = None) -> dict:
    """页面横幅用的采集新鲜度。**只读**：不连设备、不改库。

    为什么会有一条「静默失效」缺口：`stale_collect_events` 只在**跑采集的时候**
    判过期，所以采集一旦停摆，它自己永远不会被触发——库里最后一条 `collect_stale`
    就停在停摆前那一轮（2026-10-27 实测：采集停了 18 小时，页面上没有任何迹象）。
    横幅换了个方向问同一个问题：**距离上一次成功采集过了多久**，与有没有人在跑无关。

    `last_collect_at` 取所有在册设备的 `max(last_collect_time)`：那是设备真的被
    采到的标记。全部为空时 `never_collected=True`，此时不算过期（首次部署不该报警）。
    **★ 但它写的是轮次起始时刻**（`persist_round(now=moment)`），所以 `age_sec` 的谷底
    不是一个间隔而不是 0——长轮机器上这一点必须写进文案，否则「距上次成功采集 9 分钟」
    会被读成「这台设备 9 分钟没数据」，而那 9 分钟里有 7 分钟本轮正在跑。

    `params_source` 透传 `P` 的来源（`stored` / `default_fallback`）。阈值现在是
    `2 × max(P, 实测间隔)`，所以**两个来源都要标**：`P` 没人确认过是一个问题，
    读不到实测间隔（`interval_source=fallback`）是另一个问题，混在一起运维就没法判断
    该改 `P`、该查采集、还是该查 `task_runs`。

    `is_active` 用 `== True` 而不是 `is_(True)`：达梦的布尔列必须写等值比较，
    `.is_(True)` 编译成 `IS 1` 而报 `[CODE:-2007]`（AGENTS.md）。
    """
    rows = session.execute(
        select(Switch.name, Switch.last_collect_time).where(Switch.is_active == True)  # noqa: E712
    ).all()
    stamps = [last for _, last in rows if last is not None]
    last = max(stamps) if stamps else None

    state = interval_state(period_sec, session=session)
    threshold = collect_stale_threshold_sec(state["period_sec"], state["interval_sec"])
    stale_names = [
        name for name, stamp in rows
        if stamp is not None and is_collect_stale(stamp, now, threshold_sec=threshold)
    ]
    age_sec = None
    if last is not None:
        moment = now
        if last.tzinfo is None and moment.tzinfo is not None:
            moment = moment.replace(tzinfo=None)
        elif last.tzinfo is not None and moment.tzinfo is None:
            moment = moment.replace(tzinfo=last.tzinfo)
        age_sec = max(0, int((moment - last).total_seconds()))

    stale = bool(age_sec is not None and age_sec > threshold)
    return {
        "period_sec": state["period_sec"],
        "params_source": params_source,
        "threshold_sec": threshold,
        # ★ 阈值的来源几件（前端把这三个数摆出来，运维才知道该找谁）。
        "interval_sec": state["interval_sec"],
        "interval_source": state["interval_source"],
        "max_round_sec": state["max_round_sec"],
        # 覆盖率分母用的**典型节奏**（中位，不是最长轮；两个统计量不许互填）。
        "cadence_sec": state["cadence_sec"],
        "cadence_source": state["cadence_source"],
        "median_round_sec": state["median_round_sec"],
        "rounds_sampled": state["rounds_sampled"],
        "cap_sec": state["cap_sec"],
        "last_collect_at": db.iso(last),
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

    阈值与横幅用**同一把尺子**（`2 × max(P, 实测间隔)`）。2026-11-03 之前是 `2×P=300`
    秒而实测一轮 435~630 秒，于是每小时给 77 台各写一条假「采集过期」（24 小时 1848 条）。
    **`detail` 里印的是真正用过的那两个数**：事件文案是「线上跑的是哪份判据」的唯一硬证据
    （§2756 那次 `P=60s` / `P=150s` 就是这么查出来的）。
    **★ 这里不走间隔缓存**：事件一旦落库就改不了文案，宁可每轮多查一次 `task_runs`，
    也不要让「界面显示的阈值」和「事件里印的阈值」差一个缓存周期。
    """
    if session is None or not switch_ids:
        return []
    rows = session.execute(
        select(Switch.id, Switch.last_collect_time).where(Switch.id.in_(switch_ids))
    ).all()
    state = interval_state(period_sec, session=session, use_cache=False)
    threshold = collect_stale_threshold_sec(state["period_sec"], state["interval_sec"])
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
        if not is_collect_stale(last, now, threshold_sec=threshold):
            continue
        events.append({
            "event_type": "collect_stale",
            "switch_id": switch_id,
            "severity": "warning",
            "detail": (f"last_collect_time 超过停摆阈值 {threshold}s"
                       f"（2 × 间隔 {state['interval_sec']}s，"
                       f"P={state['period_sec']}s，实测轮长="
                       f"{state['max_round_sec'] if state['max_round_sec'] is None else round(state['max_round_sec'])}s，"
                       f"来源={state['interval_source']}）"),
        })
    return events


#: 事件里印的连续失败轮数最多回溯多少行 `task_runs`。
#: 50 行 ≈ 2 小时（P=150 秒），够看清「刚坏」与「坏了两小时」；
#: 再大也只是把 576 写成 576，读数上不加信息，却要多扫表。
FAIL_STREAK_LOOKBACK = 50


def collect_failed_events(session, switch_id: int, *, terminal: str,
                          reason: str | None = None, detail: str | None = None,
                          now: datetime) -> list[dict]:
    """取数失败一条 `collect_failed`，**每台每小时最多一条**。

    **为什么需要它（2026-11-25）**：`collect_stale` 只说「很久没成功」，说不出
    「为什么没成功」。实际上失败的现场信息（`terminal` / `reason` / 异常原文）
    在 `poll_switch` 里是有的，只是被 `except` 吞进 `skipped` 之后
    **一路上没有任何出口**：不打日志、`_public()` 剥掉 terminal、`task_runs`
    也不存 reason。17 台设备连续 10+ 小时零成功采集，从告警页只能看到 stale。

    与 `stale_collect_events` **互补不替代**：stale 判「有多久没成功」（要等阈值），
    `collect_failed` 判「这一轮就是失败、原因是 X」（第一次失败即可见）。
    两者都用 `(switch_id, hour)` 去重，都查**本小时已写下的行**、不另存状态。

    `terminal` 为 `success` 或 `unconfigured` 时返回空：前者不是失败；后者是
    **配置问题不是采集失败**（`snmp_credential_gap` 在取数前就早返回，有独立的
    `unconfigured` 状态口径），混进这里会让「补凭证」和「查网络」两件事分不开。
    """
    if session is None or terminal in ("success", "unconfigured"):
        return []
    hour_start = now.replace(minute=0, second=0, microsecond=0)
    exists = session.scalars(
        select(DetectionEvent.id).where(
            DetectionEvent.event_type == "collect_failed",
            DetectionEvent.switch_id == switch_id,
            DetectionEvent.created_at >= hour_start,
        ).limit(1)).first()
    if exists is not None:
        return []
    # 连续失败轮数：只在**真要写这一条**的时候查一次（每小时每题一次），
    # 不给每轮失败再叠一次表扫描。当前这轮还没 `record_poll`，所以数出来是「此前」。
    streak = 0
    try:
        from netpulse.models import TaskRun
        from netpulse.task_runs import POLL_TASK

        recent = session.scalars(
            select(TaskRun.status).where(
                TaskRun.switch_id == switch_id,
                TaskRun.task_name == POLL_TASK,
            ).order_by(TaskRun.started_at.desc()).limit(FAIL_STREAK_LOOKBACK)).all()
        for status in recent:
            if status == "ok":
                break
            streak += 1
    except Exception:                                  # noqa: BLE001
        streak = 0          # 读不到就不印，不许因为它把事件本身丢了
    text = f"terminal={terminal} reason={reason or '-'}"
    if streak:
        text += f"，此前连续失败 {streak} 轮"
    if detail:
        text += f"：{detail[:200]}"
    return [{
        "event_type": "collect_failed",
        # **带 `switch_id`**：这是有位置的告警（来自具体一台设备），
        # 不进告警页的「未定位」档，也不该被 `located=1` 过滤掉。
        "switch_id": switch_id,
        "severity": "warning",
        "detail": text,
    }]


def _valid_round_lengths(session, *, window: int = LEASE_WINDOW_ROUNDS) -> list[float]:
    """近 `window` 个**有效轮**的轮长（秒），按写入顺序返回；一条都没有时返回空列表。

    这段取数是 `round_lease_sec()` 与 `interval_state()` **共用的一份**——两处各写一遍
    迟早分叉，而分叉的方向不可控（有效轮三判据见 `round_lease_sec` 的文档）。
    DB 出错**照抛**：调用方各自决定兜底（租约回 `max(180, 2×P)`、间隔回 `P`），
    这里吞掉就分不清「库里没有轮」与「库读不出来」。
    """
    from netpulse.models import TaskRun
    from netpulse.task_runs import POLL_TASK, ROUND_TASK

    try:
        size = max(1, min(int(window) * 4, 200))
    except (TypeError, ValueError):
        size = 200
    from netpulse.collect_store import collect_targets

    targets = len(collect_targets(session))
    minimum = max(1, targets // 2)
    rows = session.scalars(
        select(TaskRun)
        .where(TaskRun.task_name.in_([ROUND_TASK, POLL_TASK]))
        .order_by(TaskRun.id.desc())
        .limit(size)
    ).all()
    lengths: list[float] = []
    for row in rows:
        try:
            message = json.loads(row.message or "{}")
        except ValueError:
            continue
        if row.task_name == POLL_TASK:
            # 逐设备轮询（2026-11-03）：一次一台，**没有"覆盖一半在册设备"这个判据**。
            # 只取成功轮询的耗时；失败/丢弃不代表设备侧的常态。
            if message.get("terminal") != "success":
                continue
            duration = message.get("poll_length_sec")
        else:
            if not message.get("settled"):
                continue
            duration = message.get("duration_sec")
            if len(message.get("per_switch_sec") or {}) < minimum:
                continue
            counts = message.get("counts") or {}
            if targets and int(counts.get("failure") or 0) >= targets:
                continue
        if not isinstance(duration, (int, float)) or duration <= 0:
            continue
        lengths.append(float(duration))
        if len(lengths) >= max(1, int(window)):
            break
    return lengths


def _max_round_sec(session, *, window: int = LEASE_WINDOW_ROUNDS) -> float | None:
    lengths = _valid_round_lengths(session, window=window)
    return max(lengths) if lengths else None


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

    **★ 间隔缓存只给读路径用，这里不走**（2026-11-03）：租约必须在**拿锁那一刻**现算。
    `interval_state()` 那层缓存是给 HTTP 读请求省 `task_runs` 的，缓存一个偏小的旧值
    会让长轮把下一轮的锁顶穿——那正是 2026-11-02 修掉的东西，不能用一个新缓存换回来。

    **兜底是硬要求**：读不到（首轮、库里没有、DB 出错）一律退回
    `max(180, 2×P)`，**绝不因为「算不出上界」把整轮挡住**——那等于新增一个故障面。
    `cap_sec` 只夹历史那一段，不夹 `2×P`：租约下界由配置决定，是运维拍的数。

    `session` / `engine` 二者给其一即可：**采集入口是先拿锁再开 Session**
    （`collect_shell.tick()`），需要先估租约的地方只有 `engine`（HTTP 侧催采与
    向导）。
    """
    base = max(LEASE_MIN_SEC, 2 * max(1, int(period_sec or 0)))
    if session is None and engine is None:
        return base
    from sqlalchemy.orm import Session

    own_session = None
    try:
        if session is None:
            own_session = Session(engine)
            session = own_session
        observed = _max_round_sec(session, window=window)
    except Exception:  # noqa: BLE001 —— 读不出上界就用下界，**不阻塞这一轮**
        return base
    finally:
        if own_session is not None:
            own_session.close()
    if observed is None:
        return base
    # `ceil` 就够，**不额外加安全余量**：「未来的轮比历史最长轮还长」这件事由 C3 的
    # 续租兜（租约每 10 秒被延长一次），不需要租约自己猜得偏大。
    # 反过来，多留余量会把残锁时间线性拉长——那是这条改动唯一的代价。
    return max(base, min(math.ceil(observed), int(cap_sec)))



# ---- 逐设备轮询（2026-11-03）------------------------------------------------
#
# 每台一把 per-host 锁，租约必须覆盖"这一台最慢的一次轮询"。用该台自己的历史
# （`task_runs` 的 `collect_switch` 行）现算，**不拿全机群的最长轮长**——
# 一台慢台的历史不该把其他台的锁租约一起拉长。

DEVICE_LEASE_FLOOR_SEC = 300
DEVICE_LEASE_CAP_SEC = 1800
DEVICE_LEASE_WINDOW = 20


def device_poll_seconds(switch_id: int, *, session=None, engine=None,
                        window: int = DEVICE_LEASE_WINDOW) -> list[float]:
    """该台最近 `window` 次轮询的耗时（秒）。读不到返回 `[]`。"""
    import json

    from sqlalchemy import select

    from netpulse.models import TaskRun

    own = session is None
    if own and engine is not None:
        from sqlalchemy.orm import Session as OrmSession

        session = OrmSession(bind=engine)
    if session is None:
        return []
    try:
        rows = session.scalars(
            select(TaskRun)
            .where(TaskRun.task_name == "collect_switch",
                   TaskRun.switch_id == int(switch_id))
            .order_by(TaskRun.id.desc()).limit(max(1, int(window)))).all()
        out = []
        for row in rows:
            try:
                seconds = (json.loads(row.message or "{}") or {}).get("poll_length_sec")
            except ValueError:
                continue
            if isinstance(seconds, (int, float)) and seconds > 0:
                out.append(float(seconds))
        return out
    except Exception:  # noqa: BLE001 —— 读不到就退回下界，绝不挡这一台
        return []
    finally:
        if own and engine is not None:
            session.close()


def device_lease_sec(switch_id: int, *, session=None, engine=None,
                     period_sec: int = 0,
                     floor_sec: int = DEVICE_LEASE_FLOOR_SEC,
                     cap_sec: int = DEVICE_LEASE_CAP_SEC) -> int:
    """这一台 per-host 锁的租约 = `min(cap, max(300, 2×P, 2×该台最长轮询))`。"""
    base = max(int(floor_sec), 2 * max(1, int(period_sec or 0)))
    lengths = device_poll_seconds(switch_id, session=session, engine=engine)
    if lengths:
        base = max(base, int(2 * max(lengths)) + 1)
    return int(min(cap_sec, base))
