"""第 0 步 **0c 段**：本地解析 trap 特征全集 + 修正测试 MAC 的查询格式。

## 为什么要有这一段

0b 的结果里有**两处与计划里的预期不符**，不查清就不能进插拔：

1. **本机没有 `LLDP` 特征名，也没有 `MACTAB` 特征名。**
   计划 §4.2 预期阶段 B（`GE0/0/1` 插拔）会顺带产生
   「MAC 学习 / 接入 / ARP」类 trap。**若设备侧压根没有这些 trap 特征，
   阶段 B 的「丰富样本」并不比阶段 A 丰富** —— 那两阶段就退化成两次重复实验。
   本段把 88 个特征名全部列出来，看它们到底覆盖什么。
   ⚠ **不要用「我以为 VRP 有 MACTAB 这个特征名」去下结论**：
   特征名是设备自己的枚举，查不到就是查不到，去 `?` 或翻文档确认，不要猜。

2. **`display mac-address | include 2b67cf2452` 返回空。**
   AGENTS.md §17 记过「CLI 输出省略前导零（`000d:810d:19b4` vs `00:0d:81:0d:19:b4`）」，
   所以**分隔符与前导零都可能是匹配不上的原因**，不能据此断定「终端不在表里」。
   本段用四种常见格式各查一次，**必须区分「没有这台 MAC」与「格式没对上」**。

```powershell
backend\\.venv\\Scripts\\python.exe -X utf8 test\\2026-10-17-p0-plan\\step0c_local_scan.py
```
"""

from __future__ import annotations

import json
import re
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

sys.path.insert(0, str(HERE))
from step0b_probe_fixes import parse_trap_all  # noqa: E402

TARGET = "192.127.241.27"
SWITCH_ID = 3172

# 四种候选写法。**不要只试一种就下结论**——「格式没对上」和「MAC 不在表里」
# 的现象完全一样（都返回空），只试一种就是把探针的错写成设备的缺陷。
MAC_FORMS = {
    "裸 12 位": "2b67cf2452",
    "冒号带前导零": "00:2b:67:cf:24:52",
    "冒号省略前导零": "2b67:cf24:52",
    "横杠分段": "002b-67cf-2452",
}


def main() -> int:
    out = {"collected_at": datetime.now().isoformat(timespec="seconds")}

    print("=" * 78)
    print("① trap 特征全集（本地读 0a 落下的 trap_all.txt，不再连设备）")
    print("=" * 78)
    text = (HERE / "trap_all.txt").read_text(encoding="utf-8")
    feats = parse_trap_all(text)
    names = sorted(feats, key=str.lower)
    print(f"    {len(names)} 个特征 / {sum(len(v) for v in feats.values())} 条 trap\n")
    for i in range(0, len(names), 4):
        row = "    ".join(f"{n:<22}" for n in names[i:i + 4])
        print("    " + row)

    print()
    print("=" * 78)
    print("② 按主题筛：链路 / MAC 表 / LLDP / 接入认证 / 配置变更")
    print("=" * 78)
    buckets = {
        "链路 up/down": r"(LinkUp|LinkDown|PortUp|PortDown|Link.*(Up|Down)|Up|Down)",
        "MAC 表变化": r"(Mac|MAC|Fdb|FDB|ARP|Arp)",
        "LLDP": r"(Lldp|LLDP|Lldp)",
        "接入/认证": r"(Auth|Login|Logout|Access|User)",
        "配置变更": r"(Cfg|Config|ConfigChange)",
        "接口/端口": r"(If|Interface|Port)",
    }
    for label, pat in buckets.items():
        hits = []
        for fname, items in feats.items():
            for it in items:
                if re.search(pat, it["trap"]) and it["current"] == "on":
                    hits.append((fname, it["trap"]))
        print(f"    {label:<12} 当前开 {len(hits):>3} 条")
        for fname, trap in hits[:12]:
            print(f"        [{fname}] {trap}")
        if len(hits) > 12:
            print(f"        …… 另有 {len(hits) - 12} 条")
    out["features"] = {k: v for k, v in feats.items()}

    # ---------- SSH：测试 MAC 的四种格式 ----------
    print()
    print("=" * 78)
    print("③ 测试终端 MAC 的四种格式各查一次")
    print("=" * 78)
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

    from netmiko import ConnectHandler
    conn = ConnectHandler(device_type="huawei_vrp", host=TARGET,
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)
    try:
        mac_hits = {}
        for label, form in MAC_FORMS.items():
            try:
                raw = conn.send_command(
                    f"display mac-address | include {form}", read_timeout=60)
                body = [ln for ln in raw.splitlines() if form.lower() in ln.lower()]
                mac_hits[label] = {"form": form, "raw_len": len(raw), "hits": body}
                mark = "命中" if body else "空"
                print(f"    [{mark}] {label:<16} `{form}`  返回 {len(raw)} 字符")
                for ln in body[:4]:
                    print(f"             {ln.strip()}")
            except Exception as exc:  # noqa: BLE001
                mac_hits[label] = {"form": form, "error": f"{type(exc).__name__}: {exc}"}
                print(f"    [FAIL] {label}: {mac_hits[label]['error'][:90]}")
        out["mac_lookup"] = mac_hits

        # GE0/0/1 上到底挂着谁：整个 FDB 里筛 VLAN 321 的行
        print()
        print("    ---- 反向：FDB 里 VLAN 321 上有哪些 MAC ----")
        try:
            raw = conn.send_command("display mac-address | include 321", read_timeout=60)
            rows = [ln for ln in raw.splitlines()
                    if re.search(r"\b321\b", ln) and "-" in ln]
            print(f"    筛到 {len(rows)} 行")
            for ln in rows[:15]:
                print("      ", ln.strip())
            out["vlan321"] = rows
        except Exception as exc:  # noqa: BLE001
            print(f"    FAIL {exc}")

        # 端口计数：GE0/0/1 与 GE0/0/2 各有几个 MAC
        print()
        print("    ---- 逐端口 MAC 计数（阶段 B 的期望值基线）----")
        for port in ("GigabitEthernet0/0/1", "GigabitEthernet0/0/2"):
            try:
                raw = conn.send_command(
                    f"display mac-address interface {port}", read_timeout=60)
                rows = [ln for ln in raw.splitlines() if "-" in ln]
                print(f"    {port:<24} {len(rows)} 个 MAC")
                for ln in rows[:6]:
                    print("        ", ln.strip())
                out.setdefault("per_port_mac", {})[port] = rows
            except Exception as exc:  # noqa: BLE001
                print(f"    {port}: FAIL {str(exc)[:80]}")
    finally:
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    p = HERE / f"step0c-{stamp}.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    print(f"\n-> {p.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())