"""档 B：在 `.26` 的 `GigabitEthernet0/0/9` 上做写入类实测（第二个固件 V200R010C00SPC600）。

## 安全设计：任何一步判据不过，都先解除再报告

**绝不把设备留在阻断状态。** 这是本脚本最重要的一条：
`shutdown` 一旦下发成功而后续步骤失败，端口就会一直 down，
而它下面挂着一台**真实在用的机器**。所以每一步判据不过都走同一条退路：
立刻 `undo shutdown` → 读回 → 然后以非零退出码报告失败在哪一步。
失败报告里永远带上「设备当前是否已恢复」这一行。

## 基线（2026-10-17 15:46 重新取的）

`0b634be8…` 作废——15:26→15:46 之间用户把 GE0/0/8 从 access 321 改成 trunk（调通 `.27`）。
**新基线 `5ee9137401ee58f9769859e92c31d15b9260b2cd11b902e04be0b94b0324c419`，258 行。**

## 已知踩过的坑（别再踩）

1. `display interface brief` 的表头列名是**全名** `GigabitEthernet0/0/9`；
   `display mac-address` 的 `Learned-From` 列是**短名** `GE0/0/9`。**同一台设备两种格式。**
2. 命令必须**先查源码/先验一行**，不要拿没核实过的接口去测（本目录已因此错 3 次）。
3. `shutdown` 必须**独立成行**；`shutdown` 嵌在别的行里不算（`parse_port_config` 就按这个口径）。

## 纪律

不 `save`、不 `write memory`、不调 `save_config()`；只碰 GE0/0/9；
口令不落盘；MAC 不脱敏；每步留回显原文。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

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
BASE_SHA = "5ee9137401ee58f9769859e92c31d15b9260b2cd11b902e04be0b94b0324c419"

DIR = Path(__file__).resolve().parent
EVID = DIR / "b_evidence.txt"
OUT = DIR / "b_write_ops.json"

steps: list[dict] = []
_recovered = {"state": "未开始"}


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


def config_sha(dev) -> str:
    return hashlib.sha256(dev.send_command("display current-configuration").encode("utf-8")).hexdigest()


def snmp_port_state() -> dict:
    """独立于 CLI 的旁证：ifAdminStatus / ifOperStatus（ifIndex=13 已实测）。"""
    import asyncio

    from a4_snmp_iflastchange import SYS_UPTIME, IF_ADMIN, IF_LAST_CHANGE, IF_OPER, credentials

    async def go() -> dict:
        from pysnmp.hlapi.v3arch.asyncio import (
            ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd,
        )
        from netpulse.mac_probe import _userdata

        creds = credentials()
        engine = SnmpEngine()
        try:
            target = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=8, retries=1)
            oids = [SYS_UPTIME, f"{IF_ADMIN}.13", f"{IF_OPER}.13", f"{IF_LAST_CHANGE}.13"]
            _ei, _es, _i, vbs = await get_cmd(engine, _userdata(creds), target, ContextData(),
                                               *[ObjectType(ObjectIdentity(o)) for o in oids])
            return {o: int(v[1]) for o, v in zip(oids, vbs)}
        finally:
            engine.close_dispatcher()

    vals = asyncio.run(go())
    return {"sys_uptime": vals[SYS_UPTIME], "if_admin": vals[f"{IF_ADMIN}.13"],
            "if_oper": vals[f"{IF_OPER}.13"], "if_last_change": vals[f"{IF_LAST_CHANGE}.13"]}


def main() -> int:
    from netmiko import ConnectHandler

    if EVID.exists():
        EVID.unlink()
    c = creds()
    dev = ConnectHandler(device_type="huawei_vrp", host=c["ip"], username=c["username"],
                         password=c["password"], port=c["ssh_port"], conn_timeout=10, fast_cli=False)
    raw(f"# 档 B 写入类实测  {datetime.now().isoformat(timespec='seconds')}")
    raw(f"# {c['ip']}  sysname={EXPECT_SYSNAME}  firmware={c['firmware']}  port={PORT}")
    raw(f"# 基线 sha256={BASE_SHA}\n")

    def abort(reason: str, dev_obj) -> int:
        """判据不过：先解除，再报告。绝不把端口留在阻断状态。"""
        log("回退", False, f"因「{reason}」中止，先发 undo shutdown")
        raw("\n---- 回退：undo shutdown ----")
        out = dev_obj.send_config_set([f"interface {PORT}", "undo shutdown"])
        raw(str(out))
        time.sleep(5)
        cfg = dev_obj.send_command(f"display current-configuration interface {PORT}")
        raw(cfg)
        brief = dev_obj.send_command(f"display interface brief | include {PORT}")
        raw(brief)
        sha = config_sha(dev_obj)
        parsed = parse_port_config(cfg)
        restored = (not parsed.admin_shutdown) and sha == BASE_SHA
        _recovered["state"] = "已自动解除并回到基线" if restored else "⚠ 未能自动恢复，需人工上设备"
        log("回退结果", restored, f"admin_shutdown={parsed.admin_shutdown} sha={sha[:16]}")
        return 1

    try:
        # ---- 护栏 ----
        sn = dev.send_command("display current-configuration | include sysname")
        m = re.search(r"^sysname\s+(\S+)", sn, re.M)
        if (m.group(1) if m else None) != EXPECT_SYSNAME:
            raise SystemExit("sysname 不符，停止。")
        raw(sn)
        sha0 = config_sha(dev_obj := dev)
        log("B0 前置哈希", sha0 == BASE_SHA, f"{sha0}")
        if sha0 != BASE_SHA:
            raw("\n---- 当前配置（脱敏） ----")
            import re as _re
            for ln in dev.send_command("display current-configuration").splitlines():
                raw(_re.sub(r"\b(cipher|irreversible-cipher)(\s+)\S+", r"\1\2<redacted>", ln))
            dev.disconnect()
            raise SystemExit("基线哈希不符，配置在档 A 之后又变了。停止，先归因。")

        pre_state = snmp_port_state()
        raw(f"# SNMP 前置: {pre_state}")
        log("B0b SNMP 前置", pre_state["if_admin"] == 1 and pre_state["if_oper"] == 1,
            f"ifAdmin={pre_state['if_admin']} ifOper={pre_state['if_oper']} "
            f"ifLastChange={pre_state['if_last_change']}")

        # ---- B1 下发 shutdown ----
        raw("\n---- B1 下发：interface + shutdown ----")
        out1 = dev.send_config_set([f"interface {PORT}", "shutdown"])
        raw(str(out1))
        fb1 = parse_cli_feedback(str(out1))
        log("B1 回显无 Error", not fb1.errors, f"errors={fb1.errors or '无'} kind={fb1.kind}")
        if fb1.errors:
            return abort(f"B1 回显有 Error（{fb1.kind}）", dev)

        # ---- B2 配置里出现独立 shutdown 行 ----
        raw("\n---- B2 读回端口配置 ----")
        cfg = dev.send_command(f"display current-configuration interface {PORT}")
        raw(cfg)
        pc = parse_port_config(cfg)
        log("B2 配置含独立 shutdown 行", pc.admin_shutdown,
            f"admin_shutdown={pc.admin_shutdown} link_type={pc.link_type} "
            f"access_vlan={pc.access_vlan} port={pc.port}")
        if not pc.admin_shutdown:
            return abort("B2 配置里没有独立 shutdown 行", dev)

        # ---- B3 PHY 变 *down ----
        raw("\n---- B3 interface brief（全名匹配） ----")
        brief = dev.send_command(f"display interface brief | include {PORT}")
        raw(brief)
        star_down = "*down" in brief
        log("B3 PHY=*down", star_down, brief.strip().splitlines()[-1] if brief.strip() else "(空)")
        if not star_down:
            return abort("B3 PHY 不是 *down", dev)

        # ---- B4 LLDP / FDB 复查 ----
        raw("\n---- B4 LLDP + FDB（FDB 必须用短名匹配） ----")
        lldp = dev.send_command("display lldp neighbor brief")
        raw(lldp)
        lldp_gone = not any(line.strip().startswith(PORT_SHORT) for line in lldp.splitlines()[1:])
        fdb = dev.send_command(f"display mac-address | include {PORT_SHORT}")
        raw(fdb)
        fdb_gone = EXPECT_MAC not in fdb
        log("B4a LLDP 邻居消失", lldp_gone, f"仍含 {PORT_SHORT}: "
            f"{any(l.strip().startswith(PORT_SHORT) for l in lldp.splitlines()[1:])}")
        log("B4b FDB 该口无 MAC", fdb_gone, "仍含目标 MAC:" + str(EXPECT_MAC in fdb))

        st1 = snmp_port_state()
        raw(f"# SNMP 阻断中: {st1}")
        log("B4c SNMP ifOper=down", st1["if_oper"] == 2,
            f"ifAdmin={st1['if_admin']} ifOper={st1['if_oper']} ifLastChange={st1['if_last_change']}")

        # ---- B5 重发验幂等 ----
        raw("\n---- B5 重发同一命令（幂等） ----")
        out2 = dev.send_config_set([f"interface {PORT}", "shutdown"])
        raw(str(out2))
        fb2 = parse_cli_feedback(str(out2))
        dup = fb2.duplicate or ("already" in str(out2).lower())
        log("B5 幂等回显", dup and not fb2.errors,
            f"errors={fb2.errors or '无'} duplicate={fb2.duplicate} 回显含 already="
            f"{'already' in str(out2).lower()}")

        # ---- B6 哈希必须变 ----
        raw("\n---- B6 哈希 ----")
        sha1 = config_sha(dev)
        log("B6 哈希已变", sha1 != BASE_SHA, f"{sha1[:16]}（基线 {BASE_SHA[:16]}）")
        if sha1 == BASE_SHA:
            return abort("B6 哈希没变，命令可能没生效", dev)

        # ================= 阻断态确认完成，开始解除 =================
        raw("\n======== 阻断态确认完成，开始解除 ========\n")

        # ---- B7 undo shutdown ----
        raw("---- B7 解除：interface + undo shutdown ----")
        out3 = dev.send_config_set([f"interface {PORT}", "undo shutdown"])
        raw(str(out3))
        fb3 = parse_cli_feedback(str(out3))
        log("B7 回显无 Error", not fb3.errors, f"errors={fb3.errors or '无'} kind={fb3.kind}")
        if fb3.errors:
            # 解除失败 = 端口会一直 down。立刻再走一次退路，然后报告。
            return abort(f"B7 解除回显有 Error（{fb3.kind}）", dev)

        cfg2 = dev.send_command(f"display current-configuration interface {PORT}")
        raw(cfg2)
        pc2 = parse_port_config(cfg2)
        log("B7b 配置已无 shutdown", not pc2.admin_shutdown, f"admin_shutdown={pc2.admin_shutdown}")

        # ---- B8 四项恢复验证 ----
        raw("\n---- B8 恢复验证（最多等 180 秒） ----")
        recovered = {"phy": False, "snmp": False, "fdb": False, "lldp": False}
        detail = {}
        deadline = time.time() + 180
        while time.time() < deadline and not all(recovered.values()):
            time.sleep(10)
            brief2 = dev.send_command(f"display interface brief | include {PORT}")
            raw(brief2)
            st2 = snmp_port_state()
            fdb2 = dev.send_command(f"display mac-address | include {PORT_SHORT}")
            raw(fdb2)
            lldp2 = dev.send_command("display lldp neighbor brief")
            raw(lldp2)
            # 判 PHY 用「数据行里没有 down」而不是「有 up」——
            # 表格列宽随设备型号变，固定宽度的字符串匹配会假阴性。
            data_lines = [ln for ln in brief2.splitlines()[1:] if ln.strip()]
            phy_line = data_lines[-1] if data_lines else ""
            recovered["phy"] = bool(phy_line) and "down" not in phy_line
            recovered["snmp"] = st2["if_oper"] == 1
            recovered["fdb"] = EXPECT_MAC in fdb2
            recovered["lldp"] = any(line.strip().startswith(PORT_SHORT) for line in lldp2.splitlines()[1:])
            detail = {"brief": phy_line, "snmp": st2,
                      "fdb_has_mac": recovered["fdb"], "lldp_has_neighbor": recovered["lldp"]}
            print(f"    恢复中: {recovered}", flush=True)
            raw(f"# 轮询: {recovered} {detail}")
        raw(f"# 最终: {recovered} {detail}")
        for k, v in recovered.items():
            log(f"B8 {k}", v, json.dumps(detail, ensure_ascii=False))
        _recovered["state"] = "四项全部恢复" if all(recovered.values()) else f"未全部恢复：{recovered}"
        if not all(recovered.values()):
            return abort("B8 恢复验证未全部通过", dev)

        # ---- B9 哈希回到基线 ----
        raw("\n---- B9 哈希 ----")
        sha2 = config_sha(dev)
        log("B9 哈希回到基线", sha2 == BASE_SHA, f"{sha2[:16]}")
        _recovered["state"] = "哈希已回基线，四项全部恢复" if sha2 == BASE_SHA else \
            f"⚠ 恢复四项通过但哈希未回基线：{sha2[:16]}"

        detail_final = dev.send_command(f"display interface {PORT}")
        raw(detail_final)
        rates = [ln for ln in detail_final.splitlines() if "seconds" in ln and "rate" in ln]
        raw(f"# 恢复后速率: {rates}")
        log("B9b 流量已恢复", bool(rates), "; ".join(rates))

        return 0
    finally:
        # ---- 兜底：不管从哪一步退出，都确认设备没被留在阻断态 ----
        # 上面每处判据失败都会走 abort()，但异常（超时、连接断、KeyboardInterrupt）不会。
        # 这一段是最后一道：端口还 down 就紧急解除，并把结论写进汇总文件。
        try:
            pc_f = parse_port_config(dev.send_command(f"display current-configuration interface {PORT}"))
            sha_f = config_sha(dev)
            if pc_f.admin_shutdown:
                print("\n[兜底] 端口仍处 admin down，紧急解除", flush=True)
                raw("\n---- 兜底：端口仍被 down，紧急解除 ----")
                raw(str(dev.send_config_set([f"interface {PORT}", "undo shutdown"])))
                time.sleep(5)
                pc_f = parse_port_config(dev.send_command(f"display current-configuration interface {PORT}"))
                sha_f = config_sha(dev)
                _recovered["state"] += " | 兜底紧急解除已执行"
            _recovered["final_admin_shutdown"] = pc_f.admin_shutdown
            _recovered["final_sha"] = sha_f
            _recovered["final_sha_matches_base"] = sha_f == BASE_SHA
            raw(f"\n# 兜底检查: admin_shutdown={pc_f.admin_shutdown} sha={sha_f} "
                f"matches_base={sha_f == BASE_SHA}")
        except Exception as exc:  # noqa: BLE001
            _recovered["final_check_error"] = f"{type(exc).__name__}: {exc}"
            print("[兜底] 检查失败:", exc)

        OUT.write_text(json.dumps({"base_sha": BASE_SHA, "port": PORT,
                                   "steps": steps, "recovered": _recovered},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            dev.disconnect()
        except Exception:  # noqa: BLE001
            pass
        print("\n==== 设备最终状态:", _recovered["state"], "====")
        print("==== 兜底：admin_shutdown =", _recovered.get("final_admin_shutdown"),
              "| 哈希回基线 =", _recovered.get("final_sha_matches_base"), "====")
        print("证据:", EVID, "| 汇总:", OUT)


if __name__ == "__main__":
    sys.path.insert(0, str(DIR))
    sys.exit(main())