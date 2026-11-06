"""一次性的**裁决读数**：把「设备有没有试发」的三处一手计数打出来。

写这个脚本是因为 `phy_monitor.py` 第一版的正则按「标签 数字」匹配，
而 VRP 的 `display snmp-agent statistics` 是 **「数字 标签」**（`      0 Inform-PDU sent`），
于是 PDU 计数一行都没抓到——**探针自己漏读数，差点被读成「设备没发」**
（AGENTS「探针报的数字先查探针」那一串教训的第 N 次）。这里按数字在前重新取一遍。

三个读数的分工：
- `display snmp-agent statistics` 的 **`Inform-PDU sent`** —— 发出去过几条 inform（方向无歧义）
- `display snmp-agent inform` 的 per-target **`sent / retries / pending / dropped / failed / confirmed`**
  —— 对**这个目的地**试过没有、有没有卡在待发
- `display snmp-agent statistics` 的 **`current notification count`**（同一页的另一行）—— 待发队列

```bash
backend/.venv/bin/python test/2026-11-05-trap-retest/counters.py --label A-末
```
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from netmiko import ConnectHandler  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

TARGET = "192.127.241.27"
SWITCH_ID = 3172
EXPECT_SYSNAME = "test"
BANNER = ("Info: The max number of VTY", "of current VTY users on line",
          "The current login time is")
KEYS = ("Inform-PDU sent", "Trap-PDU accepted and processed", "current notification count",
        "retries", "GetRequest-PDU accepted and processed",
        "Inform ACK PDUs successfully processed")


def creds() -> dict:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    with Session(make_engine(pwd)) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        return _switch_probe_credentials(keys, sw.ip_address, prof, sshp)


def _clean(raw: str) -> str:
    return "\n".join(ln for ln in raw.splitlines()
                     if not any(ln.strip().startswith(m) for m in BANNER)).strip()


def grab(text: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines() if any(k in ln for k in KEYS)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--label", default="")
    ap.add_argument("--full", action="store_true",
                    help="打整段 statistics（**默认只打过滤行，过滤行漏了就会把「没匹配到」读成「没发生」**）")
    args = ap.parse_args()

    cr = creds()
    c = ConnectHandler(device_type="huawei_vrp", host=TARGET,
                       port=int(cr.get("ssh_port") or 22), username=cr["ssh_username"],
                       password=cr["ssh_password"], conn_timeout=15, timeout=40,
                       fast_cli=False)
    out = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "label": args.label}
    try:
        ns = _clean(c.send_command("display current-configuration | include sysname",
                                   read_timeout=30))
        if EXPECT_SYSNAME not in ns:
            print(f"!! sysname={ns!r} 不是 {EXPECT_SYSNAME} —— 不读"); return 2
        th = _clean(c.send_command("display snmp-agent target-host", read_timeout=30))
        st = _clean(c.send_command("display snmp-agent statistics", read_timeout=60))
        inf = _clean(c.send_command("display snmp-agent inform", read_timeout=30))
        syv = _clean(c.send_command("display snmp-agent sys-info version", read_timeout=30))
        brief = _clean(c.send_command("display interface brief", read_timeout=40))
        phy = next((ln.strip() for ln in brief.splitlines()
                    if ln.split() and ln.split()[0] in ("GigabitEthernet0/0/2", "GE0/0/2")),
                   "<没有 GE0/0/2 这一行>")

        print("=" * 78)
        print(f"裁决读数（{args.label}）· {out['at']}")
        print("=" * 78)
        print("\n$ display snmp-agent target-host")
        print(("   " + th.replace("\n", "\n   ")) if th else "   <空>")
        print("\n$ display snmp-agent sys-info version")
        print("   " + syv.replace("\n", "\n   "))
        print("\n$ display snmp-agent statistics / inform（只留相关行）")
        for ln in grab(st) + grab(inf):
            print(f"   {ln}")
        if args.full:
            print("\n$ display snmp-agent statistics【整段原文】")
            print("   " + st.replace("\n", "\n   "))
            print("\n$ display snmp-agent inform【整段原文】")
            print("   " + inf.replace("\n", "\n   "))
            out["statistics_full"] = st
            out["inform_full"] = inf
        print(f"\n$ GE0/0/2 现状：{phy}")
        out.update({"target_host": th, "sys_info_version": syv,
                    "statistics_hits": grab(st), "inform_hits": grab(inf),
                    "ge0_0_2": phy})
        return 0
    finally:
        c.disconnect()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        p = HERE / f"counters-{stamp}.json"
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"留档：{p.relative_to(ROOT)}")


if __name__ == "__main__":
    raise SystemExit(main())
