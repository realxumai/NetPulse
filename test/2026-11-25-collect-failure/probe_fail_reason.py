"""库恢复后的一键取证：17 台「online 但长期无成功采集」的失败原因。

只读。用法：
    cd /opt/test/NetPulse && backend/.venv/bin/python \
        test/2026-11-25-collect-failure/probe_fail_reason.py

回答四个问题（对应计划 §二）：
  1. 每台失败起始时刻（同一时刻集体失败 ⇒ 网段故障；分散 ⇒ 逐台问题）
  2. task_runs 里 terminal 的分布
  3. switch_status 样本的 reason / icmp_ok 分布（整机不通 vs 仅 SNMP 挂）
  4. 失败起点与 11-24 16:02（P1~P3 上线重启）的关系——早于它即可排除本批嫌疑
"""

import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

sys.path.insert(0, "/opt/test/NetPulse/backend")

import netpulse.dm_dialect  # noqa: F401  注册达梦方言
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse.db import make_engine
from netpulse.models import DetectionEvent, Switch, SwitchStatusModel, TaskRun
from netpulse.task_runs import POLL_TASK

# P1~P3 上线重启时刻（2026-11-24 16:02:33 本地 = 08:02:33 UTC）
P13_ONLINE_UTC = datetime(2026, 11, 24, 8, 2, 33)
NOW = datetime.now(timezone.utc).replace(tzinfo=None)

engine = make_engine(open("/opt/test/NetPulse/dm8/netpulse.pwd").read().strip())

with Session(engine) as s:
    # 滞后判定与昨天同口径：超过 1 小时无 last_collect_time（现在是库挂之后的
    # 恢复期，阈值放宽到 1h 以免全网都被算进来）
    switches = s.execute(select(Switch.id, Switch.name, Switch.ip_address,
                                Switch.status, Switch.last_collect_time)
                         ).all()
    stale = [r for r in switches
             if r[4] is None or (NOW - r[4]).total_seconds() > 3600]
    stale.sort(key=lambda r: r[0])
    print(f"滞后（>1h 无成功采集）{len(stale)} 台，UTC now={NOW:%F %T}\n")
    if not stale:
        print("没有滞后台（采集已恢复正常）——直接退出。")
        sys.exit(0)
    ids = [r[0] for r in stale]

    # ---- 1+2：task_runs 失败时间线 ----
    print("== 每台失败时间线（最近 24h 的 task_runs） ==")
    since = NOW - timedelta(hours=24)
    rows = s.execute(
        select(TaskRun.switch_id, TaskRun.status, TaskRun.started_at)
        .where(TaskRun.switch_id.in_(ids), TaskRun.started_at >= since,
               TaskRun.task_name == POLL_TASK)
        .order_by(TaskRun.switch_id, TaskRun.started_at)).all()
    by_id: dict[int, list] = {}
    for r in rows:
        by_id.setdefault(r[0], []).append((r[1], r[2]))
    term_counter: Counter = Counter()
    for sw in stale:
        runs = by_id.get(sw[0], [])
        if not runs:
            print(f"  #{sw[0]:<5} {str(sw[1])[:20]:22} 无 task_runs 行（库挂期间？）")
            continue
        # 最后一次 success 与之后第一条 failure
        last_ok = next((t for st, t in reversed(runs) if st == "ok"), None)
        first_fail_after = next((t for st, t in runs if st != "ok"
                                 and (last_ok is None or t > last_ok)), None)
        terms = Counter(st for st, _ in runs)
        term_counter.update(terms)
        ok_n, fail_n = terms.get("ok", 0), sum(v for k, v in terms.items() if k != "ok")
        first = f"{first_fail_after:%m-%d %H:%M}" if first_fail_after else "(24h 内无 failure)"
        last = f"{last_ok:%m-%d %H:%M}" if last_ok else "(无 success)"
        mark = ""
        if first_fail_after and first_fail_after < P13_ONLINE_UTC:
            mark = "  ← 失败早于 P1~P3 上线（与本批无关）"
        elif first_fail_after and last_ok and last_ok >= P13_ONLINE_UTC:
            mark = "  ★ 最后成功在 P1~P3 上线之后（需人工细查本批）"
        print(f"  #{sw[0]:<5} {str(sw[1])[:20]:22} {sw[2]:15} ok={ok_n:<4} "
              f"fail={fail_n:<5} 首败={first} 末成={last}{mark}")
    print(f"\n  terminal 合计：{dict(term_counter)}")

    # ---- 3：switch_status 最近样本（last_error 是 status_store 写入的失败原因，
    # 前缀 failure / timeout / drop，见 status_store.py:42）----
    print("\n== switch_status 最近样本 ==")
    statuses = s.execute(
        select(SwitchStatusModel.switch_id, SwitchStatusModel.state,
               SwitchStatusModel.state_since, SwitchStatusModel.icmp_ok,
               SwitchStatusModel.snmp_ok, SwitchStatusModel.collect_ok,
               SwitchStatusModel.last_error, SwitchStatusModel.observed_at)
        .where(SwitchStatusModel.switch_id.in_(ids))).all()
    if not statuses:
        print("  （无样本行）")
    for st in statuses:
        print(f"  #{st[0]:<5} state={str(st[1]):13} since={st[2]}  "
              f"icmp={st[3]!s:5} snmp={st[4]!s:5} collect_ok={st[5]!s:5}\n"
              f"        last_error={st[6]!r}")
    print(f"  state 分布：{Counter(str(x[1]) for x in statuses)}")
    print(f"  icmp_ok 分布：{Counter(str(x[3]) for x in statuses)}")
    print(f"  last_error 前缀分布："
          f"{Counter((str(x[6]) or '(空)').split(':')[0][:24] for x in statuses)}")

    # ---- 4：collect_stale 事件近 24h ----
    n = s.scalar(select(func.count()).select_from(DetectionEvent)
                 .where(DetectionEvent.event_type == "collect_stale",
                        DetectionEvent.created_at >= since))
    print(f"\ncollect_stale 事件（近 24h）：{n} 条")
    print("\n结论写回 NOTES：失败起点是否同一时刻 / reason 分布 / 是否早于 11-24 16:02。")
