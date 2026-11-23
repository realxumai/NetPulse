"""阶段 2：隔离口的「白名单恢复 / 连续扫描后 shutdown」（2026-11-19 P5）。

## 为什么按端口、不按 MAC

一个隔离口可能同时插着白名单设备与未授权设备。按单条 MAC 判，
「恢复」与「关闭」会同时成立；按端口聚合只有一种结论：
**只要有一个未授权 MAC，就不恢复**；`mac_count > 1` 的口永不自动 shutdown。

## 计数只认成功的周期轮

`consecutive_scans` 只在该台 `poll_switch` 取数成功且走到这里时 +1：
失败/不可达/被跳过不会调用本模块；`last_scan_token` 相同（重试）不重复推进；
trap 探测（`probe=True`）直接跳过，不算一次扫描。

## 自动动作默认关

策略 `auto_restore` / `escalate_after` 都没开时只产生 `keep`，一条写命令都不发。
`ENFORCE_MODE != apply` 时同样不下发，只写 `*_held` 事件。

## 另外三条闸（二次复核补）

- 本轮 `mac_flap` 涉及的 MAC 不做恢复/升级（抖动轮禁止动作是 §5.2 第 4 条）；
- 单台单轮升级受 `MAX_BLOCKS_PER_SWITCH_PER_ROUND` 配额，超出 `skipped_quota`；
- 策略停用 = 自动动作关闭；看护行按 `(switch_id, port_ifindex)` 复用（同口新记录重绑）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select

from netpulse.audit_actions import ACTOR_SYSTEM_ENFORCE
from netpulse.models import (
    AuditLog, BlockPolicy, DetectionEvent, IsolateWatch, Whitelist,
)

STATE_ISOLATED = "isolated"
STATE_RESTORED = "restored"
STATE_MANUAL_WAIT = "manual_wait"

ACTION_RESTORE = "restore"
ACTION_ESCALATE = "escalate"
ACTION_KEEP = "keep"
ACTION_MANUAL_WAIT = "manual_wait"

#: 这些动作占用端口：本轮普通 `unauthorized` 策略不再投递，避免与阶段 2 打架。
HOLD_ACTIONS = (ACTION_RESTORE, ACTION_ESCALATE, ACTION_MANUAL_WAIT)


@dataclass
class Decision:
    record: object
    watch: object
    action: str
    reason: str
    macs: tuple[str, ...] = ()
    unauthorized: tuple[str, ...] = ()
    authorized_vlan: int | None = None
    scans: int = 0
    events: list[dict] = field(default_factory=list)

    @property
    def key(self):
        return (int(self.record.switch_id), int(self.record.port_ifindex))

    @property
    def holds_port(self) -> bool:
        return self.action in HOLD_ACTIONS


def evaluate(*, macs, authorized, suspect: bool, auto_restore: bool,
             escalate_after: int | None, authorized_vlan: int | None,
             isolate_vlan: int | None, previous_scans: int,
             flapped=()) -> dict:
    """纯判定：给定该端口本轮的 MAC 集合，回答做哪一类动作。"""
    unique = tuple(sorted(set(macs)))
    unauthorized = tuple(mac for mac in unique if mac not in authorized)
    which = tuple(mac for mac in unique if mac in authorized)
    flapped = set(flapped or ())
    if not unique:
        return {"action": ACTION_KEEP, "reason": "no_mac", "scans": 0,
                "macs": (), "unauthorized": (), "authorized_vlan": authorized_vlan}
    if unauthorized:
        scans = int(previous_scans or 0) + 1
        # 抖动窗口内的 MAC 这一轮不下任何动作（§5.2 第 4 条：抖动那一轮禁止阻断）。
        # 计数照常 +1：设备确实还在口上，这一轮不是「没看到它」。
        if flapped & set(unauthorized):
            return {"action": ACTION_KEEP, "reason": "mac_flap", "scans": scans,
                    "macs": unique, "unauthorized": unauthorized,
                    "authorized_vlan": authorized_vlan}
        if suspect:
            return {"action": ACTION_MANUAL_WAIT, "reason": "suspect_multi_mac",
                    "scans": scans, "macs": unique, "unauthorized": unauthorized,
                    "authorized_vlan": authorized_vlan}
        if escalate_after and scans >= int(escalate_after):
            return {"action": ACTION_ESCALATE, "reason": "escalate_threshold",
                    "scans": scans, "macs": unique, "unauthorized": unauthorized,
                    "authorized_vlan": authorized_vlan}
        return {"action": ACTION_KEEP, "reason": "unauthorized_present",
                "scans": scans, "macs": unique, "unauthorized": unauthorized,
                "authorized_vlan": authorized_vlan}
    # 只剩白名单设备：**抖动窗口内的 MAC 也不恢复**——它可能只是短暂漂到这个口，
    # 下一条轮就会回到别处，按授权 VLAN 恢复会让设备落在错误端口上。
    if flapped & set(unique):
        return {"action": ACTION_KEEP, "reason": "mac_flap", "scans": 0,
                "macs": unique, "unauthorized": (), "authorized_vlan": authorized_vlan}
    if not auto_restore:
        return {"action": ACTION_KEEP, "reason": "auto_restore_off", "scans": 0,
                "macs": unique, "unauthorized": (), "authorized_vlan": authorized_vlan}
    if (authorized_vlan is None or not 1 <= int(authorized_vlan) <= 4094
            or (isolate_vlan is not None and int(authorized_vlan) == int(isolate_vlan))):
        return {"action": ACTION_KEEP, "reason": "authorized_vlan_invalid",
                "scans": 0, "macs": unique, "unauthorized": (),
                "authorized_vlan": authorized_vlan}
    if len(which) != len(unique):
        return {"action": ACTION_KEEP, "reason": "authorized_vlan_ambiguous",
                "scans": 0, "macs": unique, "unauthorized": (),
                "authorized_vlan": authorized_vlan}
    return {"action": ACTION_RESTORE, "reason": "whitelist_only", "scans": 0,
            "macs": unique, "unauthorized": (),
            "authorized_vlan": int(authorized_vlan)}


def _authorized_vlans(session, macs) -> list[int | None]:
    macs = list(macs or ())
    if not macs:
        return []
    rows = session.execute(
        select(Whitelist.authorized_vlan).where(
            Whitelist.mac_address.in_(macs))).scalars().all()
    return list(rows)


def collect_decisions(session, switch, *, sightings, authorized, open_blocks,
                      ports=None, token: str, now: datetime,
                      flapped=()) -> tuple[list[Decision], set]:
    """为这台设备的每个未释放隔离记录求值（**不碰设备、不推进计数**）。

    返回 `(decisions, held_ports)`。`held_ports` 给 `plan_round` 用。
    **计数与状态要等本轮落库成功后才由 `commit_scans` 写**——判定在
    `persist_switch` 之前，而幂等栅栏不过的那一次（旧 token）不许把扫描计数推一格，
    也不许执行任何设备动作（执行侧还要看 `report['applied']`）。
    """
    from netpulse.enforce_plan import MAX_BLOCKS_PER_SWITCH_PER_ROUND

    by_port: dict[int, set[str]] = {}
    for item in sightings or ():
        if item.switch_id == switch.id and item.port_ifindex is not None:
            by_port.setdefault(int(item.port_ifindex), set()).add(item.mac)

    decisions: list[Decision] = []
    held: set = set()
    escalated = 0
    for (switch_id, ifindex), record in sorted(open_blocks.items()):
        if int(switch_id) != int(switch.id):
            continue
        # **按端口找看护行，不按记录号**：端口是唯一键。同口旧的隔离记录释放后
        # 又来一条新记录时，按记录号查不到会去 INSERT 一行同端口 → 撞唯一约束，
        # 整个 poll 事务回滚。这里把旧行重新绑定到新记录并清零。
        watch = session.scalars(
            select(IsolateWatch).where(
                IsolateWatch.switch_id == switch.id,
                IsolateWatch.port_ifindex == int(ifindex))
        ).first()
        if watch is not None and watch.block_record_id != record.id:
            watch.block_record_id = record.id
            watch.consecutive_scans = 0
            watch.last_scan_token = None
            watch.last_unauthorized_mac = None
            watch.state = STATE_ISOLATED
            watch.hold_enforce = False
            watch.first_seen = now
            watch.last_seen = now
            watch.updated_at = now
        if watch is None:
            watch = IsolateWatch(
                switch_id=switch.id, port_ifindex=ifindex, block_record_id=record.id,
                consecutive_scans=0, state=STATE_ISOLATED, hold_enforce=False,
                first_seen=now, created_at=now, updated_at=now)
            session.add(watch)
            session.flush()

        # **`manual_wait` 先判**：升级 shutdown 成功后记录的 `action_taken` 已是
        # `shutdown`，若先按动作过滤就会漏掉「人工 undo shutdown 后不许再自动动作」
        # 这条（§5.2.2 / 计划 P5「manual_wait 抑制」）。
        if watch.state == STATE_MANUAL_WAIT:
            held.add((switch.id, ifindex))
            continue
        if (getattr(record, "action_taken", None) or "") != "isolate_vlan":
            continue
        if watch.state == STATE_RESTORED:
            continue
        if watch.last_scan_token == token:
            # 同一 token 重试：计数与状态都不许再走一次。
            if watch.hold_enforce:
                held.add((switch.id, ifindex))
            continue

        policy = (session.get(BlockPolicy, record.policy_id)
                  if getattr(record, "policy_id", None) else None)
        # 策略停用 = 自动动作关闭（§5.2 第 2 条：停用后回到人工口径）。
        policy_on = bool(policy is not None and getattr(policy, "enabled", False))
        isolate_vlan = _int_vlan(getattr(record, "isolate_vlan_id", None))
        macs = sorted(by_port.get(int(ifindex), ()))
        vlans = {v for v in _authorized_vlans(
            session, [m for m in macs if m in authorized]) if v is not None}
        target = next(iter(vlans)) if len(vlans) == 1 else None
        if len(vlans) > 1:
            target = None
        port = (ports or {}).get((switch.id, int(ifindex)))
        result = evaluate(
            macs=macs, authorized=authorized,
            # 端口聚合：`suspect_cascade` 或本轮该口 MAC 数 > 1 都转人工。
            suspect=bool(len(macs) > 1 or (
                port is not None and getattr(port, "suspect_cascade", False))),
            auto_restore=bool(policy_on and policy.auto_restore),
            escalate_after=(policy.escalate_after if policy_on else None),
            authorized_vlan=target, isolate_vlan=isolate_vlan,
            previous_scans=watch.consecutive_scans or 0,
            flapped=flapped)
        if len(vlans) > 1:
            result["reason"] = "authorized_vlan_ambiguous"
        # **护栏同普通阻断**：恢复与升级都是写设备，必须先过「只有 role='user' 的
        # access 口才可能被写」这条（§5.1）。端口行缺失、角色被改成 uplink/downlink、
        # 或已变成 trunk/hybrid，一律转人工，不自动写。
        from netpulse.enforce_plan import is_access_port

        if result["action"] in (ACTION_RESTORE, ACTION_ESCALATE):
            role = (getattr(port, "role", None) or "unknown") if port is not None else "unknown"
            if role != "user":
                result = {**result, "action": ACTION_MANUAL_WAIT,
                          "reason": "skipped_protected"}
            elif not is_access_port(port):
                result = {**result, "action": ACTION_MANUAL_WAIT,
                          "reason": "skipped_not_access"}
        # 单台单轮配额与普通阻断同一条闸（§5.2 第 4 条 / 计划 P5）：
        # 超出的这一轮保持隔离，下一轮重新判定，不丢事件。
        if result["action"] == ACTION_ESCALATE:
            if escalated >= MAX_BLOCKS_PER_SWITCH_PER_ROUND:
                result = {**result, "action": ACTION_KEEP,
                          "reason": "skipped_quota"}
            else:
                escalated += 1

        decision = Decision(
            record=record, watch=watch, action=result["action"],
            reason=result["reason"], macs=result["macs"],
            unauthorized=result["unauthorized"],
            authorized_vlan=result["authorized_vlan"],
            scans=result["scans"])
        decisions.append(decision)
        if decision.holds_port:
            held.add((switch.id, ifindex))
    return decisions, held


def commit_scans(decisions, *, token: str, now: datetime) -> None:
    """本轮成功落库之后推进扫描位。只改计数与 token，**状态留给执行段**。"""
    for decision in decisions:
        watch = decision.watch
        if watch.last_scan_token == token:
            continue
        watch.consecutive_scans = int(decision.scans)
        watch.last_scan_token = token
        watch.last_seen = now
        watch.updated_at = now
        if decision.unauthorized:
            watch.last_unauthorized_mac = decision.unauthorized[0]


def reset_manual_wait(session, record_id: int, *, operator: str, now: datetime,
                      ip_source: str | None = None) -> dict:
    """把 `manual_wait` 复位成 `isolated`，让阶段 2 重新接管。

    人工处理完现场（换回白名单设备 / 确认要保留该口）之后用这个入口。
    **只改看护状态，不动设备、不解除阻断**——解除仍走 `release`（要读设备比对）。
    `consecutive_scans` 清零：复位不是「第 N+1 次扫描」。
    """
    from netpulse.errors import ApiError
    from netpulse.models import BlockRecord
    from netpulse.services import _audit as audit_row

    watch = session.scalars(
        select(IsolateWatch).where(IsolateWatch.block_record_id == int(record_id))
    ).first()
    if watch is None:
        raise ApiError(404, "isolate_watch")
    if watch.state != STATE_MANUAL_WAIT:
        raise ApiError(409, "not_manual_wait")
    record = session.get(BlockRecord, int(record_id))
    if record is None or (record.action_taken or "") != "isolate_vlan":
        # 已升级 shutdown：阶段 2 对 shutdown 口不成立（无 trap / 无 FDB），
        # 复位看护不会让它自动恢复，只会显示一个假的「保持隔离」。
        raise ApiError(409, "port_shutdown_manual")
    before = {"state": watch.state, "consecutive_scans": watch.consecutive_scans}
    watch.state = STATE_ISOLATED
    watch.consecutive_scans = 0
    watch.hold_enforce = False
    watch.last_scan_token = None
    watch.updated_at = now
    audit_row(session, operator, "isolate.watch_reset", "block_record",
              str(record_id),
              {"before": before, "after": {"state": watch.state},
               "switch_id": watch.switch_id, "port_ifindex": watch.port_ifindex,
               "sends": False},
              now, ip_source)
    return {"record_id": int(record_id), "state": watch.state,
            "consecutive_scans": 0, "sends": False}


def manual_wait_ports(session, switch_id: int) -> set:
    """这台处于 `manual_wait` 的端口集合。**只读**，给 trap 探测轮用。

    探测轮不求值（不推进计数、不产生动作），但**仍要让普通策略避开这些口**：
    否则人工 `undo shutdown` 之后的一次 trap 探测就会把口再关回去。
    """
    rows = session.execute(
        select(IsolateWatch.switch_id, IsolateWatch.port_ifindex).where(
            IsolateWatch.switch_id == int(switch_id),
            IsolateWatch.state == STATE_MANUAL_WAIT)).all()
    return {(int(sid), int(idx)) for sid, idx in rows}


def _int_vlan(value):
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 4094:
        return value
    return None


# ---------------------------------------------------------------- 事件 / 执行


def _event(session, decision: Decision, event_type: str, detail: str,
           now: datetime, *, severity: str = "warning", once: bool = False) -> bool:
    """写一行 `detection_events`。`once=True` 时按 `(record, reason)` 去重。"""
    record = decision.record
    marker = f"record={record.id} reason={decision.reason}"
    if once:
        found = session.scalars(
            select(DetectionEvent.id).where(
                DetectionEvent.event_type == event_type,
                DetectionEvent.switch_id == record.switch_id,
                DetectionEvent.port_ifindex == record.port_ifindex,
                DetectionEvent.detail.like(f"{marker}%"))).first()
        if found is not None:
            return False
    session.add(DetectionEvent(
        event_type=event_type,
        mac_address=(decision.unauthorized[0] if decision.unauthorized else None),
        switch_id=record.switch_id,
        port_ifindex=record.port_ifindex,
        port_name=record.port_name,
        source_channel="collect",
        severity=severity,
        detail=f"{marker} {detail}"[:1000],
        created_at=now,
    ))
    return True


def _audit(session, decision: Decision, action: str, detail: dict, now: datetime):
    """审计 `detail` 与全仓其他 `_audit` 同口径：JSON，不是 Python `repr`。"""
    session.add(AuditLog(
        username="system:isolate_watch", action=action,
        target_type="block_record", target_id=str(decision.record.id),
        detail=json.dumps(detail, ensure_ascii=False)[:2000], created_at=now))


def _audit_detail(decision: Decision, extra: dict, now: datetime) -> dict:
    """2026-11-23 统一 detail：补 `request_id` / `trigger` / `operator_source`。

    `request_id` 用看护行的 `last_scan_token`（就是触发这一轮的采集 token），
    与 `block.apply` 的审计能对上；拿不到就是 `None`，**不编造**。
    """
    watch = getattr(decision, "watch", None)
    return {
        "request_id": getattr(watch, "last_scan_token", None),
        "trigger": "periodic",
        "operator_source": "system:isolate_watch",
        "block_record_id": getattr(decision.record, "id", None),
        **extra,
    }


def _set_watch(decision: Decision, state: str, *, hold: bool, now: datetime):
    decision.watch.state = state
    decision.watch.hold_enforce = hold
    decision.watch.updated_at = now


def execute_decisions(session, switch, decisions, *, keys, now: datetime, mode: str,
                      lock=None, renewer=None, channel_factory=None) -> dict:
    """执行阶段 2 动作。**只有 `mode == 'apply'` 才写设备**。

    `off` / `dry_run` 一样推进状态与计数，但 `restore` / `escalate` 只写
    `isolate_restore_held` / `isolate_escalate_held`，一条命令都不发。
    """
    from netpulse.enforce_exec import execute
    from netpulse.enforce_plan import Decision as EnforceDecision
    from netpulse.enforce_service import close_channel, connect, persist_for

    results = []
    actionable = [d for d in decisions if d.action in (ACTION_RESTORE, ACTION_ESCALATE)]
    channel = None
    # 共用的 `ChannelPool` 由调用方关闭；只有自己 `connect` 的通道才在这里关，
    # 否则后面的普通阻断会拿到一条已经关掉的连接。
    owns_channel = False
    acquired = False
    tracked = False
    try:
        if actionable and mode == "apply" and lock is not None:
            acquired = bool(lock.try_acquire_for_write(switch.id))
            if not acquired:
                for decision in actionable:
                    results.append({"record_id": decision.record.id,
                                    "action": decision.action,
                                    "result": "skipped", "reason": "host_lock_busy"})
                actionable = []
            else:
                if renewer is not None:
                    renewer.track(switch.id)
                    tracked = True
                if tracked and lock.renew_failed(switch.id):
                    for decision in actionable:
                        results.append({"record_id": decision.record.id,
                                        "action": decision.action,
                                        "result": "skipped",
                                        "reason": "host_lock_renew_failed"})
                    actionable = []
        # **锁没拿到的那批不许继续走执行段**：只把结果记成 skipped 却仍在下面
        # 逐条下发，等于「没有跨进程锁也在写设备」。台账/事件照常，命令一条不发。
        allowed = {decision.record.id for decision in actionable}
        for decision in decisions:
            record = decision.record
            if decision.action == ACTION_KEEP:
                _set_watch(decision, STATE_ISOLATED, hold=False, now=now)
                _event(session, decision, "isolate_keep",
                       f"保持隔离：{decision.reason}", now, severity="info",
                       once=True)
                results.append({"record_id": record.id, "action": "keep",
                                "result": "kept", "reason": decision.reason})
                continue
            if decision.action == ACTION_MANUAL_WAIT:
                _set_watch(decision, STATE_MANUAL_WAIT, hold=True, now=now)
                # **不按记录去重**：状态一旦进 manual_wait 就不再求值，所以这里只会在
                # 「刚转人工」时写一次；按记录去重会把「复位后再次转人工」这条吞掉。
                _event(session, decision, "isolate_manual_wait",
                       f"转人工：{decision.reason}", now, severity="warning",
                       once=False)
                results.append({"record_id": record.id, "action": "manual_wait",
                                "result": "held", "reason": decision.reason})
                continue
            if mode != "apply":
                event = ("isolate_restore_held" if decision.action == ACTION_RESTORE
                         else "isolate_escalate_held")
                _event(session, decision, event,
                       f"{decision.reason}（ENFORCE_MODE={mode}，未下发）", now,
                       severity="info", once=True)
                results.append({"record_id": record.id, "action": decision.action,
                                "result": "held", "reason": f"enforce_{mode}"})
                continue
            if decision.action not in (ACTION_RESTORE, ACTION_ESCALATE):
                continue
            if record.id not in allowed:
                continue
            if (decision.action == ACTION_ESCALATE
                    and not _firmware_tested(switch)):
                # **没实测过 shutdown 的固件一条 SSH 都不开**（与 P1 固件白名单同一条纪律）。
                results.append(_firmware_held(session, decision, now))
                continue

            if channel is None:
                try:
                    if channel_factory is not None:
                        channel = channel_factory(switch.id)
                    else:
                        channel = connect(switch, keys)
                        owns_channel = True
                except Exception as exc:                 # noqa: BLE001
                    for item in [decision]:
                        results.append({"record_id": item.record.id,
                                        "action": item.action, "result": "failed",
                                        "reason": "channel_failed",
                                        "detail": f"{type(exc).__name__}: {exc}"})
                    continue

            if decision.action == ACTION_RESTORE:
                outcome = _restore(session, switch, decision, channel, now)
                results.append(outcome)
                continue

            outcome = _escalate(session, switch, decision, channel, now,
                                EnforceDecision, execute, persist_for)
            results.append(outcome)
    finally:
        if tracked:
            renewer.untrack(switch.id)
        if acquired:
            lock.release(switch.id)
        if channel is not None and owns_channel:
            close_channel(channel)
    return {"results": results,
            "sent": sum(1 for item in results if item.get("result") == "success"),
            "held": sum(1 for item in results if item.get("result") == "held")}


def _restore(session, switch, decision, channel, now) -> dict:
    from netpulse.cli_feedback import parse_port_config
    from netpulse.enforce_exec import link_still_up, live_refusal_reason, vlan_absent

    record = decision.record
    target = int(decision.authorized_vlan)
    port = record.port_name or ""
    if not port:
        return _failed_restore(session, decision, "no_port_name", now, "")
    try:
        # **只判 VLAN 存在**。业务 VLAN 有 SVI 网关、被上游 trunk 承载都是常态，
        # 拿隔离预检那两条（`vlan_has_gateway` / `vlan_carried`）来判恢复会把
        # 正常的业务 VLAN 全部拒掉——那两条针对的是「隔离 VLAN 是否真的隔离」。
        vlan_text = channel.read_vlan(target)
        if not (vlan_text or "").strip():
            # 空原文不等于「VLAN 不存在」，也不等于「存在」。读不到就不下发。
            return _failed_restore(session, decision, "vlan_unreadable", now, "")
        if vlan_absent(vlan_text):
            return _blocked_restore(session, decision, "vlan_absent", now)
        # 与阻断执行器同一道设备侧护栏：原文为准，库里的 `link_type` 可能过期。
        before_text = channel.read_port_config(port)
        before = parse_port_config(before_text)
        refusal = live_refusal_reason(before_text, before)
        if refusal:
            return _blocked_restore(session, decision, refusal, now)
        feedback = channel.send_config(port, f"port default vlan {target}")
        after = parse_port_config(channel.read_port_config(port))
        if after.access_vlan != target:
            return _failed_restore(session, decision, "readback_mismatch", now,
                                   feedback)
        line = channel.read_port_oper_line(port)
        if not link_still_up(line):
            return _failed_restore(session, decision, "link_down", now, feedback)
    except Exception as exc:                            # noqa: BLE001
        return _failed_restore(session, decision, "exec_failed", now,
                               f"{type(exc).__name__}: {exc}")

    record.released = True
    record.released_by = "system:isolate_restore"
    record.released_at = now
    _set_watch(decision, STATE_RESTORED, hold=True, now=now)
    from netpulse import trap_probe
    from netpulse.host_lock import redis_client

    trap_probe.clear_isolated(redis_client(), record.switch_id, record.port_ifindex)
    _event(session, decision, "isolate_restore",
           f"按授权 VLAN {target} 恢复；命令=port default vlan {target}", now,
           severity="info", once=False)
    _audit(session, decision, "isolate.auto_restore",
           _audit_detail(decision, {
               "result": "success", "vlan": target, "port": port,
               "commands": [f"port default vlan {target}"],
           }, now), now)
    return {"record_id": record.id, "action": "restore", "result": "success",
            "reason": "restored", "vlan": target}


def _blocked_restore(session, decision, reason, now) -> dict:
    _set_watch(decision, STATE_ISOLATED, hold=False, now=now)
    _event(session, decision, "isolate_keep",
           f"不恢复：{reason}", now, severity="warning", once=True)
    return {"record_id": decision.record.id, "action": "restore",
            "result": "kept", "reason": reason}


def _failed_restore(session, decision, reason, now, detail) -> dict:
    _set_watch(decision, STATE_ISOLATED, hold=False, now=now)
    _event(session, decision, "isolate_restore_failed",
           f"{reason}；{str(detail)[:300]}", now, severity="warning", once=False)
    _audit(session, decision, "isolate.auto_restore_failed",
           _audit_detail(decision, {"result": "failed", "reason": reason,
                                    "detail": str(detail)[:300]}, now), now)
    return {"record_id": decision.record.id, "action": "restore",
            "result": "failed", "reason": reason}


def _firmware_tested(switch) -> bool:
    from netpulse.checks import SHUTDOWN_TESTED_FIRMWARES

    return (switch.firmware_version or "") in SHUTDOWN_TESTED_FIRMWARES


def _firmware_held(session, decision, now) -> dict:
    """固件不在 `shutdown` 实测清单：转人工，不连设备。"""
    _set_watch(decision, STATE_MANUAL_WAIT, hold=True, now=now)
    _event(session, decision, "escalate_blocked_firmware",
           f"固件不在 shutdown 实测清单，转人工（扫描 {decision.scans} 次）",
           now, severity="warning", once=False)
    return {"record_id": decision.record.id, "action": "escalate",
            "result": "held", "reason": "firmware_not_tested"}


def _escalate(session, switch, decision, channel, now, EnforceDecision,
              execute, persist_for) -> dict:
    record = decision.record
    if not _firmware_tested(switch):
        # 正常情况下已经在上面的闸门拦掉；这里再判一次，执行段不能被独立调用绕过。
        return _firmware_held(session, decision, now)
    enforce_decision = EnforceDecision(
        mac=(decision.unauthorized[0] if decision.unauthorized
             else record.mac_address or ""),
        switch_id=record.switch_id, port_ifindex=record.port_ifindex,
        port_name=record.port_name, port_role="user",
        kind="enqueue", reason="escalate_threshold", policy_id=record.policy_id,
        requested_action="shutdown", action_taken="shutdown")
    # **升级不能换掉「隔离前」的原配置快照**（2026-11-20 真机发现）：`persist_for`
    # 每次都会先拍一份新快照并把 id 写进记录；升级时的这份拍的是**隔离态**
    # （PVID 已是 3500），解除时拿它和业务 VLAN 比必然 `config_differs`，
    # 端口恢复后也释放不了。`block_records.snapshot_id` 的语义是「原配置」，
    # 升级只改动作与 `cmd_sent`，快照保持指向隔离前那份。
    original_snapshot_id = record.snapshot_id
    persist = persist_for(session, enforce_decision, now=now)
    outcome = execute(enforce_decision, channel=channel,
                      operator=ACTOR_SYSTEM_ENFORCE,
                      now=now, persist=persist,
                      firmware=switch.firmware_version, port_role="user",
                      dry_run=False)
    if outcome.result == "success" and original_snapshot_id:
        record.snapshot_id = original_snapshot_id
    if outcome.result != "success":
        _set_watch(decision, STATE_ISOLATED, hold=False, now=now)
        _event(session, decision, "escalate_failed",
               f"{outcome.reason}；{outcome.detail}", now, severity="warning",
               once=False)
        _audit(session, decision, "isolate.auto_shutdown_failed",
               _audit_detail(decision, {
                   "result": "failed", "reason": outcome.reason,
                   "detail": outcome.detail, "commands": list(outcome.commands or ()),
               }, now), now)
        return {"record_id": record.id, "action": "escalate",
                "result": "failed", "reason": outcome.reason}
    _set_watch(decision, STATE_MANUAL_WAIT, hold=True, now=now)
    from netpulse import trap_probe
    from netpulse.host_lock import redis_client

    trap_probe.clear_isolated(redis_client(), record.switch_id, record.port_ifindex)
    _event(session, decision, "isolate_escalate_shutdown",
           f"连续 {decision.scans} 次未授权，已 shutdown；进入人工处理", now,
           severity="warning", once=False)
    _audit(session, decision, "isolate.auto_shutdown",
           _audit_detail(decision, {
               "result": "success", "scans": decision.scans,
               "port": record.port_name,
               "commands": list(outcome.commands or ()),
           }, now), now)
    return {"record_id": record.id, "action": "escalate", "result": "success",
            "reason": "shutdown", "scans": decision.scans}
