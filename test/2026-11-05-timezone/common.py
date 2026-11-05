"""时区统一 T4 的公共件：连库、取会话偏移、跑判据。

**只读**——这里没有任何写操作，`backfill.py` 自己负责写与备份。
"""

from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import text                      # noqa: E402
from netpulse.db import make_engine              # noqa: E402
from netpulse.dm_dialect import DMDialect        # noqa: F401,E402  (注册 dm+dmPython 方言)


def connect():
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    return make_engine(pwd)


def session_offset_hours(conn) -> int:
    """会话时间与 UTC 的差（小时）。达梦本机是 `+08:00`。

    **不写死 8**：部署机时区不是 +08:00 时，写死会把回填推错方向。
    """
    raw = str(conn.execute(text("select sessiontimezone from dual")).scalar() or "")
    match = re.match(r"^\s*([+-])(\d{1,2}):?(\d{2})?\s*$", raw)
    if not match:
        raise SystemExit(f"读不出会话时区（sessiontimezone={raw!r}），先人工确认再跑")
    sign = -1 if match.group(1) == "-" else 1
    hours = int(match.group(2))
    minutes = int(match.group(3) or 0)
    total = sign * hours + sign * minutes / 60
    if total != int(total):
        raise SystemExit(f"偏移不是整小时（{raw}），本脚本只处理整小时偏移")
    return int(total)


#: T3a（`019_utc_defaults.sql`）在开发库执行完的时刻。
#: **之后新插入的行时间列已经是 UTC**，回填再减 8 小时就错了——`new_switches`
#: 数的是这一类行，不为 0 就必须先人工核过。
#: 新建库 / 另一套环境回填时，把这里改成**那次** DDL 执行完的时刻。
DDL_CHANGED_AT = "2026-11-05 11:30:00"


def judgments(conn) -> dict:
    """回填前后的判据值。方案 §4.4 的 a / b 两条。

    - **a**：代码写的列（UTC）与默认值写的列（CST）之间的**极值差**。
      回填前 ≈ 偏移秒数（28800），回填后 < 3600。
    - **b**：`updated_at` 与 `sysdate`（本地钟）的差。回填前贴墙上钟（< 3600），
      回填后差一个偏移（≈ 28800）。

    用极值而不是逐行配对：离线 8 小时的设备、或「长期没采到但被管理员改过」的设备
    天然有偏差，逐行判会把它们误判成回填失败。
    """
    q = lambda sql: conn.execute(text(sql)).scalar()          # noqa: E731
    return {
        "switches_rows": q("select count(*) from switches"),
        "switch_status_rows": q("select count(*) from switch_status"),
        "a_switches": q("select abs(datediff(ss, max(updated_at), max(last_collect_time))) from switches"),
        "a_status": q("select abs(datediff(ss, max(updated_at), max(observed_at))) from switch_status"),
        "b_switches": q("select abs(datediff(ss, max(updated_at), sysdate)) from switches"),
        "b_status": q("select abs(datediff(ss, max(updated_at), sysdate)) from switch_status"),
        "new_switches": q(f"select count(*) from switches where created_at > timestamp '{DDL_CHANGED_AT}'"),
        "backup_switches": q("select count(*) from all_tables where table_name = 'BAK_20261105_SWITCHES'"),
        "backup_status": q("select count(*) from all_tables where table_name = 'BAK_20261105_SWITCH_STATUS'"),
    }


def recent_writes(conn, window_sec: int = 300) -> dict:
    """最近 `window_sec` 秒内有没有采集写入。**回填必须在一个安静的窗口里跑。**

    `task_runs.started_at` 存的是 **UTC**，所以拿 Python 的 UTC 时间比，
    不能用 `sysdate`（那是本地钟，差 8 小时，永远查不到——2026-11-05 踩过）。

    **`since` 必须减窗口**：写成「现在」会让计数恒为 0，而 0 会被读成「安静窗口」——
    这正是最危险的一种错（回填与新写入交错）。
    """
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    since = now - timedelta(seconds=window_sec)
    row = conn.execute(
        text("select count(*) from task_runs where started_at > :since"),
        {"since": since},
    ).scalar()
    return {"window_sec": window_sec, "since": since, "task_runs_since": int(row or 0)}


def show(title: str, values: dict) -> None:
    print(f"\n--- {title} ---")
    for key, value in values.items():
        print(f"  {key:<22} {value}")
