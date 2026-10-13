"""实测：探测一台真机，看型号是否自动补全落库。

走产品自己的 POST /switches/{id}/probe-mac-source，不 import 服务层。
只读设备：SNMP 只做 GETNEXT / GET，CLI 只跑 display mac-address。
"""

import json
import pathlib
import sys
import time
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
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.loads(r.read().decode())
            if "token" in out:
                TOKEN = out["token"]
            return r.status, out
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def main() -> int:
    only = int(sys.argv[1]) if len(sys.argv) > 1 else None

    ensure(USER, PWD)
    eng = make_engine(pathlib.Path(r"D:\test\NetPulse\dm8\netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        u = s.query(User).filter_by(username=USER).one()
        if not u.is_active:
            u.is_active = True
            s.commit()
            print(f"已重新启用 {USER}")

    st, _ = call("/session", "POST", {"username": USER, "password": PWD})
    print(f"登录 {st}\n")

    _, sw = call("/switches")
    targets = [x for x in sw["data"] if x["is_active"]]
    if only:
        targets = [x for x in targets if x["id"] == only]

    print(f"{'id':<5}{'探测前型号':<22}{'探测后型号':<22}{'mac_source':<14}{'固件'}")
    print("-" * 96)
    for x in targets:
        t0 = time.time()
        st, out = call(f"/switches/{x['id']}/probe-mac-source", "POST", {})
        dt = time.time() - t0
        if st != 200:
            print(f"{x['id']:<5}{x['model'] or '—':<22}失败 {st}  {out.get('message')}")
            continue
        d = out["data"]
        _, again = call("/switches")
        after = next((s for s in again["data"] if s["id"] == x["id"]), {})
        print(f"{x['id']:<5}{(x['model'] or '—'):<22}{(after.get('model') or '—'):<22}"
              f"{d['mac_source']:<14}{d.get('firmware') or '—'}   "
              f"probed={d['probed']} 型号变更={d.get('model_changed')} 用时 {dt:.1f}s")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
