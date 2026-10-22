r"""决定性实验：3172 对 GETBULK maxRepetitions 的响应阈值。纯 SNMP 只读，不发任何配置。

## 背景

同目录 `probe_3172_entity.py` 已经证明：3172（S5735S / V200R022C00SPC500）
的 ENTITY 子树**完全正常**——单发 GETNEXT / GETBULK rep=1 / rep=4 全部毫秒级返回，
视图裁剪、固件不实现、walk 机制坏掉三个假设都被证伪。

产品路径 `_read_serial` → `walk_column(method="bulk")` 用的是
**`DEFAULT_REPETITIONS = 64`**（`snmp_walk.py:61`，`_read_serial` 不传 repetitions）。
而 2026-10-21 的 probe_serial.json 里 3172 四列全 `timeout`（单包 15s 无响应）。

**当前假设：3172 对 maxRepetitions=64 的 GETBULK 不回包（小 repetitions 正常）。**
若成立，还顺带解释了 3172 的 `mac_source=unknown`——FDB 的 walk_column 同样是
GETBULK rep=64，Q-BRIDGE / L2MAM 两级全部无响应，逐级降级到 CLI 也失败后判 unknown。

## 实验设计

以 walk_column 的真实请求形态（cursor = 列 base，**不带 .0**，lexicographicMode=False）
在 3172 上从 64 往下扫 repetitions；111 上跑 rep=64 做对照（它昨晚产品路径读到了序列号）。

| reps | 3172 预期（假设成立时） | 111 预期 |
|---|---|---|
| 64 | 无响应 / 超时 | 秒回 64 行 |
| 32 / 16 / 8 / 4 / 2 / 1 | 逐级恢复正常 | —— |

若 rep=64 也秒回，则假设被证伪，回头看别的差异（凭证态、外层 timeout 等）。
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy.orm import Session  # noqa: E402

import netpulse.dm_dialect  # noqa: E402,F401 —— import 副作用注册 dm+dmPython 方言
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402

TIMEOUT = 6.0
RETRIES = 0
ENT_CLASS = "1.3.6.1.2.1.47.1.1.1.1.5"   # walk_column 的 cursor 形态：列 base，不带 .0
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"

CASES = (
    (3172, ENT_CLASS, (64, 32, 16, 8, 4, 2, 1)),
    (3172, IF_DESCR, (64, 32, 16, 8, 4, 2, 1)),
    (111, ENT_CLASS, (64,)),
)


async def fire_bulk(creds, engine, transport, cursor: str, reps: int):
    """以 walk_column 的确切形态单发一次 GETBULK。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, bulk_cmd,
    )

    started = time.monotonic()
    try:
        ei, es, _i, vbs = await asyncio.wait_for(
            bulk_cmd(engine, creds, transport, ContextData(), 0, reps,
                     ObjectType(ObjectIdentity(cursor)),
                     lexicographicMode=False),
            timeout=TIMEOUT + 2)
    except asyncio.TimeoutError:
        return time.monotonic() - started, "外层 wait_for 超时", 0
    except OSError as exc:
        return time.monotonic() - started, f"{type(exc).__name__}: {exc}", 0
    elapsed = time.monotonic() - started
    note = str(ei) if ei else (f"errorStatus={es.prettyPrint()}" if es else "ok")
    return elapsed, note, len(list(vbs))


async def probe_one(switch_id: int, keys) -> None:
    from pysnmp.hlapi.v3arch.asyncio import SnmpEngine, UdpTransportTarget

    engine = make_engine(load_password())
    with Session(engine) as session:
        row = session.get(Switch, switch_id)
        credentials = _probe_credentials(keys, row)
    creds = _userdata(credentials)
    snmp_engine = SnmpEngine()
    transport = await UdpTransportTarget.create(
        (credentials["ip_address"], 161), timeout=TIMEOUT, retries=RETRIES)
    print(f"\n=== id={switch_id} {row.name} {row.ip_address} ===")
    for cursor, reps_seq in ((c, s) for cid, c, s in CASES if cid == switch_id):
        for reps in reps_seq:
            elapsed, note, count = await fire_bulk(
                creds, snmp_engine, transport, cursor, reps)
            print(f"  GETBULK {cursor} rep={reps:<3} {elapsed:6.2f}s  "
                  f"{count:>3} varbinds  {note}")


def main() -> int:
    keys = load_keys(load_master().decode("ascii"))
    for switch_id in (3172, 111):
        asyncio.run(probe_one(switch_id, keys))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
