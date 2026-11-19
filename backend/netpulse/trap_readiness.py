"""Trap 出站条件的**离线预筛**：读 `config_backups`，逐台判「补 `notify-view` 够不够」。

## 这个模块不做什么（三条硬边界）

1. **不连设备**。`config_push.dry_run()` 读的是 SSH 实时配置（`read_device`），
   本模块读的是**库里最后一份配置备份**。所以结论一律带时效限定：
   「截至最后一份备份」，**不许写成「此刻」**。`.27` 就是反例——11-06 人工补过
   `notify-view` 与全局 `trap enable`，而它的最新备份停在 10-28，备份里两样都没有。
2. **不下发、不注册指令包**。本模块只产出 `draft`（一条只读草稿），
   每条都带 `executable=False` 与 `verification_pending=True`，**两个值恒为真/假，没有开关**。
   `config_pack.PACKS` 现有 `trap-target` 与 `snmp-link-trap` 两个包；本模块的
   `draft` 恒不可执行与注册了几个包无关（写命令未逐固件验证）。
3. **不判「设备会不会发」**。全局 `snmp-agent trap enable` 与链路 feature 的 `Current` 列
   在 `display snmp-agent trap all` 里，配置备份没有这一份读数。

## 为什么「补一行」不能直接写成结论

2026-11-07 对 77 份最新备份逐台解析（不连设备），结果不是「全网只缺一个参数」：

| 分类 | 台数（截至备份） | 含义 |
|---|---|---|
| `one_line_candidate` | 74 | group 行有 `read-view HWview`，且该 view 覆盖 linkUp/linkDown ⇒ **视图这一关**补一行够 |
| `needs_view_setup` | 3 | group 行连 `read-view` 都没有，也没有 `mib-view` 行 ⇒ 补一行**根本无处可指** |
| `notify_view_present` | 0 | 全库 0 台已有 `notify-view` |

74 台里还有 **3 台老 VRP**（id 319/820/822，`V100R006C05`）形态特殊：
- `usm-user v3 u2 nms01 …` —— **省略 `group` 关键字**，且用户名是 `u2` 不是 `u1`；
- `mib-view included HWview iso` —— `iso` 是全 MIB 树根，覆盖 trap OID，
  但旧版 `_VIEW_ALIASES` 漏了它，曾被误判成 `view_not_covering_trap`。

**最关键的一条**：`.27` 那次是 `notify-view` 与全局 `trap enable` **同时**加的，
「只补 group 一行就能让设备发 trap」**从未在任何一台设备上单变量验证过**
（PLAN §8 第 3、4 条）。所以哪怕 `one_line_candidate`，也只能是**候选**，
本模块不提供任何 `apply` 入口，草稿不许被复制成下发命令。

```bash
# 只读预演（默认只打印分类计数与样例）
backend/.venv/bin/python -m netpulse.trap_readiness
backend/.venv/bin/python -m netpulse.trap_readiness --all       # 逐台明细
backend/.venv/bin/python -m netpulse.trap_readiness --json      # 机器可读
```
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse import config_pack as cp
from netpulse.models import ConfigBackup, Switch

#: 「补一行」的**候选**，不是可下发结论。命名刻意避开 ready / ok 这类词。
ONE_LINE_CANDIDATE = "one_line_candidate"
#: view 不存在、不覆盖，或 group 行连 read-view 都没有 ⇒ 补一行不够。
NEEDS_VIEW_SETUP = "needs_view_setup"
NOTIFY_VIEW_PRESENT = "notify_view_present"
NO_BACKUP = "no_backup"
NO_V3 = "no_v3"
NO_USM_USER = "no_usm_user"
USM_USER_NO_GROUP = "usm_user_no_group"
NO_GROUP_LINE = "no_group_line"

VERDICTS = (
    NO_BACKUP, NO_V3, NO_USM_USER, USM_USER_NO_GROUP, NO_GROUP_LINE,
    NEEDS_VIEW_SETUP, NOTIFY_VIEW_PRESENT, ONE_LINE_CANDIDATE,
)

_USM_USER_RX = re.compile(r"^[ \t]*snmp-agent[ \t]+usm-user[ \t]+v3[ \t]+(\S+)", re.M)


@dataclass(frozen=True)
class Readiness:
    switch_id: int
    backup_at: datetime | None
    verdict: str
    security_name: str | None = None
    group: str | None = None
    group_line: str | None = None
    read_view: str | None = None
    notify_view: str | None = None
    view_entries: tuple[str, ...] = ()
    view_covers_trap: bool = False
    legacy_usm_syntax: bool = False
    draft: str | None = None
    #: 两个标记**恒为常量**，没有参数能打开。第二个指令包未验证之前，
    #: 任何调用方都不可能从本模块拿到「可执行」的命令。
    executable: bool = False
    verification_pending: bool = True


def read_view_of(group_text: str | None) -> str | None:
    """group 行的 `read-view` 参数。补 `notify-view` 时沿用它作候选视图。"""
    parts = (group_text or "").split()
    if "read-view" in parts:
        index = parts.index("read-view")
        if index + 1 < len(parts):
            return parts[index + 1]
    return None


def _legacy_syntax(config_text: str, user: str) -> bool:
    """该用户的组归属是不是「省略 group 关键字」的老 VRP 写法。"""
    explicit = re.search(
        r"^[ \t]*snmp-agent[ \t]+usm-user[ \t]+v3[ \t]+" + re.escape(user)
        + r"[ \t]+group\b", config_text or "", re.M)
    return explicit is None


def inspect_config(config_text: str) -> dict:
    """给**一份**配置文本分类。不碰库、不连设备。

    **每条分支都返回同一组键**（没有的填 `None` / `()` / `False`）：
    调用方一律用 `result["draft"]`，不许靠 `.get()` 猜某个分支有没有这个键。
    """
    empty = {
        "security_name": None,
        "group": None,
        "group_line": None,
        "read_view": None,
        "notify_view": None,
        "view_entries": (),
        "view_covers_trap": False,
        "legacy_usm_syntax": False,
        "draft": None,
    }
    text = config_text or ""
    if "v3" not in cp.sys_info_versions(text):
        return {**empty, "verdict": NO_V3}

    users = list(dict.fromkeys(_USM_USER_RX.findall(text)))
    if not users:
        return {**empty, "verdict": NO_USM_USER}

    group = None
    chosen_user = None
    for user in users:
        found = cp.usm_user_group(text, user)
        if found is not None:
            chosen_user, group = user, found
            break
    if group is None:
        return {**empty, "verdict": USM_USER_NO_GROUP,
                "security_name": users[0] if users else None}

    line = cp.group_line(text, group)
    if line is None:
        return {**empty, "verdict": NO_GROUP_LINE,
                "security_name": chosen_user, "group": group}

    read_view = read_view_of(line)
    notify_view = cp.notify_view_of(line)
    view = notify_view or read_view
    covered, entries = cp.view_covers_trap(text, view) if view else (False, [])

    base = {
        "security_name": chosen_user,
        "group": group,
        "group_line": line,
        "read_view": read_view,
        "notify_view": notify_view,
        "view_entries": tuple(entries),
        "view_covers_trap": covered,
        "legacy_usm_syntax": _legacy_syntax(text, chosen_user),
    }
    if notify_view is not None:
        return {**empty, **base, "verdict": NOTIFY_VIEW_PRESENT}
    if view is None or not covered:
        return {**empty, **base, "verdict": NEEDS_VIEW_SETUP}
    # 只在 group 行**逐字追加**一个参数，不改写原有 privacy / read-view 等字段：
    # 重写整行会把别人配的认证级别悄悄换掉。
    return {**empty, **base, "verdict": ONE_LINE_CANDIDATE,
            "draft": f"{line} notify-view {view}"}


def audit_all(session: Session) -> list[Readiness]:
    """在册设备逐台取**最新一份**配置备份（`max(id)`，与 `engine_id.collect()` 同口径）。

    按 `created_at` 取会让两条路径指向不同的行；`store_config_backup()` 的「上一份」
    也是按 id 判的。这里只读，绝不写库。
    """
    newest = (select(ConfigBackup.switch_id, func.max(ConfigBackup.id).label("bid"))
              .group_by(ConfigBackup.switch_id).subquery())
    backups = {
        row.switch_id: row for row in session.scalars(
            select(ConfigBackup).join(newest, ConfigBackup.id == newest.c.bid))
    }
    out: list[Readiness] = []
    for switch in session.scalars(
            select(Switch).where(Switch.is_active == True)):  # noqa: E712
        backup = backups.get(switch.id)
        if backup is None:
            out.append(Readiness(switch.id, None, NO_BACKUP))
            continue
        out.append(Readiness(
            switch_id=switch.id,
            backup_at=backup.created_at,
            **inspect_config(backup.content or ""),
        ))
    return out


def summarize(rows: list[Readiness]) -> dict:
    """给日志与界面用的摘要。**不把候选折成「可用」**。"""
    by_verdict = Counter(row.verdict for row in rows)
    return {
        "switches": len(rows),
        "by_verdict": {name: by_verdict.get(name, 0) for name in VERDICTS},
        "legacy_usm_syntax": sum(1 for row in rows if row.legacy_usm_syntax),
        "security_names": dict(Counter(
            row.security_name or "<none>" for row in rows)),
        "backup_dates": dict(Counter(
            str(row.backup_at)[:10] if row.backup_at else "<none>" for row in rows)),
        "executable_drafts": sum(1 for row in rows if row.executable),
        "verification_pending": True,
    }


def main(argv: list[str] | None = None) -> int:  # pragma: no cover —— 运维入口
    ap = argparse.ArgumentParser(description="只读预筛：补 notify-view 够不够（不下发）")
    ap.add_argument("--all", action="store_true", help="逐台打印明细")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)

    from netpulse.db import make_engine
    from netpulse.main import load_password

    engine = make_engine(load_password())
    with Session(engine) as session:
        rows = audit_all(session)
    summary = summarize(rows)

    if args.json:
        print(json.dumps({
            "summary": summary,
            "items": [asdict(row) for row in rows],
        }, ensure_ascii=False, default=str, indent=2))
        return 0

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("\n※ 每条结论都是「截至最后一份备份」的离线预筛；"
          "`one_line_candidate` 只说明视图这一关够，不等于设备会发 trap。")
    shown = rows if args.all else [r for r in rows
                                   if r.verdict != ONE_LINE_CANDIDATE][:20]
    for row in shown:
        print(f"  {row.switch_id:>5} {row.verdict:<22} user={row.security_name} "
              f"group={row.group} view={row.read_view} "
              f"covered={row.view_covers_trap} legacy={row.legacy_usm_syntax} "
              f"backup={str(row.backup_at)[:19]}")
        if row.draft:
            print(f"        草稿（不可执行 / 未验证）：{row.draft}")
    if not args.all:
        print(f"（只列非候选的 {len(shown)} 台；加 --all 看全部）")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
