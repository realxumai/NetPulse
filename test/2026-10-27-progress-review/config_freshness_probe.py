"""链路字段（配置态）新鲜度与风险规模盘点 —— 只读。"""

import sys

sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import text

from netpulse import db, main
from netpulse.dm_dialect import DMDialect  # noqa: F401

Q = {
    "在册设备": "select count(*) from switches where is_active=1",
    "有配置备份的设备": "select count(distinct switch_id) from config_backups",
    "备份总数": "select count(*) from config_backups",
    "备份年龄分布": """
        select case when m is null then '0 无备份'
                    when datediff(ss, m, current_timestamp) < 86400 then '1 小于1天'
                    when datediff(ss, m, current_timestamp) < 604800 then '2 1-7天'
                    else '3 大于7天' end as bucket, count(*) as n
        from (select w.id,
                     (select max(b.created_at) from config_backups b where b.switch_id=w.id) m
              from switches w where w.is_active=1) t
        group by case when m is null then '0 无备份'
                      when datediff(ss, m, current_timestamp) < 86400 then '1 小于1天'
                      when datediff(ss, m, current_timestamp) < 604800 then '2 1-7天'
                      else '3 大于7天' end
        order by 1""",
    "user 且 link 空/access 且 mac 1-5": "select count(*) from switch_ports where role='user' and (link_type is null or link_type='access') and mac_count between 1 and 5",
    "user 且 link 空/access 且 mac >5": "select count(*) from switch_ports where role='user' and (link_type is null or link_type='access') and mac_count > 5",
    "link_type=trunk/hybrid 的口": "select link_type, count(*) from switch_ports where link_type in ('trunk','hybrid') group by link_type",
    "其中 role=user（配置 trunk 但人标 user）": "select switch_id, port_name, link_type from switch_ports where role='user' and link_type in ('trunk','hybrid') fetch first 8 rows only",
    "3172 最新备份时间": "select id, created_at from config_backups where switch_id=3172 order by id desc fetch first 1 rows only",
    "3172 端口 link_type 分布": "select link_type, count(*) from switch_ports where switch_id=3172 group by link_type",
}

engine = db.make_engine(main.load_password())
with db.Session(engine) as s:
    for label, sql in Q.items():
        try:
            rows = s.execute(text(sql)).all()
            if len(rows) == 1 and len(rows[0]) == 1:
                print(f"{label}: {rows[0][0]}")
            else:
                print(f"{label}:")
                for r in rows:
                    print("   ", tuple(r))
        except Exception as exc:                                   # noqa: BLE001
            print(f"{label}: ERR {type(exc).__name__} {str(exc)[:90]}")
