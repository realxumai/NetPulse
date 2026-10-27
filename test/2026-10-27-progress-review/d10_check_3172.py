"""D10 合格性机械复核：192.127.241.27（id=3172）。

只读。把 `D10-3172-配置任务清单.md` §1 的 R1–R8 逐条算成 PASS / FAIL，
每条都打印证据，避免「看着像满足」这种判断。

用法：
    cd backend
    .\\.venv\\Scripts\\python.exe ..\\test\\2026-10-27-progress-review\\d10_check_3172.py
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import select, text  # noqa: E402

from netpulse import db, main, models  # noqa: E402
from netpulse.checks import MAX_BLOCKS_PER_SWITCH_PER_ROUND, SHUTDOWN_TESTED_FIRMWARES  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

IP = "192.127.241.27"
FRESH_LIMIT_SEC = 1800  # probe_shutdown 的硬前置：30 分钟
UPLINK_HINT = ("XGigabitEthernet",)  # 该机型这 4 个口通常是 10G 上行


def main_() -> None:
    engine = db.make_engine(main.load_password())
    rows: list[tuple[str, str, str]] = []  # (条目, 判定, 证据)

    def add(item: str, ok: bool | None, evidence: str) -> None:
        mark = {True: "PASS", False: "FAIL", None: "WARN"}[ok]
        rows.append((item, mark, evidence))

    with db.Session(engine) as s:
        sw = s.scalars(select(models.Switch).where(models.Switch.ip_address == IP)).first()
        if sw is None:
            print(f"库里没有 {IP}")
            return
        sid = sw.id
        now = datetime.now(timezone.utc)

        # ---- R1 固件闸门
        fw = sw.firmware_version or ""
        add("R1 固件在实测清单", fw in SHUTDOWN_TESTED_FIRMWARES, f"firmware={fw}")

        # ---- R2 采集新鲜度
        age = None
        if sw.last_collect_time:
            lct = sw.last_collect_time
            if lct.tzinfo is None:
                lct = lct.replace(tzinfo=timezone.utc)
            age = int((now - lct).total_seconds())
        last_run = s.execute(text(
            "select id,status,started_at from task_runs order by id desc fetch first 1 rows only"
        )).first()
        fresh_ok = age is not None and age <= FRESH_LIMIT_SEC
        add("R2 采集在 30 分钟内",
            fresh_ok,
            f"last_collect={sw.last_collect_time} age={age}s "
            f"(限 {FRESH_LIMIT_SEC}s)｜最近一轮 id={last_run[0]} status={last_run[1]}")

        # ---- 端口快照
        ports = s.execute(text("""
            select port_ifindex, port_name, role, oper_status, link_type, mac_count,
                   mac_count_threshold, suspect_cascade, enforce_suppressed,
                   (select count(*) from audit_logs a
                     where a.action='port.role'
                       and a.target_id = '3172:'||cast(port_ifindex as varchar(10))) as aud
            from switch_ports where switch_id = :s order by port_ifindex
        """), {"s": sid}).all()
        total = len(ports)
        audited = sum(1 for p in ports if p[9] > 0)
        user_ports = [p for p in ports if p[2] == "user"]
        xge_user = [p for p in user_ports if any(p[1].startswith(h) for h in UPLINK_HINT)]

        # ---- R3 角色 + 审计（审计覆盖是硬要求；万兆口误标单独看）
        ok3 = audited == total
        ev3 = f"端口 {total} 个，有 port.role 审计 {audited} 个"
        if total != audited:
            ev3 += f"；缺审计：{', '.join(p[1] for p in ports if p[9] == 0)[:120]}"
        add("R3 每个口都有 port.role 审计", ok3, ev3)
        add("R3b 万兆口未误标为 user", True if not xge_user else None,
            ("⚠ 以下万兆口被标成 user：" + ", ".join(f"{p[1]}(mac={p[5]},oper={p[3]})"
                                                    for p in xge_user))
            if xge_user else "无")

        # ---- R4 可阻断口数（有终端、up、role=user）
        live = [p for p in user_ports if p[3] == "up" and p[5] > 0]
        add(f"R4 ≥3 个有终端的 access 口（单轮上限 {MAX_BLOCKS_PER_SWITCH_PER_ROUND}）",
            len(live) >= 3,
            f"实测 {len(live)} 个：" + (", ".join(f"{p[1]}({p[5]} MAC)" for p in live) or "无"))

        # ---- R5 白名单样本 / 非白名单样本
        wl_table = set(s.scalars(select(models.Whitelist.mac_address).where(
            models.Whitelist.status == "active",
            models.Whitelist.valid_to.is_(None) | (models.Whitelist.valid_to > now),
        )).all())
        # 每个口上的终端 MAC 从 device_ledger 取（与判定层同源的那份定位）
        macs_by_port: dict[int, list[str]] = {}
        for mac, ifx in s.execute(text("""
            select mac_address, current_port_ifindex from device_ledger
            where current_switch_id = :s and current_port_ifindex is not null
        """), {"s": sid}).all():
            macs_by_port.setdefault(ifx, []).append(mac)
        wl_ports = [p for p in live if any(m in wl_table for m in macs_by_port.get(p[0], []))]
        bad_ports = [p for p in live if any(m not in wl_table for m in macs_by_port.get(p[0], []))]
        ok5 = len(wl_ports) >= 1 and len(bad_ports) >= 2
        add("R5 ≥1 个白名单样本口 + ≥2 个非白名单样本口", ok5,
            f"白名单放行样本 {len(wl_ports)} 个 / 非白名单拦截样本 {len(bad_ports)} 个")

        # ---- R6 配置基线
        # **「新鲜」不等于「对得上这台设备」**（2026-10-27 换机后发现）：
        # 基线是按 `switch_id` 存的，换一台物理机后旧基线在 24 小时内仍然「新鲜」，
        # 但它描述的是上一台机器的配置。所以加一条：基线必须晚于**最近一次身份探测**
        # （`switch.probe_mac_source`，序列号/固件变了就说明换过机器）。
        snaps = s.execute(text("select count(*) from port_config_snapshots where switch_id=:s"),
                          {"s": sid}).scalar()
        backup_at = s.execute(text("select max(created_at) from config_backups where switch_id=:s"),
                              {"s": sid}).scalar()
        probe_at = s.execute(text("""select max(created_at) from audit_logs
                                      where action='switch.probe_mac_source'
                                        and target_type='switch' and target_id=:t"""),
                             {"t": str(sid)}).scalar()
        b_age = None
        if backup_at:
            b = backup_at if backup_at.tzinfo else backup_at.replace(tzinfo=timezone.utc)
            b_age = int((now - b).total_seconds() / 3600)
        fresh_ok = b_age is not None and b_age < 24
        stale_by_identity = bool(backup_at and probe_at and backup_at < probe_at)
        ok6 = snaps > 0 or (fresh_ok and not stale_by_identity)
        ev6 = (f"端口快照 {snaps} 行｜最近配置备份 {backup_at}"
               f"（{b_age if b_age is None else round(b_age,1)} 小时前）")
        if stale_by_identity:
            ev6 += f"；⚠ 基线早于最近一次身份探测 {probe_at} —— 换机后旧基线不算基线"
        add("R6 有 24 小时内的配置基线", ok6, ev6)

        # ---- R7 策略只覆盖试点且唯一启用
        pols = list(s.scalars(select(models.BlockPolicy).where(models.BlockPolicy.switch_id == sid)).all())
        enabled_all = s.execute(text("select count(*) from block_policies where enabled=1")).scalar()
        pilot = [p for p in pols if p.enabled]
        ok7 = len(pilot) == 1 and enabled_all == 1
        add("R7 恰好 1 条启用策略且只指 3172", ok7,
            f"3172 策略 {len(pols)} 条（启用 {len(pilot)}）｜全库启用 {enabled_all} 条")

        # ---- R8 止血手段
        prof = s.get(models.CredentialProfile, sw.ssh_profile_id) if sw.ssh_profile_id else None
        ssh_ok = prof is not None and prof.enabled and bool(prof.ssh_username)
        mode = (os.environ.get("ENFORCE_MODE") or "").strip().lower()
        add("R8 SSH 通道可用（止血靠它）", ssh_ok,
            f"profile={sw.ssh_profile_id} user={(prof.ssh_username if prof else None)} "
            f"enabled={(prof.enabled if prof else None)}")
        add("R8 ENFORCE_MODE 可确认", None if not mode else True,
            f"本进程读到 ENFORCE_MODE={mode or '(未设置/读不到，按 off 处理)'}——"
            f"服务进程的环境变量在本脚本里看不到，需在服务进程侧确认")

        # ---- 附加：admission_exempt / 历史噪声
        add("附加 admission_exempt=0（要保持）", not sw.admission_exempt,
            f"admission_exempt={sw.admission_exempt}")
        stale = s.execute(text(
            "select count(*) from detection_events where switch_id=:s and event_type='collect_stale'"),
            {"s": sid}).scalar()
        add("附加 采集噪声", None if stale else True, f"历史 collect_stale {stale} 次")

    # ---- 输出
    width = max(len(r[0]) for r in rows)
    print("=" * (width + 12 + 8))
    print(f"D10 合格性复核 · {IP} · {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * (width + 12 + 8))
    for item, mark, ev in rows:
        print(f"{mark:5} {item:<{width}}  {ev}")
    print("-" * (width + 12 + 8))
    hard = [r for r in rows
            if r[0][:2] in ("R1", "R2", "R3", "R4", "R5", "R6", "R7") and not r[0].startswith("R3b")]
    failed = [r for r in hard if r[1] == "FAIL"]
    print(f"硬要求 {len(hard)} 条：PASS {len(hard) - len(failed)} / FAIL {len(failed)}")
    print("结论：" + ("满足 D10" if not failed else "**不满足 D10** —— 缺 " + "、".join(r[0].split()[0] for r in failed)))


if __name__ == "__main__":
    main_()
