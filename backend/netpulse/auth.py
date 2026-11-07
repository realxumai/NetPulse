"""人机会话和外部 Token 是两套身份。client_id 只来自 api_tokens。"""

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.crypto import decrypt
from netpulse.errors import ApiError, StoreDown
from netpulse.models import ApiClient, ApiToken, User
from netpulse.sign import sign

WINDOW_SEC = 300

#: 2026-11-05 B2-2：会话撤销黑名单。`jti` 随 token 一起签名，服务端按它撤销。
REVOKED_KEY = "netpulse:session:revoked:{jti}"
_LOG = logging.getLogger(__name__)

#: 2026-11-05 B0-6：用户不存在 / 已停用时也跑一次**同轮数**的 PBKDF2，
#: 避免「查不到用户」比「口令错」快约 50ms 被用来枚举用户名。
#: 固定 200000 轮、与 hash_password 默认值一致；这个哈希不对应任何真实口令。
DUMMY_HASH = "pbkdf2_sha256$200000$0000000000000000$" + "0" * 64


def epoch(now: datetime) -> int:
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return int(now.timestamp())


def hash_password(password: str, *, iterations: int = 200_000) -> str:
    salt = os.urandom(8).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, rounds, salt, digest = stored.split("$", 3)
    except ValueError:
        return False
    if scheme != "pbkdf2_sha256":
        return False
    check = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(rounds)).hex()
    return hmac.compare_digest(check, digest)


def token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# 外部 Token 能申请的 scope。**清单外一律 400，不静默丢弃**——
# 丢掉一个写权限名字，调用方会以为申请到了，实际每次 403。
ALLOWED_SCOPES = frozenset({
    "whitelist:write",     # 开通 / 停用白名单（§8.5）
    "device:read",         # 按 MAC 查台账（§8.3）
    "block:write",         # 解除阻断（§8.6；接口尚未实现）
    "ops:trunk-vlan",      # §二十一 的上联 trunk 追加
    "ops:trap-target",     # §21.6 trap destination 下发（B3；本期只 trap 形态）
    "policy:write",        # 高风险写（§8.1）
    "credential:write",    # 高风险写，范围见 §7.6.8
})


def parse_scopes(raw) -> list[str]:
    """接受 list 或逗号串，返回去重排序后的列表。未知值抛 `400 scopes`。"""
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(part).strip() for part in raw if str(part).strip()]
    else:
        raise ApiError(400, "scopes")
    unknown = {item for item in items if item not in ALLOWED_SCOPES}
    if unknown:
        raise ApiError(400, "scopes")
    return sorted(set(items))


def require_scope(scopes, scope: str) -> None:
    if scope not in scopes:
        raise ApiError(403, "scope")


def issue_session(username: str, master: bytes, now: datetime, ttl_sec: int = 3600) -> str:
    """签发 5 段 token：`s1.<user>.<exp>.<jti>.<sig>`（2026-11-05 B2-2）。

    `jti` 纳入 HMAC，服务端才能按它撤销单个会话。**旧 4 段 token 一律不兼容**：
    部署本改动必须在维护窗口重启 api 并通知全员重新登录。
    """
    exp = epoch(now) + ttl_sec
    jti = secrets.token_urlsafe(16)
    user_b64 = base64.urlsafe_b64encode(username.encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(master, f"{username}|{exp}|{jti}".encode("utf-8"), hashlib.sha256).hexdigest()
    return f"s1.{user_b64}.{exp}.{jti}.{sig}"


def _revoked(jti: str) -> bool:
    """查撤销黑名单。

    **读失败要 fail-closed**（拒绝会话）：否则攻击者只要让 Redis 不可用就能
    绕过撤销。没有 Redis 客户端的离线单测环境仍按「无撤销能力」放行，
    生产部署里 `redis_client()` 不会返回 None。
    """
    from netpulse.host_lock import redis_client

    client = redis_client()
    if client is None:
        return False
    try:
        return bool(client.get(REVOKED_KEY.format(jti=jti)))
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("session revocation lookup failed: %s", exc.__class__.__name__)
        return True


def session_parts(token: str, master: bytes, now: datetime) -> tuple[str, int, str]:
    """校验签名、过期与撤销，返回 `(username, exp, jti)`。"""
    parts = token.split(".")
    if len(parts) != 5 or parts[0] != "s1":
        raise ApiError(401, "session")
    pad = "=" * (-len(parts[1]) % 4)
    try:
        username = base64.urlsafe_b64decode(parts[1] + pad).decode("utf-8")
        exp = int(parts[2])
        jti = parts[3]
    except (ValueError, UnicodeDecodeError) as exc:
        raise ApiError(401, "session") from exc
    if not jti:
        raise ApiError(401, "session")
    expected = hmac.new(master, f"{username}|{exp}|{jti}".encode("utf-8"),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, parts[4]):
        raise ApiError(401, "session")
    if epoch(now) > exp:
        raise ApiError(401, "session expired")
    if _revoked(jti):
        raise ApiError(401, "session revoked")
    return username, exp, jti


def read_session(token: str, master: bytes, now: datetime) -> str:
    """保持原签名：70 条老路由逐条调它，不能靠改签名来接线撤销。"""
    return session_parts(token, master, now)[0]


def revoke_session(jti: str, exp: int, now: datetime, *, client=None) -> None:
    """把 `jti` 拉黑到它本来的过期时刻为止。**写失败必须拒绝**（V7 §2.4）。"""
    from netpulse.host_lock import redis_client

    target = client if client is not None else redis_client()
    if target is None:
        raise ApiError(503, "session_store_unavailable")
    ttl = max(1, exp - epoch(now))
    try:
        target.set(REVOKED_KEY.format(jti=jti), "1", ex=ttl)
    except Exception as exc:  # noqa: BLE001
        raise ApiError(503, "session_store_unavailable") from exc


def _header(headers: dict, name: str) -> str | None:
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return None


def verify_hmac(secret: bytes, method: str, path: str, headers: dict, body: bytes, now: datetime, nonce_store, client_id: int) -> None:
    timestamp = _header(headers, "X-Timestamp")
    nonce = _header(headers, "X-Nonce")
    signature = _header(headers, "X-Signature")
    if not timestamp or not nonce or not signature:
        raise ApiError(401, "signature")
    try:
        stamp = int(timestamp)
    except ValueError as exc:
        raise ApiError(401, "timestamp") from exc
    if abs(epoch(now) - stamp) > WINDOW_SEC:
        raise ApiError(401, "timestamp")
    expected = sign(secret, method, path, timestamp, nonce, body)
    if not hmac.compare_digest(expected, signature.lower()):
        raise ApiError(401, "signature")
    try:
        fresh = nonce_store.claim(client_id, nonce)
    except StoreDown:
        raise
    if not fresh:
        raise ApiError(401, "nonce")


def login(session: Session, username: str, password: str, master: bytes, now: datetime) -> str:
    user = session.scalars(select(User).where(User.username == username)).one_or_none()
    if user is None or not user.is_active:
        verify_password(password, DUMMY_HASH)
        raise ApiError(401, "login")
    if not verify_password(password, user.password_hash):
        raise ApiError(401, "login")
    return issue_session(username, master, now)


def user_from_session(session: Session, token: str, master: bytes, now: datetime) -> User:
    username = read_session(token, master, now)
    user = session.scalars(select(User).where(User.username == username)).one_or_none()
    if user is None or not user.is_active:
        raise ApiError(401, "session")
    return user


def principal_from_token(session: Session, raw_token: str, keys, now: datetime):
    """返回 `(client, hmac_secret, scopes)`。

    **scopes 与 Token 一起从库里取**，不接受请求体自报（§8.1「身份不可自报」）。
    """
    row = session.scalars(select(ApiToken).where(ApiToken.token_hash == token_hash(raw_token))).one_or_none()
    if row is None or not row.is_active:
        raise ApiError(401, "token")
    if row.expires_at is not None and row.expires_at < now:
        raise ApiError(401, "token expired")
    client = session.get(ApiClient, row.client_id)
    if client is None:
        raise ApiError(401, "token")
    secret = decrypt(keys, row.hmac_secret_encrypted).encode("utf-8")
    scopes = frozenset(part.strip() for part in (row.scopes or "").split(",") if part.strip())
    return client, secret, scopes


def bearer(headers: dict) -> str:
    raw = _header(headers, "Authorization") or ""
    if not raw.startswith("Bearer "):
        raise ApiError(401, "bearer")
    token = raw[7:].strip()
    if not token:
        raise ApiError(401, "bearer")
    return token


def parse_json(raw: bytes) -> dict:
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError(400, "json") from exc
    if not isinstance(body, dict):
        raise ApiError(400, "json")
    return body


def parse_optional_json(raw: bytes) -> dict:
    """body 为空时返回空字典。

    停用与 resolve 这类接口的参数都可省略，客户端不带 body 直接 POST 不该拿到 400 json。
    """
    if not raw or not raw.strip():
        return {}
    return parse_json(raw)


def idem_key(body_key: str | None, headers: dict) -> str:
    if not body_key or len(body_key) > 64:
        raise ApiError(400, "approval_ticket_id")
    header = _header(headers, "Idempotency-Key")
    if header is not None and header != body_key:
        raise ApiError(400, "Idempotency-Key")
    return body_key


def expires_in_seven_days(now: datetime) -> datetime:
    return now + timedelta(days=7)
