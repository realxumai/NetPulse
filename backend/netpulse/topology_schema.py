"""拓扑数据契约（V7 §24.4）。**页面与 Visio 导出共用这一份**。

为什么单独一个模块，而不是写在 `topology_service` 里：这份契约有**三个消费方**——
推导服务产出、`app.js` 渲染、`topology_export` 画 vsdx。任何一侧私自加字段或改口径，
另一侧就静默画错，而且**不会有任何测试报错**（页面只是少显示一列，导出只是少一根线）。
把它钉成常量 + `problems()` 自检，三边都对着同一张表。

## 相对 V7 §24.4 的两处**加字段**（都是加法，不改原有语义）

1. `nodes[].x` / `nodes[].y`：**共用坐标**（格点，`y` = 距根的跳数，`x` = 层内位置，可为半格）。
   加它的理由就是 §24.2「布局」那行定的案——「页面与 Visio **共用同一份坐标**」。
   坐标若由前端自己算，Visio 侧没有同一套布局引擎，两边必然画出两张不一样的图。
   现在后端算一次、随契约下发，页面只负责把格点乘成像素、Visio 乘成英寸。
2. `nodes[].label` / `edges[].label`：**共用显示文本**。同一条理由——节点两行文本
   （名称 + IP）和边文本（`本端口 ↔ 对端口`）若一边拼一次，退化规则（口名缺失写 `—`）
   就要维护两遍，改一处漏一处。文本由后端出，页面与导出**原样使用**。
3. `edges[].confidence`：计划 §三 阶段 B 的验收项「过期边 → `confidence:"low"`，**不删除**」
   要求边也带置信度，而 §24.4 的原文只给了节点的 `confidence`。取 `high|low` 两值
   （边的 `orphan` 语义由**节点的** `confidence` 表达，边上重复一遍没有新信息）。

## 孤儿节点的 `switch_id` 为什么是负数

`matched_switch_id` 匹配不上的邻居（§24.3「孤儿」）在 `switches` 表里**没有行**，
但图上要画成虚线叶子。契约里 `switch_id` 是整型，所以用**负数合成 id**
（-1、-2、…，按 `remote_sys_name` / `remote_chassis_id` 排序后顺序发号，
同一批数据的编号稳定）。真实交换机 id 都是正数，不会撞号。
`confidence == "orphan"` 是它唯一的身份标记——**不要靠 `switch_id < 0` 判断**，
那是实现细节；判断一律看 `confidence`。
"""

from __future__ import annotations

TOP_FIELDS = ("root", "hops", "generated_at", "nodes", "edges", "stats")
NODE_FIELDS = (
    "switch_id", "name", "ip_address", "hops_from_root",
    "collected_at", "confidence", "x", "y", "label",
)
EDGE_FIELDS = (
    "a_switch", "a_port", "b_switch", "b_port",
    "collected_at", "tree", "confidence", "label",
)
STATS_FIELDS = (
    "nodes", "edges", "tree_edges", "redundant_edges",
    "orphans", "max_hops_reached", "truncated",
)

CONFIDENCE_HIGH = "high"
CONFIDENCE_LOW = "low"
CONFIDENCE_ORPHAN = "orphan"
NODE_CONFIDENCE_VALUES = (CONFIDENCE_HIGH, CONFIDENCE_LOW, CONFIDENCE_ORPHAN)
EDGE_CONFIDENCE_VALUES = (CONFIDENCE_HIGH, CONFIDENCE_LOW)

# 口名取不到时边标签里用的占位符。**不是空串**：空串在页面上是一根没有标注的线，
# 看着像「这两台之间没有接口概念」，而实际是「接口名没采到」。见计划 §三 阶段 B1。
PORT_PLACEHOLDER = "—"

# 节点两行文本与边文本的分隔符。页面（vis-network 的 label 认 `\n`）与
# Visio（`shape.text` 的换行）都认这一个字符。
LABEL_SEP = "\n"
EDGE_SEP = " ↔ "

# 校准版面块（2026-10-30 增量，§24.2「共用坐标」的修订：人工在 Visio 里整理过版面
# 并上传回写后，`layout` 块才出现；没有它，坐标就是纯算法格点）。
# positions 的键是 switch_id（JSON 侧为字符串），值是 [x_in, y_in] **英寸**——
# Visio 的原生单位，导出直接用、页面乘一个像素系数，不再经过格点换算。
LAYOUT_SOURCE_CALIBRATED = "calibrated"
LAYOUT_FIELDS = ("source", "positions")


def node_label(name, ip_address, *, orphan: bool = False) -> str:
    """节点两行文本：名称 / IP。**页面与 Visio 都直接用这个函数的输出**。

    孤儿节点没有 IP（本来就没匹配上台账），第二行写「未匹配」而不是留空——
    留空会让它在图上和一台「没填 IP 的交换机」长得一样。
    """
    if ip_address:
        return f"{name}{LABEL_SEP}{ip_address}"
    return f"{name}{LABEL_SEP}{'未匹配' if orphan else 'IP 未知'}"


def edge_label(a_port, b_port) -> str:
    """边文本：`本端口 ↔ 对端口`。取不到的写 `—`，**线照画**。"""
    return f"{a_port or PORT_PLACEHOLDER}{EDGE_SEP}{b_port or PORT_PLACEHOLDER}"


def calibrated_positions(payload) -> dict:
    """`payload["layout"]["positions"]` → `{int switch_id: (x_in, y_in)}`。

    键在 JSON 侧是字符串（JSON 对象键只能是字符串）、Python 侧是 int，两种都收。
    解析不了的条目**跳过不抛**：调用方对缺坐标的节点回落算法布局；
    严格校验是 `problems()` 的事，这里只管把能用的坐标掏出来。
    """
    layout = payload.get("layout") if isinstance(payload, dict) else None
    if not isinstance(layout, dict):
        return {}
    raw = layout.get("positions")
    if not isinstance(raw, dict):
        return {}
    result: dict = {}
    for key, value in raw.items():
        try:
            result[int(key)] = (float(value[0]), float(value[1]))
        except (TypeError, ValueError, IndexError, KeyError):
            continue
    return result


def problems(payload) -> list[str]:
    """契约自检，返回问题清单（空列表 = 通过）。

    给三处用：单测、导出前置、页面接口自检。**不抛异常**——调用方决定是断言失败
    还是拒绝导出，模块不替它选。
    """
    issues: list[str] = []
    if not isinstance(payload, dict):
        return ["payload 不是对象"]
    for field in TOP_FIELDS:
        if field not in payload:
            issues.append(f"缺顶层字段 {field}")
    if issues:
        return issues

    nodes = payload.get("nodes") or []
    edges = payload.get("edges") or []
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return ["nodes / edges 不是数组"]

    ids = []
    for index, node in enumerate(nodes):
        missing = [f for f in NODE_FIELDS if f not in node]
        if missing:
            issues.append(f"nodes[{index}] 缺字段 {missing}")
            continue
        ids.append(node["switch_id"])
        if node["confidence"] not in NODE_CONFIDENCE_VALUES:
            issues.append(f"nodes[{index}].confidence={node['confidence']!r} 不在枚举里")
        if not isinstance(node["hops_from_root"], int) or node["hops_from_root"] < 0:
            issues.append(f"nodes[{index}].hops_from_root 不是非负整数")
        if not isinstance(node["x"], (int, float)) or not isinstance(node["y"], (int, float)):
            issues.append(f"nodes[{index}] 的 x/y 不是数字")
        if node["confidence"] == CONFIDENCE_ORPHAN and not node["switch_id"] < 0:
            issues.append(f"nodes[{index}] 是孤儿却没有合成 id（switch_id={node['switch_id']}）")

    if len(set(ids)) != len(ids):
        issues.append("nodes 里有重复的 switch_id")

    known = set(ids)
    for index, edge in enumerate(edges):
        missing = [f for f in EDGE_FIELDS if f not in edge]
        if missing:
            issues.append(f"edges[{index}] 缺字段 {missing}")
            continue
        if edge["confidence"] not in EDGE_CONFIDENCE_VALUES:
            issues.append(f"edges[{index}].confidence={edge['confidence']!r} 不在枚举里")
        if not isinstance(edge["tree"], bool):
            issues.append(f"edges[{index}].tree 不是布尔")
        for side in ("a_switch", "b_switch"):
            if edge[side] not in known:
                issues.append(f"edges[{index}].{side}={edge[side]} 不在 nodes 里")
        if edge["a_switch"] == edge["b_switch"]:
            issues.append(f"edges[{index}] 是自环")

    stats = payload.get("stats") or {}
    for field in STATS_FIELDS:
        if field not in stats:
            issues.append(f"stats 缺 {field}")

    if "layout" in payload:
        layout = payload["layout"]
        if not isinstance(layout, dict):
            issues.append("layout 不是对象")
        else:
            if layout.get("source") != LAYOUT_SOURCE_CALIBRATED:
                issues.append(f"layout.source 必须是 {LAYOUT_SOURCE_CALIBRATED!r}")
            positions = layout.get("positions")
            if not isinstance(positions, dict):
                issues.append("layout.positions 不是对象")
            else:
                for key, value in positions.items():
                    if (not isinstance(value, (list, tuple)) or len(value) != 2
                            or not all(isinstance(v, (int, float)) for v in value)):
                        issues.append(f"layout.positions[{key!r}] 不是 [x_in, y_in] 数字对")
    return issues


def schema_doc() -> dict:
    """把契约导出成一份可读的字段表（`GET /api/v1/topology/schema` 用，也供文档引用）。

    为什么要有这个接口：**页面的属性名与后端字段名是靠约定对齐的**（这个前端没有构建、
    也没有类型检查）。契约一改，前端不会报错，只会静默少显示。给一份可机器读取的
    字段表，至少能让「前后端对不上」这件事有地方查。
    """
    return {
        "top": list(TOP_FIELDS),
        "node": list(NODE_FIELDS),
        "edge": list(EDGE_FIELDS),
        "stats": list(STATS_FIELDS),
        "node_confidence": list(NODE_CONFIDENCE_VALUES),
        "edge_confidence": list(EDGE_CONFIDENCE_VALUES),
        "port_placeholder": PORT_PLACEHOLDER,
        "label_sep": LABEL_SEP,
        "edge_sep": EDGE_SEP,
        "orphan_id": "负数合成 id，身份以 confidence='orphan' 为准",
        "layout": {
            "fields": list(LAYOUT_FIELDS),
            "source": LAYOUT_SOURCE_CALIBRATED,
            "positions": "switch_id → [x_in, y_in]（英寸）；人工校准版面后由服务端叠加，可选",
        },
    }
