r"""真机闭环验证（采集驱动）：用一个**真实存在**的未授权 MAC 走完一整条阻断链。

## 这次与 `trial_block_chain.py` 的区别

上一次演练的「发现了一个未授权 MAC」是**合成事件**（演练口是空的，采集不产事件）。
这一次用的是**真机上真实存在、白名单里没有的 MAC**：

- 设备：111（`192.127.241.26` / V200R010C00SPC600）
- 端口：`GigabitEthernet0/0/9`（ifIndex 13，`role='user'`、`link_type='access'`、无 voice VLAN）
- MAC：`24:97:ed:1b:d3:29`（台账 `is_authorized=False`、**不在白名单**）

**所以这一次，`unauthorized` 事件是采集自己算出来的**，没有一行合成。

## 走的是产品的哪条路

```
采集轮（SNMP 采 FDB）→ 结算（MAC 未在白名单 → unauthorized）→ 判定（命中 port 级 shutdown 策略）
  → 投递 → 执行器（读设备原文 → 快照 → 下发 shutdown → 回显 + 读回）→ block_records
  → 解除接口（第一次给草稿）→ 照草稿下发 undo shutdown → 解除接口（第二次 released=true）
```

`ENFORCE_MODE=apply`，脚本负责**跑完这一整轮并把设备恢复**。

## 影响面

**阻断期间那台设备是真的断网的**（端口 down）。脚本的 `finally` 会强制
`undo shutdown` 并复核，**绝不把端口留在 down**。

## 用法

```powershell
$env:ENFORCE_MODE='apply'; .\scripts\netpulse.ps1 restart
cd backend
.\.venv\Scripts\python.exe ..\test\2026-10-21-shutdown-first\trial_collect_driven.py
```
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.cli_feedback import parse_port_config  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import (  # noqa: E402
    BlockRecord,
    DetectionEvent,
    DeviceLedger,
    PortConfigSnapshot,
    Switch,
    SwitchPort,
)

DIR = Path(__file__).resolve().parent
BASE_URL = "http://127.0.0.1:8080"
USER = "admin"
PASSWORD = "admin"

SWITCH_ID = 111
IFINDEX = 13
PORT = "GigabitEthernet0/0/9"
MAC = "24:97:ed:1b:d3:29"
POLICY_ID = 229            # 「真机闭环验证-111-13」，port 级 shutdown
IF_ADMIN = "1.3.6.1.2.1.2.2.1.7"
IF_OPER = "1.3.6.1.2.1.2.2.1.8"

steps: list[dict] = []


def log(step: str, ok: bool, detail: str) -> None:
    steps.append({"step": step, "ok": ok, "detail": detail,
                  "at": datetime.now().isoformat(timespec="seconds")})
    print(f"[{'OK  ' if ok else 'FAIL'}] {step}: {detail}", flush=True)


def api(path: str, *, token: str | None = None, body: dict | None = None,
        method: str = "GET") -> dict:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE_URL + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: "
                           f"{exc.read().decode('utf-8', 'replace')[:300]}") from exc
    if payload.get("code") not in (0, None):
        raise RuntimeError(f"{method} {path} -> {payload}")
    return payload.get("data") if "data" in payload else payload


def snmp_if_state(credentials, userdata, ifindex: int) -> dict:
    import asyncio

    from netpulse.snmp_walk import get_instance

    async def go():
        out = {}
        for label, base in (("if_admin", IF_ADMIN), ("if_oper", IF_OPER)):
            read = await get_instance(credentials, userdata, f"{base}.{ifindex}",
                                      timeout=15.0)
            value = read.get("value")
            try:
                out[label] = int(value) if value is not None else None
            except (TypeError, ValueError):
                out[label] = None
        return out

    return asyncio.run(go())


def sha256_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> int:
    token = api("/api/v1/session", body={"username": USER, "password": PASSWORD},
                method="POST")["token"]
    keys = load_keys(load_master().decode("ascii"))
    engine = make_engine(load_password())
    out: dict = {"switch_id": SWITCH_ID, "ifindex": IFINDEX, "port": PORT, "mac": MAC,
                 "steps": [], "ok": False}
    channel = None
    record_id = None

    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        out["firmware"] = switch.firmware_version

        # ---- 前置：端口口径 + 固件清单 + MAC 确实未授权
        port = session.scalars(select(SwitchPort).where(
            SwitchPort.switch_id == SWITCH_ID,
            SwitchPort.port_ifindex == IFINDEX)).first()
        ledger = session.scalars(select(DeviceLedger).where(
            DeviceLedger.mac_address == MAC)).all()
        from netpulse.checks import SHUTDOWN_TESTED_FIRMWARES

        ok = (port.role == "user" and port.link_type in ("access", None)
              and port.oper_status == "up" and port.voice_vlan is None
              and not port.suspect_cascade and not port.enforce_suppressed
              and switch.firmware_version in SHUTDOWN_TESTED_FIRMWARES
              and any(row.current_switch_id == SWITCH_ID
                      and row.current_port_ifindex == IFINDEX
                      and not row.is_authorized for row in ledger))
        log("前置 端口与 MAC 口径", ok,
            f"role={port.role} link_type={port.link_type} oper={port.oper_status} "
            f"voice_vlan={port.voice_vlan} cascade={port.suspect_cascade} "
            f"fw={switch.firmware_version} 台账行={len(ledger)}")
        if not ok:
            return 1

        channel = connect(switch, keys)
        cfg0 = channel.read_port_config(PORT)
        sha0 = sha256_of(cfg0)
        out["baseline_sha"] = sha0
        log("前置 读设备原文", bool(cfg0.strip()), f"sha256={sha0[:16]}")

        try:
            # ---- 1. 跑一轮采集（应用在 apply 模式）
            # ⚠ 时间下界取**本地此刻**（UTC），**不能拿启动响应当下界**：
            #   `POST /api/v1/collect/round` 的 data 里只有 `round_id` 与 `started`，
            #   `started_at` 在**状态**响应里——2026-10-21 第一版就是在这里写错的，
            #   拿空串当时间下界，事件查询恒为空，于是把「事件确实有」报成了 FAIL。
            t0 = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
            started = api("/api/v1/collect/round", token=token, method="POST", body={})
            out["round_id"] = started.get("round_id")
            out["events_since"] = t0.isoformat()
            log("1 触发采集轮", True, str(started.get("round_id")))
            deadline = time.time() + 600
            summary = None
            while time.time() < deadline:
                time.sleep(15)
                state = api("/api/v1/collect/round", token=token)
                if not state.get("running") and state.get("result"):
                    summary = state
                    break
            log("1b 采集轮结束", summary is not None,
                json.dumps((summary or {}).get("result", {}).get("counts", {}),
                           ensure_ascii=False))

            # ---- 2. 判定层：这一步必须是采集自己算出来的
            evs = session.scalars(
                select(DetectionEvent).where(
                    DetectionEvent.mac_address == MAC,
                    DetectionEvent.created_at >= t0)
                .order_by(DetectionEvent.id.desc())).all() if summary else []
            types = [ev.event_type for ev in evs]
            log("2 采集产出 unauthorized 事件", "unauthorized" in types, str(types))
            log("2b 判定为已投递", "enforce_sent" in types, str(types))

            # ---- 3. 设备侧：端口真的被关了
            cfg1 = channel.read_port_config(PORT)
            pc1 = parse_port_config(cfg1)
            log("3 设备上已 shutdown", pc1.admin_shutdown,
                f"配置里有 shutdown 行={pc1.admin_shutdown}")
            sha1 = sha256_of(cfg1)
            out["blocked_sha"] = sha1
            log("3b 哈希已变", sha1 != sha0, f"{sha1[:16]}（基线 {sha0[:16]}）")

            # ---- 4. 库内：快照 + 阻断记录
            record = session.scalars(
                select(BlockRecord).where(BlockRecord.switch_id == SWITCH_ID,
                                          BlockRecord.port_ifindex == IFINDEX)
                .order_by(BlockRecord.id.desc())).first()
            record_id = record.id if record is not None else None
            snap = session.scalars(
                select(PortConfigSnapshot).where(
                    PortConfigSnapshot.switch_id == SWITCH_ID,
                    PortConfigSnapshot.port_ifindex == IFINDEX)
                .order_by(PortConfigSnapshot.id.desc())).first()
            log("4 block_records 落库",
                record is not None and record.result == "success"
                and record.released is False,
                f"id={record_id} result={getattr(record, 'result', None)} "
                f"action={getattr(record, 'action_taken', None)} "
                f"released={getattr(record, 'released', None)}")
            log("4b port_config_snapshots 落库", snap is not None,
                f"id={getattr(snap, 'id', None)} link_type={getattr(snap, 'link_type', None)} "
                f"admin_status={getattr(snap, 'admin_status', None)}")
            out["block_record_id"] = record_id
            out["snapshot_id"] = getattr(snap, "id", None)

            # ---- 5. SNMP：管理状态 down
            from netpulse.mac_probe import _userdata
            from netpulse.services import _probe_credentials

            cred = _probe_credentials(keys, switch)
            state1 = snmp_if_state(cred, _userdata(cred), IFINDEX)
            log("5 SNMP ifAdmin=down(2)", state1.get("if_admin") == 2, str(state1))
            out["snmp_blocked"] = state1

            # ---- 6. 解除接口（第一次）：给草稿，不下发
            rel1 = api(f"/api/v1/block-records/{record_id}/release", token=token,
                       method="POST", body={})
            out["release_first"] = rel1
            log("6 解除接口（第一次）",
                rel1.get("mark_released") is False and rel1.get("sendable") is True,
                f"mark_released={rel1.get('mark_released')} "
                f"released={rel1.get('released')} sendable={rel1.get('sendable')} "
                f"reason={rel1.get('reason')} steps={rel1.get('steps')}")

            # ---- 7. 照草稿下发
            undo = None
            for step in rel1.get("steps") or []:
                for cmd in step.get("commands") or []:
                    if cmd.strip() == "undo shutdown":
                        undo = cmd
            log("7 草稿里有 undo shutdown", undo is not None, str(undo))
            if undo:
                echo = channel.send_config(PORT, undo)
                log("7b 草稿命令已下发", "Error:" not in str(echo),
                    str(echo).strip().splitlines()[-1][:120] if echo else "")

            # ---- 8. 解除接口（第二次）：配置一致 → released=true
            time.sleep(5)
            rel2 = api(f"/api/v1/block-records/{record_id}/release", token=token,
                       method="POST", body={})
            out["release_second"] = rel2
            log("8 解除接口（第二次）", rel2.get("released") is True,
                f"mark_released={rel2.get('mark_released')} "
                f"released={rel2.get('released')} reason={rel2.get('reason')}")

            # ---- 9. 设备侧复原
            time.sleep(5)
            cfg2 = channel.read_port_config(PORT)
            pc2 = parse_port_config(cfg2)
            sha2 = sha256_of(cfg2)
            out["final_sha"] = sha2
            log("9 端口已复原", not pc2.admin_shutdown,
                f"配置里有 shutdown 行={pc2.admin_shutdown}")
            log("9b 哈希回基线", sha2 == sha0,
                f"{sha2[:16]}（基线 {sha0[:16]}）")
            state2 = snmp_if_state(cred, _userdata(cred), IFINDEX)
            log("9c SNMP 回到 up", state2.get("if_admin") == 1
                and state2.get("if_oper") == 1, str(state2))
            out["snmp_restored"] = state2

        except Exception as exc:  # noqa: BLE001
            log("异常", False, f"{type(exc).__name__}: {exc}")
            out["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            # ★ 兜底：端口绝不能留在 down，策略必须停用
            try:
                if channel is not None:
                    final = channel.read_port_config(PORT)
                    if parse_port_config(final).admin_shutdown:
                        log("兜底", False, "端口仍处于关闭状态，强制 undo shutdown")
                        channel.send_config(PORT, "undo shutdown")
            except Exception as exc:  # noqa: BLE001
                log("兜底失败", False, f"{type(exc).__name__}: {exc}")
            if channel is not None:
                close_channel(channel)
            try:
                api(f"/api/v1/policies/{POLICY_ID}/disable", token=token,
                    method="POST", body={})
                log("10 策略已停用", True, f"id={POLICY_ID}")
            except Exception as exc:  # noqa: BLE001
                log("10 策略停用失败", False, f"{type(exc).__name__}: {exc}")

        out["steps"] = list(steps)
        out["ok"] = all(item["ok"] for item in steps)

    with (DIR / "trial_collect_results.json").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    bad = [s["step"] for s in steps if not s["ok"]]
    print(f"\n结论：{'全部通过' if not bad else '未过 ' + str(bad)}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
