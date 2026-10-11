"""凭证用 Fernet。多个密钥时只用第一个加密，解密按顺序尝试。"""

from cryptography.fernet import Fernet, InvalidToken


def load_keys(raw: str) -> list[Fernet]:
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    if not parts:
        raise ValueError("APP_MASTER_KEY")
    return [Fernet(part.encode("ascii")) for part in parts]


def encrypt(keys: list[Fernet], plain: str) -> str:
    return keys[0].encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt(keys: list[Fernet], token: str) -> str:
    last = None
    for key in keys:
        try:
            return key.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            last = exc
    raise last
