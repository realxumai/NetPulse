#!/usr/bin/env python3
"""只读探针的共用取数层。**不写业务库、不下发命令、不改 P。**

口径（`REMEDIATION-PLAN.md` 第二节，全部脚本共用，不许各写一份）：

- **有效轮** = `task_name='collect_snmp'` 且 `message.settled=true` 且
  `counts.failure != 77` 且 `duration_sec` 存在。
- **取数一律按时间窗**（`started_at <= cutoff` 再取最近 N 个），**禁止**用裸 `limit N`
  定窗口——`NOTES.md` 教训 1 的原错就是 `id desc limit 60` 恰好落在故障恢复之后。
- **时区**：库里是 naive UTC，`journalctl` 是 CST，差 8 小时。所有对外打印一律
  CST/UTC 双标（`windows()`）。
- 字段读写以 `netpulse/task_runs.py::record_round` 实际写入的为准：
  `round_id` / `settled` / `counts` / `failed` / `duration_sec` / `sends` /
  `per_switch_sec` / `side_skipped` / `side_skipped_ids` / `side_round_no` /
  `side_tiers` / `lock_mode` / `lock_degraded`。
  **`message` 里没有 `side`，也没有 `round_no`**（教训 2/3，别再读它们）。
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, "/opt/test/NetPulse/backend")

from sqlalchemy import text  # noqa: E402

import netpulse.dm_dialect  # noqa: E402,F401  注册 dm.dmPython 方言
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402

CST_OFFSET = timedelta(hours=8)
SQL = ("select id, message, started_at, finished_at from task_runs "
       "where task_name='collect_snmp' order by id")


def fetch_all() -> list[dict]:
    """整表读一次（几千行，只读）。DM 驱动一个连接只稳一次结果集，所以单查单连。"""
    engine = make_engine(load_password())
    with engine.connect() as conn:
        raw = conn.execute(text(SQL)).fetchall()
    rounds = []
    for rid, blob, started, finished in raw:
        msg = blob if isinstance(blob, dict) else _loads(blob)
        if not msg:
            continue
        rounds.append({
            "id": rid,
            "started": started,
            "finished": finished,
            "settled": bool(msg.get("settled")),
            "counts": msg.get("counts") or {},
            "dur": msg.get("duration_sec"),
            "per": msg.get("per_switch_sec") or {},
            "failed": msg.get("failed") or [],
            "side_tiers": msg.get("side_tiers") or {},
            "side_round_no": msg.get("side_round_no"),
            "side_skipped": msg.get("side_skipped"),
            "lock_mode": msg.get("lock_mode"),
            "lock_degraded": bool(msg.get("lock_degraded")),
            # 轮次锁那一半的三个信号（2026-11-02 修复新增，缺省即假）。
            # 加在这里而不是另开一份查询：**口径只有一份**，`overlap_scan.py`
            # 与 `verify_live.py` 读的是同一批字段。
            "round_lock_degraded": bool(msg.get("round_lock_degraded")),
            "round_lock_renew_failed": bool(msg.get("round_lock_renew_failed")),
            "enforce_held_round_lock": bool(msg.get("enforce_held_round_lock")),
        })
    return rounds


def effective(cutoff: datetime | None = None, tail: int | None = None) -> list[dict]:
    """有效轮；cutoff 是 naive UTC 的**窗口右端**，tail 在窗口**之后**再截。"""
    out = [r for r in fetch_all()
           if r["settled"] and r["dur"] and r["counts"].get("failure", 0) != 77]
    if cutoff is not None:
        out = [r for r in out if r["started"] <= cutoff]
    if tail is not None:
        out = out[-tail:]
    return out


def parse_cutoff(argv: list[str], default: str | None = None) -> datetime | None:
    """`--cutoff "2026-11-02 08:42:56.574558"`（**UTC naive**，与库里一致）。

    命令行没给就用 `default`（也写成 UTC naive 字符串）；两者都没有返回 `None`，
    调用方自己决定「取全表最新 N 轮」还是报错。
    """
    val = None
    for i, item in enumerate(argv):
        if item == "--cutoff" and i + 1 < len(argv):
            val = argv[i + 1]
    if val is None:
        val = default
    if val is None:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(val, fmt)
        except ValueError:
            continue
    raise SystemExit(f"--cutoff 解析失败: {val!r}（要 UTC naive）")


def windows(rs: list[dict]) -> str:
    """窗口起止，CST/UTC 双标。"""
    if not rs:
        return "空窗口"
    a, b = rs[0]["started"], rs[-1]["started"]
    return (f"CST {_cst(a)} -> {_cst(b)}  |  UTC {a:%Y-%m-%d %H:%M:%S} -> "
            f"{b:%Y-%m-%d %H:%M:%S}  |  id {rs[0]['id']}..{rs[-1]['id']}")


def _cst(dt: datetime) -> str:
    return f"{dt + CST_OFFSET:%m-%d %H:%M:%S}"


def _loads(blob):
    if isinstance(blob, (bytes, bytearray)):
        blob = blob.decode("utf-8", "replace")
    if isinstance(blob, str) and blob.strip().startswith("{"):
        try:
            return json.loads(blob)
        except Exception:
            return None
    return None


def per_switch_secs(r: dict) -> list[float]:
    """一台 = mac 段 + side 段；**side 可以是 None**（这轮没跑旁路列），按 0 计。

    注意这里的 `side` 是 `per_switch_sec[switch_id]["side"]`（**嵌套在每台里面，真实存在**），
    与教训 2 里那个不存在的一级字段 `message["side"]` 不是同一个东西，别混。
    """
    out = []
    for val in (r["per"] or {}).values():
        if isinstance(val, dict):
            out.append((val.get("mac") or 0) + (val.get("side") or 0))
    return out


def per_median(r: dict) -> float | None:
    vals = sorted(per_switch_secs(r))
    if not vals:
        return None
    n = len(vals)
    return vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2


def concurrency(r: dict) -> float | None:
    """`每台合计 ÷ 轮长`。注意：**结构上就≈W**，不能单独当「池子没卡住」的证据。"""
    vals = per_switch_secs(r)
    return sum(vals) / r["dur"] if vals and r["dur"] else None


def is_dirty(r: dict) -> bool:
    """带 drop/timeout 的轮：这些恰恰是重叠/锁竞争最重的轮，剔除规则必须写明。"""
    c = r["counts"]
    return bool(c.get("drop") or c.get("timeout"))


def median(xs) -> float | None:
    vals = sorted(x for x in xs if x is not None)
    if not vals:
        return None
    n = len(vals)
    return vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2


def slope(ys: list[float]) -> float | None:
    """最小二乘，x = 序号。"""
    n = len(ys)
    if n < 2:
        return None
    xs = list(range(n))
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else None


def overlaps(rs: list[dict], mode: str = "adjacent") -> list[tuple[int, int, float]]:
    """三种配对口径同时可算，避免「换个口径换个结论」。

    - `adjacent`：相邻**有效**轮配对（主口径）。
    - `anypair` ：任一对（证明没有三轮并行；按主口径轮长/间隔量级，结果与 adjacent 同）。
    - `byid`    ：只在 `id` 连续时配对（严格下界；原记「5 轮/111 秒」很可能就是这个口径）。
    """
    out = []
    if mode == "anypair":
        for i, a in enumerate(rs):
            end = a["started"] + timedelta(seconds=a["dur"])
            for b in rs[i + 1:]:
                if b["started"] < end:
                    out.append((a["id"], b["id"], (end - b["started"]).total_seconds()))
                else:
                    break
        return out
    for a, b in zip(rs, rs[1:]):
        if mode == "byid" and b["id"] != a["id"] + 1:
            continue
        end = a["started"] + timedelta(seconds=a["dur"])
        if b["started"] < end:
            out.append((a["id"], b["id"], (end - b["started"]).total_seconds()))
    return out


def peak_concurrency(rs: list[dict]) -> int:
    """某一轮起点上「同时在跑」的最大轮数。"""
    best = 0
    for r in rs:
        end = r["started"] + timedelta(seconds=r["dur"])
        best = max(best, sum(1 for o in rs if o["started"] < end and o["started"] >= r["started"]))
    return best


def banner(title: str) -> None:
    print(f"\n=== {title} ===")
