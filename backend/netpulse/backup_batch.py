"""配置备份页「一键备份」：有上限并发的批量任务 + 过程状态（V7 §30.10，2026-11-09）。

**这一层只做三件事**：筛出该备份的设备、按上限并发地跑、把过程状态攒成可轮询的
快照。设备怎么读、配置怎么存、审计怎么写，全部原样复用 `services.backup_switch_config`
——批量路径**不另造一套备份语义**（checksum 相同不新增、按原文修正链路字段、
逐台写 `config.backup` 审计）。

## 设计取舍

- **不新建表、不进 Celery**：一次人工触发的短任务，状态放进程内即可。API 是单进程
  uvicorn（`main.py` 的 `uvicorn.run` 没传 `workers=`），发起与查询落在同一个进程。
  重启即任务终止，此时 `current()` 返回 null，界面不会挂着一个永远「进行中」的批次。
  也不与 `task_runs`（采集轮次的事后收尾记录）混：那是轮次台账，不是实时进度。
- **并发上限是硬约束**：`ThreadPoolExecutor(max_workers=W)`，默认 4、允许 1..8。
  取 4 不是拍脑袋：`services.BATCH_PROBE_WORKERS` 同为 4，理由写在那里——目标网段
  agent 并发再高容易丢包；SSH 读整份配置比一次 SNMP 探测更重，不能因为「批量」
  就把 77 条 SSH 一起打出去。**不复用 `stores.configured_workers()`**：那是 SNMP
  采集的 W（现场可配到 19），和 SSH 配置读取是两条独立链路，共用等于让一键备份
  顺手把采集并发拉满。
- **在线筛选与执行分开**：`select_online()` 是纯函数（不碰 DB、不连设备），端点
  负责取数，任务只拿 targets 列表。这样「哪些设备该备份」与「怎么并发备份」各
  有一条可单测的边界，后台线程也不用再去读会话。
- **逐台独立事务**：每个工人自己开 `Session`，一台失败只回滚自己这一台，不连坐；
  达梦 `-6403` 死锁单独重试一次（判据抄 `celery_app._is_deadlock`，只认错误码）。
- **快照只读**：`snapshot()` 返回深拷贝，调用方改不动内部状态；所有 worker 与查询
  线程共用一个 `_LOCK`，更新是「取值 → 改几个计数 → 放开」的短临界区。
"""

from __future__ import annotations

import copy
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed

from netpulse.db import iso, utcnow

#: 同时 SSH 读配置的台数。默认 4，界面可调 1..8（后端 `clamp_concurrency` 是权威）。
DEFAULT_CONCURRENCY = 4
MIN_CONCURRENCY = 1
MAX_CONCURRENCY = 8

#: 完成后的快照保留一小时 / 最多 10 个批次，避免常驻内存无限增长。
TASK_TTL_SEC = 3600.0
MAX_TASKS = 10

#: 达梦 `-6403` 死锁只重试一次；其他 DatabaseError 是真故障，重试只会把原因搅浑。
DEADLOCK_ATTEMPTS = 2
DEADLOCK_BACKOFF_SEC = 1.5

STATE_RUNNING = "running"
STATE_FINISHED = "finished"
PENDING = "pending"
RUNNING = "running"
STORED = "stored"
UNCHANGED = "unchanged"
FAILED = "failed"

_LOCK = threading.Lock()
_TASKS: "OrderedDict[str, dict]" = OrderedDict()
_RUNNING_ID: str | None = None


class BatchRunning(Exception):
    """同一时刻只允许一个批量备份在跑。"""

    def __init__(self, batch_id: str):
        super().__init__(batch_id)
        self.batch_id = batch_id


def clamp_concurrency(value) -> int:
    """把界面传来的并发数收进 1..8；脏值回落默认值，不把用户输入升级成故障。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return DEFAULT_CONCURRENCY
    return max(MIN_CONCURRENCY, min(MAX_CONCURRENCY, number))


def select_online(switches, statuses, *, now, threshold_sec: int) -> dict:
    """从在册设备里挑出「此刻在线」的，并说清每一台为什么被跳过。

    与设备状态页 / 能力自检页共用 `status_service.reach_of()`（§30.9）：
    `reach == online` **且** `freshness == fresh` 才算在线。采样过期是「不知道」，
    不是「失联」，不能拿去填失联那一格，更不能因为「不知道」就去连设备。

    只接受仍在册的华为设备：`backup_switch_config` 本来就拒绝其它厂商与已停用，
    在筛选阶段挡掉，它们就不会被算成失败。
    """
    from netpulse import status_service as st
    from netpulse.switch_capability import STATUS_ONLINE

    targets = []
    excluded = {"offline": 0, "status_unknown": 0, "paused": 0,
                "inactive_or_non_huawei": 0}
    for sw in switches:
        if not sw.is_active or (sw.vendor or "huawei") != "huawei":
            excluded["inactive_or_non_huawei"] += 1
            continue
        reach, freshness, _age = st.reach_of(
            statuses.get(sw.id), now=now,
            threshold_sec=threshold_sec, paused=bool(sw.collect_paused))
        if reach == "paused":
            # 人工停采优先于样本年龄：停采后样本必然变旧，先判 freshness
            # 会让 paused 这一格永远为 0（§30.27）。
            excluded["paused"] += 1
        elif freshness != "fresh":
            excluded["status_unknown"] += 1
        elif reach != STATUS_ONLINE:
            excluded["offline"] += 1
        else:
            targets.append({"switch_id": int(sw.id), "name": sw.name})
    scope = {
        "in_register": len(switches),
        "online": len(targets),
        "skipped": sum(excluded.values()),
        "excluded": excluded,
        "threshold_sec": int(threshold_sec),
    }
    return {"targets": targets, "scope": scope}


def _is_deadlock(exc: BaseException) -> bool:
    """判据是错误码 `-6403`，不是消息里有没有「死锁」两个字（同 `celery_app`）。"""
    candidates = [str(exc)]
    orig = getattr(exc, "orig", None)
    if orig is not None:
        candidates.append(str(orig))
        candidates.extend(str(item) for item in (getattr(orig, "args", ()) or ()))
    return any("-6403" in text for text in candidates)


def run_one(switch_id: int, *, engine, keys, clock, operator: str,
            ip_source: str | None = None, conn_timeout: int | None = None) -> dict:
    """一台设备的完整备份（自己开会话、自己提交）。供后台工人池调用。

    `conn_timeout` 默认沿用单台按钮的 20 秒；批量路径显式传 30 —— 固件字典里
    R019C10 / R020C10 建链实测 14.7~17.7 秒，20 秒压在边缘（见 V7 §21.6.10）。
    放大的是**超时上限**，不会拖快慢设备，也不会改动单台按钮的既有行为。
    """
    from sqlalchemy.orm import Session

    from netpulse.services import backup_switch_config

    for attempt in range(1, DEADLOCK_ATTEMPTS + 1):
        with Session(engine) as session:
            try:
                data = backup_switch_config(
                    session, operator=operator, switch_id=switch_id, keys=keys,
                    now=clock(), ip_source=ip_source, conn_timeout=conn_timeout)
                session.commit()
                return data
            except Exception as exc:  # noqa: BLE001 —— 逐台隔离，一台失败不连坐
                session.rollback()
                if _is_deadlock(exc) and attempt < DEADLOCK_ATTEMPTS:
                    time.sleep(DEADLOCK_BACKOFF_SEC * attempt)
                    continue
                raise
    raise RuntimeError("unreachable")


def _failure(exc: BaseException) -> tuple[str, str]:
    """`(code, message)`。设备类原因用既有错误码（前端 `messages` 已有人话映射）；
    非预期异常只带异常类名，不把连接串 / 凭证塞进界面。"""
    from netpulse.errors import ApiError

    if isinstance(exc, ApiError):
        return exc.message, ""
    return "batch_internal", type(exc).__name__


def _work(task: dict, index: int, runner, started_mono: float) -> None:
    """一个工人：只更新自己那一格，绝不抛异常给 `as_completed`。"""
    with _LOCK:
        item = task["items"][index]
        item["state"] = RUNNING
        item["started_at"] = iso(utcnow())
        task["active"] += 1
        task["peak"] = max(task["peak"], task["active"])

    t0 = time.monotonic()
    try:
        data = runner(item["switch_id"])
        state = STORED if data.get("stored") else UNCHANGED
        patch = {
            "state": state,
            "code": "",
            "message": "",
            "size_bytes": data.get("size_bytes"),
            "checksum": data.get("checksum"),
        }
        counter = "stored" if state == STORED else "unchanged"
    except Exception as exc:  # noqa: BLE001 —— 单台失败要落到结果表里
        code, message = _failure(exc)
        patch = {"state": FAILED, "code": code, "message": message,
                 "size_bytes": None, "checksum": None}
        counter = "failed"
    duration = round(time.monotonic() - t0, 2)

    with _LOCK:
        item.update(patch)
        item["finished_at"] = iso(utcnow())
        item["duration_sec"] = duration
        task["done"] += 1
        task[counter] += 1
        task["active"] -= 1
        if task["state"] == STATE_RUNNING:
            task["elapsed_sec"] = round(time.monotonic() - started_mono, 1)


def _execute(task: dict, runner) -> None:
    started_mono = time.monotonic()
    total = len(task["items"])
    if total:
        with ThreadPoolExecutor(max_workers=task["concurrency"],
                                thread_name_prefix="backup") as pool:
            futures = [pool.submit(_work, task, i, runner, started_mono)
                       for i in range(total)]
            for future in as_completed(futures):
                # `_work` 自己吞掉所有异常；这里再兜一层，防止池本身出问题。
                try:
                    future.result()
                except Exception:  # noqa: BLE001
                    pass
    with _LOCK:
        task["state"] = STATE_FINISHED
        task["finished_at"] = iso(utcnow())
        task["elapsed_sec"] = round(time.monotonic() - started_mono, 1)
        task["active"] = 0
        task["_finished_mono"] = time.monotonic()
        global _RUNNING_ID
        if _RUNNING_ID == task["batch_id"]:
            _RUNNING_ID = None


def _gc() -> None:
    """清掉过期 / 超量的**已完成**批次；在 `_LOCK` 内调用。"""
    now_mono = time.monotonic()
    for key in [k for k, task in _TASKS.items()
                if task["state"] == STATE_FINISHED
                and now_mono - task.get("_finished_mono", now_mono) > TASK_TTL_SEC]:
        _TASKS.pop(key, None)
    while len(_TASKS) > MAX_TASKS:
        # 从最旧的**已完成**批次开始丢；在跑的那一张绝不回收。
        victims = [k for k, t in _TASKS.items() if t["state"] == STATE_FINISHED]
        if not victims:
            break
        _TASKS.pop(victims[0], None)


def start(*, targets: list[dict], scope: dict, concurrency: int,
          runner, operator: str, now=None) -> dict:
    """起一个批量备份并立刻返回初始快照。**不阻塞**：SSH 全在后台线程里。"""
    global _RUNNING_ID

    with _LOCK:
        _gc()
        if _RUNNING_ID is not None and _TASKS.get(_RUNNING_ID, {}).get("state") == STATE_RUNNING:
            raise BatchRunning(_RUNNING_ID)
        batch_id = uuid.uuid4().hex[:16]
        task = {
            "batch_id": batch_id,
            "state": STATE_RUNNING,
            "operator": operator,
            "started_at": iso(now or utcnow()),
            "finished_at": None,
            "elapsed_sec": 0.0,
            "concurrency": int(concurrency),
            "active": 0,
            "peak": 0,
            "total": len(targets),
            "done": 0,
            "stored": 0,
            "unchanged": 0,
            "failed": 0,
            "scope": copy.deepcopy(scope),
            "items": [{
                "switch_id": int(item["switch_id"]),
                "name": item["name"],
                "state": PENDING,
                "code": "",
                "message": "",
                "size_bytes": None,
                "checksum": None,
                "started_at": None,
                "finished_at": None,
                "duration_sec": None,
            } for item in targets],
        }
        _TASKS[batch_id] = task
        _RUNNING_ID = batch_id
        # 插入后再收一次：只在插入前收会让登记数长期停在 MAX_TASKS+1。
        _gc()
        thread = threading.Thread(target=_execute, args=(task, runner),
                                  daemon=True, name="backup-batch-" + batch_id)
    thread.start()
    return snapshot(batch_id)


def _public(task: dict) -> dict:
    """深拷贝 + 去掉内部字段；调用方改快照不会碰到任务本体。"""
    return copy.deepcopy({k: v for k, v in task.items() if not k.startswith("_")})


def snapshot(batch_id: str) -> dict | None:
    """一个批次的状态快照；不存在返回 None（端点转 404）。"""
    with _LOCK:
        task = _TASKS.get(batch_id)
        return _public(task) if task is not None else None


def running_id() -> str | None:
    """当前在跑的批次 ID；用于 POST 前置判重（避免写一条无用审计）。"""
    with _LOCK:
        if _RUNNING_ID is not None and _TASKS.get(_RUNNING_ID, {}).get("state") == STATE_RUNNING:
            return _RUNNING_ID
        return None


def current() -> dict | None:
    """最近一个批次（在跑的优先）。F5 之后界面靠它把进度接回来。"""
    with _LOCK:
        if _RUNNING_ID is not None and _RUNNING_ID in _TASKS:
            return _public(_TASKS[_RUNNING_ID])
        if not _TASKS:
            return None
        return _public(next(reversed(_TASKS.values())))


def reset_for_tests() -> None:
    """只给单测用：清空进程内状态，避免用例之间互相看见在跑的批次。"""
    global _RUNNING_ID
    with _LOCK:
        _TASKS.clear()
        _RUNNING_ID = None
