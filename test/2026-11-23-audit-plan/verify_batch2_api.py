"""批次 2 接口冒烟（2026-11-23，V7 §8.8）。

**为什么要真发一次请求**：本仓库没有 HTTP 层测试，端点函数体里的全局名只有请求
到达那一刻才解析。本批改了 `GET /api/v1/audit-logs`、`GET /api/v1/block-records`
的查询参数与返回体，并新增 `GET /api/v1/timeline`——`scan_endpoint_names.py`
只能查名字有没有漏 import，查不到「参数解析错」与「返回体形状」。

流程：复用一条临时 viewer 账号 → 登录 → 打四个端点（含两条 400）→ 置回不可用。
**只读**：不写业务表、不连设备。
"""

import json
import urllib.error
import urllib.request

from sqlalchemy import select
from sqlalchemy.orm import Session

import netpulse.dm_dialect  # noqa  —— 注册达梦方言，顺序不能挪
from netpulse.auth import hash_password
from netpulse.db import make_engine
from netpulse.main import load_password
from netpulse.models import User

BASE = "http://127.0.0.1:8080"
USERNAME = "batch2-verify"
PASSWORD = "verify-only-not-a-real-secret"


def _request(path, token=None, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data,
                                 method="POST" if payload is not None else "GET")
    if payload is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, {"raw": body}


def main() -> None:
    engine = make_engine(load_password())
    with Session(engine) as session:
        user = session.scalars(
            select(User).where(User.username == USERNAME)).one_or_none()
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
        status, body = _request("/api/v1/session",
                                payload={"username": USERNAME, "password": PASSWORD})
        assert status == 200, body
        token = body["token"]

        status, body = _request("/api/v1/audit-logs?limit=5", token)
        assert status == 200 and body["code"] == 0, body
        data = body["data"]
        assert isinstance(data["items"], list) and isinstance(data["total"], int), data
        print(f"audit-logs 默认      total={data['total']} items={len(data['items'])}")
        if data["items"]:
            first = data["items"][0]
            assert {"actor_kind", "action", "username"} <= set(first), first
            print(f"  首行 {first['actor_kind']} · {first['username']} · {first['action']}")

        status, body = _request("/api/v1/audit-logs?actor_kind=system&limit=20", token)
        assert status == 200, body
        kinds = {row["actor_kind"] for row in body["data"]["items"]}
        assert kinds <= {"system"}, kinds
        print(f"audit-logs system    total={body['data']['total']} kinds={kinds}")

        status, body = _request("/api/v1/audit-logs?actor_kind=robot", token)
        assert status == 400, (status, body)
        print(f"audit-logs 坏主体    {status} {body.get('message')}")

        status, body = _request("/api/v1/audit-logs?since=not-a-time", token)
        assert status == 400, (status, body)
        print(f"audit-logs 坏时间    {status} {body.get('message')}")

        status, body = _request("/api/v1/block-records?operator_kind=system&limit=5", token)
        assert status == 200 and body["code"] == 0, body
        rows = body["data"]
        assert all(row["operator_kind"] == "system" for row in rows)
        print(f"block-records system 返回 {len(rows)} 条")
        target = 3172
        if rows:
            first = rows[0]
            assert {"operator_source", "trigger", "related"} <= set(first), first
            target = first["switch_id"]
            print("  首行 主体={} 来源={} 触发={} 审计={}".format(
                first["operator"], first["operator_source"], first["trigger"],
                first["related"]["audit_id"]))

        status, body = _request(
            f"/api/v1/timeline?switch_id={target}&limit=10", token)
        assert status == 200 and body["code"] == 0, body
        data = body["data"]
        assert isinstance(data["items"], list), data
        sources = [item["source"] for item in data["items"]]
        assert set(sources) <= {"block", "audit", "event"}, sources
        print(f"timeline switch={target} 返回 {len(data['items'])} 条 sources={sources}")
        if data["items"]:
            print("  最新条目：", json.dumps(data["items"][0], ensure_ascii=False))

        print("\n结论：四个端点都真打通了；两条非法参数是 400，不是 500 也不是空列表。")
    finally:
        with Session(engine) as session:
            user = session.get(User, user_id)
            user.is_active = False
            session.commit()
        print(f"临时账号 {USERNAME} 已置为不可用（id={user_id}，行保留）。")


if __name__ == "__main__":
    main()