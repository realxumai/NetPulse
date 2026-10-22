r"""dump S2700（V100R006C05）三台的 ENTITY-MIB 行明细，判据为何选不中。纯 SNMP 只读。

在 `probe_s2700_serial.py` 的结论基础上（walk 全部 completed、
`parse_entity_serial -> None`）把四列按 index 拼成表打印：
descr / class / serial / contained_in，外加「按三条件交集哪一条没过」的逐行标注。

关键待判：
- 有没有 `class == 3 (chassis)` 的行？
- 根行（`contained_in == 0`）的 class 与 serial 各是什么？
- serial 列里有没有**真正的 ESN**（12/19 位字母数字），还是只有厂商名 / 空串？
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy.orm import Session  # noqa: E402

import netpulse.dm_dialect  # noqa: E402,F401
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402

TARGETS = ("192.127.241.21", "192.127.241.22", "192.127.241.25")   # 三台同固件

COLS = {
    "descr":          "1.3.6.1.2.1.47.1.1.1.1.2",
    "class":          "1.3.6.1.2.1.47.1.1.1.1.5",
    "contained_in":   "1.3.6.1.2.1.47.1.1.1.1.4",
    "serial":         "1.3.6.1.2.1.47.1.1.1.1.11",
}
# RFC 4133 §3.1 entPhysicalClass 枚举（vendor/mibs/huawei/ENTITY-MIB L1387-1399 原文核）：
# other=1 unknown=2 chassis=3 backplane=4 container=5 powerSupply=6 fan=7
# sensor=8 module=9 port=10 stack=11（**与 RFC 2737 旧枚举不同，4/5/9/10 不是
# module/port/slot/powerSupply——凭印象抄旧枚举会把标签全标错**）
CLASS_RFC = {1: "other", 2: "unknown", 3: "chassis", 4: "backplane",
             5: "container", 6: "powerSupply", 7: "fan", 8: "sensor",
             9: "module", 10: "port", 11: "stack"}


async def walk_col(credentials, userdata, base: str) -> dict[str, str] | None:
    # 外层 wait_for 必须 > snmp_timeout × (1+retries)，否则传输层重试没机会发出去
    # （4.0 == 4.0 时实测第一包一丢就被外层掐掉，requests=0）。
    rows, report = await walk_column(
        credentials, userdata, base, method="bulk",
        timeout=12.0, snmp_timeout=4.0, snmp_retries=1)
    if not report.get("completed"):
        print(f"  ⚠ 列 {base} 未走完: stop={report.get('stop_reason')} "
              f"error={report.get('error')!r}（本轮跳过该列）")
        return None
    return {oid.rsplit(".", 1)[1]: str(value) for oid, value in rows}


async def dump_one(row: Switch, keys) -> None:
    from netpulse.services import _probe_credentials

    credentials = _probe_credentials(keys, row)
    userdata = _userdata(credentials)
    print(f"\n=== id={row.id} {row.name} {row.ip_address} "
          f"{row.model} / {row.firmware_version} ===")
    per: dict[str, dict[str, str] | None] = {}
    for name, base in COLS.items():
        per[name] = await walk_col(credentials, userdata, base)
    if per["class"] is None or per["contained_in"] is None:
        print("  class / contained_in 列缺失，无法判读，跳过该台")
        return
    indexes = sorted(set().union(*(set(v) for v in per.values() if v)),
                     key=lambda x: int(x))
    print(f"{'index':>12} {'class':<10} {'c-in':<6} {'serial':<24} descr")
    for idx in indexes:
        cls_raw = per["class"].get(idx) if per["class"] else None
        cls = (f"{cls_raw}({CLASS_RFC.get(int(cls_raw), '?')})"
               if cls_raw and cls_raw.isdigit() else repr(cls_raw))
        c_in = per["contained_in"].get(idx, "-") if per["contained_in"] else "-"
        serial = per["serial"].get(idx, "-") if per["serial"] else "-"
        descr = per["descr"].get(idx, "-") if per["descr"] else "-"
        flags = []
        if cls_raw and cls_raw.isdigit() and int(cls_raw) == 3:
            flags.append("CHASSIS")
        if c_in == "0":
            flags.append("ROOT")
        print(f"{idx:>12} {cls:<10} {c_in:<6} {serial!r:<24} {descr!r} "
              + " ".join(flags))


def main() -> int:
    keys = load_keys(load_master().decode("ascii"))
    engine = make_engine(load_password())
    with Session(engine) as session:
        rows = (session.query(Switch)
                .filter(Switch.ip_address.in_(TARGETS))
                .order_by(Switch.ip_address).all())
        for row in rows:
            asyncio.run(dump_one(row, keys))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
