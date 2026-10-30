"""T0 PoC：把《工控网拓扑.vsdx》当模板的整条链验证（2026-10-30 计划 T0）。

验证四件事：

1. `Shape.copy()` 能把 Switch 组实例复制到清空页，master 引用保留（观感与参考文件同源）；
2. 复制 Dynamic connector 实例 + 改写 `BegTrigger`/`EndTrigger` 公式 + 写 `<Connect>` 行
   = 手工胶接（库的 `Connect.create()` 写死用自带模板的直线连接线，对已有模具的文件
   会走进带 todo 的坏分支，所以必须自写）；
3. 两个连线变体哪个形态对：变体 A 只设 Begin/End 的 V 值、几何段原样保留（靠
   `_WALKGLUE` 在 Visio 里自行走线）；变体 B 另把几何段重写成直线。哪个初显正确由
   G2 人工门禁在 Visio 2016 里定，本脚本只保证两者结构都合法；
4. 产物过 `_sanitize_package()` + `package_problems()`，且不泄漏参考文件里的真实数据。

**产物一律写 /tmp，不进仓库**：参考文件的 `docProps/thumbnail.emf` 是原始图样的缩略图，
落进 `test/` 就等于把现场拓扑截图提交进版本库。

运行：`backend/.venv/bin/python test/2026-10-30-topology-mold/poc_mold_export.py`
"""

from __future__ import annotations

import contextlib
import io
import re
import sys
from pathlib import Path
import xml.etree.ElementTree as ET

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

import vsdx  # noqa: E402
from vsdx import Shape  # noqa: E402
from vsdx.connectors import Connect  # noqa: E402
from netpulse import topology_export as te  # noqa: E402

SRC = REPO / "工控网拓扑.vsdx"
NS = te._VISIO_NS
SHEET_RE = re.compile(r"Sheet\.\d+!")

# 参考文件里的真实数据样本（用于泄漏检查，见模块头）。
LEAK_SAMPLES = (b"241.254", b"10-1#HJ", b"192.127.")


def wrap(page, element) -> Shape:
    return Shape(xml=element, parent=page._shapes, page=page)


def top_shapes(page) -> list:
    shapes_tag = page.xml.find(f"{{{NS}}}Shapes")
    if shapes_tag is None:
        return []
    return [wrap(page, e) for e in shapes_tag.findall(f"{{{NS}}}Shape")]


def find_by_master(page, master_id: str) -> Shape:
    for shape in top_shapes(page):
        if shape.xml.attrib.get("Master") == master_id:
            return shape
    raise SystemExit(f"页面上找不到 master={master_id} 的实例")


def connect_row(connector_id: int, from_cell: str, from_part: int, target_id: int) -> ET:
    xml = (
        f'<Connect xmlns="{NS}" FromSheet="{connector_id}" FromCell="{from_cell}" '
        f'FromPart="{from_part}" ToSheet="{target_id}" ToCell="PinX" ToPart="3"/>'
    )
    return ET.fromstring(xml)


def glue(page, conn_src: Shape, a: Shape, b: Shape, rewrite_geometry: bool) -> Shape:
    """复制连接线实例并胶接到 a、b 两个形状上（手写版 Connect.create）。"""
    c = conn_src.copy(page)
    c.text = "GE0/0/24-GE0/0/1"  # 覆掉母本带来的真实边标（参考文件的连接线自带 IP@端口 文本）
    beg = c.cells.get("BegTrigger")
    end = c.cells.get("EndTrigger")
    if beg is None or end is None or not beg.formula or not end.formula:
        raise SystemExit("连接线实例缺 BegTrigger/EndTrigger 公式，胶接路径不成立")
    beg.formula = SHEET_RE.sub(f"Sheet.{a.ID}!", beg.formula)
    end.formula = SHEET_RE.sub(f"Sheet.{b.ID}!", end.formula)
    start, finish = a.center_x_y, b.center_x_y
    c.begin_x, c.begin_y = start
    c.end_x, c.end_y = finish
    c.width = finish[0] - start[0]
    c.height = finish[1] - start[1]
    if rewrite_geometry:
        # 变体 B：几何段重写成两点直线（初显是直线，Visio 打开后拖动由 _WALKGLUE 接管）。
        c.geometry.set_move_to(0.0, 0.0)
        c.geometry.set_line_to(c.width, c.height)
    # 变体 A：几何段原样保留（携带来源线的旧折线缓存），依赖 Visio 打开/交互后重算。
    page.add_connect(Connect(xml=connect_row(c.ID, "BeginX", 9, a.ID), page=page))
    page.add_connect(Connect(xml=connect_row(c.ID, "EndX", 12, b.ID), page=page))
    return c


def place(switch_src: Shape, page, label: str, x: float, y: float) -> Shape:
    node = switch_src.copy(page)
    node.text = label
    node.x, node.y = x, y
    with contextlib.suppress(Exception):
        te._set_font_size(node, 8)
    return node


def main() -> int:
    print(f"源文件: {SRC.name} ({SRC.stat().st_size} bytes)")
    with contextlib.redirect_stdout(io.StringIO()):
        book = vsdx.VisioFile(str(SRC))
        page = book.pages[0]
        before = len(top_shapes(page))
        switch_src = find_by_master(page, "2")
        conn_src = find_by_master(page, "4")
        removed = te._clear_template_page(page)
        print(f"页面原形状 {before} 个，清掉 {removed} 个")

        # 一条水平链：A — B，再从 B 引一条线到 C，验证两变体各自独立胶接。
        a = place(switch_src, page, "192.0.2.1|node-A", 5.0, 12.0)
        b = place(switch_src, page, "192.0.2.2|node-B", 9.0, 12.0)
        c3 = place(switch_src, page, "192.0.2.3|node-C", 9.0, 8.0)
        conn_a = glue(page, conn_src, a, b, rewrite_geometry=False)   # 变体 A
        conn_b = glue(page, conn_src, b, c3, rewrite_geometry=True)   # 变体 B

        out = Path("/tmp/poc_mold_export.vsdx")
        book.save_vsdx(str(out))

    body = te._sanitize_package(out.read_bytes())
    problems = te.package_problems(body)
    out.write_bytes(body)
    print(f"保存 {out}（净化后 {len(body)} bytes），OPC 自检: {problems or '通过'}")

    # 复读校验（库调用期间静音，自己的打印在静音段外）。
    summary = []
    with contextlib.redirect_stdout(io.StringIO()):
        check = vsdx.VisioFile(str(out))
        cpage = check.pages[0]
        tops = top_shapes(cpage)
        nodes = [s for s in tops if s.xml.attrib.get("Master") == "2"]
        conns = [s for s in tops if s.xml.attrib.get("Master") == "4"]
        for s in nodes:
            summary.append(f"  节点 id={s.ID} text={s.text!r} x={s.x:.2f} y={s.y:.2f}")
        for s in conns:
            beg = s.cells.get("BegTrigger")
            end = s.cells.get("EndTrigger")
            summary.append(f"  连线 id={s.ID} begF={beg.formula!r} endF={end.formula!r}")
        check.close_vsdx()
    print(f"复读: 顶层形状 {len(tops)}，交换机组 {len(nodes)}，连接线 {len(conns)}")
    for line in summary:
        print(line)

    connects = ET.fromstring(_part_bytes(body, "visio/pages/page1.xml")).find(
        f"{{{NS}}}Connects"
    )
    rows = [] if connects is None else list(connects)
    print(f"Connect 行数: {len(rows)}（期望 4：两根线 × 两端）")

    # 泄漏检查扫解压后的部件（压缩包字节搜不到明文，扫包体是假阴性）。
    import zipfile as _zip

    leaks = []
    with _zip.ZipFile(io.BytesIO(body)) as zf:
        for name in zf.namelist():
            data = zf.read(name)
            leaks.extend(f"{name}:{s.decode()}" for s in LEAK_SAMPLES if s in data)
    print(f"真实数据泄漏检查: {'发现 ' + repr(leaks[:5]) if leaks else '无'}")

    ok = not problems and len(nodes) == 3 and len(conns) == 2 and len(rows) == 4 and not leaks
    print("PoC 结论:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def _part_bytes(package: bytes, name: str) -> bytes:
    import zipfile

    with zipfile.ZipFile(io.BytesIO(package)) as zf:
        return zf.read(name)


if __name__ == "__main__":
    sys.exit(main())
