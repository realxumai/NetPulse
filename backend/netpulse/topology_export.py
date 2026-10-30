"""拓扑 → `.vsdx` 导出（V7 §24.5；2026-10-30 模具化增量）。**只读**：不碰库、不连设备。

## 这个模块为什么存在

「网络拓扑 → 直接生成 .vsdx」在开源生态里**没有现成实现可整段搬**（§1.6 已留痕）。
`vsdx` 库只提供形状/连线操作，生成管线自写。

## 模具从哪来（2026-10-30 起）

`backend/netpulse/templates/topology-template.vsdx` —— 由
`test/2026-10-30-topology-mold/build_template.py` 从客户提供的《工控网拓扑.vsdx》
一次性生成：单页，页面上只留 **1 个交换机母本 + 1 根动态连接线母本**（文本清空），
全部 16 个微软「基本网络图」模具保留在 `visio/masters/` 里，真实数据已按部件清除。
节点画出来就是参考文件同款的交换机组，不是矩形。

渲染流程：取两个母本引用 → `_clear_template_page()` 清页（母本形状与胶点都不进
成品，与旧版「清 6 个演示形状」是同一条纪律）→ 逐节点 `copy()` + 文本/坐标 →
逐边手工胶接。

## 连线为什么手工胶接，而不是 `Connect.create()`

库的 `Connect.create()` **写死从库自带模板复制直线连接线**，对已有模具的文件会走进
带 `todo` 的坏分支（`connectors.py` 的 "not yet fully implemented" 警告分支）。
所以复制模板的动态连接线母本，自己把它接到两个节点上：

1. 改写 `BegTrigger` / `EndTrigger` 公式（`Sheet.N!` → 目标形状 ID）；
2. 写两条 `<Connect>` 行（`BeginX/FromPart=9`、`EndX/FromPart=12`）；
3. **XForm/XForm1D/LocPin 全套写一致** —— 参考文件实测约定：`Width = EndX − BeginX`
   （**可为负**，92 条里 32 条为负）、`Pin = 中点`、`LocPin = Width/2`。只改 Begin/End
   不改 Pin/LocPin，形状会带着母本旧边的偏移量错位；
4. 几何段替换成 `MoveTo(0,0) → LineTo(W,H)` 两点直线（本地原点 = Begin 点）。
   打开后拖动节点时 `_WALKGLUE` + `ConLineRouteExt=2` 接管，走线变直角。

## 坐标从哪来

**不是这里算的**。`topology_service.layout()` 算好格点坐标随契约下发（`nodes[].x` / `y`），
这里只做「格点 → 英寸」的线性换算。页面做的是同一件事（「格点 → 像素」）。

**校准基线优先（2026-10-30 增量）**：契约里出现可选的 `layout` 块时（人工在 Visio 里
整理过版面并上传回写，V7 §24.2 修订行），坐标直接用 `layout.positions` 的英寸值；
没被基线覆盖的节点整块排在校准区域下方（`REST_GAP` 隔开），两者不重叠。没有基线时
行为与旧版完全一致。

## 踩过的坑，别再踩

1. **库在活跃路径上有约 20 处裸 `print()`**。渲染整段包 `contextlib.redirect_stdout`
   （门禁 G4）；同时**自己的打印要放在静音段外**，否则会连自己一起吞掉。
2. ~~`Media()` 跨盘异常~~ **已不适用**：不再用 `vsdx.Media()`（模板自带母本）。
3. **库生成的包不是合法 OPC**（`Connect.create()` 路径上重复 Override/关系）——本模块
   不再走那条路径，但 `_sanitize_package()` + `package_problems()` 仍保留：**不把
   库吐出来的字节直接给用户**，修完必须自检。
4. **泄漏检查要扫解压后的部件内容**。压缩包字节里搜不到明文，`"IP" in zip_bytes`
   是假阴性（`build_template.py` 2026-10-30 实测踩过）。
5. 节点文本就是契约的 `node["label"]`（两行：名称/IP），**不要另拼格式**——
   `test_render_roundtrip` 逐字比对，页面与导出共用同一份文本函数（§24.2）。
"""

from __future__ import annotations

import collections
import contextlib
import io
import os
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import vsdx
from vsdx.connectors import Connect

from netpulse import topology_schema as schema

_VISIO_NS = "http://schemas.microsoft.com/office/visio/2012/main"
_PKG_RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_CONTENT_TYPES = "[Content_Types].xml"
_NS = f"{{{_VISIO_NS}}}"

# 页面布局（英寸）。格点坐标乘这两个值就是 Visio 坐标。
# 模具化后节点是 0.984×0.984 的图标（master 2 实测），间距给图标留出空隙。
SPACING_X = 2.2
SPACING_Y = 1.7
MARGIN = 0.7
NODE_W = 1.0   # 模板 master 2 实测 0.984，运行时仍会按母本实测，这是兜底
NODE_H = 1.0
# 校准模式下，未被基线覆盖的节点整块排在校准包围盒下方，与基线区隔开这个距离。
REST_GAP = 1.5

# 母本连接线的胶接公式引用别的形状：`_XFTRIGGER(Sheet.N!EventXFMod)`。
_SHEET_RE = re.compile(r"Sheet\.\d+!")

TEMPLATE_FILENAME = "topology-template.vsdx"


def export_filename(root: int, hops: int) -> str:
    """`topology-<root>-<hops>.vsdx`。**只用数字**：文件名进 `Content-Disposition`，
    掺任何用户可控的字符串都要考虑头注入与编码。"""
    return f"topology-{int(root)}-{int(hops)}.vsdx"


def _template_path() -> Path:
    path = Path(__file__).resolve().parent / "templates" / TEMPLATE_FILENAME
    if not path.exists():
        raise RuntimeError(
            f"拓扑模板缺失: {path}。用 test/2026-10-30-topology-mold/build_template.py 生成。"
        )
    return path


def _palette_sources(page):
    """从模板页取两个母本（渲染时会先清页，所以引用在清页前拿）。"""
    found = {}
    shapes_tag = page.xml.find(f"{_NS}Shapes")
    for element in (shapes_tag.findall(f"{_NS}Shape") if shapes_tag is not None else []):
        master = element.attrib.get("Master")
        if master in ("2", "4") and master not in found:
            found[master] = vsdx.Shape(xml=element, parent=shapes_tag, page=page)
    if "2" not in found or "4" not in found:
        raise RuntimeError("拓扑模板页缺母本（需要 master 2=交换机、4=动态连接线）")
    return found["2"], found["4"]


def _shape_extent(switch_src):
    """节点图标尺寸。实例不带本地 Width/Height（继承 master），读 master 兜底常数。"""
    width = switch_src.width or NODE_W
    height = switch_src.height or NODE_H
    return float(width), float(height)


def _strip_shape_data(shape) -> None:
    """删掉形状上的「形状数据」占位行。参考文件的实例可能带着原作者的形状数据，
    用户右键看到的是我们的拓扑，不是别人的备注。"""
    for section in list(shape.xml):
        if section.tag == f"{_NS}Section" and section.attrib.get("N") == "Property":
            shape.xml.remove(section)


def _add_user_switch_id(shape, switch_id: int) -> None:
    """写不可见的 `User.switchId` 行。导入校准版面时优先读它匹配节点，
    文本里的 IP 正则只是兜底（IP 可能被人工改掉，id 不会）。"""
    section = ET.fromstring(
        f'<Section xmlns="{_VISIO_NS}" N="User">'
        f'<Row N="switchId"><Cell N="Value" V="{int(switch_id)}" F="No Formula"/></Row>'
        f"</Section>"
    )
    # Shape 子元素顺序：Cell… Section… Text（Text 必须最后）。
    text_element = shape.xml.find(f"{_NS}Text")
    index = list(shape.xml).index(text_element) if text_element is not None else len(shape.xml)
    shape.xml.insert(index, section)


def _num(value: float) -> str:
    text = f"{value:.6f}"
    return "0.000000" if text == "-0.000000" else text


def _connect_row(connector_id: int, from_cell: str, from_part: int, target_id: int) -> ET:
    return ET.fromstring(
        f'<Connect xmlns="{_VISIO_NS}" FromSheet="{connector_id}" FromCell="{from_cell}" '
        f'FromPart="{from_part}" ToSheet="{target_id}" ToCell="PinX" ToPart="3"/>'
    )


def _straight_geometry(shape, width: float, height: float) -> None:
    """把复制来的几何段换成两点直线。旧段是母本那条边的 NURBS 折线缓存，
    留着会把第一条边画到所有节点上。本地原点 = Begin 点（Pin − LocPin，实测约定）。"""
    for section in list(shape.xml):
        if section.tag == f"{_NS}Section" and section.attrib.get("N") == "Geometry":
            shape.xml.remove(section)
    geometry = ET.fromstring(
        f'<Section xmlns="{_VISIO_NS}" N="Geometry" IX="0">'
        f'<Row T="MoveTo" IX="1"><Cell N="X" V="0"/><Cell N="Y" V="0"/></Row>'
        f'<Row T="LineTo" IX="2"><Cell N="X" V="{_num(width)}"/><Cell N="Y" V="{_num(height)}"/></Row>'
        f"</Section>"
    )
    text_element = shape.xml.find(f"{_NS}Text")
    index = list(shape.xml).index(text_element) if text_element is not None else len(shape.xml)
    shape.xml.insert(index, geometry)


def _connect(page, conn_src, from_shape, to_shape, label: str):
    """复制动态连接线母本并胶接到两个节点上（手工版 Connect.create）。"""
    connector = conn_src.copy(page)
    _strip_shape_data(connector)
    with contextlib.suppress(Exception):
        connector.text = label

    beg = connector.cells.get("BegTrigger")
    end = connector.cells.get("EndTrigger")
    if beg is not None and beg.formula:
        beg.formula = _SHEET_RE.sub(f"Sheet.{from_shape.ID}!", beg.formula)
    if end is not None and end.formula:
        end.formula = _SHEET_RE.sub(f"Sheet.{to_shape.ID}!", end.formula)

    begin_x, begin_y = from_shape.center_x_y
    end_x, end_y = to_shape.center_x_y
    width = end_x - begin_x
    height = end_y - begin_y
    connector.begin_x = begin_x
    connector.begin_y = begin_y
    connector.end_x = end_x
    connector.end_y = end_y
    connector.width = width
    connector.height = height
    # XForm 与 XForm1D 必须自洽（见模块头 §「为什么手工胶接」第 3 条）。
    connector.set_cell_value("PinX", _num((begin_x + end_x) / 2))
    connector.set_cell_value("PinY", _num((begin_y + end_y) / 2))
    connector.set_cell_value("LocPinX", _num(width / 2))
    connector.set_cell_value("LocPinY", _num(height / 2))
    for cell_name, value in (("TxtPinX", width / 2), ("TxtPinY", height / 2)):
        if cell_name in connector.cells:
            connector.set_cell_value(cell_name, _num(value))
    _straight_geometry(connector, width, height)

    page.add_connect(Connect(xml=_connect_row(connector.ID, "BeginX", 9, from_shape.ID), page=page))
    page.add_connect(Connect(xml=_connect_row(connector.ID, "EndX", 12, to_shape.ID), page=page))
    return connector


def _plan_positions(nodes, calibrated: dict, node_w: float, node_h: float):
    """返回 ({switch_id: (x_in, y_in)}, page_w, page_h)。

    无基线（或基线与图中节点零交集）→ 现状算法路径：格点 → 英寸。
    有基线 → 覆盖的节点用基线英寸值；未覆盖的整块按算法格点排在校准包围盒下方。
    """
    grid_x = [node["x"] for node in nodes] or [0.0]
    grid_y = [node["y"] for node in nodes] or [0.0]
    min_gx, min_gy = min(grid_x), min(grid_y)

    covered = {
        node["switch_id"]: calibrated[node["switch_id"]]
        for node in nodes if node["switch_id"] in calibrated
    }
    if not covered:
        span_x = (max(grid_x) - min_gx) * SPACING_X
        span_y = (max(grid_y) - min_gy) * SPACING_Y
        page_w = max(8.5, span_x + node_w + MARGIN * 2)
        page_h = max(11.0, span_y + node_h + MARGIN * 2)
        positions = {
            node["switch_id"]: (
                MARGIN + node_w / 2 + (node["x"] - min_gx) * SPACING_X,
                page_h - MARGIN - node_h / 2 - (node["y"] - min_gy) * SPACING_Y,
            )
            for node in nodes
        }
        return positions, page_w, page_h

    rest = [node for node in nodes if node["switch_id"] not in calibrated]
    base_x = [x for x, _ in covered.values()]
    base_y = [y for _, y in covered.values()]
    positions = dict(covered)
    if rest:
        rest_x = [node["x"] for node in rest]
        rest_y = [node["y"] for node in rest]
        origin_x = min(base_x)
        origin_y = min(base_y) - REST_GAP - (max(rest_y) - min(rest_y)) * SPACING_Y
        for node in rest:
            positions[node["switch_id"]] = (
                origin_x + node_w / 2 + (node["x"] - min(rest_x)) * SPACING_X,
                origin_y + node_h / 2 + (node["y"] - min(rest_y)) * SPACING_Y,
            )

    # 校准坐标是绝对英寸，整体平移让内容落在页边距内（不改变相对位置）。
    all_x = [x for x, _ in positions.values()]
    all_y = [y for _, y in positions.values()]
    shift_x = MARGIN - min(all_x)
    shift_y = MARGIN - min(all_y)
    positions = {sid: (x + shift_x, y + shift_y) for sid, (x, y) in positions.items()}
    page_w = max(8.5, (max(all_x) - min(all_x)) + node_w + MARGIN * 2)
    page_h = max(11.0, (max(all_y) - min(all_y)) + node_h + MARGIN * 2)
    return positions, page_w, page_h


# ---------------------------------------------------------------- 包结构修复
#
# 这两个函数是「库吐出来的字节」到「能给用户的字节」之间的唯一一道关卡，
# 所以既做修复（`_sanitize_package`）也做自检（`package_problems`），两头都留证据。
# （历史教训见模块头第 3 条；判据来自 OPC（ISO/IEC 29500-2）与本机 Visio
# 自己存的 .vsdx 实测形态。）


def _dedupe_children(root, tag: str, key) -> int:
    """按 `key(elem)` 去重，保留首次出现，返回删掉的个数。"""
    seen = set()
    removed = 0
    for element in list(root):
        if element.tag != tag:
            continue
        marker = key(element)
        if marker in seen:
            root.remove(element)
            removed += 1
        else:
            seen.add(marker)
    return removed


def _localname(element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _override_key(element):
    # OPC 的部件名不区分大小写。
    return (element.attrib.get("PartName") or "").casefold()


def _relationship_key(element):
    return (element.attrib.get("Type") or "", element.attrib.get("Target") or "")


def _sanitize_part(name: str, raw: bytes) -> bytes:
    if name == _CONTENT_TYPES:
        root = ET.fromstring(raw)
        if not _dedupe_children(root, f"{{{_CONTENT_TYPES_NS}}}Override", _override_key):
            return raw
        # 用默认命名空间输出，跟 Visio 自己存的文件一致（库原来吐的是 `ns0:` 前缀）。
        ET.register_namespace("", _CONTENT_TYPES_NS)
        return _to_bytes(root)
    if name.endswith(".rels"):
        root = ET.fromstring(raw)
        if not _dedupe_children(root, f"{{{_PKG_RELS_NS}}}Relationship", _relationship_key):
            return raw
        ET.register_namespace("", _PKG_RELS_NS)
        return _to_bytes(root)
    return raw


def _to_bytes(root) -> bytes:
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def _sanitize_package(data: bytes) -> bytes:
    """擦掉库留下的重复项。顺带把命名空间前缀改成 Visio 自己的写法。"""
    source = zipfile.ZipFile(io.BytesIO(data))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            target.writestr(name, _sanitize_part(name, source.read(name)))
    return buffer.getvalue()


def _part_names(data: bytes) -> set:
    return {name.casefold() for name in zipfile.ZipFile(io.BytesIO(data)).namelist()}


def _resolve(rels_name: str, target: str) -> str:
    """`visio/_rels/document.xml.rels` + `masters/masters.xml` → `visio/masters/masters.xml`。

    包根上的 `_rels/.rels` 没有前缀目录，关系目标是相对包根的，得单独认一下。
    """
    if rels_name.startswith("_rels/"):
        base = ""
    else:
        base = rels_name.rsplit("/_rels/", 1)[0]
    parts = [segment for segment in base.split("/") if segment]
    for segment in target.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if parts:
                parts.pop()
            continue
        parts.append(segment)
    return "/".join(parts)


def package_problems(data: bytes) -> list:
    """包结构自检，返回人话问题列表（空列表 = 合规）。

    每个 PartName 只能有一个 `<Override>`；同一部件内关系 Id 唯一；
    同一 (Type, Target) 不重复；每个部件都要能查到 ContentType；关系目标必须真实存在。
    重复项按「PartName × 次数」聚合报一行。
    """
    problems = []
    try:
        book = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return ["不是 zip 包"]
    names = _part_names(data)
    if _CONTENT_TYPES.casefold() not in names:
        return ["缺少 [Content_Types].xml"]

    content_types = ET.fromstring(book.read(_CONTENT_TYPES))
    defaults = set()
    overrides = {}
    seen_overrides = collections.Counter()
    for element in content_types:
        local = _localname(element)
        if local == "Default":
            defaults.add((element.attrib.get("Extension") or "").casefold())
        elif local == "Override":
            part = (element.attrib.get("PartName") or "").lstrip("/")
            seen_overrides[part] += 1
            overrides[part.casefold()] = element.attrib.get("ContentType")
    for part, count in seen_overrides.items():
        if count > 1:
            problems.append(f"[Content_Types].xml 里 {part} 的 Override 重复 ×{count}")
    for part in overrides:
        if part not in names:
            problems.append(f"Override 指向不存在的部件 {part}")

    for name in book.namelist():
        if name.endswith(".rels"):
            try:
                rels = ET.fromstring(book.read(name))
            except ET.ParseError as error:
                problems.append(f"{name} 解析失败: {error}")
                continue
            ids = collections.Counter()
            targets = collections.Counter()
            for element in rels:
                if _localname(element) != "Relationship":
                    continue
                ids[element.attrib.get("Id") or ""] += 1
                marker = _relationship_key(element)
                targets[marker] += 1
                if element.attrib.get("TargetMode") == "External":
                    continue
                resolved = _resolve(name, marker[1]).casefold()
                if resolved and resolved not in names:
                    problems.append(f"{name} 的关系目标不存在: {marker[1]}")
            for rel_id, count in ids.items():
                if count > 1:
                    problems.append(f"{name} 里关系 Id {rel_id} 重复 ×{count}")
            for (rel_type, target), count in targets.items():
                if count > 1:
                    problems.append(f"{name} 里关系 {rel_type.rsplit('/', 1)[-1]} → {target} 重复 ×{count}")
        else:
            extension = name.rsplit(".", 1)[-1].casefold() if "." in name else ""
            if name.casefold() not in overrides and extension not in defaults:
                problems.append(f"部件 {name} 没有 ContentType")

    return problems


def render(payload) -> bytes:
    """把契约渲染成 `.vsdx` 字节。**同步阻塞**：调用方要放到线程池里跑。"""
    issues = schema.problems(payload)
    if issues:
        # 到这里说明上游产出的契约不合规。**不能带着不合规的契约去画**——
        # 少一个字段就是少一批节点，导出的图看起来「就是没那几台」，
        # 而真正的原因是代码里少了东西，没人会去看库。
        raise ValueError("topology contract: " + "; ".join(issues))

    nodes = payload["nodes"]
    edges = payload["edges"]
    calibrated = schema.calibrated_positions(payload)

    handle, path = tempfile.mkstemp(suffix=".vsdx", prefix="netpulse-topology-")
    os.close(handle)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            with vsdx.VisioFile(str(_template_path())) as book:
                page = book.pages[0]
                switch_src, conn_src = _palette_sources(page)
                node_w, node_h = _shape_extent(switch_src)
                # 母本形状与它们的胶点不进成品（模块头第 4 条纪律）。
                _clear_template_page(page)
                positions, page_w, page_h = _plan_positions(nodes, calibrated, node_w, node_h)
                page.width = page_w
                page.height = page_h

                shapes = {}
                for node in nodes:
                    shape = switch_src.copy(page)
                    _strip_shape_data(shape)
                    _add_user_switch_id(shape, node["switch_id"])
                    shape.text = node["label"]
                    x, y = positions[node["switch_id"]]
                    shape.x = x
                    shape.y = y
                    shapes[node["switch_id"]] = shape

                for edge in edges:
                    left = shapes.get(edge["a_switch"])
                    right = shapes.get(edge["b_switch"])
                    if left is None or right is None:
                        # 契约自检已经挡过一遍。这里再挡一次是防「运行时才发现」——
                        # 少一根线比多一根瞎连的线好，而且不能让异常把整个导出打断。
                        continue
                    _connect(page, conn_src, left, right, edge["label"])

                book.save_vsdx(path)
        with open(path, "rb") as stream:
            body = _sanitize_package(stream.read())
        # 修完还要自检。**不合规的包不发出去**：Visio 只会说「文件已损坏」，
        # 用户拿不到任何线索，最后还是要回到这里重查一遍。
        problems = package_problems(body)
        if problems:
            raise RuntimeError("vsdx package: " + "; ".join(problems))
        return body
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)


def _clear_template_page(page) -> int:
    """清掉模板页上的母本形状与它们的胶点，返回清掉的形状数。

    清 `<Shapes>` 与 `<Connects>` 的子元素即可——master 定义在 `masters/` 里，
    不在页面上，所以不会动到模具本身。
    """
    root = page.xml.getroot()
    removed = 0
    for tag in ("Shapes", "Connects"):
        container = root.find(f"{_NS}{tag}")
        if container is None:
            continue
        for child in list(container):
            if tag == "Shapes":
                removed += 1
            container.remove(child)
    return removed
