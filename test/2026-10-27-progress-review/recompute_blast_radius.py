"""N1-1 后半段：用**本轮新鲜事件**重算 apply 影响面。

与 10-27 那份评估里的 §六 相比，这次的区别只有一个但很关键：
**输入换成 02:35:15 这一轮的 settlement 结果**，而不是 18 小时前的旧快照。

两个情景都跑：
  A 现状 —— 5 条策略全 `enabled=0`，dry_run 下应当一条都不下发（对照组）。
  B 最激进 —— 5 条全启用 + 每台再各加一条 switch 级 shutdown。

注意：`detection_events` 里的 unauthorized **已经过白名单过滤**
（`settle()` 里 `if mac not in allowed` 才落事件），所以这里不需要再去一遍白名单；
反过来，若在这里再过滤一次，就是在重复消费一个已经消费过的判据。
"""

from __future__ import annotations

import collections
import copy
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import select, text  # noqa: E402

from netpulse import db, main, models  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.enforce_plan import plan_round  # noqa: E402
from netpulse.services import latest_config_block_names  # noqa: E402
from netpulse.settlement import PortState  # noqa: E402

ROUND = "2026-10-27 02:35:15.203327"


def main_() -> None:
    engine = make_engine(main.load_password())
    with db.Session(engine) as s:
        switches = list(s.scalars(select(models.Switch)))
        ports = list(s.scalars(select(models.SwitchPort)))
        policies = list(s.scalars(select(models.BlockPolicy)))
        name_of = {x.id: x.name for x in switches}

        rows = s.execute(text("""
            select event_type, mac_address, switch_id, port_ifindex, port_name, port_role
            from detection_events where created_at = :t
              and event_type = 'unauthorized'
        """), {"t": ROUND}).all()
        events = [
            {"event_type": "unauthorized", "mac": r[1], "switch_id": r[2],
             "port_ifindex": r[3], "port_name": r[4]}
            for r in rows
        ]
        print(f"本轮 unauthorized 事件 {len(events)} 条，独立 MAC {len({e['mac'] for e in events})}")

        keyed = {
            (p.switch_id, p.port_ifindex): PortState(
                switch_id=p.switch_id, port_ifindex=p.port_ifindex, role=p.role,
                mac_count_threshold=getattr(p, "mac_count_threshold", 5),
                suspect_cascade=getattr(p, "suspect_cascade", False),
                enforce_suppressed=getattr(p, "enforce_suppressed", False),
                link_type=p.link_type, allowed_vlans=p.allowed_vlans,
            ) for p in ports
        }
        exempt = {x.id for x in switches if getattr(x, "admission_exempt", False)}
        cfg = {}
        for x in switches:
            try:
                cfg[x.id] = frozenset(latest_config_block_names(s, x.id) or [])
            except Exception:
                cfg[x.id] = frozenset()

        def run(pols, label):
            plan = plan_round(events, ports=keyed, policies=pols, open_blocks={},
                              block_effect={}, drift_announced=set(),
                              admission_exempt=exempt, config_names=cfg)
            dist = collections.Counter((d.kind, d.reason) for d in plan.decisions)
            queued = [d for d in plan.decisions if d.kind == "enqueue"]
            print(f"\n=== {label} ===")
            for (kind, reason), n in dist.most_common():
                print(f"  {n:5}  {kind:10} {reason}")
            print(f"  => 将下发端口 {len(queued)} 个，涉及 {len({d.switch_id for d in queued})} 台")
            return queued

        polsA = [copy.copy(p) for p in policies]
        for p in polsA:
            p.enabled = True
        run(polsA, "情景 A：现有 5 条策略全部启用（scope 全是 port）")

        polsB = [copy.copy(p) for p in policies]
        for p in polsB:
            p.enabled = True
        for x in switches:
            polsB.append(models.BlockPolicy(
                id=900000 + x.id, switch_id=x.id, port_ifindex=None,
                scope_type="switch", action="shutdown", enabled=True,
                max_consecutive_false=3))
        queued = run(polsB, "情景 B：5 条全启用 + 每台一条 switch 级 shutdown（最激进）")

        if queued:
            print("\n  明细：")
            for d in queued[:30]:
                print(f"    {name_of.get(d.switch_id, d.switch_id):26} {str(d.port_name):26} {d.mac} {d.action_taken}")
            per = collections.Counter(name_of.get(d.switch_id, d.switch_id) for d in queued)
            print("\n  按台分布：")
            for k, v in per.most_common():
                print(f"    {v:3}  {k}")

        # 失败台在候选里的占比：2797/2813/2878 本轮没采到，它们的 MAC 不在 events 里
        failed = {2797, 2813, 2878}
        print(f"\n本轮采集失败 {len(failed)} 台：{sorted(failed)}")
        print("  这些台的 MAC 本轮没进事件，所以上面的口径对它们是**低估**的。")
        for sid in sorted(failed):
            n = s.execute(text(
                "select count(*) from device_ledger where current_switch_id = :s"),
                {"s": sid}).scalar()
            pn = s.execute(text(
                "select count(*) from switch_ports where switch_id = :s and role = 'user'"),
                {"s": sid}).scalar()
            print(f"    {sid} {name_of.get(sid,'')}: 台账指向它 {n} 个 MAC，user 口 {pn} 个")


if __name__ == "__main__":
    main_()
