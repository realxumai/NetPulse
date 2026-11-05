"""T4 存量回填：把 DB 默认值写成 CST 的那几列前移一个时区。

**必须在停掉 beat / worker / api / maintenance 之后跑**（方案 §6 第 2–4 步）。
理由不是「怕慢」，是**怕交错**：新写入已经是 UTC，此时再整体 −8h 会把新数据也推错，
而且事后分不出哪些行被推错了两次。

用法（仓库根目录）：
    backend/.venv/bin/python test/2026-11-05-timezone/backfill.py            # 预演，不写
    backend/.venv/bin/python test/2026-11-05-timezone/backfill.py --yes      # 真跑
    backend/.venv/bin/python test/2026-11-05-timezone/backfill.py --yes --force
        # --force：明知还有写入也要跑（只在人工确认过的情况下用）

## 2026-11-05 修订：不再是「整表平移」

原版把 `switches`（2 列）与 `switch_status`（1 列）整体 −8h。计划落笔（11:30 T3a）
之后，老代码又继续跑了约 2.5 小时，库里的口径已经**分叉**，实测：

- `switch_status.updated_at`：77 行**全是 UTC**。这张表每轮采集都会 upsert 覆盖，
  T3a 改了库默认值之后，每一轮写入都按 UTC 落库。**再减 8h 会静默写错 8 小时。**
  已从平移范围移出，只保留备份作证据。
- `switches.updated_at`：73 行 CST + 4 行已 UTC（id 2811/2818/2876/3173，是停机前
  几秒写的，值 ≈ 当前 UTC）。用 `last_collect_time`（UTC）作参照，只平移
  `datediff(ss, last_collect_time, updated_at) > 4h` 的行。
- `switches.created_at`：77 行全部建于 10-12（早于 T3a），都是 CST，整体平移。

判据（§4.4）：回填后 a 从 ≈28800 掉到 <3600，b 从贴墙钟涨到 ≈28800。
只对 `switches` 有意义；`switch_status` 回填前就已翻转（见上），不当证据。
判据不满足时脚本整体回滚。
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import text

import common

# 每张表：备份表、备份列清单、以及「按什么条件平移哪些列」。
# shifts 里的 None 表示「全部行」；字符串是按行守卫（对已 UTC 的行不动）。
TABLES = {
    "switches": {
        "backup": "bak_20261105_switches",
        "columns": "id, created_at, updated_at",
        "shifts": [
            ("created_at", None),                              # 全部：均建于 T3a 之前
            ("updated_at", "datediff(ss, last_collect_time, updated_at) > 14400"),
        ],
    },
}

# 只备份、不平移的表：留证据 / 供回滚比对。
# `switch_status.updated_at` 已随 T3a 后的采集覆盖成 UTC，不能动。
BACKUP_ONLY = {
    "switch_status": ("bak_20261105_switch_status", "switch_id, updated_at"),
}


def main() -> int:
    parser = argparse.ArgumentParser(description="T4 存量回填（switches；switch_status 仅备份）")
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
            common.show("最近 300 秒的采集写入", writes)

            if offset == 0:
                print("\n会话偏移为 0，无需回填。")
                return 0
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

            # 预演：把每张表/每列的命中行数列出来
            print("\n--- 计划（按行守卫）---")
            for table, spec in TABLES.items():
                for column, guard in spec["shifts"]:
                    where = f" where {guard}" if guard else ""
                    n = conn.execute(text(f"select count(*) from {table}{where}")).scalar()
                    total = conn.execute(text(f"select count(*) from {table}")).scalar()
                    print(f"  {table}.{column:<12} 平移 {n}/{total} 行  {('-8h' if offset < 0 else '')}"
                          f"{('  守卫: ' + guard) if guard else '  （全部）'}")
            for table, (backup, cols) in BACKUP_ONLY.items():
                n = conn.execute(text(f"select count(*) from {table}")).scalar()
                print(f"  {table:<12} 仅备份（不平移）{n} 行 -> {backup}")

            if not args.yes:
                print(f"\n预演：确认后加 --yes 执行（偏移 {offset:+d} 小时）。")
                return 0

            # 1) 备份（DDL 在达梦会隐式提交，所以先独立落盘再改数据）
            for table, spec in TABLES.items():
                _backup(conn, table, spec["backup"], spec["columns"])
            for table, (backup, cols) in BACKUP_ONLY.items():
                _backup(conn, table, backup, cols)

            # 2) 回填（逐列按守卫），在同一事务里判据（不满足就整体回滚）
            for table, spec in TABLES.items():
                for column, guard in spec["shifts"]:
                    where = f" where {guard}" if guard else ""
                    conn.execute(text(
                        f"update {table} set {column} = {column} - interval '{offset}' hour{where}"))
            after = common.judgments(conn)

            # `None` = 空表 / 全列为 NULL，没有可比的值，按「不构成失败」处理。
            def ok(value, limit, above=False):
                if value is None:
                    return True
                return value > limit if above else value < limit

            shifted = (ok(after["a_switches"], 3600)
                       and ok(after["b_switches"], 3600 * offset // 2, above=True))
            if not shifted:
                conn.rollback()
                common.show("回填后（已回滚）", after)
                print("\n✗ 判据没有翻转，已回滚。先查清偏移量与列的归属，别继续上线。")
                return 3
            conn.commit()

        common.show("回填后", after)
        print(f"\n✓ 完成：switches 按行平移 {offset} 小时，判据 a/b 已翻转。")
        print("  switch_status 未动（已是 UTC）。")
        print("  回滚：test/2026-11-05-timezone/rollback.py --yes")
        return 0
    finally:
        engine.dispose()


def _backup(conn, table: str, backup: str, select_cols: str) -> None:
    try:
        conn.execute(text(f"drop table {backup}"))
        conn.commit()
    except Exception:
        conn.rollback()              # 上一轮没跑过：表不存在是正常情况
    conn.execute(text(f"create table {backup} as select {select_cols} from {table}"))
    conn.commit()
    print(f"  备份 {table} -> {backup}")


if __name__ == "__main__":
    sys.exit(main())
