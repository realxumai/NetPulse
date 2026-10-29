"""P0-4：trunk 拒绝护栏的真机 `dry_run` 留档（V7 §15.4 / §15.9）。

跑法（在 backend 下）：
    cd backend && .venv/bin/python \
        ../test/2026-10-28-p0-plan/p0_4_trunk_guard_probe.py

目标设备与端口（只读实测挑出来的，**只注入一个口**）：

- `switch 111`（`241.26|4#3F_ICN`，`V200R010C00SPC600`，`admission_exempt=False`）
- `GE0/0/8`（`port_ifindex=12`）：`role='downlink'` + `link_type='trunk'` + 放行位图非空，
  正是 `is_access_port` 要挡的那一类「下联 trunk」。
- **不注入 `GE0/0/52`（if=56）**：它是 391 个 MAC 的上联 trunk，注入它只是噪声。
- **不用 819**：它是全网唯一「trunk 口上挂着未授权台账」的设备，但
  `admission_exempt=True` → 决策在 `①b` 就变成 `skipped_protected`，
  **护栏根本轮不到执行**，测不到东西。

判据：

  ① 真机一轮里，注入口上的每条决策都是 `reason='skipped_not_access'`；
  ② `plan.enqueue` 为空 → `_dispatch_enforce` 根本没被调用
     （通道工厂计数器 0，`result` 里没有 `enforce` 键）→ **零命令下发**；
  ③ `block_records` 前后条数一致；
  ④ **离线对照（不写库）**：把 `link_type` / `allowed_vlans` 抹掉再算一遍，
     同一个口会一路走到策略层并 `enqueue` —— 这就是**修复前 `load_inputs`
     丢这两列**时的真实后果：trunk 护栏静默失效，一条 switch 级 `shutdown`
     策略就能把在跑的 trunk 口关掉。

`role` 为什么要注入：全库 `role='user'` 且带 trunk 特征的口**当前 0 个**
（2026-10-28 只读实测），护栏的输入不存在。注入只发生在本脚本进程内的
`PortState`，**不改库、不改接口、不改 `switches`**。

**只读设备**：`ENFORCE_MODE=dry_run` + ② 成立 → 执行器一次都不会被调起；
SNMP 全是 walk（只读），这台 `mac_source='snmp_l2mam'` 也不开 SSH。
全程不出现 `save` / `save_config()`。落库只来自这一台这一轮的正常采集
（单台单轮，事先已获授权）。
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

SWITCH_ID = 111
INJECT_PORTS = (12,)
OUT = Path(__file__).with_name("p0_4_trunk_guard.json")

# 必须在 import 之前定下去向：`enforce_service.mode()` 每次调用都读环境变量，
# 但显式推到 dry_run 是这条探针的安全前提，不能被外面的 shell 状态改掉。
os.environ["ENFORCE_MODE"] = "dry_run"

import netpulse.dm_dialect  # noqa: F401  注册 dm 方言
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse import collect_worker, enforce_service
from netpulse.collect_store import collect_targets as _ORIGINAL_COLLECT_TARGETS
from netpulse.collect_worker import run_collect_round
from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.enforce_plan import is_access_port, plan_round
from netpulse.enforce_service import mode as enforce_mode
from netpulse.host_lock import RoundLock, redis_client
from netpulse.models import (BlockPolicy, BlockRecord, DeviceLedger, Switch,
                             SwitchPort)
from netpulse.policies import enabled_policies
from netpulse.services import latest_config_block_names
from netpulse.settlement import PortState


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


def target_ports(session) -> list[SwitchPort]:
    return list(session.scalars(
        select(SwitchPort).where(
            SwitchPort.switch_id == SWITCH_ID,
            SwitchPort.port_ifindex.in_(INJECT_PORTS),
        ).order_by(SwitchPort.port_ifindex)))


def port_facts(session, port: SwitchPort) -> dict:
    ledger = int(session.scalar(
        select(func.count()).select_from(DeviceLedger).where(
            DeviceLedger.current_switch_id == SWITCH_ID,
            DeviceLedger.current_port_ifindex == port.port_ifindex)) or 0)
    return {
        "ifindex": port.port_ifindex, "name": port.port_name, "role": port.role,
        "link_type": port.link_type, "allowed_vlans": port.allowed_vlans,
        "mac_count": port.mac_count, "mac_count_threshold": port.mac_count_threshold,
        "suspect_cascade": bool(port.suspect_cascade),
        "enforce_suppressed": bool(port.enforce_suppressed),
        "voice_vlan": port.voice_vlan,
        "ledger_rows": ledger,
        "is_access_port": is_access_port(port),
    }


def main() -> int:
    if enforce_mode() != "dry_run":
        print("REFUSED: ENFORCE_MODE 不是 dry_run，拒绝跑")
        return 2

    engine = make_engine(password())
    keys = load_keys(master_key())
    record: dict = {
        "probe": "P0-4 trunk 拒绝护栏 dry_run",
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "enforce_mode": enforce_mode(),
        "switch_id": SWITCH_ID,
        "inject_ports": list(INJECT_PORTS),
    }

    round_lock = RoundLock(redis_client())
    if not round_lock.try_acquire(300):
        print("REFUSED: 全局轮次锁拿不到（另一轮在跑），不做并发写")
        return 3

    channel_calls: list = []
    injected: dict[int, dict] = {}
    captured: dict = {}
    original_load_inputs = collect_worker.load_inputs

    def load_inputs_with_role_injection(session, switch_ids, *, now):
        """只在**内存里**把注入口的 role 改成 user，模拟「被误标成 user 的 trunk」。"""
        loaded = original_load_inputs(session, switch_ids, now=now)
        captured["ports"] = loaded.ports
        captured["authorized"] = loaded.authorized
        for port in loaded.ports:
            if port.switch_id == SWITCH_ID and port.port_ifindex in injected:
                injected[port.port_ifindex].update({
                    "role_in_db": port.role,
                    "link_type": port.link_type,
                    "allowed_vlans": port.allowed_vlans,
                    "is_access_port_after_fix": is_access_port(port),
                })
                port.role = "user"
        return loaded

    def decisions_on_injected(plan) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for decision in plan.decisions:
            if decision.switch_id != SWITCH_ID or decision.port_ifindex not in injected:
                continue
            out.setdefault(f"{decision.switch_id}/{decision.port_ifindex}", []).append({
                "mac": decision.mac, "kind": decision.kind, "reason": decision.reason,
                "port_role": decision.port_role,
                "detail": getattr(decision, "detail", None)})
        return out

    try:
        with Session(engine) as session:
            switch = session.get(Switch, SWITCH_ID)
            if switch is None or not switch.is_active or switch.vendor != "huawei":
                print(f"REFUSED: switch {SWITCH_ID} 不可用")
                return 4
            if switch.admission_exempt:
                print("REFUSED: 这台 admission_exempt=1，决策在①b就短路，测不到护栏")
                return 5
            ports = target_ports(session)
            if len(ports) != len(INJECT_PORTS):
                print(f"REFUSED: 端口行缺失：要 {INJECT_PORTS}，查到 {[p.port_ifindex for p in ports]}")
                return 6
            for port in ports:
                injected[port.port_ifindex] = {"port_name": port.port_name}
                if port.role == "uplink":
                    print(f"REFUSED: if={port.port_ifindex} 是 uplink，不拿上联做实验")
                    return 7

            block_before = int(session.scalar(
                select(func.count()).select_from(BlockRecord)) or 0)
            record["switch"] = {
                "name": switch.name, "ip": switch.ip_address,
                "firmware": switch.firmware_version, "mac_source": switch.mac_source,
                "admission_exempt": bool(switch.admission_exempt),
                "side_tiers_done": switch.side_tiers_done,
                "last_collect_time_before": str(switch.last_collect_time),
                "targets": [port_facts(session, p) for p in ports],
            }

            # ---- 真机一轮（单台），走产品自己的取数与判定路径
            collect_worker.collect_targets = lambda sess: [sess.get(Switch, SWITCH_ID)]
            collect_worker.load_inputs = load_inputs_with_role_injection

            def channel_for(switch_id):
                channel_calls.append(switch_id)
                raise AssertionError("dry_run 下不该建通道：说明判定层放行了 trunk 口")

            result = run_collect_round(
                session, keys=keys, workers=1, channel_for=channel_for)
            if not result.get("dispatched"):
                print("REFUSED: 本轮没跑起来：", result.get("reason"))
                return 8
            session.commit()

            plan = result["plan"]
            outcome = result["outcome"]
            settled_events = outcome.settled.events if outcome.settled is not None else []
            record["injected"] = {f"{SWITCH_ID}/{k}": v for k, v in injected.items()}
            record["round"] = {
                "round_id": result.get("round_id"),
                "terminals": {str(k): v for k, v in (outcome.terminals or {}).items()},
                "settled": outcome.settled is not None,
                "sightings": len(outcome.sightings or []),
                "settled_events": len(settled_events),
                "timings": result.get("timings"),
                "side_tiers": result.get("side_tiers"),
                "side_skipped": result.get("side_skipped"),
                "lock_mode": result.get("lock_mode"),
                "lock_degraded": result.get("lock_degraded"),
                "task_run": result.get("task_run"),
                "decision_counts": plan.counts(),
                "decision_reasons": sorted({d.reason for d in plan.decisions}),
            }
            product_decisions = decisions_on_injected(plan)
            record["product_path_decisions"] = product_decisions
            record["enqueue"] = [
                {"mac": d.mac, "switch_id": d.switch_id, "port_ifindex": d.port_ifindex,
                 "reason": d.reason, "action": d.action_taken} for d in plan.enqueue]
            record["enforce_called"] = "enforce" in result
            record["enforce"] = result.get("enforce")
            record["channel_factory_calls"] = len(channel_calls)
            record["block_records_before"] = block_before
            record["block_records_after"] = int(session.scalar(
                select(func.count()).select_from(BlockRecord)) or 0)
            record["last_collect_time_after"] = str(session.get(Switch, SWITCH_ID).last_collect_time)

            # ---- 事件集：优先用本轮**结算后的事件**（真机判定），
            #      若注入口一条都没有（那些 MAC 全在白名单里，压根不产事件），
            #      退到「本轮**真实看到的 MAC**」自建事件，并如实标注。
            ports_map = {(p.switch_id, p.port_ifindex): p for p in captured.get("ports", [])}
            events: list[dict] = []
            evidence = "settled_events"
            if not product_decisions:
                evidence = "sightings_on_injected_port"
                for sighting in outcome.sightings or []:
                    key = (sighting.switch_id, sighting.port_ifindex)
                    if key[0] == SWITCH_ID and key[1] in injected:
                        events.append({"mac": sighting.mac, "switch_id": sighting.switch_id,
                                       "port_ifindex": sighting.port_ifindex,
                                       "port_name": sighting.port_name,
                                       "reason": "probe_from_sighting"})
                open_blocks = enforce_service.load_open_blocks(session)
                fallback_plan = plan_round(
                    events, ports=ports_map, policies=enabled_policies(session),
                    open_blocks=open_blocks, block_effect={}, drift_announced=(),
                    admission_exempt=set(),
                    config_names=latest_config_block_names(
                        session, {SWITCH_ID: switch.firmware_version}),
                )
                record["fallback_plan"] = {
                    "why": "注入口本轮没有 unauthorized 事件（MAC 全在白名单或没被看到）",
                    "counts": fallback_plan.counts(),
                    "decisions": decisions_on_injected(fallback_plan),
                }
                product_decisions = decisions_on_injected(fallback_plan)
                record["product_path_decisions"] = product_decisions
            else:
                events = list(settled_events)
            record["event_evidence"] = evidence

            if evidence == "settled_events":
                authorized = captured.get("authorized") or set()
                seen = [s.mac for s in (outcome.sightings or [])
                        if s.switch_id == SWITCH_ID and s.port_ifindex in injected]
                record["injected_port_sightings"] = {
                    "count": len(seen),
                    "whitelisted": sorted(m for m in seen if m in authorized),
                }

            # ---- 离线对照：把两列抹掉（= 修复前 `load_inputs` 的形态）
            stripped = {}
            for key, port in ports_map.items():
                drop = key[0] == SWITCH_ID and key[1] in injected
                stripped[key] = PortState(
                    switch_id=port.switch_id, port_ifindex=port.port_ifindex,
                    role="user" if drop else port.role, port_name=port.port_name,
                    mac_count_threshold=port.mac_count_threshold,
                    enforce_suppressed=port.enforce_suppressed,
                    suspect_cascade=port.suspect_cascade,
                    link_type=None if drop else port.link_type,
                    allowed_vlans=None if drop else port.allowed_vlans,
                )
            # 一条**只在内存里**的 switch 级 shutdown 策略：111 现场没有启用策略，
            # 不造这一条就看不见「修复前会入队」。**不写库。**
            ghost = BlockPolicy(
                name="probe-ghost-111-shutdown", action="shutdown",
                scope_type="switch", switch_id=SWITCH_ID, enabled=True)
            control_plan = plan_round(
                events, ports=stripped, policies=[ghost],
                open_blocks={}, block_effect={}, drift_announced=(),
                admission_exempt=set(), config_names=None,
            )
            record["control_offline"] = {
                "note": "把注入口的 link_type/allowed_vlans 抹掉 = 修复前 load_inputs 的形态；"
                        "策略是一条内存里的 ghost switch 级 shutdown（不写库）；"
                        "config_names=None 是为了隔离变量（端口名自检不参与）",
                "counts": control_plan.counts(),
                "enqueue": len(control_plan.enqueue),
                "injected_port_decisions": decisions_on_injected(control_plan),
            }

            # ---- 判据
            flat = [d for rows in product_decisions.values() for d in rows]
            checks = {
                "① 本轮采集成功": (outcome.terminals or {}).get(SWITCH_ID) == "success",
                "② 注入口有决策": bool(flat),
                "③ 注入口全部 skipped_not_access": bool(flat) and all(
                    d["reason"] == "skipped_not_access" for d in flat),
                "④ 零入队": not plan.enqueue,
                "⑤ 执行器未被调起": ("enforce" not in result) and not channel_calls,
                "⑥ block_records 未变": block_before == record["block_records_after"],
                "⑦ 对照（抹掉两列）会入队": control_plan.counts().get("enqueue", 0) > 0,
            }
            record["checks"] = checks
            record["verdict"] = "PASS" if all(checks.values()) else "FAIL"
            record["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            OUT.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")

            print(json.dumps({
                "switch": record["switch"], "injected": record["injected"],
                "round": record["round"], "event_evidence": evidence,
                "injected_port_sightings": record.get("injected_port_sightings"),
                "injected_port_decisions": product_decisions,
                "control_offline": record["control_offline"],
                "checks": checks, "verdict": record["verdict"], "out": str(OUT),
            }, ensure_ascii=False, indent=2))
            return 0 if record["verdict"] == "PASS" else 1
    finally:
        collect_worker.collect_targets = _ORIGINAL_COLLECT_TARGETS
        collect_worker.load_inputs = original_load_inputs
        round_lock.release()


if __name__ == "__main__":
    sys.exit(main())
