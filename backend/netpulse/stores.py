"""副本数与 nonce。副本数不进表，写在 Redis 键上。"""

import json
from pathlib import Path

from netpulse.errors import StoreDown

REPLICA_KEY = "netpulse:COLLECT_REPLICAS"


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
    """本机没有 Redis 时的开发回退。确认仍要写审计。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def get(self) -> int | None:
        if not self.path.is_file():
            return None
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        value = payload.get("value")
        return None if value is None else int(value)

    def set(self, value: int) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"value": int(value)}), encoding="utf-8")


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
