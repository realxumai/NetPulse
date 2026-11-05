"""只读盘点：在册交换机的型号/固件分布、端口角色构成、单台轮询实测耗时。

目的：为「syslog 能否触发准入」的增量评估提供现网真值（2026-10-30 那轮用的是整轮口径）。

**只读**：全是 SELECT，不写任何一行。管理 IP 一律不打印。
"""
from __future__ import annotations

import json
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.dm_dialect import DMDialect  # noqa: E402,F401  注册 dm.dmPython 方言
from netpulse.db import make_engine  # noqa: E402

OUT: list[str] = []


def p(*a):
    line = " ".join(str(x) for x in a)
    OUT.append(line)
    print(line)


def main() -> int:
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    engine = make_engine(pwd)
    with engine.connect() as conn:
        p("=== 1. 在册口径 ===")
        row = conn.exec_driver_sql("""
            SELECT COUNT(*),
                   SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END),
                   SUM(CASE WHEN is_active = 1 AND vendor = 'huawei' THEN 1 ELSE 0 END),
                   SUM(CASE WHEN is_active = 1 AND collect_paused = 1 THEN 1 ELSE 0 END),
                   SUM(CASE WHEN is_active = 1 AND admission_exempt = 1 THEN 1 ELSE 0 END)
              FROM switches
        """).fetchone()
        p(f"总行={row[0]} 在册(is_active)={row[1]} 其中华为={row[2]} "
          f"人工停采={row[3]} 整机免准入={row[4]}")

        p("\n=== 2. 固件 × 型号（在册）===")
        rows = conn.exec_driver_sql("""
            SELECT firmware_version, "model", COUNT(*) AS n
              FROM switches
             WHERE is_active = 1
             GROUP BY firmware_version, "model"
             ORDER BY n DESC, firmware_version
        """).fetchall()
        fw_counter: Counter = Counter()
        for fw, model, n in rows:
            fw_counter[fw or "(空)"] += n
            p(f"  {n:>3} 台  {(fw or '(空)'):<24} {model or '(空)'}")
        p(f"  固件种类={len(fw_counter)}")

        p("\n=== 3. 端口角色构成（成本测算用：B 方案要逐口下发）===")
        rows = conn.exec_driver_sql("""
            SELECT role, COUNT(*) AS n
              FROM switch_ports
             GROUP BY role
             ORDER BY n DESC
        """).fetchall()
        total_ports = 0
        for role, n in rows:
            total_ports += n
            p(f"  {n:>5}  role={role or '(空)'}")
        p(f"  端口行合计={total_ports}")

        p("\n=== 4. user 口按固件分布（B 方案逐口开启的实际规模）===")
        rows = conn.exec_driver_sql("""
            SELECT s.firmware_version, COUNT(*) AS n
              FROM switch_ports p
              JOIN switches s ON s.id = p.switch_id
             WHERE p.role = 'user' AND s.is_active = 1
             GROUP BY s.firmware_version
             ORDER BY n DESC
        """).fetchall()
        for fw, n in rows:
            p(f"  {n:>5} 个 user 口  固件 {(fw or '(空)')}")

        p("\n=== 5. 近 300 条 poll_switch 的单台耗时（逐设备口径，2026-11-04 prefork）===")
        rows = conn.exec_driver_sql("""
            SELECT status, message
              FROM (SELECT status, message FROM task_runs
                     WHERE task_name = 'poll_switch'
                     ORDER BY id DESC)
             WHERE ROWNUM <= 300
        """).fetchall()
        durs, intervals = [], []
        status_counter: Counter = Counter()
        for status, message in rows:
            status_counter[status] += 1
            if not message:
                continue
            try:
                obj = json.loads(message)
            except (TypeError, ValueError):
                continue
            for key, bucket in (("poll_length_sec", durs), ("interval_sec", intervals)):
                val = obj.get(key)
                if isinstance(val, (int, float)) and val > 0:
                    bucket.append(float(val))
        p(f"  样本={len(rows)}  状态分布={dict(status_counter)}")
        if durs:
            durs.sort()
            p(f"  单台耗时 n={len(durs)} 中位={statistics.median(durs):.2f}s "
              f"P90={durs[int(len(durs)*0.9)-1]:.2f}s 最大={durs[-1]:.2f}s")
        if intervals:
            iv = sorted(intervals)
            p(f"  实际间隔 n={len(iv)} 中位={statistics.median(iv):.2f}s "
              f"P90={iv[int(len(iv)*0.9)-1]:.2f}s 最大={iv[-1]:.2f}s")

        p("\n=== 6. 最近一轮 collect_dispatch / 采集心跳 ===")
        rows = conn.exec_driver_sql("""
            SELECT task_name, status, started_at, message
              FROM (SELECT task_name, status, started_at, message FROM task_runs
                     ORDER BY id DESC)
             WHERE ROWNUM <= 40
        """).fetchall()
        for task_name, status, started_at, message in rows[:8]:
            snippet = (message or "")[:120].replace("\n", " ")
            p(f"  {started_at}  {task_name:<22} {status:<10} {snippet}")

        p("\n=== 7. 有没有 SNMP 凭证可解析（barrier 分母口径）===")
        row = conn.exec_driver_sql("""
            SELECT SUM(CASE WHEN snmp_profile_id IS NOT NULL THEN 1 ELSE 0 END),
                   SUM(CASE WHEN ssh_profile_id IS NOT NULL THEN 1 ELSE 0 END)
              FROM switches WHERE is_active = 1
        """).fetchone()
        p(f"  有 SNMP 档案={row[0]}  有 SSH 档案={row[1]}")
    return 0


if __name__ == "__main__":
    rc = main()
    Path(__file__).with_name("inventory_out.txt").write_text(
        "\n".join(OUT) + "\n", encoding="utf-8")
    sys.exit(rc)
