"""A4（原版）与 A4′（snmp_timeout=8 / retries=1）的对照分析。

回写 V7 §2.4 / §2.5 / §4.3.3 / §15.2 用的每个数字都从这里出，不凭印象。
Load/W_rec/S 口径与 A4 相同：
    Load = ΣT_p95 / P
    W_rec = ceil(Load / 0.7)
    S = ΣT_p95 / W_rec
    占用率 = S / P
"""
import json
import math
import statistics
from pathlib import Path

HERE = Path(__file__).parent


def load(name: str) -> dict:
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def analyze(d: dict, label: str) -> dict:
    devs = d["switches"]
    with_p95 = [r for r in devs if r.get("p95") is not None]
    zero = [r for r in devs if r.get("p95") is None]
    full20 = [r for r in with_p95 if r.get("valid", 0) >= 20]
    sum_all = sum(r["p95"] for r in with_p95)
    sum_full = sum(r["p95"] for r in full20)
    reasons: dict[str, int] = {}
    total_rej = 0
    total_rounds = 0
    for r in devs:
        total_rounds += r.get("repeats", 20)
        for rej in r.get("rejected", []):
            total_rej += 1
            key = rej.get("reason", "?")
            reasons[key] = reasons.get(key, 0) + 1
    p95s = [r["p95"] for r in with_p95]
    over30 = [(r["id"], r["p95"]) for r in with_p95 if r["p95"] > 30]
    out = {
        "label": label,
        "tag": d.get("tag", ""),
        "timeout": d.get("snmp_timeout"), "retries": d.get("snmp_retries"),
        "wall_seconds": d.get("wall_seconds"),
        "devices": len(devs),
        "with_p95": len(with_p95), "zero_valid": len(zero),
        "full20": len(full20),
        "sum_all": round(sum_all, 1), "sum_full20": round(sum_full, 1),
        "p95_median": round(statistics.median(p95s), 2),
        "p95_min": round(min(p95s), 2), "p95_max": round(max(p95s), 2),
        "over30": sorted(over30, key=lambda x: -x[1]),
        "abandoned": [r["id"] for r in devs if r.get("abandoned")],
        "rounds": total_rounds, "rejected_total": total_rej,
        "reject_rate": round(total_rej / total_rounds * 100, 1),
        "reasons": dict(sorted(reasons.items(), key=lambda x: -x[1])),
        "tier_hits": d["fleet"].get("tier_hits"),
        "mac_source": d["fleet"].get("mac_source_measured"),
        "load_table": [],
    }
    for P in (60, 90, 180):
        load = sum_all / P
        w = math.ceil(load / 0.7)
        s = sum_all / w
        out["load_table"].append(
            f"P={P:<5} Load={load:6.3f}  W_rec={w:<3} S={s:5.1f}s  "
            f"占用率={s / P * 100:.0f}%")
    return out


def _main() -> None:
    old = analyze(load("a4_fleet_p95.json"), "A4 原版(4s/1)")
    new = analyze(load("a4_fleet_p95_t8r1.json"), "A4′(8s/1)")

    for st in (old, new):
        print(f"\n=== {st['label']} ===")
        print(f"  timeout={st['timeout']} retries={st['retries']} "
              f"wall={st['wall_seconds']}s")
        print(f"  台数 {st['devices']} 有样本 {st['with_p95']} 零有效 {st['zero_valid']}"
              f" 满20轮 {st['full20']}")
        print(f"  ΣT_p95(全)={st['sum_all']}s  ΣT_p95(满轮)={st['sum_full20']}s")
        print(f"  P95 中位 {st['p95_median']}s  区间 {st['p95_min']}–{st['p95_max']}s")
        print(f"  P95>30s: {len(st['over30'])} 台 {st['over30']}")
        print(f"  作废轮 {st['rejected_total']}/{st['rounds']} "
              f"({st['reject_rate']}%) 原因 {st['reasons']}")
        print(f"  abandoned: {st['abandoned'] or '无'}")
        print(f"  阶梯命中: {st['tier_hits']}  mac_source: {st['mac_source']}")
        for line in st["load_table"]:
            print(f"  {line}")

    # 逐台对照：只列有变化的
    om = {r["id"]: r for r in load("a4_fleet_p95.json")["switches"]}
    nm = {r["id"]: r for r in load("a4_fleet_p95_t8r1.json")["switches"]}
    print("\n=== 逐台对照（只列变化项）===")
    print(f"{'id':>5} {'p95_old':>8} {'p95_new':>8} {'valid_old':>9} "
          f"{'valid_new':>9} {'实测来源(old→new)':<28}")
    n_more_valid = 0
    n_up = n_down = n_same = 0
    for sid in sorted(om, key=lambda x: -((nm.get(x, {}).get('p95')) or 0)):
        o, n = om.get(sid, {}), nm.get(sid, {})
        po, pn = o.get("p95"), n.get("p95")
        vo, vn = o.get("valid", 0), n.get("valid", 0)
        if vn > vo:
            n_more_valid += 1
        if po is None and pn is not None:
            print(f"{sid:>5} {'-':>8} {pn:>8.3f} {vo:>9} {vn:>9}   "
                  f"新出样本(A4 零有效)")
        elif po is not None and pn is not None:
            if pn > po + 0.5:
                n_up += 1
            elif pn < po - 0.5:
                n_down += 1
            else:
                n_same += 1
            if po != pn or vo != vn:
                print(f"{sid:>5} {po:>8.3f} {pn:>8.3f} {vo:>9} {vn:>9}   "
                      f"{o.get('mac_source_measured')}→"
                      f"{n.get('mac_source_measured')}")
    print(f"\n有效轮增加的台数：{n_more_valid}")
    print(f"P95 迁移（阈值 ±0.5s）：升 {n_up} / 降 {n_down} / 持平 {n_same}")

    # 库内 mac_source mismatch 对照（A4 与 A4′）
    for d, label in ((load("a4_fleet_p95.json"), "A4"),
                     (load("a4_fleet_p95_t8r1.json"), "A4′")):
        mism = d["fleet"].get("mac_source_mismatch", [])
        print(f"\n{label} 库内与实测 mac_source 不符：{len(mism)} 台 {mism}")

    # ③ BRIDGE 兜底列出现台数（最后一轮判③ vs 该列有数据的台数）
    for d, label in ((load("a4_fleet_p95.json"), "A4"),
                     (load("a4_fleet_p95_t8r1.json"), "A4′")):
        col3 = [r["id"] for r in d["switches"]
                if r.get("column_seconds", {}).get("③ BRIDGE 兜底")]
        print(f"{label} 走到过③列的台数：{len(col3)} 台 {col3}")

    # 满轮口径占比与零有效设备
    for st, d in ((old, load("a4_fleet_p95.json")),
                  (new, load("a4_fleet_p95_t8r1.json"))):
        ratio = st["sum_full20"] / st["sum_all"] * 100
        print(f"{st['label']} 满轮Σ占全量Σ：{ratio:.1f}%   "
              f"零有效设备：{d['fleet'].get('zero_valid')}")


def main() -> None:
    """完整报告同时落盘 compare_report_t8r1.txt（UTF-8/LF），控制台只打印。"""
    import io
    import sys
    buf = io.StringIO()
    saved = sys.stdout
    sys.stdout = buf
    try:
        _main()
    finally:
        sys.stdout = saved
    text = buf.getvalue()
    print(text)
    (HERE / "compare_report_t8r1.txt").write_bytes(text.encode("utf-8"))
    print("报告已落 compare_report_t8r1.txt（UTF-8/LF）")


if __name__ == "__main__":
    main()
