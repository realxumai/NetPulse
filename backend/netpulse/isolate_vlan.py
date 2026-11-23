"""隔离 VLAN 的配置解析（2026-11-19，P2）。

只解析 `display current-configuration` 原文，不连设备、不写库。判据回答一件事：
**目标 VLAN 是否存在，且能否用于隔离**——「存在」不等于「可用」，有
`interface Vlanif<vid>` 或被任何 trunk/hybrid 接口承载时属于 `partial`。

三处容易误判，解析按这三点写：

1. **VLAN 表达式**：`vlan batch 3500`、`vlan batch 3500 3501`、
   `vlan batch 3500 to 3505` 都要展开；不能用子串匹配——`35000` 会命中 `3500`，
   IP 里的 `177` 会命中 `192.127.177.251`。
2. **SVI 必须整行匹配** `^interface Vlanif<vid>$`，不做前缀判断。
3. **承载**只在 trunk/hybrid 块的 `allow-pass vlan` / `port hybrid ... vlan`
   行里找，`undo` 行不算；`all` 表示所有 VLAN，按承载处理。
"""
from __future__ import annotations

import re

DEFAULT_ISOLATE_VLAN = 3500
_MAX_VLAN = 4094

_SVI_RX = re.compile(r"^Vlanif(\d+)$", re.IGNORECASE)


def _expand(expr: str) -> set[int]:
    """`93 177 179 189 to 193` → {93,177,179,189,...,193}。越界与脏 token 跳过。"""
    out: set[int] = set()
    tokens = (expr or "").replace(",", " ").split()
    i = 0
    while i < len(tokens):
        token = tokens[i]
        try:
            value = int(token)
            if 1 <= value <= _MAX_VLAN:
                out.add(value)
            i += 1
            continue
        except ValueError:
            pass
        if token.lower() == "to" and i > 0 and i + 1 < len(tokens):
            try:
                lo, hi = int(tokens[i - 1]), int(tokens[i + 1])
                if 1 <= lo <= hi <= _MAX_VLAN:
                    out.update(range(lo, hi + 1))
            except ValueError:
                pass
            i += 2
            continue
        i += 1
    return out


def parse_vlan_batch(config_text: str | None) -> set[int]:
    """配置里新建过的 VLAN 集合。`undo vlan batch` 行不计。"""
    found: set[int] = set()
    for line in (config_text or "").splitlines():
        stripped = line.strip()
        low = stripped.lower()
        if low.startswith("undo "):
            continue
        if low.startswith("vlan batch "):
            found |= _expand(stripped[len("vlan batch "):])
        elif low.startswith("vlan ") and stripped[5:6].isdigit():
            found |= _expand(stripped[len("vlan "):])
    return found


def interface_blocks(config_text: str | None) -> dict[str, list[str]]:
    """按 `interface X` 切块，保留块内配置行（去掉空行 / `#` / `return`）。"""
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for line in (config_text or "").splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("interface "):
            current = stripped.split(None, 1)[1].strip()
            blocks.setdefault(current, [])
        elif current is not None and stripped and not stripped.startswith("#") and stripped != "return":
            blocks[current].append(stripped)
    return blocks


def svi_interfaces(blocks: dict[str, list[str]], vlan_id: int) -> list[str]:
    """`interface Vlanif<vid>` 的整行匹配结果。"""
    return [name for name in blocks if (m := _SVI_RX.match(name)) and int(m.group(1)) == vlan_id]


def _vlan_expr_from_line(line: str) -> str | None:
    low = line.lower()
    if low.startswith("undo "):
        return None
    if "allow-pass vlan" in low:
        return line.split("allow-pass vlan", 1)[1]
    if "port hybrid" in low and "vlan" in low:
        expr = line.split("vlan", 1)[1]
        return expr.replace("tagged", " ").replace("untagged", " ")
    return None


def carrying_interfaces(blocks: dict[str, list[str]], vlan_id: int) -> list[str]:
    """承载目标 VLAN 的 trunk/hybrid 接口名（`all` 也算承载）。

    只找 `port link-type trunk` / `port link-type hybrid` 的块；access 口自己的
    `port default vlan` 不算「被承载」——那是隔离动作本身。
    """
    carriers: list[str] = []
    for name, lines in blocks.items():
        is_trunk = any(line.lower().startswith("port link-type trunk") for line in lines)
        is_hybrid = any(line.lower().startswith("port link-type hybrid") for line in lines)
        if not (is_trunk or is_hybrid):
            continue
        for line in lines:
            expr = _vlan_expr_from_line(line)
            if expr is None:
                continue
            if "all" in expr.lower().split() or vlan_id in _expand(expr):
                carriers.append(name)
                break
    return sorted(set(carriers))


def evaluate_config(config_text: str | None, vlan_id: int = DEFAULT_ISOLATE_VLAN) -> dict:
    """离线判据：`ok` / `partial` / `none`，并给出证据。"""
    vlans = parse_vlan_batch(config_text)
    blocks = interface_blocks(config_text)
    svis = svi_interfaces(blocks, vlan_id)
    carriers = carrying_interfaces(blocks, vlan_id)
    present = vlan_id in vlans
    if not present:
        state = "none"
    elif svis or carriers:
        state = "partial"
    else:
        state = "ok"
    return {
        "vlan_id": vlan_id,
        "state": state,
        "present": present,
        "vlans": sorted(vlans),
        "svi_lines": svis,
        "carried_by": carriers,
    }
