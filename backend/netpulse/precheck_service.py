"""隔离 VLAN 预检（V7 §5.5）。

**只读设备，只写 `switch_ports` 的三列**：`precheck_status` / `precheck_time` /
`isolate_vlan_id`。不下任何写命令、不改 trunk、不调 §二十一。

## 三层结构（这样切是为了能离线测）

| 层 | 同步 / 异步 | 碰不碰 Session | 干什么 |
|---|---|---|---|
| `load_context()` | 同步 | 碰 | 装载库内事实：交换机、端口、候选远端、LLDP 邻接 |
| `evaluate()` | 异步 | **不碰** | 设备读取 + 路径 + 三态合成 |
| `persist()` | 同步 | 碰 | 写三列 + 审计行 |

`evaluate()` 不碰 Session 是刻意的：**异步函数里碰 ORM 属性可能触发同步 IO**
（`Session.commit()` 会把实例 expire 掉，之后读列会发 SELECT）。所以异步层
只吃普通 dict，凭证在 `load_context()` 阶段就解好放在内存里，**绝不进返回值**。

## 判据（§5.5 两条）

1. **本机看得到这个 VLAN**：`dot1qVlanStaticName.<vid>` 定点 GET。看不到 → `fail`。
2. **有远端终点时，最短上联每一跳都放行这个 VLAN**。

第 2 条的「每一跳」按**两端都查**执行，理由见 `_check_hops` 的注释：
只查路径方向的本端口会漏掉「对端口不放行」这一半，而那一半的失效后果
是**假通过**——终端被挪进一个上联其实不通的 VLAN，既没有三层也没有二层，
比 `shutdown` 还多绕一步。

## 「读不到」一律 `unknown`，不猜

- 远端交换机读不到 `dot1qVlanStaticName` → `unknown / remote_unread`。
  §5.5 明写「还有华为这次还没读完时，本条保持 `unknown`，不把未读当成没有」：
  漏读一台就可能漏掉一个持有该 VLAN 的远端终点，于是「只在本机隔离」这个
  `pass` 就是假的。
- 边上的端口不是 trunk、桥端口表没走完、GET 超时 → 各自的 `unknown`。
  **绝不把 `unknown` 折成 `pass`**，也绝不折成 `fail`（`fail` 会把路径判死、
  `isolate_vlan` 直接降级成 `shutdown`，一个分不清的读数不该有这种后果）。

## 范围：读全部在用华为

远端终点是「其他已纳管华为上含该 VLAN 的交换机」，所以本轮要对**每一台**
在用华为各做一次 `dot1qVlanStaticName.<vid>` 定点 GET。定点 GET 不到 1 秒，
但设备数是几十台量级，所以并发跑（`PRECHECK_CONCURRENCY`）。

**不缩小到「拓扑上连通的那些」**：LLDP 缺失的交换机本来就不在连通集合里，
把它算进「没有远端终点」就会得出假的 `pass`。宁可多读几台。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.checks import PRECHECK_TTL
from netpulse.errors import ApiError
from netpulse.models import AuditLog, LldpNeighbor, Switch, SwitchPort
from netpulse.trunk_path import uplink_plan, verdict_of_paths

# 远端终点的扫描并发度。定点 GET 各自独立，用不着串行。
PRECHECK_CONCURRENCY = 8

# 预检的单次 GET 外层预算。**必须大于 `snmp_timeout × (1 + retries)`**：
# `get_instance` 的外层 `wait_for` 一旦先到，就把传输层的重试机会砍掉了
# （实测 2887 / 2888 报「单包超过 15.0s 未返回」——外层 15 秒比
# 传输层的 8 秒 × 2 次还短，第二次尝试根本没发生）。
# 传输层仍是产品默认的 8 秒 / 1 次重试，这里只放宽外层。
PRECHECK_GET_TIMEOUT = 30.0

# 预检只对隔离 VLAN 有意义，VLAN 号范围按 802.1Q。
MIN_VLAN_ID = 1
MAX_VLAN_ID = 4094


class PrecheckReader:
    """设备读取口。生产实现 `SnmpPrecheckReader`；单测用假实现。

    两个方法都只做**读**，且都不改任何设备状态。
    """

    async def vlan_present(self, switch: dict, vlan_id: int) -> dict:
        """这台设备上有没有这个 VLAN，以及**它叫什么**。

        返回 `{"state": "value"|"absent"|"timeout"|"error",
                 "name": str|None, "error": str|None}`。

        `name` 是 `dot1qVlanStaticName` 的值（VLAN 名字）。**空串也算「存在」**
        ——设备对已建但未命名的 VLAN 返回空串，所以「存在」与「有没有名字」
        是两件事，分开报。

        **判据只看 `state`，不看 `name`**：802.1Q 的 VLAN 号是全局的，
        同号即同一广播域；名字只是命名习惯，现场绝大多数 VLAN 根本没名字。
        """
        raise NotImplementedError

    async def vlan_egress(self, switch: dict, vlan_id: int) -> dict:
        """放行这个 VLAN 的桥端口集合。返回 `read_vlan_egress` 的结果。"""
        raise NotImplementedError


class SnmpPrecheckReader(PrecheckReader):
    """真机实现。凭证在 `load_context()` 阶段就已解密并放进 `switch` dict。"""

    async def vlan_present(self, switch: dict, vlan_id: int) -> dict:
        from netpulse.snmp_walk import get_instance
        from netpulse.vlan_egress import STATIC_NAME

        credentials = switch["credentials"]
        read = await get_instance(credentials, switch["userdata"],
                                  f"{STATIC_NAME}.{vlan_id}",
                                  timeout=PRECHECK_GET_TIMEOUT)
        name = None
        if read["state"] == "value":
            # 名字是文本，取 `str()`；位图那种二进制值不走这条路。
            name = str(read["value"])
        return {"state": read["state"], "name": name, "error": read["error"]}

    async def vlan_egress(self, switch: dict, vlan_id: int) -> dict:
        from netpulse.vlan_egress import read_vlan_egress

        return await read_vlan_egress(
            switch["credentials"], switch["userdata"],
            firmware=switch.get("firmware"), vlan_id=vlan_id,
            timeout=PRECHECK_GET_TIMEOUT)


def _result(status: str, reason: str, **extra) -> dict:
    return {"status": status, "reason": reason, **extra}


def _worst(first: str, second: str) -> str:
    """fail > unknown > pass。"""
    order = {"pass": 0, "unknown": 1, "fail": 2}
    return first if order[first] >= order[second] else second


def load_context(session: Session, switch_id: int, port_ifindex: int,
                 vlan_id: int, *, keys) -> dict:
    """装载预检需要的库内事实。同步，碰 Session。

    护栏与 §5.5「执行规则」一致：预检是给 `isolate_vlan` 用的，
    对象必须是一个 **user 口、access 口、没有 voice VLAN** 的端口。
    不满足就 `400` 拒绝，**不写库**——给 trunk 口做隔离预检没有意义，
    写进去只会让后来人误读成「这个口可以隔离」。
    """
    if not isinstance(vlan_id, int) or not MIN_VLAN_ID <= vlan_id <= MAX_VLAN_ID:
        raise ApiError(400, "vlan_id")
    switch = session.get(Switch, switch_id)
    if switch is None or not switch.is_active or switch.vendor != "huawei":
        raise ApiError(404, "switch")
    port = session.scalars(
        select(SwitchPort).where(
            SwitchPort.switch_id == switch_id,
            SwitchPort.port_ifindex == port_ifindex,
        )
    ).first()
    if port is None:
        raise ApiError(404, "port")
    if port.role != "user":
        raise ApiError(400, "role_not_user")
    if port.link_type != "access":
        raise ApiError(400, "port_not_access")
    if port.voice_vlan is not None:
        raise ApiError(400, "voice_vlan_present")

    from netpulse.mac_probe import _userdata
    from netpulse.services import _probe_credentials

    def device_info(row: Switch) -> dict:
        credentials = _probe_credentials(keys, row)
        try:
            userdata = _userdata(credentials)
        except Exception as exc:  # noqa: BLE001 - 凭证不全的设备不能带崩整轮
            # 凭证档案缺字段时 `_userdata` 会抛（v3 却没填 auth/priv 协议）。
            # 这台设备就读不了，按「没读到」处理，不让它把整轮预检带走。
            return {
                "id": int(row.id),
                "firmware": row.firmware_version,
                "credentials": credentials,
                "userdata": None,
                "prepare_error": f"{type(exc).__name__}: {exc}",
            }
        return {
            "id": int(row.id),
            "firmware": row.firmware_version,
            "credentials": credentials,
            "userdata": userdata,
            "prepare_error": None,
        }

    peers = [
        device_info(row)
        for row in session.scalars(
            select(Switch).where(
                Switch.is_active == True,  # noqa: E712
                Switch.vendor == "huawei",
                Switch.id != switch_id,
            )
        ).all()
    ]

    # LLDP 邻接。`matched_switch_id` 为空的对端还没对上台账，用不了。
    neighbors = session.scalars(
        select(LldpNeighbor).where(
            LldpNeighbor.matched_switch_id != None,  # noqa: E711
            LldpNeighbor.local_port_ifindex != None,  # noqa: E711
        )
    ).all()
    port_rows = {
        (int(row.switch_id), int(row.port_ifindex)): row
        for row in session.scalars(
            select(SwitchPort).where(
                SwitchPort.switch_id.in_(
                    [switch_id] + [int(peer["id"]) for peer in peers]
                )
            )
        ).all()
    }

    # 邻接表：谁朝谁、在哪个口上。同一对设备可能有多个邻居记录
    # （多个口对同一个对端），那种「多对一」后面按不确定处理。
    adjacency: dict[tuple[int, int], list[dict]] = {}
    for neighbor in neighbors:
        src = int(neighbor.switch_id)
        dst = int(neighbor.matched_switch_id)
        local_ifindex = int(neighbor.local_port_ifindex)
        row = port_rows.get((src, local_ifindex))
        adjacency.setdefault((src, dst), []).append({
            "local_port_ifindex": local_ifindex,
            "link_type": row.link_type if row is not None else None,
            "collected_at": neighbor.collected_at,
        })

    # 先收**真实记录**：哪台设备自己报出来的邻居，那一侧的口是确定的。
    edge_index: dict[tuple[int, int], dict] = {}
    for (src, dst), items in adjacency.items():
        first = items[0]
        edge_index[(src, dst)] = {
            "src": src, "dst": dst,
            "local_port_ifindex": first["local_port_ifindex"],
            "link_type": first["link_type"],
            "collected_at": first["collected_at"],
            # 同一对设备之间有多个候选口时，哪一个才是「这一跳」说不准。
            "ambiguous": len({item["local_port_ifindex"] for item in items}) > 1,
        }
    # 再补对称的缺边：LLDP 是双向可见的，但我们只在**采集到的**那台设备上
    # 留了记录。不对称化就会系统性缺边（没采到 LLDP 的那台把整条边弄没了），
    # 于是最短路算不出来、把「其实有路」判成 `fail`。
    # 补出来的反向边没有本端口（那一侧没采集到），判定时给 `unknown`。
    edges: list[dict] = []
    for (src, dst), edge in list(edge_index.items()):
        edges.append(edge)
        if (dst, src) not in edge_index:
            reverse = {
                "src": dst, "dst": src,
                "local_port_ifindex": None,
                "link_type": None,
                "collected_at": edge["collected_at"],
                "ambiguous": False,
            }
            edge_index[(dst, src)] = reverse
            edges.append(reverse)

    local_device = device_info(switch)
    devices = {int(switch.id): local_device}
    for peer in peers:
        devices[int(peer["id"])] = peer

    return {
        "vlan_id": vlan_id,
        "local": local_device,
        "port": {
            "id": int(port.id),
            "port_ifindex": int(port.port_ifindex),
            "port_name": port.port_name,
            "link_type": port.link_type,
        },
        "peers": peers,
        "switches": devices,
        "edges": edges,
        "edge_index": edge_index,
    }


async def _scan_holders(peers: list[dict], vlan_id: int, target_name: str,
                        reader: PrecheckReader):
    """哪些远端交换机上有这个 VLAN。返回 `(holders, unread)`。

    `unread` 非空就是「还有华为这次没读完」——§5.5 要求此时保持 `unknown`。

    **按 VLAN 号判定，不按名字。** 802.1Q 的 VLAN 号是全局的：两台设备上的
    同号 VLAN 就是同一个广播域，所以「这个 VLAN 在不在」看的是**存不存在**，
    名字只是命名习惯。**现场绝大多数 VLAN 根本没有名字**（实测 111 的
    93 / 195 / 321 三个 VLAN 的 `dot1qVlanStaticName` 全是空串），
    按名字匹配等于把预检永远卡在 `unknown`。

    `target_name` 只用于在结果里标一句「远端终点的名字与本机不同」，
    **不参与判据**。
    """
    if not peers:
        return [], []
    semaphore = asyncio.Semaphore(PRECHECK_CONCURRENCY)

    async def one(peer: dict):
        async with semaphore:
            if peer.get("userdata") is None:
                return peer["id"], "error", peer.get("prepare_error") or "凭证不全"
            try:
                read = await reader.vlan_present(peer, vlan_id)
            except Exception as exc:  # noqa: BLE001 - 一台失败不能带崩整轮
                return peer["id"], "error", f"{type(exc).__name__}: {exc}"
            return peer["id"], read["state"], read.get("error")

    holders: list[int] = []
    unread: list[dict] = []
    for peer_id, state, error in await asyncio.gather(*(one(p) for p in peers)):
        if state == "value":
            holders.append(int(peer_id))
        elif state == "absent":
            continue
        else:
            unread.append({"switch_id": int(peer_id), "state": state,
                           "error": error})
    return holders, unread


async def _check_hops(paths, context: dict, *, vlan_id: int,
                      reader: PrecheckReader) -> tuple[dict, list[dict]]:
    """路径上每一跳的放行判据。

    返回 `(verdicts, details)`：
    - `verdicts` 是 `{(src, dst): "pass"|"fail"|"unknown"}`；
    - `details` 是逐条边的明细（**带 `reason`**），写进结果里——
      **`unknown` 不带原因就是「让人自己猜」**：运维看到「某一跳没放行」却不知道
      是「那个口不是 trunk」还是「位序没实测」，就只能去翻代码。

    **每一跳查两端。** 路径 `A → B → C` 要过三个口：A 朝 B 的、B 朝 A 的、
    B 朝 C 的。只查路径方向的本端口会漏掉「对端口不放行」这一半，
    而漏掉的后果是**假通过**：终端被挪进一个上联其实不通的 VLAN。
    宁可 `unknown`。

    **一台设备只读一次**：egress 位图按 VLAN 索引，与端口无关，
    所以同一台设备上的多个口共用一次 walk + 一次 GET。
    """
    needed: set[tuple[int, int]] = set()
    for path in paths:
        for src, dst in zip(path, path[1:]):
            needed.add((src, dst))
            needed.add((dst, src))

    by_switch: dict[int, list[tuple[int, int]]] = {}
    for src, dst in needed:
        by_switch.setdefault(src, []).append((src, dst))

    verdicts: dict[tuple[int, int], str] = {}
    details: list[dict] = []
    for src, items in by_switch.items():
        device = context["switches"].get(src)
        if device is None or device.get("userdata") is None:
            for _, dst in items:
                verdicts[(src, dst)] = "unknown"
                details.append({"src": src, "dst": dst, "status": "unknown",
                                "reason": "device_not_readable"})
            continue
        egress = await reader.vlan_egress(device, vlan_id)
        for _, dst in items:
            status, reason = _edge_verdict(context["edge_index"].get((src, dst)),
                                           egress)
            verdicts[(src, dst)] = status
            details.append({"src": src, "dst": dst, "status": status,
                            "reason": reason})
    return verdicts, details


def _edge_verdict(edge: dict | None, egress: dict) -> tuple[str, str]:
    """这一跳放不放行这个 VLAN。返回 `(status, reason)`。"""
    if edge is None:
        return "unknown", "edge_missing"
    if edge.get("ambiguous"):
        # 这一跳在这台设备上有多个候选口，说不准是哪个。
        return "unknown", "edge_port_ambiguous"
    if edge.get("local_port_ifindex") is None:
        # 反向的边：这一侧没有采集到 LLDP 记录，不知道它朝哪个口。
        return "unknown", "edge_port_unknown"
    if edge.get("link_type") != "trunk":
        # 未配过 VLAN 的口会出现在每个 VLAN 的 egress 里，问它等于问了个
        # 必然「放行」的问题（§5.5）。不是 trunk 就给 unknown。
        return "unknown", f"port_not_trunk:{edge.get('link_type')!r}"
    if egress.get("status") != "ok":
        return "unknown", f"egress_{egress.get('reason')}"
    bridge_port = egress["ifindex_to_bridge"].get(edge["local_port_ifindex"])
    if bridge_port is None:
        return "unknown", f"port_not_bridge:{edge['local_port_ifindex']}"
    if bridge_port in egress["ports"]:
        return "pass", "in_egress"
    return "fail", f"not_in_egress:bridge_port={bridge_port}"


async def evaluate(context: dict, *, reader: PrecheckReader, now: datetime) -> dict:
    """跑一遍预检。异步，不碰 Session。"""
    vlan_id = context["vlan_id"]

    if context["local"].get("userdata") is None:
        return _result("unknown", "local_credentials_incomplete", vlan_id=vlan_id,
                        detail=context["local"].get("prepare_error"))

    # 条件 1：本机看得到这个 VLAN。
    local = await reader.vlan_present(context["local"], vlan_id)
    if local["state"] == "absent":
        return _result("fail", "vlan_not_on_switch", vlan_id=vlan_id)
    if local["state"] in ("timeout", "error"):
        return _result("unknown", f"local_vlan_{local['state']}",
                        vlan_id=vlan_id, detail=local.get("error"))
    target_name = local.get("name")
    # 名字**不参与判据**：802.1Q 的 VLAN 号是全局的，同号即同一广播域；
    # 现场绝大多数 VLAN 根本没有名字（实测 111 的 93 / 195 / 321 全是空串），
    # 按名字匹配等于把预检永远卡在 `unknown`。名字只记在结果里供人看。

    # 远端终点：其他在用华为里有这个 VLAN 的那些。
    holders, unread = await _scan_holders(context["peers"], vlan_id,
                                           target_name, reader)
    if unread:
        return _result("unknown", "remote_unread", vlan_id=vlan_id,
                        unread=unread)

    edges = [(edge["src"], edge["dst"], edge["collected_at"])
             for edge in context["edges"]]
    plan = uplink_plan(edges, context["local"]["id"], set(holders), now=now)
    if plan["precheck"] == "fail":
        return _result("fail", plan["reason"], vlan_id=vlan_id)
    if plan["reason"] == "local_only":
        return _result("pass", "local_only", vlan_id=vlan_id)

    paths = plan["paths"]
    verdicts, edge_details = await _check_hops(paths, context, vlan_id=vlan_id,
                                               reader=reader)
    # 每一跳两端都要过，所以把两个方向的结论合成一个再交给路径合成。
    hop_verdicts: dict[tuple[int, int], str] = {}
    for path in paths:
        for src, dst in zip(path, path[1:]):
            key = (src, dst) if (src, dst) <= (dst, src) else (dst, src)
            if key in hop_verdicts:
                continue
            hop_verdicts[key] = _worst(verdicts.get((src, dst), "unknown"),
                                       verdicts.get((dst, src), "unknown"))
    merged = {}
    for (src, dst), status in hop_verdicts.items():
        merged[(src, dst)] = status
        merged[(dst, src)] = status
    final = verdict_of_paths(paths, merged)
    return _result(final["precheck"], final["reason"], vlan_id=vlan_id,
                   paths=paths, edges=edge_details)


def persist(session: Session, port: SwitchPort, result: dict, *,
            vlan_id: int, now: datetime) -> None:
    """把结论写进端口三列。

    `isolate_vlan_id` **只在 `pass` 时写**，其余状态一律清空：
    留着旧值会让人以为「这个口已经通过某个 VLAN 的预检」——
    §5.5 说这一列「仅在 status='pass' 时有效」，残留值就是假信息。
    """
    port.precheck_status = result["status"]
    port.precheck_time = now
    port.isolate_vlan_id = vlan_id if result["status"] == "pass" else None


def write_audit(session: Session, *, operator: str, switch_id: int,
                port_ifindex: int, result: dict, now: datetime,
                ip_source: str | None = None) -> None:
    """写审计行。预检改了端口三列，事后要能查「谁在什么时候判成什么」。"""
    detail = {
        "vlan_id": result.get("vlan_id"),
        "status": result["status"],
        "reason": result["reason"],
    }
    if result.get("unread"):
        detail["unread"] = result["unread"]
    if result.get("paths"):
        detail["paths"] = result["paths"]
    session.add(AuditLog(
        username=operator,
        action="port.precheck",
        target_type="switch_port",
        target_id=f"{switch_id}:{port_ifindex}",
        detail=json.dumps(detail, ensure_ascii=False),
        ip_source=ip_source,
        created_at=now,
    ))


def summarize(result: dict, *, switch_id: int, port_ifindex: int,
              now: datetime) -> dict:
    """给 API 用的结论。**不含凭证，也不含设备明细。**"""
    return {
        "switch_id": switch_id,
        "port_ifindex": port_ifindex,
        "vlan_id": result.get("vlan_id"),
        "status": result["status"],
        "reason": result["reason"],
        "precheck_time": now.isoformat(),
        "expires_at": (now + PRECHECK_TTL).isoformat(),
        "paths": result.get("paths"),
        "edges": result.get("edges"),
        "unread": result.get("unread"),
    }


def run_precheck(session: Session, *, operator: str, switch_id: int,
                 port_ifindex: int, vlan_id, keys, now: datetime,
                 ip_source: str | None = None) -> dict:
    """端点用的同步外壳：装载 → 跑 → 写库 → 审计。

    **内部用 `asyncio.run`**：PySNMP 的 asyncio 传输需要事件循环，而 HTTP 层
    本身就跑在事件循环上（在里面再 `asyncio.run` 会直接抛 `RuntimeError`）。
    所以**调用方必须把这一层放进线程池**（见 `httpapi` 的预检端点）。

    `vlan_id` 在这里才转成整数：请求体里给的是 JSON，类型不可信，
    转换失败一律 `400`，不要让 `TypeError` 变成 500。
    """
    if isinstance(vlan_id, bool) or not isinstance(vlan_id, int):
        raise ApiError(400, "vlan_id")
    context = load_context(session, switch_id, port_ifindex, vlan_id, keys=keys)
    reader = SnmpPrecheckReader()
    result = asyncio.run(evaluate(context, reader=reader, now=now))
    port = session.get(SwitchPort, context["port"]["id"])
    persist(session, port, result, vlan_id=vlan_id, now=now)
    write_audit(session, operator=operator, switch_id=switch_id,
                port_ifindex=port_ifindex, result=result, now=now,
                ip_source=ip_source)
    return summarize(result, switch_id=switch_id, port_ifindex=port_ifindex,
                     now=now)
