#!/usr/bin/env python3
"""只读：横幅判据 `age > 2×P` 的**真实形状**。

原 NOTES 写「`age` 从轮次开始时刻算，一轮进行中它从 0 一路涨到轮长」——**错**。
`last_collect_time` 写的是轮次**开始**时刻（链路：`collect_worker.py:1251 moment` →
`:1438 persist_round(now=moment)` → `collect_store.py:372` / `collect_shell.py:103-108`），
所以：

- 一轮刚开始时，`age` 已经等于上一轮的 start-to-start 间隔（实测 300/450 秒），**不是 0**；
- 结算之后 `age` = 本轮轮长（216~517 秒）；
- 阈值 2×P = 300 秒，于是横幅**几乎一直红**，不是「每轮后段越线」。

顺带复核原 NOTES 的两句派生错话与「77/77 台全部超阈值」的原始数字。
"""

import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, "/opt/test/NetPulse/backend")

from sqlalchemy import text  # noqa: E402

import netpulse.dm_dialect  # noqa: E402,F401
from rounds_lib import CST_OFFSET, banner, effective  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402

P = 150
THRESHOLD = 2 * P

engine = make_engine(load_password())

banner("库里的 last_collect_time 与实时 age（读一次，不写）")
with engine.connect() as conn:
    rows = conn.execute(text(
        "select id, name, last_collect_time from switches "
        "where vendor='huawei' and is_active=1 order by id")).fetchall()
now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
print(f"  在册华为 {len(rows)} 台；采样时刻 UTC {now_naive} = CST {now_naive + CST_OFFSET}")
ages = [(r[0], r[1], (now_naive - r[2]).total_seconds() if r[2] else None) for r in rows]
have = [a for _, _, a in ages if a is not None]
stale = [x for x in ages if x[2] is None or x[2] > THRESHOLD]
if have:
    print(f"  age：最小 {min(have):.0f}s  中位 {sorted(have)[len(have)//2]:.0f}s  "
          f"最大 {max(have):.0f}s")
print(f"  超阈值（>{THRESHOLD}s）：{len(stale)}/{len(rows)} 台  ← 「全部超阈值」要按这条打印复核")

banner("把一轮拆开看 age 的真实形状（这就是原 NOTES 少算的那一段）")
rounds = effective(tail=8)
print("  起 CST              轮长s  与下轮间隔s   age 谷底→峰值        红(>2P)占比")
for a, b in zip(rounds, rounds[1:]):
    gap = (b["started"] - a["started"]).total_seconds()
    # last_collect_time 只在**结算瞬间**被写成该轮的**开始**时刻，所以：
    #   谷底 = 本轮轮长（刚结算完的那一刻，age = 现在 - 本轮开始）
    #   峰值 = 间隔 + 轮长（下一轮刚开始、还没结算的那一刻，age = 现在 - 本轮开始）
    valley, peak = a["dur"], gap + a["dur"]
    red = max(0.0, peak - max(THRESHOLD, valley))
    print(f"  {a['started'] + CST_OFFSET:%m-%d %H:%M:%S}   {a['dur']:6.1f}  {gap:8.1f}"
          f"      {valley:5.0f} → {peak:5.0f}      {100 * red / gap if gap else 0:5.1f}%")
print(f"  阈值 2×P = {THRESHOLD}s。原 NOTES 写「一轮进行中 age 从 0 涨到轮长」——")
print("  实际是从**上一轮间隔**（300/450）起算，谷底不是 0；所以横幅不是「每轮后段越线」，")
print("  而是**大部分时间一直红**。轮长只要接近或超过 P，红就是常态而不是故障。")

banner("复核原 NOTES 的两句派生错话")
recent = effective(tail=6)
for r in recent:
    end = r["started"] + timedelta(seconds=r["dur"])
    print(f"  id={r['id']} CST {r['started'] + CST_OFFSET:%H:%M:%S} 起，"
          f"跑 {r['dur']:.1f}s，CST {end + CST_OFFSET:%H:%M:%S} 止")
print("  → 「16:50:26 那轮仍在跑」不成立：它 16:58:57 已结束；17:04 在跑的是 16:57:56 那轮。")
print("  → age=824 秒的成因是 last_collect_time 仍停在 16:50:26（**轮次开始**时刻，本轮未结算），"
      "不是那轮卡了 630 秒；「630 秒未返回」的真实成因是探针读了 start 口径而不是 finished_at。")

banner("对照代码事实（只读，逐行核对过）")
print("  collect_worker.py:1251   moment = now or datetime.now(timezone.utc)")
print("  collect_worker.py:1438   persist_round(session, outcome, now=moment, ...)")
print("  collect_store.py:372     switch.last_collect_time = now")
print("  collect_shell.py:103-108 apply_collect_clock → values(last_collect_time=now)")
print("  collect_health.py:63     stale = age_sec > 2 * max(1, period_sec)")
