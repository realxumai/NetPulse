"""验证另两条从未在任何库执行过的迁移脚本：`002_legacy_fk.sql` 与 `007_snmp_engine_id.sql`。

**为什么现在做**：今天验证 `003_credentials.sql` 时查出它**根本跑不起来**
（达梦拒绝在 `ADD COLUMN` 里同时建立引用约束，CODE -2751）。
003 与 002 是**同一条旧库升级路径**上的两条脚本，而 002 至今没有执行记录
（CHANGELOG 明写「只给旧库，这次没执行」）；007 是新增后没有任何执行记录的加列脚本。
**这类脚本的坏处是沉默的**：库停在半升级状态，只有真正要升级的那个用户会发现。

三个场景：

  A. **002** —— 旧库（外键仍是 `ON DELETE CASCADE`）→ 原样跑 002 → 看外键规则变成什么
  B. **007** —— 旧库 + 003 → 原样跑 007 → 断言列、宽度、存量行 NULL、核查 SELECT 可跑
  C. **004 + 005 + 006 + 007 连跑** —— 确认四条「已加列」脚本能串起来不打架

用法：
    backend\\.venv\\Scripts\\python.exe test\\2026-10-15-offline-fixtures\\run_legacy_002_007.py
    backend\\.venv\\Scripts\\python.exe test\\2026-10-15-offline-fixtures\\run_legacy_002_007.py --cleanup
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import legacy_harness as lh  # noqa: E402

# 25 表版建表脚本（git 117f003）。**注意**：那一版里 config_backups / task_runs
# 已经是 RESTRICT，所以验 002 要用下面那份合成的 CASCADE 形态。
LEGACY_25 = HERE / "legacy_001_schema_25tables.sql"
# 002 描述的那个库状态在 git 里不存在，所以合成一份（见 make_legacy_fk_cascade.py）。
LEGACY_25_CASCADE = HERE / "legacy_001_fk_cascade.sql"
EXPECT_TABLES = 25


def insert_switch(conn, name: str, ip: str) -> int:
    conn.exec_driver_sql(
        "INSERT INTO switches (name, ip_address, vendor, is_active) "
        "VALUES (:n, :i, 'huawei', 1)", {"n": name, "i": ip})
    conn.commit()
    pid = conn.exec_driver_sql(
        "SELECT id FROM switches WHERE name = :n", {"n": name}).scalar()
    conn.commit()
    return int(pid)


def scenario_a_002(admin, user: str, pwd: str) -> list[str]:
    """002：外键从 CASCADE 改成 RESTRICT。

    **判据是行为，不是元数据。** 达梦 `USER_CONSTRAINTS.DELETE_RULE` 对
    `ON DELETE CASCADE` 报的是 `NO ACTION`（实测），所以按元数据判会得出相反结论。
    唯一可信的做法：**插子记录 → 删父记录 → 看子记录还在不在**，跑之前跑之后各做一次。
    """
    problems: list[str] = []
    print("\n" + "=" * 70)
    print("场景 A：002_legacy_fk.sql（config_backups / task_runs 的外键改成 RESTRICT）")
    print("=" * 70)
    lh.create_user(admin, user, pwd)
    engine = lh.user_engine(user, pwd)
    with engine.connect() as conn:
        lh.build_legacy(conn, LEGACY_25_CASCADE, EXPECT_TABLES)

        # ---- 执行前：行为应是级联（删父记录，子记录跟着没）----
        sid = insert_switch(conn, "旧库交换机A", "192.0.2.20")
        conn.exec_driver_sql(
            "INSERT INTO config_backups (switch_id, content) VALUES (:s, 'x')",
            {"s": sid})
        conn.commit()
        before_fks = lh.fk_rules(conn, "config_backups")
        before_n = lh.fk_count(conn, "config_backups")
        print(f"\n执行前 config_backups 的外键：{before_fks}（{before_n} 条）")
        ok, err = lh.try_delete_parent(conn, "switches", sid)
        left = lh.child_rows(conn, "config_backups", "switch_id", sid)
        print(f"执行前删父记录：{'成功' if ok else '被挡（' + err + '）'}；"
              f"子记录剩 {left} 条")
        if not ok or left != 0:
            problems.append("旧库上 config_backups 的外键不是级联——"
                            "达梦没认 ON DELETE CASCADE，或合成的快照没生效。"
                            f"（删父={ok} 子记录剩 {left}）")

        # ---- 原样跑 002 ----
        lh.run_script(conn, lh.SCHEMA_DM8 / "002_legacy_fk.sql", "002")
        after_fks = lh.fk_rules(conn, "config_backups")
        print(f"\n执行后 config_backups 的外键：{ {k: v for k, v in after_fks.items()} }")

        # ---- 执行后：行为应是 RESTRICT（删父记录必须被挡住）----
        sid2 = insert_switch(conn, "旧库交换机B", "192.0.2.21")
        conn.exec_driver_sql(
            "INSERT INTO config_backups (switch_id, content) VALUES (:s, 'x')",
            {"s": sid2})
        conn.exec_driver_sql(
            "INSERT INTO task_runs (task_name, switch_id) VALUES ('collect', :s)",
            {"s": sid2})
        conn.commit()
        ok2, err2 = lh.try_delete_parent(conn, "switches", sid2)
        print(f"执行后删父记录：{'成功（说明仍是级联！）' if ok2 else '被挡：' + err2}")
        if ok2:
            problems.append("跑完 002 之后删交换机仍然成功——RESTRICT 没生效")
        for table in ("config_backups", "task_runs"):
            left = lh.child_rows(conn, table, "switch_id", sid2)
            if left != 1:
                problems.append(f"{table} 的子记录剩 {left} 条，应为 1")

        # ★ 002 的 ADD CONSTRAINT 在达梦上是**替换**旧约束，不是并存：
        #   条数 1 → 1，名字从自动生成的 CONSxxxxxx 变成脚本指定的那个，
        #   规则从 CASCADE 变成 NO ACTION（RESTRICT 语义）。
        #   所以**单独执行 002 就生效**，脚本注释里「先手工 DROP」并不必要。
        #   ——**判据是上面那两次行为验证，条数只是佐证**：曾经我拿「条数没增加」
        #   当判据，得出「旧约束还在、行为没变」的错结论，而行为验证早就是对的。
        after_n = lh.fk_count(conn, "config_backups")
        print(f"\n外键条数：{before_n} → {after_n}（替换，不是并存）")
        if after_n != before_n:
            problems.append(f"外键条数变了：{before_n} → {after_n}，与「替换」的预期不符")

        if any("CASCADE" in r.upper() for cols in after_fks.values() for _, r in cols):
            problems.append("跑完 002 之后仍有 CASCADE 外键")
    return problems


def scenario_b_007(admin, user: str, pwd: str) -> list[str]:
    """007：加 snmp_engine_id 列。在「旧库 + 003」之后跑，与真实升级顺序一致。"""
    problems: list[str] = []
    print("\n" + "=" * 70)
    print("场景 B：007_snmp_engine_id.sql（在旧库 + 003 之后加 engineID 列）")
    print("=" * 70)
    lh.create_user(admin, user, pwd)
    engine = lh.user_engine(user, pwd)
    with engine.connect() as conn:
        lh.build_legacy(conn, LEGACY_25, EXPECT_TABLES)
        sid = insert_switch(conn, "旧库交换机", "192.0.2.20")
        lh.run_script(conn, lh.SCHEMA_DM8 / "003_credentials.sql", "003")
        lh.run_script(conn, lh.SCHEMA_DM8 / "007_snmp_engine_id.sql", "007")

        cols = lh.columns_of(conn, "switches")
        if "snmp_engine_id" not in cols:
            problems.append("switches 没有 snmp_engine_id 列")
        else:
            row = conn.exec_driver_sql(
                "SELECT snmp_engine_id, name FROM switches WHERE id = :s",
                {"s": sid}).fetchone()
            conn.commit()
            if row is None or row[0] is not None:
                problems.append(f"存量行的 snmp_engine_id 不是 NULL：{row}")

        width = conn.exec_driver_sql(
            "SELECT DATA_LENGTH FROM USER_TAB_COLUMNS "
            "WHERE TABLE_NAME = 'SWITCHES' AND COLUMN_NAME = 'SNMP_ENGINE_ID'"
        ).fetchone()
        conn.commit()
        if width is None or int(width[0]) != 128:
            problems.append(f"列宽不是 VARCHAR(128)：{width}")
        else:
            print("列宽 VARCHAR(128) 与 ORM 的 nullable 语义一致")
    return problems


def scenario_c_chain(admin, user: str, pwd: str) -> list[str]:
    """004 + 005 + 006 + 007 连跑：确认四条「加列 / 放宽 CHECK」脚本不打架。"""
    problems: list[str] = []
    print("\n" + "=" * 70)
    print("场景 C：004 + 005 + 006 + 007 连跑（这四条都自称已执行过，今天串一遍）")
    print("=" * 70)
    lh.create_user(admin, user, pwd)
    engine = lh.user_engine(user, pwd)
    with engine.connect() as conn:
        lh.build_legacy(conn, LEGACY_25, EXPECT_TABLES)
        sid = insert_switch(conn, "旧库交换机", "192.0.2.20")
        for name in ("003_credentials.sql", "004_mac_source.sql",
                     "005_mac_source_l2mam.sql", "006_firmware_version.sql",
                     "007_snmp_engine_id.sql"):
            lh.run_script(conn, lh.SCHEMA_DM8 / name, name)

        cols = lh.columns_of(conn, "switches")
        for column in ("snmp_profile_id", "snmp_engine_id", "firmware_version",
                       "mac_source", "snmp_community_encrypted",
                       "snmp_write_community_encrypted"):
            if column not in cols:
                problems.append(f"串跑之后 switches 仍没有 {column}")
        tables = lh.table_count(conn)
        print(f"\n串跑后表数 {tables}")
        if tables != 26:
            problems.append(f"串跑后期望 26 张表，实际 {tables}")

        # 005 放宽 CHECK 后 snmp_l2mam 要能写进去
        conn.exec_driver_sql(
            "UPDATE switches SET mac_source = 'snmp_l2mam' WHERE id = :s",
            {"s": sid})
        conn.commit()
        got = conn.exec_driver_sql(
            "SELECT mac_source FROM switches WHERE id = :s", {"s": sid}).scalar()
        conn.commit()
        if got != "snmp_l2mam":
            problems.append(f"mac_source 写不进 snmp_l2mam：{got}")
        else:
            print("mac_source = 'snmp_l2mam' 可写（005 的 CHECK 确实放宽了）")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cleanup", action="store_true", help="只清遗留临时用户")
    parser.add_argument("--keep", action="store_true", help="跑完保留临时用户")
    args = parser.parse_args()

    admin = lh.make_admin()

    if args.cleanup:
        stale = lh.cleanup_stale(admin)
        print("没有遗留的 NP_LEGACY25* 临时用户" if not stale
              else "已删除：" + "、".join(stale))
        return 0

    if not LEGACY_25.exists():
        raise SystemExit(f"缺旧库快照 {LEGACY_25}，先跑 run_d1_legacy_alter.py 那套的取快照步骤")

    user, pwd = lh.schema_name(), "Npw0Legacy25"
    problems: list[str] = []
    for index, scenario in enumerate((scenario_a_002, scenario_b_007, scenario_c_chain), 1):
        name = f"{user}_{index}"
        try:
            problems += scenario(admin, name, pwd)
        finally:
            if not args.keep:
                try:
                    lh.drop_user(admin, name)
                    print(f"已删除临时用户 {name}")
                except Exception as exc:
                    print(f"**临时用户 {name} 没删掉，请手工清理**：{exc}")
            else:
                print(f"按要求保留临时用户 {name}")

    return lh.report(problems, "002 的行为变更、007 的列与存量行、004~007 串跑")


if __name__ == "__main__":
    raise SystemExit(main())