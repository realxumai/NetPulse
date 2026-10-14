"""补测：华为私有 MIB 的**第二棵**子树（FutureMatrix / 56813）。

上一脚本 `collect_dot27.py` 的私有三列用的是 2011 那棵，全部 0 行，
自检 GETNEXT 的落点是 `1.3.6.1.4.1.56813.5.2.1.1.1.1.3.…`。这**不足以**推出
「私有表不可用」——`checks.L2MAM_FDB_PORTS` 明确有两棵：

    1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4     华为
    1.3.6.1.4.1.56813.5.25.42.2.1.3.1.4    华为智选 FutureMatrix，同后缀

而且字典序上 `…56813.5.2.…` 排在 `…56813.5.25.…` **之前**，所以从 2011 树
GETNEXT 落到 `5.2.…` 并不能排除 `5.25.42.…` 的存在。必须直接测。

这一脚本只做这一件事：把两棵的对应列各走一遍，谁有行谁就是这台的取数路径，
并顺带把 B2（端口映射两列 ifIndex 逐值比对）补成**在有行的那一棵上**比。

只读。
"""

import asyncio
import json
import pathlib
import sys

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-14-dot27-collection"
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
from netpulse.checks import L2MAM_FDB_PORTS, STANDARD_FDB_FALLBACK  # noqa: E402

SWITCH_ID = 3172

# 后缀与 checks.L2MAM_FDB_PORTS 保持同源：MAC 列用常量，另两列按同一后缀拼。
MAC_COLS = {"2011": L2MAM_FDB_PORTS[0], "56813": L2MAM_FDB_PORTS[1]}
MAP_COLS = {r: f"{root}.5.25.42.1.1.1.3.1.2"
            for r, root in (("2011", "1.3.6.1.4.1.2011"),
                            ("56813", "1.3.6.1.4.1.56813"))}
PVID_COLS = {r: f"{root}.5.25.42.1.1.1.3.1.4"
             for r, root in (("2011", "1.3.6.1.4.1.2011"),
                             ("56813", "1.3.6.1.4.1.56813"))}


async def walk(creds, base, method="bulk", timeout=30.0):
    t0 = __import__("time").perf_counter()
    try:
        rows, rep = await walk_column(creds, _userdata(creds), base,
                                      method=method, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"base": base, "completed": False, "stop_reason": "exception",
                "error": f"{type(exc).__name__}: {exc}", "rows": 0}
    return {"base": base, "completed": bool(rep["completed"]),
            "stop_reason": rep["stop_reason"], "error": rep["error"],
            "rows": len(rows), "seconds": round(__import__("time").perf_counter() - t0, 3),
            "pairs": [(o, v) for o, v in rows]}


async def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        creds = _probe_credentials(keys, sw)

    out: dict = {"switch_id": SWITCH_ID, "method": "bulk"}
    print("两棵私有子树逐列 walk（GETBULK）")
    print(f"{'树':<8}{'列':<10}{'行数':>6}{'秒':>8}  完成  停因")
    print("-" * 66)
    mac_res, map_res, pvid_res = {}, {}, {}
    for tag in ("2011", "56813"):
        mac_res[tag] = await walk(creds, MAC_COLS[tag])
        map_res[tag] = await walk(creds, MAP_COLS[tag])
        pvid_res[tag] = await walk(creds, PVID_COLS[tag])
        for label, r in (("MAC", mac_res[tag]), ("映射", map_res[tag]),
                         ("PVID", pvid_res[tag])):
            mark = "✅" if r["completed"] else "❌"
            print(f"{tag:<8}{label:<10}{r['rows']:>6}{r['seconds']:>8.3f}"
                  f"  {mark}   {r['stop_reason']}")
    out["mac"] = {k: {x: y for x, y in v.items() if x != "pairs"}
                  for k, v in mac_res.items()}
    out["map"] = {k: {x: y for x, y in v.items() if x != "pairs"}
                  for k, v in map_res.items()}
    out["pvid"] = {k: {x: y for x, y in v.items() if x != "pairs"}
                   for k, v in pvid_res.items()}

    hit = next((t for t in ("56813", "2011") if mac_res[t]["rows"] > 0), None)
    print(f"\n这台的私有 MAC 表命中的子树 = {hit or '**两棵都没有**'}"
          f"（库里 mac_source = {sw.mac_source}）")

    # ---- B2 补测：在**有行的那一棵**上与 BRIDGE 兜底列逐值比对 ----
    print("\n" + "=" * 66)
    print("B2 补测：端口映射两列 ifIndex 逐值比对（在有行的私有子树上）")
    print("=" * 66)
    BRIDGE_MAP = "1.3.6.1.2.1.17.1.4.1.2"      # dot1dBasePortIfIndex（BRIDGE-MIB:264）
    b_map = await walk(creds, BRIDGE_MAP)
    print(f"  BRIDGE dot1dBasePortIfIndex {BRIDGE_MAP}"
          f"  {b_map['rows']} 行  completed={b_map['completed']}")

    target = hit
    cmp_out = None
    BRIDGE_MAP = "1.3.6.1.2.1.17.1.4.1.2"      # dot1dBasePortIfIndex（BRIDGE-MIB:264）
    if target:
        # 索引 = 列 OID 之后的部分。私有表索引是 hwL2IfPortNum，单段。
        priv_map = {o[len(MAP_COLS[target]) + 1:]: v
                    for o, v in map_res[target]["pairs"]}
        pub_map = {o[len(BRIDGE_MAP) + 1:]: v for o, v in b_map["pairs"]}
        only_priv = sorted(set(priv_map) - set(pub_map), key=lambda x: int(x))
        only_pub = sorted(set(pub_map) - set(priv_map), key=lambda x: int(x))
        diff = {k: (priv_map.get(k), pub_map.get(k))
                for k in sorted(set(priv_map) & set(pub_map), key=lambda x: int(x))
                if priv_map.get(k) != pub_map.get(k)}
        same_vals = len(set(priv_map.values()) & set(pub_map.values()))
        print(f"  私有列（{target}）{len(priv_map)} 行    BRIDGE 列 {len(pub_map)} 行")
        print(f"  逐索引相同条目里值不同的：{len(diff)}    "
              f"只在私有：{len(only_priv)}    只在 BRIDGE：{len(only_pub)}")
        print(f"  **两列值集合交集大小 = {same_vals}**")
        for k, (a, b) in list(diff.items())[:10]:
            print(f"    索引 {k:>4}:  私有 ifIndex={a}   BRIDGE ifIndex={b}")
        for k in only_priv[:6]:
            print(f"    只在私有  索引 {k:>4}:  ifIndex={priv_map[k]}")
        cmp_out = {"private_tree": target, "private_rows": len(priv_map),
                   "bridge_rows": len(pub_map), "diff_by_index":
                       {k: {"private": a, "bridge": b} for k, (a, b) in diff.items()},
                   "only_private": only_priv, "only_bridge": only_pub,
                   "shared_values": same_vals}
    else:
        print("  两棵私有子树都没有行，无法比对——B2 只能记 BRIDGE 一侧的映射")
        cmp_out = {"private_tree": None, "bridge_rows": len(b_map["pairs"])}
    out["port_map_compare"] = cmp_out
    out["bridge_map_rows"] = b_map["rows"]
    out["mac_pairs_sample"] = {t: mac_res[t]["pairs"][:5] for t in mac_res
                               if mac_res[t]["pairs"]}

    (HERE / "private_trees.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细已落 {HERE.name}/private_trees.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
