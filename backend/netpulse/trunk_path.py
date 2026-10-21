"""上联路径与预检合成。放行判据在 `vlan_egress`，这里只做图与三态合并。

★ **2026-10-21：放行判据模块 `vlan_egress` 已随 `isolate_vlan` 退场删掉**，
而这个模块**原来唯一的生产调用方就是隔离 VLAN 的预检服务**（`precheck_service`）。
所以它现在是**没有生产调用方**的模块——**留着是因为它属于 §二十一（上联 trunk 追加 VLAN）**，
那条路径（三期）要用同一套「等长最短路 + 每一跳查放行」的判据。
**现在它的 `edge_verdicts` 只能由外部注入**（`vlan_egress` 没了就没有默认来源了），
所以 `uplink_plan` 不给 `edge_verdicts` 时一律返回 `unknown / egress_unsampled`——
**这个默认值不要改成 `pass`**（见下面 `uplink_plan` 的说明）。
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta

MAX_HOPS = 8
FRESH = timedelta(minutes=60)


def uplink_plan(edges, start: int, holders: set[int], *, now: datetime,
                max_hops: int = MAX_HOPS, edge_verdicts: dict | None = None) -> dict:
    """`edges` 是 `(src, dst, collected_at)`。等长最短路都保留。

    起点自己已有该 VLAN、且没有别的持有者：本机隔离，预检 `pass`。
    存在远端时，路径要从 LLDP 边算出来；**放行与否由 `edge_verdicts` 给**，
    形如 `{(src, dst): "pass"|"fail"|"unknown"}`（来源见 `vlan_egress`）。

    不给 `edge_verdicts` 时保持原行为：`unknown / egress_unsampled`。
    **这个默认值不要改成 `pass`**——「没去读」和「读到了都放行」
    在库里是同一个 `precheck_status` 值，改了就再也分不出来。
    """
    fresh = []
    for src, dst, collected_at in edges:
        if collected_at is None:
            continue
        moment = collected_at
        current = now
        if moment.tzinfo is None and current.tzinfo is not None:
            current = current.replace(tzinfo=None)
        if current - moment <= FRESH:
            fresh.append((src, dst))
    remotes = set(holders) - {start}
    if not remotes:
        return {"precheck": "pass", "reason": "local_only", "paths": []}
    paths = _shortest(fresh, start, remotes, max_hops)
    if paths is None:
        return {"precheck": "fail", "reason": "no_path_or_too_long", "paths": []}
    if edge_verdicts is None:
        return {"precheck": "unknown", "reason": "egress_unsampled", "paths": paths}
    verdict = verdict_of_paths(paths, edge_verdicts)
    verdict["paths"] = paths
    return verdict


def verdict_of_paths(paths, edge_verdicts) -> dict:
    """把每条边上的三态合成整条预检的状态。

    `paths` 是等长最短路上联，每个元素是节点序列；
    `edge_verdicts[(src, dst)] = "pass"|"fail"|"unknown"`。

    **fail > unknown > pass**：等长的两条都要放行（§5.5 第 2 条），
    所以任何一条边确定不放行就足以判 `fail`；否则只要有一条边没读到就是
    `unknown`；全都读到且都放行才是 `pass`。

    缺边的默认值是 `unknown` 而不是 `pass`：**没读到不等于放行**。
    """
    if not paths:
        return {"precheck": "unknown", "reason": "no_paths"}
    unknown_edge = None
    for path in paths:
        for src, dst in zip(path, path[1:]):
            status = edge_verdicts.get((src, dst), "unknown")
            if status == "fail":
                return {"precheck": "fail", "reason": "edge_not_egress",
                        "edge": [src, dst]}
            if status != "pass" and unknown_edge is None:
                unknown_edge = [src, dst]
    if unknown_edge is not None:
        return {"precheck": "unknown", "reason": "edge_unread",
                "edge": unknown_edge}
    return {"precheck": "pass", "reason": "egress_all_pass"}



def _shortest(edges, start: int, goals: set[int], max_hops: int):
    graph: dict[int, list[int]] = {}
    for src, dst in edges:
        graph.setdefault(src, []).append(dst)
    queue = deque([(start, [start])])
    seen_depth = {start: 0}
    found = []
    best = None
    while queue:
        node, path = queue.popleft()
        depth = len(path) - 1
        if best is not None and depth > best:
            break
        if node in goals and node != start:
            found.append(path)
            best = depth
            continue
        if depth >= max_hops:
            continue
        for nxt in graph.get(node, []):
            if nxt in path:
                continue
            nd = depth + 1
            if nxt in seen_depth and seen_depth[nxt] < nd:
                continue
            seen_depth[nxt] = nd
            queue.append((nxt, path + [nxt]))
    if not found:
        return None
    if any(len(path) - 1 > max_hops for path in found):
        return None
    return found
