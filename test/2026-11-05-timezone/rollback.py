"""T4 回滚：把 `backfill.py` 的平移原样加回去。

整体平移的逆操作就是反向平移，**不必按主键关联**——停机窗口内没有新写入。
如果反向平移后与备份表对不上，说明窗口内有人写过库，那时才需要按备份表逐行恢复
（77 行，代价可接受）。

用法：
    backend/.venv/bin/python test/2026-11-05-timezone/rollback.py          # 预演
    backend/.venv/bin/python test/2026-11-05-timezone/rollback.py --yes    # 执行
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import text

import common

UPDATES = (
    ("switches", ("created_at", "updated_at")),
    ("switch_status", ("updated_at",)),
)


def main() -> int:
    parser = argparse.ArgumentParser(description="回滚 T4 回填")
    parser.add_argument("--yes", action="store_true", help="真的写库；不加就是预演")
    args = parser.parse_args()

    engine = common.connect()
    try:
        with engine.connect() as conn:
            offset = common.session_offset_hours(conn)
            before = common.judgments(conn)
            common.show("当前", before)
            if not args.yes:
                print(f"\n预演：将把 switches / switch_status 各后移 {offset} 小时（回到 CST 口径）。")
                return 0
            for table, columns in UPDATES:
                assignments = ", ".join(
                    f"{column} = {column} + interval '{offset}' hour" for column in columns)
                conn.execute(text(f"update {table} set {assignments}"))
            conn.commit()
        print(f"\n✓ 已后移 {offset} 小时。请用 preflight.py 复核判据已回到回填前。")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
