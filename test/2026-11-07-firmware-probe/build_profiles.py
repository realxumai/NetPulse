#!/usr/bin/env python
"""把三份普查留档合并成 `backend/netpulse/firmware_profiles.json`（可重建）。

数据源：

| 文件 | 内容 | 证据等级 |
|---|---|---|
| `probe-13.json` | 13 种固件各 1 台真机只读普查 | `live_probe` |
| `probe-retry.json` | 对首轮不可达固件换机补测 | `live_probe` / `unreachable` |
| `probe-slow.json` | `conn_timeout=30` 复测 2 种「慢登录」固件 | `live_probe` |
| `backup-matrix.json` | 77 份最新配置备份按固件归类 | `backup_only` |

**2026-11-07 第三轮修订**：前两轮判为「全网段不可达」的 2 种固件，实际是
`conn_timeout=10/12` 短于其 SSH transport 建链耗时（实测 14.7~17.7s）造成的
假失联（TCP 22 全通、banner 正常）。`probe-slow.json` 覆盖后 13/13 全为
`live_probe`，`backup_only` 归零；同时把建链耗时写进每个 profile 的 `connection`，
供后期设备能力自查 / 命令下发的连接参数消费。

**历史实跑证据**（`HISTORICAL`）单独维护，不混进本轮只读普查：
`.26` 单变量实验验证过 `notify-view` 追加/正向撤销、交互式全局开关与
target-host；`.27` B4 验证过 target-host 下发/读回/undo，并留下
`undo ... feature-name IFNET` 不可再撤的残留行教训。

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-firmware-probe/build_profiles.py
```
"""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.firmware_profiles import (  # noqa: E402
    BACKUP_ONLY, LIVE_PROBE, SCHEMA,
)

FIRST = HERE / "probe-13.json"
RETRY = HERE / "probe-retry.json"
SLOW = HERE / "probe-slow.json"
MATRIX = HERE / "backup-matrix.json"
OUT = ROOT / "backend" / "netpulse" / "firmware_profiles.json"

#: 写命令草案。**全部未在本轮验证**，仅记录「该固件上合理的形态」供后期设计指令包。
#: `drafts()` 一律打 `executable=False`，所以这里给模板不等于允许下发。
COMMON_DRAFTS = {
    "enable_link_traps": "snmp-agent trap enable feature-name IFNET",
    "undo_link_traps": "undo snmp-agent trap enable feature-name IFNET",
    "notify_view": "<GROUP_LINE> notify-view <VIEW>",
    "undo_notify_view": "<ORIGINAL_GROUP_LINE>",
    "target_host": "snmp-agent target-host trap address udp-domain <NAC_IP> "
                   "params securityname <USER> v3 privacy",
    "undo_target_host": "undo snmp-agent target-host trap address udp-domain "
                        "<NAC_IP> params securityname <USER>",
    "global_trap_enable": "snmp-agent trap enable",
    "undo_global_trap_enable": "snmp-agent trap disable",
}

#: pack-1 撤销骨架的代际分叉（2026-11-10 `241.21` 真机三段闭环，见
#: `firmware_profiles.json` 的 `V100R006C05.notes`）。**生成脚本必须带上它**：
#: 否则按 COMMON_DRAFTS 重建会把老 VRP 的短形态覆盖回长形态，重新引入
#: 「票里给已否证命令」的 A1。`firmware_profiles.all_profiles()` 会严格枚举校验。
UNDO_TARGET_HOST_BY_FIRMWARE = {
    "V100R006C05": "undo snmp-agent target-host <NAC_IP> securityname <USER>",
}

#: **写命令风险台账**（跨固件通用的硬事实，逐条指回事故/实验留档）。
#: 这不是「命令能不能用」的判断，而是「用之前必须知道会发生什么」：
#: 后期做设备能力自查和按代际下发指令包时，`drafts()` 会把这份台账一起带出，
#: 避免有人拿 `?` 去探命令、或拿 `undo` 去撤 feature 开关，重演 10-14 事故。
WRITE_HAZARDS = (
    {
        "id": "undo_feature_switch_leaves_residue",
        "severity": "blocking",
        "command": "undo snmp-agent trap enable feature-name IFNET",
        "evidence": "test/2026-10-14-trap-readonly/NOTES.md §事故一 / 处置结果："
                    "V200R024C00SPC500 上正向命令被接受；`undo` 后原行消失但多出 "
                    "`undo …` 这一行，再发一次 `undo` 回显为空、无任何效果，"
                    "VRP 全局视图没有「删除某行配置」的操作。"
                    "2026-11-07 受控单变量实测复核同样成立（"
                    "test/2026-11-07-trap-write-67/，V200R021C01SPC200 / id=2819）："
                    "W1→U1 后 running config 哈希停在 `1bb335d5…`（多出的正是那行 undo），"
                    "`undo` 重发回显为空、哈希不变；正向下发原值 `snmp-agent trap disable "
                    "feature-name IFNET`（U2）也未能恢复基线；精确配对形态 W3 被"
                    "设备以 `Too many parameters` 拒绝。",
        "conclusion": "running config 无法零残留，两个固件代际（R024 事故 + R021C01 受控）"
                      "均已否证；恢复路径只剩「不 save 重启」（该台经授权重启后 319 秒"
                      "哈希精确回基线 `49a5f47c…`，启动配置全程无 trap 行，见 "
                      "reboot-67.json）。⇒ 要求零残留时该命令族不可用；撤销形态也"
                      "不许默认「正向下发原值」跨固件可用，必须逐固件实测。",
    },
    {
        "id": "help_probe_can_execute",
        "severity": "blocking",
        "command": "snmp-agent trap enable feature-name ifnet ?",
        "evidence": "同一留档 §事故一：VRP 的 `?` 只在还有必填参数没给时才打印帮助；"
                    "该命令的 `trap-name` 可选、帮助里给了 `<cr>`，于是 `?` 被当作"
                    "回车**把命令真实下发**了。",
        "conclusion": "能力自查**严禁用 `?` 探可 `<cr>` 执行的命令**；"
                      "命令形态只能从已留档的实测回显或产品模板取。",
    },
    {
        "id": "global_trap_enable_is_interactive",
        "severity": "caution",
        "command": "snmp-agent trap enable",
        "evidence": "test/2026-11-07-trap-single-var/NOTES.md §3.1：V200R010 上"
                    "弹 `Warning: All switches ... Continue? [Y/N]:`；"
                    "产品 `NetmikoChannel.send_config_line()` 答不了 Y，命令被静默取消"
                    "而 running config 哈希不变（假成功）。",
        "conclusion": "裸形态全局打开所有 trap，绝不能发；带 feature-name 的精确形态"
                      "又受上一条残留风险约束。撤销形态**没有跨固件通用的安全解**："
                      "R021C01 实测正向下发原值 `trap disable` 也未能恢复基线，"
                      "必须逐固件实测（见 undo_feature_switch_leaves_residue）。",
    },
    {
        "id": "undo_target_host_shape_differs",
        "severity": "caution",
        "command": "undo snmp-agent target-host trap address udp-domain <NAC_IP> "
                   "params securityname <USER>",
        "evidence": "V7 §21.6.5 三写法对照表 / B4 留档：撤销只到 "
                    "`securityname <USER>`，不带 `v3 privacy`。",
        "conclusion": "照抄正向命令去 undo 会失败；下发与撤销都走产品模板 "
                      "`TRAP_TARGET.commands()` / `.undo_commands()`，不手抄。",
    },
)


#: 历史实跑证据（不是本轮只读普查）。每条都要能指回留档。
HISTORICAL: dict[str, dict] = {
    "V200R010C00SPC600": {
        "verified_writes": [
            "target_host", "undo_target_host", "notify_view",
            "undo_notify_view", "global_trap_enable_interactive",
        ],
        "global_trap_switch": {
            "interactive_confirm": True,
            "evidence": "test/2026-11-07-trap-single-var/NOTES.md §3.1："
                        "`snmp-agent trap enable/disable` 弹 "
                        "`Warning: All switches ... Continue? [Y/N]:`，"
                        "产品 `NetmikoChannel.send_config_line()` 答不了 Y，命令会被静默取消。",
        },
        "notes": [
            "`.26`（id=111）单变量实测：group 行逐字追加 ` notify-view HWview` 后 "
            "VTY 登录/登出通知才到达接收端（C/A/B/D = 0/0/+2/0）；"
            "撤销用**正向重下发原 group 行**，不用 undo。",
            "全局开关撤销同样用正向下发 `snmp-agent trap disable`；"
            "这台上交互式 `[Y/N]` 必须在同一个 system-view 会话里答 Y。",
            "仅有 `IFNET/linkUp/linkDown`（Default=off / Current=off），"
            "**没有** `FMRuMngRuPortLink*`；补 notify-view 也发不出链路 trap。",
        ],
    },
    "V200R024C00SPC500": {
        "verified_writes": ["target_host", "undo_target_host"],
        "global_trap_switch": {
            "interactive_confirm": None,
            "evidence": "B4 留档未记录 `snmp-agent trap enable` 是否弹交互确认；"
                        "11-06 人工补过该行，本轮只读普查不进 system-view，未实测。",
        },
        "notes": [
            "B4（`test/2026-11-07-trap-b4/NOTES.md`）实测 trap-target 的 "
            "dry-run → apply（诱饵地址）→ undo 全链，running config 哈希回基线。",
            "**`undo snmp-agent trap enable feature-name IFNET` 会留一条不可再撤的 "
            "残留行**（V7 §21.6.3）：这台已带该残留，后续写入类实验应换干净设备。",
            "`undo_target_host` 的形态与正向**不同**：撤销只到 `securityname <USER>`，"
            "不带 `v3 privacy`（V7 §21.6.5 三写法对照表）。",
            "唯一在 `TRAP_TESTED_FIRMWARES` 白名单里的固件（1/77）。",
        ],
    },
}


def family_of(firmware: str) -> str:
    if firmware.startswith("V600"):
        return "YunShan (VRP8 风格)"
    if firmware.startswith("V100"):
        return "VRP5 legacy (S2700)"
    return "VRP5"


def load_probe_items() -> dict[str, dict]:
    """首轮 + 补测合并：补测成功覆盖首轮不可达；补测仍失败的保留失败记录。"""
    items = {it["firmware"]: it
             for it in json.loads(FIRST.read_text(encoding="utf-8"))["items"]}
    for path in (RETRY, SLOW):
        if not path.exists():
            continue
        for it in json.loads(path.read_text(encoding="utf-8"))["items"]:
            firmware = it["firmware"]
            previous = items.get(firmware)
            if (it["status"] in ("ok", "partial")
                    or previous is None
                    or previous["status"] not in ("ok", "partial")):
                items[firmware] = it
    return items


def connection_of(item: dict) -> dict:
    """建链耗时的机器可读结论。**没测过就如实留 `None`，不填产品默认值。**

    产品 `enforce_service.connect()` 默认 `conn_timeout=15`；实测慢固件 14.7~17.7s，
    正好压在边缘。后期做能力自查 / 命令下发时，调用方应取
    `min_conn_timeout_for(firmware)` 显式覆盖，别依赖产品默认值。
    """
    seconds = item.get("login_seconds")
    if seconds is None:
        return {"observed_login_seconds": None, "min_conn_timeout_sec": None,
                "source": "not_measured",
                "note": "该固件的普查留档未记录建链耗时；15s 默认值未在其上验证，"
                        "调用方须显式决定 conn_timeout，不许默认回落。"}
    return {"observed_login_seconds": seconds,
            "min_conn_timeout_sec": max(30, math.ceil(seconds) + 10),
            "source": "probe-slow.json",
            "note": "实测建链慢于产品默认 conn_timeout=15；10/12s 会假失联，"
                    "能力自查与命令下发须显式给该秒数。"}


def version_shape(capabilities: dict) -> str:
    lines = capabilities.get("version_lines") or []
    for line in lines:
        if "software, Version" in line or "Version 1." in line:
            return line
    return lines[0] if lines else ""


def build_link_traps(capabilities: dict) -> dict:
    features = capabilities.get("trap_features") or {}
    section = features.get("ifnet_section") or {}
    rows = [t for t in section.get("traps", [])
            if t["name"].lower() in ("linkup", "linkdown")]
    names = [t["name"] for t in rows]
    return {
        "feature": section.get("feature") or "IFNET",
        "names": names,
        "states": {t["name"]: {"default": t["default"], "current": t["current"]}
                   for t in rows},
        "name_case": ("lowercase" if names and all(n.islower() for n in names)
                      else "CamelCase" if names else "unknown"),
        "source": "live_probe" if rows else "not_probed",
    }


def build_product_features(capabilities: dict) -> dict:
    found = (capabilities.get("trap_features") or {}).get("product_link_features") or {}
    hits = {name: value for name, value in found.items() if value}
    return {
        "present": bool(hits),
        "names": sorted(hits),
        "feature": sorted({v["feature"] for v in hits.values()}),
        "states": hits,
        "source": "live_probe" if found else "not_probed",
    }


def notes_for(firmware: str, level: str, item: dict, matrix_row: dict,
              capabilities: dict, dialect: dict, link: dict) -> list[str]:
    notes: list[str] = []
    if level == BACKUP_ONLY:
        notes.append(
            "本固件真机 SSH 不可达（首轮 + 换机补测全部 NetmikoTimeoutException），"
            f"只有截至 {sorted(matrix_row['backup_dates'])[-1]} 的配置备份推断；"
            "**命令草案是按同代 VRP5 推断，未经该固件真机验证，禁止直接下发**。")
        notes.append("通用只读命令清单见 probe.py READ_COMMANDS，但不可假定在本固件被接受")
    else:
        notes.append("本轮真机只读普查：只发 `display`，未进 system-view；"
                     "所有写命令草案 executable=False、verification_pending=True。")

    if link["name_case"] == "lowercase":
        notes.append("YunShan 的链路 trap 名是**全小写** `linkup`/`linkdown`；"
                     "`config_pack.trap_feature_state()` 按 `parts[0] == feature` "
                     "精确匹配，`linkUp`/`linkDown` 会失配 ⇒ 能力自查必须按字典的名字查。")
    product_link = ((capabilities.get("trap_features") or {})
                    .get("product_link_features") or {})
    if any(product_link.values()):
        notes.append("`FMRuMngRuPortLinkUp/Down`（feature `RUMNG`）在本固件存在；"
                     "这是 `config_pack.LINK_FEATURES` 对得上的代际。")
    elif level == LIVE_PROBE:
        notes.append("**没有** `FMRuMngRuPortLinkUp/Down`；链路通知只在 `IFNET` 段的 "
                     "`linkUp`/`linkDown` 里，且 Default=off。"
                     "`config_pack.LINK_FEATURES` 硬编码会让这台永远判 "
                     "`missing_feature_trap_switch`。")

    if dialect.get("security_names") and dialect["security_names"] != ["u1"]:
        notes.append(f"securityname 是 `{dialect['security_names']}`，不是 `u1`；"
                     "下发/解析 usm-user 时不能写死。")
    if dialect.get("usm_single_line_params"):
        notes.append("老 VRP 的 `usm-user v3 <user> <group> authentication-mode …` "
                     "**省略 `group` 关键字**、认证/加密参数在同一行；"
                     "`config_pack.usm_user_group()` 已支持，但读回命令不能重写整行。")
    if "iso" in (dialect.get("mib_view_roots") or []):
        notes.append("`mib-view included HWview iso`：`iso` 是 MIB 树根（=1），"
                     "覆盖 linkUp/linkDown；`config_pack._VIEW_ALIASES` 曾漏它导致误判。")
    if not (dialect.get("mib_view_roots") or []):
        notes.append("group 行没有 `read-view`、配置里也没有 `mib-view` ⇒ "
                     "`trap_readiness` 判 `needs_view_setup`，补一行 notify-view 无处可指。")
    if dialect.get("cipher_dialect") == "%+%##":
        notes.append("cipher 是 YunShan 的 `%+%##…` 格式，与 VRP5 的 `%^%#` 不同；"
                     "任何按 `%^%#` 切密钥的解析都不可用。")
    if dialect.get("has_proxy_source_status"):
        notes.append("多两行 `snmp-agent proxy protocol source-status …`，"
                     "做配置行白名单/哈希比对时要算进去。")
    if matrix_row.get("dialect_varies_within_firmware"):
        varying = ", ".join(sorted(matrix_row["dialect_varies_within_firmware"]))
        notes.append(f"**同固件内部语法不一致**（{varying}）："
                     "字典只给代际默认值，下发前必须逐台读 running config。")
    notes.extend(HISTORICAL.get(firmware, {}).get("notes", []))
    notes.append("撤销全局 `trap enable` 一律用**正向下发原值**（`snmp-agent trap disable`），"
                 "不要用 `undo`——`.27` 已留下不可再撤的残留行。")
    notes.append("`undo_target_host` 与正向命令参数不同（只到 `securityname <USER>`）；"
                 "照抄正向命令去 undo 会失败。")
    return notes


def main() -> int:
    matrix = json.loads(MATRIX.read_text(encoding="utf-8"))
    probes = load_probe_items()
    profiles = {}

    for firmware, row in sorted(matrix["profiles"].items()):
        item = probes.get(firmware) or {}
        level = LIVE_PROBE if item.get("status") in ("ok", "partial") else BACKUP_ONLY
        capabilities = item.get("capabilities") or {}
        dialect = (capabilities.get("config_dialect")
                   or row["config_dialect"] or {})
        link = (build_link_traps(capabilities) if level == LIVE_PROBE else {
            "feature": "IFNET", "names": [], "states": {},
            "name_case": "unknown", "source": "not_probed",
        })
        product = (build_product_features(capabilities) if level == LIVE_PROBE else {
            "present": None, "names": [], "feature": [], "states": {},
            "source": "not_probed",
        })
        historical = HISTORICAL.get(firmware, {})
        # **现场管理 IP 不进产品数据文件**（AGENTS「敏感信息一律用占位符」）：
        # 定位只用 `switch_id`，需要地址时查 `switches` 台账，不在包里再存一份。
        sample = ({"switch_id": item.get("switch_id"),
                   "model": item.get("model"), "probed": True}
                  if level == LIVE_PROBE else
                  {"switch_id": row["sample"]["switch_id"],
                   "model": row["sample"]["model"], "probed": False})
        readings = item.get("readings") or {}
        read_commands = [r["command"] for r in readings.values()
                         if not r.get("error") and not r.get("suspect_error")] \
            if level == LIVE_PROBE else []
        profiles[firmware] = {
            "family": family_of(firmware),
            "device_count": row["device_count"],
            "evidence_level": level,
            "sample": sample,
            "version_shape": version_shape(capabilities) if level == LIVE_PROBE else "",
            "connection": connection_of(item),
            "read_commands": read_commands,
            "config_dialect": {**dialect, "source": (
                "live_probe" if capabilities.get("config_dialect") else "backup")},
            "link_traps": link,
            "product_link_features": product,
            "global_trap_switch": {
                "configured": dialect.get("global_trap_switch"),
                "interactive_confirm": historical.get("global_trap_switch", {}).get(
                    "interactive_confirm"),
                "evidence": historical.get("global_trap_switch", {}).get("evidence"),
            },
            "command_drafts": {
                **COMMON_DRAFTS,
                **({"undo_target_host": UNDO_TARGET_HOST_BY_FIRMWARE[firmware]}
                   if firmware in UNDO_TARGET_HOST_BY_FIRMWARE else {}),
            },
            "write_hazards": [dict(h) for h in WRITE_HAZARDS],
            "verified_writes": historical.get("verified_writes", []),
            "dialect_varies_within_firmware": row["dialect_varies_within_firmware"],
            "notes": notes_for(firmware, level, item, row, capabilities, dialect, link),
        }

    payload = {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "generated_by": "test/2026-11-07-firmware-probe/build_profiles.py",
        "sources": ["probe-13.json", "probe-retry.json", "probe-slow.json",
                    "backup-matrix.json"],
        "connection_policy": "产品 enforce_service.connect() 默认 conn_timeout=15；"
                             "V200R019C10SPC500 / V200R020C10SPC500 实测建链 14.7~17.7s，"
                             "须显式给 ≥30s（见各 profile.connection）。"
                             "前两轮的 unreachable 是超时误判，不是网络不可达。",
        "time_caveat": "备份证据停在 2026-10-19/10-28；真机普查为 2026-11-07 只读快照，"
                       "结论均带「截至该次读数」，不是「此刻」。",
        "write_command_policy": "所有 command_drafts 均为草案，"
                                "executable=False / verification_pending=True；"
                                "指令包注册表为 trap-target 与 snmp-link-trap 两个包；"
                                "草案恒不可执行与注册状态无关。"
                                "但 undo_target_host 的形态是产品撤销骨架的单一真相源："
                                "config_pack.undo_commands() 按固件分派 short/long，"
                                "all_profiles() 加载时严格枚举校验（§30.28）。"
                                "write_hazards 中的 blocking 项是历史事故实证的"
                                "不可逆风险，任何下发设计必须先绕开它们。",
        "profiles": profiles,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"生成 {OUT.relative_to(ROOT)}：{len(profiles)} 种固件 / "
          f"{sum(p['device_count'] for p in profiles.values())} 台")
    for level in (LIVE_PROBE, BACKUP_ONLY):
        names = [fw for fw, p in profiles.items() if p["evidence_level"] == level]
        print(f"  {level:12} {len(names):2d} 种：{', '.join(names) or '-'}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
