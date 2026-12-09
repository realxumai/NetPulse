"""设备状态看板的读侧（V7 §26.3、§26.5、§26.7）。

## 三条读侧铁律

1. **派生值只在读时算，不落库**（§26.3）：轮询停摆 / 人工停采 / 未配置 / 采样过期
   四个派生态按优先级链在 这里算出，库里只有观测事实。
2. **覆盖率按请求窗口算，不按已有的行算**（§26.5）：分母是 `窗口秒数 / P`，
   上限截到 1。缺桶会让它偏低——保守方向，安全。
3. **覆盖率 < 50% 或样本 < 5 不给百分比**（D15）：`displayable=False` 由服务端算好，
   前端只负责照着显示「样本不足」，**前端不做可用性算术**（§26.7）。

「可达」的口径见 §26.5：`可达 = up_samples + snmp_down_samples`（ICMP 通 SNMP 不通
的设备在转发流量，算可用）。`up_samples` 列名容易骗人，别按字面用。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from netpulse import db
from netpulse.collect_health import freshness
from netpulse.status_probe import load_every_rounds, load_poll_enabled
from netpulse.models import (
    BlockRecord,
    DetectionEvent,
    Switch,
    SwitchPort,
    SwitchStatusHistoryModel,
    SwitchStatusModel,
    TaskRun,
)

#: 页面与接口的总开关（§26.8）。**关掉返回 404，不是空数组**——
#: 空数组会被读成「全网没有交换机」。
ENV_ENABLED = "STATUS_DASHBOARD_ENABLED"

STATE_LABELS = {
    "online": "在线",
    "snmp_down": "SNMP 不可达",
    "unreachable": "网络不可达",
    "unconfigured": "未配置采集凭证",
    "stale": "采样过期",
    "paused": "人工停采",
    "never": "未采样",
}

#: 采样新鲜度（**与设备状态正交**，2026-11-04）。
#:
#: 为什么必须拆开：`display_state` 是**互斥**的派生链（停摆 > 停采 > 未配置 >
#: 采样过期 > 状态本身），`stale` 会把 `online` 整个盖掉。于是采集一旦跟不上
#: （2026-11-04 实测 74/77 台逾期、心跳 5~10 分钟前），整张表只剩「采样过期」，
#: 运维读不到「这台到底在不在线」——而这两件事的**成因和处置完全不同**：
#: 采样过期是采集侧的问题（`P`/`W`/写放大/排程），设备不可达是网络侧的问题。
#: **拆开不等于允许拿旧数据当现在**：`freshness=stale` 时状态列必须同时标出
#: 「数据 N 分钟前」，横幅承担「整网不新鲜」，每行承担「设备侧最后一次结论」。
FRESH_LABELS = {
    "fresh": "新鲜",
    "stale": "采样过期",
    "never": "从未采样",
}

#: 可用性窗口。24h / 7d 用 1h 桶，180d 用 1d 桶（§26.7 的列）。
WINDOWS = (
    ("24h", timedelta(hours=24), "1h"),
    ("7d", timedelta(days=7), "1d"),
    ("180d", timedelta(days=180), "1d"),
)

#: D15 的显示门槛。覆盖率或样本任一不达标就不显示百分比。
MIN_COVERAGE = 0.5
MIN_SAMPLES = 5

#: 抖动角标：最近 30 分钟翻转 ≥ 3 次（§26.3）。
FLAP_WINDOW = timedelta(minutes=30)
FLAP_THRESHOLD = 3

#: 排程侧判「轮子没在转」的宽限期（§26.8 的 C）。
#: **它盖的是「派发器那一跳被排在队列里」而不是「设备慢」**：`collect_dispatch` 与
#: `poll_switch` 同一个队列，10 个 prefork 槽全忙时那一跳就得等，`due` 会短暂过期；
#: 180 秒既能盖住这个，又仍**远快于** `2 × 间隔`（本机 ~1260 秒）。
#: **★ 原来那句「必须大于一次 `status_maintenance` 占住 worker 的时长（实测 103.8 秒）」已失效**
#: （2026-11-04，容量第 2 步）：维护班车现在跑在自己的 `maintenance` 队列与单槽 worker 上，
#: 不再占采集槽。**值仍然留 180**——上面那条「派发器排在 poll_switch 后面」的理由与它无关，
#: 而把它调小需要一次新的实测，不值得顺手改。
SCHEDULE_STALL_GRACE_SEC = 180

#: 连续多少跳补种失败才报「seed_failed」（2026-11-05 B1-3 / H-16）。
#: 3 跳 × 10 秒 = 30 秒，比一次 DM8 连接超时短不了多少，不会把一次抖动误报成停摆；
#: 又不至于像原来那样永远静默。计数键在 Redis 里带 1 小时 TTL，补种成功即清零。
SEED_FAIL_STALL_THRESHOLD = 3


def schedule_stall_decision(due_in_sec, inflight, grace_sec: int):
    """排程侧的停摆判定，**抽成纯函数才测得到**（同 `enforce_dispatch_decision()` 那次）。

    | 返回 | 条件 |
    |---|---|
    | `None` | 读不到（`due_in_sec` 或 `inflight` 为 `None`）——**「不知道」不许画成「停摆」** |
    | `True` | `due` 已过期超过 `grace_sec` 且**没有轮在跑**（`inflight` 不在） |
    | `False` | 其余一切：还没到点、有轮在跑、过期但未超宽限 |

    `inflight` 优先于过期：一轮正在跑时 `due` 必然在过去（它是「下一轮的起始时刻」），
    这时说「停摆」等于把「正在跑一轮长轮」误报成「轮子停了」——那正是本次要修的形状。
    """
    if due_in_sec is None or inflight is None:
        return None
    return bool(due_in_sec < -max(1, int(grace_sec)) and not inflight)


def _schedule_state() -> dict:
    """排程自己的三条事实（`due` / `inflight` / `urge`），**不碰数据库**。

    为什么要有这一条：时间判据（`age > 2×间隔`）与轮长纠缠在一起，长轮机器上
    检出要等两个间隔；而「轮子停没停」这件事排程本身就知道——`due` 早就过了、
    `inflight` 不在，就是**没有人在投轮**。两条是**互补不是替代**：
    排程侧看不出「轮子在跑但一台都没采到」（2026-10-30 那次 fd 泄漏），
    那一类由 `last_round`（`attempted>0 && success==0`）负责，界面上也**分两行**显示。

    **Redis 读不到时 `available=False`、`stalled=None`**——与 §2.4「读可降级、写必须拒绝」
    以及「人工停采不进异常事件」是同一条口径：不知道就写不知道。
    """
    from netpulse.collect_schedule import COLLECT_WATCHDOG_SEC, Scheduler
    from netpulse.host_lock import redis_client

    out = {"available": False, "due_in_sec": None, "inflight": None, "urge": None,
           "heartbeat_age_sec": None, "watchdog_sec": COLLECT_WATCHDOG_SEC,
           "grace_sec": SCHEDULE_STALL_GRACE_SEC, "stalled": None, "reason": None,
           "due_total": None, "overdue": None, "oldest_overdue_sec": None,
           "interval_sec": None, "cadence_sec": None, "interval_source": "unknown",
           # 2026-11-05 B1-3（H-16）：补种失败是「进程活着但零轮次」的独立判据。
           "seed_fail_count": 0}
    try:
        client = redis_client()
        if client is None:
            out["reason"] = "redis_unavailable"
            return out
        state = Scheduler(client).state()
    except Exception:  # noqa: BLE001 —— 排程状态是加分项，读不到就回「不知道」
        out["reason"] = "schedule_read_failed"
        return out
    out.update({
        "available": True,
        "due_in_sec": state.get("next_due_in_sec"),
        # 逐设备后 inflight 是一个数（在跑几台），界面按布尔用不破坏契约。
        "inflight": bool(state.get("inflight")),
        "urge": state.get("urge"),
        "heartbeat_age_sec": state.get("heartbeat_age_sec"),
        "watchdog_sec": state.get("watchdog_sec") or COLLECT_WATCHDOG_SEC,
        "due_total": state.get("due_total"),
        "overdue": state.get("overdue"),
        "oldest_overdue_sec": state.get("oldest_overdue_sec"),
        "seed_fail_count": state.get("seed_fail_count") or 0,
    })
    # **2026-11-05 B1-3（H-16）**：`seed_if_empty()` 异常原来只写 log.exception。
    # `due_total==0` 且补种失败时派发器每 10 秒重试、没有 task_runs 行、
    # `overdue=0` 让下面的判据给 `stalled=False` —— 进程活着、界面正常、零轮次。
    # 连续 3 跳且 due 仍为空时**显式报停摆**，不复用 `age is None` 的「不知道」语义。
    if (out["seed_fail_count"] or 0) >= SEED_FAIL_STALL_THRESHOLD and not (out["due_total"] or 0):
        out["stalled"] = True
        out["reason"] = "seed_failed"
        return out
    # **派发器心跳是第一判据**（逐设备后没有"一轮"可以等）：心跳停 = 派发器死了；
    # 心跳在、但到期台数一直不降，才是"没人投递"。
    age = out["heartbeat_age_sec"]
    if age is None:
        out["stalled"] = None
        out["reason"] = "no_schedule_keys"
    elif age > 3 * float(out["watchdog_sec"]):
        out["stalled"] = True
        out["reason"] = "dispatcher_heartbeat_stale"
    elif (out["overdue"] or 0) > 0 and not out["inflight"] and (
            (out["oldest_overdue_sec"] or 0) > SCHEDULE_STALL_GRACE_SEC):
        out["stalled"] = True
        out["reason"] = "overdue_not_dispatched"
    else:
        out["stalled"] = False
    return out


def dashboard_enabled() -> bool:
    return os.environ.get(ENV_ENABLED, "1") != "0"


def _aware(moment: datetime) -> datetime:
    """库里读出的 TIMESTAMP 是 naive（UTC），HTTP 的 clock() 也是 naive UTC；
    测试可能传 aware。归一到 aware UTC 再做减法，**不猜时区**。"""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _naive(moment: datetime) -> datetime:
    """给**数据库绑定参数**用的形态：naive UTC。

    DM8 的 TIMESTAMP 列没有时区，读出来是 naive；aware 参数能不能被驱动
    正确换算没有实测依据——**等值比较恰好能对上**（P1 的桶查询全是 `==`），
    范围比较（`>=`）在 2026-10-29 实测会把 aware 参数比丢（samples 恒 0）。
    入库读出两头都按 naive 处理，只有给前端的时间戳才转 aware 加 Z。
    """
    moment = _aware(moment)
    return moment.replace(tzinfo=None)


def _iso(moment: datetime | None) -> str | None:
    return db.iso(moment)


#: 周期采集的 `task_runs.task_name`（与 `collect_worker` 写入的一致）。
ROUND_TASK_NAME = "collect_snmp"


def _last_round(session: Session) -> dict | None:
    """最近一轮采集的**结果形状**（§26.8 告警提示框用）。

    为什么单独算：`freshness()` 只看「距上次**成功**采集多久」，它分不清三件事——
    「beat 没投轮」「投了但一台都没采到」「采到了但凭证没配」。2026-10-30 那次
    fd 泄漏就是第三类和第二类的区别被抹平了：**轮子在跑、每轮 0.3 秒退出、77 台全失败**，
    `task_runs.status` 记的还是 `partial`。所以这里直接把最近一轮的 `counts` 与
    **第一条失败原因**取出来——那次要是有这一行，界面会直接写出 `[Errno 24] Too many open files`。

    **没有 `counts` 就返回 None**（`round_busy` / 开关关闭 这些形态不是「0 台成功」，
    把它们当 0 会报一次假故障）。
    """
    row = session.scalars(
        select(TaskRun).where(TaskRun.task_name == ROUND_TASK_NAME)
        .order_by(TaskRun.id.desc()).limit(1)).one_or_none()
    if row is None or not row.message:
        return None
    try:
        payload = json.loads(row.message)
    except (TypeError, ValueError):
        return None
    counts = payload.get("counts") or {}
    if not isinstance(counts, dict) or not counts:
        return None
    failed = payload.get("failed") or []
    first_error = None
    if isinstance(failed, list) and failed and isinstance(failed[0], dict):
        first_error = str(failed[0].get("detail") or failed[0].get("reason") or "")[:200]
    return {
        "started_at": _iso(row.started_at),
        "settled": bool(payload.get("settled")),
        "success": int(counts.get("success") or 0),
        "counts": {str(key): int(value or 0) for key, value in counts.items()},
        "attempted": sum(int(value or 0) for value in counts.values()),
        "first_error": first_error or None,
    }


def _open_block_records(session: Session) -> int:
    """未释放的阻断记录数（§5.6.2）。**这是「要人动一下」那一类**，
    与「采样过期」不同源：端口在设备上还关着，库里标着未释放。
    达梦布尔列必须写 `== False`，不能写 `.is_(False)`。"""
    return int(session.scalar(
        select(func.count()).select_from(BlockRecord).where(
            BlockRecord.released == False)) or 0)  # noqa: E712


def _availability_bucket(session: Session, switch_ids: list[int], *,
                         granularity: str, since: datetime) -> dict[int, dict]:
    rows = session.execute(
        select(
            SwitchStatusHistoryModel.switch_id,
            func.sum(SwitchStatusHistoryModel.samples),
            func.sum(SwitchStatusHistoryModel.up_samples),
            func.sum(SwitchStatusHistoryModel.snmp_down_samples),
        ).where(
            SwitchStatusHistoryModel.granularity == granularity,
            SwitchStatusHistoryModel.switch_id.in_(switch_ids),
            SwitchStatusHistoryModel.bucket_at >= since,
        ).group_by(SwitchStatusHistoryModel.switch_id)
    ).all()
    # `up` 是「可达」= 在线 + SNMP 不可达；`snmp_up` 是纯在线数（§26.5）。
    # 详情抽屉的「设备可用性 / 采集成功率」双条就差在这两个分子上。
    return {row[0]: {"samples": int(row[1] or 0),
                     "up": int(row[2] or 0) + int(row[3] or 0),
                     "snmp_up": int(row[2] or 0)}
            for row in rows}


def _flap_counts(session: Session, switch_ids: list[int], *, since: datetime) -> dict[int, int]:
    rows = session.execute(
        select(
            SwitchStatusHistoryModel.switch_id,
            func.sum(SwitchStatusHistoryModel.state_changes),
        ).where(
            SwitchStatusHistoryModel.granularity == "5m",
            SwitchStatusHistoryModel.switch_id.in_(switch_ids),
            SwitchStatusHistoryModel.bucket_at >= since,
        ).group_by(SwitchStatusHistoryModel.switch_id)
    ).all()
    return {row[0]: int(row[1] or 0) for row in rows}


def _window_payload(count: dict | None, *, window: timedelta,
                    cadence_sec: int) -> dict:
    """一个窗口的可用性。**服务端算好**，前端不做算术（§26.7）。

    `availability` 在样本不足时是 `None`——不是 1.0，也不是 0.0。

    **★ 分母是「实际节奏」不是配置的 `P`（2026-11-03）**：锚定排程之后一轮实际
    `max(P, 轮长)`，本机 `P=150` 而实测 24 小时跑了 251 轮（平均 344 秒一轮）。
    按 `window/P` 算应有轮次会得到 576，覆盖率 **43.6% < `MIN_COVERAGE=50%`**
    → 三列百分比在**正常运行时**整块不显示（读数见 `test/2026-11-03-schedule-stale-copy/`）。
    判据 ②「按请求窗口算、不按已有行算」**照旧成立**：分母仍然来自请求的窗口，
    只是除以实测节奏。取**中位节奏**而不是最长轮——取上界会把应有轮次算少、
    把覆盖率抬成恒 100%，而那正是判据 ② 要防的那一侧。
    """
    samples = int((count or {}).get("samples") or 0)
    up = int((count or {}).get("up") or 0)
    snmp_up = int((count or {}).get("snmp_up") or 0)
    expected = max(1, round(window.total_seconds() / max(1, cadence_sec)))
    coverage = min(1.0, samples / expected)
    displayable = samples >= MIN_SAMPLES and coverage >= MIN_COVERAGE
    return {
        "samples": samples,
        "up": up,
        # 采集成功率 = SNMP 读成功 / 样本。与「设备可用性」并排看：
        # 两条差得多说明 ICMP 通而 SNMP 不通，问题在监控这一路（§26.7）。
        "snmp_up": snmp_up,
        "coverage": round(coverage, 4),
        "availability": round(up / samples, 4) if displayable and samples else None,
        "collect_rate": round(snmp_up / samples, 4) if displayable and samples else None,
        "displayable": displayable,
    }


def list_status(session: Session, *, now: datetime, period_sec: int,
                include_inactive: bool = False) -> dict:
    """看板列表。**服务端算好派生状态与百分比再下发**（§26.7）。"""
    moment = _naive(now)
    query = select(Switch).where(Switch.vendor == "huawei")
    if not include_inactive:
        query = query.where(Switch.is_active == True)  # noqa: E712
    switches = list(session.scalars(query.order_by(Switch.id)))
    ids = [s.id for s in switches]
    statuses = {}
    if ids:
        for row in session.scalars(select(SwitchStatusModel).where(
                SwitchStatusModel.switch_id.in_(ids))):
            statuses[row.switch_id] = row
    ports = {}
    if ids:
        for row in session.execute(
                select(SwitchPort.switch_id,
                       func.count(),
                       func.sum(case((SwitchPort.admin_status == "up", 1), else_=0)))
                .where(SwitchPort.switch_id.in_(ids))
                .group_by(SwitchPort.switch_id)):
            ports[row[0]] = (int(row[1] or 0), int(row[2] or 0))
    stall = freshness(session, moment, period_sec=period_sec)
    stalled = bool(stall.get("stale"))
    schedule = _schedule_state()
    threshold = int(stall.get("threshold_sec") or 2 * max(1, period_sec))
    #: 覆盖率分母用的节奏：有实测就用中位节奏，读不到时退回 `P`（旧口径）。
    cadence = int(stall.get("cadence_sec") or period_sec)
    #: 负载超龄阈值（2026-12-09）：按当前节奏现算，**不写死 15 分钟**——
    #: 那个数对应 `LOAD_POLL_EVERY=10, P=90`，本机 `P=150` 时应为约 50 分钟。
    load_stale_after = max(1, 2 * max(1, int(load_every_rounds()))
                           * max(1, int(period_sec)))
    avail = {}
    flap = {}
    if ids:
        for label, window, granularity in WINDOWS:
            counts = _availability_bucket(session, ids, granularity=granularity,
                                          since=moment - window)
            avail[label] = {
                sid: _window_payload(counts.get(sid), window=window,
                                     cadence_sec=cadence)
                for sid in ids
            }
        flap = _flap_counts(session, ids, since=moment - FLAP_WINDOW)

    rows = []
    for switch in switches:
        status = statuses.get(switch.id)
        row = _row(switch, status, now=moment, threshold_sec=threshold,
                   stalled=stalled, availability={
                       label: avail[label].get(switch.id) for label, _, _ in WINDOWS
                   },
                   flapping=flap.get(switch.id, 0) >= FLAP_THRESHOLD,
                   load_stale_after_sec=load_stale_after)
        counts = ports.get(switch.id)
        row["ports_total"] = int(counts[0] or 0) if counts else 0
        row["ports_up"] = int(counts[1] or 0) if counts else 0
        rows.append(row)

    summary = {
        "period_sec": period_sec,
        "stalled": stalled,
        "stall_age_sec": stall.get("age_sec"),
        "stall_threshold_sec": stall.get("threshold_sec"),
        # ★ 阈值的**来源**（2026-11-03）。只给一个 300/1260 的数没用——运维要能看出
        # 这个数是按 `P` 算的还是按实测轮长算的，读不到实测时更要显式标出来
        # （「回落必须可见」，同 2026-10-30 A6 那条）。
        "interval_sec": stall.get("interval_sec"),
        "interval_source": stall.get("interval_source"),
        "max_round_sec": stall.get("max_round_sec"),
        "cadence_sec": stall.get("cadence_sec"),
        "cadence_source": stall.get("cadence_source"),
        "median_round_sec": stall.get("median_round_sec"),
        "rounds_sampled": stall.get("rounds_sampled"),
        # ★ 排程侧（§26.8 的 C）。`stalled=None` 是「不知道」，界面上不许当假也不要当停摆。
        "schedule": schedule,
        "last_collect_at": stall.get("last_collect_at"),
        # ★ 告警提示框的两条硬事实（§26.8）。`last_round` 回答「这一轮到底采到没有」，
        #   `open_block_records` 回答「有没有端口还关着等人处理」——两者都不是派生态，
        #   库里就有，所以算好下发，**前端不做计数**。
        "last_round": _last_round(session),
        "open_block_records": _open_block_records(session),
        "icmp_enabled": None,       # 由调用方（有通道实例的一方）补
        # 负载两列的**新鲜度口径**（§26.6 / P4）：它不是每轮读的，页面上那两列
        # 代表多长时间由这三个数决定。2026-12-09 起 `switch_status` 有
        # `load_observed_at`，**撤销**“不给最后读数时间”的旧口径：设备不可达后
        # 负载永不重读，没有年龄就会把 159 小时前的值当成此刻。
        "load_enabled": load_poll_enabled(),
        "load_every_rounds": load_every_rounds(),
        "load_stale_after_sec": load_stale_after,
        # `counts` 是旧口径（按 `display_state` 混维累计），保留给旧前端。
        # 新界面用下面两组：**设备侧与采样侧分开数**，否则停摆时全都算进「采样过期」，
        # 「有几台真的不在线」这个数就消失了。
        "counts": {},
        "reach_counts": {},
        "fresh_counts": {},
        # 文案由服务端下发，前端不另抄一份（与 `state_label` 同一纪律）。
        "fresh_labels": dict(FRESH_LABELS),
    }
    for row in rows:
        summary["counts"][row["display_state"]] = \
            summary["counts"].get(row["display_state"], 0) + 1
        summary["reach_counts"][row["reach_state"]] = \
            summary["reach_counts"].get(row["reach_state"], 0) + 1
        summary["fresh_counts"][row["freshness"]] = \
            summary["fresh_counts"].get(row["freshness"], 0) + 1
    return {"summary": summary, "switches": rows}


def reach_of(status: "SwitchStatusModel | None", *, now: datetime,
             threshold_sec: int, paused: bool = False) -> tuple[str, str, int | None]:
    """状态样本 → `(reach, freshness, age_sec)`，**设备状态页与能力自检页共用**。

    为什么必须共用：能力自检页原来自个儿按 `switches.last_collect_time` 判「在线」，
    而那是**配置采集**的节奏（现场 77 台里 73 台超过一天才采一次），于是同一时刻
    状态页显示 76 台在线、能力页显示 4 台在线（2026-11-09 用户发现）。「在线」只有
    一个定义：状态探测最近一次答话的结果，外加这份样本有多旧。

    `reach` 回答「最后一次答话是什么状态」，**不受陈旧影响**；`freshness` 回答
    「这个结论有多旧」。两者不许互相覆盖——过期≠失联，界面必须能说「不知道」。
    """
    observed = _aware(status.observed_at) if status else None
    age_sec = None
    if observed is not None:
        age_sec = max(0, int((_naive(now) - _naive(observed)).total_seconds()))
    stale = bool(status is None or observed is None
                 or age_sec > max(1, int(threshold_sec)))
    if paused:
        reach = "paused"
    elif status is None:
        reach = "never"
    else:
        reach = status.state or "unknown"
    if observed is None:
        freshness = "never"
    elif stale:
        freshness = "stale"
    else:
        freshness = "fresh"
    return reach, freshness, age_sec


def load_state_of(status: "SwitchStatusModel | None", *, now: datetime,
                  stale_after_sec: int | None = None
                  ) -> tuple[datetime | None, int | None, bool | None]:
    """负载读数 → `(load_observed_at, load_age_sec, load_stale)`。

    `load_stale` 回答“这个负载值是否已经旧到不能当当前值看”，阈值由调用方按
    `2 × LOAD_POLL_EVERY × P` 现算传入（2026-12-09，V7 §26.6）。
    **时间戳为空时返回 `None`（从未读过），不是 `True`**——“从未读过”与“超龄”是两件事。
    """
    observed = getattr(status, "load_observed_at", None) if status else None
    observed = _aware(observed) if observed is not None else None
    age_sec = None
    if observed is not None:
        age_sec = max(0, int((_naive(now) - _naive(observed)).total_seconds()))
    stale = None
    if age_sec is not None and stale_after_sec is not None:
        stale = age_sec > max(1, int(stale_after_sec))
    return observed, age_sec, stale


def _row(switch: Switch, status: SwitchStatusModel | None, *, now: datetime,
         threshold_sec: int, stalled: bool, availability: dict,
         flapping: bool, load_stale_after_sec: int | None = None) -> dict:
    """一行的派生链（§26.3）：停摆 > 停采 > 未配置 > 采样过期 > 状态本身。

    **阈值由调用方传进来**（`freshness()` 算好的那一个），这里不再自己写 `2×P`：
    逐行过期与横幅必须同一条尺子，否则会出现「横幅说没停摆、77 行全标采样过期」
    这种界面自己跟自己吵架的形状（2026-11-03 实测就是这一形状，成因见
    `test/2026-11-03-schedule-stale-copy/NOTES.md`）。
    """
    paused = bool(switch.collect_paused)
    # ---- 两个正交维度（2026-11-04）----------------------------------------
    # `reach` / `freshness` 的判法抽在 `reach_of` 里，与能力自检页共用一套口径。
    reach, freshness, age_sec = reach_of(
        status, now=now, threshold_sec=threshold_sec, paused=paused)
    stale = freshness != "fresh"
    observed = _aware(status.observed_at) if status else None
    load_observed, load_age_sec, load_stale = load_state_of(
        status, now=now, stale_after_sec=load_stale_after_sec)
    if stalled:
        display = "stale"
    elif paused:
        display = "paused"
    elif status is None:
        display = "never"
    elif status.state == "unconfigured":
        display = "unconfigured"
    elif stale:
        display = "stale"
    else:
        display = status.state
    note = None
    # note 描述的是**设备侧**的事实，所以按 `reach` 判而不是按 `display`：
    # 按 display 判时，采样过期会把「ICMP 未启用」「本轮采集失败」一起吞掉，
    # 而那两条恰恰是过期时最该看到的线索。
    if reach == "unreachable" and status is not None and status.icmp_ok is None:
        note = "（ICMP 未启用，无法区分关机与断网）"
    if reach == "online" and status is not None and status.collect_ok is False:
        note = "本轮采集失败"
    paused_info = None
    if paused:
        paused_info = {
            "paused_at": _iso(switch.collect_paused_at),
            "note": switch.collect_paused_note,
        }
    return {
        "id": int(switch.id),
        "name": switch.name,
        "ip_address": switch.ip_address,
        "is_active": bool(switch.is_active),
        # CPU / 内存的采集开关是全局的（§26.8），页面上「未启用」与「未采到」靠它区分
        "load_enabled": load_poll_enabled(),
        "state": status.state if status else None,
        "observed_at": _iso(observed),
        "state_since": _iso(status.state_since) if status else None,
        "display_state": display,
        "state_label": STATE_LABELS.get(display, display),
        # ★ 两个正交维度（2026-11-04）。`display_state` 是为了兼容旧前端与既有
        # 筛选保留的**混维**派生值；新界面按 `reach_*` + `freshness` 分两列渲染，
        # **不许再用 `display_state` 画状态列**——那样「采样过期」会盖掉「在线」。
        "reach_state": reach,
        "reach_label": STATE_LABELS.get(reach, reach),
        "freshness": freshness,
        "freshness_label": FRESH_LABELS.get(freshness, freshness),
        #: 最后一次采样距现在多少秒（`None` = 从未采样）。**它才是「数据多旧」的那句话**，
        #: 前端拿它渲染「数据 9 分钟前」，不要在浏览器里自己算时间差（D15）。
        "age_sec": age_sec,
        "note": note,
        "icmp_ok": status.icmp_ok if status else None,
        "icmp_rtt_ms": status.icmp_rtt_ms if status else None,
        "snmp_ok": status.snmp_ok if status else None,
        "uptime_seconds": status.uptime_seconds if status else None,
        "cpu_percent": status.cpu_percent if status else None,
        "mem_percent": status.mem_percent if status else None,
        #: 负载读数的时效（2026-12-09）：设备不可达后负载不再重读，旧值必须带年龄，
        #: 否则 159 小时前的 CPU 会被读成“此刻”。`load_stale=None` = 从未读过。
        "load_observed_at": _iso(load_observed),
        "load_age_sec": load_age_sec,
        "load_stale": load_stale,
        "collect_ok": status.collect_ok if status else None,
        "last_error": status.last_error if status else None,
        "round_no": status.round_no if status else None,
        "availability": availability,
        "flapping": flapping,
        "paused": paused,
        "paused_info": paused_info,
    }


def switch_detail(session: Session, switch_id: int, *, now: datetime,
                  period_sec: int) -> dict | None:
    """详情：`switch_status` 全字段 + 停采信息 + 可用性 + 最近事件（§26.7）。

    「最近 20 条 last_error 变化」没有存储来源（错误史不落任何表），这里的
    「最近事件」取该台的 `detection_events`（collect_stale / block.* 等），
    与 §26.7「复用现成接口，不新建」一致。
    """
    switch = session.get(Switch, switch_id)
    if switch is None:
        return None
    status = session.scalars(select(SwitchStatusModel).where(
        SwitchStatusModel.switch_id == switch_id)).one_or_none()
    stall = freshness(session, _naive(now), period_sec=period_sec)
    load_stale_after = max(1, 2 * max(1, int(load_every_rounds()))
                           * max(1, int(period_sec)))
    row = _row(switch, status, now=_naive(now),
               threshold_sec=int(stall.get("threshold_sec") or 2 * max(1, period_sec)),
               stalled=bool(stall.get("stale")), availability={}, flapping=False,
               load_stale_after_sec=load_stale_after)
    row["load_stale_after_sec"] = load_stale_after
    # 抽屉里也要能看出「这一行是按哪把尺子判过期的」——列表与详情两处用同一个来源，
    # 否则同一时刻两处对不上，就又变成「界面自己跟自己吵架」。
    row["stall_threshold_sec"] = stall.get("threshold_sec")
    # 停摆是**全局**事实，详情抽屉要能按同一条规则去饱和（§26.3 的 D16）。
    row["stalled"] = bool(stall.get("stale"))
    row["interval_sec"] = stall.get("interval_sec")
    row["interval_source"] = stall.get("interval_source")
    row["cadence_sec"] = stall.get("cadence_sec")
    counts = session.execute(
        select(func.count(),
               func.sum(case((SwitchPort.admin_status == "up", 1), else_=0)))
        .where(SwitchPort.switch_id == switch_id)).one()
    row["ports_total"] = int(counts[0] or 0)
    row["ports_up"] = int(counts[1] or 0)
    events = list(session.execute(
        select(DetectionEvent.event_type, DetectionEvent.severity,
               DetectionEvent.detail, DetectionEvent.created_at)
        .where(DetectionEvent.switch_id == switch_id)
        .order_by(DetectionEvent.created_at.desc(), DetectionEvent.id.desc())
        .limit(20)).all())
    row["recent_events"] = [
        {"event_type": item[0], "severity": item[1], "detail": item[2],
         "created_at": _iso(item[3])}
        for item in events
    ]
    return row


def series(session: Session, switch_id: int, *, granularity: str,
           from_at: datetime, to: datetime) -> list[dict]:
    """曲线桶数组。granularity 只收 `5m|1h|1d`，越界直接 ValueError。"""
    if granularity not in ("5m", "1h", "1d"):
        raise ValueError("granularity")
    from_at, to = _naive(from_at), _naive(to)
    rows = list(session.execute(
        select(
            SwitchStatusHistoryModel.bucket_at,
            SwitchStatusHistoryModel.samples,
            SwitchStatusHistoryModel.up_samples,
            SwitchStatusHistoryModel.snmp_down_samples,
            SwitchStatusHistoryModel.unreachable_samples,
            SwitchStatusHistoryModel.state_changes,
            SwitchStatusHistoryModel.rtt_sum_ms,
            SwitchStatusHistoryModel.rtt_samples,
            SwitchStatusHistoryModel.cpu_sum,
            SwitchStatusHistoryModel.cpu_samples,
            SwitchStatusHistoryModel.mem_sum,
            SwitchStatusHistoryModel.mem_samples,
        ).where(
            SwitchStatusHistoryModel.switch_id == switch_id,
            SwitchStatusHistoryModel.granularity == granularity,
            SwitchStatusHistoryModel.bucket_at >= from_at,
            SwitchStatusHistoryModel.bucket_at <= to,
        ).order_by(SwitchStatusHistoryModel.bucket_at)))
    out = []
    for item in rows:
        (bucket_at, samples, up, snmp_down, unreachable, changes,
         rtt_sum, rtt_n, cpu_sum, cpu_n, mem_sum, mem_n) = item
        out.append({
            "bucket_at": _iso(bucket_at),
            "samples": int(samples or 0),
            "up": int(up or 0) + int(snmp_down or 0),
            "online": int(up or 0),
            "snmp_down": int(snmp_down or 0),
            "unreachable": int(unreachable or 0),
            "state_changes": int(changes or 0),
            # 「可达」= up + snmp_down（§26.5）；avg 只在分母存在时给
            "avg_rtt_ms": round(int(rtt_sum or 0) / rtt_n, 1) if rtt_n else None,
            "cpu": round(int(cpu_sum or 0) / cpu_n, 1) if cpu_n else None,
            "mem": round(int(mem_sum or 0) / mem_n, 1) if mem_n else None,
        })
    return out


def unreachable_hour_histogram(session: Session, switch_id: int, *,
                               offset_min: int = 0) -> dict:
    """不可达时段按「一天的 24 个小时」聚合（§26.7 详情抽屉第 3 项）。

    区分「排班关机」与「随机掉线」的唯一判据。`unreachable_samples` 是
    桶内的计数，不除以桶数——看的是分布形状，不是百分比。

    **窗口不是 180 天，而是 1h 桶实际留着多久（30 天，§26.6）**：钟点只能从小时
    粒度的桶里读，1d 桶聚不出「几点」。起止一并回给界面，标签跟着数据走——
    写死「180 天」等于把 30 天的样本说成半年的规律。

    **`offset_min` 是浏览器与 UTC 的分钟差（东八区 +480），桶必须按运维自己的钟点
    聚合**：`bucket_at` 存的是 UTC，直接取 `.hour` 会把「晚 8 点关机」画进「中午
    12 点」那一格——而这张图唯一的用途就是看钟点规律，轴一错整张图就是错的结论。
    缺省 0（按 UTC）只服务于不看时区的调用方，界面必须显式传。
    """
    counts = [0] * 24
    rows = session.execute(
        select(SwitchStatusHistoryModel.bucket_at,
               SwitchStatusHistoryModel.unreachable_samples)
        .where(
            SwitchStatusHistoryModel.switch_id == switch_id,
            SwitchStatusHistoryModel.granularity == "1h",
            SwitchStatusHistoryModel.unreachable_samples > 0,
        )).all()
    moments = [_aware(row[0]) for row in rows]
    for bucket_at, unreachable in rows:
        local = _aware(bucket_at) + timedelta(minutes=int(offset_min))
        counts[local.hour % 24] += int(unreachable or 0)
    if not moments:
        return {"counts": counts, "from_at": None, "to_at": None,
                "days": 0, "buckets": 0, "offset_min": int(offset_min)}
    first, last = min(moments), max(moments)
    span_days = (last - first).days + 1
    return {"counts": counts, "from_at": _iso(first), "to_at": _iso(last),
            "days": span_days, "buckets": len(rows),
            "offset_min": int(offset_min)}
