"""MAC 入口归一化。连字符和点分都先转成小写冒号，再入库。"""

import re

_HEX = re.compile(r"^[0-9a-f]{12}$")


def normalize_mac(value: str) -> str:
    text = value.strip().lower().replace("-", "").replace(":", "").replace(".", "")
    if not _HEX.fullmatch(text):
        raise ValueError("invalid mac")
    return ":".join(text[i : i + 2] for i in range(0, 12, 2))
