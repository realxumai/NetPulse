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
这样离线单测可以传一个假通道，把整条链（含设备侧护栏、回显失败、读回不一致）
跑一遍而不碰任何设备。

## 硬约束（不要在本模块放宽）

- **不 `save`、不 `write memory`、不调 `save_config()`。** 设备重启后端口必须自动恢复。
- **两个动作**：`shutdown` 与 `isolate_vlan`（2026-11-19 恢复，V7 §5.2）。
  别的动作一律 `action_disabled`、**一条命令都不发**——不静默降级。
- **隔离先过本机预检**：目标 VLAN 存在、无 SVI 网关、不被 trunk/hybrid tagged 承载、
  固件在 8 条白名单内；改 PVID 后链路必须仍 up（PHY 不是 `down` / `*down`）。
- 默认动作仍是 `alert`；`alert` **不产生任何命令**，也不写 `block_records`。
- 纯告警、`skipped_*` 与 `block_drift` 不写 `block_records`（`enforce_plan` 已分流，本模块不接它们）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from netpulse import enforce_draft
from netpulse.cli_feedback import PortConfig, parse_cli_feedback, parse_port_config

# 结果分类。**只有 `success` 会写 `result='success' 且 released=false` 的记录。**
RESULT_SUCCESS = "success"
RESULT_FAILED = "failed"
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


# 以下两个解析器**只服务于隔离 VLAN 的两条预检**（2026-11-19 随动作恢复）：
#   `vlan_has_gateway`（目标 VLAN 有没有 SVI）与 `vlan_carried_by_trunk`
#   （`display vlan` 的 Ports 列里有没有 TG: 端口）。
#   实测陷阱（子串匹配 IP 会误判、`TG:` 在图例里也有）记在 V7 §15.9.2，
#   **别改回整段子串判断**。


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


# `isolate_applied`（改 PVID 是否生效）与 `link_still_up`（链路是否仍 up）
#   **只服务于隔离动作**（2026-11-19 恢复使用）。
#   两条判据记在 V7 §15.9.2 与 `test/2026-10-21-firmware-whitelist/`：
#   ① 改 PVID 是否生效 = 读回的 `access_vlan` 等于目标 VLAN **且**与原值不同；
#   ② 链路是否仍 up = 判「数据行里没有 `down`」而不是「有 `up`」（列宽随型号变），
#      而 `shutdown` 是**链路断**（`ifOper=2`、PHY `*down`）、改 PVID 是链路保持 up。
#   **要恢复隔离动作时照着这两条写，不要凭印象重写。**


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
    extras: dict = field(default_factory=dict)

    @property
    def wrote_block_record(self) -> bool:
        return self.block_record_id is not None


def live_refusal_reason(before_text: str | None, before: PortConfig) -> str:
    """**设备侧**复核：这个端口允许自动阻断吗？返回空串表示通过。

    为什么判定层判过一遍，执行层还要再判：判定层读的是库里的 `link_type`
    （配置备份刷新，可能过期或为空），执行层读的是**当前设备原文**。
    两者不一致时以设备为准——执行层是最后一层，它不判就等于没有闸门。

    三条判据（2026-10-21 新增，计划 `2026-10-21-shutdown-first` 第 3 步）：

    - `port link-type trunk` / `hybrid`：不自动阻断。被误标成 `user` 的下联 trunk
      一关就是整段下游断网。
    - 出现 `port trunk allow-pass vlan`：同上，即使 link-type 那行没打印出来。
    - 配置里出现 `voice-vlan`：PC + 话机共口，`shutdown` 会把话机一起踢下线。
      **库里的 `switch_ports.voice_vlan` 目前恒为空**（没有任何解析器写它），
      所以只能读原文——按库列判这条护栏等于没判。

    `link_type is None` **按 access 放行**：VRP 没写 `port link-type` 时默认就是 access，
    拒绝它会把大批正常端口误伤（见 `enforce_plan.is_access_port`）。
    """
    link_type = (before.link_type or "").strip().lower()
    if link_type in ("trunk", "hybrid"):
        return f"port_not_access:{link_type}"
    if before.allowed_vlans:
        return "port_not_access:allowed_vlans"
    for raw in (before_text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.lower().startswith("undo "):
            continue
        if "voice-vlan" in line.lower():
            return "voice_vlan_present"
    return ""


def vlan_absent(text: str | None) -> bool:
    return "does not exist" in (text or "").lower()


def vlan_has_gateway(text: str | None, vlan_id: int) -> bool:
    """`display ip interface brief` 里有没有 `Vlanif<vid>`。**行首整列匹配**——
    子串匹配会被 `192.127.177.251` 里的数字命中（V7 §15.9.2 踩过）。"""
    return any(line.split() and line.split()[0] == f"Vlanif{vlan_id}"
               for line in (text or "").splitlines())


def vlan_carried_by_trunk(text: str | None, vlan_id: int) -> bool:
    """`display vlan <vid>` 的 **Ports 列**里出现 `TG:` = 被 trunk/hybrid tagged 承载。

    只看首列精确等于 `vlan_id` 的那一行（加其缩进续行）：表头图例里固定有一句
    `TG: Tagged;`，扫全文会让**每一个** VLAN 都被判成「被承载」——2026-11-19 在
    `.26` 真机踩到，隔离命令一条都没发出去。第二张表的同号行没有 `TG:`，无影响。
    """
    cells: list[str] = []
    collecting = False
    for line in (text or "").splitlines():
        head = line.split()
        if head and head[0] == str(vlan_id):
            collecting = True
            cells.append(" ".join(head[2:]))
        elif collecting and line[:1] in (" ", "\t") and line.strip():
            cells.append(line.strip())
        else:
            collecting = False
    return "TG:" in " ".join(cells)


def isolate_applied(before: PortConfig, after: PortConfig, target: int) -> bool:
    """读回的 access PVID 等于目标。**不看 `before` 是否变化**：重复下发的目标态
    已经成立时同样算成功（幂等），否则每次人工触发都会多一条假失败。"""
    return after.access_vlan == target


def link_still_up(line: str | None) -> bool:
    """`display interface brief` 该口的数据行：PHY 列不是 `down` / `*down`。

    **判「没有 down」而不是「有 up」**：列宽随型号变，`up` 可能带 `*`、`#` 等修饰；
    而隔离动作的全部价值就是链路不掉，把 `*down` 漏判成通过是方向性错误。
    """
    parts = (line or "").split()
    if len(parts) < 2:
        return False
    return parts[1].lower() not in ("down", "*down")


def execute(decision, *, channel: Channel, operator: str, ticket_id: str | None = None,
            now: datetime, persist=None,
            firmware: str | None = None, port_role: str | None = None,
            dry_run: bool = True) -> ExecutionResult:
    """执行一条投递决策。

    `decision` —— `enforce_plan.Decision`，且**必须**是 `kind == 'enqueue'`。
    其余 kind 由 `enforce_plan` 分流，本函数拒绝（写了也不该发命令）。

    `persist` —— 落库回调，签名 `(kind, payload) -> int | None`：
    `kind` 取 `'snapshot'` 或 `'block_record'`，返回落库后的主键。
    **传 `None` 就是纯 dry-run：不写任何一行。** 这是本模块的默认值。

    `dry_run=True` 时**不下发任何命令**，只返回将要下发的内容与将要写的字段。

    **动作只有 `shutdown` 与 `isolate_vlan`**（后者 2026-11-19 恢复，见 V7 §5.2）。
    动作白名单在判定层（`enforce_plan`）与策略接口两处把关；执行器再认一次，
    收到别的动作一律拒绝——**执行器是最后一层，它不判就等于没有闸门**。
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

    requested = decision.requested_action or "shutdown"
    target = decision.target_vlan
    if requested not in ("shutdown", "isolate_vlan"):
        return ExecutionResult(
            requested_action=requested, action_taken="",
            result=RESULT_FAILED, reason="action_disabled",
            detail=f"动作 {requested!r} 不在白名单（V7 §5.2），未下发任何命令")
    if requested == "isolate_vlan":
        draft = enforce_draft.draft_isolate(port, target, firmware)
        if not draft.sendable:
            return ExecutionResult(
                requested_action=requested, action_taken="isolate_vlan",
                result=RESULT_FAILED, reason=draft.reason,
                detail=f"命令不可发送（{draft.reason}），未下发任何命令")
        # ---- 1a. 隔离 VLAN 的本机预检（只读；先于快照，拒绝不留快照痕迹）
        vlan_text = channel.read_vlan(target)
        if vlan_absent(vlan_text):
            return ExecutionResult(
                requested_action=requested, action_taken="isolate_vlan",
                result=RESULT_FAILED, reason="vlan_absent",
                detail=f"VLAN {target} 在设备上不存在")
        if vlan_has_gateway(channel.read_ip_interface_brief(), target):
            return ExecutionResult(
                requested_action=requested, action_taken="isolate_vlan",
                result=RESULT_FAILED, reason="vlan_has_gateway",
                detail=f"VLAN {target} 有 Vlanif 网关，隔离后仍可出网")
        if vlan_carried_by_trunk(vlan_text, target):
            return ExecutionResult(
                requested_action=requested, action_taken="isolate_vlan",
                result=RESULT_FAILED, reason="vlan_carried",
                detail=f"VLAN {target} 被 trunk/hybrid tagged 承载，不是本机隔离")
    else:
        draft = enforce_draft.draft_shutdown(port, firmware)
        if not draft.sendable:
            # **固件没实测过就不能发**：命令形态对不对没有依据，发出去就是拿生产端口试命令。
            return ExecutionResult(
                requested_action=requested, action_taken="shutdown",
                result=RESULT_FAILED, reason=draft.reason,
                detail=f"命令不可发送（{draft.reason}），未下发任何命令")

    commands = draft.command_text()
    effective = "isolate_vlan" if requested == "isolate_vlan" else "shutdown"

    # ---- 1. 先读设备侧原文（快照的真相在这里，不在库里）
    before_text = channel.read_port_config(port)
    before = parse_port_config(before_text)

    # ---- 1b. 设备侧护栏：trunk / hybrid / voice VLAN 一律不下发（2026-10-21）
    #     放在写快照之前：拒绝了就不该留下「已经准备阻断」的快照痕迹。
    refused = live_refusal_reason(before_text, before)
    if refused:
        return ExecutionResult(
            requested_action=requested, action_taken="",
            result=RESULT_FAILED, reason=refused,
            detail=f"设备侧复核未通过（{refused}），未下发任何命令")

    snapshot = build_snapshot(before, port_role, draft.reason)

    if dry_run or persist is None:
        return ExecutionResult(
            requested_action=requested, action_taken=effective, commands=commands,
            snapshot=snapshot, result=RESULT_DRY_RUN,
            reason=draft.reason,
            detail=("dry-run：未下发、未写库" if dry_run else "未提供落库回调，按 dry-run 处理"))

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
            reason=f"cli_{fb.kind()}",
            detail=f"回显含 Error（{fb.kind()}）：{fb.error_lines}")

    # ---- 4b. 读回判据（第二道，独立于回显）
    after = parse_port_config(channel.read_port_config(port))
    if effective == "isolate_vlan":
        applied = isolate_applied(before, after, target)
        idempotent = False
        if applied:
            oper_line = channel.read_port_oper_line(port)
            if not link_still_up(oper_line):
                return ExecutionResult(
                    requested_action=requested, action_taken=effective,
                    commands=commands, snapshot=snapshot, snapshot_id=snapshot_id,
                    result=RESULT_FAILED, reason="link_down_after_isolate",
                    detail=f"改 PVID 后链路不 up：{oper_line!r}；隔离的前提是链路不断")
    else:
        applied = shutdown_applied(before, after)
        # 幂等重投（§30.28 A6）：端口**本已 shutdown**（before 已是 down）、设备回显
        # `Info: ... has already been shutdown`（`fb.duplicate`）、读回 after 仍是 down。
        idempotent = before.admin_shutdown and after.admin_shutdown and fb.duplicate

    if not applied and not idempotent:
        # 回显没报错、配置却没变。§15.9 第 2 条的失败模式，**必须判失败**。
        return ExecutionResult(
            requested_action=requested, action_taken=effective, commands=commands,
            snapshot=snapshot, snapshot_id=snapshot_id, result=RESULT_FAILED,
            reason="readback_unchanged",
            detail=f"回显无 Error 但读回配置未生效（before access_vlan="
                   f"{before.access_vlan} shutdown={before.admin_shutdown} / "
                   f"after access_vlan={after.access_vlan} shutdown={after.admin_shutdown}）")

    # ---- 5. 设备确认成功，才插 block_records
    record = {
        "policy_id": decision.policy_id,
        "mac_address": decision.mac,
        "switch_id": decision.switch_id,
        "port_ifindex": decision.port_ifindex,
        "port_name": port,
        "action_taken": effective,
        "cmd_sent": "\n".join(commands),
        "original_vlan": before.access_vlan,
        "snapshot_id": snapshot_id,
        "result": RESULT_SUCCESS,
        "operator": operator,
        "ticket_id": ticket_id,
        "released": False,
    }
    if effective == "isolate_vlan":
        record["isolate_vlan_id"] = target
    # 升级 shutdown 时**不带** isolate_vlan_id：合并逻辑保留旧值，不会把它冲成 None。
    record_id = persist("block_record", record)
    return ExecutionResult(
        requested_action=requested, action_taken=effective, commands=commands,
        snapshot=snapshot, snapshot_id=snapshot_id, block_record_id=record_id,
        result=RESULT_SUCCESS, reason=draft.reason,
        detail="设备已确认")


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

    def send_config_line(self, command: str, *, confirm_prompt: str | None = None,
                         confirm_answer: str = "Y") -> str:
        """进入**系统视图**下发一条全局配置（不是接口视图）。

        `trap destination` 是全局命令，不能复用 `send_config(port_name, …)`——
        后者会先进 `interface <port>`。两条纪律与 `send_config` 相同：
        **不用 `send_command`**（它等的是用户视图提示符），
        **不用 `dev.enable()`**（已是 privilege 15 时它直接返回、并没有进视图）。
        进视图必须校验回显含 `Enter system view`。

        `confirm_prompt`（2026-11-07 新增，B 例外通道配套）：老 VRP（V200R010）的
        `snmp-agent trap enable/disable` 会在**同一个 system-view 会话里**弹
        `Warning: … Continue? [Y/N]:`，不答 `Y` 命令被静默取消、配置一个字节不变
        （假成功，`.26` 单变量实验 §3.1 实测）。传了 `confirm_prompt` 时，**只有
        回显里真出现了这个提示才补发应答**——非交互固件（R021C01 实测 feature-name
        形态直接被接受）走同一条代码路径、行为不变，不猜固件。
        """
        out = self._timing("system-view", read_timeout=4)
        if "Enter system view" not in out:
            self._timing("return", read_timeout=3)
            raise ValueError(f"进系统视图失败：{out.strip()[:200]}")
        try:
            text = self._timing(command, read_timeout=self.read_timeout)
            if confirm_prompt and confirm_prompt in text:
                text += "\n" + self._timing(confirm_answer, read_timeout=self.read_timeout)
            return text
        finally:
            self._timing("return", read_timeout=3)
            self._timing("return", read_timeout=3)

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