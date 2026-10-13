"""按列 walk 的唯一实现。见 V7 §4.3.1。

**为什么单独抽一个模块**：之前各处探测脚本各写一份 walk，行为不一致，
已经被坑过好几次（同一个 ``asyncio.run`` 里连走多张表后续全 0、
MAC 归一化没做、跨列响应被当成到头）。取数只有一个实现，才谈得上「逐表选方式」。

## 跨列响应：GETBULK 的一个真实陷阱

现场 YunShan / V600R023C00SPC500（407）的 ``hwdbDynFdbPort`` 在 GETBULK 下
会出现这种响应（实测，`max_repetitions=64` 的第 4 包）::

    第 4 包  返回 64 个 varbind，其中落在目标列的只有 13 个
            首个 OID …3.1.4.252.159.253.131.186.6.179.0    <- 列 4
            末个 OID …3.1.8.188.94.51.9.135.86.179.0      <- 列 8

agent 把**下一个列**的条目混进了同一个响应。按 RFC 3416，GETBULK 的响应应当限于
请求所给 OID 及其后继；「后继」在字典序上确实会走到下一列，所以这条更像是
**实现不完整**而不是严格违规——但无论怎么解释，客户端都必须能扛住。

天真的写法（「用整包最后一个 varbind 当游标，末个不在前缀内就 break」）在这里
会把同一包里那 13 行一起丢掉：该表 205 行被读成 192 行，少了 13 行，
看起来就像「设备少报了 13 条 MAC」。

**正确算法**：

1. 从响应里挑出**落在目标列**的 varbind；
2. 用其中**最后一个**的 OID 作下一包游标；
3. **只有整包一个目标列的 varbind 都没有**时，才判定到头。

GETNEXT 一次只返回一个 varbind，天然不受影响，所以现有走 GETNEXT 的代码是对的——
只是慢 3 到 6 倍。**要用 GETBULK 提速就必须走这个模块。**
"""

from __future__ import annotations

import asyncio
from typing import Iterable

# GETBULK 单次请求的 varbind 上限。现场 64 够用；报文过大时设备会自己截断。
DEFAULT_REPETITIONS = 64

# 防御上限：任何表都不该超过这么多行。触顶说明表选错了或设备在绕圈。
DEFAULT_ROW_CAP = 20000


def split_by_column(varbinds: Iterable, base: str) -> list[tuple[str, str]]:
    """从一次响应里挑出落在目标列的 (oid, value)，按响应原序保留。"""
    prefix = base + "."
    return [(str(o), str(v)) for o, v in varbinds if str(o).startswith(prefix)]


async def walk_column(credentials, userdata, base: str, *, method: str = "bulk",
                      port: int = 161, timeout: float = 15.0,
                      repetitions: int = DEFAULT_REPETITIONS,
                      row_cap: int = DEFAULT_ROW_CAP):
    """按列走完一张表。``userdata`` 是 ``mac_probe._userdata(credentials)`` 的结果。

    返回 ``(rows, crossed_packets)``：

    - ``rows`` 是 ``[(oid, value)]``，全部落在 ``base`` 这一列
    - ``crossed_packets`` 是「响应里混进了别的列」的包数，**正常应当是 0**。
      非 0 说明设备的 GETBULK 实现不完整，界面上应当提示而不是静默吞掉。

    ``method`` 取 ``"bulk"`` 或 ``"next"``。**按表选，不要全局一个开关**——
    现场实测逐表逐设备都不同（见 NOTES 2026-10-13）。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd, next_cmd,
    )

    if method not in ("bulk", "next"):
        raise ValueError(f"method 只能是 bulk / next，收到 {method!r}")

    engine = SnmpEngine()
    rows: list[tuple[str, str]] = []
    crossed = 0
    try:
        transport = await UdpTransportTarget.create(
            (credentials["ip_address"], port), timeout=4, retries=1)
        ctx = ContextData()
        creds = userdata
        cursor = base
        while len(rows) < row_cap:
            try:
                if method == "bulk":
                    ei, es, _i, vbs = await asyncio.wait_for(
                        bulk_cmd(engine, creds, transport, ctx, 0, repetitions,
                                 ObjectType(ObjectIdentity(cursor)),
                                 lexicographicMode=False),
                        timeout=timeout)
                else:
                    ei, es, _i, vbs = await asyncio.wait_for(
                        next_cmd(engine, creds, transport, ctx,
                                 ObjectType(ObjectIdentity(cursor))),
                        timeout=timeout)
            except asyncio.TimeoutError:
                break
            if ei or es or not vbs:
                break
            inside = split_by_column(vbs, base)
            if len(inside) < len(vbs):
                crossed += 1
            if not inside:
                break                      # 整包都没有目标列 -> 真的到头了
            rows.extend(inside)
            cursor = inside[-1][0]
        return rows, crossed
    finally:
        engine.close_dispatcher()
