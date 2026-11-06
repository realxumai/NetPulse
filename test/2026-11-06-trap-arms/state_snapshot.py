"""B1.6 两臂对照的**只读**状态快照。一条写命令都不发。

```bash
backend/.venv/bin/python test/2026-11-06-trap-arms/state_snapshot.py --label "trap臂-拔插前"
```

## 为什么要单独一个脚本，而不是直接用 `counters.py`

`counters.py`（11-05 那批）只取三处：`statistics` 过滤行 / `inform` / `target-host`。
B1.6 还缺两样，缺了这轮判不了：

1. **`display snmp-agent local-engineid`** —— B1 剩下的回填项就是它。
   本脚本顺手取回来，写库由 `backfill_engine_id.py` 单独做（读与写分开，
   是因为「读到了但写失败」与「根本没读到」必须看得出区别）。
2. **`notify-view` 那几行** —— 11-05 的两臂之所以作废，就是跑在缺它的配置代上。
   每臂前后都必须现读一次，**不能引用 10:00 那份基线说「已经加了」**。

## `Trap-PDU sent` 这个计数器不存在（本轮要先纠正计划里的一句话）

PLAN §9 B1.6 的判据写的是「`Trap-PDU`/`Inform-PDU sent` 计数」。实测
`display snmp-agent statistics` 的 20 行里有：

- `Inform-PDU sent` —— **出向**，inform 臂的判据成立；
- `Trap-PDU accepted and processed` —— **入向**（本机作为 NMS 收别人的 trap），
  **不是「我们发了几条」**。

也就是 **trap 臂在设备侧没有出向计数**。所以两臂的判据不是对称的：

| 臂 | 设备侧 | 网络侧 |
|---|---|---|
| inform | `Inform-PDU sent` Δ>0 **且** `Inform ACK … successfully processed` Δ>0 | 162 上有包 |
| trap | **只有负对照**：`Inform-PDU sent` Δ=0（证明设备没改用 inform） | 162 上有包，且能解出 `linkDown/linkUp` |

这条**同时是本轮的一个交付物**：原来的判据按对称写，会让人在 trap 臂上
去找一个不存在的数，然后把它读成「设备没发」——正是 §3.2 那条纪律要防的形态。
"""

from __future__ import annotations

import argparse
import json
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

#: 从 `display snmp-agent statistics` 里**按整行**取，不按关键字过滤——
#: 11-05 那次探针按「标签 数字」匹配而 VRP 是「数字 标签」，漏了读数差点读成「没发」。
PDU_LINES = ("PDU", "notification count")


def creds() -> dict:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    with Session(make_engine(pwd)) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        if sw.ip_address != TARGET:
            raise SystemExit(f"定位到的不是 .27：{sw.ip_address}")
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        return _switch_probe_credentials(keys, sw.ip_address, prof, sshp)


def _clean(raw: str) -> str:
    return "\n".join(ln for ln in raw.splitlines()
                     if not any(ln.strip().startswith(m) for m in BANNER)).strip()


def _num(text: str, label: str) -> int | None:
    """`      0 Inform-PDU sent` → 0。取不到返回 None（**不返回 0**）。"""
    for ln in text.splitlines():
        if ln.strip().endswith(label):
            head = ln.strip()[: -len(label)].strip()
            if head.lstrip("-").isdigit():
                return int(head)
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="")
    args = ap.parse_args()

    cr = creds()
    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(cr.get("ssh_port") or 22),
                          username=cr["ssh_username"], password=cr["ssh_password"],
                          conn_timeout=15, timeout=40, fast_cli=False)
    out = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "label": args.label}
    try:
        ns = _clean(conn.send_command("display current-configuration | include sysname",
                                      read_timeout=30))
        if EXPECT_SYSNAME not in ns:
            print(f"!! sysname={ns!r} 不是 {EXPECT_SYSNAME} —— 不读"); return 2
        out["sysname"] = ns

        eid = _clean(conn.send_command("display snmp-agent local-engineid", read_timeout=30))
        th = _clean(conn.send_command("display snmp-agent target-host", read_timeout=30))
        nv = _clean(conn.send_command(
            "display current-configuration | include notify-view", read_timeout=30))
        trap_cfg = _clean(conn.send_command(
            "display current-configuration | include snmp-agent trap", read_timeout=30))
        st = _clean(conn.send_command("display snmp-agent statistics", read_timeout=60))
        inf = _clean(conn.send_command("display snmp-agent inform", read_timeout=30))
        syv = _clean(conn.send_command("display snmp-agent sys-info version", read_timeout=30))
        brief = _clean(conn.send_command("display interface brief", read_timeout=40))
        phy = next((ln.strip() for ln in brief.splitlines()
                    if ln.split() and ln.split()[0] in ("GigabitEthernet0/0/2", "GE0/0/2")),
                   "<没有 GE0/0/2 这一行>")
        counters = {
            "inform_pdu_sent": _num(st, "Inform-PDU sent"),
            "inform_ack_ok": _num(st, "Inform ACK PDUs successfully processed"),
            "inform_ack_fail": _num(st, "Inform ACK PDUs failed to be processed"),
            "trap_pdu_accepted": _num(st, "Trap-PDU accepted and processed"),
            "get_request": _num(st, "GetRequest-PDU accepted and processed"),
            "current_notification_count": _num(inf, "current notification count"),
        }

        print("=" * 78)
        print(f"B1.6 只读快照（{args.label}）· {out['at']}")
        print("=" * 78)
        print(f"\n$ display snmp-agent local-engineid\n   {eid or '<空>'}")
        print(f"\n$ display snmp-agent target-host\n   "
              + ((th.replace(chr(10), chr(10) + '   ')) if th else "<空>"))
        print(f"\n$ display current-configuration | include notify-view\n   "
              + ((nv.replace(chr(10), chr(10) + '   ')) if nv else "<无 notify-view 行>"))
        print(f"\n$ display current-configuration | include snmp-agent trap\n   "
              + ((trap_cfg.replace(chr(10), chr(10) + '   ')) if trap_cfg else "<无>"))
        print("\n$ 计数（None = 这一行没匹配到，**不是 0**）")
        for k, v in counters.items():
            print(f"   {k:28s} {v}")
        print(f"\n$ GE0/0/2 现状：{phy}")

        out.update({"engine_id_raw": eid, "target_host": th, "notify_view": nv,
                    "trap_config": trap_cfg, "statistics_full": st,
                    "inform_full": inf, "sys_info_version": syv,
                    "counters": counters, "ge0_0_2": phy})
        return 0
    finally:
        conn.disconnect()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        p = HERE / f"snapshot-{stamp}.json"
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n留档：{p.relative_to(ROOT)}")


if __name__ == "__main__":
    raise SystemExit(main())
