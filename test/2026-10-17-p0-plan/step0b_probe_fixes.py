"""第 0 步 **0b 段：修掉 0a 里探针自己的三个错，并判定 P0-1a 的存废。**

## 0a 暴露的三个探针错误（**全都是「先查探针」这一侧**，不是设备的错）

1. **SNMP GET 报 `TypeError: 'async for' requires an object with __aiter__`** ——
   我把 `get_cmd` 当异步生成器用。产品里 `mac_probe._get_scalars` 是
   **直接 `await` 拿四元组**。照抄产品那份即可，不自己判断 API 形态。
2. **`display snmp-agent trap all` 的特征一个都没匹配到** ——
   实际格式是 `Feature name: <名>` 分节，而我按「行首就是特征名」去 `startswith`。
   **盘上 1401 行里有 RUMNG 的 `FMRuMngRuPortLinkDown/Up`，两次全被我的正则滤掉了。**
   这就是本仓库反复吃过的那一课：**探针报「没有」时，先怀疑探针。**
3. **`display mac-address 2b67cf2452` 报 `Wrong parameter`** ——
   该命令不接受 MAC 形参。要用 `| include`。

## 本段要判定的：P0-1a（设备侧 trap 日志）还做不做

0a 试了 `display snmp-agent trap log` / `buffer` / `history`，三条全部
`Error: Unrecognized command found at '^' position.`
**Unrecognized 与 Incomplete 是两件事**：前者是关键字在当前视图不被识别，后者是缺参数。
所以这三条要么设备没实现、要么命令名不对。本段打一次
`display snmp-agent trap ?` 来分辨——

**为什么这条 `?` 是安全的**：AGENTS.md 的边界是「末层还缺必填参数时 `?` 必然打印帮助、
不可能执行；参数已完整时 `?` 会把命令执行掉」。`display snmp-agent trap` 后面
必然还有子命令要选，属于「缺参数」那一类，**且 `display` 是只读的、无副作用**。
10-16 栽的那次是 `snmp-agent trap enable feature-name IFNET ?`——**配置命令**、
且 `trap-name` 可选所以 `<cr>` 能执行。两者的差别正在于「只读 vs 配置」与「缺不缺参数」。

```powershell
backend\\.venv\\Scripts\\python.exe -X utf8 test\\2026-10-17-p0-plan\\step0b_probe_fixes.py
```
"""

from __future__ import annotations

import asyncio
import json
import re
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
RECV_ADDR = "192.127.32.20"
TEST_MAC = "2b67cf2452"

BANNER_MARKS = ("Info: The max number of VTY",
                "of current VTY users on line",
                "The current login time is")


def _clean(raw: str) -> str:
    keep = [ln for ln in raw.splitlines()
            if not any(ln.strip().startswith(m) for m in BANNER_MARKS)]
    return "\n".join(keep).strip()


def load_creds():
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
    return creds


async def _snmp_get(creds: dict, oid: str) -> dict:
    """★ 修 1：`get_cmd` 是 **直接 await 拿四元组**，不是异步生成器。
    照抄 `mac_probe._get_scalars` 的调用形态，不自己判断 API。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd)
    from netpulse.mac_probe import _userdata

    engine = SnmpEngine()
    try:
        target = await UdpTransportTarget.create(
            (creds["ip_address"], 161), timeout=5, retries=0)
        err_i, err_s, _idx, varbinds = await asyncio.wait_for(
            get_cmd(engine, _userdata(creds), target, ContextData(),
                    *[ObjectType(ObjectIdentity(oid)) for oid in (oid,)]),
            timeout=10)
        return {"oid": oid, "version": creds.get("snmp_version"),
                "error": err_i, "errorStatus": str(err_s) if err_s else None,
                "varbinds": [(str(n), str(v)) for n, v in (varbinds or [])]}
    except asyncio.TimeoutError:
        return {"oid": oid, "error": "timeout"}
    finally:
        engine.close_dispatcher()


def parse_trap_all(text: str) -> dict:
    """★ 修 2：格式是 `Feature name: <名>` 分节，节内三列
    `Trap name / Default switch status / Current switch status`。"""
    features: dict[str, list[dict]] = {}
    cur = None
    for ln in text.splitlines():
        m = re.match(r"\s*Feature name:\s*(\S+)", ln)
        if m:
            cur = m.group(1)
            features[cur] = []
            continue
        if not cur:
            continue
        parts = ln.split()
        if len(parts) >= 3 and parts[1] in ("on", "off") and parts[2] in ("on", "off"):
            features[cur].append({"trap": parts[0], "default": parts[1],
                                   "current": parts[2]})
        elif len(parts) == 2 and parts[1] in ("on", "off"):
            # 长 trap 名会折行，默认值与当前值被拆到下一行
            if features[cur] and "default" not in features[cur][-1]:
                features[cur][-1]["default"] = parts[1]
    return features


def main() -> int:
    out = {"collected_at": datetime.now().isoformat(timespec="seconds")}

    print("=" * 78)
    print("① 本机是否有接收地址 192.127.32.20（绑不上就白配 target-host）")
    print("=" * 78)
    import socket
    try:
        host_ips = {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None)}
    except Exception:  # noqa: BLE001
        host_ips = set()
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("192.127.241.27", 161))
        primary = probe.getsockname()[0]
        probe.close()
    except Exception as exc:  # noqa: BLE001
        primary = f"<{type(exc).__name__}>"
    print(f"    主机名解析到的 IP：{sorted(host_ips)}")
    print(f"    UDP 连 .27:161 所选出接口的源 IP：{primary}")
    print(f"    ★ 接收地址 {RECV_ADDR} 是否在列表里："
          f"{'是' if RECV_ADDR in host_ips or RECV_ADDR == primary else '否 —— 要改接收地址'}")
    out["host_ips"] = sorted(host_ips)
    out["primary_source_ip"] = primary

    print()
    print("=" * 78)
    print("② 修 1：SNMP GET sysDescr.0（v3）")
    print("=" * 78)
    creds = load_creds()
    for oid in ("1.3.6.1.2.1.1.1.0", "1.3.6.1.2.1.1.5.0", "1.3.6.1.2.1.1.2.0"):
        r = asyncio.run(_snmp_get(creds, oid))
        print(f"    {oid}")
        print(f"       error={r['error']} status={r['errorStatus']}")
        for n, v in r["varbinds"]:
            print(f"       {n} = {v[:90]}")
        out.setdefault("snmp_gets", []).append(r)

    # ---------- SSH ----------
    from netmiko import ConnectHandler
    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)

    def run(cmd: str, t: int = 60):
        try:
            raw = conn.send_command(cmd, read_timeout=t)
            return {"cmd": cmd, "ok": True, "text": _clean(raw)}
        except Exception as exc:  # noqa: BLE001
            return {"cmd": cmd, "ok": False, "error": f"{type(exc).__name__}: {exc}"}

    try:
        print()
        print("=" * 78)
        print("③ P0-1a 存废判定：`display snmp-agent trap ?`")
        print("=" * 78)
        r = run("display snmp-agent trap ?", 30)
        out["trap_help"] = r
        if r["ok"]:
            print(f"    {r['text']}")
        else:
            print(f"    FAIL {r['error']}")

        print()
        print("=" * 78)
        print("④ 修 2：trap all 的特征解析")
        print("=" * 78)
        r = run("display snmp-agent trap all", 60)
        if r["ok"]:
            feats = parse_trap_all(r["text"])
            out["features"] = {k: v for k, v in feats.items()}
            print(f"    解析出 {len(feats)} 个特征，"
                  f"{sum(len(v) for v in feats.values())} 条 trap")
            for key in ("RUMNG", "IFNET", "LLDP", "MACTAB", "TRUNK", "SWITCH"):
                items = feats.get(key)
                if items is None:
                    print(f"    {key:<8} 本机没有这个特征名")
                    continue
                on = [i for i in items if i["current"] == "on"]
                print(f"    {key:<8} {len(items):>3} 条，当前开 {len(on):>3}")
                for i in items:
                    if any(k in i["trap"] for k in ("LinkDown", "LinkUp", "MacAging",
                                                    "MacLearn", "MacDel", "PortUp", "PortDown")):
                        print(f"       ★ {i['trap']:<38} {i['current']}")
            print()
            r2 = run(f"display mac-address | include {TEST_MAC}", 60)
            print(f"    [{'OK  ' if r2['ok'] else 'FAIL'}] display mac-address | include {TEST_MAC}")
            print("     ", (r2["text"] or r2.get("error"))[:300])
            out["test_mac"] = r2
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    p = HERE / f"step0b-{stamp}.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    print(f"\n-> {p.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())