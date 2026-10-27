"""只读盘点：把决定投产顺序的数从库里现查一遍。不连设备、不写库。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path("D:/test/NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import text  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: E402,F401

pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
engine = make_engine(pwd)

Q = [
    ("端口角色 x 人工确认", """
        select p.role,
               count(*) total,
               sum(case when not exists (
                     select 1 from audit_logs a
                      where a.action='port.role' and a.switch_id=p.switch_id
                        and a.port_ifindex=p.port_ifindex) then 0 else 1 end) confirmed,
               sum(case when p.mac_count > 0 and not exists (
                     select 1 from audit_logs a
                      where a.action='port.role' and a.switch_id=p.switch_id
                        and a.port_ifindex=p.port_ifindex) then 1 else 0 end) p1_pending
        from switch_ports p group by p.role order by total desc"""),
    ("白名单 x 台账定位", """
        select count(*) total,
               sum(case when l.current_switch_id is not null then 1 else 0 end) located,
               sum(case when l.ip_address is not null then 1 else 0 end) with_ip,
               sum(case when l.hostname is not null then 1 else 0 end) with_hostname
        from whitelists w left join device_ledger l on l.mac_address = w.mac_address"""),
    ("台账", "select count(*), sum(case when current_switch_id is not null then 1 else 0 end) from device_ledger"),
    ("最近 10 轮耗时", """
        select started_at, round(datediff(ss, started_at, finished_at), 1) secs, status
        from task_runs where task_name like 'collect%' and finished_at is not null
        order by id desc limit 10"""),
    ("策略", "select id, enabled, scope, action from block_policies order by id"),
    ("阻断记录", "select id, mac_address, port_name, action_taken, result, released from block_records order by id"),
    ("事件 近3天", """
        select event_type, count(*) events, count(distinct mac_address) macs
        from detection_events where created_at > dateadd(day, -3, now())
        group by event_type order by events desc"""),
    ("端口闸门分布(user)", """
        select sum(case when oper_status='up' then 1 else 0 end) up_n,
               sum(case when suspect_cascade=1 then 1 else 0 end) cascade_n,
               sum(case when link_type='trunk' then 1 else 0 end) trunk_n,
               sum(case when voice_vlan is not null then 1 else 0 end) voice_n,
               count(*) total
        from switch_ports where role='user'"""),
    ("最近位置历史", """
        select change_type, count(*) c from device_location_history
        where changed_at > dateadd(day, -3, now()) group by change_type order by c desc"""),
]

with engine.connect() as conn:
    for name, sql in Q:
        print(f"\n== {name} ==")
        try:
            rows = conn.execute(text(sql)).fetchall()
            if not rows:
                print("  (空)")
            for r in rows:
                print("  ", " | ".join("NULL" if v is None else str(v) for v in r))
        except Exception as exc:  # noqa: BLE001
            print("  查询失败:", type(exc).__name__, str(exc)[:180])
