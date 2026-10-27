"""只读体检：192.127.241.27 能不能当试点台。

不改库、不连设备。只回答四件事：
  1. 这台是谁（型号/固件/角色/是否已豁免）
  2. 它身上现在挂什么（端口角色、终端、白名单 MAC、未授权事件）
  3. 关它的口会不会伤到别的设备（上联 / LLDP 邻居）
  4. 它是否落在固件闸门内、是否已有策略 / 阻断历史
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import select, text  # noqa: E402

from netpulse import db, main, models  # noqa: E402
from netpulse.checks import SHUTDOWN_TESTED_FIRMWARES  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

IP = "192.127.241.27"
SUSPECT_MAC = "00:2b:67:cf:24:52"


def p(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def main_() -> None:
    engine = db.make_engine(main.load_password())
    with db.Session(engine) as s:
        sw = s.scalars(select(models.Switch).where(models.Switch.ip_address == IP)).first()
        if sw is None:
            print(f"库里没有 {IP}")
            return
        sid = sw.id

        p("1. 设备台账")
        info = {
            "id": sw.id, "name": sw.name, "ip": sw.ip_address, "model": sw.model,
            "firmware": sw.firmware_version, "vendor": sw.vendor,
            "status": sw.status, "is_active": sw.is_active, "is_top": sw.is_top,
            "admission_exempt": sw.admission_exempt, "mac_source": sw.mac_source,
            "last_collect_time": str(sw.last_collect_time),
            "firmware_in_gate": (sw.firmware_version or "") in SHUTDOWN_TESTED_FIRMWARES,
            "ssh_profile_id": sw.ssh_profile_id, "snmp_profile_id": sw.snmp_profile_id,
        }
        print(json.dumps(info, ensure_ascii=False, indent=2, default=str))

        p("2. 端口角色分布")
        for role, n in s.execute(text(
                "select role, count(*) from switch_ports where switch_id=:s group by role"),
                {"s": sid}).all():
            print(f"  {role:10} {n}")

        p("3. 只有 up 的、以及有 MAC 的端口（试点只会看这些）")
        rows = s.execute(text("""
            select port_ifindex, port_name, description, role, oper_status, link_type,
                   access_vlan, mac_count, mac_count_threshold, suspect_cascade,
                   enforce_suppressed, precheck_status
            from switch_ports where switch_id = :s
              and (oper_status = 'up' or mac_count > 0 or role <> 'user')
            order by port_ifindex
        """), {"s": sid}).all()
        print(f"  {'ifx':>4} {'port':26} {'role':8} {'op':4} {'mac':>3} {'th':>3} "
              f"{'link':7} {'supp':5} {'pre':8} desc")
        for r in rows:
            print(f"  {r[0]:>4} {r[1]:26} {r[3]:8} {r[4]:4} {r[7]:>3} {r[8]:>3} "
                  f"{str(r[5]):7} {str(r[10]):5} {str(r[11]):8} {r[2] or ''}")

        p("4. 台账定位在这台上的终端")
        rows = s.execute(text("""
            select l.mac_address, l.current_port_name, l.status, l.ip_address,
                   l.vendor_oui, l.device_type, l.hostname,
                   (select count(*) from whitelists w where w.mac_address = l.mac_address) as wl
            from device_ledger l where l.current_switch_id = :s
            order by wl, l.mac_address
        """), {"s": sid}).all()
        print(f"  共 {len(rows)} 条")
        print(f"  {'mac':18} {'port':24} {'wl':2} {'ip':16} vendor / type / host")
        for r in rows[:40]:
            print(f"  {r[0]:18} {str(r[1]):24} {'Y' if r[7] else 'N':2} {str(r[3] or ''):16} "
                  f"{r[4] or ''} / {r[5] or ''} / {r[6] or ''}")

        p(f"5. 那个反复出现在 GE0/0/1 的 MAC：{SUSPECT_MAC}")
        for sql, label in [
            ("select count(*) from whitelists where mac_address=:m", "白名单命中"),
            ("select count(*) from whitelist_bindings where mac_address=:m", "白名单绑定行"),
            ("select count(*) from device_ledger where mac_address=:m", "台账有记录"),
        ]:
            t = text(sql) if "bindings" not in sql else text(sql)
            try:
                print(f"  {label}: {s.execute(t, {'m': SUSPECT_MAC}).scalar()}")
            except Exception as exc:  # noqa: BLE001
                print(f"  {label}: 查询失败 {str(exc)[:60]}")
        rows = s.execute(text("""
            select ip_address, vendor_oui, device_type, hostname, current_switch_id,
                   current_port_name, status, is_authorized, first_seen, last_seen
            from device_ledger where mac_address = :m
        """), {"m": SUSPECT_MAC}).all()
        for r in rows:
            print(f"  台账: ip={r[0]} oui={r[1]} type={r[2]} host={r[3]} "
                  f"at={r[4]}/{r[5]} status={r[6]} authorized={r[7]}")
            print(f"        first_seen={r[8]} last_seen={r[9]}")

        p("6. 未授权事件（本机，按轮）")
        rows = s.execute(text("""
            select created_at, event_type, port_name, mac_address
            from detection_events where switch_id = :s
            order by created_at desc
        """), {"s": sid}).all()
        print(f"  全部事件 {len(rows)} 条，最近 12 条：")
        for r in rows[:12]:
            print(f"  {str(r[0])[:19]} {r[1]:14} {str(r[2]):24} {r[3]}")

        p("7. 拓扑：LLDP 邻居 / 谁把它当上联")
        rows = s.execute(text("""
            select n.local_port_ifindex, n.remote_sys_name, n.remote_port_desc,
                   n.remote_chassis_id, n.matched_switch_id, n.collected_at
            from lldp_neighbors n where n.switch_id = :s
        """), {"s": sid}).all()
        print(f"  本机 LLDP 邻居 {len(rows)} 条")
        for r in rows:
            print(f"  local_ifx={r[0]} -> {r[1]} / {r[2]} chassis={r[3]} matched={r[4]}")

        rows = s.execute(text("""
            select n.switch_id, sw.name, sw.ip_address, n.local_port_ifindex,
                   n.remote_sys_name, n.remote_port_desc
            from lldp_neighbors n join switches sw on sw.id = n.switch_id
            where n.matched_switch_id = :s
        """), {"s": sid}).all()
        print(f"  其它设备认为它是对端的 {len(rows)} 条")
        for r in rows:
            print(f"  {r[1]} ({r[2]}) ifx={r[3]} -> {r[4]} / {r[5]}")

        p("8. 策略 / 阻断记录")
        pols = s.scalars(select(models.BlockPolicy).where(models.BlockPolicy.switch_id == sid)).all()
        print(f"  策略 {len(pols)} 条")
        for x in pols:
            print(f"  id={x.id} scope={x.scope_type} port={x.port_ifindex} "
                  f"action={x.action} enabled={x.enabled}")
        rows = s.execute(text("""
            select id, port_name, action_taken, result, mac_address, released, created_at
            from block_records where switch_id = :s order by id desc
        """), {"s": sid}).all()
        print(f"  阻断记录 {len(rows)} 条")
        for r in rows[:10]:
            print(f"  {r[0]} {str(r[1]):22} {str(r[2]):10} {str(r[3]):16} "
                  f"{r[4]} released={r[5]} {str(r[6])[:19]}")

        p("9. 是否在 N1-3 候选清单里")
        cand = Path(r"D:\test\NetPulse\test\2026-10-27-progress-review\dry_run_candidate_list.json")
        if cand.exists():
            data = json.loads(cand.read_text(encoding="utf-8"))
            hit = [d for d in data.get("detail", []) if d.get("switch_ip") == IP]
            print(f"  候选端口 {len(hit)} 个")
            for d in hit:
                print(f"  {d['port_name']} role={d['port_role']} mac={d['mac']} "
                      f"sendable={d['sendable']}")
                print(f"    {d['cmds']}")


if __name__ == "__main__":
    main_()
