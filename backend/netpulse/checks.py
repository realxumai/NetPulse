"""按字符数卡住人可读字段。列宽是字节，达梦这台实例按字节计。"""

from netpulse.errors import ApiError

CHAR_CAP = {
    "device_name": 100,
    "name": 100,
    "department": 50,
    "owner": 50,
    "device_type": 50,
    "port_name": 64,
    "username": 50,
}


def require_chars(field: str, value: str | None) -> None:
    if value is None:
        return
    cap = CHAR_CAP[field]
    if len(value) > cap:
        raise ApiError(400, field)
