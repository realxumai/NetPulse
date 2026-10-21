"""阻断判定：**哪些端口可以投、投什么动作、为什么跳过**。不连设备、不写 `block_records`。

## 本模块的边界

V7 §5.6 第 3 条写明「**设备确认成功后才插入 `block_records`**」，而 §5.6 第 1 条要求
快照的字段来源是**设备侧的 `display current-configuration interface`**。
所以这里**只做到「投递决策」为止**：

    结算事件 -> 护栏 -> 策略选择 -> 固件降级 -> EnforcePlan

**不做的三件事，写在这里免得被当成漏做**：

1. **不写 `block_records`。** 没有设备确认就没有 `result`，而 §5.6 第 3 条
   明确「纯告警、`skipped_*` 和 `block_drift` 不写 `block_records`」。
   本模块把这两类分开返回，就是为了让调用方**没有**可以顺手插记录的入口。
2. **不写 `port_config_snapshots`。** 快照的字段真相在设备侧，用库里的
   `switch_ports` 副本冒充会把端口恢复到一个**过期但看起来合法**的配置上——
   那比不快照更糟：不快照是「解除不了」，冒充是「解除成另一个错配置」。
   下发前读设备再写快照是执行器的职责。
3. **不发任何命令。** `shutdown` / `isolate_vlan` 的下发与回显解析见 §5.6 第 2 条；
   判定层只产出 `enqueue`，真正的连接、下发与落库在 `enforce_service`（§5.6.1），
   且默认 `ENFORCE_MODE=off`——**判定与执行是两个开关**，不要在这里合并。

## 判定顺序**不可调换**

护栏在最前面，且是**白名单式**（V5-P0-4 引入）：只有 `role='user'` 的端口才可能被阻断。
`uplink`/`downlink`/`trusted`/`phone`/`ap`/`unknown`/`management` 一律永不阻断，`unknown`（含新纳管端口）
降级为 `alert`。整台标记 `admission_exempt` 的交换机，端口角色即使是 `user` 也不投递。

**为什么护栏必须第一**：它是「允许什么」的清单，不是「禁止什么」的清单。
先查策略再查角色的话，一个 `isolate_vlan` 的 global 策略会在角色检查之前
就把 `uplink` 端口排进队列——而策略是配置，角色是现场事实，现场事实优先。

## 逐条对应 V7 §5.2

| 顺序 | 判定 | 出口 |
|---|---|---|
| 1 | 端口角色不是 `user`，或整台交换机 `admission_exempt` | `skipped_protected` |
| 2 | `suspect_cascade` | `skipped_cascade` |
| 3 | `enforce_suppressed`（人工设的，§5.7） | `skipped_cascade` |
| 4 | 本轮该 MAC 有 `mac_flap` | `skipped_flap` |
| 5 | 策略选择 `port` > `switch` > `global`；无候选 | `alert` |
| 6 | 动作是 `alert` | `alert` |
| 7 | 已有未释放成功记录且仍看到阻断效果 | `already_blocked` |
| 8 | 已有未释放成功记录、运行态已回启动配置、**本轮是首次发现** | `block_drift` |
| 8b | 同 8，但漂移**已公告过**（`drift_announced`） | 重新入队（§5.2 第 5 条「下一轮允许再入队」） |
| 9 | `isolate_vlan` 且固件未实测 | 降级 `shutdown` + `firmware_not_confirmed` |
"""

from __future__ import annotations

from dataclasses import dataclass, field

from netpulse.checks import FIRMWARE_NOT_CONFIRMED, ISOLATE_VLAN_CONFIRMED_FIRMWARES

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


def resolve_policy(policies, switch_id: int | None, port_ifindex: int | None):
    """策略选择：`port` > `switch` > `global`。**无候选就是没有策略。**

    `policies` 是已启用的策略（`enabled == true`）。**同一个范围只应有一条启用策略**
    （`block_policies.scope_key` 唯一约束保证），所以这里按优先级取第一条即可；
    真出现同一范围两条时**后者胜**并由 DB 约束挡住，不在这里再判一次。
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


def firmware_supports_isolate(firmware_version: str | None, *,
                              confirmed=None) -> bool:
    """固件是否**已实测**支持与 `isolate_vlan` 对应的命令。

    - **认不出、为空、或不在清单里，一律按「不支持」处理**（V7 §5.6 第 2 条）。
    - 判定**按固件串精确匹配**，不做前缀/通配：同型号不同固件行为可能不同，
      而通配会把一份实测结论扩到没测过的固件上——那正是这条保守口径要防的事。
    - `confirmed` 是给判据用的注入口。**清单当前是空集，没有它就没法验「精确匹配」**；
      而唯一能造出非空清单的办法就是往这个参数里塞集合。
      （早先的判据去改 `checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES`，可本模块是
      `from ... import`，名字在导入时就绑定了——**改常量根本没作用，判据是空的**。）
    """
    if not firmware_version:
        return False
    listed = ISOLATE_VLAN_CONFIRMED_FIRMWARES if confirmed is None else confirmed
    return firmware_version in listed


def plan_round(
    events,
    *,
    ports=None,
    policies=(),
    open_blocks=None,
    firmware_by_switch=None,
    block_effect=None,
    confirmed_firmwares=None,
    admission_exempt=None,
    drift_announced=None,
) -> EnforcePlan:
    """把一轮结算的 `unauthorized` / `mac_flap` 事件算成投递决策。

    `ports` —— `PortState` 列表或 `{(switch_id, port_ifindex): PortState}`，
    用来拿 `role` / `suspect_cascade` / `enforce_suppressed`。
    `policies` —— **已启用**的策略。`enabled=false` 的不要传进来（判定层只认传进来的）。
    `open_blocks` —— 该端口**未释放的成功阻断记录**，键 `(switch_id, port_ifindex)`，
    值可以是记录对象或 True（只关心「有没有」）。
    `block_effect` —— `{key: bool}`，**设备上是否仍看得到阻断效果**（§5.2 第 5 条）；
    缺项按「仍在阻断」处理，见 `_decide` 里的说明。
    `firmware_by_switch` —— `{switch_id: firmware_version | None}`。
    `confirmed_firmwares` —— 覆盖 `checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES`，
    **只给判据用**：清单当前是空集，没有注入口就验不了「精确匹配」。
    `admission_exempt` —— 整台不做准入的 `switch_id` 集合。这些台上的口即使 `role=user` 也不投递。
    `drift_announced` —— 漂移**已经公告过**的 `(switch_id, port_ifindex)` 集合。
    §5.2 第 5 条要求漂移「下一轮允许再入队」，所以这一轮不再报 `block_drift`，而是重新入队。
    **不传就是每轮都报漂移、永不重投**——那是错的，调用方必须给。
    """
    ports = _port_index(ports)
    open_blocks = open_blocks or {}
    block_effect = block_effect or {}
    drift_announced = set(drift_announced or ())
    firmware_by_switch = firmware_by_switch or {}
    admission_exempt = set(admission_exempt or ())
    flapped = {event["mac"] for event in events
               if event.get("event_type") == "mac_flap"}

    result = EnforcePlan()
    for event in events:
        if event.get("event_type") != "unauthorized":
            continue                      # mac_flap 本身不产生投递决策，只作护栏输入
        result.decisions.append(
            _decide(event, ports=ports, policies=policies, open_blocks=open_blocks,
                    block_effect=block_effect, firmware_by_switch=firmware_by_switch,
                    confirmed_firmwares=confirmed_firmwares, flapped=flapped,
                    admission_exempt=admission_exempt,
                    drift_announced=drift_announced))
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
            firmware_by_switch, confirmed_firmwares, flapped, admission_exempt,
            drift_announced=frozenset()) -> Decision:
    mac = event["mac"]
    switch_id = event.get("switch_id")
    port_ifindex = event.get("port_ifindex")
    role = event.get("port_role") or "unknown"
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

    if switch_id in admission_exempt:
        return Decision(**base, kind=KIND_SKIP, reason="skipped_protected",
                        detail="admission_exempt=1")

    # ② 白名单式护栏：**只有 role='user' 的端口才可能被阻断**。
    if role != BLOCKABLE_ROLE:
        return Decision(**base, kind=KIND_SKIP, reason="skipped_protected")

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
        if block_effect.get(key, True):
            return Decision(**base, kind=KIND_SKIP, reason="already_blocked",
                            policy_id=policy.id, requested_action=requested)
        # 漂移**首次发现**只公告，不重投：这一轮设备上到底是什么状态还没确认，
        # 立刻再下发等于把「不一致」当成「已恢复」。公告过之后才允许重投。
        if key not in drift_announced:
            return Decision(**base, kind=KIND_DRIFT, reason="block_drift",
                            policy_id=policy.id, requested_action=requested,
                            detail="运行态已回到启动配置，记录保持未释放")

    # ⑦ 固件能力判定**排在预检之前**（V7 §5.6 第 2 条）：动作都不可用时先降级。
    if requested == "isolate_vlan":
        firmware = firmware_by_switch.get(switch_id)
        if not firmware_supports_isolate(firmware, confirmed=confirmed_firmwares):
            # **禁止静默替换**：requested 与 action_taken 分开存，
            # detail 里写明降级理由，运维才知道执行的是断链路而不是隔离。
            return Decision(**base, kind=KIND_ENQUEUE, reason=FIRMWARE_NOT_CONFIRMED,
                            policy_id=policy.id, requested_action=requested,
                            action_taken="shutdown",
                            detail=f"requested=isolate_vlan executed=shutdown "
                                   f"reason={FIRMWARE_NOT_CONFIRMED} "
                                   f"firmware={firmware!r}")
    return Decision(**base, kind=KIND_ENQUEUE, reason="queued",
                    policy_id=policy.id, requested_action=requested,
                    action_taken=requested)