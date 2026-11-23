"""白名单与解除阻断的 request_fingerprint。原文不入库。"""

import hashlib

from netpulse.mac import normalize_mac


def request_fingerprint(method: str, path: str, mac: str, status: str | None = None,
                        extra: str | None = None) -> str:
    parts = [method.upper(), path, normalize_mac(mac)]
    if status is not None:
        parts.append(status.lower())
    if extra is not None:
        parts.append(extra)
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
