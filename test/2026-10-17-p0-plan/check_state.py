"""握手协议的一步：验证上一步的物理层效果 + 读当前累计收包数。

## 为什么要独立一个脚本

交互协议里「**用户确认 → 我验证 → 下一条**」是循环体，每一轮都要跑同一套检查。
写成脚本是为了**每轮用同一口径**——手工敲命令最容易在两轮之间换了写法，
而「上一轮查的到底是什么」记不清时，两次结果不能对比。

## 它回答三个问题

1. **动作真的发生了吗？**（`display interface brief` 的 PHY）
2. **收到 trap 了吗？**（`received.ndjson` 里 `kind=inform` 的行数与内容）
3. **对照 GET 还通吗？**（同文件里 `kind=get` 的 `ok`）——**这一条最容易被忽略，
   但它是「我们这一侧没坏」的唯一证据**

⚠ **三个问题必须一起看**。只看第 2 个问题时，「零包」有三种完全不同的原因：
设备没发 / 收到了但 USM 验签失败丢弃 / 接收端早就崩了。
第 1 与第 3 条就是用来排除后两种的。

```powershell
backend\\.venv\\Scripts\\python.exe -X utf8 test\\2026-10-17-p0-plan\\check_state.py --port 2
```
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

TARGET = "192.127.241.27"
SWITCH_ID = 3172
PORTS = {"1": "GigabitEthernet0/0/1", "2": "GigabitEthernet0/0/2"}
BANNER_MARKS = ("Info: The max number of VTY", "of current VTY users on line",
                "The current login time is")


def _clean(raw: str) -> str:
    keep = [ln for ln in raw.splitlines()
            if not any(ln.strip().startswith(m) for m in BANNER_MARKS)]
    return "\n".join(keep).strip()


def latest_run() -> Path | None:
    runs = sorted((p for p in HERE.glob("run-*") if p.is_dir()), key=lambda p: p.name)
    return runs[-1] if runs else None


def read_ndjson(run: Path) -> list[dict]:
    f = run / "received.ndjson"
    if not f.exists():
        return []
    out = []
    for line in f.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", default="1,2", help="要查的端口序号，逗号分隔")
    ap.add_argument("--mac", default="", help="额外查某个 MAC 是否在 FDB")
    args = ap.parse_args()

    print(f"检查时刻 {datetime.now().isoformat(timespec='seconds')}")

    # ---------- ① 收包与对照 ----------
    print()
    print("=" * 78)
    print("① 收包计数（流式文件）")
    print("=" * 78)
    run = latest_run()
    if run is None:
        print("    ★ 没有 run 目录 —— 采集器没起来")
        return 2
    rows = read_ndjson(run)
    informs = [r for r in rows if r["kind"] == "inform"]
    gets = [r for r in rows if r["kind"] == "get"]
    ok = [r for r in gets if r.get("ok")]
    print(f"    产物目录 {run.name}")
    print(f"    INFORM {len(informs)} 条 / 对照 GET {len(ok)}/{len(gets)} 成功")
    if gets:
        print(f"    对照最后一次 GET：{datetime.fromtimestamp(gets[-1]['t']).isoformat(timespec='seconds')}")
    for r in informs:
        print()
        print(f"    ── #{r['seq']} {r['at']} state_ref={r['state_ref']} "
              f"engineID={r['security_engine_id']}")
        for vb in r["varbinds"]:
            v = vb.get("text") or vb.get("hex") or vb.get("int") or vb.get("str")
            print(f"       {vb['oid']:<46} = {v}")

    # ---------- ② 物理层 ----------
    print()
    print("=" * 78)
    print("② 物理层（display interface brief）")
    print("=" * 78)
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    with Session(make_engine(pwd)) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, sshp)

    from netmiko import ConnectHandler
    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)
    try:
        ns = _clean(conn.send_command(
            "display current-configuration | include sysname", read_timeout=30))
        if "test" not in ns:
            print(f"    !! sysname={ns!r}，不是 .27，断开")
            return 2
        raw = _clean(conn.send_command("display interface brief", read_timeout=90))
        want = [PORTS[p.strip()] for p in args.port.split(",") if p.strip() in PORTS]
        # ★ 端口名要跟一个空格再比。`startswith("GigabitEthernet0/0/1")` 会把
        # `GigabitEthernet0/0/10`~`/0/19` 一并匹配上——第一版就把那十行全打了出来，
        # 真正的 /0/1 状态反而淹在里面。**过滤条件写松了不会报错，只会多给行。**
        for ln in raw.splitlines():
            s_ = ln.strip()
            if any(s_.startswith(name + " ") for name in want):
                print(f"    {s_}")

        if args.mac:
            print()
            print(f"    ---- FDB 查 {args.mac} ----")
            m = _clean(conn.send_command(
                f"display mac-address | include {args.mac}", read_timeout=60))
            hits = [ln for ln in m.splitlines() if args.mac.lower() in ln.lower()]
            if hits:
                for ln in hits:
                    print(f"      {ln.strip()}")
            else:
                print("      <没有>")
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())