"""IP 范围的展开。批量登记靠它把 `a.b.c.d-e.f.g.h`、CIDR 或逗号列表变成 IP 列表。

只用标准库 `ipaddress`。§1.6 里没有 netaddr，而标准库已经覆盖了这里要用的两件事：
网段展开（`IPv4Network.num_addresses`）与范围计数（`IPv4Address` 的整数值）。
引入新依赖要动 `backend/requirements.txt` 与锁定的 wheel，为一个 IP 解析不值得。

**上限先算再展开，不要反过来。** `10.0.0.0/8` 有 16777216 个地址，先展开再数会先把
内存吃光才报错。§十八 那条「别拿一次截断的读取给设备定性」在这里的对应物是：
数量口径必须来自 `num_addresses` 与区间差，**不是** len(展开结果)。

**超限整单拒绝，不截断。** 截断出去的是哪一段没人知道，运维看结果时会以为整个段都扫过了。
"""

from __future__ import annotations

import ipaddress
import os

from netpulse.errors import ApiError

# 一次批量登记展开的上限。一期只纳管华为交换机，一个接入机房的设备量在这个量级内。
#
# 为什么不是 /24 的 256：批量登记是人在界面上点一下、单次只读的探测，每个不通的地址
# 都要等满 SNMP 超时。放太大只会让一次点击挂到分钟级，而枚举出来的绝大多数地址
# 本来就没有设备。要扫更大的段就分成多次提交。
SCAN_LIMIT = 128


def _managed_cidrs() -> list[str]:
    """`NETPULSE_MANAGED_CIDRS` 解析一次（§30.28 D4）：批量展开时每个地址都过
    `validate_managed_ip`，每次都读 env + 重新解析网段是浪费。"""
    return [part.strip() for part in
            os.environ.get("NETPULSE_MANAGED_CIDRS", "").split(",") if part.strip()]


def validate_managed_ip(value: str, cidrs: list[str] | None = None) -> str:
    """登记交换机管理 IP 的公共判据（2026-11-05 B2-3，H-07）。

    拒绝 loopback / link-local（含 169.254.169.254）/ multicast / reserved /
    unspecified 与非法格式。**不禁止私网**：本项目纳管的 77 台交换机全是内网
    地址，交换机登记要走「可选白名单网段」而不是「禁止私网」——与 webhook
    的判据刻意不同，别复用成一个函数。

    `NETPULSE_MANAGED_CIDRS`（逗号分隔）可选：配了才要求地址落在白名单网段内；
    未配置时保持现状，避免因缺配置把现网 77 台全挡掉。

    `cidrs` 缺省现读 env（单次校验的场景）；批量展开时由调用方解析一次传入，
    避免每个地址都重读 env 重解析网段。
    """
    try:
        addr = ipaddress.ip_address(str(value).strip())
    except (ValueError, AttributeError) as exc:
        raise ApiError(400, "ip_address") from exc
    if (addr.is_loopback or addr.is_link_local or addr.is_multicast
            or addr.is_reserved or addr.is_unspecified):
        raise ApiError(400, "ip_address")
    cidrs = _managed_cidrs() if cidrs is None else cidrs
    if cidrs:
        for cidr in cidrs:
            try:
                if addr in ipaddress.ip_network(cidr, strict=False):
                    break
            except ValueError:
                continue
        else:
            raise ApiError(400, "ip_address_not_managed")
    return str(addr)


def _bounds(token: str) -> tuple[int, int]:
    """一个片段 -> 闭区间 (起始序号, 结束序号)。只认 IPv4。"""
    token = token.strip()
    if not token:
        raise ApiError(400, "ip_range")
    if "-" in token:
        head, _, tail = token.partition("-")
        try:
            start = int(ipaddress.IPv4Address(head.strip()))
            end = int(ipaddress.IPv4Address(tail.strip()))
        except ValueError as exc:
            raise ApiError(400, "ip_range") from exc
        # 反着写（10.1.1.60-10.1.1.1）是常见笔误。交换而不是报错——
        # 报错了运维得回头再想一遍是哪里写错，交换了结果还是他想要的那一段。
        if start > end:
            start, end = end, start
        return start, end
    if "/" in token:
        try:
            # strict=False：允许 `10.1.1.37/24` 这种带主机位的写法，运维常常直接粘过来。
            net = ipaddress.IPv4Network(token, strict=False)
        except ValueError as exc:
            raise ApiError(400, "ip_range") from exc
        return int(net.network_address), int(net.broadcast_address)
    try:
        single = int(ipaddress.IPv4Address(token))
    except ValueError as exc:
        raise ApiError(400, "ip_range") from exc
    return single, single


def _split(text: str) -> list[tuple[int, int]]:
    if not isinstance(text, str) or not text.strip():
        raise ApiError(400, "ip_range")
    # 顿号、逗号、分号都收：中文输入法下打出来的分隔符常常是顿号
    for separator in ("，", "、", ";", "；", " "):
        text = text.replace(separator, ",")
    tokens = [token for token in text.split(",") if token.strip()]
    if not tokens:
        raise ApiError(400, "ip_range")
    return [_bounds(token) for token in tokens]


def expand_ip_range(text: str, limit: int = SCAN_LIMIT) -> list[str]:
    """展开成去重后的 IP 字符串列表，**保持输入顺序**。

    去重用 dict.fromkeys：同一个地址既写成 CIDR 又写成单点时只探一次，
    但保序——结果表里每一行对应扫描时发出的那一个请求，顺序对了才查得动问题。
    """
    segments = _split(text)
    total = sum(end - start + 1 for start, end in segments)
    if total > limit:
        # 报出真实数量与上限。写死一句「范围太大」的话，运维不知道要拆成几次。
        raise ApiError(400, "ip_range", {"count": total, "limit": limit})

    # 白名单网段解析一次，复用给每个地址（§30.28 D4）：`validate_managed_ip`
    # 缺省每个地址重读 env 重解析网段，批量展开时这是无谓的重复。
    cidrs = _managed_cidrs()
    ordered: dict[str, None] = {}
    for start, end in segments:
        for value in range(start, end + 1):
            # B2-3：CIDR 展开出来的**每一个**地址都过同一判据。
            # 只校验用户手写的那一段是不够的——`10.0.0.0/8` 里含 loopback 之外的
            # 保留段，批量探测会拿它们当设备去连。
            ordered.setdefault(
                validate_managed_ip(str(ipaddress.IPv4Address(value)), cidrs=cidrs),
                None)
    return list(ordered)
