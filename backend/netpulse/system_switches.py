"""系统能力开关的只读清单（2026-11-23，V7 §8.9）。

## 为什么要有这个页面

开关散在 `/etc/netpulse.env`、`.runtime/collect_replicas.json` 与代码默认值里，
默认值又分「默认开、`=0` 才关」「默认关、只认 `=1`」「不配时跟随另一个开关」三种口径。
运维要回答「为什么插拔不加速了」「为什么告警变少了」，得翻三个文件再拼。

本模块**只读**：不写环境、不改运行参数、不连设备。清单是**显式白名单**——
只列这里写下的键，`APP_MASTER_KEY`、数据库口令这类东西永远不会被读进来。

## 值的三个层次

- `raw`：环境里的原文（未配置就是 `null`）；
- `effective` / `effective_text`：真正生效的结果（`trap_probe.enabled()` 这类
  「跟随」关系在这里已经算完）；
- `default_text`：没配置时代码会怎么走。

**「未配置」不等于「关」**：`TRAP_TRIGGERED_PROBE` 就是反例。界面必须把
`raw=null` 与 `effective=on` 同时显示出来，否则会把「跟随准入」读成「没开」。
"""

from __future__ import annotations

import os
from datetime import datetime

from netpulse import (
    config_push,
    enforce_service,
    host_lock,
    runtime_flags,
    status_probe,
    status_service,
    trap_listener,
    trap_probe,
)
from netpulse.collect_shell import probe_enabled, snmp_enabled
from netpulse.db import iso
from netpulse.stores import period_state, workers_state

ENFORCE_UNITS = ["netpulse-api", "netpulse-worker", "netpulse-enforce-worker",
                 "netpulse-trap-listener"]
COLLECT_UNITS = ["netpulse-api", "netpulse-worker", "netpulse-beat",
                 "netpulse-maintenance-worker"]


def _env(name: str):
    return os.environ.get(name)


def _stored(value: dict, key: str):
    """`stored` 来源才把值当「配置原文」；回落值在 `raw` 里留空。"""
    return value[key] if value["source"] == "stored" else None


def _raw_text(raw) -> str:
    return "未配置" if raw is None else (raw if str(raw).strip() else "空串")


def _item(*, group, key, label, kind, raw, effective, effective_text,
          default_text, description, restart, coupling=(), doc="", risk=""):
    return {
        "group": group,
        "key": key,
        "label": label,
        "kind": kind,
        "raw": raw,
        "raw_text": _raw_text(raw),
        "effective": effective,
        "effective_text": effective_text,
        "default_text": default_text,
        "description": description,
        "restart": list(restart),
        "coupling": [dict(key=k, text=t) for k, t in coupling],
        "doc": doc,
        "risk": risk,
    }


def overview(store=None, now: datetime | None = None) -> dict:
    """全量清单。`store` 是副本/周期那份运行参数存储（`app.state.replicas`）。"""
    mode = enforce_service.mode()
    probe_raw = _env("TRAP_TRIGGERED_PROBE")
    probe_on = trap_probe.enabled()
    probe_follows = probe_raw is None
    if probe_follows:
        probe_text = f"开（跟随 ENFORCE_MODE={mode}）" if probe_on else \
                     f"关（跟随 ENFORCE_MODE={mode}）"
    else:
        probe_text = "开（显式 =1）" if probe_on else "关（显式 =0）"

    w = workers_state(store)
    p = period_state(store)
    w_text = f"{w['value']} 个（{'人工确认' if w['source'] == 'stored' else '默认回落'}）"
    p_text = f"{p['period_sec']} 秒（{'人工确认' if p['source'] == 'stored' else '默认回落'}）"

    terminal_only = runtime_flags.describe(runtime_flags.TERMINAL_ONLY)
    dedupe = runtime_flags.describe(runtime_flags.EVENT_DEDUPE)

    items = [
        # ---------------------------------------------------------- 采集与容量
        _item(
            group="采集与容量", key="SNMP_COLLECT_ENABLED", label="周期采集",
            kind="bool_on", raw=_env("SNMP_COLLECT_ENABLED"),
            effective=snmp_enabled(),
            effective_text="开" if snmp_enabled() else "关",
            default_text="关（只认显式 =1）",
            description="beat 是否注册派发器、worker 是否按 due 逐台轮询。关掉后没有"
                        "周期轮，就没有 MAC 结算、判定、可用性样本与停摆告警。",
            restart=COLLECT_UNITS,
            coupling=[
                ("TRAP_TRIGGERED_PROBE", "关掉周期采集后没有派发器，trap 探测请求会在 30 秒后过期——"
                                         "插拔加速不再起作用。"),
                ("ENFORCE_MODE", "没有周期轮就不会产生阻断决策；`ENFORCE_MODE` 再高也不会下发。"),
            ],
            doc="V7 §4.3.1 / §11.1",
            risk="关掉它不等于「关掉告警」——已有记录与页面仍在，只是不再产生新样本。",
        ),
        _item(
            group="采集与容量", key="COLLECT_PERIOD_SEC", label="采集周期 P",
            kind="int_runtime", raw=_stored(p, "period_sec"), effective=p["period_sec"],
            effective_text=p_text, default_text=f"{p['default']} 秒（默认回落）",
            description="每台设备「起始 + max(P, 本台耗时)」排下一轮。改它**不用重启 beat**，"
                        "下一轮结算时现读。",
            restart=[],
            coupling=[
                ("SNMP_COLLECT_ENABLED", "采集关着时这个值没有消费者。"),
            ],
            doc="V7 §2.5.2",
            risk="P 同时是停摆阈值（2×max(P, 实测间隔)）与覆盖率分母的来源之一。",
        ),
        _item(
            group="采集与容量", key="COLLECT_REPLICAS", label="采集副本数 W",
            kind="int_runtime", raw=_stored(w, "value"), effective=w["value"],
            effective_text=w_text, default_text=f"{w['default']}（默认回落）",
            description="派发器按 `room = W − inflight` 认领；**W 必须等于 worker 的"
                        " `--concurrency`**，只改文件不改 unit 等于没改。",
            restart=["netpulse-worker（改 --concurrency 后）"],
            coupling=[
                ("SNMP_COLLECT_ENABLED", "采集关着时没有派发器，W 不生效。"),
            ],
            doc="V7 §2.5 / §11.1",
            risk="W 大于进程数会出现「排队 + 租约到期重派」；小于进程数则进程空转。",
        ),
        _item(
            group="采集与容量", key="SNMP_PROBE_ENABLED", label="人工主动探测",
            kind="bool_default_on", raw=_env("SNMP_PROBE_ENABLED"),
            effective=probe_enabled(),
            effective_text="开" if probe_enabled() else "关",
            default_text="开（`=0` 才关）",
            description="界面「重新探测」是否真的连设备读 sysDescr/FDB（读不到再开一次 SSH "
                        "跑 `display mac-address`）。与周期采集是两个开关。",
            restart=["netpulse-api"],
            coupling=[
                ("SNMP_COLLECT_ENABLED", "互不替代：探测是人工点一次的单次只读，不结算、不排程。"),
            ],
            doc="V7 §4.3.1",
            risk="关掉后「重新探测」会直接拒绝；台账里的 MAC 来源不会再被刷新。",
        ),
        _item(
            group="采集与容量", key="LOAD_POLL_ENABLED", label="CPU / 内存采集",
            kind="bool_default_on", raw=_env("LOAD_POLL_ENABLED"),
            effective=status_probe.load_poll_enabled(),
            effective_text="开" if status_probe.load_poll_enabled() else "关",
            default_text="开（`=0` 才关）",
            description="设备状态页的 CPU / 内存两列是否采集。开着也不等于每轮读，"
                        "节奏由 `LOAD_POLL_EVERY` 控制。",
            restart=["netpulse-api", "netpulse-worker"],
            coupling=[
                ("SNMP_COLLECT_ENABLED", "周期采集关着时没有轮次可挂，负载列显示「未采样」。"),
                ("LOAD_POLL_EVERY", "决定每多少轮读一次。"),
            ],
            doc="V7 §26.6",
            risk="离线夹具 / 批量写库必须显式压成 0，否则会对着真设备发 bulk walk。",
        ),
        _item(
            group="采集与容量", key="LOAD_POLL_EVERY", label="负载读取间隔（轮）",
            kind="int_env", raw=_env("LOAD_POLL_EVERY"),
            effective=status_probe.load_every_rounds(),
            effective_text=f"{status_probe.load_every_rounds()} 轮",
            default_text=f"{status_probe.LOAD_EVERY_ROUNDS_DEFAULT} 轮",
            description="按 `round_no % N == switch_id % N` 逐台错开，避免所有设备同时到点。",
            restart=["netpulse-api", "netpulse-worker"],
            coupling=[("LOAD_POLL_ENABLED", "总开关关着时这个值没有消费者。")],
            doc="V7 §26.6",
        ),

        # ---------------------------------------------------------- 准入与阻断
        _item(
            group="准入与阻断", key="ENFORCE_MODE", label="阻断执行模式",
            kind="enum", raw=_env("ENFORCE_MODE"), effective=mode,
            effective_text={"off": "off（只判定，不连设备）",
                            "dry_run": "dry_run（读设备预演，不写库不发命令）",
                            "apply": "apply（真实下发）"}.get(mode, mode),
            default_text="off（认不出的值也按 off）",
            description="决定判定之后到底做不做。`off` 只记 `enforce_held`；`dry_run` 读端口配置"
                        "但不改写；`apply` 才走「快照 → 下发 → 读回 → block_records」。",
            restart=ENFORCE_UNITS,
            coupling=[
                ("TRAP_TRIGGERED_PROBE", "未显式配置时，本开关是它的跟随对象：`dry_run`/`apply` 为开。"),
                ("ENFORCE_DISPATCH", "只在 `apply` 下决定「谁执行」。"),
            ],
            doc="V7 §5.6.1",
            risk="**不要为了「先看看」把它改成 dry_run 当默认**：那会让建一条 shutdown 策略"
                 "等于每轮去连那台设备。",
        ),
        _item(
            group="准入与阻断", key="ENFORCE_DISPATCH", label="阻断执行路径",
            kind="enum", raw=_env("ENFORCE_DISPATCH"),
            effective=(_env("ENFORCE_DISPATCH") or "inline").strip().lower(),
            effective_text=("celery（投 enforce 队列）"
                            if (_env("ENFORCE_DISPATCH") or "").strip().lower() == "celery"
                            else "inline（采集线程内直接执行）"),
            default_text="inline",
            description="`apply` 下决定决策是序列化后投 `enforce` 队列，还是在采集任务里直接执行。",
            restart=["netpulse-worker", "netpulse-enforce-worker"],
            coupling=[
                ("ENFORCE_MODE", "只有 `apply` 才走到这里；`off`/`dry_run` 下本值无意义。"),
                ("netpulse-enforce-worker", "celery 路径需要 enforce worker 在跑；服务不在时票据会停在队列里。"),
            ],
            doc="V7 §5.6.1",
        ),
        _item(
            group="准入与阻断", key="TRAP_TRIGGERED_PROBE", label="Trap 插拔加速",
            kind="follows", raw=probe_raw, effective=probe_on,
            effective_text=probe_text,
            default_text="未配置 = 跟随 ENFORCE_MODE",
            description="链路类 trap 到达时，为那台设备写一条 30 秒寿命的即时探测请求"
                        "（同台 10 秒合并）；派发器用剩余槽位投 `poll_switch(probe=True)`。",
            restart=["netpulse-trap-listener", "netpulse-worker"],
            coupling=[
                ("ENFORCE_MODE", "未配置时跟随它：`dry_run`/`apply` 为开、`off` 为关。"),
                ("SNMP_COLLECT_ENABLED", "关掉周期采集后没有派发器，请求会过期。"),
                ("TRAP_LISTENER_ENABLED", "接收端关着时没有事件可触发。"),
            ],
            doc="V7 §3.3 / §30.31",
            risk="探测**不推进 poll_seq、不刷新 last_collect_time、不写可用性样本**——它是加速器，不是判定依据。",
        ),
        _item(
            group="准入与阻断", key="CONFIG_PUSH_ENABLED", label="配置下发（trap destination）",
            kind="bool_on", raw=_env("CONFIG_PUSH_ENABLED"),
            effective=config_push.enabled(),
            effective_text="开" if config_push.enabled() else "关",
            default_text="关（只认显式 =1）",
            description="是否允许「trap 目标下发」这条人工发起的能力（dry-run / apply 两个端点）。",
            restart=["netpulse-api", "netpulse-ops-worker"],
            coupling=[
                ("ENFORCE_MODE", "**故意解耦**：配置下发与准入是两条路径，不要绑在一起（V7 §21.6.7）。"),
                ("TRAP_LISTENER_ENABLED", "下发目标是为了让设备往接收端发 trap；接收端关着时下发没有意义。"),
            ],
            doc="V7 §21.6",
            risk="默认不保存启动配置；保存必须逐次显式勾选且读回一致。",
        ),

        # ---------------------------------------------------------- Trap 接收
        _item(
            group="Trap 接收", key="TRAP_LISTENER_ENABLED", label="Trap 接收端",
            kind="bool_on", raw=_env("TRAP_LISTENER_ENABLED"),
            effective=trap_listener.enabled(),
            effective_text="开" if trap_listener.enabled() else "关",
            default_text="关（只认显式 =1）",
            description="是否启动 UDP trap 接收、USM 注册与 `trap_events` 落库。",
            restart=["netpulse-trap-listener"],
            coupling=[
                ("TRAP_TRIGGERED_PROBE", "关着时没有事件源，插拔加速不会发生。"),
                ("CONFIG_PUSH_ENABLED", "设备侧 trap 目标下发出去也没人收。"),
            ],
            doc="V7 §3.2",
            risk="接收端关闭时 trap 事件页的空列表**不代表设备没发**——健康条会显示「从未上报」。",
        ),
        _item(
            group="Trap 接收", key="TRAP_LISTEN_PORT", label="Trap 监听端口",
            kind="int_env", raw=_env("TRAP_LISTEN_PORT"),
            effective=trap_listener.listen_port(),
            effective_text=f"{trap_listener.listen_port()}/udp",
            default_text=f"{trap_listener.DEFAULT_PORT}/udp",
            description="接收端监听端口；改 162 时宿主机的转发/防火墙也要跟着改。",
            restart=["netpulse-trap-listener"],
            coupling=[("TRAP_LISTENER_ENABLED", "接收端关着时端口不监听。")],
            doc="V7 §3.4",
        ),

        # ---------------------------------------------------- 状态与第二通道
        _item(
            group="设备状态与通道", key="STATUS_DASHBOARD_ENABLED", label="设备状态看板",
            kind="bool_default_on", raw=_env("STATUS_DASHBOARD_ENABLED"),
            effective=status_service.dashboard_enabled(),
            effective_text="开" if status_service.dashboard_enabled() else "关",
            default_text="开（`=0` 才关）",
            description="状态页与相关接口是否可用。关掉一律 404，**不是空数组**。",
            restart=["netpulse-api"],
            coupling=[
                ("SNMP_COLLECT_ENABLED", "关着时状态页没有新样本；滚动与告警班车照跑（V7 §26.2）。"),
            ],
            doc="V7 §26.2",
            risk="关掉不会停掉 `status_rollup` / 清理 / 摘要，它们仍按 600 秒班车跑。",
        ),
        _item(
            group="设备状态与通道", key="ICMP_PROBE_ENABLED", label="ICMP 第二通道",
            kind="bool_default_on", raw=_env("ICMP_PROBE_ENABLED"),
            effective=(_env("ICMP_PROBE_ENABLED") or "1") != "0",
            effective_text="开" if (_env("ICMP_PROBE_ENABLED") or "1") != "0" else "关",
            default_text="开（`=0` 才关）",
            description="门控里的第二通道：SNMP `sysUpTime` 不通时用 `/usr/bin/ping` 判"
                        "「网络可达但 SNMP 不通」。",
            restart=["netpulse-api", "netpulse-worker"],
            coupling=[
                ("SNMP_COLLECT_ENABLED", "没有周期轮时门控不会跑。"),
            ],
            doc="V7 §15.11.2",
            risk="**ICMP 只许降级，不许单独判离线**；关掉后不可达只剩 SNMP 一条判据。",
        ),

        # ---------------------------------------------------- 写入与并发安全
        _item(
            group="写入与并发安全", key="NETPULSE_HOST_LOCK", label="跨进程锁模式",
            kind="enum", raw=_env("NETPULSE_HOST_LOCK"),
            effective=host_lock.lock_mode(),
            effective_text=host_lock.lock_mode(),
            default_text="redis",
            description="per-host 锁用「进程内 + Redis」两层，还是只用进程内。",
            restart=["netpulse-api", "netpulse-worker", "netpulse-enforce-worker"],
            coupling=[
                ("COLLECT_REPLICAS", "`memory` 只在单副本部署下安全；多副本会有两台同时写设备。"),
            ],
            doc="V7 §2.4",
            risk="**没有 `off`**；认不出的值按 `redis` 处理。降级原因会进轮次结果。",
        ),
        _item(
            group="写入与并发安全", key="COLLECT_TERMINAL_ONLY_LEDGER",
            label="台账只写有终端位置的 MAC",
            kind="list", raw=_env(runtime_flags.TERMINAL_ONLY),
            effective=terminal_only != "off",
            effective_text=("all（全网）" if terminal_only == "all"
                            else "off（未开启）" if terminal_only == "off"
                            else f"名单：{terminal_only}"),
            default_text="off",
            description="写放大改造 1+2：非终端位置不写台账，2×P 抖动窗口只记终端位置。",
            restart=["netpulse-worker"],
            coupling=[
                ("COLLECT_EVENT_DEDUPE", "两项独立开关，可分别灰度。"),
            ],
            doc="V7 §2.5.2 / §4.5",
            risk="**判定不变**：`unauthorized` 一条不少；`mac_count` 仍按全部 sighting 算。",
        ),
        _item(
            group="写入与并发安全", key="COLLECT_EVENT_DEDUPE",
            label="unauthorized 按小时去重",
            kind="list", raw=_env(runtime_flags.EVENT_DEDUPE),
            effective=dedupe != "off",
            effective_text=("all（全网）" if dedupe == "all"
                            else "off（未开启）" if dedupe == "off"
                            else f"名单：{dedupe}"),
            default_text="off",
            description="同一设备同一端口同一原因的状态，一小时只写一行告警。",
            restart=["netpulse-worker"],
            coupling=[
                ("COLLECT_TERMINAL_ONLY_LEDGER", "两项独立开关，可分别灰度。"),
            ],
            doc="V7 §27",
            risk="**只少写告警行、不改判定**；喂给 `plan_round` 的仍是全量事件。",
        ),

        # ---------------------------------------------------------- 接口边界
        _item(
            group="接口边界", key="NETPULSE_MANAGED_CIDRS", label="纳管网段",
            kind="list", raw=_env("NETPULSE_MANAGED_CIDRS"),
            effective=bool((_env("NETPULSE_MANAGED_CIDRS") or "").strip()),
            effective_text=("未配置（不限制批量登记范围）"
                            if not (_env("NETPULSE_MANAGED_CIDRS") or "").strip()
                            else f"{(_env('NETPULSE_MANAGED_CIDRS') or '').strip()}"),
            default_text="未配置 = 不限制",
            description="配置后，批量登记展开出来的地址必须落在这些网段内。",
            restart=["netpulse-api"],
            coupling=[],
            doc="V7 §30.28 D4",
        ),
        _item(
            group="接口边界", key="NETPULSE_WEBHOOK_ALLOW_CIDRS", label="Webhook 目标网段",
            kind="list", raw=_env("NETPULSE_WEBHOOK_ALLOW_CIDRS"),
            effective=bool((_env("NETPULSE_WEBHOOK_ALLOW_CIDRS") or "").strip()),
            effective_text=("未配置（回环/内网按默认口径）"
                            if not (_env("NETPULSE_WEBHOOK_ALLOW_CIDRS") or "").strip()
                            else f"{(_env('NETPULSE_WEBHOOK_ALLOW_CIDRS') or '').strip()}"),
            default_text="未配置",
            description="告警 Webhook 允许指向的地址段（SSRF 防护）。",
            restart=["netpulse-api", "netpulse-maintenance-worker"],
            coupling=[],
            doc="V7 §27",
            risk="**界面永不回显 Webhook 的 url / 口令 / HMAC 密钥**；这里只列网段。",
        ),
    ]

    groups = []
    for item in items:
        if item["group"] not in groups:
            groups.append(item["group"])
    return {
        "generated_at": iso(now),
        "groups": groups,
        "items": items,
        "env_file": "/etc/netpulse.env",
        "notes": [
            "「未配置」不等于「关」：TRAP_TRIGGERED_PROBE 未配置时跟随 ENFORCE_MODE。",
            "按策略生效的自动动作（白名单自动恢复、连续 N 次升级 shutdown）不在本页，"
            "它们是每条策略自己的开关，见「准入 → 策略」。",
            "改环境变量后要重启对应 unit 才生效；P 例外（每轮现读，不用重启 beat）。",
        ],
    }