"""临时把一台设备的探测时间改到 N 天前，验证「超期标黄」真的会触发。

改完立刻 `restore` 还原。**只动 mac_source_checked_at 一列**，其余一律不碰。

注意：不要用达梦的 `ADD_MONTHS`——它减的是**月**不是天。曾经写成
`ADD_MONTHS(SYSDATE, -40)` 结果落到 2023-06-13、1218 天前，测试照样「通过」，
但验的根本不是 40 天这个场景。日期在 Python 侧算好再当参数传进去。
"""
import datetime
import pathlib
import sys

sys.path.insert(0, r"D:\test\NetPulse\backend")
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

SWITCH_ID = 406
DAYS = 40

# 该设备当前的探测时间原值，restore 时用它
SAVED_AT = "2026-10-13 00:28:31.035078"

ROOT = pathlib.Path(r"D:\test\NetPulse")
eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())


def set_at(stamp: datetime.datetime) -> str:
    with Session(eng) as s:
        s.execute(text("UPDATE switches SET mac_source_checked_at = :t WHERE id = :i"),
                  {"t": stamp.strftime("%Y-%m-%d %H:%M:%S"), "i": SWITCH_ID})
        s.commit()
        got = s.execute(text("SELECT mac_source_checked_at FROM switches WHERE id = :i"),
                        {"i": SWITCH_ID}).scalar_one()
    return str(got)


def main() -> int:
    now = datetime.datetime.now()
    target = now - datetime.timedelta(days=DAYS)
    print(f"原探测时间: {SAVED_AT}")
    print(f"改后: {set_at(target)}  ({DAYS} 天前，实际差 {(now - target).days} 天)")
    print("\n接着跑 node check_stale_probe.js，然后执行本脚本 restore 还原。")
    return 0


def restore() -> int:
    with Session(eng) as s:
        s.execute(text("UPDATE switches SET mac_source_checked_at = :t WHERE id = :i"),
                  {"t": SAVED_AT, "i": SWITCH_ID})
        s.commit()
        got = s.execute(text("SELECT mac_source_checked_at FROM switches WHERE id = :i"),
                        {"i": SWITCH_ID}).scalar_one()
    print(f"已还原: {got}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "restore":
        raise SystemExit(restore())
    raise SystemExit(main())
