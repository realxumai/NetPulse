"""只读探针：这台到底把 trap 送到哪里？（§30.18，2026-11-10 `241.21`）

做完下面三件事就结束，**一条写命令都不发**：

1. 读 running config，跑 `trap_delivery_state()` 判「送不送得到」；
2. 读 `display snmp-agent target-host`，与配置原文对照；
3. 顺带跑 `snmp-link-trap` 的 plan，看它为什么说「无需下发」。

用法（在 `backend/` 下）：

    .venv/bin/python ../test/2026-11-10-trap-delivery-24121/probe.py --db 319
    .venv/bin/python ../test/2026-11-10-trap-delivery-24121/probe.py --config /path/cfg.txt
"""

import argparse
import sys


def from_db(switch_id: int) -> int:
    sys.path.insert(0, ".")
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from netpulse import config_pack as cp
    from netpulse.config_push import DeviceSession
    from netpulse.crypto import load_keys
    from netpulse.db import make_engine
    from netpulse.main import load_master, load_password
    from netpulse.models import Switch

    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()

    dev = DeviceSession(switch, keys, conn_timeout=30)
    try:
        config_text = dev.read_config()
        targets = dev.read_targets()
        trap_all = dev.read_trap_all()
        live_engine_id = dev.read_engine_id()
    finally:
        dev.close()

    state = cp.trap_delivery_state(config_text)
    print(f"switch {switch.id} {switch.name} firmware={switch.firmware_version}")
    print(f"  delivery.state = {state['state']}  ok={state['ok']}")
    print(f"  target-host 条目 = {state['target_hosts'] or '（一条都没有）'}")
    print(f"  接收地址（网页设置） = {state['receive_address']}")
    print(f"  display snmp-agent target-host 行数 = {len(targets.strip().splitlines())}")
    warning = cp.delivery_warning(state)
    print(f"  warning = {warning or '（无）'}")

    facts = cp.DeviceFacts(
        switch_id=switch.id, name=switch.name, ip_address=switch.ip_address,
        vendor=switch.vendor, firmware=switch.firmware_version,
        engine_id_db=switch.snmp_engine_id, config_text=config_text,
        trap_all_text=trap_all, live_engine_id=live_engine_id)
    plan = cp.SNMP_LINK_TRAP.plan(facts, address="", user=switch.snmp_v3_user or "",
                                  skip_firmware_gate=True)
    print("  link 包 plan：ok=%s code=%s noop=%s commands=%s"
          % (plan.prereq.ok, plan.prereq.code, plan.noop_reason, list(plan.commands)))
    return 0


def from_file(path: str) -> int:
    sys.path.insert(0, ".")
    from netpulse import config_pack as cp

    state = cp.trap_delivery_state(open(path, encoding="utf-8").read())
    print(f"delivery.state = {state['state']}  ok={state['ok']}")
    print(f"target_hosts = {state['target_hosts'] or '（一条都没有）'}")
    print(f"receive = {state['receive_address']}")
    print(f"warning = {cp.delivery_warning(state) or '（无）'}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("switch_id", nargs="?", type=int)
    parser.add_argument("--db", type=int, metavar="SWITCH_ID")
    parser.add_argument("--config", metavar="PATH")
    args = parser.parse_args()
    switch_id = args.db or args.switch_id
    if args.config:
        return from_file(args.config)
    if switch_id:
        return from_db(switch_id)
    parser.error("给 --db <switch_id> 或 --config <path>")


if __name__ == "__main__":
    sys.exit(main())
