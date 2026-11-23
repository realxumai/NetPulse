"""阻断命令草稿与解除判定。本模块不连接设备，也不调用 Netmiko。

命令只冻结**已实测下发过、回显对得上**的形态（`checks.SHUTDOWN_TESTED_FIRMWARES`，
2026-10-21 扩到 8 条、2026-10-27 再补为 9 条，见 V7 §15.9.2 ⑤）。
`port-isolate enable` 是隔离组，不放进草稿。

★ `isolate_vlan` 于 2026-11-19 恢复（V7 §5.2）：走 `draft_isolate`，固件在
`ISOLATE_VLAN_CONFIRMED_FIRMWARES` 里才 `sendable`；**仍然不做 `shutdown` 降级**，
不在册就失败、一条命令都不发。

解除时用快照字段对当前配置原文。一致就只把记录标成 `released`。
不一致就给出补偿命令，记录保持未释放。隔离记录的恢复目标取白名单 `authorized_vlan`
（没有授权 VLAN 时草稿不可发送），不猜「原 VLAN」。

**「当前配置原文从哪来」不在本模块决定**：这里只做比对。原文必须由
`release_service` 从设备读（`display current-configuration interface <port>`），
**不接受调用方塞进请求体的字符串**——否则调用方自己就能决定「是否已恢复」。
"""

from __future__ import annotations

from dataclasses import dataclass

from netpulse.checks import ISOLATE_VLAN_CONFIRMED_FIRMWARES, SHUTDOWN_TESTED_FIRMWARES
from netpulse.cli_feedback import parse_cli_feedback, parse_port_config

# `shutdown` 在哪些固件上实测可发。**键是精确固件串，不做前缀/通配。**
# 2026-10-14 实测 V200R022C00SPC500；2026-10-17 实测 V200R010C00SPC600（§15.9.1 逐条对照）。
# ⚠ 2026-10-17 之前这里**只有一个串**，且写死在 `sendable=(firmware == ...)` 里——
#   于是第二个固件明明也实测通过了，却因为「只认单值」被判成 `firmware_not_tested`、拒绝下发。
#   **「已实测的固件」是一个集合，不是一个值。**
TESTED_FIRMWARES = SHUTDOWN_TESTED_FIRMWARES
#: 隔离动作只在 8 条行为证据固件上可发。**不要与 SHUTDOWN 的 9 条混用**。
ISOLATE_TESTED_FIRMWARES = ISOLATE_VLAN_CONFIRMED_FIRMWARES
_FORBIDDEN = (
    "save",
    "write memory",
    "return",
    "system-view",
    "port-isolate enable",
    "isolate-port",
    "port isolate vlan",
)


@dataclass(frozen=True)
class DraftStep:
    commands: tuple[str, ...]
    read_back: str


@dataclass(frozen=True)
class CommandDraft:
    action: str
    steps: tuple[DraftStep, ...]
    sendable: bool
    saves: bool
    reason: str
    mark_released: bool = False
    untested: tuple[str, ...] = ()
    first_success: bool | None = None

    def command_text(self) -> tuple[str, ...]:
        return tuple(cmd for step in self.steps for cmd in step.commands)


def _check(commands: tuple[str, ...]) -> None:
    for command in commands:
        lowered = command.strip().lower()
        if lowered in _FORBIDDEN or lowered.startswith("write "):
            raise ValueError(command)
        if "allow-pass vlan add" in lowered:
            raise ValueError(command)
        if lowered.startswith("undo port trunk allow-pass vlan "):
            vlan = lowered.split("vlan ", 1)[1]
            if len(vlan.split()) != 1:
                raise ValueError(command)
        if lowered.startswith("undo shutdown") and not lowered == "undo shutdown":
            raise ValueError(command)


def _step(port: str, *commands: str) -> DraftStep:
    _check(commands)
    return DraftStep(commands, f"display current-configuration interface {port}")


def draft_shutdown(port: str, firmware: str | None = None) -> CommandDraft:
    """`send_config_set(["interface <port>", "shutdown"])`。不含 `system-view` 和 `save`。"""
    step = _step(port, f"interface {port}", "shutdown")
    return CommandDraft(
        action="shutdown",
        steps=(step,),
        sendable=firmware in TESTED_FIRMWARES,
        saves=False,
        reason="tested_shutdown" if firmware in TESTED_FIRMWARES else "firmware_not_tested",
    )


def draft_isolate(port: str, vlan_id: int, firmware: str | None) -> CommandDraft:
    """把端口的 access PVID 改成隔离 VLAN。**不 save、不起 system-view。**"""
    if isinstance(vlan_id, bool) or not isinstance(vlan_id, int) or not 1 <= vlan_id <= 4094:
        return CommandDraft("isolate_vlan", (), False, False, "bad_vlan")
    step = _step(port, f"interface {port}", f"port default vlan {vlan_id}")
    sendable = firmware in ISOLATE_TESTED_FIRMWARES
    return CommandDraft(
        action="isolate_vlan",
        steps=(step,),
        sendable=sendable,
        saves=False,
        reason="tested_isolate" if sendable else "firmware_not_tested",
    )


def draft_block(port: str, action: str, firmware: str | None) -> CommandDraft:
    """告警不产生命令；`shutdown` / `isolate_vlan` 各走自己的草稿；别的动作不可发送。

    `isolate_vlan` 没有目标 VLAN 时返回 `isolate_needs_target`（可展示占位命令，
    但 `sendable=False`）；**任何情况都不降级成 `shutdown`**。
    """
    if action == "alert":
        return CommandDraft("alert", (), False, False, "action_alert")
    if action == "shutdown":
        return draft_shutdown(port, firmware)
    if action == "isolate_vlan":
        return CommandDraft(action, (), False, False, "isolate_needs_target",
                            untested=("isolate_vlan_id",))
    return CommandDraft(action, (), False, False, "action_unknown")


def judge_shutdown_feedback(text: str | None) -> CommandDraft:
    """回显分类。重复投递不是首次成功。没有 Error 且不是重复，才是首次成功。"""
    parsed = parse_cli_feedback(text)
    if parsed.errors:
        return CommandDraft("shutdown", (), False, False, parsed.kind(), first_success=False)
    if parsed.duplicate:
        return CommandDraft("shutdown", (), False, False, "ok:duplicate", first_success=False)
    return CommandDraft("shutdown", (), False, False, "ok", first_success=True)


def _vlans(text: str | None) -> list[str]:
    if not text:
        return []
    return text.split()


def decide_release(snapshot, current_text: str | None, *, port_name: str | None = None,
                   authorized_vlan: int | None = None,
                   isolate_vlan_id: int | None = None) -> CommandDraft:
    """快照与当前配置一致则 `mark_released`。否则给出补偿步骤，不改记录。

    **`admin_status` 按布尔比，不按字符串比**（2026-10-20，计划 3-3 查出）。
    两个写快照的地方对「未 shutdown」给的值不一样：`snapshots.snapshot_from_cli`
    给 `None`、`enforce_exec.build_snapshot` 给 `'up'`。原来写成
    `snapshot.admin_status != current_admin`（`current_admin` 是 `'down'` 或 `None`），
    于是**阻断路径写出的快照（`'up'`）永远判不相等**，一致也释放不了——
    而这条路径正是 `block_records` 唯一的来源。改为 `== 'down'` 再比。
    """
    current = parse_port_config(current_text)
    port = port_name or snapshot.port_name or current.port or ""
    steps: list[DraftStep] = []
    untested: list[str] = []
    current_down = bool(current.admin_shutdown)
    snapshot_down = snapshot.admin_status == "down"

    if snapshot_down != current_down:
        if current_down and not snapshot_down:
            steps.append(_step(port, f"interface {port}", "undo shutdown"))
        else:
            steps.append(_step(port, f"interface {port}", "shutdown"))

    if snapshot.link_type != current.link_type:
        if snapshot.link_type is None and current.link_type is not None:
            steps.append(_step(port, f"interface {port}", "undo port link-type"))
        elif snapshot.link_type in ("access", "trunk", "hybrid"):
            steps.append(_step(port, f"interface {port}", f"port link-type {snapshot.link_type}"))
        else:
            untested.append("link_type")

    if snapshot.access_vlan != current.access_vlan:
        # 隔离解除的目标按 D3：**优先白名单授权 VLAN**；无效/缺失就明确「需人工选择」，
        # 不猜原 VLAN（原 VLAN 可能正是被隔离的那个）。请求体永远不能决定这个值。
        target = authorized_vlan
        if (isinstance(target, int) and not isinstance(target, bool)
                and 1 <= target <= 4094 and target != isolate_vlan_id
                and snapshot_firmware_ok(getattr(snapshot, "firmware_version", None))):
            steps.append(_step(port, f"interface {port}", f"port default vlan {target}"))
        else:
            untested.append("access_vlan")
    # `native_vlan` 的**下发**没有实测过，但**比得上**：两边相同就不该拦着释放，
    # 原来只要快照里有 PVID 就一律 `untested`，于是全网所有配了 PVID 的端口
    # 永远解除不了（`native_vlan` 已在 1-2 里解析出来，两边都拿得到）。
    if snapshot.native_vlan != current.native_vlan:
        untested.append("native_vlan")
    if snapshot.voice_vlan is not None:
        # 解析器里没有 voice_vlan 这一列，当前值恒为未知——只能保持不可发送。
        untested.append("voice_vlan")

    wanted = _vlans(snapshot.allowed_vlans)
    seen = _vlans(current.allowed_vlans)
    for vlan in seen:
        if vlan not in wanted:
            steps.append(_step(port, f"interface {port}", f"undo port trunk allow-pass vlan {vlan}"))
    for vlan in wanted:
        if vlan not in seen:
            steps.append(_step(port, f"interface {port}", f"port trunk allow-pass vlan {vlan}"))

    if not steps and not untested:
        return CommandDraft("release", (), False, False, "config_match", mark_released=True)
    sendable = not untested and snapshot_firmware_ok(getattr(snapshot, "firmware_version", None))
    return CommandDraft(
        "restore",
        tuple(steps),
        sendable,
        False,
        "config_differs",
        mark_released=False,
        untested=tuple(untested),
    )


def snapshot_firmware_ok(firmware: str | None) -> bool:
    """快照行上没有固件列时，补偿命令仍只对已测固件可发送。调用方不传就保持可发送。"""
    return firmware in (None, *TESTED_FIRMWARES)


def draft_view(draft: CommandDraft) -> dict:
    return {
        "action": draft.action,
        "sends": False,
        "saves": draft.saves,
        "sendable": draft.sendable,
        "mark_released": draft.mark_released,
        "reason": draft.reason,
        "first_success": draft.first_success,
        "untested": list(draft.untested),
        # 这一栏是「已实测可发的固件集合」，不是一个单值。
        # 2026-10-17 之前这里回的是单个串，界面上会让人以为只有一台设备能阻断。
        "firmware": sorted(TESTED_FIRMWARES),
        "steps": [{"commands": list(step.commands), "read_back": step.read_back} for step in draft.steps],
    }
