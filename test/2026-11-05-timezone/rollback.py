"""T4 回滚：把 `backfill.py` 改坏的 `switches` 按备份表精确还原。

**不再用「反向平移」**：`backfill.py` 已改为按行守卫（只动 CST 行），反向 +8h 会把
本来已是 UTC 的 4 行也加 8 小时。备份表里有 77 行的原始值，按主键还原才精确。

`switch_status` 回填时未被改动，这里也不碰。

用法：
    backend/.venv/bin/python test/2026-11-05-timezone/rollback.py          # 预演
    backend/.venv/bin/python test/2026-11-05-timezone/rollback.py --yes    # 执行
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import text

import common

BACKUP = "bak_20261105_switches"


def main() -> int:
    parser = argparse.ArgumentParser(description="回滚 T4 回填（按备份表还原 switches）")
    parser.add_argument("--yes", action="store_true", help="真的写库；不加就是预演")
    args = parser.parse_args()

    engine = common.connect()
    try:
        with engine.connect() as conn:
            exists = conn.execute(text(
                "select count(*) from all_tables where table_name = upper(:b)"),
                {"b": BACKUP}).scalar()
            if not exists:
                print(f"✗ 备份表 {BACKUP} 不存在，无从还原。")
                return 2
            n = conn.execute(text(f"select count(*) from {BACKUP}")).scalar()
            print(f"备份表 {BACKUP} 有 {n} 行；将按 id 还原 switches.created_at / updated_at。")
            if not args.yes:
                print("预演：确认后加 --yes 执行。")
                return 0
            conn.execute(text(f"""
                update switches s
                   set created_at = (select b.created_at from {BACKUP} b where b.id = s.id),
                       updated_at = (select b.updated_at from {BACKUP} b where b.id = s.id)
                 where exists (select 1 from {BACKUP} b where b.id = s.id)"""))
            conn.commit()
        print(f"\n✓ 已从 {BACKUP} 还原 switches。请用 preflight.py 复核判据已回到回填前。")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
