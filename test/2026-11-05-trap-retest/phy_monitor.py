"""插拔窗口的 **PHY 与设备侧计数取样器**（只读）。

为什么必须有它：`.27` 拔线后如果 162 上 0 个包，结论取决于**线真的动过没有**。
「没插紧」的现象与「设备不发事件」在结果上完全一样——10-16 为这条立了规矩：
**每步都验物理层**。本脚本每 2 秒读一次 `display interface brief` 里 GE0/0/2 那一行
（按**整列相等**挑行，不用 `| include`，否则 `GE0/0/2` 会连 `GE0/0/20`~`29` 一起捞进来），
把状态翻转记成 JSONL；每 15 秒再读一次设备自己的发送账：
`display snmp-agent inform`（per-target `sent/retries/pending/dropped/failed`）与
`display snmp-agent statistics` 的 PDU 计数。**账上的增量是「设备有没有试发」的一手读数。**

```bash
backend/.venv/bin/python test/2026-11-05-trap-retest/phy_monitor.py --arm A --seconds 420
```
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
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

TARGET_IP = "192.127.241.27"
SWITCH_ID = 3172
PORT_FULL = "GigabitEthernet0/0/2"
PORT_SHORT = "GE0/0/2"
BANNER = ("Info: The max number of VTY", "of current VTY users on line",
          "The current login time is")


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


def phy_line(brief: str) -> tuple[str, str] | None:
    """返回 (PHY, Protocol)，按整列相等挑行。"""
    for ln in brief.splitlines():
        cols = ln.split()
        if cols and cols[0] in (PORT_FULL, PORT_SHORT):
            return (cols[1], cols[2] if len(cols) > 2 else "?")
    return None


def counters(text: str) -> dict:
    """VRP 是**「数字 标签」**（`      0 Inform-PDU sent`），第一版按「标签 数字」匹配
    于是整块漏读——漏读的读数与「设备没发」在结果上一模一样。两种顺序都收。"""
    out: dict = {}
    for ln in text.splitlines():
        low = ln.strip().lower()
        for key, label in (("inform-pdu sent", "inform_pdu_sent"),
                           ("trap-pdu accepted", "trap_pdu_accepted"),
                           ("notification count", "pending_queue")):
            m = re.search(rf"(\d+)\s+{key}|{key}[^0-9]*(\d+)", low)
            if m:
                out[label] = int(next(g for g in m.groups() if g))
        if "retries" in low and "sent" in low:          # per-target 那行
            m = re.search(r"retries\s+(\d+),\s*pending\s+(\d+),\s*sent\s+(\d+),"
                          r"\s*dropped\s+(\d+),\s*failed\s+(\d+),\s*confirmed\s+(\d+)", low)
            if m:
                out["per_target"] = dict(zip(
                    ("retries", "pending", "sent", "dropped", "failed", "confirmed"),
                    (int(x) for x in m.groups())))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arm", default="A")
    ap.add_argument("--seconds", type=float, default=420)
    args = ap.parse_args()

    cr = creds()          # 取一次就够，别为每个字段重开一个库会话
    c = ConnectHandler(device_type="huawei_vrp", host=TARGET_IP,
                       port=int(cr.get("ssh_port") or 22),
                       username=cr["ssh_username"], password=cr["ssh_password"],
                       conn_timeout=15, timeout=25, fast_cli=False)
    out_path = HERE / f"phy-{args.arm}-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.jsonl"
    prev = None
    flips = 0
    start = None
    fh = out_path.open("a", encoding="utf-8", newline="\n")
    t_end = time.time() + args.seconds
    n = 0
    try:
        while time.time() < t_end:
            brief = _clean(c.send_command("display interface brief", read_timeout=30))
            cur = phy_line(brief)
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            flip = (prev is not None and cur is not None and cur[0] != prev[0])
            if flip:
                flips += 1
            if flip:
                flips_logged = True
                print(f"  {now}  ★ PHY 翻转 {prev[0]}→{cur[0]}（第 {flips} 次）")
                fh.write(json.dumps({"at": now, "phy": cur, "flip": True,
                                     "event": "phy_flip"}, ensure_ascii=False) + "\n")
                fh.flush()
            if n % 8 == 0:                      # 每 ~16 秒取一次设备侧账
                st = _clean(c.send_command("display snmp-agent statistics", read_timeout=30))
                inf = _clean(c.send_command("display snmp-agent inform", read_timeout=30))
                snap = {"at": now, "phy": cur, "flip": flip,
                        **counters(st), **counters(inf)}
                if start is None:
                    start = snap
                fh.write(json.dumps(snap, ensure_ascii=False) + "\n")
                fh.flush()
                print(f"  {now} PHY={cur} 翻转={flips} "
                      f"计数={ {k: v for k, v in snap.items() if k not in ('at', 'phy', 'flip')} }")
            prev = cur
            n += 1
            time.sleep(2.0)
        print(f"\n窗口内 PHY 翻转 {flips} 次（6 次插拔应当 ≥12 次：每拔一次 down+up 各一行）")
        return 0
    finally:
        fh.close()
        c.disconnect()
        print(f"留档：{out_path.relative_to(ROOT)}")


if __name__ == "__main__":
    raise SystemExit(main())
