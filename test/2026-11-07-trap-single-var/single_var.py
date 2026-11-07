#!/usr/bin/env python
"""`.26`（id=111）上的 **notify-view 单变量分离**：只让 group 那一行变化。

## 要回答的问题

V7 §15.10.1.4 记的「未分离」：11-06 让 `.27` 真正发出 trap 的那次操作，是
**`notify-view` 与全局 `snmp-agent trap enable` 同时加**，两行属于同一个动作，
所以不能判定哪一个是真阻塞。这直接卡住第二个指令包（`snmp-group-notify-view`）
——「只补 group 一行就够」从未验证过。

`.27` 上做不了：它带着一条不可再撤的 `undo snmp-agent trap enable feature-name IFNET`
残留行（V7 §21.6.3 / §十五），每做一次写入实验就多留一行。
`.26` 是 V7 §15.9.1 里做过 `shutdown` + `undo` 复测的第二固件，且
`display current-configuration` 里 `snmp-agent trap disable` 是**显式配置行**、
没有 target-host、没有 notify-view ⇒ 干净起点。

## 为什么这台能「不碰端口」就分离

**固定为「满足」的变量**（写之前先配好，写完之后逐条撤销）：

1. `snmp-agent target-host …` —— 用产品模板 `TRAP_TARGET.commands()` 生成；
2. `snmp-agent trap enable` —— 把全局开关固定为开。撤销是**正向下发原值
   `snmp-agent trap disable`**，不是 `undo`，所以不会留下 `.27` 那种不可撤销的 `undo` 行。

**唯一变化的变量**：group 行末尾追加 ` notify-view HWview`（逐字追加，不重写
原有 `privacy` / `read-view`）。撤销同样是正向重下发原 group 行。

**出站探针**：SSH 登录/登出产生的通知（`.27` 上实测每次登录 2 条，
B4 NOTES §4）。A/B 两阶段做**完全相同**的一个动作（开一个新 SSH 连接、
发一条只读命令、关闭），所以两阶段的唯一差异就是 `notify-view`。
**不下发 `shutdown`、不插拔网线、不选测试口、零业务中断。**

**判据走接收端全局计数 `packets_seen`，不是 `recent`**（这是第一次实跑踩出来的）：
`recent_push` 只在 `TrapListener._remember()` 里，而它**仅 `accepted` 才调**；
`ignored_type` 被 `trap_events.should_persist()` 明确排除，只进全局计数。
VTY 登录/登出通知恰恰是 `ignored_type` ⇒ 按 `recent` 里的源 IP 数包**永远数不到**，
会把「设备发了」读成「设备没发」。计数快照每 10 秒发布一次，所以每个阶段
两端各等 12 秒再取游标。

五个阶段（A/B/D 的触发动作完全相同，唯一变量是 notify-view）：

| 阶段 | notify-view | 动作 | 作用 |
|---|---|---|---|
| C | 无 | 空等 | 背景噪声基线 |
| A | 无 | 一次 SSH 登录/登出 | 无变量时的出站 |
| B | **有** | 一次 SSH 登录/登出 | 唯一变量加上后 |
| D | 无（已回退） | 一次 SSH 登录/登出 | 因果回退验证 |

写/撤配置本身会触发 `hwCfgChgNotify`，所以在每次写之后都先等过一个发布周期，
把这类包排除在阶段游标之外。判读：`A>C` ⇒ notify-view 非必需；
`B>max(C,D)` 且 `A≤C`、`D≤C` ⇒ 必需；其余一律 `inconclusive`，不硬凑结论。

## 硬护栏

- **默认 dry-run**：只连设备读现状、打印计划，一条写命令都不发。
  `--confirm YES` 才执行，与 `netpulse.engine_id` 同一口径。
- **动设备前先比 sysname**，再核 engineID 与库一致（与 apply 路径同纪律）。
- **前置校验**：running config 必须没有 target-host / notify-view / `trap enable`，
  recent 里该源 IP 必须是 0 条。任何一条不满足立即拒绝，不写。
- **`finally` 强制逆序撤销**，只撤销确实写成功的那些；撤销失败会把命令与回显
  打印出来供人工补，不静默。
- **不 `save`**：全程只改 running config。
- **哈希回归**：`display current-configuration` 全文 sha256 必须回到开工前的值。
  比「看那几行在不在」硬——前两条看不出别处被顺手动过。
- **判据是只读的**：本脚本不写库、不入票据、不进 `config_push`，
  241.26 的固件不在 `TRAP_TESTED_FIRMWARES` 白名单里，走产品端点也进不了业务分支。

## 用法

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-trap-single-var/single_var.py            # 只读预演
.venv/bin/python ../test/2026-11-07-trap-single-var/single_var.py --confirm YES
```

结果留档 `test/2026-11-07-trap-single-var/result-<UTC>.json`。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse import config_pack as cp  # noqa: E402
from netpulse import trap_stats  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.host_lock import redis_client  # noqa: E402
from netpulse.main import load_keys, load_master  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.running_config import checksum_of  # noqa: E402
from netpulse.trap_readiness import read_view_of  # noqa: E402

SWITCH_ID = 111
EXPECT_IP = "192.127.241.26"
EXPECT_SYSNAME = "241.26|4#3F_ICN"
TARGET_ADDRESS = "192.127.32.11"  # 宿主机 UDP/162 → 虚机:4162（V7 §21.6.9）
SECURITY_NAME = "u1"
#: `trap_stats.publish_counts()` 在 `run()` 里每 10 秒写一次 Redis 计数快照，
#: 所以「阶段开始/结束」两边都要等过一次发布，否则读到的是上一阶段的数字。
PUBLISH_WAIT_SEC = 12

#: 写命令回显里出现这些就当失败，立刻进撤销，不继续往下写。
ERROR_MARKERS = ("Error:", "Wrong parameter", "Unrecognized command", "Too many parameters")


def log(*parts) -> None:
    print(*parts, flush=True)


def send(channel, command: str) -> str:
    """下发一条全局配置命令，按 `NetmikoChannel` 同样的进/退视图纪律。

    **比产品通道多一个分支**：老 VRP（V200R010）的 `snmp-agent trap enable/disable`
    会弹 `Warning: All switches ... Continue? [Y/N]:`，必须在**同一个 system-view
    会话里**答 `Y` 才生效。`NetmikoChannel.send_config_line()` 把整段封死（发完命令
    立刻两次 `return` 退出视图），答不了 ⇒ 第一次实跑时这条命令被静默取消，
    配置没变、哈希回归 True，于是 A/B 两个对照阶段都是 0 包、`inconclusive`。
    这里自己实现一遍只为能答那个 `Y`，其余纪律（不用 `send_command`、不用
    `dev.enable()`、校验 `Enter system view`）与产品通道逐字一致。
    """
    out = channel._timing("system-view", read_timeout=4)
    if "Enter system view" not in out:
        channel._timing("return", read_timeout=3)
        raise RuntimeError(f"进系统视图失败：{out.strip()[:200]}")
    try:
        text = str(channel._timing(command, read_timeout=8) or "")
        confirmed = "[Y/N]" in text
        if confirmed:
            text += "\n" + str(channel._timing("Y", read_timeout=8) or "")
    finally:
        channel._timing("return", read_timeout=3)
        channel._timing("return", read_timeout=3)
    text = text.strip()
    log(f"  $ {command}")
    log(f"    {text[:260] or '<无回显>'}")
    if confirmed:
        log("    （设备要求 [Y/N] 确认，已答 Y）")
    for marker in ERROR_MARKERS:
        if marker in text:
            raise RuntimeError(f"命令被设备拒绝（{marker}）：{command}\n回显：{text[:400]}")
    return text


def read_running(channel) -> str:
    return channel.conn.send_command("display current-configuration", read_timeout=60)


def snmp_lines(text: str) -> list[str]:
    """SNMP 行。**cipher 密文一律打码**——结果 JSON 会落盘进仓库，不留凭据。"""
    out = []
    for ln in text.splitlines():
        if "snmp-agent" not in ln.lower():
            continue
        ln = ln.strip()
        if "cipher" in ln:
            ln = re.sub(r"(cipher\s+)\S+", r"\1<REDACTED>", ln)
        out.append(ln)
    return out


def state(channel) -> dict:
    """关键点的**设备侧**状态读回，全是 `display`，一条写命令都不发。

    「全局开关到底开没开」不能靠「我发过命令」推：老 VRP 的 `trap enable` 是
    交互式，答 Y 失败时命令被静默取消、running config 一个字节都不变。
    读回 `snmp-agent trap disable` 这一行是否消失，才是硬证据。

    **只读两条快命令**：`display snmp-agent trap all` 在这台有 853 行、单次可拖到
    60 秒，一个实验读四回就会撞上外层超时被 SIGTERM（撤销虽在 finally 里，
    但把写入实验拖到被杀是没必要的风险）。feature `Current` 的代际差异只读取证
    里已经确认，不在这里重复取。
    """
    cfg = channel.conn.send_command(
        "display current-configuration | include snmp-agent", read_timeout=30)
    th = channel.conn.send_command("display snmp-agent target-host", read_timeout=20)
    lines = snmp_lines(cfg)
    return {
        "trap_switch_lines": [ln for ln in lines
                              if re.search(r"snmp-agent\s+trap\s+(enable|disable)", ln)],
        "group_line": cp.group_line(cfg, "nms01"),
        "target_host_present": TARGET_ADDRESS in th,
        "target_host_text": th.strip()[:400],
        "snmp_line_count": len(lines),
    }


def redis_counts(client) -> dict:
    """接收端全局计数，用来确认 listener 在实验窗口内确实在收包。"""
    names = ("packets_seen", "decoded_ok", "ignored_type", "rejected")
    out = {}
    for name in names:
        try:
            raw = client.get(f"{trap_stats.COUNT_KEY_PREFIX}:{name}")
            out[name] = int(raw) if raw is not None else None
        except Exception:  # noqa: BLE001
            out[name] = None
    return out


def recent_fingerprints(client, ip: str) -> set[str]:
    raw = client.lrange(trap_stats.RECENT_KEY, 0, trap_stats.RECENT_LIMIT - 1)
    out = set()
    for item in raw or []:
        try:
            entry = json.loads(item)
        except (ValueError, TypeError):
            continue
        if entry.get("source_ip") == ip:
            out.add(json.dumps(entry, sort_keys=True, ensure_ascii=False))
    return out


def packets_seen(client) -> int | None:
    try:
        raw = client.get(f"{trap_stats.COUNT_KEY_PREFIX}:packets_seen")
        return int(raw) if raw is not None else None
    except Exception:  # noqa: BLE001
        return None


def phase(label: str, client, switch, keys, *, probe_ssh: bool) -> dict:
    """一个对照阶段：等快照刷新 → 记游标 → （可选）一次 SSH 登录/登出 → 等刷新 → 算增量。

    **判据是 `packets_seen`，不是 `recent`**：`recent_push` 只在 `_remember()` 里，
    而它仅 `accepted` 才调；`ignored_type` 被 `trap_events.should_persist()` 明确排除，
    只进全局计数。VTY 登录/登出通知恰恰是 `ignored_type` ⇒ 按 `recent` 里源 IP
    数包，永远数不到，会把「设备发了」读成「设备没发」。

    `probe_ssh=False` 是**空白对照**：同样等待、不触发任何动作，用来量背景噪声
    与「写配置触发的 `hwCfgChgNotify`」有没有落到这个窗口里。
    """
    time.sleep(PUBLISH_WAIT_SEC)
    base = packets_seen(client)
    recent_base = recent_fingerprints(client, EXPECT_IP)
    if probe_ssh:
        ch = connect(switch, keys)
        try:
            ch.conn.send_command("display clock", read_timeout=20)
        finally:
            close_channel(ch)
    time.sleep(PUBLISH_WAIT_SEC)
    now = packets_seen(client)
    delta = None if (base is None or now is None) else now - base
    recent_new = len(recent_fingerprints(client, EXPECT_IP) - recent_base)
    log(f"  [{label}] packets_seen {base} → {now}（Δ={delta}）；recent 新增 {recent_new} 条")
    return {"label": label, "probe_ssh": probe_ssh,
            "packets_seen_before": base, "packets_seen_after": now,
            "delta": delta, "recent_new": recent_new}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--confirm", default="", help="必须为 YES 才写设备")
    args = ap.parse_args()
    confirmed = args.confirm == "YES"

    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))
    client = redis_client()
    if client is None:
        log("Redis 客户端不可用，出站判据读不到 ⇒ 拒绝实验")
        return 2
    try:
        client.ping()
    except Exception as exc:  # noqa: BLE001
        log(f"Redis 连不上（{exc}），出站判据读不到 ⇒ 拒绝实验")
        return 2

    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        if switch is None or switch.ip_address != EXPECT_IP:
            log(f"定位到的不是 .26：{getattr(switch, 'ip_address', None)}")
            return 2
        engine_id_db = switch.snmp_engine_id
        firmware = switch.firmware_version

    log("=" * 78)
    log(f"notify-view 单变量分离 · {'实跑' if confirmed else '只读预演'}")
    log(f"设备 id={SWITCH_ID} {EXPECT_IP} / {firmware} / 库内 EID {engine_id_db}")
    log("=" * 78)

    ch = connect(switch, keys)
    try:
        sysname = ch.conn.send_command(
            "display current-configuration | include sysname", read_timeout=30).strip()
        if EXPECT_SYSNAME not in sysname:
            log(f"!! sysname 不符：{sysname!r} ⇒ 不写")
            return 2
        log(f"sysname 核对通过：{sysname}")

        live_eid = ch.conn.send_command("display snmp-agent local-engineid", read_timeout=30)
        live = cp.parse_local_engine_id(live_eid)
        if not live or cp.normalize_engine_id(live) != cp.normalize_engine_id(engine_id_db):
            log(f"!! engineID 与库不符：live={live!r} db={engine_id_db!r} ⇒ 不写")
            return 2
        log(f"engineID 核对通过：{live}")

        before = read_running(ch)
        before_sha = checksum_of(before)
        lines = snmp_lines(before)
        group_line = cp.group_line(before, "nms01")
        log(f"running config sha256 = {before_sha}")
        log(f"SNMP 行数 = {len(lines)}；group 行 = {group_line!r}")

        problems = []
        if "snmp-agent target-host" in before:
            problems.append("已有 target-host（基线不干净）")
        if cp.notify_view_of(group_line or "") is not None:
            problems.append("已有 notify-view（变量不唯一）")
        if re.search(r"^\s*snmp-agent\s+trap\s+enable\s*$", before, re.M):
            problems.append("全局 trap 已开（基线不干净）")
        if not re.search(r"^\s*snmp-agent\s+trap\s+disable\s*$", before, re.M):
            problems.append("没有 `snmp-agent trap disable` 这条原值，撤销无从谈起")
        if group_line is None:
            problems.append("找不到 group nms01 行")
        base_recent = recent_fingerprints(client, EXPECT_IP)
        if base_recent:
            problems.append(f"recent 里已有 {len(base_recent)} 条来自 .26（基线不干净）")
        if problems:
            for p in problems:
                log("  !! " + p)
            log("前置校验不通过 ⇒ 一条写命令都不发")
            return 2
        log("前置校验通过：无 target-host / 无 notify-view / 全局 disable / recent 零包")

        view = read_view_of(group_line) or "HWview"
        covered, entries = cp.view_covers_trap(before, view)
        if not covered:
            log(f"!! 视图 {view} 不覆盖 linkUp/linkDown（{entries}）⇒ 不写")
            return 2
        log(f"视图 {view} 覆盖 trap 子树：{entries[:4]}")

        # 命令全部由设备原文 / 产品模板生成，不手抄。
        target_cmd = cp.TRAP_TARGET.commands(TARGET_ADDRESS, SECURITY_NAME)[0]
        target_undo = cp.TRAP_TARGET.undo_commands(TARGET_ADDRESS, SECURITY_NAME)[0]
        notify_cmd = f"{group_line} notify-view {view}"
        steps = [
            ("target-host", target_cmd, target_undo),
            ("全局 trap 开关", "snmp-agent trap enable", "snmp-agent trap disable"),
        ]
        log("\n计划（顺序 = 写入顺序，撤销按逆序）：")
        for name, cmd, undo in steps:
            log(f"  · {name}\n      + {cmd}\n      - {undo}")
        log(f"  · 【唯一变量】notify-view\n      + {notify_cmd}\n      - {group_line}")
        log("  探针：C 空白 / A / B / D 四个阶段，A/B/D 各一次 SSH 登录/登出（完全相同）；"
            "判据是 packets_seen 增量；不下发 shutdown、不插拔、不 save")

        if not confirmed:
            log("\n只读预演结束。加 --confirm YES 才写设备。")
            return 0

        written: list[tuple[str, str]] = []
        result = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "switch_id": SWITCH_ID, "ip": EXPECT_IP, "firmware": firmware,
            "engine_id": live, "before_sha": before_sha,
            "target_address": TARGET_ADDRESS, "security_name": SECURITY_NAME,
            "view": view, "group_line": group_line,
            "notify_view_command": notify_cmd,
        }
        phases: dict[str, dict] = {}
        try:
            result["state_before"] = state(ch)
            result["counts_before"] = redis_counts(client)
            log(f"\n开工状态：trap 开关行 {result['state_before']['trap_switch_lines']}；"
                f"接收端全局计数 {result['counts_before']}")

            log("\n=== 预置（把其他变量固定为满足） ===")
            for name, cmd, undo in steps:
                send(ch, cmd)
                written.append((name, undo))
            time.sleep(PUBLISH_WAIT_SEC)  # 让预置触发的 hwCfgChgNotify 过去
            preset = state(ch)
            result["state_after_preset"] = preset
            log(f"预置后读回：trap 开关行 {preset['trap_switch_lines']}，"
                f"target-host 在={preset['target_host_present']}，"
                f"group 行 {preset['group_line']!r}")
            if any("trap disable" in ln for ln in preset["trap_switch_lines"]):
                log("  !! 仍是 disable ⇒ 开关没打开，下面的 0 包不能解释为 notify-view 的作用")

            log("\n=== C 空白对照（同样等待，不触发任何动作） ===")
            phases["C"] = phase("C", client, switch, keys, probe_ssh=False)

            log("\n=== A：无 notify-view + 一次 SSH 登录/登出 ===")
            phases["A"] = phase("A", client, switch, keys, probe_ssh=True)

            log("\n=== 加唯一变量 notify-view ===")
            send(ch, notify_cmd)
            written.append(("notify-view", group_line))
            time.sleep(PUBLISH_WAIT_SEC)  # 这次配置变更的通知也让它过去
            varied = state(ch)
            result["state_after_var"] = varied
            log(f"加变量后读回：group 行 {varied['group_line']!r}")

            log("\n=== B：有 notify-view + 一次 SSH 登录/登出 ===")
            phases["B"] = phase("B", client, switch, keys, probe_ssh=True)

            log("\n=== 撤掉唯一变量（其余预置保持不变） ===")
            send(ch, group_line)
            written.remove(("notify-view", group_line))
            time.sleep(PUBLISH_WAIT_SEC)
            result["state_after_revert"] = state(ch)
            log(f"撤回后读回：group 行 {result['state_after_revert']['group_line']!r}")

            log("\n=== D：再次无 notify-view + 一次 SSH 登录/登出 ===")
            phases["D"] = phase("D", client, switch, keys, probe_ssh=True)
            result["counts_final"] = redis_counts(client)
        except Exception as exc:  # noqa: BLE001
            log(f"\n!! 实验中断：{type(exc).__name__}: {exc}")
            result["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            log("\n=== 强制逆序撤销 ===")
            for name, undo in reversed(written):
                try:
                    send(ch, undo)
                except Exception as first_exc:  # noqa: BLE001
                    # 五个对照阶段跨约 3 分钟，主 SSH 可能被设备按 VTY idle 踢掉。
                    # 撤销失败会留残留，所以这里必须重连再试一次。
                    log(f"  ! 撤销「{name}」第一次失败（{first_exc}），重连后重试")
                    try:
                        close_channel(ch)
                        ch = connect(switch, keys)
                        send(ch, undo)
                    except Exception as exc:  # noqa: BLE001
                        log(f"  !! 撤销 {name} 失败：{exc}；命令：{undo}")
                        result.setdefault("undo_failures", []).append(
                            {"name": name, "command": undo, "error": str(exc)})
            time.sleep(2)
            after = read_running(ch)
            after_sha = checksum_of(after)
            after_lines = snmp_lines(after)
            restored = (
                after_sha == before_sha
                and not any("target-host" in ln for ln in after_lines)
                and cp.notify_view_of(cp.group_line(after, "nms01") or "") is None
                and any(ln.strip() == "snmp-agent trap disable" for ln in after_lines)
            )
            result.update({
                "phases": phases,
                "after_sha": after_sha, "restored": restored,
                "snmp_lines_after": after_lines,
                "state_final": state(ch),
            })
            log(f"撤销后读回：trap 开关行 {result['state_final']['trap_switch_lines']}，"
                f"group 行 {result['state_final']['group_line']!r}")
            log(f"\n哈希：before={before_sha}  after={after_sha}  回归={restored}")
            if not restored:
                log("  !! 未回归基线，必须人工核对 running config（见结果 JSON）")

        deltas = {k: v.get("delta") for k, v in phases.items()}
        c, a, b, d = (deltas.get(k) for k in ("C", "A", "B", "D"))
        result["phase_deltas"] = deltas
        if any(v is None for v in (c, a, b, d)):
            verdict, note = "inconclusive", "计数快照读不到或阶段没跑完，不作结论"
        elif a > c:
            verdict = "notify_view_not_required"
            note = "A（无 notify-view）已超过空白对照 ⇒ 11-06 的旁证不成立，须重查真阻塞"
        elif b > max(c, d) and a <= c and d <= c:
            verdict = "notify_view_required"
            note = ("空白 C 与回退 D 都无增量、只有补上 notify-view 的 B 有包 ⇒ "
                    "出站这一关它是硬阻塞，单变量分离成立")
        else:
            verdict = "inconclusive"
            note = "各阶段增量没有分离出唯一变量，出站探针本身可能没产生包；不作结论"
        result["verdict"] = verdict
        result["note"] = note
        log(f"\n各阶段 packets_seen 增量：{deltas}")
        log(f"判读：{verdict} —— {note}")
        log("结论只覆盖本台 V200R010 / 出站这一关；链路 feature 开关另见 V7 §15.10.1.4")

        out = HERE / f"result-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"留档：{out}")
    finally:
        close_channel(ch)
        engine.dispose()
    return 0 if result.get("restored") else 3


if __name__ == "__main__":
    raise SystemExit(main())
