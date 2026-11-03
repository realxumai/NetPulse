"""锚定排程：下一轮 = 上一轮**起始** + max(`P`, 轮长)（2026-11-03，V7 §2.5.2）。

## 为什么要有这个模块

原来的节拍是 beat 每 `P` 秒投一次。轮长 > `P` 时，实际间隔被钉在
`2×P`（11-03 验收实测 300 秒、本机利用率 75%）——轮跑完空等 60~86 秒
才赶上下一个 tick。现在改成**锚定**：本轮结算后按 `max(P, 轮长)` 排下一轮，
轮长 ≥ `P` 时跑完即投，轮长 < `P` 时保持 `P` 节奏。

**为什么用"起始 + max(P, 轮长)"而不是"结束 + 间隔"**：间隔恒 ≥ `P`，所以
`offline_miss_rounds`（`ceil(MAC_AGING_SEC/P)+1`，**按轮计**，与间隔无关）不需要重算。

**★ 但「其余判据都不用改」这句是错的，已在 2026-11-03 当天被线上读数推翻**：
`age > 2×P` 与覆盖率 `expected = window/P` 建立在「每 `P` 一轮」这个**近似**上，
而锚定之后实际间隔是 `max(P, 轮长)`。`P=150` 而一轮实测 435~630 秒时，
阈值比一轮还短 → 横幅 100% 常亮、`collect_stale` 每小时 77 条、覆盖率恒 43% 低于
显示门槛（读数见 `test/2026-11-03-schedule-stale-copy/`）。
现在的口径是：`间隔 = max(P, 实测轮长)`，**停摆阈值取 `2 × max(最长轮)`，覆盖率分母取
`window / max(中位轮)`**（同一个 `collect_health.interval_state()`，两种统计量）。

## beat 只当看门狗

真实节奏由 Redis 的三个键决定，beat 固定 10 秒投一次 `collect_tick`
（`COLLECT_WATCHDOG_SEC`）。**不用自链式 `apply_async`**：链在
「结算完成、还没入队」之间 worker 一崩就永久断了；看门狗下一跳自己会重启循环。
副作用是好的：`P` 每轮重读，**改 `P` 不再需要重启 beat**。

## 三个键

| 键 | 含义 | TTL |
|---|---|---|
| `netpulse:collect:due` | 下一轮的绝对时刻（epoch 秒）。**缺键 = 立即**（首次部署的 bootstrap） | 无 |
| `netpulse:collect:urge` | 「催一轮」。本轮结算后立即投下一轮（gap=0 一次） | `round_lease_sec` |
| `netpulse:collect:inflight` | 已抢到、正在跑的那一轮的 token | **必须 ≥ 轮长上界**，与轮次锁同租约 |

`inflight` 的 TTL 是踩过的坑：实测轮长上界 517.9 秒，任何小于它的 TTL
（比如 60 秒）都会让 `finish` 的 token 比对失效——due 不更新，锁一释放
下一 tick 立刻重跑，`P` 下限被击穿。

## 不变量

- **轮进行中不动 `due`**：崩溃后「下一次该什么时候跑」的真值还在。
- SIGKILL 后 inflight 与轮次锁一起等租约过期，看门狗自动恢复
  （恢复上界 = 租约上界，与原来的残锁行为一致）。
- `finish` 在 token 不匹配时**仍然写 `due`**：宁可重置，也不留一个过期值
  让下一跳立刻开跑。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from netpulse.host_lock import ROUND_LOCK_KEY

DUE_KEY = "netpulse:collect:due"
URGE_KEY = "netpulse:collect:urge"
INFLIGHT_KEY = "netpulse:collect:inflight"
HEARTBEAT_KEY = "netpulse:collect:tick:heartbeat"

#: beat 的固定看门狗间隔（秒）。`P` 的下限是 30，10 秒 = 最多晚 1/3 个 P 投出；
#: 每次空跑的代价只有一次 `MGET`，不开数据库连接。
COLLECT_WATCHDOG_SEC = 10.0

#: 空跑计数器保留 1 小时，够算「最近一小时每 10 秒一跳都在干什么」。
_COUNTER_TTL_SEC = 3600


def _counter_key(name: str) -> str:
    return f"netpulse:collect:tick:{name}"


#: 抢跑。返回码必须互不相同——Python 侧要能区分「在跑」「轮次锁被占」「没到点」：
#: `0`=inflight 在跑；`-1`=轮次锁存在（**不消费 urge**）；`-2`=due 未到且无 urge；
#: `1`=抢到；`2`=抢到且消费了 urge。
#: 判定顺序：inflight → 轮次锁 → due/urge。**先看 inflight**：
#: 同一个 tick 抢到之后还在建连接的那几秒，不能让第二个 tick 再抢一次。
_CLAIM_LUA = """
local due = redis.call('GET', KEYS[1])
if redis.call('EXISTS', KEYS[3]) == 1 then
  return 0
end
if redis.call('EXISTS', KEYS[4]) == 1 then
  return -1
end
local urged = redis.call('EXISTS', KEYS[2])
if due and tonumber(due) > tonumber(ARGV[1]) and urged == 0 then
  return -2
end
if urged == 1 then
  redis.call('DEL', KEYS[2])
end
redis.call('SET', KEYS[3], ARGV[2], 'EX', tonumber(ARGV[3]))
if urged == 1 then
  return 2
end
return 1
"""

#: 结算。`next_at` 由 Python 算好传进来（好测），Lua 只做三件事：
#: 比对 token、消费轮中途新来的 urge、写 due + 心跳。
_FINISH_LUA = """
local matched = 0
if redis.call('GET', KEYS[3]) == ARGV[1] then
  redis.call('DEL', KEYS[3])
  matched = 1
end
local next_at = tonumber(ARGV[2])
local urged = 0
if matched == 1 and redis.call('EXISTS', KEYS[2]) == 1 then
  redis.call('DEL', KEYS[2])
  next_at = tonumber(ARGV[3])
  urged = 1
end
redis.call('SET', KEYS[1], tostring(next_at))
redis.call('SET', KEYS[4], tostring(ARGV[3]), 'EX', tonumber(ARGV[4]))
return {matched, tostring(next_at), urged}
"""

#: 抢到之后轮次锁没拿到（极端竞态 / 残锁）：还回 inflight 并恢复 urge。
_ABORT_LUA = """
if redis.call('GET', KEYS[2]) == ARGV[1] then
  redis.call('DEL', KEYS[2])
  redis.call('SET', KEYS[1], '1', 'NX', 'EX', tonumber(ARGV[2]))
  return 1
end
return 0
"""


@dataclass
class Claim:
    """一次抢跑的结果。`started_wall` / `started_mono` 是后续算间隔的锚。"""

    code: int
    token: str
    urged: bool
    started_wall: float
    started_mono: float

    @property
    def granted(self) -> bool:
        return self.code in (1, 2)


class CollectScheduler:
    """锚定排程的读写口。**纯 Redis，不碰数据库**。"""

    def __init__(self, client, *, clock=None, monotonic=None):
        if client is None:
            raise ValueError("CollectScheduler 需要 Redis 客户端")
        self.client = client
        self._clock = clock or time.time
        self._mono = monotonic or time.monotonic

    # ---- 读 -------------------------------------------------------------
    def precheck(self) -> dict | None:
        """无锁快读，**只用于「明确未到点」时省掉一次数据库连接**。

        不是权威判定：读到的 `due` 可能刚好被上一轮结算更新。竞态最多
        让这一跳白跑一次，10 秒后看门狗再来。Redis 读不到返回 `None`
        （含义是「不知道」，由调用方决定继续走权威的 `claim`）。
        """
        try:
            due, inflight, urge = self.client.mget(DUE_KEY, INFLIGHT_KEY, URGE_KEY)
        except Exception:  # noqa: BLE001 —— 读降级：交给 claim 去报
            return None
        now = self._clock()
        return {
            "due": float(due) if due is not None else None,
            "inflight": inflight is not None,
            "urge": urge is not None,
            "now": now,
        }

    def state(self) -> dict:
        """给 `GET /api/v1/collect/round` 的只读快照。Redis 读不到时字段为 null。"""
        now = self._clock()
        out = {
            "due_at": None,
            "due_in_sec": None,
            "inflight": None,
            "urge": None,
            "heartbeat_age_sec": None,
            "watchdog_sec": COLLECT_WATCHDOG_SEC,
        }
        try:
            due, inflight, urge = self.client.mget(DUE_KEY, INFLIGHT_KEY, URGE_KEY)
            heartbeat = self.client.get(HEARTBEAT_KEY)
        except Exception:  # noqa: BLE001
            return out
        if due is not None:
            out["due_at"] = float(due)
            out["due_in_sec"] = round(float(due) - now, 1)
        out["inflight"] = inflight is not None
        out["urge"] = urge is not None
        if heartbeat is not None:
            out["heartbeat_age_sec"] = round(now - float(heartbeat), 1)
        return out

    # ---- 写 -------------------------------------------------------------
    def claim(self, *, period_sec: int, lease_sec: int) -> Claim:
        """原子抢跑。`lease_sec` 必须 ≥ 轮长上界（与轮次锁同口径）。"""
        token = uuid.uuid4().hex
        now = self._clock()
        code = int(self.client.eval(
            _CLAIM_LUA, 4,
            DUE_KEY, URGE_KEY, INFLIGHT_KEY, ROUND_LOCK_KEY,
            repr(float(now)), token, int(lease_sec),
        ))
        self._bump(code)
        return Claim(code=code, token=token, urged=(code == 2),
                     started_wall=now, started_mono=self._mono())

    def finish(self, claim: Claim, *, period_sec: int) -> dict:
        """结算并排下一轮。**失败也要让调用方能看见原因**（不静默吞）。"""
        now = self._clock()
        elapsed = max(0.0, self._mono() - claim.started_mono)
        period = float(max(1, int(period_sec)))
        # 起始 + max(P, 轮长)；等价于 start + elapsed + max(0, P − elapsed)。
        next_at = claim.started_wall + elapsed + max(0.0, period - elapsed)
        matched, written, urged_late = self.client.eval(
            _FINISH_LUA, 4,
            DUE_KEY, URGE_KEY, INFLIGHT_KEY, HEARTBEAT_KEY,
            claim.token, repr(float(next_at)), repr(float(now)),
            int(max(COLLECT_WATCHDOG_SEC * 3, 30)),
        )
        gap = max(0.0, float(written) - now)
        return {
            "round_length_sec": round(elapsed, 3),
            "period_sec": int(period),
            "gap_sec": round(gap, 3),
            "next_due_at": float(written),
            "urged": bool(claim.urged or int(urged_late)),
            "inflight_matched": bool(int(matched)),
        }

    def abort(self, claim: Claim, *, lease_sec: int) -> None:
        """抢到但轮次锁没拿到：还回 inflight，并把被消费的 urge 恢复。"""
        try:
            self.client.eval(_ABORT_LUA, 2, URGE_KEY, INFLIGHT_KEY,
                             claim.token, int(lease_sec))
        except Exception:  # noqa: BLE001 —— 兜底路径，失败就让键自己过期
            pass

    def _bump(self, code: int) -> None:
        """空跑计数器。**观测用，不允许它影响主流程**。"""
        name = {0: "in_flight", -1: "busy", -2: "not_due"}.get(code, "claimed")
        key = _counter_key(name)
        try:
            pipe = self.client.pipeline()
            pipe.incr(key)
            pipe.expire(key, _COUNTER_TTL_SEC)
            pipe.execute()
        except Exception:  # noqa: BLE001
            pass


def request_urge(client, *, ttl_sec: int) -> dict:
    """置「催一轮」标志。重复点击合并（`NX`），不延长已有 TTL。"""
    created = bool(client.set(URGE_KEY, "1", nx=True, ex=int(ttl_sec)))
    return {
        "requested": True,
        "coalesced": not created,
        "urge_ttl_sec": int(ttl_sec),
    }
