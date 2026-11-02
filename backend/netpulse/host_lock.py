"""per-host 锁：同一台交换机同时只允许一个会话（V7 §2.4）。

**为什么要有跨进程这一层**：3-1 之后 `fetch` 从工人池进来，进程内锁挡不住
「两个副本同时对同一台设备发 SNMP」。而 10-16 的并发实验已经证明设备的
agent 在并发下会被拖慢（逐台 P95 中位 +167%）——两副本各采一遍不是「多采无害」，
是**把设备侧打慢**。

**四条硬要求（§2.4 原文）**：

1. **锁的值是持有者标识，释放时核对标识**，避免误删别人的锁；
2. 租约 `LOCK_TTL` **必须大于「采集超时 + 一次时钟跳变窗口」**。原值
   `COLLECT_TIMEOUT_SEC + 15 = 75` 秒在 2026-10-26 实测会被 Docker/WSL2 的
   Redis 时钟跳变（116.7 秒）打穿——一轮丢 15/77 台。现取 **300 秒**；
3. **续租放在独立定时任务上，每 10 秒一次**，直到会话结束——
   **执行 SNMP / Netmiko 的线程不负责续租**（那条线程正卡在 socket 上）；
4. **续租失败就停止写设备**。锁过期之后别的进程可能已经拿到同一台，
   这时继续下发就是两台同时写一台设备。

**不允许「会话还活着、锁已经过期」**（V6-P1-9）：所以续租失败时**先停**
再报，而不是报完继续干。
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from dataclasses import dataclass, field

from netpulse.errors import StoreDown

# 键前缀。与 `stores.py` 的 `netpulse:COLLECT_REPLICAS` 同一套命名。
LOCK_KEY_PREFIX = "netpulse:hostlock"
# 轮次号键。§4.3.9 的旁路列降频按轮错开，跨进程时轮次号必须跨进程。
ROUND_SEQ_KEY = "netpulse:round_seq"

# §2.4：租约**必须大于「采集超时 + 一次时钟跳变窗口」**。
# 原值 75（= COLLECT_TIMEOUT_SEC 60 + 15）在 2026-10-26 被证实会被打穿：
# 这台开发机的 Redis（Docker Desktop / WSL2）时钟比宿主慢 **116.7 秒**、周期性回跳，
# 而 Redis 的 TTL 按**绝对时间**算 —— 一次前跳 116.7s > 75s 就让所有 hostlock 键
# 同时过期，一轮丢 15/77 台（`per-host lock renew failed`）。
# 取 300 > 116.7 + 60，留余量；续租每 10 秒，正常不会被误释放。
# 代价：持锁进程崩溃后锁最多占 5 分钟才自动释放（单副本无感，多副本故障恢复变慢）。
# ⚠ 若将来调大 COLLECT_TIMEOUT_SEC，必须复核 300 > 超时 + 跳变窗口。
LOCK_TTL_SEC = 300
# §2.4：续租每 10 秒一次。
RENEW_INTERVAL_SEC = 10.0


# 释放：只有 key 的值仍是自己才删。
# **不比对就 DEL 是数据损坏级错误**——续租失败之后锁可能已被别人拿走，
# 这时 DEL 掉的是别人的锁，于是两台设备同时被采集。
_RELEASE_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
else
  return 0
end
"""

# 续租：只有 key 的值仍是自己才延长租约。
# 同理，比对失败就返回 0，**不能给别人的锁续命**。
_RENEW_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('expire', KEYS[1], ARGV[2])
else
  return 0
end
"""


def _key(switch_id: int) -> str:
    return f"{LOCK_KEY_PREFIX}:{int(switch_id)}"


@dataclass
class LockHandle:
    """一把锁的持有权。`owner` 是持有者标识（进程 + 随机后缀）。"""

    switch_id: int
    owner: str
    acquired_at: float = field(default_factory=time.monotonic)


class HostLock:
    """per-host 锁的接口。`renew_failed` 是「续租失败就停止写设备」的信号位。"""

    def try_acquire(self, switch_id: int) -> bool:
        raise NotImplementedError

    def release(self, switch_id: int) -> None:
        raise NotImplementedError

    def renew(self, switch_id: int) -> bool:
        """续租。返回 False 表示**这把锁已经不是自己的了**。"""
        raise NotImplementedError

    def owner(self, switch_id: int) -> str:
        raise NotImplementedError

    # ---- 下面两个给「停止写设备」的判定用 ----

    def renew_failed(self, switch_id: int) -> bool:
        """这把锁的续租是否已经失败过。**失败过就要停**，不能只看当前这一次。"""
        return False


class MemoryHostLock(HostLock):
    """同一进程里一台交换机同时只跑一轮。锁不到记 drop，不当成采集失败。

    **这是 Redis 不可用时的回退**：它只挡得住本进程。回退时**读可以继续**
    （多读一遍只是浪费），**写必须停**（见 `RedisHostLock.degraded`）。
    """

    def __init__(self):
        self._held: dict[int, LockHandle] = {}
        self._lock = threading.Lock()

    def try_acquire(self, switch_id: int) -> bool:
        with self._lock:
            if switch_id in self._held:
                return False
            self._held[switch_id] = LockHandle(switch_id, owner=_new_owner())
            return True

    def release(self, switch_id: int) -> None:
        with self._lock:
            self._held.pop(switch_id, None)

    def renew(self, switch_id: int) -> bool:
        with self._lock:
            return switch_id in self._held

    def owner(self, switch_id: int) -> str:
        with self._lock:
            handle = self._held.get(switch_id)
            return handle.owner if handle else ""


def _new_owner() -> str:
    """持有者标识。**进程 + 随机后缀**：进程标识只是便于排查，
    随机后缀才是「两把同名锁」能区分开的原因。"""
    return f"{os.getpid()}-{uuid.uuid4().hex[:12]}"


class RedisHostLock(HostLock):
    """Redis 实现的 per-host 锁。**比对持有者标识**才续租、才释放（§2.4 第 1 条）。

    `client` 是 `redis.Redis` 之类的客户端。**Redis 不可用时抛 `StoreDown`**，
    由调用方决定是回落还是拒绝——**本类自己不静默放行**。

    **★ owner 必须用「自己拿到锁时那一个」，不能现读 Redis。**
    现读会出这个错：续租失败之后锁已经被别人拿走，
    现读拿到的是**别人的 owner**，拿它去 `DEL` 就是**删掉别人的锁**——
    于是两台设备同时被采集。§2.4 第 1 条说「释放时核对标识」，
    核对的正是「我当初拿到的那个标识」。
    """

    def __init__(self, client, *, ttl_sec: int = LOCK_TTL_SEC):
        self.client = client
        self.ttl_sec = int(ttl_sec)
        self._failed: set[int] = set()
        self._owners: dict[int, str] = {}
        self._lock = threading.Lock()

    def try_acquire(self, switch_id: int) -> bool:
        owner = _new_owner()
        try:
            ok = bool(self.client.set(_key(switch_id), owner, nx=True, ex=self.ttl_sec))
        except Exception as exc:  # noqa: BLE001
            raise StoreDown(str(exc.__class__.__name__)) from exc
        if ok:
            with self._lock:
                self._owners[switch_id] = owner
                self._failed.discard(switch_id)
        return ok

    def release(self, switch_id: int) -> None:
        owner = self.owner(switch_id)
        try:
            if owner:
                self.client.eval(_RELEASE_LUA, 1, _key(switch_id), owner)
        except Exception as exc:  # noqa: BLE001
            raise StoreDown(str(exc.__class__.__name__)) from exc
        finally:
            with self._lock:
                self._owners.pop(switch_id, None)
                self._failed.discard(switch_id)

    def renew(self, switch_id: int) -> bool:
        """续租。**失败就是失败**——比对不上说明锁已经不是自己的了。"""
        owner = self.owner(switch_id)
        if not owner:
            with self._lock:
                self._failed.add(switch_id)
            return False
        try:
            result = self.client.eval(_RENEW_LUA, 1, _key(switch_id), owner, self.ttl_sec)
        except Exception as exc:  # noqa: BLE001
            raise StoreDown(str(exc.__class__.__name__)) from exc
        ok = bool(result)
        if not ok:
            with self._lock:
                self._failed.add(switch_id)
        return ok

    def owner(self, switch_id: int) -> str:
        """**自己当初拿到的那个 owner**（本地记着），不是 Redis 里的当前值。

        没拿过就返回空串——比对必然失败，释放与续租都拒绝。
        """
        with self._lock:
            return self._owners.get(switch_id, "")

    def renew_failed(self, switch_id: int) -> bool:
        with self._lock:
            return switch_id in self._failed


class Renewer:
    """**独立的续租定时任务**（§2.4 第 3 条）。

    「独立」是硬要求：执行 SNMP / Netmiko 的线程正卡在 socket 上，
    指望它每 10 秒醒一次续租，等于指望网络调用会自己返回。

    它跑在一个后台线程里，扫自己持有的锁逐个续租。**续租失败就记下来**，
    由取数方在写设备前查 `renew_failed`（§2.4 第 4 条）。
    """

    def __init__(self, lock: HostLock, *, interval_sec: float = RENEW_INTERVAL_SEC):
        self.lock = lock
        self.interval_sec = float(interval_sec)
        self._held: set[int] = set()
        self._guard = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.renew_failures: list[int] = []

    def track(self, switch_id: int) -> None:
        with self._guard:
            self._held.add(switch_id)

    def untrack(self, switch_id: int) -> None:
        with self._guard:
            self._held.discard(switch_id)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="lock-renew",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_sec):
            with self._guard:
                targets = sorted(self._held)
            for switch_id in targets:
                try:
                    ok = self.lock.renew(switch_id)
                except StoreDown:
                    # Redis 断了：这次算失败，但**不退出循环**——
                    # Redis 恢复后下一轮就能续上。
                    ok = False
                if not ok:
                    self.renew_failures.append(switch_id)
                    # 失败只记一次，别把列表刷爆
                    with self._guard:
                        self._held.discard(switch_id)


#: 按 URL 复用的客户端。**不要每次调用新建**（2026-11-02 实测的 fd 泄漏）。
_CLIENTS: dict[str, object] = {}
_CLIENTS_GUARD = threading.Lock()


def redis_client(url: str | None = None):
    """取一个 Redis 客户端（**按 URL 复用**）。**连不上不抛**，返回 None 让调用方决定怎么办。

    造客户端与 ping 是两件事：这里只造，**不连**——真正用的时候才暴露连接问题，
    免得应用启动就被 Redis 拖住。

    **必须复用**：原先每次调用都 `redis.Redis.from_url()` 新建一个客户端，而没有任何
    调用方关闭它。redis-py 的连接池与连接互相引用成环，只能靠循环 GC 回收；进程越闲
    回收越稀，于是连接持续累积——2026-11-02 在 worker 上实测到 1616 轮攒下 **1022 个
    ESTAB → 127.0.0.1:6379** 的 socket，撞上 systemd 缺省 `LimitNOFILE=1024` 后每一轮
    77 台全记 `[Errno 24] Too many open files`（`task_runs` 4379/4380/4381）。
    抬高 fd 上限只是止血，**这条复用才是修复**。
    """
    target = url or os.environ.get("NETPULSE_REDIS_URL") or "redis://127.0.0.1:6379/0"
    cached = _CLIENTS.get(target)
    if cached is not None:
        return cached
    try:
        import redis
    except ImportError:  # pragma: no cover —— 锁版本依赖里有 redis
        return None
    try:
        client = redis.Redis.from_url(target, socket_connect_timeout=2,
                                      socket_timeout=5)
    except Exception:  # noqa: BLE001
        return None
    with _CLIENTS_GUARD:
        return _CLIENTS.setdefault(target, client)


# 锁模式的开关。
#
# `redis`（默认）：进程内 + Redis 两层，跨副本安全。
# `memory`：只用进程内锁——**只在单副本部署下安全**，是 Redis 出问题时的退路。
#
# **没有 `off`**：没有锁就是「两台设备同时被写」的可能（数据损坏级），
# 不给这条路。**降级只有一个方向，而且降级会被记进轮次结果。**
LOCK_MODE_ENV = "NETPULSE_HOST_LOCK"
LOCK_MODES = ("redis", "memory")


def lock_mode() -> str:
    """当前锁模式。**认不出的值按 `redis` 处理**（更安全的一边）。"""
    raw = (os.environ.get(LOCK_MODE_ENV) or "redis").strip().lower()
    return raw if raw in LOCK_MODES else "redis"


def next_round_seq(client) -> int | None:
    """跨进程的轮次号（§4.3.9）。

    用 Redis `INCR`：多副本下每个进程拿到的是**同一个序列**，
    于是「这一轮谁采哪一档」在全局是一致的——**降频的错开不会被两套序列打乱**。

    Redis 不可用时返回 None，调用方回落到进程内计数（那一刻多副本的
    精确性保证不成立，V7 §4.3.9 的边界一已记）。
    """
    if client is None:
        return None
    try:
        return int(client.incr(ROUND_SEQ_KEY))
    except Exception:  # noqa: BLE001
        return None


# 一轮采集的全局互斥。**与 per-host 锁不同**：它挡的是「两轮采集同时跑」。
ROUND_LOCK_KEY = "netpulse:collect:round"


class RoundLock:
    """一轮采集的全局互斥（跨进程）。手工轮与 beat 轮**共用**它。

    **为什么必须有**：手工轮跑在 Web 进程、beat 轮跑在 Celery worker 进程，
    **两者之间没有共享的进程内状态**——`runtime.gate` 每次 `run_collect_round`
    都是新建的，**手工轮的 barrier 挡不住 beat 轮**。
    而两轮同时跑的后果不是「多采一遍」：**同一轮的 MAC 数据会被算两次**，
    `miss_rounds` 推进两次 → **在线终端被误判离线**（§4.5）。

    **降级**：Redis 不可用时回落进程内锁——**只在单副本部署下安全**，
    这与 per-host 锁的降级是同一条纪律。
    """

    def __init__(self, client=None):
        self.client = client
        self._owner = ""
        self._held = False
        self._guard = threading.Lock()

    def try_acquire(self, ttl_sec: int = 180) -> bool:
        """拿这一轮的全局锁。拿不到就是「上一轮还在跑」。"""
        if self.client is None:
            with self._guard:
                if self._held:
                    return False
                self._held = True
                self._owner = _new_owner()
            return True
        owner = _new_owner()
        try:
            ok = bool(self.client.set(ROUND_LOCK_KEY, owner, nx=True, ex=int(ttl_sec)))
        except Exception:  # noqa: BLE001 —— Redis 不可用：回落进程内锁
            return self._fallback_acquire()
        if ok:
            with self._guard:
                self._owner = owner
                self._held = True
            return True
        return False

    def _fallback_acquire(self) -> bool:
        with self._guard:
            if self._held:
                return False
            self._held = True
            self._owner = _new_owner()
        return True

    def release(self) -> None:
        with self._guard:
            owner = self._owner
            self._owner = ""
            self._held = False
        if self.client is None or not owner:
            return
        try:
            self.client.eval(_RELEASE_LUA, 1, ROUND_LOCK_KEY, owner)
        except Exception:  # noqa: BLE001
            # 释放失败（Redis 断了）不影响本进程：锁会自己过期。
            pass


# 进程内的一轮互斥单例。**手工轮与 beat 轮共用它**（同一个进程内）。
_PROCESS_ROUND_LOCK = RoundLock()


def process_round_lock() -> RoundLock:
    """进程内的一轮互斥。**Redis 不可用时的兜底**。"""
    return _PROCESS_ROUND_LOCK
