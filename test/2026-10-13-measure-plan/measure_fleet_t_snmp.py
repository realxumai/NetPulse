"""在册 21 台全部测一轮，把 §2.5 的 `Load` 建在真实数据上而不是外推。

1.2 在 6 台代表设备上定了口径（`measure_t_snmp.py`），这一轮把它铺到全网：
同样的列、同样的轮次组成，但只用 GETBULK 且少测几次——目的是拿到**每台**的
`T_snmp`，好让 `Load = Σ(T_p95,i / P)` 里的每一项都有出处。

## 为什么只用 GETBULK

`measure_t_snmp.py` 里每列「bulk 还是 next 更快」在两次运行之间会翻
（319 的 ARP、362 的 ARP、320 的 LLDP 都是），看的是单包延迟的抖动，
不是方法的稳定差别。**逐列选「本次更快的那个」是不可实现的规则**——
它要求每次运行都两种都试一遍，代价翻倍。

真正的判据是**正确性**而不是速度：GETBULK 走不完（`completed=False`）或读到 0 行，
而 GETNEXT 能走到，才退回 GETNEXT。这条已经落进 `snmp_walk` 的用法。

## 这一轮不做的事

- 不算 P95。样本 `n=3`，§2.5 要的是每台 20 个成功样本。**这里给的是中位数，
  明确不是 P95**，容量表里必须另标。
- 不碰配置备份那一项（`Σ(T_backup,i / 3600)`），一期还没有备份样本。
- 不测 `mac_source = 'cli'` 设备那次 SSH 会话的秒数——那是 `T_round,i`
  的值，与 `T_snmp` 是两回事，§2.5 分开算。

只读。
"""

import asyncio
import json
import math
import pathlib
import statistics
import sys
import time

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-13-measure-plan"
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402
from netpulse.checks import L2MAM_DYN_FDB_PORT  # noqa: E402

L2MAM_FDB = L2MAM_DYN_FDB_PORT
QBRIDGE_FDB = "1.3.6.1.2.1.17.7.1.2.2.1.2"
ARP_MAC = "1.3.6.1.2.1.4.22.1.2"
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"
IF_OPER = "1.3.6.1.2.1.2.2.1.8"
DOT1Q_PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"
HW_L2_PVID = "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.4"
LLDP_REM = "1.0.8802.1.1.2.1.4.1.1"
HW_L2_IFINDEX = "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2"
DOT1D_BASEPORT_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"

REPEATS = 3

# 顺序照采集实际会发的顺序排，便于看累计耗时。
ROUND = [
    ("mac", L2MAM_FDB, "MAC（L2MAM）"),
    ("mac", QBRIDGE_FDB, "MAC（Q-BRIDGE）"),
    ("arp", ARP_MAC, "ARP"),
    ("port", IF_NAME, "接口名"),
    ("port", IF_OPER, "接口状态"),
    ("port", DOT1Q_PVID, "端口 PVID"),
    ("port", HW_L2_PVID, "端口 PVID（私有）"),
    ("lldp", LLDP_REM, "LLDP"),
    ("map", HW_L2_IFINDEX, "端口映射（私有）"),
    ("map", DOT1D_BASEPORT_IFINDEX, "端口映射（兜底）"),
]


def pick(mac_source, label):
    """一轮里真正会读哪些列。"""
    if label.startswith("MAC（"):
        if mac_source == "snmp_l2mam":
            return label == "MAC（L2MAM）"
        if mac_source == "snmp":
            return label == "MAC（Q-BRIDGE）"
        return False                       # cli：MAC 走 SSH
    if label == "端口 PVID（私有）":
        return False                       # 与 dot1qPvid 互为备份，不同时读
    if label == "端口映射（私有）":
        return True                        # 优先私有列
    if label == "端口映射（兜底）":
        return False                       # 只在私有列读不到时才用
    return True


async def round_once(creds, mac_source, method="bulk"):
    """跑完一轮，返回 (耗时秒, 各列行数, 是否有列没走完)。"""
    t0 = time.perf_counter()
    rows_by, incomplete = {}, []
    for purpose, base, label in ROUND:
        if not pick(mac_source, label):
            continue
        try:
            rows, rep = await walk_column(creds, _userdata(creds), base,
                                          method=method, timeout=30)
        except Exception as exc:  # noqa: BLE001
            incomplete.append(f"{label}: {type(exc).__name__}")
            continue
        if not rep["completed"]:
            incomplete.append(f"{label}: {rep['stop_reason']}")
            continue
        rows_by[label] = len(rows)
    return time.perf_counter() - t0, rows_by, incomplete


async def run_one(sid, name, model, mac_source, creds):
    secs, incomplete_all = [], []
    rows_by = {}
    for _ in range(REPEATS):
        sec, rb, inc = await round_once(creds, mac_source)
        if inc:
            incomplete_all.append(inc)
            continue                      # 这一轮作废：残表不能算进 T_snmp
        secs.append(sec)
        rows_by = rb
    return {
        "name": name, "model": model, "mac_source": mac_source,
        "t_snmp_median": round(statistics.median(secs), 2) if secs else None,
        "t_snmp_max": round(max(secs), 2) if secs else None,
        "samples": [round(s, 2) for s in secs],
        "rejected_rounds": incomplete_all,
        "rows": rows_by,
    }


async def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        rows = s.scalars(select(Switch).where(Switch.is_active == 1)
                         .order_by(Switch.id)).all()
        targets = [(int(x.id), x.name, x.model, x.mac_source,
                    _probe_credentials(keys, x)) for x in rows]

    print(f"在册 is_active 设备 {len(targets)} 台，"
          f"每台 {REPEATS} 轮，只用 GETBULK；没走完的轮次作废重测\n")
    print(f"{'id':<6}{'型号':<24}{'路径':<13}{'T_snmp 中位':>12}"
          f"{'最大':>8}{'作废轮':>8}  说明")
    print("-" * 100)

    out = {}
    for sid, name, model, mac_source, creds in targets:
        try:
            r = await run_one(sid, name, model, mac_source, creds)
        except Exception as exc:  # noqa: BLE001
            print(f"{sid:<6} 失败 {type(exc).__name__}: {exc}")
            continue
        out[str(sid)] = r
        med = r["t_snmp_median"]
        med_s = f"{med:.2f}s" if med is not None else "**作废**"
        max_s = f"{r['t_snmp_max']:.2f}" if r["t_snmp_max"] is not None else "-"
        note = "" if med is not None else str(r["rejected_rounds"])[:60]
        print(f"{sid:<6}{(r['model'] or '—')[:23]:<24}{mac_source:<13}"
              f"{med_s:>12}{max_s:>8}{len(r['rejected_rounds']):>8}  {note}")

    # ---- §2.5 的 Load：只用 SNMP 部分，且明确写清这不是 P95 ----
    good = [r["t_snmp_median"] for r in out.values() if r["t_snmp_median"]]
    print(f"\n{'='*100}")
    if not good:
        print("没有一台测出可用值")
        return 1
    print(f"有效样本 {len(good)} / {len(out)} 台"
          f"    最小 {min(good):.2f}s    中位 {statistics.median(good):.2f}s"
          f"    最大 {max(good):.2f}s")
    print("\n按 §2.5 算 Load（**用中位数，不是 P95**；备份项一期无样本，先不加）：")
    print(f"{'台数档':<12}{'P':>6}{'ΣT_snmp':>10}{'Load = ΣT/P':>14}"
          f"{'W_rec':>8}{'S = Load·P/W':>15}{'占用率':>9}")
    for n in (20, 50, 200):
        # 用实测中位数代表一台的耗时，规模化到 n 台
        per = statistics.median(good)
        for p in (60, 90):
            load = n * per / p
            w = max(1, math.ceil(load / 0.7))
            s_val = load * p / w
            occ = s_val / p
            print(f"{n:<12}{p:>6}{n*per:>9.1f}s{load:>13.3f}"
                  f"{w:>8}{s_val:>15.2f}{occ:>8.0%}")

    (HERE / "t_snmp_fleet.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n明细已落 t_snmp_fleet.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
