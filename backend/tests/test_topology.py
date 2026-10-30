"""拓扑推导与 vsdx 导出（V7 §二十四）。

**不连设备、不连达梦**：`topology_service.build()` 是纯函数，六种形态在字面量上各测一遍。
真机库只在交付前冒烟用一次——为这六种形态在达梦里造数据（还得造环、造孤儿、
造过期时刻）成本远高于直接喂一个 dict。

本文件钉的是那些**只看代码看不出来、只看页面会误判**的性质：

- 「选一台叶子」得到长链、「选一台孤立台」得到单点图，**都是预期**（§24.3 / 计划 P-3）。
- 非树边（环/双上联）照画并标 `tree:false`，**不许为了好看藏掉**。
- 口名缺失的边**照画**，标签退化成 `— ↔ xxx`。
- 过期边**降置信度不删**。
- 导出的 vsdx 与契约一一对应（节点数/边数/文本/连接胶点），且**不许有库的调试输出漏到 stdout**。
"""

import contextlib
import io
import os
import tempfile
import unittest
from datetime import datetime, timedelta

from netpulse import topology_schema as schema
from netpulse.errors import ApiError
from netpulse.topology_service import build, clamp_hops, layout

NOW = datetime(2026, 10, 28, 9, 0, 0)
FRESH = NOW - timedelta(minutes=5)
STALE = NOW - timedelta(hours=3)


def switch(switch_id, name=None, ip=None, collected=FRESH):
    return {
        "switch_id": switch_id,
        "name": name or f"SW{switch_id}",
        "ip_address": ip or f"10.0.0.{switch_id}",
        "last_collect_time": collected,
    }


def link(sid, peer, port="GE0/0/1", remote_port="GE0/0/1", collected=FRESH,
         sys_name=None, chassis=None):
    """一行 `lldp_neighbors`。`peer=None` 表示匹配不上的孤儿。"""
    return {
        "switch_id": sid,
        "local_port_ifindex": 1,
        "port_name": port,
        "remote_port_id": remote_port,
        "remote_sys_name": sys_name or f"REMOTE{peer}",
        "remote_chassis_id": chassis or f"chassis-{peer}",
        "matched_switch_id": peer,
        "collected_at": collected,
    }


# 一条 1-2-3 的链 + 4 号孤立 + 2 号上挂一个匹配不上的邻居。
CHAIN = (
    [switch(1), switch(2), switch(3), switch(4)],
    [link(1, 2, "GE0/0/24", "GE0/0/1"), link(2, 3, "GE0/0/2", "GE0/0/2"),
     link(2, None, "GE0/0/9", "GE0/0/9")],
)


class BuildTests(unittest.TestCase):
    def test_root_layers(self):
        switches, links = CHAIN
        data = build(switches, links, {}, root=2, hops=3, now=NOW)
        self.assertEqual(schema.problems(data), [])
        depth = {node["switch_id"]: node["hops_from_root"] for node in data["nodes"] if node["switch_id"] > 0}
        self.assertEqual(depth, {2: 0, 1: 1, 3: 1})
        self.assertEqual(data["stats"]["max_hops_reached"], 1)

    def test_leaf_as_root_becomes_chain_not_error(self):
        """叶子做根：层级树拉成链。**这是预期**，库内 47 台是叶子（计划 P-3）。"""
        switches, links = CHAIN
        data = build(switches, links, {}, root=1, hops=3, now=NOW)
        depth = {node["switch_id"]: node["hops_from_root"] for node in data["nodes"] if node["switch_id"] > 0}
        self.assertEqual(depth[1], 0)
        self.assertEqual(depth[2], 1)
        self.assertEqual(depth[3], 2)
        # 长链的判据：根只有 1 条边，页面据此给「这台像接入层」的提示。
        root_edges = [edge for edge in data["edges"] if data["root"] in (edge["a_switch"], edge["b_switch"])]
        self.assertEqual(len(root_edges), 1)

    def test_isolated_root_returns_single_node(self):
        """孤立台做根：只返回 1 个节点，**不是报错**（库内 362/818 实测如此）。"""
        switches, links = CHAIN
        data = build(switches, links, {}, root=4, hops=3, now=NOW)
        self.assertEqual(schema.problems(data), [])
        self.assertEqual(data["stats"]["nodes"], 1)
        self.assertEqual(data["stats"]["edges"], 0)
        self.assertEqual(data["nodes"][0]["switch_id"], 4)

    def test_missing_port_name_keeps_edge(self):
        """口名取不到 → 标签退化，**边照画**（136 条已匹配行里只有 114 条能解析）。"""
        switches = [switch(1), switch(2)]
        links = [link(1, 2, port=None, remote_port="GE0/0/5")]
        data = build(switches, links, {}, root=1, hops=3, now=NOW)
        self.assertEqual(len(data["edges"]), 1)
        edge = data["edges"][0]
        self.assertIsNone(edge["a_port"])
        self.assertEqual(edge["label"], f"{schema.PORT_PLACEHOLDER} ↔ GE0/0/5")

    def test_stale_edge_kept_with_low_confidence(self):
        """过期边降置信度，**不删除**——「没采到」不等于「没这条线」。"""
        switches = [switch(1), switch(2, collected=STALE)]
        links = [link(1, 2, collected=STALE)]
        data = build(switches, links, {}, root=1, hops=3, now=NOW)
        self.assertEqual(len(data["edges"]), 1)
        self.assertEqual(data["edges"][0]["confidence"], schema.CONFIDENCE_LOW)
        stale_node = [node for node in data["nodes"] if node["switch_id"] == 2][0]
        self.assertEqual(stale_node["confidence"], schema.CONFIDENCE_LOW)

    def test_cycle_non_tree_edge_kept(self):
        """环 / 双上联：非树边照画并标 `tree:false`。**藏掉会误导**（§24.3）。

        1-2、2-3、3-1 三条边从 1 出发：1-2、2-3 是树边，3-1 是那条「多余的」。
        **按「深度差 1」判会把 3-1 也标成树边**（1 与 3 的深度就是差 1），
        所以这里同时钉住「判据必须是 BFS 的父边，不是深度差」。
        """
        switches = [switch(1), switch(2), switch(3)]
        links = [link(1, 2), link(2, 3), link(3, 1)]
        data = build(switches, links, {}, root=1, hops=3, now=NOW)
        self.assertEqual(len(data["edges"]), 3)
        tree = [edge for edge in data["edges"] if edge["tree"]]
        redundant = [edge for edge in data["edges"] if not edge["tree"]]
        self.assertEqual(len(tree), 2)
        self.assertEqual(len(redundant), 1)
        self.assertEqual(data["stats"]["redundant_edges"], 1)

    def test_orphan_neighbour_is_dashed_leaf(self):
        """匹配不上的邻居画成孤儿叶子，**不静默丢弃**（§24.3）。"""
        switches, links = CHAIN
        data = build(switches, links, {}, root=2, hops=3, now=NOW)
        orphans = [node for node in data["nodes"] if node["confidence"] == schema.CONFIDENCE_ORPHAN]
        self.assertEqual(len(orphans), 1)
        self.assertEqual(orphans[0]["switch_id"], -1)
        self.assertIsNone(orphans[0]["ip_address"])
        self.assertIn("未匹配", orphans[0]["label"])
        # 孤儿边仍然要说清「接在哪个口上」。
        orphan_edge = [edge for edge in data["edges"] if edge["b_switch"] == -1][0]
        self.assertEqual(orphan_edge["a_switch"], 2)
        self.assertIn(schema.EDGE_SEP, orphan_edge["label"])

    def test_orphan_not_expanded_beyond_hops(self):
        """孤儿也是「一跳」，跳数用完就不展开。"""
        switches, links = CHAIN
        data = build(switches, links, {}, root=1, hops=1, now=NOW)
        self.assertEqual([node for node in data["nodes"] if node["confidence"] == "orphan"], [])

    def test_orphan_edge_without_remote_port_uses_placeholder(self):
        """孤儿边连对端口名都没有时，标签写 `GE0/0/9 ↔ —`，**边照画**。"""
        switches = [switch(1)]
        links = [link(1, None, port="GE0/0/9", remote_port=None)]
        data = build(switches, links, {}, root=1, hops=3, now=NOW)
        self.assertEqual(len(data["edges"]), 1)
        self.assertEqual(data["edges"][0]["label"], f"GE0/0/9 ↔ {schema.PORT_PLACEHOLDER}")

    def test_two_sides_of_one_link_merge_into_one_edge(self):
        """两端各报一次同一条链路 → 一条边，且**留下口名更全的那份**。"""
        switches = [switch(1), switch(2)]
        links = [link(1, 2, port="GE0/0/24", remote_port=None),
                 link(2, 1, port="GE0/0/1", remote_port="GE0/0/24")]
        data = build(switches, links, {}, root=1, hops=3, now=NOW)
        self.assertEqual(len(data["edges"]), 1)
        edge = data["edges"][0]
        # 保留的是 2 号报的那行：它的两个口名都全。
        self.assertEqual((edge["a_switch"], edge["a_port"], edge["b_port"]), (2, "GE0/0/1", "GE0/0/24"))
        self.assertEqual(edge["label"], "GE0/0/1 ↔ GE0/0/24")

    def test_self_loop_row_ignored(self):
        """设备上报「自己连自己」按脏数据处理，不建自环。"""
        switches = [switch(1)]
        data = build(switches, [link(1, 1)], {}, root=1, hops=3, now=NOW)
        self.assertEqual(data["edges"], [])

    def test_unknown_root_is_404(self):
        """根不在册 = 404。**空图会被读成「拓扑坏了」**。"""
        switches, links = CHAIN
        with self.assertRaises(ApiError) as caught:
            build(switches, links, {}, root=9999, hops=3, now=NOW)
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(caught.exception.message, "topology_root")

    def test_truncated_flag(self):
        switches, links = CHAIN
        self.assertTrue(build(switches, links, {}, root=1, hops=1, now=NOW)["stats"]["truncated"])
        self.assertFalse(build(switches, links, {}, root=1, hops=3, now=NOW)["stats"]["truncated"])

    def test_hops_clamped(self):
        """`hops` 夹紧不报错，上限与 `trunk_path.MAX_HOPS` 同一个值。"""
        self.assertEqual(clamp_hops(99), 8)
        self.assertEqual(clamp_hops(-3), 0)
        self.assertEqual(clamp_hops("2"), 2)
        self.assertEqual(clamp_hops(None), 3)
        switches, links = CHAIN
        self.assertEqual(build(switches, links, {}, root=1, hops=99, now=NOW)["hops"], 8)

    def test_layout_is_deterministic_and_shared(self):
        """同一份输入两次布局必须一模一样。

        **这是「页面与 Visio 共用坐标」的前提**：布局只要有一点不确定性
        （依赖 dict 顺序、依赖集合遍历），同一份数据刷新两次，导出文件和页面就开始漂，
        而两边都不会报错。
        """
        switches, links = CHAIN
        first = build(switches, links, {}, root=2, hops=3, now=NOW)
        second = build(switches, links, {}, root=2, hops=3, now=NOW)
        self.assertEqual(
            [(node["switch_id"], node["x"], node["y"]) for node in first["nodes"]],
            [(node["switch_id"], node["x"], node["y"]) for node in second["nodes"]],
        )
        # 父节点落在子节点之间（tidy-tree 的中点），不是贴着某一侧。
        coords = {node["switch_id"]: node["x"] for node in first["nodes"]}
        self.assertGreaterEqual(coords[2], min(coords.get(1, 0), coords.get(3, 0)))
        self.assertLessEqual(coords[2], max(coords.get(1, 0), coords.get(3, 0)))

    def test_layout_ignores_redundant_edges(self):
        """非树边不参与布局：多接一根线不该让整张图重排。"""
        nodes = [
            {"switch_id": 1, "name": "a", "hops_from_root": 0},
            {"switch_id": 2, "name": "b", "hops_from_root": 1},
            {"switch_id": 3, "name": "c", "hops_from_root": 1},
        ]
        tree_only = [{"a_switch": 1, "b_switch": 2, "tree": True}, {"a_switch": 1, "b_switch": 3, "tree": True}]
        with_redundant = tree_only + [{"a_switch": 2, "b_switch": 3, "tree": False}]
        self.assertEqual(layout(nodes, tree_only), layout(nodes, with_redundant))


class SchemaTests(unittest.TestCase):
    def test_contract_fields_present(self):
        switches, links = CHAIN
        data = build(switches, links, {}, root=2, hops=3, now=NOW)
        for field in schema.TOP_FIELDS:
            self.assertIn(field, data)
        for node in data["nodes"]:
            for field in schema.NODE_FIELDS:
                self.assertIn(field, node)
        for edge in data["edges"]:
            for field in schema.EDGE_FIELDS:
                self.assertIn(field, edge)

    def test_problems_catches_missing_field(self):
        switches, links = CHAIN
        data = build(switches, links, {}, root=2, hops=3, now=NOW)
        broken = dict(data)
        broken["nodes"] = [dict(node) for node in data["nodes"]]
        del broken["nodes"][0]["label"]
        self.assertTrue(any("label" in issue for issue in schema.problems(broken)))

    def test_problems_catches_dangling_edge(self):
        switches, links = CHAIN
        data = build(switches, links, {}, root=2, hops=3, now=NOW)
        data["edges"] = data["edges"] + [dict(data["edges"][0], b_switch=4242)]
        self.assertTrue(any("b_switch" in issue for issue in schema.problems(data)))

    def test_orphan_label_says_unmatched(self):
        self.assertEqual(schema.node_label("X", None, orphan=True), "X\n未匹配")
        self.assertEqual(schema.node_label("X", None), "X\nIP 未知")
        self.assertEqual(schema.node_label("X", "1.1.1.1"), "X\n1.1.1.1")

    def test_layout_block_validation(self):
        """layout 块的校验：source 错 / positions 形状错要报出来；合法要通过。"""
        switches, links = CHAIN
        data = build(switches, links, {}, root=2, hops=3, now=NOW)

        self.assertEqual(schema.problems(data), [])  # 无 layout 块 = 合法（现状路径）

        data["layout"] = {"source": "calibrated", "positions": {"1": [1.0, 2.0]}}
        self.assertEqual([i for i in schema.problems(data) if "layout" in i], [])

        data["layout"] = {"source": "auto", "positions": {}}
        self.assertTrue(any("source" in i for i in schema.problems(data)))

        data["layout"] = {"source": "calibrated", "positions": {"1": [1.0]}}
        self.assertTrue(any("positions" in i for i in schema.problems(data)))

    def test_calibrated_positions_tolerates_json_keys(self):
        """positions 的键 JSON 侧是字符串、Python 侧是 int，两种都收；坏条目跳过不抛。"""
        payload = {"layout": {"source": "calibrated", "positions": {
            "7": [1.5, 2.5], 11: [3.5, 4.5], "bad": "x", "9": None,
        }}}
        self.assertEqual(schema.calibrated_positions(payload),
                         {7: (1.5, 2.5), 11: (3.5, 4.5)})
        self.assertEqual(schema.calibrated_positions({}), {})
        self.assertEqual(schema.calibrated_positions({"layout": "x"}), {})


class ExportTests(unittest.TestCase):
    """vsdx 导出。**库的调试输出必须被压住**（计划 D2 / 门禁 G4）。"""

    def setUp(self):
        try:
            import vsdx  # noqa: F401
        except ImportError:  # pragma: no cover - 轮子没进 vendor 时跳过
            self.skipTest("vsdx 未安装（vendor/wheels 里应有 vsdx-0.6.1）")

    def test_filename_is_numeric_only(self):
        from netpulse.topology_export import export_filename

        self.assertEqual(export_filename(111, 3), "topology-111-3.vsdx")

    def test_render_roundtrip(self):
        """导出 → 回读：节点数 / 边数 / 文本 / 连接胶点与契约一致。"""
        import vsdx

        from netpulse.topology_export import render

        switches = [switch(1), switch(2), switch(3)]
        links = [link(1, 2, "GE0/0/24", "GE0/0/1"), link(2, 3, "GE0/0/2", "GE0/0/2"),
                 link(2, None, "GE0/0/9", None)]
        data = build(switches, links, {}, root=1, hops=3, now=NOW)

        body = render(data)
        self.assertTrue(body.startswith(b"PK"), "vsdx 是 OPC zip")

        handle, path = tempfile.mkstemp(suffix=".vsdx")
        os.close(handle)
        try:
            with open(path, "wb") as stream:
                stream.write(body)
            with contextlib.redirect_stdout(io.StringIO()):
                with vsdx.VisioFile(path) as book:
                    page = book.pages[0]
                    shapes = list(page.all_shapes)
                    texts = [(item.text or "") for item in shapes]
                    connectors = [item for item in shapes if "↔" in (item.text or "")]
                    glued = [item for item in connectors if list(getattr(item, "connects", []) or [])]
                    connect_tags = ""
                    for name, value in book.zip_file_contents.items():
                        if name.endswith("page1.xml"):
                            raw = value.getvalue() if hasattr(value, "getvalue") else value
                            connect_tags = raw.decode("utf-8", "replace")
        finally:
            os.unlink(path)

        # 节点文本：**逐个标签比对**，不数「含换行的文本有几个」——
        # 复制出来的 master 形状自身带子形状，`all_shapes` 会把同一个标签数两遍。
        node_labels = {node["label"] for node in data["nodes"]}
        edge_labels = {edge["label"] for edge in data["edges"]}
        found_nodes = {text for text in texts if text in node_labels}
        self.assertEqual(found_nodes, node_labels)
        self.assertEqual({item.text for item in connectors}, edge_labels)
        self.assertEqual(len(connectors), len(data["edges"]))
        # **一根都不能掉胶点**：没胶点的线在 Visio 里是浮着的，挪一下节点就脱开。
        self.assertEqual(len(glued), len(data["edges"]))
        self.assertIn("<ns0:Connect", connect_tags)

    def test_render_does_not_leak_library_stdout(self):
        """库在活跃路径上有约 20 处裸 `print()`。**导出一次不许往 stdout 写一个字**。

        这不是洁癖：后端日志被这些调试行灌满之后，真正的报错就看不见了。
        """
        from netpulse.topology_export import render

        switches = [switch(1), switch(2)]
        links = [link(1, 2)]
        data = build(switches, links, {}, root=1, hops=3, now=NOW)

        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            render(data)
        self.assertEqual(captured.getvalue().strip(), "")

    def test_render_rejects_broken_contract(self):
        from netpulse.topology_export import render

        with self.assertRaises(ValueError):
            render({"root": 1, "hops": 3, "nodes": [], "edges": []})

    def test_package_is_valid_opc(self):
        """**Visio 2016 打不开「重复 Override」的包**，只报「文件已损坏」。

        库的 `Connect.create()` 每画一根线就往 `[Content_Types].xml` 加一份同样的
        `<Override>`、往 `document.xml.rels` 加一条同样的 masters 关系，都不判重。
        本机一份 31 根线的导出实测重复 32 次；本机 Visio 自己存的 4 份 .vsdx 重复项为 0。
        所以这里钉的是：**导出物的每个 PartName 只能有一个 Override**。
        """
        import collections
        import re
        import zipfile

        from netpulse.topology_export import package_problems, render

        switches = [switch(index) for index in range(1, 9)]
        links = [link(index, index + 1, f"GE0/0/{index}", f"GE0/0/{index + 1}") for index in range(1, 8)]
        data = build(switches, links, {}, root=1, hops=5, now=NOW)

        body = render(data)
        self.assertEqual(package_problems(body), [])

        book = zipfile.ZipFile(io.BytesIO(body))
        content_types = book.read("[Content_Types].xml").decode("utf-8")
        overrides = re.findall(r'PartName="([^"]+)"', content_types)
        duplicated = [name for name, count in collections.Counter(overrides).items() if count > 1]
        self.assertEqual(duplicated, [])

        rels = book.read("visio/_rels/document.xml.rels").decode("utf-8")
        targets = re.findall(r'Target="([^"]+)"', rels)
        self.assertEqual([name for name, count in collections.Counter(targets).items() if count > 1], [])

    def test_page_carries_no_template_leftovers(self):
        """成品页上**只有**我们画的节点与连线，一个不多。

        模板页自带 2 个母本形状（1 交换机 + 1 连接线），渲染前必须清掉。模具化后
        节点是**组形状**（每个交换机带子形状），所以数形状必须数**顶层**——
        `<ns0:Shape ID=` 的全文计数会把组内子形状一起数进去（3 节点 × 5 + 2 连线 = 17）。
        """
        import xml.etree.ElementTree as ET
        import zipfile

        from netpulse.topology_export import render

        switches = [switch(1), switch(2), switch(3)]
        links = [link(1, 2), link(2, 3, "GE0/0/2", "GE0/0/2")]
        data = build(switches, links, {}, root=1, hops=3, now=NOW)

        raw = zipfile.ZipFile(io.BytesIO(render(data))).read("visio/pages/page1.xml").decode("utf-8")
        namespace = "{http://schemas.microsoft.com/office/visio/2012/main}"
        root = ET.fromstring(raw)
        shapes_tag = root.find(f"{namespace}Shapes")
        top_level = shapes_tag.findall(f"{namespace}Shape") if shapes_tag is not None else []
        self.assertEqual(len(top_level), len(data["nodes"]) + len(data["edges"]))
        for leftover in ("RECTANGLE", "CONNECTED_SHAPE", "STRAIGHT_CONNECTOR",
                         "CURVED_CONNECTOR", "CIRCLE", "LINE"):
            self.assertNotIn(leftover, raw)
        # 矩形母版还背着两行「形状数据」示例，别让它们出现在用户的形状数据面板里。
        self.assertNotIn('N="Property"', raw)

    def _page1_parts(self, body):
        """解析导出包的 page1.xml，返回 (namespace, 顶层形状, Connect 行)。"""
        import xml.etree.ElementTree as ET
        import zipfile

        raw = zipfile.ZipFile(io.BytesIO(body)).read("visio/pages/page1.xml")
        namespace = "{http://schemas.microsoft.com/office/visio/2012/main}"
        root = ET.fromstring(raw)
        shapes_tag = root.find(f"{namespace}Shapes")
        tops = shapes_tag.findall(f"{namespace}Shape") if shapes_tag is not None else []
        connects = root.find(f"{namespace}Connects")
        return namespace, tops, (list(connects) if connects is not None else [])

    def _switch_id_of(self, namespace, shape) -> int:
        """读形状上不可见的 User.switchId 行（导入匹配的机器可读标记）。"""
        for section in shape.findall(f"{namespace}Section"):
            if section.attrib.get("N") != "User":
                continue
            for row in section.findall(f"{namespace}Row"):
                if row.attrib.get("N") != "switchId":
                    continue
                for cell in row.findall(f"{namespace}Cell"):
                    if cell.attrib.get("N") == "Value":
                        return int(cell.attrib.get("V"))
        raise AssertionError("交换机形状缺 User.switchId 行")

    def test_nodes_carry_user_switch_id(self):
        """每个交换机形状带不可见 User.switchId——上传校准版面时靠它精确匹配。"""
        from netpulse.topology_export import render

        switches = [switch(7), switch(11), switch(23)]
        links = [link(7, 11), link(11, 23)]
        data = build(switches, links, {}, root=7, hops=3, now=NOW)

        namespace, tops, _ = self._page1_parts(render(data))
        groups = [item for item in tops if item.attrib.get("Master") == "2"]
        self.assertEqual(sorted(self._switch_id_of(namespace, item) for item in groups),
                         [7, 11, 23])

    def test_render_uses_calibrated_positions(self):
        """契约带 layout 块 → 坐标直接用基线英寸值（§24.2 修订：校准优先）。

        基线是绝对英寸，导出会整体平移让内容落进页边距——**相对位置不变**，
        所以这里断言的是两台之间的坐标差，不是绝对值。
        """
        from netpulse.topology_export import render

        switches = [switch(1), switch(2)]
        links = [link(1, 2)]
        data = build(switches, links, {}, root=1, hops=3, now=NOW)
        data["layout"] = {
            "source": "calibrated",
            "positions": {"1": [3.25, 7.5], "2": [8.75, 7.5]},  # 横向差 5.5 英寸
        }

        namespace, tops, _ = self._page1_parts(render(data))
        groups = [item for item in tops if item.attrib.get("Master") == "2"]
        positions = {}
        for item in groups:
            cells = {cell.attrib.get("N"): cell.attrib.get("V")
                     for cell in item.findall(f"{namespace}Cell")}
            positions[self._switch_id_of(namespace, item)] = (float(cells["PinX"]), float(cells["PinY"]))
        self.assertEqual(len(positions), 2)
        dx = positions[2][0] - positions[1][0]
        dy = positions[2][1] - positions[1][1]
        self.assertAlmostEqual(dx, 5.5, places=4)
        self.assertAlmostEqual(dy, 0.0, places=4)

    def test_connector_triggers_target_page_shapes(self):
        """连接线的胶接公式与 Connect 行必须指向**本页**的节点形状。

        公式里的 Sheet.N 指向已删除的形状 = Visio 里浮着的死线，拖节点不跟随。
        """
        import re

        from netpulse.topology_export import render

        switches = [switch(1), switch(2), switch(3)]
        links = [link(1, 2), link(2, 3, "GE0/0/2", "GE0/0/2")]
        data = build(switches, links, {}, root=1, hops=3, now=NOW)

        namespace, tops, connect_rows = self._page1_parts(render(data))
        node_ids = {item.attrib.get("ID") for item in tops if item.attrib.get("Master") == "2"}
        connectors = [item for item in tops if item.attrib.get("Master") == "4"]
        self.assertEqual(len(connectors), len(data["edges"]))
        for connector in connectors:
            cells = {cell.attrib.get("N"): cell
                     for cell in connector.findall(f"{namespace}Cell")}
            for name in ("BegTrigger", "EndTrigger"):
                formula = cells[name].attrib.get("F") or ""
                match = re.search(r"Sheet\.(\d+)!", formula)
                self.assertIsNotNone(match, f"{name} 公式没有形状引用: {formula!r}")
                self.assertIn(match.group(1), node_ids)
        self.assertEqual(len(connect_rows), 2 * len(data["edges"]))
        for row in connect_rows:
            self.assertIn(row.attrib.get("ToSheet"), node_ids)

    def test_sanitizer_repairs_duplicate_parts(self):
        """把重复项塞进一个最小包，自检要报出来，修复后要干净。"""
        import zipfile

        from netpulse.topology_export import _sanitize_package, package_problems

        content_types = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/visio/masters/masters.xml" ContentType="application/vnd.ms-visio.masters+xml"/>'
            '<Override PartName="/visio/masters/masters.xml" ContentType="application/vnd.ms-visio.masters+xml"/>'
            "</Types>"
        )
        rels = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/masters"'
            ' Target="masters/masters.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.microsoft.com/visio/2010/relationships/masters"'
            ' Target="masters/masters.xml"/>'
            "</Relationships>"
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as book:
            book.writestr("[Content_Types].xml", content_types)
            book.writestr("visio/masters/masters.xml", "<Masters/>")
            book.writestr("visio/_rels/document.xml.rels", rels)
        broken = buffer.getvalue()

        self.assertEqual(len(package_problems(broken)), 2)
        self.assertEqual(package_problems(_sanitize_package(broken)), [])


class RouteTests(unittest.TestCase):
    def test_topology_routes_registered(self):
        """三条路由必须在，且**不进 §8.3 对外清单**（`/api/v1/external/...`）。"""
        import os as _os

        from cryptography.fernet import Fernet

        from netpulse.httpapi import create_app
        from netpulse.stores import FileReplicaStore, MemoryNonce

        key = Fernet.generate_key()
        app = create_app(
            engine=object(),
            nonce=MemoryNonce(),
            replicas=FileReplicaStore(_os.devnull),
            master_keys=[Fernet(key)],
            master_raw=key,
        )
        paths = {getattr(route, "path", "") for route in app.routes}
        self.assertIn("/api/v1/topology", paths)
        self.assertIn("/api/v1/topology/export.vsdx", paths)
        self.assertIn("/api/v1/topology/schema", paths)
        self.assertFalse(any(path.startswith("/api/v1/external") and "topology" in path for path in paths))


if __name__ == "__main__":
    unittest.main()
