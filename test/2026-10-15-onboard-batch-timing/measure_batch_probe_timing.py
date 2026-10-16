"""N4（台账 E3，V7 §18）：批量登记的**分段耗时**实测 —— 只读、不落库。

## 为什么必须实测

§18 里「128 上限与分段口径」是**推算**：按每个不通地址都要等满 SNMP 超时算出
「4.3 分钟/批」。那句话的算式是 `128 × 8 ÷ 4`，用的还是**旧的 8 秒单台预算**——
`mac_probe.BATCH_PROBE_BUDGET` 现在是 **60.0**，最坏口径已经变成 `128 × 60 ÷ 4 = 32 分钟`，
而前端又按 `BATCH_CHUNK = min(128, 45×4÷60) = 3` 个/段把请求切开，每段最坏 45 秒。
**推算里三个数没有一个是量过的**，E3 要的正是「一个 /24 切成几段、每段多久」。

历史教训照 `backend/tests/test_rules.py` 的口径记着：① 按「单台 4 秒」估过；
② 拿 `192.0.2.x` 测出 1.3 秒——那是无路由地址秒回 ICMP。**两次都是基准样本选错**。
所以这次的样本是**真实管理网段**（绝大多数地址确实空着），且**带 SSH 档案**——
`_probe_async_fast` 的第 3 级只在有 SSH 凭证时才进（没有就省掉 15 秒连接超时），
带档案才是运维实际登记时的**最坏情形**。

## 与真路径的差异，只有一处

照抄 `services.batch_register_switches` 的三件事：`expand_ip_range` 展开、
`_switch_probe_credentials(keys, address, profile, ssh_profile)` 现解凭证、
`ThreadPoolExecutor(max_workers=BATCH_PROBE_WORKERS)` 并发跑 `probe_fast`。

**唯一的差异：不调 `_batch_result`（不写库），逐台把耗时记下来。**
并发度、探针、凭证、顺序都与产品一致，量出来的就是界面上那次请求的真实时间结构。
差异点写在这里，不写在事后说明里——**测量工具与被测对象的差别必须自己交代**。

纯只读：`probe_fast` 只做 SNMP GET / `display mac-address`，不 SET、不 save、
不调 Netmiko `save_config()`；库只读 `credential_profiles` 与 `switches` 的档案 id。

## 用法

```powershell
# 试跑一小段（先知道单台真实耗时，再决定整段怎么跑）
backend\\.venv\\Scripts\\python.exe -X utf8 ...\\measure_batch_probe_timing.py --ranges 192.127.241.249-192.127.241.254
# 全 /24（两段，每段 ≤ SCAN_LIMIT=128，与前端的拆分同形）
backend\\.venv\\Scripts\\python.exe -X utf8 ...\\measure_batch_probe_timing.py
```

产物 `batch_probe_timing.json`（逐台耗时 + 汇总 + 分段模拟），只增不覆盖：文件名带时间戳。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

# 现场管理网段。**敏感信息在 NOTES 里用占位符**，这里必须是真值否则量不出东西。
DEFAULT_RANGES = ["192.127.241.1-192.127.241.128",
                  "192.127.241.129-192.127.241.254"]


def frontend_constants() -> dict:
    """从 `app.js` 正则读前端常量，**读不到就退出**，不静默降级成默认值。

    与 `test_rules.test_batch_chunking_keeps_each_request_inside_gateway_timeout`
    同一套正则：常量改名时两边一起失败，而不是测量继续跑、结论却对着旧分段。
    """
    source = (ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
    out: dict[str, int | float] = {}
    for name, pattern in (
        ("BATCH_LIMIT", r"const BATCH_LIMIT = (\d+);"),
        ("BATCH_SECONDS", r"const BATCH_SECONDS = (\d+);"),
        ("BATCH_WORKERS", r"const BATCH_WORKERS = (\d+);"),
        ("BATCH_PER_ADDRESS", r"const BATCH_PER_ADDRESS = ([\d.]+);"),
    ):
        found = re.search(pattern, source)
        if not found:
            print(f"★ app.js 里找不到 {name} —— 常量改名了，测量口径失效，停止")
            raise SystemExit(2)
        out[name] = float(found.group(1)) if "." in found.group(1) else int(found.group(1))
    chunk = re.search(
        r"const BATCH_CHUNK = Math\.min\([^;]*BATCH_SECONDS[^;]*BATCH_PER_ADDRESS[^;]*\);",
        source, re.S)
    if not chunk:
        print("★ 找不到 BATCH_CHUNK 的按预算切分式 —— 前端分段口径变了，停止")
        raise SystemExit(2)
    # 与 app.js 同式：min(BATCH_LIMIT, max(1, BATCH_SECONDS × BATCH_WORKERS ÷ BATCH_PER_ADDRESS))
    out["BATCH_CHUNK"] = min(out["BATCH_LIMIT"],
                             max(1, int(out["BATCH_SECONDS"] * out["BATCH_WORKERS"]
                                        / out["BATCH_PER_ADDRESS"])))
    return out


def load_profiles():
    """批量登记时界面上选的那两个档案 —— 取全网 `switches` 上**出现最多**的 id。

    不硬编码：档案被改绑后测量还对着真配置。返回 ORM 对象（`_switch_probe_credentials`
    要的是档案行，不是 id）。
    """
    from netpulse.crypto import load_keys
    from netpulse.db import make_engine
    from netpulse.dm_dialect import DMDialect  # noqa: F401  注册达梦方言，漏了报
    # `Can't load plugin: sqlalchemy.dialects:dm.dmPython`（10-15 实测踩到）
    from netpulse.models import CredentialProfile, Switch
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(engine) as session:
        rows = list(session.scalars(select(Switch)))
        snmp_ids = [r.snmp_profile_id for r in rows if r.snmp_profile_id]
        ssh_ids = [r.ssh_profile_id for r in rows if r.ssh_profile_id]
        if not snmp_ids:
            print("★ 库里没有任何 SNMP 档案引用，无法测")
            raise SystemExit(3)
        snmp_id = Counter(snmp_ids).most_common(1)[0][0]
        ssh_id = Counter(ssh_ids).most_common(1)[0][0] if ssh_ids else None
        profiles = {int(p.id): p for p in session.scalars(select(CredentialProfile))}
        # Session 关掉前把 ORM 行取出来（档案行是普通对象，脱离 session 也能读字段）
        return keys, profiles[snmp_id], (profiles[ssh_id] if ssh_id else None), snmp_id, ssh_id


def run_batch(keys, profile, ssh_profile, addresses: list[str], workers: int) -> dict:
    """一个批次 = 前端的一次 HTTP 请求。并发结构照抄 `batch_register_switches`。"""
    from netpulse.services import _switch_probe_credentials
    from netpulse.mac_probe import probe_fast

    def probe_one(address: str) -> dict:
        credentials = _switch_probe_credentials(keys, address, profile, ssh_profile)
        t0 = time.perf_counter()
        try:
            result = probe_fast(credentials)          # 默认 budget = BATCH_PROBE_BUDGET
            return {"address": address,
                    "seconds": round(time.perf_counter() - t0, 3),
                    "mac_source": result.get("mac_source"),
                    "sys_name": result.get("sys_name"),
                    "error": None}
        except Exception as exc:                       # 单台失败不影响其余（与真路径同）
            return {"address": address,
                    "seconds": round(time.perf_counter() - t0, 3),
                    "mac_source": None,
                    "sys_name": None,
                    "error": f"{type(exc).__name__}: {str(exc)[:160]}"}

    started = datetime.now().isoformat(timespec="seconds")
    t0 = time.perf_counter()
    # **顺序 = 地址顺序**（与真路径 pool.map 同形），结果按 IP 排，可对着网段逐行看
    with ThreadPoolExecutor(max_workers=workers) as pool:
        records = list(pool.map(probe_one, addresses))
    wall = time.perf_counter() - t0
    return {"started_at": started, "finished_at": datetime.now().isoformat(timespec="seconds"),
            "addresses": len(addresses), "wall_seconds": round(wall, 2),
            "workers": workers, "records": records}


def stats(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "median": round(ordered[len(ordered) // 2], 3),
        "p95": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))], 3),
        "max": round(ordered[-1], 3),
        "sum": round(sum(ordered), 2),
    }


def simulate_segments(records: list[dict], chunk: int, workers: int) -> dict:
    """按前端口径模拟分段：**段内地址并行**（chunk ≤ workers 时段墙钟 = 段内最慢那台）。

    真实测量里整批是一次 `pool.map`（4 个工人贯穿全批），比前端口径**更快**——
    前端每段重新起一个请求。所以两个数都要给：实测墙钟、模拟的前端口径。
    """
    segments: list[dict] = []
    for i in range(0, len(records), chunk):
        seg = records[i:i + chunk]
        if len(seg) <= workers:
            seg_wall = max(r["seconds"] for r in seg)          # 全在并行
        else:                                                  # chunk > workers 才会排队
            ordered = sorted(r["seconds"], reverse=True)
            lanes = [0.0] * workers
            for sec in ordered:
                lane = lanes.index(min(lanes))
                lanes[lane] += sec
            seg_wall = max(lanes)
        segments.append({"index": len(segments) + 1,
                         "addresses": [r["address"] for r in seg],
                         "wall_seconds": round(seg_wall, 3)})
    total = round(sum(s["wall_seconds"] for s in segments), 3)
    return {"chunk": chunk, "segments": len(segments),
            "segment_wall": stats([s["wall_seconds"] for s in segments]),
            "total_seconds": total, "detail": segments}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ranges", nargs="*", default=DEFAULT_RANGES,
                        help="IP 范围，每段不得超过后端 SCAN_LIMIT")
    parser.add_argument("--no-ssh", action="store_true",
                        help="不挂 SSH 档案（对照组）：_probe_async_fast 的第 3 级会直接跳过，"
                             "用于量化「带不带 SSH 档案对不通地址耗时」的差")
    args = parser.parse_args()

    from netpulse.iprange import SCAN_LIMIT, expand_ip_range
    from netpulse.checks import MAC_SOURCES_VIA_SNMP
    from netpulse.services import BATCH_PROBE_WORKERS
    from netpulse.mac_probe import BATCH_PROBE_BUDGET

    fe = frontend_constants()
    print(f"前端常量：BATCH_LIMIT={fe['BATCH_LIMIT']} BATCH_SECONDS={fe['BATCH_SECONDS']} "
          f"BATCH_WORKERS={fe['BATCH_WORKERS']} BATCH_PER_ADDRESS={fe['BATCH_PER_ADDRESS']} "
          f"→ BATCH_CHUNK={fe['BATCH_CHUNK']} 个/段")
    print(f"后端：SCAN_LIMIT={SCAN_LIMIT} BATCH_PROBE_WORKERS={BATCH_PROBE_WORKERS} "
          f"BATCH_PROBE_BUDGET={BATCH_PROBE_BUDGET}s")
    if fe["BATCH_LIMIT"] != SCAN_LIMIT:
        print("★ 前后端上限不一致 —— 结论不要外推，先看 test_rules")
        return 2

    keys, profile, ssh_profile, snmp_id, ssh_id = load_profiles()
    if args.no_ssh:
        ssh_profile = None
    print(f"档案：snmp_profile_id={snmp_id} kind={profile.kind} "
          f"ssh_profile_id={ssh_id}"
          + (f"（kind={ssh_profile.kind}，**带 SSH** = 最坏情形）" if ssh_profile
             else "（**对照组：不挂 SSH 档案**，第 3 级不进）"))

    batches = []
    for rng in args.ranges:
        addresses = expand_ip_range(rng)         # 超限在这里整单拒绝（ApiError），与真路径同
        print(f"\n→ 批次 {rng}：{len(addresses)} 个地址，"
              f"并发 {BATCH_PROBE_WORKERS} …")
        batch = run_batch(keys, profile, ssh_profile, addresses, BATCH_PROBE_WORKERS)
        records = batch["records"]
        reachable = [r for r in records if r["mac_source"] in MAC_SOURCES_VIA_SNMP]
        cli = [r for r in records if r["mac_source"] == "cli"]
        dead = [r for r in records if r["mac_source"] in (None, "unknown")]
        errors = [r for r in records if r["error"]]
        batch["tally"] = {"reachable_snmp": len(reachable), "reachable_cli": len(cli),
                          "unreachable": len(dead), "errors": len(errors)}
        batch["seconds_dead"] = stats([r["seconds"] for r in dead])
        batch["seconds_alive"] = stats([r["seconds"] for r in records
                                        if r["mac_source"] not in (None, "unknown")])
        batch["segments"] = simulate_segments(records, int(fe["BATCH_CHUNK"]),
                                              int(fe["BATCH_WORKERS"]))
        batches.append(batch)
        print(f"   实测墙钟 {batch['wall_seconds']}s；"
              f"可达 {batch['tally']['reachable_snmp']} + CLI {batch['tally']['reachable_cli']} / "
              f"不通 {batch['tally']['unreachable']} / 报错 {batch['tally']['errors']}")
        print(f"   不通地址单台耗时 {batch['seconds_dead']}；可达地址 {batch['seconds_alive']}")
        seg = batch["segments"]
        print(f"   前端口径分段：{seg['chunk']} 个/段 × {seg['segments']} 段 = "
              f"{seg['total_seconds']}s，段墙钟 {seg['segment_wall']}")

    # 全网段（/24 = 两批串行，前端本来就是一个接一个请求）
    all_records = [r for b in batches for r in b["records"]]
    worst = max(r["seconds"] for r in all_records)
    sim_all = simulate_segments(all_records, int(fe["BATCH_CHUNK"]), int(fe["BATCH_WORKERS"]))
    deadline_ok = worst <= BATCH_PROBE_BUDGET
    seg_ok = sim_all["segment_wall"]["max"] <= float(fe["BATCH_SECONDS"])

    summary = {
        "measured_at": datetime.now().isoformat(timespec="seconds"),
        "network": args.ranges,
        "frontend_constants": fe,
        "backend": {"SCAN_LIMIT": SCAN_LIMIT,
                    "BATCH_PROBE_WORKERS": BATCH_PROBE_WORKERS,
                    "BATCH_PROBE_BUDGET": BATCH_PROBE_BUDGET},
        "profiles": {"snmp_profile_id": snmp_id, "ssh_profile_id": ssh_id,
                     "ssh_attached": ssh_profile is not None},
        "batches": batches,
        "totals": {
            "addresses": len(all_records),
            "wall_seconds_sum": round(sum(b["wall_seconds"] for b in batches), 2),
            "seconds_all": stats([r["seconds"] for r in all_records]),
            "max_address_seconds": round(worst, 3),
            "max_within_budget_60s": deadline_ok,
            "segment_simulated": sim_all,
            "every_segment_within_BATCH_SECONDS": seg_ok,
        },
        "notes": [
            "与 services.batch_register_switches 的唯一差异：不调 _batch_result（不写库）。",
            "整批实测墙钟（4 个工人贯穿全批）比前端口径快；前端口径看 segment_simulated。",
            "真路径会先把已登记地址挑出去（不浪费一次探测）；本测量按全新网段全测。",
        ],
    }
    out = HERE / f"batch_probe_timing-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                   encoding="utf-8", newline="\n")

    print("\n=== 汇总 ===")
    print(f"  地址总数 {len(all_records)}；两批实测墙钟合计 "
          f"{summary['totals']['wall_seconds_sum']}s；全段单台 {summary['totals']['seconds_all']}")
    print(f"  ★ 单台最大 {worst}s vs BATCH_PROBE_BUDGET={BATCH_PROBE_BUDGET}s → "
          f"{'盖得住' if deadline_ok else '★盖不住，预算要重估'}")
    seg = summary["totals"]["segment_simulated"]
    print(f"  ★ 前端口径：{seg['chunk']} 个/段 × {seg['segments']} 段 = {seg['total_seconds']}s；"
          f"段墙钟 {seg['segment_wall']} vs BATCH_SECONDS={fe['BATCH_SECONDS']}s → "
          f"{'每段都在预算内' if seg_ok else '★有段超预算，切分口径要改'}")
    print(f"  → {out.name}")
    return 0 if (deadline_ok and seg_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
