"""Celery。只有 collect 队列。应用不改副本数，也不挂 Docker socket。"""

import os

from celery import Celery
from celery.signals import worker_process_init

broker = os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
app = Celery("netpulse", broker=broker)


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
    # 状态看板的滚动与清理（§26.6）：纯 SQL、不联网。放进 collect 队列——
    # 低频轻任务，不值得为它单开一个 worker。
    "netpulse.status_maintenance": {"queue": "collect"},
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
        "status-maintenance": {
            "task": "netpulse.status_maintenance",
            "schedule": 600.0,
            "options": {"queue": "collect"},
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
    """Celery 默认 JSON，带不走结算对象。只回这一轮有没有跑完。"""
    return {
        "dispatched": result.get("dispatched"),
        "reason": result.get("reason"),
        "round_id": result.get("round_id"),
    }


@app.task(name="netpulse.collect_dispatch")
def collect_dispatch():
    """派发器：每 10 秒把到期的设备投成一个个 `poll_switch` 任务。

    **不开数据库**（除非需要补种）：`ZCOUNT due <= now` 为 0 就直接返回。
    一台设备一个任务，慢设备只占一个 worker 槽——这是"一台慢设备不再拖累
    全网采样密度"的落点。
    """
    import logging

    from sqlalchemy.orm import Session

    from netpulse.collect_schedule import (
        DUE_KEY,
        INFLIGHT_EXP_KEY,
        INFLIGHT_KEY,
        Scheduler,
    )
    from netpulse.collect_shell import dispatch_due, seed_if_empty, snmp_enabled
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
    except Exception:                       # noqa: BLE001 —— 补种失败不挡派发
        log.exception("collect_dispatch: seeding failed")
    finally:
        if engine is not None:
            engine.dispose()

    reaped = schedule.reap()
    if schedule.due_count() == 0:
        return {"due": 0, "claimed": [], "reaped": reaped}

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
            )
            session.commit()
    finally:
        engine.dispose()
    return {"due": result["due"], "claimed": result["claimed"],
            "removed": result["removed"], "reaped": result["reaped"]}


@app.task(name="netpulse.poll_switch")
def poll_switch_task(switch_id, token, started_wall):
    """一次设备轮询。**一台一个任务**，失败只影响这一台。"""
    import logging
    import time
    from datetime import datetime, timezone

    from sqlalchemy.orm import Session

    from netpulse.collect_schedule import Claim, Scheduler
    from netpulse.collect_store import LedgerRace
    from netpulse.collect_worker import poll_switch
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
    result = None
    # 任务 3（2026-11-04）：本次新占的去重键。**列表由调用方持有**——
    # `LedgerRace` 是从 `poll_switch` 中间抛出来的，返回值那条路走不到这里，
    # 键如果占了就删不掉，结果不是「重复一条」而是「这一小时再没有这条告警」。
    dedupe_claims: list[str] = []
    try:
        with Session(engine) as session:
            result = poll_switch(
                job, session=session, schedule=schedule,
                keys=load_keys(load_master().decode("ascii")),
                dedupe_claims=dedupe_claims)
            record_poll(
                session, switch_id=int(switch_id),
                started_at=datetime.fromtimestamp(job.started_wall, tz=timezone.utc),
                finished_at=datetime.now(timezone.utc), result=result)
            session.commit()
    except LedgerRace as exc:                # 并发插入同一 MAC：下一跳重试
        from netpulse import event_dedupe
        event_dedupe.release(client, dedupe_claims)
        schedule.abort(job)
        log.warning("poll_switch %s ledger race: %s", switch_id, exc)
        result = {"dispatched": False, "reason": "ledger_race",
                  "reschedule": False}
    except Exception:                        # noqa: BLE001
        # **异常路径还回去**：due 留在过去 → 下一跳重试；绝不让这台静默停采。
        # 同一支里先把去重键放掉（判据 2：占键与写库同生死）——回滚了却留着键，
        # 下一跳会把这一轮真该报的那条告警当成「这一小时已经报过了」。
        from netpulse import event_dedupe
        event_dedupe.release(client, dedupe_claims)
        schedule.abort(job)
        raise
    finally:
        engine.dispose()
    if result is not None and result.get("reschedule", True):
        schedule.finish(job, period_sec=period)
    return _public(result)


@app.task(name="netpulse.status_maintenance")
def status_maintenance():
    """状态看板的滚动与清理（V7 §26.6）+ 10 分钟告警摘要（V7 §二十七）。

    三个滚动任务一次跑完：1h 滚动（每 10 分钟一班）、1d 滚动（搭同一班）与
    清理（每天一班的工作量在这里只按天自然发生，5m/1h/1d 各自到点才删）。
    **告警摘要搭同一班车**（§27.2）：窗口恒 600 秒、不新增 beat 条目——
    多一条 beat 就多一处「改了没重启 beat」的失效点（§11.1）。摘要会连网络
    （Webhook 外发），但它的失败被关在自己的 `try` 里，不影响上面三个任务。
    **采集停摆时它照样跑**：停摆期间的缺口要被显式补成 `samples=0`，
    覆盖率才能诚实地降下去——这正是 §26.6 要的行为。

    每个任务各写一条 `task_runs`；「数据为什么没滚上去」按 task_name 查它。
    """
    from datetime import datetime, timezone

    from sqlalchemy.orm import Session

    from netpulse import alert_digest, status_rollup
    from netpulse.crypto import load_keys
    from netpulse.db import make_engine
    from netpulse.host_lock import redis_client
    from netpulse.main import load_master, load_password
    from netpulse.stores import configured_period

    engine = make_engine(load_password())
    period = configured_period()
    now = datetime.now(timezone.utc)
    try:
        with Session(engine) as session:
            result = status_rollup.run_maintenance(session, now=now, period_sec=period)
            # **先提交滚动，摘要另起一个事务**（V7 §27.2）：两者互相隔离，
            # 滚动全红时摘要照发（那时「采集停摆」往往正该发）；摘要写库失败
            # 也不会把已经滚好的桶一起回滚。
            session.commit()
            try:
                digest = alert_digest.run(
                    session, now=now, period_sec=period,
                    keys=load_keys(load_master().decode("ascii")),
                    params_source=None,
                    redis=redis_client(),
                )
                session.commit()
            except Exception as exc:              # noqa: BLE001
                session.rollback()
                digest = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    finally:
        engine.dispose()
    errors = [name for name, item in result.items() if item.get("error")]
    return {"ok": not errors, "errors": errors,
            "rollup_1h": result.get("status_rollup_1h"),
            "rollup_1d": result.get("status_rollup_1d"),
            "cleanup": result.get("status_cleanup"),
            "digest": digest}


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
                operator="system:celery",
                now=now,
                dry_run=False,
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
