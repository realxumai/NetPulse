"""告警外发通道：校验、加密落库、试发（V7 §二十七）。

本模块只管「通道」这一侧——它是什么、能不能通。**发什么**在
`alert_digest` 里，两边分开是为了让 `POST /{id}/test` 只碰配置、
摘要只碰事件；混在一起时「点一下测试」就会有能力改通道状态。

**`config_json` 整块加密**（`crypto.encrypt`，主密钥同凭证那份 `master.key`）。
载荷里有三处敏感项：URL（可能带查询串 token）、Basic 口令、HMAC 密钥。
逐字段加密的代价是「将来多一个敏感键就要改表」，整块加密的代价只是
列表接口不可能给出 config（本来也不该给）。见 §27.5。
"""

from __future__ import annotations

import ipaddress
import json
import os
from datetime import datetime
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse import db
from netpulse.crypto import decrypt, encrypt
from netpulse.errors import ApiError
from netpulse.models import AlertChannel, AuditLog

CHANNEL_WEBHOOK = "webhook"
CHANNEL_TYPES = (CHANNEL_WEBHOOK,)
ALLOWED_METHODS = ("POST", "PUT")
MAX_NAME = 192
MAX_URL = 1024
MAX_HEADER_VALUE = 512
MAX_SECRET = 256
MAX_AUTH_PART = 256

# 这四项由发送端自己决定，**不许被通道配置覆盖**：
# 覆盖 `X-NetPulse-Signature` 会让签名失效，覆盖 `Content-Length` 会直接把 body 截断。
# 拒绝而不是静默忽略——静默忽略会出现「配置里写着这个头，实际发出去的是另一个」。
RESERVED_HEADERS = ("content-type", "content-length", "user-agent", "x-netpulse-signature")

# 请求体里允许出现的键。多出来的键一律 400（`immutable_field` / `unknown_field`），
# 理由同 `PUT` 那条：静默忽略等于让调用方以为改成功了。
CONFIG_FIELDS = ("url", "method", "headers", "auth", "secret")

#: 通道订阅的摘要种类（2026-11-19 P5，sql/dm8/028）。
#: **默认只订阅 `device_status`**：准入摘要（未授权 / 隔离 / 升级）与状态摘要
#: 混在一条 Webhook 里会让接收端无法按值班组分流；改成显式订阅。
KINDS = ("device_status", "admission")
DEFAULT_KINDS = ("device_status",)


def kinds_of(row) -> tuple[str, ...]:
    raw = getattr(row, "kinds", None)
    parts = [part.strip() for part in (raw or "").split(",") if part.strip()]
    chosen = tuple(kind for kind in parts if kind in KINDS)
    return chosen or DEFAULT_KINDS


def _kinds(value) -> tuple[str, ...]:
    """请求体里的 `kinds`：字符串（逗号分隔）或数组。空 / 非法一律 400，
    不静默补默认值——「这条通道订没订准入」是运维要能确信的事。"""
    if value is None:
        return DEFAULT_KINDS
    parts = value.split(",") if isinstance(value, str) else value
    if not isinstance(parts, (list, tuple)):
        raise ApiError(400, "kinds")
    chosen = []
    for part in parts:
        name = str(part).strip()
        if name not in KINDS or name in chosen:
            raise ApiError(400, "kinds", {"allowed": list(KINDS)})
        chosen.append(name)
    if not chosen:
        raise ApiError(400, "kinds", {"allowed": list(KINDS)})
    return tuple(sorted(chosen))


def _check_webhook_target(parts) -> None:
    """webhook 目标主机判据（2026-11-05 B2-3，H-07）。

    **与交换机登记的判据刻意不同**：纳管的 77 台全是内网地址，所以交换机侧
    不禁止私网；webhook 是「服务端把事件 POST 到一个 URL」，默认禁止任何
    loopback / link-local（含 169.254.169.254 元数据服务）/ 私网 / 保留段，
    避免登录者借配置通道去打本机 Redis 或云元数据。

    现场告警平台若确实在内网，用 `NETPULSE_WEBHOOK_ALLOW_CIDRS`（逗号分隔）
    显式放行；默认不认任何内网地址。**域名不做静态解析**：DNS rebinding
    属残余风险，需靠出网防火墙 / 代理白名单兜底（见 CHANGELOG）。
    """
    host = parts.hostname
    if not host:
        raise ApiError(400, "url")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        # `127.1` / `2130706433` / `0x7f000001` / `0177.0.0.1` 这类非标准
        # IPv4 字面量 `ipaddress` 不认，但 libc / urllib 会解析成回环地址：
        # 当域名放行等于把内网拒绝规则整体绕过（§30.27）。
        try:
            import socket
            packed = socket.inet_aton(host)
        except OSError:
            return  # 真域名：静态判断不了解析结果
        addr = ipaddress.ip_address(packed)
    cidrs = [part.strip() for part in
             os.environ.get("NETPULSE_WEBHOOK_ALLOW_CIDRS", "").split(",") if part.strip()]
    for cidr in cidrs:
        try:
            if addr in ipaddress.ip_network(cidr, strict=False):
                return
        except ValueError:
            continue
    if (addr.is_loopback or addr.is_link_local or addr.is_multicast
            or addr.is_reserved or addr.is_unspecified or addr.is_private):
        raise ApiError(400, "url_target")


def _text(value, field: str, *, limit: int, required: bool = True) -> str | None:
    if value is None:
        if required:
            raise ApiError(400, field)
        return None
    if not isinstance(value, str):
        raise ApiError(400, field)
    value = value.strip()
    if required and not value:
        raise ApiError(400, field)
    if len(value) > limit:
        raise ApiError(400, field)
    return value or None


def normalize_config(body: dict) -> dict:
    """把请求体收成一份**唯一形状**的配置。校验全在这里，别散到调用方。"""
    if not isinstance(body, dict):
        raise ApiError(400, "config")
    extra = set(body) - set(CONFIG_FIELDS) - {"name", "channel_type", "enabled", "kinds"}
    if extra:
        raise ApiError(400, "unknown_field", {"fields": sorted(extra)})

    url = _text(body.get("url"), "url", limit=MAX_URL)
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ApiError(400, "url")
    if "@" in parts.netloc:
        # `https://user:pw@host/` 会被 urlopen 当成 Basic 凭据发出去，
        # 而列表接口按 `netloc` 回显主机——口令就会随手出现在页面上。
        raise ApiError(400, "url_userinfo")
    _check_webhook_target(parts)  # 2026-11-05 B2-3：SSRF 目标校验

    method = (_text(body.get("method"), "method", limit=10, required=False) or "POST").upper()
    if method not in ALLOWED_METHODS:
        raise ApiError(400, "method")

    raw_headers = body.get("headers") or {}
    if not isinstance(raw_headers, dict):
        raise ApiError(400, "headers")
    headers: dict[str, str] = {}
    for key, value in raw_headers.items():
        if not isinstance(key, str) or not key.strip():
            raise ApiError(400, "headers")
        if key.strip().lower() in RESERVED_HEADERS:
            raise ApiError(400, "header_reserved", {"header": key.strip()})
        headers[key.strip()] = _text(value, "headers", limit=MAX_HEADER_VALUE)
    if len(headers) > 20:
        raise ApiError(400, "headers")

    auth = body.get("auth")
    if auth is not None:
        if not isinstance(auth, dict):
            raise ApiError(400, "auth")
        auth = {
            "username": _text(auth.get("username"), "auth", limit=MAX_AUTH_PART),
            "password": _text(auth.get("password"), "auth", limit=MAX_AUTH_PART,
                             required=False) or "",
        }

    secret = _text(body.get("secret"), "secret", limit=MAX_SECRET, required=False)

    return {"url": url, "method": method, "headers": headers,
            "auth": auth, "secret": secret}


def encode_config(config: dict, keys) -> str:
    return encrypt(keys, json.dumps(config, ensure_ascii=False, sort_keys=True))


def decode_config(token: str | None, keys) -> dict:
    if not token:
        raise ValueError("empty config")
    return json.loads(decrypt(keys, token))


def url_host(url: str) -> str | None:
    """只回 `scheme://host:port`。**path 与查询串不回显**——那里常带 token。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def public_view(row: AlertChannel, keys) -> dict:
    """列表 / 详情形状。**永不返回明文或密文。**

    解不开时**不抛**：一条通道的密文坏了（换了 `master.key`、被手工改过），
    不该让整张列表打不开——那样运维连「哪些通道是好的」都看不到。
    坏通道给 `config_error` 一个非空的错误类型名，与「没配通道」区分（§27.8）。
    """
    view = {
        "id": row.id,
        "name": row.name,
        "channel_type": row.channel_type,
        "enabled": bool(row.enabled),
        "kinds": list(kinds_of(row)),
        "created_at": db.iso(row.created_at),
        "url_host": None,
        "has_auth": False,
        "has_secret": False,
        "config_error": None,
    }
    try:
        config = decode_config(row.config_json, keys)
    except Exception as exc:                      # noqa: BLE001
        # 只给类型名：异常原文可能带解密后的配置片段或密文字节（§30.27）。
        view["config_error"] = type(exc).__name__
        return view
    view["url_host"] = url_host(config.get("url") or "")
    view["has_auth"] = bool(config.get("auth"))
    view["has_secret"] = bool(config.get("secret"))
    return view


def list_channels(session: Session, keys) -> list[dict]:
    rows = session.scalars(select(AlertChannel).order_by(AlertChannel.id)).all()
    return [public_view(row, keys) for row in rows]


def enabled_channels(session: Session) -> list[AlertChannel]:
    """`enabled` 用 `== True` 而不是 `is_(True)`：达梦上 `is_()` 会编译成 `IS 1`
    并报 `[CODE:-2007]`（AGENTS.md）。"""
    return list(session.scalars(
        select(AlertChannel).where(AlertChannel.enabled == True).order_by(AlertChannel.id)  # noqa: E712
    ))


def create_channel(session: Session, *, operator: str, body: dict, keys,
                   now: datetime, ip_source: str | None) -> dict:
    name = _text(body.get("name"), "name", limit=MAX_NAME)
    channel_type = _text(body.get("channel_type"), "channel_type", limit=20,
                         required=False) or CHANNEL_WEBHOOK
    if channel_type not in CHANNEL_TYPES:
        raise ApiError(400, "channel_type")
    enabled = body.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ApiError(400, "enabled")
    kinds = _kinds(body.get("kinds"))

    config = normalize_config(body)
    row = AlertChannel(
        name=name,
        channel_type=channel_type,
        config_json=encode_config(config, keys),
        enabled=enabled,
        kinds=",".join(kinds),
        created_at=now,
    )
    session.add(row)
    session.flush()
    session.add(AuditLog(
        username=operator,
        action="alert_channel.create",
        target_type="alert_channel",
        target_id=str(row.id)[:64],
        # 审计里**只记形状**：主机名与头名，不记口令、密钥与 path。
        detail=json.dumps({"name": name, "channel_type": channel_type,
                           "url_host": url_host(config["url"]),
                           "headers": sorted(config["headers"]),
                           "has_auth": bool(config["auth"]),
                           "has_secret": bool(config["secret"]),
                           "enabled": enabled, "kinds": list(kinds)},
                          ensure_ascii=False),
        ip_source=ip_source,
        created_at=now,
    ))
    session.flush()
    return public_view(row, keys)


def update_channel(session: Session, *, operator: str, channel_id: int, body: dict,
                   now: datetime, ip_source: str | None, keys) -> dict:
    """只改 `name` / `enabled` / `kinds`。

    **不允许改 config**：换 URL 或换口令等于重新建一条，要重新走一次审计留痕。
    多出来的键一律 `400 immutable_field`——静默忽略会让调用方以为改成功了。
    二期若要支持，必须带 revision 语义（同 §7.6 的档案口径）。
    `kinds` 不是配置（不含凭据，只决定往这条通道发哪一类摘要），所以允许原地改。
    """
    row = session.get(AlertChannel, channel_id)
    if row is None:
        raise ApiError(404, "alert_channel")
    extra = set(body) - {"name", "enabled", "kinds"}
    if extra:
        raise ApiError(400, "immutable_field", {"fields": sorted(extra)})
    changed = {}
    if "name" in body:
        row.name = _text(body.get("name"), "name", limit=MAX_NAME)
        changed["name"] = row.name
    if "enabled" in body:
        if not isinstance(body.get("enabled"), bool):
            raise ApiError(400, "enabled")
        row.enabled = body["enabled"]
        changed["enabled"] = row.enabled
    if "kinds" in body:
        row.kinds = ",".join(_kinds(body.get("kinds")))
        changed["kinds"] = list(kinds_of(row))
    if not changed:
        raise ApiError(400, "nothing_changed")
    session.add(AuditLog(
        username=operator,
        action="alert_channel.update",
        target_type="alert_channel",
        target_id=str(row.id)[:64],
        detail=json.dumps(changed, ensure_ascii=False),
        ip_source=ip_source,
        created_at=now,
    ))
    session.flush()
    return public_view(row, keys)


def test_channel(session: Session, *, operator: str, channel_id: int, keys,
                 now: datetime, ip_source: str | None, note: str | None = None,
                 sender=None) -> dict:
    """用**库里那份配置**试发一条（SolarWinds Simulate 的语义，§27.6）。

    验的是「这条通道现在能不能通」，不是「刚敲的这份能不能通」——所以请求体
    只允许带一个展示用的 `note`，没有任何配置字段。**不写 `task_runs`、
    不改任何配置**，只写审计：试发不是一次投递，混进投递记录会让
    「这个通道上次成功是什么时候」变成一个猜不透的数。
    """
    from netpulse import alert_digest

    row = session.get(AlertChannel, channel_id)
    if row is None:
        raise ApiError(404, "alert_channel")
    try:
        config = decode_config(row.config_json, keys)
    except Exception as exc:                      # noqa: BLE001
        raise ApiError(409, "config_unreadable",
                       {"detail": type(exc).__name__}) from None

    payload = alert_digest.sample_payload(now, note=note)
    body = alert_digest.encode_body(payload)
    result = alert_digest.send(config, body, sender=sender)
    session.add(AuditLog(
        username=operator,
        action="alert_channel.test",
        target_type="alert_channel",
        target_id=str(row.id)[:64],
        detail=json.dumps({"ok": result["ok"], "status": result["status"],
                           "attempts": result["attempts"]}, ensure_ascii=False),
        ip_source=ip_source,
        created_at=now,
    ))
    session.flush()
    return result
