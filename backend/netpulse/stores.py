"""副本数与 nonce。副本数不进表，写在 Redis 键上。"""

import json
from pathlib import Path

from netpulse.errors import StoreDown

REPLICA_KEY = "netpulse:COLLECT_REPLICAS"
# 采集周期 `P`。**与副本数同一个存储**（都是运行参数，不进表）。
PERIOD_KEY = "netpulse:COLLECT_PERIOD_SEC"

# 键为空时的**死值**，不是建议 `W`。取向导 20 台档的初值（8，§2.5）。
# 为什么要一个非 1 的回落值：`run_round` 的工人池大小就是这个数，回落到 1
# 等于 3-1 白做——77 台还是要跑十分钟。为什么是 8 而不是 13/19：那两档是
# §2.5 按实测 `Load` 现算的建议值，**未经人工确认不得当成运行值**。
DEFAULT_COLLECT_WORKERS = 8

# 采集周期 `P` 的默认秒数。**2026-10-22 按 W5-2 的实测口径取 90**：
# 降频后整轮墙钟中位 62.4 秒（20 轮真机、77/77 零失败），`P=90` 有 21~28 秒余量。
# **而 `P=60` 在现架构下达不到**——每轮有 14.6~18.8 秒的固定开销
# （结算 + 落库 + 事务 + barrier，不随副本数变化），墙钟下限约 65~67 秒。
# 见 V7 §2.5.2 的「降频后的重算结果」。
DEFAULT_COLLECT_PERIOD_SEC = 90

# `P` 的允许范围。下限 30 秒（低于它连一轮都跑不完）、上限 3600 秒（一小时）。
MIN_COLLECT_PERIOD_SEC = 30
MAX_COLLECT_PERIOD_SEC = 3600

ROOT = Path(__file__).resolve().parents[2]


def default_replica_store() -> "FileReplicaStore":
    """单机部署的副本数文件。路径与 `main.py` 一致。"""
    return FileReplicaStore(ROOT / "backend" / ".runtime" / "collect_replicas.json")


def configured_workers(store=None, *, default: int = DEFAULT_COLLECT_WORKERS) -> int:
    """本轮同时取数的设备数 `W`。读 `COLLECT_REPLICAS`，读不到就用死值。

    **只读，不写**：建议值仍要人工确认才写键（§2.5.2 第 5 条）。
    `StoreDown` 与脏值都回落，不把「副本数没配好」升级成「整轮采集失败」——
    采集的正确性不依赖这个数，它只决定一轮跑多快。
    """
    store = store or default_replica_store()
    try:
        value = store.get()
    except (StoreDown, OSError, ValueError):
        return default
    if value is None or int(value) < 1:
        return default
    return int(value)


class MemoryNonce:
    def __init__(self):
        self.seen: set[tuple[int, str]] = set()

    def claim(self, client_id: int, nonce: str) -> bool:
        key = (client_id, nonce)
        if key in self.seen:
            return False
        self.seen.add(key)
        return True


class RedisNonce:
    def __init__(self, client, ttl_sec: int = 600):
        self.client = client
        self.ttl_sec = ttl_sec

    def claim(self, client_id: int, nonce: str) -> bool:
        try:
            return bool(self.client.set(f"netpulse:nonce:{client_id}:{nonce}", "1", nx=True, ex=self.ttl_sec))
        except Exception as exc:
            raise StoreDown(str(exc.__class__.__name__)) from exc


class FileReplicaStore:
    """本机没有 Redis 时的开发回退。确认仍要写审计。

    **同一个文件存副本数与周期**（`{"value": 19, "period_sec": 90}`）：
    它们都是运行参数，**都不进表**（V7 §7.2 的表清单不因它们增加）。
    老文件只有 `value` 时，`period_sec` 读不到 → 回落默认值。
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _read(self) -> dict:
        if not self.path.is_file():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def _write(self, payload: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(payload), encoding="utf-8", newline="\n")

    def get(self) -> int | None:
        value = self._read().get("value")
        return None if value is None else int(value)

    def set(self, value: int) -> None:
        payload = self._read()
        payload["value"] = int(value)
        self._write(payload)

    def get_period(self) -> int | None:
        value = self._read().get("period_sec")
        return None if value is None else int(value)

    def set_period(self, seconds: int) -> None:
        payload = self._read()
        payload["period_sec"] = int(seconds)
        self._write(payload)


class RedisReplicaStore:
    def __init__(self, client):
        self.client = client

    def get(self) -> int | None:
        try:
            raw = self.client.get(REPLICA_KEY)
        except Exception as exc:
            raise StoreDown(str(exc.__class__.__name__)) from exc
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("ascii")
        return int(raw)

    def set(self, value: int) -> None:
        try:
            self.client.set(REPLICA_KEY, str(int(value)))
        except Exception as exc:
            raise StoreDown(str(exc.__class__.__name__)) from exc

    def get_period(self) -> int | None:
        try:
            raw = self.client.get(PERIOD_KEY)
        except Exception as exc:
            raise StoreDown(str(exc.__class__.__name__)) from exc
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("ascii")
        return int(raw)

    def set_period(self, seconds: int) -> None:
        try:
            self.client.set(PERIOD_KEY, str(int(seconds)))
        except Exception as exc:
            raise StoreDown(str(exc.__class__.__name__)) from exc


def configured_period(store=None, *, default: int = DEFAULT_COLLECT_PERIOD_SEC) -> int:
    """本轮的采集周期 `P`（秒）。读不到或读坏了都回落默认值。

    **只读，不写**：`P` 同样要人工确认才写（§2.5 的同一条纪律）。
    回落值不是建议值——它是「跑得起来的默认周期」。
    """
    store = store or default_replica_store()
    try:
        value = store.get_period()
    except (StoreDown, OSError, ValueError, AttributeError):
        return default
    if value is None:
        return default
    try:
        value = int(value)
    except (TypeError, ValueError):
        return default
    if value < MIN_COLLECT_PERIOD_SEC or value > MAX_COLLECT_PERIOD_SEC:
        return default
    return value
