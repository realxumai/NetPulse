"""手工触发一轮采集。见计划 2-2 与 V7 §2.1。

与 beat 的关系：这里**不注册 beat、不写 `COLLECT_REPLICAS`**，只是把
`run_collect_round` 放到后台线程跑一次。互斥只在本进程内成立——跨进程的并发
由 `SNMP_COLLECT_ENABLED`（默认关）保证：beat 不注册时不会有第二轮在跑。
**不要把这个进程内的锁当成跨进程锁**，多副本部署时要换成 Redis 锁（与 §5.5
的按票据锁同一套写法），这一版明确不做。

为什么用线程：整轮是同步 I/O（SNMP，遇到 `cli` 设备还可能开一次 SSH），
几十台要几分钟；跑在事件循环上会把整个服务卡死。与 `probe-mac-source` 用
`run_in_threadpool` 是同一个理由，区别是这里**不能等结果**——请求要立刻返回
`round_id`，前端再轮询进度。
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from netpulse.collect_health import round_lease_sec
from netpulse.collect_store import collect_targets
from netpulse.errors import ApiError


class ManualCollector:
    """进程内的手工轮状态机。同一时刻只允许一轮。

    **两把锁（2026-10-22，W2-4）**：
    ① 本类的 `_lock` —— 同一进程内**手工轮**之间的互斥（原有）；
    ② **跨进程的全局轮次锁**（`host_lock.RoundLock`）—— 手工轮与 **beat 轮**之间的互斥。

    ② 是必需的：beat 轮跑在 Celery worker 进程，**与本进程不共享任何状态**
    （`runtime.gate` 每次 `run_collect_round` 都是新建的），
    而两轮同时跑的后果不是「多采一遍」——**同一轮数据被算两次**，
    `miss_rounds` 推进两次 → **在线终端被误判离线**（§4.5）。
    """

    def __init__(self, engine, keys, runner=None, round_lock=None):
        self._engine = engine
        self._keys = keys
        # 单测注入假 runner；生产不传，走 `run_collect_round`。
        self._runner = runner
        self._lock = threading.Lock()
        # **跨进程的一轮互斥**。默认用进程内的那个（Redis 不可用时的兜底），
        # 生产上由 `create_app` 换成带 Redis 的实例。
        self._round_lock = round_lock
        self._state: dict = {
            "running": False,
            "round_id": None,
            "started_at": None,
            "finished_at": None,
            "total": 0,
            "done": 0,
            "phase": "idle",
            "current_switch_id": None,
            "error": None,
            "result": None,
        }

    def start(self, *, operator: str, ip_source: str | None = None,
              now: datetime | None = None) -> dict:
        moment = now or datetime.now(timezone.utc)
        round_id = "manual-" + moment.strftime("%Y%m%dT%H%M%S%f")
        with self._lock:
            if self._state.get("running"):
                # 上一轮还在跑：不排队、不叠加。排队会让操作者以为点两下跑两轮。
                raise ApiError(409, "round_busy")
            self._state = {
                "running": True,
                "round_id": round_id,
                "started_at": moment,
                "finished_at": None,
                "total": 0,
                "done": 0,
                "phase": "starting",
                "current_switch_id": None,
                "error": None,
                "result": None,
            }
        threading.Thread(
            target=self._run, args=(round_id, moment, operator, ip_source),
            daemon=True, name=f"manual-collect-{round_id}",
        ).start()
        return {"round_id": round_id, "started": True}

    def status(self) -> dict:
        with self._lock:
            return dict(self._state)

    def _progress(self, info: dict) -> None:
        with self._lock:
            phase = info.get("phase")
            if phase == "mac_done":
                # **按完成计数**：3-1 之后同时有多台在取数，按「开始」计（旧写法）
                # 会在取数还早着的时候就报满 77/77。成功与否仍由结果摘要给。
                self._state["done"] = int(self._state.get("done") or 0) + 1
                phase = "mac"
            self._state["phase"] = phase
            self._state["current_switch_id"] = info.get("switch_id")

    def _run(self, round_id: str, moment: datetime, operator: str,
             ip_source: str | None) -> None:
        from netpulse.services import _audit

        # **跨进程的一轮互斥**：beat 轮可能正在跑。拿不到就整轮不跑，
        # 状态写成 `round_busy`——**不排队、不叠加**。
        lock = self._round_lock
        if lock is None:
            from netpulse.host_lock import process_round_lock

            lock = process_round_lock()
        from netpulse.stores import configured_period

        # **与 beat 轮同一个租约口径**（2026-11-02，V7 §5.6 ①）。
        # 这里**只有 `engine` 没有 `session`**：本函数的顺序是先拿锁、再开 Session，
        # 所以走 `engine=` 分支临时开一个只读会话；读不到上界时函数自己退回
        # `max(180, 2×P)`，**不会让手工轮因为库抖一下就跑不起来**。
        ttl = round_lease_sec(configured_period(), engine=self._engine)
        if not lock.try_acquire(ttl):
            with self._lock:
                self._state["running"] = False
                self._state["phase"] = "done"
                self._state["error"] = "round_busy"
                self._state["result"] = {"dispatched": False, "reason": "round_busy"}
            return
        try:
            with Session(self._engine) as session:
                targets = collect_targets(session)
                with self._lock:
                    self._state["total"] = len(targets)
                runner = self._runner
                if runner is None:
                    from netpulse.collect_worker import run_collect_round

                    runner = run_collect_round
                result = runner(
                    session, now=moment, keys=self._keys,
                    round_id=round_id, on_progress=self._progress,
                    # **把锁交给这一轮**（与 beat 入口同一条接线，2026-11-02）：
                    # 轮里续租失败要能挡住 `enforce` 投递。缺省 `None` 时
                    # `run_collect_round` 不做这道闸，离线夹具不受影响。
                    round_lock=lock,
                )
                outcome = result.get("outcome")
                summary = {
                    "dispatched": bool(result.get("dispatched")),
                    "reason": result.get("reason"),
                    "counts": outcome.counts() if outcome is not None else {},
                    "settled": bool(outcome is not None and outcome.settled is not None),
                    "task_run": result.get("task_run"),
                }
                _audit(
                    session, operator, "collect.manual", "collect_round", round_id,
                    {"reason": summary["reason"], "counts": summary["counts"],
                     "sends": False},
                    datetime.now(timezone.utc), ip_source,
                )
                session.commit()
                with self._lock:
                    self._state["result"] = summary
        except Exception as exc:                   # noqa: BLE001
            with self._lock:
                self._state["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            lock.release()
            with self._lock:
                self._state["running"] = False
                self._state["phase"] = "done"
                self._state["finished_at"] = datetime.now(timezone.utc)
