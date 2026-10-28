"""Netmiko 下发后的回显解析：**判成败必须解析回显，不看异常**。

## 为什么必须解析回显

V7 §15.9 实测到的最重要一条：对**不存在的端口**下发，**Netmiko 不抛异常**。

```
system-view
[test]interface GigabitEthernet0/0/99
                ^
Error: Wrong parameter found at '^' position.
[test]shutdown
      ^
Error: Unrecognized command found at '^' position.
[test]return
<test>
```

命令"下发成功"了，driver 正常返回，**只看异常会把它判成成功**，
而设备上什么都没变。`enforce` 的投递层若这么判，
就会留下一条「已阻断」的成功记录，而端口根本没被关——
**这正好是 `block_records` 那个「未释放成功记录」判据要防的场景。**

所以本模块只做一件事：**把一段回显变成一个判定**。

## 四种 Error 形态必须分开

它们指向完全不同的处置：

| 形态 | 含义 | 处置 |
|---|---|---|
| `Error: Wrong parameter found at '^' position.` | 值错（端口不存在、参数名不对） | **不要重试**，重试还是这个结果 |
| `Error: Unrecognized command found at '^' position.` | 关键字在**当前视图**不被识别 | 检查视图层级，不是命令写错 |
| `Error:Incomplete command found at '^' position.` | **缺参数** | 命令形态不完整 |
| `Error: Too many parameters found at '^' position.` | **给多了** | 正向与反向的参数集合不同（§21.6.3） |

**`Incomplete` 与 `Too many` 的存在，就是「形态相同不代表参数集合相同」的真机证据**——
`undo snmp-agent target-host … params securityname u1` 能撤销，
而正向的完整形态（带 `v3 privacy`）去撤销会报 `Too many`。

## `Info:` 不是失败

`Info: Interface GE0/0/2 has already been shutdown.` 是**幂等信号**：
说明这次下发是重复投递，端口状态与预期一致。
**它既不是成功也不是失败**——单独区分出来，是因为
§15.9 记着「**可以用它识别『本次是重复投递』，但不能用它判定首次成功**」。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# VRP 的四种错误形态。**`Incomplete`/`Too many` 后面 `Error:` 与参数之间没有空格**
# （`Error:Incomplete command…`），另两种有空格——所以不能只按 `Error:` 匹配。
_ERROR_PATTERNS = (
    ("incomplete", re.compile(r"Error:Incomplete command found")),
    ("too_many", re.compile(r"Error:\s*Too many parameters found")),
    ("wrong_parameter", re.compile(r"Error:\s*Wrong parameter found")),
    ("unrecognized", re.compile(r"Error:\s*Unrecognized command found")),
)
_INFO = re.compile(r"^\s*Info:\s*(?P<msg>.+?)\s*$", re.M)
_ALREADY_SHUTDOWN = re.compile(
    r"Interface\s+(?P<port>\S+)\s+has already been shutdown", re.I)


@dataclass(frozen=True)
class CliFeedback:
    """一段下发回显的解析结果。"""

    text: str
    errors: tuple[str, ...] = ()      # 错误种类，逐条按出现顺序
    error_lines: tuple[str, ...] = ()
    infos: tuple[str, ...] = ()
    already_shutdown_ports: tuple[str, ...] = ()
    entered_system_view: bool = False
    returned_to_user_view: bool = False

    @property
    def ok(self) -> bool:
        """**没有 Error 行才算成功。** `Info:` 不影响判定。"""
        return not self.errors

    @property
    def duplicate(self) -> bool:
        """这次下发是重复投递（端口此前已处于该状态）。

        **不能用它判定「首次成功」**（§15.9 第 3 条）——
        它只说明「重复投递」，不说明「首次是否成功」。
        """
        return bool(self.already_shutdown_ports)

    def kind(self) -> str:
        """给日志与告警用的一句话结论。"""
        if self.errors:
            return f"failed:{'/'.join(self.errors)}"
        if self.duplicate:
            return "ok:duplicate"
        return "ok"


def parse_cli_feedback(text: str | None) -> CliFeedback:
    """把 `send_config_set` / `send_command_timing` 的返回解析成判定。

    ⚠ **传 `None` 当失败看**：`send_command_timing` 在某些 driver 上失败时返回
    `None` 而不是抛异常，而 `None` 显然不是「成功」。
    所以这里显式把 `None` 转成一条 `no_output` 错误——
    **静默把 None 当成功，就是「只看异常」那条坑的另一种写法。**
    """
    if text is None:
        return CliFeedback(text="", errors=("no_output",),
                           error_lines=("<no output>",))

    kinds: list[str] = []
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        for kind, pattern in _ERROR_PATTERNS:
            if pattern.search(line):
                kinds.append(kind)
                lines.append(line)
                break

    infos = tuple(m.group("msg") for m in _INFO.finditer(text))
    dups = tuple(m.group("port") for m in _ALREADY_SHUTDOWN.finditer(text))
    return CliFeedback(
        text=text,
        errors=tuple(kinds),
        error_lines=tuple(lines),
        infos=infos,
        already_shutdown_ports=dups,
        entered_system_view="Enter system view" in text,
        returned_to_user_view=bool(re.search(r"^<[^>]+>\s*$", text, re.M)),
    )


# ---------------------------------------------------------------- 端口配置读回

# **未配置的字段在设备的输出里根本不出现**（§15.9 第 6 条）。
# 所以「字段不存在」与「字段是默认值」必须区分开：前者落 `None`，
# **不许填默认值**——填了默认值就分不清「设备上没配」与「设备上配的就是默认」。
_LINK_TYPE = re.compile(r"^\s*port link-type\s+(?P<v>\S+)\s*$", re.M)
_DEFAULT_VLAN = re.compile(r"^\s*port default vlan\s+(?P<v>\d+)\s*$", re.M)
# trunk / hybrid 的 PVID。**未配置时 VRP 不写这一行**（默认 PVID 是 1），
# 所以「没有这一行」仍然是 `None`，不等于「PVID 是 1」——不填默认值。
# 2026-10-20 全网 78 份 `config_backups` 里一条都没有：77 台的 trunk 都用默认 PVID。
_TRUNK_PVID = re.compile(r"^\s*port (?:trunk|hybrid) pvid vlan\s+(?P<v>\d+)\s*$", re.M)
# 现场会写成 `189 to 193`。只收数字会把这一行当成没配，然后把放行列表清空。
_ALLOW_PASS = re.compile(r"^\s*port trunk allow-pass vlan\s+(?P<v>.+?)\s*$", re.M)
_UNDO_ALLOW_PASS = re.compile(r"^\s*undo port trunk allow-pass vlan", re.M)
_DESCR = re.compile(r"^\s*description\s+(?P<v>.+?)\s*$", re.M)
# 物理口加入聚合口的唯一配置痕迹：接口视图里一行 `eth-trunk N`。
# **`switch_ports` 没有「成员属于哪个聚合口」这一列**，采集只写 ifIndex 与 ifName，
# 所以这行是聚合关系的唯一来源（V7 §25.9）。
_AGGREGATE = re.compile(r"^\s*eth-trunk\s+(?P<v>\d+)\s*$", re.M)
# `shutdown` 必须是**独立成行**，前面只有一个空格——否则会把
# 「命令回显 `port link-type shutdown`」之类误判成 admin down。
_ADMIN_DOWN = re.compile(r"^ shutdown\s*$", re.M)
_PORT_NAME = re.compile(r"^interface\s+(?P<v>\S+)\s*$", re.M)


@dataclass(frozen=True)
class PortConfig:
    """`display current-configuration interface <port>` 的解析结果。

    `allowed_vlans` 存**原始文本**（如 `'177 241 321'`），不做集合化也不排序——
    §5.6 第 1 条要的就是设备上那一行的原样，运维拿它去比对设备配置。
    """

    port: str | None = None
    link_type: str | None = None
    access_vlan: int | None = None
    native_vlan: int | None = None
    allowed_vlans: str | None = None
    description: str | None = None
    # 这个物理口加入了哪个聚合口（`eth-trunk N` → N）。**不是聚合口自身的配置**：
    # `interface Eth-TrunkN` 的视图里没有这行，成员口的视图里才有。
    aggregate: int | None = None
    admin_shutdown: bool = False
    extras: tuple[str, ...] = field(default_factory=tuple)


def parse_port_config(text: str | None) -> PortConfig:
    """解析端口配置。**每个没出现的字段一律 `None`，不填默认值。**

    ⚠ **`undo port trunk allow-pass vlan 1` 不算 allowed_vlans**：
    它是撤销行，不是放行集合。第一版用 `ALLOW_PASS` 直接全文匹配，
    就会把 `undo …` 那行也吃进去，得到 `'177 241 321 1'` 这种**看起来完全合理的错值**。
    """
    if not text:
        return PortConfig()

    m = _PORT_NAME.search(text)
    # 先把 undo 行摘掉，再找 allow-pass —— 顺序不能反，
    # 否则 undo 行会被当成放行集合的一部分。
    kept = [ln for ln in text.splitlines() if not _UNDO_ALLOW_PASS.match(ln)]
    stripped = "\n".join(kept)

    def one(pattern: re.Pattern[str], cast=None):
        hit = pattern.search(stripped)
        if not hit:
            return None
        val = hit.group("v")
        return cast(val) if cast else val

    known = {_LINK_TYPE, _DEFAULT_VLAN, _TRUNK_PVID, _ALLOW_PASS, _DESCR, _AGGREGATE,
             _ADMIN_DOWN, _PORT_NAME}
    extras = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line == "return":
            continue
        if line.startswith("interface ") or line.startswith("!"):
            continue
        if any(p.search(raw + "\n") for p in known):
            continue
        extras.append(line)

    return PortConfig(
        port=m.group("v") if m else None,
        link_type=one(_LINK_TYPE),
        access_vlan=one(_DEFAULT_VLAN, int),
        native_vlan=one(_TRUNK_PVID, int),
        allowed_vlans=_allow_pass_text(stripped),
        description=one(_DESCR),
        aggregate=one(_AGGREGATE, int),
        admin_shutdown=bool(_ADMIN_DOWN.search(stripped)),
        extras=tuple(extras),
    )


def _allow_pass_text(text: str) -> str | None:
    hit = _ALLOW_PASS.search(text)
    if not hit:
        return None
    # 去掉行内多余空白，但**保留段落原样**：`'177 241 321'`
    return " ".join(hit.group("v").split())