"""P0-3：CLI 回退的**产品路径**在真机走通一次（V7 §15.1 / §4.3）。

跑法（在 backend 下）：
    cd backend && .venv/bin/python \
        ../test/2026-10-28-p0-plan/cli_fallback_probe.py

两段：

**A. 同刻对账（只读）** —— 同一次运行里先读 CLI 原文、紧接着走 SNMP，
两次相隔只有几秒（MAC 老化是 300 秒，不构成差异借口）：
  ① `read_mac_text` → `parse_cli_mac`：四列齐全、`Total items displayed` 与解析条数一致；
  ② `MacSource.walk`（产品取数，`snmp_l2mam`）；
  ③ 按 MAC 集合比对，一致率 ≥ 99%；共有的 MAC 再看端口是否一致（短名/全名互认）。

**B. 产品路径单台一轮** —— `mac_source='cli'` **只在内存里注入**（`switches` 行不改）：
  `collect_targets` 返回一台脱离 session 的副本 → `cli_text_for` 走产品自己的
  `read_cli_mac_text`（真 SSH，固件门槛在内）→ `cli_fallback` → 结算 → 落库。
  判据：`terminals[2825]=='success'`、`cli_fallback` 恰好被调用一次、
  入库的 sightings 条数与解析结果一致、`last_collect_time` 推进、
  `task_runs` 记 `ok`、库里 `mac_source` 仍是 `snmp_l2mam`。

**只读设备**：SSH 只发 `display mac-address`，SNMP 全是 walk，
全程没有 `save` / `save_config()`，没有配置命令。
落库只来自这一台这一轮的正常采集（单台单轮，事先已获授权）。
"""

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

SWITCH_ID = 2825
OUT = Path(__file__).with_name("cli_fallback_probe.json")

os.environ.setdefault("ENFORCE_MODE", "off")

import netpulse.dm_dialect  # noqa: F401  注册 dm 方言
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse import collect_worker, snmp_source
from netpulse.cli_mac import parse_cli_mac
from netpulse.collect_store import collect_targets as _ORIGINAL_COLLECT_TARGETS
from netpulse.collect_worker import run_collect_round
from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.host_lock import RoundLock, redis_client
from netpulse.mac_probe import read_mac_text
from netpulse.models import DeviceLedger, Switch, SwitchPort
from netpulse.running_config import name_keys
from netpulse.services import _probe_credentials
from netpulse.snmp_source import MacSource


def password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


def master_key() -> str:
    env = os.environ.get("APP_MASTER_KEY")
    if env:
        return env.strip()
    return (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip()


def same_port(a: str | None, b: str | None) -> bool:
    return bool(a and b and (name_keys(a) & name_keys(b)))


def detached_cli_copy(switch: Switch) -> Switch:
    """**脱离 session** 的副本，只把 `mac_source` 改成 `cli`。

    不改进库档案：`switches.mac_source` 的真相来源是探测，不能为了跑一次探针改它。
    副本是 transient 的（没 `add`），`persist_round` 只按 `switch_id` 写旁表，
    所以不会把 `mac_source` 带进库。
    """
    copy = Switch()
    for column in Switch.__table__.columns:
        setattr(copy, column.key, getattr(switch, column.key))
    copy.mac_source = "cli"
    return copy


def main() -> int:
    engine = make_engine(password())
    keys = load_keys(master_key())
    record: dict = {
        "probe": "P0-3 CLI 回退产品路径",
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "switch_id": SWITCH_ID,
        "enforce_mode": os.environ.get("ENFORCE_MODE", "off"),
    }

    round_lock = RoundLock(redis_client())
    if not round_lock.try_acquire(300):
        print("REFUSED: 全局轮次锁拿不到（另一轮在跑）")
        return 3

    cli_calls: list[dict] = []
    walk_calls: list[int] = []
    original_cli_fallback = snmp_source.cli_fallback
    original_walk = MacSource.walk

    def cli_fallback_counted(text, firmware_version):
        rows = original_cli_fallback(text, firmware_version)
        # **记下这一轮自己的解析结果**：B 段是另一次 SSH 读取，与 A 段隔了几十秒，
        # 设备 FDB 可能已经变了一条（实测 A 段 61 行、B 段 62 行）。
        # 拿 A 段的解析去比 B 段的入库结果，比的是「两次读取之间的漂移」，
        # 不是「解析有没有真的入库」——判据必须各比各的。
        cli_calls.append({"rows": len(rows), "firmware": firmware_version,
                          "macs": [row["mac"] for row in rows],
                          "port_names": [row["port_name"] for row in rows]})
        return rows

    def walk_counted(self, switch_id, **kwargs):
        walk_calls.append(switch_id)
        return original_walk(self, switch_id, **kwargs)

    try:
        with Session(engine) as session:
            switch = session.get(Switch, SWITCH_ID)
            if switch is None or not switch.is_active or switch.vendor != "huawei":
                print(f"REFUSED: switch {SWITCH_ID} 不可用")
                return 4
            if switch.mac_source != "snmp_l2mam":
                print(f"REFUSED: 这台 mac_source={switch.mac_source!r}，不是 SNMP 主路径，"
                      "对照就失去意义")
                return 5
            credentials = _probe_credentials(keys, switch)
            record["switch"] = {
                "name": switch.name, "ip": credentials["ip_address"],
                "firmware": switch.firmware_version, "mac_source_db": switch.mac_source,
                "admission_exempt": bool(switch.admission_exempt),
                "ports": int(session.scalar(select(func.count()).select_from(SwitchPort)
                                            .where(SwitchPort.switch_id == SWITCH_ID)) or 0),
                "last_collect_time_before": str(switch.last_collect_time),
            }
            port_names = {row.port_ifindex: row.port_name for row in session.scalars(
                select(SwitchPort).where(SwitchPort.switch_id == SWITCH_ID))}

            # ---------------- A. 同刻对账 -------------------------------------
            t0 = time.monotonic()
            text = read_mac_text(credentials, conn_timeout=15, read_timeout=60)
            cli_seconds = round(time.monotonic() - t0, 3)
            parsed = parse_cli_mac(text, switch.firmware_version)
            total_line = next((ln.strip() for ln in text.splitlines()
                               if ln.strip().lower().startswith("total items")), None)
            recorded_total = None
            if total_line and "=" in total_line:
                tail = total_line.split("=")[-1].strip()
                recorded_total = int(tail) if tail.isdigit() else None

            t1 = time.monotonic()
            walked = MacSource().walk(SWITCH_ID, credentials=credentials,
                                      mac_source=switch.mac_source)
            snmp_seconds = round(time.monotonic() - t1, 3)
            gap = round(t1 - t0 - cli_seconds, 3)

            cli_macs = {row["mac"] for row in parsed}
            snmp_macs = {row["mac"] for row in walked.rows}
            common = cli_macs & snmp_macs
            union = cli_macs | snmp_macs
            snmp_port_of = {row["mac"]: port_names.get(row["port_ifindex"])
                            for row in walked.rows}
            cli_port_of = {row["mac"]: row["port_name"] for row in parsed}
            port_agree = [mac for mac in common
                          if same_port(cli_port_of[mac], snmp_port_of[mac])]
            record["reconcile"] = {
                "cli_seconds": cli_seconds, "snmp_seconds": snmp_seconds,
                "gap_seconds": gap,
                "cli_lines": len(text.splitlines()),
                "total_items_line": total_line,
                "recorded_total": recorded_total,
                "parsed_rows": len(parsed),
                "parsed_missing_port": sum(1 for r in parsed if not r["port_name"]),
                "parsed_missing_vlan": sum(1 for r in parsed if not r["vlan"]),
                "parsed_missing_mac": sum(1 for r in parsed if not r["mac"]),
                "template_dropped": (recorded_total - len(parsed))
                if recorded_total is not None else None,
                "snmp_rows": len(walked.rows),
                "snmp_tier": walked.tier, "snmp_column": walked.column,
                "snmp_skipped_rows": walked.skipped_rows,
                "snmp_skipped_illegal_mac": walked.skipped_illegal_mac,
                "cli_only": len(cli_macs - snmp_macs),
                "snmp_only": len(snmp_macs - cli_macs),
                "common": len(common),
                "jaccard": round(len(common) / len(union), 4) if union else None,
                "overlap_of_cli": round(len(common) / len(cli_macs), 4) if cli_macs else None,
                "overlap_of_snmp": round(len(common) / len(snmp_macs), 4) if snmp_macs else None,
                "port_agree_of_common": len(port_agree),
                # `sorted(dict)` 在**两条及以上**不一致时会拿字典比大小直接抛
                # TypeError；只有 0/1 条时又不报，属「样本小时看不出来」的坑。
                "port_disagree": sorted(
                    [{"mac": mac, "cli": cli_port_of[mac], "snmp": snmp_port_of[mac]}
                     for mac in common if mac not in set(port_agree)],
                    key=lambda item: item["mac"]),
                "cli_only_macs": sorted(cli_macs - snmp_macs),
                "snmp_only_macs": sorted(snmp_macs - cli_macs),
            }

            # ---------------- B. 产品路径单台一轮 ------------------------------
            copy = detached_cli_copy(switch)
            collect_worker.collect_targets = lambda sess: [copy]
            snmp_source.cli_fallback = cli_fallback_counted
            MacSource.walk = walk_counted

            macro = int(session.scalar(select(func.count()).select_from(DeviceLedger)) or 0)
            result = run_collect_round(session, keys=keys, workers=1)
            if not result.get("dispatched"):
                print("REFUSED: 本轮没跑起来：", result.get("reason"))
                return 6
            session.commit()

            outcome = result["outcome"]
            sightings = list(outcome.sightings or [])
            seen_macs = {s.mac for s in sightings}
            registered = set(port_names.values())
            # A 段的口径（同刻对账）
            expected = [r for r in parsed
                        if any(same_port(r["port_name"], name) for name in registered)]
            # B 段的口径（产品路径这一轮自己的解析）
            round_rows = cli_calls[0] if cli_calls else {"macs": [], "port_names": []}
            round_matched = [mac for mac, port in zip(round_rows["macs"],
                                                      round_rows["port_names"])
                             if any(same_port(port, name) for name in registered)]
            round_expected_macs = set(round_matched)
            sighting_places = {(s.switch_id, s.port_ifindex) for s in sightings}
            ledger_after = int(session.scalar(select(func.count()).select_from(DeviceLedger)) or 0)
            fresh = session.get(Switch, SWITCH_ID)
            session.refresh(fresh)
            rows_now = session.execute(
                select(DeviceLedger.mac_address, DeviceLedger.miss_rounds,
                       DeviceLedger.current_switch_id, DeviceLedger.current_port_ifindex)
                .where(DeviceLedger.mac_address.in_(sorted(seen_macs)))).all() \
                if seen_macs else []

            record["product_path"] = {
                "round_id": result.get("round_id"),
                "terminals": {str(k): v for k, v in (outcome.terminals or {}).items()},
                "settled": outcome.settled is not None,
                "sightings": len(sightings),
                "distinct_macs": len(seen_macs),
                "expected_from_cli": len(expected),
                "round_cli_rows": len(round_rows["macs"]),
                "round_cli_macs_matching_ports": len(round_expected_macs),
                "round_cli_rows_unmatched_port": len(round_rows["macs"]) - len(round_matched),
                # B 段是另一次 SSH 读取，与 A 段之间设备 FDB 会变（实测 61 -> 62）。
                # 把差值记下来，免得后人对不上数时以为是解析丢了行。
                "round_minus_reconcile_rows": len(round_rows["macs"]) - len(parsed),
                "cli_fallback_calls": cli_calls,
                "mac_source_walk_calls_for_this_switch": walk_calls.count(SWITCH_ID),
                "timings": result.get("timings"),
                "side_tiers": result.get("side_tiers"),
                "side_skipped": result.get("side_skipped"),
                "lock_mode": result.get("lock_mode"),
                "lock_degraded": result.get("lock_degraded"),
                "task_run": result.get("task_run"),
                "enforce_called": "enforce" in result,
                "ledger_rows_before": macro,
                "ledger_rows_after": ledger_after,
                "ledger_new": ledger_after - macro,
                "last_collect_time_after": str(fresh.last_collect_time),
                "mac_source_db_after": fresh.mac_source,
                "sampled_ledger": [
                    {"mac": mac, "miss_rounds": miss, "switch_id": sid, "ifindex": pif}
                    for mac, miss, sid, pif in rows_now[:10]],
                # 本轮看到的 MAC 在台账里被定位到了**别的** (交换机, 端口)——
                # 采集看到它在 A，库里却仍记在 B，说明绑定没跟着本轮走。
                "ledger_rows_elsewhere": sum(
                    1 for _mac, _miss, sid, pif in rows_now
                    if (sid, pif) not in sighting_places),
            }
            record["product_path"]["sightings_on_expected_macs"] = len(seen_macs & cli_macs)

            checks = {
                "A1 CLI 四列齐全": (record["reconcile"]["parsed_missing_port"] == 0
                                    and record["reconcile"]["parsed_missing_vlan"] == 0
                                    and record["reconcile"]["parsed_missing_mac"] == 0),
                "A2 模板未丢行": record["reconcile"]["template_dropped"] == 0,
                "A3 对账一致率 ≥ 99%": (record["reconcile"]["jaccard"] or 0) >= 0.99,
                "A4 共有 MAC 端口一致": not record["reconcile"]["port_disagree"],
                "B1 本轮终端 success": (outcome.terminals or {}).get(SWITCH_ID) == "success",
                "B2 cli_fallback 调了一次": len(cli_calls) == 1,
                "B3 没走 SNMP 取数": walk_calls.count(SWITCH_ID) == 0,
                "B4 sightings 与解析一致": (seen_macs == round_expected_macs
                                            and len(sightings) == len(round_matched)),
                "B5 last_collect_time 推进":
                    record["product_path"]["last_collect_time_after"]
                    != record["switch"]["last_collect_time_before"],
                "B6 task_runs 记 ok": (result.get("task_run") or {}).get("status") == "ok",
                "B7 库里的 mac_source 没被改":
                    record["product_path"]["mac_source_db_after"] == "snmp_l2mam",
            }
            record["checks"] = checks
            record["verdict"] = "PASS" if all(checks.values()) else "FAIL"
            record["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            OUT.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
            print(json.dumps({k: record[k] for k in
                              ("switch", "reconcile", "product_path", "checks", "verdict")},
                             ensure_ascii=False, indent=2))
            print("out:", OUT)
            return 0 if record["verdict"] == "PASS" else 1
    finally:
        collect_worker.collect_targets = _ORIGINAL_COLLECT_TARGETS
        snmp_source.cli_fallback = original_cli_fallback
        MacSource.walk = original_walk
        round_lock.release()


if __name__ == "__main__":
    sys.exit(main())