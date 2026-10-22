r"""分层只读探针：3172 的 ENTITY 子树 timeout 到底卡在哪一层。纯 SNMP 只读，不发任何配置。

## 要回答的问题

2026-10-21 实测（`test/2026-10-21-serial/probe_serial.json`）：3172（S5735S /
V200R022C00SPC500，写实验机 `.27`）的 ENTITY 四列 walk **全部 `timeout`**
（单包 15s 无响应），而同一台的系统组 GET 是通的（探测链路 mac_source 判定正常走完）。
**「型号新取不到序列号」的归因还没钉死**——按 AGENTS 的纪律（先查探针、
排除法要排除每一个候选），timeout 至少有四个候选成因：

1. **SNMP 视图裁掉了 47 子树**——`snmp-agent community read X view Y` 的 Y 不含
   `1.3.6.1.2.1.47`，agent 对视图外的子树**不回任何包**，表现就是超时；
2. **固件 GETBULK 实现问题**——GETNEXT 通、GETBULK 不通；
3. **walk 层全局问题**——所有子树的 GETBULK/GETNEXT 都超时（探针或凭证层面）；
4. **探针问题**——本机到该设备 UDP 161 的通路只对小包 / 特定 PDU 类型有问题。

## 分层设计

每层配一个**正常子树对照**（ifDescr / dot1qTpFdbPort），三层各测两个子树：

| 步 | 命令 | 子树 | 判读 |
|---|---|---|---|
| 1 | GET sysUpTime.0 | system | 标量通路对照 |
| 2 | GET ifDescr.1 | interfaces | 正常子树实例 GET |
| 3 | GETNEXT ifDescr.1 | interfaces | GETNEXT 机制对照 |
| 4 | GETBULK ifDescr.1 rep=4 | interfaces | GETBULK 机制对照 |
| 5 | GET entPhysicalClass.0 | ENTITY | 不存在的实例：**应当快速回 No Such Instance**；超时 = 整棵子树不响应 |
| 6 | GETNEXT entPhysicalClass.0 | ENTITY | ENTITY 的 GETNEXT |
| 7 | GETBULK entPhysicalClass.0 rep=1 | ENTITY | ENTITY 的最小 GETBULK |
| 8 | GETNEXT dot1qTpFdbPort.0 | Q-BRIDGE | 回答「mac_source=unknown 是不是同款 timeout」 |

判读矩阵：
- 5 超时而 2 通 → **47 子树被视图裁掉或未实现**（不是 walk 机制问题）；
- 5 快速 No Such Instance、6 通、7 超时 → **固件 GETBULK 在 47 子树上的实现问题**；
- 4 超时 → walk 机制 / 凭证层面的问题（会与「3172 全网 unknown」的形态一致）。

API 调用形态照 `snmp_walk.walk_column` 与 `mac_probe._get_scalars` 抄，
不凭印象写（本仓库为此栽过六次）。对照台 111 一起跑——它的四列 walk 是通的，
两台并排就能看出 3172 差在哪一步。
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

TIMEOUT = 5.0
RETRIES = 0
SWITCH_IDS = (3172, 111)

STEPS = (
    ("1 GET  sysUpTime.0",            "get",  "1.3.6.1.2.1.1.3.0"),
    ("2 GET  ifDescr.1",              "get",  "1.3.6.1.2.1.2.2.1.2.1"),
    ("3 NEXT ifDescr.1",              "next", "1.3.6.1.2.1.2.2.1.2.1"),
    ("4 BULK ifDescr.1 rep=4",        "bulk", "1.3.6.1.2.1.2.2.1.2.1"),
    ("5 GET  entPhysicalClass.0",     "get",  "1.3.6.1.2.1.47.1.1.1.1.5.0"),
    ("6 NEXT entPhysicalClass.0",     "next", "1.3.6.1.2.1.47.1.1.1.1.5.0"),
    ("7 BULK entPhysicalClass.0 rep=1", "bulk", "1.3.6.1.2.1.47.1.1.1.1.5.0"),
    ("8 NEXT dot1qTpFdbPort.0",       "next", "1.3.6.1.2.1.17.7.1.2.2.1.2.0"),
)


async def _fire(kind: str, creds, transport, oid: str):
    """单发一次，返回 (耗时, err_indication, varbinds 前三个的文本)。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, bulk_cmd, get_cmd, next_cmd,
    )

    engine_ctx = ContextData()
    obj = ObjectType(ObjectIdentity(oid))
    started = time.monotonic()
    try:
        if kind == "get":
            coro = get_cmd(transport[0], creds, transport[1], engine_ctx, obj)
        elif kind == "next":
            coro = next_cmd(transport[0], creds, transport[1], engine_ctx, obj)
        else:
            coro = bulk_cmd(transport[0], creds, transport[1], engine_ctx,
                            0, 4, obj, lexicographicMode=False)
        ei, es, _i, vbs = await asyncio.wait_for(coro, timeout=TIMEOUT + 2)
    except asyncio.TimeoutError:
        return time.monotonic() - started, "外层 wait_for 超时", []
    except OSError as exc:
        return time.monotonic() - started, f"{type(exc).__name__}: {exc}", []
    elapsed = time.monotonic() - started
    note = str(ei) if ei else (f"errorStatus={es.prettyPrint()}" if es else "ok")
    texts = []
    for vb in list(vbs)[:3]:
        texts.append(f"{vb[0].prettyPrint()} = {vb[1].prettyPrint()[:60]}")
    return elapsed, note, texts


async def probe_one(switch_id: int, keys) -> None:
    from pysnmp.hlapi.v3arch.asyncio import SnmpEngine, UdpTransportTarget

    engine = make_engine(load_password())
    with Session(engine) as session:
        row = session.get(Switch, switch_id)
        credentials = _probe_credentials(keys, row)
    print(f"\n=== id={switch_id} {row.name} {row.ip_address} "
          f"snmp_version={credentials.get('snmp_version')} ===")
    creds = _userdata(credentials)
    transport = (SnmpEngine(), await UdpTransportTarget.create(
        (credentials["ip_address"], 161), timeout=TIMEOUT, retries=RETRIES))
    for label, kind, oid in STEPS:
        elapsed, note, texts = await _fire(kind, creds, transport, oid)
        print(f"  {label:<32} {elapsed:6.2f}s  {note}")
        for text in texts:
            print(f"      {text}")


def main() -> int:
    keys = load_keys(load_master().decode("ascii"))
    for switch_id in SWITCH_IDS:
        asyncio.run(probe_one(switch_id, keys))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
