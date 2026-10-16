"""A4：全网每台 20 个成功样本的 P95 —— §2.5 建议副本数与 §15.2 go/no-go 的输入。

## 为什么与 B1 的口径不同

B1（`test/2026-10-14-dot27-collection/b1_b4_retry.py`）写死了
`L2MAM_FDB_PORTS[1]`（56813 那棵），并且**不 walk Q-BRIDGE**。那对测试机是对的
（它的私有表只在 56813），但它测的是「**已知命中哪棵子树**」的理想值。

真实的周期采集不预先知道这些：§4.3.1 的取数阶梯每轮都要

    ① Q-BRIDGE → ② 私有 2011 → ② 私有 56813 → ③ BRIDGE 兜底 → ④ CLI

**逐级试到有行为止**。而 2026-10-14 的全网实测表明：**① 在 75 台上恒为空表**，
**② 的两棵子树互斥**（53 台在 56813、22 台在 2011，0 台两棵都有行）——
所以对 53 台 56813 设备，每轮必然是「Q-BRIDGE 空 walk + 2011 空 walk + 56813 命中」，
**多两次空 walk 的开销是真实存在的**。B1 的 1.02 秒没有包含它们。

**本脚本按真实阶梯测，并逐列记分项耗时**，于是同一份数据能同时回答：
- 真实 `T_snmp`（含空 walk）是多少，供 §2.5；
- 空 walk 每次花多少，供将来「已知空表就跳过」的优化做收益评估；
- 每台最终命中第几级、哪棵子树，供 §4.3.1 与 `mac_source` 校对。

## 判据（比 B1 细，因为对象从 1 台变成 77 台）

- **必读列**（MAC / ARP / `ifName` / `ifOperStatus` / PVID）`completed=False` → 该轮作废；
- **LLDP 是尽力而为**（§15.5：walk 失败记失败、不占 SSH、不加 `K_i`）→ **失败不作废整轮**，
  单独计数。把它算作作废条件会把「某台没配 LLDP 读视图」误判成「采集失败」；
- **单轮预算 90 秒**（正常 3–10 秒），超了就中断该轮记 `round_timeout`；
  **连续 2 轮超时则放弃该台**并标 `abandoned`——否则一台每列都超时的设备会占满
  一个并发槽 20 轮；
- **行数波动不作废**：FDB / ARP 是动态表，20 轮内行数变化是正常的。B1 在单台上
  看到「每轮一致」，不能推广成判据。只统计每列的**不同取值个数**，稳态列
  （`ifName` / `ifOperStatus` / PVID）若波动则在报告里标出来。

## 调度

并发 3（**不是 4**——并发 4 已实测挤掉过一台并误记成「两棵都无行」，
见 §4.3.3 探针教训第 7 次）。每台**内部串行 20 轮**，跑完这台再换下一台，
从而保证「20 轮一次连续跑完」：六台两轮之间 FDB 行数就全变了
（111: 356→384、320: 305→427），**跨时段拼样本等于混两个总体**。

只读。
"""

import asyncio
import json
import math
import os
import pathlib
import statistics
import sys
import time

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-14-a-class-test-plan"
sys.path.insert(0, str(ROOT / "backend"))

sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402
from netpulse.snmp_walk import DEFAULT_SNMP_TIMEOUT, DEFAULT_SNMP_RETRIES  # noqa: E402
from netpulse.checks import (  # noqa: E402
    BRIDGE_FDB_PORT, IF_LAST_CHANGE, IF_NAME as _IF_NAME, IF_OPER_STATUS as _IF_OPER, L2MAM_FDB_PORTS, QBRIDGE_FDB_PORT,
)

# ---- A4′（= 缺口台账必采 N2）：放宽单包超时的三个环境变量 --------------------
#
# **为什么要放宽再重测**：A4 的 1540 轮里 108 轮（7.0%）作废、而 `timeout` 计数为 0——
# `snmp_timeout` 当时是硬编码 4 秒 / 1 重试，**撞超时的正好是慢轮**，被记成 `error` 砍掉；
# 再叠上「满 20 轮」的选择偏差（慢台更难凑满），A4 只能给出**下界** `Load ≥ 17.962`。
# 放宽后重测才能定 `COLLECT_TIMEOUT_SEC`（§2.4）与建议副本数（§2.5）。
#
# **三个变量都可不设**：不设 = 一个字节都不多改，走 `walk_column` 的默认值，
# 行为与原 A4 完全一致（默认值从 `snmp_walk` 读出来记进产物，不靠记忆）。
#   NETPULSE_A4_SNMP_TIMEOUT  单包超时秒数（原 A4 事实值 4.0）
#   NETPULSE_A4_SNMP_RETRIES  单包重试次数（原 A4 事实值 1）
#   NETPULSE_A4_TAG           产物文件名后缀；**设了才不会覆盖 `a4_fleet_p95.json` 原证据**
SNMP_TIMEOUT = os.environ.get("NETPULSE_A4_SNMP_TIMEOUT", "").strip()
SNMP_RETRIES = os.environ.get("NETPULSE_A4_SNMP_RETRIES", "").strip()
TAG = os.environ.get("NETPULSE_A4_TAG", "").strip()
# 给 walk_column 的附加参数：没设就不传，保持「不改默认」这个性质
WALK_EXTRA: dict = {}
if SNMP_TIMEOUT:
    WALK_EXTRA["snmp_timeout"] = float(SNMP_TIMEOUT)
if SNMP_RETRIES:
    WALK_EXTRA["snmp_retries"] = int(SNMP_RETRIES)

# 轮数可配：**默认仍是 20**，不设就与 10-14 / 10-15 那两轮完全同口径。
# 探针阶段设成 3，先看量级再决定要不要跑满 20（fail-fast）。
REPEATS = int(os.environ.get("NETPULSE_A4_REPEATS", "") or 20)
# ★ 并发可配。**默认仍是 3** —— A4′（10-15）就是 3，而 `Load=19.020`
#   是 §2.5 的拍板依据；改了并发就不再与它可比。
#
#   这里的并发是**跨设备**的：同一时刻在跑的是不同设备，
#   而**每台设备同一时刻只有 1 个请求**（一轮内部的各列是串行发的）。
#   所以提高并发理论上不改变单台 T_snmp —— 但那要实测，不能推。
CONCURRENCY = int(os.environ.get("NETPULSE_A4_CONCURRENCY", "") or 3)
METHOD = "bulk"
ROUND_BUDGET = 90.0          # 单轮秒数上限
ABANDON_AFTER = 2            # 连续超时几轮后放弃该台
WALK_TIMEOUT = 30.0          # 与 B1 一致

ARP = "1.3.6.1.2.1.4.22.1.2"
# 这两列改取产品常量（`checks.py`），值与原先硬写的**核对一致**。
# **换完必须加 assert**：产品常量将来被改动时，这个脚本要立刻跑不起来，
# 而不是拿新 OID 安静地测出另一口径的数 —— 「口径变了但没人发现」比跑不了更糟。
IF_NAME = _IF_NAME
IF_OPER = _IF_OPER
assert IF_NAME == "1.3.6.1.2.1.31.1.1.1.1", f"IF_NAME 与历史口径不一致：{IF_NAME}"
assert IF_OPER == "1.3.6.1.2.1.2.2.1.8", f"IF_OPER 与历史口径不一致：{IF_OPER}"

# ARP / PVID / LLDP **目前没有产品常量**，保持原样。
# 抄一份数字在两处正是「各写一份」的源头，等它们进 `checks.py` 后一并换掉。
PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"
LLDP = "1.0.8802.1.1.2.1.4.1.1.4"

# 阶梯前四级：每轮按顺序试到「行数 > 0」为止（§4.3.1 的推进判据）
TIER_COLUMNS = [
    ("① Q-BRIDGE", QBRIDGE_FDB_PORT, "snmp"),
    ("② 私有 2011", L2MAM_FDB_PORTS[0], "snmp_l2mam"),
    ("② 私有 56813", L2MAM_FDB_PORTS[1], "snmp_l2mam"),
    ("③ BRIDGE 兜底", BRIDGE_FDB_PORT, "snmp"),
]

# 阶梯之后的常规列。required 里任何一列没走完，该轮作废
AFTER_TIER = [
    ("ARP", ARP, True),
    ("接口名 ifName", IF_NAME, True),
    ("接口状态 ifOperStatus", IF_OPER, True),
    ("端口 PVID", PVID, True),
    ("LLDP 邻居", LLDP, False),   # 尽力而为，失败不作废
]

# ★ 接口变化时刻（V7 §4.3 新增列）。**默认不加**，加不加由环境变量决定，
#   这样「加列前后」是同批次可比的两个口径，而不是两次不同日期的测量。
#   放在「接口状态」之后 —— 二者在同一张表同一索引空间（ifEntry 第 8、9 列）；
#   required 与 ifOperStatus 同级：它走不完说明接口表没走完，这一轮整体不可信。
WITH_LAST_CHANGE = (os.environ.get("NETPULSE_A4_IFLASTCHANGE", "") or "").strip() == "1"
if WITH_LAST_CHANGE:
    AFTER_TIER.insert(3, ("接口变化 ifLastChange", IF_LAST_CHANGE, True))

LOG = HERE / f"a4_progress{TAG}.log"
PROGRESS = HERE / f"a4_running{TAG}.json"
# 生效值只认这里读出来的，不靠记忆写进产物
EFFECTIVE_SNMP_TIMEOUT = WALK_EXTRA.get("snmp_timeout", DEFAULT_SNMP_TIMEOUT)
EFFECTIVE_SNMP_RETRIES = WALK_EXTRA.get("snmp_retries", DEFAULT_SNMP_RETRIES)


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


async def walk(creds, base, timeout=WALK_TIMEOUT):
    t0 = time.perf_counter()
    try:
        rows, rep = await walk_column(creds, _userdata(creds), base,
                                      method=METHOD, timeout=timeout, **WALK_EXTRA)
        return {"completed": bool(rep["completed"]),
                "stop_reason": rep["stop_reason"], "error": rep["error"],
                "rows": len(rows),
                "seconds": round(time.perf_counter() - t0, 3)}
    except Exception as exc:  # noqa: BLE001
        return {"completed": False, "stop_reason": "exception", "error": str(exc),
                "rows": 0, "seconds": round(time.perf_counter() - t0, 3)}


async def one_round(creds) -> dict:
    """跑一轮 = 阶梯四级（试到有行）+ 常规五列。返回逐列耗时与成败。"""
    t0 = time.perf_counter()
    cols: dict[str, dict] = {}
    timed_out = False
    tier_taken, tier_mac_source, mac_label = None, None, None

    for label, base, source in TIER_COLUMNS:
        if time.perf_counter() - t0 > ROUND_BUDGET:
            timed_out = True
            break
        r = await walk(creds, base)
        cols[label] = r
        # §4.3.1 推进判据：completed 且 rows > 0 才采纳
        if r["completed"] and r["rows"] > 0:
            tier_taken, tier_mac_source, mac_label = label, source, label
            break

    # 四级都试完仍无行 -> 第④级 CLI（一期采集不做 CLI，只记状态）
    if tier_taken is None and not timed_out:
        tier_taken, tier_mac_source = "④ CLI", "cli"

    for label, base, required in AFTER_TIER:
        if time.perf_counter() - t0 > ROUND_BUDGET:
            timed_out = True
            break
        r = await walk(creds, base)
        cols[label] = r
        if required and not r["completed"]:
            return {"ok": False, "seconds": round(time.perf_counter() - t0, 3),
                    "cols": cols, "tier": tier_taken,
                    "mac_source": tier_mac_source,
                    "reason": f"{label}:{r['stop_reason']}",
                    "timed_out": timed_out}

    if timed_out:
        return {"ok": False, "seconds": round(time.perf_counter() - t0, 3),
                "cols": cols, "tier": tier_taken,
                "mac_source": tier_mac_source,
                "reason": "round_timeout", "timed_out": True}

    return {"ok": True, "seconds": round(time.perf_counter() - t0, 3),
            "cols": cols, "tier": tier_taken, "mac_source": tier_mac_source,
            "mac_label": mac_label, "timed_out": False}


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


async def one_switch(sid: int, creds: dict, meta: dict, sem) -> dict:
    async with sem:
        out = {"id": sid, **meta, "samples": [], "rejected": [],
               "column_seconds": {}, "column_rows": {},
               "lldp_failures": 0, "abandoned": False, "consecutive_timeouts": 0}
        log(f"START [{sid}] {meta['ip_last_octet']:>3} {meta['model'][:22]:<22}"
            f" db_mac_source={meta['db_mac_source']}")

        for i in range(REPEATS):
            r = await one_round(creds)
            if not r["ok"]:
                out["rejected"].append({"round": i + 1, "reason": r["reason"],
                                        "seconds": r["seconds"]})
                if r.get("timed_out"):
                    out["consecutive_timeouts"] += 1
                    if out["consecutive_timeouts"] >= ABANDON_AFTER:
                        out["abandoned"] = True
                        log(f"ABANDON [{sid}] 连续 {out['consecutive_timeouts']} 轮超时")
                        break
                continue
            out["consecutive_timeouts"] = 0
            out["samples"].append(r["seconds"])
            out["tier"] = r["tier"]
            out["mac_source_measured"] = r["mac_source"]
            for label, c in r["cols"].items():
                out["column_seconds"].setdefault(label, []).append(c["seconds"])
                if label == "LLDP 邻居" and not c["completed"]:
                    out["lldp_failures"] += 1
                if c["completed"]:
                    out["column_rows"].setdefault(label, set()).add(c["rows"])

            if (i + 1) % 5 == 0:
                log(f"  PROGRESS [{sid}] {i + 1}/{REPEATS} valid="
                    f"{len(out['samples'])}")

        n = len(out["samples"])
        if n:
            out.update({"valid": n, "median": round(statistics.median(out["samples"]), 3),
                        "p95": round(p95(out["samples"]), 3),
                        "max": round(max(out["samples"]), 3),
                        "min": round(min(out["samples"]), 3),
                        "stdev": round(statistics.stdev(out["samples"]), 3)
                        if n > 1 else 0.0})
        else:
            out["valid"] = 0

        # set -> list，并统计每列的行数波动
        out["column_rows"] = {k: sorted(v) for k, v in out["column_rows"].items()}
        out["rows_variation"] = {k: len(v) for k, v in out["column_rows"].items()}
        # 副产物：库内 mac_source vs 本轮实测阶梯判定（不写库）
        out["mac_source_mismatch"] = (
            out.get("mac_source_measured") not in (None, "cli")
            and out.get("mac_source_measured") != meta["db_mac_source"]
        )

        log(f"DONE   [{sid}] valid={n}/{REPEATS} p95={out.get('p95', '-')}s "
            f"tier={out.get('tier')} measured={out.get('mac_source_measured')} "
            f"abandoned={out['abandoned']}")
        return out


async def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())

    cred_map, meta = {}, {}
    with Session(eng) as s:
        # 不加 `WHERE ... IS TRUE`：达梦方言对该写法报语法分析出错（实测 -2007）
        for sw in s.scalars(select(Switch).order_by(Switch.id)).all():
            if not sw.is_active:
                continue
            cred_map[int(sw.id)] = _probe_credentials(keys, sw)
            meta[int(sw.id)] = {
                "name": sw.name, "model": sw.model,
                "db_mac_source": sw.mac_source,
                "ip_last_octet": str(sw.ip_address).rsplit(".", 1)[-1]}

    ids = sorted(cred_map)
    log(f"A4{'′' if WALK_EXTRA else ''} 开始：{len(ids)} 台 × {REPEATS} 轮 × 阶梯口径，"
        f"并发 {CONCURRENCY}"
        + (f"，TAG={TAG}" if TAG else "，TAG=（空=原产物名）"))
    log(f"单包 snmp_timeout={EFFECTIVE_SNMP_TIMEOUT}s snmp_retries={EFFECTIVE_SNMP_RETRIES}"
        + ("（A4′ 放宽，原 A4 事实值 4.0/1）" if WALK_EXTRA else "（walk_column 默认=原 A4）"))
    log(f"单轮预算 {ROUND_BUDGET}s，连续 {ABANDON_AFTER} 轮超时放弃该台")

    sem = asyncio.Semaphore(CONCURRENCY)
    t0 = time.perf_counter()
    tasks = [one_switch(sid, cred_map[sid], meta[sid], sem) for sid in ids]
    results = await asyncio.gather(*tasks)
    wall = time.perf_counter() - t0

    by_id = {r["id"]: r for r in results}

    # ---- 汇总 ----
    reached = [r for r in results if r["valid"] > 0]
    zero = [r for r in results if r["valid"] == 0]
    print("\n" + "=" * 88)
    print(f"A4 完成：墙钟 {wall / 60:.1f} 分钟，有效样本的设备 {len(reached)} / {len(results)}")
    print("=" * 88)

    print(f"\n{'id':<7}{'末段':<6}{'型号':<24}{'n':>3}{'中位':>7}{'P95':>7}"
          f"{'最大':>7}{'阶梯':<14}{'实测来源':<14}{'库内'}")
    print("-" * 108)
    for r in sorted(results, key=lambda x: -(x.get("p95") or 0)):
        if r["valid"] == 0:
            print(f"{r['id']:<7}{r['ip_last_octet']:<6}{r['model'][:22]:<24}"
                  f"{'0':>3}{'-':>7}{'-':>7}{'-':>7}"
                  f"{str(r.get('tier', '-')):<14}{str(r.get('mac_source_measured', '-')):<14}"
                  f"{r['db_mac_source']}")
            continue
        print(f"{r['id']:<7}{r['ip_last_octet']:<6}{r['model'][:22]:<24}"
              f"{r['valid']:>3}{r['median']:>7.2f}{r['p95']:>7.2f}{r['max']:>7.2f}"
              f"{str(r.get('tier', '-')):<14}{str(r.get('mac_source_measured', '-')):<14}"
              f"{r['db_mac_source']}")

    # 全网 P95 分布（§2.5 用）
    p95s = [r["p95"] for r in reached]
    if p95s:
        print(f"\n全网逐台 P95 的分布（n={len(p95s)} 台）：")
        print(f"  最小 {min(p95s):.2f}s   中位 {statistics.median(p95s):.2f}s   "
              f"最大 {max(p95s):.2f}s")
        print(f"  全网最大单台 P95 = {max(p95s):.2f}s（§2.5 取保守值时看这个）")

    # 逐列分项：空 walk 到底花多少
    print("\n逐列分项耗时（各台 20 轮的列均值，再对全网取中位）：")
    col_means: dict[str, list[float]] = {}
    for r in reached:
        for col, secs in r["column_seconds"].items():
            if secs:
                col_means.setdefault(col, []).append(statistics.fmean(secs))
    for col, means in sorted(col_means.items(), key=lambda x: -statistics.median(x[1])):
        print(f"  {col:<18} 中位 {statistics.median(means):6.3f}s   "
              f"最大 {max(means):6.3f}s   （{len(means)} 台）")

    # 阶梯命中分布
    tiers: dict[str, int] = {}
    sources: dict[str, int] = {}
    for r in reached:
        tiers[r.get("tier", "?")] = tiers.get(r.get("tier", "?"), 0) + 1
        sources[r.get("mac_source_measured", "?")] = \
            sources.get(r.get("mac_source_measured", "?"), 0) + 1
    print(f"\n阶梯命中：{tiers}")
    print(f"实测 mac_source：{sources}")

    mismatch = [r for r in reached if r.get("mac_source_mismatch")]
    print(f"\n库内 mac_source 与实测不符的：{len(mismatch)} 台 "
          f"{[r['id'] for r in mismatch]}（副产物，不写库，交产品侧批量重探刷新）")

    lldp_fail = [r for r in reached if r["lldp_failures"]]
    print(f"LLDP 通道有失败轮次的：{len(lldp_fail)} 台 "
          f"{[(r['id'], r['lldp_failures']) for r in lldp_fail]}（不作废整轮，§15.5）")

    unstable = [(r["id"], col, n) for r in reached
                for col, n in r["rows_variation"].items()
                if n > 1 and col in ("接口名 ifName", "接口状态 ifOperStatus", "端口 PVID")]
    print(f"稳态列行数有波动的：{unstable or '无'}")

    # set -> 可序列化
    out = {
        "repeats": REPEATS, "concurrency": CONCURRENCY, "method": METHOD,
        "round_budget": ROUND_BUDGET, "abandon_after": ABANDON_AFTER,
        "wall_seconds": round(wall, 1),
        # A4′ 参数留痕：产物自证是哪一档跑出来的，不靠文件名外的口头说明
        "tag": TAG,
        "snmp_timeout": EFFECTIVE_SNMP_TIMEOUT,
        "snmp_retries": EFFECTIVE_SNMP_RETRIES,
        "walk_extra": WALK_EXTRA,
        "tier_columns": [(l, b, s) for l, b, s in TIER_COLUMNS],
        "after_tier": [(l, b, rq) for l, b, rq in AFTER_TIER],
        # ★ 口径自证：这一份有没有 ifLastChange、轮数多少。
        # **写进产物而不是靠文件名或口头说明** —— 10-16 吃过一次
        # 「文件在但内容过期」的亏（perf_per_device 只存了被取代的旧口径）。
        "with_if_last_change": WITH_LAST_CHANGE,
        "repeats": REPEATS,
        "switches": [r for r in results],
        "fleet": {
            "total": len(results),
            "with_valid_samples": len(reached),
            "zero_valid": [r["id"] for r in zero],
            "p95_min": min(p95s) if p95s else None,
            "p95_median": statistics.median(p95s) if p95s else None,
            "p95_max": max(p95s) if p95s else None,
            "tier_hits": tiers, "mac_source_measured": sources,
            "mac_source_mismatch": [r["id"] for r in mismatch],
            "lldp_failures": {r["id"]: r["lldp_failures"] for r in lldp_fail},
        },
        "column_seconds_fleet_median": {
            c: round(statistics.median(m), 3) for c, m in col_means.items()},
    }
    (HERE / f"a4_fleet_p95{TAG}.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1, default=list),
        encoding="utf-8")
    PROGRESS.write_text(json.dumps(
        {"done": True, "wall_seconds": round(wall, 1),
         "with_valid_samples": len(reached)}, ensure_ascii=False),
        encoding="utf-8")
    log(f"明细已落 {HERE.name}/a4_fleet_p95{TAG}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
