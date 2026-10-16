"""P0-1 第 0 步 **0a 段：只读体检**。本脚本一条写命令都不发。

## 为什么先只读

计划的第 0 步里只有 `snmp-agent target-host inform` 一条是写命令，
其余全是读。**把读的部分先跑完并报告，是为了让写命令在「硬前置已验」之后才发**——
硬前置不通过就不该有任何写入残留。

## 本段要拿的五件事

1. **探连通性**（SNMP GET sysDescr + SSH）——「窗口还开着」是要验的，不是假设的
   （10-16 立的纪律；上一份 gap-list 吃过一次「清单与证据脱节」的亏）
2. **★ 硬前置：到 NetPulse 接收地址 192.127.32.20 的路由出接口**
   10-16 记了「走默认路由 `0.0.0.0/0 → 192.127.241.254`」，
   **但没记这条路由的出接口**。若它绑在 `GigabitEthernet0/0/1` 上，
   拔线会切断**接收链路本身** → 零包 → **会被误判成「设备不发 trap」**。
3. **P0-1a：设备侧 trap 日志/缓冲区能不能读到** —— `display snmp-agent trap all`
   之外，是否还有历史的 trap 记录。**这是本段信息量最大的一项**：
   10-16 排掉六个候选后把根因钉在设备侧，**但从没查设备自己有没有生成过 trap**。
4. **端口现状**：`GE0/0/1` 与 `GE0/0/2` 的 PHY、配置、admin 状态
   —— 10-14 的记录已过去两天，**不能拿两天前的状态当现状**；
   而 `GE0/0/7~46` 全是 `*down`，**admin down 口插拔不产生链路事件**
5. **running config sha256**：基线是 `3963c554…`（10-16 记录）。变了说明有别人动过设备

## 纪律

- **第一条命令只比 sysname，不符立即断开、一条命令都不跑**（AGENTS.md 硬要求）
- **绝不出现 `snmp-agent trap enable`** —— 它会留**不可撤销的 `undo` 残留**，
  而 `.27` 已经因为 10-14 的实验带了一条（V7 §18 第一条）
- 探命令存不存在时**直接跑、不要先打 `?`**：`?` 在参数已完整时不触发帮助而是
  **把命令执行掉**（10-16 在 `reset trap ?` 上栽过）。**用报错信息当答案比打 `?` 安全。**
- 命令不存在时记 `Error: Unrecognized...`，**不要改写命令去猜**
  （`Error:` 后**有**冒号 = 缺参数，**无**冒号 = 关键字在当前视图不被识别）

```powershell
backend\\.venv\\Scripts\\python.exe -X utf8 test\\2026-10-17-p0-plan\\step0_readonly_checkup.py
```
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

TARGET = "192.127.241.27"
SWITCH_ID = 3172                 # AGENTS.md：**按 id 精确定位，不用 ssh_profile_id**
EXPECT_SYSNAME = "test"
RECV_ADDR = "192.127.32.20"      # NetPulse 侧的接收地址（catch_device_inform.py 默认 bind）
BASE_SHA = "3963c554"             # 10-16 记录的 running config 基线前缀

BANNER_MARKS = (
    "Info: The max number of VTY",
    "of current VTY users on line",
    "The current login time is",
)


def _clean(raw: str) -> str:
    keep = [ln for ln in raw.splitlines()
            if not any(ln.strip().startswith(m) for m in BANNER_MARKS)]
    return "\n".join(keep).strip()


def load_creds():
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    with Session(make_engine(pwd)) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, sshp)
        meta = {"id": sw.id, "ip": sw.ip_address, "model": sw.model,
                "firmware": sw.firmware_version, "name": sw.name}
    assert sw.ip_address == TARGET, f"id={SWITCH_ID} 的 IP 是 {sw.ip_address}，与预期不符"
    return creds, meta


def snmp_get(creds: dict, oid: str) -> dict:
    """一次 GET 探连通性。**这不是 walk**，所以不违反「walk 只有一份实现」那条纪律。

    凭据组装**复用产品代码 `netpulse.mac_probe._userdata`**——它已同时处理
    v2c 与 v3（`.27` 走 v3：`u1` / SHA / AES-128）。**不重写一份 USM 表**：
    协议映射写错一处，报错形态与「口令错」一样，看不出是谁的问题。
    """
    import asyncio
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd)

    from netpulse.mac_probe import _userdata

    async def run():
        eng = SnmpEngine()
        target = await UdpTransportTarget.create(
            (creds["ip_address"], 161), timeout=5, retries=0)
        objs = [ObjectType(ObjectIdentity(oid))]
        err = errorStatus = errIdx = None
        varbinds = []
        # pysnmp 7 的 get_cmd 是协程生成器
        async for item in get_cmd(eng, _userdata(creds), target, ContextData(), *objs):
            err = item.errorIndication
            errorStatus, errIdx, varbinds = (item.errorStatus, item.errorIndex,
                                             item.varBinds)
        eng.close_dispatcher()
        return {"oid": oid, "version": creds.get("snmp_version"),
                "error": err, "errorStatus": errorStatus,
                "varbinds": [(str(n), str(v)) for n, v in (varbinds or [])]}

    return asyncio.run(run())


def main() -> int:
    out = {"collected_at": datetime.now().isoformat(timespec="seconds"),
           "target": TARGET, "recv_addr": RECV_ADDR, "commands": []}
    creds, meta = load_creds()
    out["device"] = meta
    print(f"目标 {TARGET}  id={meta['id']}  {meta['model']}  {meta['firmware']}\n")

    # ---------- ① 探连通性 ----------
    print("=" * 78)
    print("① 探连通性（SNMP GET sysDescr.0）")
    print("=" * 78)
    try:
        g = snmp_get(creds, "1.3.6.1.2.1.1.1.0")
        print("   ", json.dumps(g, ensure_ascii=False)[:300])
        out["snmp_get"] = g
    except Exception as exc:  # noqa: BLE001
        print(f"    探针自身失败：{type(exc).__name__}: {exc}")
        out["snmp_get_error"] = f"{type(exc).__name__}: {exc}"

    # ---------- SSH ----------
    from netmiko import ConnectHandler
    print()
    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)
    try:
        # ---- ② ★ 第一条命令只比 sysname，不符立即断开 ----
        print("=" * 78)
        print("② sysname 核对（AGENTS.md：不符立即断开，一条命令都不跑）")
        print("=" * 78)
        ns = _clean(conn.send_command(
            "display current-configuration | include sysname", read_timeout=30))
        print(f"    期望 {EXPECT_SYSNAME!r}  实得 {ns!r}")
        out["sysname"] = ns
        if EXPECT_SYSNAME not in ns:
            print("    !! sysname 不符 —— 断开，这可能不是 .27")
            return 2

        def run(cmd: str, t: int = 60) -> dict:
            r = {"cmd": cmd}
            try:
                raw = conn.send_command(cmd, read_timeout=t)
                r.update(ok=True, text=_clean(raw), chars=len(_clean(raw)))
            except Exception as exc:  # noqa: BLE001
                r.update(ok=False, error=f"{type(exc).__name__}: {exc}")
            out["commands"].append(r)
            return r

        # ---- ③ running config sha256（基线比对）----
        print()
        print("=" * 78)
        print(f"③ running config sha256（10-16 基线 {BASE_SHA}…）")
        print("=" * 78)
        r = run("display current-configuration", 90)
        if r["ok"]:
            sha = hashlib.sha256(r["text"].encode("utf-8")).hexdigest()
            r["sha256"] = sha
            same = sha.startswith(BASE_SHA)
            print(f"    {sha[:16]}…  {'一致' if same else '★ 与基线不一致 —— 有别人动过设备'}")
            print(f"    {len(r['text'].splitlines())} 行")
        else:
            print(f"    FAIL {r['error']}")

        # ---- ④ ★ 硬前置：到接收地址的路由出接口 ----
        print()
        print("=" * 78)
        print("④ ★ 硬前置：到 NetPulse 接收地址的路由出接口")
        print("=" * 78)
        r = run("display ip routing-table", 60)
        if r["ok"]:
            (HERE / "routing_table.txt").write_text(r["text"], encoding="utf-8", newline="\n")
            hits = [ln for ln in r["text"].splitlines()
                    if RECV_ADDR.split(".")[2] in ln or ln.strip().startswith("0.0.0.0/0")]
            print(f"    匹配 {RECV_ADDR} 段或默认路由的条目共 {len(hits)} 行：")
            for ln in hits[:12]:
                print("     ", ln)
            if not hits:
                print("    ★ 没匹配到默认路由 —— 需要人工读 routing_table.txt")
            # 出接口默认是最后一列
            egress = []
            for ln in hits:
                parts = ln.split()
                if len(parts) >= 2:
                    egress.append(parts[-1])
            out["route_egress_candidates"] = sorted(set(egress))
            risky = [e for e in out["route_egress_candidates"]
                     if "GigabitEthernet0/0/1" in e or "XGE" in e.upper()]
            print()
            print(f"    出接口候选：{out['route_egress_candidates']}")
            print(f"    ★ 是否命中 GE0/0/1：{'★★ 是 —— 插拔实验必须改用 GE0/0/2~6' if risky else '否，安全'}")
            out["route_risk"] = bool(risky)

        # ---- ⑤ 端口现状 ----
        print()
        print("=" * 78)
        print("⑤ 端口现状（GE0/0/1 与 GE0/0/2）")
        print("=" * 78)
        r = run("display interface brief", 90)
        if r["ok"]:
            (HERE / "display_interface_brief.txt").write_text(
                r["text"], encoding="utf-8", newline="\n")
            for ln in r["text"].splitlines():
                if any(k in ln for k in ("Interface ", "GigabitEthernet0/0/1 ",
                                         "GigabitEthernet0/0/2 ",
                                         "GigabitEthernet0/0/48 ")):
                    print("    ", ln.strip())
        for port in ("GigabitEthernet0/0/1", "GigabitEthernet0/0/2"):
            r = run(f"display current-configuration interface {port}", 30)
            if r["ok"]:
                print(f"    --- {port} ---")
                for ln in r["text"].splitlines():
                    print("      ", ln)

        # ---- ⑥ ★ P0-1a：设备侧 trap 日志 / 缓冲区 ----
        print()
        print("=" * 78)
        print("⑥ ★ P0-1a：设备侧 trap 日志能不能读到")
        print("=" * 78)
        print("    （直接跑、用报错信息当答案；不打 `?`——`?` 会把命令执行掉）")
        for cand in ("display snmp-agent trap log",
                     "display snmp-agent trap buffer",
                     "display snmp-agent trap history"):
            r = run(cand, 30)
            tag = "OK  " if r["ok"] else "FAIL"
            print(f"    [{tag}] {cand}")
            if r["ok"]:
                body = r["text"]
                print(f"           {len(body.splitlines())} 行 / {r['chars']} 字符")
                for ln in body.splitlines()[:10]:
                    print("            ", ln)
                (HERE / f"{cand.split()[-1]}.txt").write_text(
                    body, encoding="utf-8", newline="\n")
            else:
                print(f"           {r['error'][:120]}")

        # ---- ⑦ trap 特征全量快照 + 关联状态 ----
        print()
        print("=" * 78)
        print("⑦ display snmp-agent trap all（全量特征开关）")
        print("=" * 78)
        r = run("display snmp-agent trap all", 60)
        if r["ok"]:
            (HERE / "trap_all.txt").write_text(r["text"], encoding="utf-8", newline="\n")
            print(f"    {len(r['text'].splitlines())} 行，已存 trap_all.txt")
            for key in ("RUMNG", "IFNET", "LLDP", "MACTAB"):
                hit = [ln for ln in r["text"].splitlines() if ln.strip().startswith(key)]
                on = sum(1 for ln in hit if " on" in ln or "enable" in ln)
                print(f"    {key:<8} 出现 {len(hit):>3} 条，开着 {on}")

        for cmd in ("display snmp-agent usm-user",
                    "display snmp-agent local-engineid",
                    "display snmp-agent target-host",
                    "display current-configuration | include sys-info",
                    "display current-configuration | include snmp-agent target-host"):
            r = run(cmd, 30)
            print(f"    [{'OK  ' if r['ok'] else 'FAIL'}] {cmd}")
            if r["ok"]:
                for ln in r["text"].splitlines()[:12]:
                    print("            ", ln)
            else:
                print(f"            {r['error'][:110]}")

        # ---- ⑧ 测试终端 MAC 是否还在 GE0/0/1 ----
        print()
        print("=" * 78)
        print("⑧ 测试终端 2b67cf2452 是否仍在 FDB（阶段 B 的验证锚点）")
        print("=" * 78)
        r = run("display mac-address 2b67cf2452", 30)
        if r["ok"]:
            print(f"    {r['text'][:300]}")
        else:
            print(f"    FAIL {r['error'][:120]}")
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = HERE / f"step0-readonly-{stamp}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1),
                    encoding="utf-8", newline="\n")
    ok = sum(1 for r in out["commands"] if r["ok"])
    print()
    print("=" * 78)
    print(f"命令 {ok}/{len(out['commands'])} 成功；出接口风险="
          f"{out.get('route_risk')}  -> {path.name}")
    print("=" * 78)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())