"""固件命令字典（2026-11-07 只读普查）：给**设备能力自查**与**后期命令下发**查表用。

## 为什么需要这张表

`config_pack.prerequisites()` 把三样东西写死成了单固件事实：固件白名单
`TRAP_TESTED_FIRMWARES = {V200R024C00SPC500}`（1/77）、链路 feature
`LINK_FEATURES = (FMRuMngRuPortLinkUp, FMRuMngRuPortLinkDown)`、以及
「读 `display snmp-agent trap all` 查 Current 列」。2026-11-07 对 13 种固件
各抽 1 台只读普查后，后两条被证伪：

- **`FMRuMngRuPortLinkUp/Down` 只在 R024 那一台上存在**（feature 名 `RUMNG`），
  其余实测固件全都没有；硬编码会让 76/77 台永远判 `missing_feature_trap_switch`。
- 各代固件都有 `IFNET` 段里的 `linkUp` / `linkDown`，但 **V600R023（YunShan OS）
  是全小写 `linkup` / `linkdown`**；`config_pack.trap_feature_state()` 按
  `parts[0] == feature` 精确匹配，大小写不同就查不到。
- 配置行语法按代际分叉：`V100R006C05` 用 `u2` / `%@%@` / `mib-view ... iso` /
  行首缩进 / `usm-user` 单行带认证参数；`V600R023` 用 `%+%##` 且多两行
  `proxy protocol source-status`；`protocol source-status` 从 R020 起才出现。

## 硬边界（三条，不许绕过）

1. **不下发写命令**。指令包注册表在 `config_pack.PACKS`（现有 `trap-target`
   与 `snmp-link-trap` 两个包），本模块只产出恒不可执行的草案。
   `drafts()` 返回的命令模板**恒**带 `executable=False` 与
   `verification_pending=True`——本轮普查只读，一条写命令都没在配置视图里验证过。
2. **精确匹配、无前缀/通配**（与 `config_pack` 固件白名单同一条纪律）。
   `profile_for()` 查不到就返回 `None`，调用方必须走「未建档」路径，不许按
   「同是 V200R021 应该差不多」自行外推。
3. **不许把「抽过 1 台」写成「该固件全组适用」**。离线矩阵里
   `V100R006C05` / `V200R019C00SPC500` / `V200R019C10SPC500` **同固件内部**
   的 `mib-view` 根、全局开关、缩进都不一致（见 `dialect_varies_within_firmware`）。
   真正下发前必须逐台读 running config，字典只给代际默认值。

## 证据等级

| 值 | 含义 |
|---|---|
| `live_probe` | 本轮真机只读普查实测（命令被接受、trap 名与开关读到） |
| `backup_only` | 只有 `config_backups`（停在 2026-10-19/10-28）的推断；**本轮 13/13 实测后已归零，降级分支仍保留** |
| `not_tested` | 未建档 |

`verified_writes` 单独记录**历史实跑**验证过的写命令类别（`.26` 单变量实验、
`.27` B4），与「本轮只读普查」分开，不混为一谈。

## 用法

```python
from netpulse import firmware_profiles as fp

profile = fp.profile_for("V200R010C00SPC600")
profile.link_trap_names()                    # ('linkUp', 'linkDown')
profile.self_check(trap_all_text)            # 按本固件的实测名字解析 Current 列
profile.drafts()                             # 草案，executable=False
fp.coverage()                                # 13 种固件的证据覆盖摘要
```

数据文件 `firmware_profiles.json` 由
`test/2026-11-07-firmware-probe/build_profiles.py` 从三份普查留档生成，可重建。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA_FILE = Path(__file__).with_name("firmware_profiles.json")
SCHEMA = "netpulse.firmware_profiles/1"

LIVE_PROBE = "live_probe"
BACKUP_ONLY = "backup_only"
NOT_TESTED = "not_tested"
EVIDENCE_LEVELS = (LIVE_PROBE, BACKUP_ONLY, NOT_TESTED)

#: pack-1 `target-host` 的**撤销骨架**按代际分叉（V7 §21.6.10 / §30.28）。
#: 这里只登记「形态」，不产出可执行命令：产品命令的唯一出口仍是
#: `config_pack.undo_commands()`，它按本表分派并跑 `validate_target()`。
#: `drafts()` 恒 `executable=False` 与「形态可被引用」不冲突。
UNDO_SHAPE_SHORT = "short"       # S2700 老 VRP：target-host 后直接跟 IP
UNDO_SHAPE_LONG = "long"         # VRP 新代：带 trap / address udp-domain / params
UNDO_TARGET_HOST_DRAFTS = {
    "undo snmp-agent target-host <NAC_IP> securityname <USER>": UNDO_SHAPE_SHORT,
    "undo snmp-agent target-host trap address udp-domain <NAC_IP> "
    "params securityname <USER>": UNDO_SHAPE_LONG,
}

#: 与 `config_pack.trap_feature_state()` 同样的三列行形，但这里**按小写比对名字**：
#: YunShan 的 `linkup` / `linkdown` 必须能被 `linkUp` / `linkDown` 查到。
_ROW_RX = re.compile(r"^\s*(\S+)\s+(on|off)\s+(on|off)\s*$", re.I)


@dataclass(frozen=True)
class FirmwareProfile:
    firmware: str
    family: str
    device_count: int
    evidence_level: str
    sample: dict
    version_shape: str
    connection: dict
    read_commands: tuple[str, ...]
    config_dialect: dict
    link_traps: dict
    product_link_features: dict
    global_trap_switch: dict
    command_drafts: dict
    write_hazards: tuple[dict, ...]
    verified_writes: tuple[str, ...]
    dialect_varies_within_firmware: dict
    notes: tuple[str, ...]

    @property
    def is_live(self) -> bool:
        return self.evidence_level == LIVE_PROBE

    def undo_target_host_shape(self) -> str | None:
        """本固件 `undo_target_host` 草案属于哪种骨架；未登记 ⇒ `None`。

        **严格枚举匹配，不解析占位符、不做前缀/通配推断**：字典里多一个空格或
        第三种写法都会返回 `None`，由 `all_profiles()` 加载时直接报错，避免
        「照着似是而非的文本猜形态」再写出一条被设备拒绝的命令（§30.28）。
        """
        return UNDO_TARGET_HOST_DRAFTS.get(self.command_drafts.get("undo_target_host"))

    def min_conn_timeout(self) -> int | None:
        """本固件建议的最小 SSH 建链超时（秒）。`None` = **没测过**，不是「用默认值」。

        产品 `enforce_service.connect()` 默认 15s；2026-11-07 实测
        R019C10 / R020C10 建链要 14.7~17.7s，10/12s 会把 TCP 通畅、banner 正常的
        设备误判成「不可达」。后期做能力自查 / 命令下发，取本值显式传给
        `connect(..., conn_timeout=...)`；返回 `None` 时也要显式决定超时，
        **不许悄悄回落到产品默认值 15**。
        """
        value = self.connection.get("min_conn_timeout_sec")
        return int(value) if value is not None else None

    def link_trap_names(self) -> tuple[str, ...]:
        """本固件实测到的链路 trap 名。**替代** `config_pack.LINK_FEATURES` 的硬编码。

        `backup_only` / `not_tested` 的固件返回空元组——没有实测就没有可用名字，
        调用方应据此拒绝能力自查，而不是回退到硬编码。
        """
        return tuple(self.link_traps.get("names") or ())

    def link_trap_feature(self) -> str | None:
        """本固件链路 trap 所属的 feature 名（如 `IFNET`），下发
        `snmp-agent trap enable feature-name <FEATURE>` 时用。

        2026-11-07 普查：13 种实测固件这一列都是 `IFNET`；只有 `.27` 那台
        （R024）另有 feature `RUMNG` 下的 `FMRuMngRuPortLink*`。未建档返回 None。
        """
        value = self.link_traps.get("feature")
        return str(value) if value else None

    def self_check(self, trap_all_text: str) -> dict:
        """用本固件的实测名字解析一份 `display snmp-agent trap all` 回显。

        只判 **feature 开关这一关**（`Current` 列），**不代表设备具备出站资格**：
        `notify-view` / 全局 `trap enable` / target-host / engineID 都不在这里。
        返回 `link_feature_ready` 仅是这一关的布尔值，不许被当成「可以下发」。
        """
        wanted = {name.lower(): name for name in self.link_trap_names()}
        observed: dict[str, dict] = {}
        for line in (trap_all_text or "").splitlines():
            matched = _ROW_RX.match(line)
            if not matched:
                continue
            key = matched.group(1).lower()
            if key in wanted:
                observed[wanted[key]] = {
                    "matched_as": matched.group(1),
                    "default": matched.group(2).lower(),
                    "current": matched.group(3).lower(),
                }
        missing = [name for name in self.link_trap_names() if name not in observed]
        all_on = bool(observed) and all(
            row["current"] == "on" for row in observed.values())
        result = {
            "firmware": self.firmware,
            "evidence_level": self.evidence_level,
            "expected_names": list(self.link_trap_names()),
            "observed": observed,
            "missing": missing,
            "case_mismatch": any(
                row["matched_as"] != name for name, row in observed.items()),
            "all_current_on": all_on,
            "link_feature_ready": self.is_live and not missing and all_on,
            "scope": "feature switch only; NOT an outbound-readiness verdict",
        }
        if not self.is_live:
            # `missing=[]` 在这里的含义是「没查（没有实测名字）」，不是「全找到了」。
            result["reason"] = "firmware_not_live_probed"
        return result

    def drafts(self) -> dict:
        """命令草案。**恒不可执行**——写命令未逐固件验证（与注册了几个包无关）。

        沿 `trap_readiness.Readiness` 的同一条纪律：把两个标记做成常量，
        不设任何参数能打开，调用方不可能从本模块拿到「可执行」的命令。
        """
        return {
            "firmware": self.firmware,
            "commands": dict(self.command_drafts),
            "undo_target_host_shape": self.undo_target_host_shape(),
            "verified_writes": list(self.verified_writes),
            # 台账随草案一起走：拿到命令的人必须同时看到「撤销会留残留」
            # 和「`?` 探针会真下发」这两条 blocking 事实。
            "hazards": [dict(h) for h in self.write_hazards],
            "blocking_hazards": [h["id"] for h in self.write_hazards
                                 if h.get("severity") == "blocking"],
            "executable": False,
            "verification_pending": True,
        }


@lru_cache(maxsize=1)
def all_profiles() -> dict[str, FirmwareProfile]:
    """加载数据文件。schema 不符或缺文件直接报错，不静默用空表。"""
    if not DATA_FILE.exists():
        raise FileNotFoundError(
            f"固件命令字典数据文件缺失：{DATA_FILE}；"
            "用 test/2026-11-07-firmware-probe/build_profiles.py 重建")
    payload = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    if payload.get("schema") != SCHEMA:
        raise ValueError(
            f"固件命令字典 schema 不符：{payload.get('schema')!r} != {SCHEMA!r}")
    out: dict[str, FirmwareProfile] = {}
    for firmware, raw in payload["profiles"].items():
        level = raw.get("evidence_level", NOT_TESTED)
        if level not in EVIDENCE_LEVELS:
            raise ValueError(f"{firmware} 证据等级非法：{level!r}")
        profile = FirmwareProfile(
            firmware=firmware,
            family=raw.get("family", "unknown"),
            device_count=int(raw.get("device_count", 0)),
            evidence_level=level,
            sample=raw.get("sample") or {},
            version_shape=raw.get("version_shape", ""),
            connection=raw.get("connection") or {},
            read_commands=tuple(raw.get("read_commands") or ()),
            config_dialect=raw.get("config_dialect") or {},
            link_traps=raw.get("link_traps") or {},
            product_link_features=raw.get("product_link_features") or {},
            global_trap_switch=raw.get("global_trap_switch") or {},
            command_drafts=raw.get("command_drafts") or {},
            write_hazards=tuple(raw.get("write_hazards") or ()),
            verified_writes=tuple(raw.get("verified_writes") or ()),
            dialect_varies_within_firmware=(
                raw.get("dialect_varies_within_firmware") or {}),
            notes=tuple(raw.get("notes") or ()),
        )
        if profile.undo_target_host_shape() is None:
            raise ValueError(
                f"{firmware} 的 undo_target_host 草案未登记形态："
                f"{profile.command_drafts.get('undo_target_host')!r}；"
                "新增形态必须先补真机「下发→读回→撤销」证据并登记到 "
                "UNDO_TARGET_HOST_DRAFTS，不许静默按长形态下发（§30.28）")
        out[firmware] = profile
    return out


def profile_for(firmware: str | None) -> FirmwareProfile | None:
    """**精确串**匹配（无前缀/通配）。查不到返回 `None`，调用方走未建档路径。"""
    if not firmware:
        return None
    return all_profiles().get(firmware)


def undo_target_host_shape_for(firmware: str | None) -> str | None:
    """给指令包用：本固件的 target-host 撤销骨架；未建档 ⇒ `None`。

    调用方拿到 `None` 必须**不给撤销命令**（宁缺勿滥），不许回退到长形态：
    2026-11-10 `241.21` 六试已证明老 VRP 照抄正向长形态会被设备拒绝（§30.28）。
    """
    profile = profile_for(firmware)
    return profile.undo_target_host_shape() if profile else None


def link_trap_names_for(firmware: str | None) -> tuple[str, ...]:
    """给能力自查用：本固件实测的链路 trap 名；未建档 ⇒ 空元组。"""
    profile = profile_for(firmware)
    return profile.link_trap_names() if profile else ()


def link_trap_feature_for(firmware: str | None) -> str | None:
    """给指令包用：本固件链路 trap 的 feature 名；未建档 ⇒ None，调用方必须拒绝。"""
    profile = profile_for(firmware)
    return profile.link_trap_feature() if profile else None


def min_conn_timeout_for(firmware: str | None) -> int | None:
    """给设备连接用：本固件实测所需的最小 `conn_timeout`；未建档 / 未测 ⇒ `None`。"""
    profile = profile_for(firmware)
    return profile.min_conn_timeout() if profile else None


def self_check(firmware: str | None, trap_all_text: str) -> dict:
    """按固件查表解析 `trap all`。未建档时给出明确拒绝形状，不回退硬编码。"""
    profile = profile_for(firmware)
    if profile is None:
        return {
            "firmware": firmware, "evidence_level": NOT_TESTED,
            "reason": "firmware_not_profiled",
            "expected_names": [], "observed": {}, "missing": [],
            "case_mismatch": False, "all_current_on": False,
            "link_feature_ready": False,
            "scope": "feature switch only; NOT an outbound-readiness verdict",
        }
    return profile.self_check(trap_all_text)


def coverage() -> dict:
    """13 种固件的证据覆盖摘要：哪些实测、哪些只有备份、哪些组内语法不齐。"""
    profiles = all_profiles()
    by_level = Counter(profile.evidence_level for profile in profiles.values())
    return {
        "schema": SCHEMA,
        "firmware_count": len(profiles),
        "device_count": sum(p.device_count for p in profiles.values()),
        "by_evidence": {level: by_level.get(level, 0) for level in EVIDENCE_LEVELS},
        "live_firmwares": sorted(
            fw for fw, p in profiles.items() if p.evidence_level == LIVE_PROBE),
        "backup_only_firmwares": sorted(
            fw for fw, p in profiles.items() if p.evidence_level == BACKUP_ONLY),
        "slow_login_firmwares": sorted(
            fw for fw, p in profiles.items() if p.min_conn_timeout() is not None),
        "dialect_varies_within_firmware": sorted(
            fw for fw, p in profiles.items() if p.dialect_varies_within_firmware),
        "firmwares_with_product_link_features": sorted(
            fw for fw, p in profiles.items()
            if (p.product_link_features or {}).get("present")),
    }
