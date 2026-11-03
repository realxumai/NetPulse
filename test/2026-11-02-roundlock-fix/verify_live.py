#!/usr/bin/env python3
"""**只读**的落地验收：轮次锁修复上线后，重叠是否真的归零、租约是否真的被续住。

跑法（重启服务之后，参数用 UTC naive；库里是 UTC、界面与日志是 CST，差 8 小时，
所以下面一律**双标**）：

  ./backend/.venv/bin/python test/2026-11-02-roundlock-fix/verify_live.py \
      --since "2026-11-02 13:00:00" --watch 90

判据（与 `PLAN.md` 第五节同一条）：

| # | 判据 | 取值 |
|---|---|---|
| **A** | `--since` 之后**重叠 0 次**（三种配对口径都出） | 主口径 adjacent |
| **B** | 轮中 `netpulse:collect:round` 的 TTL **不跌破 `租约 − 2×续租间隔`** | 需要 `--watch` |
| **C** | **反向用例**：把租约压回 300 秒（改回旧写法或 `cap_sec=300`）后 A/B 必须变红 | 由人执行，脚本给提示 |
| **D** | 本轮的 `round_lock_renew_failed` / `round_lock_degraded` / `enforce_held_round_lock` 计数 | 只读列出 |

退出码 0 = A 通过（B 给了 `--watch` 时一并判），1 = 不通过。
**全部只读**：只 `SELECT`、只 `TTL`，不写业务库、不下发命令、不碰锁的值。
"""

import sys
from datetime import datetime, timedelta
from pathlib import Path

# 复用诊断目录那份统一口径，**不另写一份查询**（口径分叉是上一轮审计刚踩过的问题）。
DIAG = Path(__file__).resolve().parent.parent / "2026-11-02-collect-stall-diagnosis"
sys.path.insert(0, str(DIAG))

from rounds_lib import CST_OFFSET, effective, overlaps, peak_concurrency  # noqa: E402

ROUND_KEY = "netpulse:collect:round"


def parse_utc(argv, name):
    for i, item in enumerate(argv):
        if item == name and i + 1 < len(argv):
            val = argv[i + 1]
            for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                try:
                    return datetime.strptime(val, fmt)
                except ValueError:
                    continue
            raise SystemExit(f"{name} 解析失败: {val!r}（要 UTC naive）")
    return None


def parse_int(argv, name, default=None):
    for i, item in enumerate(argv):
        if item == name and i + 1 < len(argv):
            return int(argv[i + 1])
    return default


def main(argv):
    since = parse_utc(argv, "--since")
    watch = parse_int(argv, "--watch", 0)
    min_rounds = parse_int(argv, "--min-rounds", 10)
    if since is None:
        print(__doc__)
        print("!! 必须给 --since \"YYYY-MM-DD HH:MM:SS\"（UTC naive，= 重启完成时刻）")
        return 2

    rounds = [r for r in effective() if r["started"] >= since]
    print(f"窗口起点（UTC naive）: {since}   对应 CST: {since + CST_OFFSET}")
    print(f"该时刻之后的**有效轮**: {len(rounds)} 轮"
          f"（判据要求 ≥ {min_rounds} 轮，不足时 A 只是「暂时没重叠」，不是通过）")
    if not rounds:
        print("!! 窗口内没有有效轮：先确认服务已重启、beat 在投轮（journalctl -u netpulse-beat）")
        return 2

    ids = [r["id"] for r in rounds]
    durs = [float(r["dur"]) for r in rounds]
    print(f"id 区间: #{min(ids)}..#{max(ids)}   "
          f"轮长 最小/中位/最大: {min(durs):.1f} / "
          f"{sorted(durs)[len(durs) // 2]:.1f} / {max(durs):.1f} 秒")

    print("\n=== A：重叠（三种配对口径一起出，与诊断同口径） ===")
    ok_a = True
    for mode in ("adjacent", "anypair", "byid"):
        pairs = overlaps(rounds, mode=mode)
        worst = max((sec for _, _, sec in pairs), default=0.0)
        flag = "通过" if not pairs else "不通过"
        if mode == "adjacent" and pairs:
            ok_a = False
        print(f"  {mode:>8}: {len(pairs):>3} 次重叠   最大 {worst:.1f} 秒   [{flag}]")
    print(f"  同时在跑的最大轮数（峰值并发）: {peak_concurrency(rounds)}   "
          "（修复前本窗口实测 2；3 是 10-30 停摆演练那一组，别混）")

    print("\n=== D：轮次锁三个信号的计数 ===")
    for key in ("round_lock_degraded", "round_lock_renew_failed",
                "enforce_held_round_lock"):
        hit = [r["id"] for r in rounds if r.get(key)]
        print(f"  {key:>26}: {len(hit)} 轮" + (f"  id={hit}" if hit else ""))
    print("  （`round_lock_renew_failed` 有轮不为零是**有效告警**不是失败——"
          "说明续租确实遇到过问题；但要连带看 Redis 日志分辨「丢了」还是「断了」。）")

    if len(rounds) < min_rounds:
        print(f"\n⚠ 有效轮不足 {min_rounds}，A 的结论强度有限。")

    ok_b = True
    if watch:
        ok_b = sample_ttl(watch, durs)

    print("\n=== 结论 ===")
    print(f"  A（重叠归零）: {'通过' if ok_a else '不通过'}")
    if watch:
        print(f"  B（TTL 不跌破租约−2×10）: {'通过' if ok_b else '不通过'}")
    print("  C（反向用例，**必须由人执行**）：把租约压回 300 秒"
          "（`round_lease_sec` 的 `cap_sec=300` 或临时改回 `max(180, 2*P)`）重启一次，"
          "A/B 两条**必须变红**；只验正向等于没验。")
    return 0 if (ok_a and ok_b) else 1


def sample_ttl(seconds: int, durs: list[float]) -> bool:
    """B：轮中采样 `netpulse:collect:round` 的 TTL。续租每 10 秒一次，
    所以 TTL 应当被反复拉回租约值；**跌破 `lease − 20` 就是没续住**。"""
    import time

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from netpulse.host_lock import redis_client  # noqa: E402

    r = redis_client()
    if r is None:
        print("!! 拿不到 Redis 客户端，B 未验证")
        return False
    samples = []
    deadline = time.time() + seconds
    while time.time() < deadline:
        ttl = r.ttl(ROUND_KEY)
        if ttl and ttl > 0:
            samples.append(int(ttl))
        time.sleep(2)
    if not samples:
        print("  B: 窗口内锁一直不在（要么这一轮没在跑，要么代码没重启）→ 未验证")
        return False
    lease = round_lease_now()
    floor = lease - 20
    low = min(samples)
    print(f"  B: 采样 {len(samples)} 次   TTL 最小/最大: {low} / {max(samples)} 秒")
    print(f"     当前配置的租约应为 {lease} 秒，判据下界 {floor} 秒"
          f"   [{'通过' if low >= floor else '不通过'}]")
    if low < floor:
        print("     TTL 掉到租约之下说明续租没跑：先确认 worker 已重启"
              "（`systemctl restart netpulse-worker` 之后新代码才生效）。")
    return low >= floor


def round_lease_now() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    import netpulse.dm_dialect  # noqa: F401,E402
    from netpulse.collect_health import round_lease_sec  # noqa: E402
    from netpulse.db import make_engine  # noqa: E402
    from netpulse.main import load_password  # noqa: E402
    from netpulse.stores import configured_period  # noqa: E402
    from sqlalchemy.orm import Session  # noqa: E402

    with Session(make_engine(load_password())) as session:
        return round_lease_sec(configured_period(), session=session)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
