"""外部接口 HMAC。覆盖方法、路径、时间戳、nonce 和原始 body。"""

import hashlib
import hmac


def canonical_bytes(method: str, path: str, timestamp: str, nonce: str, body: bytes) -> bytes:
    head = f"{method.upper()}\n{path}\n{timestamp}\n{nonce}\n".encode("utf-8")
    return head + body


def sign(secret: bytes, method: str, path: str, timestamp: str, nonce: str, body: bytes) -> str:
    digest = hmac.new(secret, canonical_bytes(method, path, timestamp, nonce, body), hashlib.sha256)
    return digest.hexdigest()
