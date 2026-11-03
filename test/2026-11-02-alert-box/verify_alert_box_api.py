"""告警提示框的接口侧冒烟（2026-11-02，V7 §26.8）。

**为什么要真发一次请求**：本仓库没有 HTTP 层测试，端点函数体里的全局名只有请求
到达那一刻才解析（AGENTS「新增或改动的 HTTP 端点必须真发一次请求」）。本轮改的是
`status_service.list_status` 的返回体，`_last_round` / `_open_block_records` 都是
新加的全局名——`import` 过得去不代表请求打得通。

流程：建临时账号 → 登录拿 token → `GET /api/v1/status/switches` → 打印新增字段
→ **把临时账号置 `is_active=0`**（不删行，保留可追溯）。
"""

import json
import urllib.request
import urllib.error

from sqlalchemy import select

import netpulse.dm_dialect  # noqa  —— 注册达梦方言，顺序不能挪
from netpulse.auth import hash_password
from netpulse.db import make_engine
from netpulse.main import load_password
from netpulse.models import User

BASE = "http://127.0.0.1:8080"
USERNAME = "alert-box-verify"
PASSWORD = "verify-only-not-a-real-secret"


def _post(path, payload, token=None):
    req = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get(path, token):
    req = urllib.request.Request(BASE + path)
    req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    engine = make_engine(load_password())
    from sqlalchemy.orm import Session

    with Session(engine) as session:
        user = session.scalars(select(User).where(User.username == USERNAME)).one_or_none()
        if user is None:
            user = User(username=USERNAME, password_hash=hash_password(PASSWORD),
                        role="viewer", is_active=True)
            session.add(user)
        else:
            user.password_hash = hash_password(PASSWORD)
            user.is_active = True
        session.commit()
        user_id = int(user.id)

    try:
        token = _post("/api/v1/session", {"username": USERNAME, "password": PASSWORD})["token"]
        payload = _get("/api/v1/status/switches", token)
        assert payload.get("code") == 0, f"接口非 0：{payload}"
        summary = payload["data"]["summary"]
        print("period_sec         =", summary.get("period_sec"))
        print("stalled            =", summary.get("stalled"))
        print("last_round         =", json.dumps(summary.get("last_round"), ensure_ascii=False))
        print("open_block_records =", summary.get("open_block_records"))
        print("counts             =", json.dumps(summary.get("counts"), ensure_ascii=False))
        assert "last_round" in summary, "summary 里没有 last_round —— 新字段没生效"
        assert "open_block_records" in summary, "summary 里没有 open_block_records"
        assert isinstance(summary["open_block_records"], int), "未释放阻断数必须是整数（前端要直接判 >0）"
        print("\n结论：接口返回了告警提示框需要的两个字段。")
    finally:
        with Session(engine) as session:
            user = session.get(User, user_id)
            user.is_active = False
            session.commit()
        print(f"临时账号 {USERNAME} 已置为不可用（id={user_id}，行保留）。")


if __name__ == "__main__":
    main()
