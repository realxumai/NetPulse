"""阻断判定：**哪些端口可以投、投什么动作、为什么跳过**。不连设备、不写 `block_records`。

## 本模块的边界

V7 §5.6 第 3 条写明「**设备确认成功后才插入 `block_records`**」，而 §5.6 第 1 条要求
快照的字段来源是**设备侧的 `display current-configuration interface`**。
所以这里**只做到「投递决策」为止**：

    结算事件 -> 护栏 -> 策略选择 -> 动作白名单 -> EnforcePlan

**不做的三件事，写在这里免得被当成漏做**：

1. **不写 `block_records`。** 没有设备确认就没有 `result`，而 §5.6 第 3 条
   明确「纯告警、`skipped_*` 和 `block_drift` 不写 `block_records`」。
   本模块把这两类分开返回，就是为了让调用方**没有**可以顺手插记录的入口。
2. **不写 `port_config_snapshots`。** 快照的字段真相在设备侧，用库里的
   `switch_ports` 副本冒充会把端口恢复到一个**过期但看起来合法**的配置上——
   那比不快照更糟：不快照是「解除不了」，冒充是「解除成另一个错配置」。
   下发前读设备再写快照是执行器的职责。
3. **不发任何命令。** `shutdown` 的下发与回显解析见 §5.6 第 2 条；
   判定层只产出 `enqueue`，真正的连接、下发与落库在 `enforce_service`（§5.6.1），
   且默认 `ENFORCE_MODE=off`——**判定与执行是两个开关**，不要在这里合并。

## 判定顺序**不可调换**

护栏在最前面，且是**白名单式**（V5-P0-4 引入）：只有 `role='user'` 的端口才可能被阻断。
`uplink`/`downlink`/`trusted`/`phone`/`ap`/`unknown`/`management` 一律永不阻断，`unknown`（含新纳管端口）
降级为 `alert`。整台标记 `admission_exempt` 的交换机，端口角色即使是 `user` 也不投递。

**为什么护栏必须第一**：它是「允许什么」的清单，不是「禁止什么」的清单。
先查策略再查角色的话，一个 `global` 的阻断策略会在角色检查之前
就把 `uplink` 端口排进队列——而策略是配置，角色是现场事实，现场事实优先。

## 逐条对应 V7 §5.2

| 顺序 | 判定 | 出口 |
|---|---|---|
| 1 | 端口角色不是 `user`，或整台交换机 `admission_exempt` | `skipped_protected` |
| 2 | 端口类型是 trunk / hybrid（§5.1 端口类型护栏；设备侧复核见 §5.6.1 第 9 条） | `skipped_not_access` |
| 3 | **端口名进不了这台设备的接口视图**（§5.1 端口名自检，2026-10-21） | `skipped_port_name_mismatch` |
| 4 | `suspect_cascade` | `skipped_cascade` |
| 5 | `enforce_suppressed`（人工设的，§5.7） | `skipped_cascade` |
| 6 | 本轮该 MAC 有 `mac_flap` | `skipped_flap` |
| 5 | 策略选择 `port` > `switch` > `global`；无候选 | `alert` |
| 6 | 动作是 `alert` | `alert` |
| 7 | 已有未释放成功记录且仍看到阻断效果 | `already_blocked` |
| 8 | 已有未释放成功记录、运行态已回启动配置、**本轮是首次发现** | `block_drift` |
| 8b | 同 8，但漂移**已公告过**（`drift_announced`） | 重新入队（§5.2 第 5 条「下一轮允许再入队」） |
| 9 | 动作不在 `checks.BLOCK_ACTIONS` 里 | `action_disabled`，**不下发任何命令** |
| 10 | `isolate_vlan` 策略没有有效目标 VLAN（1–4094） | `isolate_vlan_missing`，**不降级 shutdown** |
| 11 | 阻断效果读不到（`block_effect=None`） | `block_effect_unknown`，同一快照只公告一次，**不重投** |
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from netpulse.checks import (
    BLOCK_ACTIONS,
    MAX_BLOCKS_PER_SWITCH_PER_ROUND,
)
from netpulse.portname import is_aggregate_port
from netpulse.running_config import name_keys

# 唯一可能被阻断的端口角色。白名单式护栏，**不在这里加第二个**。
BLOCKABLE_ROLE = "user"

# 出口分类。**只有 `enqueue` 会真的发命令**，其余都要写 detection_events 但不写 block_records。
KIND_ENQUEUE = "enqueue"
KIND_ALERT = "alert"
KIND_SKIP = "skip"
KIND_DRIFT = "drift"


@dataclass
class Decision:
    """一个候选的最终去向。**每个未授权 MAC 事件恰好产出一条。**"""

    mac: str
    switch_id: int | None
    port_ifindex: int | None
    port_name: str | None
    port_role: str
    kind: str
    reason: str
    policy_id: int | None = None
    requested_action: str = "alert"
    action_taken: str | None = None      # 实际执行的动作；降级后与 requested 不同
    target_vlan: int | None = None       # isolate_vlan 的目标（仅 enqueue 时有值）
    detail: str = ""

    @property
    def enqueues(self) -> bool:
        return self.kind == KIND_ENQUEUE


@dataclass
class EnforcePlan:
    decisions: list[Decision] = field(default_factory=list)

    @property
    def enqueue(self) -> list[Decision]:
        return [d for d in self.decisions if d.kind == KIND_ENQUEUE]

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for decision in self.decisions:
            out[decision.kind] = out.get(decision.kind, 0) + 1
        return out

    def for_mac(self, mac: str) -> Decision | None:
        return next((d for d in self.decisions if d.mac == mac), None)


def is_access_port(port) -> bool:
    """这个端口能不能被自动阻断：**排除 trunk / hybrid**。

    判据不是「`link_type == 'access'`」，而是「**没有 trunk 特征**」，原因有两个：

    1. VRP 上 access 是默认值，`display current-configuration` **常常不打印
       `port link-type access`**。全仓 917 个 `link_type IS NULL` 的口里，绝大多数
       就是这种默认 access 口；要求显式 `access` 会把它们全部误伤。
    2. trunk 一定带 `port link-type trunk` 或 `port trunk allow-pass vlan`，
       两者中任一出现就能认出来。**误标成 `user` 的 trunk 正是要防的那一类**
       （10-20 测试事故把 161 个 `unknown` 标成了 `user`）。

    `port` 为 `None`（端口行缺失）时返回 `False`——没确认的口不给阻断资格。

    **聚合/干道口（`Eth-Trunk<N>` 等）一律 `False`**（2026-10-26，W3-4）。它们的
    `link_type` 我们从来没采过（恒为 `NULL`），上面那两条 trunk 判据对它们**完全失效**；
    而一条干道上压着几十上百个下游 MAC（2895 的 `Eth-Trunk1` 上是 218 个），
    一旦有人把它标成 `user`，一条 `shutdown` 就是整片区域掉线。
    这类口现在会进端口表（`port_kind` 返回 `aggregate`，`role` 仍是 `unknown`），
    所以这道护栏是**第二道**保险，不是唯一一道。
    """
    if port is None:
        return False
    if is_aggregate_port(getattr(port, "port_name", None)):
        return False
    link_type = (getattr(port, "link_type", None) or "").strip().lower()
    if link_type in ("trunk", "hybrid"):
        return False
    if getattr(port, "allowed_vlans", None):
        return False
    return True


def resolve_policy(policies, switch_id: int | None, port_ifindex: int | None):
    """策略选择：`port` > `switch` > `global`。**无候选就是没有策略。**

    `policies` 是已启用的策略（`enabled == true`）。**同一个范围只应有一条启用策略**
    （`block_policies.scope_key` 唯一约束保证），所以这里按优先级取第一条即可；
    真出现同一范围两条时**取第一条**（`policies` 的顺序即优先级），
    同范围重复由 DB 的 `scope_key` 唯一约束挡住，不在这里再判一次。
    """
    for scope, match in (
        ("port", lambda p: p.scope_type == "port"
            and p.switch_id == switch_id and p.port_ifindex == port_ifindex),
        ("switch", lambda p: p.scope_type == "switch" and p.switch_id == switch_id),
        ("global", lambda p: p.scope_type == "global"),
    ):
        for policy in policies:
            if match(policy):
                return policy
    return None


def plan_round(
    events,
    *,
    ports=None,
    policies=(),
    open_blocks=None,
    block_effect=None,
    admission_exempt=None,
    drift_announced=None,
    config_names=None,
    effect_unknown_announced=None,
    held_ports=None,
) -> EnforcePlan:
    """把一轮结算的 `unauthorized` / `mac_flap` 事件算成投递决策。

    `ports` —— `PortState` 列表或 `{(switch_id, port_ifindex): PortState}`，
    用来拿 `role` / `suspect_cascade` / `enforce_suppressed`。
    `policies` —— **已启用**的策略。`enabled=false` 的不要传进来（判定层只认传进来的）。
    `open_blocks` —— 该端口**未释放的成功阻断记录**，键 `(switch_id, port_ifindex)`，
    值可以是记录对象或 True（只关心「有没有」）。
    `block_effect` —— `{key: bool}`，**设备上是否仍看得到阻断效果**（§5.2 第 5 条）；
    缺项按「仍在阻断」处理，见 `_decide` 里的说明。
    `admission_exempt` —— 整台不做准入的 `switch_id` 集合。这些台上的口即使 `role=user` 也不投递。
    `block_effect` 的值可以是 `True` / `False` / `None`（2026-11-19 P3）：
    `None` = 读不到 PVID / 目标不可知，**跳过并写一次 `block_effect_unknown`**，
    不当 `False` 重投，也不当 `True` 永久不查。
    `drift_announced` —— 漂移**已经公告过**的 `(switch_id, port_ifindex)` 集合。
    §5.2 第 5 条要求漂移「下一轮允许再入队」，所以这一轮不再报 `block_drift`，而是重新入队。
    **不传就是每轮都报漂移、永不重投**——那是错的，调用方必须给。
    `config_names` —— `{switch_id: frozenset[该台配置原文的接口块名]}`，由**有 session 的调用方**
    从 `config_backups` 取（`services.latest_config_block_names`）。判定层不碰库，所以只能传进来。
    **缺项 = 这台不校验端口名**：宁可少拦一层（名字真错时下发会响亮失败、回显解析记
    `result=failed`），也不拿过期的备份去误拒一个本该阻断的端口。见 §5.1 端口名自检。
    `held_ports` —— 阶段 2（`isolate_watch`）本轮占用的 `(switch_id, port_ifindex)` 集合。
    这些端口已由隔离看护给出动作（恢复 / 升级 shutdown / 转人工），普通策略不再投递，
    记 `skipped_held_by_isolate_watch`——**两条路径同时动作会让同一端口一轮挨两次命令**。
    """
    ports = _port_index(ports)
    open_blocks = open_blocks or {}
    block_effect = block_effect or {}
    drift_announced = set(drift_announced or ())
    effect_unknown_announced = set(effect_unknown_announced or ())
    admission_exempt = set(admission_exempt or ())
    held_ports = set(held_ports or ())
    config_names = dict(config_names or {})
    flapped = {event["mac"] for event in events
               if event.get("event_type") == "mac_flap"}

    result = EnforcePlan()
    queued_per_switch: dict[int | None, int] = {}
    for event in events:
        if event.get("event_type") != "unauthorized":
            continue                      # mac_flap 本身不产生投递决策，只作护栏输入
        decision = _decide(
            event, ports=ports, policies=policies, open_blocks=open_blocks,
            block_effect=block_effect,
            flapped=flapped,
            admission_exempt=admission_exempt,
            drift_announced=drift_announced,
            config_names=config_names,
            held_ports=held_ports,
            effect_unknown_announced=effect_unknown_announced)
        if decision.enqueues:
            used = queued_per_switch.get(decision.switch_id, 0)
            if used >= MAX_BLOCKS_PER_SWITCH_PER_ROUND:
                # **超出上限只降级成告警，不丢事件**：`skipped_quota` 仍会写
                # `detection_events`（`decision_events` 不看 kind），运维看得到，
                # 只是这一轮不往设备上打。下一轮重新判定，不会永久丢失。
                decision = replace(
                    decision, kind=KIND_SKIP, reason="skipped_quota",
                    action_taken=None,
                    detail=(f"单台单轮上限 {MAX_BLOCKS_PER_SWITCH_PER_ROUND}，"
                            f"本轮已投递 {used} 个端口"))
            else:
                queued_per_switch[decision.switch_id] = used + 1
        result.decisions.append(decision)
    return result


def _port_index(ports):
    """归一成 `{(switch_id, port_ifindex): PortState}`。

    传 `PortState` 列表或已建好索引的字典都吃。**字典的键必须是二元组**——
    传 `switch_id -> {port_ifindex: PortState}` 的嵌套字典会被当成二元组键静默落空，
    那样每个端口都会因为「查不到」而被按 `unknown` 放过，**护栏会整体失效**。
    """
    if isinstance(ports, dict):
        index = {}
        for key, port in ports.items():
            if not (isinstance(key, tuple) and len(key) == 2):
                raise ValueError("ports 的键必须是 (switch_id, port_ifindex) 二元组")
            index[key] = port
        return index
    index = {}
    for port in ports or ():
        index[(port.switch_id, port.port_ifindex)] = port
    return index


def _decide(event, *, ports, policies, open_blocks, block_effect,
            flapped, admission_exempt,
            drift_announced=frozenset(),
            config_names=None,
            held_ports=frozenset(),
            effect_unknown_announced=frozenset()) -> Decision:
    mac = event["mac"]
    switch_id = event.get("switch_id")
    port_ifindex = event.get("port_ifindex")
    key = (switch_id, port_ifindex)
    port = ports.get(key)
    # 端口行缺失时 role **一律按 unknown**，不看事件里带的 role。
    # 库里没有这行 = 这个端口还没纳管，而护栏的作用就是「没确认的默认不给」。
    # 写成「查不到就沿用事件里的 role」的话，事件一旦由别的路径生成（或被调用方
    # 填成 user），整个端口表就会**凭空获得阻断资格**，而且不报错。
    role = (port.role or "unknown") if port is not None else "unknown"

    base = dict(mac=mac, switch_id=switch_id, port_ifindex=port_ifindex,
                port_name=event.get("port_name"), port_role=role)

    # ① 事件本身就带不了位置：全在 uplink 上，或同台交换机多口同时出现。
    #    **两者都不可阻断**，但原因要分开记——它们指向完全不同的现场问题。
    if switch_id is None or port_ifindex is None:
        return Decision(**base, kind=KIND_SKIP,
                        reason=event.get("reason") or "no_single_port")

    # ①b 阶段 2 已占用的端口：恢复 / 升级 / 转人工由隔离看护负责，普通策略让路。
    if key in held_ports:
        return Decision(**base, kind=KIND_SKIP, reason="held_by_isolate_watch",
                        detail="该端口由隔离看护处理（恢复 / 升级 / 人工），本轮不重复投递")

    if switch_id in admission_exempt:
        return Decision(**base, kind=KIND_SKIP, reason="skipped_protected",
                        detail="admission_exempt=1")

    # ② 白名单式护栏：**只有 role='user' 的端口才可能被阻断**。
    if role != BLOCKABLE_ROLE:
        return Decision(**base, kind=KIND_SKIP, reason="skipped_protected")

    # ②b 端口类型护栏：trunk / hybrid 不做自动阻断（2026-10-21 新增）。
    #     为什么放在策略之前：与角色护栏同理，**现场事实优先于策略配置**；
    #     一条 `global` 的 shutdown 策略不该把被误标成 `user` 的下联 trunk 关掉。
    if not is_access_port(port):
        return Decision(**base, kind=KIND_SKIP, reason="skipped_not_access",
                        detail=(f"link_type={getattr(port, 'link_type', None)!r} "
                                f"port_name={getattr(port, 'port_name', None)!r}"))

    # ②c 端口名自检（2026-10-21）：**下发用的名字必须进得了这台设备的接口视图**。
    #     判据是**设备自己配置原文里的块名**（`display current-configuration` 下那行
    #     `interface X`），不是「全名」——两台真机实测方向相反：
    #       · 2815（V200R021C10SPC600）：`interface GE0/0/18` → `Wrong parameter`，要全名；
    #       · 407 （V600R023C00SPC500）：`interface GigabitEthernet1/0/1` → `Wrong parameter`，要短名。
    #     **设备只认块名那一种写法**，把任一方「归一化成全名」都会把另一方改坏。
    #     名字匹配用 `name_keys` 长短互认：设备改名后备份过期时能放行（互认得了），
    #     人工填的无关名字才拦（互认不了）。
    #     **拿不到该台备份就不判**：名字真错时下发会响亮失败（回显解析记 `result=failed`），
    #     而误拒的代价是**本该阻断的口没被阻断**，方向上更糟。
    known = config_names.get(switch_id) if config_names else None
    port_name = event.get("port_name") or ""
    if known and port_name and not any(
            name_keys(port_name) & name_keys(block) for block in known):
        return Decision(**base, kind=KIND_SKIP, reason="skipped_port_name_mismatch",
                        detail=(f"port_name={port_name!r} 与本台 {len(known)} 个配置块名"
                                f"都不互认，`interface` 会报 Wrong parameter"))

    # ③ 端口级抑制
    if port is not None and port.suspect_cascade:
        return Decision(**base, kind=KIND_SKIP, reason="skipped_cascade",
                        detail="suspect_cascade=1")
    if port is not None and port.enforce_suppressed:
        return Decision(**base, kind=KIND_SKIP, reason="skipped_cascade",
                        detail="enforce_suppressed=1")

    # ④ 本轮抖动：**不允许阻断**。抖动时它到底在哪个端口都不确定，
    #    按某一个位置下发就是把不确定当确定。
    if mac in flapped:
        return Decision(**base, kind=KIND_SKIP, reason="skipped_flap")

    # ⑤ 策略选择。没有候选策略就是「没有规则」，动作即 alert（V7 §5.2 第 3 条）。
    policy = resolve_policy(policies, switch_id, port_ifindex)
    if policy is None:
        return Decision(**base, kind=KIND_ALERT, reason="no_policy")

    requested = policy.action or "alert"
    if requested == "alert":
        return Decision(**base, kind=KIND_ALERT, reason="action_alert",
                        policy_id=policy.id)

    # ⑥ 已有未释放成功记录。仍看到阻断效果就不重复下发；看不到则是漂移。
    #
    # `block_effect` **缺这一项时按「仍在阻断」处理**（`.get(key, True)`）：
    # 采集侧暂时读不到端口运行态就报漂移，会让每轮都发一条 block_drift 告警，
    # 而真有一次漂移时它已经被同样的告警覆盖了——**噪声把信号淹掉**。
    # 反过来（缺省当没阻断）会在每轮重复下发同一条命令，那个更糟：写设备。
    if key in open_blocks:
        effect = block_effect.get(key, True)
        if effect is None:
            # 读不到实时 PVID / 目标不可知：**不能当 False 重投，也不能当 True 永久不查**。
            # 同一份快照只公告一次，后续轮次仍跳过但不再写事件。
            record = open_blocks.get(key)
            snapshot_id = getattr(record, "snapshot_id", None)
            if key in effect_unknown_announced:
                return Decision(**base, kind=KIND_SKIP,
                                reason="block_effect_unknown",
                                policy_id=policy.id, requested_action=requested,
                                detail="")
            return Decision(**base, kind=KIND_SKIP,
                            reason="block_effect_unknown",
                            policy_id=policy.id, requested_action=requested,
                            detail=(f"snapshot_id={snapshot_id} "
                                    "读不到实时 PVID 或隔离目标不可知，本轮不重投"))
        if effect:
            return Decision(**base, kind=KIND_SKIP, reason="already_blocked",
                            policy_id=policy.id, requested_action=requested)
        # 漂移**首次发现**只公告，不重投：这一轮设备上到底是什么状态还没确认，
        # 立刻再下发等于把「不一致」当成「已恢复」。公告过之后才允许重投。
        if key not in drift_announced:
            return Decision(**base, kind=KIND_DRIFT, reason="block_drift",
                            policy_id=policy.id, requested_action=requested,
                            detail="运行态已回到启动配置，记录保持未释放")

    # ⑦ 动作白名单。`isolate_vlan` 于 2026-11-19 恢复（V7 §5.2），仍**不做任何静默降级**：
    #    没目标 VLAN → 跳过并留 `isolate_vlan_missing`；不是「温和动作换成断链路动作」，
    #    也不退回 `alert` 让策略静默失效。执行器的固件/预检不过记 `failed`。
    if requested not in BLOCK_ACTIONS:
        return Decision(**base, kind=KIND_SKIP, reason="action_disabled",
                        policy_id=policy.id, requested_action=requested,
                        detail=f"动作 {requested!r} 不在白名单（V7 §5.2），不下发任何命令")
    target = None
    if requested == "isolate_vlan":
        target = (policy.get("isolate_vlan_id") if isinstance(policy, dict)
                  else getattr(policy, "isolate_vlan_id", None))
        if isinstance(target, bool) or not isinstance(target, int) or not 1 <= target <= 4094:
            return Decision(**base, kind=KIND_SKIP, reason="isolate_vlan_missing",
                            policy_id=policy.id, requested_action=requested,
                            detail="isolate 策略没有有效的目标 VLAN（1–4094）")
    return Decision(**base, kind=KIND_ENQUEUE, reason="queued",
                    policy_id=policy.id, requested_action=requested,
                    action_taken=requested, target_vlan=target)