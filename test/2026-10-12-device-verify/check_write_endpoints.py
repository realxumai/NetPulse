"""实测两个写接口的 HTTP 层：改档案、改绑档案。

单元测试已经覆盖了「改凭证要升版本」的业务逻辑，这里补的是**接口层**：
body 只送真实存在的键会不会生效、空键会不会被当成清空。

安全：只做**可逆**的改动——
  1. 改档案只改名字（不动凭证），验版本不升；然后改回原名
  2. 改绑绑到它当前已经绑着的同一个档案，语义上是 no-op
凭证值一个字节都不动。真正改凭证的路径由单元测试用假档案覆盖。
"""

import json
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
PROFILE_ID = 152
SWITCH_ID = 111
TOKEN = None
FAILURES = []


def call(path, method="GET", body=None):
    global TOKEN
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if TOKEN:
        req.add_header("Authorization", "Bearer " + TOKEN)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            out = json.loads(r.read().decode())
            if isinstance(out, dict) and "token" in out:
                TOKEN = out["token"]
            return r.status, out
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def step(label, ok, extra=""):
    if not ok:
        FAILURES.append(label)
    print(f"  [{'OK' if ok else '!!'}] {label}{('  ' + extra) if extra else ''}")


def main() -> int:
    ensure(USER, PWD)
    eng = make_engine(pathlib.Path(r"D:\test\NetPulse\dm8\netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        u = s.query(User).filter_by(username=USER).one()
        if not u.is_active:
            u.is_active = True
            s.commit()

    call("/session", "POST", {"username": USER, "password": PWD})
    print()

    # ---------- 1. 改档案：只改名字，版本不该升 ----------
    print("1. 改档案（只改名称）")
    _, before = call(f"/credential-profiles/{PROFILE_ID}")
    b = before["data"]
    orig_name = b["name"]
    step("档案详情不回显任何密钥", not any(
        k in b for k in ("community", "write_community", "auth_key", "priv_key", "password")))
    # has_* 的期望值要按版本看：v3 不用 community，v1/v2c 才用。
    # 152 是 v3 档案，所以 has_read_community 必须是 False —— V7 §7.6.9 写明
    # 「v3 下写 community 必须为空」。这里反过来断言，是防着哪天改坏了。
    if b.get("version") == "v3":
        step("v3 档案不设 community", b["has_read_community"] is False)
        step("v3 档案有 auth / priv 密钥", b["has_auth_key"] and b["has_priv_key"])
    else:
        step("v1/v2c 档案设了读 community", b["has_read_community"] is True)
    step("返回非密钥字段供编辑框预填",
         all(k in b for k in ("version", "v3_user", "auth_protocol", "priv_protocol", "ssh_username")),
         json.dumps({k: b.get(k) for k in ("version", "v3_user", "auth_protocol")}, ensure_ascii=False))

    new_name = orig_name + "·改名测"
    st, out = call(f"/credential-profiles/{PROFILE_ID}", "PUT", {"name": new_name})
    step("PUT 改名返回 200", st == 200, f"status={st}")
    if st == 200:
        d = out["data"]
        step("名称已改", d["name"] == new_name, d["name"])
        step("版本**没有**升（只改名称不该让 7 台变待生效）",
             d["revision"] == b["revision"], f"v{b['revision']} -> v{d['revision']}")

    # 改回去
    st, out = call(f"/credential-profiles/{PROFILE_ID}", "PUT", {"name": orig_name})
    step("改回原名成功", st == 200 and out["data"]["name"] == orig_name,
         out["data"]["name"] if st == 200 else f"status={st}")
    step("改回后版本仍不变", st == 200 and out["data"]["revision"] == b["revision"])

    # ---------- 2. 改档案：空键不得被当成清空 ----------
    print()
    print("2. 改档案（不送密钥键）")
    st, out = call(f"/credential-profiles/{PROFILE_ID}", "PUT", {"name": orig_name})
    d = out["data"] if st == 200 else {}
    step("只送 name 时 has_* 全部保持不变",
         d.get("has_read_community") == b["has_read_community"]
         and d.get("has_auth_key") == b["has_auth_key"]
         and d.get("has_priv_key") == b["has_priv_key"],
         json.dumps({k: d.get(k) for k in ("has_read_community", "has_auth_key", "has_priv_key")}))

    # ---------- 3. 改绑：绑回当前档案 ----------
    print()
    print("3. 改绑档案（绑回当前已绑的同一个，语义 no-op）")
    _, sw = call("/switches")
    s0 = next(x for x in sw["data"] if x["id"] == SWITCH_ID)
    st, out = call(f"/switches/{SWITCH_ID}/credentials", "PUT", {
        "snmp_profile_id": s0["snmp_profile_id"],
        "ssh_profile_id": s0["ssh_profile_id"],
    })
    step("PUT 改绑返回 200", st == 200, f"status={st}")
    if st == 200:
        d = out["data"]
        step("SNMP 档案未变", d["snmp_profile_id"] == s0["snmp_profile_id"],
             f"{s0['snmp_profile_id']} -> {d['snmp_profile_id']}")
        step("SSH 档案未变", d["ssh_profile_id"] == s0["ssh_profile_id"])
        step("返回带 mac_via_snmp 派生位", "mac_via_snmp" in d)

    # ---------- 4. 改绑：类型不匹配要挡 ----------
    print()
    print("4. 改绑的校验")
    _, ps = call("/credential-profiles")
    profs = ps["data"]
    snmp_p = next(p for p in profs if p["kind"] == "snmp")
    ssh_p = next(p for p in profs if p["kind"] == "ssh")
    st, _ = call(f"/switches/{SWITCH_ID}/credentials", "PUT", {"snmp_profile_id": ssh_p["id"]})
    step("把 SSH 档案塞进 snmp_profile_id 被拒（404）", st == 404, f"status={st}")
    st, _ = call(f"/switches/{SWITCH_ID}/credentials", "PUT", {"ssh_profile_id": snmp_p["id"]})
    step("把 SNMP 档案塞进 ssh_profile_id 被拒（404）", st == 404, f"status={st}")
    st, _ = call(f"/switches/{SWITCH_ID}/credentials", "PUT", {"snmp_profile_id": 999999})
    step("不存在的档案 id 被拒（404）", st == 404, f"status={st}")

    print()
    print("结论：", "全部通过" if not FAILURES else f"{len(FAILURES)} 项不通过：{FAILURES}")
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
