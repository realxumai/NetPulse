"""trap 的批量抑制与自激防护——**判据全在这里，全是纯函数**。

## 四条抑制从 2026-11-19 P4 起真正生效

`TRAP_TRIGGERED_PROBE=1` 时，accepted 的链路事件会写一条按台探测请求
（只加速发现，不改 due、不直接结算）。四条抑制的前三条在 listener 侧生效，
第四条（队列上限）按探测 ZSET 深度判：

| 抑制 | 作用对象 |
|---|---|
| ① 按端口 10s 去抖 | 合并一次状态变化引发的连发（链路类） |
| ② 距最近一次 MAC 采集 <60s 丢弃 | 刚采过就不重采；**未释放隔离口豁免**（见 `isolate_port`） |
| ③ `role='uplink'` 丢弃 | 上联口抖动不触发按台探测 |
| ④ 采集队列有界 | `ZCARD(netpulse:collect:trap_probe) >= W` 时丢弃新请求 |

**开关关着时仍只记录与计数**，`queue_depth` 固定 0、不检查上限。
**隔离口豁免只跳过第 ② 条**：自激、上联、去抖、队列满照旧——理由写在 `decide` 的
`isolate_port` 参数说明里。

## 判定顺序（有语义，不是随便排的）

`ignored_type` → `accepted`(故障类，自己的去重窗口) → `self_loop_dropped`
→ `suppressed_uplink` → `suppressed_recent_collect` → `suppressed_debounce`
→ `suppressed_queue_full` → `accepted`(链路类)

**故障类（`entity_fault` / `entity_resume`）故意排在自激防护之前**：自激那条的初衷是
「别让自己下的命令触发重新采集」，而故障事件**不驱动采集**；反过来，把「我们操作
期间设备真发的硬件告警」当自激丢掉，是拿规则盖住事实（§30.24）。

**自激判定必须排在去抖之前**：我们自己 `shutdown` 端口产生的 linkDown 会占掉
`(source_ip, ifindex)` 那个去抖槽，把紧接着的真实事件挡成 `suppressed_debounce`——
两条都丢，而日志上看起来「去抖正常工作」。先按来源归因，再谈合并。

## 自激环的判据只能取 Redis 那一层

listener 是第三个进程，**看不见采集/下发进程里的 `MemoryHostLock`**。
所以 `locked_switch_ids()` 只读 Redis 的 `netpulse:hostlock:*` 键
（前缀见 `host_lock.LOCK_KEY_PREFIX`，**不是**文档里写的 `netpulse:lock:host:*`）。
拿不到 Redis 时按拍板：**照接收、照计数，并标 `self_loop_guard=degraded`**——
本期重复的代价只是近期列表多几条，漏掉的代价是事件永久丢。
**将来接采集那一轮必须改成 fail-close**（拿不到锁名单就不许触发采集），
这句跟着 `SelfLoopGuard.degraded` 走，别只留在文档里。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)

#: 本期白名单。**按 OID，不按「厂商私有/标准」判。**
#:
#: 11-06 实测 9 条 trap 里只有 4 条是这两个（其余 2 条 MSTP 端口状态、
#: 3 条 VTY 登录/登出）。登录事件若进近期列表，500 条环形列表会被刷满，
#: 「近期事件」就成了「谁登过交换机」。
LINK_DOWN = "1.3.6.1.6.3.1.1.5.3"
LINK_UP = "1.3.6.1.6.3.1.1.5.4"

#: 设备侧**实体故障**通知（2026-11-10 真机取证，V7 §30.24）。
#:
#: 来历：这一条以前落在 `ignored_type` 里，谁也不知道被丢的是什么。加了「按 OID
#: 记明细」之后，用设备自己的 `display trapbuffer` 对照，才发现
#: `1.3.6.1.4.1.2011.5.25.129.2.1.9` 在 241.21 上从 08:08 起**每 10 分钟**
#: 发一条 `SRM/3/RXPOWER_EXCEEDMINOR`「Optical module exception, RX power too low」
#: （`EntPhysicalName=GigabitEthernet0/0/2`，当前 -25.04dBm，阈值 -19.01dBm）——
#: 一条真实的硬件劣化告警，被当成「非链路事件」整条丢了。
#:
#: **同一个 OID 承载多种告警**（光功率、温度、电源…）。MIB 里它是通用的
#: `hwEntityInvalid`（`HUAWEI-BASE-TRAP-MIB` 的 `hwEntityTrap 9`），具体是什么由
#: varbind 的 `hwBaseTrapProbableCause` / `hwBaseTrapReasonDescr` 决定。
#: ⇒ **不许拿 OID 当告警名**，事件上必须带设备原文原因（`reason` 列）。
HW_ENTITY_INVALID = "1.3.6.1.4.1.2011.5.25.129.2.1.9"
#: 成对的那条「实体恢复」（MIB: `hwEntityTrap 10` = `hwEntityResume`）。
#: **只有 MIB 定义，现场尚未观测到**——241.21 的 15 次 RX 告警没有一次 resume 回声。
#: 仍然先收下：不收的话「故障永不恢复」，界面上会一直挂着一条其实已经好了的告警。
#: 首次真机观测到就把它从「仅 MIB」升级为「已实测」（记在该固件的 notes 里）。
HW_ENTITY_RESUME = "1.3.6.1.4.1.2011.5.25.129.2.1.10"

WHITELIST = {
    LINK_DOWN: "link_down",
    LINK_UP: "link_up",
    HW_ENTITY_INVALID: "entity_fault",
    HW_ENTITY_RESUME: "entity_resume",
}

#: 故障类事件。**不驱动采集**，所以不进 `debounce_key` 那套（那套按 ifIndex，
#: 而故障事件里的 `entPhysicalName` 未必能换成 ifIndex），走自己的去重窗口。
FAULT_TYPES = ("entity_fault", "entity_resume")

#: 故障去重窗口。设备对同一条告警是**每 10 分钟重发一次**（2026-11-10 实测：
#: 08:08 / 08:17 / 08:28 / … / 10:27 共 15 条同因告警）。30 分钟 = 每实体每小时
#: 最多 2 行：既不丢「一直没恢复」这件事，也不把事件表刷成告警流水。
FAULT_DEDUPE_SEC = 1800

ACCEPTED = "accepted"
IGNORED_TYPE = "ignored_type"
SELF_LOOP = "self_loop_dropped"
SUPPRESSED_UPLINK = "suppressed_uplink"
SUPPRESSED_RECENT_COLLECT = "suppressed_recent_collect"
SUPPRESSED_DEBOUNCE = "suppressed_debounce"
SUPPRESSED_QUEUE_FULL = "suppressed_queue_full"
#: 归一失败。**不是抑制**：它是「收到了但读不懂」，必须与「设备没发」分开（§3.2 的对账）。
#:
#: 为什么拆三桶而不是一个 `undecoded`：三者的处置完全不同——
#: 缺 `snmpTrapOID.0` 是设备发了非标准通知；`ifindex_mismatch` 是**我们取错了位置**
#: （照 `ifIndex.1` 实现的形状）；`misconfigured_mibs` 是接收端 MIB 没装好。
#: 合成一个桶，第四轮误判那种「读不懂被当成没发」就又会发生。
UNDECODED = "undecoded"
IFINDEX_MISMATCH = "ifindex_mismatch"
MISCONFIGURED_MIBS = "misconfigured_mibs"
#: 设备侧抑制：**未实现，不许编命令**（V7 §21.6.6 明写「待实测确认影响范围」）。
DEVICE_SIDE_SUPPRESSION = "not_implemented"

#: 去抖窗口。一次插拔实测 `linkDown` → `linkUp` 相隔 **24~44 秒**，
#: 而 `linkUp` → `hwMstpiPortStateForwarding` 只隔 **263 毫秒**。
#: 10 秒的作用是合并「同一次状态变化引发的连发」，**不是**合并一次完整插拔
#: （那要 60 秒以上，会把两次真实插拔并成一条）。
DEBOUNCE_SEC = 10
#: 「刚采过」的窗口：该台 MAC 采集结束不到 60 秒就不再为一件事重采。
RECENT_COLLECT_SEC = 60


def classify_trap(trap_oid: str) -> str | None:
    """白名单判定。返回 `link_down` / `link_up` / `entity_fault` / `entity_resume`，
    其余 `None`。

    这是**第 0 条**，先于一切抑制：不在白名单里的事件不该占去抖槽，
    也不该被算成「被抑制」——它们压根不是本期的事。

    「本期的事」现在是两类：**链路状态**（驱动采集）与**设备实体故障**（只记录、
    不驱动采集，§30.24）。后者以前被当成「非链路事件」整条丢弃，代价是一条真实的
    光模块劣化告警在系统里毫无痕迹。
    """
    return WHITELIST.get((trap_oid or "").strip())


def debounce_key(source_ip: str, ifindex: int) -> str:
    """去抖键：**`(source_ip, ifindex)`**，不是 `(type, ifindex)`。

    按 `(type, ifindex)` 会让「一次插拔三条记录」（linkDown/linkUp/MSTP 各一条）；
    按 `(source_ip, ifindex)` 则把同一次 up 合并成一条。实测后两条相距 263ms，
    而 linkDown→linkUp 相隔 24~44 秒，所以 10 秒窗口内合并的是「同一次变化」。
    """
    return f"{source_ip}|{int(ifindex)}"


def held_by_us(source_ip: str, locked_switch_ids, ip_by_switch) -> bool:
    """这条通知是不是**我们自己**刚刚的动作产生的。

    判据：源 IP 对应的那台设备，此刻正持有 per-host 锁（采集或下发正在进行）。

    **为什么必须留给消息自带字段之外的第二条路**：`ifAdminStatus=2`（shutdown）
    能认出「配置性 down」，但**锁释放后设备迟到的那条**（`shutdown` 到通知发出
    可能隔几秒）就归不了因。所以两条判据都要：字段认「是不是 shutdown 形态」，
    锁认「是不是我们干的」。

    纯函数：`locked_switch_ids` 是已取到的集合，`ip_by_switch` 是 id→ip 映射。
    取集合的动作在 `locked_switch_ids()`，这样本函数可以离线测。
    """
    if not source_ip:
        return False
    for switch_id in locked_switch_ids:
        if ip_by_switch.get(switch_id) == source_ip:
            return True
    return False


def locked_switch_ids(client) -> tuple[set[int], bool]:
    """从 Redis 读「此刻被锁住」的 switch_id 集合。返回 `(ids, degraded)`。

    `degraded=True` 表示**拿不到**（Redis 不可用或键前缀变了），调用方必须
    把它下发出去——`self_loop_guard=degraded` 与 `self_loop_guard=ok` 在
    观测上是两件事，混成一件会让「防护没生效」看起来和「一切正常」一样。

    **只读 Redis 那一层**：listener 看不见别的进程里的 `MemoryHostLock`，
    所以 `NETPULSE_HOST_LOCK=memory` 时这里必然为空——那不是 bug，
    是「单进程模式下没有跨进程锁可读」，**此时按 degraded 记**，别记成 ok。
    """
    if client is None:
        return set(), True
    try:
        from netpulse.host_lock import LOCK_KEY_PREFIX

        ids: set[int] = set()
        for key in client.scan_iter(match=f"{LOCK_KEY_PREFIX}:*", count=200):
            name = key.decode() if isinstance(key, bytes) else str(key)
            tail = name.rsplit(":", 1)[-1]
            try:
                ids.add(int(tail))
            except ValueError:
                # 前缀下混进别的键：跳过但**不静默整体降级**——后面还会拿到别的。
                continue
        return ids, False
    except Exception as exc:  # noqa: BLE001 —— 读不到不等于要中断接收
        log.warning("读取 per-host 锁名单失败，自激防护降级：%s", exc)
        return set(), True


@dataclass(frozen=True)
class Decision:
    """一条 trap 的处置结论。`reason` 就是计数键，**逐项可数、可对账**。"""

    accepted: bool
    reason: str
    detail: str = ""

    @property
    def counted_as(self) -> str:
        return self.reason


def decide(
    *,
    trap_oid: str,
    source_ip: str,
    ifindex: int | None,
    now: float,
    last_seen_at: float | None = None,
    last_collect_at: float | None = None,
    port_role: str | None = None,
    locked_switch_ids=(),
    ip_by_switch=None,
    queue_depth: int = 0,
    queue_limit: int | None = None,
    fault_seen_at: float | None = None,
    isolate_port: bool = False,
) -> Decision:
    """**唯一的一条判定函数**：给状态，回答「收下还是按什么理由丢掉」。

    所有状态都由调用方传入（`now` 也是），所以本函数没有时钟、没有 IO、
    没有 Redis——单测可以精确构造每一种形状，包括「同一秒两条」。

    `fault_seen_at` 是「同一台设备、同一个实体、同一条告警上一次落库」的时刻
    （进程内记忆，键由调用方算）。**只有故障类用它**，链路类仍走 `last_seen_at`。

    `isolate_port`：该口处于**未释放隔离态**（Redis `netpulse:isolate:ports`）。
    只豁免「距上次 MAC 采集 <60 秒」这一条——隔离口的全部意义就是「链路还在、
    插拔还要看得见」，刚隔离完紧接着的插拔不能被当成「刚采过」吞掉。
    自激、上联、10 秒去抖、队列上限**一条都不能豁免**。
    """
    trap_type = classify_trap(trap_oid)
    if trap_type is None:
        return Decision(False, IGNORED_TYPE, trap_oid or "缺少 snmpTrapOID.0")

    if trap_type in FAULT_TYPES:
        # 故障类：先看「同一条告警是不是刚记过」。**不套用链路那三条抑制**
        # （自激/上联口/刚采过）——它们全都假设「这条事件会触发重新采集」，
        # 而故障事件不触发；套上去只会让真实的硬件告警因为「刚采过 MAC」被丢掉。
        if fault_seen_at is not None and now - fault_seen_at < FAULT_DEDUPE_SEC:
            return Decision(False, SUPPRESSED_DEBOUNCE,
                            f"同类告警 {now - fault_seen_at:.0f}s 内已落过一行")
        return Decision(True, ACCEPTED, trap_type)

    if locked_switch_ids and held_by_us(source_ip, locked_switch_ids, ip_by_switch or {}):
        # 先归因再合并：自己的动作不占去抖槽。
        return Decision(False, SELF_LOOP, f"{source_ip} 正被本进程组的锁持有")

    if (port_role or "").strip().lower() == "uplink":
        # 上联口抖动会成片产生，且它下面挂着别人的设备——本期虽然不驱动采集，
        # 这条一旦接采集就是「一次上联抖动 = 几十台重采」的入口。
        return Decision(False, SUPPRESSED_UPLINK)

    if (not isolate_port and last_collect_at is not None
            and now - last_collect_at < RECENT_COLLECT_SEC):
        # **丢弃，不推迟**：推迟会把「刚采过」变成「再采一次」，
        # 与「不推迟周期轮询」的纪律相反。隔离口例外见 `isolate_port`。
        return Decision(False, SUPPRESSED_RECENT_COLLECT,
                        f"距上次采集 {now - last_collect_at:.1f}s")

    if last_seen_at is not None and now - last_seen_at < DEBOUNCE_SEC:
        return Decision(False, SUPPRESSED_DEBOUNCE,
                        f"同端口 {now - last_seen_at:.1f}s 内已有事件")

    if queue_limit is not None and queue_depth >= queue_limit:
        # 有界队列宁可丢最新的一条，也不许无界增长：
        # 「事件多到处理不过来」的正确形状是**计数上升**，不是内存上涨。
        return Decision(False, SUPPRESSED_QUEUE_FULL,
                        f"{queue_depth}/{queue_limit}")

    return Decision(True, ACCEPTED, trap_type)
