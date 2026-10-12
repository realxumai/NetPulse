"""直驱接口，验证 mac_source 三级化在前端之下真的成立。

只调产品自己的 HTTP 接口，不 import 服务层——服务层能被 import 绕过序列化，
接口不能。
"""

import json
import os
import urllib.request

BASE = "http://127.0.0.1:8080/api/v1"
TOKEN = None


def call(path, method="GET", body=None):
    global TOKEN
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if TOKEN:
        req.add_header("Authorization", "Bearer " + TOKEN)
    with urllib.request.urlopen(req, timeout=20) as r:
        out = json.loads(r.read().decode())
    if isinstance(out, dict) and "token" in out:
        TOKEN = out["token"]
    return out


def main() -> int:
    # 口令不落在脚本里，从环境拿。默认用一次性验证用户（见 make_verify_user.py）
    call("/session", "POST", {
        "username": os.environ.get("NP_VERIFY_USER", "l2mam-verify"),
        "password": os.environ.get("NP_VERIFY_PW", "l2mam-verify-pw"),
    })
    # 统一响应信封是 {"code":0,"message":"ok","data":...}
    items = call("/switches")["data"]

    print(f"接口返回 {len(items)} 台交换机\n")
    print(f"{'id':<6}{'mac_source':<14}{'mac_via_snmp':<15}{'checked_at':<22}名称")
    print("-" * 96)
    for x in items:
        print(f"{x['id']:<6}{x['mac_source']:<14}{str(x['mac_via_snmp']):<15}"
              f"{(x['mac_source_checked_at'] or '-'):<22}{x['name']}")

    print()
    dist = {}
    for x in items:
        dist[x["mac_source"]] = dist.get(x["mac_source"], 0) + 1
    print("mac_source 分布：", ", ".join(f"{k}={v}" for k, v in sorted(dist.items())))

    # 派生位必须与枚举自洽
    expect = {"unknown": False, "snmp": True, "snmp_l2mam": True, "cli": False}
    bad = [x["id"] for x in items if x["mac_via_snmp"] != expect[x["mac_source"]]]
    print("派生位 mac_via_snmp 与枚举自洽：", "是" if not bad else f"否（{bad}）")

    # 不得回传任何凭证明文/密文
    leak = [k for k in items[0] if any(
        t in k for t in ("secret", "password", "community", "encrypted", "key"))]
    print("返回里的凭据字段：", leak or "无")

    # 已探测的必须有 checked_at
    missing = [x["id"] for x in items
               if x["mac_source"] != "unknown" and not x["mac_source_checked_at"]]
    print("已探测但缺 checked_at：", missing or "无")

    # unknown 的设备不能有 checked_at（探测没通过就不刷时间）
    dirty = [x["id"] for x in items
             if x["mac_source"] == "unknown" and x["mac_source_checked_at"]]
    print("未探测却有 checked_at：", dirty or "无")

    ok = (not bad and not leak and not missing and not dirty
          and "snmp_l2mam" in dist and dist["cli"] >= 1)
    print()
    print("结论：", "通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
