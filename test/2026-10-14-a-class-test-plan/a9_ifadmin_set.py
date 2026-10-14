"""A9：`ifAdminStatus` 的 SNMP SET 通道 —— §15.3 标 ❌ 的那一半。

## 为什么这一项要格外小心

这是本次断连前窗口里**唯一真正改设备状态**的项（A8 的 v2c 对照只是加读凭证）。
所以脚本做成两步，**默认不发任何 SET**：

    python a9_ifadmin_set.py plan              # 只读：列出接口、ifIndex、基线状态
    python a9_ifadmin_set.py apply --port 5    # 显式指定实验端口才执行

`apply` 里有两道硬闸，任一不过直接拒绝：

1. **端口白名单**：只允许 `EXPERIMENT_PORTS` 里的实验端口，且**先过禁碰清单**——
   `GE0/0/1` 与 `GE0/0/48` 是上联 / uplink-trunk，`Vlanif241`、`NULL0`、`MEth0/0/1`
   是管理与骨干通道，**碰了可能把自己或整段网络踢下线**。禁碰清单优先级更高，
   即使它同时出现在白名单里也拒绝。
2. **ifIndex 必须由 `ifName` 解析得到**，不允许直接传 ifIndex——传数字就等于
   绕过名字校验，而端口角色是按名字认定的（§4.3.4 端口双字段存储）。

## 三种结局都是有效结论

| 结局 | 判据 | 含义 |
|---|---|---|
| **SET 可用** | 4 步全过：down 被受理且读回变化、up 被受理且读回回到基线 | `shutdown` 多一条第二通道 |
| **SET 不可用** | SET 返回 `noAccess` / `authorizationError` / `notWritable` | **enforce 只能走 CLI**——这是有效结论，不是失败。v3 的读写由 VACM 视图控制，与 `write_community` 为空无关（§7.6.9.6） |
| **受理但未生效** | SET 返回 success，但读回 `ifAdminStatus` 没变 | **单列，不算通过**；记下返回值供排查 |

判据必须**解析返回值 + 读回确认**，不许只看「没抛异常」（§15.3 同款纪律）。
SET 是异步的，**读回才算数**。

## 边界

- 全程**不执行任何 save / `save_config()`**——设备重启后端口必须自动恢复，
  这是最后一道兜底（AGENTS.md 不可回退约束）。
- down → up 之间只 sleep 数秒。
- **恢复预案**：若 SET `up` 失败且 `ifOperStatus` 仍非 up，**人工用 SSH
  `undo shutdown` 兜底**（10-14 基线已验证该通道）。脚本只提示、不自动执行，
  因为那是另一条写通道，应由人决定。
- 实验后用 `display current-configuration interface` 复核启动配置无残留。

## OID 来源

`ifAdminStatus` / `ifOperStatus` / `ifDescr` 由
`test/2026-10-13-measure-plan/resolve_oids.py` **从 `vendor/mibs` 原文解析**：

    ifEntry      1.3.6.1.2.1.2.2.1
    ifDescr      1.3.6.1.2.1.2.2.1.2
    ifAdminStatus 1.3.6.1.2.1.2.2.1.7     <- ifEntry 第 7 列
    ifOperStatus  1.3.6.1.2.1.2.2.1.8     <- ifEntry 第 8 列

**不是** `1.3.6.1.2.1.2.1.7`——本仓库已因层级记错栽过多次（`dot1dTpPort`、
`dot1dBasePortTable`、`hwL2IfPortIfIndex`），所以这里照原文写、不写记忆里的编号。
`ifName` 属 IF-MIB（`1.3.6.1.2.1.31.1.1.1.1`），`vendor/mibs` 里**没有** IF-MIB，
但该列已被 B1 / A4 实测走通（作为 6 列之一每轮都在读），故直接用。
"""

from __future__ import annotations

import argparse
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

TARGET_ID = 3172                      # .27，唯一可写设备

IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"             # IF-MIB（vendor/mibs 无原文，实测在用）
IF_ADMIN_STATUS = "1.3.6.1.2.1.2.2.1.7"         # resolve_oids.py 解析：ifEntry 第 7 列
IF_OPER_STATUS = "1.3.6.1.2.1.2.2.1.8"          # ifEntry 第 8 列

DOWN, UP = 2, 1

# 只允许动这些实验端口（10-14 写入类基线划出的可写范围）
EXPERIMENT_PORTS = {5, 6, 10, 11, 2}      # 端口号：GE0/0/2~6、GE0/0/10~12 中挑几个
EXPERIMENT_NAMES = {
    f"GigabitEthernet0/0/{n}" for n in EXPERIMENT_PORTS
} | {f"GE0/0/{n}" for n in EXPERIMENT_PORTS}

# 禁碰：uplink-trunk、管理通道、骨干口。优先级高于白名单
FORBIDDEN = {
    "GigabitEthernet0/0/1", "GigabitEthernet0/0/48", "GE0/0/1", "GE0/0/48",
    "Vlanif241", "NULL0", "MEth0/0/1", "Eth-Trunk0", "LoopBack0",
}

SETTLE = 3.0            # down 之后等几秒再读回

# **错误码 -> 结论**。每个码的含义不同，处置也不同，**不能一律写成「SET 不可用」**。
# 尤其 `exception` 是**本地构造错、包根本没发出去**，拿它当设备结论就是把探针的错
# 写成设备的错——2026-10-14 第一次跑就栽在这（见 `set_scalar` 的 docstring）。
STATUS_VERDICT = {
    16: "SET_不可用（VACM 授权限制：认证通过但该视图不允许写）",
    22: "SET_不可用（notWritable：对象对该版本不可写）",
    6:  "SET_不可用（noAccess：视图里没有这个对象）",
    2:  "OID_不存在（noSuchName，探针的 OID 可能是错的）",
    7:  "值不被接受（wrongValue）",
    8:  "行不存在（noCreation / noInstance，OID 的索引在设备上不存在）",
    9:  "行已存在（rowExists）",
    10: "值长度不一致（inconsistentValue）",
    11: "违反读视图（inconsistentName）",
    12: "写视图里没有该对象（writeOnly / noSuchObject）",
}


def _verdict_of(res: dict) -> str:
    """把一次 SET 的返回值映射成结论。**区分「设备拒绝」与「探针没发出去」。**"""
    if res.get("kind") == "exception":
        return "**探针问题，不作结论**（包没发出去，见 set_scalar 的 docstring）"
    if res.get("kind") == "error_indication":
        return f"**传输层失败**（{res.get('detail')}）——不能归为设备拒绝"
    code = res.get("error_status")
    return STATUS_VERDICT.get(code, f"未分类的 errorStatus={code}（{res.get('detail')}）")


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with (HERE / "a9_progress.log").open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def load_target() -> tuple[dict, dict]:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == TARGET_ID)).one()
        creds = _probe_credentials(keys, sw)
        return creds, {"ip": str(sw.ip_address), "name": sw.name, "model": sw.model}


async def walk_col(creds, oid, timeout=30.0):
    rows, rep = await walk_column(creds, _userdata(creds), oid,
                                  method="bulk", timeout=timeout)
    items = [(str(o), str(v)) for o, v in
             (rows.items() if isinstance(rows, dict) else rows)]
    return {"completed": bool(rep["completed"]), "rows": len(items), "items": items}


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


async def set_scalar(creds, oid, value, timeout=20.0):
    """返回结构化结果——错误码本身就是结论，不要吞掉。

    **varbind 的值必须传 pyasn1 对象，不能传 Python `int`**：
    `pysnmp==7.1.30` 的 `ObjectType.__init__` 标注是 `SimpleAsn1Type`，
    传原生 `int` 会在本地抛 `AttributeError: 'int' object has no attribute 'getTagSet'`
    ——**包根本没发出去**。2026-10-14 第一次跑就是这样，脚本还把它记成
    「SET_不可用」，**差点把探针的构造错误写成设备的结论**。
    正确的类型来自 `pysnmp.proto.rfc1902.Integer`（注意**不是** `pyasn1.type.Integer`，
    那个名字不存在，`pyasn1.type.univ.Integer` 才是 pyasn1 的整数类）。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, set_cmd,
    )
    from pysnmp.proto import rfc1902

    engine = SnmpEngine()
    try:
        t = await UdpTransportTarget.create((creds["ip_address"], 161),
                                            timeout=4, retries=1)
        vb = ObjectType(ObjectIdentity(oid), rfc1902.Integer(value))
        ei, es, _i, vbs = await asyncio.wait_for(
            set_cmd(engine, _userdata(creds), t, ContextData(), vb),
            timeout=timeout)
        if ei:
            return {"ok": False, "kind": "error_indication",
                    "detail": str(ei), "oid": oid, "value": value}
        if es:
            # 错误码本身就是结论：authorizationError(16)=VACM 不许写 /
            # notWritable(22)=对象不可写 / noSuchName(2)=对象不存在 / wrongValue(7)
            txt = es.prettyPrint()
            try:
                code = int(es)
            except (TypeError, ValueError):
                code = None
            return {"ok": False, "kind": "status_error", "detail": txt,
                    "error_status": code, "oid": oid, "value": value}
        return {"ok": True, "kind": "success",
                "varbinds": [(str(o), str(v)) for o, v in vbs],
                "oid": oid, "value": value}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "kind": "exception",
                "detail": f"{type(exc).__name__}: {exc}", "oid": oid, "value": value}
    finally:
        engine.close_dispatcher()


async def read_iface(creds, ifindex: int) -> dict:
    return {
        "admin": await get_scalar(creds, f"{IF_ADMIN_STATUS}.{ifindex}"),
        "oper": await get_scalar(creds, f"{IF_OPER_STATUS}.{ifindex}"),
    }


async def resolve_ifindex(creds, port: str) -> dict:
    """按名字找 ifIndex——不接受直接传 ifIndex，否则绕过名字校验。"""
    r = await walk_col(creds, IF_NAME)
    want = port.lower()
    for oid, val in r["items"]:
        if val.strip().lower() == want:
            tail = oid.rsplit(".", 1)[-1]
            return {"found": True, "ifindex": int(tail), "ifname": val,
                    "completed": r["completed"]}
    return {"found": False, "completed": r["completed"],
            "available": sorted({v for _o, v in r["items"]})}


def gate(name: str) -> tuple[bool, str]:
    """两道闸：先禁碰、后白名单。禁碰优先。"""
    n = name.strip()
    if n in FORBIDDEN:
        return False, f"禁碰端口，拒绝：{n}"
    if n not in EXPERIMENT_NAMES:
        return False, f"不在实验端口白名单，拒绝：{n}"
    return True, f"白名单放行：{n}"


async def cmd_plan() -> int:
    creds, meta = load_target()
    log(f"plan（只读）：{meta['ip']} {meta['model']} sysname={meta['name']}")

    ifname = await walk_col(creds, IF_NAME)
    admin = await walk_col(creds, IF_ADMIN_STATUS)
    oper = await walk_col(creds, IF_OPER_STATUS)
    log(f"ifName {ifname['rows']} 行 / ifAdminStatus {admin['rows']} 行 / "
        f"ifOperStatus {oper['rows']} 行  (completed="
        f"{ifname['completed']},{admin['completed']},{oper['completed']})")

    # ifIndex -> 名字 / admin / oper（ifAdmin 与 ifOper 的索引就是 ifIndex）
    def tail_map(items):
        return {int(o.rsplit(".", 1)[-1]): v for o, v in items}

    names = tail_map(ifname["items"])
    admins = tail_map(admin["items"])
    opers = tail_map(oper["items"])

    print(f"\n{'ifIndex':<9}{'接口名':<26}{'admin':<8}{'oper':<8}闸")
    print("-" * 86)
    plan_rows = []
    for idx in sorted(names):
        nm = names[idx]
        ok, why = gate(nm)
        mark = "OK  " if ok else ("BLOCK" if nm in FORBIDDEN else "     ")
        print(f"{idx:<9}{nm:<26}{str(admins.get(idx, '-')):<8}"
              f"{str(opers.get(idx, '-')):<8}{mark} {why if not ok else ''}")
        plan_rows.append({"ifindex": idx, "ifname": nm,
                          "admin": admins.get(idx), "oper": opers.get(idx),
                          "gate_ok": ok, "gate_why": why})

    allowed = [r for r in plan_rows if r["gate_ok"]]
    print(f"\n可通过闸的实验端口 {len(allowed)} 个："
          f"{[(r['ifindex'], r['ifname']) for r in allowed]}")
    print("\n执行：python a9_ifadmin_set.py apply --port <端口号>   "
          "（--port 只填端口号，如 5；按 ifName 校验）")
    print("**全程不 save；down→up 之间 " + str(SETTLE) + " 秒；"
          "SET up 失败则人工 SSH `undo shutdown` 兜底。**")

    (HERE / "a9_plan.json").write_text(json.dumps(
        {"target": meta, "interfaces": plan_rows,
         "allowed": [r["ifname"] for r in allowed]},
        ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"计划已落 {HERE.name}/a9_plan.json（**未发任何 SET**）")
    return 0


async def cmd_apply(port: str) -> int:
    creds, meta = load_target()

    # 同时支持端口号与完整名字两种写法，最终都归到 ifName 再过闸
    candidates = [f"GigabitEthernet0/0/{port}", f"GE0/0/{port}", port]
    chosen = None
    for c in candidates:
        ok, why = gate(c)
        if ok:
            chosen = c
            break
        if "禁碰" in why:
            log(f"!! {why}")
            return 3
    if chosen is None:
        log(f"!! `--port {port}` 不在实验端口白名单，拒绝执行。"
            f"可用：{sorted(EXPERIMENT_PORTS)}")
        return 3

    r = await resolve_ifindex(creds, chosen)
    if not r["found"]:
        # 名字对不上就打印该设备上实际的名字（多半是 GigabitEthernet vs GE 之别）
        log(f"!! 设备上找不到接口名 `{chosen}`，**不发 SET**。"
            f"可用接口：{r.get('available')}")
        return 3

    idx, name = r["ifindex"], r["ifname"]
    ok, why = gate(name)
    if not ok:                     # 第二道闸：解析出的真实名字再过一次
        log(f"!! {why}")
        return 3

    log(f"apply：{name} ifIndex={idx}  （第二道闸通过：{why}）")

    steps: list[dict] = []
    base = await read_iface(creds, idx)
    log(f"  基线  admin={base['admin'].get('value')} oper={base['oper'].get('value')}")
    if not (base["admin"].get("ok") and base["oper"].get("ok")):
        log(f"!! 读基线失败，**不发 SET**：{base}")
        return 3
    base_admin, base_oper = base["admin"]["value"], base["oper"]["value"]
    steps.append({"step": "baseline", "admin": base_admin, "oper": base_oper})

    # 1) down
    s1 = await set_scalar(creds, f"{IF_ADMIN_STATUS}.{idx}", DOWN)
    log(f"  SET down -> {s1['kind']}"
        f"{'  ' + str(s1.get('detail', ''))[:80] if not s1['ok'] else ''}")
    steps.append({"step": "set_down", **s1})
    if not s1["ok"]:
        verdict = _verdict_of(s1)
        log(f"  **结论：{verdict}**（{s1['kind']} / "
            f"{s1.get('error_status')} / {s1.get('detail', '')}）")
        return await finish(steps, verdict, base_admin, base_admin, base_oper)

    await asyncio.sleep(SETTLE)
    after_down = await read_iface(creds, idx)
    log(f"  读回  admin={after_down['admin'].get('value')} "
        f"oper={after_down['oper'].get('value')}")
    steps.append({"step": "read_after_down",
                  "admin": after_down["admin"].get("value"),
                  "oper": after_down["oper"].get("value")})

    admin_now = after_down["admin"].get("value")
    if admin_now == str(DOWN):
        log("  admin 确实变 down，通道生效")
    else:
        log(f"  **admin 未变化（读回 {admin_now}）-> 受理但未生效，单列**")

    # 2) 恢复 up —— 无论上一步是否生效都执行
    s2 = await set_scalar(creds, f"{IF_ADMIN_STATUS}.{idx}", UP)
    log(f"  SET up   -> {s2['kind']}"
        f"{'  ' + str(s2.get('detail', ''))[:80] if not s2['ok'] else ''}")
    steps.append({"step": "set_up", **s2})

    await asyncio.sleep(SETTLE)
    final = await read_iface(creds, idx)
    log(f"  读回  admin={final['admin'].get('value')} "
        f"oper={final['oper'].get('value')}")
    steps.append({"step": "final",
                  "admin": final["admin"].get("value"),
                  "oper": final["oper"].get("value")})

    admin_final, oper_final = final["admin"].get("value"), final["oper"].get("value")

    if not s2["ok"]:
        verdict = "SET_不可用_up阶段"
    elif admin_final == str(base_admin):
        verdict = "通过" if admin_now == str(DOWN) else "受理未生效"
    else:
        verdict = "未回到基线"
    return await finish(steps, verdict, base_admin, admin_final, oper_final,
                        ifindex=idx, ifname=name)


async def finish(steps, verdict, base_admin, admin_final, oper_final,
                 ifindex=None, ifname=None) -> int:
    recovered = admin_final == base_admin
    print("\n" + "=" * 78)
    print(f"A9 结论：{verdict}")
    print(f"  基线 admin={base_admin}  最终 admin={admin_final} oper={oper_final}")
    print(f"  回到基线：{'是' if recovered else '**否**'}")
    if verdict == "通过":
        print("  -> `ifAdminStatus` 的 SNMP SET 通道**可用**，enforce 有第二条路")
    elif verdict.startswith("SET_不可用"):
        print("  -> SET 通道**不可用**，**enforce 只能走 CLI**——这是有效结论。")
        print("     v3 的读写由 VACM 视图控制（§7.6.9.6）：**读得通不等于写得了**，")
        print("     所以 `write_community` 为空、auth/priv 全对，都推不出 SET 可用。")
    elif verdict.startswith("探针问题") or verdict.startswith("传输层失败"):
        print("  -> **本次不作任何设备结论**，修好探针重跑")
    elif verdict.startswith("OID_不存在") or verdict.startswith("行不存在"):
        print("  -> **OID 或索引有问题**，先查探针再谈设备")
    elif verdict == "受理未生效":
        print("  -> SET 被受理但状态没变，**不算通过**；记返回值待排查")
    else:
        print("  -> 未回到基线，**需人工 SSH `undo shutdown` 兜底**")
    if not recovered:
        print("  **恢复预案：SSH 到设备执行 `undo shutdown`，"
              "然后 `display current-configuration interface` 复核无残留。**")
    print("  全程未执行 save / `save_config()`。")

    (HERE / "a9_set_result.json").write_text(json.dumps(
        {"verdict": verdict, "ifindex": ifindex, "ifname": ifname,
         "base_admin": base_admin, "admin_final": admin_final,
         "oper_final": oper_final, "recovered": recovered, "steps": steps},
        ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"结果已落 {HERE.name}/a9_set_result.json")
    return 0 if recovered else 4


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan", help="只读：列接口与闸")
    pa = sub.add_parser("apply", help="执行 SET（过两道闸）")
    pa.add_argument("--port", required=True, help="端口号或完整接口名")
    a = ap.parse_args()

    if a.cmd == "plan":
        return asyncio.run(cmd_plan())
    return asyncio.run(cmd_apply(a.port))


if __name__ == "__main__":
    raise SystemExit(main())
