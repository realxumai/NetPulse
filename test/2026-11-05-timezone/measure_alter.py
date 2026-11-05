"""T3b 前置测量：分区表上 `ALTER ... MODIFY ... DEFAULT` 到底要多久。

方案原来写「只改元数据、不重写行」——影子表实测（2,000 / 20,000 行都 ≈ 50ms）
证明它确实只改元数据，但**它要一把排他锁**：在生产 `switches` 上撞到过 `-6407 锁超时`，
`device_ledger` 上等了 3~5 秒（等采集的写事务让锁）。所以分区表上一次做还是分批做，
取决于它的写入频率与数据量。

用法：
    backend/.venv/bin/python test/2026-11-05-timezone/measure_alter.py --table API_IDEMPOTENCY
    backend/.venv/bin/python test/2026-11-05-timezone/measure_alter.py --table DETECTION_EVENTS --yes
        # 不加 --yes 只打印计划，不动库
"""

from __future__ import annotations

import argparse
import sys
import time

from sqlalchemy import text

import common

#: 分区表上的时间列（与 sql/dm8/020_utc_defaults_partition.sql 同源）。
PARTITIONED = {
    "API_IDEMPOTENCY": "CREATED_AT",
    "AUDIT_LOGS": "CREATED_AT",
    "DETECTION_EVENTS": "CREATED_AT",
    "DEVICE_LOCATION_HISTORY": "CHANGED_AT",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="测量分区表默认值变更耗时")
    parser.add_argument("--table", required=True, choices=sorted(PARTITIONED))
    parser.add_argument("--yes", action="store_true", help="真的执行 ALTER")
    args = parser.parse_args()

    column = PARTITIONED[args.table]
    statement = (f"alter table {args.table} modify {column} "
                 f"default (current_timestamp at time zone 'UTC')")

    engine = common.connect()
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(f"select count(*) from {args.table}")).scalar()
            current = conn.execute(text(
                "select data_default from all_tab_columns "
                "where table_name = :t and column_name = :c"),
                {"t": args.table, "c": column}).scalar()
            print(f"{args.table}.{column}：{rows} 行，当前默认值 = {current}")
            print(f"语句：{statement}")
            if current and "TIME ZONE" in str(current).upper():
                print("\n已经是 UTC 表达式，无需再改。")
                return 0
            if not args.yes:
                print("\n预演。加 --yes 执行并计时。")
                return 0
            started = time.perf_counter()
            conn.execute(text(statement))
            conn.commit()
            cost = time.perf_counter() - started
            print(f"\n✓ 完成，耗时 {cost*1000:.1f} ms")
            print("  若耗时远大于 1 秒：说明它在等锁（不是重写行），换更安静的时点重试。")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
