"""INFORM 接收端该用哪一个 engineID。回环实测：不传收得到，传错收不到。"""

from __future__ import annotations


def inform_engine_ok(supplied: bytes | None, local_engine: bytes) -> bool:
    """`supplied is None` 表示沿用接收端自己的 engineID。

    传了一个和本地不同的值，本地化密钥对不上，报文会被丢掉。
    这不是「engineID 可以随便填」。
    """
    if not local_engine:
        return False
    if supplied is None:
        return True
    return supplied == local_engine
