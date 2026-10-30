"""A1：13 台「不可达」逐台只读复测（V7 §10.1 每轮门控 / §26 状态判定）。

## 目的

`task_runs` 1062（本地时间 2026-10-30 08:24:25 → 08:26:19）记 64 成功 / 13 不可达，
13 台的 `switch_status.last_error` 全是 `icmp_failed: exit=1`。而同一时刻手工 ping
其中几台都通。这份脚本把「当时的判定」与「此刻的事实」分层：

1. **ICMP**：连续 3 个包（每个 `-c 1 -W 1 -w 2`），记录每个包的 ok / rtt / error；
2. **SNMP**：GET `sysUpTime.0`（4 秒 × 重试 1 次，与门控写死的参数一致），
   外加一次 GET `sysDescr.0` 作旁证（同一套凭证、同一台设备，只换 OID）；
3. **控制组**：同一次运行里对 2 台在线设备跑完全相同的两条通道——
   这是反向用例。13 台全失败而控制组成功，才能说「是设备侧的事，不是探针坏了」。

`mac_probe._get_scalars` **吞掉全部异常只回空字典**（那是生产的正确形态：取不到就是
取不到），但归因需要错误类型，所以这里单独写了一份带错误回传的 GET。**
它不是第二份 walk/采集实现，只发单发 GET，且只在本诊断脚本里用。**

只读：不发 SET、不改设备配置、不 `save`、不写库。

用法（仓库根）：

    backend/.venv/bin/python -X utf8 test/2026-10-30-soak/diagnose_unreachable.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401  注册 dm 方言
from sqlalchemy import text
from sqlalchemy.orm import Session

from netpulse import icmp_probe
from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.models import Switch
from netpulse.services import _probe_credentials

SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
SYS_DESCR = "1.3.6.1.2.1.1.1.0"
GATE_TIMEOUT = 4.0      # 与 status_probe.GATE_SNMP_TIMEOUT 一致
GATE_RETRIES = 1        # 与 status_probe.GATE_SNMP_RETRIES 一致
PING_SAMPLES = 3
CONTROL_IDS = (3172, 111)   # 在线控制组：3172 是 §15.9 实验机，111 是 4#3F_ICN
OUT = Path(__file__).resolve().parent / "probe_result.json"


async def _get_with_error(credentials: dict, oid: str, *, timeout: float, retries: int):
    """单发 GET。返回 (value|None, error|None)。**不吞错误类型**。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, get_cmd,
    )
    from pysnmp.proto import rfc1905

    from netpulse.mac_probe import _userdata

    engine = SnmpEngine()
    try:
        target = await UdpTransportTarget.create(
            (credentials["ip_address"], 161), timeout=timeout, retries=retries)
        err_ind, err_status, _idx, varbinds = await asyncio.wait_for(
            get_cmd(engine, _userdata(credentials), target, ContextData(),
                    ObjectType(ObjectIdentity(oid))),
            timeout=timeout * (retries + 1) + max(1.0, timeout),
        )
        if err_ind:
            return None, f"err_indication: {err_ind.prettyPrint()}"
        if err_status:
            return None, f"err_status: {err_status.prettyPrint()}"
        if not varbinds:
            return None, "empty_varbinds"
        value = varbinds[0][1]
        if isinstance(value, (rfc1905.NoSuchObject, rfc1905.NoSuchInstance,
                              rfc1905.EndOfMibView)):
            return None, type(value).__name__
        return str(value), None
    except asyncio.TimeoutError:
        return None, f"TimeoutError(after {timeout * (retries + 1) + max(1.0, timeout):.1f}s)"
    except Exception as exc:  # noqa: BLE001  —— 诊断就是要拿到类型名
        return None, f"{type(exc).__name__}: {exc}"
    finally:
        engine.close_dispatcher()


def _probe_one(row: dict, keys, icmp: icmp_probe.Channel) -> dict:
    switch = row["switch"]
    creds = _probe_credentials(keys, switch)
    out: dict = {
        "switch_id": switch.id,
        "ip": switch.ip_address,
        "name": switch.name,
        "model": switch.model,
        "firmware": switch.firmware_version,
        "snmp_profile_id": switch.snmp_profile_id,
        "snmp_version": creds.get("snmp_version"),
        "has_community": bool(creds.get("community")),
        "v3_user": creds.get("v3_user"),
        "db_state": row["state"],
        "db_error": row["last_error"],
        "db_observed_at": str(row["observed_at"]),
        "last_collect_time": str(switch.last_collect_time),
    }
    pings = []
    for i in range(PING_SAMPLES):
        if i:
            time.sleep(1.0)
        r = icmp.ping(switch.ip_address)
        pings.append({"ok": r.ok, "rtt_ms": r.rtt_ms, "error": r.error})
    out["pings"] = pings
    out["icmp_any_ok"] = any(p["ok"] for p in pings)
    out["icmp_all_ok"] = all(p["ok"] for p in pings)

    started = time.monotonic()
    uptime, uptime_err = asyncio.run(
        _get_with_error(creds, SYS_UPTIME, timeout=GATE_TIMEOUT, retries=GATE_RETRIES))
    out["uptime_sec_elapsed"] = round(time.monotonic() - started, 3)
    out["uptime_raw"] = uptime
    out["uptime_error"] = uptime_err
    out["snmp_ok"] = uptime is not None

    started = time.monotonic()
    descr, descr_err = asyncio.run(
        _get_with_error(creds, SYS_DESCR, timeout=GATE_TIMEOUT, retries=GATE_RETRIES))
    out["descr_sec_elapsed"] = round(time.monotonic() - started, 3)
    out["descr"] = (descr or "")[:120]
    out["descr_error"] = descr_err

    if out["snmp_ok"]:
        out["quadrant"] = "SNMP+ICMP" if out["icmp_any_ok"] else "SNMP_only(ICMP被拒)"
    elif out["icmp_any_ok"]:
        out["quadrant"] = "ICMP_only(SNMP断)"
    else:
        out["quadrant"] = "both_fail"
    return out


def _load_rows(session: Session) -> list[dict]:
    rows = list(session.execute(text(
        "select ss.switch_id, ss.state, ss.observed_at, ss.last_error "
        "from switch_status ss where ss.state <> 'online' order by ss.switch_id")))
    out = []
    for r in rows:
        switch = session.get(Switch, r[0])
        if switch is None:
            continue
        out.append({"switch": switch, "state": r[1], "observed_at": r[2],
                    "last_error": r[3]})
    return out


def main() -> int:
    password = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    engine = make_engine(password)
    with Session(engine) as session:
        targets = _load_rows(session)
        controls = [s for s in (session.get(Switch, i) for i in CONTROL_IDS)
                    if s is not None]
    if not targets:
        print("当前没有非在线设备，A1 无条件可查。")
        return 2

    icmp = icmp_probe.channel([s.ip_address for s in controls] or
                              [s["switch"].ip_address for s in targets])
    print(f"ICMP 通道: enabled={icmp.enabled} reason={icmp.reason} checks={icmp.checks}")
    print(f"目标 {len(targets)} 台（switch_status 非 online）+ 控制组 {len(controls)} 台\n")

    jobs = [(row, keys, icmp) for row in targets] + [
        ({"switch": s, "state": "control", "observed_at": None, "last_error": None}, keys, icmp)
        for s in controls]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda a: _probe_one(*a), jobs))

    header = ("id", "ip", "db_state", "pings", "uptime", "snmp_s", "quadrant",
              "first_error")
    print(("{:>5} {:<15} {:<12} {:<11} {:<8} {:>6} {:<22} {}").format(*header))
    for r in results:
        pings = "/".join("1" if p["ok"] else "0" for p in r["pings"])
        uptime = r["uptime_raw"] if r["snmp_ok"] else "FAIL"
        first_err = r["uptime_error"] or ""
        print("{:>5} {:<15} {:<12} {:<11} {:<8} {:>6} {:<22} {}".format(
            r["switch_id"], r["ip"], r["db_state"], pings, str(uptime),
            r["uptime_sec_elapsed"], r["quadrant"], first_err[:70]))

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "icmp_channel": {"enabled": icmp.enabled, "reason": icmp.reason,
                         "checks": icmp.checks},
        "results": results,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细已写 {OUT}")

    restored = [r["switch_id"] for r in results
                if r["db_state"] == "unreachable" and r["snmp_ok"]]
    icmp_only = [r["switch_id"] for r in results
                 if r["db_state"] == "unreachable" and not r["snmp_ok"] and r["icmp_any_ok"]]
    dead = [r["switch_id"] for r in results
            if r["db_state"] == "unreachable" and not r["snmp_ok"] and not r["icmp_any_ok"]]
    print(f"SNMP 已恢复：{restored}")
    print(f"仅 ICMP 通（SNMP 断）：{icmp_only}")
    print(f"两通道都不通：{dead}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
