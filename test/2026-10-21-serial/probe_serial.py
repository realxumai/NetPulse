r"""一次性只读探针：现场华为交换机的 ENTITY-MIB 序列号数据形态。

**纯 SNMP 只读 walk，不开 SSH，不发任何配置，不 `save`。**

要回答的问题：
1. `entPhysicalClass`（1.3.6.1.2.1.47.1.1.1.1.5，RFC 4133 §3.1 核实）在华为 VRP
   与 CE（YunShan OS）上各有多少行？整机那行的 class 是 chassis(3) 还是 stack(11)？
2. `entPhysicalSerialNum`（...1.11）里哪一行是整机 ESN？
   —— 判据候选：NetBox snmp-discovery 的「chassis 行」、SNMP::Info
   `entity_derived_serial` 的「无父或 chassis 行」。两个参照都说**部件行的
   序列号永不是设备自身序列号，绝不能选**。
3. 407（V600R023C00SPC500，CE / YunShan OS 非 VRP）有没有 entPhysicalTable？
   —— 没有就走「留空不猜」，与 NetBox 文档描述的两种空形态之一对应。

walk 一律走 `netpulse.snmp_walk.walk_column`（AGENTS：SNMP walk 只有一份实现）。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.collect_columns import encode_varbind  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402

# OID 全部对着 RFC 4133（ENTITY-MIB v3）原文核过：
#   entityMIB ::= { mib-2 47 }，entityPhysical ::= { entityMIBObjects 1 }，
#   entPhysicalTable ::= { entityPhysical 1 }，entPhysicalEntry ::= { entPhysicalTable 1 }，
#   entPhysicalDescr {2} / entPhysicalContainedIn {4} / entPhysicalClass {5} /
#   entPhysicalSerialNum {11}。
COLUMNS = (
    ("ent_descr", "1.3.6.1.2.1.47.1.1.1.1.2"),
    ("ent_contained_in", "1.3.6.1.2.1.47.1.1.1.1.4"),
    ("ent_class", "1.3.6.1.2.1.47.1.1.1.1.5"),
    ("ent_serial", "1.3.6.1.2.1.47.1.1.1.1.11"),
)

# 挑几台不同固件 / 形态的：VRP 新旧固件各一，CE（非 VRP）一台，写实验机一台。
SWITCH_IDS = (111, 2815, 3172, 407)

DIR = Path(__file__).resolve().parent


async def walk_one(credentials: dict, base: str) -> dict:
    userdata = _userdata(credentials)
    sink: list[tuple[str, object]] = []

    def capture(oid, value, sink=sink):
        sink.append((str(oid), value))

    try:
        _rows, report = await walk_column(
            credentials, userdata, base, method="bulk", row_sink=capture,
        )
    except Exception as exc:  # noqa: BLE001
        return {"oid_base": base, "completed": False, "stop_reason": "error",
                "error": f"{type(exc).__name__}: {exc}", "values": []}
    return {
        "oid_base": base,
        "completed": bool(report.get("completed")),
        "stop_reason": report.get("stop_reason"),
        "error": report.get("error"),
        "values": [{"oid": oid, **encode_varbind(value)} for oid, value in sink],
    }


def _tail_values(column: dict) -> dict[str, dict]:
    base = column["oid_base"]
    out: dict[str, dict] = {}
    for item in column.get("values") or []:
        oid = str(item.get("oid", ""))
        if oid.startswith(base + "."):
            out[oid[len(base) + 1:]] = item
    return out


def _text(value: dict) -> str:
    if value.get("hex"):
        raw = bytes.fromhex(value["hex"])
        for encoding in ("utf-8", "gbk"):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw.decode("latin-1")
    if "text" in value:
        return str(value["text"])
    if value.get("int") is not None:
        return str(value["int"])
    return "" if value.get("str") is None else str(value["str"])


def summarize(blob: dict) -> dict:
    """按 index 配对四列，标出「整机候选行」。"""
    cols = {name: _tail_values(blob[name]) for name, _ in COLUMNS}
    indexes = sorted(set().union(*(set(v) for v in cols.values())) or set(),
                     key=lambda x: (len(x), x))
    rows = []
    for idx in indexes:
        klass = _text(cols["ent_class"].get(idx, {"int": None})) or None
        rows.append({
            "index": idx,
            "class": klass,
            "class_name": {"1": "other", "2": "unknown", "3": "chassis",
                           "4": "backplane", "5": "container", "6": "powerSupply",
                           "7": "fan", "8": "sensor", "9": "module", "10": "port",
                           "11": "stack", "12": "cpu"}.get(str(klass), "?"),
            "contained_in": _text(cols["ent_contained_in"].get(idx, {"int": None})) or None,
            "descr": _text(cols["ent_descr"].get(idx, {"text": ""})),
            "serial": _text(cols["ent_serial"].get(idx, {"text": ""})),
        })
    # SNMP::Info 判据：无父（entPhysicalContainedIn == 0）或 class == chassis。
    # NetBox 判据：chassis 行。两者重叠处取值最稳。
    candidates = [r for r in rows
                  if r["class"] == "3" and (r["serial"] or "").strip()]
    root_candidates = [r for r in rows
                       if str(r["contained_in"]) in ("0", "1")
                       and (r["serial"] or "").strip()]
    return {
        "rows": rows,
        "chassis_serial": candidates[0]["serial"] if candidates else None,
        "root_serial": root_candidates[0]["serial"] if root_candidates else None,
        "completed": {name: bool(blob[name].get("completed"))
                      for name, _ in COLUMNS},
        "stop_reason": {name: blob[name].get("stop_reason") for name, _ in COLUMNS},
    }


async def probe_switch(switch: Switch, credentials: dict) -> dict:
    out: dict = {"id": int(switch.id), "name": switch.name,
                 "ip": switch.ip_address, "firmware": switch.firmware_version,
                 "model": switch.model, "columns": {}}
    for name, base in COLUMNS:
        out["columns"][name] = await walk_one(credentials, base)
    out.update(summarize(out["columns"]))
    return out


async def main() -> int:
    keys = load_keys(load_master().decode("ascii"))
    engine = make_engine(load_password())
    result: dict = {"date": "2026-10-21", "switches": []}
    with Session(engine) as session:
        for sid in SWITCH_IDS:
            switch = session.get(Switch, sid)
            if switch is None:
                result["switches"].append({"id": sid, "missing": True})
                print(f"[SKIP] id={sid} 不在库里", flush=True)
                continue
            credentials = _probe_credentials(keys, switch)
            print(f"[....] id={sid} {switch.name} {switch.ip_address} "
                  f"{switch.firmware_version} 开始 walk 4 列", flush=True)
            item = await probe_switch(switch, credentials)
            result["switches"].append(item)
            print(f"[ OK ] id={sid} 行数 class={len(item['columns']['ent_class']['values'])} "
                  f"serial={len(item['columns']['ent_serial']['values'])} "
                  f"chassis_serial={item.get('chassis_serial')!r} "
                  f"root_serial={item.get('root_serial')!r}", flush=True)
            for row in item["rows"]:
                if (row["serial"] or "").strip():
                    print(f"        idx={row['index']:>4} class={row['class_name']:<12} "
                          f"contained_in={row['contained_in']!s:<5} serial={row['serial']!r} "
                          f"descr={row['descr'][:40]!r}", flush=True)
    with (DIR / "probe_serial.json").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    print("\n落档:", DIR / "probe_serial.json", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
