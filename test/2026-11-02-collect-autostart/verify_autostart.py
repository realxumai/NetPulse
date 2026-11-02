#!/usr/bin/env python3
"""只读核对：重启之后采集是不是**真的**在跑（不是「服务 active」那种自证）。

为什么要有这个脚本：`systemctl is-active` 与 beat 日志里的 `Sending due task` 只证明
**排期器把任务投出去了**，不证明设备侧取到数、更不证明结算落库。本脚本只看库里的事实：
`switches.last_collect_time`、`switch_status.observed_at`、每轮收尾的 `task_runs` 行。

**只读，一行都不写**（AGENTS：周期采集一直跑时不要在同一库上跑批量写）。

用法（用后端虚拟环境，它才有达梦驱动）：
    backend/.venv/bin/python test/2026-11-02-collect-autostart/verify_autostart.py
"""

import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))

from sqlalchemy import func, select  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.models import (  # noqa: E402
    Switch,
    SwitchStatusModel,
    TaskRun,
)


def naive_utc_now() -> datetime:
    """库里这些时间戳是 naive UTC，比较前先归一（V7 §26.9 第 4 条同款坑）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def main() -> int:
    engine = make_engine(load_password())
    now = naive_utc_now()
    window_min = int(os.environ.get("VERIFY_WINDOW_MIN", "20"))
    since = now - timedelta(minutes=window_min)
    ok = True

    with engine.connect() as conn:
        total = conn.execute(select(func.count(Switch.id)).where(
            Switch.is_active == True)).scalar()  # noqa: E712 布尔必须 == True

        # 本机一轮的实测墙钟：判据的窗口必须比它大，否则「在采」会被读成「没数据」。
        # 2026-11-02 实测这一台开发机一轮 406~510 秒（生产口径的 4~5 倍，V7 记过）。
        last_round = conn.execute(
            select(TaskRun.started_at, TaskRun.finished_at, TaskRun.message)
            .where(TaskRun.task_name == "collect_snmp")
            .order_by(TaskRun.id.desc()).limit(1)).first()
        round_sec = 0
        if last_round and last_round[1] and last_round[0]:
            round_sec = (last_round[1] - last_round[0]).total_seconds()
        eff_window = max(window_min * 60, round_sec + 300)
        probe_since = now - timedelta(seconds=eff_window)

        print(f"现在（naive UTC）：{now.isoformat(timespec='seconds')}"
              f"｜最近一轮墙钟 {round_sec:.0f} 秒｜判据窗口取 {eff_window/60:.0f} 分钟")
        print(f"在册华为交换机：{total} 台"
              f"（vendor=huawei：{conn.execute(select(func.count(Switch.id)).where(Switch.is_active == True, Switch.vendor == 'huawei')).scalar()} 台）")  # noqa: E712

        # ① 最近一轮是否**结算**了（这是最硬的一条：settled + success>0）
        if last_round:
            import json
            try:
                msg = json.loads(last_round[2] or "{}")
            except ValueError:
                msg = {}
            counts = msg.get("counts") or {}
            settled = bool(msg.get("settled"))
            fresh_round = bool(last_round[1] and (now - last_round[1]).total_seconds() <= eff_window)
            print(f"\n[1] 最近一轮 {msg.get('round_id')}：settled={settled} "
                  f"成功 {counts.get('success')}／不可达 {counts.get('unreachable')}／"
                  f"失败 {counts.get('failure')}，结束于 {last_round[1]}")
            if settled and counts.get("success") and fresh_round:
                print("    → 判读：**beat 投的轮次在结算**，采集确实在跑。")
            else:
                print("    → 判读：这一轮没结算或已过期，**不算在采**。")
                ok = False

        # ② 台账侧的采集时间戳——只有本轮成功才会刷新（collect_store.py:368）
        recent = conn.execute(select(func.count(Switch.id)).where(
            Switch.last_collect_time >= probe_since)).scalar()
        newest = conn.execute(select(func.max(Switch.last_collect_time))).scalar()
        print(f"\n[2] switches.last_collect_time：窗口内有值的 {recent} 台，最新 {newest}")
        if newest is None or (now - newest).total_seconds() > eff_window:
            print("    → 判读：**没有新鲜数据**。要么没在采，要么这一轮全失败。")
            ok = False
        else:
            print("    → 判读：台账在刷新，采集真的落了库。")

        # ③ 状态表：observed_at 是本轮门控的时间
        fresh_status = conn.execute(select(func.count(SwitchStatusModel.id)).where(
            SwitchStatusModel.observed_at >= probe_since)).scalar()
        newest_status = conn.execute(
            select(func.max(SwitchStatusModel.observed_at))).scalar()
        print(f"\n[3] switch_status：窗口内被采到的 {fresh_status} 台"
              f"，最新 observed_at {newest_status}")
        by_state = conn.execute(
            select(SwitchStatusModel.state, func.count(SwitchStatusModel.id))
            .group_by(SwitchStatusModel.state)).all()
        print("    状态分布：" + "、".join(f"{s}={c}" for s, c in by_state))

        # ④ 每轮收尾的 task_runs：轮次、成功台数、逐台耗时
        rows = conn.execute(
            select(TaskRun.task_name, TaskRun.status, TaskRun.started_at,
                   TaskRun.finished_at, TaskRun.message)
            .where(TaskRun.task_name.in_(["collect_snmp", "collect_round",
                                          "status_rollup_1h", "status_maintenance"]))
            .order_by(TaskRun.id.desc()).limit(6)).all()
        print("\n[4] task_runs 最近几行：")
        for name, status, started, finished, message in rows:
            msg = (message or "")[:150].replace("\n", " ")
            print(f"    {started} → {finished}  {name} [{status}]  {msg}")

        # ⑤ 逐台采集行的最近时间：证明「不止一台」
        per_switch = conn.execute(
            select(func.count(TaskRun.id)).where(
                TaskRun.task_name == "collect_snmp",
                TaskRun.started_at >= probe_since)).scalar()
        print(f"\n[5] 窗口内 collect_snmp 行数：{per_switch}")
        if not recent:
            ok = False

    engine.dispose()
    print("\n结论：" + ("采集确实在自动跑（库内有新鲜事实）。" if ok
                        else "库内没有足够新鲜的事实，别把「服务 active」当成「在采」。"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
