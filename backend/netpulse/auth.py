"""人机会话和外部 Token 是两套身份。client_id 只来自 api_tokens。"""

import base64
import hashlib
import hmac
import json
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.crypto import decrypt
from netpulse.errors import ApiError, StoreDown
from netpulse.models import ApiClient, ApiToken, User
from netpulse.sign import sign

WINDOW_SEC = 300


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
    exp = epoch(now) + ttl_sec
    user_b64 = base64.urlsafe_b64encode(username.encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(master, f"{username}|{exp}".encode("utf-8"), hashlib.sha256).hexdigest()
    return f"s1.{user_b64}.{exp}.{sig}"


def read_session(token: str, master: bytes, now: datetime) -> str:
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != "s1":
        raise ApiError(401, "session")
    pad = "=" * (-len(parts[1]) % 4)
    try:
        username = base64.urlsafe_b64decode(parts[1] + pad).decode("utf-8")
        exp = int(parts[2])
    except (ValueError, UnicodeDecodeError) as exc:
        raise ApiError(401, "session") from exc
    expected = hmac.new(master, f"{username}|{exp}".encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, parts[3]):
        raise ApiError(401, "session")
    if epoch(now) > exp:
        raise ApiError(401, "session expired")
    return username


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
    if user is None or not user.is_active or not verify_password(password, user.password_hash):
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
