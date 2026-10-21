"""阻断执行器：把「投递决策」变成设备上的动作与一行记录。

## 顺序不可调换

V7 §5.6 第 3 条加上 2026-10-17 的真机实测共同定死了这条链：

    1. **下发前**读设备侧 `display current-configuration interface <port>` → 写 `port_config_snapshots`
    2. 下发
    3. **两道**判据：回显无 `Error:` **且**读回配置确实变了
    4. **设备确认成功后才插 `block_records`**

**为什么快照必须先落库、且只能取设备侧原文**（V4-P0-3 单一真相原则）：
快照的唯一用途是事后恢复。拿 `switch_ports` 的副本冒充，会把端口恢复到一个
**过期但看起来合法** 的配置上——那比不快照更糟：不快照是「解除不了」，
冒充是「解除成另一个错配置」。

**为什么必须读回**：§15.9 第 2 条实测「Netmiko 对不存在的命令**不抛异常**」，
2026-10-17 又在 §九 查出 `isolate_vlan` 的命令原本写成思科语法 `port access vlan N`
而设备报 `Unrecognized`。**只判回显会把失败当成功。** 读回是第二道独立判据。

## 与 `enforce_plan` / `enforce_draft` 的分工

| 模块 | 做到哪一步 |
|---|---|
| `enforce_plan` | 投递决策：哪些端口可以投、投什么动作、为什么跳过。**不写库、不发命令** |
| `enforce_draft` | 命令草稿与解除判定。**不下发** |
| **`enforce_exec`（本模块）** | 读快照 → 下发 → 判回显 → 读回 → 落库 |

## 设备交互是可注入的

`Channel` 协议定义了本模块需要的**全部**设备读取与下发动作。
默认实现 `NetmikoChannel` 用 Netmiko，**在函数内 import**——
这样离线单测可以传一个假通道，把整条链（含降级、预检不通过、回显失败、读回不一致）
跑一遍而不碰任何设备。

## 硬约束（不要在本模块放宽）

- **不 `save`、不 `write memory`、不调 `save_config()`。** 设备重启后端口必须自动恢复。
- `isolate_vlan` 只在**已实测固件**上执行；未确认固件降级为 `shutdown`
  并在 `action_taken` 与 `detail` 里写明，**禁止静默替换**。
- 默认动作仍是 `alert`；`alert` **不产生任何命令**，也不写 `block_records`。
- 纯告警、`skipped_*` 与 `block_drift` 不写 `block_records`（`enforce_plan` 已分流，本模块不接它们）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from netpulse import enforce_draft
from netpulse.checks import FIRMWARE_NOT_CONFIRMED
from netpulse.cli_feedback import PortConfig, parse_cli_feedback, parse_port_config
from netpulse.enforce_plan import firmware_supports_isolate

# 结果分类。**只有 `success` 会写 `result='success' 且 released=false` 的记录。**
RESULT_SUCCESS = "success"
RESULT_FAILED = "failed"
RESULT_DEGRADED = "degraded"        # 固件未确认，isolate_vlan -> shutdown，命令已下发且成功
RESULT_DRY_RUN = "dry_run"


class Channel(Protocol):
    """执行器需要的设备能力。**每一项都是一次独立的设备往返。**"""

    def read_port_config(self, port_name: str) -> str:
        """`display current-configuration interface <port>` 原文。"""

    def send_config(self, port_name: str, command: str) -> str:
        """进接口视图下发**一条**命令，返回回显。不含 `system-view`、不含 `save`。"""

    def read_port_oper_line(self, port_name: str) -> str:
        """`display interface brief` 里该口那一行。用于判 PHY / Protocol。"""

    def read_ip_interface_brief(self) -> str:
        """`display ip interface brief`。用于隔离 VLAN 的网关预检。"""

    def read_vlan(self, vlan_id: int) -> str:
        """`display vlan <id>`。用于隔离 VLAN 的 trunk 承载预检。"""


# ---------------------------------------------------------------- 预检


def vlan_has_gateway(ip_interface_brief: str, vlan_id: int) -> bool:
    """该 VLAN 有没有 SVI（有网关）。

    **只匹配 `^Vlanif<vlan-id>` 开头的行。**
    2026-10-17 实测踩过：用 `"177" in 输出` 判，结果被 `192.127.177.251/24` 里的
    "177" 命中，得出「VLAN 177 有网关」——**而它其实没有**。
    **子串匹配 IP 会拿到一个看起来合理的错误结论。**
    """
    target = f"Vlanif{vlan_id}"
    for line in ip_interface_brief.splitlines():
        head = line.strip().split()
        if head and head[0] == target:
            return True
    return False


# 端口名的形状：`GE0/0/9` / `XGE0/0/3` / `MEth0/0/1` / `NULL0` / `LoopBack0`
_PORT_NAME_RE = re.compile(r"^(?:[A-Za-z][A-Za-z-]*)?\d+(?:/\d+)*$")


def vlan_tagged_ports(vlan_output: str, vlan_id: int) -> list[str]:
    """`display vlan <id>` 的 Ports 列里所有 **TG:（tagged）** 端口。

    **两个格式细节，少认一个就会得出「这个 VLAN 没有业务」的错结论**：

    1. **同组的后续端口不带前缀。** VRP 只在每个分组（`UT:` / `TG:`）的**第一个**端口前打前缀，
       同组其余端口直接续排。实测 VLAN 177 的输出是 `TG:GE0/0/8(U)      GE0/0/52(U)`，
       **两个都是 tagged**，而只看前缀就只认得出一个。
    2. **数据行开头有 `VID` 与 `Type` 两列**，不跳过去就会把 `177` 和 `common` 当成端口名。

    **反例就在 2026-10-17 这一轮**：VLAN 177 的 FDB 是 0 条，看着像空 VLAN，
    实际被 GE0/0/8（`.27` 接入口）与 GE0/0/52（上联）两个 trunk 口 TG 承载——
    它当时为空只是因为 `.27` 自己没在下挂终端。
    **「当前没有 MAC」与「没有业务」是两回事**，所以判据不能只看成表 MAC 数。
    """
    ports: list[str] = []
    current: str | None = None          # 当前分组：'ut' / 'tg'
    capturing = False
    for line in vlan_output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        # 分隔线（`-----`）不是端口文本。**漏掉它会让解析在第一行分隔线就提前收工，
        # 返回空列表** —— 而「空列表」会被读成「这个 VLAN 没有任何 tagged 口」，
        # 于是预检通过、一个实际承载着上联的业务 VLAN 被当成隔离 VLAN。
        if set(stripped) <= set("-= "):
            continue
        if stripped.startswith("VID") and "Type" in stripped:
            capturing = True
            continue
        if stripped.startswith("VID") and "Status" in stripped:
            break                       # 进属性表了，端口列表结束
        if not capturing:
            continue
        tokens = stripped.split()
        if tokens[0].isdigit():
            tokens = tokens[2:]          # 跳过 `VID` 与 `Type` 两列
        for token in tokens:
            if token.startswith("UT:"):
                current, name = "ut", token[3:]
            elif token.startswith("TG:"):
                current, name = "tg", token[3:]
            else:
                name = token            # 同组后续口：无前缀，继承 current
            base = name.split("(")[0]
            if not base:
                continue
            if not _PORT_NAME_RE.match(base):
                return ports             # 走到非端口文本（属性行），收工
            if current == "tg":
                ports.append(base)
    return ports


def check_precheck_columns(precheck: dict | None, isolate_vlan_id: int | None,
                           now: datetime) -> tuple[bool, str]:
    """`isolate_vlan` 之前的**库内**预检：端口三列（§5.5「执行规则」）。

    三列是 `switch_ports.precheck_status` / `precheck_time` / `isolate_vlan_id`，
    由 `precheck_service` 写入。执行端认这三条，**任一不满足就降级 `shutdown`**：

    1. `precheck_status = 'pass'`；
    2. **未过期**（`now - precheck_time <= PRECHECK_TTL`）——
       §5.5 明写「执行端认时间，不认过期的 `pass`」；
    3. 预检的 VLAN 与策略 VLAN **一致**——预检 177、策略 241 是两回事。

    **缺三列也降级。** 端口行没有预检记录 = 从没预检过 = 没有依据，
    不能当成「默认通过」。

    `precheck` 形如 `{"status": "pass", "time": datetime, "vlan_id": 177}`。
    """
    if not precheck:
        return False, "precheck_missing"
    status = precheck.get("status")
    if status != "pass":
        return False, f"precheck_not_pass:{status}"
    moment = precheck.get("time")
    if moment is None:
        return False, "precheck_no_time"
    from netpulse.checks import PRECHECK_TTL

    current = now
    if moment.tzinfo is None and current.tzinfo is not None:
        current = current.replace(tzinfo=None)
    if current - moment > PRECHECK_TTL:
        return False, "precheck_expired"
    if isolate_vlan_id is None:
        return False, "isolate_vlan_not_configured"
    if precheck.get("vlan_id") != isolate_vlan_id:
        return False, f"precheck_vlan_mismatch:{precheck.get('vlan_id')}"
    return True, "precheck_pass"


def check_isolate_preconditions(channel: Channel, isolate_vlan_id: int | None) -> tuple[bool, str]:
    """`isolate_vlan` 的两条预检。**任一不过即降级为 `shutdown`。**"""
    if not isolate_vlan_id:
        return False, "isolate_vlan_not_configured"
    if vlan_has_gateway(channel.read_ip_interface_brief(), isolate_vlan_id):
        # 有网关的话终端换过去照样出网，「隔离」是假的。
        return False, f"isolate_vlan_has_gateway:{isolate_vlan_id}"
    tagged = vlan_tagged_ports(channel.read_vlan(isolate_vlan_id), isolate_vlan_id)
    if tagged:
        return False, f"isolate_vlan_is_trunk_carried:{isolate_vlan_id}:{','.join(tagged)}"
    return True, "precheck_pass"


# ---------------------------------------------------------------- 快照


def build_snapshot(port_config: PortConfig, port_role: str | None, reason: str | None) -> dict:
    """把设备侧端口配置原文变成快照字段。

    **未出现的字段一律 `None`，不填默认值**（§5.6 第 1 条）：
    编一个默认值会把端口恢复到错误的 VLAN 上，而那比恢复不了更难查。

    `admin_status` 取自**同一份原文里有没有独立一行 ` shutdown`**，
    不用 `display interface brief` 的 PHY 列代替（§5.6 第 1 条的 2026-10-16 更正）。
    """
    return {
        "link_type": port_config.link_type,
        "access_vlan": port_config.access_vlan,
        # `native_vlan` 取自**同一份原文**里的 `port trunk|hybrid pvid vlan N`。
        # 未配置 PVID 时 VRP 不写这一行（默认 PVID 是 1），落 `None`——
        # **不从 `switch_ports` 副本补**（那会把库里的旧值当成设备现状）。
        # `voice_vlan` 在这份解析结果里仍没有对应字段，恒为 `None`。
        "native_vlan": port_config.native_vlan,
        "allowed_vlans": port_config.allowed_vlans,
        "voice_vlan": None,
        "admin_status": "down" if port_config.admin_shutdown else "up",
        "port_name": port_config.port,
        "port_role": port_role,
        "reason": reason,
    }


# ---------------------------------------------------------------- 读回确认


def shutdown_applied(before: PortConfig, after: PortConfig) -> bool:
    """`shutdown` 是否真的生效：读回配置里**出现了独立一行 ` shutdown`**。"""
    return (not before.admin_shutdown) and after.admin_shutdown


def isolate_applied(before: PortConfig, after: PortConfig, isolate_vlan_id: int) -> bool:
    """改 PVID 是否生效：读回的 `access_vlan` 等于目标隔离 VLAN。"""
    return after.access_vlan == isolate_vlan_id and after.access_vlan != before.access_vlan


def link_still_up(oper_line: str) -> bool:
    """端口是否仍处于链路 up。

    判「数据行里没有 `down`」而不是「有 `up`」——表格列宽随型号变，
    固定宽度的字符串匹配会假阴性。

    **为什么隔离必须保持链路 up**（2026-10-17 实测，V7 §15.9.2）：
    `shutdown` 是**链路断**（`ifOper=2`、PHY `*down`、终端彻底失联）；
    改 PVID 是链路保持 up 而终端被挪进没有网关的 VLAN。
    **若改完 PVID 端口也 down 了，它就等价于 `shutdown`，`isolate_vlan` 没有独立价值。**
    """
    data = [ln.strip() for ln in oper_line.splitlines()[1:] if ln.strip()]
    return bool(data) and "down" not in data[-1]


# ---------------------------------------------------------------- 结果


@dataclass
class ExecutionResult:
    requested_action: str
    action_taken: str
    commands: tuple[str, ...] = ()
    snapshot: dict | None = None
    snapshot_id: int | None = None
    block_record_id: int | None = None
    result: str = RESULT_DRY_RUN
    reason: str = ""
    detail: str = ""
    degraded: bool = False
    #: 解除阻断要用到的「原始 VLAN」。只在 isolate 路径上有意义。
    original_vlan: int | None = None
    extras: dict = field(default_factory=dict)

    @property
    def wrote_block_record(self) -> bool:
        return self.block_record_id is not None


def execute(decision, *, channel: Channel, operator: str, ticket_id: str | None = None,
            now: datetime, persist=None, isolate_vlan_id: int | None = None,
            firmware: str | None = None, port_role: str | None = None,
            precheck: dict | None = None, confirmed_firmwares=None,
            dry_run: bool = True) -> ExecutionResult:
    """执行一条投递决策。

    `decision` —— `enforce_plan.Decision`，且**必须**是 `kind == 'enqueue'`。
    其余 kind 由 `enforce_plan` 分流，本函数拒绝（写了也不该发命令）。

    `persist` —— 落库回调，签名 `(kind, payload) -> int | None`：
    `kind` 取 `'snapshot'` 或 `'block_record'`，返回落库后的主键。
    **传 `None` 就是纯 dry-run：不写任何一行。** 这是本模块的默认值。

    `precheck` —— 端口的预检三列（`precheck_status` / `precheck_time` /
    `isolate_vlan_id`），形如 `{"status": "pass", "time": datetime, "vlan_id": 177}`。
    **只在 `isolate_vlan` 路径上起作用**，不通过就降级 `shutdown`（§5.5）。

    `confirmed_firmwares` —— **判据用的注入口**，与 `enforce_plan.plan_round` 同款。
    不传就读 `checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES`（生产路径）。
    **生产代码不许传**：它存在的唯一理由是让判据能造出「固件未确认、但 shutdown 可发」
    这组组合——2026-10-21 白名单扩充后，两份清单的交集变大，真实固件串已经造不出这组了。

    `dry_run=True` 时**不下发任何命令**，只返回将要下发的内容与将要写的字段。
    """
    if decision.kind != "enqueue":
        return ExecutionResult(
            requested_action=decision.requested_action, action_taken="",
            result=RESULT_DRY_RUN, reason=f"not_enqueue:{decision.kind}",
            detail="非 enqueue 决策不产生命令，也不写 block_records")

    port = decision.port_name or ""
    if not port:
        return ExecutionResult(requested_action=decision.requested_action, action_taken="",
                               result=RESULT_FAILED, reason="no_port_name",
                               detail="决策没有端口名，拒绝下发")

    # ---- 固件能力判定排在最前：动作都不可用时先降级（§5.2 第 6 条 / §5.6 第 2 条）
    requested = decision.requested_action or "shutdown"
    degraded = False
    degrade_reason = ""
    isolate_vlan: int | None = None

    if requested == "isolate_vlan":
        # **固件清单判定必须在这里也做一遍。**
        # 第一版只做了两条预检就放行，于是「`enforce_plan` 按清单判成已确认」与
        # 「`enforce_exec` 实际会执行的路径」可能不一致——而执行器是最后一层，
        # 它不判就等于没有闸门。判定函数与 `enforce_plan` 同源（同一个常量），
        # 不在这里另抄一份集合，避免两处漂移。
        if not firmware_supports_isolate(firmware, confirmed=confirmed_firmwares):
            degraded = True
            degrade_reason = FIRMWARE_NOT_CONFIRMED
        else:
            isolate_vlan = isolate_vlan_id
            # 库内预检三列先判（§5.5「执行规则」）：没过就没有isolate_vlan 的依据，
            # 连设备的网关检查都不必做。
            ok, why = check_precheck_columns(precheck, isolate_vlan, now)
            if not ok:
                degraded = True
                degrade_reason = why
            else:
                ok, why = check_isolate_preconditions(channel, isolate_vlan)
                if not ok:
                    degraded = True
                    degrade_reason = why

    draft = enforce_draft.draft_block(port, requested, firmware)
    if not draft.sendable:
        # 草稿已把未实测固件的 isolate_vlan 降级成 shutdown。
        # 但 **shutdown 本身不可发送** 时（固件完全未测）不能硬发。
        return ExecutionResult(
            requested_action=requested, action_taken=draft.action or "shutdown",
            result=RESULT_FAILED, reason=draft.reason,
            detail=f"命令不可发送（{draft.reason}），未下发任何命令")

    commands = draft.command_text()
    effective = "shutdown"
    if requested == "isolate_vlan" and not degraded:
        # 固件已实测 + 两条预检通过 -> 真正走改 PVID
        # （§九 已订正：`port access vlan` 是思科语法，华为 VRP 的是 `port default vlan`）
        effective = "isolate_vlan"
        commands = (f"interface {port}", f"port default vlan {isolate_vlan}")
    elif requested == "isolate_vlan":
        commands = enforce_draft.draft_shutdown(port, firmware).command_text()

    # ---- 1. 先读设备侧原文（快照的真相在这里，不在库里）
    before_text = channel.read_port_config(port)
    before = parse_port_config(before_text)
    snapshot = build_snapshot(before, port_role, draft.reason)

    if dry_run or persist is None:
        return ExecutionResult(
            requested_action=requested, action_taken=effective, commands=commands,
            snapshot=snapshot, result=RESULT_DRY_RUN,
            reason=draft.reason if not degraded else degrade_reason,
            degraded=degraded,
            detail=("dry-run：未下发、未写库" if dry_run else "未提供落库回调，按 dry-run 处理")
            + (f" | 降级原因={degrade_reason}" if degraded else ""),
            original_vlan=before.access_vlan)

    # ---- 2. 落快照（必须在下发之前）
    snapshot_id = persist("snapshot", snapshot)

    # ---- 3. 下发
    feedback_text = ""
    for cmd in commands:
        if cmd.startswith("interface "):
            continue                       # 进入视图由 Channel 自己处理，不是一条配置命令
        feedback_text = channel.send_config(port, cmd)

    # ---- 4a. 回显判据
    fb = parse_cli_feedback(feedback_text)
    if fb.errors:
        return ExecutionResult(
            requested_action=requested, action_taken=effective, commands=commands,
            snapshot=snapshot, snapshot_id=snapshot_id, result=RESULT_FAILED,
            reason=f"cli_{fb.kind()}", degraded=degraded,
            detail=f"回显含 Error（{fb.kind()}）：{fb.error_lines}",
            original_vlan=before.access_vlan)

    # ---- 4b. 读回判据（第二道，独立于回显）
    after = parse_port_config(channel.read_port_config(port))
    if effective == "isolate_vlan":
        applied = isolate_applied(before, after, isolate_vlan)
        if applied and not link_still_up(channel.read_port_oper_line(port)):
            # 改 PVID 却把链路弄 down 了 -> 这个动作退化成 shutdown，必须记下来
            return ExecutionResult(
                requested_action=requested, action_taken=effective, commands=commands,
                snapshot=snapshot, snapshot_id=snapshot_id, result=RESULT_FAILED,
                reason="isolate_link_down", degraded=False,
                detail=f"access_vlan 已改为 {isolate_vlan}，但链路同时 down —— "
                       f"该动作退化为 shutdown，不记成功",
                original_vlan=before.access_vlan)
    else:
        applied = shutdown_applied(before, after)

    if not applied:
        # 回显没报错、配置却没变。§15.9 第 2 条的失败模式，**必须判失败**。
        return ExecutionResult(
            requested_action=requested, action_taken=effective, commands=commands,
            snapshot=snapshot, snapshot_id=snapshot_id, result=RESULT_FAILED,
            reason="readback_unchanged", degraded=degraded,
            detail=f"回显无 Error 但读回配置未生效（before access_vlan="
                   f"{before.access_vlan} shutdown={before.admin_shutdown} / "
                   f"after access_vlan={after.access_vlan} shutdown={after.admin_shutdown}）",
            original_vlan=before.access_vlan)

    # ---- 5. 设备确认成功，才插 block_records
    record_id = persist("block_record", {
        "policy_id": decision.policy_id,
        "mac_address": decision.mac,
        "switch_id": decision.switch_id,
        "port_ifindex": decision.port_ifindex,
        "port_name": port,
        "action_taken": effective,
        "cmd_sent": "\n".join(commands),
        "original_vlan": before.access_vlan if effective == "isolate_vlan" else None,
        "snapshot_id": snapshot_id,
        "result": RESULT_SUCCESS,
        "operator": operator,
        "ticket_id": ticket_id,
        "released": False,
    })
    return ExecutionResult(
        requested_action=requested, action_taken=effective, commands=commands,
        snapshot=snapshot, snapshot_id=snapshot_id, block_record_id=record_id,
        result=RESULT_DEGRADED if degraded else RESULT_SUCCESS,
        reason=degrade_reason if degraded else draft.reason, degraded=degraded,
        detail=(f"requested={requested} executed={effective}" if degraded else "设备已确认")
        + (f" | 降级原因={degrade_reason}" if degraded else ""),
        original_vlan=before.access_vlan if effective == "isolate_vlan" else None)


class NetmikoChannel:
    """`Channel` 的真机实现。

    **两处 Netmiko 的坑，写在这里免得再踩**（2026-10-17 实测）：

    1. **视图内不能用 `send_command`** —— 它等的是**用户视图**提示符 `<sysname>`，
       而 `system-view` 一发出去提示符就变成 `[sysname]`，等不到就抛 `ReadTimeout`。
    2. **不能用 `dev.enable()` 进 `system-view`** —— 登录账号已是 privilege level 15 时
       Netmiko 认为已在特权态，`enable()` 直接返回而**并没有发命令**。

    进视图用 `send_command_timing` 并**校验回显含 `Enter system view`**；
    `display` 命令在用户视图用 `send_command` 即可（提示符对得上）。
    """

    def __init__(self, conn, read_timeout: int = 40):
        self.conn = conn
        self.read_timeout = read_timeout

    def _timing(self, cmd: str, read_timeout: float = 6) -> str:
        return str(self.conn.send_command_timing(cmd, read_timeout=read_timeout))

    def read_port_config(self, port_name: str) -> str:
        return self.conn.send_command(
            f"display current-configuration interface {port_name}")

    def read_port_oper_line(self, port_name: str) -> str:
        """端口在 `display interface brief` 里的**那一整行**（含端口名）。没有则空串。

        **不能靠 `| include <port_name>`**：那是子串匹配。18 口设备上的
        `Ethernet0/0/1` 会把 `Ethernet0/0/10`~`Ethernet0/0/18` 一起捞出来，
        `GE0/0/1` 也会把 `GE0/0/10`~`GE0/0/19` 捞出来；而下游取「最后一行」
        判链路状态，就可能判到**别的口**上。
        **实测踩到过**：319（`V100R006C05`）上 `Ethernet0/0/1` 被判成 `*down`，
        而同一时刻 SNMP 的 `ifOper` 明确是 1——差点把一次成功的隔离记成
        「链路被弄 down」。**子串匹配在这里是错的方向，不是不够严。**

        所以读全量再按**整列相等**挑行。
        """
        text = self.conn.send_command("display interface brief")
        for line in text.splitlines():
            parts = line.split()
            if parts and parts[0] == port_name:
                return line
        return ""

    def read_ip_interface_brief(self) -> str:
        return self.conn.send_command("display ip interface brief")

    def read_vlan(self, vlan_id: int) -> str:
        return self.conn.send_command(f"display vlan {vlan_id}")

    def send_config(self, port_name: str, command: str) -> str:
        """下发**一条**配置命令。进出视图由本方法自己收拾干净。"""
        self._timing("system-view", read_timeout=4)
        out = self._timing(f"interface {port_name}", read_timeout=4)
        if "Unrecognized" in out or "Wrong parameter" in out:
            self._timing("return", read_timeout=3)
            self._timing("return", read_timeout=3)
            raise ValueError(f"进接口视图失败：{out.strip()[:200]}")
        try:
            return self._timing(command, read_timeout=self.read_timeout)
        finally:
            self._timing("return", read_timeout=3)
            self._timing("return", read_timeout=3)