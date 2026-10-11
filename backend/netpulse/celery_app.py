"""Celery。只有 collect 队列。应用不改副本数，也不挂 Docker socket。"""

import os

from celery import Celery

from netpulse.collect_shell import tick

broker = os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
app = Celery("netpulse", broker=broker)
app.conf.task_routes = {"netpulse.collect_tick": {"queue": "collect"}}
app.conf.beat_schedule = {}


def beat_schedule() -> dict:
    """默认空。打开 SNMP_COLLECT_ENABLED 也只是登记任务，walk 仍会拒绝。"""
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


@app.task(name="netpulse.collect_tick")
def collect_tick():
    return tick()
