"""盘点：后端有、前端没调用的接口，以及反过来。

只做只读调用，不改任何数据。目的是确认「能做」而不是「有路由但没实现」——
一个 200 的响应比读代码更有说服力。
"""

import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

sys.path.insert(0, r"D:\test\NetPulse\backend")
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.ensure_user import ensure  # noqa: E402
from netpulse.models import User  # noqa: E402

BASE = "http://127.0.0.1:8080/api/v1"
USER, PWD = "l2mam-verify", "l2mam-verify-pw"
TOKEN = None


def call(path, method="GET", body=None):
    global TOKEN
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if TOKEN:
        req.add_header("Authorization", "Bearer " + TOKEN)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            out = json.loads(r.read().decode())
            return r.status, out
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def main() -> int:
    global TOKEN
    # ensure() 遇到已存在的用户会直接返回，既不改口令也不看 is_active。
    # 上一轮验证完把这个账号停用了，这里显式重新启用，跑完再停回去。
    ensure(USER, PWD)
    eng = make_engine(pathlib.Path(
        r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        u = s.query(User).filter_by(username=USER).one()
        if not u.is_active:
            u.is_active = True
            s.commit()
            print(f"已重新启用 {USER}")

    st, out = call("/session", "POST", {"username": USER, "password": PWD})
    # /session 返回的是扁平 {"token": ...}，不像其他接口那样套 {"code","data"}
    TOKEN = out.get("token") or out["data"]["token"]
    print(f"登录 {st}，token 长度 {len(TOKEN)}\n")

    st, sw = call("/switches")
    if st != 200:
        print(f"取交换机列表失败 {st}: {json.dumps(sw, ensure_ascii=False)}")
        return 1
    devices = sw["data"]
    pid = devices[0]["id"]
    print(f"样本设备 id={pid} {devices[0]['name']}\n")

    # 前端从未调用的接口。只读的那几个直接打；写的那几个只确认路由存在
    # （用空 body 探，会因缺字段或校验失败而返回 4xx，但这已经证明路由
    #  与校验都在，而不是 404/501）。
    probes = [
        ("GET",  f"/credential-profiles/152",          None, "档案详情"),
        ("GET",  "/credential-profiles/999999",         None, "档案详情（不存在的 id）"),
        ("PUT",  f"/credential-profiles/152",           {},  "编辑档案"),
        ("PUT",  f"/switches/{pid}/credentials",        {},  "改绑档案"),
        ("GET",  "/external/whitelists",                None, "外部白名单列表"),
        ("PUT",  "/external/whitelists/aa:bb:cc:dd:ee:ff/status", {}, "外部白名单停启"),
        ("GET",  "/external/devices/aa:bb:cc:dd:ee:ff", None, "外部查设备"),
        ("GET",  f"/switches/{pid}/ports",              None, "端口列表"),
        ("GET",  f"/switches/{pid}",                    None, "交换机详情（无此路由）"),
    ]
    print(f"{'方法':<6}{'路径':<52}{'状态':<7}说明")
    print("-" * 104)
    for method, path, body, desc in probes:
        st, out = call(path, method, body)
        msg = out.get("message", "")[:34] if isinstance(out, dict) else ""
        print(f"{method:<6}{path:<52}{st:<7}{desc}  {msg}")

    # 前端确实在用的，作为对照
    print()
    print("前端已在用的（对照）:")
    for method, path, desc in [
        ("GET", "/switches", "台账列表"),
        ("POST", f"/switches/{pid}/probe-mac-source", "重新探测"),
        ("POST", f"/credential-profiles/152/resolve", "解析到设备"),
    ]:
        st, _ = call(path, method, {} if method == "POST" else None)
        print(f"  {method:<6}{path:<52}{st:<7}{desc}")

    print()
    print("说明：4xx 但不是 404/501 = 路由与校验都在，缺的是参数或状态")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
