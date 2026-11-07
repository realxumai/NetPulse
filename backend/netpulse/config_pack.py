"""配置下发指令包（B3）：只描述「发什么、先查什么、怎么读回」，不连设备、不碰库。

## 本期只有 `trap` 一个形态

2026-11-06 用户拍板：本期定 `trap`，`inform` 推迟（V7 §21.6.2 决定框）。
接口仍保留 `form` 参数——将来加 inform 只加一个注册项，不改骨架。

## 为什么前置检查要查参数而不是「对象在不在」

`nms01` / `u1` / `HWview` 三个对象在 `.27` 上一直「存在」，但 group 行缺 `notify-view` 时，
通知在**出站前**就被视图过滤器整块丢掉，设备侧四个计数器一个都不动——看起来和「设备不发」
完全一样。这就是把四轮实验一次性废掉的那个形状（V7 §15.10.1.4）。
所以 `prerequisites()` 必须逐项查实：group 的 `notify-view`、view 是否覆盖 trap OID、
`usm-user` 是否属于该 group、链路 feature 的 **`Current` 列**是否 `on`、engineID 是否为空/过期。

## 为什么「查实」失败时一条命令都不发

`refused` 不是「下次再试」，是**正确拒绝**：补 `notify-view` / 全局 `trap enable` 都会留
不可撤销的残留或放大别人生产设备的日志面（V7 §21.6.5 步骤 5）。下发范围窄于修复范围时，
宁可 `refused`，不许在本包里偷偷扩范围。`refused` 的 `response_body` 必须按 `guidance(code)`
指路，否则运营拿到一堆拒绝码只会退回人工逐台改。

## 固件白名单是精确串

键是 `switches.firmware_version`，**不做前缀/通配**（与 `checks.SHUTDOWN_TESTED_FIRMWARES` 同一条
纪律）。`.27` 当前是 `V200R024C00SPC500`；历史记录里的 `V200R022C00SPC500` 是换机前的同一台，
**抄错会把唯一能测的台判 `refused`**。
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field

#: 本期唯一形态。改成 inform 要同时改 V7 §21.6.2 与本节的白名单/读回判据。
TRAP_FORM = "trap"

#: 本期只注册 trap-target 一个包。**第二个包（补 notify-view）经 2026-11-07 全网普查后
#: 仍不注册**：77 台并不都「只缺一个参数」，且「只补 group 一行就能发」从未在真机上
#: 单变量验证过（PLAN §8 第 4 条）。判据与分类见 `netpulse.trap_readiness`。
TRAP_TARGET_ID = "trap-target"

#: 华为 VRP 的 `usm-user` 行里，认证/加密参数的关键字。**老 VRP 省略 `group` 关键字时
#: 用来区分「用户名后面跟的是组名」还是「直接就是认证参数」**。
_USM_MODE_KEYWORDS = frozenset({
    "group", "authentication-mode", "privacy-mode", "acl", "cipher",
})

#: `.27` 当前固件。**只认实测过 trap 下发 + 读回 + 真机发出的这一条**。
TRAP_TESTED_FIRMWARES = frozenset({"V200R024C00SPC500"})

#: 链路 feature 的 `Current` 列必须都是 `on`（V7 §21.6.5 步骤 5）。
LINK_FEATURES = ("FMRuMngRuPortLinkUp", "FMRuMngRuPortLinkDown")

#: 两个链路通知的 OID（IF-MIB linkUp/linkDown），view 必须覆盖它们。
LINK_TRAP_OIDS = ("1.3.6.1.6.3.1.1.5.3", "1.3.6.1.6.3.1.1.5.4")

#: SNMP 视图里常见的名字 → OID 前缀。只用于判「这个 view 覆盖不覆盖 trap」。
_VIEW_ALIASES = {
    # `iso` = `1`，是整棵 MIB 的根。3 台老 VRP 写的是 `mib-view included HWview iso`，
    # 它实际覆盖 linkUp/linkDown；2026-11-07 之前这里漏了它，于是被判成
    # `view_not_covering_trap`——**别名表少一项，等于把能用的设备误判成不能用**。
    "iso": "1",
    "internet": "1.3.6.1",
    "mib-2": "1.3.6.1.2.1",
    "snmp": "1.3.6.1.2.1.11",
    "snmpmodules": "1.3.6.1.6.3",
    "snmptrap": "1.3.6.1.6.3.1.1.5",
    "ifmib": "1.3.6.1.2.1.31",
}

#: 拒绝 / 失败码。新增码要同步 `GUIDANCE`，否则 `refused` / `failed` 会变成死路。
UNSUPPORTED_VENDOR = "unsupported_vendor"
SWITCH_NOT_FOUND = "switch_not_found"
SWITCH_INACTIVE = "switch_inactive"
FIRMWARE_NOT_TESTED = "firmware_not_tested"
SYS_INFO_NO_V3 = "sys_info_no_v3"
USM_USER_MISSING = "usm_user_missing"
USM_USER_NOT_IN_GROUP = "usm_user_not_in_group"
GROUP_MISSING = "group_missing"
MISSING_NOTIFY_VIEW = "missing_notify_view"
VIEW_NOT_COVERING_TRAP = "view_not_covering_trap"
MISSING_FEATURE_TRAP_SWITCH = "missing_feature_trap_switch"
MISSING_ENGINE_ID = "missing_engine_id"
ENGINE_ID_MISMATCH = "engine_id_mismatch"
ENGINE_ID_UNREADABLE = "engine_id_unreadable"
TARGET_CONFLICT = "target_conflict"
TARGET_PRESENT = "target_present"
SYSNAME_MISMATCH = "sysname_mismatch"
DEVICE_UNREACHABLE = "device_unreachable"

GUIDANCE = {
    UNSUPPORTED_VENDOR: "本期只适配华为 VRP；非华为设备不进下发路径。",
    SWITCH_NOT_FOUND: "设备不在注册表里；先在台账登记该设备。",
    SWITCH_INACTIVE: "设备已停用；启用后再试。",
    FIRMWARE_NOT_TESTED: "该固件没有实测过 trap 下发；需先按 §15.9 做一次完整实测并入册。",
    SYS_INFO_NO_V3: "`snmp-agent sys-info version` 不含 v3；先由人工评估是否启用 v3，本包不代改。",
    USM_USER_MISSING: "设备上没有该 securityname 的 usm-user；先人工确认凭据档案与设备一致。",
    USM_USER_NOT_IN_GROUP: "usm-user 读不出组归属（老 VRP 省略 `group` 关键字的写法也已支持）；"
                           "先人工确认凭据配置，本包不改 user。注意老 VRP 的用户名可能是 `u2`。",
    GROUP_MISSING: "设备上没有该 group 行；先人工确认 v3 凭据配置。",
    MISSING_NOTIFY_VIEW: "group 行缺 `notify-view`；补它是改 group，不是本包的动作。"
                         "补偿草稿不可照抄，先人工评估后补。",
    VIEW_NOT_COVERING_TRAP: "view 没有覆盖 linkUp/linkDown 的 OID（1.3.6.1.6.3.1.1.5.3/.4）；"
                            "先人工补 view，本包不改 view。",
    MISSING_FEATURE_TRAP_SWITCH: "链路 feature 的 `Current` 列不是 on；本包不下发全局 `trap enable`"
                                 "（不可撤销残留 + 放大别人日志面），先人工评估。",
    MISSING_ENGINE_ID: "库里的 `snmp_engine_id` 为空，trap 路线无法按设备注册 usmUser；"
                       "先跑 `python -m netpulse.engine_id`（默认预演，加 `--confirm YES` 才写）"
                       "从 `config_backups` 回填。旧的单台 PoC 脚本已不是入口。",
    ENGINE_ID_MISMATCH: "库里的 `snmp_engine_id` 与设备 `local-engineid` 不一致；"
                        "设备可能重建过，重跑 `python -m netpulse.engine_id --overwrite --confirm YES` 再下发。",
    ENGINE_ID_UNREADABLE: "从 `display snmp-agent local-engineid` 读不出十六进制值；"
                          "先人工确认设备输出格式。",
    TARGET_CONFLICT: "已存在同地址/用户的 target-host，但版本/级别与本包不一致；"
                     "本包不自动改写别人的目标，先人工确认。",
    TARGET_PRESENT: "该设备已有完全相同的 target-host（地址 / 用户 / v3 / privacy）；无需重复下发。",
    SYSNAME_MISMATCH: "设备实际 sysname 与台账不一致；按 §5 的纪律，一条命令都不跑，先人工核对。",
    DEVICE_UNREACHABLE: "SSH 或只读命令失败；先确认设备可达与 SSH 凭据，本包没有写任何东西。",
    # apply 侧（不是前置拒绝，但同样要让 operator 看到下一步）
    "per_host_lock_busy": "该设备的 per-host 锁在 10 秒内没拿到（多半有采集轮在跑）；"
                          "本台未下发，等这一轮结束后重试。",
    "redis_unavailable": "Redis 不可用；写路径按纪律拒绝执行，本台未下发。先恢复 Redis。",
    "lock_error": "拿 per-host 锁时出错；写路径不允许降级成进程内锁，本台未下发。",
    "lock_renew_failed": "锁续租失败；按纪律已停止写设备。结果可能停在半途，先读回确认。",
    "cli_error": "设备回显里有 Error；本包已停手，具体错误行见 detail。",
    "readback_mismatch": "命令回显正常但读回三项不一致；不得当成功，先人工核对设备配置。",
    "system_view_failed": "进不去 system-view；本包未下发。先确认账号权限与设备提示符。",
    "apply_error": "未预期的异常；本台结果不确定，先读回设备确认实际状态。",
}


@dataclass(frozen=True)
class DeviceFacts:
    """dry-run 从设备读回的三份原文 + 台账里的两列。"""

    switch_id: int
    name: str
    ip_address: str
    vendor: str | None
    firmware: str | None
    engine_id_db: str | None
    config_text: str
    trap_all_text: str
    live_engine_id: str | None


@dataclass(frozen=True)
class Prereq:
    ok: bool
    code: str | None = None
    detail: dict = field(default_factory=dict)
    target_present: bool = False


def guidance(code: str | None) -> str:
    return GUIDANCE.get(code or "", "")


def normalize_engine_id(value: str | None) -> str:
    """去 `0x`、冒号、空格并转小写。空值返回空串，不抛。"""
    if not value:
        return ""
    text = str(value).strip().lower()
    text = re.sub(r"^0x", "", text)
    text = text.replace(":", "").replace(" ", "")
    return text


def valid_engine_id(value: str | None) -> bool:
    text = normalize_engine_id(value)
    return bool(re.fullmatch(r"[0-9a-f]{10,64}", text)) and len(text) % 2 == 0


def parse_local_engine_id(text: str) -> str | None:
    match = re.search(r"EngineID\s*[:：]\s*(0x)?([0-9A-Fa-f]+)", text or "")
    return match.group(2) if match else None


def _lines(text: str) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def sys_info_versions(config_text: str) -> list[str]:
    for line in _lines(config_text):
        parts = line.split()
        if parts[:3] == ["snmp-agent", "sys-info", "version"]:
            return parts[3:]
    return []


def usm_user_group(config_text: str, user: str) -> str | None:
    """`snmp-agent usm-user v3 u1 group nms01` → `nms01`；没有组归属返回 None。

    **两种 VRP 写法都要认**（2026-11-07 全库普查）：主力机型把组名写在单独的
    `… v3 u1 group nms01` 行里；3 台老 VRP（`V100R006C05`，id 319/820/822）把组名
    **直接跟在用户名后面**、省略 `group` 关键字：
    `… v3 u2 nms01 authentication-mode sha …`。
    只认前一种会把这 3 台误判成 `usm_user_not_in_group`。

    省略写法必须同时满足三条才认，避免把 `… v3 u1`（单独一行，只有 4 个 token）
    或 `… v3 u1 authentication-mode …`（没有组名）错读成组名：
    ① 该行以 `snmp-agent usm-user v3 <user>` 开头；② 用户名后至少还有两个 token；
    ③ 第一个不是认证/加密关键字，第二个**是**认证/加密关键字。
    """
    for line in _lines(config_text):
        parts = line.split()
        if parts[:4] != ["snmp-agent", "usm-user", "v3", user]:
            continue
        if "group" in parts:
            index = parts.index("group")
            if index + 1 < len(parts):
                return parts[index + 1]
            continue
        if (len(parts) >= 6
                and parts[4] not in _USM_MODE_KEYWORDS
                and parts[5] in ("authentication-mode", "privacy-mode")):
            return parts[4]
    return None


def usm_user_exists(config_text: str, user: str) -> bool:
    for line in _lines(config_text):
        parts = line.split()
        if parts[:4] == ["snmp-agent", "usm-user", "v3", user]:
            return True
    return False


def group_line(config_text: str, group: str) -> str | None:
    prefix = ["snmp-agent", "group", "v3", group]
    for line in _lines(config_text):
        if line.split()[:4] == prefix:
            return line
    return None


def notify_view_of(group_text: str | None) -> str | None:
    parts = (group_text or "").split()
    if "notify-view" in parts:
        index = parts.index("notify-view")
        if index + 1 < len(parts):
            return parts[index + 1]
    return None


def view_entries(config_text: str, view: str) -> list[str]:
    """该 view 的 `included` 条目（只取正向；`excluded` 不参与覆盖判断）。"""
    entries: list[str] = []
    for line in _lines(config_text):
        parts = line.split()
        if parts[:4] == ["snmp-agent", "mib-view", "included", view] and len(parts) >= 5:
            entries.append(parts[4])
    return entries


def _view_token_oid(token: str) -> str:
    token = token.strip()
    if token.lower() in _VIEW_ALIASES:
        return _VIEW_ALIASES[token.lower()]
    return token


def view_covers_trap(config_text: str, view: str) -> tuple[bool, list[str]]:
    """view 是否覆盖两个链路通知。返回 `(是否覆盖, 该 view 的条目)`。

    判据是「条目是目标 OID 的前缀」——`internet` 覆盖 `1.3.6.1…`，
    而只写了 `1.3.6.1.6.3.1.1.5.3` 的 view 只覆盖 linkDown、不覆盖 linkUp。
    """
    entries = view_entries(config_text, view)
    oids = [_view_token_oid(entry) for entry in entries]
    covered = all(
        any(target == oid or target.startswith(oid + ".") for oid in oids if oid[:1].isdigit())
        for target in LINK_TRAP_OIDS
    )
    return covered, entries


def trap_feature_state(trap_all_text: str, feature: str) -> tuple[str, str] | None:
    """`display snmp-agent trap all` 的一行 → `(Default, Current)`，**均小写**。

    表头是 `Trap name / Default switch status / Current switch status`；
    **只认 Current（第三列）**，Default 表示出厂默认，不代表此刻。

    2026-11-07 修：按**小写**比对 trap 名。V600R023（YunShan）把链路行印成
    全小写 `linkup` / `linkdown`，原先用 `parts[0] == feature` 精确匹配会静默
    返回 `None`；而 `prerequisites()` 里 `None` 与「feature 不存在」同形，
    于是设备明明有这个开关，也被判 `missing_feature_trap_switch`。
    回显列统一小写，调用方照旧判 `== "on"`。
    """
    wanted = (feature or "").lower()
    for line in _lines(trap_all_text):
        parts = line.split()
        if len(parts) >= 3 and parts[0].lower() == wanted:
            return parts[1].lower(), parts[2].lower()
    return None


def target_host_entries(config_text: str) -> list[dict]:
    """解析 running config 里的 `snmp-agent target-host …` 行。

    只接受**结构化字段**，不在这一层拼命令；`commands()` 才是唯一的命令出口。
    """
    entries: list[dict] = []
    for line in _lines(config_text):
        parts = line.split()
        if parts[:2] != ["snmp-agent", "target-host"] or len(parts) < 8:
            continue
        if parts[2] not in ("trap", "inform"):
            continue
        if "udp-domain" not in parts or "securityname" not in parts:
            continue
        form = parts[2]
        address = parts[parts.index("udp-domain") + 1]
        user = parts[parts.index("securityname") + 1]
        tail = parts[parts.index("securityname") + 2:]
        version = next((item for item in tail if re.fullmatch(r"v[123]", item)), None)
        level = next((item for item in tail if item in ("auth", "privacy")), None)
        entries.append({
            "form": form,
            "address": address,
            "user": user,
            "version": version,
            "level": level,
            "line": line,
        })
    return entries


def target_present(config_text: str, *, address: str, user: str, form: str = TRAP_FORM) -> bool:
    for entry in target_host_entries(config_text):
        if (entry["form"], entry["address"], entry["user"], entry["version"], entry["level"]) == (
            form, address, user, "v3", "privacy"
        ):
            return True
    return False


def target_conflict(config_text: str, *, address: str, user: str,
                    form: str = TRAP_FORM) -> dict | None:
    """同地址/用户已存在、但不是本包要的形态/版本/级别 → 返回那条，不自动改写。

    **形态不同也算冲突**：设备上已有 `inform` 目标时再叠加一条 `trap` 会变成两个去向，
    而 `noop` 的语义是「已经就是我们要的样子」。宁可 `refused`，让人先确认。
    """
    for entry in target_host_entries(config_text):
        if (entry["address"], entry["user"]) != (address, user):
            continue
        if entry["form"] != form or (entry["version"], entry["level"]) != ("v3", "privacy"):
            return entry
    return None


def validate_target(address: str, user: str) -> None:
    """地址与用户名只接受无空格 token，避免任何命令拼接。"""
    if not isinstance(address, str) or not isinstance(user, str):
        raise ValueError("target_address")
    try:
        parsed = ipaddress.ip_address(address.strip())
    except ValueError as exc:
        raise ValueError("target_address") from exc
    if parsed.version != 4:
        raise ValueError("target_address")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", user.strip()):
        raise ValueError("security_name")


def commands(address: str, user: str, form: str = TRAP_FORM) -> list[str]:
    """**命令的唯一出口。** 只接受结构化字段，界面与外部请求永远给不了命令文本。"""
    validate_target(address, user)
    if form != TRAP_FORM:
        raise ValueError("form")
    return [f"snmp-agent target-host {form} address udp-domain {address.strip()} "
            f"params securityname {user.strip()} v3 privacy"]


def undo_commands(address: str, user: str, form: str = TRAP_FORM) -> list[str]:
    """`undo` 截断到用户名：带 `v3` / `privacy` 会 `Too many parameters`（V7 §21.6.5）。"""
    validate_target(address, user)
    if form != TRAP_FORM:
        raise ValueError("form")
    return [f"undo snmp-agent target-host {form} address udp-domain {address.strip()} "
            f"params securityname {user.strip()}"]


def parse_readback_blocks(text: str) -> list[dict]:
    """`display snmp-agent target-host` → 每个 `Target-host NO. n` 一块。"""
    blocks: list[dict] = []
    current: dict | None = None
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("Target-host NO."):
            if current is not None:
                blocks.append(current)
            current = {}
            continue
        if current is None:
            continue
        match = re.match(r"([A-Za-z][A-Za-z \-]*?)\s*:\s*(.*)$", stripped)
        if match:
            key = re.sub(r"\s+", " ", match.group(1).strip()).lower()
            current[key] = match.group(2).strip()
    if current is not None:
        blocks.append(current)
    return blocks


def readback_verdict(text: str, *, address: str, user: str, form: str = TRAP_FORM) -> tuple[bool, dict]:
    """读回三项（地址 / 版本 v3 / 级别 privacy）+ 行数护栏。

    **残表与「本来只有一行」在返回值上一样**（V7 §21.6.5 步骤 6），所以
    除了字段匹配，还要求至少解析出一块、且原文长度过线。
    """
    blocks = parse_readback_blocks(text)
    detail = {"blocks": blocks, "expected": {"address": address, "user": user, "form": form}}
    if not blocks:
        detail["reason"] = "empty_readback"
        return False, detail
    if len((text or "").strip()) < 100:
        detail["reason"] = "short_readback"
        return False, detail
    for block in blocks:
        if (block.get("ip-address"), block.get("security name"), block.get("type"),
                block.get("version"), block.get("level")) == (address, user, form, "v3", "Privacy"):
            detail["matched"] = block
            return True, detail
    detail["reason"] = "fields_mismatch"
    return False, detail


@dataclass(frozen=True)
class ConfigPack:
    id: str
    form: str
    tested_firmwares: frozenset[str]

    def prerequisites(self, facts: DeviceFacts, *, address: str, user: str) -> Prereq:
        if (facts.vendor or "").lower() != "huawei":
            return Prereq(False, UNSUPPORTED_VENDOR, {"vendor": facts.vendor})
        if facts.firmware not in self.tested_firmwares:
            return Prereq(False, FIRMWARE_NOT_TESTED, {
                "firmware": facts.firmware, "tested": sorted(self.tested_firmwares)})

        versions = sys_info_versions(facts.config_text)
        if "v3" not in versions:
            return Prereq(False, SYS_INFO_NO_V3, {"versions": versions})

        if not usm_user_exists(facts.config_text, user):
            return Prereq(False, USM_USER_MISSING, {"security_name": user})
        group = usm_user_group(facts.config_text, user)
        if group is None:
            return Prereq(False, USM_USER_NOT_IN_GROUP, {"security_name": user})
        line = group_line(facts.config_text, group)
        if line is None:
            return Prereq(False, GROUP_MISSING, {"group": group})
        view = notify_view_of(line)
        if view is None:
            return Prereq(False, MISSING_NOTIFY_VIEW, {"group": group, "group_line": line})
        covered, entries = view_covers_trap(facts.config_text, view)
        if not covered:
            return Prereq(False, VIEW_NOT_COVERING_TRAP, {
                "view": view, "entries": entries, "needs": list(LINK_TRAP_OIDS)})

        feature_detail = {}
        for feature in LINK_FEATURES:
            state = trap_feature_state(facts.trap_all_text, feature)
            if state is None or state[1].lower() != "on":
                feature_detail[feature] = state
        if feature_detail:
            return Prereq(False, MISSING_FEATURE_TRAP_SWITCH, feature_detail)

        engine_db = normalize_engine_id(facts.engine_id_db)
        if not engine_db:
            return Prereq(False, MISSING_ENGINE_ID, {"engine_id_db": facts.engine_id_db})
        live = parse_local_engine_id(facts.live_engine_id or "")
        if not live:
            return Prereq(False, ENGINE_ID_UNREADABLE, {
                "raw": (facts.live_engine_id or "").strip()[:200]})
        if normalize_engine_id(live) != engine_db:
            return Prereq(False, ENGINE_ID_MISMATCH, {
                "engine_id_db": facts.engine_id_db, "engine_id_live": live})

        conflict = target_conflict(facts.config_text, address=address, user=user, form=self.form)
        if conflict is not None:
            return Prereq(False, TARGET_CONFLICT, conflict)

        return Prereq(True, None, {
            "group": group, "view": view, "engine_id": live,
            "target_present": target_present(
                facts.config_text, address=address, user=user, form=self.form),
        }, target_present=target_present(
            facts.config_text, address=address, user=user, form=self.form))

    def commands(self, address: str, user: str) -> list[str]:
        return commands(address, user, self.form)

    def undo_commands(self, address: str, user: str) -> list[str]:
        return undo_commands(address, user, self.form)

    def readback_verdict(self, text: str, *, address: str, user: str) -> tuple[bool, dict]:
        return readback_verdict(text, address=address, user=user, form=self.form)


TRAP_TARGET = ConfigPack(
    id=TRAP_TARGET_ID,
    form=TRAP_FORM,
    tested_firmwares=TRAP_TESTED_FIRMWARES,
)

#: 指令包注册表。**按 id 选包，永不接受命令文本。**
PACKS: dict[str, ConfigPack] = {TRAP_TARGET.id: TRAP_TARGET}


def get_pack(pack_id: str = TRAP_TARGET_ID) -> ConfigPack:
    try:
        return PACKS[pack_id]
    except KeyError as exc:
        raise ValueError("pack") from exc
