"""一台、一次 egress GET，外加同台的 PVID 与桥端口映射。不 walk egress 整列。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.collect_columns import encode_varbind  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401, E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch, SwitchSvi  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.snmp_source import BRIDGE_BASE_PORT_IFINDEX  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402

EGRESS = "1.3.6.1.2.1.17.7.1.4.2.1.4"
PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"
SKIP = {111, 3172}
OUT = Path(__file__).resolve().parent / "c_sample.json"
ROUND = Path(__file__).resolve().parent / "a_round.json"


def choose(session) -> tuple[Switch, int]:
    success = set()
    if ROUND.is_file():
        payload = json.loads(ROUND.read_text(encoding="utf-8"))
        success = set(payload.get("success_ids") or [])
    rows = session.execute(
        select(Switch, SwitchSvi.vlan_id)
        .join(SwitchSvi, SwitchSvi.switch_id == Switch.id)
        .where(Switch.vendor == "huawei", Switch.is_active == True, Switch.id.notin_(SKIP))
        .order_by(Switch.id, SwitchSvi.vlan_id)
    ).all()
    picked = None
    for switch, vlan_id in rows:
        if int(switch.id) in success:
            return switch, int(vlan_id)
        if picked is None:
            picked = (switch, int(vlan_id))
    if picked is None:
        raise SystemExit("no switch with an SVI outside 111 and 3172")
    return picked


async def get_one(credentials, oid: str) -> dict:
    """定点 GET。PortList 用 hex 留下，不用 str()。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd,
    )
    from pysnmp.proto import rfc1905

    engine = SnmpEngine()
    try:
        target = await UdpTransportTarget.create(
            (credentials["ip_address"], 161), timeout=8, retries=1)
        err_indication, err_status, _i, varbinds = await asyncio.wait_for(
            get_cmd(engine, _userdata(credentials), target, ContextData(),
                    ObjectType(ObjectIdentity(oid))),
            timeout=20)
        if err_indication or err_status or not varbinds:
            return {"error": str(err_indication or err_status), "values": []}
        value = varbinds[0][1]
        if isinstance(value, (rfc1905.NoSuchObject, rfc1905.NoSuchInstance, rfc1905.EndOfMibView)):
            return {"error": type(value).__name__, "values": []}
        return {"oid": str(varbinds[0][0]), **encode_varbind(value)}
    finally:
        engine.close_dispatcher()


async def columns(credentials) -> dict:
    userdata = _userdata(credentials)
    blob = {}
    for name, base in (("pvid_qbridge", PVID), ("bridge_ifindex", BRIDGE_BASE_PORT_IFINDEX)):
        sink = []
        _rows, report = await walk_column(
            credentials, userdata, base, method="bulk",
            row_sink=lambda oid, value, sink=sink: sink.append((str(oid), value)),
        )
        blob[name] = {
            "oid_base": base,
            "completed": report["completed"],
            "stop_reason": report["stop_reason"],
            "rows": len(sink),
            "values": [{"oid": oid, **encode_varbind(value)} for oid, value in sink],
        }
    return blob


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch, vlan_id = choose(session)
        credentials = _probe_credentials(keys, switch)
        switch_id = int(switch.id)
        name = switch.name
        firmware = switch.firmware_version
    engine.dispose()
    oid = f"{EGRESS}.0.{vlan_id}"
    egress = asyncio.run(get_one(credentials, oid))
    side = asyncio.run(columns(credentials))
    sample = {
        "switch_id": switch_id,
        "name": name,
        "firmware": firmware,
        "vlan_id": vlan_id,
        "egress_oid": oid,
        "egress": egress,
        "columns": side,
    }
    OUT.write_text(json.dumps(sample, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({
        "switch_id": switch_id, "vlan_id": vlan_id, "egress_oid": oid,
        "egress_error": egress.get("error"), "egress_hex_len": len(egress.get("hex") or ""),
        "pvid_rows": side["pvid_qbridge"]["rows"], "bridge_rows": side["bridge_ifindex"]["rows"],
        "pvid_completed": side["pvid_qbridge"]["completed"],
        "bridge_completed": side["bridge_ifindex"]["completed"],
    }, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
