"""从 25 表版快照造出「外键仍是 CASCADE」形态的旧库，供 `002_legacy_fk.sql` 的验证用。

**为什么必须造**：`002_legacy_fk.sql` 的用途是「把仍是 `ON DELETE CASCADE` 的
`config_backups` / `task_runs` 改成 `RESTRICT`」，而**它描述的那个库状态在 git 里不存在**——
`001_schema.sql` 的第一个提交（`117f003`）里这两张表就已经是 `RESTRICT`。
所以 002 自诞生起就没有可复现的目标库，这同时解释了它为什么一直没有被执行记录：
**没有受害者，也就没有人踩到它**（与 003 同一种病）。

做法很土：把快照里所有 `ON DELETE RESTRICT` 换成 `CASCADE`。
**不挑表是有意的**——002 只碰两张表，而多出来的 CASCADE 不影响场景 A 的判据
（判据是 `config_backups` 那一条外键的行为）。

用法：
    backend\\.venv\\Scripts\\python.exe test\\2026-10-15-offline-fixtures\\make_legacy_fk_cascade.py
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import legacy_harness as lh  # noqa: E402

SRC = HERE / "legacy_001_schema_25tables.sql"
DST = HERE / "legacy_001_fk_cascade.sql"


def main() -> int:
    raw = io.open(SRC, encoding="utf-8", newline="").read()
    marker = "=" * 74
    body = raw[raw.index(marker) + len(marker):].lstrip("\n")
    replaced = body.count("ON DELETE RESTRICT")
    if replaced == 0:
        raise SystemExit(f"{SRC.name} 里没有 RESTRICT，先查快照来源")
    body = body.replace("ON DELETE RESTRICT", "ON DELETE CASCADE")

    header = (
        f"-- {marker}\n"
        "-- 25 表版 + 「外键仍是 CASCADE」形态（**合成**，只为验证 002_legacy_fk.sql）\n"
        f"-- {marker}\n"
        f"-- 来源：`legacy_001_schema_25tables.sql`，把其中 {replaced} 处 "
        "`ON DELETE RESTRICT` 全部改成 CASCADE。\n"
        "--\n"
        "-- **为什么必须合成**：`002_legacy_fk.sql` 的用途是「把仍是 CASCADE 的 "
        "config_backups /\n"
        "-- task_runs 改成 RESTRICT」，而**它描述的那个库状态在 git 里根本不存在**——\n"
        "-- 001_schema.sql 的第一个提交（117f003）里这两张表就已经是 RESTRICT 了。\n"
        "-- 002 因此自诞生起就没有可复现的目标库，这也解释了它为什么一直没有执行记录。\n"
        "--\n"
        "-- **不要用它建库**，它只在 run_legacy_002_007.py 的场景 A 里当起点。\n"
        f"-- {marker}\n\n"
    )
    size = lh.write_snapshot(DST, header + body, "")
    print(f"{DST.name}：{size} 字节，RESTRICT -> CASCADE 共 {replaced} 处")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())