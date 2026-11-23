"""10 分钟告警摘要：事件口径、去重与投递（V7 §二十七）。

**不新增调度器**：搭 `status_maintenance` 的班车（beat 已是 600 秒）。
**不发心跳**：没有事件就不投递——「一切正常」每 10 分钟一条会把真告警淹掉，
而「什么都没收到」本来就分不清是好是坏。三家的告警都不是心跳式的（§27.1）。

失败一律吞在通道内：告警是旁路，它挂了不许把采集与滚动也带下水（§27.6）。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse import alert_channels
from netpulse import db
from netpulse.collect_health import freshness
from netpulse.models import DetectionEvent, Switch, SwitchStatusModel, TaskRun

TASK_NAME = "alert_digest"
#: 准入摘要是**另一条 `task_runs`**（2026-11-19 P5）：两类事件的处置人不同，
#: 合并成一行会让「设备状态摘要没发出去」与「准入事件没发出去」分不开。
TASK_NAME_ADMISSION = "admission_digest"
WINDOW_SEC = 600
SEND_TIMEOUT_SEC = 3.0
ATTEMPTS = 3
RETRY_INTERVAL_SEC = 5.0
DEDUPE_TTL_SEC = 3600

# 进入这三种状态要发一条。`unconfigured` 也发：凭证缺失是配置错，
# 但它会让这台设备**一条数据都采不到**，静默下去比设备关机更难发现。
BAD_STATES = ("snmp_down", "unreachable", "unconfigured")

# 界面与通知里都不许写「离线」「正常」：前者把「轮子停了」和「设备关机」混成一句，
# 后者是没根据的断言（§26 文案纪律，这里是同一套）。
STATE_LABELS = {
    "online": "在线",
    "snmp_down": "SNMP 不可达",
    "unreachable": "网络不可达",
    "unconfigured": "未配置凭证",
}

DEDUPE_PREFIX = "netpulse:alert:"


def _naive(moment: datetime) -> datetime:
    """归一到 naive UTC 再比较。**与 `status_rollup._naive` 同一口径**：
    beat 传 aware，DM8 的 TIMESTAMP 读出来是 naive，不归一就是
    `TypeError: can't compare offset-naive and offset-aware datetimes`，
    而单测传 naive 常量、全绿（§26.9 第 4 条踩过一次）。"""
    if moment.tzinfo is None:
        return moment
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def iso(moment: datetime | None) -> str | None:
    # 函数名留着（多处调用），实现只留一份：`db.iso` 会把 aware 先转 UTC。
    return db.iso(moment)


def collect_events(session: Session, *, now: datetime, period_sec: int,
                   params_source: str | None = None) -> tuple[list[dict], dict]:
    """窗口事件 + 概况。**只读**：不连设备、不改库。"""
    moment = _naive(now)
    window_start = moment - timedelta(seconds=WINDOW_SEC)

    rows = session.execute(
        select(
            Switch.id, Switch.name, Switch.ip_address, Switch.collect_paused,
            SwitchStatusModel.state, SwitchStatusModel.state_since,
            SwitchStatusModel.last_error,
        )
        .outerjoin(SwitchStatusModel, SwitchStatusModel.switch_id == Switch.id)
        .where(Switch.is_active == True)                       # noqa: E712
        .order_by(Switch.id)
    ).all()

    summary = {"total": 0, "online": 0, "snmp_down": 0, "unreachable": 0,
               "unconfigured": 0, "unobserved": 0, "paused": 0}
    events: list[dict] = []
    for switch_id, name, ip, paused, state, since, last_error in rows:
        summary["total"] += 1
        if paused:
            # 人工停采**不进异常事件**：停采是决定，停摆才是故障（§27.9）。
            summary["paused"] += 1
        if state is None:
            summary["unobserved"] += 1
            continue
        if state in summary:
            summary[state] += 1
        if paused or since is None:
            continue
        at = _naive(since)
        if not (window_start <= at <= moment):
            continue
        if state in BAD_STATES:
            events.append({
                "type": "entered_bad", "switch_id": switch_id, "switch_name": name,
                "ip": ip, "state": state, "state_label": STATE_LABELS.get(state, state),
                "since": iso(at), "last_error": last_error,
            })
        elif state == "online":
            # 「本窗口内进入了 online」，**不是**「以前是坏的」：新入册的设备也会命中。
            # 载荷里因此不写因果（§27.3）。
            events.append({
                "type": "recovered", "switch_id": switch_id, "switch_name": name,
                "ip": ip, "state": state, "state_label": STATE_LABELS.get(state, state),
                "since": iso(at), "last_error": None,
            })

    health = freshness(session, now=now, period_sec=period_sec,
                       params_source=params_source)
    # **周期采集关着时不算停摆**：那是关掉，不是坏了。一期默认就是关的，
    # 不带这一条的门，这个开发/试运行形态会每小时收到一条「采集停摆」。
    # 与 §27.9 的「人工停采不进异常事件」同一条口径：决定 ≠ 故障。
    from netpulse.collect_shell import snmp_enabled

    collect_on = snmp_enabled()
    stalled = bool(health["stale"]) and collect_on
    summary["collect_enabled"] = collect_on
    summary["collect_stalled"] = stalled
    summary["last_collect_at"] = health["last_collect_at"]
    summary["period_sec"] = period_sec
    if stalled:
        # **这条不能省**：采集停摆时上面两类事件会一起消失（没有轮次就没有新状态），
        # 只靠它们会得到「今天什么都没发生」这个假结论（§27.3 第 3 条）。
        events.append({
            "type": "collect_stalled",
            "since": iso(window_start),
            "last_collect_at": health["last_collect_at"],
            "age_sec": health["age_sec"],
            "threshold_sec": health["threshold_sec"],
            # 阈值怎么来的也要一起给（2026-11-03）：接收方只看 `threshold_sec=1260`
            # 分不清「P=150 但一轮实测 630 秒」与「P 就是 630 秒」，
            # 而这两条的处理办法完全不同（查采集 vs 改 P）。
            "interval_sec": health.get("interval_sec"),
            "interval_source": health.get("interval_source"),
            "period_sec": health.get("period_sec"),
        })
    return events, summary


def fingerprint(event: dict) -> str:
    """事件指纹。带 `state_since` 而不是只带 `switch_id`：
    同一台一天里进进出出多次，每次都该发。"""
    if event.get("type") == "collect_stalled":
        # 同一段停摆只发一次（`last_collect_at` 在恢复前不会变）。
        # TTL 3600 到期后仍停摆会再发一次，作为每小时一次的提醒。
        return f"stalled:{event.get('last_collect_at') or 'never'}"
    return f"{event.get('switch_id')}:{event.get('state')}:{event.get('since')}"


def build_payload(events: list[dict], summary: dict, now: datetime) -> dict:
    """固定信封。`version` 必带：接收方要能拒绝不认识的结构，
    而不是把 v2 的字段缺失当成「今天没事件」（§27.5）。"""
    return {"kind": "netpulse.digest", "version": 1, "generated_at": iso(now),
            "window_sec": WINDOW_SEC, "summary": summary, "events": events}


def sample_payload(now: datetime, note: str | None = None) -> dict:
    """试发载荷。**不含任何真实设备名**：接收端拿到 `sample=true` 就该丢弃，
    否则一次联调会在对方的工单系统里留下一条假故障（§27.6）。"""
    return {"kind": "netpulse.test", "version": 1, "sample": True,
            "generated_at": iso(now), "window_sec": 0,
            "events": [{"type": "sample",
                        "note": (note or "").strip()[:200] or "试发：不包含任何真实设备"}]}


def encode_body(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def sign(secret: str, body: bytes) -> str:
    """`sha256=<hex>`，对**原始 body 字节**签名（不重序列化）。

    接收方也必须按收到的字节验签：先解析再序列化会改键序与空白，签名必然对不上。
    """
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def headers_for(config: dict, body: bytes) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "NetPulse/1",
    }
    headers.update(config.get("headers") or {})
    secret = config.get("secret")
    if secret:
        headers["X-NetPulse-Signature"] = sign(secret, body)
    return headers


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """**不跟随重定向**：跟随会把带签名的 body 发到没配置过的主机（§27.6）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_local_opener = None


def _opener():
    global _local_opener
    if _local_opener is None:
        _local_opener = urllib.request.build_opener(_NoRedirect)
    return _local_opener


def _default_sender(config: dict, headers: dict, body: bytes) -> tuple[int | None, str | None]:
    """一次尝试。返回 `(status, error)`；**不抛**——四种失败在返回值上要分得清。"""
    request = urllib.request.Request(config["url"], data=body,
                                     method=config.get("method") or "POST",
                                     headers=headers)
    auth = config.get("auth") or None
    if auth:
        import base64

        raw = f"{auth.get('username') or ''}:{auth.get('password') or ''}".encode("utf-8")
        request.add_header("Authorization", "Basic " + base64.b64encode(raw).decode("ascii"))
    try:
        with _opener().open(request, timeout=SEND_TIMEOUT_SEC) as response:
            return getattr(response, "status", None), None
    except urllib.error.HTTPError as exc:
        return exc.code, f"HTTP {exc.code}"
    except Exception as exc:                      # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"[:200]


def send(config: dict, body: bytes, *, sender=None, sleep=time.sleep,
         attempts: int = ATTEMPTS) -> dict:
    """最多 `attempts` 次、间隔 `RETRY_INTERVAL_SEC` 秒。2xx 为成功。

    不做指数退避（取自 Zabbix 的「次数 + 固定间隔」，数值按本场景收小）：
    接收端多半是内网自制服务，退避只会把「它挂了」的信号拖到下一个窗口。
    """
    headers = headers_for(config, body)
    attempt = sender or _default_sender
    started = time.monotonic()
    status: int | None = None
    error: str | None = None
    used = 0
    for used in range(1, max(1, attempts) + 1):
        status, error = attempt(config, headers, body)
        if status is not None and 200 <= status < 300:
            error = None
            break
        if used < attempts:
            sleep(RETRY_INTERVAL_SEC)
    return {
        "ok": error is None and status is not None and 200 <= status < 300,
        "status": status,
        "attempts": used,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "error": error,
    }


def _channels_for(session: Session, kind: str) -> list:
    """订阅了某一类摘要的启用通道。`kinds` 缺省视为 `device_status`。"""
    return [channel for channel in alert_channels.enabled_channels(session)
            if kind in alert_channels.kinds_of(channel)]


def dedupe_key(channel_id: int, event: dict) -> str:
    digest = hashlib.blake2b(fingerprint(event).encode("utf-8"), digest_size=16).hexdigest()
    return f"{DEDUPE_PREFIX}{channel_id}:{digest}"


def _claim(redis, key: str) -> tuple[bool, str]:
    """返回 `(should_send, dedupe_state)`。

    **Redis 不可用时照发**：重复推送的代价小于漏推——漏推时接收端以为一切正常，
    重复时只是多看一条（§27.4）。
    """
    if redis is None:
        return True, "off"
    try:
        return bool(redis.set(key, 1, nx=True, ex=DEDUPE_TTL_SEC)), "redis"
    except Exception:                             # noqa: BLE001
        return True, "degraded"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _record(session: Session, *, status: str, message: dict,
            started_at: datetime, finished_at: datetime,
            task_name: str = TASK_NAME) -> None:
    """每个通道一条。**为什么不是只写日志**：journald 会被轮转，
    而「这个通道上次成功是什么时候」是要查的事实（§27.6）。

    **起止用真实时刻，不再写 `started_at = finished_at = now`**（2026-11-04，容量第 2 步）。
    摘要这一路是有网络 I/O 的（按常量算是 `3×3 + 2×5 ≈ 19` 秒的上界：3 次尝试 ×
    单次 3 秒 + 2 次 5 秒间隔），而它搭 `status_maintenance` 的班车跑——**原来四行
    `task_runs` 的 `started_at == finished_at`，库里读不出任何时长**，
    排查「维护班车占了多久」只能去翻 `journalctl`。
    `duration_sec` 一并写进 `message`，与 `collect_switch` 的 `poll_length_sec` 同口径，
    容量脚本直接吃这个数、不必自己减两列。
    """
    payload = dict(message)
    try:
        payload["duration_sec"] = round((finished_at - started_at).total_seconds(), 3)
    except TypeError:                              # naive/aware 混用：宁可缺这个键
        pass
    session.add(TaskRun(
        task_name=task_name,
        status=status,
        message=json.dumps(payload, ensure_ascii=False, default=str)[:4000],
        started_at=started_at,
        finished_at=finished_at,
    ))


def run(session: Session, *, now: datetime, period_sec: int, keys,
        params_source: str | None = None, redis=None, sender=None,
        sleep=time.sleep, clock=None) -> dict:
    """一次摘要。给 `celery_app.status_maintenance` 调用。

    返回的形状是「这次发生了什么」，供 `task_runs` 与调试用；**不是**给界面的契约。
    `clock` 只为离线测试存在（生产用 `datetime.now(timezone.utc)`）。
    """
    clock = clock or _utcnow
    digest_started = clock()
    events, summary = collect_events(session, now=now, period_sec=period_sec,
                                     params_source=params_source)
    channels = _channels_for(session, "device_status")
    if not channels:
        _record(session, status="skipped",
                message={"reason": "no_channel", "events": len(events)},
                started_at=digest_started, finished_at=clock())
        return {"events": len(events), "reason": "no_channel", "channels": []}
    if not events:
        # **没有事件就不发**。这条 skipped 是「算过了、确实没事件」，
        # 与「任务没跑」在 task_runs 上前者多一行（§27.8 最后一行）。
        _record(session, status="skipped",
                message={"reason": "no_events", "summary": summary},
                started_at=digest_started, finished_at=clock())
        return {"events": 0, "reason": "no_events", "channels": []}

    out = []
    for channel in channels:
        channel_started = clock()
        entry = {"channel_id": channel.id, "name": channel.name}
        try:
            config = alert_channels.decode_config(channel.config_json, keys)
        except Exception as exc:                  # noqa: BLE001
            # 一个坏通道不许拖垮好通道（§27.8）。
            entry.update(status="failed", reason="config_unreadable",
                         error=f"{type(exc).__name__}: {exc}"[:200])
            _record(session, status="failed", message=entry,
                    started_at=channel_started, finished_at=clock())
            out.append(entry)
            continue

        pending, dedupe_states = [], set()
        for event in events:
            should_send, state = _claim(redis, dedupe_key(channel.id, event))
            dedupe_states.add(state)
            if should_send:
                pending.append(event)
        entry["dedupe"] = ("degraded" if "degraded" in dedupe_states
                           else "redis" if dedupe_states == {"redis"} else "off")
        if not pending:
            entry.update(status="skipped", reason="duplicate")
            _record(session, status="skipped", message=entry,
                    started_at=channel_started, finished_at=clock())
            out.append(entry)
            continue

        body = encode_body(build_payload(pending, summary, now))
        result = send(config, body, sender=sender, sleep=sleep)
        entry.update(status="ok" if result["ok"] else "failed",
                     http_status=result["status"], attempts=result["attempts"],
                     elapsed_ms=result["elapsed_ms"], events=len(pending),
                     error=result["error"])
        _record(session, status=entry["status"], message=entry,
                started_at=channel_started, finished_at=clock())
        out.append(entry)
    return {"events": len(events), "summary": summary, "channels": out}


# ---------------------------------------------------------------- 准入摘要（P5）

#: 进准入摘要的事件类型。**不含 `unauthorized` 之外的每轮噪声**：
#: `isolate_keep` 按 `once` 去重后仍可能每轮一条，收进来会把摘要变成流水账。
ADMISSION_EVENT_TYPES = (
    "unauthorized", "mac_flap", "block_drift",
    "isolate_applied", "isolate_restore", "isolate_restore_failed",
    "isolate_escalate_shutdown", "escalate_failed",
    "isolate_manual_wait", "escalate_blocked_firmware",
)
ADMISSION_PREFIX = "netpulse:alert:admission:"


def collect_admission_events(session: Session, *, now: datetime) -> tuple[list[dict], dict]:
    """窗口内的准入事件。**只读**：不连设备、不改库。

    与状态摘要分开取数：`detection_events` 是判定与执行的留痕，
    状态摘要读的是 `switches` / `switch_status`，两者窗口口径相同（600 秒），
    但接收方与值班组不同（§27.4）。
    """
    moment = _naive(now)
    window_start = moment - timedelta(seconds=WINDOW_SEC)
    rows = session.execute(
        select(DetectionEvent, Switch.name, Switch.ip_address)
        .outerjoin(Switch, DetectionEvent.switch_id == Switch.id)
        .where(DetectionEvent.created_at >= window_start,
               DetectionEvent.event_type.in_(ADMISSION_EVENT_TYPES))
        .order_by(DetectionEvent.id)
    ).all()
    events = []
    by_type: dict[str, int] = {}
    for event, switch_name, switch_ip in rows:
        by_type[event.event_type] = by_type.get(event.event_type, 0) + 1
        events.append({
            "event_id": int(event.id),
            "type": event.event_type,
            "severity": event.severity,
            "switch_id": event.switch_id,
            "switch_name": switch_name,
            "switch_ip": switch_ip,
            "port_ifindex": event.port_ifindex,
            "port_name": event.port_name,
            "mac": event.mac_address,
            "detail": (event.detail or "")[:500],
            "at": iso(event.created_at),
        })
    summary = {"events": len(events), "by_type": by_type, "window_sec": WINDOW_SEC}
    return events, summary


def build_admission_payload(events: list[dict], summary: dict, now: datetime) -> dict:
    return {"kind": "netpulse.admission.digest", "version": 1,
            "generated_at": iso(now), "window_sec": WINDOW_SEC,
            "summary": summary, "events": events}


def admission_dedupe_key(channel_id: int, event: dict) -> str:
    """按 `detection_events.id` 去重：每行只投一次，重跑同一窗口不会重复。"""
    return f"{ADMISSION_PREFIX}{channel_id}:{int(event['event_id'])}"


def run_admission(session: Session, *, now: datetime, keys,
                  redis=None, sender=None, sleep=time.sleep,
                  clock=None) -> dict:
    """一次准入摘要。与 `run` 同一套投递纪律：没有事件不发、Redis 不可用照发。"""
    clock = clock or _utcnow
    started = clock()
    events, summary = collect_admission_events(session, now=now)
    channels = _channels_for(session, "admission")
    if not channels:
        _record(session, status="skipped",
                message={"reason": "no_channel", "events": len(events)},
                started_at=started, finished_at=clock(),
                task_name=TASK_NAME_ADMISSION)
        return {"events": len(events), "reason": "no_channel", "channels": []}
    if not events:
        _record(session, status="skipped",
                message={"reason": "no_events", "summary": summary},
                started_at=started, finished_at=clock(),
                task_name=TASK_NAME_ADMISSION)
        return {"events": 0, "reason": "no_events", "channels": []}

    out = []
    for channel in channels:
        channel_started = clock()
        entry = {"channel_id": channel.id, "name": channel.name}
        try:
            config = alert_channels.decode_config(channel.config_json, keys)
        except Exception as exc:                  # noqa: BLE001
            entry.update(status="failed", reason="config_unreadable",
                         error=f"{type(exc).__name__}: {exc}"[:200])
            _record(session, status="failed", message=entry,
                    started_at=channel_started, finished_at=clock(),
                    task_name=TASK_NAME_ADMISSION)
            out.append(entry)
            continue

        pending, dedupe_states = [], set()
        for event in events:
            should_send, state = _claim(
                redis, admission_dedupe_key(channel.id, event))
            dedupe_states.add(state)
            if should_send:
                pending.append(event)
        entry["dedupe"] = ("degraded" if "degraded" in dedupe_states
                           else "redis" if dedupe_states == {"redis"} else "off")
        if not pending:
            entry.update(status="skipped", reason="duplicate")
            _record(session, status="skipped", message=entry,
                    started_at=channel_started, finished_at=clock(),
                    task_name=TASK_NAME_ADMISSION)
            out.append(entry)
            continue

        body = encode_body(build_admission_payload(pending, summary, now))
        result = send(config, body, sender=sender, sleep=sleep)
        entry.update(status="ok" if result["ok"] else "failed",
                     http_status=result["status"], attempts=result["attempts"],
                     elapsed_ms=result["elapsed_ms"], events=len(pending),
                     error=result["error"])
        _record(session, status=entry["status"], message=entry,
                started_at=channel_started, finished_at=clock(),
                task_name=TASK_NAME_ADMISSION)
        out.append(entry)
    return {"events": len(events), "summary": summary, "channels": out}
