"""把判定层的 `enqueue` 决策送到设备，并按 §5.2 第 5 条维护 `block_records`。

## 三个模块的分工

| 模块 | 做到哪一步 |
|---|---|
| `enforce_plan` | 判定：哪些端口可以投、投什么动作、为什么跳过。**不连设备、不写库** |
| `enforce_draft` | 命令草稿与解除判定。**不下发** |
| `enforce_exec` | 单条执行：快照 → 下发 → 回显 + 读回 → 成功才写记录 |
| **`enforce_service`（本模块）** | 把一轮的 `enqueue` 决策串起来：读上下文、选通道、逐条执行、落库、产出告警 |

## 三种模式（`ENFORCE_MODE`）

| 值 | 行为 | 用途 |
|---|---|---|
| `off`（默认） | 只判定、只写 `detection_events`（`enforce_held`），**不连设备** | 与「默认动作是 alert」一致 |
| `dry_run` | 连设备读端口配置，返回「将下发什么」，**不写库、不发命令** | 真机验收、上线前演练 |
| `apply` | 快照 → 下发 → 回显 + 读回 → 成功才写 `block_records` | 真正阻断 |

**为什么默认是 `off` 而不是 `dry_run`**：`dry_run` 也要开 SSH 读配置。默认开就等于
「只要建了一条 `shutdown` 策略，每轮都会去连那台设备」——把「有策略」和「连设备」
绑在一起，是运维改配置时最不该承受的副作用。**要演练就显式打开 `dry_run`。**

## 快照与记录的顺序不可调换

见 `enforce_exec` 的模块说明与 V7 §5.6 第 3 条。本模块**不绕过**执行器，
只负责把它需要的上下文备齐、把它产出的结果落库。

## 同一端口不保留第二条未释放成功记录

`block_records` 没有唯一约束（§7.4），所以这条靠**写入时的合并**保证：
`persist("block_record")` 先查同一 `(switch_id, port_ifindex)` 有没有
`result='success'` 且 `released=false` 的行，有就**原地更新**（指向新快照），
没有才插入。**不是「先删再插」**——删掉会丢第一次阻断的时间与快照引用。

**并发下的边界**：两个进程同时给同一端口下发时，这个「查一次再写」挡不住
（没有行锁也没有 Redis 票据锁）。当前 beat 默认不注册、只有一个进程在跑，
所以是已知缺口而不是已解决的问题，见 V7 §2.4 的跨进程锁。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select

from netpulse.enforce_exec import RESULT_DRY_RUN, RESULT_SUCCESS, NetmikoChannel, execute
from netpulse.enforce_plan import KIND_DRIFT, KIND_ENQUEUE
from netpulse.models import BlockRecord, DetectionEvent, PortConfigSnapshot, SwitchPort

ENFORCE_MODES = ("off", "dry_run", "apply")

#: `build_snapshot` 产出的字段，与 `PortConfigSnapshot` 逐列对应。
#: **不加 `switch_id` / `port_ifindex`**：它们来自决策，不来自设备输出。
SNAPSHOT_FIELDS = (
    "port_name", "link_type", "access_vlan", "native_vlan", "allowed_vlans",
    "voice_vlan", "admin_status", "port_role", "reason",
)

#: 合并到既有未释放记录时要覆盖的列。**不含 `created_at`**——
#: 它是「这块端口第一次被阻断的时间」，重下发不改写它（改写会让审计看不出先后）。
RECORD_UPDATE_FIELDS = (
    "policy_id", "mac_address", "port_name", "action_taken", "cmd_sent",
    "original_vlan", "snapshot_id", "operator", "ticket_id",
)

_ISOLATE_CMD = re.compile(r"port default vlan (\d+)")


def mode() -> str:
    """当前执行模式。**认不出的值一律按 `off`**（安全侧）。"""
    value = (os.environ.get("ENFORCE_MODE") or "off").strip().lower()
    return value if value in ENFORCE_MODES else "off"


# ---------------------------------------------------------------- 上下文


@dataclass
class EnforceContext:
    """执行一条决策需要的全部外部信息。**凭证不在这里**（由通道工厂负责）。"""

    session: object | None = None
    open_blocks: dict = field(default_factory=dict)
    firmware_by_switch: dict = field(default_factory=dict)
    isolate_vlan_by_policy: dict = field(default_factory=dict)
    #: 端口的预检三列，键 `(switch_id, port_ifindex)`，值
    #: `{"status": ..., "time": datetime|None, "vlan_id": int|None}`。
    #: `isolate_vlan` 路径要靠它判定（§5.5「执行规则」）。**缺项按「没预检过」**。
    precheck_by_port: dict = field(default_factory=dict)
    operator: str = "system"
    ticket_id: str | None = None
    now: datetime | None = None
    dry_run: bool = True


def load_precheck(session, switch_ids) -> dict:
    """端口的预检三列，键 `(switch_id, port_ifindex)`。

    **只取 `precheck_status = 'pass'` 的行**：其余状态在执行端一律降级，
    带过去也只是让执行端多判一次。这里的过滤是省事，不是判据——
    真正的判据在 `enforce_exec.check_precheck_columns`（含过期与 VLAN 一致）。
    """
    ids = [int(item) for item in switch_ids or []]
    if not ids:
        return {}
    rows = session.scalars(
        select(SwitchPort)
        .where(SwitchPort.switch_id.in_(ids))
    ).all()
    out = {}
    for row in rows:
        out[(int(row.switch_id), int(row.port_ifindex))] = {
            "status": row.precheck_status,
            "time": row.precheck_time,
            "vlan_id": row.isolate_vlan_id,
        }
    return out


def load_open_blocks(session) -> dict:
    """同一端口**未释放的成功阻断记录**，键 `(switch_id, port_ifindex)`。

    取最新一条（`id` 递增）。**只认 `released == false`**——已释放的记录不挡下一次阻断。
    """
    rows = session.scalars(
        select(BlockRecord)
        .where(BlockRecord.result == "success", BlockRecord.released == False)  # noqa: E712
        .order_by(BlockRecord.id)
    ).all()
    out = {}
    for row in rows:
        out[(row.switch_id, row.port_ifindex)] = row
    return out


def _target_vlan(record) -> int | None:
    """从 `cmd_sent` 里取当时的隔离 VLAN。

    记录上没有单独的 `isolate_vlan_id` 列（§7.4 的 `block_records` 没有这一列），
    而 `original_vlan` 只是「改之前的值」。从下发的命令里取目标 VLAN 比
    「access_vlan != original_vlan」更准：后者在两端都为 NULL 时会误判。
    """
    match = _ISOLATE_CMD.search(record.cmd_sent or "")
    return int(match.group(1)) if match else None


def load_block_effect(open_blocks: dict, ports: dict) -> dict:
    """`{(switch_id, port_ifindex): bool}`，设备上**是否仍看得到阻断效果**。

    `ports` 是 `{key: PortView}`（或任何有 `admin_status` / `access_vlan` 的对象）。

    - `shutdown` —— 看 `admin_status` 是否 `down`（V7 §5.2 第 5 条）。
    - `isolate_vlan` —— 看 `access_vlan` 是否仍是记录里那个隔离 VLAN。
    - **看不到（端口行缺失 / 列为空）一律按「仍在阻断」**：缺省当没阻断会每轮重复下发；
      缺省当仍阻断最多多等一轮。`enforce_plan` 里对缺项也是这个口径。
    """
    out = {}
    for key, record in open_blocks.items():
        port = ports.get(key)
        action = record.action_taken
        if action == "shutdown":
            status = getattr(port, "admin_status", None) if port is not None else None
            out[key] = True if status is None else str(status).lower() == "down"
        elif action == "isolate_vlan":
            current = getattr(port, "access_vlan", None) if port is not None else None
            target = _target_vlan(record)
            if current is None:
                out[key] = True
            elif target is not None:
                out[key] = int(current) == target
            else:
                out[key] = record.original_vlan is None or int(current) != record.original_vlan
        else:
            out[key] = True
    return out


def drift_announced(session, open_blocks: dict) -> set:
    """已经公告过漂移的 `(switch_id, port_ifindex)`。

    **按「阻断轮次」去重**：漂移事件的 `detail` 以 `snapshot_id=<id> ` 开头，
    同一份快照只公告一次；重新下发成功后会指向新快照，下一次漂移才会再公告。
    不这么做的后果是 §5.2 第 5 条最怕的那种：**同一条漂移每轮发一遍，真信号被噪声淹掉**。

    `snapshot_id` 为空（旧记录）时不做去重——宁可多报一次，也不能漏掉。
    """
    out = set()
    for key, record in open_blocks.items():
        if record.snapshot_id is None:
            continue
        found = session.scalars(
            select(DetectionEvent.id).where(
                DetectionEvent.event_type == "block_drift",
                DetectionEvent.switch_id == key[0],
                DetectionEvent.port_ifindex == key[1],
                DetectionEvent.detail.like(f"snapshot_id={record.snapshot_id} %"),
            )
        ).first()
        if found is not None:
            out.add(key)
    return out


def drift_events(plan, *, open_blocks: dict) -> list[dict]:
    """把 `KIND_DRIFT` 决策变成告警行。**只写 detection_events，不碰 block_records。**

    `detail` 的第一段是 `snapshot_id=<id> `，`drift_announced` 靠它去重——**格式不能改**。
    """
    events = []
    for decision in plan.decisions:
        if decision.kind != KIND_DRIFT:
            continue
        record = open_blocks.get((decision.switch_id, decision.port_ifindex))
        snapshot_id = record.snapshot_id if record is not None else None
        events.append({
            "event_type": "block_drift",
            "mac": decision.mac,
            "switch_id": decision.switch_id,
            "port_ifindex": decision.port_ifindex,
            "port_name": decision.port_name,
            "port_role": decision.port_role,
            "severity": "warning",
            "detail": (f"snapshot_id={snapshot_id} "
                       f"action={record.action_taken if record is not None else '?'} "
                       f"运行态已回到启动配置，记录保持未释放"),
            "requested_action": decision.requested_action,
            "action_taken": None,
        })
    return events


# ---------------------------------------------------------------- 落库


def persist_for(session, decision, *, now: datetime):
    """`enforce_exec.execute` 的落库回调。**快照先于记录**由执行器保证调用顺序。"""

    def persist(kind: str, payload: dict):
        if kind == "snapshot":
            row = PortConfigSnapshot(
                switch_id=decision.switch_id,
                port_ifindex=decision.port_ifindex,
                **{name: payload.get(name) for name in SNAPSHOT_FIELDS},
                consumed=False,
                created_at=now,
            )
            session.add(row)
            session.flush()
            return row.id
        if kind == "block_record":
            row = merge_block_record(session, payload, now=now)
            session.flush()
            return row.id
        raise ValueError(f"未知的落库类型 {kind!r}")

    return persist


def merge_block_record(session, payload: dict, *, now: datetime):
    """插入或**原地更新**未释放的成功记录（同端口只留一条）。

    合并时**不覆盖 `created_at`**：那是第一次阻断的时间。新快照的 id 写进
    `snapshot_id`，旧快照行保留——解除阻断时按最新快照恢复，旧快照是审计链。
    """
    existing = session.scalars(
        select(BlockRecord)
        .where(
            BlockRecord.switch_id == payload.get("switch_id"),
            BlockRecord.port_ifindex == payload.get("port_ifindex"),
            BlockRecord.result == "success",
            BlockRecord.released == False,  # noqa: E712
        )
        .order_by(BlockRecord.id.desc())
    ).first()
    if existing is not None:
        for name in RECORD_UPDATE_FIELDS:
            if name in payload:
                setattr(existing, name, payload[name])
        return existing
    row = BlockRecord(**payload, created_at=now)
    session.add(row)
    return row


def failed_record(session, decision, *, now: datetime, operator: str,
                  ticket_id: str | None = None, reason: str = "") -> object:
    """设备失败也留一行审计：`result='failed'` 且 `released=true`（§5.6 第 3 条）。

    `released=true` 是**故意的**：它没有成功，不该出现在「待解除」列表里。
    """
    row = BlockRecord(
        policy_id=decision.policy_id,
        mac_address=decision.mac,
        switch_id=decision.switch_id,
        port_ifindex=decision.port_ifindex,
        port_name=decision.port_name,
        action_taken=decision.action_taken or decision.requested_action,
        cmd_sent="",
        original_vlan=None,
        snapshot_id=None,
        result="failed",
        operator=operator,
        ticket_id=ticket_id,
        released=True,
        created_at=now,
    )
    session.add(row)
    session.flush()
    return row


# ---------------------------------------------------------------- 通道


def connect(switch, keys, *, conn_timeout: int = 15) -> NetmikoChannel:
    """按一台交换机开一个 SSH 通道。**凭证只在这里解密，不写日志、不进决策。**

    单独抽成函数是为了让 `ChannelPool` 与解除阻断（`release_service`）用**同一份**
    连接代码：两处各写一遍「解密 → ConnectHandler」必然走散，
    而走散的那一份通常是忘了判「档案里没有 SSH 口令」。
    """
    if keys is None:
        raise RuntimeError("主密钥未提供，无法解密 SSH 凭证")
    from netpulse.services import _probe_credentials

    credentials = _probe_credentials(keys, switch)
    if not credentials.get("ssh_username") or not credentials.get("ssh_password"):
        raise RuntimeError(f"交换机 {switch.id} 没有可用的 SSH 凭证")
    from netmiko import ConnectHandler

    conn = ConnectHandler(
        device_type="huawei_vrp",
        host=credentials["ip_address"],
        port=int(credentials.get("ssh_port") or 22),
        username=credentials["ssh_username"],
        password=credentials["ssh_password"],
        conn_timeout=conn_timeout, timeout=30, fast_cli=False,
    )
    return NetmikoChannel(conn)


def close_channel(channel) -> None:
    """关掉一个通道。失败不抛——关连接出错不该盖住真正的结果。"""
    conn = getattr(channel, "conn", None)
    if conn is None:
        return
    try:
        conn.disconnect()
    except Exception:  # noqa: BLE001
        pass


class ChannelPool:
    """按 `switch_id` 复用 SSH 连接。**只在执行线程里用**。

    执行完必须 `close()`：不关会在设备上留一堆半开的 VTY，
    下一轮的表现是「随机几台连不上」，很难与设备的真实故障区分。
    """

    def __init__(self, switches, *, keys, conn_timeout: int = 15):
        self.by_id = {switch.id: switch for switch in switches}
        self.keys = keys
        self.conn_timeout = conn_timeout
        self._open = {}

    def __call__(self, switch_id: int):
        if switch_id in self._open:
            return self._open[switch_id]
        switch = self.by_id.get(switch_id)
        if switch is None:
            raise KeyError(f"本轮没有这台交换机：{switch_id}")
        channel = connect(switch, self.keys, conn_timeout=self.conn_timeout)
        self._open[switch_id] = channel
        return channel

    def close(self) -> None:
        for channel in list(self._open.values()):
            close_channel(channel)
        self._open.clear()


# ---------------------------------------------------------------- 执行


def _isolate_vlan_for(context: EnforceContext, decision) -> int | None:
    return context.isolate_vlan_by_policy.get(decision.policy_id)


def run_enforce(decisions, *, channel_for, context: EnforceContext) -> dict:
    """逐条执行 `enqueue` 决策。返回结果清单，**不抛设备异常**。

    `channel_for(switch_id)` 返回一个 `enforce_exec.Channel`。异常一律变成
    `result='failed'` 的一行（`released=true`），不会让整轮采集失败——
    阻断是采集之后的一步，它失败不该把这一轮的 MAC 结算也抹掉。
    """
    now = context.now
    results = []
    for decision in decisions:
        if decision.kind != KIND_ENQUEUE:
            continue
        item = {
            "switch_id": decision.switch_id,
            "port_ifindex": decision.port_ifindex,
            "port_name": decision.port_name,
            "mac": decision.mac,
            "requested_action": decision.requested_action,
            "action_taken": decision.action_taken,
            "result": RESULT_DRY_RUN if context.dry_run else "failed",
            "reason": "",
            "detail": "",
            "commands": (),
            "snapshot_id": None,
            "block_record_id": None,
        }
        # 同一端口已有未释放成功记录且仍看得到效果 -> 不再下发。
        # 判定层已经过滤过一遍；这里再查一次是防**两轮之间的竞态**（上一轮刚写、本轮已判定）。
        key = (decision.switch_id, decision.port_ifindex)
        if key in context.open_blocks and not context.dry_run:
            item["reason"] = "already_blocked"
            item["detail"] = "已有未释放成功记录，跳过"
            results.append(item)
            continue
        try:
            channel = channel_for(decision.switch_id)
        except Exception as exc:  # noqa: BLE001
            item["result"] = "failed"
            item["reason"] = "channel_failed"
            item["detail"] = f"{type(exc).__name__}: {exc}"
            if context.session is not None and not context.dry_run:
                failed_record(context.session, decision, now=now,
                              operator=context.operator, ticket_id=context.ticket_id,
                              reason=item["reason"])
            results.append(item)
            continue
        persist = None
        if context.session is not None and not context.dry_run:
            persist = persist_for(context.session, decision, now=now)
        try:
            outcome = execute(
                decision,
                channel=channel,
                operator=context.operator,
                ticket_id=context.ticket_id,
                now=now,
                persist=persist,
                isolate_vlan_id=_isolate_vlan_for(context, decision),
                firmware=context.firmware_by_switch.get(decision.switch_id),
                port_role=decision.port_role,
                precheck=context.precheck_by_port.get(
                    (decision.switch_id, decision.port_ifindex)),
                dry_run=context.dry_run,
            )
        except Exception as exc:  # noqa: BLE001
            item["result"] = "failed"
            item["reason"] = "exec_failed"
            item["detail"] = f"{type(exc).__name__}: {exc}"
            if context.session is not None and not context.dry_run:
                failed_record(context.session, decision, now=now,
                              operator=context.operator, ticket_id=context.ticket_id,
                              reason=item["reason"])
            results.append(item)
            continue
        item.update({
            "requested_action": outcome.requested_action,
            "action_taken": outcome.action_taken,
            "result": outcome.result,
            "reason": outcome.reason,
            "detail": outcome.detail,
            "commands": tuple(outcome.commands or ()),
            "snapshot_id": outcome.snapshot_id,
            "block_record_id": outcome.block_record_id,
        })
        if (outcome.result not in (RESULT_SUCCESS, "degraded", RESULT_DRY_RUN)
                and context.session is not None and not context.dry_run
                and outcome.block_record_id is None):
            # 设备明确失败（回显报错 / 读回不一致 / 隔离把链路弄 down）也要留痕。
            failed_record(context.session, decision, now=now,
                          operator=context.operator, ticket_id=context.ticket_id,
                          reason=outcome.reason)
        results.append(item)
    return {
        "mode": "dry_run" if context.dry_run else "apply",
        "results": results,
        "sent": sum(1 for item in results if item["result"] in (RESULT_SUCCESS, "degraded")),
        "dry_run": sum(1 for item in results if item["result"] == RESULT_DRY_RUN),
        "failed": sum(1 for item in results if item["result"] == "failed"),
        "skipped": sum(1 for item in results if item["result"] not in
                       (RESULT_SUCCESS, "degraded", RESULT_DRY_RUN, "failed")),
    }


def outcome_events(outcome: dict) -> list[dict]:
    """执行结果变成告警行。**成功也要写**——「谁在什么时候断了哪个口」是运维要查的。"""
    events = []
    for item in outcome.get("results") or ():
        result = item.get("result")
        if result == RESULT_DRY_RUN:
            event_type = "enforce_dry_run"
            detail = "dry-run：" + " | ".join(item.get("commands") or ())
        elif result in (RESULT_SUCCESS, "degraded"):
            event_type = "enforce_sent"
            detail = (f"action={item.get('action_taken')} "
                      f"snapshot_id={item.get('snapshot_id')} "
                      f"block_record_id={item.get('block_record_id')}")
            if result == "degraded":
                # **降级必须在这行留痕**：§5.2 第 6 条要求
                # `detail` 写明 `requested=… executed=… reason=…`。
                # 只写 `action=shutdown` 的话，事后只看告警行分不出
                # 「按策略就该 shutdown」和「本来要隔离、预检没过才降级」。
                detail += (f" | requested={item.get('requested_action')} "
                           f"reason={item.get('reason')}"
                           f" | {item.get('detail')}")
        elif result == "failed":
            event_type = "enforce_failed"
            detail = f"{item.get('reason')}: {item.get('detail')}"
        else:
            continue
        events.append({
            "event_type": event_type,
            "mac": item.get("mac"),
            "switch_id": item.get("switch_id"),
            "port_ifindex": item.get("port_ifindex"),
            "port_name": item.get("port_name"),
            "port_role": "user",
            "severity": "warning" if result != RESULT_SUCCESS else "info",
            "detail": detail[:4000],
            "requested_action": item.get("requested_action"),
            "action_taken": item.get("action_taken"),
        })
    return events


def decision_payload(decision, *, isolate_vlan_id: int | None = None,
                     firmware: str | None = None) -> dict:
    """决策的 JSON 形状。**凭证不进来**，Celery 任务按 `switch_id` 自己去解密。"""
    return {
        "mac": decision.mac,
        "switch_id": decision.switch_id,
        "port_ifindex": decision.port_ifindex,
        "port_name": decision.port_name,
        "port_role": decision.port_role,
        "kind": decision.kind,
        "reason": decision.reason,
        "policy_id": decision.policy_id,
        "requested_action": decision.requested_action,
        "action_taken": decision.action_taken,
        "detail": decision.detail,
        "isolate_vlan_id": isolate_vlan_id,
        "firmware": firmware,
    }


def decision_from_payload(payload: dict):
    """`decision_payload` 的逆运算。**只还原 `enqueue` 决策应有的字段。**

    不还原 `isolate_vlan_id` / `firmware`：它们不是 `Decision` 的一部分，
    由调用方放进 `EnforceContext`（见 `celery_app` 的任务）。
    """
    from netpulse.enforce_plan import Decision

    return Decision(
        mac=payload.get("mac"),
        switch_id=payload.get("switch_id"),
        port_ifindex=payload.get("port_ifindex"),
        port_name=payload.get("port_name"),
        port_role=payload.get("port_role") or "unknown",
        kind=payload.get("kind") or KIND_ENQUEUE,
        reason=payload.get("reason") or "queued",
        policy_id=payload.get("policy_id"),
        requested_action=payload.get("requested_action") or "alert",
        action_taken=payload.get("action_taken"),
        detail=payload.get("detail") or "",
    )
