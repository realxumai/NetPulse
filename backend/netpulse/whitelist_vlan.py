"""白名单授权 VLAN 的初始化（2026-11-19，隔离 VLAN 改造 P1）。

**默认只读预演**。它把「白名单行的当前位置」按七类判据归格，只有明确可解析的
access/默认 access 终端口才会写 `authorized_vlan`：

    observed_filled       在线 + 配置证据新鲜
    observed_stale_filled 离线或证据超龄，值保留但不冒充实时
    manual_skipped        已是人工值，任何模式都不覆盖
    no_ledger_or_port     没有台账行 / 没有位置 / 端口表没有这一行
    vlan_unknown          access_vlan 为空，不猜 1
    non_terminal          trunk/hybrid/上联/下联/管理/话机/AP/trusted/聚合口
    no_config_evidence    有 VLAN 值但从未有过配置备份

另有一个 `already_set`：默认模式下已有 observed 值不重写；`--refresh-observed`
才刷新非 manual 行。它不属于七类数据判据，单独计数，避免把「没动」混成「没数据」。

## 为什么不用 `device_ledger.status` 单独下结论

`access_vlan` 只在整份配置刷新时由 `services.apply_link_fields()` 回写，没有列级
时间戳。能说明「这个值来自哪一刻的设备配置」的只有该台 `switches.last_backup_time`。
所以在线但没有配置证据的台不写；离线但证据新鲜的台也只能写 `observed_stale`。

## 为什么端口谓词要宽于「只排除 trunk/hybrid/uplink/downlink」

`management` / `phone` / `ap` / `trusted` 和聚合口都不是终端接入口。窄谓词会把
它们放进授权 VLAN，恢复隔离时就会把终端送进一个本不该承载终端的 VLAN。
判据直接复用 `settlement.is_terminal_place`（角色 + 聚合口名），再显式收紧到
`role in ('user', 'unknown')`，不另写一份角色白名单。

**2026-12-02 起页面也有写入口**（`POST /api/v1/whitelists/vlan-init/apply`）：
页面与 CLI 共用 `apply_position()` 这一个落库入口，判据与审计完全一致；
页面的「确认」是请求体 `confirm: true` 加界面二次确认，不另开一套规则。

用法：

    backend/.venv/bin/python -m netpulse.whitelist_vlan
    backend/.venv/bin/python -m netpulse.whitelist_vlan --confirm YES
    backend/.venv/bin/python -m netpulse.whitelist_vlan --refresh-observed --confirm YES
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from . import db
from .models import AuditLog, DeviceLedger, Switch, SwitchPort, Whitelist
from .services import WHITELIST_VLAN_FRESH_DAYS
from .settlement import is_terminal_place

FILL_ONLINE = "observed_filled"
FILL_STALE = "observed_stale_filled"
MANUAL_SKIPPED = "manual_skipped"
NO_LOCATION = "no_ledger_or_port"
VLAN_UNKNOWN = "vlan_unknown"
NON_TERMINAL = "non_terminal"
NO_EVIDENCE = "no_config_evidence"
ALREADY_SET = "already_set"

CATEGORIES = (
    FILL_ONLINE,
    FILL_STALE,
    MANUAL_SKIPPED,
    NO_LOCATION,
    VLAN_UNKNOWN,
    NON_TERMINAL,
    NO_EVIDENCE,
    ALREADY_SET,
)

_TERMINAL_ROLES = frozenset({"user", "unknown"})
# 显式列出非终端角色，便于报告时说明原因；`is_terminal_place` 仍负责聚合口名。
_EXCLUDED_ROLES = frozenset({"trusted", "phone", "ap", "management", "uplink", "downlink"})


@dataclass(frozen=True)
class Decision:
    whitelist_id: int
    mac: str
    category: str
    write: bool
    vlan: int | None
    source: str | None
    observed_at: datetime | None
    before: int | None
    detail: str


@dataclass
class Plan:
    decisions: list[Decision] = field(default_factory=list)

    @property
    def writes(self) -> list[Decision]:
        return [item for item in self.decisions if item.write]

    def counts(self) -> dict[str, int]:
        counts = {name: 0 for name in CATEGORIES}
        for item in self.decisions:
            counts[item.category] = counts.get(item.category, 0) + 1
        return counts


def _naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        from datetime import timezone

        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _blank(value: str | None) -> bool:
    return value is None or str(value).strip() == ""


def classify(
    *,
    whitelist_id: int,
    mac: str,
    before: int | None,
    vlan_source: str | None,
    ledger_status: str | None,
    current_switch_id: int | None,
    current_port_ifindex: int | None,
    port_id: int | None,
    port_role: str | None,
    port_name: str | None,
    link_type: str | None,
    allowed_vlans: str | None,
    access_vlan: int | None,
    last_backup_time: datetime | None,
    now: datetime,
    refresh_observed: bool = False,
) -> Decision:
    """纯判定：一份事实进，一个归格 + 是否写库出。不碰数据库。"""

    def decided(category: str, write: bool = False, *, source: str | None = None,
                observed_at: datetime | None = None, detail: str = "") -> Decision:
        return Decision(whitelist_id, mac, category, write, access_vlan, source,
                        observed_at, before, detail)

    if vlan_source == "manual":
        return decided(MANUAL_SKIPPED, detail="人工值不覆盖")
    if not current_switch_id or not current_port_ifindex or port_id is None:
        return decided(NO_LOCATION, detail="台账没有位置或端口表没有这一行")
    role = port_role or "unknown"
    if role in _EXCLUDED_ROLES or role not in _TERMINAL_ROLES:
        return decided(NON_TERMINAL, detail=f"role={role}")
    if not is_terminal_place(role=role, port_name=port_name):
        return decided(NON_TERMINAL, detail=f"聚合/干道口 {port_name or '?'}")
    if not _blank(link_type) and str(link_type).lower() != "access":
        return decided(NON_TERMINAL, detail=f"link_type={link_type}")
    if not _blank(allowed_vlans):
        return decided(NON_TERMINAL, detail="带 trunk/hybrid 放行列表")
    if access_vlan is None:
        return decided(VLAN_UNKNOWN, detail="access_vlan 为空")
    backup_at = _naive(last_backup_time)
    if backup_at is None:
        return decided(NO_EVIDENCE, detail="该台从未有配置备份")
    if before is not None and not refresh_observed:
        return decided(ALREADY_SET, detail=f"已有 {vlan_source or 'unknown'} 值，未加 --refresh-observed")
    stale = backup_at < (now - timedelta(days=WHITELIST_VLAN_FRESH_DAYS))
    offline = (ledger_status or "") != "online"
    if stale or offline:
        reason = "证据超龄" if stale else "台账离线"
        return decided(FILL_STALE, True, source="observed_stale", observed_at=backup_at,
                       detail=f"{reason}（备份 {backup_at:%Y-%m-%d %H:%M}）")
    return decided(FILL_ONLINE, True, source="observed", observed_at=backup_at,
                   detail=f"在线且证据新鲜（备份 {backup_at:%Y-%m-%d %H:%M}）")


def plan(session: Session, *, now: datetime | None = None,
         refresh_observed: bool = False) -> Plan:
    """读库生成计划。**不写库。**"""
    stamp = now or db.utcnow()
    rows = session.execute(
        select(
            Whitelist,
            DeviceLedger.status,
            DeviceLedger.current_switch_id,
            DeviceLedger.current_port_ifindex,
            SwitchPort.id,
            SwitchPort.role,
            SwitchPort.port_name,
            SwitchPort.link_type,
            SwitchPort.allowed_vlans,
            SwitchPort.access_vlan,
            Switch.last_backup_time,
        )
        .outerjoin(DeviceLedger, DeviceLedger.mac_address == Whitelist.mac_address)
        .outerjoin(
            SwitchPort,
            and_(
                SwitchPort.switch_id == DeviceLedger.current_switch_id,
                SwitchPort.port_ifindex == DeviceLedger.current_port_ifindex,
            ),
        )
        .outerjoin(Switch, Switch.id == DeviceLedger.current_switch_id)
        .order_by(Whitelist.id)
    ).all()
    result = Plan()
    for (row, ledger_status, switch_id, port_ifindex, port_id, role, port_name,
         link_type, allowed_vlans, access_vlan, last_backup_time) in rows:
        result.decisions.append(classify(
            whitelist_id=int(row.id),
            mac=row.mac_address,
            before=row.authorized_vlan,
            vlan_source=row.vlan_source,
            ledger_status=ledger_status,
            current_switch_id=switch_id,
            current_port_ifindex=port_ifindex,
            port_id=port_id,
            port_role=role,
            port_name=port_name,
            link_type=link_type,
            allowed_vlans=allowed_vlans,
            access_vlan=access_vlan,
            last_backup_time=last_backup_time,
            now=stamp,
            refresh_observed=refresh_observed,
        ))
    return result


class Busy(RuntimeError):
    """已有一个落库在同一进程里跑。页面并发点两次时用它换 `409`。

    **不是分布式锁**：这个写口的并发来源只有「页面双击 / 两个人同时点」，
    同进程一把非阻塞锁足够；跨进程（CLI 与页面同时跑）不挡——两边算出的值
    同源同判据，最坏是重复写同值 + 两条汇总审计，不会写出互相矛盾的授权值。
    """


_APPLY_LOCK = threading.Lock()


def apply_position(
    session: Session,
    *,
    operator: str,
    now: datetime | None = None,
    refresh_observed: bool = False,
    ip_source: str | None = None,
) -> tuple[Plan, int]:
    """**页面与 CLI 共用的唯一落库入口**：算计划 + 写库 + 一条汇总审计。

    `plan()` 与 `apply_plan()` 必须在同一把锁里：分开调用时两个请求各算一份
    计划，第二份基于第一份写完后的行重新判定，会把「已写」误报成 `already_set`，
    页面上「计划写入 N 条 / 实际写 M 条」就对不上了。
    """
    if not _APPLY_LOCK.acquire(blocking=False):
        raise Busy("authorized_vlan_init_running")
    try:
        result = plan(session, now=now, refresh_observed=refresh_observed)
        written = apply_plan(
            session, result, operator=operator, now=now,
            refresh_observed=refresh_observed, ip_source=ip_source)
        return result, written
    finally:
        _APPLY_LOCK.release()


def apply_plan(session: Session, result: Plan, *, operator: str,
               now: datetime | None = None, refresh_observed: bool = False,
               ip_source: str | None = None) -> int:
    """落库 + **一条汇总审计**。返回写入行数。

    逐行审计会让一次初始化产生几百条 `whitelist.update`，把审计页冲掉；
    这里按计划要求记 `whitelist.vlan_init` 汇总，带七类计数与写入数。
    """
    stamp = now or db.utcnow()
    writes = result.writes
    for item in writes:
        row = session.get(Whitelist, item.whitelist_id)
        if row is None:
            continue
        row.authorized_vlan = item.vlan
        row.vlan_source = item.source
        row.vlan_initialized_at = stamp
        row.vlan_observed_at = item.observed_at
        row.updated_at = stamp
    if writes:
        session.add(AuditLog(
            username=operator,
            action="whitelist.vlan_init",
            target_type="whitelist",
            target_id=None,
            detail=json.dumps({
                "written": len(writes),
                "counts": result.counts(),
                "source_days": WHITELIST_VLAN_FRESH_DAYS,
                # 是否刷新已有观测值会改变「哪些行被覆盖」，审计必须能回答。
                "refresh_observed": bool(refresh_observed),
            }, ensure_ascii=False),
            ip_source=ip_source,
            created_at=stamp,
        ))
    session.commit()
    return len(writes)


def describe(result: Plan) -> dict:
    return {
        "total": len(result.decisions),
        "writes": len(result.writes),
        "counts": result.counts(),
    }


def render(result: Plan) -> str:
    lines = []
    labels = {
        FILL_ONLINE: "在线已填",
        FILL_STALE: "陈旧已填",
        MANUAL_SKIPPED: "人工跳过",
        NO_LOCATION: "无台账/无位置",
        VLAN_UNKNOWN: "VLAN 未知",
        NON_TERMINAL: "非终端",
        NO_EVIDENCE: "无配置证据",
        ALREADY_SET: "已有值跳过",
    }
    for item in result.decisions:
        if item.category in (FILL_ONLINE, FILL_STALE):
            lines.append(f"{labels[item.category]} {item.mac} -> {item.vlan} [{item.source}] {item.detail}")
    counts = result.counts()
    lines.append("分类计数：" + "，".join(f"{labels[key]}={counts.get(key, 0)}" for key in CATEGORIES))
    lines.append(f"合计 {len(result.decisions)} 条，计划写入 {len(result.writes)} 条。")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:  # pragma: no cover —— 运维入口，逻辑在 plan/apply_plan
    ap = argparse.ArgumentParser(description="初始化白名单授权 VLAN（默认 dry-run）")
    ap.add_argument("--confirm", default="", help="写库需要字面量 YES")
    ap.add_argument("--refresh-observed", action="store_true",
                    help="刷新已有 observed / observed_stale 行；manual 永不覆盖")
    args = ap.parse_args(argv)

    from netpulse.db import make_engine
    from netpulse.main import load_password

    engine = make_engine(load_password())
    with Session(engine) as session:
        result = plan(session, refresh_observed=args.refresh_observed)
        print(render(result))
        if not result.writes:
            return 0
        if args.confirm != "YES":
            print("（预演）未写库。要写请加 --confirm YES")
            return 0
        written = apply_plan(session, result, operator="cli:whitelist-vlan-init",
                             refresh_observed=args.refresh_observed)
        print(f"已写库 {written} 行，审计 action=whitelist.vlan_init。")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
