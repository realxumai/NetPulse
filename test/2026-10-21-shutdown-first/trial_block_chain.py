r"""真机闭环演练：一条 `port` 级 `shutdown` 策略，从判定到解除走完一遍。

## 这个脚本在做什么

退场计划 `test/2026-10-21-shutdown-first/` 的**第 3、4 步做完之后，护栏还没在真机上跑过一次**。
本脚本在**一个空的 up access 口**上走完产品自己的阻断链：

    建策略（HTTP 接口） → 判定层 → dry_run（看清「将下发什么」） → apply（真发 + 读回）
    → 落 block_records / port_config_snapshots → 解除接口（第一次：给草稿）
    → 照草稿下发 → 解除接口（第二次：配置一致，released=true） → 停用策略

## 为什么事件是「合成的」

产品的阻断由**采集轮结算出来的 `unauthorized` 事件**驱动：某个 MAC 出现在用户口上、
而它不在白名单里。**本轮那个口是空的**（`mac_count=0`——口上有终端就等于真的踢人），
所以采集不会产生任何 `unauthorized` 事件，**没有事件就没有阻断可投**。

因此本脚本**只把「发现了一个未授权 MAC」这一步换成合成事件**，
**判定层、护栏、快照、下发、回显、读回、落库、解除全部是产品代码 + 真实设备**。
**不要把这次演练说成「采集驱动的闭环验过了」**——差的就是发现那一步。

## 纪律

- **只碰一个空口**；跑之前核对 `mac_count=0`。
- **全程不下发 `save`**。
- **任何一步失败就回退**（`undo shutdown`），`finally` 里再兜底查一次。
- 端口名必须能进接口视图：设备接口视图只认全名（`GigabitEthernet0/0/18`），
  短名（`GE0/0/18`）会让 `interface <短名>` 报 `Wrong parameter`。
- 解除接口**不会替人下发恢复命令**（§5.6.2）：它给草稿，人看过再决定。

## 用法

```powershell
# 1) 应用要处于 apply 模式（解除接口在 off 模式一律 409）
$env:ENFORCE_MODE='apply'; .\scripts\netpulse.ps1 restart
# 2) 跑演练
cd backend
.\.venv\Scripts\python.exe ..\test\2026-10-21-shutdown-first\trial_block_chain.py
# 3) 收尾：应用切回 off
.\scripts\netpulse.ps1 restart   # 去掉 $env:ENFORCE_MODE
```
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.collect_store import load_ports  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_plan import plan_round  # noqa: E402
from netpulse.enforce_service import (  # noqa: E402
    close_channel,
    connect,
    load_block_effect,
    load_open_blocks,
)
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import (  # noqa: E402
    BlockPolicy,
    BlockRecord,
    PortConfigSnapshot,
    Switch,
    SwitchPort,
)
from netpulse.policies import enabled_policies  # noqa: E402

DIR = Path(__file__).resolve().parent
BASE_URL = "http://127.0.0.1:8080"
USER = "admin"
PASSWORD = "admin"

#: 演练目标：**319 / Ethernet0/0/1（ifIndex 5）**。
#: 3-5 与本轮的 shutdown 白名单扩充都在这个口上跑过，四段判据全过、哈希回过基线。
SWITCH_ID = 319
IFINDEX = 5
PORT = "Ethernet0/0/1"
#: 合成的未授权 MAC。**这是本脚本唯一的合成物**——它代替「采集发现了一个未授权 MAC」。
SYNTHETIC_MAC = "02:00:00:00:00:01"

steps: list[dict] = []


def log(step: str, ok: bool, detail: str) -> None:
    steps.append({"step": step, "ok": ok, "detail": detail,
                  "at": datetime.now().isoformat(timespec="seconds")})
    print(f"[{'OK  ' if ok else 'FAIL'}] {step}: {detail}", flush=True)


# ---------------------------------------------------------------- HTTP


def api(path: str, *, token: str | None = None, body: dict | None = None,
        method: str = "GET") -> dict:
    """打真实接口。**返回体里的 `code` 非 0 时原样抛出**——不吞。"""
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE_URL + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: "
                           f"{exc.read().decode('utf-8', 'replace')[:300]}") from exc
    if payload.get("code") not in (0, None):
        raise RuntimeError(f"{method} {path} -> {payload}")
    # 登录接口直接回 `{"token": ...}`，其余接口回 `{"code":0,...,"data":...}`。
    return payload["data"] if "data" in payload else payload


def login() -> str:
    return api("/api/v1/session", body={"username": USER, "password": PASSWORD},
               method="POST")["token"]


# ---------------------------------------------------------------- 工具


def sha256_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> int:
    token = login()
    keys = load_keys(load_master().decode("ascii"))
    engine = make_engine(load_password())
    now = datetime.now(timezone.utc)
    out: dict = {"switch_id": SWITCH_ID, "ifindex": IFINDEX, "port": PORT,
                 "steps": [], "ok": False}
    policy_id = None
    record_id = None
    channel = None

    with Session(engine) as session:
        switch = session.get(Switch, SWITCH_ID)
        out["firmware"] = switch.firmware_version

        # ---- 前置 1：库内口径（口必须是空的）
        ports = load_ports(session, [SWITCH_ID])
        port = next(p for p in ports if p.port_ifindex == IFINDEX)
        row = session.scalars(
            select(SwitchPort).where(
                SwitchPort.switch_id == SWITCH_ID,
                SwitchPort.port_ifindex == IFINDEX)
        ).first()
        empty = (port.role == "user" and port.link_type in ("access", None)
                 and row.oper_status == "up" and int(row.mac_count or 0) == 0
                 and row.voice_vlan is None)
        log("前置 库内口径", empty,
            f"role={port.role} link_type={port.link_type} oper={row.oper_status} "
            f"mac_count={row.mac_count} voice_vlan={row.voice_vlan}")
        if not empty:
            return 1

        # ---- 前置 2：固件在 shutdown 实测清单里
        from netpulse.checks import SHUTDOWN_TESTED_FIRMWARES

        in_list = switch.firmware_version in SHUTDOWN_TESTED_FIRMWARES
        log("前置 固件在 shutdown 清单", in_list, str(switch.firmware_version))
        if not in_list:
            return 1

        # ---- 前置 3：设备侧原文（哈希基线 + 端口名能进接口视图）
        channel = connect(switch, keys)
        cfg0 = channel.read_port_config(PORT)
        sha0 = sha256_of(cfg0)
        out["baseline_sha"] = sha0
        log("前置 读设备原文", bool(cfg0.strip()), f"sha256={sha0[:16]}")

        try:
            # ---- 1. 建策略（真实接口）
            created = api("/api/v1/policies", token=token, method="POST", body={
                "name": f"演练-{SWITCH_ID}-{IFINDEX}",
                "scope_type": "port",
                "switch_id": SWITCH_ID,
                "port_ifindex": IFINDEX,
                "action": "shutdown",
            })
            policy_id = created["id"]
            log("1 建策略", created["action"] == "shutdown",
                f"id={policy_id} scope_key={created['scope_key']}")

            # ---- 2. 判定层（真实策略 + 真实端口状态 + 合成事件）
            policies = enabled_policies(session)
            open_blocks = load_open_blocks(session)
            ports_by_key = {(p.switch_id, p.port_ifindex): p for p in ports}
            plan = plan_round(
                [{"event_type": "unauthorized", "mac": SYNTHETIC_MAC,
                  "switch_id": SWITCH_ID, "port_ifindex": IFINDEX,
                  "port_role": "user", "port_name": PORT}],
                ports=ports,
                policies=policies,
                open_blocks=open_blocks,
                block_effect=load_block_effect(open_blocks, ports_by_key),
                firmware_by_switch={SWITCH_ID: switch.firmware_version},
                admission_exempt=set(),
                drift_announced=set(),
            )
            decision = plan.for_mac(SYNTHETIC_MAC)
            enqueued = decision is not None and decision.enqueues
            log("2 判定层入队", enqueued,
                f"kind={decision.kind} requested={decision.requested_action} "
                f"taken={decision.action_taken} reason={decision.reason}")
            if not enqueued:
                return 1

            # ---- 3. dry_run：看清「将下发什么」，不写库不发命令
            from netpulse.collect_worker import _dispatch_enforce

            # ---- 3. dry_run：看清「将下发什么」，不写库不发命令
            from netpulse.collect_worker import _dispatch_enforce

            count_before = len(session.execute(select(BlockRecord.id)).all())
            dry = _dispatch_enforce(
                session, plan, targets=[switch], policies=policies,
                firmware={SWITCH_ID: switch.firmware_version},
                open_blocks=open_blocks, keys=keys, now=now, mode="dry_run")
            item = (dry.get("results") or [{}])[0]
            out["dry_run"] = {k: item.get(k) for k in
                              ("result", "reason", "commands", "detail")}
            log("3 dry_run 将下发什么",
                item.get("result") == "dry_run" and bool(item.get("commands")),
                f"commands={item.get('commands')}")
            count_after = len(session.execute(select(BlockRecord.id)).all())
            log("3b dry_run 未新增 block_records", count_after == count_before,
                f"{count_before} -> {count_after}")

            # ---- 4. apply：真发 + 读回 + 落库
            applied = _dispatch_enforce(
                session, plan, targets=[switch], policies=policies,
                firmware={SWITCH_ID: switch.firmware_version},
                open_blocks=open_blocks, keys=keys, now=now, mode="apply")
            session.commit()
            item = (applied.get("results") or [{}])[0]
            out["apply"] = {k: item.get(k) for k in
                            ("result", "reason", "commands", "detail",
                             "snapshot_id", "block_record_id")}
            log("4 apply 下发成功", item.get("result") == "success",
                f"result={item.get('result')} reason={item.get('reason')} "
                f"detail={item.get('detail')}")
            record_id = item.get("block_record_id")

            # ---- 5. 库内校验
            record = session.get(BlockRecord, record_id) if record_id else None
            snap = session.get(PortConfigSnapshot, item.get("snapshot_id")) \
                if item.get("snapshot_id") else None
            log("5 block_records", record is not None and record.released is False,
                f"id={record_id} result={getattr(record, 'result', None)} "
                f"action_taken={getattr(record, 'action_taken', None)} "
                f"released={getattr(record, 'released', None)}")
            log("5b port_config_snapshots", snap is not None,
                f"id={getattr(snap, 'id', None)} "
                f"link_type={getattr(snap, 'link_type', None)} "
                f"admin_status={getattr(snap, 'admin_status', None)}")
            out["block_record_id"] = record_id
            out["snapshot_id"] = item.get("snapshot_id")

            # ---- 6. 设备侧确认真的关了
            cfg1 = channel.read_port_config(PORT)
            from netpulse.cli_feedback import parse_port_config

            pc1 = parse_port_config(cfg1)
            log("6 设备上已 shutdown", pc1.admin_shutdown,
                f"配置里有 shutdown 行={pc1.admin_shutdown}")
            sha1 = sha256_of(cfg1)
            log("6b 哈希已变", sha1 != sha0, f"{sha1[:16]}（基线 {sha0[:16]}）")

            # ---- 7. 解除接口（第一次）：端口还关着 → 给草稿，不下发
            rel1 = api(f"/api/v1/block-records/{record_id}/release", token=token,
                       method="POST", body={})
            out["release_first"] = rel1
            log("7 解除接口（第一次）", rel1.get("mark_released") is False
                and rel1.get("sendable") is True,
                f"mark_released={rel1.get('mark_released')} "
                f"released={rel1.get('released')} sendable={rel1.get('sendable')} "
                f"reason={rel1.get('reason')} steps={rel1.get('steps')}")

            # ---- 8. 照草稿下发（产品给的是草稿，恢复命令由人决定）
            undo = None
            for step in rel1.get("steps") or []:
                for cmd in step.get("commands") or []:
                    if cmd.strip() == "undo shutdown":
                        undo = cmd
            log("8 草稿里有 undo shutdown", undo is not None, str(undo))
            if undo:
                echo = channel.send_config(PORT, undo)
                log("8b 草稿命令已下发", "Error:" not in str(echo),
                    str(echo).strip().splitlines()[-1][:120] if echo else "")

            # ---- 9. 解除接口（第二次）：配置一致 → released=true
            time.sleep(3)
            rel2 = api(f"/api/v1/block-records/{record_id}/release", token=token,
                       method="POST", body={})
            out["release_second"] = rel2
            log("9 解除接口（第二次）", rel2.get("released") is True,
                f"mark_released={rel2.get('mark_released')} "
                f"released={rel2.get('released')} reason={rel2.get('reason')}")

            # ---- 10. 设备侧复原
            cfg2 = channel.read_port_config(PORT)
            pc2 = parse_port_config(cfg2)
            sha2 = sha256_of(cfg2)
            out["final_sha"] = sha2
            log("10 端口已复原", not pc2.admin_shutdown,
                f"配置里有 shutdown 行={pc2.admin_shutdown}")
            log("10b 哈希回基线", sha2 == sha0,
                f"{sha2[:16]}（基线 {sha0[:16]}）")

        except Exception as exc:  # noqa: BLE001
            log("异常", False, f"{type(exc).__name__}: {exc}")
            out["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            # ★ 兜底：端口绝不能留在 down 状态
            try:
                if channel is not None:
                    from netpulse.cli_feedback import parse_port_config

                    final = channel.read_port_config(PORT)
                    if parse_port_config(final).admin_shutdown:
                        log("兜底", False, "端口仍处于关闭状态，强制 undo shutdown")
                        channel.send_config(PORT, "undo shutdown")
            except Exception as exc:  # noqa: BLE001
                log("兜底失败", False, f"{type(exc).__name__}: {exc}")
            if channel is not None:
                close_channel(channel)

            # 策略停用：留着 enabled 的 shutdown 策略，下一轮就可能再关这个口
            if policy_id:
                try:
                    api(f"/api/v1/policies/{policy_id}/disable", token=token,
                        method="POST", body={})
                    log("11 策略已停用", True, f"id={policy_id}")
                except Exception as exc:  # noqa: BLE001
                    log("11 策略停用失败", False, f"{type(exc).__name__}: {exc}")

        out["steps"] = list(steps)
        out["ok"] = all(item["ok"] for item in steps)

    with (DIR / "trial_results.json").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    bad = [s["step"] for s in steps if not s["ok"]]
    print(f"\n结论：{'全部通过' if not bad else '未过 ' + str(bad)}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
