"""把单台设备的 `local-engineid` 回填进 `switches.snmp_engine_id`（B1 剩下的那一项）。

```bash
# 只读预演（默认）：连设备取值、打印、**不写库**
backend/.venv/bin/python test/2026-11-06-trap-arms/backfill_engine_id.py --switch-id 3172
# 真写
backend/.venv/bin/python test/2026-11-06-trap-arms/backfill_engine_id.py --switch-id 3172 --confirm YES
```

## 为什么不用 SNMP 取

`snmpEngineID.0`（`1.3.6.1.6.3.10.2.1.1.0`）华为不实现，B2 实查过一次是 noSuchObject。
`display snmp-agent local-engineid` 是唯一一手来源，所以只能 SSH 只读。

## 为什么一条一条来，不做批量

77 台批量要 77 次 SSH；而这一列**填错的后果是静默的**——`plan_registrations()`
按 `(engineID, securityName)` 注册，写错一个字符，那台设备的 TRAP 会以
`usmStatsUnknownUserNames` 被拒，而界面上只会显示「没收到」。
所以本期只回填 `.27`（B1.6 要用它），批量等 B1 单独排窗口。

## 三道闸

1. sysname 必须等于期望值（默认 `test`），不符不写。
2. 取到的值必须匹配 `^[0-9A-Fa-f]{10,64}$`（十六进制、偶数长度、合法长度区间），
   且**不能等于接收端自己那条本地 EID**（那是 `80004FB8…` 开头的 PySNMP 默认值，
   填成它等于把所有设备指到同一条注册上）。
3. 已有值且与新值不同 → **默认不覆盖**，要求显式 `--overwrite`；
   报「改过」比默默改掉更有用。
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

BANNER = ("Info: The max number of VTY", "of current VTY users on line",
          "The current login time is")
#: PySNMP 自建引擎的 EID 前缀（`80004FB8` + "local" 的十六进制）。设备绝不该是这个。
PYSNMP_PREFIX = "80004FB8"


def _clean(raw: str) -> str:
    return "\n".join(ln for ln in raw.splitlines()
                     if not any(ln.strip().startswith(m) for m in BANNER)).strip()


def parse_engine_id(raw: str) -> str:
    """从 `SNMP local EngineID: 8000DD…` 里取十六进制串。取不到抛 ValueError。"""
    match = re.search(r"EngineID\s*[:：]\s*(0x)?([0-9A-Fa-f]+)", raw)
    if not match:
        raise ValueError(f"回显里没有 EngineID：{raw!r}")
    return match.group(2).upper()


def validate(value: str) -> str:
    if not re.fullmatch(r"[0-9A-F]{10,64}", value):
        raise ValueError(f"engineID 形状不对：{value!r}")
    if len(value) % 2:
        raise ValueError(f"engineID 长度为奇数（{len(value)}），不是字节串：{value!r}")
    if value.startswith(PYSNMP_PREFIX):
        raise ValueError(f"这是 PySNMP 自己的本地 EID（{value}），不是设备的值")
    return value


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--switch-id", type=int, default=3172)
    ap.add_argument("--expect-sysname", default="test")
    ap.add_argument("--confirm", default="", help="写库需要字面量 YES")
    ap.add_argument("--overwrite", action="store_true", help="已有值不同也覆盖")
    args = ap.parse_args()

    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())

    with Session(engine) as session:
        sw = session.scalars(select(Switch).where(Switch.id == args.switch_id)).one()
        prof = (session.get(CredentialProfile, sw.snmp_profile_id)
                if sw.snmp_profile_id else None)
        sshp = (session.get(CredentialProfile, sw.ssh_profile_id)
                if sw.ssh_profile_id else None)
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, sshp)
        before = sw.snmp_engine_id
        ip, name = sw.ip_address, sw.name

    conn = ConnectHandler(device_type="huawei_vrp", host=ip,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=15, timeout=40, fast_cli=False)
    result = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "switch_id": args.switch_id, "ip": ip, "name": name, "before": before}
    try:
        ns = _clean(conn.send_command("display current-configuration | include sysname",
                                      read_timeout=30))
        result["sysname"] = ns
        if args.expect_sysname not in ns:
            print(f"!! sysname={ns!r} 不含 {args.expect_sysname} —— 不写"); return 2
        raw = _clean(conn.send_command("display snmp-agent local-engineid", read_timeout=30))
        result["raw"] = raw
        try:
            value = validate(parse_engine_id(raw))
        except ValueError as exc:
            print(f"!! {exc}"); return 3
        result["value"] = value
        print(f"{name}（{ip}）local-engineid = {value}")
        print(f"库里现值：{before!r}")
    finally:
        conn.disconnect()

    if before == value:
        print("库里已经是这个值 —— 无需写库")
        result["action"] = "noop"
    elif before and not args.overwrite:
        print(f"⚠ 库里已有不同的值（{before}），要覆盖请加 --overwrite")
        result["action"] = "refused_existing"
    elif args.confirm != "YES":
        print("（预演）读到了，未写库。要写请加 --confirm YES")
        result["action"] = "dry_run"
    else:
        with Session(engine) as session:
            sw = session.get(Switch, args.switch_id)
            sw.snmp_engine_id = value
            session.commit()
        result["action"] = "written"
        print(f"已写库：{before!r} → {value}")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    p = HERE / f"engine-id-{args.switch_id}-{stamp}.json"
    p.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"留档：{p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
