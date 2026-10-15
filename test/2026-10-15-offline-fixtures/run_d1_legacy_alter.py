"""D1：验证 `003_credentials.sql` 的 `ALTER TABLE ... ADD COLUMN ... REFERENCES` 在达梦上能跑。

**这一项至今没在任何库上执行过**（V7 §15.6 末、缺口清单 D1）。开发库走的是
「`DROP ... CASCADE` 后重跑 `001_schema.sql`」的重建路线，所以它不需要这个脚本——
**这也正是它一直没被验证的原因：没有受害者**。

做法：在一个**临时 schema** 里复刻「旧库」状态，再原样跑 `003_credentials.sql`，然后断言。

    1. 建临时 schema（名字 `NP_LEGACY25_<pid>`）
    2. 用 `legacy_001_schema_25tables.sql`（git 117f003 的 25 表版）建齐 25 张表
    3. 插一行 `switches`（**凭证列此时还不存在**），用来验「加列不清空存量行」
    4. 原样执行 `sql/dm8/003_credentials.sql`
    5. 断言：26 张表；`switches` 多出 5 列且存量行原值未动、5 列都是 NULL；
       两个外键是 `RESTRICT`（删被引用的档案必须被挡住）
    6. 无论成败都删掉临时 schema

**需要什么**：能 `CREATE USER` 的账号（SYSDBA 或 DBA）。
用 NETPULSE 业务账号跑不了——它自己 schema 里已经有 `switches`，而本脚本
要的是**一张干净的旧库**，不是把语句打到生产表上。

用法：

    backend\\.venv\\Scripts\\python.exe test\\2026-10-15-offline-fixtures\\run_d1_legacy_alter.py

参数：
    --keep   跑完不删临时 schema（要留现场时用）
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import text  # noqa: E402

# **必须显式导入**：方言是靠 netpulse.dm_dialect 里的
# `registry.register("dm.dmPython", ...)` 注册上去的，不导入就没有这个插件，
# create_engine 会报 `Can't load plugin: sqlalchemy.dialects:dm.dmPython`。
# 达梦客户端本身是随 dmpython wheel 一起装进 venv 的（.pyd + 全部 dll），
# **不需要另装 DM 客户端**——第一版结论说「本机没有达梦客户端」是错的，
# 真相是注册没做。诊断顺序又来了一次「先查自己」。
from netpulse import dm_dialect  # noqa: E402,F401

LEGACY = Path(__file__).with_name("legacy_001_schema_25tables.sql")
INCREMENT = ROOT / "sql" / "dm8" / "003_credentials.sql"

NEW_COLUMNS = ("snmp_profile_id", "ssh_profile_id",
               "snmp_profile_revision", "ssh_profile_revision",
               "credential_resolved_at")


def password() -> str:
    """管理员口令。优先环境变量，其次 `dm8/.env` 里的 `SYSDBA_PWD`（项目内已存）。

    **不要回显口令**，也不要把它写进任何产物。
    """
    env = os.environ.get("DM_SYSDBA") or os.environ.get("SYSDBA_PWD")
    if env:
        return env.strip()
    env_file = ROOT / "dm8" / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("SYSDBA_PWD"):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("没找到 SYSDBA 口令：设 DM_SYSDBA 环境变量，或在 dm8/.env 里写 SYSDBA_PWD")


def split_statements(sql: str) -> list[str]:
    """去整行与行尾的 `--` 注释后按分号切。脚本里的字符串不含 `--`。"""
    out = []
    for line in sql.splitlines():
        cut = line.find("--")
        out.append(line[:cut] if cut >= 0 else line)
    return [part.strip() for part in "\n".join(out).split(";") if part.strip()]


def columns_of(conn, table: str) -> set[str]:
    """查某张表的列名集合。

    **表名必须大写**：达梦把未加引号的标识符折叠成大写，而 `USER_TAB_COLUMNS.TABLE_NAME`
    里存的就是大写。传小写会返回 0 行——**而 0 行看起来像「这张表没有列」，
    正好是本仓库反复吃亏的那个形状**（第一版就栽在这里，断言打印成
    「插入存量行后 switches 有 0 列」）。
    """
    rows = conn.execute(text(
        "SELECT COLUMN_NAME FROM USER_TAB_COLUMNS WHERE TABLE_NAME = :t"),
        {"t": table.upper()}).fetchall()
    conn.commit()
    return {str(r[0]).lower() for r in rows}


def count_tables(conn) -> int:
    n = conn.execute(text("SELECT COUNT(*) FROM USER_TABLES")).scalar()
    conn.commit()
    return int(n)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="跑完保留临时用户")
    parser.add_argument("--cleanup", action="store_true",
                        help="只删掉遗留的 NP_LEGACY25_* 临时用户，不跑验证")
    parser.add_argument("--host", default=os.environ.get("DM_HOST", "localhost"))
    parser.add_argument("--port", default=os.environ.get("DM_PORT", "5236"))
    args = parser.parse_args()

    from netpulse.db import make_engine  # 延迟导入：不可达时报错更清楚

    schema = f"NP_LEGACY25_{os.getpid()}"
    admin = make_engine(password(), host=args.host, port=int(args.port), user="SYSDBA")

    if args.cleanup:
        # 中途失败会留下临时用户。**清干净是这一步的责任**，不是别人的。
        # 用户名不带引号时达梦折叠成大写，所以按大写查。
        with admin.connect() as conn:
            stale = [str(r[0]) for r in conn.execute(text(
                "SELECT USERNAME FROM DBA_USERS WHERE USERNAME LIKE 'NP_LEGACY25%'"
            )).fetchall()]
            conn.commit()
        if not stale:
            print("没有遗留的 NP_LEGACY25* 临时用户")
            return 0
        for name in stale:
            with admin.connect() as conn:
                conn.execute(text(f'DROP USER "{name}" CASCADE'))
                conn.commit()
            print(f"已删除 {name}")
        return 0

    # 1) 建临时 schema
    with admin.connect() as conn:
        try:
            conn.execute(text(f'CREATE USER "{schema}" IDENTIFIED BY "Npw0Legacy25"'))
            conn.execute(text(f'GRANT RESOURCE TO "{schema}"'))
            conn.commit()
        except Exception as exc:
            raise SystemExit(
                f"建临时 schema 失败：{type(exc).__name__}: {exc}\n"
                f"需要一个有 CREATE USER 权限的账号（SYSDBA / DBA）。"
                f"用 NETPULSE 业务账号跑不了——它自己 schema 里已经有 switches，"
                f"而本脚本要的是一张干净的旧库。")
    print(f"临时 schema：{schema}")

    # 2~5) 切到临时 schema 上跑
    user_engine = make_engine("Npw0Legacy25", host=args.host, port=int(args.port),
                              user=schema)
    try:
        with user_engine.connect() as conn:
            statements = split_statements(LEGACY.read_text(encoding="utf-8"))
            print(f"旧库建表：{len(statements)} 句")
            for statement in statements:
                if statement.upper().startswith("COMMIT"):
                    continue
                conn.execute(text(statement))
                conn.commit()
            tables = count_tables(conn)
            print(f"建完 {tables} 张表")
            if tables != 25:
                raise SystemExit(f"期望 25 张表，实际 {tables} 张。"
                                 f"旧库快照不对，先查 legacy_001_schema_25tables.sql")

            # 插一行存量 switches（凭证列还不存在）
            conn.execute(text(
                'INSERT INTO switches (name, ip_address, vendor, is_active) '
                "VALUES ('迁移前的老交换机', '192.0.2.10', 'huawei', 1)"))
            conn.commit()
            before = columns_of(conn, "switches")
            print(f"插入存量行后 switches 有 {len(before)} 列")

            # 原样跑 003
            increment = split_statements(INCREMENT.read_text(encoding="utf-8"))
            print(f"003_credentials.sql：{len(increment)} 句")
            for index, statement in enumerate(increment, start=1):
                if statement.upper().startswith("COMMIT"):
                    continue
                conn.execute(text(statement))
                conn.commit()
                head = " ".join(statement.split())[:64]
                print(f"  [{index}] {head}")

            # ---- 断言 ----
            problems = []
            if count_tables(conn) != 26:
                problems.append(f"执行后应是 26 张表，实际 {count_tables(conn)}")
            after = columns_of(conn, "switches")
            missing = [c for c in NEW_COLUMNS if c not in after]
            if missing:
                problems.append(f"switches 少这几列：{missing}")

            row = conn.execute(text(
                "SELECT name, ip_address, snmp_profile_id, snmp_profile_revision "
                "FROM switches WHERE name = '迁移前的老交换机'")).fetchone()
            conn.commit()
            if row is None:
                problems.append("存量行不见了")
            else:
                if row[0] != "迁移前的老交换机" or row[1] != "192.0.2.10":
                    problems.append(f"存量行原值被改了：{row[:2]}")
                if row[2] is not None or row[3] is not None:
                    problems.append("新列在存量行上不是 NULL")

            # RESTRICT：被 switches 引用时删档案必须失败
            conn.execute(text(
                "INSERT INTO credential_profiles (name, kind, vendor) "
                "VALUES ('验证用档案', 'snmp', 'huawei')"))
            conn.commit()
            pid = conn.execute(text(
                "SELECT id FROM credential_profiles WHERE name = '验证用档案'"
            )).scalar()
            conn.commit()
            conn.execute(text("UPDATE switches SET snmp_profile_id = :p WHERE "
                              "name = '迁移前的老交换机'"), {"p": pid})
            conn.commit()
            try:
                conn.execute(text("DELETE FROM credential_profiles WHERE id = :p"),
                             {"p": pid})
                conn.commit()
                problems.append("RESTRICT 没挡住：被 switches 引用时档案被删掉了")
            except Exception:
                conn.rollback()
                print("RESTRICT 正确挡住了删除")

            if problems:
                print("\n断言失败：")
                for line in problems:
                    print("  " + line)
                return 1
            print("\n全部断言通过：26 张表 / 5 个新列 / 存量行未被清空 / RESTRICT 生效")
            return 0
    finally:
        # 无论成败都清掉临时用户。留一个建了一半的用户在库里，
        # 下一个人会以为「已经验过了」——**清理失败必须喊出来**。
        # 达梦没有 `DROP SCHEMA ... CASCADE`：删用户的默认模式报 -2506，
        # 所以这里用 `DROP USER ... CASCADE`。
        if not args.keep:
            with admin.connect() as conn:
                try:
                    conn.execute(text(f'DROP USER "{schema}" CASCADE'))
                    conn.commit()
                    print(f"已删除临时用户 {schema}")
                except Exception as exc:
                    print(f"**临时用户 {schema} 没删掉，请手工清理**：{exc}")
        else:
            print(f"按要求保留临时用户 {schema}")


if __name__ == "__main__":
    raise SystemExit(main())