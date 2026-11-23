"""隔离 VLAN 最小验证：`.26` / `GigabitEthernet0/0/9` / VLAN 3500。

## 目的

验证「把 access 口的 PVID 挪进一个本机隔离 VLAN」是否满足阶段 2 的前提：

1. **链路保持 up**（与 `shutdown` 的核心区别）；
2. **FDB 仍能看到终端 MAC**（判定链路不断）；
3. 该 VLAN 没有三层网关、不被 trunk 承载（本机隔离）；
4. 端口拔插仍产生 IFNET `linkUp/linkDown` trap；
5. 配置可逐字节回退（全程不 `save`）。

## 安全纪律（照 `test/2026-10-21-shutdown-whitelist/probe_shutdown.py`）

- **不 `save` / 不 `write memory`**：没保存的配置重启即失效，这是最后一道兜底。
- **任何一步判据失败，立刻回退**：端口回 VLAN 321、删除 VLAN 3500、哈希回基线。
- **`finally` 里不再自动删除**：`restore` 是显式步骤，避免误删别人同期建的 VLAN；
  `prepare` 自己的异常路径会调 `_rollback`。
- **只碰这一台（`switches.id=111`）这一个口**；连上先比 sysname，不符立即断开。
- **不创建 SVI、不改任何 trunk**；目标 VLAN 必须只在本机、且不在任何 trunk/hybrid 放行集合里。

## 用法

```bash
cd backend
.venv/bin/python ../test/2026-11-19-isolate-vlan-26/probe_isolate.py prepare
# 此时端口在 VLAN 3500；由人物理拔插 GE0/0/9，然后：
.venv/bin/python ../test/2026-11-19-isolate-vlan-26/probe_isolate.py verify --wait 180
.venv/bin/python ../test/2026-11-19-isolate-vlan-26/probe_isolate.py restore
# 只读查看：
.venv/bin/python ../test/2026-11-19-isolate-vlan-26/probe_isolate.py status
```
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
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
from netpulse.models import Switch, TrapEvent  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.snmp_source import MacSource  # noqa: E402
from netpulse.snmp_walk import get_instance  # noqa: E402

DIR = Path(__file__).resolve().parent
EVID = DIR / "evidence"
STATE = DIR / "state.json"

SWITCH_ID = 111
PORT = "GigabitEthernet0/0/9"
IFINDEX = 13
QUARANTINE = 3500
ORIGINAL = 321
READ_TIMEOUT = 40
IF_ADMIN = "1.3.6.1.2.1.2.2.1.7"
IF_OPER = "1.3.6.1.2.1.2.2.1.8"
SOURCE_IP = "192.127.241.26"

_log_path: Path | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def log(step: str, ok: bool, detail: str) -> None:
    mark = "OK  " if ok else "FAIL"
    line = f"[{mark}] {step}: {detail}  @{_now().isoformat(timespec='seconds')}"
    print(line, flush=True)
    if _log_path is not None:
        with _log_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")


def raw(text: str) -> None:
    if _log_path is not None and text:
        with _log_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(text.rstrip("\n") + "\n")


def _begin_log(name: str) -> None:
    global _log_path
    EVID.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    _log_path = EVID / f"{name}-{stamp}.log"
    _log_path.write_text("", encoding="utf-8", newline="\n")


def sha256_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_state() -> dict | None:
    if STATE.is_file():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return None


def _save_state(data: dict) -> None:
    STATE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                     encoding="utf-8", newline="\n")


# ---------------------------------------------------------------- VLAN 解析
def _expand(expr: str) -> set[int]:
    """`93 177 179 189 to 193` -> {93,177,179,189,...,193}。"""
    out: set[int] = set()
    tokens = expr.replace(",", " ").split()
    i = 0
    while i < len(tokens):
        token = tokens[i]
        try:
            out.add(int(token))
            i += 1
            continue
        except ValueError:
            pass
        if token.lower() == "to" and i > 0 and i + 1 < len(tokens):
            try:
                lo = int(tokens[i - 1])
                hi = int(tokens[i + 1])
                if 0 <= lo <= hi <= 4094:
                    out.update(range(lo, hi + 1))
            except ValueError:
                pass
            i += 2
            continue
        i += 1
    return out


def _vlan_batch(cfg: str) -> set[int]:
    found: set[int] = set()
    for line in cfg.splitlines():
        s = line.strip()
        if s.startswith("vlan batch "):
            found |= _expand(s[len("vlan batch "):])
        elif s.startswith("vlan ") and s[5:6].isdigit():
            found |= _expand(s[len("vlan "):])
    return found


def _blocks(cfg: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    cur: str | None = None
    for line in cfg.splitlines():
        s = line.strip()
        if s.startswith("interface "):
            cur = s.split(None, 1)[1]
            out.setdefault(cur, [])
        elif cur is not None and s and not s.startswith("#") and s != "return":
            out[cur].append(s)
    return out


def _carried(blocks: dict[str, list[str]]) -> set[int]:
    """trunk / hybrid 的放行集合。`all` 用 -1 表示。"""
    carried: set[int] = set()
    for name, lines in blocks.items():
        is_trunk = any(ln.startswith("port link-type trunk") for ln in lines)
        is_hybrid = any(ln.startswith("port link-type hybrid") for ln in lines)
        if not (is_trunk or is_hybrid):
            continue
        for ln in lines:
            low = ln.lower()
            if low.startswith("undo "):
                continue
            if "allow-pass vlan" in low:
                expr = ln.split("allow-pass vlan", 1)[1]
            elif "port hybrid" in low and "vlan" in low:
                expr = ln.split("vlan", 1)[1]
                expr = expr.replace("tagged", " ").replace("untagged", " ")
            else:
                continue
            if "all" in expr.split():
                carried.add(-1)
            carried |= _expand(expr)
    return carried


def _port_users_of(cfg: str, vlan: int) -> list[str]:
    """配置里还有哪些口在用这个 VLAN（access / trunk / hybrid 都算）。"""
    users: list[str] = []
    for name, lines in _blocks(cfg).items():
        if name.lower().startswith("vlanif"):
            continue
        for ln in lines:
            low = ln.lower()
            if low.startswith("undo "):
                continue
            if "port default vlan" in low and _expand(ln.split("port default vlan", 1)[1]) == {vlan}:
                users.append(name)
            elif "allow-pass vlan" in low:
                expr = ln.split("allow-pass vlan", 1)[1]
                if "all" in expr.split() or vlan in _expand(expr):
                    users.append(name)
            elif "port hybrid" in low and "vlan" in low:
                expr = ln.split("vlan", 1)[1].replace("tagged", " ").replace("untagged", " ")
                if "all" in expr.split() or vlan in _expand(expr):
                    users.append(name)
    return sorted(set(users))


def _has_voice(cfg_port: str) -> bool:
    for ln in (cfg_port or "").splitlines():
        s = ln.strip().lower()
        if "voice-vlan" in s and not s.startswith("undo "):
            return True
    return False


# ---------------------------------------------------------------- 设备读数
def _credentials(switch, keys):
    return _probe_credentials(keys, switch)


def _userdata(switch, keys):
    from netpulse.mac_probe import _userdata as userdata_of
    return userdata_of(_credentials(switch, keys))


def snmp_if_state(switch, keys, ifindex: int) -> dict:
    creds = _credentials(switch, keys)
    ud = _userdata(switch, keys)

    async def go():
        out = {}
        for label, base in (("if_admin", IF_ADMIN), ("if_oper", IF_OPER)):
            read = await get_instance(creds, ud, f"{base}.{ifindex}", timeout=15.0)
            if read["state"] != "value":
                out[label] = None
            else:
                try:
                    out[label] = int(read["value"])
                except (TypeError, ValueError):
                    out[label] = None
        return out

    return asyncio.run(go())


def fdb_rows(switch, keys) -> list[dict]:
    creds = _credentials(switch, keys)
    return MacSource().walk(SWITCH_ID, credentials=creds,
                            mac_source=switch.mac_source).rows


def _port_rows(rows: list[dict], ifindex: int = IFINDEX) -> list[dict]:
    return [r for r in rows if r["port_ifindex"] == ifindex]


def _sha(channel) -> str:
    text = channel.conn.send_command("display current-configuration",
                                     read_timeout=READ_TIMEOUT)
    if "---- More ----" in text:
        raise RuntimeError("配置有分页残留，哈希不可信")
    return sha256_of(text)


def _full_cfg(channel) -> str:
    text = channel.conn.send_command("display current-configuration",
                                     read_timeout=READ_TIMEOUT)
    if "---- More ----" in text:
        raise RuntimeError("配置有分页残留，哈希不可信")
    return text


def _sysname_ok(channel, switch) -> bool:
    sn = channel.conn.send_command(
        "display current-configuration | include sysname", read_timeout=15)
    raw(f"# sysname: {sn.strip()}")
    return switch.name.strip() in sn


def _vlan_exists(channel, vlan: int) -> bool:
    return vlan in _vlan_batch(_full_cfg(channel))


def _undo_vlan(channel, vlan: int) -> tuple[bool, str]:
    out = channel.send_config_line(f"undo vlan {vlan}")
    raw(out)
    if "Unrecognized" in out or "Error" in out:
        out2 = channel.send_config_line(f"undo vlan batch {vlan}")
        raw(out2)
        out = out + "\n" + out2
    ok = not ("Unrecognized" in out or "Error" in out)
    return ok, out


# ---------------------------------------------------------------- status
def cmd_status() -> int:
    _begin_log("status")
    keys = load_keys(load_master().decode("ascii"))
    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None:
            log("设备", False, f"库里没有 id={SWITCH_ID}")
            return 1
        st = snmp_if_state(switch, keys, IFINDEX)
        log("SNMP", st.get("if_admin") == 1 and st.get("if_oper") == 1, str(st))
        rows = _port_rows(fdb_rows(switch, keys))
        log("FDB", bool(rows), str(rows))
        channel = None
        try:
            channel = connect(switch, keys)
            if not _sysname_ok(channel, switch):
                log("sysname", False, "与本机不符，停止")
                return 1
            cfg = channel.read_port_config(PORT)
            raw(cfg)
            pc = parse_port_config(cfg)
            log("端口", True, f"link_type={pc.link_type} access_vlan={pc.access_vlan} "
                              f"shutdown={pc.admin_shutdown}")
            log("VLAN 3500 不存在", not _vlan_exists(channel, QUARANTINE), "")
        finally:
            if channel is not None:
                close_channel(channel)
    return 0


# ---------------------------------------------------------------- prepare
def cmd_prepare() -> int:
    _begin_log("prepare")
    keys = load_keys(load_master().decode("ascii"))
    state = _load_state()
    if state and state.get("phase") == "quarantine":
        log("前置", False, "state 显示已处于隔离阶段；先 restore，避免重复改配置")
        return 1

    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None:
            log("设备", False, f"库里没有 id={SWITCH_ID}")
            return 1

        channel = None
        created_vlan = False
        moved = False
        try:
            channel = connect(switch, keys)
            if not _sysname_ok(channel, switch):
                log("前置 sysname", False, "设备 sysname 与库里不符，停止")
                return 1
            log("前置 sysname", True, switch.name.strip())

            # **不把完整 running-config 写进 evidence**：里面有管理 IP 与 SNMP 配置，
            # 只留哈希；需要逐行比对时现场再读。
            cfg0 = _full_cfg(channel)
            sha0 = sha256_of(cfg0)
            raw(f"# 基线 sha256={sha0}")
            log("基线哈希", True, sha0[:16])

            # 端口前置
            port_cfg = channel.read_port_config(PORT)
            raw(port_cfg)
            pc = parse_port_config(port_cfg)
            ok_port = (pc.link_type in ("access", None)
                       and not pc.admin_shutdown
                       and not _has_voice(port_cfg))
            log("前置 access/未关闭/无 voice-vlan", ok_port,
                f"link_type={pc.link_type} access_vlan={pc.access_vlan} "
                f"shutdown={pc.admin_shutdown} voice={_has_voice(port_cfg)}")
            if not ok_port:
                return 1
            if pc.access_vlan is not None and pc.access_vlan != ORIGINAL:
                log("前置 原 VLAN", False,
                    f"access_vlan={pc.access_vlan}，预期 {ORIGINAL}；先人工确认")
                return 1

            # 隔离 VLAN 前置：不存在、无 SVI、未被任何 trunk/hybrid 承载、
            # 没有被别的口使用（我们也只新建）。
            exist = QUARANTINE in _vlan_batch(cfg0)
            log("前置 VLAN 3500 不存在", not exist, f"exists={exist}")
            if exist:
                return 1
            blocks = _blocks(cfg0)
            has_svi = any(name.lower() == f"vlanif{QUARANTINE}" for name in blocks)
            log("前置 无 Vlanif3500", not has_svi, f"has_svi={has_svi}")
            if has_svi:
                return 1
            carried = _carried(blocks)
            leak = (-1 in carried) or (QUARANTINE in carried)
            log("前置 不被 trunk/hybrid 承载", not leak,
                f"carried_all={-1 in carried} carried_3500={QUARANTINE in carried}")
            if leak:
                return 1
            users = _port_users_of(cfg0, QUARANTINE)
            log("前置 无其他口在用 3500", not users, f"users={users}")
            if users:
                return 1

            # 运行态前置
            st0 = snmp_if_state(switch, keys, IFINDEX)
            raw(f"# 基线 SNMP: {st0}")
            log("前置链路 up", st0.get("if_admin") == 1 and st0.get("if_oper") == 1,
                str(st0))
            if not (st0.get("if_admin") == 1 and st0.get("if_oper") == 1):
                return 1

            rows0 = _port_rows(fdb_rows(switch, keys))
            raw(f"# 基线 FDB: {rows0}")
            log("前置 FDB 有终端", bool(rows0), str(rows0))
            if not rows0:
                return 1
            macs0 = sorted({r["mac"] for r in rows0})

            # ---- 建 VLAN
            out = channel.send_config_line(f"vlan batch {QUARANTINE}")
            raw("\n---- 建 VLAN ----\n" + out)
            fb = parse_cli_feedback(out)
            log("建 VLAN 回显无 Error", not fb.errors, f"errors={fb.errors or '无'}")
            if fb.errors:
                raise RuntimeError("建 VLAN 有 Error")
            created_vlan = True
            log("建 VLAN 后存在", _vlan_exists(channel, QUARANTINE), "")

            # ---- 移端口
            out = channel.send_config(PORT, f"port default vlan {QUARANTINE}")
            raw("\n---- 移端口 ----\n" + out)
            fb = parse_cli_feedback(out)
            log("移端口 回显无 Error", not fb.errors, f"errors={fb.errors or '无'}")
            if fb.errors:
                raise RuntimeError("移端口有 Error")
            moved = True
            time.sleep(4)

            port_after = channel.read_port_config(PORT)
            raw(port_after)
            pc_after = parse_port_config(port_after)
            log("读回 access_vlan=3500", pc_after.access_vlan == QUARANTINE,
                f"access_vlan={pc_after.access_vlan} shutdown={pc_after.admin_shutdown}")
            if pc_after.access_vlan != QUARANTINE:
                raise RuntimeError("读回不是 3500")

            st1 = snmp_if_state(switch, keys, IFINDEX)
            raw(f"# 隔离态 SNMP: {st1}")
            log("隔离后链路仍 up", st1.get("if_admin") == 1 and st1.get("if_oper") == 1,
                str(st1))
            if not (st1.get("if_admin") == 1 and st1.get("if_oper") == 1):
                raise RuntimeError("隔离后链路不是 up")

            cfg1 = _full_cfg(channel)
            sha1 = sha256_of(cfg1)
            log("哈希已变（命令生效）", sha1 != sha0, f"{sha1[:16]}（基线 {sha0[:16]}）")
            if sha1 == sha0:
                raise RuntimeError("哈希没变，命令可能没生效")

            # VLAN 详情留档。**「是否被 trunk 承载」以配置块的 allow-pass 为准**
            # （上面已经查过）；`display vlan` 的 TG 列在这批固件上会把
            # 「没配过 VLAN 的默认口」也列进来，不能单独当判据（V7 §5.5 实测）。
            vlan_text = channel.read_vlan(QUARANTINE)
            raw("\n---- display vlan 3500 ----\n" + (vlan_text or "(空)"))
            log("VLAN 3500 已建", bool(vlan_text and "3500" in vlan_text),
                (vlan_text.splitlines()[0] if vlan_text else "(空)"))

            _save_state({
                "switch_id": SWITCH_ID, "port": PORT, "ifindex": IFINDEX,
                "quarantine_vlan": QUARANTINE, "original_vlan": ORIGINAL,
                "baseline_sha": sha0, "macs": macs0,
                "start_utc": _now().isoformat(timespec="seconds"),
                "phase": "quarantine",
            })
            log("准备完成", True,
                "端口已在 VLAN 3500；请物理拔插 GE0/0/9（间隔 >10 秒），然后跑 verify")
            return 0
        except Exception as exc:  # noqa: BLE001
            log("异常", False, f"{type(exc).__name__}: {exc}")
            if channel is not None:
                _rollback(channel, keys, switch, created=created_vlan, moved=moved,
                          sha0=sha0 if "sha0" in locals() else None)
            return 1
        finally:
            if channel is not None:
                close_channel(channel)


def _rollback(channel, keys, switch, *, created: bool, moved: bool,
              sha0: str | None) -> None:
    """异常路径：端口回原 VLAN、删除本次新建的 VLAN、核对哈希。"""
    raw("\n==== 回退开始 ====")
    try:
        if moved:
            out = channel.send_config(PORT, f"port default vlan {ORIGINAL}")
            raw(out)
            log("回退 端口", not parse_cli_feedback(out).errors, str(out).strip()[:200])
        if created:
            exists = _vlan_exists(channel, QUARANTINE)
            users = _port_users_of(_full_cfg(channel), QUARANTINE)
            if exists and not users:
                ok, out = _undo_vlan(channel, QUARANTINE)
                log("回退 删除 VLAN 3500", ok, str(out).strip()[:200])
            elif exists:
                log("回退 删除 VLAN 3500", False,
                    f"仍有端口在用：{users}；不强行删，留给人工处理")
        if sha0:
            sha1 = _sha(channel)
            log("回退 哈希回基线", sha1 == sha0, f"{sha1[:16]}（基线 {sha0[:16]}）")
            state = _load_state()
            if state:
                state["phase"] = "restored"
                state["restored_at"] = _now().isoformat(timespec="seconds")
                _save_state(state)
    except Exception as exc:  # noqa: BLE001
        log("回退失败", False, f"{type(exc).__name__}: {exc}")
    finally:
        raw("==== 回退结束 ====\n")


# ---------------------------------------------------------------- verify
def cmd_verify(wait: int) -> int:
    _begin_log("verify")
    keys = load_keys(load_master().decode("ascii"))
    state = _load_state()
    if not state or state.get("phase") != "quarantine":
        log("前置 state", False, "没有处于 quarantine 的状态文件；先 prepare")
        return 1
    since = datetime.fromisoformat(state["start_utc"])
    macs = set(state.get("macs") or [])

    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None:
            log("设备", False, f"库里没有 id={SWITCH_ID}")
            return 1

        # 端口仍在 3500、链路 up（SSH 只读，不改）
        channel = None
        try:
            channel = connect(switch, keys)
            pc = parse_port_config(channel.read_port_config(PORT))
            log("端口仍在隔离 VLAN", pc.access_vlan == QUARANTINE,
                f"access_vlan={pc.access_vlan} shutdown={pc.admin_shutdown}")
        finally:
            if channel is not None:
                close_channel(channel)

        deadline = time.time() + max(10, wait)
        seen_down = False
        seen_up = False
        fdb_ok = False
        last_rows: list[dict] = []
        while True:
            events = list(session.scalars(
                select(TrapEvent).where(
                    TrapEvent.source_ip == SOURCE_IP,
                    TrapEvent.port_ifindex == IFINDEX,
                    TrapEvent.received_at >= since,
                ).order_by(TrapEvent.id)
            ))
            for ev in events:
                if ev.event_type == "link_down" and ev.outcome == "accepted":
                    seen_down = True
                if ev.event_type == "link_up" and ev.outcome == "accepted":
                    seen_up = True
            last_rows = _port_rows(fdb_rows(switch, keys))
            fdb_ok = any(r.get("vlan") == QUARANTINE and r["mac"] in macs
                         for r in last_rows)
            print(f"[..] traps={[(e.id, e.event_type, e.outcome) for e in events]} "
                  f"fdb={last_rows} ok={seen_down, seen_up, fdb_ok}", flush=True)
            if seen_down and seen_up and fdb_ok:
                break
            if time.time() >= deadline:
                break
            time.sleep(8)

        events = list(session.scalars(
            select(TrapEvent).where(
                TrapEvent.source_ip == SOURCE_IP,
                TrapEvent.port_ifindex == IFINDEX,
                TrapEvent.received_at >= since,
            ).order_by(TrapEvent.id)
        ))
        raw("# 隔离期间 trap_events\n" + "\n".join(
            f"id={e.id} {e.received_at} {e.event_type} admin={e.admin_status} "
            f"oper={e.oper_status} outcome={e.outcome}" for e in events))
        raw(f"# 隔离期间 FDB: {last_rows}")
        log("trap link_down accepted", seen_down, "")
        log("trap link_up accepted", seen_up, "")
        log("FDB 在 VLAN 3500 看到原 MAC", fdb_ok, str(last_rows))
        ok = seen_down and seen_up and fdb_ok
        log("结论", ok,
            "隔离后链路事件与 FDB 可见性均成立" if ok else
            "未全部成立；端口仍在隔离 VLAN，排查后可重拔插或直接 restore")
        state["phase"] = "quarantine"
        state["verify"] = {"traps": [(e.id, e.event_type, e.outcome) for e in events],
                           "fdb": last_rows, "ok": ok}
        _save_state(state)
        return 0 if ok else 1


# ---------------------------------------------------------------- restore
def cmd_restore() -> int:
    _begin_log("restore")
    keys = load_keys(load_master().decode("ascii"))
    state = _load_state()
    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None:
            log("设备", False, f"库里没有 id={SWITCH_ID}")
            return 1
        channel = None
        try:
            channel = connect(switch, keys)
            if not _sysname_ok(channel, switch):
                log("前置 sysname", False, "与本机不符，停止")
                return 1

            pc = parse_port_config(channel.read_port_config(PORT))
            if pc.access_vlan != ORIGINAL:
                out = channel.send_config(PORT, f"port default vlan {ORIGINAL}")
                raw("\n---- 恢复端口 ----\n" + out)
                log("恢复端口回显无 Error", not parse_cli_feedback(out).errors,
                    str(out).strip()[:200])
                time.sleep(3)
                pc2 = parse_port_config(channel.read_port_config(PORT))
                log("读回原 VLAN", pc2.access_vlan == ORIGINAL,
                    f"access_vlan={pc2.access_vlan}")
            else:
                log("端口本来就在原 VLAN", True, f"access_vlan={pc.access_vlan}")

            allow_undo_vlan = bool(state and state.get("quarantine_vlan") == QUARANTINE)
            if _vlan_exists(channel, QUARANTINE):
                if not allow_undo_vlan:
                    log("删除 VLAN 3500", False,
                        "没有本实验的 state，不删除；只恢复端口")
                else:
                    users = _port_users_of(_full_cfg(channel), QUARANTINE)
                    log("删除前确认无端口在用 3500", not users, f"users={users}")
                    if users:
                        log("删除 VLAN 3500", False, "仍有端口在用，不强行删")
                    else:
                        ok, out = _undo_vlan(channel, QUARANTINE)
                        raw("\n---- 删除 VLAN ----\n" + out)
                        log("删除 VLAN 3500", ok, str(out).strip()[:200])
            else:
                log("VLAN 3500 已不存在", True, "")

            time.sleep(3)
            cfg = _full_cfg(channel)
            sha = sha256_of(cfg)
            baseline = (state or {}).get("baseline_sha")
            if baseline:
                log("running-config 哈希回基线", sha == baseline,
                    f"{sha[:16]}（基线 {baseline[:16]}）")
            st = snmp_if_state(switch, keys, IFINDEX)
            raw(f"# 恢复态 SNMP: {st}")
            log("恢复后链路 up", st.get("if_admin") == 1 and st.get("if_oper") == 1,
                str(st))

            if state:
                state["phase"] = "restored"
                state["restored_at"] = _now().isoformat(timespec="seconds")
                _save_state(state)
            log("完成", True, "端口已回 VLAN 321，VLAN 3500 已删除（未 save）")
            return 0
        finally:
            if channel is not None:
                close_channel(channel)


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("prepare")
    p_verify = sub.add_parser("verify")
    p_verify.add_argument("--wait", type=int, default=180)
    sub.add_parser("restore")
    args = parser.parse_args()

    if args.cmd == "status":
        return cmd_status()
    if args.cmd == "prepare":
        return cmd_prepare()
    if args.cmd == "verify":
        return cmd_verify(args.wait)
    if args.cmd == "restore":
        return cmd_restore()
    return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
