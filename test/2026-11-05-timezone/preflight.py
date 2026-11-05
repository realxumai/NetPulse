"""T4 预演：**只读**。把回填前该看的东西一次打印出来。

用法（仓库根目录）：
    backend/.venv/bin/python test/2026-11-05-timezone/preflight.py

它回答四件事：
1. 会话时区是多少（偏移量按它算，不写死 8）；
2. 现在有没有采集在写库（有就别回填，等安静窗口）；
3. 两张表各多少行、备份表是否已存在（已存在说明跑过了，别再覆盖证据）；
4. 判据 a / b 的回填前取值——回填后它们必须翻转，这就是「做对了」的证据。
"""

from __future__ import annotations

import sys

import common


def main() -> int:
    engine = common.connect()
    with engine.connect() as conn:
        offset = common.session_offset_hours(conn)
        writes = common.recent_writes(conn)
        data = common.judgments(conn)
    engine.dispose()

    print(f"会话时区偏移：{offset:+d} 小时（应用写 UTC，会话写 UTC{offset:+d}）")
    common.show("最近 300 秒的采集写入", writes)
    common.show("行数与备份表", {k: v for k, v in data.items() if "rows" in k or "backup" in k})
    common.show("判据 a（应 ≈ 偏移秒数，回填后 < 3600）", {
        "a_switches": data["a_switches"], "a_status": data["a_status"]})
    common.show("判据 b（现在贴墙上钟，回填后 ≈ 偏移秒数）", {
        "b_switches": data["b_switches"], "b_status": data["b_status"]})

    print()
    if data["backup_switches"] or data["backup_status"]:
        print("⚠ 备份表已存在：说明这台库回填过。要重跑先确认备份表不是上一轮的证据。")
    if data["new_switches"]:
        print(f"⚠ 有 {data['new_switches']} 台交换机是 T3a 之后登记的"
              f"（created_at > {common.DDL_CHANGED_AT}）：这批已是 UTC，"
              "整体前移会推错 8 小时，先单独处理。")
    if writes["task_runs_since"]:
        print("⚠ 最近 300 秒仍有采集写入：**先停 beat + worker + api 再回填**，")
        print("  否则回填与新写入交错，谁也说不清哪一行被减了 8 小时。")
    if not writes["task_runs_since"] and not data["backup_switches"]:
        print("✓ 安静窗口，备份表不存在，可以执行 backfill.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
