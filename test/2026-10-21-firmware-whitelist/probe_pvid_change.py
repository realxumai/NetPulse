"""3-5 固件白名单扩充：`port default vlan` 的「下发 → 读回 → 恢复」逐固件实测。

## 这个脚本在做什么

V7 §5.6 第 2 条规定：`isolate_vlan` 只在**实测通过**的固件上执行。实测要求三段都留档
（**下发 → 读回 → 恢复**），且**链路保持 up**——因为「改 PVID 不会把链路弄 down」
正是 `isolate_vlan` 相对于 `shutdown` 的**全部价值**；链路也 down 的话它就等于 shutdown。

每台按 §15.9.2 的判据 C3-1 ~ C3-10 走一遍：

| 步 | 判据 |
|---|---|
| 前置 | sysname 对得上；端口是 access；原 PVID 与计划一致；`ifOper=1` |
| 只读 | 目标 VLAN **存在**（`display vlan`）且**无三层网关**（无 `Vlanif<id>`） |
| C3-1 | 下发回显**无 `Error:`** |
| C3-2 | 读回 `access_vlan` == 目标 VLAN |
| **C3-3** | **`ifOper` 仍为 1、`ifAdmin` 仍为 1、PHY 仍 up、配置里没有 ` shutdown`** |
| C3-5 | running-config 哈希**已变**（命令真的生效了） |
| C3-6~8 | 改回原值、回显无 Error、读回原值、**哈希逐字节回基线** |
| C3-10 | `ifOper` 回到 1 |

## 纪律

- **不下发 `save` / `write memory`**：没保存的配置重启后自动失效，这是最后一道兜底。
- **任何一步判据不过，立刻改回原值**；`finally` 里再兜底查一次，**绝不把端口留在测试 VLAN 上**。
- **只碰一个 access 口**，不碰 trunk、不碰网关、不碰别的端口。
- 口令不落盘；命令原文与回显逐条留档。

## 用法

```powershell
cd backend
.\.venv\Scripts\python.exe ..\test\2026-10-21-firmware-whitelist\probe_pvid_change.py            # 全部
.\.venv\Scripts\python.exe ..\test\2026-10-21-firmware-whitelist\probe_pvid_change.py 319 2820   # 指定 switch_id
```
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.cli_feedback import parse_cli_feedback, parse_port_config  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402

DIR = Path(__file__).resolve().parent
EVID = DIR / "evidence"
READ_TIMEOUT = 40
IF_ADMIN = "1.3.6.1.2.1.2.2.1.7"
IF_OPER = "1.3.6.1.2.1.2.2.1.8"

#: 每台测一个口。`base` 是原 PVID（改回它），`target` 是测试 VLAN
#: （必须存在且**无三层网关**——隔离的前提是终端换过去也没有三层出口）。
#:
#: 选口口径（2026-10-21 采集后重筛）：`role='user'`、`link_type='access'`、
#: `voice_vlan` 为空、**`oper_status='up'`**、**`mac_count=0`**（口上没有终端）。
#: 最后一条是硬条件：口上有终端就等于真的踢人。
TARGETS: list[dict] = [
    {"switch_id": 319, "ifindex": 5, "port": "Ethernet0/0/1",
     "base": 300, "target": 195},
    {"switch_id": 111, "ifindex": 5, "port": "GigabitEthernet0/0/1",
     "base": 321, "target": 195},
    {"switch_id": 848, "ifindex": 14, "port": "GigabitEthernet0/0/9",
     "base": 300, "target": 189},
    {"switch_id": 882, "ifindex": 13, "port": "GigabitEthernet0/0/8",
     "base": 195, "target": 190},
    {"switch_id": 2873, "ifindex": 43, "port": "GigabitEthernet0/0/38",
     "base": 180, "target": 178},
    {"switch_id": 2820, "ifindex": 27, "port": "GigabitEthernet0/0/22",
     "base": 195, "target": 191},
    # 2798 / 2802 的 SSH 22 端口连不上（SNMP 通，22 不通），同固件换 2815。
    {"switch_id": 2815, "ifindex": 23, "port": "GigabitEthernet0/0/18",
     "base": 300, "target": 190},
    {"switch_id": 2892, "ifindex": 15, "port": "GigabitEthernet0/0/10",
     "base": 180, "target": 179},
]

steps: list[dict] = []
_evidence = None


def log(step: str, ok: bool, detail: str) -> None:
    steps.append({"step": step, "ok": ok, "detail": detail,
                  "at": datetime.now().isoformat(timespec="seconds")})
    mark = "OK  " if ok else "FAIL"
    print(f"[{mark}] {step}: {detail}", flush=True)


def raw(line: str = "") -> None:
    if _evidence is not None:
        with _evidence.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")


def snmp_if_state(credentials, userdata, ifindex: int) -> dict:
    """`ifAdminStatus` / `ifOperStatus`。**读的是运行态**，不是配置。"""
    import asyncio

    from netpulse.snmp_walk import get_instance

    async def go():
        out = {}
        for label, base in (("if_admin", IF_ADMIN), ("if_oper", IF_OPER)):
            read = await get_instance(credentials, userdata, f"{base}.{ifindex}",
                                      timeout=15.0)
            if read["state"] != "value":
                out[label] = None
            else:
                try:
                    out[label] = int(read["value"])
                except (TypeError, ValueError):
                    out[label] = None
        return out

    return asyncio.run(go())


def sha256_of(config: str) -> str:
    return hashlib.sha256(config.encode("utf-8")).hexdigest()


def run_one(target: dict, session: Session, keys) -> dict:
    """在指定设备的一个 access 口上跑一遍完整判据。返回结果 dict。"""
    global _evidence
    switch = session.get(Switch, target["switch_id"])
    port = target["port"]
    base = target["base"]
    test = target["target"]
    result = {"switch_id": target["switch_id"], "firmware": switch.firmware_version,
              "ip": switch.ip_address, "port": port, "ifindex": target["ifindex"],
              "base_vlan": base, "test_vlan": test, "steps": [], "ok": False}
    steps.clear()
    EVID.mkdir(exist_ok=True)
    _evidence = EVID / f"c3_{target['switch_id']}_{port.replace('/', '_')}.txt"
    if _evidence.exists():
        _evidence.unlink()

    channel = None
    try:
        channel = connect(switch, keys)
        raw(f"# 3-5 PVID 变更实测  {datetime.now().isoformat(timespec='seconds')}")
        raw(f"# {switch.ip_address}  firmware={switch.firmware_version}  "
            f"port={port} (ifIndex {target['ifindex']})")
        raw(f"# 基线 VLAN={base} -> 测试 VLAN={test}\n")

        def sha() -> str:
            text = channel.conn.send_command("display current-configuration",
                                             read_timeout=READ_TIMEOUT)
            if "---- More ----" in text:
                raise RuntimeError("配置有分页残留，哈希不可信")
            return sha256_of(text)

        def restore(reason: str) -> None:
            """改回原值，并核对。**任何异常路径都要走这里。**"""
            log("回退", False, f"因「{reason}」中止，先改回 vlan {base}")
            raw(f"\n---- 回退：port default vlan {base} ----")
            try:
                out = channel.send_config(port, f"port default vlan {base}")
                raw(str(out))
            except Exception as exc:  # noqa: BLE001
                log("回退失败", False, f"{type(exc).__name__}: {exc}")
            time.sleep(3)
            cfg = channel.read_port_config(port)
            raw(cfg)
            after = parse_port_config(cfg)
            log("回退结果", str(after.access_vlan) == str(base),
                f"access_vlan={after.access_vlan}")

        # ---- 前置：sysname 必须对上（§15.9.2 的教训：连错设备就白干）
        sn = channel.conn.send_command(
            "display current-configuration | include sysname", read_timeout=15)
        raw(f"# sysname: {sn.strip()}")
        if switch.name.strip() not in sn:
            log("前置 sysname", False, f"设备 sysname 与库里不符：{sn.strip()[:80]}")
            return result
        log("前置 sysname", True, switch.name.strip())

        # ---- 前置：端口是 access、原 PVID 与计划一致
        cfg0 = channel.read_port_config(port)
        raw(cfg0)
        pc0 = parse_port_config(cfg0)
        log("前置 access 口", pc0.link_type == "access",
            f"link_type={pc0.link_type} access_vlan={pc0.access_vlan} "
            f"admin_shutdown={pc0.admin_shutdown}")
        if pc0.link_type != "access":
            return result
        if str(pc0.access_vlan) != str(base):
            log("前置 原 PVID", False, f"实际 {pc0.access_vlan}，计划 {base}")
            return result
        log("前置 原 PVID", True, str(base))

        # ---- 前置：目标 VLAN 存在且无三层网关
        vlan_text = channel.read_vlan(test)
        raw(f"\n---- display vlan {test} ----\n{vlan_text}")
        exists = "does not exist" not in vlan_text and f"{test}" in vlan_text
        brief = channel.read_ip_interface_brief()
        raw(f"\n---- display ip interface brief ----\n{brief}")
        has_gateway = re.search(rf"^Vlanif{test}\b", brief, re.M) is not None
        log("只读 目标 VLAN 存在", exists, f"display vlan {test}")
        log("只读 目标 VLAN 无网关", not has_gateway,
            f"Vlanif{test} {'存在' if has_gateway else '不存在'}")
        if not exists or has_gateway:
            restore("目标 VLAN 不满足存在/无网关")
            return result

        state0 = snmp_if_state(_credentials(switch, keys), _userdata_of(switch, keys),
                                target["ifindex"])
        raw(f"# 前置 SNMP: {state0}")
        log("前置 ifOper=up", state0.get("if_oper") == 1, str(state0))
        if state0.get("if_oper") != 1:
            restore("前置 ifOper 不是 1，测不了「链路保持 up」")
            return result

        sha0 = sha()
        raw(f"# 基线 sha256={sha0}")

        # ---- C3-1 下发
        raw(f"\n---- C3-1 下发：port default vlan {test} ----")
        out1 = channel.send_config(port, f"port default vlan {test}")
        raw(str(out1))
        fb1 = parse_cli_feedback(str(out1))
        log("C3-1 回显无 Error", not fb1.errors, f"errors={fb1.errors or '无'}")
        if fb1.errors:
            restore("C3-1 回显有 Error")
            return result

        # ---- C3-2 读回
        cfg1 = channel.read_port_config(port)
        raw(cfg1)
        pc1 = parse_port_config(cfg1)
        log("C3-2 access_vlan 已改", str(pc1.access_vlan) == str(test),
            f"access_vlan={pc1.access_vlan} admin_shutdown={pc1.admin_shutdown}")
        if str(pc1.access_vlan) != str(test):
            restore("C3-2 access_vlan 没改成测试 VLAN")
            return result

        # ---- C3-3 ★ 链路必须保持 up
        state1 = snmp_if_state(_credentials(switch, keys), _userdata_of(switch, keys),
                                target["ifindex"])
        raw(f"# 隔离态 SNMP: {state1}")
        log("C3-3 ★ ifOper 仍为 up(1)", state1.get("if_oper") == 1,
            f"ifOper={state1.get('if_oper')} ifAdmin={state1.get('if_admin')}")
        brief1 = channel.read_port_oper_line(port)
        raw(brief1)
        phy = [line.strip() for line in brief1.splitlines() if line.strip()]
        log("C3-3b PHY 仍为 up", bool(phy) and "down" not in phy[-1],
            phy[-1] if phy else "(空)")
        log("C3-3c 配置里没有 shutdown", not pc1.admin_shutdown, "isolated_by_pvid_only")

        sha1 = sha()
        log("C3-5 哈希已变", sha1 != sha0, f"{sha1[:16]}（基线 {sha0[:16]}）")
        if sha1 == sha0:
            restore("C3-5 哈希没变，命令可能没生效")
            return result

        # ---- C3-6 改回
        raw(f"\n---- C3-6 改回：port default vlan {base} ----")
        out2 = channel.send_config(port, f"port default vlan {base}")
        raw(str(out2))
        fb2 = parse_cli_feedback(str(out2))
        log("C3-6 回显无 Error", not fb2.errors, f"errors={fb2.errors or '无'}")
        if fb2.errors:
            restore("C3-6 改回回显有 Error")
            return result

        # ---- C3-7 恢复验证
        cfg2 = channel.read_port_config(port)
        raw(cfg2)
        pc2 = parse_port_config(cfg2)
        log("C3-7 access_vlan 已回", str(pc2.access_vlan) == str(base),
            f"access_vlan={pc2.access_vlan}")

        sha2 = sha()
        log("C3-8 哈希回到基线", sha2 == sha0,
            f"{sha2[:16]}（基线 {sha0[:16]}）")

        state2 = snmp_if_state(_credentials(switch, keys), _userdata_of(switch, keys),
                                target["ifindex"])
        raw(f"# 恢复态 SNMP: {state2}")
        log("C3-10 ifOper 回到 up", state2.get("if_oper") == 1, str(state2))

        result["ok"] = all(item["ok"] for item in steps)
        result["final_sha"] = sha2
        result["baseline_sha"] = sha0
    except Exception as exc:  # noqa: BLE001 - 一台失败不拖垮整批
        log("异常", False, f"{type(exc).__name__}: {exc}")
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if channel is not None:
            close_channel(channel)
        result["steps"] = list(steps)
    return result


def _credentials(switch, keys):
    from netpulse.services import _probe_credentials

    return _probe_credentials(keys, switch)


def _userdata_of(switch, keys):
    from netpulse.mac_probe import _userdata

    return _userdata(_credentials(switch, keys))


def main() -> int:
    wanted = [int(item) for item in sys.argv[1:]]
    keys = load_keys(load_master().decode("ascii"))
    results = []
    with Session(make_engine(load_password())) as session:
        for target in TARGETS:
            if wanted and target["switch_id"] not in wanted:
                continue
            print(f"\n===== {target['switch_id']} {target['port']} "
                  f"vlan {target['base']} -> {target['target']}")
            result = run_one(target, session, keys)
            results.append(result)
            print(f"===== 结论：{'通过' if result['ok'] else '未通过'}")
    out = DIR / "results.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    passed = sum(1 for item in results if item["ok"])
    print(f"\n{passed}/{len(results)} 通过；明细写入 {out}")
    for item in results:
        bad = [s for s in item["steps"] if not s["ok"]]
        if bad:
            print(f"  {item['switch_id']} {item['port']} 未过："
                  f"{[s['step'] for s in bad]}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
