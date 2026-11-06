"""**ifLastChange 到底刷不刷新**——60~240 秒的微型定论实验，按设备时钟取样。

要判的事很简单：如果这个口的 `ifLastChange` 会随真实插拔前进，那么
「距上次变化 = sysUpTime − ifLastChange」应该在**拔的那一刻之后掉到几秒**；
如果它不刷新，这个数只会一直涨（今天 18:0x 的十几轮拔插之后它仍是 50547.8 秒，正是这个形态）。

三条纪律决定了写法：

1. **两个 OID 放进同一次 GET**。`if_change.py` 模块说明里写的是「walk 一列要好几包，
   `sysUpTime` 与 `ifLastChange` 不在同一个包里」——那是 walk 的问题；GET 同一响应里取，
   两者天然同刻，差值才有意义。
2. **只用设备时间轴**。VM 时钟在本会话中途被同步前移了约 14 小时，
   任何跨跳变的墙上钟减法都是废数（我第一版就栽在这里）。
   所以输出里**只有 tick 与秒差**，不出现本地时间差值判据。
3. **不写设备**：纯 GET，不碰 CLI 配置，不进 system-view。PHY 侧只读 `display interface`
   的 counters 做旁证（`link drops` 会随真实拔插增长，那是设备自己记的另一把尺子）。

```bash
backend/.venv/bin/python test/2026-11-05-trap-retest/iflc_watch.py --seconds 240
```
"""

from __future__ import annotations

import argparse
import asyncio
import json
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

from netpulse.checks import IF_LAST_CHANGE  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.models import CredentialProfile, Switch, SwitchPort  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

SWITCH_ID = 3172
PORT_FULL = "GigabitEthernet0/0/2"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=240)
    ap.add_argument("--every", type=float, default=3.0)
    ap.add_argument("--ifindex", type=int, default=0, help="0 = 从库里按端口名取")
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
        sp = s.scalars(select(SwitchPort).where(
            SwitchPort.switch_id == SWITCH_ID, SwitchPort.port_name == PORT_FULL)).first()
    ifindex = args.ifindex or (sp.port_ifindex if sp else 0)
    if not ifindex:
        print("!! 取不到 ifindex"); return 1

    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd)

    print(f"监视 {PORT_FULL}（ifindex={ifindex}）· 每 {args.every:.0f} 秒一次 GET"
          f"（sysUpTime + ifLastChange 同一响应）· 窗口 {args.seconds:.0f} 秒")
    print("判据：age 秒数在拔下之后应当**掉到个位数**；一直涨 = 不刷新。\n")

    async def run() -> list[dict]:
        eng = SnmpEngine()
        target = await UdpTransportTarget.create((creds["ip_address"], 161),
                                                 timeout=5, retries=0)
        objs = (ObjectType(ObjectIdentity(SYS_UPTIME)),
                ObjectType(ObjectIdentity(f"{IF_LAST_CHANGE}.{ifindex}")))
        out, last_val, changed_events = [], None, []
        t_end = time.time() + args.seconds
        while time.time() < t_end:
            errI, errS, _i, vbs = await get_cmd(eng, _userdata(creds), target,
                                                ContextData(), *objs)
            rec = {"at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            if errI or errS or not vbs:
                rec["err"] = errI or str(errS) or "空响应"
            else:
                su = int(str(vbs[0][1]).split()[0])
                lc = int(str(vbs[1][1]).split()[0])
                rec.update(sys_up=su, if_last_change=lc, age_sec=round((su - lc) / 100.0, 1))
                if last_val is not None and lc != last_val:
                    rec["tick_advanced"] = (lc - last_val) / 100.0
                    changed_events.append(rec)
                last_val = lc
                print(f"  {rec['at_utc']}  sysUpTime={su}  ifLastChange={lc}  "
                      f"距上次变化={rec['age_sec']:>9.1f}s"
                      + (f"   ★ tick 前进 {rec['tick_advanced']:.1f}s"
                         if rec.get("tick_advanced") is not None else ""))
            out.append(rec)
            await asyncio.sleep(args.every)
        eng.close_dispatcher()
        return out

    rows = asyncio.run(run())
    good = [r for r in rows if "age_sec" in r]
    errs = [r for r in rows if r.get("err")]
    p = HERE / f"iflc-watch-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.json"
    p.write_text(json.dumps({"ifindex": ifindex, "port": PORT_FULL,
                             "read_errors": len(errs), "rows": rows},
                            ensure_ascii=False, indent=2), encoding="utf-8")
    if not good:
        print(f"\n!! 窗口内一次都没读到（{len(errs)} 次失败）——**这是探针/凭据问题，不是设备行为**")
        return 1
    adv = [r for r in good if r.get("tick_advanced") is not None]
    print(f"\n读数 {len(good)} 次（失败 {len(errs)}）· ifLastChange 前进次数：{len(adv)}")
    print(f"age 区间：{min(r['age_sec'] for r in good):.1f}s → {max(r['age_sec'] for r in good):.1f}s")
    if adv:
        print("结论：**会刷新**——V7 §4.3 那句保持，本轮 18:0x 那次读数是采样时机问题。")
    else:
        print("结论：**在真实拔插下没有前进**（如果窗口内确实拔过线）——"
              "§4.3 的「完全不依赖 Trap 就能拿到变化时刻」需要按此收窄。")
    print(f"留档：{p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
