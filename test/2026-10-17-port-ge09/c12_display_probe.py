"""档 C1.2：把「`port-isolate` 存不存在」查清楚（只读）。

## 为什么上一支脚本的输出不足以定论

`port ?` 只列出 **`port ` 带空格**的关键字族（`link-type` / `default` / `vlan-mapping` …），
**连字符形式的 `port-isolate` 根本不会出现在这一层里**——
而 `.27`（V200R022C00SPC500）上恰恰存在 `port-isolate enable`，落配置 `port-isolate enable group 1`。

所以「`port ?` 里没有 isolate」**不能推出「这台设备没有端口隔离」**。
这正是 AGENTS.md 说的「探针报的东西在归因到设备之前先查探针」：
**探针问错了问题，答案看起来干净，结论却是错的。**

## 这一支只用 `display` 命令

`display` 没有配置副作用，所以对它打 `?` 即使命令完整、真被执行了也不会改配置——
**这是唯一可以放心打 `?` 的命令族**。
`port-isolate` 本身是不是完整命令我不知道（若完整，`?` 会执行它），所以**不拿它打头**。

目标：确认 S5720 有没有端口隔离功能、有哪些展示命令，
从展示命令的名字反推配置命令的形态，再决定要不要实测配置侧。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_client import prepare as dm_prepare  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

SWITCH_ID = 111
EXPECT_SYSNAME = "241.26|4#3F_ICN"
BASE_SHA = "5ee9137401ee58f9769859e92c31d15b9260b2cd11b902e04be0b94b0324c419"

DIR = Path(__file__).resolve().parent
EVID = DIR / "c12_display_probe.txt"
OUT = DIR / "c12_display_probe.json"

# 全部是 display 族——无配置副作用，可以放心打 `?`
QUERIES = [
    ("display_port_isolate", "display port-isolate ?"),
    ("display_isolate", "display isolate ?"),
    ("display_qos", "display qos ?"),          # 对照：证明 `display ?` 这类探针本身能工作
]


def raw(line: str = "") -> None:
    with EVID.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")


def creds() -> dict:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from netpulse.models import CredentialProfile, Switch

    dm_prepare()
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip())
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with engine.connect() as conn:
        sess = Session(bind=conn)
        sw = sess.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        prof = sess.scalars(select(CredentialProfile).where(CredentialProfile.id == sw.ssh_profile_id)).one()
        return {"ip": sw.ip_address, "firmware": sw.firmware_version,
                "username": prof.ssh_username,
                "password": decrypt(keys, prof.ssh_password_encrypted),
                "ssh_port": prof.ssh_port or 22}


def main() -> int:
    from netmiko import ConnectHandler

    if EVID.exists():
        EVID.unlink()
    c = creds()
    dev = ConnectHandler(device_type="huawei_vrp", host=c["ip"], username=c["username"],
                         password=c["password"], port=c["ssh_port"], conn_timeout=10, fast_cli=False)
    steps: list[dict] = []
    raw(f"# 档 C1.2 display 侧只读探针  {datetime.now().isoformat(timespec='seconds')}")
    raw(f"# {c['ip']}  firmware={c['firmware']}\n")

    try:
        sn = dev.send_command("display current-configuration | include sysname")
        m = re.search(r"^sysname\s+(\S+)", sn, re.M)
        if (m.group(1) if m else None) != EXPECT_SYSNAME:
            raise SystemExit("sysname 不符，停止。")
        s0 = hashlib.sha256(
            dev.send_command("display current-configuration").encode("utf-8")).hexdigest()
        raw(f"# 前置哈希: {s0}  matches_base={s0 == BASE_SHA}")
        steps.append({"step": "前置哈希未变", "ok": s0 == BASE_SHA, "detail": s0})

        for name, cmd in QUERIES:
            out = str(dev.send_command_timing(cmd, read_timeout=6))
            raw(f"\n---- {name}: {cmd!r} ----\n{out}")
            steps.append({"step": name, "ok": True, "detail": out.strip()[:800]})

        s1 = hashlib.sha256(
            dev.send_command("display current-configuration").encode("utf-8")).hexdigest()
        raw(f"\n# 后置哈希: {s1}  unchanged={s1 == s0}")
        steps.append({"step": "后置哈希未变", "ok": s1 == s0, "detail": s1})
    finally:
        OUT.write_text(json.dumps({"steps": steps}, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            dev.disconnect()
        except Exception:  # noqa: BLE001
            pass
        print("证据:", EVID, "| 汇总:", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())