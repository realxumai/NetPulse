"""`shutdown` 固件白名单扩充：`shutdown` / `undo shutdown` 的「下发 → 读回 → 恢复」逐固件实测。

## 这个脚本在做什么

退场计划 `test/2026-10-21-shutdown-first/` 第 1 步：把 `checks.SHUTDOWN_TESTED_FIRMWARES`
从 2 条扩到 8 条。**为什么必须先扩它**：`shutdown` 现在只有 2 种固件实测过（10 台），
而 `isolate_vlan` 的固件白名单有 8 条（71 台）——**删掉 `isolate_vlan` 不会扩大可阻断面，
先把 `shutdown` 扩到同样 8 种固件，减法才成立。**

每台走一遍判据（与 3-5 的 C3 序列同款，判据项按 `shutdown` 的语义换）：

| 步 | 判据 |
|---|---|
| 前置 | sysname 对得上；端口是 access 或默认 access；配置里**没有 `voice-vlan`**；**`mac_count=0`**；`ifOper=1` |
| 前置 | **库里那一轮采集是新鲜的**（`switches.last_collect_time` 在 30 分钟内）——旧值不算数 |
| S-1 | 下发 `shutdown`，回显**无 `Error:`** |
| S-2 | 读回配置里出现**独立一行 ` shutdown`**（`admin_shutdown=True`） |
| S-3 | SNMP `ifAdminStatus=2`；`ifOperStatus=2`（**链路断**，这是 `shutdown` 与 `isolate_vlan` 的分界） |
| S-4 | CLI `display interface brief` 的 PHY 列是 `*down`（星号 = 管理性关闭） |
| S-5 | running-config 哈希**已变**（命令真的生效了） |
| S-6~8 | `undo shutdown`、回显无 Error、读回配置里**没有** `shutdown` 行、**哈希逐字节回基线** |
| S-10 | `ifOper` 回到 1；PHY 回到 up |

## 纪律

- **不下发 `save` / `write memory`**：没保存的配置重启后自动失效，这是最后一道兜底。
- **只碰一个空的 up access 口**：`mac_count=0` 是硬条件——**口上有终端就等于真的踢人**。
- **任何一步判据不过，立刻 `undo shutdown`**；`finally` 里再兜底查一次，
  **绝不把端口留在 down 状态**。
- 口令不落盘；命令原文与回显逐条留档。
- **实测期间不要跑整轮采集**（长事务会拖慢单测，也会干扰 `mac_count` 判定）。

## 用法

```powershell
cd backend
# 全部（每台约 30~60 秒）
.\.venv\Scripts\python.exe ..\test\2026-10-21-shutdown-whitelist\probe_shutdown.py
# 只跑指定设备
.\.venv\Scripts\python.exe ..\test\2026-10-21-shutdown-whitelist\probe_shutdown.py 319 2820
```

**跑之前先重跑一轮采集**（`POST /api/v1/collect/run` 或界面上的手工轮），让
`switch_ports.mac_count` 与 `switches.last_collect_time` 是当场的值。
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import datetime, timedelta, timezone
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
from netpulse.models import Switch, SwitchPort  # noqa: E402

DIR = Path(__file__).resolve().parent
EVID = DIR / "evidence"
READ_TIMEOUT = 40
IF_ADMIN = "1.3.6.1.2.1.2.2.1.7"
IF_OPER = "1.3.6.1.2.1.2.2.1.8"

#: 采集结果必须比这个时间新。**旧值不算数**——3-5 就是因为用了 13 小时前的
#: `mac_count` 才差点选到有终端的口。
COLLECT_FRESH_MIN = 30

#: 每台测一个口。选口口径与 3-5 完全相同：`role='user'`、`link_type` 为 `access`
#: 或没写、`voice_vlan` 为空、**`oper_status='up'`**、**`mac_count=0`**（口上没有终端）。
#:
#: 最后一条是硬条件：**口上有终端就等于真的踢人。**
TARGETS: list[dict] = [
    {"switch_id": 319, "ifindex": 5, "port": "Ethernet0/0/1"},
    {"switch_id": 111, "ifindex": 5, "port": "GigabitEthernet0/0/1"},
    {"switch_id": 848, "ifindex": 14, "port": "GigabitEthernet0/0/9"},
    {"switch_id": 882, "ifindex": 13, "port": "GigabitEthernet0/0/8"},
    {"switch_id": 2873, "ifindex": 43, "port": "GigabitEthernet0/0/38"},
    {"switch_id": 2820, "ifindex": 27, "port": "GigabitEthernet0/0/22"},
    # 2798 / 2802 的 SSH 22 端口连不上（SNMP 通，22 不通），同固件换 2815。
    # **端口名必须是设备接口视图的全名**：`switch_ports.port_name` 有时是 MAC 表
    # `Learned-From` 列的短名（`GE0/0/18`），而 `interface GE0/0/18` 在设备上
    # 报 `Error: Wrong parameter found at '^' position.`（本轮踩到，2026-10-21）。
    {"switch_id": 2815, "ifindex": 23, "port": "GigabitEthernet0/0/18"},
    {"switch_id": 2892, "ifindex": 15, "port": "GigabitEthernet0/0/10"},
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


def sha256_of(config: str) -> str:
    return hashlib.sha256(config.encode("utf-8")).hexdigest()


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


def _credentials(switch, keys):
    from netpulse.services import _probe_credentials

    return _probe_credentials(keys, switch)


def _userdata_of(switch, keys):
    from netpulse.mac_probe import _userdata

    return _userdata(_credentials(switch, keys))


def precheck_db(session: Session, target: dict) -> tuple[bool, str]:
    """库内前置：端口是 user / access / 空、**没有终端**、链路 up，且采集是新鲜的。

    **采集不新鲜就中止**：`mac_count` 是 13 小时前的旧值时，「口上没有终端」这句话
    没有任何依据——3-5 就是因为用了旧值才差点踢到真实终端。
    """
    switch = session.get(Switch, target["switch_id"])
    port = session.scalars(
        select(SwitchPort).where(
            SwitchPort.switch_id == target["switch_id"],
            SwitchPort.port_ifindex == target["ifindex"],
        )
    ).first()
    if switch is None or port is None:
        return False, "库里没有这台设备或这个端口"

    last = switch.last_collect_time
    if last is None:
        return False, "这台设备没有采集记录，先重跑一轮采集"
    if isinstance(last, str):
        last = datetime.fromisoformat(last)
    # **库里的时间戳是 UTC**（`last_collect_time` 存的是 UTC 墙钟）。
    # 当成本地时间比会把「10 分钟前的一轮」算成「10 小时前」，于是永远判不新鲜。
    if last.tzinfo is not None:
        last = last.astimezone(timezone.utc).replace(tzinfo=None)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if now - last > timedelta(minutes=COLLECT_FRESH_MIN):
        return False, (f"采集结果不新鲜：last_collect_time={last.isoformat()}，"
                       f"超过 {COLLECT_FRESH_MIN} 分钟，先重跑一轮采集")

    if (port.role or "") != "user":
        return False, f"端口角色是 {port.role!r}，不是 user"
    if port.link_type not in ("access", None):
        return False, f"link_type={port.link_type!r}，不是 access"
    if port.voice_vlan is not None:
        return False, f"voice_vlan={port.voice_vlan}，带话机 VLAN 的口不测"
    if (port.oper_status or "") != "up":
        return False, f"oper_status={port.oper_status!r}，不是 up"
    if int(port.mac_count or 0) != 0:
        return False, f"mac_count={port.mac_count}，口上有终端，不能踢"
    return True, (f"role=user link_type={port.link_type!r} oper=up mac_count=0 "
                  f"last_collect={last.isoformat()}")


def run_one(target: dict, session: Session, keys) -> dict:
    """在指定设备的一个空 access 口上跑一遍完整判据。返回结果 dict。"""
    global _evidence
    switch = session.get(Switch, target["switch_id"])
    port = target["port"]
    result = {"switch_id": target["switch_id"], "firmware": switch.firmware_version,
              "ip": switch.ip_address, "port": port, "ifindex": target["ifindex"],
              "steps": [], "ok": False}
    steps.clear()
    EVID.mkdir(exist_ok=True)
    _evidence = EVID / f"sd_{target['switch_id']}_{port.replace('/', '_')}.txt"
    if _evidence.exists():
        _evidence.unlink()

    ok, why = precheck_db(session, target)
    log("前置 库内口径", ok, why)
    if not ok:
        result["steps"] = list(steps)
        return result

    channel = None
    try:
        channel = connect(switch, keys)
        raw(f"# shutdown 白名单实测  {datetime.now().isoformat(timespec='seconds')}")
        raw(f"# {switch.ip_address}  firmware={switch.firmware_version}  "
            f"port={port} (ifIndex {target['ifindex']})")
        raw(f"# 序列：shutdown -> 读回(down) -> undo shutdown -> 读回(up) -> 哈希回基线\n")

        def sha() -> str:
            text = channel.conn.send_command("display current-configuration",
                                             read_timeout=READ_TIMEOUT)
            if "---- More ----" in text:
                raise RuntimeError("配置有分页残留，哈希不可信")
            return sha256_of(text)

        def restore(reason: str) -> None:
            """`undo shutdown` 并复核。**任何异常路径都要走这里。**"""
            log("回退", False, f"因「{reason}」中止，先 undo shutdown")
            raw("\n---- 回退：undo shutdown ----")
            try:
                out = channel.send_config(port, "undo shutdown")
                raw(str(out))
            except Exception as exc:  # noqa: BLE001
                log("回退失败", False, f"{type(exc).__name__}: {exc}")
            time.sleep(3)
            cfg = channel.read_port_config(port)
            raw(cfg)
            after = parse_port_config(cfg)
            log("回退结果", not after.admin_shutdown,
                f"admin_shutdown={after.admin_shutdown}")

        # ---- 前置：sysname 必须对上（§15.9.2 的教训：连错设备就白干）
        sn = channel.conn.send_command(
            "display current-configuration | include sysname", read_timeout=15)
        raw(f"# sysname: {sn.strip()}")
        if switch.name.strip() not in sn:
            log("前置 sysname", False, f"设备 sysname 与库里不符：{sn.strip()[:80]}")
            return result
        log("前置 sysname", True, switch.name.strip())

        # ---- 前置：端口不是 trunk、配置里没有 voice-vlan、当前不是已关闭
        cfg0 = channel.read_port_config(port)
        raw(cfg0)
        pc0 = parse_port_config(cfg0)
        log("前置 access 口", pc0.link_type in ("access", None),
            f"link_type={pc0.link_type} access_vlan={pc0.access_vlan} "
            f"admin_shutdown={pc0.admin_shutdown}")
        if pc0.link_type not in ("access", None):
            return result
        has_voice = any("voice-vlan" in line.strip().lower()
                        and not line.strip().lower().startswith("undo ")
                        for line in (cfg0 or "").splitlines())
        log("前置 无 voice-vlan", not has_voice, f"voice_vlan_present={has_voice}")
        if has_voice:
            return result
        if pc0.admin_shutdown:
            log("前置 端口未被关闭", False, "端口本来就是 down，先人工确认")
            return result

        state0 = snmp_if_state(_credentials(switch, keys), _userdata_of(switch, keys),
                                target["ifindex"])
        raw(f"# 前置 SNMP: {state0}")
        log("前置 ifOper=up", state0.get("if_oper") == 1, str(state0))
        if state0.get("if_oper") != 1:
            return result

        sha0 = sha()
        raw(f"# 基线 sha256={sha0}")

        # ---- S-1 下发
        raw("\n---- S-1 下发：shutdown ----")
        out1 = channel.send_config(port, "shutdown")
        raw(str(out1))
        fb1 = parse_cli_feedback(str(out1))
        log("S-1 回显无 Error", not fb1.errors, f"errors={fb1.errors or '无'}")
        if fb1.errors:
            restore("S-1 回显有 Error")
            return result

        # ---- S-2 读回配置
        cfg1 = channel.read_port_config(port)
        raw(cfg1)
        pc1 = parse_port_config(cfg1)
        log("S-2 配置里出现 shutdown 行", pc1.admin_shutdown,
            f"admin_shutdown={pc1.admin_shutdown}")
        if not pc1.admin_shutdown:
            restore("S-2 配置里没有 shutdown 行")
            return result

        # ---- S-3 SNMP 运行态
        state1 = snmp_if_state(_credentials(switch, keys), _userdata_of(switch, keys),
                                target["ifindex"])
        raw(f"# 关闭态 SNMP: {state1}")
        log("S-3 ifAdmin=down(2)", state1.get("if_admin") == 2,
            f"ifAdmin={state1.get('if_admin')}")
        log("S-3 ifOper=down(2)", state1.get("if_oper") == 2,
            f"ifOper={state1.get('if_oper')}")

        # ---- S-4 CLI PHY 列
        brief1 = channel.read_port_oper_line(port)
        raw(brief1)
        phy = [line.strip() for line in brief1.splitlines() if line.strip()]
        log("S-4 PHY 为 *down", bool(phy) and "down" in phy[-1],
            phy[-1] if phy else "(空)")

        sha1 = sha()
        log("S-5 哈希已变", sha1 != sha0, f"{sha1[:16]}（基线 {sha0[:16]}）")
        if sha1 == sha0:
            restore("S-5 哈希没变，命令可能没生效")
            return result

        # ---- S-6 恢复
        raw("\n---- S-6 恢复：undo shutdown ----")
        out2 = channel.send_config(port, "undo shutdown")
        raw(str(out2))
        fb2 = parse_cli_feedback(str(out2))
        log("S-6 回显无 Error", not fb2.errors, f"errors={fb2.errors or '无'}")
        if fb2.errors:
            restore("S-6 恢复回显有 Error")
            return result

        # ---- S-7 恢复验证
        time.sleep(3)
        cfg2 = channel.read_port_config(port)
        raw(cfg2)
        pc2 = parse_port_config(cfg2)
        log("S-7 配置里已无 shutdown 行", not pc2.admin_shutdown,
            f"admin_shutdown={pc2.admin_shutdown}")

        sha2 = sha()
        log("S-8 哈希回到基线", sha2 == sha0,
            f"{sha2[:16]}（基线 {sha0[:16]}）")

        state2 = snmp_if_state(_credentials(switch, keys), _userdata_of(switch, keys),
                                target["ifindex"])
        raw(f"# 恢复态 SNMP: {state2}")
        log("S-10 ifOper 回到 up", state2.get("if_oper") == 1, str(state2))
        log("S-10 ifAdmin 回到 up", state2.get("if_admin") == 1, str(state2))

        brief2 = channel.read_port_oper_line(port)
        raw(brief2)
        phy2 = [line.strip() for line in brief2.splitlines() if line.strip()]
        log("S-10 PHY 回到 up", bool(phy2) and "down" not in phy2[-1],
            phy2[-1] if phy2 else "(空)")

        result["ok"] = all(item["ok"] for item in steps)
        result["final_sha"] = sha2
        result["baseline_sha"] = sha0
    except Exception as exc:  # noqa: BLE001 - 一台失败不拖垮整批
        log("异常", False, f"{type(exc).__name__}: {exc}")
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if channel is not None:
            # ★ 兜底：端口绝不能留在 down 状态
            try:
                final = channel.read_port_config(port)
                if parse_port_config(final).admin_shutdown:
                    log("兜底", False, "端口仍处于关闭状态，强制 undo shutdown")
                    raw("\n---- 兜底：undo shutdown ----")
                    raw(str(channel.send_config(port, "undo shutdown")))
            except Exception as exc:  # noqa: BLE001
                log("兜底失败", False, f"{type(exc).__name__}: {exc}")
            close_channel(channel)
        result["steps"] = list(steps)
    return result


def main() -> int:
    wanted = [int(item) for item in sys.argv[1:]]
    keys = load_keys(load_master().decode("ascii"))
    results = []
    with Session(make_engine(load_password())) as session:
        for target in TARGETS:
            if wanted and target["switch_id"] not in wanted:
                continue
            print(f"\n===== {target['switch_id']} {target['port']}")
            result = run_one(target, session, keys)
            results.append(result)
            print(f"===== 结论：{'通过' if result['ok'] else '未通过'}")
    out = DIR / "results.json"
    # **显式 newline="\n"**：Windows 上 `write_text` 默认会把 `\n` 翻译成 `\r\n`，
    # 而仓库里存的一律是 LF（AGENTS.md 的写作规范）。
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(results, ensure_ascii=False, indent=2))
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
