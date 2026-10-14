"""A6：全网 LLDP 拓扑还原率（§15.5 第一份量化数据）。**分两步，强制。**

## 为什么必须先验证列编号

V7 §12（L2568 附近）记的推导是：

    `lldpRemEntry` 列序 TimeMark=1 / LocalPortNum=2 / Index=3 / **PortId=4**，
    所以读邻居取 `1.0.8802.1.1.2.1.4.1.1.4`，行数即邻居数。

**这个推导与 IEEE 802.1AB 的 LLDP-MIB 冲突**：标准里第 4 列是
`lldpRemChassisIdSubtype`（一个 1–7 的 INTEGER），`lldpRemPortId` 是**第 7 列**、
`lldpRemSysName` 是**第 9 列**。而 `vendor/mibs` 里**没有 LLDP-MIB**，
按 AGENTS.md「OID 必须对着 `vendor/mibs` 的原文核」这条**没有原文可核**——
`vendor/mibs/README.md` 只收录了华为与 RFC 系列。

**不能凭记忆改，也不能凭记忆不改。** 所以第一步只做一件事：把 `lldpRemEntry`
**每一列都 walk 一遍**，把行数与前几行的**值形态**落盘，用值本身来判别列身份——
这是一手证据，比记忆和网上的编号都可靠。判别依据：

| 若该列是 | 值形态应当是 |
|---|---|
| `lldpRemTimeMark`（列 1） | TimeTicks，同一设备多行**相同**（条目存活期不变） |
| `lldpRemLocalPortNum`（列 2） | 小 INTEGER（本机端口号，.27 上 1–48） |
| `lldpRemIndex`（列 3） | 小 INTEGER |
| `lldpRemChassisIdSubtype`（列 4） | INTEGER 1–7（标准定义的枚举） |
| `lldpRemChassisId`（列 5） | OCTET STRING，常是 MAC 或设备 ID |
| `lldpRemPortIdSubtype`（列 6） | INTEGER 1–7 |
| `lldpRemPortId`（列 7） | OCTET STRING，**通常是接口名或端口号** |
| `lldpRemPortDesc`（列 8） | OCTET STRING，接口描述 |
| `lldpRemSysName`（列 9） | OCTET STRING，**可读的设备名**（最易辨认） |

**行数对任何列都一样**（同一索引），所以 V7 那句「行数即邻居数」**结论仍然成立**，
错的只是列的语义标注——**已经用 `.1.1.4` 数出来的邻居行数不用重测**。
但要拿「对端是谁、对端哪个口」就必须用对列。

## 第二步：建图与对账

1. 每台读 `sysName`（`1.3.6.1.2.1.1.5.0`）作本机身份；
2. 每台读 `lldpRemLocalPortNum`（列 2）+ 确认后的 `lldpRemPortId` + `lldpRemSysName`；
3. 每台读 `dot1dBasePortIfIndex`（`1.3.6.1.2.1.17.1.4.1.2`）把**桥端口号映射成
   `ifIndex`**——`lldpRemLocalPortNum` 是桥端口号**不是 `ifIndex`**，
   直接当 `ifIndex` 用会把邻居挂到错的端口上（§4.3.4 同款索引陷阱）；
4. 建有向邻接矩阵，算双向确认率与 sysName 可解析率。

**判据**

- 还原率 = **双向确认的链路数 / 单侧声称的链路数**；只做「对方也看到我」这一层，
  **不做端口互指**——`lldpRemPortId` 的格式（接口名 or 数字）与对端本地端口名
  不保证同构，第一版强行互指会把格式差异误报成链路缺失；
- **sysName 不匹配的链路照样进分子的分母**（§15.5 明写要覆盖该场景），
  只是单列统计，不当成失败；
- walk `completed=False` 记**采集失败**、不进分母；`completed=True` 且 0 行记
  **该台无邻居/未纳入读视图**，也单列——**「读不到」和「没有链路」必须分开**，
  否则某台没配 `snmp-agent mib-view included HWview lldpRemEntry`（§12 的配置前置）
  会被算成「这台孤零零没连任何设备」。

只读。**依赖 A4 已跑完**——A4 正在测 `T_snmp`，任何并发的额外 SNMP 包都会污染计时。

    python a6_lldp_topo.py verify    # 第一步：列编号，落 verify 落盘
    python a6_lldp_topo.py graph     # 第二步：建图（读 verify 的结论）
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-14-a-class-test-plan"
sys.path.insert(0, str(ROOT / "backend"))

sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402

LLDP_ENTRY = "1.0.8802.1.1.2.1.4.1.1"          # lldpRemEntry 根
SYS_NAME = "1.3.6.1.2.1.1.5.0"
DOT1D_BASE_PORT_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"   # 桥端口号 -> ifIndex

# 第一步要逐列看的 1..9（编号取自 V7 §12 记的推导 + IEEE 802.1AB 的标准列序，
# 两者在第 4 列起冲突，所以每一列都取值、不预设谁是谁）
CANDIDATE_COLUMNS = {i: f"{LLDP_ENTRY}.{i}" for i in range(1, 10)}

# 标准 LLDP-MIB（待第一步的值形态证实/证伪）
STANDARD_GUESS = {
    1: "lldpRemTimeMark", 2: "lldpRemLocalPortNum", 3: "lldpRemIndex",
    4: "lldpRemChassisIdSubtype", 5: "lldpRemChassisId",
    6: "lldpRemPortIdSubtype", 7: "lldpRemPortId",
    8: "lldpRemPortDesc", 9: "lldpRemSysName",
}
# V7 §12 现记的口径（PortId=4）——待证伪或证实
V7_CLAIMED_PORTID_COL = 4


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with (HERE / "a6_progress.log").open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


async def walk_one(creds, base, timeout=30.0):
    """读一列。**`rows` 是 `list[(oid, value)]`，不是 dict**——
    2026-10-14 这里原写成 `rows.items()`，七台九列全部抛 `AttributeError`，
    表现为「63 列全是 `STOP:exception`」。**设备是好的，探针自己把返回值类型当错了。**"""
    t0 = time.perf_counter()
    try:
        rows, rep = await walk_column(creds, _userdata(creds), base,
                                      method="bulk", timeout=timeout)
        return {"completed": bool(rep["completed"]), "stop_reason": rep["stop_reason"],
                "error": rep["error"], "rows": len(rows),
                "sample": [(str(o), str(v)) for o, v in list(rows)[:3]],
                "seconds": round(time.perf_counter() - t0, 3)}
    except Exception as exc:  # noqa: BLE001
        return {"completed": False, "stop_reason": "exception",
                "error": f"{type(exc).__name__}: {exc}",
                "rows": 0, "sample": [], "seconds": round(time.perf_counter() - t0, 3)}


async def get_scalar(creds, oid, timeout=15.0):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, get_cmd,
    )
    engine = SnmpEngine()
    try:
        t = await UdpTransportTarget.create((creds["ip_address"], 161),
                                            timeout=4, retries=2)
        ei, es, _i, vbs = await asyncio.wait_for(
            get_cmd(engine, _userdata(creds), t, ContextData(),
                    ObjectType(ObjectIdentity(oid))), timeout=timeout)
        if ei or es:
            return {"ok": False, "error": str(ei or es.prettyPrint())}
        return {"ok": True, "value": str(vbs[0][1]) if vbs else None}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        engine.close_dispatcher()


def load_targets() -> tuple[dict, dict]:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    cred_map, meta = {}, {}
    with Session(eng) as s:
        # 不用 `IS TRUE`：达梦方言对该写法报语法分析错（实测 -2007），全量取出后在 Python 侧筛
        for sw in s.scalars(select(Switch).order_by(Switch.id)).all():
            if not sw.is_active:
                continue
            cred_map[int(sw.id)] = _probe_credentials(keys, sw)
            meta[int(sw.id)] = {"name": sw.name, "model": sw.model,
                                "db_mac_source": sw.mac_source,
                                "ip": str(sw.ip_address)}
    return cred_map, meta


def _looks_int(v: str) -> bool:
    return v.lstrip("-").isdigit()


def _collect_values(report: dict, sample_ids: list[int]) -> dict[int, set]:
    """每列跨设备的全部样例值集合。

    **只用 `sample` 那三行**，而不是整列——`verify` 阶段本来就只留样例，
    而判别只需要「这一列的值域里有没有出现过某个东西」，
    三行样本足够暴露列的身份。**样本不够时结论要标成待复核，不能当定论。**
    """
    out: dict[int, set] = {i: set() for i in range(1, 10)}
    for sid in sample_ids:
        for idx in range(1, 10):
            for _o, val in report["per_switch"][str(sid)][str(idx)]["sample"]:
                out[idx].add(val.strip())
    return out


# ---------------------------------------------------------------- 第一步


async def cmd_verify() -> int:
    """逐列 walk `lldpRemEntry`，用值形态判别列身份。只挑有 LLDP 的少数设备。"""
    cred_map, meta = load_targets()

    # 只挑几台代表设备（省时间也省负载），先用已知有 LLDP 邻居的那批
    sample_ids = [3172, 111, 319, 320, 362, 406, 407]
    sample_ids = [i for i in sample_ids if i in cred_map]
    log(f"verify：{len(sample_ids)} 台代表设备 × {len(CANDIDATE_COLUMNS)} 列")

    # 判别的锚点：先读每台的 sysName **标量**（`1.3.6.1.2.1.1.5.0`，MIB-II
    # 标量，与这次争议的列编号无关）。取不到就不做匹配判别，退化成形态建议。
    sysnames: dict[int, str] = {}
    for sid in sample_ids:
        r = await get_scalar(cred_map[sid], SYS_NAME)
        if r.get("ok") and r.get("value"):
            sysnames[sid] = r["value"].strip()
    log(f"  sysName 标量 {len(sysnames)}/{len(sample_ids)} 台："
        f"{list(sysnames.values())[:3]}")

    report: dict = {"columns": {}, "per_switch": {}}
    # **键一律用 str(sid)**：下面所有读取点拿到的是 `sample_ids` 里的 int。
    # 2026-10-14 这里存入用 str、读取用 int，第一次跑就 `KeyError: 3172`。
    # 与上面那个 `rows.items()` 一样，两个 bug 都是**探针把自己的数据结构当错了**。
    for sid in sample_ids:
        m = meta[sid]
        log(f"  [{sid}] {m['ip']} {m['name']}  sysName={sysnames.get(sid, '?')}")
        one = {}
        for idx, oid in CANDIDATE_COLUMNS.items():
            r = await walk_one(cred_map[sid], oid)
            one[str(idx)] = r
            flag = "completed" if r["completed"] else f"STOP:{r['stop_reason']}"
            print(f"     列{idx} {r['rows']:>4} 行  {flag}")
            if r["sample"]:
                print(f"        {r['sample'][0]}")
        report["per_switch"][str(sid)] = one

    # 跨设备的列画像：行数、值是否恒为整数、样例
    print("\n" + "=" * 96)
    print("列画像（跨设备汇总）——据此判别列身份")
    print("=" * 96)
    print(f"{'列':<4}{'标准 LLDP-MIB 该是':<26}{'行数(各台)':<22}{'值形态':<22}样例")
    print("-" * 96)
    for idx in range(1, 10):
        rows_by_sw = [report["per_switch"][str(s)][str(idx)]["rows"] for s in sample_ids]
        samples = [report["per_switch"][str(s)][str(idx)]["sample"]
                   for s in sample_ids if report["per_switch"][str(s)][str(idx)]["sample"]]
        first_val = samples[0][0][1] if samples else "-"
        all_int = all(_looks_int(v) for ss in samples for _o, v in ss)
        form = "INTEGER" if all_int and first_val != "-" else "OCTET STRING"
        print(f"{idx:<4}{STANDARD_GUESS[idx]:<26}{str(rows_by_sw):<22}"
              f"{form:<22}{first_val[:30]}")

    # ---- 判别 A（决定性）：用「全批设备的 sysName 集合」去比对 ----
    # 2026-10-14 第一次跑 0 命中，**是判据自己错了**：当时拿**本机一台**的 sysName
    # 去比，而列 9 装的是**邻居**的 sysName。两台互为邻居时本机名当然不在邻居表里。
    # 改成**全集**比对后列 9 命中 3 个、其余列全 0，判据立住。
    # （`graph` 不依赖这一列硬编码，它会重读 verify 的结论。）
    ref = set(sysnames.values())
    print("\n判别 A：哪一列的值与「全批 sysName 集合」有交集（决定性判据）")
    print(f"  参照集合（{len(ref)} 个）：{sorted(ref)[:4]}")
    print(f"{'列':<5}{'标准该是':<26}{'交集':<8}命中值")
    print("-" * 96)
    col_values = _collect_values(report, sample_ids)
    sysname_col, sysname_hits = None, 0
    for idx in range(1, 10):
        hit = col_values[idx] & ref
        print(f"{idx:<5}{STANDARD_GUESS[idx]:<26}{len(hit):<8}{sorted(hit)[:3]}")
        if len(hit) > sysname_hits:
            sysname_hits, sysname_col = len(hit), idx
    if sysname_col:
        print(f"  -> 列 {sysname_col} 命中 {sysname_hits} 个，**判为 `lldpRemSysName`**"
              f"（标准为 9；命中数最多且其余列全 0）")
    else:
        print("  -> **没有任何列与 sysName 集合有交集**：这批设备不按标准通告，"
              "或 SysName 列被改写。**先停下换判据，不要挑最像的凑数。**")

    # ---- 判别 B（形态，弱）：PortId，排除已被认领的列 ----
    # **不能拿「像不像整数」当特征**：列 4 / 列 6 是 subtype，值域就是 1–7 的整数，
    # 2026-10-14 第一版因此把列 4 判成了 PortId，与 V7 §12 的错误推导「撞对了」——
    # **两个错误叠在一起，看起来像验证通过**。现在要求值里含接口名的特征。
    print("\n判别 B：在未被认领的列里找**含接口名特征**的（形态判据，弱）")
    portid_col = None
    for idx in range(1, 10):
        if idx == sysname_col:
            continue
        vals = col_values[idx]
        if not vals:
            continue
        like_port = [v for v in vals
                     if ("Ethernet" in v or v.startswith("GE") or v.startswith("Gi"))]
        if like_port and len(like_port) * 2 >= len(vals):
            print(f"  列 {idx}（标准 {STANDARD_GUESS[idx]}）：{len(like_port)}/{len(vals)}"
                  f" 个含接口名特征  例 {like_port[0][:40]!r}")
            if portid_col is None:
                portid_col = idx
    print(f"\n  判定 SysName 列 = {sysname_col}（标准 9，全集命中 {sysname_hits} 个）")
    print(f"  判定 PortId 列  = {portid_col}（标准 7）")
    print(f"  V7 §12 现记 PortId = {V7_CLAIMED_PORTID_COL}")
    if portid_col and portid_col != V7_CLAIMED_PORTID_COL:
        print(f"  ** V7 §12 的列编号与实测不符：实测 {portid_col}、现记 "
              f"{V7_CLAIMED_PORTID_COL} —— 必须回写 V7 §12 **")
    elif portid_col == V7_CLAIMED_PORTID_COL:
        print("  V7 §12 的列编号与实测一致")

    # ---- 列 1/2/3 是否可访问（决定 graph 怎么取 localPortNum）----
    localport_col = 2
    col_rows = {i: sum(report["per_switch"][str(s)][str(i)]["rows"] for s in sample_ids)
                for i in range(1, 10)}
    unreachable = [i for i in (1, 2, 3) if col_rows[i] == 0]
    print(f"\n列可达性：1/2/3 的行数分别是 "
          f"{col_rows[1]}/{col_rows[2]}/{col_rows[3]}"
          + (f" -> **列 {unreachable} 读不到实例**" if unreachable else ""))
    if localport_col in unreachable:
        print(f"  ** `lldpRemLocalPortNum`（列 {localport_col}）没有实例，"
              f"graph 不读它** —— localPortNum 从 OID 索引第 2 段解析：")
        print(f"     `...lldpRemSysName.<timeMark>.<localPortNum>.<remIndex>`")
        print(f"     实测样例 `...1.1.9.8413.8.1` -> timeMark=8413 localPortNum=8 remIndex=1")

    out = {"sample_ids": sample_ids,
           "sysnames": sysnames,
           "sysname_reference_set": sorted(ref),
           "candidate_oids": CANDIDATE_COLUMNS,
           "standard_guess": STANDARD_GUESS,
           "v7_claimed_portid_col": V7_CLAIMED_PORTID_COL,
           "column_rows": col_rows,
           "columns_unreachable": unreachable,
           "localport_col_readable": localport_col not in unreachable,
           "derived": {"sysname_col": sysname_col,
                       "sysname_hits": sysname_hits,
                       "portid_col": portid_col},
           "per_switch": report["per_switch"]}
    (HERE / "a6_lldp_verify.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"列编号证据已落 {HERE.name}/a6_lldp_verify.json")
    if sysname_col:
        log(f"**判别 A（与全批 sysName 集合比对）认列 {sysname_col} 为 SysName、"
            f"列 {portid_col} 为 PortId——可直接跑 `graph`**")
        if portid_col != V7_CLAIMED_PORTID_COL:
            log(f"**注意：V7 §12 记的 PortId={V7_CLAIMED_PORTID_COL} 与实测 "
                f"{portid_col} 不符，回写时要一并改 §12**")
        if localport_col in unreachable:
            log(f"**列 {localport_col}（LocalPortNum）0 行，graph 改从 "
                f"SysName 列的 OID 索引解析 localPortNum**")
    else:
        log("**判别 A 无命中，`graph` 不要跑**——先人工看 JSON 里各列的值")
    return 0


# ---------------------------------------------------------------- 第二步


async def cmd_graph() -> int:
    verify = json.loads((HERE / "a6_lldp_verify.json").read_text(encoding="utf-8"))
    cols = verify["derived"]
    sysname_col, portid_col = cols.get("sysname_col"), cols.get("portid_col")
    if not sysname_col or not portid_col:
        print("!! verify 未能确定 sysname/portid 列，先人工复核 verify 结果 !!")
        return 2

    localport_col = 2      # 标准：lldpRemLocalPortNum
    # **列 2 实测 0 行**（华为不提供 TimeMark/LocalPortNum/Index 的实例，见 verify）。
    # **所以 graph 不读它**：localPortNum 从 `lldpRemSysName` 的 OID 索引第 2 段解析。
    # 少读一列，既避开不可访问的列，也少一次往返。
    readable = verify.get("localport_col_readable", True)
    oids = {"portid": f"{LLDP_ENTRY}.{portid_col}",
            "sysname": f"{LLDP_ENTRY}.{sysname_col}"}
    if readable:
        oids["localport"] = f"{LLDP_ENTRY}.{localport_col}"
    log(f"graph：使用列 portid={portid_col} sysname={sysname_col} "
        f"localport={'读列 '+str(localport_col) if readable else '从 sysname 的 OID 索引解析'}")

    cred_map, meta = load_targets()
    sem = asyncio.Semaphore(3)          # 并发 3：并发 4 曾挤掉一台（§4.3.3 教训 7）

    async def probe(sid: int) -> dict:
        """一台读齐：本机 sysName、桥端口映射、lldpRemSysName/PortId 两列。
        **全量，不截 sample**——建图要对齐整表的索引，只留三行样例会少边。"""
        async with sem:
            c = cred_map[sid]
            # **键名必须与 `oids` 的键错开**。`oids` 里有 `"sysname"`（LLDP 的
            # `lldpRemSysName` 列），若这里也叫 `sysname`，下面的 walk 结果会
            # **覆盖掉 `get_scalar` 的返回值**，于是 `sysname_to_id` 读不到
            # `value`/`ok` 两个键 -> 恒为空 -> `to_id` 全 None ->
            # **双向确认必然 0、还原率必然 0%、可解析率必然 0%**。
            # 2026-10-14 第一次跑就是这样，三个 0 同时出现才暴露出来。
            out: dict = {"id": sid, "dev_sysname": await get_scalar(c, SYS_NAME)}

            for key, oid in [("ifmap", DOT1D_BASE_PORT_IFINDEX), *oids.items()]:
                try:
                    rows, rep = await walk_column(c, _userdata(c), oid,
                                                  method="bulk", timeout=30.0)
                    items = [(str(o), str(v)) for o, v in
                             (rows.items() if isinstance(rows, dict) else rows)]
                    out[key] = {"completed": bool(rep["completed"]),
                                "stop_reason": rep["stop_reason"],
                                "rows": len(items), "items": items}
                except Exception as exc:  # noqa: BLE001
                    out[key] = {"completed": False, "stop_reason": "exception",
                                "rows": 0, "items": [], "error": str(exc)}
            return out

    log(f"读 {len(cred_map)} 台：sysName + 桥端口映射 + lldpRem 三列 …")
    probed = await asyncio.gather(*[probe(i) for i in sorted(cred_map)])
    by_id = {x["id"]: x for x in probed}

    # 桥端口号 -> ifIndex（索引是桥端口号，不是 ifIndex——§4.3.4 同款陷阱）
    port_map: dict[int, dict[int, int]] = {}
    for sid, x in by_id.items():
        m = {}
        for oid, v in x["ifmap"]["items"]:
            tail = oid.rsplit(".", 1)[-1]
            try:
                m[int(tail)] = int(v)
            except (TypeError, ValueError):
                continue
        port_map[sid] = m

    # sysName -> 本批设备 id（双向判定与可解析率都靠它）
    sysname_to_id: dict[str, int] = {}
    for sid, x in by_id.items():
        sn = x["dev_sysname"].get("value") if x["dev_sysname"].get("ok") else None
        if sn:
            sysname_to_id.setdefault(sn.strip(), sid)
    print(f"  本机 sysName 标量读到 {len(sysname_to_id)} 台"
          f"（读不到就说明 to_id 全空、还原率必为 0，先查这里）")

    def index_of(items: list[tuple[str, str]]) -> dict[tuple[str, ...], str]:
        """同表三列按 (timeMark, localPortNum, remIndex) 对齐——索引相同才能对齐。"""
        d: dict[tuple[str, ...], str] = {}
        for o, v in items:
            parts = o.split(".")
            d[tuple(parts[-3:])] = v
        return d

    edges: list[dict] = []
    read_fail: list[int] = []
    no_neighbors: list[int] = []
    for sid, x in by_id.items():
        # **列 2 不可达时，以 `lldpRemSysName` 的行数为「有无邻居」的判据**，
        # localPortNum 从它的 OID 索引第 2 段解析。不用列 2 的行数——
        # 那是「0 行且 completed=True」，会被 §4.3 的空表语义当成「这台没有邻居」。
        sy, pd = x["sysname"], x["portid"]
        anchor = x.get("localport") or sy
        anchor_key = "localport" if x.get("localport") else "sysname"
        # 任一要用的列没走完 -> 这批邻居不完整，整台不进分母（残表不能当整表）
        need = [sy, pd] + ([x["localport"]] if x.get("localport") else [])
        if not all(c["completed"] for c in need):
            read_fail.append(sid)
            continue
        if anchor["rows"] == 0:
            no_neighbors.append(sid)   # 未开 LLDP 或 lldpRemEntry 未纳入读视图（§12）
            continue
        sy_map, pd_map = index_of(sy["items"]), index_of(pd["items"])
        # localPortNum 一律从 sysname 列的索引里取（列 2 不可达时也只能这样）
        lp_map = index_of(x["localport"]["items"]) if x.get("localport") else {}
        from_sys = (x["dev_sysname"].get("value") or "").strip()
        # 行序以锚列（sysname）为准：它是唯一总能读到数据的那一列
        row_keys = list(sy_map.keys())
        for key in row_keys:
            _time_mark, local_port, _rem_index = key
            try:
                local_portnum = int(local_port)
            except ValueError:
                continue
            to_sys = sy_map.get(key, "").strip()
            edges.append({
                "from_id": sid, "from_sysname": from_sys,
                "local_portnum": local_portnum,
                "local_ifindex": port_map.get(sid, {}).get(local_portnum),
                "to_sysname": to_sys, "to_portid": pd_map.get(key, ""),
                "to_id": sysname_to_id.get(to_sys),
            })

    # 还原率只做「对方也看到我」这一层，不做端口互指（格式不保证同构，见模块 docstring）
    edges_by_from: dict[int, list[dict]] = {}
    for e in edges:
        edges_by_from.setdefault(e["from_id"], []).append(e)
        e["resolved"] = e["to_id"] is not None
    for e in edges:
        back = edges_by_from.get(e["to_id"], []) if e["to_id"] is not None else []
        e["bidirectional"] = any(b["to_sysname"] == e["from_sysname"] for b in back)

    single = len(edges)
    resolved = [e for e in edges if e["resolved"]]
    bid = [e for e in edges if e["bidirectional"]]
    unresolved = [e for e in edges if not e["resolved"]]
    unmapped = [e for e in edges if e["local_ifindex"] is None]

    print("\n" + "=" * 96)
    print("§15.5 拓扑还原率（2026-10-14 实测，第一份量化数据）")
    print("=" * 96)
    print(f"  单侧声称的有向链路        {single}")
    print(f"  双向确认的链路            {len(bid)}")
    if single:
        print(f"  **链路还原率**            {len(bid) / single * 100:.1f}%")
        print(f"  邻居 sysName 可解析       {len(resolved)} / {single}"
              f"  ({len(resolved) / single * 100:.1f}%)")
        print(f"  sysName 不匹配（未纳管）  {len(unresolved)} 条  "
              f"{sorted({e['to_sysname'] for e in unresolved})[:8]}")
        print(f"  桥端口号映射不到 ifIndex   {len(unmapped)} 条")
    print(f"\n  LLDP 列读失败的设备        {len(read_fail)} 台 {sorted(read_fail)}")
    print(f"  0 邻居（未开/无读视图）    {len(no_neighbors)} 台 {sorted(no_neighbors)}")
    print(f"  sysName 归到本批设备       {len(sysname_to_id)} 台")

    out = {"columns_used": oids, "sysname_to_id": sysname_to_id,
           "edges": edges, "read_fail": sorted(read_fail),
           "no_neighbors": sorted(no_neighbors),
           "metrics": {"single": single, "bidirectional": len(bid),
                       "reduction_rate": round(len(bid) / single, 4) if single else None,
                       "resolved": len(resolved), "unresolved": len(unresolved),
                       "unmapped_ifindex": len(unmapped)}}
    (HERE / "a6_lldp_topo.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"拓扑明细已落 {HERE.name}/a6_lldp_topo.json")
    return 0


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ("verify", "graph"):
        print(__doc__)
        return 2
    return asyncio.run(cmd_verify() if sys.argv[1] == "verify" else cmd_graph())


if __name__ == "__main__":
    raise SystemExit(main())
