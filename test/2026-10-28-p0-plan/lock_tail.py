"""P0-2：per-host 锁的开销、争抢与尾延迟实测（V7 §2.4、§15.2 第 3 项）。

════════════════════════════════════════════════════════════════════════
先说必须放在结论最前面的一件事：**§15.2 第 3 项的判据测的是不存在的行为**
════════════════════════════════════════════════════════════════════════

计划里抄的判据是 `p99(锁等待) + max(单台持锁) ≤ COLLECT_TIMEOUT_SEC`，
它隐含「拿不到锁会等」。读代码核实，三处一致：

- `host_lock.py:167 RedisHostLock.try_acquire()` —— `SET key owner NX EX ttl`，
  **一次往返，拿不到立即返回 False**，没有等待、重试或退避；
- `collect_worker.py:388` 拿不到就 `raise FetchNotReady("per-host lock busy")`
  —— 这台**本轮直接放弃**，不排队；
- `collect_worker.py:924` 写侧同理，拿不到记 `result='skipped'` +
  `reason='host_lock_busy'`，**不下发**。

所以**「锁等待尾延迟」这个量在本产品里没有定义**。照字面去测只能测出一个我自己
造的阻塞路径，再把它的数字回填 V7 —— 那是拿探针的错当设备的错（AGENTS.md
「先查探针」的同款）。**改成测四个真实存在的量：**

| # | 测什么 | 为什么它才是 §15.2-3 关心的东西 |
|---|---|---|
| E1 | **锁操作固有开销**：`acquire` / `renew` / `release` 单次往返分布（77 键） | 唯一会计入每轮的锁成本：一轮 = 77 × (1 acquire + n renew + 1 release) |
| E2 | **争抢 → 漏采率**：三种形态（单副本 / 双副本两轮重叠 / 采集轮 + 下发抢锁） | busy 的代价不是延迟而是**这轮少采一台**、或**这次不下发**。要量的是发生率 |
| E3 | **续租线程扫全表的单遍耗时**（串行循环 ⇒ 台数越多单遍越长） | **这才是本设计里真实存在的尾延迟**：§2.4 第 3 条要求独立定时任务每 10 秒续租，若单遍 > 10 秒节拍就失守 |
| E4 | **安全性质**（非性能）：错 owner 的 release/renew 必须无效、持有者消失后 TTL 自动让位、全局轮次锁非阻塞、TTL 是否覆盖「超时 + 时钟跳变」 | §2.4 第 1、2 条。性能判错浪费机器，**这几条判错是「两台同时写一台设备」** |

════════════════════════════════════════════════════════════════════════
口径纪律
════════════════════════════════════════════════════════════════════════

| 纪律 | 依据 |
|---|---|
| 持锁时长重发达梦 `task_runs.message.per_switch_sec` 的**真实逐台值**（`mac + side`），**不自造分布、不压缩时长** | §2.1；压缩会让「每 10 秒续租」与持锁时长的比例失真，而该比例正是 §2.4 第 3 条的立论依据 |
| 只用 `RedisHostLock`，**不用 `MemoryHostLock`** | §2.4 要跨进程；进程内锁无网络往返，测它得不到投产信息 |
| memory 锁轮次与 redis 锁轮次**永不同时出现在同一批统计里** | 已有对照：memory 轮中位 62.65s vs redis 轮 104.85s，**但 10-26 08:31 的 redis 轮只要 63–64 秒**——那 42 秒不能归因给锁。锁成本必须单独量，本脚本就是为此 |
| 分位数一律 nearest-rank，**不与中位数互串** | AGENTS.md 统计量那条 |
| Redis 用**独立 db（默认 9）**，开始前断言该 db 为空，结束只删自己建的键 | db0 的 `netpulse:round_seq`（当前 2）**是生产进程在用的键**，碰到等于打乱 §4.3.9 的降频错开 |
| E4 ② 直接改 `_owners` 塞一个别人的标识 —— 这是**白盒**，因为它模拟的是真实场景「锁已被别人拿走，我手上还留着旧 owner」；不塞就永远走不到 Lua 比对那一支，只会测到本地 bookkeeping 的短路 | §2.4 第 1 条核对的是「我当初拿到的那个标识」 |
| 不连设备、不发命令、不写业务库 | 本轮红线 |

════════════════════════════════════════════════════════════════════════
顺带要核的一条环境事实：`LOCK_TTL_SEC=300` 的前提变了没有
════════════════════════════════════════════════════════════════════════
300 秒的**唯一理由**是 Windows/Docker-WSL2 那台 Redis 时钟比宿主慢 116.7 秒、
周期性回跳（§2.4 第 2 条）。2026-10-28 已迁到 Linux —— 所以本脚本会**重测应用
与 Redis 的时钟差**，用来判断「300」这个余量在今天是否还必要（结论只报事实，
改不改值属拍板项，本轮不擅改）。

怎么跑：
    cd /opt/test/NetPulse/backend && .venv/bin/python \
        ../test/2026-10-28-p0-plan/lock_tail.py
    # 可选 NETPULSE_TEST_REDIS_DB=9（必须换成空库），COLLECT_REPLICAS_SIM=19
"""
import heapq
import json
import math
import os
import random
import statistics
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # GBK 控制台会打掉汇总

import redis as redis_lib  # noqa: E402
from sqlalchemy import text  # noqa: E402

import netpulse.dm_dialect  # noqa: F401,E402  注册 DM 方言，否则 create_engine 认不出
from netpulse.db import make_engine  # noqa: E402
from netpulse.host_lock import (  # noqa: E402
    LOCK_KEY_PREFIX,
    LOCK_TTL_SEC,
    RENEW_INTERVAL_SEC,
    RedisHostLock,
    Renewer,
    RoundLock,
)
from netpulse.load_inject import COLLECT_TIMEOUT_SEC  # noqa: E402

TEST_DB = int(os.environ.get("NETPULSE_TEST_REDIS_DB", "9"))
W_SIM = int(os.environ.get("COLLECT_REPLICAS_SIM", "19"))
SEED = 20261028
LOCK_KEY_TMPL = f"{LOCK_KEY_PREFIX}:{{}}"      # 与生产逐字同名，只靠 db 隔离


def nearest_rank(values, q):
    """nearest-rank 分位数：第 max(1, ceil(q·n)) 个。**与中位数不是一回事。**"""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(1, math.ceil(q * len(ordered))) - 1]


def dist(values, prefix=""):
    """锁的往返在毫秒级，**保留 4 位**——两位会把 p50 和 p99 压成同一个数。"""
    if not values:
        return {f"{prefix}n": 0}
    return {
        f"{prefix}n": len(values),
        f"{prefix}mean": round(statistics.fmean(values), 4),
        f"{prefix}p50": round(nearest_rank(values, 0.50), 4),
        f"{prefix}p95": round(nearest_rank(values, 0.95), 4),
        f"{prefix}p99": round(nearest_rank(values, 0.99), 4),
        f"{prefix}max": round(max(values), 4),
    }


# ══════════════════════════════════════════════════════════════════════
# 0) 环境事实：Redis 可达性 + 应用与 Redis 的时钟差
# ══════════════════════════════════════════════════════════════════════
def check_env(client):
    info = client.info("server")
    samples = []
    for _ in range(6):
        sec, usec = client.time()
        samples.append(sec + usec / 1e6 - time.time())
        time.sleep(0.15)
    return {
        "redis_version": info["redis_version"],
        "redis_uptime_days": info["uptime_in_days"],
        "evicted_keys": client.info("stats").get("evicted_keys"),
        "test_db": TEST_DB,
        "app_minus_redis_sec": {
            "min": round(min(samples), 4),
            "max": round(max(samples), 4),
            "spread": round(max(samples) - min(samples), 4),
        },
        "max_abs_skew_sec": round(max(abs(s) for s in samples), 4),
        "lock_ttl_sec": LOCK_TTL_SEC,
        "renew_interval_sec": RENEW_INTERVAL_SEC,
        "collect_timeout_sec": COLLECT_TIMEOUT_SEC,
    }


# ══════════════════════════════════════════════════════════════════════
# 1) 真实持锁时长：从达梦读，不自造
# ══════════════════════════════════════════════════════════════════════
def t_round(entry):
    """§2.1：一台一个周期占用工人的秒数 = `mac + side`。
    `per_switch_sec` 的值是 dict 不是标量（实测 `{"mac":3.902,"side":6.107}`）；
    该轮没采旁路列时 `side` 可能为 None → 按 0 计（降频档位下本来就不采）。

    ★ **这一条只用于占用工人的时长，不用于持锁时长**，见 `lock_hold()`。
    """
    return float(entry["mac"]) + float(entry.get("side") or 0.0)


def lock_hold(entry):
    """**锁的真实覆盖段 = MAC 段，不是 `T_round`。**

    读代码得到的，不是假设：
    - `collect_worker.py:388` 在 `_walk_mac` 之前 `try_acquire`，
      `:419 finally: lock.release(...)` —— 一个 `fetch_switch` 的生命周期
      就是「MAC walk（+ CLI 回退）」，`COLLECT_TIMEOUT_SEC` 也只包这一次；
    - `collect_worker.py:1148` 的 `collect_side_blobs(...)` **签名里没有 `lock` 参数**，
      旁路列整段**不拿 per-host 锁**。
    所以按 `mac + side` 重放会把锁的覆盖范围测大（本脚本第一版就踩了），
    争抢率会变成上界而不是实测。**这一处更正属 §2.4 的事实更正，要回写 V7。**
    """
    return float(entry["mac"])


def load_real_data():
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with engine.connect() as conn:
        rows = conn.execute(text(
            "select id, started_at, message from task_runs order by id")).fetchall()
        sw = conn.execute(text(
            "select id from switches where vendor='huawei' and is_active = 1 order by id"
        )).fetchall()
    rounds = []
    for rid, started, msg in rows:
        try:
            d = json.loads(msg or "{}")
        except Exception:
            continue
        per = d.get("per_switch_sec") or {}
        if not per:
            continue
        rounds.append({"id": rid, "started": str(started), "wall": d.get("duration_sec"),
                       "lock": d.get("lock_mode"),
                       "round": {int(k): t_round(v) for k, v in per.items()},
                       "mac": {int(k): lock_hold(v) for k, v in per.items()}})
    return rounds, [int(r[0]) for r in sw]


# ══════════════════════════════════════════════════════════════════════
# E1：锁操作固有开销（空闲单次往返）
# ══════════════════════════════════════════════════════════════════════
def measure_roundtrip_costs(client, switch_ids):
    """逐个测 acquire / renew / release 的单次往返。

    **测前断言键不存在、测后断言键已没了**——否则「release 的耗时」可能测的是
    一次空操作，会让 release 看起来比真实便宜。
    `acquire_busy` 是**同一台已被自己持有时再 acquire 一次**的耗时，
    即生产里 busy 跳过那条路径的实际成本（一次往返，不含等待）。
    """
    out = {"acquire": [], "renew": [], "release": [], "acquire_busy": []}
    for sid in switch_ids:
        key = LOCK_KEY_TMPL.format(sid)
        lock = RedisHostLock(client)              # 每把锁一个实例 = 一个独立持有者
        assert client.get(key) is None, f"db{TEST_DB} 里 {sid} 已有锁，口径被污染"

        t0 = time.perf_counter(); ok = lock.try_acquire(sid)
        out["acquire"].append(time.perf_counter() - t0)
        assert ok

        t0 = time.perf_counter(); ok = lock.renew(sid)
        out["renew"].append(time.perf_counter() - t0)
        assert ok

        t0 = time.perf_counter(); busy = lock.try_acquire(sid)
        out["acquire_busy"].append(time.perf_counter() - t0)
        assert busy is False

        t0 = time.perf_counter(); lock.release(sid)
        out["release"].append(time.perf_counter() - t0)
        assert client.get(key) is None, "release 之后键还在 = 没删掉，生产会永久占锁"
    return out


# ══════════════════════════════════════════════════════════════════════
# E2 / E3：重放真实一轮，测争抢与续租
# ══════════════════════════════════════════════════════════════════════
class ReplicaSim:
    """**一个进程**的采集轮：自己的 RedisHostLock 实例 + 自己的 Renewer。

    两个实例同时对同一批 77 台 = §2.4 要挡的那个场景（3-1 之后 fetch 从工人池
    进来，进程内锁挡不住跨进程）。**不做真 SNMP**：持锁时长重发达梦里的真实值。
    """

    def __init__(self, client, durations, worker_count, name, shuffle=True):
        self.name = name
        self.shuffle = shuffle
        self.lock = RedisHostLock(client)
        self.durations = durations
        self.worker_count = worker_count
        # 包一层计时：Renewer._loop 调的是 self.lock.renew，实例属性在调用时才解析，
        # 所以这个包裹能拿到**真实续租节拍**，而不是我另算一遍。
        self._raw_renew = self.lock.renew
        self.renew_events = []            # [(wall_ts, dt, ok)]
        self.lock.renew = self._timed_renew
        self.renewer = Renewer(self.lock, interval_sec=RENEW_INTERVAL_SEC)
        self.ok_ids, self.busy_ids, self.acquire_lat = [], [], []
        self.held = []
        self.worker_loads = {}
        self._guard = threading.Lock()
        self.wall = None

    def _timed_renew(self, switch_id):
        t0 = time.perf_counter()
        ok = self._raw_renew(switch_id)
        self.renew_events.append((time.time(), time.perf_counter() - t0, ok))
        return ok

    def run(self):
        self.renewer.start()
        items = list(self.durations.items())
        order = list(range(len(items)))
        if self.shuffle:
            random.shuffle(order)             # 全局 random 由调用方播种 → 可复现
        cursor = [0]
        c_guard = threading.Lock()
        w_guard = threading.Lock()

        def worker():
            me = threading.current_thread().name
            while True:
                with c_guard:
                    if cursor[0] >= len(order):
                        return
                    sid, hold = items[order[cursor[0]]]
                    cursor[0] += 1
                t0 = time.perf_counter()
                ok = self.lock.try_acquire(sid)
                dt = time.perf_counter() - t0
                with self._guard:
                    self.acquire_lat.append(dt)
                    if ok:
                        self.ok_ids.append(sid)
                    else:
                        self.busy_ids.append(sid)
                if not ok:
                    continue                  # 生产语义：busy 就跳过本轮这台，**不等**
                self.renewer.track(sid)
                # ★ 记到**这台工人**的累计负载上。这是「负载不均」的直接测量，
                #   不用从墙钟反推（墙钟里混着 Redis 往返与线程调度）。
                with w_guard:
                    self.worker_loads[me] = self.worker_loads.get(me, 0.0) + hold
                time.sleep(hold)              # 重放真实持锁时长
                self.renewer.untrack(sid)
                with self._guard:
                    self.held.append(hold)
                self.lock.release(sid)

        threads = [threading.Thread(target=worker, daemon=True)
                   for _ in range(self.worker_count)]
        t0 = time.perf_counter()
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=900)
        self.wall = time.perf_counter() - t0
        self.renewer.stop()

    def sweeps(self):
        """把逐条续租按「间隔 > 1 秒」切成遍。`Renewer._loop` 是**串行**扫 held 集合，
        所以同一遍内的续租事件几乎背靠背，遍与遍之间隔 ~10 秒——切得开。"""
        ev = sorted(self.renew_events)
        if not ev:
            return {"sweeps_n": 0}
        groups, cur = [], [ev[0]]
        for prev, item in zip(ev, ev[1:]):
            if item[0] - prev[0] > 1.0:
                groups.append(cur)
                cur = []
            cur.append(item)
        groups.append(cur)
        spans = [g[-1][0] - g[0][0] for g in groups if len(g) > 1]
        counts = [len(g) for g in groups]
        return {
            "sweeps_n": len(groups),
            "renews_per_sweep_max": max(counts),
            "sweep_span_sec": dist(spans) if spans else {"n": 0},
            "renew_latency_sec": dist([e[1] for e in ev]),
            "renew_failures_n": sum(1 for e in ev if not e[2]),
            "renewer_reported_failures": self.renewer.renew_failures,
            # §2.4 第 3 条的硬约束：单遍必须远小于 10 秒节拍
            "sweep_span_max_vs_interval": {
                "sweep_max": round(max(spans), 4) if spans else None,
                "interval": RENEW_INTERVAL_SEC,
                "ok": (max(spans) < RENEW_INTERVAL_SEC) if spans else None,
            },
        }


def replay(client, durations, n_replicas, name, enforce_hosts=0, enforce_at_sec=20.0):
    """n_replicas 个独立持有者同时重放一轮。
    enforce_hosts>0 时，另外起一个「下发线程」在 enforce_at_sec 秒抢这么多台，
    模拟 §5.6.1 的 `try_acquire_for_write` 与采集轮争抢。"""
    sims = [ReplicaSim(client, durations, W_SIM, f"{name}#{i}") for i in range(n_replicas)]
    barrier = threading.Barrier(n_replicas + (1 if enforce_hosts else 0))
    enforce_log = {"tried": 0, "busy": 0, "lat": [], "hit_ids": []}
    e_guard = threading.Lock()

    def enforce_thread():
        barrier.wait()
        time.sleep(enforce_at_sec)
        # 下发侧用的是**另一个进程**的锁实例（跨进程才需要 Redis 锁）。
        # **不预先占位**：那样 writer 必然抢不到，busy 率恒 100%，测的是脚本不是产品。
        # 真实形态是「采集轮正在跑，下发去抢它手上/手上的下一批台」，
        # 所以直接对随机 20 台发 acquire：抢到就短暂持有（模拟下发+读回那一小段）。
        # 注：`RedisHostLock` **没有** `try_acquire_for_write` —— 写侧「Redis 不可用就拒绝」
        # 那一层在 `DegradableHostLock`（Redis 可达时两者是同一次 SET NX），
        # 本实验 Redis 全程可达，所以直接用 `try_acquire` 即等价。
        writer = RedisHostLock(client)
        for sid in random.Random(SEED + 7).sample(sorted(durations), enforce_hosts):
            t0 = time.perf_counter()
            ok = writer.try_acquire(sid)
            dt = time.perf_counter() - t0
            with e_guard:
                enforce_log["tried"] += 1
                enforce_log["lat"].append(dt)
                enforce_log["busy"] += 0 if ok else 1
                if ok:
                    enforce_log["hit_ids"].append(sid)
            if ok:
                time.sleep(0.3)                   # 模拟「下发 + 读回」的短暂持有
                writer.release(sid)

    threads = [threading.Thread(target=lambda s: (barrier.wait(), s.run()), args=(s,))
               for s in sims]
    if enforce_hosts:
        threads.append(threading.Thread(target=enforce_thread))
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=900)
    return sims, enforce_log


def summarize(sims, enforce_log=None):
    lat = [v for s in sims for v in s.acquire_lat]
    attempts = sum(len(s.ok_ids) + len(s.busy_ids) for s in sims)
    busy = sum(len(s.busy_ids) for s in sims)
    out = {
        "replicas": len(sims),
        "W_per_replica": W_SIM,
        "switches_in_round": len(sims[0].durations),
        "wall_sec": [round(s.wall, 2) if s.wall else None for s in sims],
        "acquire_attempts": attempts,
        "acquire_ok": attempts - busy,
        "busy": busy,
        "busy_rate": round(busy / attempts, 4) if attempts else None,
        # 「这轮少采了几台」按**台**算，不是按次数：同一台被 busy 两次仍是少一台
        "switches_missed_per_replica": [len(set(s.busy_ids)) for s in sims],
        "acquire_latency_under_load": dist(lat),
        "renew_sweep": {s.name: s.sweeps() for s in sims},
    }
    if enforce_log and enforce_log["tried"]:
        out["enforce_contention"] = {
            **{k: v for k, v in enforce_log.items() if k != "lat"},
            "latency": dist(enforce_log["lat"]),
            "busy_rate": round(enforce_log["busy"] / enforce_log["tried"], 4),
        }
    return out


def greedy_makespan(durations, workers):
    """**纯计算**：W 个工人「谁空谁取下一台」的完成时刻（list scheduling）。

    为什么要有这个：生产墙钟 = 采集段 + 结算落库，而 `ΣT / W` 只是采集段的**均值**
    下界。E2 重放实测到「单副本墙钟 32.77 秒 vs `ΣT/W` 21.9 秒」，
    多出来的 10.8 秒**里没有 Redis、没有落库**（重放只有 sleep + 本地锁），
    只能是派发顺序造成的**负载不均**。这里把这部分单独算出来，
    好把「固定开销」里属于调度尾巴的那一份从事务头上摘出来。
    """
    size = max(1, int(workers))
    heap = [(0.0, i) for i in range(size)]
    heapq.heapify(heap)
    for d in durations:
        free, _ = heapq.heappop(heap)
        heapq.heappush(heap, (free + max(0.0, float(d)), free))
    return round(max(t for t, _ in heap), 2)


def makespan_random(durations, workers, trials=200, seed=SEED):
    """随机派发顺序下的 makespan **中位数**（蒙特卡洛）。

    生产是按 DB 顺序（≈按 id）取台，而采集耗时与 id 无关 → 等价于随机顺序。
    **不能拿「按耗时升序」当现状**：升序是 list scheduling 的**最差**排列，
    本脚本第一版就踩了这个（算出的「负载不均」偏大，残差甚至变成负数）。
    LPT（降序）是**已知最优的贪心排列**，两者之差才是「改顺序能白捡多少」。
    """
    rng = random.Random(seed)
    vals = list(durations)
    spans = []
    for _ in range(trials):
        rng.shuffle(vals)
        spans.append(greedy_makespan(vals, workers))
    return round(statistics.median(spans), 2)


def dispatch_analysis(rounds, workers=W_SIM):
    """三种派发顺序下的 makespan + 与实测墙钟的差（= 真·固定开销）。

    生产形态是**两段各一个工人池**：`fetch`（MAC）跑完结算落库，
    再跑 `collect_side_blobs`（旁路列）——见 `collect_worker.py:1085` 与 `:1148`。
    所以两段要**分别**算尾巴再相加。
    """
    out = []
    for r in sorted(rounds, key=lambda x: x["id"]):
        mac = [r["mac"][k] for k in r["mac"]]
        side = [r["round"][k] - r["mac"][k] for k in r["mac"]]
        if len(mac) < 2 or r.get("wall") is None:
            continue
        m_rand = makespan_random(mac, workers)
        m_lpt = greedy_makespan(sorted(mac, reverse=True), workers)
        s_rand = makespan_random(side, workers)
        s_lpt = greedy_makespan(sorted(side, reverse=True), workers)
        mean_mac = round(sum(mac) / workers, 2)
        mean_side = round(sum(side) / workers, 2)
        out.append({"run": r["id"], "n": len(mac), "wall": round(r["wall"], 2),
                    "mean_mac": mean_mac, "mean_side": mean_side,
                    "mean_total": round(mean_mac + mean_side, 2),
                    "makespan_random": round(m_rand + s_rand, 2),
                    "makespan_LPT": round(m_lpt + s_lpt, 2),
                    "imbalance_sec": round(m_rand + s_rand - mean_mac - mean_side, 2),
                    "LPT_saves_sec": round(m_rand + s_rand - m_lpt - s_lpt, 2),
                    "residual_after_imbalance": round(r["wall"] - (m_rand + s_rand), 2)})
    return out


# ══════════════════════════════════════════════════════════════════════
# E4：安全性质（判错 = 「两台同时写一台设备」）
# ══════════════════════════════════════════════════════════════════════
def safety_checks(client, ids):
    sid_a, sid_b, sid_c, sid_d = ids[:4]
    key = lambda s: LOCK_KEY_TMPL.format(s)
    checks = {}

    # ① 「没拿过这把锁的实例」调 release —— 本地 owner 为空 → **根本不发 EVAL**。
    #    这是第一道闸（省一次往返），但它**没走到 Lua**，所以还要 ②。
    a, b = RedisHostLock(client), RedisHostLock(client)
    a.try_acquire(sid_a)
    held_by = client.get(key(sid_a))
    b.release(sid_a)
    checks["E4_1_never_acquired_release_noop"] = (client.get(key(sid_a)) == held_by)

    # ② ★ 走 Lua 的那一支：b 手上存着一个**别人的**标识（模拟「锁已被接管，
    #    我手上还留着旧 owner」）。此时 release/renew **必须比对失败**。
    #    不塞这个假 owner，`_RELEASE_LUA` / `_RENEW_LUA` 永远不会被执行，
    #    就等于「测过了」但其实没测。
    b._owners[sid_a] = "other-holder-000000"
    b.release(sid_a)
    checks["E4_2_wrong_owner_release_preserves_lock"] = (client.get(key(sid_a)) == held_by)
    ttl_before = client.ttl(key(sid_a))
    ok = b.renew(sid_a)
    checks["E4_2_wrong_owner_renew_returns_false"] = (ok is False)
    checks["E4_2_wrong_owner_renew_does_not_extend"] = (client.ttl(key(sid_a)) <= ttl_before)
    checks["E4_2_renew_failed_flag_set"] = b.renew_failed(sid_a)      # §2.4 第 4 条的信号位
    a.release(sid_a)

    # ③ 持有者消失（崩溃/被 kill）后，锁**必须在 TTL 到期时自动让位**。
    #    生产是 300 秒，等不起；用 ttl=2 秒跑**同一段代码**验证「会自己过期」。
    short = RedisHostLock(client, ttl_sec=2)
    short.try_acquire(sid_b)
    took_over = False
    deadline = time.time() + 5
    while time.time() < deadline:
        if RedisHostLock(client).try_acquire(sid_b):
            took_over = True
            break
        time.sleep(0.1)
    checks["E4_3_crash_holder_yields_after_ttl"] = took_over
    client.delete(key(sid_b))

    # ④ 全局轮次锁（`RoundLock`，beat 轮与手工轮共用）**也必须是非阻塞**。
    #    阻塞的话「上一轮还在跑」就会把这一轮挂住，而不是记 round_busy。
    r1, r2 = RoundLock(client), RoundLock(client)
    t0 = time.perf_counter(); got1 = r1.try_acquire()
    dt1 = time.perf_counter() - t0
    t0 = time.perf_counter(); got2 = r2.try_acquire()
    dt2 = time.perf_counter() - t0
    checks["E4_4_round_lock_first_acquire_ok"] = bool(got1)
    checks["E4_4_round_lock_second_returns_false_immediately"] = (got2 is False)
    checks["E4_4_round_lock_acquire_ms"] = {"first": round(dt1 * 1000, 3),
                                            "busy": round(dt2 * 1000, 3)}
    r1.release()

    # ⑤ TTL 够不够盖「采集超时 + 实测时钟跳变」（§2.4 第 2 条）。
    checks["E4_5_ttl_gt_timeout_plus_skew_window"] = None   # 由 main 用实测 skew 填
    return checks


# ══════════════════════════════════════════════════════════════════════
# 判据：照字面算一遍，再按重新定义算一遍，两者都摆出来
# ══════════════════════════════════════════════════════════════════════
def build_criteria(lock_holds, e1, single, double, mixed, env, round_holds=None):
    n_inline = e1["acquire"]["n"]
    # ★ 一轮的锁内联开销按**三种统计量**各算一遍，不能只报一个：
    #   n=77 时 nearest-rank 的 p99 就是**第 77 位 = max**，一个 11ms 的离群样本
    #   就能把「一轮锁开销」从 0.13 秒顶到 1.19 秒（本脚本三次重放实测 0.42/0.59/1.19）。
    #   所以**期望成本看均值，保守上界看 max**，而 p99 在这个样本量下与 max 是同一个数。
    per_switch = {stat: e1["acquire"][stat] + e1["release"][stat]
                  for stat in ("mean", "p50", "p95", "p99", "max")}
    renew_cost = {stat: e1["renew"][stat] for stat in ("mean", "p95", "max")}
    max_hold = max(lock_holds) if lock_holds else None
    median_hold = statistics.median(lock_holds) if lock_holds else None
    max_round = max(round_holds or []) if round_holds else None
    avg_renews = (median_hold / RENEW_INTERVAL_SEC) if median_hold else 0
    round_cost = {stat: round(per_switch[stat] * n_inline, 3)
                  for stat in ("mean", "p95", "max")}
    round_cost_with_renew = round(
        (per_switch["mean"] + avg_renews * renew_cost["mean"]) * n_inline, 3)
    skew = env["max_abs_skew_sec"]
    return {
        "字面判据": {
            "p99_锁等待": 0.0,
            "说明": "产品里 try_acquire 非阻塞、busy 即跳过，**等待恒为 0**。"
                    "这一项照字面算必然是 0 + max(单台持锁)，测的是 SNMP 而不是锁。",
            "左边_max单台持锁_锁真实覆盖段": round(max_hold, 2) if max_hold else None,
            "左边_max单台T_round_占用工人": round(max_round, 2) if max_round else None,
            "右边_COLLECT_TIMEOUT_SEC": COLLECT_TIMEOUT_SEC,
            "满足与否_按锁覆盖段": (max_hold <= COLLECT_TIMEOUT_SEC) if max_hold else None,
            "满足与否_按T_round": (max_round <= COLLECT_TIMEOUT_SEC) if max_round else None,
            "两个口径为什么不一样": "COLLECT_TIMEOUT_SEC 分段各包一次"
                    "（`:374` MAC 段、`:463` 旁路列段），所以 `mac+side` 可以合法地超过 60；"
                    "而锁只包 MAC 段。**拿 T_round 去对 60 秒判「超时被击穿」是口径错。**",
        },
        "重新定义后": {
            "E1_锁固有开销_每台_sec": {
                "acquire": e1["acquire"],
                "release": e1["release"],
                "renew": e1["renew"],
                "平均续租次数_per_台": round(avg_renews, 2),
            },
            "E1_一轮锁开销_sec_按统计量": round_cost,
            "E1_一轮锁开销含续租_sec": round_cost_with_renew,
            "E1_样本量坑": f"n={n_inline} 时 nearest-rank 的 p99 = 第 {n_inline} 位 = max，"
                          f"**p99 与 max 是同一个数**，所以「一轮锁开销」用 p99/max 口径会被单个离群"
                          f"往返顶大数倍。期望值用 mean（{round_cost['mean']} 秒），"
                          f"上界用 max（{round_cost['max']} 秒），两者都不改变结论。",
            "E1_占实测固定开销比例": {k: round(v / 16.5, 4) for k, v in round_cost.items()},
            "E2_busy率": {
                "单副本": single.get("busy_rate"),
                "双副本重叠": double.get("busy_rate"),
                "采集与下发争抢": (mixed.get("enforce_contention", {}) or {}).get("busy_rate"),
                "每副本漏采台数_单副本": single.get("switches_missed_per_replica"),
                "每副本漏采台数_双副本": double.get("switches_missed_per_replica"),
            },
            "E3_续租单遍耗时": {
                name: blk.get("sweep_span_max_vs_interval")
                for s in (single, double, mixed)
                for name, blk in (s.get("renew_sweep") or {}).items()
            },
            "E4_TTL判定": {
                "LOCK_TTL_SEC": LOCK_TTL_SEC,
                "实测时钟跳变_sec": skew,
                "采集超时_sec": COLLECT_TIMEOUT_SEC,
                "需要_TTL_gt": round(COLLECT_TIMEOUT_SEC + skew + 15, 2),
                "300_是否必要": "跳变已消失，300 属过度保守但无害" if skew < 1 else "仍需 300",
                "崩溃后锁占用时长_sec": LOCK_TTL_SEC,
                "max单台持锁_是否可能打穿TTL": (max_hold > LOCK_TTL_SEC) if max_hold else None,
            },
        },
    }


def main():
    result = {"script": "lock_tail.py", "started_at": time.strftime("%F %T"), "steps": []}
    steps = result["steps"]

    client = redis_lib.Redis(host="127.0.0.1", port=6379, db=TEST_DB,
                             socket_connect_timeout=2, socket_timeout=5)
    existing = list(client.scan_iter(match="*", count=100))
    if existing:
        print(f"!! db{TEST_DB} 非空（{len(existing)} 个键，样例 {existing[:3]}）。"
              f"换 NETPULSE_TEST_REDIS_DB，**不动别人的键**。")
        return 2
    prod0 = redis_lib.Redis(host="127.0.0.1", port=6379, db=0, socket_timeout=5)
    seq_before = prod0.get("netpulse:round_seq")
    print(f"db{TEST_DB} 已确认为空。db0 netpulse:round_seq={seq_before} 全程不碰。")

    env = check_env(client)
    steps.append({"step": "env", **env})
    print("[env] " + json.dumps(env, ensure_ascii=False))

    rounds, switch_ids = load_real_data()
    # ★ **口径不互串**：锁的统计只用 `lock_mode='redis'` 的轮次。
    #   memory 锁轮次**没有 Redis 往返**，混进来会把 acquire/renew 的分布当样本。
    redis_rounds = [r for r in rounds if r["lock"] == "redis"]
    mem_rounds = [r for r in rounds if r["lock"] == "memory"]
    all_round = [v for r in redis_rounds for v in r["round"].values()]
    all_mac = [v for r in redis_rounds for v in r["mac"].values()]
    steps.append({"step": "durations",
                  "source": "task_runs.message.per_switch_sec, lock_mode='redis'  only",
                  "rounds_n": len(redis_rounds),
                  "rounds_used": [r["id"] for r in redis_rounds],
                  "memory_rounds_excluded_n": len(mem_rounds),
                  "switches_in_scope": len(switch_ids),
                  "T_round_distribution_占用工人": dist(all_round),
                  "lock_hold_distribution_MAC段": dist(all_mac),
                  "T_round_over_collect_timeout_n": sum(
                      1 for v in all_round if v > COLLECT_TIMEOUT_SEC),
                  "lock_hold_over_collect_timeout_n": sum(
                      1 for v in all_mac if v > COLLECT_TIMEOUT_SEC),
                  "lock_hold_over_ttl_n": sum(1 for v in all_mac if v > LOCK_TTL_SEC)})
    print(f"[durations] T_round n={len(all_round)} | 锁覆盖段(mac) n={len(all_mac)} "
          f"mac>60s 的台次={steps[-1]['lock_hold_over_collect_timeout_n']}")

    # ── E5：派发负载不均（**纯计算**，不碰 Redis 也不碰设备）──
    #   动机见 `greedy_makespan` 的说明：E2 重放已经实测到「单副本墙钟 ≫ ΣT/W」，
    #   那份差额里没有任何 DB，所以 W2-5 记的「固定开销 14.6~18.8 秒」**至少有一部分
    #   是调度尾巴，不是事务**。这一节把它量出来，好把拆事务的收益上限算对。
    disp = {"redis": dispatch_analysis(redis_rounds), "memory": dispatch_analysis(mem_rounds)}
    for mode, rows in disp.items():
        if not rows:
            continue
        steps.append({
            "step": f"E5_dispatch_{mode}", "W": W_SIM, "rounds_n": len(rows),
            "per_round": rows,
            "median_imbalance_sec": round(statistics.median(x["imbalance_sec"] for x in rows), 2),
            "median_LPT_saves_sec": round(statistics.median(x["LPT_saves_sec"] for x in rows), 2),
            "median_residual_after_imbalance_sec": round(
                statistics.median(x["residual_after_imbalance"] for x in rows), 2),
            "median_wall": round(statistics.median(x["wall"] for x in rows), 2),
        })
        print(f"[E5 {mode}] 墙钟中位 {steps[-1]['median_wall']}s | 负载不均 "
              f"{steps[-1]['median_imbalance_sec']}s | 改 LPT 可省 "
              f"{steps[-1]['median_LPT_saves_sec']}s | 剩下的真固定开销 "
              f"{steps[-1]['median_residual_after_imbalance_sec']}s")

    if not redis_rounds:
        print("!! 库里没有 lock_mode='redis' 的 per_switch_sec，无法重放真实持锁时长。")
        return 2
    # 重放样本 = redis 锁轮次里**台数最多**的那一轮（最接近投产全网一轮的形态）
    sample = max(redis_rounds, key=lambda r: (len(r["round"]), -r["id"]))
    durations = dict(sorted(sample["mac"].items()))        # ★ 锁覆盖段 = mac
    steps.append({"step": "replay_sample", "run": sample["id"], "started": sample["started"],
                  "switches": len(durations),
                  "sigma_T_round": round(sum(sample["round"].values()), 1),
                  "sigma_lock_hold": round(sum(durations.values()), 1),
                  "max_hold": round(max(durations.values()), 2),
                  "p95_hold": round(nearest_rank(list(durations.values()), 0.95), 2)})
    print(f"[replay] run={sample['id']} 台数={len(durations)} "
          f"max_hold={steps[-1]['max_hold']}s")

    # ── E1 ──
    e1_raw = measure_roundtrip_costs(client, sorted(durations))
    e1 = {k: dist(v) for k, v in e1_raw.items()}
    steps.append({"step": "E1_roundtrip_idle", **e1})
    print("[E1] " + json.dumps(e1, ensure_ascii=False))

    # ── E2：三种争抢形态 ──
    random.seed(SEED)
    sims, _ = replay(client, durations, 1, "single")
    single = summarize(sims)
    steps.append({"step": "E2_single_replica", **single})
    print(f"[E2 single] wall={single['wall_sec']} busy={single['busy']}")

    random.seed(SEED)
    sims, _ = replay(client, durations, 2, "double")
    double = summarize(sims)
    steps.append({"step": "E2_two_replicas_overlapping", **double})
    print(f"[E2 double] wall={double['wall_sec']} busy={double['busy']} "
          f"rate={double['busy_rate']}")

    random.seed(SEED)
    sims, elog = replay(client, durations, 1, "mixed",
                        enforce_hosts=20, enforce_at_sec=20.0)
    mixed = summarize(sims, elog)
    steps.append({"step": "E2_collect_plus_enforce", **mixed})
    print(f"[E2 mixed] busy={mixed['busy']} enforce_busy_rate="
          f"{mixed.get('enforce_contention', {}).get('busy_rate')}")

    # ── E4 ──
    checks = safety_checks(client, sorted(durations))
    steps.append({"step": "E4_safety", **checks})
    print("[E4] " + json.dumps(checks, ensure_ascii=False))

    leftovers = list(client.scan_iter(match="netpulse:*", count=200))
    for k in leftovers:
        client.delete(k)
    seq_after = prod0.get("netpulse:round_seq")
    steps.append({"step": "cleanup", "deleted_in_test_db": len(leftovers),
                  "test_db_now": client.dbsize(),
                  "prod_round_seq_before": seq_before and seq_before.decode(),
                  "prod_round_seq_after": seq_after and seq_after.decode(),
                  "prod_key_untouched": seq_before == seq_after})
    print(f"[cleanup] {json.dumps(steps[-1], ensure_ascii=False)}")

    crit = build_criteria(all_mac, e1, single, double, mixed, env, round_holds=all_round)
    crit["重新定义后"]["E4_TTL判定"]["E4_5_ttl_gt_timeout_plus_skew_window"] = (
        LOCK_TTL_SEC > COLLECT_TIMEOUT_SEC + env["max_abs_skew_sec"] + 15)
    result["criteria"] = crit
    e5m = next((s for s in steps if s["step"].startswith("E5_dispatch_memory")), None)
    e5r = next((s for s in steps if s["step"].startswith("E5_dispatch_redis")), None)
    result["spec_findings"] = [
        {"id": "F1", "对象": "V7 §2.4 与 §15.2 第 3 项（**规格与实现分歧**）",
         "事实": "§2.4 正文写「阻断到达时若锁被占用，则**等待到持有者释放**」，"
                 "对外口径那条又写「设备正在采集时要等锁，最坏是一次 COLLECT_TIMEOUT_SEC」；"
                 "但实现**完全不等待**：`RedisHostLock.try_acquire()` 是一次 `SET NX`、"
                 "拿不到立即 False，读侧 `raise FetchNotReady('per-host lock busy')` "
                 "（`collect_worker.py:388`）、写侧记 `skipped` + `host_lock_busy`"
                 "（`:924-936`）。`host_lock.py` 里**没有任何等待辅助**"
                 "（对照：`stores.py` 有带超时的 `wait_for_acquire` 语义）。",
         "后果": "运维看到的不是「等最多 60 秒后下发」，而是「这一轮不下发，下一轮重新判定」"
                 "—— 一个未授权终端可能因锁占用被推迟**一整个周期 P（90 秒）**。"
                 "**§15.2 第 3 项的「锁等待尾延迟」因此没有对应路径**，照字面测只能测出一个"
                 "我自己造的阻塞路径。",
         "处置": "**两个方向都是拍板项**：① 承认现状，把 §2.4 与 §15.2-3 的「等待」改成"
                 "「立即 busy、下轮重判」，并把最坏延迟从 60 秒改写成 `P`；"
                 "② 或者照规格补 `wait_for_acquire(timeout)`（`stores.py` 有现成形态可仿）。"
                 "本轮**不擅改代码、也不擅改规格结论**，只把分歧摆出来。"},
        {"id": "F2", "对象": "V7 §2.4 覆盖范围",
         "事实": "per-host 锁**只包住 MAC 段**。`fetch_switch` 在 `_walk_mac` 前 acquire、"
                 "finally 里 release（`:388/:422`），而旁路列整段 `collect_side_blobs`"
                 "（`:1148`）**签名里没有 lock 参数，完全不拿锁**。",
         "为什么重要": "W2-1 降频后旁路列是 `T_round` 的大头（实测 `side` 6.107s vs "
                       "`mac` 3.902s），且 §2.4 的立论是「两副本各采一遍会把设备侧打慢」——"
                       "旁路列同样打设备，却不在锁的保护范围内。**这是设计覆盖缺口，不是测速问题。**",
         "处置": "列为待拍板：是否给旁路列段也上 per-host 锁。本轮**不擅自改代码**。"},
        {"id": "F3", "对象": "V7 §2.4 第 2 条 `LOCK_TTL_SEC=300`",
         "事实": f"300 秒的唯一理由是 Windows/Docker-WSL2 那台 Redis 时钟跳变 116.7 秒。"
                 f"2026-10-28 已在 Linux 原生 Redis 7.4.11 上重测：应用与 Redis 的时钟差 "
                 f"≤ {env['max_abs_skew_sec']} 秒、采样极差 "
                 f"{env['app_minus_redis_sec']['spread']} 秒、`evicted_keys={env['evicted_keys']}`。",
         "后果": "跳变窗口这一项≈0，按判据 TTL 只需 > 60+0+15 = 75 秒。"
                 "**300 属过度保守但无害**，代价是持锁进程崩溃后该台最长 5 分钟采不到。",
         "处置": "列为待拍板（下调或维持都合理），本轮不改值。"},
        {"id": "F4", "对象": "V7 §2.5 归因",
         "事实": f"锁的固有开销：每台每次内联往返 `acquire + release` 的**均值** "
                 f"{round(crit['重新定义后']['E1_锁固有开销_每台_sec']['acquire']['mean'] + crit['重新定义后']['E1_锁固有开销_每台_sec']['release']['mean'], 4)} 秒，"
                 f"一轮 {len(durations)} 台 = **{crit['重新定义后']['E1_一轮锁开销_sec_按统计量']['mean']} 秒**"
                 f"（期望口径）；p95 口径 "
                 f"{crit['重新定义后']['E1_一轮锁开销_sec_按统计量']['p95']} 秒；"
                 f"max 口径 {crit['重新定义后']['E1_一轮锁开销_sec_按统计量']['max']} 秒"
                 f"（含平均 {crit['重新定义后']['E1_锁固有开销_每台_sec']['平均续租次数_per_台']} 次续租则 "
                 f"{crit['重新定义后']['E1_一轮锁开销含续租_sec']} 秒）。"
                 f"占实测每轮固定开销（14.6~18.8 秒）的 "
                 f"**{round(100 * crit['重新定义后']['E1_占实测固定开销比例']['mean'], 1)}%**（期望口径）。"
                 f"★ **n={len(durations)} 时 nearest-rank 的 p99 就是第 {len(durations)} 位 = max**，"
                 f"所以这一项**必须报口径**：均值口径在同日多次重放里稳定在 0.1~0.2 秒，"
                 f"而 max 口径在同一天跳到了 0.4~1.2 秒（其中一次还叠加了并发跑的探针，"
                 f"探针污染未排除前不要引用 max 口径）。**这是本仓库「统计量与判据不可互串」"
                 f"那条纪律的第 4 次实例，只不过这次踩的是自己的脚本。**",
         "推论": "**「memory 锁轮次中位 62.65s vs redis 锁 104.85s」那 42 秒不能归因给锁。**"
                 f"两条独立证据：① 最坏口径 {crit['重新定义后']['E1_一轮锁开销_sec_按统计量']['max']} 秒也装不下 42 秒；"
                 "② 10-26 08:31 的 redis 锁轮次"
                 "实测只要 63~64 秒，与 memory 锁同量级。差异应归因于当时的设备/网络状态，"
                 "**不是锁模式**。这条要写进 §2.5，避免后续 Agent 拿它当「Redis 锁慢」的依据。"},
        {"id": "F5", "对象": "V7 §2.5.3 的「每轮固定开销 14.6~18.8 秒」归因",
         "事实": f"E2 重放（**只有 sleep 和本地锁，没有任何 DB / SNMP**）实测单副本墙钟 "
                 f"{single['wall_sec'][0]} 秒，而 `ΣT_mac/W` = "
                 f"{round(sum(durations.values()) / W_SIM, 2)} 秒 —— 差 "
                 f"{round(single['wall_sec'][0] - sum(durations.values()) / W_SIM, 2)} 秒全部来自"
                 f"**派发负载不均**"
                 f"（W 个工人「谁空取下一台」的 list scheduling 尾巴）。"
                 f"E5 用纯计算把这件事在全库轮次上重算：memory 锁 "
                 f"{(e5m or {}).get('rounds_n')} 轮里负载不均中位 "
                 f"{(e5m or {}).get('median_imbalance_sec')} 秒、改 LPT（长的先派）可省 "
                 f"{(e5m or {}).get('median_LPT_saves_sec')} 秒、"
                 f"扣掉之后剩下的**真·固定开销**中位只有 "
                 f"{(e5m or {}).get('median_residual_after_imbalance_sec')} 秒；"
                 f"redis 锁 {(e5r or {}).get('rounds_n')} 轮同口径 "
                 f"不均 {(e5r or {}).get('median_imbalance_sec')} 秒 / 真固定开销 "
                 f"{(e5r or {}).get('median_residual_after_imbalance_sec')} 秒。",
         "后果": "W2-5 把 14.6~18.8 秒整个记成「结算、落库、事务提交与 barrier 等待」，"
                 "**据此得出的「要压到 P=60 得先拆事务」方向仍然对，但收益上限被高估了**："
                 "其中大部分其实是调度尾巴，**把派发顺序从「按 id 取」改成「按预估耗时降序」"
                 "（LPT）几乎是免费的**，不动事务就能回收。",
         "处置": "列为拍板项。**注意 E5 是纯计算，`ΣT_mac + ΣT_side` 的分段模型来自读代码"
                 "（`:1085` fetch 段、`:1148` side 段两个独立工人池），"
                 "**尚未在真机一轮上做 A/B 验证**，投产前要用一轮真机对照确认。"},
    ]
    result["verdict"] = {
        "语义更正": "§15.2 第 3 项的「锁等待尾延迟」在产品中**没有对应路径**"
                    "（try_acquire 非阻塞、busy 即跳过、写侧记 skipped/host_lock_busy）。"
                    "已改测：锁固有开销 / 争抢漏采率 / 续租单遍耗时 / 安全性质。"
                    "**回写 V7 时这条判据要一并更正，否则下个 Agent 会照字面再造一次。**",
        "安全性质全过": all(v for v in checks.values() if v is not None),
        "锁不是瓶颈_期望口径一轮小于1秒": (
            crit["重新定义后"]["E1_一轮锁开销_sec_按统计量"]["mean"] < 1.0),
        "锁开销口径说明": "n=77 时 p99=max，一个离群往返就能把 max 口径顶到 1 秒以上；"
                          "**判定用均值口径，max 只作上界**，两者都不足以解释 42 秒差异。",
        "TTL判定": crit["重新定义后"]["E4_TTL判定"],
        "需拍板": ["LOCK_TTL_SEC 是否从 300 下调（跳变已随 Windows 环境退场）",
                  "双副本重叠的漏采率是否要在投产前用 Celery 多 worker 复测"],
    }
    out = Path(__file__).with_name("lock_tail_result.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n══ 判据 ══\n" + json.dumps(crit, ensure_ascii=False, indent=2))
    print("\n══ 结论 ══\n" + json.dumps(result["verdict"], ensure_ascii=False, indent=2))
    print(f"\n已存：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
