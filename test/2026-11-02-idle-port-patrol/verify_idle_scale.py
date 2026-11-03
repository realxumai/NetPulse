#!/usr/bin/env python3
"""只读复核 §二十八 28.0 那批现场规模数字（**纯 SELECT，一行都不写**）。

为什么要现跑：评估正文里的数字之前是手打的查询结果，**没有留可复现的脚本**——
本仓库的纪律是「并排表里的每一个数都要有一手出处的脚本背书」。
顺带把两个容易混的「角色复核」口径算清楚：

- **宽口径**：`role='user'` 且**从未被 `port.role` 审计触达**的口（= 全部没逐口确认过的）；
- **窄口径**：在宽口径之上再加「此刻口上有终端」（`mac_count>0`）——**这才是 A4 的靶子**，
  因为闲置整改要的是「空口能不能关」，而 A4 复核要的是「有终端的口该不该被阻断」。

用法（用后端虚拟环境，它才有达梦驱动）：
    backend/.venv/bin/python test/2026-11-02-idle-port-patrol/verify_idle_scale.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))

from sqlalchemy import func, select  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402
from netpulse.models import (  # noqa: E402
    AuditLog,
    DeviceLedger,
    DeviceLocationHistory,
    Switch,
    SwitchPort,
)


def main() -> int:
    engine = make_engine(load_password())
    with engine.connect() as conn:
        by_role = dict(conn.execute(
            select(SwitchPort.role, func.count())
            .join(Switch, Switch.id == SwitchPort.switch_id)
            .where(Switch.is_active == True).group_by(SwitchPort.role)).all())  # noqa: E712
        print("在册端口按角色：", by_role, "合计", sum(by_role.values()))

        admin_down = dict(conn.execute(
            select(SwitchPort.role, func.count())
            .join(Switch, Switch.id == SwitchPort.switch_id)
            .where(Switch.is_active == True, SwitchPort.admin_status == "down")
            .group_by(SwitchPort.role)).all())  # noqa: E712
        print("admin_status=down：", admin_down, "合计", sum(admin_down.values()))

        oper_down = conn.execute(
            select(func.count()).select_from(SwitchPort)
            .join(Switch, Switch.id == SwitchPort.switch_id)
            .where(Switch.is_active == True, SwitchPort.oper_status == "down")).scalar()  # noqa: E712

        ledger_ports = {tuple(r) for r in conn.execute(
            select(DeviceLedger.current_switch_id, DeviceLedger.current_port_ifindex)
            .where(DeviceLedger.current_switch_id.is_not(None),
                   DeviceLedger.current_port_ifindex.is_not(None))).all()}
        history_ports = {tuple(r) for r in conn.execute(
            select(DeviceLocationHistory.switch_id, DeviceLocationHistory.port_ifindex)
            .where(DeviceLocationHistory.switch_id.is_not(None),
                   DeviceLocationHistory.port_ifindex.is_not(None))).all()}
        ever_seen = ledger_ports | history_ports
        print("台账在册端口数", len(ledger_ports), "位置历史端口数", len(history_ports))

        rows = conn.execute(
            select(SwitchPort.id, SwitchPort.switch_id, SwitchPort.port_ifindex,
                   SwitchPort.role, SwitchPort.admin_status, SwitchPort.mac_count)
            .join(Switch, Switch.id == SwitchPort.switch_id)
            .where(Switch.is_active == True, SwitchPort.oper_status == "down")).all()  # noqa: E712
        never_seen = [r for r in rows if (r[1], r[2]) not in ever_seen]
        never_seen_by_role = {}
        for r in never_seen:
            never_seen_by_role[r[3]] = never_seen_by_role.get(r[3], 0) + 1
        print("oper=down 合计", oper_down,
              "| 从未出现在台账与位置历史", len(never_seen), never_seen_by_role,
              "| 其中未 admin down（= 闲置候选）",
              sum(1 for r in never_seen if r[4] != "down"))

        up_no_mac = conn.execute(
            select(func.count()).select_from(SwitchPort)
            .join(Switch, Switch.id == SwitchPort.switch_id)
            .where(Switch.is_active == True, SwitchPort.oper_status == "up",
                   SwitchPort.mac_count == 0)).scalar()  # noqa: E712
        print("oper=up 但 mac_count=0：", up_no_mac)

        poe = dict(conn.execute(
            select(SwitchPort.poe_enabled, func.count())
            .join(Switch, Switch.id == SwitchPort.switch_id)
            .where(Switch.is_active == True).group_by(SwitchPort.poe_enabled)).all())
        print("poe_enabled 分布（None=从未写入）：", poe)

        role_audit = conn.execute(
            select(func.count(AuditLog.id), func.max(AuditLog.created_at),
                   func.min(AuditLog.created_at))
            .where(AuditLog.action == "port.role")).one()
        touched = set()
        for (tid,) in conn.execute(select(AuditLog.target_id)
                                   .where(AuditLog.action == "port.role")).all():
            # target_id 的形态是 "switch_id:port_ifindex"，不是 switch_ports.id
            if tid and ":" in tid:
                a, b = tid.split(":", 1)
                if a.isdigit() and b.isdigit():
                    touched.add((int(a), int(b)))
        print("port.role 审计行数", role_audit[0], "首次", role_audit[2], "最近", role_audit[1],
              "| 去重 (switch_id, ifindex)", len(touched))

        user_rows = conn.execute(
            select(SwitchPort.switch_id, SwitchPort.port_ifindex, SwitchPort.mac_count)
            .join(Switch, Switch.id == SwitchPort.switch_id)
            .where(Switch.is_active == True, SwitchPort.role == "user")).all()  # noqa: E712
        untouched = [r for r in user_rows if (r[0], r[1]) not in touched]
        print("role=user 合计", len(user_rows),
              "| 宽口径（从未被 port.role 触达）", len(untouched),
              "| 窄口径（且此刻 mac_count>0）", sum(1 for r in untouched if (r[2] or 0) > 0))

        # 固件白名单覆盖：**从 checks.py 的实际 frozenset 读，不凭印象**（V7 §5.6）
        from netpulse.checks import MAX_BLOCKS_PER_SWITCH_PER_ROUND, SHUTDOWN_TESTED_FIRMWARES
        fw = dict(conn.execute(
            select(Switch.firmware_version, func.count())
            .where(Switch.is_active == True).group_by(Switch.firmware_version)  # noqa: E712
        ).all())
        total_switch = sum(fw.values())
        covered = sum(n for v, n in fw.items() if v in SHUTDOWN_TESTED_FIRMWARES)
        print("在册交换机", total_switch, "| 固件种类", len(fw),
              "| 白名单条数", len(SHUTDOWN_TESTED_FIRMWARES),
              "| 固件在白名单内的台数", covered,
              "| 单台单轮上限", MAX_BLOCKS_PER_SWITCH_PER_ROUND)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
