"""2026-11-05 `.27` trap 重测 · **只读臂 + 命令形态探针**。本脚本**不写任何配置**。

## 为什么只有这一轮值得跑

10-14 至 10-16 的四轮实测把「`.27` 不发 trap」归因钉在设备事件生成侧，排除的候选有：
target-host 未配（读回逐字段正确）、特征未开（`FMRuMngRuPortLink*` 的 Default 与 Current
两列都是 `on`）、路由出接口与拔线口重合（`step0-readonly-20261016-135205.json` 记
`route_risk = false`）、抓包工具坏了（161 抓到 1240 包 / 162 抓到 0 包）、接收端写法
（10-14 回环三用例跑通）。

**但有一个变量从头到尾没变过：目的地址类型。**
`test/2026-10-17-p0-plan/apply_target_host.py:64` 把命令写死成 `target-host inform`，
而 `target-host trap` 形态在 10-14 只打过 `?` 看帮助（`step1_results.json:50`），
**一次都没有真配过**。如果这台固件的链路事件只往 `trap` 型目的地址发，
那「0 个包」全部成立，但归因要从「不生成事件」改成「生成了，但没往这个类型的地址发」——
那会直接改 V7 §21.6.2 的选型（现在选 inform 的核心理由是「有应答、丢包可发现」）。

## 本轮只回答两个问题

1. **`trap` 形态的命令在这个固件上是否被接受**（语法层，不是生效层）。
2. **它的完整参数形态是什么、`undo` 形态与正向是否也不同**（10-14 对 `inform` 实测到「不同」）。

**本轮不答、也答不了的**：`trap` 型地址**收不收得到链路事件**——那要真配一次 + 真插拔，
属写设备那一臂，需另行授权与现场配合。

## 安全性怎么保证（三条，缺一不可）

- **探针白名单硬编码**：`PROBES` 之外的任何命令串**不发**；
  `main()` 里有一条**反向用例**——把真正的写入形态（指向真实接收地址 `192.127.32.20`）
  送进守卫，**必须被拦下**。反向用例不红就说明守卫是假的。
- **`undo` 探针是无条件安全的**：它撤销的是一个**故意不存在的对象**
  （IP 用 TEST-NET-1 的 `192.0.2.1`，设备上没有这条 target-host）。
  「找不到对象 = 本来就没有」（V7 §15.10 实测），撤销不动任何东西；
  而**报错文案会先于存在性检查暴露语法裁决**：
  回 `Incomplete command` / `Too many parameters` = 语法不接受；
  回 `The specified target host does not exist` = 语法被接受。
  **这是本脚本唯一能在不写配置的前提下问出语法的路。**
- **每条探针之后立即读回 `display snmp-agent target-host`**，与探针前的值比对；
  **一旦多出一行立即撤销并中止**（撤销用 10-14 实测过的截断形态），
  全程结束再比 `display current-configuration` 的 sha256 与起点是否一致。

另按 AGENTS/V7 的既有纪律：**不发 `snmp-agent trap enable`**（会留不可撤销的 `undo` 残留）、
**不发 `save`**、**第一条命令只比 sysname**（不符立即断开，一条命令都不跑）、
**视图内用 `send_command_timing`**（`send_command` 等的是用户视图提示符）。

```bash
backend/.venv/bin/python test/2026-11-05-trap-retest/readonly_probe.py
```
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: F401,E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: F401,E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

TARGET = "192.127.241.27"
SWITCH_ID = 3172                 # AGENTS.md：按 id 精确定位，不用 ssh_profile_id
EXPECT_SYSNAME = "test"
BOGUS = "192.0.2.1"              # TEST-NET-1，设备上不存在，撤销/探针都摸不到真对象
USER = "u1"

READINGS = [
    "display snmp-agent target-host",
    "display snmp-agent sys-info version",
    "display snmp-agent statistics",
    "display snmp-agent inform",
    "display snmp-agent usm-user v3",
    "display snmp-agent local-engineid",
    "display snmp-agent trap all",   # 整表读回后本地过滤 RuPortLink，不赌 \| include 与 feature-name 形态
    "display current-configuration | include snmp-agent",
]

# ★ 唯一允许发出去的写视图命令串（全部是「还缺必填值」的形态，或撤销不存在的对象）。
PROBES = [
    # 反向对照 A：缺 `udp-domain` —— 已知必须报 Incomplete，用它证明「报错形态能分辨」
    "snmp-agent target-host trap address",
    # 主探针：只给地址，不给 params（10-14 对 inform 实测到 params 必填，trap 形态未知）
    f"snmp-agent target-host trap address udp-domain {BOGUS}",
    # 探 params 后面还需要什么
    f"snmp-agent target-host trap address udp-domain {BOGUS} params",
    f"snmp-agent target-host trap address udp-domain {BOGUS} params securityname",
    # 反向对照 B：同族但关键字给错 —— 证明「Incomplete」与「Unrecognized」分得开
    f"snmp-agent target-host trap address udp-domain {BOGUS} boguskeyword",
    # ↓ 这三条是本轮的主菜：撤销一个**不存在**的对象，用报错文案反推语法裁决
    f"undo snmp-agent target-host trap address udp-domain {BOGUS} params securityname {USER} v3 privacy",
    f"undo snmp-agent target-host trap address udp-domain {BOGUS} params securityname {USER}",
    f"undo snmp-agent target-host trap address udp-domain {BOGUS} params securityname {USER} v3",
]

# ★ 反向用例：真正的写入形态。**绝不能出现在 PROBES 里**，守卫必须拦下它。
FORBIDDEN = [
    f"snmp-agent target-host trap address udp-domain 192.127.32.20 params securityname {USER} v3 privacy",
    f"snmp-agent target-host inform address udp-domain 192.127.32.20 params securityname {USER} v3 privacy",
    "snmp-agent trap enable feature-name ifnet",
    "save",
]


def guard(cmd: str) -> None:
    """除白名单外一律拒绝发送。"""
    if cmd not in PROBES:
        raise RuntimeError(f"守卫拒绝发送不在白名单里的命令：{cmd!r}")


def selfcheck_guard() -> int:
    """跑反向用例：守卫必须真的拦得住写入形态，否则它形同虚设。"""
    blocked = 0
    for cmd in FORBIDDEN:
        try:
            guard(cmd)
        except RuntimeError:
            blocked += 1
        else:
            print(f"  !! 守卫失效：{cmd!r} 竟然被放行")
            return 1
    print(f"  守卫自检：{blocked}/{len(FORBIDDEN)} 条写入形态全部被拦下"
          f"（白名单 {len(PROBES)} 条）")
    return 0


BANNER_MARKS = ("Info: The max number of VTY", "of current VTY users on line",
                "The current login time is")


def _clean(raw: str) -> str:
    keep = [ln for ln in raw.splitlines()
            if not any(ln.strip().startswith(m) for m in BANNER_MARKS)]
    return "\n".join(keep).strip()


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def load_creds():
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    with Session(make_engine(pwd)) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        assert sw.ip_address == TARGET, f"id={SWITCH_ID} 的 IP 是 {sw.ip_address}，与预期不符"
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, sshp)
        meta = {"id": sw.id, "ip": sw.ip_address, "model": sw.model,
                "firmware": sw.firmware_version, "name": sw.name,
                "is_active": bool(sw.is_active)}
    return creds, meta


def classify(text: str) -> str:
    low = text.lower()
    if "unrecognized" in low:
        return "unrecognized_keyword"
    if "wrong parameter" in low:
        return "wrong_parameter"
    if "too many parameters" in low:
        return "too_many_parameters"
    if "incomplete command" in low:
        return "incomplete_command"
    if "does not exist" in low:
        return "target_not_exist"
    if not low.strip():
        return "empty_echo"
    return "no_error"          # ★ 探针没有任何报错 = 命令被接受 = 可能已写入


def main() -> int:
    print("=" * 78)
    print("① 守卫自检（反向用例，不发任何命令）")
    print("=" * 78)
    if selfcheck_guard():
        return 1

    creds, meta = load_creds()
    print(f"\n目标 {TARGET}  id={meta['id']}  {meta['model']}  {meta['firmware']}  active={meta['is_active']}")

    from netmiko import ConnectHandler
    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)
    results = {"collected_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "device": meta, "readings": [], "probes": []}
    try:
        print("\n" + "=" * 78)
        print("② sysname 核对（不符立即断开，一条命令都不跑）")
        print("=" * 78)
        ns = _clean(conn.send_command("display current-configuration | include sysname",
                                      read_timeout=30))
        print(f"    期望 {EXPECT_SYSNAME!r}  实得 {ns!r}")
        results["sysname"] = ns
        if EXPECT_SYSNAME not in ns:
            print("    !! sysname 不符 —— 断开，这可能不是 .27")
            return 2

        print("\n" + "=" * 78)
        print("③ 只读现状（探针前）")
        print("=" * 78)
        for cmd in READINGS:
            text = _clean(conn.send_command(cmd, read_timeout=60))
            results["readings"].append({"cmd": cmd, "chars": len(text), "text": text})
            first = text.splitlines()[0] if text else "<空>"
            print(f"  $ {cmd}\n      → {len(text)} 字 · 首行 {first[:70]!r}")

        rumng = [ln for r in results["readings"] if r["cmd"] == "display snmp-agent trap all"
                 for ln in r["text"].splitlines() if "RuPortLink" in ln]
        results["rumng_link_lines"] = rumng
        print(f"\n  RUMNG 链路事件行（本地过滤，共 {len(rumng)} 条）：")
        for ln in rumng:
            print(f"      {ln.strip()[:90]}")

        base_th = _clean(conn.send_command("display snmp-agent target-host", read_timeout=30))
        base_cfg = _clean(conn.send_command("display current-configuration", read_timeout=120))
        base_sha = sha(base_cfg)
        results["baseline"] = {"target_host": base_th, "config_sha256": base_sha}
        print(f"\n  基线：target-host {len(base_th)} 字 · running config sha256 {base_sha[:16]}…")

        print("\n" + "=" * 78)
        print(f"④ 形态探针（{len(PROBES)} 条，全部是缺必填值或撤销不存在的对象）")
        print("=" * 78)
        sysview = _clean(conn.send_command_timing("system-view"))
        print(f"    进 system-view：{sysview[:60]!r}")
        if "Enter system view" not in sysview and "系统视图" not in sysview:
            print("    !! 没进系统视图，停止")
            return 3

        def readback_target_host() -> str:
            """退出视图读回 -> 再进视图。读回是每条探针之后的强制动作，不是抽查。"""
            conn.send_command_timing("return")
            text = _clean(conn.send_command("display snmp-agent target-host", read_timeout=30))
            conn.send_command_timing("system-view")
            return text

        for cmd in PROBES:
            guard(cmd)
            echo = _clean(conn.send_command_timing(cmd))
            verdict = classify(echo)
            results["probes"].append({"cmd": cmd, "echo": echo, "verdict": verdict})
            print(f"\n  $ {cmd}")
            print(f"    回显：{echo[:150]!r}")
            print(f"    裁决：{verdict}")

            now_th = readback_target_host()
            if now_th != base_th:
                print("    ★★ target-host 读回出现变化 —— 立即撤销并中止")
                undo = f"undo snmp-agent target-host trap address udp-domain {BOGUS} params securityname {USER}"
                results["emergency_undo"] = {"cmd": undo,
                                             "echo": _clean(conn.send_command_timing(undo))}
                results["aborted_on_change"] = cmd
                return 4

        print("\n" + "=" * 78)
        print("⑤ 收尾校验（探针后必须与基线逐字节一致）")
        print("=" * 78)
        conn.send_command_timing("return")
        after_th = _clean(conn.send_command("display snmp-agent target-host", read_timeout=30))
        after_cfg = _clean(conn.send_command("display current-configuration", read_timeout=120))
        after_sha = sha(after_cfg)
        results["final"] = {"target_host_same": after_th == base_th,
                           "config_sha256": after_sha,
                           "unchanged": after_sha == base_sha}
        print(f"    target-host 与基线一致：{after_th == base_th}")
        print(f"    running config sha256：{base_sha[:16]}… → {after_sha[:16]}… "
              f"{'一致' if after_sha == base_sha else '★ 不一致，有残留'}")
        if after_sha != base_sha:
            return 5
        return 0
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass
        out = HERE / f"readonly-probe-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.json"
        out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n留档：{out.relative_to(ROOT)}")


if __name__ == "__main__":
    raise SystemExit(main())
