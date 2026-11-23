"""逐设备排程：每台交换机有自己的 NextPoll（2026-11-03 重构，V7 §2.5.2）。

## 为什么不再有"轮次"

原来是整轮：一次调用把所有交换机取完、等最慢的一台收齐才结算。一台慢设备会把
全网的采样间隔一起拖长（实测轮长 186~629 秒）。现在改成 SolarWinds NPM 的形态：
**每台一个 due 时刻，锚在自己的开始时刻**，下一轮 = 本台起始 + max(`P`, 本台耗时)。
一台慢设备只拖慢它自己。

## 键

| 键 | 类型 | 含义 |
|---|---|---|
| `netpulse:collect:due` | ZSET | score = 下一轮 epoch，member = `switch_id` |
| `netpulse:collect:inflight` | HASH | sid -> `token|started|lease_until`（一次只允许一个轮询） |
| `netpulse:collect:inflight_exp` | ZSET | sid -> lease_until，派发器用它在 O(log n) 里找到要回收的条目 |
| `netpulse:collect:urge` | STRING | 全局催采 epoch：`effective_due = min(due, urge)` |
| `netpulse:collect:urge:seen` | SET | **本轮催采已消费的设备**（2026-11-05 B1-2），过期跟 `urge` 同寿命 |
| `netpulse:collect:dispatch:heartbeat` | STRING | 派发器心跳（TTL 300），**只由派发器写**，"派发器还活着"的唯一证据 |

## 催采为什么必须按台消费

`urge` 是**全局单键**，`_CLAIM_LUA` 靠 `GET` 它让所有设备立即到期。若第一台
`finish` 就 `GETDEL` 删掉它，其余 76 台再也看不到这次催采，「全网催一次」
会退化成「只催第一台」。所以改成：**全局键不动**，另用一个 SET 记哪些台
已经消费过；`request_urge` 只有 `SET NX` 真的创建了新一轮才 `DEL` 这个集合。

同样，`_FINISH_LUA` 原来顺手 `SET` 了派发器心跳键（2026-11-05 B3-5 移除）：
派发器已死、队列里任务还在跑时，worker 会把心跳 `age` 重置为 0，
`dispatcher_heartbeat_stale` 判据不但不可达，还会**主动掩盖停摆**。

## 为什么用 **ZSET + 派发器** 而不是每台一个 beat 条目

beat 不适合几十个动态条目；派发器每 10 秒取一次"到期集合"，只做一次
`ZRANGEBYSCORE`，**不开数据库**（是否可采由 `poll_switch` 自己校验）。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

DUE_KEY = "netpulse:collect:due"
INFLIGHT_KEY = "netpulse:collect:inflight"
INFLIGHT_EXP_KEY = "netpulse:collect:inflight_exp"
URGE_KEY = "netpulse:collect:urge"
URGE_SEEN_KEY = "netpulse:collect:urge:seen"
HEARTBEAT_KEY = "netpulse:collect:dispatch:heartbeat"
#: 补种失败连续计数键（2026-11-05 B1-3，H-16）。
SEED_FAIL_KEY = "netpulse:collect:seed_fail"

#: beat 的固定看门狗间隔（秒）。`P` 的下限是 30，10 秒 = 最多晚 1/3 个 P 派发。
COLLECT_WATCHDOG_SEC = 10.0

#: 心跳 TTL（2026-11-05 B3-5 从 30 调到 300）。
#: 原来 TTL 与停摆判据 `age > 3*watchdog` 都是 30 秒：键活着时 age 永远 < 30，
#: 键一过期 age 就是 None（`stalled=None`「不知道」），`dispatcher_heartbeat_stale`
#: 是**永远不可达的分支**。TTL 远大于判据窗口，才能在派发器死后留一段
#: `age` 持续增长的可观测区间。`status_service` 的 30 秒判据保持不变。
#: **注意**：这个常量只给 `Scheduler.heartbeat()` 用，不再传进 `_FINISH_LUA`。
HEARTBEAT_TTL_SEC = 300

#: 空转计数器保留 1 小时。
_COUNTER_TTL_SEC = 3600


def _text(value) -> str:
    """把 Redis 读回来的 bytes/str 统一成 str。

    `redis_client()` 没开 `decode_responses`，读接口一律返回 bytes；
    直接 `str()` 会得到 `b'…'` 字面量，拿去做 hget/zrem 是查不到也删不掉的。
    """
    if isinstance(value, (bytes, bytearray)):
        return value.decode()
    return str(value)


#: 抢跑返回码（**必须互不相同**，Python 侧要能区分）。
CLAIM_INFLIGHT = 0        # 这一台已有轮询在跑
CLAIM_NOT_DUE = -2        # 没到点
CLAIM_UNSCHEDULED = -3    # 不在 due 集合里（新设备还没补种 / 已停采）
CLAIM_GRANTED = 1

_CLAIM_LUA = """
local due = redis.call('ZSCORE', KEYS[1], ARGV[1])
local urge = redis.call('GET', KEYS[2])
if redis.call('HEXISTS', KEYS[3], ARGV[1]) == 1 then
  return 0
end
local effective = nil
if due then effective = tonumber(due) end
-- 本轮催采只对「还没消费过」的台生效（B1-2）。全局键不动，
-- 否则第一台就把其余 76 台的催采删掉了。
if urge and redis.call('SISMEMBER', KEYS[5], ARGV[1]) == 0 then
  local u = tonumber(urge)
  if effective == nil or u < effective then effective = u end
end
if effective == nil then
  return -3
end
local now = tonumber(ARGV[2])
if effective > now then
  return -2
end
redis.call('HSET', KEYS[3], ARGV[1],
           ARGV[3] .. '|' .. ARGV[2] .. '|' .. tostring(now + tonumber(ARGV[4])))
redis.call('ZADD', KEYS[4], now + tonumber(ARGV[4]), ARGV[1])
return 1
"""

#: 结算：校验 token，写下一轮 due，**按台登记催采消费**。
#: KEYS 顺序与 `_CLAIM_LUA` 一致（B1-2 与 B3-5 合并后的最终形态，均为 5 个）：
#:   1 DUE / 2 URGE / 3 INFLIGHT / 4 INFLIGHT_EXP / 5 URGE_SEEN
#: **不再写 HEARTBEAT_KEY**：心跳只由派发器 `heartbeat()` 写。
_FINISH_LUA = """
local cur = redis.call('HGET', KEYS[3], ARGV[1])
local prefix = ARGV[2] .. '|'
if cur and string.sub(cur, 1, string.len(prefix)) == prefix then
  redis.call('HDEL', KEYS[3], ARGV[1])
  redis.call('ZREM', KEYS[4], ARGV[1])
  local next_at = tonumber(ARGV[3])
  local urged = 0
  local urge_ttl = redis.call('TTL', KEYS[2])
  if redis.call('GET', KEYS[2]) and
     redis.call('SISMEMBER', KEYS[5], ARGV[1]) == 0 then
    redis.call('SADD', KEYS[5], ARGV[1])
    if urge_ttl > 0 then redis.call('EXPIRE', KEYS[5], urge_ttl) end
    urged = 1
    next_at = tonumber(ARGV[4])
  end
  redis.call('ZADD', KEYS[1], next_at, ARGV[1])
  return {1, tostring(next_at), urged}
end
return {0, '', 0}
"""

#: trap 触发的即时探测（2026-11-19 P4）：**只检查 inflight，不检查 due**。
#: 探测不改变「下一次周期轮该什么时候跑」，所以既不读 due、也不写 due。
#: KEYS：1 INFLIGHT / 2 INFLIGHT_EXP；ARGV：sid / now / token / lease。
_CLAIM_PROBE_LUA = """
-- probe-claim: 只避让 inflight，不读写 due
if redis.call('HEXISTS', KEYS[1], ARGV[1]) == 1 then
  return 0
end
local now = tonumber(ARGV[2])
redis.call('HSET', KEYS[1], ARGV[1],
           ARGV[3] .. '|' .. ARGV[2] .. '|' .. tostring(now + tonumber(ARGV[4])))
redis.call('ZADD', KEYS[2], now + tonumber(ARGV[4]), ARGV[1])
return 1
"""

#: 新一轮催采：`SET NX EX` 成功才清 `URGE_SEEN_KEY`（B1-2）。
#: 重复点击 `nx=True` 失败 → **不清 seen、不延长 TTL**，与 `collect_urge.py`
#: 「不叠加轮次」的既有语义一致；只有新一轮才让所有台重新可催。
_REQUEST_URGE_LUA = """
local created = redis.call('SET', KEYS[1], ARGV[1], 'NX', 'EX', tonumber(ARGV[2]))
if created then redis.call('DEL', KEYS[2]) end
return created and 1 or 0
"""

#: 抢到但任务没接住（进程退出 / 入队失败）：把 inflight 还回去，due 留在过去 → 下一跳重试。
_ABORT_LUA = """
local cur = redis.call('HGET', KEYS[2], ARGV[1])
local prefix = ARGV[2] .. '|'
if cur and string.sub(cur, 1, string.len(prefix)) == prefix then
  redis.call('HDEL', KEYS[2], ARGV[1])
  redis.call('ZREM', KEYS[3], ARGV[1])
  return 1
end
return 0
"""


@dataclass
class Claim:
    switch_id: int
    token: str
    started_wall: float
    started_mono: float


class Scheduler:
    """逐设备 due/inflight 的读写口。**纯 Redis，不碰数据库**。"""

    def __init__(self, client, *, clock=None, monotonic=None):
        if client is None:
            raise ValueError("Scheduler 需要 Redis 客户端")
        self.client = client
        self._clock = clock or time.time
        self._mono = monotonic or time.monotonic

    # ---- 排程表 ---------------------------------------------------------
    def seed(self, switch_ids, *, period_sec: int, jitter: bool = True) -> int:
        """补种：只给**不在 due 集合里**的设备加一条（`ZADD NX`）。

        首次部署 / Redis 恢复 / 新登记设备都走这里。抖动 `rand(0, P)` 是
        SolarWinds 的 InitialWait：77 台同一秒到期会把派发器淹没。
        """
        import random

        now = self._clock()
        span = max(1, int(period_sec))
        added = 0
        for sid in switch_ids:
            offset = random.uniform(0, span) if jitter else 0.0
            added += int(bool(self.client.zadd(
                DUE_KEY, {str(int(sid)): now + offset}, nx=True)))
        return added

    def remove(self, switch_id: int) -> None:
        sid = str(int(switch_id))
        self.client.zrem(DUE_KEY, sid)

    def due_ids(self, *, limit: int, now: float | None = None) -> list[int]:
        moment = self._clock() if now is None else now
        rows = self.client.zrangebyscore(DUE_KEY, "-inf", moment,
                                         start=0, num=max(0, int(limit)))
        return [int(item) for item in rows]

    def inflight_count(self) -> int:
        return int(self.client.hlen(INFLIGHT_KEY))

    def inflight_ids(self) -> set[int]:
        return {int(item) for item in self.client.hkeys(INFLIGHT_KEY)}

    def due_total(self) -> int:
        return int(self.client.zcard(DUE_KEY))

    def due_members(self) -> set[str]:
        """due 集合里的全部 member（2026-11-05 B3-1，对账用）。

        必须按 Redis 返回的原样解码（`_text`）：`decode_responses` 没开时
        返回 bytes，直接 `str()` 会得到 `b'2822'` 字面量，对账会以为
        所有设备都缺。2026-11-03 掉台事故就是这个坑。
        """
        return {_text(item) for item in self.client.zrange(DUE_KEY, 0, -1)}

    def due_count(self, *, now: float | None = None) -> int:
        moment = self._clock() if now is None else now
        return int(self.client.zcount(DUE_KEY, "-inf", moment))

    # ---- 抢跑 / 结算 ----------------------------------------------------
    def claim(self, switch_id: int, *, lease_sec: int) -> Claim | None:
        sid = str(int(switch_id))
        # 2026-11-05 B3-2（H-02）：token 改成**可字典序比较**的单调前缀 + 随机后缀。
        # 原来 `last_poll_token != token` 只挡得住「同一个 token 重试」，挡不住
        # 「A 慢任务被 reap → B 抢到新 token → A 后到」这种跨 token 双结算。
        # `persist_switch` 的栅栏同步改为 `last_poll_token < token`。
        # 毫秒前缀 + 12 位随机后缀共 26 字符，`last_poll_token VARCHAR(64)` 放得下；
        # `_FINISH_LUA` / `_ABORT_LUA` 的前缀比对用 `token .. '|'`，连字符无害。
        now = self._clock()
        token = f"{int(now * 1000):013d}-{uuid.uuid4().hex[:12]}"
        code = int(self.client.eval(
            _CLAIM_LUA, 5, DUE_KEY, URGE_KEY, INFLIGHT_KEY, INFLIGHT_EXP_KEY,
            URGE_SEEN_KEY, sid, repr(float(now)), token, int(lease_sec),
        ))
        self._bump(code)
        if code != CLAIM_GRANTED:
            return None
        return Claim(switch_id=int(switch_id), token=token,
                     started_wall=now, started_mono=self._mono())

    def claim_probe(self, switch_id: int, *, lease_sec: int) -> Claim | None:
        """trap 探测的抢跑：**只避让 inflight，不看 due**。

        与周期 `claim` 共用 inflight/exp 与同一套单调 token 规则：
        探测先完成时写 `last_poll_token`，下一个周期轮的 token 更晚，不会被挡；
        反过来，周期轮正在跑时探测拿不到 inflight，请求留在队列里下一跳再试。
        """
        sid = str(int(switch_id))
        now = self._clock()
        token = f"{int(now * 1000):013d}-{uuid.uuid4().hex[:12]}"
        code = int(self.client.eval(
            _CLAIM_PROBE_LUA, 2, INFLIGHT_KEY, INFLIGHT_EXP_KEY,
            sid, repr(float(now)), token, int(lease_sec),
        ))
        if code != CLAIM_GRANTED:
            return None
        return Claim(switch_id=int(switch_id), token=token,
                     started_wall=now, started_mono=self._mono())

    def finish(self, claim: Claim, *, period_sec: int, interval_sec: int | None = None) -> dict:
        """结算并排下一次。`interval_sec` 用调用方量到的本轮间隔（缺省用耗时现算）。"""
        now = self._clock()
        elapsed = max(0.0, self._mono() - claim.started_mono)
        period = float(max(1, int(period_sec)))
        interval = float(interval_sec) if interval_sec is not None else max(period, elapsed)
        next_at = claim.started_wall + interval
        matched, written, urged = self.client.eval(
            _FINISH_LUA, 5, DUE_KEY, URGE_KEY, INFLIGHT_KEY, INFLIGHT_EXP_KEY,
            URGE_SEEN_KEY, str(int(claim.switch_id)), claim.token,
            repr(float(next_at)), repr(float(now)),
        )
        return {
            "poll_length_sec": round(elapsed, 3),
            "period_sec": int(period),
            "interval_sec": round(interval, 3),
            "gap_sec": round(max(0.0, float(written or now) - now), 3),
            "inflight_matched": bool(int(matched)),
            "urged": bool(int(urged)),
        }

    def abort(self, claim: Claim) -> None:
        try:
            self.client.eval(_ABORT_LUA, 3, DUE_KEY, INFLIGHT_KEY, INFLIGHT_EXP_KEY,
                             str(int(claim.switch_id)), claim.token)
        except Exception:  # noqa: BLE001 —— 兜底路径，失败就让键自己过期
            pass

    # ---- 回收 / 观测 ----------------------------------------------------
    def reap(self, *, now: float | None = None) -> list[int]:
        """回收"租约已过、进程大概已经死了"的 inflight，把 due 提前到现在重试。

        **必须校验 token 还在**：`inflight_exp` 与 `inflight` 是同一次写入，
        但两个键的删除不是原子的；只按 exp 回收会把**别人刚抢到**的那一条清掉。

        **必须按 Redis 返回的原样解码**：`redis_client()` 没开 `decode_responses`，
        `zrangebyscore` 返回 bytes。直接 `str(raw)` 会得到字面量 `b'2822'`，
        于是 `hget` 查不到（走"token 已不在"分支）、`zrem` 也删不掉，
        这一跳静默空转、且每 10 秒重复一次——2026-11-03 16:39 一次 worker 重启
        就这样把三台正在跑的交换机永久留在 inflight 里，再没被采集过。
        """
        moment = self._clock() if now is None else now
        expired = self.client.zrangebyscore(INFLIGHT_EXP_KEY, "-inf", moment)
        reaped: list[int] = []
        for raw in expired:
            sid = _text(raw)
            value = self.client.hget(INFLIGHT_KEY, sid)
            if value is None:
                self.client.zrem(INFLIGHT_EXP_KEY, sid)
                continue
            try:
                lease_until = float(_text(value).rsplit("|", 1)[-1])
            except ValueError:
                lease_until = 0.0
            if lease_until > moment:
                continue
            self.client.hdel(INFLIGHT_KEY, sid)
            self.client.zrem(INFLIGHT_EXP_KEY, sid)
            self.client.zadd(DUE_KEY, {sid: moment}, xx=True)
            reaped.append(int(sid))
        return reaped

    def heartbeat(self, now: float | None = None) -> None:
        moment = self._clock() if now is None else now
        self.client.set(HEARTBEAT_KEY, repr(float(moment)), ex=HEARTBEAT_TTL_SEC)

    def state(self, *, now: float | None = None) -> dict:
        moment = self._clock() if now is None else now
        out = {"due_total": 0, "overdue": 0, "inflight": 0,
               "oldest_overdue_sec": None, "next_due_in_sec": None,
               "urge": None, "heartbeat_age_sec": None,
               "watchdog_sec": COLLECT_WATCHDOG_SEC,
               # 2026-11-05 B1-3（H-16）：连续补种失败次数（1 小时窗口）。
               "seed_fail_count": 0}
        try:
            out["due_total"] = int(self.client.zcard(DUE_KEY))
            out["overdue"] = int(self.client.zcount(DUE_KEY, "-inf", moment))
            out["inflight"] = int(self.client.hlen(INFLIGHT_KEY))
            first = self.client.zrange(DUE_KEY, 0, 0, withscores=True)
            if first:
                out["next_due_in_sec"] = round(float(first[0][1]) - moment, 1)
            if out["overdue"]:
                oldest = self.client.zrangebyscore(DUE_KEY, "-inf", moment,
                                                   start=0, num=1, withscores=True)
                if oldest:
                    out["oldest_overdue_sec"] = round(moment - float(oldest[0][1]), 1)
            urge = self.client.get(URGE_KEY)
            out["urge"] = float(urge) if urge is not None else None
            beat = self.client.get(HEARTBEAT_KEY)
            out["heartbeat_age_sec"] = round(moment - float(beat), 1) if beat else None
            seed_fail = self.client.get(SEED_FAIL_KEY)
            out["seed_fail_count"] = int(_text(seed_fail)) if seed_fail is not None else 0
        except Exception:  # noqa: BLE001 —— 读降级：字段全 null，界面写"未知"
            return out
        return out

    def _bump(self, code: int) -> None:
        name = {CLAIM_INFLIGHT: "in_flight", CLAIM_NOT_DUE: "not_due",
                CLAIM_UNSCHEDULED: "unscheduled"}.get(code, "claimed")
        key = f"netpulse:collect:tick:{name}"
        try:
            pipe = self.client.pipeline()
            pipe.incr(key)
            pipe.expire(key, _COUNTER_TTL_SEC)
            pipe.execute()
        except Exception:  # noqa: BLE001
            pass


def request_urge(client, *, ttl_sec: int, now: float | None = None) -> dict:
    """全局催采：把 `urge` 写成一个 epoch，`min(due, urge)` 让所有设备立即到期一次。

    **不重写每台的 due**：重写会毁掉锚点，还会在 77 台上同时制造一次尖峰。
    重复点击**合并**（`nx=True`：不叠加轮次、不更新时间戳、不延长 TTL）；
    只有真的创建了新一轮才清 `URGE_SEEN_KEY`，让每台重新获得一次催采额度。
    （2026-11-05 B1-2 订正旧 docstring：「重复点击只更新时间戳」与 `nx=True`
    的实际行为相反。）
    """
    # `now` 只用于测试注入假时钟：生产调用方不传，仍是 `time.time()`。
    # 与 `collect_schedule` 其它接口（Scheduler 的 clock=）同一口径。
    moment = time.time() if now is None else float(now)
    created = bool(client.eval(
        _REQUEST_URGE_LUA, 2, URGE_KEY, URGE_SEEN_KEY,
        repr(float(moment)), int(ttl_sec),
    ))
    return {"requested": True, "coalesced": not created,
            "urge_ttl_sec": int(ttl_sec)}
