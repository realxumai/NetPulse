"""`V200R024C00SPC500` 的 `shutdown` 真机实测（3172 / GigabitEthernet0/0/3）。

## 与 `test/2026-10-21-shutdown-whitelist/probe_shutdown.py` 的唯一区别

10-21 那版的硬前置是 **`mac_count=0`（口上没有终端）**，理由是「口上有终端就等于真的踢人」。
这一版**故意允许 `mac_count>0`**：试点台 03 口上挂着用户从 `241.26` 挪过来的测试机
（`24:97:ed:1b:d3:29`），而 D10/`apply` 要验的恰恰是「真的把挂着终端的口关掉」。
**除此之外判据一字不改**，且多记两项：关闭前后该口的 MAC 表条目。

## 判据（与 10-21 同款）

| 步 | 判据 |
|---|---|
| 前置 | sysname 与库里一致；端口是 access、无 `voice-vlan`、当前未关闭；`ifOper=1`；采集在 30 分钟内 |
| S-1 | 下发 `shutdown`，回显**无 `Error:`** |
| S-2 | 读回端口配置出现**独立一行 ` shutdown`** |
| S-3 | SNMP `ifAdminStatus=2`；`ifOperStatus=2`（链路断） |
| S-4 | CLI `display interface brief` 的 PHY 列是 `*down` |
| S-5 | running-config 哈希**已变** |
| S-6 | `undo shutdown`，回显无 `Error:` |
| S-7 | 读回配置里**没有** `shutdown` 行 |
| S-8 | 哈希**逐字节回基线** |
| S-10 | `ifAdmin/ifOper` 回到 1；PHY 回 up |

## 纪律

- **不下发 `save` / `write memory`**：命令原文里没有，`send_config()` 也不含。
- **`finally` 兜底**：任何异常路径都要重新读端口配置，仍是关的就强制 `undo shutdown`。
- 口令不落盘；命令与回显逐条写 `evidence/sd_3172_*.txt`。

## 用法

```powershell
cd backend
.\.venv\Scripts\python.exe ..\test\2026-10-27-progress-review\probe_shutdown_3172.py
```
"""

from __future__ import annotations

import hashlib
import json
import re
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
COLLECT_FRESH_MIN = 30

SWITCH_ID = 3172
IFINDEX = 9
PORT = "GigabitEthernet0/0/3"
#: 该口上的终端。**故意允许它存在**（见模块 docstring），但要逐轮核对它真的被踢掉。
EXPECT_MAC = "24:97:ed:1b:d3:29"

TARGET_HEX = EXPECT_MAC.replace(":", "").lower()
#: MAC 在 CLI 里常见的两种写法：`2497-ed1b-d329`（华为 4-4-4）与 `24:97:ed:1b:d3:29`。
_MAC_LIKE = re.compile(r"[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}"
                       r"|(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}")

steps: list[dict] = []
_evidence = None


def log(step: str, ok: bool, detail: str, *, soft: bool = False) -> None:
    """`soft=True` 的是**参考项**：只记录，不参与「是否通过」的合取。

    为什么需要：S-11（终端是否立刻回到 MAC 表）取决于对端会不会马上发包，
    不是固件能力；把它算进结论会让「固件可用」这个判断被无关因素带偏。
    """
    steps.append({"step": step, "ok": ok, "detail": detail, "soft": soft,
                  "at": datetime.now().isoformat(timespec="seconds")})
    mark = ("参考 " if soft else ("OK   " if ok else "FAIL "))
    print(f"[{mark}] {step}: {detail}", flush=True)


def raw(line: str = "") -> None:
    if _evidence is not None:
        with _evidence.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
    print(line, flush=True)


def snmp_if_state(credentials, userdata, ifindex: int) -> dict:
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


def precheck(session: Session) -> tuple[bool, str, Switch | None]:
    switch = session.get(Switch, SWITCH_ID)
    port = session.scalars(
        select(SwitchPort).where(SwitchPort.switch_id == SWITCH_ID,
                                 SwitchPort.port_ifindex == IFINDEX)
    ).first()
    if switch is None or port is None:
        return False, "库里没有这台设备或这个端口", switch

    last = switch.last_collect_time
    if last is None:
        return False, "没有采集记录，先跑一轮采集", switch
    if last.tzinfo is not None:
        last = last.astimezone(timezone.utc).replace(tzinfo=None)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if now - last > timedelta(minutes=COLLECT_FRESH_MIN):
        return False, (f"采集不新鲜：last_collect_time={last.isoformat()}，"
                       f"超过 {COLLECT_FRESH_MIN} 分钟"), switch

    if (port.role or "") != "user":
        return False, f"role={port.role!r}，不是 user", switch
    if port.link_type not in ("access", None):
        return False, f"link_type={port.link_type!r}，不是 access", switch
    if port.voice_vlan is not None:
        return False, f"voice_vlan={port.voice_vlan}，带话机 VLAN 的口不测", switch
    if (port.oper_status or "") != "up":
        return False, f"oper_status={port.oper_status!r}，不是 up", switch
    if (port.admin_status or "") != "up":
        return False, f"admin_status={port.admin_status!r}，本来就是关的", switch
    return True, (f"role=user link_type={port.link_type!r} oper=up "
                  f"mac_count={port.mac_count} last_collect={last.isoformat()}"), switch


def main() -> int:
    global _evidence
    EVID.mkdir(exist_ok=True)
    _evidence = EVID / f"sd_{SWITCH_ID}_{PORT.replace('/', '_')}.txt"
    if _evidence.exists():
        _evidence.unlink()

    keys = load_keys(load_master().decode("ascii"))
    result = {"switch_id": SWITCH_ID, "port": PORT, "ifindex": IFINDEX,
              "steps": [], "ok": False}

    with Session(make_engine(load_password())) as session:
        ok, why, switch = precheck(session)
        log("前置 库内口径", ok, why)
        if not ok or switch is None:
            result["steps"] = list(steps)
            return _finish(result)
        result["firmware"] = switch.firmware_version
        result["serial"] = switch.serial_number
        result["ip"] = switch.ip_address

    channel = None
    try:
        channel = connect(switch, keys)
        raw(f"# shutdown 实测  {datetime.now().isoformat(timespec='seconds')}")
        raw(f"# {switch.ip_address}  firmware={switch.firmware_version}  "
            f"serial={switch.serial_number}")
        raw(f"# {PORT} (ifIndex {IFINDEX})  目标终端 {EXPECT_MAC}")
        raw(f"# 序列：shutdown -> 读回(down) -> undo shutdown -> 读回(up) -> 哈希回基线")

        def sha() -> str:
            text = channel.conn.send_command("display current-configuration",
                                             read_timeout=READ_TIMEOUT)
            if "---- More ----" in text:
                raise RuntimeError("配置有分页残留，哈希不可信")
            return hashlib.sha256(text.encode("utf-8")).hexdigest()

        def macs() -> str:
            # **这台固件的语法是 `display mac-address <端口>`，没有 `interface` 关键字**
            # （2026-10-27 实测：`display mac-address interface X` 报
            #  `Error: Wrong parameter found at '^' position.`，`^` 指在 `interface`）。
            out = channel.conn.send_command(f"display mac-address {PORT}",
                                            read_timeout=20)
            raw(out)
            return out

        def has_target(text: str) -> bool:
            """MAC 在 CLI 里是 `2497-ed1b-d329`（4-4-4 连字符），库里是 `24:97:ed:1b:d3:29`。
            **先按 MAC 形态取出再只比较十六进制数字**，否则两种写法永远撞不上
            （第一版用 `24:97:ed:1b:d3:29 in text` 直接比对，S-9 因此是假阳性）。"""
            return any("".join(ch for ch in m if ch in "0123456789abcdef") == TARGET_HEX
                       for m in _MAC_LIKE.findall(text.lower()))

        def restore(reason: str) -> None:
            log("回退", False, f"因「{reason}」中止，先 undo shutdown")
            raw("\n---- 回退：undo shutdown ----")
            try:
                raw(str(channel.send_config(PORT, "undo shutdown")))
            except Exception as exc:  # noqa: BLE001
                log("回退失败", False, f"{type(exc).__name__}: {exc}")
            time.sleep(3)
            cfg = channel.read_port_config(PORT)
            raw(cfg)
            log("回退结果", not parse_port_config(cfg).admin_shutdown,
                f"admin_shutdown={parse_port_config(cfg).admin_shutdown}")

        # ---- 前置 sysname（换机后新增的一道：名字对不上就是连错设备）
        sn = channel.conn.send_command(
            "display current-configuration | include sysname", read_timeout=15)
        raw(f"# sysname: {sn.strip()}")
        log("前置 sysname 与库一致", switch.name.strip() in sn, switch.name.strip())
        if switch.name.strip() not in sn:
            return _finish(result)

        cfg0 = channel.read_port_config(PORT)
        raw(cfg0)
        pc0 = parse_port_config(cfg0)
        log("前置 access 口", pc0.link_type in ("access", None),
            f"link_type={pc0.link_type} access_vlan={pc0.access_vlan} "
            f"admin_shutdown={pc0.admin_shutdown}")
        if pc0.link_type not in ("access", None):
            return _finish(result)
        has_voice = any("voice-vlan" in line.strip().lower()
                        and not line.strip().lower().startswith("undo ")
                        for line in (cfg0 or "").splitlines())
        log("前置 无 voice-vlan", not has_voice, f"voice_vlan_present={has_voice}")
        if has_voice or pc0.admin_shutdown:
            return _finish(result)

        state0 = snmp_if_state(_cred(switch, keys), _udata(switch, keys), IFINDEX)
        raw(f"# 前置 SNMP: {state0}")
        log("前置 ifOper=up", state0.get("if_oper") == 1, str(state0))
        if state0.get("if_oper") != 1:
            return _finish(result)

        raw("\n# 关闭前 MAC 表：")
        macs0 = macs()
        log("前置 终端在 MAC 表里", has_target(macs0),
            f"{EXPECT_MAC} {'在' if has_target(macs0) else '不在'}")

        sha0 = sha()
        raw(f"# 基线 sha256={sha0}")

        # ---- S-1
        raw("\n---- S-1 下发：shutdown ----")
        out1 = str(channel.send_config(PORT, "shutdown"))
        raw(out1)
        fb1 = parse_cli_feedback(out1)
        log("S-1 回显无 Error", not fb1.errors, f"errors={fb1.errors or '无'}")
        if fb1.errors:
            restore("S-1 回显有 Error")
            return _finish(result)

        # ---- S-2
        cfg1 = channel.read_port_config(PORT)
        raw(cfg1)
        pc1 = parse_port_config(cfg1)
        log("S-2 配置里出现 shutdown 行", pc1.admin_shutdown,
            f"admin_shutdown={pc1.admin_shutdown}")
        if not pc1.admin_shutdown:
            restore("S-2 配置里没有 shutdown 行")
            return _finish(result)

        # ---- S-3
        state1 = snmp_if_state(_cred(switch, keys), _udata(switch, keys), IFINDEX)
        raw(f"# 关闭态 SNMP: {state1}")
        log("S-3 ifAdmin=down(2)", state1.get("if_admin") == 2,
            f"ifAdmin={state1.get('if_admin')}")
        log("S-3 ifOper=down(2)", state1.get("if_oper") == 2,
            f"ifOper={state1.get('if_oper')}")

        # ---- S-4
        brief1 = channel.read_port_oper_line(PORT)
        raw(brief1)
        phy = [line.strip() for line in brief1.splitlines() if line.strip()]
        log("S-4 PHY 为 *down", bool(phy) and "down" in phy[-1],
            phy[-1] if phy else "(空)")

        # ---- S-5
        sha1 = sha()
        log("S-5 哈希已变", sha1 != sha0, f"{sha1[:16]}（基线 {sha0[:16]}）")

        # ---- 关闭后 MAC 表（试点专属一项）
        raw("\n# 关闭后 MAC 表：")
        macs1 = macs()
        log("S-9 终端已从 MAC 表消失", not has_target(macs1),
            f"{EXPECT_MAC} {'仍在' if has_target(macs1) else '已消失'}")

        # ---- S-6
        raw("\n---- S-6 恢复：undo shutdown ----")
        out2 = str(channel.send_config(PORT, "undo shutdown"))
        raw(out2)
        fb2 = parse_cli_feedback(out2)
        log("S-6 回显无 Error", not fb2.errors, f"errors={fb2.errors or '无'}")

        # ---- S-7 / S-8
        time.sleep(3)
        cfg2 = channel.read_port_config(PORT)
        raw(cfg2)
        pc2 = parse_port_config(cfg2)
        log("S-7 配置里已无 shutdown 行", not pc2.admin_shutdown,
            f"admin_shutdown={pc2.admin_shutdown}")
        sha2 = sha()
        log("S-8 哈希回到基线", sha2 == sha0, f"{sha2[:16]}（基线 {sha0[:16]}）")

        # ---- S-10
        state2 = snmp_if_state(_cred(switch, keys), _udata(switch, keys), IFINDEX)
        raw(f"# 恢复态 SNMP: {state2}")
        log("S-10 ifOper 回到 up", state2.get("if_oper") == 1, str(state2))
        log("S-10 ifAdmin 回到 up", state2.get("if_admin") == 1, str(state2))
        brief2 = channel.read_port_oper_line(PORT)
        raw(brief2)
        phy2 = [line.strip() for line in brief2.splitlines() if line.strip()]
        log("S-10 PHY 回到 up", bool(phy2) and "down" not in phy2[-1],
            phy2[-1] if phy2 else "(空)")

        raw("\n# 恢复后 MAC 表（终端会重新学习；立刻查多半是空的，属正常）：")
        back = False
        for _ in range(4):
            time.sleep(5)
            macs2 = macs()
            if has_target(macs2):
                back = True
                break
        log("S-11 终端已重新在 MAC 表里", back,
            f"{EXPECT_MAC} {'已回到' if back else '20 秒内未回来（对端没发包，不影响固件结论）'}",
            soft=True)

        result["baseline_sha"] = sha0
        result["final_sha"] = sha2
        result["ok"] = all(item["ok"] for item in steps if not item["soft"])
    except Exception as exc:  # noqa: BLE001
        log("异常", False, f"{type(exc).__name__}: {exc}")
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if channel is not None:
            try:
                final = channel.read_port_config(PORT)
                if parse_port_config(final).admin_shutdown:
                    log("兜底", False, "端口仍处于关闭状态，强制 undo shutdown")
                    raw("\n---- 兜底：undo shutdown ----")
                    raw(str(channel.send_config(PORT, "undo shutdown")))
            except Exception as exc:  # noqa: BLE001
                log("兜底失败", False, f"{type(exc).__name__}: {exc}")
            close_channel(channel)
    return _finish(result)


def _cred(switch, keys):
    from netpulse.services import _probe_credentials

    return _probe_credentials(keys, switch)


def _udata(switch, keys):
    from netpulse.mac_probe import _userdata

    return _userdata(_cred(switch, keys))


def _finish(result: dict) -> int:
    result["steps"] = list(steps)
    out = DIR / "shutdown_test_3172.json"
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(result, ensure_ascii=False, indent=2))
    bad = [s["step"] for s in steps if not s["ok"] and not s["soft"]]
    soft_bad = [s["step"] for s in steps if not s["ok"] and s["soft"]]
    print(f"\n===== 结论：{'通过' if result['ok'] else '未通过'}；"
          f"明细写入 {out.name}；未过项 {bad or '无'}；参考项未达 {soft_bad or '无'}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
