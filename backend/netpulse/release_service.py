"""解除阻断：**从设备读现状** → 与快照比对 → 一致才释放（计划 3-3，对应缺口 B2）。

## 为什么不再信任调用方给的配置原文

2026-10-20 之前 `POST /block-records/{id}/release` 收请求体里的 `current_config`，
拿它去和快照比。**调用方传什么就比对什么**，等于让调用方自己宣布「端口已经恢复了」。
这条路走通的结果是：`released=true` 写进了库，而设备上的 `shutdown` 还在——
运维看到「已解除」，终端其实还断着。**解除阻断是本仓库少有的几个「说错了会把人踢下线」的
反向动作之一，所以它必须自己读设备。**

现在原文只有一个来源：`display current-configuration interface <port>`
（`Channel.read_port_config`，与阻断前的快照读的是同一条命令）。

## 三种模式，与 `enforce_service` 同一套 `ENFORCE_MODE`

| 值 | 行为 |
|---|---|
| `off`（默认） | **不连设备**，直接 `409 enforce_off`。与「off 一条 SSH 都不开」一致 |
| `dry_run` | 读设备、给出判定与补偿草稿，**不写 `released`**（全部只读） |
| `apply` | 读设备，一致才标 `released=true`；不一致只回草稿 |

**`dry_run` 也要读设备、但不改库**：这样「点一下解除」在演练模式下是安全的预览，
同时又能证明真机上这条链路通。想真释放必须显式切 `apply`。

## 响应里的三个布尔要分清

| 字段 | 含义 |
|---|---|
| `mark_released` | **配置已与快照一致**。`dry_run` 下它的含义就是「如果切 `apply` 会释放」 |
| `released` | **这次真的改了库**。只有 `apply` + 一致才会是 `true` |
| `sendable` | 不一致时给出的**草稿**是否具备下发条件（本版只看 `untested` 是否为空；恒不下发） |

把 `mark_released` 当成「已释放」是这条链上最容易犯的读法错误：`dry_run` 里它就是 `true`，
而库一行都没动。

## 不一致时不发恢复命令

§5.6 第 5 条的目标形态是「运行态不同则按快照恢复，设备确认成功后才标 released」。
本版**只给草稿、不下发**。隔离记录（2026-11-19 恢复）的补偿是
`port default vlan <authorized_vlan>`，目标取白名单该设备的**授权 VLAN**——
不拿快照的 `original_vlan` 猜（它不一定等于现在的业务 VLAN）；没有授权 VLAN 时
`sendable=False`。**先让人看过草稿再决定**（V7 §5.6.2 与 §15.9.2）。

## 失败也要留痕

设备读不到（连不上 / 没凭证 / 读回空串）**不抛 5xx**：返回 `released=false` 与
`reason`，并在 `audit_logs` 写一条 `block.release`，`detail` 带失败原因
（§5.6 第 5 条要求「恢复失败保持 `released=false` 并记下原因」）。
抛异常会让事务回滚，审计行跟着没了——那正好丢掉的是一条该留的证据。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from netpulse.enforce_draft import decide_release, draft_view
from netpulse.enforce_service import ENFORCE_MODES, close_channel, connect, mode as enforce_mode
from netpulse.errors import ApiError
from netpulse.models import BlockRecord, PortConfigSnapshot, Switch


def _mode(value: str | None) -> str:
    """认不出的值一律按 `off`（与 `enforce_service.mode()` 同一口径）。"""
    chosen = (value if value is not None else enforce_mode() or "off").strip().lower()
    return chosen if chosen in ENFORCE_MODES else "off"


def load_target(session, record_id: int):
    """取出可解除的记录与它的快照。**只认 `result='success'` 且未释放的**。"""
    record = session.get(BlockRecord, record_id)
    if record is None:
        raise ApiError(404, "block_record")
    if record.result != "success":
        # 失败记录是 `released=true` 的审计行，本来就不在「待解除」列表里。
        raise ApiError(409, "block_record_result")
    if record.released:
        raise ApiError(409, "block_released")
    if not record.snapshot_id:
        raise ApiError(409, "snapshot")
    snapshot = session.get(PortConfigSnapshot, record.snapshot_id)
    if snapshot is None:
        raise ApiError(409, "snapshot")
    return record, snapshot


def _open_channel(session, record, *, keys, channel_factory):
    switch = session.get(Switch, record.switch_id)
    if switch is None or not switch.is_active or switch.vendor != "huawei":
        # **解除阻断也要走同一条「只调度华为」的边界**：非华为设备上没有验证过的
        # 恢复路径，连读也不假装读得懂。
        raise ApiError(409, "switch_not_writable", {"switch_id": record.switch_id})
    if channel_factory is not None:
        return channel_factory(switch)
    return connect(switch, keys)


def run_release(
    session,
    record_id: int,
    *,
    operator: str,
    now: datetime,
    mode_value: str | None = None,
    keys=None,
    channel_factory=None,
    ip_source: str | None = None,
) -> dict:
    """读设备现状并给出解除结论。**不发任何配置命令。**

    `channel_factory(switch) -> Channel` 只为离线单测而存在；真机路径不传它，
    由 `enforce_service.connect` 按 `credential_profiles` 解密后连。
    """
    from netpulse.services import _audit

    mode = _mode(mode_value)
    record, snapshot = load_target(session, record_id)
    port_name = record.port_name or snapshot.port_name
    if not port_name:
        raise ApiError(409, "port_name")
    if mode == "off":
        # 不连设备，也不写库。**必须显式切 dry_run / apply 才读设备**：
        # 默认 off 的语义是「一轮采集里一条 SSH 都不开」，解除阻断不该是个例外。
        raise ApiError(409, "enforce_off", {"mode": "off"})

    base = {
        "record_id": record_id,
        "switch_id": record.switch_id,
        "port_ifindex": record.port_ifindex,
        "port_name": port_name,
        "action_taken": record.action_taken,
        "mode": mode,
        "source": "device",
        "sends": False,
    }

    channel = None
    try:
        channel = _open_channel(session, record, keys=keys, channel_factory=channel_factory)
        current_text = channel.read_port_config(port_name)
    except ApiError:
        # 「不是华为 / 已停用」是**调用方要看懂的拒绝**，不是设备故障。
        # 把它们折成 `device_unreachable` 会让运维去查网络，而问题是这台设备不该被写。
        raise
    except Exception as exc:  # noqa: BLE001 —— 设备侧的问题都要变成一条留痕的结果
        reason = "device_unreachable"
        detail = f"{type(exc).__name__}: {exc}"
        _audit(session, operator, "block.release", "block_record", record_id,
               {"mode": mode, "applied": False, "reason": reason,
                "port_name": port_name, "error": detail[:500]},
               now, ip_source)
        return {**base, "mark_released": False, "released": False, "reason": reason,
                "detail": detail[:500], "sendable": False, "untested": [],
                "steps": [], "saves": False}
    finally:
        if channel is not None:
            close_channel(channel)

    if not (current_text or "").strip():
        # 空原文**不等于**「配置全是默认值」。读回空串可能是分页、超时或权限问题，
        # 拿它比对会把「没读到」当成「已经很干净」而直接释放——正好是最坏的方向。
        reason = "device_read_empty"
        _audit(session, operator, "block.release", "block_record", record_id,
               {"mode": mode, "applied": False, "reason": reason, "port_name": port_name},
               now, ip_source)
        return {**base, "mark_released": False, "released": False, "reason": reason,
                "detail": "设备读回的端口配置为空，不参与比对", "sendable": False,
                "untested": [], "steps": [], "saves": False}

    # 恢复目标按 D3：白名单授权 VLAN 优先；无效/缺失就只给「需人工选择」，**不猜原 VLAN**。
    # 目标与隔离目标相同的草稿是无效的（那只是「继续隔离」），由 decide_release 拦掉。
    from netpulse.models import Whitelist
    from netpulse.enforce_service import isolate_target_of

    authorized = session.scalar(
        select(Whitelist.authorized_vlan).where(
            Whitelist.mac_address == record.mac_address))
    decision = decide_release(
        snapshot, current_text, port_name=port_name,
        authorized_vlan=authorized, isolate_vlan_id=isolate_target_of(record))
    matched = bool(decision.mark_released)
    applied = bool(matched and mode == "apply")
    if applied:
        record.released = True
        record.released_at = now
        record.released_by = operator
        if getattr(record, "action_taken", None) == "isolate_vlan":
            # 端口已不再处于隔离态：撤掉 trap 抑制豁免（P4，Redis 失败无碍）。
            from netpulse import trap_probe
            from netpulse.host_lock import redis_client

            trap_probe.clear_isolated(redis_client(), record.switch_id,
                                      record.port_ifindex)
        # **人工解除结束阶段 2 看护（P5）**：升级 shutdown 后 `action_taken` 已是
        # `shutdown`，若只在 isolate 分支清，`manual_wait` 会留在已释放记录上，
        # 列表出现「已释放 + 人工处理中」两句话互相矛盾。
        from netpulse.models import IsolateWatch

        watch = session.scalars(
            select(IsolateWatch).where(
                IsolateWatch.block_record_id == record.id)).first()
        if watch is not None:
            watch.state = "restored"
            watch.hold_enforce = False
            watch.updated_at = now

    view = draft_view(decision)
    view.update(base)
    view["released"] = applied
    if matched and mode != "apply":
        # `dry_run` 下 `mark_released=True` 只表示「配置已一致」，**没有改库**。
        # 不给个不同的 reason，调用方会以为已经释放了。
        view["reason"] = "config_match_dry_run"
    _audit(session, operator, "block.release", "block_record", record_id,
           {"mode": mode, "applied": applied, "match": matched,
            "reason": view["reason"], "port_name": port_name,
            "snapshot_id": record.snapshot_id,
            "commands": [cmd for step in view["steps"] for cmd in step["commands"]]},
           now, ip_source)
    return view
