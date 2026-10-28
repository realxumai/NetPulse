"""拓扑 HTTP 冒烟（2026-10-28）。**只读**：不连设备、不改库。

跑的是**真的服务进程**（默认 `http://127.0.0.1:8080`），验四件事：

1. `GET /api/v1/topology` 返回的契约过自检（`topology_schema.problems`）。
2. `GET /api/v1/topology/export.vsdx` 是**真正的文件流**：200、正确的 Content-Type、
   `Content-Disposition: attachment`、`Cache-Control: no-store`、body 以 `PK` 开头。
   这是本仓库第一条文件流路由，`api()` 那套 JSON 假定在这儿全不适用。
3. 根不存在时是 **404 `topology_root`**，不是空图。
4. `/vendor/vis-network.min.js` 能被静态目录伺服出来（前端白屏的头号原因就是它 404）。

凭据：默认 `admin / 123456`（与 `test/2026-10-12-env-check/probe_flows.py` 同口径），
可用 `NP_USER` / `NP_PW` 覆盖，用 `NP_BASE` 改地址。

跑法：
    backend/.venv/Scripts/python.exe test/2026-10-28-topology-impl/smoke_http.py
"""

import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("NP_BASE", "http://127.0.0.1:8080")
USER = os.environ.get("NP_USER", "admin")
PW = os.environ.get("NP_PW", "123456")

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "backend"))

from netpulse import topology_schema as schema  # noqa: E402

results = []

# **必须绕开环境里的 http_proxy**：本机跑着开发用的代理（`HTTP_PROXY=http://127.0.0.1:62626`），
# 它会拦截 127.0.0.1 的请求并回 502 —— 于是「服务没起」和「代理插了一脚」长得一模一样，
# 排查时会一路去查服务日志，而服务其实好好的。冒烟打的是本机端口，一律直连。
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def step(label, ok, extra=""):
    results.append((label, ok))
    print(("PASS " if ok else "FAIL ") + label + (" | " + extra if extra else ""))


def call(path, payload=None, token=None, raw=False):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(BASE + path, data=data, method="POST" if payload is not None else "GET")
    if data:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    try:
        with OPENER.open(request, timeout=60) as response:
            body = response.read()
            if raw:
                return response.status, dict(response.headers), body
            return response.status, json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read()
        if raw:
            return exc.code, dict(exc.headers or {}), body
        try:
            return exc.code, json.loads(body.decode("utf-8"))
        except Exception:
            return exc.code, {"raw": body[:200].decode("utf-8", "replace")}


def main():
    status, payload = call("/api/v1/session", {"username": USER, "password": PW})
    token = (payload.get("data") or {}).get("token") or payload.get("token")
    step("登录", status == 200 and bool(token), f"status={status}")
    if not token:
        print("登录失败，后面全部跳过。可用 NP_USER / NP_PW 覆盖凭据。")
        return 1

    status, payload = call("/api/v1/topology?root=111&hops=3", token=token)
    data = (payload or {}).get("data") if status == 200 else None
    if data is None:
        # 111 不在这个库里也不该让冒烟整体失败：换一台真实存在的。
        status, payload = call("/api/v1/topology?root=2894&hops=3", token=token)
        data = (payload or {}).get("data")
    step("GET /api/v1/topology 200", status == 200 and data is not None, f"status={status}")
    if data:
        issues = schema.problems(data)
        step("返回的契约过自检", not issues, ";".join(issues[:3]))
        step(
            "节点带 IP、边带两个口名",
            all(node["label"].count("\n") == 1 for node in data["nodes"])
            and all(schema.EDGE_SEP in edge["label"] for edge in data["edges"]),
            f"nodes={data['stats']['nodes']} edges={data['stats']['edges']} orphans={data['stats']['orphans']}",
        )

    status, payload = call("/api/v1/topology/schema", token=token)
    step("GET /api/v1/topology/schema 200", status == 200 and (payload.get("data") or {}).get("node"))

    status, payload = call("/api/v1/topology?root=99999999&hops=3", token=token)
    step(
        "根不在册 → 404 topology_root（不是空图）",
        status == 404 and (payload or {}).get("message") == "topology_root",
        f"status={status} message={(payload or {}).get('message')}",
    )

    status, payload = call("/api/v1/topology?root=2894&hops=999", token=token)
    hops = ((payload or {}).get("data") or {}).get("hops")
    step("hops 夹紧到 8（不报 400）", status == 200 and hops == 8, f"hops={hops}")

    status, headers, body = call("/api/v1/topology/export.vsdx?root=2894&hops=3", token=token, raw=True)
    disposition = headers.get("Content-Disposition") or headers.get("content-disposition") or ""
    content_type = headers.get("Content-Type") or headers.get("content-type") or ""
    step("导出 200 且是 zip/OPC 字节", status == 200 and body[:2] == b"PK", f"status={status} bytes={len(body)}")
    step("Content-Disposition 是 attachment 且文件名带 root/hops", "attachment" in disposition and "2894" in disposition, disposition)
    step("Content-Type 是 vsio drawing", "visio" in content_type.lower(), content_type)
    step(
        "Cache-Control: no-store（换根同 URL，不能被缓存住）",
        "no-store" in (headers.get("Cache-Control") or headers.get("cache-control") or ""),
    )
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke-export.vsdx")
    with open(out, "wb") as stream:
        stream.write(body)
    step("落盘可回读", os.path.getsize(out) > 1000, f"{os.path.getsize(out)} 字节 → {out}")

    status, headers, body = call("/vendor/vis-network.min.js", raw=True)
    step(
        "vendor 的 vis-network 能被伺服（前端白屏的头号原因）",
        status == 200 and b"vis-network" in body[:400],
        f"status={status} bytes={len(body)}",
    )

    failed = [label for label, ok in results if not ok]
    print(f"\n===== 结果：{len(results) - len(failed)} 通过 / {len(failed)} 失败 =====")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
