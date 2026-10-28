"""只读：192.127.241.27 的端口数据「各列有多新」。

不改库、不连设备。回答：这台交换机上，端口相关的每一列分别由谁写、
最后一次写是什么时候、现在有多少列是「没人再刷新」的。
"""

from __future__ import annotations

import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import select, text  # noqa: E402

from netpulse import db, main, models  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

IP = "192.127.241.27"


def p(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def main_() -> None:
    engine = db.make_engine(main.load_password())
    now = datetime.now()
    with db.Session(engine) as s:
        sw = s.scalars(
            select(models.Switch).where(models.Switch.ip_address == IP)
        ).first()
        if sw is None:
            print(f"库里没有 {IP}")
            return
        sid = int(sw.id)

        p(f"1. 交换机 {sw.name} / {sw.ip_address} (id={sid})")
        print(f"  firmware      : {sw.model} / {sw.firmware_version}")
        print(f"  last_collect  : {_local(sw.last_collect_time)} (本地)  "
              f"距今 {_age(sw.last_collect_time, now)}")
        print(f"  last_backup   : {_local(sw.last_backup_time)} (本地)  "
              f"距今 {_age(sw.last_backup_time, now)}")

        p("2. 端口行的时间分布（last_poll_time 由每轮 SNMP 刷新）")
        ports = s.scalars(
            select(models.SwitchPort).where(models.SwitchPort.switch_id == sid)
        ).all()
        print(f"  端口行数: {len(ports)}")
        ages = Counter()
        for row in ports:
            ages[_bucket(row.last_poll_time, now)] += 1
        for bucket, n in sorted(ages.items()):
            print(f"  {bucket:<28} {n:>4}")

        p("3. link_type 覆盖（只有备份配置时才刷新）")
        lt = Counter(_v(row.link_type) for row in ports)
        for k, n in sorted(lt.items(), key=lambda x: -x[1]):
            print(f"  link_type={k:<14} {n:>4}")
        null_lt = [r for r in ports if not _v(r.link_type)]
        print(f"  link_type 为空: {len(null_lt)} 个"
              f"（默认 access 或从没备份过，两者在库里长得一样）")

        p("4. 三个有终端的口的现场（admin / oper / mac_count / role）")
        for name in ("GigabitEthernet0/0/1", "GigabitEthernet0/0/2",
                     "GigabitEthernet0/0/3"):
            row = next((r for r in ports if r.port_name == name), None)
            if row is None:
                print(f"  {name}: 库里没有这一行")
                continue
            print(f"  {name}: admin={row.admin_status} oper={row.oper_status} "
                  f"macs={row.mac_count} role={row.role} "
                  f"link={_v(row.link_type)} poll={row.last_poll_time}")

        p("5. 配置备份：最近 5 份（checksum 变了才插行）")
        rows = s.scalars(
            select(models.ConfigBackup)
            .where(models.ConfigBackup.switch_id == sid)
            .order_by(models.ConfigBackup.id.desc())
            .limit(5)
        ).all()
        for row in rows:
            print(f"  id={row.id:<6} {row.created_at}  {row.size_bytes}B  "
                  f"{row.checksum[:16]}…")
        print(f"  共 {len(rows)} 份（最多列 5 份）")

        p("6. 端口角色审计：role 由人/审计写入，采集不写")
        from sqlalchemy import func
        rows = s.execute(
            select(models.AuditLog.action, func.count(models.AuditLog.id),
                   func.max(models.AuditLog.created_at))
            .where(models.AuditLog.target_type == "switch_port",
                   models.AuditLog.target_id == str(sid))
            .group_by(models.AuditLog.action)
        ).all()
        if not rows:
            print("  没有 switch_port 相关审计行")
        for action, n, last in rows:
            print(f"  {action:<24} {n:>4}  最近 {last}")
        for action in ("port.role", "config.backup", "switch.probe_mac_source"):
            n = s.execute(
                select(func.count(models.AuditLog.id))
                .where(models.AuditLog.action == action)
            ).scalar()
            print(f"  全库 {action:<26} 审计行 {n}")


def _v(x):
    return (x or "").strip()


def _age(ts, now):
    if ts is None:
        return "从来没有"
    ts = _local(ts)
    delta = now - ts
    sec = int(delta.total_seconds())
    if sec < 0:
        return "未来时间?"
    if sec < 120:
        return f"{sec} 秒"
    if sec < 7200:
        return f"{sec // 60} 分钟"
    if sec < 172800:
        return f"{sec // 3600} 小时"
    return f"{sec // 86400} 天"


def _local(ts):
    """库里是 naive UTC（`db.utcnow`），换算成本地时间再算年龄。"""
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone().replace(tzinfo=None)


def _bucket(ts, now):
    if ts is None:
        return "从来没有采过"
    ts = _local(ts)
    sec = int((now - ts).total_seconds())
    if sec < 300:
        return "5 分钟内"
    if sec < 3600:
        return "1 小时内"
    if sec < 86400:
        return "1 天内"
    if sec < 604800:
        return "1 周内"
    if sec < 2592000:
        return "1 月内"
    return "超过 1 个月"


if __name__ == "__main__":
    main_()
