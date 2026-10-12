"""临时探针：清掉 probe_flows 上一轮留下的测试行，便于重复跑验证。用后即删。"""

from pathlib import Path

from sqlalchemy import text

from netpulse.db import make_engine
from netpulse.dm_dialect import DMDialect  # noqa: F401

MAC = "aa:bb:cc:81:00:05"
IP = "10.255.9.11"

pw = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip()
engine = make_engine(pw)
with engine.begin() as conn:
    conn.execute(text(
        "delete from whitelist_bindings where whitelist_id in "
        "(select id from whitelists where mac_address = :m)"), {"m": MAC})
    conn.execute(text("delete from whitelists where mac_address = :m"), {"m": MAC})
    conn.execute(text(
        "delete from switch_ports where switch_id in "
        "(select id from switches where ip_address = :i)"), {"i": IP})
    conn.execute(text("delete from device_ledger where current_switch_id in "
                      "(select id from switches where ip_address = :i)"), {"i": IP})
    conn.execute(text("delete from switches where ip_address = :i"), {"i": IP})
    # audit_logs 是留存流水，不删——重复跑验证只是多几行，删了反而破坏审计留存。
    n = conn.execute(text("select count(*) from switches")).scalar()
    w = conn.execute(text("select count(*) from whitelists")).scalar()
    a = conn.execute(text("select count(*) from audit_logs")).scalar()
    print("switches 剩余:", n, "| whitelists 剩余:", w, "| audit_logs:", a)
