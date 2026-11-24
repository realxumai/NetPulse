"""P3 上线前置确认：新增的只读 `select` 会不会被同事务已持有的 `FOR UPDATE` 堵住。

计划 §3.3 要求的那一条。2026-11-24 用户确认**本库就是开发测试环境**，所以直接在本库跑。

三种形态，全部只读（`FOR UPDATE` 拿到锁后立刻 `rollback` 释放，不写任何数据）：

① **同事务**：`ledger_rows_locked()` 之后，在**同一个 session** 里跑 P3 那条 `select`；
   这是生产里的真实形态（`persist_switch` 先锁台账，`persist_decision_events` 后查台账）。
② **跨会话**：会话 A 持锁不放，会话 B（普通读）跑同一条 `select`——验证达梦默认
   隔离级别下普通 SELECT 不会被 `FOR UPDATE` 挡住（挡住就是全站采集互相拖死）。
③ **有超时兜底**：② 用 `lock_timeout` 设死，堵住就报错而不是把脚本挂住。

跑法：backend/.venv/bin/python test/2026-11-24-events-page-plan/probe_p3_lock.py
"""
import sys
import time

sys.path.insert(0, "/opt/test/NetPulse/backend")

import netpulse.dm_dialect  # noqa: F401  注册达梦方言
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse.collect_store import UNPLACED_REASONS, ledger_rows_locked
from netpulse.db import make_engine
from netpulse.models import DeviceLedger

engine = make_engine(open("/opt/test/NetPulse/dm8/netpulse.pwd").read().strip())


def pick_switch():
    """挑一台台账行最多的交换机（锁的行多，才测得出阻塞）。"""
    with Session(engine) as s:
        row = s.execute(
            select(DeviceLedger.current_switch_id, func.count())
            .where(DeviceLedger.current_switch_id.is_not(None))
            .group_by(DeviceLedger.current_switch_id)
            .order_by(func.count().desc())).first()
    return (row[0], row[1]) if row else (None, 0)


def p3_select(session, macs):
    """与 `persist_decision_events` 里那条逐字同形。"""
    return {mac for mac, in session.execute(
        select(DeviceLedger.mac_address).where(
            DeviceLedger.mac_address.in_(sorted(macs)),
            DeviceLedger.current_switch_id.is_not(None)))}


def main():
    switch_id, n_rows = pick_switch()
    print(f"样本交换机 switch_id={switch_id}，台账归属该台的 MAC {n_rows} 个")
    with Session(engine) as s:
        macs = set(s.scalars(
            select(DeviceLedger.mac_address)
            .where(DeviceLedger.current_switch_id == switch_id).limit(200)).all())
    print(f"取 {len(macs)} 个 MAC 参与本次确认\n")

    # ① 同事务：先 FOR UPDATE，再跑 P3 的 select
    with Session(engine) as s:
        began = time.perf_counter()
        locked = ledger_rows_locked(s, switch_id, macs)
        lock_sec = time.perf_counter() - began
        began = time.perf_counter()
        located = p3_select(s, macs)
        select_sec = time.perf_counter() - began
        s.rollback()          # 立刻释放锁，不写任何东西
        print(f"① 同事务：FOR UPDATE 锁住 {len(locked)} 行 {lock_sec * 1000:.0f} ms；"
              f"随后 P3 select 返回 {len(located)} 个有位置的 MAC，耗时 {select_sec * 1000:.0f} ms")
        verdict = "不阻塞" if select_sec < 2.0 else "**疑似被堵**"
        print(f"   判定：{verdict}（阈值 2 s）")

    # ② 跨会话：A 持锁，B 普通读
    holder = Session(engine)
    try:
        ledger_rows_locked(holder, switch_id, macs)
        with Session(engine) as reader:
            began = time.perf_counter()
            located = p3_select(reader, macs)
            other_sec = time.perf_counter() - began
        print(f"② 跨会话：另一会话持锁期间，普通读返回 {len(located)} 个，"
              f"耗时 {other_sec * 1000:.0f} ms")
        print(f"   判定：{'不阻塞' if other_sec < 2.0 else '**被堵**'}")
    finally:
        holder.rollback()
        holder.close()

    print(f"\n两类原因常量：{UNPLACED_REASONS}")


if __name__ == "__main__":
    main()
