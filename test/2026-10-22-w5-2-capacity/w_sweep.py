"""W5-2 续：W 扫描实验——降频后到底需要多少个 worker。

**为什么直接扫 W 而不是只算 Load**：§2.5 的建议值 `W_rec = ceil(Load/0.7)` 是
「工时不超载」的配额，而 **SLA 的直接证据是实测墙钟**（一轮要在 P 内跑完）。
两者不等价——10-20 已经证伪「加 W 能救 SLA」（W 8->19 只快 1.21× 而逐台耗时反涨 85%）。

**扫法**：每档 W 连跑 2 轮，记墙钟、逐台耗时之和、慢台数。
**逐台耗时要记**——§2.5 明确「拿被并发挤慢的数去替换 Load 会悄悄低估真实负载」，
所以 W 变小会让每台变慢，`Load` 不是常数。
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, r"D:\test\NetPulse\backend")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.auth import hash_password  # noqa: E402
from netpulse.db import make_engine, utcnow  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.models import User  # noqa: E402

BASE = "http://127.0.0.1:8080"
USER = "w5-sweep-tmp"
PASSWORD = "W5-sweep-6y7u8i"
REPLICA_FILE = Path(r"D:\test\NetPulse\backend\.runtime\collect_replicas.json")
engine = make_engine(load_password())


def call(method, path, token=None, body=None):
    headers = {}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def set_workers(n):
    REPLICA_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPLICA_FILE.write_text(json.dumps({"value": int(n)}), encoding="utf-8", newline="\n")


with Session(engine) as session:
    for row in session.scalars(select(User).where(User.username == USER)).all():
        session.delete(row)
    session.add(User(username=USER, password_hash=hash_password(PASSWORD),
                     is_active=True, created_at=utcnow()))
    session.commit()

original = REPLICA_FILE.read_text(encoding="utf-8") if REPLICA_FILE.is_file() else None
print("原副本数文件:", original)

try:
    status, body = call("POST", "/api/v1/session", body={"username": USER, "password": PASSWORD})
    token = body["token"]
    for workers in (19, 13, 8):
        set_workers(workers)
        print(f"\n=== W = {workers} ===")
        for i in range(2):
            status, body = call("POST", "/api/v1/collect/round", token)
            deadline = time.time() + 900
            while time.time() < deadline:
                status, body = call("GET", "/api/v1/collect/round", token)
                if not (body.get("data") or {}).get("running"):
                    break
                time.sleep(5)
            time.sleep(2)
        with Session(engine) as session:
            row = session.execute(text(
                "select id, message from task_runs order by id desc limit 2")).all()
        for rid, msg in reversed(row):
            m = json.loads(msg)
            per = m.get("per_switch_sec") or {}
            t = [float(v.get("mac") or 0) + float(v.get("side") or 0)
                 for v in per.values() if v.get("mac") is not None]
            t_sorted = sorted(t)
            n = len(t_sorted)
            import math
            p95 = t_sorted[max(1, math.ceil(0.95 * n)) - 1] if n else 0
            med = t_sorted[n // 2] if n else 0
            slow = sum(1 for x in t_sorted if x > 2 * med)
            print(f"  run {rid}: wall={m.get('duration_sec')}s  ΣT={sum(t):.1f}s  "
                  f"逐台中位={med:.2f}s P95={p95:.2f}s 慢台={slow} "
                  f"failed={len(m.get('failed') or [])} side_skipped={m.get('side_skipped')}")
finally:
    if original is not None:
        REPLICA_FILE.write_text(original, encoding="utf-8", newline="\n")
    else:
        REPLICA_FILE.unlink(missing_ok=True)
    with Session(engine) as session:
        for row in session.scalars(select(User).where(User.username == USER)).all():
            session.delete(row)
        session.commit()
    print("\n副本数文件已还原:", REPLICA_FILE.read_text(encoding="utf-8") if REPLICA_FILE.is_file() else "<不存在>")
    print("临时用户已删除")
