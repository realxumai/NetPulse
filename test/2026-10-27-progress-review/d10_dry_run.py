"""D10 · D 阶段：`ENFORCE_MODE=dry_run` 跑一轮，核对「将下发什么」。

**这一步会开 SSH 到 3172 读端口配置**（`display current-configuration interface X`），
但按 `enforce_service` 的定义：`dry_run` **不写库、不发命令**。
脚本跑完会用四条只读查询自证这句话：`block_records` 没变、`port_config_snapshots` 没变、
设备侧端口 `oper_status` 还是 `up`、事件只有 `enforce_dry_run`。

⚠ 模式只在**本脚本进程内**打开（`os.environ`），不改服务进程、不改任何配置文件。

用法：
    cd backend
    .\\.venv\\Scripts\\python.exe ..\\test\\2026-10-27-progress-review\\d10_dry_run.py
"""

from __future__ import annotations

import os
import sys
import time

# ---- 必须在 import netpulse.enforce_service 之前设好：mode() 是每次调用现读 env
os.environ["ENFORCE_MODE"] = "dry_run"

from datetime import datetime, timezone  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import text  # noqa: E402

from netpulse import main  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.enforce_service import mode as enforce_mode  # noqa: E402
from netpulse.manual_collect import ManualCollector  # noqa: E402

SID = 3172
IP = "192.127.241.27"
MARK = datetime.now(timezone.utc)


def counts(engine) -> dict:
    with engine.connect() as c:
        def one(sql, **p):
            return c.execute(text(sql), p).scalar()
        return {
            "block_records_3172": one("select count(*) from block_records where switch_id=:s", s=SID),
            "block_records_all": one("select count(*) from block_records"),
            "snapshots_3172": one("select count(*) from port_config_snapshots where switch_id=:s", s=SID),
            "up_ports": one("select count(*) from switch_ports where switch_id=:s and oper_status='up'", s=SID),
            "events_total": one("select count(*) from detection_events"),
        }


def main_() -> int:
    master = main.load_master()
    keys = load_keys(master.decode("ascii"))
    engine = make_engine(main.load_password())

    print(f"ENFORCE_MODE(本进程)={enforce_mode()}")
    if enforce_mode() != "dry_run":
        print("!! 模式没设上，退出（绝不能在 off 之外瞎跑）")
        return 2

    before = counts(engine)
    print(f"跑前：{before}")

    collector = ManualCollector(engine, keys)
    started = collector.start(operator="d10-dry-run", now=datetime.now(timezone.utc))
    print(f"\n已启动：{started}")

    deadline = time.monotonic() + 30 * 60
    last_print = 0.0
    while time.monotonic() < deadline:
        time.sleep(2)
        state = collector.status()
        if time.monotonic() - last_print > 15:
            print(f"  [{state.get('phase')}] {state.get('done')}/{state.get('total')} 台", flush=True)
            last_print = time.monotonic()
        if not state.get("running"):
            print(f"\n本轮结束：phase={state.get('phase')} error={state.get('error')}")
            break
    else:
        print("\n!! 超过 30 分钟，退出")
        return 3

    after = counts(engine)
    print("\n########## dry_run 自证 ##########")
    for k in before:
        flag = "  " if before[k] == after[k] else "><"
        print(f"  {flag} {k:20} {before[k]}  ->  {after[k]}")
    print("  （`block_records` / `port_config_snapshots` / `up_ports` 三项必须一模一样）")

    with engine.connect() as c:
        print("\n########## 本轮 3172 的事件 ##########")
        rows = c.execute(text("""
            select event_type, port_name, mac_address, port_role, detail
            from detection_events
            where switch_id = :s and created_at >= :t order by id
        """), {"s": SID, "t": MARK.replace(tzinfo=None)}).all()
        for r in rows:
            print(f"  {r[0]:16} {str(r[1]):24} {str(r[2]):20} {str(r[3]):6} {str(r[4])[:160]}")
        if not rows:
            print("  （无）")

        print("\n########## 全库 dry_run 事件 ##########")
        rows = c.execute(text("""
            select switch_id, port_name, detail from detection_events
            where event_type='enforce_dry_run' and created_at >= :t order by id
        """), {"t": MARK.replace(tzinfo=None)}).all()
        for r in rows:
            print(f"  switch={r[0]} port={r[1]}  {r[2]}")
        if not rows:
            print("  （无 —— 说明这轮没有任何 enqueue 决策，或全部被拒）")

        print("\n########## 3172 三个口现在的样子 ##########")
        for r in c.execute(text("""
            select port_ifindex, port_name, admin_status, oper_status, mac_count
            from switch_ports where switch_id=:s and port_ifindex in
              (select port_ifindex from switch_ports where switch_id=:s and mac_count>0)
            order by port_ifindex
        """), {"s": SID}).all():
            print(f"  {r[0]:>3} {r[1]:24} admin={r[2]} oper={r[3]} mac={r[4]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_())
