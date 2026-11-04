"""达梦写放大基准：临时表，用来量「一条语句一次往返」到底多贵。

**只动自己建的临时表 `NP_CAP_BENCH`，用完即删**；不碰任何业务表。
放在 test/ 下是因为它不构成产品结论，只是「为什么单台轮询要 130 秒」的一把尺子。

用法：
    cd backend && PYTHONPATH=. .venv/bin/python ../test/2026-11-04-capacity-plan/bench_db.py
"""

import time

from sqlalchemy import text
from sqlalchemy.orm import Session

from netpulse.db import make_engine
from netpulse.main import load_password

ROWS = 300
DDL = """
create table NP_CAP_BENCH (
  id integer not null,
  mac varchar(64),
  miss integer,
  status varchar(32),
  port integer,
  primary key (id)
)
"""


def timed(label, fn):
    began = time.monotonic()
    fn()
    took = time.monotonic() - began
    print(f"{label:46s} {took:7.2f}s  ({took / ROWS * 1000:6.2f} ms/行)")
    return took


def main() -> int:
    engine = make_engine(load_password())
    with Session(engine) as s:
        s.execute(text("drop table if exists NP_CAP_BENCH"))
        s.execute(text(DDL))
        s.commit()

        def seed():
            s.execute(text("insert into NP_CAP_BENCH (id, mac, miss, status, port) "
                           "values (:i, :m, 0, 'online', 1)"),
                      [{"i": i, "m": f"aa:bb:cc:{i:08x}"} for i in range(ROWS)])
            s.commit()
        timed("executemany INSERT 300 行（一条 SQL 带参数列）", seed)

        def per_row_update():
            for i in range(ROWS):
                s.execute(text("update NP_CAP_BENCH set miss = :v where id = :i"),
                          {"v": i % 5, "i": i})
            s.commit()
        timed("逐条 UPDATE 提交一次（300 次 execute）", per_row_update)

        def batch_update():
            s.execute(text("update NP_CAP_BENCH set miss = :v where id = :i"),
                      [{"v": i % 7, "i": i} for i in range(ROWS)])
            s.commit()
        timed("executemany UPDATE 300 行（一次 execute）", batch_update)

        def per_row_select():
            for i in range(ROWS):
                s.execute(text("select id from NP_CAP_BENCH where id = :i"), {"i": i})
        timed("逐条 SELECT 300 次（端口循环的形状）", per_row_select)

        def identity_cost():
            for i in range(ROWS):
                s.execute(text("insert into NP_CAP_BENCH (id, mac, miss, status, port) "
                               "values (:i, 'x', 0, 'online', 1)"), {"i": ROWS + i})
                s.execute(text("select @@IDENTITY"))
            s.commit()
        timed("INSERT + @@IDENTITY（ORM postfetch 的形状）", identity_cost)

        s.execute(text("drop table NP_CAP_BENCH"))
        s.commit()
    engine.dispose()
    print("\n临时表已删除")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
