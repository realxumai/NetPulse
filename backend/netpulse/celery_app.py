"""Celery。只有 collect 队列。应用不改副本数，也不挂 Docker socket。"""

import os

from celery import Celery

from netpulse.collect_shell import tick

broker = os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
app = Celery("netpulse", broker=broker)
app.conf.task_routes = {
    "netpulse.collect_tick": {"queue": "collect"},
    # 阻断单独一个队列：采集轮不能因为等 SSH 而被拖住，反过来也一样。
    "netpulse.enforce_round": {"queue": "enforce"},
}
app.conf.beat_schedule = {}


def beat_schedule() -> dict:
    """默认空。只有 `SNMP_COLLECT_ENABLED=1` 才登记 60 秒一次的任务。

    导入本模块不连库。任务真正执行时才在开关打开的情况下建会话。
    """
    from netpulse.collect_shell import snmp_enabled

    if not snmp_enabled():
        return {}
    return {
        "collect-huawei": {
            "task": "netpulse.collect_tick",
            "schedule": 60.0,
            "options": {"queue": "collect"},
        }
    }


def _public(result: dict) -> dict:
    """Celery 默认 JSON，带不走结算对象。只回这一轮有没有跑完。"""
    return {
        "dispatched": result.get("dispatched"),
        "reason": result.get("reason"),
        "round_id": result.get("round_id"),
    }


@app.task(name="netpulse.collect_tick")
def collect_tick():
    from netpulse.collect_shell import snmp_enabled

    if not snmp_enabled():
        return _public(tick(enabled=False))
    from sqlalchemy.orm import Session

    from netpulse.db import make_engine
    from netpulse.main import load_password

    engine = make_engine(load_password())
    try:
        with Session(engine) as session:
            result = tick(session=session, enabled=True)
            session.commit()
    finally:
        engine.dispose()
    return _public(result)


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
                isolate_vlan_by_policy={
                    item.get("policy_id"): item.get("isolate_vlan_id")
                    for item in items if item.get("policy_id") is not None
                },
                precheck_by_port=enforce_service.load_precheck(
                    session, switch_ids),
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
