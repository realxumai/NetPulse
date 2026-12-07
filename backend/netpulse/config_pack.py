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

from netpulse import firmware_profiles as fp
from netpulse import isolate_vlan as iv

#: 本期唯一形态。改成 inform 要同时改 V7 §21.6.2 与本节的白名单/读回判据。
TRAP_FORM = "trap"

#: 本期只注册 trap-target 一个包。**第二个包经 2026-11-07 全网普查 + 两轮真机
#: 写实验（`.26` 单变量、`.67` 受控实测）后，随 B 拍板（2026-11-07 22:1x 用户确认）
#: 以 `snmp-link-trap` 注册**：例外通道是「逐台票据 + `risk_confirmed`」，不是改
#: `executable` 语义；该包撤销形态只用各固件上实测过的正向下发，残留风险在票据里显式确认。
TRAP_TARGET_ID = "trap-target"

#: 第二个指令包：把链路 trap 的三块设备侧前置（`notify-view`、全局开关、
#: feature 开关）补齐到「指定台」。**只含实测过的命令形态**：
#: V200R010 用「全局 enable（交互 Y）」——`.26` 五次实跑验证了 enable/disable
#: 切换与零残留撤销；feature 级 enable 在该代未验证接受性，由 dry-run 读回与
#: readback 门禁兜底。R021C01 用 feature 级形态（`.67` 实测被接受）。
SNMP_LINK_TRAP_ID = "snmp-link-trap"

#: 第三个指令包：只在本机创建隔离 VLAN（P2，2026-11-19）。**不碰端口、不碰
#: target-host、不读 trap 事实**；默认不 save。
ISOLATE_VLAN_ID = "isolate-vlan"

#: 隔离 VLAN 包的固件白名单。入册只认**本包命令形态**的「创建 → 读回 → 撤除 → 哈希回基线」。
#: - `V200R010C00SPC600`（`.26`）：`test/2026-11-19-isolate-vlan-26/`；
#: - `V200R024C00SPC500`（`.27`，2026-11-20）：`test/2026-11-20-isolate-vlan-27/`，
#:   基线 `a8550edc…` → 创建 `bf9f1e72…` → 撤除回 `a8550edc…`，端口列为空、启动配置无 3500、未 save。
#: `.27` 的 trap / shutdown 证据不能互推——本包只创建 VLAN，不碰端口。
ISOLATE_VLAN_TESTED_FIRMWARES = frozenset({
    "V200R010C00SPC600",
    "V200R024C00SPC500",
})

#: pack 2 的固件白名单 = 有**本包命令形态**写证据的代际（与 pack 1 的
#: `TRAP_TESTED_FIRMWARES` 互相独立——target-host 的撤销证据在 R024，链路开关
#: 的证据在 R010/R021C01，不许互推）。
LINK_TRAP_TESTED_FIRMWARES = frozenset({
    "V200R010C00SPC600",     # `.26`：notify-view 追加/撤销 + 全局开关切换，5 次零残留
    "V200R021C01SPC200",     # `.67`：feature 级 enable 被接受（撤销残留已由 B 接受）
    # `V100R006C05`（S2700 老 VRP，在册 3 台 319/820/822，含两种型号）——2026-11-10：
    # **group 行**（本包最核心的那条）在 `241.22` 上实测两轮零残留：
    #   正向 `snmp-agent group v3 nms01 privacy  read-view HWview notify-view HWview`
    #   → running 哈希 `de27ac28…` → `cd5dafb8…`，读回 group 行含 notify-view；
    #   撤销 = **原样重下发原 group 行**（不是 `undo`）→ 哈希**逐字节回 `de27ac28…`**。
    #   两次独立跑都成立、未 save、未重启（`test/2026-11-10-trap-24122-why-refused/`）。
    # **IFNET 那一条不重跑**：撤销形态已在两代固件上否证（见
    # `firmware_profiles.json` 的 `write_hazards.undo_feature_switch_leaves_residue`），
    # 正向有效性由同串 `241.21` 佐证——
    # 它 IFNET 已 on（`feature_names_off: []`）且真机收到过 link_down/link_up
    # （#62–#65，`test/2026-11-10-trap-port-name/`）。按纪律不在干净台上重跑已否证的撤销，
    # 因此**本串的 feature 级 enable 仍属「正向已证、撤销不可得」**，实际下发必须
    # 带 `risk_confirmed`（本包 `requires_risk_confirmation` 恒为 True，白名单不豁免它）。
    "V100R006C05",
})

#: 华为 VRP 的 `usm-user` 行里，认证/加密参数的关键字。**老 VRP 省略 `group` 关键字时
#: 用来区分「用户名后面跟的是组名」还是「直接就是认证参数」**。
_USM_MODE_KEYWORDS = frozenset({
    "group", "authentication-mode", "privacy-mode", "acl", "cipher",
})

#: pack-1（target-host）的写入白名单。**只认该固件上跑通过「下发 → 读回 → 撤销/恢复」
#: 三段的那一条**，同族/同型号/官方文档说支持都不算。
#:
#: 粒度是**固件串**，不是台：一条串入册 = 该串下全部在册设备一起放行
#: （下发仍逐台读 running config 现算，同串内部方言也不一致）。
TRAP_TESTED_FIRMWARES = frozenset({
    "V200R010C00SPC600",     # `.26`：新增目标 + 独立读回 + 撤销，哈希逐字节回基线（2026-11-29）
    "V200R024C00SPC500",     # `.27`：下发 + 读回 + 真机发出（2026-11-06 试点闭环）
    # `V100R006C05`（S2700 老 VRP，在册 3 台 319/820/822，含两种型号）：
    # 下发 `snmp-agent target-host trap address udp-domain … params securityname u v3 privacy`
    # → 读回三项一致（`test/2026-11-10-trap-readback-24121/`）
    # → 真机发出 link_down/link_up 均 `accepted`（`test/2026-11-10-trap-whitelist-24121/`）
    # → 撤销 `undo snmp-agent target-host <IP> securityname <USER>` 生效、加回后 running
    #   config **逐字节回基线** `79df24cd…dadb2ca`（同上留档 `probe_undo_*`）。
    # **撤销骨架与正向不同**（没有 `trap` / `address udp-domain` / `params`），
    # 照抄正向命令去 undo 必被拒；且**撤销成功时回显为空**，只能按读回判。
    "V100R006C05",
})

#: 【已退役出闸】2026-11-07 B 落地：前置判据改按固件字典
#: `fp.link_trap_names_for()`（IFNET linkUp/linkDown）；本常量只剩
#: `firmware_capability` 的对照展示在用，**不再是任何下发的判据**。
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
ALREADY_CONFIGURED = "already_configured"
RISK_CONFIRMATION_REQUIRED = "risk_confirmation_required"
GLOBAL_TRAP_SWITCH_STATE = "global_trap_switch_state"
SYSNAME_MISMATCH = "sysname_mismatch"
DEVICE_UNREACHABLE = "device_unreachable"
#: 读回**比对过**、但和预期不符（pack 1 = 三项不符；pack 2 = 还有剩余动作）。
READBACK_MISMATCH = "readback_mismatch"
#: 读回**没判出结论**：读回为空/过短，或重读时前置不通过（详情里带具体码）。
#: 2026-11-10 拆出来是因为把这一类也写成 `readback_mismatch`，界面会显示
#: 「读回三项不一致」——而那一刻根本没比对过三项，人只会去查不存在的「三项」。
READBACK_BLOCKED = "readback_blocked"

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
    # §30.15：这句话原来只说明「没动作」，用户拿着它对照能力页的「可下发」
    # 会读成矛盾。补一句读数来源——三块是**设备侧**读出来的，权威性高于离线
    # 配置文本；能力页那边如果还标缺，该以这里为准并去核对，而不是重下发。
    ALREADY_CONFIGURED: "链路 trap 的三块前置（notify-view / 全局开关 / feature 开关）"
                        "在本设备上已全部就绪；本包没有可写的动作。"
                        "这三块是按设备 `display snmp-agent trap all` 与 running config "
                        "的 Current 列现场读的，权威性高于离线配置文本；"
                        "若能力自检页仍标着缺件，以这条读数为准，先去核对证据再决定是否下发。",
    RISK_CONFIRMATION_REQUIRED: "本包含撤销形态受限的写命令（B 例外通道）："
                                "票据必须显式携带 `risk_confirmed: true`（逐台确认，进审计），"
                                "否则拒绝。回滚语义 = 正向下发原值（语义可回退），"
                                "零残留需重启设备（B 拍板已接受）。",
    GLOBAL_TRAP_SWITCH_STATE: "全局 `trap enable/disable` 行状态读不出来；"
                              "本包不猜。先人工读 `display current-configuration | include snmp-agent`。",
    SYSNAME_MISMATCH: "设备实际 sysname 与台账不一致；按 §5 的纪律，一条命令都不跑，先人工核对。",
    DEVICE_UNREACHABLE: "SSH 或只读命令失败；先确认设备可达与 SSH 凭据，本包没有写任何东西。",
    # apply 侧（不是前置拒绝，但同样要让 operator 看到下一步）
    "per_host_lock_busy": "该设备的 per-host 锁在 10 秒内没拿到（多半有采集轮在跑）；"
                          "本台未下发，等这一轮结束后重试。",
    "redis_unavailable": "Redis 不可用；写路径按纪律拒绝执行，本台未下发。先恢复 Redis。",
    "lock_error": "拿 per-host 锁时出错；写路径不允许降级成进程内锁，本台未下发。",
    "lock_renew_failed": "锁续租失败；按纪律已停止写设备。结果可能停在半途，先读回确认。",
    "cli_error": "设备回显里有 Error；本包已停手，具体错误行见 detail。",
    "readback_mismatch": "命令回显正常，但读回与预期不符：trap-target 看 target-host 的"
                         "地址 / 版本 / 级别三项；snmp-link-trap 重读后看还有没有剩余要补的动作"
                         "（见 detail.readback）。不得当成功，先人工核对设备配置。",
    "readback_blocked": "命令回显正常，但读回没判出结论：读回内容为空或过短，或重读设备时"
                        "前置检查不通过。具体码见 detail.readback.reason——"
                        "不得当成功，先按那个码核对设备（不是「配置不一致」）。",
    "save_unconfirmed": "保存既没读到成功回显，启动配置与运行配置的 snmp 段也对不上；"
                        "不得当已保存——再点一次保存，或人工在设备上执行 `save` 后"
                        "用 `display saved-configuration | include snmp-agent` 核对。",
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


@dataclass(frozen=True)
class PackPlan:
    """`plan()` 的返回：前置结果 + 本台要发的命令 / 撤销命令 + noop 判定。

    命令**按台现算**（group 行内容、缺哪块前置都是逐台读出来的），
    不接受调用方传入命令文本；`undo_commands` 按 `DeviceFacts.firmware` 从
    固件字典分派**该代实测过的撤销骨架**，未建档形态宁缺勿滥给空并标
    `undo_shape_unknown`（残留风险由 `risk_confirmed` 票据确认）。见 §30.28。
    """

    prereq: Prereq
    commands: tuple[str, ...] = ()
    undo_commands: tuple[str, ...] = ()
    noop_reason: str | None = None


def guidance(code: str | None) -> str:
    return GUIDANCE.get(code or "", "")


#: 读回详情里这些码意味着「真的比对过」：pack 1 的 `fields_mismatch`、
#: pack 2 的 `readback_mismatch`（还有剩余命令）。其余（`empty_readback` /
#: `short_readback` / 任何前置码如 `firmware_not_tested`）都是**没判出结论**。
_READBACK_COMPARED = frozenset({"fields_mismatch", READBACK_MISMATCH,
                                "vlan_in_use", "vlan_missing"})


def readback_reason(detail: dict | None) -> str:
    """把读回详情折成一个原因码：**只有比对过才允许说「不一致」**。

    2026-11-10 `241.21` 的事故：写入其实成功了，读回在重跑前置时被固件白名单
    拦住（`firmware_not_tested`），结果整条被写成 `readback_mismatch`，
    界面显示「命令回显正常但读回三项不一致」——那句话里没有一个字是对的。
    """
    code = (detail or {}).get("reason")
    return READBACK_MISMATCH if code in _READBACK_COMPARED else READBACK_BLOCKED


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


def usm_users(config_text: str, *, limit: int = 12) -> list[str]:
    """配置里出现过的 v3 用户名（去重、保持出现顺序，最多 `limit` 个）。

    用途只有一个：trap 下发表单里 securityname 的**候选**。它不参与任何判据——
    判据始终是 `usm_user_exists()` / `usm_user_group()` 对同一份文本的逐行核对。
    有候选才谈得上「必须与设备上的 usm-user 一致」：人不用凭记忆敲用户名，
    也不会把 `u1` 这种默认值当成设备真有的账号。
    """
    seen: list[str] = []
    for line in _lines(config_text):
        parts = line.split()
        if parts[:3] != ["snmp-agent", "usm-user", "v3"] or len(parts) < 4:
            continue
        name = parts[3]
        if name and name not in seen:
            seen.append(name)
        if len(seen) >= limit:
            break
    return seen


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


def read_view_of(group_text: str | None) -> str | None:
    """group 行里的 `read-view <NAME>`；没有返回 None（出站视图无处可指）。"""
    parts = (group_text or "").split()
    if "read-view" in parts:
        index = parts.index("read-view")
        if index + 1 < len(parts):
            return parts[index + 1]
    return None


def global_trap_switch_state(config_text: str) -> str | None:
    """全局开关行状态：`enable` / `disable` / `None`（无显式行 = 出厂默认，默认开）。

    **只认裸形态整行**（`snmp-agent trap enable|disable`，恰好 3 个 token）；
    feature 级行（`… trap enable feature-name …`）是另一条配置、不参与判断——
    2026-11-07 `.26` 实验证明这代固件上两者是不同的行，裸形态是总开关。
    """
    for line in _lines(config_text):
        parts = line.split()
        if (len(parts) == 3 and parts[:2] == ["snmp-agent", "trap"]
                and parts[2] in ("enable", "disable")):
            return parts[2]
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

    2026-11-09（§30.15）：真机回显是**三列空格分隔、无冒号**
    （`test/2026-10-17-p0-plan/trap_all.txt`：`linkDown  off  off`），
    但测试夹具与部分文档写成 `linkDown : off : on`。直接 `split()` 会把冒号
    当成一列，`parts[2]` 落在 Default 上——`default=off / current=on` 的
    设备就会被读成 off，进而多下发一条 enable。这里先剔掉纯分隔符 token，
    再把名字尾部的冒号去掉，两种写法都读对。
    """
    wanted = (feature or "").lower()
    for line in _lines(trap_all_text):
        parts = [col.rstrip(":").lower() for col in line.split() if col.strip(":")]
        if len(parts) >= 3 and parts[0] == wanted:
            return parts[1], parts[2]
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


def target_present(config_text: str, *, address: str, user: str, form: str = TRAP_FORM,
                   entries: list[dict] | None = None) -> bool:
    if entries is None:
        entries = target_host_entries(config_text)
    for entry in entries:
        if (entry["form"], entry["address"], entry["user"], entry["version"], entry["level"]) == (
            form, address, user, "v3", "privacy"
        ):
            return True
    return False


def target_conflict(config_text: str, *, address: str, user: str,
                    form: str = TRAP_FORM,
                    entries: list[dict] | None = None) -> dict | None:
    """同地址/用户已存在、但不是本包要的形态/版本/级别 → 返回那条，不自动改写。

    **形态不同也算冲突**：设备上已有 `inform` 目标时再叠加一条 `trap` 会变成两个去向，
    而 `noop` 的语义是「已经就是我们要的样子」。宁可 `refused`，让人先确认。

    `entries` 可传已解析的结果（§30.28 D5）：`prerequisites` 里一次解析后
    `target_conflict` / `target_present` 复用，避免同一份 config_text 被解析三遍。
    """
    if entries is None:
        entries = target_host_entries(config_text)
    for entry in entries:
        if (entry["address"], entry["user"]) != (address, user):
            continue
        if entry["form"] != form or (entry["version"], entry["level"]) != ("v3", "privacy"):
            return entry
    return None


def trap_delivery_state(config_text: str,
                        receive_address: str | None = None) -> dict:
    """**trap 到底送不送得到本机**——与「本包还要不要发命令」是两件事。

    为什么必须单独判（§30.17 之后 2026-11-10 `241.21` 现场暴露）：
    `snmp-link-trap` 的判据里**没有 target-host**（那是 pack 1 的职责），于是
    「三块前置已就绪 ⇒ `noop`」在界面上会被读成「trap 已经通了」。那台实测：
    预演说无需下发、复核三项 blocking 全过，而设备上**一条 target-host 都没有**
    ——没有接收端，IFNET 再 on 也一条都发不出来；人去设备上找「192.127.32.11
    配在哪」自然找不到。两份读数都没错，但它们都没回答「送不送得到」。

    状态（`state`）只有四种，**不猜**：

    - `ok`：已有 target-host 指向本机接收地址；
    - `no_target_host`：一条 `snmp-agent target-host` 都没有（241.21 就是这种）；
    - `points_elsewhere`：有 target-host，但都不是本机接收地址；
    - `receive_unknown`：产品侧没配接收地址，无从比对（读数是上下文，不判为通）。
    """
    hosts: list[str] = []
    for entry in target_host_entries(config_text):
        if entry["address"] not in hosts:
            hosts.append(entry["address"])
    recv = (receive_address or "").strip() or None
    if recv is None:
        # 只在这里懒加载：`app_settings` 会读磁盘，纯解析模块不该依赖它，
        # 也避免 import 环（`switch_capability` 已经在用它）。
        try:
            from .app_settings import receive_address as _receive_address
            recv = (_receive_address() or "").strip() or None
        except Exception:  # noqa: BLE001 —— 设置读不到只降级为「无从比对」
            recv = None
    if not hosts:
        state = "no_target_host"
    elif recv is None:
        state = "receive_unknown"
    elif recv in hosts:
        state = "ok"
    else:
        state = "points_elsewhere"
    return {"target_hosts": hosts, "receive_address": recv,
            "state": state, "ok": state in ("ok", "receive_unknown")}


def delivery_warning(delivery: dict | None) -> str:
    """把 `trap_delivery_state()` 的结论翻成一句能行动的实话。

    只对**送不到**的两种状态出话；`ok` / `receive_unknown` 返回空串（后者是
    「产品没配接收地址」，能力页顶部那张卡已经在说）。
    """
    state = (delivery or {}).get("state")
    recv = (delivery or {}).get("receive_address")
    hosts = (delivery or {}).get("target_hosts") or []
    if state == "no_target_host":
        return ("这台设备上没有任何 snmp-agent target-host，trap 发不出本机"
                f"（{recv or '接收地址未配置'}）。本包不管 target-host——"
                "要让它真的送过来，还得再用 trap-target 包下发一次接收端。")
    if state == "points_elsewhere":
        return (f"这台设备的 target-host 指向 {', '.join(hosts)}，不是本机"
                f"（{recv}），trap 会发到别处。本包不管 target-host——"
                "要用 trap-target 包改成指向本机。")
    return ""


def validate_user(user: str) -> None:
    """单独校验 securityname（§30.13）。

    不需要 target-host 的包也会用它查 `usm-user`，所以地址可以缺、用户不能缺。
    """
    if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", user.strip()):
        raise ValueError("security_name")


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
    validate_user(user)


def commands(address: str, user: str, form: str = TRAP_FORM) -> list[str]:
    """**命令的唯一出口。** 只接受结构化字段，界面与外部请求永远给不了命令文本。"""
    validate_target(address, user)
    if form != TRAP_FORM:
        raise ValueError("form")
    return [f"snmp-agent target-host {form} address udp-domain {address.strip()} "
            f"params securityname {user.strip()} v3 privacy"]


def undo_commands(address: str, user: str, form: str = TRAP_FORM,
                  *, firmware: str | None = None) -> list[str]:
    """按**固件字典**分派撤销骨架；`undo` 一律截断到 `securityname <USER>`。

    两代实测形态不同（V7 §21.6.5 / §30.28）：
    - `long`（R024 等）：`undo … trap address udp-domain <IP> params securityname <USER>`；
      带 `v3` / `privacy` 会 `Too many parameters`。
    - `short`（`V100R006C05`）：`undo … <IP> securityname <USER>`——`target-host`
      后面**直接吃 IP**，多写 `trap` / `address udp-domain` / `params` 全被拒
      （2026-11-10 `241.21` 六试 + `?` 探针取证），且撤销成功**回显为空**，
      只能按读回判。
    `firmware` 未建档 / 字典没登记形态时返回 `[]`：宁可不给参考命令，
    也不给一条会被设备拒绝的（票据与审计会带 `undo_shape_unknown` 标记）。
    """
    validate_target(address, user)
    if form != TRAP_FORM:
        raise ValueError("form")
    shape = fp.undo_target_host_shape_for(firmware)
    if shape is None:
        return []
    if shape == fp.UNDO_SHAPE_SHORT:
        return [f"undo snmp-agent target-host {address.strip()} "
                f"securityname {user.strip()}"]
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
    #: B 例外通道（2026-11-07 拍板）：为 True 的包，票据必须显式
    #: `risk_confirmed=true` 才允许 dry-run / apply（进审计，逐台确认）。
    requires_risk_confirmation: bool = False
    #: 下发时设备可能弹的交互确认提示（如 `"[Y/N]"`）。通道**只在回显里真的
    #: 出现该提示时**才补发应答，非交互固件行为不变。
    confirm_prompt: str | None = None
    #: §30.13（2026-11-09）：本包的命令里是否含 target-host 地址。
    #: `False` 的包（snmp-link-trap）界面不显示地址输入框，票据里的地址也不进
    #: 任何命令，因此「接收地址未配置」时不应被地址校验拦住。缺省 True = 最严。
    needs_target_address: bool = True
    #: P2（2026-11-19）：包里命令是否要用 SNMPv3 用户名 / 是否需要读 trap 事实。
    #: 隔离 VLAN 包两者都不需要；缺省 True 保持 trap 两个包的既有行为。
    needs_user: bool = True
    needs_trap_facts: bool = True

    def prerequisites(self, facts: DeviceFacts, *, address: str, user: str,
                      skip_firmware_gate: bool = False) -> Prereq:
        if (facts.vendor or "").lower() != "huawei":
            return Prereq(False, UNSUPPORTED_VENDOR, {"vendor": facts.vendor})
        if not skip_firmware_gate and facts.firmware not in self.tested_firmwares:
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

        # feature 判据按**固件字典**查名（2026-11-07 B 落地，§21.6.10）：
        # 出站链路事件走 IF-MIB 的 linkUp/linkDown，13 种实测固件都在 `IFNET`
        # 段；原硬编码 `LINK_FEATURES`（RUMNG 的 FMRuMngRuPortLink*）只在
        # 2 种固件存在，56 台会被误判 `missing_feature_trap_switch`。
        names = fp.link_trap_names_for(facts.firmware)
        if not names:
            return Prereq(False, MISSING_FEATURE_TRAP_SWITCH, {
                "firmware": facts.firmware,
                "reason": "固件字典没有本代的链路 trap 名；不回退硬编码"})
        feature_detail = {}
        for name in names:
            state = trap_feature_state(facts.trap_all_text, name)
            if state is None or state[1].lower() != "on":
                feature_detail[name] = state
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

        # 一次解析 target-host entries，target_conflict / target_present 复用（§30.28 D5）：
        # 原实现 target_conflict 调 1 次、target_present 调 2 次，各自内部又解析一遍
        # `facts.config_text`——同一份原文被解析三遍。
        th_entries = target_host_entries(facts.config_text)
        conflict = target_conflict(facts.config_text, address=address, user=user,
                                   form=self.form, entries=th_entries)
        if conflict is not None:
            return Prereq(False, TARGET_CONFLICT, conflict)
        present = target_present(facts.config_text, address=address, user=user,
                                 form=self.form, entries=th_entries)
        return Prereq(True, None, {
            "group": group, "view": view, "engine_id": live,
            "target_present": present,
        }, target_present=present)

    def commands(self, address: str, user: str) -> list[str]:
        return commands(address, user, self.form)

    def undo_commands(self, address: str, user: str,
                      firmware: str | None = None) -> list[str]:
        return undo_commands(address, user, self.form, firmware=firmware)

    def plan(self, facts: DeviceFacts, *, address: str, user: str,
             skip_firmware_gate: bool = False) -> PackPlan:
        """dry-run / apply 共用的逐台计划：前置 → noop → 命令。

        `skip_firmware_gate` 只由例外通道使用（`risk_confirmed` 票据显式豁免
        固件白名单，豁免记录进 detail / 审计）；缺省 False，行为不变。
        """
        prereq = self.prerequisites(facts, address=address, user=user,
                                    skip_firmware_gate=skip_firmware_gate)
        if not prereq.ok:
            return PackPlan(prereq=prereq)
        if skip_firmware_gate:
            # 豁免进 detail：审计与票据能看到「这张票跳过了固件白名单」。
            prereq = Prereq(True, None,
                            dict(prereq.detail, firmware_gate_override="risk_confirmed"),
                            target_present=prereq.target_present)
        if prereq.target_present:
            return PackPlan(prereq=prereq, noop_reason=TARGET_PRESENT)
        undo = tuple(self.undo_commands(address, user, firmware=facts.firmware))
        detail = prereq.detail
        if not undo:
            # 固件未建档（只有 `risk_confirmed` 豁免白名单时可能走到）：不给错
            # 撤销参考，也不静默——缺口写进 detail，票与审计都看得到。
            detail = dict(detail, undo_shape_unknown=True, firmware=facts.firmware)
        return PackPlan(
            prereq=Prereq(prereq.ok, prereq.code, detail,
                          target_present=prereq.target_present),
            commands=tuple(self.commands(address, user)),
            undo_commands=undo,
        )

    def readback_ok(self, dev, *, address: str, user: str,
                    skip_firmware_gate: bool = False) -> tuple[bool, dict]:
        """apply 的读回门禁：`display snmp-agent target-host` 三项一致。

        `skip_firmware_gate` 只为两个包**同签名**（`_apply_one` 通用调用）：
        本包的读回只比对 target-host 三项，不重跑前置，固件白名单不参与判定。
        """
        return self.readback_verdict(dev.read_targets(), address=address, user=user)

    def readback_verdict(self, text: str, *, address: str, user: str) -> tuple[bool, dict]:
        return readback_verdict(text, address=address, user=user, form=self.form)


TRAP_TARGET = ConfigPack(
    id=TRAP_TARGET_ID,
    form=TRAP_FORM,
    tested_firmwares=TRAP_TESTED_FIRMWARES,
)


@dataclass(frozen=True)
class LinkTrapPack:
    """第二个指令包 `snmp-link-trap`（B 例外通道，2026-11-07 拍板）。

    把链路 trap 的**设备侧**三块前置补到指定台：`notify-view`、全局开关、
    feature 开关（target-host 是 pack 1 的职责，本包不碰）。与 trap-target 的
    三个结构差异：

    1. **前置查的是「还缺什么」**，notify-view / feature 不是拒绝条件而是本包动作；
    2. **命令按台现算**（group 行逐字追加、缺哪块发哪块），撤销命令只收录
       该固件上实测过正向形态的条目；
    3. **`requires_risk_confirmation=True`**：feature 级 enable 的撤销形态
       在两代固件上都留残留（B 已接受），票据必须显式确认。

    全局开关策略：**只在现有行为 `trap disable` 时才发 `trap enable`**——
    无显式行 = 出厂默认已开，不发（§21.6.5 纪律：不放大不必要的变化面）。
    feature 级形态按固件查字典（`link_trap_feature_for`），V200R010 上该形态
    的接受性未验证——由 readback 门禁兜底（Current 没变 on 就 failed，不假成功）。
    """

    id: str = SNMP_LINK_TRAP_ID
    form: str = TRAP_FORM
    tested_firmwares: frozenset[str] = LINK_TRAP_TESTED_FIRMWARES
    requires_risk_confirmation: bool = True
    confirm_prompt: str | None = "[Y/N]"
    # 本包补的是 notify-view / 全局开关 / IFNET 开关，**不碰 target-host**。
    # 见 §30.13：不该要求一个界面上根本不显示、命令里也用不到的 IPv4。
    needs_target_address: bool = False

    def _prerequisites(self, facts: DeviceFacts, user: str,
                       skip_firmware_gate: bool = False) -> Prereq:
        """与 trap-target 共享的底座：vendor / 固件白名单 / v3 / usm / group /
        read-view 覆盖 / engineID。**不查** notify-view 与 feature 开关
        （那是本包要补的）。"""
        if (facts.vendor or "").lower() != "huawei":
            return Prereq(False, UNSUPPORTED_VENDOR, {"vendor": facts.vendor})
        if not skip_firmware_gate and facts.firmware not in self.tested_firmwares:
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
        read_view = read_view_of(line)
        if read_view is None:
            return Prereq(False, VIEW_NOT_COVERING_TRAP, {
                "group": group, "group_line": line,
                "reason": "group 行没有 read-view；notify-view 无处可指"})
        covered, entries = view_covers_trap(facts.config_text, read_view)
        if not covered:
            return Prereq(False, VIEW_NOT_COVERING_TRAP, {
                "view": read_view, "entries": entries, "needs": list(LINK_TRAP_OIDS)})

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

        return Prereq(True, None, {
            "group": group, "group_line": line, "read_view": read_view,
            "engine_id": live,
            "notify_view_present": notify_view_of(line) is not None,
            "global_switch": global_trap_switch_state(facts.config_text),
        })

    def plan(self, facts: DeviceFacts, *, address: str, user: str,
             skip_firmware_gate: bool = False) -> PackPlan:
        prereq = self._prerequisites(facts, user, skip_firmware_gate)
        if not prereq.ok:
            return PackPlan(prereq=prereq)
        if skip_firmware_gate:
            prereq = Prereq(True, None, dict(prereq.detail,
                                             firmware_gate_override="risk_confirmed"))

        detail = dict(prereq.detail)
        # §30.18（2026-11-10 `241.21`）：本包的判据里**没有** target-host
        # （那是 pack 1 的职责），但「三块前置就绪 ⇒ noop」不等于「trap 送得到」。
        # 那台实测就是「预演无需下发 + 复核三项全过 + 设备一条 target-host 都没有」，
        # 人去设备上找接收地址自然找不到。把送达状态一并读出来，界面直说。
        detail["delivery"] = trap_delivery_state(facts.config_text)
        line: str = detail["group_line"]
        read_view: str = detail["read_view"]
        commands: list[str] = []
        undo: list[str] = []

        if notify_view_of(line) is None:
            # 逐字追加到行尾，不重写原有 privacy / read-view（§21.6.10 纪律）。
            commands.append(f"{line} notify-view {read_view}")
            undo.append(line)  # 撤销 = 正向重下发原 group 行（.26 五次实跑验证）

        if detail["global_switch"] == "disable":
            # `.26` 实测：这代固件上 disable/enable 是同一行的两个状态，切换
            # 交互式答 Y；撤销 = 正向下发 `trap disable`（零残留，5 次验证）。
            commands.append("snmp-agent trap enable")
            undo.append("snmp-agent trap disable")
        elif detail["global_switch"] is None:
            # 无显式行 = 出厂默认开。**不猜**：没有行也不发命令。
            pass

        feature = fp.link_trap_feature_for(facts.firmware)
        names = fp.link_trap_names_for(facts.firmware)
        if not feature or not names:
            return PackPlan(prereq=Prereq(False, MISSING_FEATURE_TRAP_SWITCH, {
                "firmware": facts.firmware, "reason": "字典没有本固件的链路 trap 记录"}))
        off_names = [
            name for name in names
            if (trap_feature_state(facts.trap_all_text, name) or ("", "off"))[1] != "on"
        ]
        if off_names:
            commands.append(f"snmp-agent trap enable feature-name {feature}")
            # 撤销：feature 级 disable 形态在两代固件上都未验证 / 留残留
            # （write-67 实测），**不收录**；语义回滚 = 全局 disable（上面已收录），
            # 零残留 = 重启（B 拍板接受，票据 risk_confirmed 覆盖）。

        detail["missing"] = {
            "notify_view": notify_view_of(line) is None,
            "global_switch": detail["global_switch"] == "disable",
            "feature_switch": bool(off_names),
            "feature_names_off": off_names,
        }
        if not commands:
            return PackPlan(
                prereq=Prereq(True, None, detail),
                noop_reason=ALREADY_CONFIGURED,
            )
        # 撤销按**应用顺序的逆序**（后开的前关）；feature 级 enable 无已验证的
        # 撤销形态、不进 undo（语义回滚靠全局 disable，零残留靠重启——B 接受）。
        return PackPlan(prereq=Prereq(True, None, detail),
                        commands=tuple(commands), undo_commands=tuple(reversed(undo)))

    def readback_ok(self, dev, *, address: str, user: str,
                    skip_firmware_gate: bool = False) -> tuple[bool, dict]:
        """读回门禁：重读三份原文、重跑 plan —— **noop 才是成功**
        （三块前置全部就绪），还有剩余命令就不得当成功。

        **`skip_firmware_gate` 必须与写前同口径**（2026-11-10 `241.21` 事故）：
        例外通道的票据本来就是在白名单外的固件上写的（`risk_confirmed` 显式豁免，
        已进审计），读回若再按白名单判，这台**永远**判不通过——实测 V100R006C05
        两条命令都写进去了、三块全就绪，票据却记 `failed`，人拿着「读回三项不一致」
        去查一个根本不存在的不一致。豁免是**票据级**的决定，不是某个步骤的开关。
        """
        facts = dev.read_facts()
        plan = self.plan(facts, address=address, user=user,
                         skip_firmware_gate=skip_firmware_gate)
        if not plan.prereq.ok:
            return False, {"reason": plan.prereq.code, "detail": plan.prereq.detail}
        if plan.noop_reason == ALREADY_CONFIGURED:
            return True, {"detail": plan.prereq.detail, "all_configured": True}
        return False, {"reason": "readback_mismatch", "remaining_commands": list(plan.commands)}


@dataclass(frozen=True)
class IsolateVlanPack:
    """第三个指令包：在本机创建隔离 VLAN（P2，2026-11-19）。

    与两个 trap 包的结构差异：

    1. **不读 trap 事实**（`needs_trap_facts=False`）——建 VLAN 不需要
       `display snmp-agent trap all` 与 engineID，前置失败不该拦住 VLAN；
    2. **不需要 SNMPv3 用户名**（`needs_user=False`），入参校验不调用
       `validate_user`；
    3. 只做 `vlan batch <vid>`，**不碰任何端口**；`undo` 只针对本次新建的 VLAN；
    4. `partial`（有 SVI 或被 trunk/hybrid 承载）**不是 no-op 成功**，而是拒绝
       `vlan_in_use`——配置了但不可用于隔离。

    默认 `vlan_id=3500`；P3 接策略级字段时仍走同一个类，不改骨架。
    """

    id: str = ISOLATE_VLAN_ID
    form: str = ISOLATE_VLAN_ID
    tested_firmwares: frozenset[str] = ISOLATE_VLAN_TESTED_FIRMWARES
    requires_risk_confirmation: bool = False
    confirm_prompt: str | None = None
    needs_target_address: bool = False
    needs_user: bool = False
    needs_trap_facts: bool = False
    vlan_id: int = iv.DEFAULT_ISOLATE_VLAN

    def prerequisites(self, facts: DeviceFacts, *, address: str = "", user: str = "",
                      skip_firmware_gate: bool = False) -> Prereq:
        if (facts.vendor or "").lower() != "huawei":
            return Prereq(False, UNSUPPORTED_VENDOR, {"vendor": facts.vendor})
        if not skip_firmware_gate and facts.firmware not in self.tested_firmwares:
            return Prereq(False, FIRMWARE_NOT_TESTED, {
                "firmware": facts.firmware, "tested": sorted(self.tested_firmwares)})
        parsed = iv.evaluate_config(facts.config_text, self.vlan_id)
        detail = {"vlan_id": self.vlan_id, **parsed}
        if parsed["state"] == "partial":
            return Prereq(False, "vlan_in_use", detail)
        return Prereq(True, None, detail)

    def commands(self, address: str = "", user: str = "") -> list[str]:
        return [f"vlan batch {self.vlan_id}"]

    def undo_commands(self, address: str = "", user: str = "",
                      firmware: str | None = None) -> list[str]:
        return [f"undo vlan batch {self.vlan_id}"]

    def plan(self, facts: DeviceFacts, *, address: str = "", user: str = "",
             skip_firmware_gate: bool = False) -> PackPlan:
        prereq = self.prerequisites(facts, address=address, user=user,
                                    skip_firmware_gate=skip_firmware_gate)
        if not prereq.ok:
            return PackPlan(prereq=prereq)
        if skip_firmware_gate:
            prereq = Prereq(True, None,
                            dict(prereq.detail, firmware_gate_override="risk_confirmed"))
        if prereq.detail.get("state") == "ok":
            return PackPlan(prereq=prereq, noop_reason="vlan_present")
        return PackPlan(prereq=prereq,
                        commands=tuple(self.commands()),
                        undo_commands=tuple(self.undo_commands()))

    def readback_ok(self, dev, *, address: str = "", user: str = "",
                    skip_firmware_gate: bool = False) -> tuple[bool, dict]:
        """读回必须重新判「存在且可用」，不能只看 `vlan batch` 含 3500。"""
        parsed = iv.evaluate_config(dev.read_config(), self.vlan_id)
        if parsed["state"] == "ok":
            return True, {"vlan": parsed}
        reason = "vlan_in_use" if parsed["state"] == "partial" else "vlan_missing"
        return False, {"reason": reason, "vlan": parsed}


ISOLATE_VLAN = IsolateVlanPack()
SNMP_LINK_TRAP = LinkTrapPack()

#: 指令包注册表。**按 id 选包，永不接受命令文本。**
PACKS: dict[str, object] = {
    TRAP_TARGET.id: TRAP_TARGET,
    SNMP_LINK_TRAP.id: SNMP_LINK_TRAP,
    ISOLATE_VLAN.id: ISOLATE_VLAN,
}


def get_pack(pack_id: str = TRAP_TARGET_ID) -> "ConfigPack | LinkTrapPack | IsolateVlanPack":
    try:
        return PACKS[pack_id]
    except KeyError as exc:
        raise ValueError("pack") from exc
