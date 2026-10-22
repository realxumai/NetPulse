"""W1-1 端到端：临时用户登录 → 列表接口全参数 → 清理。只读记录，不解除、不改库。

临时用户只用于登录验证，脚本结束（含异常）一定删掉。
口令是脚本内的临时常量（跑完即删用户），**不是产品账号口令**；库口令仍只从
`dm8/netpulse.pwd` 读，脚本里没有明文。
"""
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, r"D:\test\NetPulse\backend")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.auth import hash_password  # noqa: E402
from netpulse.db import make_engine, utcnow  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.models import User  # noqa: E402

BASE = "http://127.0.0.1:8080"
TEMP_USER = "w1-verify-tmp"
TEMP_PASSWORD = "W1-verify-1a2b3c"


def post(path, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def get(path, token=None):
    headers = {"Authorization": "Bearer " + token} if token else {}
    req = urllib.request.Request(BASE + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


engine = make_engine(load_password())
with Session(engine) as session:
    old = session.scalars(select(User).where(User.username == TEMP_USER)).all()
    for row in old:
        session.delete(row)
    session.add(User(username=TEMP_USER, password_hash=hash_password(TEMP_PASSWORD),
                     is_active=True, created_at=utcnow()))
    session.commit()

try:
    status, body = post("/api/v1/session", {"username": TEMP_USER, "password": TEMP_PASSWORD})
    print("登录:", status)
    token = body["token"]

    status, body = get("/api/v1/block-records", token)
    print("\nGET /api/v1/block-records ->", status)
    rows = body.get("data") or []
    print("  行数:", len(rows))
    for row in rows:
        print(f"  id={row['id']} sw={row['switch_name']}({row['switch_id']}) port={row['port_name']}"
              f" action={row['action_taken']} result={row['result']} released={row['released']}"
              f" fp={row['is_false_positive']}")
        print(f"     cmd={row['cmd_sent']!r} snapshot_id={row['snapshot_id']}"
              f" released_at={row['released_at']} created_at={row['created_at']}")
    if rows:
        print("  字段:", sorted(rows[0].keys()))

    for query, label in (
        ("?released=false", "未释放"),
        ("?released=true", "已释放"),
        ("?limit=1", "limit=1"),
        ("?limit=0", "limit=0（夹到 1）"),
        ("?limit=99999", "limit=99999（夹到上限）"),
        ("?switch_id=111", "switch_id=111"),
        ("?switch_id=999999", "不存在的交换机"),
    ):
        status, body = get("/api/v1/block-records" + query, token)
        print(f"  {label:<22} -> {status} 行数 {len(body.get('data') or [])}")

    status, _ = get("/api/v1/block-records")
    print("\n未登录 ->", status)

    # 解除在 off 模式下必须 409 且不连设备（不传 current_config）
    status, body = post("/api/v1/block-records/1/release", {}, token)
    print("POST release(off) ->", status, body.get("message"), body.get("data"))
    status, body = post("/api/v1/block-records/1/release", {"current_config": "x"}, token)
    print("POST release(current_config) ->", status, body.get("message"))
finally:
    with Session(engine) as session:
        for row in session.scalars(select(User).where(User.username == TEMP_USER)).all():
            session.delete(row)
        session.commit()
    print("\n临时用户已删除")

html = Path(r"D:\test\NetPulse\frontend\static\index.html").read_text(encoding="utf-8")
js = Path(r"D:\test\NetPulse\frontend\static\app.js").read_text(encoding="utf-8")
print("\n静态断言:")
print("  index 含 blocks section:", "page === 'blocks'" in html)
print("  index 含菜单项:", 'index="blocks"' in html)
print("  index 含解除对话框:", "releaseVisible" in html)
print("  index 策略表用 scopeText:", "scopeText(scope.row)" in html)
print("  app.js 含 loadBlockRecords:", "function loadBlockRecords" in js)
print("  app.js 导出 releaseBlock:", "releaseBlock, flagFalsePositive" in js)
print("  app.js 含 enforce_off 文案:", "enforce_off" in js)
