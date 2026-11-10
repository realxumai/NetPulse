"""只读轮询：等设备**自己**发来的那条设备告警落到事件表（2026-11-10，§30.24）。

## 为什么是「等」而不是「造」

`129.2.1.9`（`SRM/3/RXPOWER_EXCEEDMINOR`）是设备每 10 分钟自己发一次的真实
硬件告警，产品侧没有任何办法主动触发它，**也不该为此去改设备配置**。
所以验收就是等它来：`while` 轮询快照与事件表，出现了就打印。

## 三种「没等到」（脚本会分别说清楚，不要混为一谈）

```
packets_seen 一直是 0            = 一个包都没到，先查 trap 目标地址（不是本功能的事）
packets_seen 涨了、accepted 不涨 = 包来了但被判成忽略/抑制，看 ignored_by_oid 与 counts
accepted 涨了、事件表没有行      = 落库环节断了，去查 listener 日志与库连接
```

## 用法

    cd backend
    .venv/bin/python ../test/2026-11-10-trap-entity-fault/wait_entity_fault.py \
        --since-id 65 --timeout 900

**只读**：不写库、不写 Redis、不连设备。超时退出码 2（表示「没等到」，
不等于「功能坏了」——先看它打印的诊断行）。
"""
from __future__ import annotations

import json
import sys
import time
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


def _arg(name: str, default):
    if name in sys.argv:
        return type(default)(sys.argv[sys.argv.index(name) + 1])
    return default


def _text(value):
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return repr(value)
    return value


def snapshot(client):
    published = trap_stats.read_published(client) or {}
    return {
        "packets_seen": int(published.get("packets_seen") or 0),
        "decoded_ok": int(published.get("decoded_ok") or 0),
        "counts": {k: int(v or 0) for k, v in (published.get("counts") or {}).items()},
        "ignored_by_oid": published.get("ignored_by_oid"),
    }


def fault_rows(engine, since_id: int):
    with Session(engine) as session:
        stmt = (select(TrapEvent)
                .where(TrapEvent.event_type.in_(FAULT_TYPES))
                .where(TrapEvent.id > since_id)
                .order_by(TrapEvent.id.asc()))
        return list(session.scalars(stmt).all())


def main() -> int:
    since_id = _arg("--since-id", 0)
    timeout = _arg("--timeout", 900)
    interval = _arg("--interval", 20)
    as_json = "--json" in sys.argv

    client = redis_client()
    engine = make_engine(load_password())
    started = time.time()
    first = snapshot(client)
    print("基线：packets_seen=%s accepted=%s ignored_type=%s suppressed=%s"
          % (first["packets_seen"], first["counts"].get("accepted", 0),
             first["counts"].get("ignored_type", 0),
             first["counts"].get("suppressed_debounce", 0)), flush=True)

    last = None
    while True:
        rows = fault_rows(engine, since_id)
        if rows:
            break
        snap = snapshot(client)
        state = (snap["packets_seen"], snap["counts"].get("accepted", 0),
                 snap["counts"].get("ignored_type", 0),
                 snap["counts"].get("suppressed_debounce", 0))
        if state != last and not as_json:
            print("%-8s packets_seen=%s accepted=%s ignored_type=%s suppressed=%s oid=%s" % (
                "%ds" % int(time.time() - started), *state,
                json.dumps(snap["ignored_by_oid"], ensure_ascii=False)), flush=True)
        last = state
        if time.time() - started >= timeout:
            break
        time.sleep(min(interval, max(1, timeout - (time.time() - started))))

    if not rows:
        snap = snapshot(client)
        print("\n[没等到] %d 秒内没有新的 %s 行。" % (int(time.time() - started),
                                                " / ".join(FAULT_TYPES)), flush=True)
        if snap["packets_seen"] == 0:
            print("  packets_seen=0 ⇒ 一个包都没到：先查设备 trap 目标地址与 UDP 162 可达性，"
                  "这不是本功能的问题。")
        elif snap["counts"].get("accepted", 0) == 0 and snap["counts"].get("ignored_type", 0):
            print("  有包但全被忽略 ⇒ 看 ignored_by_oid 里是不是还挂着 129.2.1.9（新代码未生效）。")
        else:
            print("  accepted 有增长却没有行 ⇒ 落库环节断了，查 listener 日志。")
        print("  另一常见原因：设备收光已恢复，不再发这条告警（用 check_rx.py 确认）。")
        return 2

    print("\n[等到] 新增 %d 行：\n" % len(rows), flush=True)
    for e in rows:
        print("  #%s %s %-13s %s" % (e.id,
                                     e.received_at.isoformat() if e.received_at else "—",
                                     e.event_type, e.port_name or "（无实体名）"))
        print("      oid      : %s" % e.trap_oid)
        print("      outcome  : %s" % e.outcome)
        print("      switch_id: %s   source: %s" % (e.switch_id, e.source_ip))
        # 设备原文原因里已经带 `（probable_cause=…）`（trap_events 拼进去的），
        # 没有独立列——别再往模型上找 probable_cause。
        print("      reason   : %s" % _text(e.reason))
    if as_json:
        print(json.dumps([{"id": e.id, "event_type": e.event_type,
                           "port_name": e.port_name, "trap_oid": e.trap_oid,
                           "outcome": e.outcome, "reason": _text(e.reason)}
                          for e in rows], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
