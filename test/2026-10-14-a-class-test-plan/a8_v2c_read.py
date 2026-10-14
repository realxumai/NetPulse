"""A8：SNMPv2c 对照 —— §15.1 里「§7.6.9 的算法路径可用」那一格。

## 为什么它是四项里写操作最多的

2026-10-14 读 `.27` 的 running-config（`test/2026-10-14-dot27-collection/running_config_full.txt`
L236-243）得到的基线是：

    snmp-agent sys-info version v3            <- **只允许 v3**
    snmp-agent group v3 nms01 privacy read-view HWview
    snmp-agent usm-user v3 u1  … sha … aes128

**没有 `snmp-agent community`，版本也只开了 `v3`。** 所以要拿 community 走 v2c，
必须先改设备的**全局 SNMP 安全配置**——比 A9 的单端口 SET 影响面更大。
于是拆成四个独立子命令，**每一步都读回配置**，任何一步报错就停：

    python a8_v2c_read.py status    # 只读：dump snmp 配置，落基线
    python a8_v2c_read.py enable    # 写：开 v2c + 建只读 community，读回，验 v3 仍通
    python a8_v2c_read.py compare   # 只读：v2c 与 v3 各读一次，对照 MAC 集合
    python a8_v2c_read.py revert    # 写：拆 community + 关 v2c，读回复核
    python a8_v2c_read.py restore   # 写：兜底，无条件执行固定恢复序列

**`revert` 是必做的，不是可选的。** 忘了它的后果是设备长期开着 v1/v2c——
那两个版本没有认证与加密，等同于把 FDB 表和配置暴露给同网段任何人。
`restore` 是兜底：`revert` 半路失败（命令报错、SSH 断）时用它重来。

## 三道保险

1. **`enable` 后立刻验 v3 通道**。若改版本把 v3 弄断了，当前会话还在，
   立刻 `revert` 可以恢复——SNMP 断了不影响 SSH，这是本设计能兜住的原因。
2. **community 名用固定值 `a8cmp2026`**，`revert` 撤销时用同一个名字，
   不在配置里反查（华为把 community 存成 `cipher` 密文，配置里**看不到明文**，
   靠名字反查是查不到的，只能靠「存在 `snmp-agent community` 行」判断存在性）。
3. **`compare` 里两侧走同一套代码**。v3 走 `_userdata()` 的 USM 分支，
   v2c 走**同一个函数**的 `CommunityData(community, mpModel=1)` 分支——
   **这正是要验的那条路径**：它从来没在真机上跑过（全网 77 台全 v3）。
   走同一套 `walk_column()`，所以差异只可能来自协议版本本身。

## 判据（三种结局都是有效结论）

| 结局 | 判据 | 含义 |
|---|---|---|
| **通过** | 两侧 `completed` 均真，MAC 集合完全相等 | §7.6.9 的 v2c 路径可用，`snmp_version` 字段的三个取值都验过了 |
| **不通过** | 两侧都走完，但集合有差异 | **有效结论**：两条路径读到的不一样，必须查清再谈支持 v2c |
| **不可用** | v2c 侧 `completed=false`，且报 `authorizationError` / timeout | 设备不接受 v2c，或 community 没建成——**回写成「不支持」比「没测」准确** |

集合对照**必须在两侧都 `completed` 时才有意义**：一侧残表、一侧整表，
比出来的差异是 walk 没走完，不是协议差异（§4.3.3 的残表纪律）。

## OID 与索引

`BRIDGE_FDB_PORT = 1.3.6.1.2.1.17.4.3.1.2` 取自 `backend/netpulse/checks.py`，
其推导已在 `tests/test_rules.py::test_standard_fdb_oids_derive_from_mib`
对着 `vendor/mibs` 原文验证。

索引从 **`vendor/mibs/huawei/BRIDGE-MIB` 原文**读出，不靠记忆：

    dot1dTpFdbEntry  INDEX { dot1dTpFdbAddress }        <- L807，**单索引**
    dot1dTpFdbAddress SYNTAX MacAddress                 <- L821，OCTET STRING(6)

所以 OID 尾部就是 6 个字节子标识符。**若尾段数不是 6，保留原始索引串并计数、
不丢弃任何行**——静默丢行会让「读到的集合」与「设备上的集合」在现象上
与真的不一致，正是 AGENTS.md 要防的那种（`_decode_l2mam_index` 的 VLAN 判段
就是栽在这上面，.26 那台 424 行丢了 46 行）。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import pathlib
import re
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
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402
from netpulse.checks import BRIDGE_FDB_PORT  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402

TARGET_ID = 3172
COMMUNITY = "a8cmp2026"

# 基线只允许 v3（running_config L236）。
#
# **2026-10-14 实测更正了两处语法**（原写法全部错，靠设备自己的 `?` 查出来的）：
# ① `snmp-agent sys-info version` **一次只接受一个参数**——
#    `?` 给出的选项是 `all` / `v1` / `v2c` / `v3`，**没有「一次列多个」这种写法**，
#    所以原计划的 `version v1 v2c v3` 是错的。
#    该命令是**追加**语义：实测执行 `version v2c` 后配置行变成 `version v2c v3`，
#    **原有 v3 没被覆盖**——所以 revert 只需撤掉 v2c，不必先重建 v3。
# ② `snmp-agent community read` 的 community 名**必须 8–32 字符**（`STRING<8-32>`），
#    7 字符的 `a8probe` 被设备以 `Wrong parameter` 拒绝。
#
# **执行时还要进 `system-view`**：用户视图 `<test>` 下这些配置命令一律
# `Unrecognized command`，这才是第一次 enable 失败的真因（不是命令写错）。
#
# **幂等**：版本行里已经有 v2c 就跳过第一条，这样 enable 可以安全重跑。
ENABLE_STEPS = [
    ("开 v2c（追加，保留 v3）", "snmp-agent sys-info version v2c"),
    ("建只读 community", f"snmp-agent community read {COMMUNITY}"),
]
# 恢复：先撤 community，再撤 v2c。因为是追加语义，只撤 v2c 即可回到 `version v3`。
REVERT_STEPS = [
    ("拆 community", f"undo snmp-agent community read {COMMUNITY}"),
    ("撤 v2c（v3 是追加前的原有项，自动保留）",
     "undo snmp-agent sys-info version v2c"),
]

SNMP_ROW = re.compile(r"^\s*(undo\s+)?snmp-agent", re.IGNORECASE)
ERR_MARK = re.compile(r"\b(Error|Wrong parameter|Unrecognized|Invalid)\b", re.IGNORECASE)


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with (HERE / "a8_progress.log").open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def dump_snmp_config(raw: str) -> list[str]:
    """只留 snmp-agent 行——全量配置太长，且敏感行（密钥）不该进报告。"""
    return [l.rstrip() for l in raw.splitlines() if SNMP_ROW.match(l)]


def load_target():
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == TARGET_ID)).one()
        creds = _probe_credentials(keys, sw)
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        return creds, prof, {"ip": str(sw.ip_address), "name": sw.name,
                             "model": sw.model}


def ssh_connect(creds, prof):
    from netmiko import ConnectHandler
    return ConnectHandler(
        device_type="huawei_vrp", host=creds["ip_address"],
        port=int(creds.get("ssh_port") or 22),
        username=creds["ssh_username"], password=creds["ssh_password"],
        conn_timeout=15, timeout=30, fast_cli=False,
    )


def read_config(conn) -> list[str]:
    """全量读配置再过滤。**不用 `| include` 管道**——B3 已验证全量读取的
    分页是干净的，管道反而多一层没验过的行为。

    **用 `send_command_timing` 而不是 `send_command`**：进 `system-view` 后提示符
    由 `<test>` 变 `[test]`，`send_command` 的 expect 模式匹配不到就抛
    `ReadTimeout`——而这个异常发生在 `apply_steps` 的 `finally` 之前，
    会把「配置已改但读回失败」伪装成「配置命令失败」。2026-10-14 第一次
    enable 的异常就是这样被掩盖掉的，读配置这一步和改配置这一步的
    调用方式必须一致。
    """
    raw = conn.send_command_timing("display current-configuration", read_timeout=90)
    if "-- More --" in raw:
        log("!! 配置里残留 `-- More --`，说明分页没处理干净，读回不可信")
    return dump_snmp_config(raw)


def apply_steps(conn, steps, readback_at_each: bool = True,
                skip_labels: set | None = None) -> dict:
    """逐步执行，每步看返回、每步读回。**任一步报错就停**，并返回已完成的步骤
    供调用方决定是否回滚——不自动回滚，因为回滚本身也可能出错，
    静默回滚会把「主操作失败」和「回滚失败」混成一个结果。

    **必须先进 `system-view`**：用户视图 `<test>` 下所有 `snmp-agent` 配置命令
    都会被判 `Unrecognized command`。2026-10-14 第一次 enable 就是栽在这——
    当时以为命令写错，实际是没切视图。用 `send_command_timing` 而不是
    `send_command`：切视图后提示符从 `<test>` 变 `[test]`，
    `send_command` 的 expect 模式匹配不到会抛 `ReadTimeout`（第一次就是这么把
    异常掩盖掉的）。**这一层不能靠 `?` 去探**——`?` 在参数完整时会真下发（见模块说明）。
    """
    skip_labels = skip_labels or set()
    result = {"steps": [], "aborted_at": None, "config_after": None,
              "entered_system_view": False}
    result["entered_system_view"] = conn.send_command_timing(
        "system-view", read_timeout=20) is not None
    log(f"  已进入视图: {conn.find_prompt()!r}")
    try:
        for label, cmd in steps:
            if label in skip_labels:
                log(f"  [{label}] 跳过（已满足）")
                result["steps"].append({"label": label, "cmd": cmd,
                                        "skipped": True})
                continue
            t0 = time.perf_counter()
            out = conn.send_command_timing(cmd, read_timeout=30)
            secs = round(time.perf_counter() - t0, 3)
            err = bool(ERR_MARK.search(out or ""))
            result["steps"].append({
                "label": label, "cmd": cmd, "seconds": secs,
                "error": err, "output": (out or "").strip()[:400],
            })
            log(f"  [{label}] {cmd}")
            log(f"      -> {secs}s  {'报错' if err else 'OK'}  "
                f"{(out or '').strip()[:70]!r}")
            if readback_at_each:
                cfg = read_config(conn)
                result["steps"][-1]["snmp_rows"] = cfg
            if err:
                result["aborted_at"] = label
                break
    finally:
        # 无论成败都退视图，避免把连接留在 system-view 里
        try:
            conn.send_command_timing("return", read_timeout=15)
            log(f"  已退出视图: {conn.find_prompt()!r}")
        except Exception:  # noqa: BLE001
            pass
    result["config_after"] = read_config(conn)
    return result


def cfg_state(rows: list[str]) -> dict:
    """从 snmp 配置行提取状态。community 是 cipher 密文，**只能判存在性**。"""
    joined = " ".join(rows)
    ver = next((r.strip() for r in rows if "sys-info version" in r), None)
    return {
        "version_line": ver,
        "has_v3": bool(ver and re.search(r"\bv3\b", ver)),
        "has_v2c": bool(ver and re.search(r"\bv2c\b", ver)),
        "has_v1": bool(ver and re.search(r"\bv1\b", ver)),
        "community_lines": [r for r in rows
                            if "snmp-agent community" in r and not r.startswith("undo")],
        "usm_user_lines": [r for r in rows if "usm-user" in r],
        "group_lines": [r for r in rows if "snmp-agent group" in r],
        "_joined": joined,
    }


# ---------------------------------------------------------------- 子命令


def cmd_status() -> int:
    creds, _prof, meta = load_target()
    log(f"status（只读）：{meta['ip']} {meta['model']} sysname={meta['name']}")
    conn = ssh_connect(creds, None)
    try:
        rows = read_config(conn)
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass
    st = cfg_state(rows)
    print("\n" + "=" * 78)
    print("当前 SNMP 配置（基线）")
    print("=" * 78)
    for r in rows:
        print("  " + r)
    print(f"\n  允许版本行 : {st['version_line']}")
    print(f"  有 v3      : {st['has_v3']}   有 v2c: {st['has_v2c']}   有 v1: {st['has_v1']}")
    print(f"  community 行 {len(st['community_lines'])} 条"
          f"  usm-user 行 {len(st['usm_user_lines'])} 条")
    (HERE / "a8_status.json").write_text(json.dumps(
        {"target": meta, "snmp_rows": rows, "state": {k: v for k, v in st.items()
                                                      if k != "_joined"}},
        ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"基线已落 {HERE.name}/a8_status.json")
    if not st["has_v3"]:
        log("!! 基线里没有 v3 —— 这与 L236 不符，先停下来查")
        return 3
    log("下一步：python a8_v2c_read.py enable")
    return 0


def cmd_enable() -> int:
    creds, _prof, meta = load_target()
    conn = ssh_connect(creds, None)
    try:
        # AGENTS.md：连上先比 sysname，不符立即断开、一条命令都不跑
        probe = conn.send_command_timing(
            "display current-configuration | include sysname", read_timeout=25)
        if f"sysname {meta['name']}" not in probe:
            log(f"!! sysname 不符（期望 {meta['name']!r}），立即断开，不跑任何命令")
            return 3
        log(f"sysname 核对通过: {probe.strip()[:60]!r}")

        before = read_config(conn)
        bhash = hashlib.sha256("\n".join(before).encode("utf-8")).hexdigest()
        log(f"enable：改前 {len(before)} 行 snmp 配置  哈希={bhash[:16]}")
        for r in before:
            log(f"    {r}")

        # 幂等：版本行已有 v2c 就跳过第一条
        skip = set()
        if any("sys-info version" in r and re.search(r"\bv2c\b", r) for r in before):
            log("版本行已含 v2c，跳过第一条（当前多半是上一次 `?` 误下发留下的）")
            skip.add(ENABLE_STEPS[0][0])

        res = apply_steps(conn, ENABLE_STEPS, skip_labels=skip)

        # 三道保险第 1 条：改完立刻验 v3 通道。用 SNMP 读 sysDescr。
        v3_ok = asyncio.run(_verify_v3(creds))
        res["v3_still_works"] = v3_ok
        log(f"  改后 v3 通道 {'仍可用' if v3_ok else '**已断**'}")

        if not v3_ok:
            log("!! v3 已断，**立刻执行 revert**（SSH 不受影响，可恢复）")
            return 4
        if res["aborted_at"]:
            log(f"!! 在 `{res['aborted_at']}` 处报错中止，"
                f"**执行 revert 恢复基线**")
            return 4

        st = cfg_state(res["config_after"])
        print("\n" + "=" * 78)
        print("enable 结果（**未执行任何 save**）")
        print("=" * 78)
        for r in res["config_after"]:
            print("  " + r)
        print(f"\n  版本行 {st['version_line']}")
        print(f"  community 行 {len(st['community_lines'])} 条（cipher，看不到明文）")
        ok = st["has_v3"] and st["has_v2c"]
        print(f"  **v3 与 v2c 同时在册 = {ok}**   v3 通道可用 = {v3_ok}")
        (HERE / "a8_enable.json").write_text(json.dumps(
            {"result": res, "state": {k: v for k, v in st.items() if k != "_joined"},
             "v3_still_works": v3_ok}, ensure_ascii=False, indent=1), encoding="utf-8")
        if ok:
            log(f"  已落 {HERE.name}/a8_enable.json")
            log("下一步：python a8_v2c_read.py compare")
        else:
            log("!! 版本配置不符合预期，先 revert 再查")
            return 4
        return 0
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass


async def _verify_v3(creds) -> bool:
    """用现有 v3 凭证读一次 sysDescr——改版本配置后最该先确认的事。"""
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
                    ObjectType(ObjectIdentity("1.3.6.1.2.1.1.1.0"))),
            timeout=15)
        return not ei and not es and bool(vbs)
    except Exception as exc:  # noqa: BLE001
        log(f"    v3 校验异常：{type(exc).__name__}: {exc}")
        return False
    finally:
        engine.close_dispatcher()


def _mac_from_oid(oid: str) -> tuple[str, bool]:
    """`dot1dTpFdbPort` 的索引 = `dot1dTpFdbAddress`（MacAddress，6 字节），
    见 `vendor/mibs/huawei/BRIDGE-MIB` L807/L821。**不是 6 段就原样返回并标 False**，
    绝不丢行——丢行会让两侧集合的差异变成提取函数的产物，而不是协议的差异。"""
    prefix = BRIDGE_FDB_PORT + "."
    if not oid.startswith(prefix):
        return oid, False
    tail = oid[len(prefix):].split(".")
    if len(tail) != 6 or not all(p.isdigit() and 0 <= int(p) <= 255 for p in tail):
        return ".".join(tail), False
    return ":".join(f"{int(p):02x}" for p in tail), True


async def _read_one(creds, v2c: bool) -> dict:
    """v3 与 v2c 走**同一套** `_userdata()` + `walk_column()`。
    差异只在 credentials 里两个字段，这正是要验的那条代码路径。"""
    if v2c:
        c = dict(creds)
        c["snmp_version"] = "v2c"
        c["community"] = COMMUNITY
    else:
        c = creds
    t0 = time.perf_counter()
    try:
        rows, rep = await walk_column(c, _userdata(c), BRIDGE_FDB_PORT,
                                      method="bulk", timeout=30.0)
    except Exception as exc:  # noqa: BLE001
        return {"completed": False, "stop_reason": "exception", "error": str(exc),
                "rows": 0, "seconds": round(time.perf_counter() - t0, 3),
                "macs": [], "bad_index": 0}
    macs, bad = [], 0
    for oid, _v in rows:
        m, ok = _mac_from_oid(str(oid))
        if ok:
            macs.append(m)
        else:
            bad += 1
            macs.append(m)                       # 不丢，标出来即可
    return {"completed": bool(rep["completed"]), "stop_reason": rep["stop_reason"],
            "error": rep["error"], "rows": len(rows),
            "seconds": round(time.perf_counter() - t0, 3),
            "macs": sorted(set(macs)), "bad_index": bad,
            "crossed_mid_walk": rep.get("crossed_mid_walk")}


async def cmd_compare() -> int:
    creds, _prof, meta = load_target()
    log(f"compare：{meta['ip']}  读 {BRIDGE_FDB_PORT}（取数阶梯第③级）")

    v3 = await _read_one(creds, v2c=False)
    log(f"  v3 侧  completed={v3['completed']} stop={v3['stop_reason']} "
        f"rows={v3['rows']} ({v3['seconds']}s) 唯一MAC={len(v3['macs'])} "
        f"索引异常={v3['bad_index']}")

    v2c = await _read_one(creds, v2c=True)
    log(f"  v2c 侧 completed={v2c['completed']} stop={v2c['stop_reason']} "
        f"rows={v2c['rows']} ({v2c['seconds']}s) 唯一MAC={len(v2c['macs'])} "
        f"索引异常={v2c['bad_index']}"
        + (f"  err={v2c['error']}" if v2c.get("error") else ""))

    both_complete = v3["completed"] and v2c["completed"]
    if both_complete:
        only_v3 = sorted(set(v3["macs"]) - set(v2c["macs"]))
        only_v2c = sorted(set(v2c["macs"]) - set(v3["macs"]))
        equal = not only_v3 and not only_v2c
        if equal:
            verdict = "通过"
        else:
            verdict = "不通过"
    else:
        only_v3 = only_v2c = []
        equal = False
        if not v2c["completed"]:
            verdict = "v2c_不可用"
        elif not v3["completed"]:
            verdict = "v3_读失败"
        else:
            verdict = "两侧均未走完"

    print("\n" + "=" * 78)
    print(f"A8 对照结论：{verdict}")
    print("=" * 78)
    print(f"  v3  : rows={v3['rows']}  唯一MAC={len(v3['macs'])}  "
          f"completed={v3['completed']}")
    print(f"  v2c : rows={v2c['rows']}  唯一MAC={len(v2c['macs'])}  "
          f"completed={v2c['completed']}")
    if both_complete:
        print(f"  仅 v3 有 {len(only_v3)} 条  {only_v3[:6]}")
        print(f"  仅 v2c 有 {len(only_v2c)} 条  {only_v2c[:6]}")
        print(f"  **集合完全相等 = {equal}**")
    else:
        print("  **两侧未都走完，集合比对无意义**——"
              "残表与整表比出来的差异是 walk 的产物，不是协议的差异")
    if v3["bad_index"] or v2c["bad_index"]:
        print(f"  索引非 6 段的行：v3 {v3['bad_index']} / v2c {v2c['bad_index']}"
              f"（已计入集合，未丢弃）")

    print("\n  判读：")
    if verdict == "通过":
        print("    -> §7.6.9 的 v2c 路径**可用**，`snmp_version` 三取值全部验过")
    elif verdict == "不通过":
        print("    -> 两条路径读到的数据不同，**必须查清再谈支持 v2c**")
    elif verdict == "v2c_不可用":
        print(f"    -> 设备不接受 v2c 或 community 未建成：{v2c.get('error') or v2c['stop_reason']}")
        print("       回写成「不支持」比「未测」准确")
    else:
        print("    -> v3 侧走不完，先查 v3 再重跑")

    (HERE / "a8_compare.json").write_text(json.dumps(
        {"verdict": verdict, "oid": BRIDGE_FDB_PORT,
         "v3": v3, "v2c": v2c, "only_in_v3": only_v3, "only_in_v2c": only_v2c,
         "equal": equal}, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"对照结果已落 {HERE.name}/a8_compare.json")
    log("下一步：python a8_v2c_read.py revert   （**必做**）")
    return 0 if verdict == "通过" else 1


def cmd_revert() -> int:
    creds, _prof, meta = load_target()
    conn = ssh_connect(creds, None)
    try:
        before = read_config(conn)
        log(f"revert：改前 {len(before)} 行")
        res = apply_steps(conn, REVERT_STEPS)
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    after = res["config_after"]
    st = cfg_state(after)
    print("\n" + "=" * 78)
    print("revert 结果（**未执行任何 save**）")
    print("=" * 78)
    for r in after:
        print("  " + r)

    baseline = json.loads((HERE / "a8_status.json").read_text(encoding="utf-8")) \
        if (HERE / "a8_status.json").exists() else None
    base_rows = baseline["snmp_rows"] if baseline else None

    clean = (st["has_v3"] and not st["has_v2c"] and not st["has_v1"]
             and not st["community_lines"])
    print(f"\n  版本行 {st['version_line']}")
    print(f"  community 行 {len(st['community_lines'])} 条")
    print(f"  usm-user 行 {len(st['usm_user_lines'])} 条")
    print(f"  **回到「仅 v3、无 community」= {clean}**")
    if base_rows is not None:
        print(f"  与改前基线行数一致 = {len(base_rows) == len(after)}"
              f"（基线 {len(base_rows)} 行 / 现在 {len(after)} 行）")
    if res["aborted_at"]:
        print(f"  !! 在 `{res['aborted_at']}` 处报错中止，**需要执行 restore**")

    (HERE / "a8_revert.json").write_text(json.dumps(
        {"result": res, "state": {k: v for k, v in st.items() if k != "_joined"},
         "clean": clean,
         "baseline_rows": len(base_rows) if base_rows else None},
        ensure_ascii=False, indent=1), encoding="utf-8")

    if clean and not res["aborted_at"]:
        log(f"已恢复基线，落 {HERE.name}/a8_revert.json")
        return 0
    log("!! 未完全恢复，执行：python a8_v2c_read.py restore")
    return 4


def cmd_restore() -> int:
    """兜底：不依赖任何前置状态，把配置按固定序列推回基线。"""
    creds, _prof, meta = load_target()
    conn = ssh_connect(creds, None)
    try:
        log("restore：执行固定恢复序列")
        res = apply_steps(conn, [
            ("拆 community", f"undo snmp-agent community read {COMMUNITY}"),
            ("设为仅 v3", "snmp-agent sys-info version v3"),
        ])
        after = res["config_after"]
        v3_ok = asyncio.run(_verify_v3(creds))
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    st = cfg_state(after)
    print("\n" + "=" * 78)
    print("restore 结果")
    print("=" * 78)
    for r in after:
        print("  " + r)
    print(f"\n  版本行 {st['version_line']}")
    print(f"  community 行 {len(st['community_lines'])} 条")
    print(f"  **v3 通道可用 = {v3_ok}**")
    print("\n  若版本行仍带 v1/v2c，人工执行：")
    print("    undo snmp-agent sys-info version v1")
    print("    undo snmp-agent sys-info version v2c")
    print("    snmp-agent sys-info version v3")
    print("  然后 `display current-configuration | include snmp-agent` 复核。")

    (HERE / "a8_restore.json").write_text(json.dumps(
        {"result": res, "state": {k: v for k, v in st.items() if k != "_joined"},
         "v3_still_works": v3_ok}, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"落 {HERE.name}/a8_restore.json")
    return 0 if v3_ok and st["has_v3"] and not st["has_v2c"] else 4


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["status", "enable", "compare", "revert",
                                    "restore"],
                    help="status 只读 / enable 写 / compare 只读 / revert 写 / restore 兜底")
    a = ap.parse_args()
    # **只有 `compare` 是 async**（它要发 SNMP），其余四个走 SSH 是同步的。
    # 直接用 dict 分发会让 async 那个返回未 await 的 coroutine，
    # 表现为 `RuntimeWarning: coroutine ... was never awaited` 且**什么都不做**。
    if a.cmd == "compare":
        return asyncio.run(cmd_compare())
    return {"status": cmd_status, "enable": cmd_enable,
            "revert": cmd_revert, "restore": cmd_restore}[a.cmd]()


if __name__ == "__main__":
    raise SystemExit(main())
