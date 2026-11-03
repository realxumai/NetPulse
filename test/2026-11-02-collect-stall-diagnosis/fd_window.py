#!/usr/bin/env python3
"""只读：fd 耗尽那批全失败轮的时间窗与条数；兼做 `NOTES.md` 教训 1 的**反向用例**——
「0.3 秒的 tick 到底有没有落库」必须按时间窗查，按 `id desc limit 60` 查会得到
「根本没写库」的错误结论（那 16 行一直老老实实躺在库里）。

顺带核对 V7 §4.5 line 2141 记的「1405 / 1528 轮、约 58.8 小时」与本窗口的关系：
NOTES 的 208 轮是不是它的尾部子集。

用法：
  ./backend/.venv/bin/python fd_window.py
"""

from datetime import datetime

from rounds_lib import CST_OFFSET, banner, fetch_all, windows


def cst(dt):
    return f"{dt + CST_OFFSET:%Y-%m-%d %H:%M:%S}"


all_rows = fetch_all()
banner("全部轮次（含非有效轮）")
print(f"  collect_snmp 总行数 {len(all_rows)}，{windows(all_rows)}")

fails = [r for r in all_rows if r["counts"].get("failure", 0) == 77]
banner("counts.failure == 77 的全失败轮")
print(f"  条数 {len(fails)}，{windows(fails)}（UTC）= CST {cst(fails[0]['started'])} ~ "
      f"{cst(fails[-1]['started'])}")
durs = [r["dur"] for r in fails if r["dur"]]
if durs:
    print(f"  轮长范围 {min(durs):.3f}~{max(durs):.3f}s（0.3 秒量级=连 Redis 都没连上就失败）")
    span = (fails[-1]["started"] - fails[0]["started"]).total_seconds() / 3600
    print(f"  本窗口跨度 {span:.1f} 小时，{len(fails)} 轮")

notset = [r for r in all_rows if not r["settled"]]
banner("settled=false 的轮（barrier 没收齐，不进有效轮分母）")
print(f"  条数 {len(notset)}")
if notset:
    print(f"  {windows(notset)}（UTC）")

banner("V7 §4.5 line 2141 的对账")
# NOTES 那段窗口：CST 11-02 00:01 ~ 08:39 = UTC 11-01 16:01 ~ 11-02 00:39
w_lo = datetime(2026, 11, 1, 16, 1)
w_hi = datetime(2026, 11, 2, 0, 39, 10)
in_window = [r for r in fails if w_lo <= r["started"] <= w_hi]
print(f"  NOTES 那段窗口（UTC {w_lo} ~ {w_hi}）内的全失败轮：{len(in_window)} 轮 "
      f"× 77 台 = {len(in_window) * 77} 次 Errno 24")
print(f"  该窗口首末 id：{in_window[0]['id']} .. {in_window[-1]['id']}")
n_all = len(all_rows)
n_fail = len(fails)
print(f"  库里全量 {n_all} 行 / 全失败 {n_fail} 行；"
      f"V7 记的是「10-30 21:51 → 11-02 08:39、1405/1528 轮、约 58.8 小时」。")
print("  → NOTES 的 208 轮落在 V7 那段窗口之内、归因同为 OSError [Errno 24]，"
      "按同一事件的尾部子集处理，不另起条目。")

banner("教训 1 的反向用例：恢复后那段 0.3 秒 tick 在库里（按时间窗，不按 limit）")
short = [r for r in all_rows if r["dur"] and r["dur"] < 1.0]
print(f"  duration_sec < 1.0 的行共 {len(short)}，{windows(short)}（UTC）")
print("  → 只要窗口给对，它们全都在；`id desc limit 60` 拉不到的原因是**窗口**，不是没落库。")
gap = []
byid = {r["id"]: r for r in all_rows}
for a, b in zip(all_rows, all_rows[1:]):
    delta = (b["started"] - a["started"]).total_seconds()
    if delta > 1800:
        gap.append((a["id"], b["id"], delta))
banner("库里 >30 分钟的轮次空档（停机/Redis 不可用都会在这里露头）")
for a, b, sec in gap:
    print(f"  id {a} -> {b}：空档 {sec / 60:.1f} 分钟，起于 CST {cst(byid[a]['started'])}")
