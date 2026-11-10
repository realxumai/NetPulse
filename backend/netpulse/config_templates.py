"""配置模板库（第 31 张表，V7 §30.6 双层拍板）：种子导入 + 查询。

## 两层分工（2026-11-08 用户拍板）

- `firmware_profiles.json`（字典）= **证据底账**：代码管理、普查脚本可重建、
  恒 `executable=False`。不动。
- `config_templates` 表 = **可下发模板**：初始值从字典与同固件具备备份导入，
  运营可维护。纳入 NTP/时区/syslog 之后改模板不用发版。

## 种子来源（两路，都只造「形态」不造「值」）

1. `firmware_dictionary`：字典 13 固件 trap 家族 `command_drafts`（4 键×2 形态），
   `evidence_level=live_probe`（形态来自真机 running config）、
   `write_verified=0`（写形态没验证过）、hazard_note 带撤销残留警示。
2. `peer_backup`：同固件、该能力判出「具备」的其他设备最新备份里的**真实行**，
   参数化（IP→`<IP>`、时区名→`<NAME>`）。`evidence_level=backup_only`、
   `write_verified=0`。取值口径复用 `switch_capability` 的判据函数——
   样本行的形态就是该固件「具备」的实证形态。

## 幂等与安全

- 唯一键 `(firmware_version, capability_code, item_key)`：不存在 → INSERT；
  同 source 且内容变了 → UPDATE（重导=修正）；**source=manual 的行绝不覆盖**；
  异 source 冲突只计数不动行（人工改过来源的不许被导入打回去）。
- CLI：`python -m netpulse.config_templates seed [--dry-run]`。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse import switch_capability as sc
from netpulse.models import ConfigTemplate, ConfigBackup, Switch

SOURCE_DICTIONARY = "firmware_dictionary"
SOURCE_PEER = "peer_backup"
SOURCE_MANUAL = "manual"
SYSTEM = "system"

#: 时区行解析：名称是**一个无空格 token**（真库样本 `BJ` / `Beijing,Chongqing,...`），
#: 参数化只替换名称，符号与偏移照抄（样本行判过 ok，必是 add 08:00:00 形态）。
_TIMEZONE_TOKEN_RX = re.compile(
    r"^\s*clock\s+timezone\s+(\S+)\s+(add|minus)\s+(\d{1,2}:\d{2}:\d{2})\s*$", re.I)

#: 字典 trap 家族：item_key 与 `command_drafts` 的正向键同名。
_DICTIONARY_TRAP_KEYS = ("notify_view", "enable_link_traps",
                         "global_trap_enable", "target_host")
#: §30.26：undo 键**不是**一律 `undo_` + item_key——字典里是 `undo_link_traps`，
#: 而 item_key 是 `enable_link_traps`。原来按前缀拼接取不到值，13 个固件的
#: feature 模板行 `undo_command` 全为 None，与字典路径给出的同一条修复参考相反。
#: 显式映射，并保留 `hazard_note`（这条 undo 已被两代固件否证，只作参考）。
_DICTIONARY_UNDO_KEYS = {
    "notify_view": "undo_notify_view",
    "enable_link_traps": "undo_link_traps",
    "global_trap_enable": "undo_global_trap_enable",
    "target_host": "undo_target_host",
}

_DICTIONARY_HAZARD = (
    "字典代际默认值：同固件内部语法有分叉，下发前必须逐台读 running config 核对；"
    "feature 开关族撤销存在已实证的残留风险（undo 不可恢复，恢复基线靠不 save 重启）。")
_PEER_HAZARD = (
    "backup_only：形态来自真实配置备份、写命令未做任何验证；"
    "占位符值按目标设备核实后才能用。")

#: 字典草稿的占位符（与 `firmware_profiles.json` 的 `<XXX>` 一致，去掉尖括号存）。
_DICTIONARY_PLACEHOLDERS = {
    "notify_view": "GROUP_LINE,VIEW",
    "target_host": "NAC_IP,USER",
}


@dataclass(frozen=True)
class TemplateRow:
    """一条种子行的形状（不绑 ORM，纯函数可单测）。"""
    firmware_version: str
    capability_code: str
    item_key: str
    command: str
    undo_command: str | None
    placeholders: str | None
    evidence_level: str
    source: str
    source_detail: str
    hazard_note: str


def dictionary_rows() -> list[TemplateRow]:
    """字典 → trap 家族模板。13 固件 × 4 键；未实测的字典没有这一固件。"""
    from netpulse import firmware_profiles as fp

    rows: list[TemplateRow] = []
    for firmware, profile in sorted(fp.all_profiles().items()):
        drafts = profile.drafts()["commands"]
        for item_key in _DICTIONARY_TRAP_KEYS:
            command = drafts.get(item_key)
            if not command:
                continue
            rows.append(TemplateRow(
                firmware_version=firmware, capability_code="trap_send",
                item_key=item_key, command=command,
                undo_command=drafts.get(_DICTIONARY_UNDO_KEYS[item_key]),
                placeholders=_DICTIONARY_PLACEHOLDERS.get(item_key),
                evidence_level="live_probe", source=SOURCE_DICTIONARY,
                source_detail="固件命令字典（2026-11-07 只读普查）",
                hazard_note=_DICTIONARY_HAZARD))
    return rows


def _parameterize(code: str, line: str) -> str | None:
    """把一份「具备」样本行参数化成模板形态。只替换值不改动语法。"""
    if code == "syslog_center":
        return sc._LOGHOST_RX.sub(r"info-center loghost <IP>", line, count=1) \
            if sc._LOGHOST_RX.match(line) else None
    if code == "ntp_server":
        return sc._NTP_SERVER_RX.sub(r"ntp-service unicast-server <IP>", line, count=1) \
            if sc._NTP_SERVER_RX.match(line) else None
    if code == "clock_timezone":
        match = _TIMEZONE_TOKEN_RX.match(line)
        if not match:
            return None
        return f"clock timezone <NAME> {match.group(2)} {match.group(3)}"
    return None


def peer_rows(pairs: list[tuple[str, str, str]]) -> list[TemplateRow]:
    """同固件具备备份 → syslog/时区/NTP 模板。

    `pairs`: [(firmware, source_switch, config_text)]。**每固件每能力只取
    第一条**判出 ok 的样本（唯一键是 固件×能力×item_key，同固件多台都 ok
    也只落一行；想换样本改 source_detail 后重导走同 source UPDATE）。
    """
    rows: list[TemplateRow] = []
    seen: set[tuple[str, str]] = set()
    for firmware, source_switch, text in pairs:
        for code, item_key, line_rx in (
                ("syslog_center", "loghost", sc._LOGHOST_RX),
                ("clock_timezone", "timezone", sc._TIMEZONE_RX),
                ("ntp_server", "ntp_server", sc._NTP_SERVER_RX)):
            mark = (firmware, code)
            if mark in seen or not sc._OK_PROBES[code](text):
                continue
            for line in text.splitlines():
                if not line_rx.match(line):
                    continue
                command = _parameterize(code, line)
                if command is None:
                    continue
                seen.add(mark)
                rows.append(TemplateRow(
                    firmware_version=firmware, capability_code=code,
                    item_key=item_key, command=command, undo_command=None,
                    placeholders="IP" if "<IP>" in command
                    else ("NAME" if "<NAME>" in command else None),
                    evidence_level="backup_only", source=SOURCE_PEER,
                    source_detail=f"来自 {source_switch} 的备份（原值：{line.strip()}）",
                    hazard_note=_PEER_HAZARD))
                break
    return rows


def harvest_from_db(session: Session) -> list[TemplateRow]:
    """从真库取同固件样本对（每台最新备份），喂给 `peer_rows`。"""
    switches = session.scalars(
        select(Switch).where(Switch.is_active == True)).all()  # noqa: E712
    newest: dict[int, ConfigBackup] = {}
    for backup in session.scalars(select(ConfigBackup).order_by(ConfigBackup.id)):
        kept = newest.get(backup.switch_id)
        if kept is None or backup.id > kept.id:
            newest[backup.switch_id] = backup
    pairs = [(sw.firmware_version, sw.name, newest[sw.id].content)
             for sw in switches
             if sw.firmware_version and sw.id in newest]
    return peer_rows(pairs)


def apply_seed(session: Session, rows: list[TemplateRow],
               *, dry_run: bool = False) -> dict:
    """幂等落库。返回计数账（inserted/updated/unchanged/manual_kept/conflicts）。

    - 不存在 → INSERT（`created_by=system`）；
    - 同 source 内容变了 → UPDATE 命令与警示（`enabled`/`created_by` 不动）；
    - 同 source 内容没变 → unchanged；
    - **manual 行绝不覆盖**；异 source 冲突只计数不动行。
    """
    existing = {(t.firmware_version, t.capability_code, t.item_key): t
                for t in session.scalars(select(ConfigTemplate))}
    counts = {"inserted": 0, "updated": 0, "unchanged": 0,
              "manual_kept": 0, "conflicts": 0}
    for row in rows:
        key = (row.firmware_version, row.capability_code, row.item_key)
        current = existing.get(key)
        if current is None:
            counts["inserted"] += 1
            if not dry_run:
                session.add(ConfigTemplate(
                    firmware_version=row.firmware_version,
                    capability_code=row.capability_code,
                    item_key=row.item_key, command=row.command,
                    undo_command=row.undo_command,
                    placeholders=row.placeholders,
                    evidence_level=row.evidence_level,
                    write_verified=False, source=row.source,
                    source_detail=row.source_detail,
                    hazard_note=row.hazard_note,
                    enabled=True, created_by=SYSTEM))
            continue
        if current.source == SOURCE_MANUAL:
            counts["manual_kept"] += 1
            continue
        if current.source != row.source:
            counts["conflicts"] += 1
            continue
        if (current.command == row.command
                and current.undo_command == row.undo_command
                and current.hazard_note == row.hazard_note
                and current.source_detail == row.source_detail):
            counts["unchanged"] += 1
            continue
        counts["updated"] += 1
        if not dry_run:
            current.command = row.command
            current.undo_command = row.undo_command
            current.placeholders = row.placeholders
            current.source_detail = row.source_detail
            current.hazard_note = row.hazard_note
            current.write_verified = False
    if not dry_run:
        session.commit()
    return counts


def seed(session: Session, *, dry_run: bool = False) -> dict:
    """完整种子：字典 + 真库同固件样本。"""
    rows = dictionary_rows()
    counts = apply_seed(session, rows, dry_run=dry_run)
    counts["dictionary"] = len(rows)
    peer = harvest_from_db(session)
    counts["peer"] = len(peer)
    peer_counts = apply_seed(session, peer, dry_run=dry_run)
    for key, value in peer_counts.items():
        counts[key] = counts.get(key, 0) + value
    return counts


def template_index(session: Session) -> dict[tuple[str, str], list[ConfigTemplate]]:
    """enabled 模板的查询索引：`(firmware, capability_code) → 行列表`。

    给能力页修复参考（查表优先）与下发预填用。模板表很小（百行级），
    一次全取建索引比按台查询便宜。
    """
    index: dict[tuple[str, str], list[ConfigTemplate]] = {}
    for t in session.scalars(
            select(ConfigTemplate).where(ConfigTemplate.enabled == True)):  # noqa: E712
        index.setdefault((t.firmware_version, t.capability_code), []).append(t)
    return index


def main(argv: list[str] | None = None) -> int:
    import argparse

    from netpulse.db import make_engine
    from netpulse.main import load_password

    ap = argparse.ArgumentParser(
        description="种子导入固件配置模板（字典 + 同固件具备备份 → config_templates）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只算账不落库")
    args = ap.parse_args(argv)
    engine = make_engine(load_password())
    with Session(engine) as session:
        counts = seed(session, dry_run=args.dry_run)
    print(("（dry-run，未落库）" if args.dry_run else "") +
          f"字典行 {counts.get('dictionary', 0)}，同固件样本行 {counts.get('peer', 0)}；"
          f"插入 {counts['inserted']} / 修正 {counts['updated']} / 无变化 "
          f"{counts['unchanged']} / manual 保留 {counts['manual_kept']} / "
          f"异源冲突 {counts['conflicts']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(main())
