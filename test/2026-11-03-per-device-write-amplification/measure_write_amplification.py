#!/usr/bin/env python3
"""任务 0（只读归因）：逐设备轮询的写放大到底来自哪几类写入。

**只读**：查 `detection_events` / `task_runs` / `switch_ports` / `device_ledger` / `switches`，
不写业务库、不下发命令、不改运行参数、不连设备。取数口径复用
`../2026-11-03-schedule-stale-copy/probe_live.py`（DM 驱动一个连接只稳一次结果集 → 单查单连）。

产出对应 PLAN.md 的三条待验证判据：
① `detection_events` 按 `event_type` 分组（settle 侧 + 决策侧各占多少，**不看单个计数器**）；
② 非终端口承载的 MAC 数（任务 1 的收益上限，判据与 `settlement.is_terminal_place` 同一份）；
③ 锁的持有窗口 ≈ `poll_length_sec − mac_seconds`（结算+旁路列+状态+task_runs 都在锁内）。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, "/opt/test/NetPulse/backend")

from sqlalchemy import text  # noqa: E402

import netpulse.dm_dialect  # noqa: E402,F401
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.portname import is_aggregate_port  # noqa: E402
from netpulse.settlement import is_terminal_place  # noqa: E402
from netpulse.stores import configured_period  # noqa: E402

CST = timedelta(hours=8)
ENGINE = make_engine(load_password())
NON_TERMINAL_ROLES = ("uplink", "downlink", "management")


def one(sql: str, **params):
    with ENGINE.connect() as conn:
        return conn.execute(text(sql), params).fetchall()


def median(vals):
    """中位（偶数取中间两值平均）。与 `p90_nearest_rank` 是两件事，不互填。"""
    v = sorted(vals)
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2.0


def p_nearest_rank(vals, pct: float):
    """nearest-rank：第 ceil(pct·n) 位（1-based）。**不是**线性插值。"""
    v = sorted(vals)
    if not v:
        return None
    import math
    idx = max(1, min(len(v), math.ceil(pct * len(v))))
    return v[idx - 1]


def blob(value) -> dict:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        return json.loads(value)
    except Exception:
        return {}


def main() -> int:
    period = configured_period()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    win10 = now - timedelta(minutes=10)
    win24 = now - timedelta(hours=24)
    print(f"采样时刻 UTC {now} = CST {now + CST}   P={period}s   "
          f"离线阈值 ceil(300/P)+1 = {-(-300 // period) + 1} 轮")

    # ---------- ① detection_events 按 event_type 分组 ----------
    print("\n=== ① detection_events 按类型（近 10 分钟 / 近 24 小时）===")
    rows10 = one("select event_type, count(*) from detection_events "
                 "where created_at >= :s group by event_type order by 2 desc", s=win10)
    total10 = sum(int(c) for _, c in rows10)
    rows24 = dict(one("select event_type, count(*) from detection_events "
                      "where created_at >= :s group by event_type", s=win24))
    total24 = sum(int(v) for v in rows24.values())
    print(f"  近 10 分钟合计 {total10} 条 = {total10 / 10.0:.1f} 行/分钟；近 24h 合计 {total24}")
    print(f"  {'event_type':<24}{'10min':>8}{'/分钟':>8}{'24h':>9}{'占24h':>8}")
    for et, c in rows10:
        c = int(c)
        print(f"  {str(et):<24}{c:>8}{c / 10.0:>8.1f}{int(rows24.get(et, 0)):>9}"
              f"{100.0 * int(rows24.get(et, 0)) / max(1, total24):>7.1f}%")
    un24 = int(rows24.get("unauthorized", 0))
    un_null = int(one("select count(*) from detection_events where event_type='unauthorized' "
                      "and switch_id is null and created_at >= :s", s=win24)[0][0])
    print(f"  settle 侧 `unauthorized` 里 switch_id IS NULL（= uplink_only / multi_port，"
          f"该路径不存 reason，只能这样反推）：{un_null} / {un24} "
          f"（{100.0 * un_null / max(1, un24):.1f}%）")
    print("  双写验证：每个未授权 MAC 每轮应落 2 行（settle 侧 unauthorized + 决策侧一行）。"
          f"决策侧（uplink_only / no_policy / skipped_* / enforce_* 等）近 24h 合计 "
          f"{total24 - un24 - int(rows24.get('mac_flap', 0)) - int(rows24.get('offline', 0))}")

    # ---------- ② task_runs：单次轮询的真实形状 ----------
    print("\n=== ② task_runs(collect_switch) 近 30 分钟 ===")
    rows = one("select id, switch_id, status, started_at, finished_at, message "
               "from task_runs where task_name='collect_switch' and started_at >= :s "
               "order by id desc fetch first 1200 rows only", s=now - timedelta(minutes=30))
    ok = []
    for rid, sid, status, st, ft, msg in rows:
        m = blob(msg)
        if m.get("terminal") != "success":
            continue
        s = blob(m.get("settle"))
        ok.append({"id": int(rid), "switch_id": int(sid), "started": st, "finished": ft,
                   "poll": _f(m.get("poll_length_sec")), "mac": _f(m.get("mac_seconds")),
                   "side": _f(m.get("side_seconds")),
                   "upd": _i(s.get("ledger_updated")), "ins": _i(s.get("ledger_inserted")),
                   "sev": _i(s.get("events")), "mev": _i(m.get("events")),
                   "hist": _i(s.get("history")), "ports": _i(s.get("ports_touched"))})
    print(f"  成功轮询 {len(ok)} 次（近 30 分钟，共 {len(rows)} 行）")
    if ok:
        for key, label in (("poll", "poll_length_sec"), ("mac", "mac_seconds"),
                           ("side", "side_seconds"), ("upd", "ledger_updated"),
                           ("ins", "ledger_inserted"), ("sev", "settle.events"),
                           ("mev", "message.events"), ("hist", "settle.history"),
                           ("ports", "ports_touched")):
            vals = [x[key] for x in ok if x[key] is not None]
            if not vals:
                print(f"  {label:<18} 无")
                continue
            unit = "s" if key in ("poll", "mac", "side") else "行"
            print(f"  {label:<18} 中位 {median(vals):8.2f}{unit}  "
                  f"p90 {p_nearest_rank(vals, 0.90):8.2f}{unit}  合计 {sum(vals):9.2f}{unit}")
        hold = [(x["poll"] - x["side"], x["side"]) for x in ok if x["poll"]]
        if hold:
            hv = [h for h, _ in hold if h is not None]
            print(f"  task_runs 里**没有** `mac_seconds` 这一列（record_poll 不落它），"
                  f"所以锁窗口不能用 poll−mac 量；可量的上界是 poll−side（结算+状态+锁内其余段）："
                  f"中位 {median(hv):.1f}s  p90 {p_nearest_rank(hv, 0.90):.1f}s")
        top = sorted(ok, key=lambda x: -(x["upd"] or 0))[:10]
        print("  ledger_updated 最高的 10 台（写放大集中在少数台还是普遍？）：")
        for x in top:
            print(f"    switch {x['switch_id']:>3}  upd={x['upd']:>4}  ins={x['ins']:>4}  "
                  f"settle.ev={x['sev']:>4}  msg.ev={x['mev']:>4}  poll={x['poll']:7.1f}s")
        by_sw: dict[int, list] = {}
        for x in ok:
            by_sw.setdefault(x["switch_id"], []).append(x["upd"] or 0)
        print(f"  有成功轮询的台数 {len(by_sw)}；其中 ledger_updated 中位 > 100 的 "
              f"{sum(1 for v in by_sw.values() if median(v) > 100)} 台")
        # 并发重叠：把 [started, finished] 排序扫一遍
        evs = []
        for x in ok:
            if x["started"] and x["finished"] and x["finished"] > x["started"]:
                evs.append((x["started"], 1))
                evs.append((x["finished"], -1))
        evs.sort()
        cur = peak = 0
        for _, d in evs:
            cur += d
            peak = max(peak, cur)
        print(f"  近 30 分钟峰值并发（时间区间重叠的轮询数）：{peak}")

        # 吞吐：完成率（派发得到的台数 / 应完成的台数）
        span = None
        starts = [x["started"] for x in ok if x["started"]]
        if starts:
            span = (max(starts) - min(starts)).total_seconds()
        rate = len(ok) / (span / 60.0) if span else 0.0
        want = len(by_sw) and 77.0 / max(1.0, period / 60.0)
        print(f"  实际吞吐 {rate:.1f} 次/分钟（{len(ok)} 次 / {span / 60.0:.1f} 分钟），"
              f"P={period}s 下 77 台应约 {want:.1f} 次/分钟 → "
              f"完成率 {100.0 * rate / max(0.1, want):.1f}%")
        print(f"  单次轮询的账（中位）：poll {median([x['poll'] for x in ok]):.1f}s，"
              f"其中旁路列 {median([x['side'] for x in ok if x['side']]):.1f}s，"
              f"台账写 {median([x['upd'] for x in ok]):.0f} 行、事件写 {median([x['sev'] for x in ok]):.0f} 行"
              f"（→ 每秒写 {median([x['upd'] for x in ok]) / max(1.0, median([x['poll'] for x in ok])):.1f} 行）")

    # ---------- ②b 排程侧（只读 Redis）：欠账到底在派发还是在执行 ----------
    print("\n=== ②b 排程侧（Redis 只读）===")
    try:
        from netpulse.host_lock import redis_client

        rc = redis_client()
        if rc is None:
            print("  Redis 读不到（redis_client 返回 None）")
        else:
            import time as _t
            due = rc.zcard("netpulse:collect:due")
            overdue = rc.zcount("netpulse:collect:due", "-inf", _t.time())
            inflight = rc.hlen("netpulse:collect:inflight")
            hb = rc.get("netpulse:collect:dispatch:heartbeat")
            if isinstance(hb, bytes):
                hb = hb.decode()
            age = (int(_t.time()) - float(hb)) if hb else None
            print(f"  due={due}  已到期未派={overdue}  inflight={inflight}  "
                  f"派发心跳 age={'无' if age is None else f'{age:.0f}'}s（W=19，一台慢设备只占一个槽）")
            pipe = rc.pipeline()
            for k in rc.scan_iter("netpulse:collect:flap:*", count=5000):
                pipe.zcard(k)
            sizes = [int(v) for v in pipe.execute() if v]
            if sizes:
                print(f"  flap 窗口键 {len(sizes)} 个，成员数 中位 {median(sizes):.0f} "
                      f"p90 {p_nearest_rank(sizes, 0.90):.0f} 最大 {max(sizes)}"
                      f"（每个成员 = 一个 mac↔switch 记录，窗口 2×P={2 * period}s）")
    except Exception as exc:  # noqa: BLE001
        print(f"  Redis 段跳过：{type(exc).__name__}: {exc}")

    # ---------- ③ 非终端口承载的 MAC 数（任务 1 的收益上限）----------
    print("\n=== ③ 非终端口承载量（判据 = is_terminal_place 同一份：角色 + 聚合口名）===")
    ports = one("select switch_id, port_ifindex, port_name, role, mac_count "
                "from switch_ports")
    per: dict[int, dict[str, int]] = {}
    unknown_role = 0
    for sid, pidx, name, role, mc in ports:
        cnt = int(mc or 0)
        r = (role or "unknown")
        if r == "unknown":
            unknown_role += 1
        term = is_terminal_place(role=r, port_name=name)
        d = per.setdefault(int(sid), {"term": 0, "nonterm": 0, "pterm": 0, "pnonterm": 0})
        d["term" if term else "nonterm"] += cnt
        d["pterm" if term else "pnonterm"] += 1
    tot_term = sum(d["term"] for d in per.values())
    tot_non = sum(d["nonterm"] for d in per.values())
    print(f"  端口行 {sum(d['pterm'] + d['pnonterm'] for d in per.values())}，"
          f"其中 role=unknown 的 {unknown_role} 行（**unknown 按终端口算**，"
          f"未标角色的上联口进不了任务 1 的收益）")
    print(f"  mac_count 合计：终端口 {tot_term} / 非终端口 {tot_non} "
          f"→ 非终端承载占比 {100.0 * tot_non / max(1, tot_term + tot_non):.1f}%"
          f"（mac_count 是上一轮的成功采集快照，不是此刻设备）")
    heavy = sorted(per.items(), key=lambda kv: -kv[1]["nonterm"])[:12]
    print("  非终端 MAC 最多的 12 台（这几台才是行锁争用的来源）：")
    for sid, d in heavy:
        if d["nonterm"] == 0:
            break
        print(f"    switch {sid:>3}  非终端 {d['nonterm']:>5} 个 MAC / 终端 {d['term']:>5} 个"
              f"  （非终端口 {d['pnonterm']} 个）")

    # ---------- ④ 台账存量：无位置行（任务 1 之后不再新增，但存量不动）----------
    print("\n=== ④ 台账存量（解释界面上台账数为什么会/不会变）===")
    r = one("select count(*), sum(case when current_switch_id is null then 1 else 0 end), "
            "sum(case when status='offline' then 1 else 0 end) from device_ledger")[0]
    print(f"  台账 {int(r[0])} 行；其中 current_switch_id IS NULL（无终端位置）{int(r[1] or 0)} 行；"
          f"status='offline' {int(r[2] or 0)} 行")
    r2 = one("select count(*) from switches where vendor='huawei' and is_active=1 "
             "and collect_paused=0")[0]
    print(f"  在册华为设备 {int(r2[0])} 台")
    print("\n（本脚本只读。判据与取舍见同目录 PLAN.md；结果留档进 NOTES.md。）")
    return 0


def _f(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _i(v):
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    raise SystemExit(main())
