"""判别实验：**拔下后保持 20 秒不插**，看 `ifOperStatus` 与 `ifLastChange` 各自怎么动。

为什么要这一轮：上一轮（`iflc-watch`）记到 `ifLastChange` 随真实插拔前进了 14 次，
方向是清楚的，但 **`sysUpTime − ifLastChange` 始终卡在 285~288 秒**，
最小值 285.3 秒、从没掉到个位数。两种解释都能写出这个形状，必须分开：

- **解释 A（时间基不同源）**：IF-MIB 里 `ifLastChange` 是「相对于 NMS 子系统上次初始化」的
  `sysUpTime`。若这台固件的该列时间基与全局 `sysUpTime` 差一个常数，
  那么 V7 §4.3 的换算式就会**系统性偏一个固定秒数**，「精确到 0.01 秒」这句话就得改。
- **解释 B（我们看到的本来就是真的）**：285 秒就是「最近一次真实变化」到读数时刻的距离，
  因为该口一直在按 ~285 秒的节奏变化，或变化后一直没再变。

**判据只有一条**：让链路**持续 down 20 秒**。
期间 `ifOperStatus.8` 必须变成 `down(2)`；此时 `ifLastChange` 若**贴近 sysUpTime**
（age ≈ 0~3 秒，且整个 down 期间随 sysUpTime 一起涨）→ 解释 B，列是正常的，
换算式可用；若 **age 仍然 ~285 秒不动**（甚至值不变）→ 解释 A，这台上的换算有固定偏差。
插回之后再读一次，看 up 的那一刻 age 是否归零。

只用一次 GET 同时取三个对象，保证同一个 `sysUpTime` 时刻；纯读，不写设备。

```bash
backend/.venv/bin/python test/2026-11-05-trap-retest/iflc_hold.py --seconds 150
```
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path("test/2026-11-05-trap-retest").resolve()
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

SWITCH_ID = 3172
IFINDEX = 8
OIDS = [("sysUpTime", "1.3.6.1.2.1.1.3.0"),
        (f"ifOperStatus.{IFINDEX}", f"1.3.6.1.2.1.2.2.1.8.{IFINDEX}"),
        (f"ifLastChange.{IFINDEX}", f"1.3.6.1.2.1.2.2.1.9.{IFINDEX}")]


def tick(v: str) -> int | None:
    m = re.search(r"\((\d+)\)|^(\d+)", v.strip())
    if not m:
        return None
    return int(m.group(1) or m.group(2))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=150)
    ap.add_argument("--every", type=float, default=2.0)
    args = ap.parse_args()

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

    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd)

    async def run() -> list[dict]:
        eng = SnmpEngine()
        target = await UdpTransportTarget.create((creds["ip_address"], 161),
                                                 timeout=5, retries=0)
        objs = tuple(ObjectType(ObjectIdentity(o)) for _, o in OIDS)
        rows: list[dict] = []
        t_end = time.time() + args.seconds
        while time.time() < t_end:
            e1, e2, _i, vb = await get_cmd(eng, _userdata(creds), target, ContextData(), *objs)
            rec = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            if e1 or e2:
                rec["err"] = e1 or str(e2)
            else:
                # PySNMP 的 varbind 是 VarBind(oid, value)：vb[i][0] 是 OID、
                # vb[i][1] 才是值。按 (name,_),val 解包会抛 ValueError（仓库里已记过同款）。
                got = {name: str(vb[i][1]) for i, (name, _oid) in enumerate(OIDS)}
                su, op, lc = tick(got["sysUpTime"]), tick(got[OIDS[1][0]]), tick(got[OIDS[2][0]])
                rec.update(sys_up=su, oper=got[OIDS[1][0]], if_last_change=lc,
                           age_sec=round((su - lc) / 100.0, 1) if su and lc else None)
                print(f"  {rec['at']}  oper={got[OIDS[1][0]]:<12} "
                      f"ifLastChange={lc}  age={rec['age_sec']}s")
            rows.append(rec)
            await asyncio.sleep(args.every)
        eng.close_dispatcher()
        return rows

    rows = asyncio.run(run())
    good = [r for r in rows if r.get("age_sec") is not None]
    downs = [r for r in good if "down" in r["oper"]]
    p = HERE / f"iflc-hold-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.json"
    p.write_text(json.dumps({"ifindex": IFINDEX, "rows": rows}, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    print(f"\n读数 {len(good)} 次 · oper=down 的读数 {len(downs)} 次")
    if not downs:
        print("!! 窗口内没读到 down —— 说明保持时间不够、或线没拔对，**这轮不判**")
    else:
        ages = [r["age_sec"] for r in downs]
        print(f"down 期间 age 区间：{min(ages):.1f}s → {max(ages):.1f}s")
        print(f"down 期间 age **最小值**：{min(ages):.1f}s")
        if min(ages) <= 8:
            print("=> 解释 B：down 的那一刻列会归零贴近 sysUpTime，换算式可用；"
                  "上一轮恒定 285s 是「最近一次变化确实在 285 秒前」的样子。")
        else:
            print("=> 解释 A：持续 down 时 age 仍不归零 → 这台固件的 ifLastChange 与"
                  "全局 sysUpTime **差一个常数**，V7 §4.3 的换算式要按此收窄（不是不能用，"
                  "是要加固定偏差校正并改掉「0.01 秒」那句话）。")
    print(f"留档：{p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
