#!/usr/bin/env python3
"""只读：三个区间的**原始值**与**过滤后值**一起出，并逐轮打出被剔原因。

原 NOTES 写「每台中位 46.86~100.66、并发 14.1~15.8、轮长 216~490」，没写过滤规则；
原始值分别是 0.998~100.663 / 12.94~15.84 / 216.1~517.9，被剔掉的恰恰是重叠/锁竞争
最重的那几个轮。区间必须成对给，否则读者会以为原始数据就这么窄。

用法：
  ./backend/.venv/bin/python ranges.py --cutoff "2026-11-02 08:42:56.574558"
"""

import sys

from rounds_lib import (banner, concurrency, effective, is_dirty, median, parse_cutoff,
                        per_median, windows)


def show(label: str, rounds) -> None:
    banner(label)
    print(f"窗口 {windows(rounds)}  n={len(rounds)}")

    def rng(vals):
        vals = [v for v in vals if v is not None]
        return f"{min(vals):.3f}~{max(vals):.3f}" if vals else "空"

    print(f"  原始      轮长 {rng([r['dur'] for r in rounds])}s   "
          f"每台中位 {rng([per_median(r) for r in rounds])}s   "
          f"并发 {rng([concurrency(r) for r in rounds])}")
    clean = [r for r in rounds if not is_dirty(r)]
    print(f"  剔 drop/timeout（剩 {len(clean)}）"
          f"轮长 {rng([r['dur'] for r in clean])}s   "
          f"每台中位 {rng([per_median(r) for r in clean])}s   "
          f"并发 {rng([concurrency(r) for r in clean])}")
    ok = [r for r in rounds if r["counts"] == {"success": 77}]
    print(f"  只留全成功（剩 {len(ok)}）"
          f"轮长 {rng([r['dur'] for r in ok])}s   "
          f"每台中位 {rng([per_median(r) for r in ok])}s   "
          f"并发 {rng([concurrency(r) for r in ok])}")

    banner("  被剔掉的轮与其 counts（过滤规则不是凭感觉）")
    for r in sorted(rounds, key=lambda x: per_median(x) or 0)[:8]:
        print(f"    id={r['id']} 每台中位={per_median(r):7.3f}s 并发={concurrency(r):5.2f} "
              f"轮长={r['dur']:6.1f}s counts={r['counts']}")
    print(f"  轮长中位 {median([r['dur'] for r in rounds]):.1f}s")
    print("  注：并发 = 每台合计 ÷ 轮长，**结构上就≈W=19**，"
          "它不能区分「每台本身慢」与「重叠把它拖慢」，不能单独当「池子没卡」的证据。")


if __name__ == "__main__":
    from rounds_lib import CST_OFFSET
    cut = parse_cutoff(sys.argv, default="2026-11-02 08:42:56.574558")
    show(f"截点 UTC {cut} = CST {cut + CST_OFFSET}", effective(cut, tail=40))
    latest = effective()[-40:]
    show("全表最新 40 个有效轮", latest)
