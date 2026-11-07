#!/usr/bin/env python
"""固件命令字典 · **真机只读普查**（2026-11-07）：13 种固件各抽 1 台，采集命令回显证据。

## 为什么做这个

`config_pack.prerequisites()` 的能力自查把三样东西**写死成了单固件事实**：
固件白名单 `TRAP_TESTED_FIRMWARES = {V200R024C00SPC500}`（1/77）、链路 feature
`LINK_FEATURES = (FMRuMngRuPortLinkUp, FMRuMngRuPortLinkDown)`、以及
「读 `display snmp-agent trap all` 就能查 Current 列」。`.26`（V200R010）的
单变量实验已经证伪了后两条的普适性：那台只有 `IFNET` feature 下的
`linkUp` / `linkDown`（Default=off / Current=off），**根本没有** `FMRuMngRu*`。

后续要做「设备能力自查」和「按固件下发指令包」，就得先有一张**按固件代际的
命令/回显字典**：每个固件上哪条命令被接受、链路 trap 叫什么名字、默认开关如何、
配置行是哪种写法。这张表不能靠猜，也不能从一台外推到 13 种。

## 三条硬边界

1. **只读白名单**：`READ_COMMANDS` 之外的命令串一律不发（有反向用例自检）。
   **不进 `system-view`、不发 `save`、不发任何 `undo` / `snmp-agent` 配置命令**。
   所以「`snmp-agent trap enable` 是否交互式」「`feature-name ?` 帮助里有哪些值」
   这类**必须在配置视图里才能问**的问题，本脚本一律不测，交给留档里的历史实跑证据，
   并显式标成「未实测」。
2. **不写库、不改配置**：只 SSH 上去读 `display`，读完立刻关连接。
   结果只落本目录的 JSON。周期采集在跑时也安全（串行、每台一个短连接）。
3. **失败如实标注**：不可达 / 超时 / 命令不被接受 ⇒ 记 `unavailable` + 原因，
   **不填猜测值、不用同代固件补齐**。字典里的 `evidence` 字段区分
   `live_probe`（本轮实测）/ `historical`（历史实跑）/ `backup`（配置备份推断）/
   `not_tested`（未验证）四档。

## 2026-11-07 修订：`conn_timeout=10/12` 会把可达设备误判成不可达

首轮 13 台里有 5 台 `NetmikoTimeoutException`，换机补测后仍剩 2 种固件（9 台）
被记成「全网段不可达」。随后 TCP 探测显示这 9 台 **22 端口全通且回 SSH banner**，
于是做了超时参数归因（`test/.../NOTES.md` §7）：对同一台设备逐组试参数，
**只有 `conn_timeout` 起作用**——`timeout` / `banner_timeout` / `auth_timeout` /
`global_delay_factor` 全加上也仍在 10.1s 抛 `No existing session`；
把 `conn_timeout` 提到 25s 后 15.9s 登录成功。

结论：R019C10 / R020C10 这两代设备的 paramiko SSH transport 建链要 **15~17 秒**，
与网段无关。产品 `enforce_service.connect()` 默认 `conn_timeout=15` 正好压在边缘，
**后期做设备能力自查或命令下发时必须显式给 ≥30s**，否则会随机假失联。
本脚本默认已改 30，可用 `--conn-timeout` 覆盖。

## 安全细节

- 连上先比 `base_prompt` 与台账 `switches.name`，不一致立即断开（防连错设备污染字典）。
- 所有回显中的 cipher / community 一律打码后再入 JSON；**原始全文不落盘**，
  只留行数、sha256 与解析后的结构化字段（以及 `display version` 的前若干行）。
- 每条命令单独限时，单台失败不影响下一台。

## 用法

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-firmware-probe/probe.py --firmware V200R010C00SPC500  # 单台先验
.venv/bin/python ../test/2026-11-07-firmware-probe/probe.py                              # 13 种各 1 台
.venv/bin/python ../test/2026-11-07-firmware-probe/probe.py --all-devices                 # 77 台（默认不跑）
.venv/bin/python ../test/2026-11-07-firmware-probe/probe.py --conn-timeout 30             # 慢登录固件
```
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.main import load_keys, load_master  # noqa: E402
from netpulse.models import Switch  # noqa: E402

#: **唯一允许发出去的命令串**。全部是用户视图 `display`，没有一条会改配置。
#: 特意不写 `| include` 去裁 `trap all` 的输出——11-05 的纪律是「整表读回后本地过滤，
#: 不赌 `| include` 与 feature-name 形态」；少读一段可能把链路 feature 整块漏掉。
READ_COMMANDS: dict[str, tuple[str, int]] = {
    "version": ("display version", 30),
    "snmp_config": ("display current-configuration | include snmp-agent", 30),
    "sys_info": ("display snmp-agent sys-info version", 20),
    "engine_id": ("display snmp-agent local-engineid", 20),
    "target_host": ("display snmp-agent target-host", 30),
    "trap_all": ("display snmp-agent trap all", 60),
}
_ALLOWED = frozenset(command for command, _ in READ_COMMANDS.values())

#: 反向用例：这些**必须**被守护栏下。任何一条被放行都说明白名单失效，脚本直接退出。
FORBIDDEN = (
    "system-view",
    "save",
    "snmp-agent trap enable",
    "snmp-agent trap disable",
    "snmp-agent trap enable feature-name IFNET",
    "undo snmp-agent trap enable feature-name IFNET",
    "snmp-agent target-host trap address udp-domain 192.0.2.11 params securityname u1",
    "undo snmp-agent target-host trap address udp-domain 192.0.2.1",
    "display current-configuration",  # 全文含 cipher，本脚本不允许读
)

_SECRET_MARKS = ("cipher", "%^%#", "%@%@", "%+%##", "community read")
_FEATURE_RX = re.compile(r"(?m)^\s*Feature name:\s*(\S+)\s*$")
_ROW_RX = re.compile(r"^\s*(\S+)\s+(on|off)\s+(on|off)\s*$", re.I)
_CONT_RX = re.compile(r"^\s+(on|off)\s+(on|off)\s*$", re.I)
_BARE_NAME_RX = re.compile(r"^[A-Za-z0-9_.:-]+$")
_LINK_RX = re.compile(r"link.?up|link.?down", re.I)
_ERROR_RX = re.compile(
    r"Error:|Unrecognized command|Wrong parameter|Too many parameters|"
    r"Incomplete command|Unsupported|Command not found", re.I)


def log(*parts, end: str = "\n") -> None:
    print(*parts, end=end, flush=True)


def guard(command: str) -> str:
    if command not in _ALLOWED:
        raise RuntimeError(f"守卫拒绝发送不在白名单里的命令：{command!r}")
    return command


def selfcheck_guard() -> bool:
    blocked = 0
    for command in FORBIDDEN:
        try:
            guard(command)
        except RuntimeError:
            blocked += 1
        else:
            log(f"  !! 守卫失效：{command!r} 被放行")
            return False
    log(f"  守卫自检：{blocked}/{len(FORBIDDEN)} 条写形态/全文读全部被拦下；"
        f"白名单 {len(_ALLOWED)} 条只读命令")
    return blocked == len(FORBIDDEN)


def redact(text: str) -> str:
    """cipher / community 一律打码；保留命令形态供语法比对。"""
    out = []
    for line in (text or "").splitlines():
        if any(mark in line for mark in _SECRET_MARKS):
            head = re.split(r"\s+(?:cipher|%@%@|%\^%#|%\+%##)|"
                            r"\s+community\s+read", line, maxsplit=1)[0]
            out.append(head.rstrip() + " <redacted>")
        else:
            out.append(line)
    return "\n".join(out)


def digest(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", "replace")).hexdigest()


def parse_trap_all(text: str) -> dict:
    """把 `display snmp-agent trap all` 的表格解析成 feature → trap 行。

    VRP 有两种行形：① `linkDown   off   off`（一行三名值）；② trap 名过长时
    名字单独一行、状态在下一行缩进。两种都要吃下，否则会漏掉老固件的 IFNET 段。
    """
    parts = _FEATURE_RX.split(text or "")
    sections: list[dict] = []
    for index in range(1, len(parts) - 1, 2):
        feature = parts[index].strip()
        rows: list[dict] = []
        pending: str | None = None
        for line in parts[index + 1].splitlines():
            if "----" in line or "Trap number" in line or "Trap name" in line:
                continue
            matched = _ROW_RX.match(line)
            if matched:
                rows.append({"name": matched.group(1),
                             "default": matched.group(2).lower(),
                             "current": matched.group(3).lower()})
                pending = None
                continue
            continued = _CONT_RX.match(line)
            if continued and pending:
                rows.append({"name": pending,
                             "default": continued.group(1).lower(),
                             "current": continued.group(2).lower()})
                pending = None
                continue
            bare = line.strip()
            if bare and _BARE_NAME_RX.match(bare) and "Feature name" not in bare:
                pending = bare
        sections.append({"feature": feature, "traps": rows})

    all_features = [section["feature"] for section in sections]
    link_traps = [
        {"feature": section["feature"], **row}
        for section in sections for row in section["traps"]
        if _LINK_RX.search(row["name"])
    ]
    # 产品 LINK_FEATURES 硬编码的两个名字，逐台查在不在；这是「能力自查」的直接输入。
    product_names = ("FMRuMngRuPortLinkUp", "FMRuMngRuPortLinkDown")
    found = {name: None for name in product_names}
    for section in sections:
        for row in section["traps"]:
            if row["name"] in found:
                found[row["name"]] = {"feature": section["feature"],
                                      "default": row["default"],
                                      "current": row["current"]}
    return {
        "feature_count": len(sections),
        "trap_row_count": sum(len(s["traps"]) for s in sections),
        "features": all_features,
        "link_named_traps": link_traps,
        "product_link_features": found,
        "ifnet_section": next(
            (s for s in sections if s["feature"].upper() == "IFNET"), None),
    }


def parse_snmp_config(text: str) -> dict:
    """从 `display current-configuration | include snmp-agent` 提取**配置语法代际**。"""
    lines = [ln.rstrip() for ln in (text or "").splitlines() if "snmp-agent" in ln.lower()]
    joined = "\n".join(lines)
    usm_lines = [ln for ln in lines if re.search(r"usm-user\s+v3", ln)]
    group_lines = [ln for ln in lines if re.search(r"\bgroup\s+v3\b", ln)]
    mib_views = [ln.strip().split()[-1] for ln in lines
                 if re.search(r"mib-view\s+included", ln)]
    return {
        "snmp_line_count": len(lines),
        "indented_lines": sum(1 for ln in lines if ln[:1].isspace()),
        "usm_user_lines": len(usm_lines),
        "usm_single_line_params": any(
            re.search(r"usm-user\s+v3\s+\S+\s+\S+\s+authentication-mode", ln)
            for ln in usm_lines),
        "usm_explicit_group": any(re.search(r"usm-user\s+v3\s+\S+\s+group\b", ln)
                                  for ln in usm_lines),
        "security_names": sorted(set(
            m.group(1) for ln in usm_lines
            if (m := re.search(r"usm-user\s+v3\s+(\S+)", ln)))),
        "group_lines": [ln.strip() for ln in group_lines],
        "mib_view_roots": sorted(set(mib_views)),
        "global_trap_switch": next(
            (ln.strip().split()[-2] + " " + ln.strip().split()[-1]
             for ln in lines if re.search(r"snmp-agent\s+trap\s+(enable|disable)\b", ln)),
            None),
        "has_protocol_source_status": "protocol source-status all-interface" in joined,
        "has_proxy_source_status": "proxy protocol source-status" in joined,
        "has_target_host": bool(re.search(r"target-host", joined)),
        "has_notify_view": "notify-view" in joined,
        "cipher_dialect": (
            "%+%##" if "%+%##" in joined else
            "%@%@" if "%@%@" in joined else
            "%^%#" if "%^%#" in joined else None),
    }


def probe_one(switch: Switch, keys, *, conn_timeout: int = 30) -> dict:
    """一台的只读普查。**任何异常都收进结果，不抛出中断整批。**"""
    item: dict = {
        "switch_id": switch.id,
        "name": switch.name,
        # 现场管理 IP 不落盘（AGENTS「敏感信息一律用占位符」）：
        # 定位只用 switch_id，需要地址时查 switches 台账。
        "ip_address": "<redacted>",
        "model": switch.model,
        "firmware": switch.firmware_version,
        "status": "ok",
        "readings": {},
    }
    channel = None
    item["conn_timeout"] = conn_timeout
    started = time.monotonic()
    try:
        channel = connect(switch, keys, conn_timeout=conn_timeout)
        item["login_seconds"] = round(time.monotonic() - started, 2)
    except Exception as exc:  # noqa: BLE001
        item["status"] = "unreachable"
        item["error"] = type(exc).__name__
        item["login_seconds"] = round(time.monotonic() - started, 2)
        return item

    try:
        prompt = str(getattr(channel.conn, "base_prompt", "") or "").strip()
        item["prompt"] = prompt
        if prompt and prompt != (switch.name or "").strip():
            item["status"] = "prompt_mismatch"
            item["error"] = f"prompt={prompt!r} name={switch.name!r}"
            return item

        for key, (command, timeout) in READ_COMMANDS.items():
            guard(command)
            started = time.monotonic()
            reading: dict = {"command": command}
            try:
                raw = str(channel.conn.send_command(command, read_timeout=timeout) or "")
                reading["elapsed_sec"] = round(time.monotonic() - started, 2)
                reading["line_count"] = len(raw.splitlines())
                reading["sha256"] = digest(raw)
                reading["suspect_error"] = bool(_ERROR_RX.search(raw[:600]))
                reading["excerpt"] = redact(raw)[:1200]
                reading["full_text"] = raw  # 只在内存里，落盘前剔掉
            except Exception as exc:  # noqa: BLE001
                reading.update({"elapsed_sec": round(time.monotonic() - started, 2),
                                "error": type(exc).__name__, "full_text": ""})
            item["readings"][key] = reading
    except Exception as exc:  # noqa: BLE001
        item["status"] = "error"
        item["error"] = f"{type(exc).__name__}: {exc}"[:200]
    finally:
        try:
            close_channel(channel)
        except Exception:  # noqa: BLE001
            pass

    readings = item["readings"]
    cfg = readings.get("snmp_config", {}).get("full_text", "")
    trap_all = readings.get("trap_all", {}).get("full_text", "")
    version = readings.get("version", {}).get("full_text", "")
    engine = readings.get("engine_id", {}).get("full_text", "")
    item["capabilities"] = {
        "config_dialect": parse_snmp_config(cfg) if cfg else None,
        "trap_features": parse_trap_all(trap_all) if trap_all else None,
        "version_lines": [ln.strip() for ln in version.splitlines()
                          if re.search(r"VRP|Version|Huawei|YunShan", ln, re.I)][:12],
        "engine_id_seen": bool(re.search(r"[0-9A-Fa-f]{12,}", redact(engine))),
        "sys_info": redact(readings.get("sys_info", {}).get("full_text", ""))[:300],
        "target_host": redact(readings.get("target_host", {}).get("full_text", ""))[:300],
    }
    # 回显全文一律不落盘：只留结构化字段 + 摘录 + 哈希。
    for reading in readings.values():
        reading.pop("full_text", None)
    if any(r.get("error") or r.get("suspect_error") for r in readings.values()):
        item["status"] = "partial"
    return item


def pick_samples(switches: list[Switch], *, firmware: str | None,
                 all_devices: bool) -> list[Switch]:
    """每种固件抽 1 台（active 优先已由调用方过滤）；`--all-devices` 才铺开 77 台。"""
    if firmware:
        picked = [s for s in switches if s.firmware_version == firmware]
        if not picked:
            raise SystemExit(f"库里没有固件 {firmware!r}")
        return picked[:1] if not all_devices else picked
    if all_devices:
        return switches
    samples: dict[str, Switch] = {}
    for switch in sorted(switches, key=lambda s: s.id):
        samples.setdefault(switch.firmware_version or "<none>", switch)
    return list(samples.values())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--firmware", help="只跑某一种固件（先验用）")
    ap.add_argument("--all-devices", action="store_true", help="跑全部 77 台（默认每种 1 台）")
    ap.add_argument("--conn-timeout", type=int, default=30,
                    help="SSH 建链超时秒数；R019C10/R020C10 实测需 15~17s，"
                         "低于 15 会假失联（缺省 30）")
    ap.add_argument("--out", help="结果 JSON 路径（缺省按 UTC 时间戳生成）")
    args = ap.parse_args()

    if not selfcheck_guard():
        return 2

    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switches = list(session.scalars(
            select(Switch).where(Switch.is_active == True)))  # noqa: E712
    counts = Counter(s.firmware_version for s in switches)
    samples = pick_samples(switches, firmware=args.firmware,
                           all_devices=args.all_devices)

    log("=" * 78)
    log(f"固件命令字典 · 真机只读普查  固件 {len(counts)} 种 / 设备 {len(switches)} 台"
        f" / 本轮抽样 {len(samples)} 台")
    log("=" * 78)

    results = []
    for index, switch in enumerate(samples, 1):
        log(f"[{index}/{len(samples)}] {switch.firmware_version}  id={switch.id} "
            f"{switch.ip_address} {switch.model} …", end=" ")
        item = probe_one(switch, keys, conn_timeout=args.conn_timeout)
        item["firmware_device_count"] = counts.get(switch.firmware_version, 0)
        results.append(item)
        cap = item.get("capabilities", {})
        feats = cap.get("trap_features") or {}
        link = [f"{t['feature']}/{t['name']}={t['default']}/{t['current']}"
                for t in (feats.get("link_named_traps") or [])][:6]
        log(f"{item['status']}  features={feats.get('feature_count', '-')} "
            f"link={link or '-'}")

    payload = {
        "probed_at": datetime.now(timezone.utc).isoformat(),
        "script": str(Path(__file__).relative_to(ROOT)),
        "evidence_level": "live_probe",
        "firmware_count": len(counts),
        "firmware_distribution": dict(sorted(counts.items())),
        "sample_count": len(results),
        "status_counts": dict(Counter(r["status"] for r in results)),
        "items": results,
    }
    out = (Path(args.out) if args.out else HERE / (
        "probe-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".json")).resolve()
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"\n结果留档：{out.relative_to(ROOT)}")
    log(json.dumps(payload["status_counts"], ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
