"""56813 私有子树的真机样本采集（**纯只读**）。

计划与判据见同目录 `NOTES.md`。**这里只负责取与判，不改任何设备、不写数据库。**

## 复用哪些既有实现（不复写）

| 需要 | 用谁 | 为什么不是自己写 |
|---|---|---|
| walk 一张表的一列 | `netpulse.snmp_walk.walk_column()` | AGENTS 铁律：SNMP walk 只有一份实现，逐表差异用 `method` 表达 |
| USM / community 组装 | `netpulse.mac_probe._userdata()` | v3 的算法/协议映射都在那里 |
| 凭证解密 | `netpulse.services._switch_probe_credentials()` | **从 `credential_profiles` 档案现解**，不读 `switches` 的解析快照（快照可能过期） |

**唯一的重复**：预筛那一次 GET 自己写，没复用 `mac_probe._get_scalars()`。
原因不是图省事：`_get_scalars` 把「无响应 / 认证错 / 设备不报该对象」**全压成 `{}`**，
而本脚本必须把这三类分开——**否则「设备临时不在线」与「我们自己没配好」分不开**，
就会把探针的错记成设备的错（本仓库已因此栽过多次）。
**这是一处已知重复**：将来应把 `_get_scalars` 改成返回 `(values, reason)`，两处共用。

## 三态，不是两态

`ok` / `partial`（读到但没走完，**不参与结论**）/ `skipped`（本轮没采到，**原因必须枚举**）。
**`auth_error` 归失败而不是 skipped** —— 凭证不对不能赖设备。

## 用法

```powershell
# 试点 3 台（默认按固件分散挑，先验探针再谈设备结论）
backend\\.venv\\Scripts\\python.exe -X utf8 test\\2026-10-15-56813-sampling\\collect_56813_samples.py --trial 3

# 指定设备
… collect_56813_samples.py --ips 192.127.241.51,192.127.241.52

# 预筛全网（只发 1 次 GET/台，不 walk），看有多少 56813、哪些不在线
… collect_56813_samples.py --prescreen-only
```
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402  必须先导入，否则 `dm+dmPython://` 方言不注册
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402

OUT = Path(__file__).resolve().parent

# 56813 与 2011 的四个采集目标。**索引布局不在这里假设**，一律记原始 OID，
# 解码放在对拍阶段——**先记原样再解释，解释错了还能回看原始证据**。
# 两棵私有子树的根。**上一版把 56813 的根写死成常量**，于是采 2011 组时
# 私有列一律 0 行、22 台全 FAIL —— **那是探针的 OID 写错了，不是设备没有这张表**。
# 「探针的错」与「设备的缺陷」在返回值上一样（0 行），**必须先查自己的 OID**。
# 两棵树的其余布局按推断是同构的（见 NOTES），但**根不同是事实，不是推断**。
FAMILY_ROOT = {
    "56813": "1.3.6.1.4.1.56813.5.25.42",
    "2011": "1.3.6.1.4.1.2011.5.25.42",
}
FMI = FAMILY_ROOT["56813"]          # 保留旧名，probe 脚本仍 import 它
COL_FDB_PORT_SUFFIX = ".2.1.3.1.4"        # FDB 的端口列（值即 ifIndex）
COL_MAP_IFINDEX_SUFFIX = ".1.1.1.3.1.2"  # hwL2IfPortIfIndex：二层接口号 → ifIndex
STD_FDB_PORT = "1.3.6.1.2.1.17.4.3.1.2"  # 标准兜底 dot1dTpFdbPort：桥端口号
STD_BASE_IFINDEX = "1.3.6.1.2.1.17.4.4.1.1"  # dot1dTpPort（**不是** dot1dBasePortIfIndex，见下）
# **真正做桥端口号 → ifIndex 换算的是 `1.3.6.1.2.1.17.1.4.1.2`（dot1dBasePortIfIndex，
# 在 `dot1Base` 子树 `.17.1.4` 下）**。我先前把 `…17.4.4.1.1` 当成它，
# 那是 **`dot1dTpPort`**（值本来就是 ifIndex，所以「恒等」是正常的）；
# 又把 `…17.4.4.1.2` 当成 `dot1dBasePort`，那是 **`dot1dTpPortMaxInfo`**（1500 是上限值，正常）。
# **两次都靠解析器 `resolve_oids.py` 核出真身**，不是靠记忆。
STD_BRIDGE_PORT = "1.3.6.1.2.1.17.1.4.1.1"      # dot1dBasePort（索引=桥端口，值=桥端口号）
STD_BRIDGE_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"  # dot1dBasePortIfIndex（索引=桥端口，值=ifIndex）
SYSOBJECTID = "1.3.6.1.2.1.1.2.0"
SYSDESCR = "1.3.6.1.2.1.1.1.0"
SYSNAME = "1.3.6.1.2.1.1.5.0"
SYSUPTIME = "1.3.6.1.2.1.1.3.0"

# 快速失败：**离线设备不该拖掉整轮**。walk_column 文档写明调 timeout 没用，
# 要调的是 snmp_timeout / snmp_retries（PySNMP 在传输层超时报的是 errorIndication）。
FAST = dict(timeout=6.0, snmp_timeout=2.0, snmp_retries=0)

SKIP_REASONS = ("no_response", "auth_error", "not_snmp", "unknown_vendor",
                "budget_exceeded", "stale")


# --------------------------------------------------------------------------- 预筛
async def prescreen(credentials: dict) -> tuple[dict, str | None]:
    """一次 GET 取四个标量。返回 `(值, 失败原因)`；**失败原因不为 None 就是没采到**。

    **不复用 `mac_probe._get_scalars`**：它把三类失败压成 `{}`（见模块 docstring）。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd,
    )
    from pysnmp.proto import rfc1905

    engine = SnmpEngine()
    oids = [SYSOBJECTID, SYSDESCR, SYSNAME, SYSUPTIME]
    try:
        target = await UdpTransportTarget.create(
            (credentials["ip_address"], 161), timeout=2, retries=0)
        ei, es, _i, vbs = await asyncio.wait_for(
            get_cmd(engine, _userdata(credentials), target, ContextData(),
                    *[ObjectType(ObjectIdentity(o)) for o in oids]),
            timeout=5)
    except asyncio.TimeoutError:
        return {}, "no_response"
    except Exception as exc:                       # noqa: BLE001
        return {}, f"no_response:{type(exc).__name__}"
    finally:
        engine.close_dispatcher()

    if ei:
        # **认证错与无响应必须分开**：前者是我们的凭证问题，不能记成设备不在线。
        text = str(ei)
        reason = "auth_error" if ("authorization" in text.lower()
                                  or "authentication" in text.lower()
                                  or "usm" in text.lower()) else "no_response"
        return {}, f"{reason}:{text[:80]}"
    if es:
        return {}, f"no_response:errorStatus={es.prettyPrint()[:60]}"
    if not vbs:
        return {}, "no_response:empty"

    out: dict[str, str] = {}
    for oid, varbind in zip(oids, vbs):
        value = varbind[1]
        if isinstance(value, (rfc1905.NoSuchObject, rfc1905.NoSuchInstance,
                              rfc1905.EndOfMibView)):
            continue
        text = str(value)
        if text:
            out[oid] = text
    if SYSOBJECTID not in out:
        # 回应了但没有 sysObjectID：**不是不在线**，是这台不按 MIB-II 答
        return out, "not_snmp"
    return out, None


def classify(vendor_oid: str) -> str:
    if vendor_oid.startswith("1.3.6.1.4.1.56813"):
        return "56813"
    if vendor_oid.startswith("1.3.6.1.4.1.2011"):
        return "2011"
    return "other"


# --------------------------------------------------------------------------- 采集
async def collect_one(switch, creds: dict, identity: dict, method: str,
                      stale_seconds: float, group: str = "56813",
                      only: tuple[str, ...] | None = None) -> dict:
    """一台设备的完整样本。**各列紧挨着读**，并记录真实间隔。

    `group` 决定私有子树的根（56813 / 2011）—— **根不同是事实，不是推断**。
    `only` 是列名白名单（N1 补采只读两列用）；**默认 None = 全读，与历史行为一致**。
    """
    userdata = _userdata(creds)
    root = FAMILY_ROOT[group]
    targets = [
        ("fdb_port_private", root + COL_FDB_PORT_SUFFIX, "bulk"),
        ("map_ifindex_private", root + COL_MAP_IFINDEX_SUFFIX, "bulk"),
        ("fdb_port_std", STD_FDB_PORT, "bulk"),
        ("bridge_port_std", STD_BRIDGE_PORT, "bulk"),
        ("bridge_ifindex_std", STD_BRIDGE_IFINDEX, "bulk"),
    ]
    if only:
        keep = set(only)
        targets = [t for t in targets if t[0] in keep]
    started = time.time()
    columns: dict[str, dict] = {}
    stamps: list[float] = []
    for name, base, m in targets:
        t0 = time.time()
        rows, report = await walk_column(creds, userdata, base, method=m, **FAST)
        stamps.append(time.time())
        columns[name] = {
            "oid_base": base,
            "method": m,
            "rows": len(rows),
            "values": [[oid, value] for oid, value in rows],
            "completed": report.get("completed"),
            "stop_reason": report.get("stop_reason"),
            "error": report.get("error"),
            "crossed_mid_walk": report.get("crossed_mid_walk"),
            "requests": report.get("requests"),
            "seconds": round(time.time() - t0, 3),
        }
        # 中途失败就没必要继续读了：后面的列同样不可信，而且会白等
        if report.get("stop_reason") != "end_of_column":
            break

    span = (stamps[-1] - stamps[0]) if len(stamps) > 1 else 0.0
    stale = span > stale_seconds
    if stale:
        # **间隔过长 → 老化造成的差异会被误读成「布局不同」**，样本降级
        for column in columns.values():
            column["stale"] = True
    return {
        "source": {"kind": "real", "collected_at": datetime.now(timezone.utc).isoformat()},
        "switch_id": switch.id,
        "ip": switch.ip_address,
        "db_name": switch.name,
        "db_firmware": switch.firmware_version,
        "db_mac_source": switch.mac_source,
        "group": group,
        "private_root": root,
        "identity": {"sysObjectID": identity.get(SYSOBJECTID),
                     "sysDescr": identity.get(SYSDESCR),
                     "sysName": identity.get(SYSNAME),
                     "sysUpTime": identity.get(SYSUPTIME)},
        "timing": {"read_span_seconds": round(span, 3),
                   "stale_threshold": stale_seconds,
                   "stale": stale,
                   "total_seconds": round(time.time() - started, 3)},
        "columns": columns,
    }


# --------------------------------------------------------------------------- 主流程
def load_switches() -> list:
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    engine = make_engine(pwd)
    out = []
    with Session(engine) as session:
        switches = session.scalars(
            select(Switch).where(Switch.is_active == True).order_by(Switch.id)).all()
        # **一次取齐档案，按 id 建索引** —— 逐台查库在 77 台上是 77 次往返
        profiles = {p.id: p for p in session.scalars(select(CredentialProfile)).all()}
        for switch in switches:
            out.append({
                "id": switch.id, "ip": switch.ip_address, "name": switch.name,
                "vendor": switch.vendor, "firmware": switch.firmware_version,
                "mac_source": switch.mac_source,
                "snmp_profile_id": switch.snmp_profile_id,
                "profile": profiles.get(switch.snmp_profile_id),
            })
    return keys, out


async def run(args) -> int:
    keys, switches = load_switches()
    if args.ips:
        wanted = {ip.strip() for ip in args.ips.split(",") if ip.strip()}
        switches = [s for s in switches if s["ip"] in wanted]
    # **不在这里按组过滤** —— 分组要等预筛读出 sysObjectID 才知道（`classify()`）。
    # 上一版写成 `switches = [s for s in switches if args.group == "all"] or switches`
    # （拿字符串和 dict 比），**结果永远不生效、也不报错** —— 又一个「看起来在工作」的过滤器。

    print(f"台账里 is_active 的开关 {len(switches)} 台；"
          f"SNMP 档案按 switches.snmp_profile_id 逐台解析（不读 switches 的快照）\n")

    results, skipped, candidates = [], [], []
    for item in switches:
        if item["vendor"] != "huawei":
            skipped.append({"ip": item["ip"], "switch_id": item["id"],
                            "reason": "unknown_vendor",
                            "detail": f"vendor={item['vendor']}（一期只适配华为，不登录）"})
            continue
        if item["profile"] is None:
            skipped.append({"ip": item["ip"], "switch_id": item["id"],
                            "reason": "auth_error",
                            "detail": f"snmp_profile_id={item['snmp_profile_id']} 找不到档案"})
            continue
        creds = _switch_probe_credentials(keys, item["ip"], item["profile"], None)
        identity, reason = await prescreen(creds)
        if reason:
            skipped.append({"ip": item["ip"], "switch_id": item["id"],
                            "reason": reason.split(":")[0], "detail": reason})
            print(f"  [skip] {item['ip']:<16} {reason[:70]}")
            continue
        group = classify(identity.get(SYSOBJECTID, ""))
        candidates.append((item, creds, identity, group))
        print(f"  [ok]   {item['ip']:<16} {group:<6} "
              f"{(identity.get(SYSDESCR) or '')[:38]}")

    print(f"\n预筛完成：可采 {len(candidates)} 台，跳过 {len(skipped)} 台")
    by_group: dict[str, int] = {}
    for _i, _c, _idn, g in candidates:
        by_group[g] = by_group.get(g, 0) + 1
    print(f"分组：{by_group}")

    if args.prescreen_only:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        # **`newline="\n"` 不能省**：`write_text` 默认走 `open(mode="w")`，
        # Windows 上会把 `\n` 翻成 `\r\n` —— 本轮 158 份样本就是这么变成 CRLF 的，
        # git 入库时归一化、工作区却留着 CRLF，于是「git diff 干净、校验脚本报行尾不对」。
        # 本文件所有写文件的调用都必须带这个参数。
        (OUT / f"prescreen-{stamp}.json").write_text(
            json.dumps({"candidates": [{"switch_id": i["id"], "ip": i["ip"],
                                        "group": g, "identity": idn}
                                       for i, _c, idn, g in candidates],
                        "skipped": skipped, "by_group": by_group},
                       ensure_ascii=False, indent=2),
            encoding="utf-8", newline="\n")
        print("只做预筛，未采集任何表。")
        return 0

    # 试点：按固件分散挑，避免 3 台全是同一版固件
    targets = [c for c in candidates if c[3] == args.group]
    if args.trial:
        seen_fw, picked = set(), []
        for cand in targets:                      # 先每个固件取一台
            fw = cand[0]["firmware"]
            if fw not in seen_fw:
                seen_fw.add(fw)
                picked.append(cand)
        for cand in targets:                      # 不够再按 id 补齐
            if len(picked) >= args.trial:
                break
            if cand not in picked:
                picked.append(cand)
        targets = picked[:args.trial]
    print(f"\n本轮采集目标：{len(targets)} 台（{args.group} 组）")
    if not targets:
        print(f"没有可采的 {args.group} 设备。")
        return 0

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = OUT / args.outdir
    out_dir.mkdir(exist_ok=True)
    only = tuple(c.strip() for c in args.cols.split(",") if c.strip()) or None
    if only:
        print(f"列白名单：{list(only)}（其余列不读）")
    for item, creds, identity, group in targets:
        print(f"\n采 {item['ip']} (id={item['id']}, fw={item['firmware']}, {group}) …")
        sample = await collect_one(_fake_switch(item), creds, identity,
                                   args.method, args.stale_seconds, group,
                                   only=only)
        path = out_dir / f"{stamp}-{item['id']}.json"
        path.write_text(json.dumps(sample, ensure_ascii=False, indent=2),
                        encoding="utf-8", newline="\n")   # 行尾见 prescreen 处的注释
        for name, column in sample["columns"].items():
            print(f"   {name:<22} rows={column['rows']:<5} "
                  f"completed={column['completed']} stop={column['stop_reason']} "
                  f"{column['seconds']}s")
        print(f"   读间隔跨度 {sample['timing']['read_span_seconds']}s"
              f"{'  ★已标 stale' if sample['timing']['stale'] else ''}")
        print(f"   -> {path.name}")
        results.append(sample)

    # **补采轮不许覆盖主轮的 `skipped.json`** —— 它与 `prescreen-*.json` 一样是证据。
    # 10-15 下午真踩过一次：补采四台时按默认 `outdir=raw` 走到这条分支，把上午那份覆盖了，
    # 靠 `git checkout` 才拿回来。**已存在的跳过文件一律不覆盖**，改写带时间戳的新文件。
    skipped_path = (OUT / "skipped.json" if args.outdir == "raw"
                    else OUT / f"skipped-{args.outdir}.json")
    if skipped_path.exists():
        skipped_path = skipped_path.with_name(
            f"{skipped_path.stem}-{stamp}{skipped_path.suffix}")
        print(f"  ★ 目标跳过文件已存在，改为写 {skipped_path.name}（不覆盖既有证据）")
    skipped_path.write_text(json.dumps(
        {"updated_at": datetime.now(timezone.utc).isoformat(),
         "skipped": skipped}, ensure_ascii=False, indent=2),
        encoding="utf-8", newline="\n")                 # 行尾见 prescreen 处的注释
    print(f"\n本轮：采集 {len(results)} 台 / 跳过 {len(skipped)} 台"
          f"（明细见 {skipped_path.name}）")
    return 0


def _fake_switch(item):
    """`collect_one` 只用到 `id` / `ip_address` / `name` / `firmware_version` / `mac_source`，
    而 `load_switches` 为了批量查库已经把它们摘成了 dict。**别把 ORM 对象带出 Session。**"""

    class _S:
        pass

    s = _S()
    s.id = item["id"]
    s.ip_address = item["ip"]
    s.name = item["name"]
    s.firmware_version = item["firmware"]
    s.mac_source = item["mac_source"]
    return s


def main() -> int:
    parser = argparse.ArgumentParser(description="56813 真机样本采集（只读）")
    parser.add_argument("--ips", help="只采这些 IP，逗号分隔")
    parser.add_argument("--group", default="56813", help="56813 / 2011 / all（默认 56813）")
    parser.add_argument("--trial", type=int, default=0, help="试点台数，按固件分散挑")
    parser.add_argument("--method", default="bulk", choices=("bulk", "next"))
    parser.add_argument("--stale-seconds", type=float, default=10.0,
                        help="读间隔超过这个秒数就标 stale（老化 300 秒）")
    parser.add_argument("--prescreen-only", action="store_true",
                        help="只做 1 次 GET/台 的预筛，不 walk 任何表")
    parser.add_argument("--outdir", default="raw",
                        help="样本子目录（默认 raw；N1 补采用 raw_n1，避免与主轮混淆）")
    parser.add_argument("--cols", default="",
                        help="逗号分隔的列名白名单，空=全读（默认行为不变）")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
