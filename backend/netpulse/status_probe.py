"""每轮可达性门控 + 负载读取（V7 §10.1、§15.11、§二十六）。

## 门控为什么取代了跨轮熔断

旧做法「连续 5 次失败 → 熔断 + 指数退避」会让**按班次开关机的设备**在关机 16 小时后
仍被跳过，恢复后第一轮采不到；而且被跳过的轮次不进可用性分母，8 小时在线的台会
显示成 90% 以上（事实是 33.3%）。现在的做法是**每轮从零开始**：

    取 per-host 锁 → ping（1 秒）→ SNMP GET sysUpTime.0（4 秒 × 重试 1 次）
    → 都通过才走完整采集；都不通就记终态、**不 walk**

恢复上界是一轮 `P`。**这台设备上一轮是什么状态，与本轮无关。**

## 状态只有一个来源：本轮观测到的事实

| 观测 | `state` | 文案（界面） |
|---|---|---|
| SNMP GET 通 | `online` | 在线 |
| ICMP 通、SNMP 不通 | `snmp_down` | **SNMP 不可达** |
| 两者都不通 | `unreachable` | **网络不可达** |

**ICMP 只许降级**：它只能在 SNMP 已经不通时把「关机」与「监控断了」分开，
不能单独判一台设备可用。开关关闭或自检失败时，`icmp_ok` 是 `None` 而不是
`False`——「没试」与「试了不通」不能混（`None` 会让文案加后缀
「（ICMP 未启用，无法区分关机与断网）」）。
"""

from __future__ import annotations

import asyncio
import inspect
import os
from dataclasses import dataclass

from netpulse import icmp_probe
from netpulse.checks import HW_ENTITY_LOAD_TREES, SYS_UPTIME

# SNMP GET sysUpTime 的参数，V7 §10.1 写死：超时 4 秒、重试 1 次。
GATE_SNMP_TIMEOUT = 4.0
GATE_SNMP_RETRIES = 1

STATE_ONLINE = "online"
STATE_SNMP_DOWN = "snmp_down"
STATE_UNREACHABLE = "unreachable"
STATE_UNCONFIGURED = "unconfigured"

STATES = frozenset({STATE_ONLINE, STATE_SNMP_DOWN, STATE_UNREACHABLE, STATE_UNCONFIGURED})

# 终态名。**与 barrier 的 TERMINALS 对齐**：两种不可达都记 `unreachable`，
# 具体是哪一种放在 `GateResult.reason` 里（`unreachable_snmp` / `unreachable`）。
TERMINAL_UNREACHABLE = "unreachable"


@dataclass(frozen=True)
class GateResult:
    state: str
    icmp_ok: bool | None
    icmp_rtt_ms: int | None
    snmp_ok: bool
    uptime_seconds: int | None
    #: 写进 `switch_status.last_error`。**通的时候是 None**，不是空串。
    last_error: str | None = None
    #: 轮次终态要用的原因：`unreachable_snmp` / `unreachable`。
    reason: str | None = None

    @property
    def passed(self) -> bool:
        return self.snmp_ok


def _ticks_to_seconds(text: str | None) -> int | None:
    """`sysUpTime` 是 TimeTicks（百分之一秒）。认不出就留 None，不写 0。

    **不写 0 的理由**：`uptime=0` 会被读成「刚重启」，而「没读到」是另一回事。
    """
    if text is None:
        return None
    try:
        ticks = int(float(str(text).strip()))
    except (TypeError, ValueError):
        return None
    if ticks < 0:
        return None
    return ticks // 100


def _settle(value):
    """取数函数在**生产**里是协程（`_get_scalars` / `walk_column`），单测里是普通函数。

    **本模块的两个入口都是同步函数，且必须从工作线程调用**（采集 worker / 线程池）。
    在事件循环里直接调用会抛 `RuntimeError: asyncio.run() cannot be called from
    a running event loop`——那是明确的报错，比挂住好。
    """
    if inspect.isawaitable(value):
        return asyncio.run(value)
    return value


def gate(credentials: dict, *, icmp: icmp_probe.Channel | None = None,
         get_fn=None) -> GateResult:
    """一次门控。**两个通道的结果都要拿到**——ICMP 不通不能跳过错 SNMP
    （现场有禁 ICMP 的交换机；跳过会把一整类健康设备画成不可达）。

    `get_fn` 是测试注入口，默认 `mac_probe._get_scalars`（本仓库唯一的单发 GET 实现）。
    """
    ip = (credentials or {}).get("ip_address")
    if not ip:
        raise ValueError("gate 需要 ip_address")

    if get_fn is None:
        from netpulse.mac_probe import _get_scalars as get_fn

    channel = icmp if icmp is not None else icmp_probe.Channel(False, "icmp_not_checked")
    icmp_result = channel.ping(ip)
    icmp_ok: bool | None
    if channel.enabled:
        icmp_ok = icmp_result.ok
    else:
        # 通道没开：**没试过**，不是失败。写 False 会让界面把「关机」和
        # 「我们没开 ICMP」混成一件事。
        icmp_ok = None

    values = _settle(get_fn(credentials, [SYS_UPTIME], timeout=GATE_SNMP_TIMEOUT,
                            retries=GATE_SNMP_RETRIES))
    uptime = _ticks_to_seconds(values.get(SYS_UPTIME))
    snmp_ok = SYS_UPTIME in values

    if snmp_ok:
        return GateResult(STATE_ONLINE, icmp_ok, icmp_result.rtt_ms, True, uptime,
                          None, None)
    if icmp_ok:
        return GateResult(STATE_SNMP_DOWN, True, icmp_result.rtt_ms, False, None,
                          "snmp_get_failed: sysUpTime.0 无响应", "unreachable_snmp")
    if icmp_ok is None:
        return GateResult(STATE_UNREACHABLE, None, None, False, None,
                          "snmp_get_failed: sysUpTime.0 无响应（ICMP 未启用）",
                          TERMINAL_UNREACHABLE)
    # 两个通道都失败时**两条原因都要写**：只留 `icmp_failed: exit=N`，
    # 事后归因会以为「只是 ICMP 被禁/丢包」，而「SNMP 侧同样无响应」这个事实
    # 被丢掉了——2026-10-30 分诊 13 台 `unreachable` 时只能靠事后补查 uptime
    # 才分辨出「设备真关机」，就是少了这半句。
    return GateResult(STATE_UNREACHABLE, False, None, False, None,
                      f"icmp_failed: {icmp_result.error}; "
                      "snmp_get_failed: sysUpTime.0 无响应",
                      TERMINAL_UNREACHABLE)


def unconfigured(why: str) -> GateResult:
    """没有可用 SNMP 凭证。**这是配置错误，不是设备故障**（§26.3）。

    它由轮次编排写，不进分母、不产生历史样本。
    """
    return GateResult(STATE_UNCONFIGURED, None, None, False, None, why, None)


def snmp_credential_gap(switch) -> str | None:
    """按**采集真正会用的那份解析快照**判「有没有可用 SNMP 凭证」。

    为什么查快照而不查档案表：采集解密的是 `switches.*_encrypted`，档案与设备不同步时
    （改档案不自动改设备，§7.6）档案齐全也不能让这一台采到东西。这里判的就是
    实际能不能拼出一份凭证。

    返回 `None` 表示齐了，否则返回缺哪一项（英文短语，写进 `last_error`）。
    **不判断密文能不能解开**——解密失败要等到真正取数那一刻，那时算故障，
    不算「未配置」。
    """
    version = (getattr(switch, "snmp_version", None) or "v2c").strip().lower()
    if version == "v3":
        if not getattr(switch, "snmp_v3_user", None):
            return "snmp_v3_user 为空"
        if not getattr(switch, "snmp_auth_protocol", None):
            return "snmp_auth_protocol 为空"
        if not getattr(switch, "snmp_auth_key_encrypted", None):
            return "snmp_auth_key_encrypted 为空"
        if getattr(switch, "snmp_priv_protocol", None) and not getattr(
                switch, "snmp_priv_key_encrypted", None):
            return "snmp_priv_key_encrypted 为空"
        return None
    if not getattr(switch, "snmp_community_encrypted", None):
        return "snmp_community_encrypted 为空"
    return None


def load_poll_enabled() -> bool:
    """CPU / 内存采集开关，**默认开**（2026-10-29 人工拍板，V7 §26.8）。

    默认值从 0 改成 1 的前提是 §15.11.1 的三关都过了：补 `HUAWEI-ENTITY-EXTENT-MIB`
    原文 → `resolve_oids.py` 核两个叶 → 三台两种固件与 `display cpu-usage` 对拍。
    **要关就显式设 `LOAD_POLL_ENABLED=0`**（离线单测与批量写库的夹具必须关，
    见 `tests/test_dm.py::DmFixture.setUp` 的理由）。

    开着不等于每轮读：节奏由 `LOAD_POLL_EVERY` 决定（默认 10 轮，§26.6）。
    """
    return os.environ.get("LOAD_POLL_ENABLED", "1") == "1"


#: 负载读一次的间隔（单位：**轮**）。默认 10 轮 = `P=90` 时约 15 分钟。
#:
#: 为什么不是每轮：`read_load()` 要对**两列各做一次 bulk walk**，而实体表的行数
#: 按端口规模走（2026-10-29 实测 S5735S 83 行、S12700E 132 行）。W2-1 刚把旁路列
#: 按档位降频、整轮从 176.7 秒压到 60.7~69.7 秒（§4.3.9），再把两列每轮的读加回
#: 77 台就是往回去走。CPU / 内存是慢变量，15 分钟一次足够画出日趋势。
#:
#: **这个数字是待拍板项**（V7 §26.6）：改成 1 就是「每轮都读、5 分钟曲线连续」，
#: 代价要重测一次 `T_round`；用 `LOAD_POLL_EVERY` 覆盖，不必改代码。
LOAD_EVERY_ROUNDS_DEFAULT = 10


def load_every_rounds() -> int:
    """负载读间隔（轮）。非法值回落到默认，**不抛**——采集轮不能因为一个环境变量写错就崩。"""
    raw = os.environ.get("LOAD_POLL_EVERY", "")
    try:
        every = int(raw) if raw else LOAD_EVERY_ROUNDS_DEFAULT
    except ValueError:
        every = LOAD_EVERY_ROUNDS_DEFAULT
    return max(1, every)


def load_rounds_due(round_no: int | None, switch_id: int) -> bool:
    """这一轮这台要不要读负载。

    判据与旁路列档位**同一个式子**（`round_no % N == switch_id % N`，§4.3.9）：
    每轮只有约 `总台数 / N` 台要读，逐台错开，不会出现「所有设备同时到点」那一轮。
    `round_no` 拿不到（None）时**不读**——宁可不采，也不要因为取号失败就每轮都读。
    """
    every = load_every_rounds()
    if round_no is None:
        return False
    return every <= 1 or int(round_no) % every == int(switch_id) % every


def _pct(text: str | None) -> int | None:
    """`Integer32 (0..100)`。**0 与 `None` 是两件事**：0 是「闲着」，None 是「没采到」。

    但 `hwEntityCpuUsage` 回 0 本身可疑（§15.11.1 要求能解释），所以 0 只能来自
    设备明确回了 0，不能由解析失败兜底而来——这里解析失败一律返回 None。
    """
    if text is None:
        return None
    try:
        value = int(float(str(text).strip()))
    except (TypeError, ValueError):
        return None
    if value < 0 or value > 100:
        return None
    return value


def pick_entity_row(cpu_rows: dict[int, int | None], mem_rows: dict[int, int | None],
                    *, preferred: int | None = None) -> int | None:
    """选择哪一行作为「整机 CPU / 内存」。

    `hwEntityStateEntry` 的索引是 `entPhysicalIndex`，一张表里同时有 chassis、
    MPU、LPU、电源、风扇、端口等行（2026-10-29 实测：S5735S 83 行、S12700E 132 行），
    而**只有真正带 CPU 的行有读数**。MIB 原文写的是 "the CPU usage of an entity"，
    电源/风扇/端口这些实体没有 CPU，回的值是 **0**。

    所以「0」在这里的含义是**这一行不适用**，不是「负载很低」。据此定三条：

    1. 候选 = CPU 与内存**都有值且不全是 0** 的行；
    2. `preferred`（调用方从 ENTITY-MIB 判出的 chassis / 唯一 module 号）命中候选时优先；
    3. 候选**恰好一行**才选它，其余返回 `None`（页面显示「未采到」）。

    **实测为什么不能选 chassis 行**：S5735S 与 S12700E 的 chassis 行
    （`entPhysicalClass=3`）回的是 `0/0`，真正的读数在 `entPhysicalClass=9`
    的 MPU / LPU 行上——照 chassis 取会得到「满负载的交换机显示 0%」，
    正是 §15.11.1 点名要避免的那个假结论。

    **实测为什么框式机必须返回 None**：S12700E-4 同时有 6 块板（LPU 1/2、
    MPU 5/6、SFU 7/8）各回各的负载，**没有「整机 CPU」这一行**。
    随便挑一块当整机，得到的数字看起来完全合理，但它是错的。
    """
    candidates = [index for index, cpu in cpu_rows.items()
                  if cpu is not None and mem_rows.get(index) is not None
                  and (cpu > 0 or (mem_rows.get(index) or 0) > 0)]
    if preferred is not None and preferred in candidates:
        return preferred
    if len(candidates) == 1:
        return candidates[0]
    return None


def read_load(credentials: dict, *, chassis_index: int | None = None,
              walk_fn=None) -> dict:
    """读 CPU / 内存百分比。不启用时直接返回「未启用」，**不发任何包**。

    取数走 `snmp_walk.walk_column`（本仓库唯一的 walk 实现），两列各走一次。
    返回值里 `cpu` / `mem` 为 `None` 表示「未采到」；调用方**不许把它写成 0**。
    """
    if not load_poll_enabled():
        return {"enabled": False, "cpu": None, "mem": None, "entity": None,
                "reason": "load_poll_disabled"}
    if walk_fn is None:
        from netpulse.snmp_walk import walk_column as walk_fn
    from netpulse.mac_probe import _userdata

    userdata = _userdata(credentials)

    def _column(base: str) -> tuple[dict, dict]:
        rows, report = _settle(walk_fn(credentials, userdata, base, method="bulk"))
        prefix = base + "."
        parsed: dict[int, int | None] = {}
        for oid, value in rows:
            tail = str(oid)[len(prefix):] if str(oid).startswith(prefix) else ""
            if not tail.isdigit():
                continue
            parsed[int(tail)] = _pct(value)
        return parsed, report

    # **两棵树依次试**（V7 §15.11.1）。2011 有 MIB 原文、56813 是 FutureMatrix
    # 自己的企业号（无公开 MIB，登记在例外表）。两棵树在设备上互斥：
    # 2026-10-29 全网逐台探过，23 台在 2011、54 台在 56813、0 台两棵都有，
    # 所以「第一棵读到行就用第一棵」不会把两种读数混起来。
    for cpu_base, mem_base in HW_ENTITY_LOAD_TREES:
        cpu_rows, cpu_report = _column(cpu_base)
        if not cpu_rows:
            continue
        mem_rows, mem_report = _column(mem_base)
        entity = pick_entity_row(cpu_rows, mem_rows, preferred=chassis_index)
        if entity is None:
            # 读到行了但选不出「整机」那一行（框式机多板卡）。**换树没有意义**：
            # 另一棵树在这台设备上必然也是空的。
            return {"enabled": True, "cpu": None, "mem": None, "entity": None,
                    "reason": "entity_ambiguous"}
        return {
            "enabled": True,
            "cpu": cpu_rows.get(entity),
            "mem": mem_rows.get(entity),
            "entity": entity,
            "reason": None if cpu_report.get("completed") and mem_report.get("completed")
                      else "walk_incomplete",
        }
    return {"enabled": True, "cpu": None, "mem": None, "entity": None,
            "reason": "no_rows"}
