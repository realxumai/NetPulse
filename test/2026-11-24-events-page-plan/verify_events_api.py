"""告警端点字段契约验证（2026-11-24 字段链路 P1）。

**真走 ASGI 栈**（路由 + 中间件 + 异常处理），理由同 `2026-11-23-list-paging`：
端点体里的 `switch_brief_map` 只有请求到达那一刻才解析，服务层单测看不见
「端点忘了补派生键」这种漏。

判据：
  ① `/api/v1/events` 的 items 含 16 个键（服务层 14 + 端点补 switch_name/switch_ip）；
  ② `switch_name` / `switch_ip` 由 `switch_id` join 到；
  ③ `switch_id` 为 NULL 的行**照常返回**，两个派生键为 None（不藏行）；
  ④ `ip_address` / `ip_source` / `source_channel` / `handled` 如实透传，不编值；
  ⑤ 非法 sort 仍 400（白名单没被这批改动带松）。

sqlite 内存库 + 离线会话令牌，不连达梦 / Redis / 设备。

跑法：`backend/.venv/bin/python test/2026-11-24-events-page-plan/verify_events_api.py`
退出码 0 = 全部通过。
"""

import json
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
    Base, DetectionEvent, Switch, User,
)
from netpulse.stores import FileReplicaStore, MemoryNonce  # noqa: E402

NOW = datetime(2026, 11, 24, 2, 0, tzinfo=timezone.utc)   # UTC；本地 10:00
T0 = NOW.replace(tzinfo=None)                             # 窗口内（NOW-1h）

#: 服务层 items 的 14 键 + 端点补的 2 个派生键。
EXPECTED_KEYS = {
    "id", "event_type", "mac_address", "ip_address", "ip_source",
    "switch_id", "port_ifindex", "port_name", "port_role",
    "source_channel", "severity", "handled", "detail", "created_at",
    "switch_name", "switch_ip",
}


def build():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(User(username="verify", password_hash="x", role="admin",
                         is_active=True, created_at=T0))
        session.add(Switch(id=7, name="sw-7", ip_address="10.0.0.7",
                           vendor="huawei", is_active=True))
        # 有归属 + 有 IP 的一条（ip_mac_conflict 是当前唯一写 ip_address 的路径）
        session.add(DetectionEvent(
            event_type="ip_mac_conflict", mac_address="aa:bb:cc:dd:ee:09",
            ip_address="10.0.0.9", switch_id=7, port_ifindex=8,
            port_name="GE0/0/8", port_role="user", source_channel="collect",
            severity="warning", handled=False, created_at=T0))
        # 无归属的一条：必须照常返回
        session.add(DetectionEvent(
            event_type="offline", mac_address="aa:bb:cc:dd:ee:0a",
            source_channel="collect", severity="info",
            created_at=T0 + timedelta(seconds=1)))
        # 「未能定位」那一档（2026-11-24）：`uplink_only` 本来就没有 switch_id /
        # port_ifindex，靠 `detail` 区分「物理上没有接入端口」与「查不到」。
        session.add(DetectionEvent(
            event_type="uplink_only", mac_address="aa:bb:cc:dd:ee:0b",
            detail="uplink_only", source_channel="collect", severity="warning",
            created_at=T0 + timedelta(seconds=2)))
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

    def body(path, query=""):
        status, _, payload = call(app, path=path, query=query, headers=headers)
        return status, json.loads(payload.decode("utf-8"))

    # 时间窗必须带：现场 847 万行，不带 since 的 COUNT 约 10 秒
    since = (NOW - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    status, data = body("/api/v1/events", f"limit=10&since={since}")
    page = data.get("data") or {}
    items = page.get("items") or []
    check("events 200 + total=3", status == 200 and page.get("total") == 3,
          f"status={status} total={page.get('total')}")
    check("items 键集合 = 16", bool(items) and set(items[0].keys()) == EXPECTED_KEYS,
          str(sorted(set(items[0].keys()) ^ EXPECTED_KEYS) if items else "no items"))

    by_type = {row["event_type"]: row for row in items}
    joined = by_type.get("ip_mac_conflict") or {}
    check("switch_name 由 switch_id join 到", joined.get("switch_name") == "sw-7",
          str(joined.get("switch_name")))
    check("switch_ip 同时给出", joined.get("switch_ip") == "10.0.0.7",
          str(joined.get("switch_ip")))
    check("ip_address 透传", joined.get("ip_address") == "10.0.0.9",
          str(joined.get("ip_address")))
    check("handled 归一到布尔 false", joined.get("handled") is False,
          repr(joined.get("handled")))
    check("ip_source 无写入点 → None", "ip_source" in joined and joined["ip_source"] is None,
          repr(joined.get("ip_source")))

    orphan = by_type.get("offline") or {}
    check("无归属行仍在列表里", bool(orphan), "offline 行被丢了")
    check("无归属行 switch_name/switch_ip 为 None",
          orphan.get("switch_name") is None and orphan.get("switch_ip") is None,
          f"{orphan.get('switch_name')} / {orphan.get('switch_ip')}")
    check("无归属行 switch_id 为 None", orphan.get("switch_id") is None,
          repr(orphan.get("switch_id")))

    status, _ = body("/api/v1/events", f"since={since}&sort=switch_name")
    check("派生列不进排序白名单（400）", status == 400, str(status))
    status, _ = body("/api/v1/events", f"since={since}&sort=switch_id&order=ascending")
    check("switch_id 排序仍可用", status == 200, str(status))

    # `located` 过滤（2026-11-24 信噪比）：界面默认带 `located=1`。
    # **必须真打端点**——`bool | None` 这条查询参数在 FastAPI 里若解析失败会静默
    # 变成 None（不过滤），单测 `page_events` 看不见这一层。
    #
    # 口径提醒：`located=0` 是「`switch_id` 为空的所有行」，**不止** `uplink_only`——
    # 没有位置的 `offline` 也在这里。所以这里断言的是集合，不是「只有 uplink_only」。
    status, data = body("/api/v1/events", f"since={since}&located=1")
    page = data.get("data") or {}
    types = [row["event_type"] for row in (page.get("items") or [])]
    check("located=1 只留可定位（1 条，无 uplink_only/offline）",
          status == 200 and page.get("total") == 1
          and types == ["ip_mac_conflict"],
          f"status={status} total={page.get('total')} types={types}")
    status, data = body("/api/v1/events", f"since={since}&located=0")
    page = data.get("data") or {}
    types = sorted(row["event_type"] for row in (page.get("items") or []))
    check("located=0 只回未定位那一档（uplink_only + 无位置 offline）",
          status == 200 and page.get("total") == 2
          and types == ["offline", "uplink_only"],
          f"status={status} total={page.get('total')} types={types}")
    status, data = body("/api/v1/events", f"since={since}")
    check("不带 located 不过滤（total=3）",
          status == 200 and (data.get("data") or {}).get("total") == 3,
          f"status={status} total={(data.get('data') or {}).get('total')}")

    print()
    if failures:
        print(f"FAILED: {len(failures)} 项 — " + "; ".join(failures))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
