"""查开发库里 switches.firmware_version 为空的成因。只读，不写。
输出写 out.txt（UTF-8），避免 PowerShell 控制台把中文打乱。
"""
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: E402,F401

OUT: list[str] = []


def p(*a):
    OUT.append(" ".join(str(x) for x in a))


pwd = os.environ.get("NETPULSE_PASSWORD")
if not pwd:
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()

engine = make_engine(pwd)
with engine.connect() as conn:
    p("=== 1. firmware_version 分布 ===")
    r = conn.exec_driver_sql("""
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN firmware_version IS NULL THEN 1 ELSE 0 END) AS null_cnt,
               SUM(CASE WHEN TRIM(firmware_version) IS NULL THEN 1 ELSE 0 END) AS blank_cnt
          FROM switches
    """).fetchone()
    p("total=%s null=%s null_or_blank=%s" % tuple(r))

    p("\n=== 2. mac_source 分布（探测有没有跑过）===")
    rows = conn.exec_driver_sql("""
        SELECT mac_source, COUNT(*) FROM switches GROUP BY mac_source ORDER BY 2 DESC
    """).fetchall()
    for mac, n in rows:
        p("mac_source=%r  行数=%s" % (mac, n))

    p("\n=== 3. mac_source_checked_at 是否为空 ===")
    r = conn.exec_driver_sql("""
        SELECT SUM(CASE WHEN mac_source_checked_at IS NULL THEN 1 ELSE 0 END),
               MIN(mac_source_checked_at), MAX(mac_source_checked_at)
          FROM switches
    """).fetchone()
    p("checked_at 为空的行数=%s  最早=%s  最晚=%s" % tuple(r))

    p("\n=== 4. created_at / updated_at 的时间跨度 ===")
    rows = conn.exec_driver_sql("""
        SELECT created_at, COUNT(*) FROM switches
         GROUP BY created_at ORDER BY created_at
    """).fetchall()
    for ts, n in rows:
        p("created_at=%s  行数=%s" % (ts, n))

    p("\n=== 5. model 是否也为空（探测回写的另一个字段）===")
    r = conn.exec_driver_sql("""
        SELECT SUM(CASE WHEN "model" IS NULL THEN 1 ELSE 0 END),
               SUM(CASE WHEN TRIM("model") IS NULL THEN 1 ELSE 0 END)
          FROM switches
    """).fetchone()
    p("model 为空的行数=%s  model 空串的行数=%s" % tuple(r))

    p("\n=== 6. 前 10 行样貌 ===")
    rows = conn.exec_driver_sql("""
        SELECT id, name, "model", firmware_version, mac_source, created_at
          FROM switches ORDER BY id LIMIT 10
    """).fetchall()
    for r in rows:
        p("id=%s name=%r model=%r fw=%r mac_source=%r created=%s" % tuple(r))

    p("\n=== 7. 列的定义与建表时间 ===")
    rows = conn.exec_driver_sql("""
        SELECT COLUMN_NAME, DATA_TYPE, DATA_LENGTH, NULLABLE, DATA_DEFAULT
          FROM USER_TAB_COLUMNS
         WHERE TABLE_NAME = 'SWITCHES' AND COLUMN_NAME = 'FIRMWARE_VERSION'
    """).fetchall()
    for r in rows:
        p(tuple(r))
    if not rows:
        p("!! 这一列在库里根本不存在")

    p("\n=== 8. 审计日志里有没有 switch.create / probe ===")
    rows = conn.exec_driver_sql("""
        SELECT action, COUNT(*) FROM audit_logs
         WHERE action LIKE 'switch.%'
         GROUP BY action ORDER BY 2 DESC
    """).fetchall()
    if rows:
        for r in rows:
            p("action=%r 次数=%s" % tuple(r))
    else:
        p("（没有任何 switch.* 审计记录 —— 这批行不是走接口登记进来的）")

    p("\n=== 9. 审计日志里 firmware 字段出现过吗 ===")
    rows = conn.exec_driver_sql("""
        SELECT COUNT(*) FROM audit_logs WHERE detail LIKE '%firmware%'
    """).fetchone()
    p("detail 里含 'firmware' 的审计条数 =", tuple(r)[0])

    p("\n=== 10. 库里有哪些表（看是否已有 credential_profiles / 白名单表）===")
    rows = conn.exec_driver_sql("""
        SELECT TABLE_NAME FROM USER_TABLES ORDER BY TABLE_NAME
    """).fetchall()
    p("表共 %s 张：" % len(rows))
    p(", ".join(t[0] for t in rows))

    p("\n=== 11. 实际代码里登记时的固件来源（离线核对）===")
    p("services.py:715  row.firmware_version = (found or {}).get('firmware')")
    p("006_firmware_version.sql 只 ADD COLUMN，不回填任何行")

(ROOT / "test" / "2026-10-14-firmware-null" / "out.txt").write_text(
    "\n".join(OUT), encoding="utf-8")
print("written", len(OUT), "lines")