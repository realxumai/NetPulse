"""MAC 采集口。单台取数：按 §4.3 的四级阶梯走，返回「MAC -> 端口」的原始行。

## 这里为什么不再是空壳（2026-10-16）

`gap-list` 的 C2 与 §15.1 的对账都已完成（`hwdbDynFdbTable` 与 CLI 一致率 99.5%），
所以旧守卫里那句「§15.1 尚未用华为样本对账，不发起 SNMP」**理由已经不成立**。
一期不采集这件事**改由 `SNMP_COLLECT_ENABLED` 决定**（见 `collect_shell`），
不再由本模块抛异常决定——**开关和实现是两件事，混在一起就没法分别验证**。

## 取数阶梯（V7 §4.3.1）四级，只有三级走 SNMP

    ① QBRIDGE dot1qTpFdbPort   ② 私有 L2MAM（2011 / 56813 两棵）   ③ BRIDGE dot1dTpFdbPort   ④ CLI

**逐级「要求有行」**，0 行不算命中——否则会拿到一次「成功但 0 行」，
被 §4.3 的空表语义当成「这台交换机没有 MAC」，再按 §4.5 把在线终端静默打成离线。

## 三条实测得来的事实，不是照 RFC 推的

1. **`dot1dTpFdbPort` 的索引是纯 MAC6（6 段），端口不在索引里。**
   **与 RFC 1493 不同**（RFC 说索引 = `dot1dFdbPort` + `dot1dFdbAddress`，共 7 段）。
   真机三台逐值对拍：406 / 820 / 405 的段数分布都是 `{6: 全部}`，无一例外。
2. **它的值是桥端口号**，要经 `dot1dBasePortIfIndex` 映射成 ifIndex；
   而私有表的 `hwDynFdbPort` **值本来就是 ifIndex，不需要映射**——
   这就是 `mac_source` 要分 `snmp` 与 `snmp_l2mam` 的原因（§4.3.4）。
3. **Q-BRIDGE 那一列的索引布局无法验证**：这批固件上恒 0 行（A1 已定性为「表在但空」）。
   所以第①级**只能判有没有行**；**若它真命中而我们解不出索引，必须显式报错，
   不能静默跳过**——静默跳过会让人以为「表是空的」。

## 残表（`completed=False`）一律当失败，且**不退到下一级**

残表不是「这一级没有」，是「这一级没读完」。退到下一级会把
「设备少报了 N 条 MAC」变成「换条路又读到了 N 条」，掩盖掉真问题。

## 非法 MAC 跳过（E1）

`mac.normalize_mac` 是**抛 `ValueError`** 的，但采集循环要的是「跳过这一条继续」。
一条坏索引不该把整轮采集打成失败——那会把一台正常的交换机记成采集失败，
进而让指向它的所有台账行推进 `miss_rounds`。**跳过必须计数并往外带。**
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from netpulse.checks import (
    BRIDGE_FDB_PORT,
    L2MAM_FDB_PORTS,
    MAC_SOURCES_VIA_SNMP,
    MAC_SOURCE_UNKNOWN,
    QBRIDGE_FDB_PORT,
)

# 桥端口号 -> ifIndex。**与 FDB 列不是同一张表**，标准表路径必须单独读它。
BRIDGE_BASE_PORT_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"   # dot1dBasePortIfIndex
DOT1D_BASE_PORT = "1.3.6.1.2.1.17.1.4.1.1"           # dot1dBasePort（索引=桥端口）

# 阶梯。**标签里的序号与 V7 §4.3.1 一致**，日志与告警里都靠它定位。
TIERS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("① Q-BRIDGE", (QBRIDGE_FDB_PORT,), "qbridge"),
    ("② 私有 L2MAM", tuple(L2MAM_FDB_PORTS), "l2mam"),
    ("③ BRIDGE 兜底", (BRIDGE_FDB_PORT,), "bridge"),
)

# 私有表的索引布局解码器**不在这里重写**（AGENTS.md：walk 只有一份实现，解码同理）——
# 但**不能在本模块顶层 import**：`mac_probe` 顶层反过来 import 本模块的
# `CollectionNotReady`，顶层互相 import 就是死锁。延迟到函数里，与下面 `probe()` 同款。
def _decode_l2mam(tail: str):
    from netpulse.mac_probe import _decode_l2mam_index

    decoded = _decode_l2mam_index(tail)
    if decoded is None:
        return None, None
    return decoded[0], decoded[1]


class CollectionNotReady(Exception):
    """前置条件没满足（探测未做、该固件未过 CLI 门槛），**不是采集失败**。"""


class CollectionFailed(Exception):
    """这一台采集失败。**不得**用它表达「换条路再试试」。

    带 `detail` 是因为 `walk_column` 的三种失败长得一模一样（§4.3.3）：
    「设备慢」记成 `error` 而不是 `timeout`，**定性前必须看原文**。
    """

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


@dataclass
class WalkResult:
    rows: list[dict] = field(default_factory=list)
    tier: str = ""
    column: str = ""
    skipped_rows: int = 0          # 解不出来的索引条数（E1）
    skipped_illegal_mac: int = 0   # 解得出但 MAC 本身不合法的条数
    seconds: float = 0.0


# --------------------------------------------------------------------------- 索引解码
def decode_bridge_index(tail: str) -> str | None:
    """`dot1dTpFdbPort` 的索引 -> 小写冒号 MAC。**实测是纯 6 段**，见模块 docstring。

    **与 RFC 1493 不同**：RFC 说索引含 1 字节桥端口 + 6 字节 MAC。
    真机三台逐值对拍全是 6 段（406/820/405，342/266/332 行，零例外），
    所以这里**只接受 6 段**——写成 7 段会让每一条都解不出来，且不报错。
    """
    seg = tail.split(".")
    if len(seg) != 6:
        return None
    try:
        octets = [int(part) for part in seg]
    except ValueError:
        return None
    if any(not 0 <= o <= 255 for o in octets):
        return None
    return ":".join(f"{o:02x}" for o in octets)


def decode_qbridge_index(tail: str):
    """`dot1qTpFdbPort` 的索引。**本批固件上无法验证**（恒 0 行，A1 已定性）。

    RFC 2863 说索引 = `dot1qFdbId` + `dot1qFdbAddress`（VLAN + MAC6）。
    **但没有一台设备供这一列的行**，所以这个布局是**未经实测的**——
    真命中时若解不出，下面会抛错而不是静默跳过（理由见模块 docstring）。
    """
    seg = tail.split(".")
    if len(seg) != 7:
        return None, None
    try:
        vlan = int(seg[0])
        octets = [int(part) for part in seg[1:]]
    except ValueError:
        return None, None
    if any(not 0 <= o <= 255 for o in octets):
        return None, None
    return ":".join(f"{o:02x}" for o in octets), vlan


# --------------------------------------------------------------------------- 主体
class MacSource:
    """单台 MAC 取数。**不结算、不碰 `miss_rounds`、不刷新 `last_collect_time`**。

    那三件事属于 worker 与结算层（AGENTS.md 的不可回退约束第一条）。
    本模块的职责只有一条：**要么给出这一轮的完整成功表，要么说清为什么失败。**
    """

    def walk(
        self,
        switch_id: int,
        *,
        credentials: dict,
        mac_source: str = MAC_SOURCE_UNKNOWN,
        method: str = "bulk",
        walk_fn=None,
    ) -> WalkResult:
        """按阶梯取数。

        `walk_fn` 与 `netpulse.snmp_walk.walk_column` **同签名**，
        默认就是它；测试注入假的。**不在这里重写一份 walk**（AGENTS.md 铁律）。
        """
        if mac_source not in MAC_SOURCES_VIA_SNMP:
            # cli / unknown 都走这里。**不是失败，是这台还没确定走哪条路**。
            raise CollectionNotReady(
                f"mac_source={mac_source!r} 不走 SNMP。"
                f"CLI 只解析已经拿到的原文，且固件必须在已过门槛的清单里")
        return asyncio.run(self._walk(switch_id, credentials, mac_source, method,
                                      walk_fn or _default_walk_fn))

    async def _walk(self, switch_id, credentials, mac_source, method, walk_fn) -> WalkResult:
        from netpulse.mac_probe import _userdata
        from netpulse.snmp_walk import open_engine, supports_engine

        userdata = _userdata(credentials)
        result = WalkResult()
        tiers = [t for t in TIERS
                 if not (mac_source == "snmp_l2mam" and t[2] != "l2mam")
                 and not (mac_source == "snmp" and t[2] == "l2mam")]
        # mac_source 已经指明了走哪一列，**不重走别的阶梯**——
        # 阶梯是**探测**（mac_probe）的职责，采集只按已定的路取数。
        #
        # **整轮共用一个 SnmpEngine（2026-11-04，容量第 1 步）**：阶梯 + 桥端口映射
        # 列原本每列各建一个引擎（635 ms/个），且这 635 ms 是纯 Python 构造，
        # 在 GIL 下与走表抢同一个核。改由这里统一持有、`walk_fn` 接受 `engine=`
        # 时才传（单测的假 walk 不接受）。
        with open_engine(supports_engine(walk_fn)) as engine:
            extra = {"engine": engine} if engine is not None else {}
            for label, bases, kind in tiers:
                for base in bases:
                    rows, report = await walk_fn(credentials, userdata, base,
                                                 method=method, **extra)
                    result.seconds += float(report.get("seconds", 0.0))
                    if not report.get("completed"):
                        # **残表当失败，且不退到下一级**（模块 docstring）
                        raise CollectionFailed(
                            "partial_walk",
                            f"{label} {base} stop_reason={report.get('stop_reason')} "
                            f"error={report.get('error')!r}")
                    if not rows:
                        continue                      # 0 行不算命中
                    result.tier, result.column = label, base
                    # **映射列必须在解码之前取好**：解码这一步是纯计算，
                    # 而 walk_fn 是异步的——把 await 混进解码里会让「解码」这个
                    # 纯函数没法单测，也让我第一版在同步函数里 await 协程直接崩。
                    bridge_map = (await self._bridge_map(walk_fn, credentials, userdata,
                                                          method, extra)) if kind == "bridge" else None
                    self._decode_rows(rows, base, kind, result, bridge_map)
                    return result
        raise CollectionFailed(
            "tier_exhausted",
            "三级 SNMP 阶梯都没有行（"
            + "；".join(f"{label}:{base} 0 行" for label, bases, _ in tiers
                        for base in bases)
            + "）。**不要把它当成空表**——空表语义会把在线终端打成离线")

    def _decode_rows(self, rows, base, kind, result: WalkResult, bridge_map) -> None:
        for oid, value in rows:
            tail = oid[len(base) + 1:] if oid.startswith(base + ".") else ""
            if not tail:
                result.skipped_rows += 1
                continue
            if kind == "l2mam":
                mac, vlan = _decode_l2mam(tail)
            elif kind == "bridge":
                mac, vlan = decode_bridge_index(tail), None
            else:
                mac, vlan = decode_qbridge_index(tail)
                if mac is None:
                    # **不能静默跳过**：这一列的索引布局**没被实测验证过**（恒 0 行）。
                    # 静默跳过会让人以为「表是空的」，而真机上一旦它有行，
                    # 结果就是「明明有 MAC 却一条都读不出来」。
                    raise CollectionFailed(
                        "qbridge_index_unknown",
                        f"{base} 的索引 {tail!r} 按 RFC 2863 解不出；"
                        f"**该列在本批固件上恒 0 行，布局未经实测**，"
                        f"这里不能静默跳过（见模块 docstring）")
            if mac is None:
                result.skipped_rows += 1      # E1：跳过这一条，不影响其余
                continue
            if not _mac_is_legal(mac):
                result.skipped_illegal_mac += 1
                continue
            if kind == "bridge":
                ifindex = bridge_map.get(str(value))
                if ifindex is None:
                    # **映射列查不到不是「跳过」**：那等于把这一台的一部分 MAC 悄悄丢掉，
                    # 而丢掉的那部分会被 §4.5 当成「终端离线」。
                    raise CollectionFailed(
                        "bridge_port_unmapped",
                        f"{base} 的桥端口 {value!r} 不在 "
                        f"{BRIDGE_BASE_PORT_IFINDEX} 里；**不能当 0 行跳过**")
            else:
                try:
                    ifindex = int(value)
                except (TypeError, ValueError):
                    result.skipped_rows += 1
                    continue
            result.rows.append({"mac": mac, "port_ifindex": ifindex,
                                "vlan": vlan, "from_tier": result.tier})

    async def _bridge_map(self, walk_fn, credentials, userdata, method,
                          extra: dict | None = None) -> dict[str, int]:
        rows, report = await walk_fn(credentials, userdata, BRIDGE_BASE_PORT_IFINDEX,
                                     method=method, **(extra or {}))
        if not report.get("completed"):
            raise CollectionFailed(
                "partial_walk",
                f"{BRIDGE_BASE_PORT_IFINDEX} stop_reason={report.get('stop_reason')} "
                f"error={report.get('error')!r}")
        # **key 必须是 base 之后的那一段（桥端口号），不是完整 OID**（2026-11-04 修）。
        # `walk_column` 返回的 oid 是**完整 OID**，而 `_decode_rows` 拿
        # `dot1dTpFdbPort` 的**值**（桥端口号）来查这张表。原来这里写成
        # `{tail: …}` 却把整个 oid 当 key，两边永远对不上 →
        # 每一条都落到 `bridge_port_unmapped`，整台按采集失败记。
        # 库里 77 台全是 `snmp_l2mam`（不走这条阶梯），所以这个缺陷一直没被踩到；
        # 只要有一台探测成 `snmp`，它就会 100% 失败，且报错文案像是设备的问题。
        prefix = BRIDGE_BASE_PORT_IFINDEX + "."
        return {str(oid)[len(prefix):]: int(value) for oid, value in rows
                if str(oid).startswith(prefix) and str(value).isdigit()}


def _mac_is_legal(mac: str) -> bool:
    """借用 `netpulse.mac` 的唯一判据，**不在这里重写一遍正则**。

    `normalize_mac` 会抛 `ValueError`，那正是「该跳过」的信号——
    直接用它抛不抛来判，避免两处正则走散。
    """
    from netpulse.mac import normalize_mac

    try:
        normalize_mac(mac)
    except ValueError:
        return False
    return True


async def _default_walk_fn(credentials, userdata, base, *, method="bulk", engine=None):
    """包一层，把 `walk_column` 的秒数也带进 report——`T_snmp` 口径要用它。

    `engine` 由 `MacSource._walk` 在同一个 ``asyncio.run`` 里共享进来；
    **从上层调用（不传）时仍是「一列一引擎」**，行为与本函数从前的版本一致。
    """
    from netpulse.snmp_walk import walk_column

    import time

    started = time.perf_counter()
    rows, report = await walk_column(credentials, userdata, base, method=method,
                                     engine=engine)
    report = dict(report)
    report.setdefault("seconds", round(time.perf_counter() - started, 3))
    return rows, report


def cli_fallback(text: str, firmware_version: str | None = None) -> list[dict]:
    """解析已经拿到的 `display mac-address`。不开 SSH。

    未给固件版本、或固件是 `V600R023C00SPC500`、或不在已过门槛的清单里，
    仍然 `CollectionNotReady`。过门槛的固件交给锁定版 ntc-templates。
    """
    from netpulse.cli_mac import parse_cli_mac

    return parse_cli_mac(text, firmware_version)


def probe_pending(switch_id: int) -> str:
    """这台设备当前该记的 mac_source 值。探测未实现时一律 unknown。"""
    return MAC_SOURCE_UNKNOWN


def probe(switch_id: int, credentials: dict) -> dict:
    """MAC 采集路径与型号的探测实现，见 netpulse.mac_probe。

    这里只做转发，是为了让 services 层不必知道实现细节。
    探测是否放行由调用方按 SNMP_PROBE_ENABLED 决定——**与管周期采集的
    SNMP_COLLECT_ENABLED 是两个开关**，理由见 collect_shell。
    """
    from netpulse.mac_probe import probe as _probe

    return _probe(switch_id, credentials)