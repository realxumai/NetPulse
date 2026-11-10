"""从 `display current-configuration` 取端口链路，并保存配置原文。

只读。不进 `system-view`，不调用 Netmiko `save_config()`。
没出现的 `port link-type` / `port default vlan` / `port trunk allow-pass vlan`
保持空，不把设备默认 access 写成 access。
"""

from __future__ import annotations

import hashlib
import re

from netpulse.cli_feedback import parse_port_config

# V100R006 的 current-configuration 整段缩进一格，V200 顶格。两种都要认。
_SYSNAME = re.compile(r"^[ \t]*sysname\s+(.+?)\s*$", re.M)
_INTERFACE = re.compile(r"^[ \t]*interface\s+(\S+)\s*$")
_RETURN = re.compile(r"^[ \t]*return\s*$", re.M)
_ALIASES = (
    ("XGigabitEthernet", "XGE"),
    ("TenGigabitEthernet", "10GE"),
    ("GigabitEthernet", "GE"),
)


class ConfigReadError(Exception):
    def __init__(self, reason: str, **data):
        super().__init__(reason)
        self.reason = reason
        self.data = {key: value for key, value in data.items() if value is not None}


def normalize_config(text: str | None) -> str:
    """去掉回车、命令回显和提示符行。分页残留留给 `config_problem` 拒绝。"""
    body = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    kept = []
    for line in body.split("\n"):
        stripped = line.strip()
        if stripped == "display current-configuration":
            continue
        if stripped.startswith("<") and stripped.endswith(">") and " " not in stripped:
            continue
        kept.append(line.rstrip())
    return "\n".join(kept).strip()


def config_problem(text: str) -> str | None:
    """原文不完整时返回原因。残文不能拿来改端口。"""
    if not text:
        return "empty"
    if "---- More ----" in text:
        return "paged"
    if _SYSNAME.search(text) is None:
        return "no_sysname"
    if _RETURN.search(text) is None:
        return "no_return"
    if not any(_INTERFACE.match(line) for line in text.splitlines()):
        return "no_interface"
    return None


def sysname_of(text: str) -> str | None:
    hit = _SYSNAME.search(text or "")
    return hit.group(1).strip() if hit else None


def checksum_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def interface_blocks(text: str) -> list[tuple[str, str]]:
    """按 `interface` 到下一个 `#` 分段。名字用配置里的原样。"""
    blocks: list[tuple[str, str]] = []
    name = None
    lines: list[str] = []
    for line in text.splitlines():
        hit = _INTERFACE.match(line)
        if hit:
            if name is not None:
                blocks.append((name, "\n".join(lines)))
            name = hit.group(1)
            lines = [line]
            continue
        if name is None:
            continue
        if line.strip() == "#":
            blocks.append((name, "\n".join(lines)))
            name = None
            lines = []
            continue
        lines.append(line)
    if name is not None:
        blocks.append((name, "\n".join(lines)))
    return blocks


def name_keys(port_name: str) -> set[str]:
    """全名和华为短名互相认得。`GE` 不拿去配 `XGE`。"""
    keys = {port_name}
    for long, short in _ALIASES:
        if port_name.startswith(long):
            keys.add(short + port_name[len(long):])
        elif port_name.startswith(short):
            rest = port_name[len(short):]
            if rest[:1].isdigit():
                keys.add(long + rest)
    return keys


def block_for(port_name: str, blocks: list[tuple[str, str]]) -> str | None:
    """只在恰好一个配置段对得上时返回。对上多个就放弃，不猜。"""
    wanted = name_keys(port_name)
    found = []
    for name, body in blocks:
        if name_keys(name) & wanted and body not in found:
            found.append(body)
    if len(found) == 1:
        return found[0]
    return None


def port_fields_from_config(text: str) -> dict[str, dict]:
    """每个接口一段。没写的链路字段是 None。"""
    problem = config_problem(text)
    if problem:
        raise ConfigReadError(problem)
    out = {}
    for name, body in interface_blocks(text):
        parsed = parse_port_config(body)
        out[name] = {
            "link_type": parsed.link_type,
            "access_vlan": parsed.access_vlan,
            "allowed_vlans": parsed.allowed_vlans,
        }
    return out


_METH = re.compile(r"^MEth\d", re.IGNORECASE)


def is_access_user_port(port_name: str | None, link_type: str | None) -> bool:
    """物理口里，access 或没写 link type 的可以标成用户。管理口除外。"""
    from netpulse.collect_columns import port_kind
    if port_kind(port_name or "") != "port":
        return False
    if is_management_port(port_name):
        return False
    return link_type in (None, "access")


def is_management_port(port_name: str | None) -> bool:
    """只认接口名。描述里的「管理」不是依据。"""
    return bool(_METH.match(port_name or ""))


def match_named_port(port_rows: list[tuple[int, str]], remote_name: str | None) -> int | None:
    """对端报出的端口名只在恰好对上一个口时返回 ifIndex。GE / XGE 两种写法都认。"""
    wanted = (remote_name or "").strip()
    if not wanted:
        return None
    hits = [ifindex for ifindex, port_name in port_rows if wanted in name_keys(port_name)]
    if len(hits) == 1:
        return hits[0]
    return None


def reverse_observations(
    links: list[tuple[int, int, str | None]],
    ports_by_switch: dict[int, list[tuple[int, str]]],
) -> list[tuple[int, int, int]]:
    """links 是 `(对端交换机, 本机交换机, 对端报出的本机端口名)`。

    返回可以补进 LLDP 图的 `(本机, ifIndex, 对端)`。名字对上多个口就不补。
    """
    found = []
    for source_id, target_id, remote_name in links:
        ifindex = match_named_port(ports_by_switch.get(target_id, []), remote_name)
        if ifindex is None:
            continue
        found.append((target_id, ifindex, source_id))
    return found


def orient_from_roots(
    observations: list[tuple[int, int, int]],
    roots: set[int],
) -> dict[tuple[int, int], str]:
    """从多台顶层交换机做多源最短路，只标距离能分出上下游的口。

    `observations` 是 `(交换机, ifIndex, 对端交换机)`。顶层之间靠路由相连，
    图里可以没有边，它们的距离都是 0。离顶层更远的一端是上联，更近的一端是下联。
    距离相同，或从任何顶层都走不到，不返回。没有顶层时返回空。
    """
    if not roots:
        return {}
    neighbors: dict[int, set[int]] = {}
    for switch_id, _ifindex, neighbor_id in observations:
        neighbors.setdefault(switch_id, set()).add(neighbor_id)
        neighbors.setdefault(neighbor_id, set()).add(switch_id)
    dist: dict[int, int] = {}
    queue: list[int] = []
    for root in roots:
        if root not in dist:
            dist[root] = 0
            queue.append(root)
    head = 0
    while head < len(queue):
        node = queue[head]
        head += 1
        for neighbor_id in neighbors.get(node, ()):
            if neighbor_id in dist:
                continue
            dist[neighbor_id] = dist[node] + 1
            queue.append(neighbor_id)
    oriented: dict[tuple[int, int], str] = {}
    for switch_id, ifindex, neighbor_id in observations:
        own = dist.get(switch_id)
        other = dist.get(neighbor_id)
        if own is None or other is None or own == other:
            continue
        oriented[(switch_id, ifindex)] = "uplink" if own > other else "downlink"
    return oriented


def suggest_role(
    port_name: str | None,
    link_type: str | None,
    mac_count: int,
    suspect: bool,
    peers: list[dict],
) -> dict | None:
    """只产生建议。trunk 不是上联，access 也不建议标成 user。管理口优先于上联。"""
    if is_management_port(port_name):
        return {"role": "management", "reason": "meth", "peer": None}
    matched = [peer for peer in peers if peer.get("matched_switch_id")]
    # LLDP 只说明连着另一台交换机，看不出谁朝核心。两端都建议成 uplink 会把下联也叫上联。
    if link_type in ("trunk", "hybrid") and len(matched) == 1:
        return {
            "role": None,
            "reason": "interswitch",
            "peer": matched[0].get("remote_sys_name"),
        }
    if link_type == "trunk" and (suspect or mac_count > 5):
        return {"role": None, "reason": "cascade", "peer": None}
    # **没写 link-type 却学到大量 MAC**（2026-10-26 加）。前三条都要 `link_type`，
    # 于是一个「没有配置、但链路活着」的口在建议列上完全隐形——而它恰恰是最该被
    # 处理的一批。2797 `GE0/0/23` 就是这一类：`link_type` 空、`access_vlan` 空、
    # 345 个 MAC、LLDP 对端在册。成因通常是**老 trunk 口的配置被删掉了**（口回到
    # 出厂 hybrid，网线没人拔），或者一根误插/遗留的级联网线。
    #
    # **只给提示，不选边（`role=None`）**：朝上朝下要靠人看 LLDP 与拓扑，
    # 这里给不出结论，给一个「去查这根线」的动作就够了。
    if not link_type and (suspect or mac_count > 5):
        return {
            "role": None,
            "reason": "noconfig",
            "peer": matched[0].get("remote_sys_name") if matched else None,
        }
    return None


def fetch_running_config(credentials: dict, expected_name: str, *,
                         read_timeout: int = 120, conn_timeout: int | None = None) -> str:
    """用户视图读整份当前配置。提示符或 sysname 对不上就一条命令都不继续。

    `conn_timeout` 缺省 20 秒（单台按钮既有行为）。批量备份显式传 30：固件字典里
    R019C10 / R020C10 建链实测 14.7~17.7 秒，20 秒压在边缘（V7 §21.6.10）。
    放大的是超时**上限**，不影响快设备，也不改单台按钮。
    """
    from netmiko import ConnectHandler

    if not credentials.get("ssh_username") or not credentials.get("ssh_password"):
        raise ConfigReadError("ssh_profile")
    try:
        conn = ConnectHandler(
            device_type="huawei_vrp",
            host=credentials["ip_address"],
            port=int(credentials.get("ssh_port") or 22),
            username=credentials["ssh_username"],
            password=credentials["ssh_password"],
            conn_timeout=conn_timeout or 20,
            timeout=30,
            fast_cli=False,
        )
    except Exception as exc:
        raise ConfigReadError("device_unreachable") from exc
    try:
        prompt = (conn.base_prompt or "").strip()
        if prompt != expected_name:
            raise ConfigReadError("sysname", prompt=prompt, name=expected_name)
        raw = conn.send_command("display current-configuration", read_timeout=read_timeout)
    except ConfigReadError:
        raise
    except Exception as exc:
        raise ConfigReadError("read_failed") from exc
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass
    text = normalize_config(str(raw))
    problem = config_problem(text)
    if problem:
        raise ConfigReadError(problem)
    found = sysname_of(text)
    if found != expected_name:
        raise ConfigReadError("sysname", prompt=found, name=expected_name)
    return text
