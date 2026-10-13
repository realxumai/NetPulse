"""钉死 GETBULK 截断的机制：第 4 个请求设备到底返回了什么。

已知：GETBULK 走 3 包 × 64 = 192 行后，第 4 个请求返回了子树外的 OID，
于是 walk 判定「到头了」；而 GETNEXT 从同一位置继续能再拿到 11 行。

要看的是：
  1. 第 4 个 GETBULK 请求的响应原文（起始游标 / 返回的 OID / varbind 数）
  2. 设备有没有回 error-status / error-index
  3. 复跑一次确认可重现（不是偶发）
  4. 换一个 max-repetitions（比如 25）看是不是也截断——用来区分
     「repetitions 处理有 bug」与「agent 有固定的表长度上限」
"""

import asyncio
import pathlib
import sys

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-13-measure-plan"
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata, _decode_l2mam_index  # noqa: E402
from netpulse.checks import L2MAM_DYN_FDB_PORT  # noqa: E402

BASE = L2MAM_DYN_FDB_PORT


async def bulk_walk_verbose(creds, reps, label):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd,
    )
    e = SnmpEngine()
    print(f"\n=== GETBULK max_repetitions={reps}（{label}）===")
    total = 0
    try:
        t = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=5, retries=1)
        cur = BASE
        for pkt in range(1, 12):
            ei, es, idx, vbs = await asyncio.wait_for(
                bulk_cmd(e, _userdata(creds), t, ContextData(), 0, reps,
                         ObjectType(ObjectIdentity(cur)), lexicographicMode=False),
                timeout=25)
            if ei or es or not vbs:
                print(f"  第{pkt}包  请求游标 {cur}")
                print(f"         error_indication={ei}  error_status={es.prettyPrint() if es else None}"
                      f"  error_index={idx}")
                print(f"         -> walk 终止")
                break
            first, last = str(vbs[0][0]), str(vbs[-1][0])
            inside = [str(o) for o, _ in vbs if str(o).startswith(BASE + ".")]
            print(f"  第{pkt}包  请求游标 {cur[-30:]}")
            print(f"         返回 {len(vbs)} 个 varbind，其中落在表内 {len(inside)} 个")
            print(f"         首个 OID {first[-34:]}")
            print(f"         末个 OID {last[-34:]}")
            if len(inside) < len(vbs):
                print(f"         ⚠ 有 {len(vbs) - len(inside)} 个落在表外，"
                      f"walk 会在这里判定到头")
            if not inside:
                print("         ⚠ 本包一个表内 varbind 都没有 -> 立即终止")
                break
            total += len(inside)
            cur = last
        print(f"  合计取到 {total} 行")
        return total
    finally:
        e.close_dispatcher()


async def next_count(creds):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    e = SnmpEngine(); n = 0
    try:
        t = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=5, retries=1)
        cur = BASE
        while n < 20000:
            ei, es, _i, vbs = await asyncio.wait_for(
                next_cmd(e, _userdata(creds), t, ContextData(),
                         ObjectType(ObjectIdentity(cur))), timeout=15)
            if ei or es or not vbs:
                break
            last = str(vbs[0][0])
            if not last.startswith(BASE + "."):
                break
            n += 1
            cur = last
    finally:
        e.close_dispatcher()
    return n


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == 407)).one()
        creds = _probe_credentials(keys, sw)

    truth = asyncio.run(next_count(creds))
    print(f"GETNEXT 全量（基准）：{truth} 行")

    for reps, label in ((64, "常规"), (25, "小批量"), (10, "更小"), (64, "复跑确认可重现")):
        asyncio.run(bulk_walk_verbose(creds, reps, label))

    print(f"\n{'='*70}")
    print(f"GETNEXT 基准 {truth} 行；GETBULK 各种 max_repetitions 都取不到那么多。")
    print("若换任何 reps 都截断，说明**不是 repetitions 参数处理的问题**，")
    print("而是 agent 在这张表上的 GETBULK 实现本身不完整（提前声称到底）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
