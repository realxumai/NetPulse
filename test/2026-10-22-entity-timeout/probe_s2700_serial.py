r"""诊断 .21 / .22 / .25 三台（S2700 / V100R006C05）为何 `serial_number` 为空。

纯 SNMP 只读，不发任何配置、不 `save`。API 形态照 `snmp_walk.walk_column`
与 `mac_probe` 抄，不凭印象写。

## 背景

三台库里 `serial_number=None` 但 `firmware_version` 已回填（批量探测跑过，
说明 `_read_serial` 当时返回了 None）。三台同为 S2700-18TP/9TP-EI/SI、
V100R006C05——**老固件**。候选成因：

1. V100R006 **不实现 `entPhysicalTable`**（RFC 4133 是 2005 年的，低端老 VRP
   可能没实现）→ 成功空表 / noSuchObject，`_read_serial` 按纪律返回 None；
2. 47 子树被 SNMP 视图裁掉 → walk 超时；
3. 瞬时无响应（3172 那款，10-21 已证一次 timeout 只代表那几秒）。

## 分层设计

**A. 分层单发**（5 步，超时 5s / retries=0）：

| 步 | 命令 | 判读 |
|---|---|---|
| 1 | GET sysUpTime.0 | 标量通路对照 |
| 2 | GET entPhysicalClass.0 | 不存在的实例：**应当快速回 No Such Instance**；超时 = 子树不响应（候选 2） |
| 3 | GETNEXT entPhysicalClass.0 | 回 `…47.1.1.1.1.6.x` 有行 = 实现该表；回 **47 子树之外的 OID** = 47 没有行（候选 1） |
| 4 | GETBULK entPhysicalClass rep=4 | walk 形态对照 |
| 5 | GETNEXT entPhysicalSerialNum.0 | 直接看 serial 列第一行：有行 = 表有数据，问题在别处；跳子树 = serial 列无行 |

**B. 产品同参数 walk**：`walk_column` 三列（`method="bulk"`，
`snmp_timeout=max(1, 4/3)`、`retries=1`——与 `_read_serial` 完全一致），
打印每列 `completed` / `stop_reason` / `error` / 行数，再跑
`parse_entity_serial` 看判据结论。**这是「产品当时到底看到了什么」的原样复现。**
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy.orm import Session  # noqa: E402

import netpulse.dm_dialect  # noqa: E402,F401 —— import 副作用注册 dm+dmPython 方言
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import ENTITY_COLUMNS, _userdata  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402

TARGETS = ("192.127.241.21", "192.127.241.22", "192.127.241.25")

STEPS = (
    ("1 GET  sysUpTime.0",              "get",  "1.3.6.1.2.1.1.3.0"),
    ("2 GET  entPhysicalClass.0",       "get",  "1.3.6.1.2.1.47.1.1.1.1.5.0"),
    ("3 NEXT entPhysicalClass.0",       "next", "1.3.6.1.2.1.47.1.1.1.1.5.0"),
    ("4 BULK entPhysicalClass rep=4",   "bulk", "1.3.6.1.2.1.47.1.1.1.1.5.0"),
    ("5 NEXT entPhysicalSerialNum.0",   "next", "1.3.6.1.2.1.47.1.1.1.1.11.0"),
)

TIMEOUT = 5.0


async def fire(kind: str, creds, engine, transport, oid: str):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, bulk_cmd, get_cmd, next_cmd,
    )

    ctx = ContextData()
    obj = ObjectType(ObjectIdentity(oid))
    started = time.monotonic()
    try:
        if kind == "get":
            coro = get_cmd(engine, creds, transport, ctx, obj)
        elif kind == "next":
            coro = next_cmd(engine, creds, transport, ctx, obj)
        else:
            coro = bulk_cmd(engine, creds, transport, ctx, 0, 4, obj,
                            lexicographicMode=False)
        ei, es, _i, vbs = await asyncio.wait_for(coro, timeout=TIMEOUT + 2)
    except asyncio.TimeoutError:
        return time.monotonic() - started, "外层 wait_for 超时", []
    except OSError as exc:
        return time.monotonic() - started, f"{type(exc).__name__}: {exc}", []
    elapsed = time.monotonic() - started
    note = str(ei) if ei else (f"errorStatus={es.prettyPrint()}" if es else "ok")
    texts = [f"{vb[0].prettyPrint()} = {vb[1].prettyPrint()[:70]}"
             for vb in list(vbs)[:4]]
    return elapsed, note, texts


async def probe_one(row: Switch, keys) -> None:
    from pysnmp.hlapi.v3arch.asyncio import SnmpEngine, UdpTransportTarget
    from netpulse.collect_columns import ColumnIncomplete, encode_varbind, parse_entity_serial
    from netpulse.snmp_walk import walk_column

    credentials = _probe_credentials(keys, row)
    print(f"\n=== id={row.id} {row.name} {row.ip_address} "
          f"{row.model} / {row.firmware_version} ===")
    creds = _userdata(credentials)
    snmp_engine = SnmpEngine()
    transport = await UdpTransportTarget.create(
        (credentials["ip_address"], 161), timeout=TIMEOUT, retries=0)
    print("-- A. 分层单发 --")
    for label, kind, oid in STEPS:
        elapsed, note, texts = await fire(kind, creds, snmp_engine, transport, oid)
        print(f"  {label:<34} {elapsed:6.2f}s  {note}")
        for text in texts:
            print(f"      {text}")
    snmp_engine.close_dispatcher()

    print("-- B. 产品同参数 walk 三列（_read_serial 的口径）--")
    userdata = _userdata(credentials)
    blob: dict = {}
    for name, base in ENTITY_COLUMNS:
        sink: list[tuple[str, object]] = []

        def capture(oid, value, sink=sink):
            sink.append((str(oid), value))

        _rows, report = await walk_column(
            credentials, userdata, base, method="bulk",
            timeout=1.34, snmp_timeout=1.34, snmp_retries=1,
            row_sink=capture,
        )
        blob[name] = {
            "oid_base": base,
            "completed": bool(report.get("completed")),
            "stop_reason": report.get("stop_reason"),
            # **照 `_read_serial` 抄 encode_varbind**——先前自写 `{"value": str()}`
            # 形态，_text/_int 解析不到任何值，三台恒 parse=None（第 10 次同款：
            # blob 形态没照产品抄，把探针 bug 显成了判据 bug）。
            "values": [{"oid": oid, **encode_varbind(value)} for oid, value in sink],
        }
        print(f"  {name:<18} completed={report.get('completed')!s:<5} "
              f"stop={report.get('stop_reason')!s:<15} rows={len(sink):<4} "
              f"error={report.get('error')!r}")
    # 产品口径：列残抛 ColumnIncomplete，`_read_serial` 里被 except 接住 → None。
    # 诊断脚本同样接住——裸跑会把「列残」显示成 traceback，与「判据选不中」分不开。
    try:
        result = parse_entity_serial(blob)
    except ColumnIncomplete as exc:
        result = f"<ColumnIncomplete: {exc.name} 列残 → 产品返回 None>"
    print(f"  parse_entity_serial -> {result!r}")


def main() -> int:
    keys = load_keys(load_master().decode("ascii"))
    engine = make_engine(load_password())
    with Session(engine) as session:
        rows = (session.query(Switch)
                .filter(Switch.ip_address.in_(TARGETS))
                .order_by(Switch.ip_address).all())
        for row in rows:
            asyncio.run(probe_one(row, keys))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
