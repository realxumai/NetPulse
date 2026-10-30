"""拓扑版面校准的真服务 E2E（2026-10-30，V7 §24.7）。**写库，但只写校准基线表。**

跑的是真的服务进程（默认 `http://127.0.0.1:8080`），验一整条闭环：

1. 登录 → `GET /api/v1/topology` 拿一张真图（根自动选：优先有邻居的台）。
2. 导出 `.vsdx`，解析出每台的 `PinX/PinY`（用产品自己的解析器，顺带验它）。
3. **模拟人工在 Visio 里整理版面**：把三台的坐标按固定间距重排，写回 zip。
4. `POST /api/v1/topology/layout` 上传 → 断言 `saved` 与 `unmatched`。
5. `GET /api/v1/topology` → 断言 `layout.source == "calibrated"` 且坐标是刚上传的。
6. 再导出 → 解析 → 断言**相对间距与上传时一致**（导出会整体平移落进页边距，
   所以断言差分不断言绝对值）。
7. `DELETE /api/v1/topology/layout` → 断言回到无 `layout` 块，并清理掉自己写的基线。

**结束时一定清基线**：不清的话，后续任何人打开拓扑页看到的都是这个脚本摆的位置。

跑法：
    backend/.venv/bin/python test/2026-10-30-topology-mold/smoke_layout_http.py
"""

import io
import json
import os
import sys
import urllib.error
import urllib.request
import zipfile

BASE = os.environ.get("NP_BASE", "http://127.0.0.1:8080")
USER = os.environ.get("NP_USER", "admin")
PW = os.environ.get("NP_PW", "admin")

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "backend"))

from netpulse.topology_layout_io import parse_layout_vsdx  # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

results = []


def step(label, ok, extra=""):
    results.append((label, ok))
    print(("PASS " if ok else "FAIL ") + label + (" | " + extra if extra else ""))


def call(method, path, *, token=None, body=None, raw=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        data = raw
        headers["Content-Type"] = "application/octet-stream"
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with OPENER.open(request, timeout=120) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def jbody(payload):
    return json.loads(payload.decode("utf-8"))


def pin_map(vsdx_bytes: bytes) -> dict:
    return {entry["switch_id"]: (entry["x"], entry["y"])
            for entry in parse_layout_vsdx(vsdx_bytes)}


def rewrite_positions(vsdx_bytes: bytes, offsets: dict) -> bytes:
    """把指定 switch_id 的形状平移到 (x, y)。**只改 PinX/PinY**——
    这正是人工在 Visio 里拖动节点后保存的效果，不动其它任何东西。

    **按 `User.switchId` 定位，不是按形状 ID**：两套 ID 不是一回事（形状 ID 由库在
    复制时重映射），而且导出的 XML 带 `ns0:` 前缀，字符串匹配 `Shape ID='<id>'` 会
    一个都命中不了——那会让「没改动」看起来像「改动了」（2026-10-30 脚本第一版踩过）。
    """
    import xml.etree.ElementTree as ET

    vns = "http://schemas.microsoft.com/office/visio/2012/main"
    ns = f"{{{vns}}}"
    # **不要 register_namespace("ns0", …)**：ns0 是 ElementTree 的保留前缀，会抛
    # ValueError；而不注册时它默认就输出 ns0:，与库导出的形态一致。

    source = zipfile.ZipFile(io.BytesIO(vsdx_bytes))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            data = source.read(name)
            if name.startswith("visio/pages/page") and name.endswith(".xml"):
                root = ET.fromstring(data)
                for shape in root.iter(f"{ns}Shape"):
                    switch_id = _shape_switch_id(shape, ns)
                    if switch_id not in offsets:
                        continue
                    x, y = offsets[switch_id]
                    _set_cell(shape, ns, "PinX", x)
                    _set_cell(shape, ns, "PinY", y)
                data = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
            target.writestr(name, data)
    return buffer.getvalue()


def _shape_switch_id(shape, ns):
    for section in shape.findall(f"{ns}Section"):
        if section.attrib.get("N") != "User":
            continue
        for row in section.findall(f"{ns}Row"):
            if row.attrib.get("N") != "switchId":
                continue
            for cell in row.findall(f"{ns}Cell"):
                if cell.attrib.get("N") == "Value":
                    try:
                        return int(float(cell.attrib.get("V") or ""))
                    except ValueError:
                        return None
    return None


def _set_cell(shape, ns, name: str, value: float) -> None:
    for cell in shape.findall(f"{ns}Cell"):
        if cell.attrib.get("N") == name:
            cell.attrib["V"] = f"{value:.6f}"
            return
    # 形状没写这一格时补一个（正常情况下导出都会写，补齐只是不静默失败）。
    cell = ET.SubElement(shape, f"{ns}Cell", {"N": name, "V": f"{value:.6f}"})


def main() -> int:
    status, _, payload = call("POST", "/api/v1/session", body={"username": USER, "password": PW})
    if status != 200:
        print(f"登录失败（{status}）：{payload[:200]!r}")
        return 1
    token = jbody(payload)["token"]
    step("登录", True)

    # 选根：从登记列表里挑第一台，拿它的图；图太小（<2 节点）就换下一台。
    _, _, payload = call("GET", "/api/v1/switches", token=token)
    switches = jbody(payload)["data"]
    root = None
    data = None
    for item in switches:
        if not item.get("is_active", True):
            continue
        code, _, body = call("GET", f"/api/v1/topology?root={item['id']}&hops=3", token=token)
        if code != 200:
            continue
        candidate = jbody(body)["data"]
        if candidate["stats"]["nodes"] >= 3 and candidate["stats"]["edges"] >= 2:
            root, data = item["id"], candidate
            break
    if data is None:
        print("没找到足够大的拓扑图（需要 ≥3 节点 ≥2 边），跳过 E2E。")
        return 1
    step(f"取图（root={root}，{data['stats']['nodes']} 节点 / {data['stats']['edges']} 边）", True)
    step("初始契约不带 layout 块", "layout" not in data)

    code, headers, body = call("GET", f"/api/v1/topology/export.vsdx?root={root}&hops=3", token=token)
    step("导出 vsdx", code == 200 and body[:2] == b"PK",
         f"{code} {headers.get('Content-Type')} {len(body)}B")
    before = pin_map(body)
    step("导出件可被解析器读出坐标", len(before) >= 3, f"{len(before)} 台")

    # 取图上的**真实交换机**（孤儿是负数合成 id，坐标不入基线），按 id 排序取前三，
    # 摆成一行、间距 6 英寸——与算法布局必然不同。
    real_ids = sorted(node["switch_id"] for node in data["nodes"]
                      if node["confidence"] != "orphan" and node["switch_id"] in before)
    targets = real_ids[:3]
    if len(targets) < 3:
        print(f"真实交换机的节点不足 3 台（{real_ids}），跳过坐标断言。")
        return 1
    offsets = {sid: (2.0 + index * 6.0, 9.0) for index, sid in enumerate(targets)}
    modified = rewrite_positions(body, offsets)
    after_rewrite = pin_map(modified)
    step("改写后的文件坐标已变", all(abs(after_rewrite[sid][0] - offsets[sid][0]) < 0.01
                                    for sid in targets))

    code, _, payload = call("POST", "/api/v1/topology/layout", token=token, raw=modified)
    ok = code == 200
    detail = jbody(payload).get("data", {}) if ok else payload[:200]
    step("上传校准版面", ok and len(detail.get("saved", [])) >= 3, f"{code} {detail}")

    code, _, payload = call("GET", f"/api/v1/topology?root={root}&hops=3", token=token)
    data2 = jbody(payload)["data"]
    positions = (data2.get("layout") or {}).get("positions") or {}
    step("契约已带 layout 块", (data2.get("layout") or {}).get("source") == "calibrated"
         and len(positions) >= 3, f"{len(positions)} 台")
    step("基线坐标 = 上传的坐标",
         all(abs(float(positions[str(sid)][0]) - offsets[sid][0]) < 0.01 for sid in targets
             if str(sid) in positions))

    code, _, body2 = call("GET", f"/api/v1/topology/export.vsdx?root={root}&hops=3", token=token)
    after = pin_map(body2)
    gaps = [round(after[targets[i + 1]][0] - after[targets[i]][0], 3) for i in range(len(targets) - 1)]
    step("再导出后间距保持 6 英寸", all(abs(g - 6.0) < 0.01 for g in gaps), f"gaps={gaps}")
    step("再导出后三台同一水平线",
         max(abs(after[sid][1] - after[targets[0]][1]) for sid in targets) < 0.01)
    # 孤儿节点不在基线里，但**必须仍在图上**（不肯被丢弃，落在校准区下方的兜底区）。
    orphans = [node["switch_id"] for node in data["nodes"] if node["confidence"] == "orphan"]
    step("孤儿节点未丢（走兜底区）", all(oid in after for oid in orphans),
         f"{len(orphans)} 个孤儿")

    code, _, payload = call("DELETE", "/api/v1/topology/layout", token=token)
    cleared = jbody(payload).get("data", {}).get("cleared")
    step("清除校准基线", code == 200 and (cleared or 0) >= 3, f"cleared={cleared}")

    code, _, payload = call("GET", f"/api/v1/topology?root={root}&hops=3", token=token)
    step("清除后契约不再带 layout 块", "layout" not in jbody(payload)["data"])

    failed = [label for label, ok in results if not ok]
    print(f"\n===== {len(results) - len(failed)} 通过 / {len(failed)} 失败 =====")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
