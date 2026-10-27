"""N1-2：清理 `block_policies` 脏数据。

事实（2026-10-27 实测）：
  197/198/199 同名「演练-319-5」，同指 319:5；
  198/199 与 197 的差别只有 `created_at`（02:55 / 02:57 / 02:59，间隔 2 分钟），
  对应的 3 条 `block_records`（64/65/66）打的是**同一个伪造 MAC `02:00:00:00:00:01`**
  ——这三次是同一场演练连点三下，不是三次不同的演练。
  220 同样指 319:5，但名称在库里就是字面 `??-319-5`。
  229 指 111:13，名称 `??????-111-13`，关联的是**一次真实 MAC 的阻断**（24:97:ed:1b:d3:29）。

处置：
  - 删 198 / 199 / 220（319:5 的冗余重复）。保留最早的 197。
  - 229 **保留并改名**——它关联真实阻断，删掉会丢证据。
  - `scope_key` 一律不动（5 条全 NULL，属 D12 待拍板）。

⚠ 为什么改名直接写 SQL 而不走接口：`policies.UPDATABLE_FIELDS` 只有
`("action", "max_consecutive_false")`，**名称设计上不可改**（改名=另一条策略）。
所以「名字被 GBK 通道写坏」在现有接口下无解，只能一次性数据修复。修复必须留审计。

⚠ 删除会让 `block_records.policy_id` 因外键 `SET NULL` 变空（65/66 两条）。
这是有损操作，所以先备份：`block_policies_backup.json` / `block_records_backup.json`。
备份里的 ID 可以直接 INSERT 回去。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import text  # noqa: E402

from netpulse import db, main  # noqa: E402
from netpulse.db import utcnow  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.services import _audit  # noqa: E402

DROP = (198, 199, 220)
RENAME = (229, "演练-111-13")
BACKUP = "test/2026-10-27-progress-review/block_policies_backup.json"


def dump(session, tag: str) -> None:
    print(f"\n--- {tag} ---")
    for row in session.execute(text(
            "select id,name,scope_type,switch_id,port_ifindex,action,enabled from block_policies order by id")).all():
        print("  ", " | ".join("NULL" if v is None else str(v) for v in row))
    print("  block_records.policy_id:",
          [tuple(r) for r in session.execute(text("select id,policy_id from block_records order by id")).all()])


def main_() -> None:
    engine = db.make_engine(main.load_password())
    with db.Session(engine) as session:
        dump(session, "清理前")

        before = [tuple(r) for r in session.execute(
            text("select id,name,switch_id,port_ifindex from block_policies where id in (198,199,220,229)")).all()]

        session.execute(text("delete from block_policies where id in (198,199,220)"))
        session.execute(text("update block_policies set name = :n where id = :i"),
                        {"n": RENAME[1], "i": RENAME[0]})

        _audit(session, "system:maintenance", "policy.cleanup", "block_policy", "198,199,220",
               {"reason": "319:5 同端口冗余重复（同一場演练连点三次，伪造 MAC 02:00:00:00:00:01），保留 id=197",
                "removed": [{"id": r[0], "name": r[1], "switch_id": r[2], "port_ifindex": r[3]} for r in before if r[0] in DROP],
                "backup": BACKUP,
                "side_effect": "block_records 65/66 的 policy_id 按外键 SET NULL",
                "scope_key": "未动（5 条全 NULL，待 D12 拍板）"},
               utcnow(), None)
        _audit(session, "system:maintenance", "policy.rename", "block_policy", str(RENAME[0]),
               {"reason": "名称在库里是字面问号：创建时走了丢失中文的通道（GBK），非显示问题",
                "old_name": next((r[1] for r in before if r[0] == RENAME[0]), None),
                "new_name": RENAME[1],
                "note": "保留该条：它关联真实 MAC 24:97:ed:1b:d3:29 的阻断记录 81"},
               utcnow(), None)
        session.commit()

        dump(session, "清理后")

        left = session.execute(text("select count(*) from block_policies")).scalar()
        bad = session.execute(text("select count(*) from block_policies where name like '%?%'")).scalar()
        dup = session.execute(text("""
            select switch_id, port_ifindex, count(*) c from block_policies
            group by switch_id, port_ifindex having count(*) > 1""")).all()
        print(f"\n验收：策略剩 {left} 条；名称含问号 {bad} 条；同端口重复 {len(dup)} 组")
        print("备份路径：", Path(BACKUP).resolve())


if __name__ == "__main__":
    main_()
