"""读回人工整理过的 `.vsdx`：从形状里取「这是哪台 + 它在哪」（V7 §24.2 修订）。

## 为什么单独一个模块

解析逻辑与 HTTP 端点分开：端点只负责鉴权、限长、落库，**几何/XML 的坑不塞进
`httpapi.py`**（那里已经 1200+ 行，且没有单测直接覆盖端点）。这里纯函数，
喂字节出条目，可离线测（`tests/test_topology_layout.py`）。

## 认哪张页、认哪些形状

- 页：扫描包里**所有** `visio/pages/page*.xml`。导出是单页，但用户在 Visio 里保存
  可能加页，钉死 `page1.xml` 会在那种情况下读到空列表——那和「用户没动过」在返回值上
  一模一样，最坏的结果是**把整份基线清空**。
- 形状：递归下钻（用户可能把几台打组）。取 `User.switchId`（导出时写的机器可读标记），
  没有就用文本里的 IP 兜底。两者都没有的形状**记进 `ignored`**，不静默丢。

## 两个非显然的坑

1. **`<Text>` 里常常是 `<cp IX="0"/>` 后跟文本节点**，也可能多段拼接。
   用 `itertext()` 拼完再 strip，不要读 `.text`（那是 None）。
2. **坐标读 `PinX`/`PinY`，不读 `BeginX`**：节点的锚点是 Pin；连接线没有
   `User.switchId`，本来就不进来。`PinX` 缺失（形状继承 master 的 XForm）时
   **跳过该形状并记 `ignored`**——用 0 补会在原点堆一堆点，而 `0,0` 恰好是合法坐标，
   入库后看不出来源。
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile

_VISIO_NS = "http://schemas.microsoft.com/office/visio/2012/main"
_NS = f"{{{_VISIO_NS}}}"
_PAGE_PREFIX = "visio/pages/page"

# 上传体积上限。导出的真机图约 230 KB（31 条边）、77 台约 500 KB；
# 10 MB 足够容纳人工整理后加注释的版本，同时挡住误传的大文件。
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

_IP_RE = re.compile(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b")


class LayoutFileError(ValueError):
    """上传的文件不是可解析的 vsdx。消息是人话，端点直接回 400。"""


def _text_of(shape) -> str:
    element = shape.find(f"{_NS}Text")
    if element is None:
        return ""
    return "".join(element.itertext()).strip()


def _cell(shape, name: str):
    for cell in shape.findall(f"{_NS}Cell"):
        if cell.attrib.get("N") == name:
            return cell.attrib.get("V")
    return None


def _user_switch_id(shape):
    for section in shape.findall(f"{_NS}Section"):
        if section.attrib.get("N") != "User":
            continue
        for row in section.findall(f"{_NS}Row"):
            if row.attrib.get("N") != "switchId":
                continue
            for cell in row.findall(f"{_NS}Cell"):
                if cell.attrib.get("N") != "Value":
                    continue
                try:
                    return int(float(cell.attrib.get("V") or ""))
                except ValueError:
                    return None
    return None


def _walk(shape, out: dict) -> None:
    """递归收集条目。被子形状重复携带的 switchId 只认第一个有坐标的。"""
    label = _text_of(shape)
    switch_id = _user_switch_id(shape)
    match = _IP_RE.search(label)
    ip = match.group(1) if match else None

    if switch_id is not None or ip is not None:
        pin_x, pin_y = _cell(shape, "PinX"), _cell(shape, "PinY")
        if pin_x is None or pin_y is None:
            out["ignored"].append(f"{label!r} 没有 PinX/PinY（形状未定位）")
        elif switch_id is not None or label:
            try:
                x, y = float(pin_x), float(pin_y)
            except (TypeError, ValueError):
                # float("abc") 抛的是基类 ValueError，端点只接 LayoutFileError，
                # 不转换就会变成 500 而不是契约承诺的 400（§30.27）。
                raise LayoutFileError(f"{label!r} 的 PinX/PinY 不是数值") from None
            out["entries"].append({
                "switch_id": switch_id,
                "ip": ip,
                "x": x,
                "y": y,
                "label": label or (f"id={switch_id}" if switch_id is not None else ""),
            })

    for child in shape.findall(f"{_NS}Shape"):
        _walk(child, out)


def parse_layout_vsdx(data: bytes) -> list[dict]:
    """`[{"switch_id", "ip", "x", "y", "label"}]`。解析不了抛 `LayoutFileError`。"""
    if not data:
        raise LayoutFileError("空文件")
    if len(data) > MAX_UPLOAD_BYTES:
        raise LayoutFileError(f"文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    if data[:2] != b"PK":
        raise LayoutFileError("不是 vsdx（缺少 zip 魔数）")
    try:
        book = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise LayoutFileError("zip 解析失败") from exc

    pages = [name for name in book.namelist()
             if name.startswith(_PAGE_PREFIX) and name.endswith(".xml")
             and "/_rels/" not in name]
    if not pages:
        raise LayoutFileError("包里没有页面（不是 Visio 绘图？）")

    collected: dict = {"entries": [], "ignored": []}
    for name in sorted(pages):
        try:
            root = ET.fromstring(book.read(name))
        except ET.ParseError as exc:
            raise LayoutFileError(f"{name} 解析失败: {exc}") from exc
        shapes_tag = root.find(f"{_NS}Shapes")
        if shapes_tag is None:
            continue
        for shape in shapes_tag.findall(f"{_NS}Shape"):
            _walk(shape, collected)

    if not collected["entries"]:
        # **空结果不能当成「用户想清空」**：它同样可能是「这版 Visio 换了存储形态」。
        # 端点据此回 400，不动既有基线——清空必须走显式 DELETE。
        raise LayoutFileError("文件里没有可识别的节点（缺 User.switchId 且文本里没有 IP）")
    return collected["entries"]
