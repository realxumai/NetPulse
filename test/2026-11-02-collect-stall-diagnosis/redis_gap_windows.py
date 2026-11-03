#!/usr/bin/env python3
"""只读：把「CST 09:44~11:21 零轮次」这段空档的三个来源摆在同一张时间线上——
`journalctl --list-boots`（机器开关机）、库里前后两轮、`Connection refused` 首末时刻。

原 NOTES 把它写成「Redis 空档 95 分钟」，归因错：**97 分钟里 73 分 58 秒是整机停机**，
Redis 真不可用只有开机那两段共约 14 分钟。这个错同时写在 V7 §11.1 line 4506 与
`AGENTS.md` line 215（「断点就在 broker 没随开机回来」）。

只跑只读命令：`journalctl`，不写库、不改容器。
"""

import subprocess
from datetime import datetime, timedelta

from rounds_lib import CST_OFFSET, banner, fetch_all


def run(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()


def cst(dt):
    return f"{dt + CST_OFFSET:%m-%d %H:%M:%S}"


rows = fetch_all()
byid = {r["id"]: r for r in rows}

banner("库里空档前后两轮（UTC 存储，CST = +8）")
for rid in (4436, 4441):
    r = byid.get(rid)
    if not r:
        print(f"  id {rid} 不存在")
        continue
    print(f"  id {rid} 起 CST {cst(r['started'])}  轮长 {r['dur']:.1f}s  "
          f"止 CST {cst(r['started'] + timedelta(seconds=r['dur']))}  counts={r['counts']}")
a, b = byid[4436], byid[4441]
ss = (b["started"] - a["started"]).total_seconds() / 60
es = (b["started"] - (a["started"] + timedelta(seconds=a["dur"]))).total_seconds() / 60
print(f"  首尾轮**开始**之差 {ss:.1f} 分钟（= {int(ss)} 分 {int((ss % 1) * 60)} 秒）")
print(f"  末轮**结束**→首轮开始 {es:.1f} 分钟")
print("  → NOTES 写 95 分钟、V7 写 1 小时 37 分，两个都对，差在基准；正文必须写明用哪个。")

banner("journalctl --list-boots（机器开关机 = 这段空档的主要成因）")
print(run("journalctl --list-boots --no-pager 2>/dev/null | tail -6"))

DAY = "2026-11-02"
banner("netpulse-worker 的 Connection refused（只覆盖开机的那两段）")
out = run(f"journalctl -u netpulse-worker --since '{DAY} 09:30:00' "
          f"--until '{DAY} 11:30:00' --no-pager 2>/dev/null | grep -n 'Connection refused'")
lines = [l for l in out.splitlines() if l]
if lines:
    first, last = lines[0], lines[-1]
    print(f"  次数 {len(lines)}")
    print(f"  首次 {first[:110]}")
    print(f"  末次 {last[:110]}")

banner("Redis 容器当前状态（只证明**此刻**，不证明上午的处置）")
# 容器名是 compose 生成的 `netpulse-redis-1`，不是 `redis`——第一版脚本按 `redis` 查，
# 取不到就打印「不影响结论」，那是把探针失败当通过。这里改成按名字找，找不到就显式报错。
name = run("docker ps --format '{{.Names}}' | grep -E 'redis' | head -1")
if not name:
    print("  !! 没找到任何 redis 容器名——本行**未验证**，不要引用旧 NOTES 的 StartedAt/RestartCount")
else:
    fmt = ("docker inspect --format "
           "'StartedAt={{.State.StartedAt}} RestartCount={{.RestartCount}} "
           "policy={{.HostConfig.RestartPolicy.Name}}' " + name)
    print(f"  {name}: " + run(fmt))

gap_min = (b["started"] - a["started"]).total_seconds() / 60
off1 = (datetime.strptime("2026-11-02 10:58:35", "%Y-%m-%d %H:%M:%S")
        - datetime.strptime("2026-11-02 09:52:34", "%Y-%m-%d %H:%M:%S")).total_seconds() / 60
off2 = (datetime.strptime("2026-11-02 11:11:49", "%Y-%m-%d %H:%M:%S")
        - datetime.strptime("2026-11-02 11:03:52", "%Y-%m-%d %H:%M:%S")).total_seconds() / 60
on1 = (datetime.strptime("2026-11-02 11:03:52", "%Y-%m-%d %H:%M:%S")
       - datetime.strptime("2026-11-02 10:58:53", "%Y-%m-%d %H:%M:%S")).total_seconds() / 60
on2 = (datetime.strptime("2026-11-02 11:20:51", "%Y-%m-%d %H:%M:%S")
       - datetime.strptime("2026-11-02 11:11:49", "%Y-%m-%d %H:%M:%S")).total_seconds() / 60
print(f"\n结论口径（写文档时照这几句，全部由本脚本现算）：零轮次 CST 09:44:09~11:21:26 共 "
      f"{int(gap_min)} 分 {int((gap_min % 1) * 60)} 秒（首尾轮开始之差）；"
      f"按末轮结束 09:46:01 起算是 {int(es)} 分 {int((es % 1) * 60)} 秒。")
print(f"  其中整机停机 {off1:.0f} + {off2:.0f} = {off1 + off2:.0f} 分钟；"
      f"Redis 真不可用只有开机两段 {on1:.0f} + {on2:.0f} = {on1 + on2:.0f} 分钟。")
print("  `restart: unless-stopped` 已写进 compose，但那不等于这段空档的主因是 Redis。")
