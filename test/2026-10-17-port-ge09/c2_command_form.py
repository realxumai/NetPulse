"""档 C2：查清 `isolate_vlan` 在华为 VRP 上到底该发什么命令（只读）。

## 起因：V7 §九 的一行命令语法与设备不符

V7 §九 第 3043 行写：

    **隔离 VLAN**：`port access vlan N`。

但 `.26` 接口视图里 `port ?` 列出的关键字族是：

    bridge / **default** / description / discard / link-flap / link-type /
    mux-vlan / negotiation / priority / vlan-mapping / vlan-stacking

**没有 `access`。** 而同一份配置里实际生效的写法是 `port default vlan 321`。

- `port access vlan N` 是**思科 IOS 的 `switchport access vlan N` 那一族语法**，
  华为 VRP 的对应命令是 **`port default vlan N`**（PVID / 默认 VLAN）。
- §七 的快照解析、§5.6 的字段名、以及设备上真实存在的配置行**全都是 `port default vlan`**，
  所以**§九 这一行与全文其他各处自相矛盾**。

**后果不是笔误级别**：§15.9 第 2 条已实测「Netmiko 对不存在的命令**不抛异常**」，
所以照 §九 实现 `isolate_vlan`，执行器会拿到一个**没有 `Error:` 的回显**、
把失败判成成功，而设备上什么都没变——正是 V7 反复警告的那个失败模式。

## 这一支全部只读，且每条 `?` 都安全

- `port access ?` —— `port` 后面没有 `access` 这个关键字（`port ?` 已证），
  必然回 `Unrecognized command`，**不执行任何东西**。
- `port default vlan ?` —— `port default vlan` 缺 `<vlan-id>`，是「还有必填参数没给」的那一层，
  帮助必然打印，**不可能执行**（AGENTS.md 的安全判据）。
- 其余全是 `display`。

顺带统计各 VLAN 的 MAC 分布，供档 C3 选一个**没有终端**的测试 VLAN。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_client import prepare as dm_prepare  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

SWITCH_ID = 111
PORT = "GigabitEthernet0/0/9"
EXPECT_SYSNAME = "241.26|4#3F_ICN"
BASE_SHA = "5ee9137401ee58f9769859e92c31d15b9260b2cd11b902e04be0b94b0324c419"
MANAGEMENT_VLAN = "241"

DIR = Path(__file__).resolve().parent
EVID = DIR / "c2_command_form.txt"
OUT = DIR / "c2_command_form.json"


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
    raw(f"# 档 C2 命令形态取证（只读）  {datetime.now().isoformat(timespec='seconds')}")
    raw(f"# {c['ip']}  firmware={c['firmware']}  port={PORT}\n")

    try:
        sn = dev.send_command("display current-configuration | include sysname")
        m = re.search(r"^sysname\s+(\S+)", sn, re.M)
        if (m.group(1) if m else None) != EXPECT_SYSNAME:
            raise SystemExit("sysname 不符，停止。")
        s0 = hashlib.sha256(
            dev.send_command("display current-configuration").encode("utf-8")).hexdigest()
        raw(f"# 前置哈希: {s0}  matches_base={s0 == BASE_SHA}")
        steps.append({"step": "前置哈希未变", "ok": s0 == BASE_SHA, "detail": s0})

        # ---- 各 VLAN 的 MAC 分布（供档 C3 选测试 VLAN） ----
        raw("\n---- 各 VLAN 的 MAC 数 ----")
        fdb = dev.send_command("display mac-address")
        per_vlan = Counter()
        for line in fdb.splitlines():
            mm = re.match(r"^([0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4})\s+(\d+)/-", line)
            if mm:
                per_vlan[mm.group(2)] += 1
        raw(json.dumps(dict(sorted(per_vlan.items(), key=lambda kv: int(kv[0]))),
                       ensure_ascii=False, indent=2))
        steps.append({"step": "各 VLAN MAC 数", "ok": True,
                      "detail": json.dumps(dict(per_vlan), ensure_ascii=False)})

        raw("\n---- 本机 VLAN 清单 ----")
        vlan_batch = dev.send_command("display current-configuration | include vlan batch")
        raw(vlan_batch)

        # ---- 接口视图两条 `?` 探针（都安全，见文件头） ----
        def probe(cmd: str, read_timeout: float = 6) -> str:
            return str(dev.send_command_timing(cmd, read_timeout=read_timeout))

        raw("\n---- 进接口视图 ----")
        raw(probe("system-view", read_timeout=4))
        raw(probe(f"interface {PORT}", read_timeout=4))

        for name, cmd in [("port_access", "port access ?"),
                          ("port_default_vlan", "port default vlan ?")]:
            out = probe(cmd)
            raw(f"\n---- {name}: {cmd!r} ----\n{out}")
            steps.append({"step": name, "ok": True, "detail": out.strip()[:600]})

        raw("\n---- 回用户视图 ----")
        probe("return", read_timeout=3)
        probe("return", read_timeout=3)

        s1 = hashlib.sha256(
            dev.send_command("display current-configuration").encode("utf-8")).hexdigest()
        raw(f"\n# 后置哈希: {s1}  unchanged={s1 == s0}")
        steps.append({"step": "后置哈希未变", "ok": s1 == s0, "detail": s1})
    finally:
        OUT.write_text(json.dumps({"base_sha": BASE_SHA, "steps": steps},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            dev.disconnect()
        except Exception:  # noqa: BLE001
            pass
        print("证据:", EVID, "| 汇总:", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())