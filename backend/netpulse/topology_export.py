"""拓扑 → `.vsdx` 导出（V7 §24.5 / 计划阶段 D）。**只读**：不碰库、不连设备。

## 这个模块为什么存在

「网络拓扑 → 直接生成 .vsdx」在开源生态里**没有现成实现可整段搬**（§1.6 已留痕：
Netdisco 出图不出 vsdx，netbox-topology-views 止步 drawio XML / PNG）。所以管线是自写的，
`vsdx` 库只提供两样东西：模板里的 master 形状、以及往页面里复制形状/连线的能力。

## 坐标从哪来

**不是这里算的**。`topology_service.layout()` 算好格点坐标随契约下发（`nodes[].x` / `y`），
这里只做「格点 → 英寸」的线性换算。页面做的是同一件事（「格点 → 像素」）。
这样两边画出来是同一张图（V7 §24.2「布局」行的定案）。

## 两条踩过的坑，别再踩

1. **库在活跃路径上有约 20 处裸 `print()`**（`geometry.py` 的 `set_move_to`/`set_line_to`/
   `x_cell`/`y_cell`、`connectors.py`、`shapes.py` 等）。一次导出会向 stdout 刷几十行。
   后端日志被这种东西污染之后，真正的报错就看不见了。所以渲染过程整段包在
   `contextlib.redirect_stdout` 里（计划 D2 / 门禁 G4）。
2. **`vsdx.Media()` 用 `os.path.relpath(__file__)` 找自己包里的模板**，包所在盘与进程
   当前工作目录不同盘时抛 `ValueError: path is on mount ...`（计划 P-8）。本项目轮子装在
   `backend/.venv`（D:）、服务也从 D: 起，**同盘不受影响**。这条记为已知限制：
   若将来从别的盘起服务，导出会直接崩，而 `GET /api/v1/topology` 仍然正常——
   表现是「图能看、导出 500」。
3. **库生成出来的包不是合法 OPC**，Visio 2016 打不开、只报「文件已损坏」。两个原因叠在
   一起，都在 `connectors.py::Connect.create()` 那条路径上：
   - `_add_content_types_override()` 只按 ContentType 找「插在谁后面」，**不判 PartName
     是否已存在**，于是每画一根连线就在 `[Content_Types].xml` 里多一份
     `/visio/masters/masters.xml` 与 `/visio/masters/master1.xml` 的 `<Override>`。
     本机一份 31 根线的导出实测重复 32 次。OPC 要求 PartName 唯一。
   - `_add_document_rel()` 同样不看已有关系，`document.xml.rels` 里同一个
     `Type=masters → masters/masters.xml` 也重复 32 次。
   本机 Visio 自己存的 4 份 .vsdx 实测重复项均为 0，是对照组。
   因此渲染完必须过一遍 `_sanitize_package()`（去重 + `package_problems()` 自检），
   **不能把库吐出来的字节直接给用户**——证书过期、格式不对这类问题用户看不出来，
   他们只会看到「文件已损坏」，然后怀疑是产品坏了。
4. **模板页自带的 6 个演示形状会被原样带进导出图**。`vsdx/media/media.vsdx` 的页面上
   画着 `RECTANGLE` / `CONNECTED_SHAPE` / `STRAIGHT_CONNECTOR` / `CURVED_CONNECTOR` /
   `CIRCLE` / `LINE` 六个占位形状，用来演示「形状长什么样」。打开这个文件当模板，
   这六个就在页面上，导出等于把别人的样例图一起交了。`_clear_template_page()` 负责清掉。
"""

from __future__ import annotations

import collections
import contextlib
import io
import os
import tempfile
import xml.etree.ElementTree as ET
import zipfile

import vsdx

from netpulse import topology_schema as schema

_VISIO_NS = "http://schemas.microsoft.com/office/visio/2012/main"
_PKG_RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_CONTENT_TYPES = "[Content_Types].xml"

# 页面上的尺寸（英寸）。格点坐标乘这两个值就是 Visio 坐标。
SPACING_X = 2.2
SPACING_Y = 1.7
NODE_W = 1.9
NODE_H = 0.8
MARGIN = 0.7

# 节点文本字号。默认 master 的字号在 1.9×0.8 的框里放「名称 + IP」两行会挤。
FONT_PT = 8
# 边文本字号。边上那一行「GE0/0/24 ↔ GE0/0/1」比节点名长，小一号更不容易压住线。
EDGE_FONT_PT = 7


def export_filename(root: int, hops: int) -> str:
    """`topology-<root>-<hops>.vsdx`。**只用数字**：文件名进 `Content-Disposition`，
    掺任何用户可控的字符串都要考虑头注入与编码。"""
    return f"topology-{int(root)}-{int(hops)}.vsdx"


def _media_template() -> str:
    """库自带的模板文件。**它自带 RECTANGLE 与 STRAIGHT_CONNECTOR 两个 master**，
    且 `Connect.create()` 会把 connector master 自动补进目标文件——
    所以不需要人工做一份 .vsdx 模板（原 P-2 的两条路都省了）。"""
    return os.path.join(os.path.dirname(vsdx.__file__), "media", "media.vsdx")


def _set_font_size(shape, points: int) -> None:
    """字号写 Visio 的内部单位（英寸）：`V` 里**不能带单位**。

    库的 `set_cell_value("Char.Size", "8 pt")` 会把 `8 pt` 原样塞进 `V`，
    而本机 4 份 Visio 原生 .vsdx 里 `V` 一律是纯数值（单元格内部单位）。
    带单位的值 Visio 未必认，认不出就是一句「文件已损坏」——这种赌不值得打。
    `Char.Size` 的内部单位是英寸，8pt = 8/72。
    """
    shape.set_cell_value("Char.Size", _inches(points))


def _inches(points: int) -> str:
    return f"{points / 72:.10f}".rstrip("0").rstrip(".")


def _shape_size(shape) -> None:
    """node 框的尺寸。文本两行，框给到 1.9×0.8 英寸。"""
    shape.width = NODE_W
    shape.height = NODE_H
    # 旋转中心跟着改小。母版里的 V 是按 2.165×1.575 算的，跟新的 Width/Height 对不上；
    # F（Width*0.5）在 Visio 打开时会重算，但自己先写对，省得图省事的地方照 V 显示。
    with contextlib.suppress(Exception):
        shape.set_cell_value("LocPinX", f"{NODE_W / 2:g}")
        shape.set_cell_value("LocPinY", f"{NODE_H / 2:g}")


def _clear_template_page(page) -> int:
    """清掉模板页上的演示形状与它们的胶点，返回清掉的形状数。

    见模块头 §4：`media.vsdx` 的页面上画着六个占位形状。清 `<Shapes>` 与 `<Connects>`
    的子元素即可——master 定义在 `masters/` 里，不在页面上，所以不会动到矩形/连线的母版。
    """
    root = page.xml.getroot()
    removed = 0
    for tag in ("Shapes", "Connects"):
        container = root.find(f"{{{_VISIO_NS}}}{tag}")
        if container is None:
            continue
        for child in list(container):
            if tag == "Shapes":
                removed += 1
            container.remove(child)
    return removed


def _strip_shape_data(shape) -> None:
    """删掉形状上的「形状数据」占位行（`my_property_label: property value` 那一套）。

    同样是模板作者的残留：矩形母版带两行示例属性，复制过来的每个节点都背着它们。
    用户在 Visio 里右键看形状数据会看到这两行，跟我们的产品没有关系。
    """
    for section in list(shape.xml):
        if section.tag == f"{{{_VISIO_NS}}}Section" and section.attrib.get("N") == "Property":
            shape.xml.remove(section)


# ---------------------------------------------------------------- 包结构修复
#
# 见模块头 §3。这两个函数是「库吐出来的字节」到「能给用户的字节」之间的唯一一道关卡，
# 所以既做修复（`_sanitize_package`）也做自检（`package_problems`），两头都留证据。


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

    判据来自 OPC（ISO/IEC 29500-2）与本机 Visio 自己存的 4 份 .vsdx 的实测形态：
    每个 PartName 只能有一个 `<Override>`；同一部件内关系 Id 唯一；
    同一 (Type, Target) 不重复；每个部件都要能查到 ContentType；关系目标必须真实存在。
    重复项按「PartName × 次数」聚合报一行——一次导出能刷出 90 多行同样的抱怨，
    平铺着打没人看得下去。
    """
    problems = []
    try:
        book = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return ["不是 zip 包"]
    names = {name.casefold() for name in book.namelist()}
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

    # 格点 → 英寸。Visio 的 y 轴朝上，所以取负再平移。
    xs = [node["x"] for node in nodes] or [0.0]
    ys = [node["y"] for node in nodes] or [0.0]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = (max_x - min_x) * SPACING_X
    span_y = (max_y - min_y) * SPACING_Y

    page_w = max(8.5, span_x + NODE_W + MARGIN * 2)
    page_h = max(11.0, span_y + NODE_H + MARGIN * 2 + 0.6)  # 顶部留一条，给标题留位置

    handle, path = tempfile.mkstemp(suffix=".vsdx", prefix="netpulse-topology-")
    os.close(handle)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            media = vsdx.Media()
            with vsdx.VisioFile(_media_template()) as book:
                page = book.pages[0]
                # 先清模板自带的那六个演示形状，否则它们会跟着导出图一起交出去。
                _clear_template_page(page)
                page.width = page_w
                page.height = page_h

                shapes = {}
                for node in nodes:
                    shape = media.rectangle.copy(page)
                    _strip_shape_data(shape)
                    shape.text = node["label"]
                    _shape_size(shape)
                    # 格点 → 英寸。`+ NODE_W/2` 让 x 落在框中心而不是左上角。
                    shape.x = MARGIN + NODE_W / 2 + (node["x"] - min_x) * SPACING_X
                    shape.y = page_h - MARGIN - NODE_H / 2 - (node["y"] - min_y) * SPACING_Y
                    with contextlib.suppress(Exception):
                        _set_font_size(shape, FONT_PT)
                    shapes[node["switch_id"]] = shape

                for edge in edges:
                    left = shapes.get(edge["a_switch"])
                    right = shapes.get(edge["b_switch"])
                    if left is None or right is None:
                        # 契约自检已经挡过一遍。这里再挡一次是防「运行时才发现」——
                        # 少一根线比多一根瞎连的线好，而且不能让异常把整个导出打断。
                        continue
                    connector = vsdx.Connect.create(page=page, from_shape=left, to_shape=right)
                    connector.text = edge["label"]
                    with contextlib.suppress(Exception):
                        _set_font_size(connector, EDGE_FONT_PT)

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
