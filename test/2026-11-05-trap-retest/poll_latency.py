"""**轮询侧到底晚了多久**：把 A/B 两臂的 PHY 翻转时刻与 `task_runs` 里 `.27` 的逐台轮询时刻对齐算延迟。

用户的问题是「轮询拿到端口变化，距离真正的变化晚了多少秒」。这个问题有两个不同的答案，
混在一起会得出一个错的数：

1. **状态被看到的延迟**——轮询只知道**采样那一刻**端口是什么状态。
   `P=150` 秒逐台轮询 ⇒ 延迟下界 0、上界≈`P + 本台耗时`；
   而**瞬时 down 根本看不见**：拔插的 down 只有约 5~10 秒，
   落在两次采样之间就整段漏掉（漏掉的概率 ≈ 1 − down时长/P ≈ 94%）。
   库里**没有端口状态的历史表**，所以「哪一次轮询第一次看到 down」这句话
   今天**无法从留档里回答**——能回答的只有「变化发生 → 下一次轮询开始/落库」的间隔。
2. **变化时刻被知道的延迟**——这才是 `ifLastChange`（`1.3.6.1.2.1.2.2.1.9`）存在的意义：
   变化后**第一次扫到这个口**，就能反出精确到 0.01 秒的时刻，不需要采样正好撞上下滑的瞬间。
   ⚠ **但本仓库当前并没有采它**：`checks.py:214` 有 OID 常量、`if_change.py` 有换算器与单测
   （`test_if_change.py`），**采集链路 `collect_worker` / `collect_store` 里没有一处读它，
   `switch_ports` 也没有列存它**（`sql/dm8` 全目录 grep `last_change` 为空）。
   所以今天的产品**只有第 1 种延迟可用**，第 2 种是设计在纸面上、实现未接线。

本脚本同时把第 2 种**当场测一次**（直接 GET 一次 `sysUpTime` 与该口的 `ifLastChange`），
拿它和取样器记到的最后一次真实翻转时刻比——这既回答「ifLastChange 准不准」，
也给「接线之后延迟能压到多少」一个一手数。

```bash
backend/.venv/bin/python test/2026-11-05-trap-retest/poll_latency.py
```
"""

from __future__ import annotations

import asyncio
import glob
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path("test/2026-11-05-trap-retest").resolve()
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.if_change import decode_if_last_change  # noqa: E402
from netpulse.models import CredentialProfile, Switch, SwitchPort, TaskRun  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

SWITCH_ID = 3172
PORT_FULL = "GigabitEthernet0/0/2"


def naive_utc(dt: datetime) -> datetime:
    """库里 `started_at` 是 naive UTC（2026-11-05 时区统一），取样器写的是带 Z 的 ISO。"""
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def load_flips() -> tuple[list[datetime], list[datetime]]:
    """两臂的 PHY 翻转时刻 + 所有 down 样本时刻（后者是「确实处于 down」的下界证据）。"""
    flips, downs = [], []
    for f in sorted(HERE.glob("phy-*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            t = datetime.fromisoformat(r["at"])
            if r.get("flip"):
                flips.append(t)
            if r.get("phy") and r["phy"][0] == "down":
                downs.append(t)
    return sorted(flips), sorted(downs)


def polls(since: datetime, until: datetime) -> list[dict]:
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        rows = s.scalars(select(TaskRun).where(
            TaskRun.switch_id == SWITCH_ID,
            # ★ 库里记的是 `collect_switch`，**不是 Celery 的 `poll_switch`**
            #   （拿没核过的标识符去问库，第一次查出了 0 行、差点被读成「这台没被采过」）
            TaskRun.task_name == "collect_switch",
            TaskRun.started_at >= since,
            TaskRun.started_at <= until,
        ).order_by(TaskRun.started_at)).all()
        return [{"start": r.started_at, "end": r.finished_at, "status": r.status}
                for r in rows]


def main() -> int:
    flips, downs = load_flips()
    if not flips:
        print("!! 没有翻转样本"); return 1
    print(f"PHY 翻转 {len(flips)} 次 · 其中落在 down 状态的样本 {len(downs)} 个")
    print(f"窗口 {flips[0]} → {flips[-1]}")

    win_from, win_to = flips[0], flips[-1]
    rows = polls(win_from, win_to + (win_to - win_from))
    print(f"\ntask_runs 里这一台在窗口内（含之后同长度一段）的轮询 {len(rows)} 次："
          f"{[r['status'] for r in rows][:12]}")

    # ① 「变化 → 下一次轮询开始/落库」的延迟
    to_start, to_visible = [], []
    for f in flips:
        nxt = [r for r in rows if r["start"] and r["start"] > f]
        if not nxt:
            continue
        to_start.append((nxt[0]["start"] - f).total_seconds())
        if nxt[0]["end"]:
            to_visible.append((nxt[0]["end"] - f).total_seconds())
    if to_start:
        print("\n=== ① 状态被看到的延迟（变化 → 下一次轮询开始）===")
        print(f"  样本 {len(to_start)} · 中位 {statistics.median(to_start):.1f}s · "
              f"最小 {min(to_start):.1f}s · 最大 {max(to_start):.1f}s")
        if to_visible:
            print(f"  变化 → 轮询落库（界面能看到）：中位 {statistics.median(to_visible):.1f}s · "
                  f"最大 {max(to_visible):.1f}s")

    # ② ifLastChange 当场测一次：变化时刻能不能反推准
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    with Session(make_engine(pwd)) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, sshp)
        sp = s.scalars(select(SwitchPort).where(
            SwitchPort.switch_id == SWITCH_ID,
            SwitchPort.port_name == PORT_FULL)).first()
        ifindex = sp.port_ifindex if sp else None
        print(f"\n=== ② ifLastChange 实测（{PORT_FULL}，ifindex={ifindex}，"
              f"库里 oper={sp.oper_status if sp else '?'}，"
              f"last_poll_time={naive_utc(sp.last_poll_time) if sp and sp.last_poll_time else 'None'}）===")

    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd)
    from netpulse.mac_probe import _userdata
    from netpulse.checks import IF_LAST_CHANGE

    async def read_pair():
        eng = SnmpEngine()
        target = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=5, retries=0)
        out = {}
        for name, oid in (("sysUpTime", "1.3.6.1.2.1.1.3.0"),
                          ("ifLastChange", IF_LAST_CHANGE + f".{ifindex}")):
            errI, errS, errI2, vbs = await get_cmd(eng, _userdata(creds), target, ContextData(),
                                                   ObjectType(ObjectIdentity(oid)))
            out[name] = None if (errI or errS) else str(vbs[0][1])
            out[name + "_err"] = errI or (str(errS) if errS else None)
        eng.close_dispatcher()
        return out

    got = asyncio.run(read_pair())
    print(f"  GET 结果：{got}")
    if got.get("sysUpTime") and got.get("ifLastChange") is not None:
        sampled = datetime.now(timezone.utc).replace(tzinfo=None)
        ch = decode_if_last_change(int(ifindex), got["ifLastChange"],
                                   int(got["sysUpTime"].split()[0]), sampled)
        print(f"  解码：raw_ticks={ch.raw_ticks} changed_at={ch.changed_at} "
              f"never_changed={ch.never_changed} age={ch.age_seconds}")
        if ch.changed_at:
            last_flip = naive_utc(flips[-1])
            dev_age = (int(got["sysUpTime"]) - int(got["ifLastChange"])) / 100
            drift = abs((sampled - last_flip).total_seconds())
            if drift > 6 * 3600:
                print(f"  ★ **本进程时钟与采样窗口相隔 {drift/3600:.1f} 小时 —— VM 时钟在会话中途被同步过，"
                      f"跨跳变的减法无效**（第一版在这里给出过一个 +289.98s 的废数，已撤回）。")
                print(f"  设备时间轴上仍然可用：**距上次变化 {dev_age:.1f}s = {dev_age/3600:.2f}h**"
                      f"（设备 uptime {int(got['sysUpTime'])/360000:.2f}h）")
                print("  ⚠ 而取样器记到该口在约 2 小时前发生过十几次真实翻转 → "
                      "**ifLastChange 没有跟着刷新**，这条要单独微测定论（见 NOTES / 任务 #5）。")
            else:
                print(f"  与最后一次真实翻转的偏差：{(last_flip - ch.changed_at).total_seconds():+.2f}s")
            print("  ⚠ 只能对上**最后一次**翻转：库里没有变化历史，"
                  "ifLastChange 也只保留「进入当前状态」的那一个时刻")
    print("\n结论口径：①是今天产品真实的延迟；②是接线之后能拿到的精度，"
          "**②今天在采集链路里没有生效**（没读、没列）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
