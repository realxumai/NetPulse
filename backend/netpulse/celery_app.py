"""Celery。三个队列：`collect` / `enforce` / `maintenance`（2026-11-04 起）。
应用不改副本数，也不挂 Docker socket。"""

import os

from celery import Celery
from celery.signals import worker_process_init

from netpulse.logsetup import install_utc_time

broker = os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
app = Celery("netpulse", broker=broker)

# 日志时间统一 UTC（T6，2026-11-05）。**必须在 import 期做**：celery 的 formatter
# 是 `Logging.setup()` 在 worker / beat 启动时新建的，类属性先设好才继承得到；
# prefork 子进程再从这个进程 fork 出去。
# **不要改成连 `setup_logging` 信号**——celery 见到任何接收者就跳过自己整套配置。
install_utc_time()


@worker_process_init.connect
def _reset_inherited_clients(**_kwargs):
    """prefork 子进程启动时丢掉从父进程继承的 Redis 连接（2026-11-04）。

    **换 prefork 就必须补这一条**。`redis_client()` 按 URL 缓存客户端
    （2026-11-02 的 fd 泄漏修复），fork 之后每个子进程都继承了父进程那一批
    socket——10 个子进程往同一个连接上写，Redis 协议直接错乱，症状是偶发的
    `ResponseError` / 半条响应，**只在并发起来之后才出现**，最难查的那一类。

    线程池模式（改 prefork 之前）没有这个问题：所有线程共享一个进程，
    本来就用同一个客户端。所以这不是新缺陷，是换并发模型带来的新前置条件。
    """
    from netpulse.host_lock import reset_clients

    reset_clients()

app.conf.task_routes = {
    "netpulse.collect_dispatch": {"queue": "collect"},
    "netpulse.poll_switch": {"queue": "collect"},
    # 阻断单独一个队列：采集轮不能因为等 SSH 而被拖住，反过来也一样。
    "netpulse.enforce_round": {"queue": "enforce"},
    # **状态看板维护单独一个队列（2026-11-04，容量第 2 步，V7 §2.5.2 / §26.6）**。
    # 原注释写的是「低频轻任务，不值得为它单开一个 worker」——**那句是错的**：
    # 按 celery 自报的 `succeeded in`，prefork 落地之后（14:54 起）16 次整班全在
    # **55.8~150.6 秒**（`test/2026-11-04-next-steps-plan/baseline.md`），而库里四行
    # `task_runs` 的耗时恒为 0，所以当时从库里读不出来。它也不是轻活：
    # `rollup_hours` 一次拉 7 天内全部 `5m` 行（**实测 38,970 行**，2026-11-04；
    # §26.6 那个 15.5 万是「全天在线」的设计上界，不是当前行数）+ 逐桶 `_bucket_row()`
    # `_bucket_row()` SELECT**。跑在 `collect` 队列上它就和 `poll_switch` 抢同一批
    # 10 个 prefork 槽：每 600 秒有一班把槽占住 1~2 分钟，而派发器的
    # `room = W − inflight` **只数 `poll` 的 claim**、根本看不见它，
    # 于是「按容量派发」算出来的余量里凭空多出一个占用者。
    # 现在它自己一个 `--concurrency=1` 的 worker，采集槽位不再被占。
    "netpulse.status_maintenance": {"queue": "maintenance"},
    # 配置下发单独一个队列（B3，V7 §21.6.5）。**不要放进 enforce**：
    # `ops` 任务不得调用阻断，阻断任务也不得调用它（§21.6.7）。
    "netpulse.trap_target_apply": {"queue": "ops"},
}
app.conf.beat_schedule = {}


def beat_schedule() -> dict:
    """登记 beat 任务。

    **滚动与清理不受采集开关约束**（§26.2、§26.6）：纯 SQL 任务、不联网，
    采集停摆时照样要跑——停摆期间的缺口正要靠它显式补成 `samples=0`，
    覆盖率才能诚实地降下去。**周期采集只在 `SNMP_COLLECT_ENABLED=1` 时登记**。

    **★ 采集的节拍不再是 `P`（2026-11-03，锚定排程）**：beat 每
    `COLLECT_WATCHDOG_SEC`（10 秒）投一次 `collect_dispatch` 当**派发器**，
    真正的「下一轮什么时候跑」由 Redis 的 `due` 键决定（`collect_schedule.py`），
    结算后按 `起始 + max(P, 轮长)` 排下一轮。

    这样换来三件事：① 轮长 > `P` 时不再被钉在 `2×P`（11-03 实测 300 秒、
    利用率 75%）；② worker 崩了看门狗下一跳自动重启循环，**不用自链式
    `apply_async`**（链会在「结算完成、还没入队」之间断掉、永久停摆）；
    ③ **改 `P` 不用重启 beat**——每轮结算时重读 `configured_period()`。
    `SNMP_COLLECT_ENABLED` 仍是 import 时读，**开关切换仍要重启 beat**，
    `P` 不需要，别把两件事混成一句。

    导入本模块不连库。任务真正执行时才在开关打开的情况下建会话。
    """
    from netpulse.collect_schedule import COLLECT_WATCHDOG_SEC
    from netpulse.collect_shell import snmp_enabled

    schedules = {
        # 1h 滚动每 10 分钟（§26.6）；1d 滚动、清理与告警摘要（§27.2）搭同一班车。
        # **`options.queue` 必须与上面的 `task_routes` 同值**：beat 投任务时带的队列
        # 优先于路由表，只改一处会出现「路由表说 maintenance、消息仍进 collect」，
        # 而两边都不报错——隔离等于没做。
        "status-maintenance": {
            "task": "netpulse.status_maintenance",
            "schedule": 600.0,
            "options": {"queue": "maintenance"},
        },
    }
    if not snmp_enabled():
        return schedules

    schedules["collect-huawei"] = {
        "task": "netpulse.collect_dispatch",
        # **常量，不是 `P`**：这一跳只问「到点了吗」。空跑的代价是一次
        # `MGET`，不开库；`P` 在结算时现读，所以改配置不需要重启 beat。
        "schedule": float(COLLECT_WATCHDOG_SEC),
        "options": {"queue": "collect"},
    }
    return schedules


# **★ 修掉一个既有缺陷（2026-10-22，W2-4）**：原来这里写的是
# `app.conf.beat_schedule = {}`，而 `beat_schedule()` 函数**从来没有被调用过**——
# 所以即使 `SNMP_COLLECT_ENABLED=1`，**beat 也从不注册任何任务**，
# 周期采集根本不会自动跑。「函数存在」不等于「函数被用上」，
# 这类缺陷只有在真开 beat 时才暴露。
app.conf.beat_schedule = beat_schedule()


def _public(result: dict) -> dict:
    """Celery 默认 JSON，带不走结算对象。只回这一轮有没有跑完。

    **`terminal` 必须回**（2026-11-25 P1）：不带它时，任务日志里
    `succeeded in 3.2s: {'dispatched': True, 'reason': 'dispatched', ...}`
    对成功和失败**完全一样**——`reason` 是派发语义（这一跳有没有被派下去），
    不是采集结果。想从日志判断某台有没有采到，只有 `terminal` 这一个字段。
    """
    return {
        "dispatched": result.get("dispatched"),
        "reason": result.get("reason"),
        "round_id": result.get("round_id"),
        "terminal": result.get("terminal"),
    }


@app.task(name="netpulse.collect_dispatch")
def collect_dispatch():
    """派发器：每 10 秒把到期的设备投成一个个 `poll_switch` 任务。

    **不开数据库**（除非需要补种）：`ZCOUNT due <= now` 为 0 就直接返回。
    一台设备一个任务，慢设备只占一个 worker 槽——这是"一台慢设备不再拖累
    全网采样密度"的落点。
    """
    import logging
    import time

    from sqlalchemy.orm import Session

    from netpulse.collect_schedule import (
        DUE_KEY,
        INFLIGHT_EXP_KEY,
        INFLIGHT_KEY,
        SEED_FAIL_KEY,
        Scheduler,
    )
    from netpulse.collect_shell import (
        RECONCILE_DUE_INTERVAL_SEC,
        RECONCILE_DUE_KEY,
        dispatch_due,
        reconcile_due,
        seed_if_empty,
        snmp_enabled,
    )
    from netpulse.db import make_engine
    from netpulse.host_lock import redis_client
    from netpulse.main import load_password
    from netpulse.stores import configured_period, configured_workers

    log = logging.getLogger(__name__)
    if not snmp_enabled():
        return {"due": 0, "claimed": [], "disabled": True}
    client = redis_client()
    if client is None:
        # 没有 Redis 就没有排程（也没有 broker，这一跳本来就投不出来）。
        return {"due": 0, "claimed": [], "error": "redis_unavailable"}
    schedule = Scheduler(client)
    schedule.heartbeat()
    period = configured_period()
    workers = max(1, int(configured_workers()))

    # **旧版（整轮）用的是三个 STRING 键**，与本版的 ZSET/HASH 同名不同型。
    # 直接沿用会 `WRONGTYPE`（2026-11-03 首次上线实测到）。清掉重建是安全的：
    # 这三条只是排程状态，没有业务事实。
    try:
        due_total = int(client.zcard(DUE_KEY))
    except Exception as exc:                 # noqa: BLE001
        if "WRONGTYPE" not in str(exc):
            raise
        client.delete(DUE_KEY, INFLIGHT_KEY, INFLIGHT_EXP_KEY)
        due_total = 0

    engine = None
    try:
        if due_total == 0:
            engine = make_engine(load_password())
            with Session(engine) as session:
                seeded = seed_if_empty(session, schedule, period_sec=period)
                session.commit()
            if seeded:
                log.info("collect_dispatch: seeded %s switches", seeded)
            # 2026-11-05 B1-3（H-16）：这一跳补种没抛异常，就把连续失败计数清零。
            # 不清的话 DB 恢复后界面会一直挂着「补种失败」。单独包一层：
            # 清零时的 Redis 抖动不该被下面的 except 记成「补种失败」。
            try:
                client.delete(SEED_FAIL_KEY)
            except Exception:               # noqa: BLE001
                log.warning("collect_dispatch: seed_fail reset failed", exc_info=True)
    except Exception:                       # noqa: BLE001 —— 补种失败不挡派发
        log.exception("collect_dispatch: seeding failed")
        # **原来只有一行 log.exception**：`due_total == 0` 且补种失败时，
        # 每 10 秒重试、没有 task_runs 行、界面无横幅，而且 `overdue=0` 会让
        # status_service 判 `stalled=False` —— 又一条「进程活着但零轮次」。
        # 用 Redis 计数（不建 DB 会话：补种失败时 DB 可能正是故障源）。
        try:
            pipe = client.pipeline()
            pipe.incr(SEED_FAIL_KEY)
            pipe.expire(SEED_FAIL_KEY, 3600)
            pipe.execute()
        except Exception:                   # noqa: BLE001
            log.warning("collect_dispatch: seed_fail counter unavailable", exc_info=True)
    finally:
        if engine is not None:
            engine.dispose()

    # 2026-11-05 B3-1（H-01）：每 60 秒按在册设备对账补种。
    # `seed_if_empty()` 只在 due 全空时跑，覆盖不到「停采恢复 / 新登记 / 重新激活」
    # ——那些台是被 `dispatch_due` 的 `not_eligible` 分支 remove 掉的，
    # 其它台还在 due 里，于是分母有它、排程没它，永远不再被采。
    # 节流用 Redis `SET NX EX`：**只有抢到的那一跳才开数据库**。
    reconcile_engine = None
    try:
        should_reconcile = bool(client.set(
            RECONCILE_DUE_KEY, "1", nx=True, ex=RECONCILE_DUE_INTERVAL_SEC))
    except Exception:  # noqa: BLE001 —— 节流键读不到就跳过本跳，不挡派发
        log.warning("collect_dispatch: reconcile gate unavailable", exc_info=True)
        should_reconcile = False
    if should_reconcile:
        try:
            reconcile_engine = make_engine(load_password())
            with Session(reconcile_engine) as session:
                added = reconcile_due(session, schedule, period_sec=period)
                session.commit()
            if added:
                log.info("collect_dispatch: reconciled %s switches", added)
        except Exception:  # noqa: BLE001 —— 对账是补偿路径，失败不挡本跳派发
            log.exception("collect_dispatch: due reconcile failed")
        finally:
            if reconcile_engine is not None:
                reconcile_engine.dispose()

    reaped = schedule.reap()
    # 没有到期的周期轮，也可能有 trap 探测请求要派发（**不能提前返回**）。
    from netpulse import trap_probe
    probe_waiting = 0
    if trap_probe.enabled():
        probe_waiting = trap_probe.depth(client, now=time.time()) or 0
    if schedule.due_count() == 0 and not probe_waiting:
        return {"due": 0, "claimed": [], "reaped": reaped,
                "probe_claimed": [], "probe_pending": 0}

    engine = make_engine(load_password())
    try:
        with Session(engine) as session:
            result = dispatch_due(
                session=session, schedule=schedule, limit=workers,
                period_sec=period,
                enqueue=lambda claim: app.send_task(
                    "netpulse.poll_switch",
                    args=[claim.switch_id, claim.token, claim.started_wall],
                    queue="collect"),
                enqueue_probe=lambda claim: app.send_task(
                    "netpulse.trap_probe",
                    args=[claim.switch_id, claim.token, claim.started_wall],
                    queue="collect"),
            )
            session.commit()
    finally:
        engine.dispose()
    return {"due": result["due"], "claimed": result["claimed"],
            "removed": result["removed"], "reaped": result["reaped"],
            "probe_claimed": result.get("probe_claimed", []),
            "probe_pending": result.get("probe_pending", 0),
            "probe_expired": result.get("probe_expired", 0)}


#: `-6403`（达梦死锁）最多几次尝试，含第一次。**只重试这一种错误码**：
#: 其他 `DatabaseError` 是真故障，重试只会把一次 9 秒拖成 18 秒并把原因搅浑。
DEADLOCK_ATTEMPTS = 2
#: 重试前的等待区间（秒）。抖动是必要的——同一批到期设备如果同毫秒重入，
#: 会立刻再造一次同样的锁序对撞。
DEADLOCK_BACKOFF_SEC = (1.0, 3.0)


def _is_deadlock(exc: BaseException) -> bool:
    """判据是**错误码** `-6403`，不是消息里有没有「死锁」两个字。

    `dmPython.DatabaseError` 的参数形态是 `('[CODE:-6403]死锁',)`，SQLAlchemy 会再包一层
    `DatabaseError`，所以两侧都看一眼。**不要写成 `'死锁' in str(exc)`**——日志文案里
    也出现这两个字，会把「已经回滚成功的轮」误判成可重试。
    """
    candidates = [str(exc)]
    orig = getattr(exc, "orig", None)
    if orig is not None:
        candidates.append(str(orig))
        candidates.extend(str(item) for item in (getattr(orig, "args", ()) or ()))
    return any("-6403" in text for text in candidates)


def _record_deadlock(engine, *, switch_id: int, started_at, error: BaseException,
                     attempts: int, session_factory=None, probe: bool = False) -> None:
    """两次都失败时**另起一个会话**留一行 `status='deadlock'`。

    这一行的意义只有「不再静默」：死锁让整任务一次 commit 回滚，`record_poll` 那行
    也跟着消失，界面上与「这台没采到」「这台关机了」完全一样（2026-11-04 实测近 12h 32 次）。
    **写这一行自己失败时不许盖掉原异常**——原异常还要往上抛给 Celery 记 failed。

    `session_factory` 只为离线测试存在（生产传 `None` 用真 `Session`）；
    **不要因为能注入就在这里造第二套落库路径**——它写的就是一行普通的 `task_runs`。
    """
    import json
    from datetime import datetime, timezone

    from sqlalchemy.orm import Session

    from netpulse.models import TaskRun

    factory = session_factory or Session
    try:
        with factory(engine) as session:
            session.add(TaskRun(
                task_name="collect_switch",
                switch_id=int(switch_id),
                status="deadlock",
                message=json.dumps({
                    "switch_id": int(switch_id),
                    "attempts": int(attempts),
                    "error_code": "-6403",
                    "error": f"{type(error).__name__}: {error}"[:300],
                    # **这一行是「尝试过但一行都没落下」的凭据**：整任务已经回滚，
                    # 台账、端口、事件、状态全还是上一轮的。
                    "rolled_back": True,
                    # 探测失败也留这一行，但要能和周期轮分开。
                    **({"probe": True, "probe_reason": "trap"} if probe else {}),
                }, ensure_ascii=False),
                started_at=started_at,
                finished_at=datetime.now(timezone.utc),
            ))
            session.commit()
    except Exception:                        # noqa: BLE001
        # 留痕失败只降级成「少一行记录」，不能变成新的故障源
        pass


def run_with_deadlock_retry(*, attempt, max_attempts: int = DEADLOCK_ATTEMPTS,
                            backoff_sec: tuple[float, float] = DEADLOCK_BACKOFF_SEC,
                            on_rollback=None, on_final=None,
                            sleep=None, uniform=None) -> dict:
    """跑 `attempt()`，**只对 `-6403` 整任务重试**，其余异常原样抛。

    拆成独立函数是为了能被真跑一遍（`test_deadlock_retry.py`）——重试的形状
    （哪一次放键、哪一次 abort、第二次失败要不要留行）在 `poll_switch_task` 里是测不到的，
    而这一轮出问题的恰恰就是这个形状。

    - `on_rollback(exc, is_deadlock, attempts)`：**每次失败先调**。去重键与写库同生死，
      回滚了却留着键，下一跳会把这一轮真该报的那条告警当成「这一小时已经报过了」。
    - `on_final(exc, is_deadlock, attempts)`：**放弃之前调**（`LedgerRace` 也算放弃）。
      生产里做 `schedule.abort(job)` 与死锁留行。
    - **中间那次不 `abort`**：`abort` 会把 `due` 写回过去并清掉 `inflight`，而派发器
      每 10 秒一跳——那一跳就能把同一台再投一次，与本次重试**并发**，等于自己再造一次死锁。
      租约（`device_lease_sec`）远长于这一次重试，让重试自己跑完。
    """
    import random as _random
    import time as _time

    do_sleep = sleep or _time.sleep
    pick = uniform or _random.uniform
    attempts = 0
    while True:
        attempts += 1
        try:
            return attempt()
        except Exception as exc:             # noqa: BLE001
            deadlock = _is_deadlock(exc)
            if on_rollback is not None:
                on_rollback(exc, deadlock, attempts)
            if deadlock and attempts < max_attempts:
                delay = pick(backoff_sec[0], backoff_sec[1])
                do_sleep(delay)
                continue
            if on_final is not None:
                on_final(exc, deadlock, attempts)
            raise


@app.task(name="netpulse.poll_switch")
def poll_switch_task(switch_id, token, started_wall, probe=False):
    """一次设备轮询。**一台一个任务**，失败只影响这一台。

    `probe=True`（2026-11-19 P4）由 `netpulse.trap_probe` 触发：取数与结算照常，
    但**不推进 `poll_seq`、不刷新 `last_collect_time`、不写状态/可用性样本、
    不跑旁路列与负载列，也绝不调用 `schedule.finish()`**——否则一次插拔会
    把下一轮 due 推后（那是周期轮才有的语义）。

    **`-6403` 死锁的处置（2026-11-04，容量整改 P1）**：整任务重试，最多 `DEADLOCK_ATTEMPTS`
    次尝试；每次失败先放去重键，用尽才 `abort` 并留一行 `status='deadlock'`。
    """
    import logging
    import time
    from datetime import datetime, timezone

    from sqlalchemy.orm import Session

    from netpulse import event_dedupe
    from netpulse.collect_schedule import Claim, Scheduler
    from netpulse.collect_store import LedgerRace
    from netpulse.collect_worker import CollectRuntime, poll_switch, remember_sightings
    from netpulse.crypto import load_keys
    from netpulse.db import make_engine
    from netpulse.host_lock import redis_client
    from netpulse.main import load_master, load_password
    from netpulse.stores import configured_period
    from netpulse.task_runs import record_poll

    log = logging.getLogger(__name__)
    client = redis_client()
    if client is None:
        return {"dispatched": False, "reason": "redis_unavailable",
                "reschedule": False}
    schedule = Scheduler(client)
    job = Claim(switch_id=int(switch_id), token=token,
                started_wall=float(started_wall),
                started_mono=time.monotonic())
    period = configured_period()
    engine = make_engine(load_password())
    started_at = datetime.fromtimestamp(job.started_wall, tz=timezone.utc)
    # 任务 3（2026-11-04）：本次新占的去重键。**列表由调用方持有**——
    # `LedgerRace` 是从 `poll_switch` 中间抛出来的，返回值那条路走不到这里，
    # 键如果占了就删不掉，结果不是「重复一条」而是「这一小时再没有这条告警」。
    dedupe_claims: list[str] = []

    def _attempt() -> dict:
        """一次完整尝试：取数 → 结算 → 落库 → 记一行 `task_runs`，**一次 commit**。

        **每次尝试各建一个 `CollectRuntime`，并在 `finally` 里停掉它自己起的续租线程**：
        `_poll_runtime()` 只在 `runtime.renewer is None` 时才新建并 `start()`，
        所以传进去一个空运行时，这一轮建的那把就只能由这一轮来停——
        死锁重试会把线程数翻倍，不停就是「每次重试多漏一个 `lock-renew` 线程」。
        """
        runtime = CollectRuntime()
        try:
            with Session(engine) as session:
                outcome = poll_switch(
                    job, session=session, schedule=schedule,
                    keys=load_keys(load_master().decode("ascii")),
                    dedupe_claims=dedupe_claims, runtime=runtime, probe=probe)
                record_poll(session, switch_id=int(switch_id),
                            started_at=started_at,
                            finished_at=datetime.now(timezone.utc), result=outcome,
                            probe=probe)
                session.commit()
                # 2026-11-05 B3-4（H-14）：**只有 commit 成功才写 2P flap 窗口**。
                # 原来 `poll_switch` 在落库前就写了；`-6403` / `LedgerRace` 回滚后
                # 台账行没了、窗口却留着，下一轮会把刚搬走的 MAC 判成抖动。
                # 回滚路径（`_on_rollback`）走不到这里，窗口自然不被污染。
                if getattr(runtime, "pending_sightings", None):
                    remember_sightings(client, runtime.pending_sightings,
                                       window_sec=runtime.flap_window_sec,
                                       now=runtime.flap_now,
                                       terminal_only=runtime.flap_terminal_only)
            return outcome
        finally:
            if runtime.renewer is not None:
                runtime.renewer.stop()

    def _on_rollback(exc: BaseException, is_deadlock: bool, attempts: int) -> None:
        """**回滚了就必须把去重键放掉**（占键与写库同生死）。

        放完要 `clear()`：第二次尝试会重新占键，留着第一批就等于永久占位。
        """
        event_dedupe.release(client, dedupe_claims)
        dedupe_claims.clear()
        if is_deadlock:
            log.warning("poll_switch %s deadlock (attempt %d/%d): %s",
                        switch_id, attempts, DEADLOCK_ATTEMPTS, exc)

    def _on_final(exc: BaseException, is_deadlock: bool, attempts: int) -> None:
        # `abort`：due 留在过去 → 下一跳重试；绝不让这台静默停采。
        schedule.abort(job)
        if is_deadlock:
            _record_deadlock(engine, switch_id=int(switch_id), started_at=started_at,
                             error=exc, attempts=attempts, probe=probe)
            log.error("poll_switch %s deadlock after %d attempt(s)", switch_id, attempts)

    try:
        result = run_with_deadlock_retry(attempt=_attempt, on_rollback=_on_rollback,
                                         on_final=_on_final)
    except LedgerRace as exc:              # 并发插入同一 MAC：下一跳重试（已 abort）
        log.warning("poll_switch %s ledger race: %s", switch_id, exc)
        result = {"dispatched": False, "reason": "ledger_race", "reschedule": False}
    finally:
        # 探测**只还 inflight、绝不动 due**：它没有「下一次该什么时候跑」的语义。
        if probe:
            schedule.abort(job)
        # **`dispose` 放在重试之外、整个任务一次**：回滚发生在 `Session` 那一层，
        # 连接池本身没坏；每次尝试新建 engine 反而把旧池的连接丢在那儿没人关。
        engine.dispose()
    if not probe and result is not None and result.get("reschedule", True):
        # 排队时间 Q 计入 interval（§30.28 B1）：`finish()` 缺省用 `started_mono`
        # （worker 任务真正开始的时刻）算 elapsed，派发到真正开始之间的排队不计入，
        # 队列积压时 `next_at < now`、due 被排到过去，10 秒内用新 token 再投同一台。
        # `started_wall` 是派发时刻，wall 差值天然含排队时间 Q。
        schedule.finish(job, period_sec=period,
                        interval_sec=max(period, time.time() - job.started_wall))
    return _public(result)


@app.task(name="netpulse.trap_probe")
def trap_probe_task(switch_id, token, started_wall):
    """trap 触发的即时探测（2026-11-19 P4）。**不结算周期、不排下一次**。"""
    return poll_switch_task.run(switch_id, token, started_wall, probe=True)


#: 维护班次的重叠保护键（2026-11-04，容量第 2 步）。
#: 维护 worker 只有 **一个槽**，而一班最慢 150.6 秒（prefork 落地后 16 次实测）；
#: beat 每 600 秒投一班，正常不会撞上。撞上的场景是「设备数上去 + `cleanup` 一次删很多」
#: 或「上一班卡在达梦」——那时第二班会在同一个进程里排队到无限远，
#: 所以**宁可跳过并留痕，也不要让它排队**。
MAINTENANCE_BUSY_KEY = "netpulse:maintenance:busy"
#: TTL 取 1800 秒 = 3 班。它必须**大于单班上界**（否则锁先到期、重叠照旧发生），
#: 又不能大到「进程被 SIGKILL 后要等很久才有下一班滚动」。150.6 → 1800 是 12 倍余量，
#: 与 `round_lease_sec` 的上界同量级。**不要把这里改成写死的 60**——那等于把保护关掉。
MAINTENANCE_BUSY_TTL_SEC = 1800


def maintenance_acquire(client, *, ttl_sec: int = MAINTENANCE_BUSY_TTL_SEC,
                        key: str = MAINTENANCE_BUSY_KEY) -> dict:
    """拿这一班的短锁。返回 `{"acquired", "owner", "state"}`，`state` ∈ `redis`/`busy`/`degraded`。

    **Redis 读写不了时照跑**（`state="degraded"` 且 `acquired=True`）：
    滚动是幂等的（整桶重算再覆盖，V7 §26.6 第 1 条），重叠一班的代价是白算一遍，
    而「Redis 挂了所以 1h 桶不再滚」的代价是界面整块停在昨天——
    这与 §2.4「读可降级、写必须拒绝」不冲突，因为这里被保护的**不是写正确性，是槽位**。
    `state` 会进 `task_runs.message.guard`，降级不许是静默的。
    """
    from netpulse.host_lock import _new_owner

    if client is None:
        return {"acquired": True, "owner": None, "state": "degraded"}
    owner = _new_owner()
    try:
        ok = bool(client.set(key, owner, nx=True, ex=int(ttl_sec)))
    except Exception:                              # noqa: BLE001
        return {"acquired": True, "owner": None, "state": "degraded"}
    if not ok:
        return {"acquired": False, "owner": None, "state": "busy"}
    return {"acquired": True, "owner": owner, "state": "redis"}


def maintenance_release(client, handle: dict, *,
                        key: str = MAINTENANCE_BUSY_KEY) -> bool:
    """**比对 owner 才删**（与 per-host / 轮次锁同一条纪律，§2.4）。

    不比对就 `DEL` 会删掉**下一班**的锁——那时上一班刚跑完、下一班已经开始，
    于是第三班也进来。释放失败不抛：TTL 是兜底，而抛异常会盖掉本任务真正的结果。
    """
    if not client or handle.get("state") != "redis" or not handle.get("owner"):
        return False
    from netpulse.host_lock import _RELEASE_LUA

    try:
        client.eval(_RELEASE_LUA, 1, key, handle["owner"])
    except Exception:                              # noqa: BLE001
        return False
    return True


def _record_maintenance_run(engine, *, status: str, message: dict,
                            started_at, finished_at, session_factory=None) -> None:
    """父任务一行：`task_name='status_maintenance'`，**带真实起止**。

    三个子步骤各写自己的行（§26.6），父行回答的是另一件事：**这一班总共占了多久、
    有没有被重叠保护跳过**。2B-1 之后容量脚本要判「整班 ≤ 20 秒」，读的就是这一行
    （`test/2026-11-04-next-steps-plan` 的验收口径），所以 `duration_sec` 必须在 `message` 里。
    **这一行自己写失败时不许盖掉任务结果**——它与 `_record_deadlock` 同一条纪律。
    """
    import json

    from sqlalchemy.orm import Session

    from netpulse.models import TaskRun
    from netpulse.status_rollup import TASK_MAINTENANCE

    factory = session_factory or Session
    try:
        with factory(engine) as session:
            session.add(TaskRun(
                task_name=TASK_MAINTENANCE,
                status=status,
                message=json.dumps(message, ensure_ascii=False, default=str)[:4000],
                started_at=started_at,
                finished_at=finished_at,
            ))
            session.commit()
    except Exception:                              # noqa: BLE001
        pass


@app.task(name="netpulse.status_maintenance")
def status_maintenance():
    """状态看板的滚动与清理（V7 §26.6）+ 10 分钟告警摘要（V7 §二十七）。

    三个滚动任务一次跑完：1h 滚动（每 10 分钟一班）、1d 滚动（搭同一班）与
    清理（每天一班的工作量在这里只按天自然发生，5m/1h/1d 各自到点才删）。
    **trap 事件的 90 天清理也搭这班车**（2026-11-07）：`trap_events.run_purge()`
    自己写一行 `task_runs(task_name='trap_events_purge')`，**0 行删除也记**。
    **告警摘要搭同一班车**（§27.2）：窗口恒 600 秒、不新增 beat 条目——
    多一条 beat 就多一处「改了没重启 beat」的失效点（§11.1）。摘要会连网络
    （Webhook 外发），但它的失败被关在自己的 `try` 里，不影响上面三个任务。
    **采集停摆时它照样跑**：停摆期间的缺口要被显式补成 `samples=0`，
    覆盖率才能诚实地降下去——这正是 §26.6 要的行为。

    每个任务各写一条 `task_runs`；「数据为什么没滚上去」按 task_name 查它。

    **★ 现在跑在 `maintenance` 队列的独立单槽 worker 上（2026-11-04）**，
    且开头有一把 `netpulse:maintenance:busy` 短锁：拿不到就返回
    `{"skipped": "previous_run_alive"}` **并写一条 `task_runs`**——
    **跳过要留痕**，静默跳过会让「这一班没滚」与「Redis 里那班还活着」分不清。
    """
    import time
    from datetime import datetime, timezone

    from sqlalchemy.orm import Session

    from netpulse import alert_digest, audit_actions, status_rollup, trap_events
    from netpulse.crypto import load_keys
    from netpulse.db import make_engine
    from netpulse.host_lock import redis_client
    from netpulse.main import load_master, load_password
    from netpulse.stores import configured_period

    started_at = datetime.now(timezone.utc)
    mono = time.monotonic()
    client = None
    try:
        client = redis_client()
    except Exception:                              # noqa: BLE001
        client = None
    handle = maintenance_acquire(client)
    engine = make_engine(load_password())
    result: dict = {}
    digest: dict = {}
    admission: dict = {}
    purge: dict = {}
    audit_purge: dict = {}
    errors: list[str] = []
    status = "ok"
    try:
        if not handle["acquired"]:
            # 上一班还在跑。这一班**不排队**：排队等于把「跳过」变成「延迟 150 秒执行」，
            # 而单槽 worker 一旦积压，后面每一班都越排越远。
            status = "skipped"
        else:
            period = configured_period()
            now = datetime.now(timezone.utc)
            with Session(engine) as session:
                result = status_rollup.run_maintenance(session, now=now, period_sec=period)
                # **先提交滚动，摘要另起一个事务**（V7 §27.2）：两者互相隔离，
                # 滚动全红时摘要照发（那时「采集停摆」往往正该发）；摘要写库失败
                # 也不会把已经滚好的桶一起回滚。
                session.commit()
                # **trap 事件的 90 天保留期搭这班车（2026-11-07）**：`purge_before()`
                # 初版只有单测在调、生产零调用点（与「`beat_schedule()` 从来没被调用」
                # 同族）。它自己写一行 `task_runs(task_name='trap_events_purge')`，
                # 0 行删除也记——否则「没有过期行」与「清理没跑」在库里一样。
                # 放在摘要之前：摘要是外发动作，失败面更大，别让它的重试拖住清库。
                try:
                    purge = trap_events.run_purge(session, now=now)
                    session.commit()
                except Exception as exc:          # noqa: BLE001
                    session.rollback()
                    purge = {"error": f"{type(exc).__name__}: {exc}"[:300]}
                # **审计保留 180 天（2026-11-23）**：同样自己写一行
                # `task_runs(task_name='audit_purge')`，0 行也记；失败不抛给父任务。
                try:
                    audit_purge = audit_actions.run_audit_purge(session, now=now)
                    session.commit()
                except Exception as exc:          # noqa: BLE001
                    session.rollback()
                    audit_purge = {"error": f"{type(exc).__name__}: {exc}"[:300]}
                try:
                    digest = alert_digest.run(
                        session, now=now, period_sec=period,
                        keys=load_keys(load_master().decode("ascii")),
                        params_source=None,
                        redis=client,
                    )
                    session.commit()
                except Exception as exc:          # noqa: BLE001
                    session.rollback()
                    digest = {"error": f"{type(exc).__name__}: {exc}"[:300]}
                # **准入摘要独立一条 `task_runs`（2026-11-19 P5）**：与状态摘要
                # 分开提交，一边失败不影响另一边；通道按 `alert_channels.kinds` 订阅。
                try:
                    admission = alert_digest.run_admission(
                        session, now=now,
                        keys=load_keys(load_master().decode("ascii")),
                        redis=client,
                    )
                    session.commit()
                except Exception as exc:          # noqa: BLE001
                    session.rollback()
                    admission = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            errors = [name for name, item in result.items() if item.get("error")]
            if admission.get("error"):
                errors.append(alert_digest.TASK_NAME_ADMISSION)
            if purge.get("error"):
                errors.append(trap_events.TASK_PURGE)
            if audit_purge.get("error"):
                errors.append(audit_actions.TASK_PURGE)
            status = "ok" if not errors else "failed"
    except Exception as exc:                       # noqa: BLE001
        # 建会话 / 读 `P` / 提交本身失败：父行必须记 `failed`，否则库里只剩
        # 「这一班根本没出现」——那与「worker 没起」在 `task_runs` 上完全一样。
        status = "failed"
        errors = ["fatal"]
        digest = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    finally:
        duration = round(time.monotonic() - mono, 3)
        summary = {"guard": handle["state"], "duration_sec": duration,
                   "errors": errors,
                   "steps": {name: item.get("duration_sec")
                             for name, item in result.items()}}
        if purge:
            summary["steps"][purge.get("task", "trap_events_purge")] = purge.get("duration_sec")
            summary["trap_purge"] = {k: purge.get(k) for k in ("status", "deleted", "cutoff")}
        if audit_purge:
            summary["steps"][audit_actions.TASK_PURGE] = audit_purge.get("duration_sec")
            summary["audit_purge"] = {k: audit_purge.get(k)
                                      for k in ("status", "deleted", "cutoff")}
        if admission:
            summary["admission_digest"] = {
                "events": admission.get("events"),
                "reason": admission.get("reason"),
                "error": admission.get("error"),
            }
        if not handle["acquired"]:
            summary["skipped"] = "previous_run_alive"
        # **父行在 `finally` 里写、engine 还没 dispose**：成功、失败、被跳过三条路
        # 都要留下一行； dispose 之后再建会话虽然也能跑，但那时这一行已经和任务
        # 同生共死不了了。写失败自己吞掉（见 `_record_maintenance_run`）。
        _record_maintenance_run(engine, status=status, message=summary,
                                started_at=started_at,
                                finished_at=datetime.now(timezone.utc))
        engine.dispose()
        maintenance_release(client, handle)
    return {"ok": status == "ok", "status": status, "errors": errors,
            "duration_sec": duration, "guard": handle["state"],
            "skipped": summary.get("skipped"),
            "rollup_1h": result.get("status_rollup_1h"),
            "rollup_1d": result.get("status_rollup_1d"),
            "cleanup": result.get("status_cleanup"),
            "trap_purge": purge,
            "digest": digest,
            "admission_digest": admission}


@app.task(name="netpulse.enforce_round")
def enforce_round_task(payloads):
    """在 `enforce` 队列上执行一串**序列化**的投递决策。

    为什么要单独排队而不是在采集线程里直接下发：
    - SSH 单台可能几十秒，混进采集轮会把 `P` 拖垮（§2.5 的 `ΣT` 里没有这一项）；
    - 采集轮持有一个长事务（§4.3.8），在里面开 SSH 等于把事务再拉长。

    决策里**不含凭证**。任务自己建会话、按 `switch_id` 解密 SSH 凭证、开连接。
    `dry_run` 不走这里（只读配置，直接在轮内做完即可）。
    """
    from datetime import datetime, timezone

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from netpulse import enforce_service
    from netpulse.collect_store import persist_decision_events
    from netpulse.crypto import load_keys
    from netpulse.db import make_engine
    from netpulse.main import load_master, load_password
    from netpulse.models import Switch

    items = list(payloads or [])
    # 2026-11-05 B2-4（S-05b，纵深防御）：调用方 `collect_worker._dispatch_enforce`
    # 已经保证只有 `mode == "apply"` 且 `ENFORCE_DISPATCH=celery` 才投递；
    # 这里补的是**信任边界**——队列消息本身不携带模式判据，能往队列里写东西的人
    # 不该仅凭一条伪造消息就让 worker 去连设备。伪造任务根本不经过调用方的门控，
    # 所以这不是「绕过 off」，而是「另一条入口没关」。
    if enforce_service.mode() != "apply":
        return {"sent": 0, "failed": 0, "skipped": len(items), "results": [],
                "reason": "enforce_mode_not_apply"}
    decisions = [enforce_service.decision_from_payload(item) for item in items]
    switch_ids = {decision.switch_id for decision in decisions
                  if decision.switch_id is not None}
    master = load_master()
    engine = make_engine(load_password())
    now = datetime.now(timezone.utc)
    outcome = {"sent": 0, "failed": 0, "skipped": 0, "results": []}
    missing: list[int] = []
    try:
        with Session(engine) as session:
            switches = list(session.scalars(
                select(Switch).where(Switch.id.in_(switch_ids)))) if switch_ids else []
            by_id = {switch.id: switch for switch in switches}
            missing = sorted(switch_ids - set(by_id))
            context = enforce_service.EnforceContext(
                session=session,
                open_blocks=enforce_service.load_open_blocks(session),
                firmware_by_switch={switch.id: switch.firmware_version for switch in switches},
                operator="system:collect",
                now=now,
                dry_run=False,
                # 审计归属（V7 §8.8）：enforce worker 拿不到采集轮 token，
                # 由投递方随消息带过来；缺字段时按周期轮兜底。
                trigger=str(((items[0] if items else {}) or {}).get("trigger") or "periodic"),
                request_id=((items[0] if items else {}) or {}).get("request_id"),
            )
            pool = enforce_service.ChannelPool(
                switches, keys=load_keys(master.decode("ascii")))
            try:
                outcome = enforce_service.run_enforce(
                    decisions, channel_for=pool, context=context)
            finally:
                pool.close()
            persist_decision_events(
                session, enforce_service.outcome_events(outcome), now=now)
            session.commit()
    finally:
        engine.dispose()
    return {
        "sent": outcome.get("sent", 0),
        "failed": outcome.get("failed", 0),
        "skipped": outcome.get("skipped", 0),
        "missing": missing,
    }


@app.task(name="netpulse.trap_target_apply")
def trap_target_apply(client_id, ticket_id, digest, ip_source=None):
    """ops 队列：执行一张已 `planned` 的 trap destination 票（B3）。

    **HTTP 入口只做票据迁移与入队**；SSH 在这里跑，和 `enforce` 分属两个进程，
    互不调用（V7 §21.6.7）。任务本身**没有重试**：重试会重复写设备，
    而幂等栅栏是票据状态 + 逐台 `response_body`，不是 Celery 的 retry。
    """
    from netpulse.config_push import apply_ticket
    from netpulse.crypto import load_keys
    from netpulse.db import make_engine, utcnow
    from netpulse.main import load_master, load_password

    engine = make_engine(load_password())
    try:
        return apply_ticket(
            engine,
            client_id=int(client_id),
            ticket_id=str(ticket_id),
            digest=str(digest),
            keys=load_keys(load_master().decode("ascii")),
            now=utcnow(),
            ip_source=ip_source,
        )
    finally:
        engine.dispose()
