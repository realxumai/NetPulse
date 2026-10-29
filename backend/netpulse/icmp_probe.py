"""ICMP 第二通道：**只走 `/usr/bin/ping` 子进程**。见 V7 §15.11.2。

## 为什么不是 Python socket

本机 `net.ipv4.ping_group_range = 1 0`，非特权 ICMP socket 被禁：
DGRAM 方式报 `EACCES`、RAW 方式报 `EPERM`（2026-10-29 实测）。
`/usr/bin/ping` 带 `cap_net_raw` 且普通用户可用，所以唯一可行且不扩权的通道是子进程。

**明确禁止的三件事**（每一件都会把「功能需要」扩成「整机权限变更」）：

- 不改 `net.core.ping_group_range`（`sysctl -w` 对整机所有进程生效，重启即丢）；
- 不给 Python 解释器 `setcap cap_net_raw`（等于把原始包能力授予整个应用进程）；
- 不自写 ICMP、不用第三方库的 raw socket 模式（协议栈不自写）。

## 这条通道只允许「降级」，不允许「判离线」

主判据永远是 SNMP：准入产品每一轮本来就要拿表，SNMP 通不通直接决定这轮
有没有数据。现场还有禁 ICMP 的交换机，把 ping 当主判据会把一整类健康设备
画成不可达（V7 §1.6 SolarWinds 行的方向与此相反）。所以：

    设备可用 = SNMP 通 **或** ICMP 通
    SNMP 不通 + ICMP 通 = 「SNMP 不可达」（设备在转发流量，是监控这一路断了）

## 自检四项

1. `/usr/bin/ping` 存在且可执行；
2. `getcap` 看得到 `cap_net_raw`（或被 setuid）——**只作参考**，看不出来不算失败；
3. 对 `127.0.0.1` ping 一次成功——**只证明二进制能跑**（回环不需要 cap）；
4. **对一台在册交换机 ping 一次成功**——**这条才是真判据**。

第 3 条不能替代第 4 条：回环成功只排除了「二进制坏了」这一个候选
（本仓库反复吃过的「验证了一个方向就下结论」）。
"""

from __future__ import annotations

import ipaddress
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field

PING_BIN = "/usr/bin/ping"

# 单包 1 秒、整条命令 2 秒，与 V7 §15.11.2 写死的形态一致。
PING_ARGS = ("-n", "-c", "1", "-W", "1", "-w", "2")
PING_TIMEOUT_SEC = 2.5

# `64 bytes from 10.0.0.1: icmp_seq=1 ttl=255 time=0.512 ms`
_RTT = re.compile(r"time=([0-9.]+)\s*ms")

# **字节流固定英文**。2026-10-29 实测本机 `LANG=zh_CN.utf8`，iputils 的 ping 把
# 回显本地化成 `时间=1.47 毫秒`，`_RTT` 一条也匹配不上——退出码仍是 0，于是
# 「ping 通但 rtt 为空」，与「设备不回 rtt」在结果上分不开。
# 不把正则改成兼容多语言：那样每换一种 locale 就多一种漏匹配。
PING_ENV_OVERRIDES = {"LC_ALL": "C", "LANG": "C"}

# 进程内缓存：自检结果只算一次。**失败也要缓存**，否则每轮每台都会重跑一遍
# 四项自检（其中第 3、4 项要真的发包）。
_CHANNEL: "Channel | None" = None


@dataclass(frozen=True)
class PingResult:
    ok: bool
    rtt_ms: int | None = None
    #: 失败原因。**只放路径/退出码这类可公开的信息，不放命令行原文**。
    error: str | None = None


@dataclass
class Channel:
    """ICMP 通道。`enabled=False` 时 `ping()` 一律返回「未尝试」，不冒充失败。"""

    enabled: bool
    reason: str | None = None
    checks: dict[str, str] = field(default_factory=dict)

    def ping(self, ip: str) -> PingResult:
        if not self.enabled:
            return PingResult(False, None, "icmp_disabled")
        return ping_once(ip)


def valid_ip(value: str) -> str | None:
    """只接受裸 IP 字面量。**argv 传参，永不拼 shell 字符串**——
    IP 来自库，但纪律不能靠「来源可信」。这里再挡一层，顺手挡掉 `-f` 这类注入。"""
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return None


def ping_once(ip: str, *, timeout_sec: float = PING_TIMEOUT_SEC,
              runner=subprocess.run) -> PingResult:
    """ping 一个包。判据是**退出码 0**；`rtt` 取不到就留 `None`，不写 0。"""
    address = valid_ip(ip)
    if address is None:
        return PingResult(False, None, "bad_address")
    env = {**os.environ, **PING_ENV_OVERRIDES}
    try:
        proc = runner(
            [PING_BIN, *PING_ARGS, address],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # TimeoutExpired 是 SubprocessError 的子类：超时按「未通过」处理，
        # **不 kill 全局、不重试**——一台设备的 ICMP 结果不影响整轮。
        return PingResult(False, None, type(exc).__name__)
    if proc.returncode != 0:
        return PingResult(False, None, f"exit={proc.returncode}")
    match = _RTT.search(proc.stdout or "")
    # 取不到就 None（不写 0）；测得 0.4 ms 时四舍五入到 0 是**真的亚毫秒**，
    # 与 None（没测到）不是一回事。
    rtt = int(round(float(match.group(1)))) if match else None
    return PingResult(True, rtt, None)


def _has_raw_capability() -> str:
    """第 2 项自检。**看不出来不算失败**：`getcap` 未必装了，setuid 也合法。"""
    try:
        mode = os.stat(PING_BIN).st_mode
    except OSError as exc:
        return f"stat 失败: {type(exc).__name__}"
    if mode & 0o4000:
        return "setuid"
    getcap = shutil.which("getcap")
    if not getcap:
        return "getcap 不在 PATH（不判失败，以第 4 项为准）"
    try:
        out = subprocess.run([getcap, PING_BIN], capture_output=True, text=True,
                             timeout=2, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"getcap 失败: {type(exc).__name__}（不判失败）"
    text = (out.stdout or "").strip()
    if "cap_net_raw" in text:
        return "cap_net_raw"
    return "getcap 未显示 cap_net_raw（不判失败，以第 4 项为准）"


def self_check(sample_ips=()) -> Channel:
    """四项自检。**只有第 4 项能否定这个通道**。

    `sample_ips` 应当是**最近采集成功过的在册交换机**地址（调用方挑）：
    拿一台长期关机的设备当样本，会把「设备关机」误判成「本机 ICMP 被禁」。
    """
    if os.environ.get("ICMP_PROBE_ENABLED", "1") == "0":
        return Channel(False, "ICMP_PROBE_ENABLED=0", {})

    checks: dict[str, str] = {}
    if not (os.path.isfile(PING_BIN) and os.access(PING_BIN, os.X_OK)):
        checks["binary"] = f"{PING_BIN} 不存在或不可执行"
        return Channel(False, "ping_binary_missing", checks)
    checks["binary"] = "ok"
    checks["capability"] = _has_raw_capability()

    loopback = ping_once("127.0.0.1")
    checks["loopback"] = "ok" if loopback.ok else f"失败: {loopback.error}"
    if not loopback.ok:
        # 回环都不通说明二进制本身跑不起来——这一项失败可以直接否定。
        return Channel(False, "ping_binary_broken", checks)

    candidates = [ip for ip in (valid_ip(item) for item in sample_ips or ()) if ip]
    if not candidates:
        # 没有样本设备时**不下否定结论**：仅凭前三项无法区分「本机能 ping」
        # 与「网络放行 ICMP」。保持启用，让真实轮次去证明；下一轮拿到样本后再补第 4 项。
        checks["switch"] = "无样本设备，未判定"
        return Channel(True, "unverified_no_sample", checks)

    errors = []
    for address in candidates[:3]:
        result = ping_once(address)
        if result.ok:
            checks["switch"] = f"ok ({address})"
            return Channel(True, None, checks)
        errors.append(f"{address}: {result.error}")
    checks["switch"] = "全部失败: " + "; ".join(errors)
    return Channel(False, "switch_unreachable", checks)


def reset_cache() -> None:
    """单测与「自检结果要重新算」的场景用。"""
    global _CHANNEL
    _CHANNEL = None


def channel(sample_ips=()) -> Channel:
    """进程内单例。**失败也缓存**——见模块头「四项自检」。"""
    global _CHANNEL
    if _CHANNEL is None:
        _CHANNEL = self_check(sample_ips)
    return _CHANNEL
