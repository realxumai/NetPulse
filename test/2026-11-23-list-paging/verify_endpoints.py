"""列表分页端点端到端验证（2026-11-23 列表口径统一）。

**真走 ASGI 栈**（路由 + 中间件 + 异常处理），不是只调服务函数——本仓库
没有 HTTP 层测试，端点体里的全局名只有请求到达那一刻才解析
（2026-11-23 前踩过：端点引用未 import 的函数，758 条单测全绿而点是 500）。

判据：
  ① `/devices` `/events` `/block-records` `/config-backups` 响应是 `{items,total}`
     且 total 是过滤后全集条数；
  ② `/audit-logs?limit=500` 真能回来 500 以上（旧实现钳在 200）；
  ③ `sort` 白名单生效、非法列给 400；
  ④ `/trap/events` 接 `sort/order`。

用 sqlite 内存库 + 离线会话令牌，不连达梦、不连 Redis、不连设备。
`engine` 之外不传 Docker socket / Redis 等真实依赖。

跑法：`backend/.venv/bin/python test/2026-11-23-list-paging/verify_endpoints.py`
退出码 0 = 全部通过。
"""

import os
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.abspath(os.path.join(HERE, "..", "..", "backend"))
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.join(BACKEND, "tests"))

from cryptography.fernet import Fernet  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from asgi_support import call  # noqa: E402
from netpulse import auth  # noqa: E402
from netpulse.httpapi import create_app  # noqa: E402
from netpulse.models import (  # noqa: E402
    AuditLog, Base, BlockRecord, ConfigBackup, DetectionEvent, DeviceLedger,
    Switch, TrapEvent, User,
)
from netpulse.stores import FileReplicaStore, MemoryNonce  # noqa: E402

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)
T0 = datetime(2026, 11, 20, 8, 0, 0)


def build():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        # 会话令牌只证明「谁签的」，`user_from_session` 还要求这个用户存在且启用。
        session.add(User(username="verify", password_hash="x", role="admin",
                         is_active=True, created_at=T0))
        session.add(Switch(id=7, name="sw-7", ip_address="10.0.0.7",
                           vendor="huawei", is_active=True))
        for index, ip in enumerate(["10.0.0.11", "10.0.0.5", "10.0.0.2"]):
            session.add(DeviceLedger(
                mac_address=f"aa:bb:cc:dd:ee:0{index + 1}", ip_address=ip,
                status="online", miss_rounds=0, current_switch_id=7,
                current_port_name="GE0/0/8",
                last_seen=T0 + timedelta(seconds=index)))
        for index in range(3):
            session.add(DetectionEvent(
                event_type="unauthorized", severity="warning",
                mac_address="aa:bb:cc:dd:ee:01", port_name="GE0/0/8",
                created_at=T0 + timedelta(minutes=index)))
        for index in range(251):
            session.add(AuditLog(username="admin", action="verify",
                                 created_at=T0 + timedelta(seconds=index)))
        for index in range(3):
            session.add(BlockRecord(
                switch_id=7, port_ifindex=8 + index,
                port_name=f"GE0/0/{8 + index}", mac_address="aa:bb:cc:dd:ee:01",
                action_taken="shutdown", result="success",
                operator="system:enforce", created_at=T0,
                released=(index == 0)))
        for index in range(4):
            session.add(ConfigBackup(
                switch_id=7, content="sysname sw-7", size_bytes=index,
                checksum="c", created_at=T0 + timedelta(minutes=index)))
        for index in range(3):
            session.add(TrapEvent(
                source_ip=f"10.0.0.{index + 1}", event_type="link_up",
                outcome="accepted",
                received_at=T0 + timedelta(seconds=index)))
        session.commit()
    return engine


def main():
    engine = build()
    key = Fernet.generate_key()
    app = create_app(engine=engine, nonce=MemoryNonce(),
                     replicas=FileReplicaStore(os.devnull),
                     master_keys=[Fernet(key)], master_raw=key,
                     clock=lambda: NOW)
    token = auth.issue_session("verify", key, NOW)
    headers = {"Authorization": "Bearer " + token}
    failures = []

    def check(label, condition, detail=""):
        state = "PASS" if condition else "FAIL"
        print(f"[{state}] {label}" + (f" — {detail}" if detail and not condition else ""))
        if not condition:
            failures.append(label)

    def get(path, query=""):
        return call(app, path=path, query=query, headers=headers)

    import json

    def body(path, query=""):
        status, _, payload = get(path, query)
        return status, json.loads(payload.decode("utf-8"))

    status, data = body("/api/v1/devices", "limit=2&offset=0")
    check("devices 200", status == 200, str(status))
    page = data.get("data") or {}
    check("devices {items,total}", isinstance(page.get("items"), list)
          and page.get("total") == 3, json.dumps(page)[:120])
    check("devices 分页只回 2 条", len(page.get("items") or []) == 2)
    status, data = body("/api/v1/devices", "limit=10&sort=ip_address&order=ascending")
    ips = [row["ip_address"] for row in (data.get("data") or {}).get("items", [])]
    check("devices IP 数值序", ips == ["10.0.0.2", "10.0.0.5", "10.0.0.11"], str(ips))
    status, data = body("/api/v1/devices", "sort=password")
    check("devices 非法排序 400", status == 400, str(status))

    status, data = body("/api/v1/events", "limit=2")
    check("events 200 + total", status == 200
          and (data.get("data") or {}).get("total") == 3, str(status))

    status, data = body("/api/v1/audit-logs", "limit=500")
    items = (data.get("data") or {}).get("items") or []
    total = (data.get("data") or {}).get("total")
    check("audit-logs 上限到 500（旧实现钳 200）", status == 200
          and total == 251 and len(items) == 251, f"status={status} total={total} n={len(items)}")
    status, data = body("/api/v1/audit-logs", "sort=username&order=ascending")
    check("audit-logs 排序参数被接受", status == 200, str(status))

    status, data = body("/api/v1/block-records", "limit=1&released=false")
    page = data.get("data") or {}
    check("block-records {items,total}", status == 200
          and page.get("total") == 2 and len(page.get("items") or []) == 1,
          json.dumps(page)[:120])

    status, data = body("/api/v1/config-backups", "switch_id=7&limit=2&offset=1")
    page = data.get("data") or {}
    check("config-backups {items,total}", status == 200
          and page.get("total") == 4 and len(page.get("items") or []) == 2,
          json.dumps(page)[:120])

    status, data = body("/api/v1/trap/events", "limit=2&sort=source_ip&order=ascending")
    page = data.get("data") or {}
    sources = [row["source_ip"] for row in page.get("items", [])]
    check("trap/events 排序生效", status == 200
          and sources == ["10.0.0.1", "10.0.0.2"], str(sources))
    status, _ = body("/api/v1/trap/events", "sort=payload")
    check("trap/events 非法排序 400", status == 400, str(status))

    print()
    if failures:
        print(f"FAILED: {len(failures)} 项 — " + "; ".join(failures))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())