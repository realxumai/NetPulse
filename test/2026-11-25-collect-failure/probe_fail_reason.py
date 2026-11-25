"""库恢复后的一键取证：长期「有轮询、无成功」设备的失败原因。

只读。用法：
    # 自动找（推荐）：近 24h 内有 poll 行、但 ok 行数为 0 的台
    cd /opt/test/NetPulse && backend/.venv/bin/python \
        test/2026-11-25-collect-failure/probe_fail_reason.py
    # 指定台号
    ... probe_fail_reason.py 2797 2817 820

**为什么不用「last_collect_time 超过 1 小时」来挑台**：达梦 09:46 起僵死近 1 小时，
恢复那一刻全网 77 台的 last_collect_time 都老化，按它筛会把正常台全算进来。
按「24h 内 ok 行数 = 0」筛的是**持续失败**，不受停机窗口影响。

回答四个问题（对应计划 §二）：
  1. 每台失败起始时刻（同时刻集体失败 ⇒ 网段/上联故障；分散 ⇒ 逐台问题）
  2. task_runs 里 terminal 的分布（`collect_switch` 的 status 列 = ok / 终态名）
  3. switch_status 的 state / icmp_ok / last_error 分布——区分两条候选分支：
     - `unconfigured` + last_error「…为空」  ⇒ 分支 A：凭证缺失（早返回，无异常）
     - `unreachable` / `snmp_down` / `online`+collect_ok=False ⇒ 分支 B：取数失败
  4. 失败起点与 11-24 08:02:33Z（P1~P3 上线重启）的关系——早于它即可排除本批嫌疑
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
SINCE = NOW - timedelta(hours=24)

engine = make_engine(open("/opt/test/NetPulse/dm8/netpulse.pwd").read().strip())

with Session(engine) as s:
    want = [int(x) for x in sys.argv[1:] if x.isdigit()]
    print(f"UTC now={NOW:%F %T}  窗口起点={SINCE:%F %T}  指定台号={want or '（自动识别）'}\n")

    # ---- 选台：近 24h 有 poll 行但 ok=0 ----
    rows = s.execute(
        select(TaskRun.switch_id, TaskRun.status, func.count())
        .where(TaskRun.task_name == POLL_TASK, TaskRun.started_at >= SINCE,
               TaskRun.switch_id.is_not(None))
        .group_by(TaskRun.switch_id, TaskRun.status)).all()
    per: dict[int, Counter] = {}
    for sw_id, status, n in rows:
        per.setdefault(int(sw_id), Counter())[str(status)] += int(n)
    if want:
        ids = want
    else:
        ids = sorted(i for i, c in per.items() if c.get("ok", 0) == 0 and sum(c.values()) > 0)
    print(f"持续失败（24h 内 ok=0 但有轮询）{len(ids)} 台：{ids}\n")
    if not ids:
        print("没有持续失败的台——采集已恢复正常，直接退出。")
        sys.exit(0)

    sw_rows = {int(r[0]): r for r in s.execute(
        select(Switch.id, Switch.name, Switch.ip_address, Switch.status,
               Switch.last_collect_time).where(Switch.id.in_(ids))).all()}

    # ---- 1+2：每台时间线与终态 ----
    print("== 每台时间线（24h） ==")
    detail = s.execute(
        select(TaskRun.switch_id, TaskRun.status, TaskRun.started_at)
        .where(TaskRun.switch_id.in_(ids), TaskRun.started_at >= SINCE,
               TaskRun.task_name == POLL_TASK)
        .order_by(TaskRun.switch_id, TaskRun.started_at)).all()
    by_id: dict[int, list] = {}
    for r in detail:
        by_id.setdefault(int(r[0]), []).append((str(r[1]), r[2]))
    term_counter: Counter = Counter()
    for sw_id in ids:
        sw = sw_rows.get(sw_id)
        runs = by_id.get(sw_id, [])
        c = Counter(st for st, _ in runs)
        term_counter.update(c)
        last_ok = next((t for st, t in reversed(runs) if st == "ok"), None)
        first_fail = next((t for st, t in runs if st != "ok"
                           and (last_ok is None or t > last_ok)), None)
        name = (str(sw[1])[:20] if sw else "(已删除)")
        ip = (sw[2] if sw else "-")
        lct = f"{sw[4]:%m-%d %H:%M}" if sw and sw[4] else "—"
        mark = ""
        if first_fail and first_fail < P13_ONLINE_UTC:
            mark = "  ← 失败早于 P1~P3 上线（与本批无关）"
        elif first_fail and last_ok and last_ok >= P13_ONLINE_UTC:
            mark = "  ★ 最后成功在 P1~P3 上线之后（需人工细查本批）"
        first_txt = f"{first_fail:%m-%d %H:%M}" if first_fail else "（无）"
        print(f"  #{sw_id:<5} {name:22} {str(ip):15} 轮询={sum(c.values()):<5} "
              f"ok={c.get('ok', 0):<3} 首败={first_txt:14} "
              f"last_collect={lct}{mark}")
        if len(c) > 1 or "ok" not in c:
            print(f"       终态分布：{dict(c)}")
    print(f"\n  终态合计：{dict(term_counter)}")

    # ---- 3：switch_status（没有 reason 列；原因在 last_error）----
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

    # ---- 4：近 24h 的 collect_stale 条数（自洽性检验）----
    # `unconfigured` 早返回发生在 stale 事件之前 ⇒ 分支 A 的台**一条 stale 都没有**；
    # 分支 B 的台每小时一条。
    print("\n== 自洽性检验（关键） ==")
    stale_rows = s.execute(
        select(DetectionEvent.switch_id, func.count())
        .where(DetectionEvent.event_type == "collect_stale",
               DetectionEvent.created_at >= SINCE,
               DetectionEvent.switch_id.in_(ids))
        .group_by(DetectionEvent.switch_id)).all()
    stale_map = {int(k): int(v) for k, v in stale_rows}
    for sw_id in ids:
        n = stale_map.get(sw_id, 0)
        verdict = ("分支 B（取数失败）" if n > 0
                   else "分支 A 嫌疑（凭证缺失早返回，无 stale）")
        print(f"  #{sw_id:<5} collect_stale {n:>3} 条  → {verdict}")
    print("\n结论写回 NOTES：失败起点是否同一时刻 / 终态与 last_error 分布 / 分支 A 还是 B /"
          " 是否早于 11-24 16:02。")
