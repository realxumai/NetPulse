"""T1：从《工控网拓扑.vsdx》一次性生成导出模板（2026-10-30 计划 T1）。

产物 `backend/netpulse/templates/topology-template.vsdx`：

- **单页**，页面上只留 2 个形状作运行时「调色板」来源——1 个清空文本的交换机（Switch，
  master 2）+ 1 根两端胶接到该交换机的动态连接线（master 4）。渲染时先取这两个引用、
  清页、再逐节点/逐边复制（`poc_mold_export.py` 验证过的流程），所以导出文件里不会
  带着这两个母本形状。
- **16 个 master 全保留**（`visio/masters/`），观感与参考文件同源；服务器/防火墙等模具
  留着不启用（本期只画交换机层）。
- **真实数据清除**：页面 535 个形状只留 2 个；`docProps/thumbnail.emf`（原始图样缩略图）
  与 `docProps/custom.xml` 整个部件删除（连带 `.rels` 与 `[Content_Types].xml`）；
  `core.xml` 的作者字段改掉。
- 连接线母本的两条 trigger 公式改指到留下的交换机上，页面上是一致状态（没有指向
  已删形状的悬空公式）。

运行：`backend/.venv/bin/python test/2026-10-30-topology-mold/build_template.py`
"""

from __future__ import annotations

import contextlib
import io
import re
import sys
import zipfile
from pathlib import Path
import xml.etree.ElementTree as ET

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

import vsdx  # noqa: E402
from vsdx import Shape  # noqa: E402
from vsdx.connectors import Connect  # noqa: E402
from netpulse import topology_export as te  # noqa: E402

SRC = REPO / "工控网拓扑.vsdx"
OUT = REPO / "backend" / "netpulse" / "templates" / "topology-template.vsdx"
NS = te._VISIO_NS
PKG_RELS_NS = te._PKG_RELS_NS
CT_NS = te._CONTENT_TYPES_NS
SHEET_RE = re.compile(r"Sheet\.\d+!")

# 参考文件现场数据的样本（核心网段与命名样式）。模板与全部中间产物不得含这些字符串。
LEAK_SAMPLES = (b"241.254", b"10-1#HJ", b"192.127.", b"10.51.")


def top_shapes(page) -> list:
    shapes_tag = page.xml.find(f"{{{NS}}}Shapes")
    if shapes_tag is None:
        return []
    return [
        Shape(xml=e, parent=shapes_tag, page=page)
        for e in shapes_tag.findall(f"{{{NS}}}Shape")
    ]


def find_by_master(page, master_id: str) -> Shape:
    for shape in top_shapes(page):
        if shape.xml.attrib.get("Master") == master_id:
            return shape
    raise SystemExit(f"页面上找不到 master={master_id} 的实例")


def clear_text_recursive(shape) -> None:
    shape.text = ""
    for sub in shape.child_shapes:
        clear_text_recursive(sub)


def build_page(page) -> None:
    switch_src = find_by_master(page, "2")
    conn_src = find_by_master(page, "4")
    te._clear_template_page(page)

    switch = switch_src.copy(page)
    clear_text_recursive(switch)
    switch.x, switch.y = 2.0, 2.0

    conn = conn_src.copy(page)
    clear_text_recursive(conn)
    beg = conn.cells.get("BegTrigger")
    end = conn.cells.get("EndTrigger")
    beg.formula = SHEET_RE.sub(f"Sheet.{switch.ID}!", beg.formula)
    end.formula = SHEET_RE.sub(f"Sheet.{switch.ID}!", end.formula)
    for from_cell, from_part in (("BeginX", 9), ("EndX", 12)):
        row = ET.fromstring(
            f'<Connect xmlns="{NS}" FromSheet="{conn.ID}" FromCell="{from_cell}" '
            f'FromPart="{from_part}" ToSheet="{switch.ID}" ToCell="PinX" ToPart="3"/>'
        )
        page.add_connect(Connect(xml=row, page=page))
    start = switch.center_x_y
    conn.begin_x, conn.begin_y = start
    conn.end_x, conn.end_y = start
    conn.width, conn.height = 1.0, 1.0


def strip_parts(package: bytes) -> bytes:
    """删 thumbnail.emf 与 custom.xml 两个部件，连带关系与 ContentType 声明。

    vsdx 库只在添加时改这些清单，不会删部件，所以这里在 zip 层做。一次性脚本，
    产物的 OPC 合规性由后面的 `package_problems` 把关。
    """
    drop_parts = {"docProps/thumbnail.emf", "docProps/custom.xml"}
    drop_rels = {
        "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/custom-properties",
    }
    drop_types = {"/docProps/thumbnail.emf", "/docProps/custom.xml"}

    source = zipfile.ZipFile(io.BytesIO(package))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            if name.casefold() in drop_parts:
                continue
            raw = source.read(name)
            if name == "_rels/.rels":
                raw = _filter_elements(raw, PKG_RELS_NS, "Relationship",
                                       lambda el: el.attrib.get("Type") in drop_rels)
            elif name == te._CONTENT_TYPES:
                raw = _filter_elements(raw, CT_NS, "Override",
                                       lambda el: el.attrib.get("PartName", "").casefold() in drop_types)
            elif name == "docProps/core.xml":
                raw = _clean_core(raw)
            target.writestr(name, raw)
    return buffer.getvalue()


def _filter_elements(raw: bytes, ns: str, tag: str, drop) -> bytes:
    root = ET.fromstring(raw)
    removed = False
    for element in list(root):
        if element.tag == f"{{{ns}}}{tag}" and drop(element):
            root.remove(element)
            removed = True
    if not removed:
        return raw
    ET.register_namespace("", ns)
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def _clean_core(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    text = text.replace("<dc:creator>Administrator</dc:creator>",
                        "<dc:creator>NetPulse</dc:creator>")
    text = text.replace("<cp:lastModifiedBy>Xumai</cp:lastModifiedBy>",
                        "<cp:lastModifiedBy>NetPulse</cp:lastModifiedBy>")
    text = text.replace("<dc:title></dc:title>",
                        "<dc:title>NetPulse topology template</dc:title>")
    return text.encode("utf-8")


def main() -> int:
    print(f"源文件: {SRC.name} ({SRC.stat().st_size} bytes)")
    with contextlib.redirect_stdout(io.StringIO()):
        book = vsdx.VisioFile(str(SRC))
        page = book.pages[0]
        before = len(top_shapes(page))
        build_page(page)
        tmp = Path("/tmp/topology-template-raw.vsdx")
        book.save_vsdx(str(tmp))
    print(f"母本页原形状 {before} 个 → 清到 2 个（1 交换机 + 1 连接线）")

    body = strip_parts(te._sanitize_package(tmp.read_bytes()))
    problems = te.package_problems(body)
    print(f"净化后 {len(body)} bytes，OPC 自检: {problems or '通过'}")
    if problems:
        return 1

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(body)

    # 复读产物：单页、恰好 2 个形状、交换机文本为空、master 页仍可加载。
    info = {}
    with contextlib.redirect_stdout(io.StringIO()):
        check = vsdx.VisioFile(str(OUT))
        info["pages"] = len(check.pages)
        cpage = check.pages[0]
        tops = top_shapes(cpage)
        info["masters"] = len(check.master_pages)
        info["shapes"] = [(s.xml.attrib.get("Master"), (s.text or "").strip()) for s in tops]
        check.close_vsdx()
    print(f"复读: 页数 {info['pages']}，master 页 {info['masters']}，形状 {info['shapes']}")

    # 泄漏检查必须扫解压后的部件内容——压缩包字节里搜不到明文，扫包体是假阴性。
    leaks = []
    with zipfile.ZipFile(io.BytesIO(body)) as zf:
        for name in zf.namelist():
            data = zf.read(name)
            leaks.extend(f"{name}:{s.decode()}" for s in LEAK_SAMPLES if s in data)
    print(f"真实数据泄漏检查: {'发现 ' + repr(leaks[:5]) if leaks else '无'}")

    texts_empty = all(not text for _, text in info["shapes"])
    ok = not problems and info["pages"] == 1 and len(info["shapes"]) == 2 and texts_empty and not leaks
    print(f"产物: {OUT.relative_to(REPO)}")
    print("T1 结论:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
