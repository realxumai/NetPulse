"""旧库验证脚本的共用件。

**为什么要抽出来**：已经有两件事要在「旧库形态」上验 SQL（003 的增量、002 的外键改法
+ 007 的加列），两边的样板完全一样：建临时用户 → 用历史版 `001_schema.sql` 建库 →
原样跑一个脚本 → 断言 → 无论成败都删用户。抄一遍就有两份会各自漂移的清理逻辑，
而**清理失败必须有人喊**这件事只应该写一次。

**不碰生产 schema**：全程只在 `NP_LEGACY25_<pid>` 这个临时用户里操作，
需要 `CREATE USER` 权限（SYSDBA / DBA）。业务账号 NETPULSE 不行——它自己 schema 里
已经有 `switches`，而这里要的是一张干净的旧库。
"""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import text  # noqa: E402

# 方言靠这条 import 注册（`registry.register("dm.dmPython", ...)` 在 dm_dialect 里）。
# 不导入就没有 `dm+dmPython://` 这个插件，报出来的是「Can't load plugin」，
# 看着像缺依赖，实际是自己少写了一行 import。
from netpulse import dm_dialect  # noqa: E402,F401

DM_DIR = ROOT / "dm8"
SCHEMA_DM8 = ROOT / "sql" / "dm8"


def password() -> str:
    """管理员口令。优先环境变量，其次 `dm8/.env` 的 `SYSDBA_PWD`。不回显。"""
    env = os.environ.get("DM_SYSDBA") or os.environ.get("SYSDBA_PWD")
    if env:
        return env.strip()
    env_file = DM_DIR / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("SYSDBA_PWD"):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("没找到 SYSDBA 口令：设 DM_SYSDBA 环境变量，或在 dm8/.env 里写 SYSDBA_PWD")


def make_admin(host: str = "localhost", port: int = 5236):
    from netpulse.db import make_engine
    return make_engine(password(), host=host, port=int(port), user="SYSDBA")


def schema_name() -> str:
    return f"NP_LEGACY25_{os.getpid()}"


def split_statements(sql: str) -> list[str]:
    """去整行与行尾的 `--` 注释后按分号切。脚本里的字符串不含 `--`。"""
    out = []
    for line in sql.splitlines():
        cut = line.find("--")
        out.append(line[:cut] if cut >= 0 else line)
    return [part.strip() for part in "\n".join(out).split(";") if part.strip()]


def is_readonly(statement: str) -> bool:
    """核查用的 SELECT 之类。达梦对只读语句的事务处理与 DDL 不同，分开走。"""
    return statement.upper().startswith("SELECT")


def is_commit(statement: str) -> bool:
    return statement.upper().startswith("COMMIT")


def run_script(conn, path: Path, label: str) -> int:
    """原样执行一个 .sql，逐句打印。返回执行的 DDL/DML 句数。

    `COMMIT` **不查结果**——SQLAlchemy 对不返回行的语句会把结果集关掉，
    再 `fetchall()` 就是 `ResourceClosedError`。第一版把 COMMIT 归进「只读」就踩了这个。
    """
    statements = split_statements(path.read_text(encoding="utf-8"))
    print(f"\n--- {label}：{path.name}（{len(statements)} 句）---")
    done = 0
    for index, statement in enumerate(statements, start=1):
        head = " ".join(statement.split())[:70]
        if is_commit(statement):
            conn.commit()
            continue
        if is_readonly(statement):
            rows = conn.execute(text(statement)).fetchall()
            conn.commit()
            print(f"  [{index}] (只读) {head} -> {[tuple(r) for r in rows] or '无结果'}")
            continue
        conn.execute(text(statement))
        conn.commit()
        done += 1
        print(f"  [{index}] {head}")
    return done


def build_legacy(conn, script: Path, expect_tables: int) -> None:
    """用历史版建表脚本把临时用户填成旧库形态。"""
    statements = split_statements(script.read_text(encoding="utf-8"))
    print(f"\n--- 旧库建表：{script.name}（{len(statements)} 句）---")
    for statement in statements:
        if is_readonly(statement):
            continue
        conn.execute(text(statement))
        conn.commit()
    tables = table_count(conn)
    print(f"建完 {tables} 张表")
    if tables != expect_tables:
        raise SystemExit(f"期望 {expect_tables} 张表，实际 {tables} 张。"
                         f"旧库快照不对，先查 {script.name}")


def columns_of(conn, table: str) -> set[str]:
    """查某张表的列名集合。**表名必须大写**——达梦把未加引号的标识符折叠成大写，
    而 `USER_TAB_COLUMNS.TABLE_NAME` 里存的是大写；传小写返回 0 行，
    而 0 行看起来像「这张表没有列」。"""
    rows = conn.execute(text(
        "SELECT COLUMN_NAME FROM USER_TAB_COLUMNS WHERE TABLE_NAME = :t"),
        {"t": table.upper()}).fetchall()
    conn.commit()
    return {str(r[0]).lower() for r in rows}


def table_count(conn) -> int:
    n = conn.execute(text("SELECT COUNT(*) FROM USER_TABLES")).scalar()
    conn.commit()
    return int(n)


def fk_rules(conn, table: str) -> dict[str, list[tuple[str, str]]]:
    """列出某张表上所有外键：{约束名: [(列名, 删除规则)]}。

    达梦的 `USER_CONSTRAINTS.DELETE_RULE` **如实报告** `CASCADE` / `NO ACTION`
    （`NO ACTION` 即 RESTRICT 语义），实测可信。

    但**元数据只当线索，判据仍然是行为**：本次就因为取错了旧库快照（`117f003`
    那版 `config_backups` 已经是 RESTRICT）而一度以为「达梦不认 CASCADE」，
    差点把一个假的达梦缺陷写进文档。**结论要落在行为上：插子记录 → 删父记录 → 看子记录。**
    """
    rows = conn.execute(text(
        "SELECT c.CONSTRAINT_NAME, cc.COLUMN_NAME, c.DELETE_RULE "
        "FROM USER_CONSTRAINTS c JOIN USER_CONS_COLUMNS cc "
        "  ON c.CONSTRAINT_NAME = cc.CONSTRAINT_NAME "
        "WHERE c.CONSTRAINT_TYPE = 'R' AND c.TABLE_NAME = :t "
        "ORDER BY c.CONSTRAINT_NAME, cc.POSITION"),
        {"t": table.upper()}).fetchall()
    conn.commit()
    out: dict[str, list[tuple[str, str]]] = {}
    for name, column, rule in rows:
        out.setdefault(str(name), []).append((str(column).lower(), str(rule)))
    return out


def fk_count(conn, table: str) -> int:
    """外键条数（不走 join，避免按列名 join 时把约束数错算）。"""
    n = conn.execute(text(
        "SELECT COUNT(*) FROM USER_CONSTRAINTS "
        "WHERE TABLE_NAME = :t AND CONSTRAINT_TYPE = 'R'"),
        {"t": table.upper()}).scalar()
    conn.commit()
    return int(n)


def child_rows(conn, table: str, column: str, parent: int) -> int:
    n = conn.execute(text(
        f'SELECT COUNT(*) FROM "{table.upper()}" WHERE "{column.upper()}" = :p'),
        {"p": parent}).scalar()
    conn.commit()
    return int(n)


def try_delete_parent(conn, table: str, parent: int) -> tuple[bool, str]:
    """删父记录。返回 (是否成功, 报错原文)。**这是验外键行为的唯一办法。**"""
    try:
        conn.exec_driver_sql(f'DELETE FROM "{table.upper()}" WHERE id = :p', {"p": parent})
        conn.commit()
        return True, ""
    except Exception as exc:  # noqa: BLE001 - 需要拿到驱动的原始错误码
        conn.rollback()
        return False, str(getattr(exc, "orig", exc))[:120]


def drop_user(admin, name: str) -> None:
    """达梦没有 `DROP SCHEMA ... CASCADE`：删用户的默认模式报 -2506，要用 DROP USER。"""
    with admin.connect() as conn:
        conn.execute(text(f'DROP USER "{name}" CASCADE'))
        conn.commit()


def create_user(admin, name: str, password_value: str) -> None:
    with admin.connect() as conn:
        conn.execute(text(f'CREATE USER "{name}" IDENTIFIED BY "{password_value}"'))
        conn.execute(text(f'GRANT RESOURCE TO "{name}"'))
        conn.commit()


def user_engine(name: str, password_value: str, host: str = "localhost", port: int = 5236):
    from netpulse.db import make_engine
    return make_engine(password_value, host=host, port=int(port), user=name)


def cleanup_stale(admin, prefix: str = "NP_LEGACY25") -> list[str]:
    """删掉历次中断留下的临时用户。**清理是这一步的责任，不是别人的。**"""
    with admin.connect() as conn:
        stale = [str(r[0]) for r in conn.execute(text(
            f"SELECT USERNAME FROM DBA_USERS WHERE USERNAME LIKE '{prefix}%'"
        )).fetchall()]
        conn.commit()
    for name in stale:
        drop_user(admin, name)
    return stale


def report(problems: list[str], passed: str) -> int:
    if problems:
        print("\n断言失败：")
        for line in problems:
            print("  " + line)
        return 1
    print(f"\n全部断言通过：{passed}")
    return 0


def git_show(commit: str, repo_path: str) -> str:
    """取历史版本的文本文件内容。行尾统一成 LF。"""
    import subprocess
    out = subprocess.run(["git", "show", f"{commit}:{repo_path}"],
                         cwd=str(ROOT), capture_output=True, check=True)
    return out.stdout.decode("utf-8").replace("\r\n", "\n")


def write_snapshot(target: Path, text_body: str, header: str) -> int:
    payload = header + text_body
    with io.open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(payload)
    return len(payload)