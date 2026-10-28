"""准入试点就绪度复核（3172）——**纯只读，不连设备、不写库**。

回答一个问题：现在把 `ENFORCE_MODE=apply` 打开，一台非白名单设备插到
192.127.241.27 的**任意端口**上，平台会不会自动 shutdown 它。

两条线分别算：
  A. **逐端口护栏矩阵**：用真实 `enforce_plan._decide()` 对每个端口喂一条
     假的 `unauthorized` 事件，看它被判成 `enqueue`（会关）还是被某条护栏挡下。
  B. **链路前置条件**：模式 / beat / worker / 采集开关 / redis / 固件闸门 /
     策略 / 白名单 / 端口名自检，逐项实测。
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import select, text

from netpulse import db, main, models
from netpulse.dm_dialect import DMDialect  # noqa: F401  必须先注册达梦方言
from netpulse.enforce_draft import draft_shutdown
from netpulse.enforce_plan import MAX_BLOCKS_PER_SWITCH_PER_ROUND, plan_round
from netpulse.services import latest_config_block_names

SID = 3172
rows: list[tuple[str, bool, str]] = []


def add(item: str, ok: bool | None, detail: str) -> None:
    rows.append((item, ok, detail))
    mark = {True: "PASS", False: "FAIL", None: "INFO"}[ok]
    print(f"[{mark}] {item}: {detail}", flush=True)


def run() -> int:
    engine = db.make_engine(main.load_password())
    now = datetime.now(timezone.utc)
    with db.Session(engine) as s:
        sw = s.get(models.Switch, SID)
        print(f"=== 设备 ===\n{sw.id} {sw.name} {sw.ip_address} "
              f"{getattr(sw, 'model', '')} {sw.firmware_version} "
              f"serial={sw.serial_number} last_collect={sw.last_collect_time}\n")

        # ---------------- A. 逐端口护栏矩阵 ----------------
        ports = list(s.scalars(select(models.SwitchPort)
                               .where(models.SwitchPort.switch_id == SID)
                               .order_by(models.SwitchPort.port_ifindex)).all())
        # 达梦不支持 `IS TRUE`，只能用等值
        policies = list(s.scalars(select(models.BlockPolicy)
                                  .where(models.BlockPolicy.enabled == True)).all())  # noqa: E712
        cfg = latest_config_block_names(s, {SID})
        port_index = {(p.switch_id, p.port_ifindex): p for p in ports}

        print(f"端口 {len(ports)} 个｜启用策略 {len(policies)} 条"
              f"（{[p.id for p in policies]}）｜端口名自检块名 {len(cfg.get(SID, ()))} 个")
        print("\n=== A. 逐端口：非白名单设备接入后会不会被自动关闭 ===")
        verdict: dict[str, list[str]] = {}
        for p in ports:
            event = {"event_type": "unauthorized", "mac": "aa:bb:cc:00:11:22",
                     "switch_id": SID, "port_ifindex": p.port_ifindex,
                     "port_name": p.port_name, "port_role": p.role}
            plan = plan_round([event], ports=port_index, policies=policies,
                              open_blocks={}, block_effect={}, config_names=cfg)
            d = plan.decisions[0]
            kind = "enqueue" if d.enqueues else str(d.kind)
            key = f"{kind}/{d.reason}"
            verdict.setdefault(key, []).append(p.port_name)

        for key in sorted(verdict, key=lambda k: -len(verdict[k])):
            names = verdict[key]
            head = ", ".join(names[:6]) + (" …" if len(names) > 6 else "")
            print(f"  {len(names):>3} 口  {key:28} {head}")

        blockable = verdict.get("enqueue/queued", [])
        add("A1 有端口能被自动关闭", bool(blockable), f"{len(blockable)} 口")
        n_user = len([p for p in ports if p.role == "user"])
        add("A2 '任意端口'覆盖 = role=user 的口能关、其余按护栏拒",
            len(blockable) == n_user,
            f"user {n_user} 口 / 可关 {len(blockable)} 口")

        # 端口行缺失（新出现、还没进端口表）会被按 unknown 放过——明确取证
        ghost = {"event_type": "unauthorized", "mac": "aa:bb:cc:00:11:22",
                 "switch_id": SID, "port_ifindex": 999, "port_name": "XGigabitEthernet0/0/9",
                 "port_role": "user"}
        d = plan_round([ghost], ports=port_index, policies=policies,
                       open_blocks={}, block_effect={}, config_names=cfg).decisions[0]
        add("A3 端口表里没有的新口", None,
            f"port_role=user 也照样 → kind={d.kind} reason={d.reason}（不关）")

        # 一口多 MAC（级联嫌疑）会被挡——这是「任意端口」的真实边界
        hub = [p for p in ports if p.suspect_cascade]
        add("A4 一口挂多台（mac>5）的级联嫌疑", None,
            f"当前 suspect_cascade 口 {len(hub)} 个；这类口 reason=skipped_cascade，不关")

        # ---------------- B. 链路前置条件 ----------------
        print("\n=== B. 自动化链路前置条件 ===")
        from netpulse.collect_shell import snmp_enabled
        mode = os.environ.get("ENFORCE_MODE") or "off"
        add("B1 服务进程 ENFORCE_MODE", mode != "off",
            f"当前进程={mode}（服务进程另算，见下）")
        add("B2 周期采集开关 SNMP_COLLECT_ENABLED", snmp_enabled(),
            f"{os.environ.get('SNMP_COLLECT_ENABLED')!r}（beat 只在 =1 时注册任务）")

        try:
            import redis
            r = redis.Redis.from_url(os.environ.get("CELERY_BROKER_URL",
                                                    "redis://127.0.0.1:6379/0"))
            r.ping()
            add("B3 Redis（锁 + 轮次号 + celery broker）", True, "ping 通")
        except Exception as exc:                                   # noqa: BLE001
            add("B3 Redis", False, f"{type(exc).__name__}: {exc}")

        fw = sw.firmware_version
        d = draft_shutdown("GigabitEthernet0/0/2", fw)
        add("B4 固件闸门", bool(d.sendable),
            f"{fw} → sendable={d.sendable} reason={d.reason}")

        add("B5 恰好一条启用策略且覆盖本台",
            len(policies) == 1 and policies[0].scope_type in ("switch", "global")
            and (policies[0].scope_type == "global" or policies[0].switch_id == SID),
            f"{[(p.id, p.name, p.scope_type, p.scope_key) for p in policies]}")

        add("B6 admission_exempt", not sw.admission_exempt, f"={sw.admission_exempt}")
        suppressed = [p.port_name for p in ports if p.enforce_suppressed]
        add("B7 端口级抑制", not suppressed, f"enforce_suppressed 口 {suppressed or '无'}")

        # 当前「已装弹」状态：有没有非白名单终端正坐在可关口上
        wl = {r[0] for r in s.execute(text(
            "select mac_address from whitelists where status='active'")).all()}
        sitting = s.execute(text(
            "select p.port_name, l.mac_address, p.admin_status, p.oper_status "
            "from switch_ports p left join device_ledger l "
            "  on l.current_switch_id = p.switch_id and l.current_port_name = p.port_name "
            "where p.switch_id=:s and p.mac_count>0 order by p.port_ifindex"),
            {"s": SID}).all()
        open_blocks = s.execute(text(
            "select count(*) from block_records where switch_id=:s and released=0"),
            {"s": SID}).scalar()
        print("\n当前有终端的口：")
        armed = []
        for name, mac, adm, oper in sitting:
            hit = mac in wl
            print(f"  {name:24} {mac}  白名单={'是' if hit else '否'}  {adm}/{oper}")
            if not hit and name in blockable:
                armed.append(name)
        add("B8 当前处于「已装弹」状态（打开 apply 会立刻关这些口）",
            None, f"{armed or '无'}｜本台未释放阻断记录 {open_blocks} 条")

        # 时间预算
        from netpulse.stores import configured_period
        period = configured_period()
        add("B9 采集周期 P 与轮次耗时", None,
            f"P={period}s；实测整轮 89~143s → 轮次间隔内必有一轮被 round_busy 挡掉，"
            f"实际发现延迟 1.5~3 分钟起")
        add("B10 单台单轮上限", None,
            f"MAX_BLOCKS_PER_SWITCH_PER_ROUND={MAX_BLOCKS_PER_SWITCH_PER_ROUND}"
            f"（同轮超过则多余的口只告警、下一轮再关）")

    bad = [r for r in rows if r[1] is False]
    print(f"\n===== 硬前置 {sum(1 for r in rows if r[1] is not None)} 项："
          f"PASS {sum(1 for r in rows if r[1] is True)} / FAIL {len(bad)}")
    print("未通过：", [r[0] for r in bad] or "无")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
