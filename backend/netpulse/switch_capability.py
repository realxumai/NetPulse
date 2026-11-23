"""设备能力自检（2026-11-08，§26）。

**离线判据模块**：只读一份配置备份原文，判一台交换机四类能力的状态。
不连设备、不发命令、不写库——页面加载时批量调用的是「最新一份备份」，
备份的时效问题由调用方用 `backup_at` 展示，本模块只对文本负责。

**「版本时间」≠「证据时刻」（2026-11-09，§30.11）**：`config_backups` 只在
配置内容变化时插入新行（checksum 判重），所以一台 21 天没改过配置的设备，
`backup_at` 会一直停在 21 天前；但每次成功从设备读到配置、校验和一致，
`switches.last_backup_time` 都会刷新——那一刻恰恰证明了「这份旧文本与设备
此刻逐字一致」。只看 `backup_at` 会把刚一键核对完的 72 台误标「超龄，
能力读数不可当真」。判时效要看 **证据时刻 = max(版本时间, 核实时刻)**，
两个时间都如实展示，不许改 `backup_at` 去伪造版本。详见 `config_evidence()`。

四态语义（2026-11-08 用户拍板，**配置维度与动作维度分离**）：

- `ok`（具备）：该能力的关键命令齐且使能完整；
- `partial`（残缺）：**有部分命令但有缺失、使能不完整**——纯配置维度，与固件无关；
- `none`（无）：一条相关命令都没有；
- `pushable`（可下发）：**不是并列状态，是叠加在 `partial` / `none` 上的动作角标**
  ——缺的件恰好是产品指令包能推的（固件在实测白名单内）。列表主标签永远是
  设备的真实配置状态；固件字典更新后角标自动跟着变，状态本身不动。

trap「具备」的口径（2026-11-08 用户拍板）：target-host **必须指向 NetPulse**
（接收地址，未配置时降级为「配了即具备（指向未核）」并在 detail 里
如实标注）。指向别处 = trap 发给了别人，NetPulse 收不到，按残缺算。
**§30.14（2026-11-09）**：接收地址改由 `app_settings` 统一给——网页设置
优先、`TRAP_RECEIVE_ADDRESS` 兜底；本模块不自己读 env，避免判据与页面
「当前生效地址」各读一份、改了网页设置却仍按旧地址判指向。

syslog / 时区 / NTP **没有指令包**，`pushable` 恒为假——产品不暗示能推。

第二轮（2026-11-08 用户拍板）：残缺要**归因**（配置丢失 vs 未配置过，
看历史备份判过「具备」没有）；修复不能只靠备份还原，要按缺的件从**已知
固件版本的配置命令记录**里找参考下发——trap 走固件字典 `command_drafts`，
syslog/时区/NTP 用本机历史或同固件具备设备的真实备份行。线索恒只读参考，
`executable=False`，不改变四态本身。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from netpulse import app_settings
from netpulse import config_pack as cp
from netpulse import isolate_vlan as iv
from netpulse import trap_readiness as tr

#: NetPulse 自己的 trap 接收地址。缺省未配置 ⇒ 「指向」无法判定，
#: trap 具备降级为「配了 target-host 即具备（指向未核）」，调用方要展示这一点。
#: §30.14：常量只是兼容别名，真相来源在 `app_settings`（网页设置 > env）。
RECEIVE_ADDRESS_ENV = app_settings.ENV_KEY

#: 配置证据（版本时间或核实时刻，取较新者）超过这个天数，读数红显带时效。
#: 2026-11-09 之前比的是 `backup_at` 一个时间，见 `config_evidence()`。
BACKUP_STALE_DAYS = 7

#: 在线判据：**状态探测**（`switch_status`）最近一次答话为 `online`，且样本未过期。
#: 2026-11-09 之前这里按 `switches.last_collect_time` 判，那是**配置采集**的节奏
#: （现场 73/77 台超过一天才采一次），于是同一时刻设备状态页 76 台在线、能力页
#: 4 台在线。两页必须同一把尺子，判法共用 `status_service.reach_of()`。
STATUS_ONLINE = "online"

OK = "ok"
PARTIAL = "partial"
NONE = "none"
NO_BACKUP = "no_backup"
#: 只能表示「不知道」：当场核对超时 / 报错 / 设备不支持，或备份与当场结果冲突。
#: **不是「不存在」**，界面文案必须写「无法核对」而不是「无」。
UNKNOWN = "unknown"

CAP_CODES = ("trap_send", "syslog_center", "clock_timezone", "ntp_server",
             "isolate_vlan")

#: 缺失件前缀 → 覆盖它的指令包。**顺序即建议下发顺序**：
#: `snmp-link-trap` 补 notify-view / 全局开关 / IFNET 开关，`trap-target`
#: 只补 target-host 且**要求前三项已就绪**（`.26` 真机实证：缺 notify-view 时
#: pack 1 直接 `refused`）——两件都缺就必须先 pack 2 后 pack 1。
#: 前缀匹配而非全等：`target-host` 还有「未指向 NetPulse（现为 …）」的变体。
#:
#: §30.15（2026-11-09）：`IFNET 开关` 这一条**已不再由离线判据产出**（改列
#: `detail.unverified`）。保留映射是因为它仍是真缺时的正确归属——将来把在线
#: 核对结果（`display snmp-agent trap all` 的 Current=off）接进 missing 时，
#: 这条就能直接用，不必再改判据表。
_PUSH_ROUTES = (
    ("notify-view", "snmp-link-trap"),
    ("全局开关", "snmp-link-trap"),
    ("IFNET 开关", "snmp-link-trap"),
    ("target-host", "trap-target"),
    # 隔离 VLAN 的缺件是「VLAN 3500 不存在」；稳定键用能力名，不用中文文案。
    # 排在 trap 两个包之后——trap 是既有闭环，隔离 VLAN 是新增动作。
    ("隔离 VLAN", "isolate-vlan"),
)
_PUSH_ORDER = ("snmp-link-trap", "trap-target", "isolate-vlan")


def push_route(missing: list[str], firmware: str | None) -> dict:
    """把缺失件映射到「哪个包能补」，供界面预选下发入口。

    只认 `PACKS[id].tested_firmwares` 内的固件：不在白名单的包**不许预选**，
    否则人点下去只会拿到 `firmware_not_tested`——那个拒绝在点之前就该说清。
    映射到包但不属任何包、或固件不在该包白名单的项进 `uncovered`，界面按
    「产品补不了，走现场人工/例外流程」展示，不暗示能推。
    """
    fw = firmware or ""
    buckets: dict[str, list[str]] = {}
    uncovered: list[str] = []
    for item in missing:
        pack_id = next((pid for prefix, pid in _PUSH_ROUTES
                        if item.startswith(prefix)), None)
        if pack_id is None or fw not in cp.PACKS[pack_id].tested_firmwares:
            uncovered.append(item)
            continue
        buckets.setdefault(pack_id, []).append(item)
    order = [pid for pid in _PUSH_ORDER if pid in buckets]
    # §30.26：pack-1（trap-target）的前置要求 group 行已有 notify-view、全局开关
    # 未 disable、链路 feature 已开（`config_pack`:704 起），而补这三件的只能是
    # pack-2。**缺件映射是逐项独立的，但它漏了这条顺序依赖**：固件只认 pack-1
    # 时，前置缺件落进 uncovered、order 里却仍留着 trap-target ⇒ 页面说可下发，
    # 点预演必被 `missing_notify_view` 拒。pack-2 不在顺序里就把 pack-1 摘掉，
    # 与「先 pack-2 后 pack-1」的操作纪律一致。
    prereq_gap = any(item.startswith(("notify-view", "全局开关", "IFNET 开关"))
                     for item in missing)
    if prereq_gap and "snmp-link-trap" not in order and "trap-target" in order:
        uncovered.extend(buckets.pop("trap-target", []))
        order = [pid for pid in order if pid != "trap-target"]
    return {
        "packs": [{
            "id": pid,
            "items": buckets[pid],
            # `snmp-link-trap` 的 feature 级 enable 撤销留残留（B 已接受），
            # 票据必须显式 `risk_confirmed`；界面据此要求勾确认。
            "requires_risk_confirmation": bool(
                getattr(cp.PACKS[pid], "requires_risk_confirmation", False)),
        } for pid in order],
        "order": order,
        "uncovered": uncovered,
    }

_TARGET_HOST_RX = re.compile(
    r"^\s*snmp-agent\s+target-host\s+.*?address\s+udp-domain\s+(\S+)", re.IGNORECASE)
_LOGHOST_RX = re.compile(r"^\s*info-center\s+loghost\s+(\d{1,3}(?:\.\d{1,3}){3})")
_LOGHOST_ANY_RX = re.compile(r"^\s*info-center\s+loghost\b")
_TIMEZONE_RX = re.compile(
    r"^\s*clock\s+timezone\s+\S+\s+(add|minus)\s+(\d{1,2}):(\d{2}):(\d{2})", re.IGNORECASE)
_NTP_SERVER_RX = re.compile(r"^\s*ntp-service\s+unicast-server\s+(\S+)")
_NTP_ANY_RX = re.compile(r"^\s*ntp-service\b")
# 2026-11-09 §30.12：这两条原来**少了 MULTILINE**，`^…$` 只匹配整份文本的
# 首尾，对多行 running config 永远匹配不上 ⇒ 真库 77/77 台全被读成
# `default`（其中 3 台明明有裸 `snmp-agent trap enable`）。逐行锚定才读得到。
# 注意只认**裸形态**三 token 行；`feature-name …` 是另一条配置，不参与判断。
_GLOBAL_TRAP_ON_RX = re.compile(r"^\s*snmp-agent\s+trap\s+enable\s*$",
                                re.IGNORECASE | re.MULTILINE)
_GLOBAL_TRAP_OFF_RX = re.compile(r"^\s*snmp-agent\s+trap\s+disable\s*$",
                                 re.IGNORECASE | re.MULTILINE)
_FEATURE_TRAP_RX = re.compile(
    r"^\s*snmp-agent\s+trap\s+enable\s+feature-name\s+(\S+)", re.IGNORECASE)


def receive_address() -> str | None:
    """NetPulse 的 trap 接收地址（网页设置 > env，都未配置返回 None）。

    **每次判据现读文件**（`app_settings` 按 mtime 缓存），所以网页保存后
    不用重启 API 就影响「target-host 是否指向 NetPulse」的判定。旧测试用
    `patch.dict(os.environ, ...)` 仍有效：网页设置文件没写时 env 就是唯一来源。
    """
    return app_settings.receive_address()


@dataclass(frozen=True)
class Capability:
    """一类能力的判据结果。`detail` 给证据抽屉（原文行 / IP 列表 / 缺件清单）。"""
    code: str
    state: str                     # ok / partial / none / no_backup
    pushable: bool = False         # 只有 trap 可能真
    summary: str = ""              # 按钮上的短文案（如 "具备 ×3" / "缺 notify-view"）
    detail: dict = field(default_factory=dict)


def parse_target_hosts(config_text: str) -> list[str]:
    """配置里全部 `snmp-agent target-host` 的地址（去重保序）。"""
    out: list[str] = []
    for line in (config_text or "").splitlines():
        match = _TARGET_HOST_RX.match(line)
        if match and match.group(1) not in out:
            out.append(match.group(1))
    return out


def parse_loghosts(config_text: str) -> tuple[list[str], bool]:
    """`(loghost IP 列表, 是否出现 loghost 关键词)`。

    `info-center loghost source Vlanif…` 是源接口绑定不是目的地址；
    只有这类行没有 IP 时算残缺。
    """
    ips: list[str] = []
    any_line = False
    for line in (config_text or "").splitlines():
        if _LOGHOST_ANY_RX.match(line):
            any_line = True
        match = _LOGHOST_RX.match(line)
        if match and match.group(1) not in ips:
            ips.append(match.group(1))
    return ips, any_line


def parse_timezone(config_text: str) -> dict | None:
    """第一条 `clock timezone` 行的 `(名称, 符号, 偏移分钟, 秒)`；没有该行返回 None。

    `_TIMEZONE_RX` 已捕获秒组（第 4 组），`seconds` 一并带出；`offset_min` 保持整数
    分钟不动，避免改下游「按分钟」的口径。
    """
    for line in (config_text or "").splitlines():
        match = _TIMEZONE_RX.match(line)
        if match:
            sign = 1 if match.group(1).lower() == "add" else -1
            offset = sign * (int(match.group(2)) * 60 + int(match.group(3)))
            return {
                "name": match.group(0).split()[2],
                "offset_min": offset,
                "seconds": sign * int(match.group(4)),
            }
    return None


def parse_ntp(config_text: str) -> tuple[list[str], bool]:
    """`(NTP 服务器列表, 是否出现 ntp-service 关键词)`。"""
    servers: list[str] = []
    any_line = False
    for line in (config_text or "").splitlines():
        if _NTP_ANY_RX.match(line):
            any_line = True
        match = _NTP_SERVER_RX.match(line)
        if match and match.group(1) not in servers:
            servers.append(match.group(1))
    return servers, any_line


def _trap_parts(config_text: str) -> dict:
    """trap 三件套 + 全局开关的**离线读数**（§30.12，2026-11-09 订正语义）。

    `ifnet_feature_on` 只表示「配置里有没有显式 `feature-name IFNET` 正向行」，
    **不是设备开关状态**：13 种实测固件该 feature 的 Default 全 off，但裸形态
    `snmp-agent trap enable` 会把 `display snmp-agent trap all` 里各 feature 的
    Current 列置 on，而那份读数根本不在配置备份里。真库 77/77 台配置都没有该
    显式行 ⇒ 这一项恒 False，属于**离线证据不足**，不能据此断言设备没开，
    更不能说整机发不出 trap（IFNET 段只管 linkUp/linkDown 等接口类通知）。
    `.27` 的反证：配置无该行，11-06 GE0/0/2 拔插仍收到 link_down/link_up。
    """
    text = config_text or ""
    hosts = parse_target_hosts(text)
    feature_on = False
    feature_lines: list[str] = []
    for line in text.splitlines():
        match = _FEATURE_TRAP_RX.match(line)
        if match:
            feature_lines.append(line.strip())
            if match.group(1).upper() == "IFNET":
                feature_on = True
    global_switch = "default"
    if _GLOBAL_TRAP_OFF_RX.search(text):
        global_switch = "disable"
    elif _GLOBAL_TRAP_ON_RX.search(text):
        global_switch = "enable"
    inspection = tr.inspect_config(text)
    return {
        "target_hosts": hosts,
        "notify_view": inspection.get("notify_view"),
        "view_covers_trap": bool(inspection.get("view_covers_trap")),
        "global_switch": global_switch,
        "ifnet_feature_on": feature_on,
        "feature_lines": feature_lines,
        "snmp_any": bool(
            hosts or feature_lines or "snmp-agent" in text),
    }


def trap_capability(config_text: str, *, firmware: str | None = None) -> Capability:
    """trap 配置就绪度。**离线**：判据全部来自备份原文，是配置维度读数。

    「具备」= target-host 指向 NetPulse + notify-view 覆盖 + 全局开关未显式
    disable（§30.15，2026-11-09 订正）。

    **IFNET 不算缺件**（`unverified` 而非 `missing`）：离线只能证明「配置里有
    没有显式 `feature-name IFNET` 行」，证明不了设备开关状态——该 feature 出厂
    Default=off，而裸 `snmp-agent trap enable` 会把 `display snmp-agent trap
    all` 的 Current 列置 on，那份读数不进 running config。真库 77/77 台都没有
    显式行（零区分度），`.27` 无此行仍实测收到 4 条链路 trap，`.26` 连设备读到
    Current=on。所以它**不影响 state / pushable，也不驱动下发**；要证实只能连
    设备读 Current 列。旧口径把它当缺件，导致「列表说可下发、走查说无需下发」
    的自相矛盾（2026-11-09 用户实测复现）。
    """
    parts = _trap_parts(config_text)
    receive = receive_address()
    missing: list[str] = []
    # §30.26（2026-11-10 阶段体检）：`view_covers_trap` 答的是「某个 view 的
    # mib-view 行覆不覆盖 trap OID」，**答不了**「group 行有没有 notify-view 这个
    # 实参数」。pack-1 的前置（`config_pack.ConfigPack.prerequisites`）只看后者：
    # 没有就 `missing_notify_view` 直接 refused，哪怕 read-view 覆盖了整棵 iso 树。
    # 拿覆盖冒充就绪，页面就会对一个必然被拒的动作显示「可下发」——现场 820/822
    # 正是「group 行无 notify-view + mib-view included HWview iso」。两个条件都要
    # 查：缺实参数 → pack-2 补 group 行；实参数在但 view 不覆盖 → 仍不能算就绪。
    if parts["notify_view"] is None or not parts["view_covers_trap"]:
        missing.append("notify-view")
    if parts["global_switch"] == "disable":
        missing.append("全局开关在 disable")
    if not parts["target_hosts"]:
        missing.append("target-host")
    elif receive and receive not in parts["target_hosts"]:
        # 指向别处：NetPulse 收不到，等同缺 target-host（detail 里写清实际指向）。
        missing.append(f"target-host 未指向 NetPulse（现为 {', '.join(parts['target_hosts'])}）")

    # 离线证据覆盖不到、但也不构成缺件的项。独立成列，界面按「未证实」展示，
    # **绝不进 `missing`**：进了就会算出 push_route、给出「可下发」角标，
    # 而真连设备一读就是 noop（同一条事实两套判据，必然打架）。
    unverified: list[str] = []
    if not parts["ifnet_feature_on"]:
        unverified.append("IFNET 开关")

    detail = {**{k: v for k, v in parts.items() if k != "snmp_any"},
              "missing": missing, "unverified": unverified,
              "receive_address": receive,
              "receive_address_configured": bool(receive),
              # 缺的件归哪个包、什么顺序——界面预选下发入口用，与
              # `config_pack.PACKS` 白名单同源（不在白名单的项进 uncovered）。
              "push": push_route(missing, firmware)}
    if not missing:
        return Capability("trap_send", OK, summary="具备",
                          detail=detail)

    # **可下发 = 缺的件真被某个包覆盖**，不是「固件出现在任一白名单里」。
    # 并集口径会虚报：R024 只在 trap-target 白名单，缺 notify-view 时
    # pack 1 会 refused、pack 2 又不认这个固件——那台不该显示可下发。
    pushable = bool(detail["push"]["order"])
    summary = "缺 " + "、".join(missing[:2]) + (" 等" if len(missing) > 2 else "")
    if not parts["snmp_any"]:
        return Capability("trap_send", NONE, pushable=pushable,
                          summary="无", detail=detail)
    return Capability("trap_send", PARTIAL, pushable=pushable,
                      summary=summary, detail=detail)


def _isolate_pushable(firmware: str | None) -> bool:
    pack = cp.PACKS.get("isolate-vlan")
    return bool(pack is not None and (firmware or "") in pack.tested_firmwares)


def _isolate_detail(offline: dict | None, *, vlan_id: int, source: str,
                    live: dict | None = None, check_error: str | None = None,
                    previous_state: str | None = None) -> dict:
    detail = {
        "vlan_id": vlan_id,
        "vlans": list((offline or {}).get("vlans") or []),
        "svi_lines": list((offline or {}).get("svi_lines") or []),
        "carried_by": list((offline or {}).get("carried_by") or []),
        "source": source,
        "checked_at": (live or {}).get("checked_at"),
        "check_kind": (live or {}).get("kind"),
        "check_error": check_error,
    }
    if previous_state is not None:
        detail["previous_state"] = previous_state
    return detail


def isolate_capability(config_text: str | None, *, vlan_id: int = iv.DEFAULT_ISOLATE_VLAN,
                       firmware: str | None = None, live: dict | None = None) -> Capability:
    """隔离 VLAN 的离线五态 + 可选当场核对（P2，2026-11-19）。

    `live` 由一条只读 `display vlan <vid>` 产生（CLI，不是 SNMP——`.26` 实测
    该固件的 Q-BRIDGE 对不存在的 VLAN 也返回 `present`，见 `isolate_check`）：
    `kind` 只认 `present` / `absent` / `unrecognized` / `error` /
    `lock_busy` / `lock_unavailable` / `no_credentials`。语义纪律：

    - `absent` 只来自设备明确回 `does not exist` ⇒ 可以判 `none`；
    - 回显认不出 / 超时 / 报错 / 锁占不到 ⇒ **`unknown`**，不是「不存在」；
    - 有备份时，正常情况仍以备份判 SVI/承载；当场核对只负责「在不在」；
    - 当场说存在、备份里却没有 ⇒ `unknown`（备份过期，不能拿旧文本判可用性）。
    """
    offline = iv.evaluate_config(config_text, vlan_id) if config_text is not None else None
    state = offline["state"] if offline is not None else NO_BACKUP
    source = "backup" if offline is not None else "none"
    check_error = None
    previous_state = state
    detail = _isolate_detail(offline, vlan_id=vlan_id, source=source)
    if live is not None:
        kind = live.get("kind")
        check_error = live.get("error")
        if kind == "present":
            detail = _isolate_detail(offline, vlan_id=vlan_id, source="backup+live",
                                     live=live)
            detail["vlans"] = sorted(set(detail["vlans"]) | {vlan_id})
            if offline is None:
                state = UNKNOWN
                source = "live"
                detail["source"] = source
                detail["check_error"] = "缺少配置备份，无法核对 SVI 与 trunk/hybrid 承载"
            elif not offline["present"]:
                state = UNKNOWN
                source = "live"
                detail["source"] = source
                detail["check_error"] = "当场核对显示存在，但配置备份里没有该 VLAN；请先刷新配置备份"
            else:
                state = offline["state"]
        elif kind == "absent":
            state = NONE
            source = "live"
            detail = _isolate_detail(None, vlan_id=vlan_id, source=source, live=live)
            if offline is not None and offline["present"]:
                detail["check_error"] = "当场核对未返回该 VLAN（配置备份可能已过期）"
        else:
            # 超时 / 报错 / 设备不支持 / 锁或凭证不可用：保留离线读数作证据，
            # 但结论只能是 unknown——「没核到」不能写成「没有」。
            state = UNKNOWN
            source = "backup" if offline is not None else "live"
            detail = _isolate_detail(offline, vlan_id=vlan_id, source=source, live=live,
                                     check_error=check_error or kind or "unknown",
                                     previous_state=previous_state)

    if state == OK:
        summary = f"存在且可用（VLAN {vlan_id}）"
    elif state == PARTIAL:
        reasons = []
        if detail["svi_lines"]:
            reasons.append("有 SVI")
        if detail["carried_by"]:
            reasons.append("被 trunk/hybrid 承载")
        summary = "存在但不可用" + (f"（{'、'.join(reasons)}）" if reasons else "")
    elif state == NONE:
        summary = f"无 VLAN {vlan_id}"
    elif state == NO_BACKUP:
        summary = "无备份"
    else:
        summary = "无法核对"

    pushable = state == NONE and _isolate_pushable(firmware)
    if state == NONE:
        detail["push"] = (
            {
                "packs": [{
                    "id": "isolate-vlan",
                    "items": [f"VLAN {vlan_id}"],
                    "requires_risk_confirmation": False,
                }],
                "order": ["isolate-vlan"],
                "uncovered": [],
            } if pushable else {
                "packs": [], "order": [],
                "uncovered": [f"VLAN {vlan_id}"],
            }
        )
    detail["firmware"] = firmware
    return Capability("isolate_vlan", state, pushable=pushable,
                      summary=summary, detail=detail)


def syslog_capability(config_text: str) -> Capability:
    """syslog 日志中心：`info-center loghost <ip>` 的目的地址。"""
    ips, any_line = parse_loghosts(config_text)
    detail = {"loghost_ips": ips, "source_line_only": any_line and not ips}
    if ips:
        return Capability("syslog_center", OK,
                          summary=f"具备 ×{len(ips)}", detail=detail)
    if any_line:
        return Capability("syslog_center", PARTIAL,
                          summary="有通道行未指 IP", detail=detail)
    return Capability("syslog_center", NONE, summary="无", detail=detail)


def timezone_capability(config_text: str) -> Capability:
    """时区：`clock timezone` 行，具备=+08:00（东八）。"""
    parsed = parse_timezone(config_text)
    detail = {"timezone": parsed}
    if parsed is None:
        return Capability("clock_timezone", NONE, summary="无", detail=detail)
    if parsed["offset_min"] == 480:
        return Capability("clock_timezone", OK,
                          summary="具备 +08:00", detail=detail)
    sign = "+" if parsed["offset_min"] >= 0 else "-"
    minutes = abs(parsed["offset_min"])
    return Capability("clock_timezone", PARTIAL,
                      summary=f"残缺 {sign}{minutes // 60:02d}:{minutes % 60:02d}",
                      detail=detail)


def ntp_capability(config_text: str) -> Capability:
    """NTP 校时：`ntp-service unicast-server` 的服务器列表。"""
    servers, any_line = parse_ntp(config_text)
    detail = {"ntp_servers": servers}
    if servers:
        return Capability("ntp_server", OK,
                          summary=f"具备 ×{len(servers)}", detail=detail)
    if any_line:
        return Capability("ntp_server", PARTIAL,
                          summary="有 ntp 行未指服务器", detail=detail)
    return Capability("ntp_server", NONE, summary="无", detail=detail)


def config_evidence(backup_at: datetime | None, verified_at: datetime | None,
                    *, now: datetime, days: int = BACKUP_STALE_DAYS) -> dict:
    """算「这份配置判据有多久没被证实过」的**证据时刻**（§30.11）。

    两个时间必须分开：

    - `backup_at`：**版本时间**——这份文本第一次写进 `config_backups` 的时刻。
      内容没变就不插新行（`store_config_backup` 的 checksum 判重），它可以停很久。
    - `verified_at`：**核实时刻**——最近一次成功从设备读到配置并核对的时刻
      （`switches.last_backup_time`，`backup_switch_config` 成功就写，
      **配置未变也写**）。内容未变 = 设备上此刻的配置与这份旧文本逐字一致，
      判据并没有变旧。

    取 `max(版本时间, 核实时刻)`：核实时刻只有**不早于版本时间**才能为「这份」
    文本作证，更早的核实证明不了后来才插入的备份行。无备份行 ⇒ 没有文本可判，
    证据时刻为 `None`，不许拿核实时刻冒充一份不存在的备份。

    失败 / 跳过的台不会刷新 `last_backup_time`（`backup_switch_config` 抛异常
    时整台事务回滚），于是证据随真实时间自然变旧、超时后照常红显——
    「一键备份没覆盖到」不会被洗白。
    """
    if backup_at is None:
        return {"evidence_at": None, "verified_at": verified_at,
                "unchanged_verified": False, "stale": False, "age_days": None}
    # 主机/设备时钟偏移把核实时刻顶到未来时，不许拿未来当证据；如实展示原值，
    # 只用 clamp 后的值参与判定。
    checked = min(verified_at, now) if verified_at is not None else None
    unchanged_verified = bool(checked is not None and checked > backup_at)
    evidence = checked if unchanged_verified else backup_at
    age_days = (now - evidence).total_seconds() / 86400.0
    return {
        "evidence_at": evidence,
        "verified_at": verified_at,
        "unchanged_verified": unchanged_verified,
        "stale": age_days > days,
        "age_days": round(age_days, 1),
    }


def judge(config_text: str | None, *, firmware: str | None,
          backup_at: datetime | None, now: datetime,
          verified_at: datetime | None = None) -> dict:
    """一台设备的全部能力判据。

    **备份缺失 → 整行 `no_backup`**（没有任何文本可判）。配置证据**超龄不再隐藏
    读数**（2026-11-08 改：全网备份可能普遍很久没换版本，藏掉等于整个页面没用）
    ——照常判，`backup_stale` 交给调用方红显时效并在抽屉里说明。

    `verified_at` 是 §30.11 加的「配置核实时刻」；不传时退回只看版本时间的旧
    行为，保持调用方兼容。判据文本本身永远是那份备份原文，**不因为核实过而
    改写 `backup_at`**。
    """
    evidence = config_evidence(backup_at, verified_at, now=now)
    stale = evidence["stale"]
    if backup_at is None:
        caps = {code: Capability(code, NO_BACKUP, summary="无备份") for code in CAP_CODES}
    else:
        text = config_text or ""
        caps = {
            "trap_send": trap_capability(text, firmware=firmware),
            "syslog_center": syslog_capability(text),
            "clock_timezone": timezone_capability(text),
            "ntp_server": ntp_capability(text),
            "isolate_vlan": isolate_capability(text, firmware=firmware),
        }
    return {
        "capabilities": caps,
        "backup_stale": stale,
        "backup_at": backup_at,
        "verified_at": verified_at,
        "evidence_at": evidence["evidence_at"],
        "evidence_age_days": evidence["age_days"],
        "unchanged_verified": evidence["unchanged_verified"],
    }


def capability_json(cap: Capability) -> dict:
    return {"code": cap.code, "state": cap.state, "pushable": cap.pushable,
            "summary": cap.summary, "detail": cap.detail}


# —— 残缺归因与修复参考（2026-11-08 第二轮拍板）——
#
# 残缺有两种成因：**配置丢失**（曾配过，后来没了）与**未配置过**（一直没有）。
# 只看最新一份备份分不开这两者；修复也不能「从备份还原」了事（备份本身可能
# 停更、且整份还原会覆盖无关变更）——要按缺的件，从**已知固件版本的配置命令
# 记录**里找对应条目做定点下发。两条线索都只是**参考**，不改变四态本身，
# 也绝不在产品里暗示「一键修复」。

CAUSE_LOST = "lost"          # 历史备份判出过「具备」→ 疑似配置丢失
CAUSE_NEVER = "never"        # 有历史备份但从未具备 → 未配置过
CAUSE_UNKNOWN = "unknown"    # 没有更早备份可比 → 历史不可考

CAUSE_LABELS = {
    CAUSE_LOST: "疑似配置丢失",
    CAUSE_NEVER: "未配置过",
    CAUSE_UNKNOWN: "历史不可考",
}

#: 「历史上曾具备」的判据 = 历史文本用**同一套判据函数**判出 ok。
#: 复用而不是另写一套关键词，保证归因口径与当前读数永远一致。
_OK_PROBES = {
    "trap_send": lambda text: trap_capability(text).state == OK,
    "syslog_center": lambda text: syslog_capability(text).state == OK,
    "clock_timezone": lambda text: timezone_capability(text).state == OK,
    "ntp_server": lambda text: ntp_capability(text).state == OK,
}

#: 非 trap 能力的**原文行**提取（修复参考直接给可照抄的配置行形态）。
_LINE_PROBES = {
    "syslog_center": _LOGHOST_RX,
    "clock_timezone": _TIMEZONE_RX,
    "ntp_server": _NTP_SERVER_RX,
}

#: trap 缺件 → 固件字典 `command_drafts` 的键。键名必须与 `trap_capability`
#: 产出的 missing 文案**逐字对应**，漏一个映射就少给一条修复参考。
_TRAP_DRAFT_MAP = {
    "notify-view": ("notify_view", "undo_notify_view"),
    "IFNET 开关": ("enable_link_traps", "undo_link_traps"),
    "全局开关在 disable": ("global_trap_enable", "undo_global_trap_enable"),
}


def remediation_from_templates(code: str, firmware: str | None,
                               missing: list[str] | None,
                               index: dict) -> dict | None:
    """修复参考的**查表优先**路径：`config_templates` 表（§30.6 双层）。

    `index` 形如 `(firmware, capability_code) → [行 dict]`（端点从
    `config_templates.template_index()` 转换，只含 enabled 行）。规则：

    - trap：**全部缺件**都查到模板行才用表（partial-hit 会漏件，宁可回退字典）；
    - 非 trap：缺件是整个能力，`(固件, 能力)` 有任意 enabled 行即用；
    - 查不到 → 返回 None，调用方回退 §30.5 的字典/同固件备份逻辑。

    模板行的 `hazard_note` / `write_verified` / `evidence_level` 原样随行——
    表侧的可维护性**不豁免**证据纪律：write_verified=0 的行恒不可直接执行。
    """
    rows = index.get((firmware or "", code)) or []
    if not rows:
        return None
    by_key = {row["item_key"]: row for row in rows}

    def _item(piece: str, row: dict) -> dict:
        return {"missing": piece, "command": row["command"],
                "undo": row.get("undo_command"),
                "evidence_level": row.get("evidence_level"),
                "write_verified": bool(row.get("write_verified")),
                "hazard": row.get("hazard_note"),
                "source_detail": row.get("source_detail")}

    if code == "trap_send":
        pieces = missing or []
        picked: list[tuple[str, dict]] = []
        for piece in pieces:
            key = "target_host" if piece.startswith("target-host") \
                else (_TRAP_DRAFT_MAP.get(piece) or (None,))[0]
            row = by_key.get(key) if key else None
            if row is None:
                return None          # 有一件没模板 → 整体回退，不给出半套
            picked.append((piece, row))
        items = [_item(piece, row) for piece, row in picked]
    else:
        items = [_item(_ITEM_LABELS.get(row["item_key"], row["item_key"]), row)
                 for row in rows]
    all_verified = all(item["write_verified"] for item in items) if items else False
    return {"source": "config_templates", "profiled": True,
            "items": items, "hazards": [], "blocking_hazards": [],
            "executable": False,
            "verification_pending": not all_verified,
            "undo_note": "模板行随行警示见各条说明；撤销形态未逐固件实测前恒存疑，"
                         "要求零残留时不可用。"}


#: 非 trap 缺件的人话标签（模板 items 的 `missing` 展示用）。
_ITEM_LABELS = {
    "loghost": "loghost 目的地址",
    "timezone": "时区行",
    "ntp_server": "NTP 服务器",
}


def cause_for(code: str, state: str, historical_texts: list[str]) -> str | None:
    """残缺/无的成因线索：历史备份里该能力是否判出过「具备」。

    只对 `partial` / `none` 给归因；`ok` 与 `no_backup` 返回 None（无从谈起）。
    **这是线索不是定论**：历史备份自己也停更了，「从未出现」只是「现有
    留档里从未出现」。调用方（前端）必须把这一点展示出来。
    """
    if state in (OK, NO_BACKUP) or code not in _OK_PROBES:
        return None
    if not historical_texts:
        return CAUSE_UNKNOWN
    ever_ok = any(_OK_PROBES[code](text) for text in historical_texts)
    return CAUSE_LOST if ever_ok else CAUSE_NEVER


def trap_remediation(missing: list[str], firmware: str | None) -> dict:
    """trap 缺件的修复参考：按缺失件映射固件字典 `command_drafts`。

    字典恒 `executable=False / verification_pending=True`，本函数**原样透传**
    这两个标记与全部 `write_hazards`——拿到命令的人必须同时看到「撤销留残留」。
    未建档固件返回 `profiled=False`（不许按同系外推，纪律同 `firmware_profiles`）。
    """
    from netpulse import firmware_profiles as fp

    if fp.profile_for(firmware) is None:
        return {"source": "firmware_dictionary", "profiled": False,
                "reason": "firmware_not_profiled", "items": [],
                "executable": False, "verification_pending": True}
    drafts = fp.profile_for(firmware).drafts()
    commands = drafts["commands"]
    items: list[dict] = []
    for piece in missing:
        if piece.startswith("target-host"):
            keys = ("target_host", "undo_target_host")
        else:
            keys = _TRAP_DRAFT_MAP.get(piece)
        if not keys or keys[0] not in commands:
            continue
        items.append({"missing": piece, "command": commands[keys[0]],
                      "undo": commands.get(keys[1])})
    return {"source": "firmware_dictionary", "profiled": True,
            "items": items, "hazards": drafts["hazards"],
            "blocking_hazards": drafts["blocking_hazards"],
            "executable": False, "verification_pending": True,
            "undo_note": "撤销命令存在已实证的残留风险（见 hazards），"
                         "要求零残留时不可用；恢复基线的可靠手段是不 save 重启。"}


def peer_reference_for(code: str, firmware: str | None,
                       peers: list[tuple[str, str]],
                       own_historical: list[str] | None = None) -> dict | None:
    """非 trap 能力的修复参考：从**已知固件版本的真实配置**里找对应记录。

    查找顺序：① 本机更早的备份（配置丢失时，丢失前的原值就是正确的恢复值）；
    ② 同固件、该能力判出「具备」的其他设备的最新备份（同代固件的真实行，
    语法形态已经被该固件验证过）。都查不到返回 None——字典没收录这些命令，
    也不许凭标准语法编造。参考行里的 IP/参数属于来源设备，照抄前必须核实。
    """
    line_rx = _LINE_PROBES.get(code)
    if line_rx is None or not _OK_PROBES.get(code):
        return None
    candidates: list[tuple[str, str, list[str]]] = []
    for text in (own_historical or []):
        candidates.append(("backup_history", "", [text]))
    candidates.extend(("peer_backup", name, [text]) for name, text in peers)
    for source, name, texts in candidates:
        for text in texts:
            if not _OK_PROBES[code](text):
                continue
            lines = [ln.strip() for ln in text.splitlines() if line_rx.match(ln)]
            if lines:
                return {"source": source, "evidence": "backup_only",
                        "reference_switch": name or None,
                        "reference_lines": lines,
                        "executable": False, "verification_pending": True}
    return None
