"""设备 `local-engineid` 的来源：**配置备份**，以及为什么可以不连设备。

## 为什么不用 SSH 逐台读

`display snmp-agent local-engineid` 是唯一一手来源（`snmpEngineID.0` 华为不实现，
B2 实查过是 noSuchObject），但 76 台 = 76 次 SSH。而这条链从来不是瓶颈：
**`display current-configuration` 里就有那一行**，而每一台的配置备份都已经在库里。

2026-11-07 只读普查（`config_backups` 每台取最新一份，82 行覆盖 77 台）：
77/77 命中、**77 个值互不重复**、长度全部合法（74 台 11 字节 `8000…`，
3 台老 VRP `V100R006C05` 是 12 字节 `0000…`）。

## 备份是三周前的，凭什么说它还是设备上的值

因为**唯一一台值真的变过的设备**恰好给了对照。`switches.id=3172`（`.27`）的四份备份：

| 备份时刻 | 值 |
|---|---|
| 10-19 02:28 | `8000DDED033CC786D87450` |
| 10-27 06:04 | `8000DDED033CC786D87450` |
| 10-27 07:26 | `8000DDED033CC786DE2240` |
| 10-28 01:53 | `8000DDED033CC786DE2240` |

11-06 从设备实测的值是 `…DE2240` ⇒ **最新备份与设备一致**，而且变化的时刻被夹在
10-27 06:04~07:26 之间。V7 §15.10.1.3 记的 `…D87450` 是**旧值**，这条时间线正好解释了
「V7 的记值与实测不符」——不是记错了，是值真的被改过。

engineID 在 VRP 里按 MAC 派生、可配、且会被 `display current-configuration` 带出，
重启不变；会变的只有「有人显式改」与「换设备 / 恢复他人配置」两种。77 台里出现过的
独立值就是 77 个，没有一个重复 ⇒ 没有克隆痕迹。

## 但错填是静默的，所以每一台仍然要过校验

`trap_usm.plan_registrations()` 按 `(engineID, securityName)` 注册，写错一个字符那台就
`usmStatsUnknownUserNames` 被拒，而界面上只显示「没收到」。所以这里**直接复用
`trap_usm.normalize_engine_id`**（同一个判据，不另写一份）：十六进制、偶数长度、
5~32 字节、且不是 PySNMP 自己的本地 EID。**不合法就留空记原因，绝不写占位值。**

```bash
# 只读预演（默认，不写库）
backend/.venv/bin/python -m netpulse.engine_id
# 真写
backend/.venv/bin/python -m netpulse.engine_id --confirm YES
# 已有值不同也要覆盖（默认不覆盖，只报「冲突」）
backend/.venv/bin/python -m netpulse.engine_id --overwrite --confirm YES
```
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import trap_usm
from .models import AuditLog, ConfigBackup, Switch

log = logging.getLogger(__name__)

#: 配置里那一行。**行首可能有空格**——VRP 的缩进。第一版把 `^` 锚在没有缩进的位置，
#: 三台老 VRP（`192.127.241.21/22/25`）被误判成「备份里没有这一行」，差点当成缺数据。
#: 那个误判之所以危险：它们的 engineID 形态与 `8000…` 那 74 台不一样，正好会被
#: 「反正是少数」这句话解释掉。
ENGINE_ID_LINE = re.compile(
    r"^[ \t]*snmp-agent[ \t]+local-engineid[ \t]+(?:0x)?([0-9A-Fa-f]+)[ \t]*$",
    re.MULTILINE,
)

#: PySNMP 自建引擎的 EID 前缀（`80004FB8` + "local" 的十六进制）。设备绝不该是这个，
#: 填成它等于把所有设备指到同一条注册上。
PYSNMP_PREFIX = "80004FB8"

#: RFC 3411 §5：engineID 是 5~32 字节，即 10~64 个十六进制字符。
MIN_HEX, MAX_HEX = 10, 64

#: 跳过原因。**每一个都是「这台没填上」的一种具体原因**，不许合并成一句 `invalid`：
#: 「没有备份」与「备份里那行不合法」的处置完全不同（前者要去补备份，后者要人工看设备）。
SKIP_NO_BACKUP = "no_backup"
SKIP_NO_ENGINE_ID_LINE = "no_engine_id_line"
SKIP_CONFLICTING_LINES = "conflicting_lines"
SKIP_BAD_ENGINE_ID = "bad_engine_id"

#: 计划动作。`conflict` 是**默认结果**：库里已有不同值时不覆盖只报出来，
#: 因为「改过」比「默默改掉」有用——见 `.27` 那条时间线，值真的会变。
ACTION_FILL = "fill"
ACTION_OVERWRITE = "overwrite"
ACTION_NOOP = "noop"
ACTION_CONFLICT = "conflict"


def parse_values(text: str | None) -> list[str]:
    """从一份配置里取出所有**不同**的 `local-engineid`（大写、保持出现顺序）。

    返回 0 条 = 没有这一行；返回 2 条以上 = 同一份配置里自相矛盾，调用方应当跳过。
    """
    if not text:
        return []
    seen: list[str] = []
    for match in ENGINE_ID_LINE.finditer(text):
        value = match.group(1).upper()
        if value not in seen:
            seen.append(value)
    return seen


def validate(raw: str) -> str:
    """规范化 + 校验。不合法抛 `ValueError`，**绝不返回一个猜出来的值**。"""
    value = trap_usm.normalize_engine_id(raw)
    if value is None:
        raise ValueError(f"不是合法的十六进制串：{raw!r}")
    if not MIN_HEX <= len(value) <= MAX_HEX:
        raise ValueError(f"长度 {len(value)} 不在 {MIN_HEX}~{MAX_HEX} 之间：{value}")
    if value.startswith(PYSNMP_PREFIX):
        raise ValueError(f"这是 PySNMP 自己的本地 EID（{value}），不是设备的值")
    return value


@dataclass(frozen=True)
class Candidate:
    """一台设备在备份里的读数（还没和库里比）。"""

    switch_id: int
    name: str
    ip: str | None
    value: str
    backup_id: int
    backup_at: datetime | None


@dataclass(frozen=True)
class Skip:
    switch_id: int
    name: str
    reason: str
    detail: str


@dataclass(frozen=True)
class Change:
    switch_id: int
    name: str
    ip: str | None
    before: str | None
    after: str
    backup_at: datetime | None
    action: str


@dataclass
class Plan:
    changes: list[Change] = field(default_factory=list)
    skips: list[Skip] = field(default_factory=list)

    @property
    def writes(self) -> list[Change]:
        """真正要落库的那些（`noop` / `conflict` 不写）。"""
        return [c for c in self.changes if c.action in (ACTION_FILL, ACTION_OVERWRITE)]

    def counts(self) -> dict[str, int]:
        by_action: dict[str, int] = {}
        for change in self.changes:
            by_action[change.action] = by_action.get(change.action, 0) + 1
        return by_action


def latest_backups(session: Session) -> dict[int, ConfigBackup]:
    """每台设备最新的一份配置备份。

    「最新」按 `max(id)` 而不是 `max(created_at)`：与 `services.store_config_backup()`
    取上一份的口径（`order_by(ConfigBackup.id.desc())`）保持一致，**两处口径不同会让
    「checksum 相同就不插行」和这里的判断错位**。
    """
    newest = (
        select(ConfigBackup.switch_id, func.max(ConfigBackup.id).label("bid"))
        .group_by(ConfigBackup.switch_id)
        .subquery()
    )
    rows = session.scalars(select(ConfigBackup).join(newest, ConfigBackup.id == newest.c.bid))
    return {row.switch_id: row for row in rows}


def collect(session: Session, *, switch_ids: list[int] | None = None) -> tuple[list[Candidate], list[Skip]]:
    """从最新备份里逐台取值。取不到/不合法的进 `Skip`，**不进返回值里假装取到了**。"""
    newest = latest_backups(session)
    query = select(Switch).order_by(Switch.id)
    if switch_ids:
        query = query.where(Switch.id.in_(switch_ids))

    candidates: list[Candidate] = []
    skips: list[Skip] = []
    for switch in session.scalars(query):
        backup = newest.get(switch.id)
        if backup is None:
            skips.append(Skip(switch.id, switch.name, SKIP_NO_BACKUP, "库里没有这台设备的配置备份"))
            continue
        values = parse_values(backup.content)
        if not values:
            skips.append(Skip(switch.id, switch.name, SKIP_NO_ENGINE_ID_LINE,
                              f"备份 #{backup.id}（{backup.created_at}）里没有 local-engineid 行"))
            continue
        if len(values) > 1:
            skips.append(Skip(switch.id, switch.name, SKIP_CONFLICTING_LINES,
                              f"备份 #{backup.id} 里有多个不同值：{', '.join(values)}"))
            continue
        try:
            value = validate(values[0])
        except ValueError as exc:
            skips.append(Skip(switch.id, switch.name, SKIP_BAD_ENGINE_ID, str(exc)))
            continue
        candidates.append(Candidate(switch.id, switch.name, switch.ip_address, value,
                                    int(backup.id), backup.created_at))
    return candidates, skips


def plan(session: Session, *, overwrite: bool = False,
         switch_ids: list[int] | None = None) -> Plan:
    """把候选与库里现值比一遍，产出「写哪些、跳过哪些」。**纯计算，不写库。**"""
    candidates, skips = collect(session, switch_ids=switch_ids)
    result = Plan(skips=skips)
    for cand in candidates:
        switch = session.get(Switch, cand.switch_id)
        before = switch.snmp_engine_id
        # 比较前过一遍同一个归一化：库里可能存成小写、带 `0x` 或带分隔符。
        # 不归一化的话，同一个值会被报成「冲突」，而加了 `--overwrite` 就会
        # 把一模一样的值重写一遍——两种都是噪声，还会让「冲突」这个信号贬值。
        if trap_usm.normalize_engine_id(before) == cand.value:
            action = ACTION_NOOP
        elif before and not overwrite:
            action = ACTION_CONFLICT
        elif before:
            action = ACTION_OVERWRITE
        else:
            action = ACTION_FILL
        result.changes.append(Change(cand.switch_id, cand.name, cand.ip, before,
                                     cand.value, cand.backup_at, action))
    return result


def apply_plan(session: Session, result: Plan, *, operator: str,
               now: datetime | None = None) -> int:
    """落库 + 审计。返回写入行数。

    只在 `writes` 上动手：`noop` 不写（免得把 `updated_at` 之类刷一遍），
    `conflict` **主动不写**——它的存在就是给人看的。
    """
    stamp = now or datetime.now(timezone.utc)
    written = 0
    for change in result.writes:
        switch = session.get(Switch, change.switch_id)
        switch.snmp_engine_id = change.after
        session.add(AuditLog(
            username=operator,
            action="engine_id_backfill",
            target_type="switch",
            target_id=str(change.switch_id),
            detail=json.dumps({
                "before": change.before, "after": change.after,
                "backup_at": change.backup_at.isoformat() if change.backup_at else None,
                "source": "config_backup",
            }, ensure_ascii=False),
            ip_source=None,
            created_at=stamp,
        ))
        written += 1
    session.commit()
    return written


def describe(result: Plan) -> dict:
    """给日志与接口用的摘要。**四个动作分别计数**，不折成一个 `ok`。"""
    return {
        "counts": result.counts(),
        "skipped": len(result.skips),
        "skip_reasons": {
            reason: sum(1 for skip in result.skips if skip.reason == reason)
            for reason in sorted({skip.reason for skip in result.skips})
        },
    }


def main(argv: list[str] | None = None) -> int:  # pragma: no cover —— 运维入口，逻辑在 plan/apply_plan
    ap = argparse.ArgumentParser(description="从配置备份回填 switches.snmp_engine_id")
    ap.add_argument("--confirm", default="", help="写库需要字面量 YES")
    ap.add_argument("--overwrite", action="store_true", help="库里已有不同值也覆盖（默认只报冲突）")
    ap.add_argument("--switch-id", type=int, action="append",
                    help="只处理指定 id，可重复；默认全量")
    args = ap.parse_args(argv)

    from netpulse.db import make_engine
    from netpulse.main import load_password

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    engine = make_engine(load_password())

    with Session(engine) as session:
        result = plan(session, overwrite=args.overwrite, switch_ids=args.switch_id)
        summary = describe(result)

        for change in result.changes:
            if change.action == ACTION_NOOP:
                continue
            age = change.backup_at.strftime("%Y-%m-%d %H:%M") if change.backup_at else "?"
            if change.action == ACTION_CONFLICT:
                print(f"冲突 {change.switch_id:>5} {change.name[:28]:<28} "
                      f"库里={change.before} 备份={change.after}（备份 {age}）"
                      f" —— 不覆盖，要改请加 --overwrite")
            else:
                print(f"{'补写' if change.action == ACTION_FILL else '覆盖'} "
                      f"{change.switch_id:>5} {change.name[:28]:<28} "
                      f"{change.before or '(空)'} -> {change.after}（备份 {age}）")

        for skip in result.skips:
            print(f"跳过 {skip.switch_id:>5} {skip.name[:28]:<28} [{skip.reason}] {skip.detail}")

        print("\n合计：" + "，".join(f"{k}={v}" for k, v in summary["counts"].items())
              + f"，跳过={summary['skipped']}")
        if summary["skip_reasons"]:
            print("跳过原因：" + json.dumps(summary["skip_reasons"], ensure_ascii=False))

        if not result.writes:
            print("没有需要写库的行。")
            return 0
        if args.confirm != "YES":
            print(f"（预演）{len(result.writes)} 行未写库。要写请加 --confirm YES")
            return 0
        written = apply_plan(session, result, operator="cli:engine-id-backfill")
        print(f"已写库 {written} 行，审计 action=engine_id_backfill。")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
