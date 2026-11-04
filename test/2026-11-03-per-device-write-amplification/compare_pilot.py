#!/usr/bin/env python3
"""只读：灰度试点（320 / 406）与其余设备的同窗对比。

对比口径是**同一批设备各自的前后**与**试点/非试点的横向**，两个都要看：
- 只看横向会被「今天网络本身就轻/重」骗过去；
- 只看纵向会被「这台本来 MAC 就少」骗过去。
基线（改造前，2026-11-03 17:33 采样）：单次 `ledger_updated` 中位 275 / p90 392，
`detection_events` ≈ 1140 行/分钟（`mac_flap` 73.3%），320 与 406 分别是 446/437 与 426/403。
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

CST = timedelta(hours=8)
PILOT = {320, 406}
ENGINE = make_engine(load_password())


def one(sql: str, **params):
    with ENGINE.connect() as conn:
        return conn.execute(text(sql), params).fetchall()


def median(vals):
    v = sorted(vals)
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2.0


def p90(vals):
    import math
    v = sorted(vals)
    if not v:
        return None
    return v[max(1, min(len(v), math.ceil(0.9 * len(v)))) - 1]


def blob(value) -> dict:
    if isinstance(value, dict):
        return value
    try:
        return json.loads(value) if value else {}
    except Exception:
        return {}


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def main() -> int:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    minutes = 60.0
    win = now - timedelta(minutes=int(minutes))
    print(f"窗口 = 近 {minutes:.0f} 分钟（UTC 起 {win}，CST {win + CST}）")

    rows = one("select switch_id, started_at, message from task_runs "
               "where task_name='collect_switch' and started_at >= :s", s=win)
    groups: dict[str, list[dict]] = {}
    old_code = 0
    first_new = None
    for sid, started, msg in rows:
        m = blob(msg)
        # **只有新代码会写 `write_amp`**，所以这一列自己就是版本判据。
        # 上一版这里踩过坑：窗口从重启前 25 分钟开始，把旧代码的轮询一起算进中位，
        # 得到「试点 ledger_updated 还是 278」的假结论——**是窗口错了，不是改动没生效**。
        w = blob(m.get("write_amp"))
        if not w:
            old_code += 1
            continue
        if first_new is None or started < first_new:
            first_new = started
        if m.get("terminal") != "success":
            continue
        applied = bool((w.get("applied_here") or {}).get("terminal_only"))
        scope = str(w.get("terminal_only") or "?")
        # 三组对照，都跑在同一份新代码上：**开关没开的那批就是天然对照组**。
        # 「改造前 vs 改造后」跨重启比会被机器负载与网络本身的历史差污染，
        # 「同一时刻开着与没开比」不会。
        if applied:
            label = "全网生效(all)" if scope == "all" else f"试点名单({scope})"
        else:
            label = f"未吃到开关(名单={scope})"
        s = blob(m.get("settle"))
        item = {"poll": num(m.get("poll_length_sec")), "upd": num(s.get("ledger_updated")),
                "ins": num(s.get("ledger_inserted")), "sev": num(s.get("events")),
                "ign": num(s.get("ignored_non_terminal")),
                "dedup": num(s.get("events_deduped")), "w": w, "sid": int(sid)}
        groups.setdefault(label, []).append(item)
    print(f"  窗口内 {len(rows)} 行，其中 **旧代码**（没有 write_amp）{old_code} 行已排除；"
          f"新代码最早一次轮询 = {first_new}")

    for label, items in groups.items():
        if not items:
            print(f"\n{label}: 窗口内没有成功轮询")
            continue
        print(f"\n=== {label}（成功 {len(items)} 次）===")
        for key, name, unit in (("upd", "ledger_updated", "行"), ("ins", "ledger_inserted", "行"),
                                ("sev", "settle.events", "行"), ("poll", "poll_length_sec", "s"),
                                ("ign", "ignored_non_terminal", "个"),
                                ("dedup", "events_deduped", "行")):
            vals = [x[key] for x in items if x[key] is not None]
            if not vals:
                print(f"  {name:<20} 无（该列没落进 message）")
                continue
            print(f"  {name:<20} 中位 {median(vals):8.1f}{unit}  p90 {p90(vals):8.1f}{unit}")
        if label.startswith("试点"):
            per: dict[int, list] = {}
            for x in items:
                per.setdefault(x["sid"], []).append(x)
            for sid, its in sorted(per.items()):
                print(f"    switch {sid}: {len(its)} 次，ledger_updated 中位 "
                      f"{median([i['upd'] for i in its])}，poll_length 中位 "
                      f"{median([i['poll'] for i in its if i['poll']])}s，"
                      f"ignored 中位 {median([i['ign'] for i in its if i['ign'] is not None])}")

        seen_flags = set()
        for x in items:
            if x["w"]:
                seen_flags.add(json.dumps(x["w"], sort_keys=True, ensure_ascii=False))
        for f in sorted(seen_flags)[:2]:
            print(f"  write_amp 读数：{f}")

    ev_win = first_new or win
    ev_minutes = (now - ev_win).total_seconds() / 60.0
    print(f"\n=== detection_events 按类型：新代码窗口（{ev_minutes:.1f} 分钟）vs 基线 ===")
    dist = one("select event_type, count(*) from detection_events where created_at >= :s "
               "group by event_type order by 2 desc", s=ev_win)
    total = sum(int(c) for _, c in dist)
    print(f"  本窗口合计 {total} 条 = {total / max(1.0, ev_minutes):.1f} 行/分钟"
          f"（基线 1140 行/分钟，且其中非试点设备仍按旧口径在写）")
    for et, c in dist[:8]:
        print(f"    {str(et):<22}{int(c):>8}  {int(c) / max(1.0, ev_minutes):>7.1f}/分钟")

    print("\n=== 排程侧与窗口（只读 Redis）===")
    try:
        import time as _t

        from netpulse.host_lock import redis_client

        rc = redis_client()
        if rc is None:
            print("  Redis 读不到")
        else:
            due = rc.zcard("netpulse:collect:due")
            overdue = rc.zcount("netpulse:collect:due", "-inf", _t.time())
            inflight = rc.hlen("netpulse:collect:inflight")
            hb = rc.get("netpulse:collect:dispatch:heartbeat")
            if isinstance(hb, bytes):
                hb = hb.decode()
            print(f"  due={due} 到期未派={overdue} inflight={inflight} "
                  f"心跳 age={'' if hb is None else f'{_t.time() - float(hb):.0f}'}s")
            keys = list(rc.scan_iter("netpulse:collect:flap:*", count=20000))
            pipe = rc.pipeline()
            for k in keys:
                pipe.zcard(k)
            sizes = [int(v) for v in (pipe.execute() if keys else [])]
            if sizes:
                print(f"  flap 窗口键 {len(keys)} 个，成员总数 {sum(sizes)}，"
                      f"单键 中位 {median(sizes):.0f} / p90 {p90(sizes)} / 最大 {max(sizes)}"
                      f"（基线：803 键 / 单键中位 8 / p90 19 / 最大 19）")
    except Exception as exc:  # noqa: BLE001
        print(f"  这一段跳过：{type(exc).__name__}: {exc}")

    print("\n=== 不回退检查（终端侧一条都不许少）===")
    r = one("select status, count(*) from device_ledger group by status")
    print(f"  台账状态分布：{dict((str(k), int(v)) for k, v in r)}")
    r2 = one("select count(*) from device_ledger where current_switch_id is not null")[0]
    print(f"  有终端位置的行 {int(r2[0])}（改造前基线 815 = 986 − 171 无位置行）")
    r3 = one("select count(*) from detection_events where event_type='unauthorized' "
             "and created_at >= :s", s=ev_win)[0]
    r4 = one("select count(*) from detection_events where event_type='offline' "
             "and created_at >= :s", s=ev_win)[0]
    print(f"  新代码窗口内 unauthorized {int(r3[0])} 条、offline {int(r4[0])} 条"
          f"（offline 若成批出现，先怀疑 miss_rounds 被收错了）")
    hb = one("select count(*), max(last_collect_time) from switches "
             "where vendor='huawei' and is_active=1")[0]
    print(f"  在册 {int(hb[0])} 台，最后一次成功采集 {hb[1]}（UTC，+8 为本地）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
