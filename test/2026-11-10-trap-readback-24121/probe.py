"""`241.21` 下发失败的只读取证（2026-11-10，§30.17）。

**两段，都可单独跑；第 2 段才连设备，且只发 `display`。**

    cd backend
    # ① 只看库：台账、票、dry-run 的缺件判定、历史备份里的 snmp 行
    .venv/bin/python ../test/2026-11-10-trap-readback-24121/probe.py --db
    # ② 只读连设备：读三份原文 + 打印「缺件判定」与逐项状态（不进 system-view）
    .venv/bin/python ../test/2026-11-10-trap-readback-24121/probe.py --db --device

**现场管理 IP 与 cipher 一律不打印**（按 `switch_id` 取台账即可）。
"""

import argparse
import json
import os
import sys

BACKEND = os.path.join(os.path.dirname(__file__), "..", "..", "backend")
sys.path.insert(0, BACKEND)

from sqlalchemy import desc, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse import config_pack as cp  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import ApiIdempotency, ConfigBackup, Switch  # noqa: E402

SWITCH_ID = 319


def dump_db(engine):
    with Session(engine) as session:
        sw = session.get(Switch, SWITCH_ID)
        if sw is None:
            print("!! 台账里没有 id=%s" % SWITCH_ID)
            return
        print("switch id=%s name=%s vendor=%s fw=%s active=%s"
              % (sw.id, sw.name, sw.vendor, sw.firmware_version, sw.is_active))

        print("\n-- 最近 6 张包票据（trap 相关） --")
        rows = session.scalars(
            select(ApiIdempotency).order_by(desc(ApiIdempotency.id)).limit(40)).all()
        for row in rows:
            body = row.response_body or "{}"
            try:
                plan = json.loads(body)
            except ValueError:
                continue
            if not plan.get("pack"):
                continue
            items = plan.get("items") or []
            states = [i.get("state") for i in items]
            reasons = [i.get("reason") for i in items]
            if not items or items[0].get("switch_id") != SWITCH_ID:
                continue
            print("  #%s %s %s pack=%s states=%s reasons=%s"
                  % (row.id, row.created_at, row.op_state, plan.get("pack"),
                     states, reasons))
            if plan.get("op_state") in ("applied", "failed"):
                print("     summary=%s" % (plan.get("summary"),))
                print("     detail=%s" % json.dumps(items[0].get("detail"),
                                                    ensure_ascii=False)[:600])

        print("\n-- 历史配置备份里的 snmp 相关行 --")
        bks = session.scalars(
            select(ConfigBackup).where(ConfigBackup.switch_id == SWITCH_ID)
            .order_by(desc(ConfigBackup.created_at)).limit(5)).all()
        for bk in bks:
            text = bk.content or ""
            grp = [ln.strip() for ln in text.splitlines() if "snmp-agent group v3" in ln]
            ifnet = [ln.strip() for ln in text.splitlines()
                     if ln.strip().startswith("snmp-agent trap enable feature-name IFNET")]
            print("  %s lines=%d notify_view=%s ifnet_lines=%d"
                  % (bk.created_at, len(text.splitlines()),
                     bool(grp and "notify-view" in grp[0]), len(ifnet)))
            for ln in grp:
                print("      %s" % ln)


def dump_device(engine):
    from netpulse.config_push import DeviceSession
    from netpulse.crypto import load_keys

    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        sw = session.get(Switch, SWITCH_ID)
        if sw is None:
            return
        dev = DeviceSession(sw, keys, conn_timeout=30)
        try:
            facts = dev.read_facts()
            uptime = dev._display("display version", 30)     # 只读
        finally:
            dev.close()

    print("\n-- 设备只读读数 --")
    for line in uptime.splitlines():
        if "uptime is" in line or "Version" in line:
            print("  %s" % line.strip()[:110])

    for line in facts.config_text.splitlines():
        stripped = line.strip()
        if (stripped.startswith("snmp-agent group")
                or stripped in ("snmp-agent trap enable", "snmp-agent trap disable")):
            print("  cfg: %s" % stripped)
    ifnet = [ln for ln in facts.config_text.splitlines()
             if ln.strip().startswith("snmp-agent trap enable feature-name IFNET")]
    print("  cfg: IFNET 相关行 %d 条（trap-name 展开 %d 条）"
          % (len(ifnet), len([x for x in ifnet if "trap-name" in x])))

    pack = cp.SNMP_LINK_TRAP
    for gate in (False, True):
        plan = pack.plan(facts, address="", user="u2", skip_firmware_gate=gate)
        print("  plan(skip_firmware_gate=%s): ok=%s code=%s noop=%s cmds=%s"
              % (gate, plan.prereq.ok, plan.prereq.code, plan.noop_reason,
                 list(plan.commands)))
    detail = pack.plan(facts, address="", user="u2", skip_firmware_gate=True).prereq.detail
    print("  missing=%s" % (detail.get("missing"),))
    for name in cp.fp.link_trap_names_for(facts.firmware):
        print("  trap_all[%s]=%s" % (name, cp.trap_feature_state(facts.trap_all_text, name)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", action="store_true")
    parser.add_argument("--device", action="store_true")
    args = parser.parse_args()
    if not (args.db or args.device):
        parser.error("至少给 --db")
    engine = make_engine(load_password())
    if args.db:
        dump_db(engine)
    if args.device:
        dump_device(engine)


if __name__ == "__main__":
    main()
