"""只读：验证「同一实体 30 分钟内只落一行」（2026-11-10，§30.24）。

## 它盯的是什么

设备每 10 分钟重发一次同一条光功率告警。第一条落库（`accepted`）之后，
接下来 30 分钟内同实体同 OID 的重发应当：

- `suppressed_debounce` 计数 **+1**（证明「我们收到了、也知道它在报」）；
- `trap_events` **不新增行**（证明没有把「最近事件」刷成 144 条一模一样的记录）。

两件事必须同时成立。只成立一半=错：

```
行数涨了          ⇒ 去重没生效，界面会被刷屏（回归看 should_persist）
计数也不涨        ⇒ 包根本没到 / 已被别的结局挡掉，先看 packets_seen 与 ignored_by_oid
```

## 用法

    cd backend
    .venv/bin/python ../test/2026-11-10-trap-entity-fault/watch_dedupe.py \
        --since-id 67 --timeout 780

**只读**：不写库、不写 Redis、不连设备。通过退 0，出现新行退 2（去重失效）。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import func, select                             # noqa: E402
from sqlalchemy.orm import Session                              # noqa: E402

from netpulse import trap_stats                                 # noqa: E402
from netpulse.db import make_engine                             # noqa: E402
from netpulse.host_lock import redis_client                      # noqa: E402
from netpulse.main import load_password                          # noqa: E402
from netpulse.models import TrapEvent                            # noqa: E402

FAULT_TYPES = ("entity_fault", "entity_resume")


def _arg(name: str, default):
    if name in sys.argv:
        return type(default)(sys.argv[sys.argv.index(name) + 1])
    return default


def view(client, engine, since_id: int):
    published = trap_stats.read_published(client) or {}
    counts = {k: int(v or 0) for k, v in (published.get("counts") or {}).items()}
    with Session(engine) as session:
        rows = session.scalar(
            select(func.count(TrapEvent.id))
            .where(TrapEvent.event_type.in_(FAULT_TYPES))
            .where(TrapEvent.id > since_id))
    return {
        "packets_seen": int(published.get("packets_seen") or 0),
        "accepted": counts.get("accepted", 0),
        "suppressed_debounce": counts.get("suppressed_debounce", 0),
        "ignored_type": counts.get("ignored_type", 0),
        "ignored_by_oid": published.get("ignored_by_oid"),
        "new_rows": int(rows or 0),
    }


def main() -> int:
    since_id = _arg("--since-id", 0)
    timeout = _arg("--timeout", 780)
    interval = _arg("--interval", 20)

    client = redis_client()
    engine = make_engine(load_password())
    base = view(client, engine, since_id)
    print("基线：%s" % base, flush=True)

    started = time.time()
    last = None
    while True:
        cur = view(client, engine, since_id)
        if cur != last:
            # 全用命名占位：位置占位 `%-7s` 与 dict 混用会直接 TypeError。
            print("%(t)-7s packets_seen=%(packets_seen)s accepted=%(accepted)s "
                  "suppressed=%(suppressed_debounce)s ignored_type=%(ignored_type)s "
                  "new_rows=%(new_rows)s" % {"t": "%ds" % int(time.time() - started), **cur},
                  flush=True)
            last = cur
        if cur["new_rows"] > 0:
            print("\n[失败] 30 分钟窗口内出现了新行（new_rows=%d）——去重没生效。"
                  % cur["new_rows"], flush=True)
            return 2
        if cur["suppressed_debounce"] > base["suppressed_debounce"] and \
                time.time() - started >= min(timeout, 90):
            # 抑制计数已增长且行数仍为 0：结论已经拿到，不必等满整个窗口
            break
        if time.time() - started >= timeout:
            break
        time.sleep(interval)

    cur = view(client, engine, since_id)
    d_supp = cur["suppressed_debounce"] - base["suppressed_debounce"]
    d_pkts = cur["packets_seen"] - base["packets_seen"]
    print("\n[小结] %ds 内：包 +%d、suppressed_debounce +%d、新行 +%d"
          % (int(time.time() - started), d_pkts, d_supp, cur["new_rows"]), flush=True)
    if cur["new_rows"] == 0 and d_supp > 0:
        print("  ✓ 去重生效：设备重发的告警只进计数，没有新增行。", flush=True)
        return 0
    if cur["new_rows"] == 0 and d_supp == 0:
        print("  · 窗口内设备没有重发（或包没到）。packets_seen 没涨 ⇒ 等下一个周期；"
              "涨了但 suppressed 没涨 ⇒ 去重键算错了（实体名/OID 不稳定），要查。",
              flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
