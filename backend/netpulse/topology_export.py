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
"""

from __future__ import annotations

import contextlib
import io
import os
import tempfile

import vsdx

from netpulse import topology_schema as schema

# 页面上的尺寸（英寸）。格点坐标乘这两个值就是 Visio 坐标。
SPACING_X = 2.2
SPACING_Y = 1.7
NODE_W = 1.9
NODE_H = 0.8
MARGIN = 0.7

# 节点文本字号。默认 master 的字号在 1.9×0.8 的框里放「名称 + IP」两行会挤。
FONT_SIZE = "8 pt"
# 边文本字号。边上那一行「GE0/0/24 ↔ GE0/0/1」比节点名长，小一号更不容易压住线。
EDGE_FONT_SIZE = "7 pt"


def export_filename(root: int, hops: int) -> str:
    """`topology-<root>-<hops>.vsdx`。**只用数字**：文件名进 `Content-Disposition`，
    掺任何用户可控的字符串都要考虑头注入与编码。"""
    return f"topology-{int(root)}-{int(hops)}.vsdx"


def _media_template() -> str:
    """库自带的模板文件。**它自带 RECTANGLE 与 STRAIGHT_CONNECTOR 两个 master**，
    且 `Connect.create()` 会把 connector master 自动补进目标文件——
    所以不需要人工做一份 .vsdx 模板（原 P-2 的两条路都省了）。"""
    return os.path.join(os.path.dirname(vsdx.__file__), "media", "media.vsdx")


def _shape_size(shape) -> None:
    """node 框的尺寸。文本两行，框给到 1.9×0.8 英寸。"""
    shape.width = NODE_W
    shape.height = NODE_H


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
                page.width = page_w
                page.height = page_h

                shapes = {}
                for node in nodes:
                    shape = media.rectangle.copy(page)
                    shape.text = node["label"]
                    _shape_size(shape)
                    # 格点 → 英寸。`+ NODE_W/2` 让 x 落在框中心而不是左上角。
                    shape.x = MARGIN + NODE_W / 2 + (node["x"] - min_x) * SPACING_X
                    shape.y = page_h - MARGIN - NODE_H / 2 - (node["y"] - min_y) * SPACING_Y
                    with contextlib.suppress(Exception):
                        shape.set_cell_value("Char.Size", FONT_SIZE)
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
                        connector.set_cell_value("Char.Size", EDGE_FONT_SIZE)

                book.save_vsdx(path)
        with open(path, "rb") as stream:
            return stream.read()
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)
