"""按固件代际的**只读设备能力自查**：把三关摆在一张报告里，且恒不下发。

## 为什么要有这一层

现有三个模块各自只回答一关，谁都不认固件：

| 模块 | 输入 | 回答的问题 | 不回答什么 |
|---|---|---|---|
| `trap_readiness.inspect_config()` | running config（多为库里备份） | 视图这一关补一行够不够 | 固件代际、feature 开关 |
| `firmware_profiles.self_check()` | `display snmp-agent trap all` | 本固件的链路 trap 叫什么、Current 是否 on | 配置前置、target-host |
| `config_pack.prerequisites()` | 全部实时读数 | **某个已注册指令包**能不能下发 | 未注册包、其它固件 |

第二个指令包还没注册，`prerequisites()` 又写死了 R024 白名单和
`LINK_FEATURES`（`FMRuMngRuPortLinkUp/Down`）。2026-11-07 的 13 种固件只读普查
证明这两个名字在 11 种固件上根本不存在，YunShan 还是全小写。所以后期做
「设备能力自查」和「按代际设计指令包」，需要的是一个**按固件把三关摆在一起**
的只读视图，而不是去放宽下发门禁。

## 三条硬边界

1. **纯函数**：输入是文本，不连设备、不读库、不写文件。`trap_all_text` 为空时
   如实标 `unknown`，**不从同代固件外推**。
2. **恒不下发**：`executable=False` / `verification_pending=True` 是常量，
   没有参数能打开；`write_drafts` 直接取 `profile.drafts()`，同样不可执行。
3. **不给「可以下发」结论**：`verdict` 永远是 `inspection_only`。
   即便 `checks` 全 pass，也只说明**这几关**读到的读数长这样——
   全局开关的交互确认、engineID 实时值、target-host 是否真能收到包，
   都不在这份报告里（`.26` 单变量实验已证 `notify-view` 是硬阻塞）。

```bash
backend/.venv/bin/python -m netpulse.firmware_capability \
    --firmware V200R010C00SPC600 --config-file /tmp/running.cfg \
    --trap-all-file /tmp/trap-all.txt
```
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from netpulse import config_pack as cp
from netpulse import firmware_profiles as fp
from netpulse import trap_readiness as tr

#: 报告永远是这个结论。**不设 ready / ok 之类的值**，避免被上层读成放行。
VERDICT = "inspection_only"

SCOPE = ("read-only capability inspection; NOT an outbound-readiness verdict; "
         "drafts are never executable until per-firmware write verification")


def _check(status: str, detail: str, **extra) -> dict:
    return {"status": status, "detail": detail, **extra}


def _global_switch(config_text: str) -> dict:
    """只从配置行看全局开关；`display snmp-agent trap all` 里没有这一项。

    三种形状必须分开：显式 enable / 显式 disable / 配置里没有该行。
    最后一种**不是 off**——老固件的默认值与交互式 `[Y/N]` 都不体现在
    running config 里，按 `off` 记会凭空造一个结论。
    """
    lines = [line.strip() for line in (config_text or "").splitlines()
             if line.strip().startswith("snmp-agent trap ")]
    enabled = [line for line in lines if line.split()[:3]
               == ["snmp-agent", "trap", "enable"]]
    disabled = [line for line in lines if line.split()[:3]
                == ["snmp-agent", "trap", "disable"]]
    if enabled and not disabled:
        return _check("pass", "配置里有 `snmp-agent trap enable`",
                      observed=enabled)
    if disabled:
        return _check("fail", "配置里有 `snmp-agent trap disable`",
                      observed=disabled)
    return _check("unknown", "配置里没有全局开关行；默认状态与交互式 [Y/N] "
                  "无法从 running config 判定，须实时读回",
                  observed=[])


def capability_report(firmware: str | None, *, config_text: str,
                      trap_all_text: str = "", source: str = "offline") -> dict:
    """一台设备的只读能力报告。**任何情况下都不返回可执行命令。**

    `source` 只是留痕（如 `running_config` / `config_backup`），
    用来提醒调用方：备份里的读数带时效，不是「此刻」。
    """
    profile = fp.profile_for(firmware)
    config = tr.inspect_config(config_text)
    config = {k: (list(v) if isinstance(v, tuple) else v)
              for k, v in config.items()}

    checks: dict[str, dict] = {}
    if profile is None:
        checks["firmware_profile"] = _check(
            "fail", "该固件没有实测命令字典；拒绝按同代固件外推")
        feature_check = fp.self_check(firmware, trap_all_text)
    elif not profile.is_live:
        checks["firmware_profile"] = _check(
            "fail", "该固件只有配置备份证据，没有真机只读普查",
            evidence_level=profile.evidence_level)
        feature_check = profile.self_check(trap_all_text)
    else:
        checks["firmware_profile"] = _check(
            "pass", "命中实测固件字典", evidence_level=profile.evidence_level)
        feature_check = profile.self_check(trap_all_text)

    if not (trap_all_text or "").strip():
        checks["link_feature_switch"] = _check(
            "unknown", "未提供 `display snmp-agent trap all` 回显，不猜开关状态")
    elif not profile or not profile.is_live:
        checks["link_feature_switch"] = _check(
            "unknown", "没有该固件的实测 trap 名，无法判 feature 开关",
            evidence_level=feature_check.get("evidence_level"))
    elif feature_check["link_feature_ready"]:
        checks["link_feature_switch"] = _check(
            "pass", "本固件的链路 feature Current 列全为 on",
            expected_names=feature_check["expected_names"])
    else:
        checks["link_feature_switch"] = _check(
            "fail", "链路 feature 缺失或 Current 不为 on（只判这一关）",
            expected_names=feature_check["expected_names"],
            missing=feature_check["missing"],
            observed=feature_check["observed"])

    if config["verdict"] == tr.NOTIFY_VIEW_PRESENT:
        checks["notify_view"] = _check("pass", "group 行已带 notify-view",
                                       notify_view=config["notify_view"])
    else:
        checks["notify_view"] = _check(
            "fail", "group 行没有 notify-view；`.26` 单变量实验已证这是出站硬阻塞",
            config_verdict=config["verdict"],
            draft=config["draft"])
    checks["global_trap_switch"] = _global_switch(config_text)
    checks["live_engine_id"] = _check(
        "unknown", "engineID 实时值必须现场读回并比对，配置文本不足以判定")

    # 「能不能撤销」不是靠再写一次来验证的：2026-10-14 的事故已经实证不能。
    # 把这条否证放进 checks，能力自查就不会把「feature 开关可以打开」误读成
    # 「可以下发」——打开容易，零残留撤不回来。
    blocking_ids = ([h["id"] for h in profile.write_hazards
                     if h.get("severity") == "blocking"] if profile else [])
    if "undo_feature_switch_leaves_residue" in blocking_ids:
        checks["feature_switch_reversibility"] = _check(
            "fail", "`undo snmp-agent trap enable feature-name IFNET` 会留下不可再撤的 "
            "`undo …` 行，running config 无法零残留；要求零残留时该写命令不可用",
            evidence="test/2026-10-14-trap-readonly/NOTES.md §处置结果")
    else:
        checks["feature_switch_reversibility"] = _check(
            "unknown", "没有可查的撤销风险台账，不假定可逆")

    # 「按硬编码查会读到什么」这一栏是给后期替换 prerequisites() 用的证据，
    # 不是检查项：13 种固件里有 11 种没有这两个名字，查出来必然全是 None。
    hardcoded = {name: cp.trap_feature_state(trap_all_text, name)
                 for name in cp.LINK_FEATURES}
    drafts = profile.drafts() if profile else {
        "commands": {}, "verified_writes": [], "executable": False,
        "verification_pending": True,
        "reason": "firmware_not_profiled",
    }

    return {
        "firmware": firmware,
        "source": source,
        "verdict": VERDICT,
        "scope": SCOPE,
        "profiled": profile is not None,
        "evidence_level": (profile.evidence_level if profile else fp.NOT_TESTED),
        "connection": {
            "min_conn_timeout_sec": fp.min_conn_timeout_for(firmware),
            "detail": (profile.connection.get("note") if profile else
                       "未建档固件，调用方必须显式决定 conn_timeout"),
        },
        "config": config,
        "feature_switches": feature_check,
        "hardcoded_link_features": hardcoded,
        "target_host_entries": cp.target_host_entries(config_text),
        "checks": checks,
        "gaps": sorted(name for name, item in checks.items()
                       if item["status"] != "pass"),
        "read_commands": list(profile.read_commands) if profile else [],
        "write_drafts": drafts,
        "write_hazards": [dict(h) for h in profile.write_hazards] if profile else [],
        "executable": False,
        "verification_pending": True,
    }


def main(argv: list[str] | None = None) -> int:  # pragma: no cover —— 运维入口
    ap = argparse.ArgumentParser(description="按固件的只读能力自查（不下发）")
    ap.add_argument("--firmware", required=True)
    ap.add_argument("--config-file", required=True, help="running config 文本")
    ap.add_argument("--trap-all-file", help="display snmp-agent trap all 回显")
    ap.add_argument("--source", default="offline")
    args = ap.parse_args(argv)

    report = capability_report(
        args.firmware,
        config_text=Path(args.config_file).read_text(encoding="utf-8", errors="replace"),
        trap_all_text=(Path(args.trap_all_file).read_text(
            encoding="utf-8", errors="replace") if args.trap_all_file else ""),
        source=args.source,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n※ {SCOPE}；checks 全 pass 也不等于可以下发。", file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
