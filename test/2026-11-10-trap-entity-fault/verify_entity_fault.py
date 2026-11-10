"""只读验收：设备告警（`entity_fault`）有没有真的落库（V7 §30.24，2026-11-10）。

## 它回答什么

241.21 的 `129.2.1.9`（`SRM/3/RXPOWER_EXCEEDMINOR`，GigabitEthernet0/0/2 收光
-25dBm）以前全被 `ignored_type` 挡掉，系统里查不到任何痕迹。改完之后它应该：

1. 落进 `trap_events`，`event_type='entity_fault'`；
2. `port_name` 是设备原文的实体名；
3. `reason` 是设备原文原因（含 `probable_cause`）；
4. **同一实体 30 分钟内只一行**，多出来的记在 `ignored` 之外的那个
   `suppressed_debounce` 计数里（不写行）。

## 两种「没有」

```
计数里有 suppressed_debounce，但没有 entity_fault 行 = listener 还是旧代码（需重启）
有新行但 port_name/reason 为空                        = 报文里没有这两列（去查设备）
```

`ps` 时间比 `netpulse-trap-listener` 的启动时间新，就是旧进程在跑——先看这一条，
别把「没重启」读成「功能没生效」。

## 用法

    cd backend
    .venv/bin/python ../test/2026-11-10-trap-entity-fault/verify_entity_fault.py
    .venv/bin/python ../test/2026-11-10-trap-entity-fault/verify_entity_fault.py --since-id 65

**只读**：不写库、不写 Redis、不连设备。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                    # noqa: E402
from sqlalchemy.orm import Session                               # noqa: E402

from netpulse import trap_stats                                  # noqa: E402
from netpulse.db import make_engine                              # noqa: E402
from netpulse.host_lock import redis_client                      # noqa: E402
from netpulse.main import load_password                          # noqa: E402
from netpulse.models import TrapEvent                            # noqa: E402

FAULT_TYPES = ("entity_fault", "entity_resume")


def _text(value):
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return repr(value)
    return value


def main() -> int:
    since_id = 0
    if "--since-id" in sys.argv:
        since_id = int(sys.argv[sys.argv.index("--since-id") + 1])
    as_json = "--json" in sys.argv

    client = redis_client()
    published = trap_stats.read_published(client)
    counts = (published or {}).get("counts") or {}
    ignored_by_oid = (published or {}).get("ignored_by_oid")

    with Session(make_engine(load_password())) as session:
        stmt = (select(TrapEvent)
                .where(TrapEvent.event_type.in_(FAULT_TYPES))
                .order_by(TrapEvent.id.desc()).limit(10))
        if since_id:
            stmt = stmt.where(TrapEvent.id > since_id)
        rows = list(session.scalars(stmt).all())

    report = {
        "snapshot_at": _text((published or {}).get("published_at")),
        # `packets_seen` / `decoded_ok` 在快照的**顶层**，不在 `counts` 里
        # （`counts` 只放结局）。读错位置会打出「收到 0 个包、却有 5 条忽略」这种
        # 自相矛盾的读数——排查时最容易被当成产品缺陷。
        "packets_seen": int((published or {}).get("packets_seen") or 0),
        "decoded_ok": int((published or {}).get("decoded_ok") or 0),
        "counts": {k: int(v or 0) for k, v in counts.items()},
        "ignored_by_oid": ignored_by_oid,
        "since_id": since_id,
        "fault_events": [
            {
                "id": e.id,
                "received_at": e.received_at.isoformat() if e.received_at else None,
                "source_ip": e.source_ip,
                "switch_id": e.switch_id,
                "event_type": e.event_type,
                "trap_oid": e.trap_oid,
                "port_name": e.port_name,
                "outcome": e.outcome,
                "reason": (e.reason or "")[:160],
            }
            for e in rows
        ],
    }

    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print("快照时刻：", report["snapshot_at"])
    c = report["counts"]
    print("packets_seen = %s decoded_ok = %s accepted = %s ignored_type = %s "
          "suppressed_debounce = %s" % (
              report["packets_seen"], report["decoded_ok"], c.get("accepted", 0),
              c.get("ignored_type", 0), c.get("suppressed_debounce", 0)))
    print()

    oid_view = report["ignored_by_oid"]
    if oid_view is None:
        print("[按 OID] None —— 这个 listener 进程没有上报 OID 明细（旧代码，需要重启）")
    elif not oid_view:
        print("[按 OID] {} —— 上报了，但没有任何被忽略的事件")
    else:
        print("[按 OID] 仍被忽略的：")
        for oid, bucket in sorted(oid_view.items()):
            print("  %-40s %s 条  来自 %s" % (oid, bucket.get("count"),
                                              bucket.get("sources")))
        print("  说明：`…191.3.1` 是配置变更回执（我们自己改配置的回声），忽略是对的；")
        print("        如果 `…129.2.1.9` 还出现在这里，说明新代码没生效（该条应进事件表）。")
    print()

    if not report["fault_events"]:
        print("[事件表] 没有 entity_fault 行。")
        print("  · 若 listener 是旧进程 ⇒ 需要重启 `netpulse-trap-listener`；")
        print("  · 若刚重启 ⇒ 等设备下一个 10 分钟周期的光功率告警（它自己会发，不用改配置）。")
    else:
        print("[事件表] 最近的设备告警：")
        for e in report["fault_events"]:
            print("  #%s %s %-14s %-22s %s" % (
                e["id"], e["received_at"], e["event_type"],
                e["port_name"] or "—", e["outcome"]))
            if e["reason"]:
                print("      原因：%s" % e["reason"])
        filled = sum(1 for e in report["fault_events"] if e["port_name"])
        print()
        print("小结：%d 行，带实体名 %d 行。" % (len(report["fault_events"]), filled))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
