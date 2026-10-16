"""收尾：把 `.27` 恢复到本轮动手之前的基线。**必须可重复执行。**

## 本轮动过设备三处，逐条列清

| # | 动过什么 | 谁动的 | 基线 | 怎么恢复 |
|---|---|---|---|---|
| 1 | `snmp-agent target-host inform` | 本脚本 `--apply` | **无** | `undo … params securityname u1`（**截断形态**） |
| 2 | `GE0/0/2` 的 `port default vlan 321` | **用户**（说「设置成能通网的 vlan」） | **`port default vlan 13`** | 直接下发 `port default vlan 13` |
| 3 | `GE0/0/1` 的物理链路 | 用户（网线拔走） | `up`（挂着测试设备） | **配置无需动**，插回去即可恢复 |

第 3 条**不是配置变更**，`running config` 不受影响 —— **所以判据是 sha256，不是「三个口都恢复原状」**。

## 判据只有一个：sha256 == 3963c554…

基线是 10-16 记录的 `3963c5541a304e6a…`。恢复到它就说明**配置层面无残留**。
`GE0/0/1` 的物理状态会变（网线在用户手上），但那不写配置。

⚠ **必须逐字节比对，不能靠「读起来差不多」**。10-14 吃过一次教训：
探针把 `return` 当段落边界，从目标端口一路抓到文件末尾，
于是「shutdown 进了 saved-configuration」这个**错误结论差点推翻 V7 的一条硬约束**。

## 顺带记一条设备侧的既有状态

基线里 `GE0/0/2` 是 `port default vlan 13`，而 **`display vlan 13` 报
`Error: The VLAN does not exist.`** —— **这个 VLAN 在这台设备上本来就不存在**。
不是本轮造成的，也不是 10-14 的实验造成的（10-14 记录「8 个实验端口全部逐字节回到基线」）。
**恢复时照原样写回 13，不要「顺手改成存在的 VLAN」** —— 那是把修复混进收尾，
真出问题时没人分得清是本来就错还是刚改的。

```powershell
backend\\.venv\\Scripts\\python.exe -X utf8 test\\2026-10-17-p0-plan\\restore_baseline.py
```
"""

from __future__ import annotations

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
BASELINE_SHA = "3963c5541a304e6a"          # 10-16 记录
BASELINE_VLAN_2 = "port default vlan 13"   # GE0/0/2 的基线
DEL_TARGET = (f"undo snmp-agent target-host inform address udp-domain {RECV} "
              f"params securityname {USER}")   # ★ 截断形态

BANNER_MARKS = ("Info: The max number of VTY", "of current VTY users on line",
                "The current login time is")


def _clean(raw: str) -> str:
    keep = [ln for ln in raw.splitlines()
            if not any(ln.strip().startswith(m) for m in BANNER_MARKS)]
    return "\n".join(keep).strip()


def main() -> int:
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
           "baseline_sha_prefix": BASELINE_SHA}

    def sh(cmd, t=60):
        try:
            return _clean(conn.send_command(cmd, read_timeout=t))
        except Exception as exc:  # noqa: BLE001
            return f"<ERR {type(exc).__name__}: {exc}>"

    def sha():
        return hashlib.sha256(sh("display current-configuration", 90).encode()).hexdigest()

    try:
        ns = sh("display current-configuration | include sysname", 30)
        out["sysname"] = ns
        if "test" not in ns:
            print(f"!! sysname={ns!r}，不是 .27，断开")
            return 2
        print(f"sysname 核对通过：{ns}")

        before = sha()
        out["sha_before"] = before
        print(f"\n收尾前 sha256 {before[:16]}…")

        # ---- ① GE0/0/2 的 vlan ----
        print("=" * 78)
        print("① GE0/0/2 的 port default vlan")
        print("=" * 78)
        cur = sh("display current-configuration interface GigabitEthernet0/0/2", 30)
        out["ge2_before"] = cur
        print(cur)
        if BASELINE_VLAN_2 in cur:
            print(f"    已是基线 `{BASELINE_VLAN_2}`，不动")
        else:
            print(f"    下发恢复：{BASELINE_VLAN_2}")
            res = conn.send_config_set([f"interface GigabitEthernet0/0/2",
                                        BASELINE_VLAN_2], read_timeout=30)
            out["ge2_echo"] = res if isinstance(res, str) else str(res)
            print(res)
            print("    读回：")
            print(sh("display current-configuration interface GigabitEthernet0/0/2", 30))

        # ---- ② target-host ----
        print()
        print("=" * 78)
        print("② snmp-agent target-host")
        print("=" * 78)
        th = sh("display snmp-agent target-host", 30)
        out["target_before"] = th
        if not th.strip():
            print("    没有 target-host，无需撤销")
        else:
            print(f"    撤销（截断形态）：\n      {DEL_TARGET}")
            res = conn.send_config_set([DEL_TARGET], read_timeout=30)
            out["target_echo"] = res if isinstance(res, str) else str(res)
            print(res)
            rb = sh("display snmp-agent target-host", 30)
            out["target_readback"] = rb
            print(f"    读回：{rb or '<空 ✅>'}")

        # ---- ③ 判据 ----
        print()
        print("=" * 78)
        print("③ 判据：sha256 是否回到基线")
        print("=" * 78)
        after = sha()
        out["sha_after"] = after
        ok = after.startswith(BASELINE_SHA)
        out["restored"] = ok
        print(f"    基线 {BASELINE_SHA}…")
        print(f"    现在 {after[:16]}…  {'✅ 一致 —— 配置层面无残留' if ok else '★★ 不一致'}")
        if not ok:
            print("\n    ---- 差异定位 ----")
            import difflib
            cur_txt = sh("display current-configuration", 90).splitlines()
            out["diff_left"] = cur_txt
            print("    （当前配置已存 restore-baseline-*.json 的 diff_left）")
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    p = HERE / f"restore-baseline-{stamp}.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    print(f"\n-> {p.name}")
    return 0 if out.get("restored") else 1


if __name__ == "__main__":
    raise SystemExit(main())