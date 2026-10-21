"""档 C3：`port default vlan` 的下发与恢复实测 —— 这才是 `isolate_vlan` 的落地形态。

## 为什么测这个

V7 §九 写的 `port access vlan N` 已实测**不存在于华为 VRP**（`Error: Unrecognized command`，
见 `c2_command_form.txt`）。设备上真实生效、且 §七 快照解析与 §5.6 字段名都在用的是
**`port default vlan N`**。所以要回答的是：**改 PVID 这条路径，下发与恢复到底通不通。**

这也是 §1.6 里 isolate 语义唯一可参照的实现 —— PacketFence `_setVlan`
（把 access VLAN 改成策略 VLAN），**借语义不拷源码（GPL-2.0）**。

## 本档要证明的**核心差异**（也是 isolate_vlan 存在的理由）

- `shutdown`：**链路断**（`ifOper=2`、PHY `*down`），终端彻底失联。
- `port default vlan <隔离VLAN>`：**链路保持 up**（`ifOper=1`、PHY `up`），
  终端被挪进一个**没有三层网关的 VLAN**，于是**失去三层连通性但二层仍在同一广播域**。

**所以判据的核心是 `ifOper` 必须保持 1。** 如果改完 PVID 端口也 down 了，
那它就等价于 `shutdown`，`isolate_vlan` 这个动作就没有独立价值。

## 选哪个 VLAN

`.26` 的 `vlan batch` = `93 177 to 179 189 to 193 195 241 300 to 301 321`。
按 `display mac-address` 统计，**177 / 178 / 179 / 301 的 FDB 是 0 条**（已存在且无终端），
189 有 4 条、195 有 5 条、241 是管理 VLAN（7 条）。
**取 177**：已存在、零终端、不碰管理 VLAN。

## 安全设计（与档 B 同款）

任何一步判据不过，立刻 `port default vlan 321` 改回，再报告；
`finally` 里再兜底查一次，**绝不把端口留在 177 上**。

## 纪律

不 save、不调 `save_config()`；只碰 GE0/0/9；口令不落盘；MAC 不脱敏。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

# 本机控制台是 GBK，打 `⚠` 会 UnicodeEncodeError 把 finally 里的汇总输出整个打掉
# （第一版就是这样：判据失败后设备已被正确回退，却在打印结果时崩掉，输出只剩半截）。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_client import prepare as dm_prepare  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.cli_feedback import parse_cli_feedback, parse_port_config  # noqa: E402

SWITCH_ID = 111
PORT = "GigabitEthernet0/0/9"
PORT_SHORT = "GE0/0/9"
EXPECT_SYSNAME = "241.26|4#3F_ICN"
EXPECT_MAC = "002b-67cf-2452"
BASE_VLAN = "321"
TEST_VLAN = "177"          # 已存在、零终端
BASE_SHA = "5ee9137401ee58f9769859e92c31d15b9260b2cd11b902e04be0b94b0324c419"

# `port default vlan` 可能是耗时命令（§15.9 第 8 条记过 trunk 那两条会回
# `Info: This operation may take a few seconds...done.`），read_timeout 留足。
READ_TIMEOUT = 40

DIR = Path(__file__).resolve().parent
EVID = DIR / "c3_pvid_change.txt"
OUT = DIR / "c3_pvid_change.json"

steps: list[dict] = []
_state = {"state": "未开始"}


def log(step: str, ok: bool, detail: str) -> None:
    steps.append({"step": step, "ok": ok, "detail": detail,
                  "at": datetime.now().isoformat(timespec="seconds")})
    print(f"[{'OK ' if ok else 'FAIL'}] {step}: {detail}", flush=True)


def raw(line: str = "") -> None:
    with EVID.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")


def creds() -> dict:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from netpulse.models import CredentialProfile, Switch

    dm_prepare()
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip())
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with engine.connect() as conn:
        sess = Session(bind=conn)
        sw = sess.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        prof = sess.scalars(select(CredentialProfile).where(CredentialProfile.id == sw.ssh_profile_id)).one()
        return {"ip": sw.ip_address, "firmware": sw.firmware_version,
                "username": prof.ssh_username,
                "password": decrypt(keys, prof.ssh_password_encrypted),
                "ssh_port": prof.ssh_port or 22}


def snmp_port_state() -> dict:
    import sys as _s
    _s.path.insert(0, str(DIR))
    from a4_snmp_iflastchange import SYS_UPTIME, IF_ADMIN, IF_OPER, credentials

    async def go() -> dict:
        from pysnmp.hlapi.v3arch.asyncio import (
            ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd,
        )
        from netpulse.mac_probe import _userdata

        cr = credentials()
        engine = SnmpEngine()
        try:
            target = await UdpTransportTarget.create((cr["ip_address"], 161), timeout=8, retries=1)
            oids = [SYS_UPTIME, f"{IF_ADMIN}.13", f"{IF_OPER}.13"]
            _ei, _es, _i, vbs = await get_cmd(engine, _userdata(cr), target, ContextData(),
                                               *[ObjectType(ObjectIdentity(o)) for o in oids])
            return {o: int(v[1]) for o, v in zip(oids, vbs)}
        finally:
            engine.close_dispatcher()

    vals = asyncio.run(go())
    return {"sys_uptime": vals[SYS_UPTIME], "if_admin": vals[f"{IF_ADMIN}.13"],
            "if_oper": vals[f"{IF_OPER}.13"]}


def fdb_vlan_of_target(dev) -> str | None:
    """目标 MAC 现在挂在哪个 VLAN。**必须用短名匹配 Learned-From 列。**"""
    out = dev.send_command(f"display mac-address | include {PORT_SHORT}")
    for line in out.splitlines():
        if EXPECT_MAC in line:
            mm = re.match(r"^\S+\s+(\d+)/-", line)
            return mm.group(1) if mm else None
    return None


def main() -> int:
    from netmiko import ConnectHandler

    if EVID.exists():
        EVID.unlink()
    c = creds()
    # ⚠ `ConnectHandler` **不接受** `read_timeout`（只认 `conn_timeout`），
    # 超时要传给每条 `send_command` / `send_config_set`。第一版在这里就 TypeError 了。
    dev = ConnectHandler(device_type="huawei_vrp", host=c["ip"], username=c["username"],
                         password=c["password"], port=c["ssh_port"], conn_timeout=10,
                         fast_cli=False)
    raw(f"# 档 C3 PVID 变更实测  {datetime.now().isoformat(timespec='seconds')}")
    raw(f"# {c['ip']}  firmware={c['firmware']}  port={PORT}")
    raw(f"# 基线 sha256={BASE_SHA}   基线 VLAN={BASE_VLAN} -> 测试 VLAN={TEST_VLAN}\n")

    def sha() -> str:
        return hashlib.sha256(
            dev.send_command("display current-configuration").encode("utf-8")).hexdigest()

    def abort(reason: str) -> int:
        log("回退", False, f"因「{reason}」中止，先改回 vlan {BASE_VLAN}")
        raw(f"\n---- 回退：port default vlan {BASE_VLAN} ----")
        raw(str(dev.send_config_set([f"interface {PORT}", f"port default vlan {BASE_VLAN}"],
                                    read_timeout=READ_TIMEOUT)))
        time.sleep(5)
        cfg = dev.send_command(f"display current-configuration interface {PORT}")
        raw(cfg)
        sha_after = sha()
        pc = parse_port_config(cfg)
        ok = (str(pc.access_vlan) == BASE_VLAN) and not pc.admin_shutdown and sha_after == BASE_SHA
        _state["state"] = "已自动改回基线" if ok else "⚠ 未能自动恢复，需人工上设备"
        log("回退结果", ok, f"access_vlan={pc.access_vlan} sha={sha_after[:16]}")
        return 1

    try:
        sn = dev.send_command("display current-configuration | include sysname")
        m = re.search(r"^sysname\s+(\S+)", sn, re.M)
        if (m.group(1) if m else None) != EXPECT_SYSNAME:
            raise SystemExit("sysname 不符，停止。")
        s0 = sha()
        log("C3-0 前置哈希", s0 == BASE_SHA, s0)
        if s0 != BASE_SHA:
            dev.disconnect()
            raise SystemExit("基线哈希不符，停止，先归因。")

        cfg0 = dev.send_command(f"display current-configuration interface {PORT}")
        raw(cfg0)
        pc0 = parse_port_config(cfg0)
        log("C3-0b 前置 access_vlan", str(pc0.access_vlan) == BASE_VLAN,
            f"access_vlan={pc0.access_vlan} link_type={pc0.link_type} "
            f"admin_shutdown={pc0.admin_shutdown}")
        if str(pc0.access_vlan) != BASE_VLAN:
            return abort(f"前置 access_vlan 不是 {BASE_VLAN}")

        st0 = snmp_port_state()
        raw(f"# 前置 SNMP: {st0}  FDB_VLAN={fdb_vlan_of_target(dev)}")

        # ---------- C3-1 改成测试 VLAN ----------
        raw(f"\n---- C3-1 下发：port default vlan {TEST_VLAN} ----")
        out1 = dev.send_config_set([f"interface {PORT}", f"port default vlan {TEST_VLAN}"],
                                   read_timeout=READ_TIMEOUT)
        raw(str(out1))
        fb1 = parse_cli_feedback(str(out1))
        log("C3-1 回显无 Error", not fb1.errors, f"errors={fb1.errors or '无'}")
        if fb1.errors:
            return abort(f"C3-1 回显有 Error（{fb1.kind()}）")

        # ---------- C3-2 读回 ----------
        cfg1 = dev.send_command(f"display current-configuration interface {PORT}")
        raw(cfg1)
        pc1 = parse_port_config(cfg1)
        log("C3-2 access_vlan 已改", str(pc1.access_vlan) == TEST_VLAN,
            f"access_vlan={pc1.access_vlan} admin_shutdown={pc1.admin_shutdown}")
        if str(pc1.access_vlan) != TEST_VLAN:
            return abort("C3-2 access_vlan 没改成测试 VLAN")

        # ---------- C3-3 ★ 链路必须保持 up ----------
        st1 = snmp_port_state()
        raw(f"# 隔离态 SNMP: {st1}")
        log("C3-3 ★ ifOper 仍为 up(1)", st1["if_oper"] == 1,
            f"ifOper={st1['if_oper']} ifAdmin={st1['if_admin']}")
        brief1 = dev.send_command(f"display interface brief | include {PORT}")
        raw(brief1)
        phy_line = [l for l in brief1.splitlines()[1:] if l.strip()]
        log("C3-3b PHY 仍为 up", bool(phy_line) and "down" not in phy_line[-1],
            phy_line[-1].strip() if phy_line else "(空)")
        log("C3-3c 配置里没有 shutdown", not pc1.admin_shutdown, "isolated_by_pvid_only=True")

        # ---------- C3-4 FDB 跟着换 VLAN ----------
        vlan_now = fdb_vlan_of_target(dev)
        raw(f"# 隔离态目标 MAC 所在 VLAN: {vlan_now}")
        log("C3-4 目标 MAC 换到测试 VLAN", vlan_now == TEST_VLAN, f"vlan={vlan_now}")

        s1 = sha()
        log("C3-5 哈希已变", s1 != s0, f"{s1[:16]}（基线 {s0[:16]}）")
        if s1 == s0:
            return abort("C3-5 哈希没变，命令可能没生效")

        raw("\n======== 隔离态确认完成，开始改回 ========\n")

        # ---------- C3-6 改回 ----------
        raw(f"---- C3-6 改回：port default vlan {BASE_VLAN} ----")
        out2 = dev.send_config_set([f"interface {PORT}", f"port default vlan {BASE_VLAN}"],
                                   read_timeout=READ_TIMEOUT)
        raw(str(out2))
        fb2 = parse_cli_feedback(str(out2))
        log("C3-6 回显无 Error", not fb2.errors, f"errors={fb2.errors or '无'}")
        if fb2.errors:
            return abort(f"C3-6 改回回显有 Error（{fb2.kind()}）")

        # ---------- C3-7 恢复验证 ----------
        cfg2 = dev.send_command(f"display current-configuration interface {PORT}")
        raw(cfg2)
        pc2 = parse_port_config(cfg2)
        log("C3-7 access_vlan 已回", str(pc2.access_vlan) == BASE_VLAN, f"access_vlan={pc2.access_vlan}")

        s2 = sha()
        log("C3-8 哈希回到基线", s2 == BASE_SHA, f"{s2[:16]}")

        vlan_back = None
        st2 = None
        deadline = time.time() + 120
        while time.time() < deadline:
            time.sleep(10)
            vlan_back = fdb_vlan_of_target(dev)
            st2 = snmp_port_state()
            raw(f"# 恢复轮询: vlan={vlan_back} snmp={st2}")
            if vlan_back == BASE_VLAN and st2["if_oper"] == 1:
                break
        log("C3-9 目标 MAC 回到基线 VLAN", vlan_back == BASE_VLAN, f"vlan={vlan_back}")
        log("C3-9b ifOper=up", bool(st2) and st2["if_oper"] == 1, json.dumps(st2))

        detail = dev.send_command(f"display interface {PORT}")
        raw(detail)
        rates = [l for l in detail.splitlines() if "seconds" in l and "rate" in l]
        raw(f"# 恢复后速率: {rates}")
        log("C3-10 流量已恢复", bool(rates), "; ".join(rates))

        _state["state"] = "已改回基线 VLAN" if str(pc2.access_vlan) == BASE_VLAN else "⚠ 未改回"
        return 0 if str(pc2.access_vlan) == BASE_VLAN else 1
    finally:
        try:
            cfg_f = dev.send_command(f"display current-configuration interface {PORT}")
            pc_f = parse_port_config(cfg_f)
            sha_f = sha()
            if str(pc_f.access_vlan) != BASE_VLAN:
                print("\n[兜底] 端口 PVID 不在基线 VLAN，紧急改回", flush=True)
                raw("\n---- 兜底：PVID 不在基线，紧急改回 ----")
                raw(str(dev.send_config_set([f"interface {PORT}", f"port default vlan {BASE_VLAN}"],
                                            read_timeout=READ_TIMEOUT)))
                time.sleep(5)
                pc_f = parse_port_config(
                    dev.send_command(f"display current-configuration interface {PORT}"))
                sha_f = sha()
                _state["state"] += " | 兜底紧急改回已执行"
            _state["final_access_vlan"] = pc_f.access_vlan
            _state["final_admin_shutdown"] = pc_f.admin_shutdown
            _state["final_sha"] = sha_f
            _state["final_sha_matches_base"] = sha_f == BASE_SHA
            raw(f"\n# 兜底检查: access_vlan={pc_f.access_vlan} sha={sha_f} "
                f"matches_base={sha_f == BASE_SHA}")
        except Exception as exc:  # noqa: BLE001
            _state["final_check_error"] = f"{type(exc).__name__}: {exc}"
            print("[兜底] 检查失败:", exc)

        OUT.write_text(json.dumps({"base_sha": BASE_SHA, "base_vlan": BASE_VLAN,
                                   "test_vlan": TEST_VLAN, "port": PORT,
                                   "steps": steps, "state": _state},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            dev.disconnect()
        except Exception:  # noqa: BLE001
            pass
        print("\n==== 设备最终状态:", _state["state"], "====")
        print("==== 兜底：access_vlan =", _state.get("final_access_vlan"),
              "| admin_shutdown =", _state.get("final_admin_shutdown"),
              "| 哈希回基线 =", _state.get("final_sha_matches_base"), "====")
        print("证据:", EVID, "| 汇总:", OUT)


if __name__ == "__main__":
    sys.exit(main())