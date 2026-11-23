"""只读：确认「VLAN 是否存在」该读哪个实例。

背景：`isolate-vlan:check` 对 `.26` 的 VLAN 3500 与 3999 都拿到
`dot1qVlanStaticName.<vid> = present, name=''`，而 3999 按现场所知并不存在。
先分辨是探针错还是设备对任意索引都回空串。

做法（全程只读，不写配置、不 save）：

1. 对 300 / 321 / 3500 / 3999 各发 4 个定点 GET：
   `.1`（name）/ `.2`（egressPorts）/ `.4`（untaggedPorts）/ `.5`（rowStatus），
   打印原始类型与 repr；
2. 用 GETNEXT 走 `.1` 列，`row_cap=64`，列出这台设备**真实存在**的 VLAN 索引；
3. 结论落 `evidence/vlan_oid_probe.json`。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.snmp_walk import get_instance, walk_column  # noqa: E402

SWITCH_ID = 111
BASE = "1.3.6.1.2.1.17.7.1.4.3.1"
COLUMNS = {1: "name", 2: "egress", 4: "untagged", 5: "rowStatus"}
VLANS = [0, 1, 300, 321, 3500, 3999, 5000]
EVID = Path(__file__).resolve().parent / "evidence" / "vlan_oid_probe.json"


def _switch_and_creds():
    keys = load_keys(load_master().decode("ascii"))
    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, SWITCH_ID)
        creds = _probe_credentials(keys, switch)
        return {
            "id": switch.id,
            "ip": switch.ip_address,
            "firmware": switch.firmware_version,
        }, creds


async def main() -> int:
    switch, creds = _switch_and_creds()
    userdata = _userdata(creds)
    print(f"switch id={switch['id']} ip={switch['ip']} fw={switch['firmware']}")

    result: dict = {"switch": switch, "gets": {}, "walk": {}}

    for vid in VLANS:
        result["gets"][vid] = {}
        for col, label in COLUMNS.items():
            oid = f"{BASE}.{col}.{vid}"
            r = await get_instance(creds, userdata, oid, timeout=20.0)
            value = r.get("value")
            result["gets"][vid][label] = {
                "oid": oid,
                "state": r.get("state"),
                "kind": r.get("kind"),
                "pytype": type(value).__name__ if value is not None else None,
                "repr": repr(value),
                "error": r.get("error"),
            }
            print(f"vlan {vid:5d} {label:9s} {r.get('state')}/{r.get('kind')} "
                  f"{type(value).__name__ if value is not None else '-'} {value!r}")

    # `dot1qVlanCurrentEgressPorts`（current 表）：真实 VLAN 才有行，
    # 索引是 (timeMark, vlanIndex)，能直接看出设备认不认这个 VLAN。
    cur_rows, cur_report = await walk_column(
        creds, userdata, "1.3.6.1.2.1.17.7.1.4.2.1.4",
        method="next", timeout=180.0, row_cap=300)
    result["current"] = {
        "count": len(cur_rows),
        "completed": cur_report.get("completed"),
        "stop_reason": cur_report.get("stop_reason"),
        "rows": [{"oid": oid,
                  "tail": oid[len("1.3.6.1.2.1.17.7.1.4.2.1.4."):]}
                 for oid, _v in cur_rows],
    }
    print(f"current egress walk: {len(cur_rows)} rows, completed={cur_report.get('completed')}")
    print("current tails:", [r["tail"] for r in result["current"]["rows"]])

    rows, report = await walk_column(
        creds, userdata, f"{BASE}.1", method="next", timeout=60.0, row_cap=64)
    names = []
    for oid, value in rows:
        tail = oid[len(f"{BASE}.1."):] if oid.startswith(f"{BASE}.1.") else oid
        names.append({"index": tail, "repr": repr(value)})
    result["walk"] = {
        "count": len(rows),
        "completed": report.get("completed"),
        "stop_reason": report.get("stop_reason"),
        "rows": names,
    }
    print(f"walk name column: {len(rows)} rows, completed={report.get('completed')}, "
          f"stop={report.get('stop_reason')}")
    print("indices:", [n["index"] for n in names])

    EVID.parent.mkdir(parents=True, exist_ok=True)
    EVID.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence -> {EVID}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
