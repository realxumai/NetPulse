"""拓扑推导（V7 §二十四 / 计划阶段 B）。**只读**：不连设备、不写库。

## 为什么 `build()` 是纯函数

`load()` 只做三件事：把 `switches` / `lldp_neighbors` / `switch_ports` 三张表读成
普通字典，然后交给 `build()`。图的推导、去重、分层、布局全在 `build()` 里，
**不碰 Session**。理由很实际：本功能要验的六个场景（正常根、叶子做根、孤立台做根、
口名缺失、过期边、环/双上联）在达梦上造数据很贵，而纯函数用几行字面量就能各测一遍。
真机库那套只用于一次冒烟。

## 三条口径是照抄 `trunk_path` 的，不是另起的

- `MAX_HOPS = 8`、`FRESH = 60min` 直接 import，不复制常量。§二十一 的上联路径与
  这里的「跳数 + 新鲜度」是同一套语义，两处各写一份迟早对不上。
- 新鲜度的时区对齐方式也照抄（`trunk_path.uplink_plan` 里那段 naive/aware 混用的处理）：
  达梦 `DateTime(timezone=True)` 读回来是 naive，而 `now` 可能带时区，直接相减会抛。

## 与「全网图」的区别（这条必须留着）

本函数产出的是**以 `root` 为根的子图**，不是全网平面图。库内实测（2026-10-28）：
77 台交换机、72 条去重边，**5 个连通分量（49+24+2+1+1）**，47 台是叶子。
所以「选一台孤立台」得到的单点图、「选一台叶子」得到的长链，**都是真实结果的投影，
不是 bug**。页面文案（`app.js` 的 `topoAdvice`）与 `stats.truncated` 就是为这件事准备的。
"""

from __future__ import annotations

from collections import deque
from datetime import datetime

from sqlalchemy import select

from netpulse import topology_schema as schema
from netpulse.errors import ApiError
from netpulse.models import LldpNeighbor, Switch, SwitchPort
from netpulse.trunk_path import FRESH, MAX_HOPS

DEFAULT_HOPS = 3

# 孤儿节点的合成 id 从这里往下发。负数，与真实 switch_id 不会撞号。
ORPHAN_ID_START = -1


def _int_or(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def clamp_hops(value) -> int:
    """`hops` 是翻页级别的参数，不是业务字段——**夹紧，不报 400**。

    与 `block_records._size` / `task_runs.recent_runs` 同一口径。传 0 得到「只有根」，
    传 999 得到 `MAX_HOPS`。让界面收到一个 400 比夹紧更麻烦，而这个参数没有
    「填错了会很危险」的属性——它只影响画多少。
    """
    return max(0, min(_int_or(value, DEFAULT_HOPS), MAX_HOPS))


def _iso(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _fresh(moment: datetime | None, now: datetime) -> bool:
    """与 `trunk_path.uplink_plan` 同一套时区对齐。**缺时刻一律不算新鲜**。"""
    if moment is None:
        return False
    left, right = moment, now
    if left.tzinfo is None and right.tzinfo is not None:
        right = right.replace(tzinfo=None)
    elif left.tzinfo is not None and right.tzinfo is None:
        left = left.replace(tzinfo=None)
    return right - left <= FRESH


def _link_score(candidate) -> tuple:
    """去重时谁更可信。**两个端口名都有的行优先**——边标签是本功能四条硬要求之一，
    能画出 `GE0/0/24 ↔ GE0/0/1` 的行比只能画出 `— ↔ GE0/0/1` 的行值钱。"""
    return (
        2 if candidate["port"] and candidate["remote_port"] else
        (1 if (candidate["port"] or candidate["remote_port"]) else 0),
        candidate["collected_at"] or datetime.min,
        -candidate["switch_id"],
    )


def _merge_links(links, switches) -> tuple[dict, dict]:
    """LLDP 行 → 去重无向边 + 孤儿候选。

    **为什么要去重**：一条物理链路两端都会报（A 说「我 GE0/0/24 连着 B」，
    B 说「我 GE0/0/1 连着 A」）。不去重就是每根线画两遍，`tree` 标记也会互相打架。
    库内实测 136 条已匹配行 → 72 条去重边。

    **为什么保留上报方朝向**：边上的两个口名分属两端，`a_port` 必须是 `a_switch` 上的口。
    折成「小 id 在前」会把这个对应关系丢掉，于是标签里的口名和节点对不上。
    """
    edges: dict[tuple[int, int], dict] = {}
    orphans: dict[tuple, dict] = {}

    for row in links:
        sid = row.get("switch_id")
        if sid not in switches:
            continue
        match = row.get("matched_switch_id")
        candidate = {
            "switch_id": sid,
            "port": row.get("port_name"),
            "remote_port": row.get("remote_port_id"),
            "collected_at": row.get("collected_at"),
        }

        if match == sid:
            # 设备把「自己连自己」报了上来（本端口被环回、或 LLDP 读到了自己的 chassis）。
            # **整行丢掉，不要折成孤儿**：孤儿是给「对端认不出是哪台」用的，
            # 而这里对端就是它自己——节点已经在图上了，丢掉这根边不会少任何一台设备。
            # 契约也明确禁止自环（`topology_schema.problems` 会报）。
            continue

        if match is None or match not in switches:
            # 孤儿：对端没匹配上台账。**不静默丢弃**（§24.3）——画虚线叶子，
            # 否则「采到了但匹配不上」和「这台没有邻居」在页面上长得一样。
            key = (
                sid,
                row.get("remote_chassis_id")
                or row.get("remote_sys_name")
                or f"port:{row.get('local_port_ifindex')}",
            )
            candidate["name"] = row.get("remote_sys_name")
            candidate["chassis"] = row.get("remote_chassis_id")
            previous = orphans.get(key)
            if previous is None or _link_score(candidate) > _link_score(previous):
                orphans[key] = candidate
            continue

        pair = (sid, match) if sid < match else (match, sid)
        previous = edges.get(pair)
        if previous is None or _link_score(candidate) > _link_score(previous):
            edges[pair] = candidate

    return edges, orphans


def layout(nodes, edges) -> dict[int, tuple[float, float]]:
    """共用坐标：`y` = 距根的跳数，`x` = 树上的横向位置（可半格）。

    **页面与 Visio 都用这一份**（V7 §24.2「布局」行的定案）。所以这里不能有
    「大概居中一下」的想法——算法必须**确定**：同样的输入永远给同样的坐标，
    否则同一份数据刷新两次，导出的图和页面上的图就开始漂。

    用的是经典 tidy-tree 的简化版：叶子按发现顺序占横向格位，父节点落在
    首尾子节点的中点。非树边（双上联/环）**不参与布局**——让它参与会让
    「多接一根线，整张图重排」，而双上联在真实网络里很常见。
    """
    depth = {node["switch_id"]: node["hops_from_root"] for node in nodes}
    names = {node["switch_id"]: node.get("name") or "" for node in nodes}
    children: dict[int, list[int]] = {}
    has_parent: set[int] = set()

    for edge in edges:
        if not edge.get("tree"):
            continue
        left, right = edge["a_switch"], edge["b_switch"]
        d_left, d_right = depth.get(left), depth.get(right)
        if d_left is None or d_right is None or abs(d_left - d_right) != 1:
            continue
        parent, child = (left, right) if d_left < d_right else (right, left)
        children.setdefault(parent, []).append(child)
        has_parent.add(child)

    for kids in children.values():
        kids.sort(key=lambda item: (names.get(item, ""), item))

    roots = sorted(
        (node["switch_id"] for node in nodes if node["switch_id"] not in has_parent),
        key=lambda item: (names.get(item, ""), item),
    )

    coords: dict[int, tuple[float, float]] = {}
    cursor = [0.0]

    def place(node_id: int, level: int) -> float:
        kids = [kid for kid in children.get(node_id, []) if kid not in coords]
        if not kids:
            x = cursor[0]
            cursor[0] += 1.0
        else:
            xs = [place(kid, level + 1) for kid in kids]
            x = (xs[0] + xs[-1]) / 2
        coords[node_id] = (x, float(depth.get(node_id, level)))
        return x

    for root_id in roots:
        place(root_id, depth.get(root_id, 0))
    # 兜底：万一有节点因为环没被放到（理论上不会），顺序补在末尾，
    # **不能让它从图上消失**——「少一台」比「位置难看」严重得多。
    for node in sorted(nodes, key=lambda item: (item["hops_from_root"], names.get(item["switch_id"], ""), item["switch_id"])):
        if node["switch_id"] not in coords:
            coords[node["switch_id"]] = (cursor[0], float(node["hops_from_root"]))
            cursor[0] += 1.0
    return coords


def build(switches, links, ports, *, root: int, hops=DEFAULT_HOPS, now: datetime) -> dict:
    """产出契约（`topology_schema`）。

    `switches`: `{switch_id, name, ip_address, last_collect_time}`
    `links`:    `{switch_id, local_port_ifindex, port_name, remote_port_id,
                 remote_sys_name, remote_chassis_id, matched_switch_id, collected_at}`
    `ports`:    `{(switch_id, port_ifindex): port_name}`

    `port_name` 由调用方 join 好再传：本函数不认识表结构，也就不需要在单测里伪造 Session。
    """
    hops = clamp_hops(hops)
    index = {item["switch_id"]: item for item in switches}
    root = _int_or(root, 0)
    if root not in index:
        # 404 而不是空图：**「这台不存在」和「这台没有邻居」是两件事**。
        # 空图会被读成「拓扑功能坏了」。
        raise ApiError(404, "topology_root")

    merged, orphan_pool = _merge_links(links, index)

    # ---- BFS：以 root 为根，深度 <= hops ----
    adjacency: dict[int, list[int]] = {}
    for a, b in merged:
        adjacency.setdefault(a, []).append(b)
        adjacency.setdefault(b, []).append(a)
    for neighbours in adjacency.values():
        neighbours.sort(key=lambda item: (index[item]["name"], item))

    depth = {root: 0}
    # `parent` 才是「树边」的判据。**不能用「深度差 1」代替**：四台交换机接成一个环
    # （root-A-B-C-root）时，`B-C` 的深度差也是 1，但它不是 BFS 发现 B 的那条边，
    # 按深度差判会把两条非树边标成树边，于是页面上「冗余链路」全都不标了。
    parent: dict[int, int] = {}
    order = [root]
    queue = deque([root])
    while queue:
        node = queue.popleft()
        if depth[node] >= hops:
            continue
        for neighbour in adjacency.get(node, []):
            if neighbour in depth:
                continue
            depth[neighbour] = depth[node] + 1
            parent[neighbour] = node
            order.append(neighbour)
            queue.append(neighbour)

    # 是否因为 `hops` 截断：某个边界节点还有没进来的邻居。
    truncated = False
    for node in order:
        if depth[node] != hops:
            continue
        for neighbour in adjacency.get(node, []):
            if neighbour not in depth:
                truncated = True
                break
        if truncated:
            break

    nodes = []
    for switch_id in order:
        item = index[switch_id]
        collected = item.get("last_collect_time")
        nodes.append({
            "switch_id": switch_id,
            "name": item["name"],
            "ip_address": item.get("ip_address"),
            "hops_from_root": depth[switch_id],
            "collected_at": _iso(collected),
            "confidence": schema.CONFIDENCE_HIGH if _fresh(collected, now) else schema.CONFIDENCE_LOW,
            "x": 0.0,
            "y": float(depth[switch_id]),
            "label": schema.node_label(item["name"], item.get("ip_address")),
        })

    edges = []
    for (a, b), candidate in merged.items():
        if a not in depth or b not in depth:
            continue
        # 树边 = BFS 发现较深那一端时用的那条边。其余照画但标「冗余链路」——
        # 真实网络有双上联，藏掉会让人以为只有一条路径（§24.3）。
        deeper, shallower = (a, b) if depth[a] > depth[b] else (b, a)
        tree = depth[a] != depth[b] and parent.get(deeper) == shallower
        reporter = candidate["switch_id"]
        other = b if reporter == a else a
        edges.append({
            "a_switch": reporter,
            "a_port": candidate["port"],
            "b_switch": other,
            "b_port": candidate["remote_port"],
            "collected_at": _iso(candidate["collected_at"]),
            "tree": tree,
            "confidence": (
                schema.CONFIDENCE_HIGH if _fresh(candidate["collected_at"], now)
                else schema.CONFIDENCE_LOW
            ),
            "label": schema.edge_label(candidate["port"], candidate["remote_port"]),
        })

    # ---- 孤儿叶子：只给「已经在图里、且还没到跳数上限」的节点展开 ----
    pending = []
    for parent in order:
        if depth[parent] >= hops:
            continue
        for key, candidate in orphan_pool.items():
            if key[0] != parent:
                continue
            pending.append((depth[parent] + 1, parent, candidate))
    pending.sort(key=lambda item: (item[0], item[1], item[2].get("name") or "", item[2].get("chassis") or ""))

    next_id = ORPHAN_ID_START
    for level, parent, candidate in pending:
        name = candidate.get("name") or "未匹配邻居"
        nodes.append({
            "switch_id": next_id,
            "name": name,
            "ip_address": None,
            "hops_from_root": level,
            "collected_at": _iso(candidate["collected_at"]),
            "confidence": schema.CONFIDENCE_ORPHAN,
            "x": 0.0,
            "y": float(level),
            "label": schema.node_label(name, None, orphan=True),
        })
        edges.append({
            "a_switch": parent,
            "a_port": candidate["port"],
            "b_switch": next_id,
            "b_port": candidate["remote_port"],
            "collected_at": _iso(candidate["collected_at"]),
            # 孤儿边是它唯一的边，也就是首达边。
            "tree": True,
            # 边只有 high/low（`orphan` 在节点上表达）：对端都没匹配上台账，
            # 这条边按「不可信」记，页面靠节点上的 orphan 画虚线。
            "confidence": schema.CONFIDENCE_LOW,
            "label": schema.edge_label(candidate["port"], candidate["remote_port"]),
        })
        next_id -= 1

    coords = layout(nodes, edges)
    for node in nodes:
        x, y = coords[node["switch_id"]]
        node["x"] = x
        node["y"] = y

    tree_edges = sum(1 for edge in edges if edge["tree"])
    payload = {
        "root": root,
        "hops": hops,
        "generated_at": _iso(now),
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "nodes": len(nodes),
            "edges": len(edges),
            "tree_edges": tree_edges,
            "redundant_edges": len(edges) - tree_edges,
            "orphans": sum(1 for node in nodes if node["confidence"] == schema.CONFIDENCE_ORPHAN),
            "max_hops_reached": max((node["hops_from_root"] for node in nodes), default=0),
            "truncated": truncated,
        },
    }
    return payload


def load(session, root, hops=DEFAULT_HOPS, now: datetime | None = None) -> dict:
    """从库里读三张表再交给 `build()`。**只读，不开事务、不 commit**。"""
    now = now or datetime.utcnow()

    switches = [
        {
            "switch_id": row[0],
            "name": row[1],
            "ip_address": row[2],
            "last_collect_time": row[3],
        }
        for row in session.execute(
            select(Switch.id, Switch.name, Switch.ip_address, Switch.last_collect_time)
        )
    ]

    ports = {
        (row[0], row[1]): row[2]
        for row in session.execute(
            select(SwitchPort.switch_id, SwitchPort.port_ifindex, SwitchPort.port_name)
        )
    }

    links = []
    for row in session.execute(
        select(
            LldpNeighbor.switch_id,
            LldpNeighbor.local_port_ifindex,
            LldpNeighbor.remote_port_id,
            LldpNeighbor.remote_sys_name,
            LldpNeighbor.remote_chassis_id,
            LldpNeighbor.matched_switch_id,
            LldpNeighbor.collected_at,
        )
    ):
        links.append({
            "switch_id": row[0],
            "local_port_ifindex": row[1],
            "port_name": ports.get((row[0], row[1])),
            "remote_port_id": row[2],
            "remote_sys_name": row[3],
            "remote_chassis_id": row[4],
            "matched_switch_id": row[5],
            "collected_at": row[6],
        })

    return build(switches, links, ports, root=root, hops=hops, now=now)
