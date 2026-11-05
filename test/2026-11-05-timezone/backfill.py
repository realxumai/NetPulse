"""T4 存量回填：把 DB 默认值写成 CST 的那几列整体前移一个时区。

**必须在停掉 beat / worker / api / maintenance 之后跑**（方案 §6 第 2–4 步）。
理由不是「怕慢」，是**怕交错**：新写入已经是 UTC（T1/T3 之后），此时再整体 −8h
会把新数据也推错，而且事后分不出哪些行被推错了两次。

用法（仓库根目录）：
    backend/.venv/bin/python test/2026-11-05-timezone/backfill.py            # 预演，不写
    backend/.venv/bin/python test/2026-11-05-timezone/backfill.py --yes      # 真跑
    backend/.venv/bin/python test/2026-11-05-timezone/backfill.py --yes --force
        # --force：明知还有写入也要跑（只在人工确认过的情况下用）

判据（§4.4）：回填后 a 从 ≈28800 掉到 <3600，b 从 <3600 涨到 ≈28800。
两条必须**同时**翻转，只翻一条说明偏移量或列的归属判断错了——此时脚本自己回滚。
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import text

import common

TABLES = {
    # 表名: (备份表名, 要平移的列, 列清单 SQL)
    "switches": (
        "bak_20261105_switches",
        ("created_at", "updated_at"),
        "id, created_at, updated_at",
    ),
    "switch_status": (
        "bak_20261105_switch_status",
        ("updated_at",),
        "switch_id, updated_at",
    ),
}


def main() -> int:
    parser = argparse.ArgumentParser(description="T4 存量回填（switches / switch_status）")
    parser.add_argument("--yes", action="store_true", help="真的写库；不加就是预演")
    parser.add_argument("--force", action="store_true", help="仍有采集写入时也继续")
    args = parser.parse_args()

    engine = common.connect()
    try:
        with engine.connect() as conn:
            offset = common.session_offset_hours(conn)
            writes = common.recent_writes(conn)
            before = common.judgments(conn)

            common.show("当前", before)
            if writes["task_runs_since"] and not args.force:
                print(f"\n✗ 最近 300 秒有 {writes['task_runs_since']} 条采集写入。"
                      f"\n  先停 beat / worker / api / maintenance 再跑；确认无误可加 --force。")
                return 2
            if (before["backup_switches"] or before["backup_status"]) and not args.force:
                print("\n✗ 备份表已存在，说明这台库跑过回填。重跑会覆盖上一轮的证据。"
                      "\n  确认要重跑请加 --force（并先手工归档旧备份表）。")
                return 2
            if before["new_switches"] and not args.force:
                print(f"\n✗ 有 {before['new_switches']} 台交换机是 T3a 之后登记的"
                      f"（created_at > {common.DDL_CHANGED_AT}）。"
                      "\n  它们的 created_at 已经是 UTC，整体前移会把这批推错 8 小时。"
                      "\n  先人工把这批列出来单独处理，或确认可以一起平移再加 --force。")
                return 2
            if not args.yes:
                print(f"\n预演：将把 switches(2 列) / switch_status(1 列) 各前移 {offset} 小时。"
                      f"\n  确认后加 --yes 执行。")
                return 0

            # 1) 备份（DDL 在达梦会隐式提交，所以先独立落盘再改数据）
            for table, (backup, columns, select_cols) in TABLES.items():
                try:
                    conn.execute(text(f"drop table {backup}"))
                    conn.commit()
                except Exception:
                    conn.rollback()          # 上一轮没跑过：表不存在是正常情况
                conn.execute(text(f"create table {backup} as select {select_cols} from {table}"))
                conn.commit()
                print(f"  备份 {table} -> {backup}")

            # 2) 回填 + 在同一事务里判据（不满足就整体回滚）
            for table, (_, columns, _) in TABLES.items():
                assignments = ", ".join(
                    f"{column} = {column} - interval '{offset}' hour" for column in columns)
                conn.execute(text(f"update {table} set {assignments}"))
            after = common.judgments(conn)

            # `None` = 空表 / 全列为 NULL，没有可比的值，按「不构成失败」处理。
            def ok(value, limit, above=False):
                if value is None:
                    return True
                return value > limit if above else value < limit

            shifted = (ok(after["a_switches"], 3600) and ok(after["a_status"], 3600)
                       and ok(after["b_switches"], 3600 * offset // 2, above=True))
            if not shifted:
                conn.rollback()
                common.show("回填后（已回滚）", after)
                print("\n✗ 判据没有翻转，已回滚。先查清偏移量与列的归属，别继续上线。")
                return 3
            conn.commit()

        common.show("回填后", after)
        print(f"\n✓ 完成：两列各前移 {offset} 小时，判据 a/b 均已翻转。")
        print("  回滚：test/2026-11-05-timezone/rollback.py --yes")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
