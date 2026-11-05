"""真实落库验证：新写入的两列是不是同一口径。

单测证明不了这件事——sqlite 的 `CURRENT_TIMESTAMP` 本来就是 UTC，改前改后都绿
（方案 §1.3）。所以这里在**真库**上插一行再 `rollback()`，用原生 SELECT 回查裸值。

判据：
- `created_at` / `updated_at` 与 Python 的 UTC 时间相差 < 5 秒（说明默认值走的是 UTC）；
- 与 `sysdate`（会话本地钟）相差 ≈ 偏移量（说明库里的默认值**不再**是本地时间）。

用法（需要 T1 + T3 已上线；不动存量数据）：
    backend/.venv/bin/python test/2026-11-05-timezone/verify_utc.py
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from sqlalchemy import text

import common

PROBE_IP = "198.51.100.254"          # TEST-NET-2，现场不会有人用


def main() -> int:
    engine = common.connect()
    try:
        with engine.connect() as conn:
            offset = common.session_offset_hours(conn)
            before = datetime.now(timezone.utc).replace(tzinfo=None)
            # 插入**不带时间列**，让库的默认值自己生效；查完立刻回滚，不留痕。
            # 复用上面 session_offset_hours() 触发的自动事务（SQLAlchemy 2.x 不能再 begin()）。
            conn.execute(text(
                "insert into switches (name, ip_address, vendor) values ('tz-probe', :ip, 'huawei')"),
                {"ip": PROBE_IP})
            row = conn.execute(text(
                "select created_at, updated_at, sysdate, "
                "sys_extract_utc(systimestamp) from switches where ip_address = :ip"),
                {"ip": PROBE_IP}).fetchone()
            conn.rollback()
            after = datetime.now(timezone.utc).replace(tzinfo=None)

        created_at, updated_at, sysdate, db_utc = row
        print(f"Python UTC 插入前/后 : {before}  /  {after}")
        print(f"switches.created_at  : {created_at}")
        print(f"switches.updated_at  : {updated_at}")
        print(f"库 SYSDATE（本地）   : {sysdate}")
        print(f"库 UTC 真值          : {db_utc}")
        print(f"会话偏移             : {offset:+d} 小时")

        problems = []
        for label, value in (("created_at", created_at), ("updated_at", updated_at)):
            if value is None:
                problems.append(f"{label} 为空：默认值没生效")
                continue
            drift = abs((value - after).total_seconds())
            if drift > 5:
                problems.append(f"{label} 与 Python UTC 差 {drift:.0f} 秒——默认值还是本地时间")
        if sysdate and created_at and abs((created_at - sysdate).total_seconds()) < 3600:
            problems.append("created_at 贴着墙上钟：仍是 CST 口径")

        if problems:
            print("\n✗ 未通过：")
            for item in problems:
                print("  -", item)
            return 2
        print("\n✓ 通过：默认值由 UTC 产生，且与本地钟差一个偏移。")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
