"""trap → 按台即时探测的**请求队列**（2026-11-19，P4）。

trap 只写一个「请尽快采这台」的请求，**不改 `due`、不替调度做决定**：

| 键 | 类型 | 含义 |
|---|---|---|
| `netpulse:collect:trap_probe` | ZSET | member = `switch_id`，score = **请求过期时刻** |
| `netpulse:collect:trap_probe:seen:<sid>` | STRING | `SET NX EX 10`，合并同一台的高频插拔 |
| `netpulse:isolate:ports` | SET | `switch_id|ifindex`，**未释放隔离口**（trap 抑制豁免） |

**score 存过期时刻而不是到期时刻**：请求一写入就该被派发（到期 = 写入时刻），
真正需要的是「30 秒还没派出去就丢弃」——存过期时刻让 `ZREMRANGEBYSCORE` 一条命令清干净。
派发时按 score 升序取，先到期的先处理。

**写路径 fail-close**：Redis 不可用时 listener **不写**请求（只记日志/计数）。
读路径保持宽松：抑制豁免读不到就**不豁免**（宁可不探，不误探）。

**不在这里 claim**：`claim_probe` 与 `poll_switch` 的 inflight 共用一套锁，
放在 `collect_schedule.Scheduler`；本模块只管队列本身。
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)

ENABLED_ENV = "TRAP_TRIGGERED_PROBE"
#: 准入联动：没显式配 `TRAP_TRIGGERED_PROBE` 时，跟随 `ENFORCE_MODE`
#: （`dry_run` / `apply` 即视为「对设备开了准入」）。显式 0 仍可单独关掉。
ENFORCE_ENV = "ENFORCE_MODE"
ENFORCE_ON = ("dry_run", "apply")
PROBE_KEY = "netpulse:collect:trap_probe"
SEEN_PREFIX = "netpulse:collect:trap_probe:seen:"
ISOLATE_PORTS_KEY = "netpulse:isolate:ports"

#: 请求寿命。超过 30 秒还没被派发就丢弃；周期轮已经会覆盖这一台。
PROBE_TTL_SEC = 30
#: 同一台 10 秒内的多次插拔只留一条请求。
PROBE_COALESCE_SEC = 10


def enabled() -> bool:
    """是否写探测请求。

    **显式配置优先**：`TRAP_TRIGGERED_PROBE` 给了值就按它（`1/true/yes/on` 为开）。
    **没配时跟随 `ENFORCE_MODE`**（2026-11-20 用户要求）：准入一旦进入
    `dry_run` / `apply`，插拔 Trap 就该尽快补一轮采集，不再要求运维记得
    另开一个开关。`ENFORCE_MODE=off` 仍然等于关——没有准入就没有加速的必要。
    """
    raw = os.environ.get(ENABLED_ENV)
    if raw is not None:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    mode = (os.environ.get(ENFORCE_ENV) or "off").strip().lower()
    return mode in ENFORCE_ON


def member(switch_id, ifindex) -> str:
    return f"{int(switch_id)}|{int(ifindex)}"


def request(client, switch_id, *, now: float, ttl_sec: int = PROBE_TTL_SEC,
            coalesce_sec: int = PROBE_COALESCE_SEC) -> bool:
    """为这台设备写一条探测请求。返回是否真的新写入。

    `SET NX EX` 占「本台 10 秒内已请求过」，只有抢到的那个包才 `ZADD`；
    抢不到说明刚写过，**不延长过期时刻**（那会让持续插拔把请求一直续命）。
    """
    if not enabled() or client is None or switch_id is None:
        return False
    sid = str(int(switch_id))
    try:
        if not client.set(f"{SEEN_PREFIX}{sid}", "1", nx=True, ex=int(coalesce_sec)):
            return False
        client.zadd(PROBE_KEY, {sid: float(now) + float(ttl_sec)})
        return True
    except Exception as exc:  # noqa: BLE001 —— 写路径 fail-close
        log.warning("trap 探测请求写入失败（本条不探测）：%s", exc)
        return False


def drop_expired(client, *, now: float) -> int:
    if client is None:
        return 0
    try:
        return int(client.zremrangebyscore(PROBE_KEY, "-inf", float(now)))
    except Exception as exc:  # noqa: BLE001
        log.warning("清理过期 trap 探测请求失败：%s", exc)
        return 0


def pending(client, *, now: float) -> list[tuple[int, float]]:
    """未过期的请求，按过期时刻升序（`(switch_id, expires_at)`）。

    Redis 不可用返回空列表；调用方据此本轮不派探测，而不是抛异常挡周期派发。
    """
    if client is None:
        return []
    try:
        rows = client.zrangebyscore(
            PROBE_KEY, float(now), "+inf", withscores=True)
        return [(int(item), float(score)) for item, score in rows]
    except Exception as exc:  # noqa: BLE001
        log.warning("读取 trap 探测请求失败：%s", exc)
        return []


def discard(client, switch_id) -> None:
    if client is None:
        return
    try:
        client.zrem(PROBE_KEY, str(int(switch_id)))
    except Exception as exc:  # noqa: BLE001
        log.warning("移除 trap 探测请求失败：%s", exc)


def depth(client, *, now: float) -> int | None:
    """未过期请求数；Redis 读不到返回 `None`（不是 0）。"""
    if client is None:
        return None
    try:
        return int(client.zcount(PROBE_KEY, float(now), "+inf"))
    except Exception as exc:  # noqa: BLE001
        log.warning("读取 trap 探测队列深度失败：%s", exc)
        return None


def mark_isolated(client, switch_id, ifindex) -> bool:
    """登记「这个口处于未释放隔离态」。

    只影响 trap 的 60 秒 recent-collect 抑制豁免；Redis 失败返回 False，
    调用方不必回滚任何业务写入——丢掉豁免只是少一次加速。
    """
    if client is None:
        return False
    try:
        client.sadd(ISOLATE_PORTS_KEY, member(switch_id, ifindex))
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("登记隔离口失败（trap 抑制豁免不生效）：%s", exc)
        return False


def clear_isolated(client, switch_id, ifindex) -> bool:
    if client is None:
        return False
    try:
        client.srem(ISOLATE_PORTS_KEY, member(switch_id, ifindex))
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("清除隔离口失败：%s", exc)
        return False


def is_isolated(client, switch_id, ifindex) -> bool:
    """该口是否在未释放隔离集合里。**读不到一律 False**（不豁免）。"""
    if client is None or switch_id is None or ifindex is None:
        return False
    try:
        return bool(client.sismember(ISOLATE_PORTS_KEY, member(switch_id, ifindex)))
    except Exception:  # noqa: BLE001
        return False
