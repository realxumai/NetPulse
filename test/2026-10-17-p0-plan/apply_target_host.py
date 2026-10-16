"""配 / 撤销 `snmp-agent target-host inform`。**本目录里唯一会写设备配置的脚本。**

## 为什么要单独一个脚本

交互协议要求「随时能停」。所以下发与撤销必须**对称、可重复、且不依赖记忆**——
收尾时只跑 `--undo`，不要临时手敲命令（手敲最容易错形态，见下）。

## 三个必须照抄不照猜的形态（都来自 10-14/10-16 真机实测）

1. **只能在 `system-view` 下发。** 第一版在 user view 里发整条命令，
   报 `Error: Unrecognized command found at '^' position.`（本仓库第 7 次同款「凭印象写命令形态」）。
   `send_config_set` 会自动进 system-view，所以用它而不是 `send_command`。
2. **撤销的参数形态与正向不同**：
   - 正向完整：`… params securityname u1 v3 privacy` ✅
   - **撤销：`… params securityname u1`（截断到用户名）** ✅ 成功
   - 正向的完整形态用来撤销 → `Error: Too many parameters`
   - **不带 `params`** → `Error: Incomplete command`
   **形态相同不代表参数集合相同**——这是纪律的具体反例。
3. **`sys-info version` 的 Trap 行随 target-host 自动联动**，
   所以**不要**另发 `sys-info version trap v3`（那条命令不存在），
   读那一行只是为了确认联动。

## 绝不做的事

- **不发 `snmp-agent trap enable`** —— 它会留**不可撤销的 `undo` 残留**，
  `.27` 已经因为 10-14 的实验带了一条（V7 §18 第一条）。
- **不发任何 `save` / `write memory`**。V7 硬约束：准入类下发永不保存。

```powershell
backend\\.venv\\Scripts\\python.exe -X utf8 ... apply_target_host.py --apply
backend\\.venv\\Scripts\\python.exe -X utf8 ... apply_target_host.py --undo
```
"""

from __future__ import annotations

import argparse
import hashlib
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
RECV = "192.127.32.20"
USER = "u1"

ADD = (f"snmp-agent target-host inform address udp-domain {RECV} "
       f"params securityname {USER} v3 privacy")
# ★ 撤销用**截断形态**（10-14 实测）：带 v3 privacy 会 Too many parameters
DEL = f"undo snmp-agent target-host inform address udp-domain {RECV} params securityname {USER}"

BANNER_MARKS = ("Info: The max number of VTY", "of current VTY users on line",
                "The current login time is")


def _clean(raw: str) -> str:
    keep = [ln for ln in raw.splitlines()
            if not any(ln.strip().startswith(m) for m in BANNER_MARKS)]
    return "\n".join(keep).strip()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--apply", action="store_true")
    g.add_argument("--undo", action="store_true")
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

    from netmiko import ConnectHandler
    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)
    out = {"at": datetime.now().isoformat(timespec="seconds"),
           "action": "apply" if args.apply else "undo",
           "cmd_add": ADD, "cmd_del": DEL}

    def sh(cmd, t=60):
        try:
            return _clean(conn.send_command(cmd, read_timeout=t))
        except Exception as exc:  # noqa: BLE001
            return f"<ERR {type(exc).__name__}: {exc}>"

    def cfg_sha():
        return hashlib.sha256(sh("display current-configuration", 90).encode()).hexdigest()

    try:
        # sysname 先核对：不是 .27 立刻退出（AGENTS.md 硬要求）
        expect = "test"
        ns = sh("display current-configuration | include sysname", 30)
        out["sysname"] = ns
        if expect not in ns:
            print(f"!! sysname = {ns!r}，不是 .27，断开")
            return 2
        print(f"sysname 核对通过：{ns}")

        before = cfg_sha()
        out["sha_before"] = before
        print(f"操作前 sha256 {before[:16]}…")

        print(f"\nsys-info version 联动前：\n{sh('display current-configuration | include sys-info', 30)}")

        if args.apply:
            print(f"\n下发：\n  {ADD}")
            res = conn.send_config_set([ADD], read_timeout=30)
            out["echo"] = res if isinstance(res, str) else str(res)
            print(res if isinstance(res, str) else "")
            readback = sh("display snmp-agent target-host", 30)
            out["readback"] = readback
            print(f"\n读回 display snmp-agent target-host：\n{readback}")
            print(f"\nsys-info version 联动后：\n{sh('display current-configuration | include sys-info', 30)}")
            after = cfg_sha()
            out["sha_after"] = after
            print(f"\n操作后 sha256 {after[:16]}…  "
                  f"{'（变了是预期的：多了一行 target-host）' if after != before else '（未变 ★ 异常）'}")
        else:
            print(f"\n撤销（**截断形态**）：\n  {DEL}")
            res = conn.send_config_set([DEL], read_timeout=30)
            out["echo"] = res if isinstance(res, str) else str(res)
            print(res if isinstance(res, str) else "")
            readback = sh("display snmp-agent target-host", 30)
            out["readback"] = readback
            print(f"\n读回 display snmp-agent target-host：\n{readback or '<空>'}")
            print(f"\nsys-info version 联动后：\n{sh('display current-configuration | include sys-info', 30)}")
            after = cfg_sha()
            out["sha_after"] = after
            same = after == before
            out["sha_restored"] = same
            print(f"\n撤销后 sha256 {after[:16]}…  "
                  f"{'与基线一致 ✅ 无残留' if same else '★ 与操作前不一致 —— 有残留，要查'}")
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    p = HERE / f"target-host-{out['action']}-{stamp}.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    print(f"\n-> {p.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())