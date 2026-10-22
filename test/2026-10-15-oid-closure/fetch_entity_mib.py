"""把 RFC 4133 的 ENTITY-MIB 正文抽进 `vendor/mibs/huawei/ENTITY-MIB`。

## 为什么补它

2026-10-22 给 `switches` 加整机序列号列（`serial_number`），取值来源是
ENTITY-MIB（RFC 4133）的 `entPhysicalSerialNum`。`checks.py` 里新增了四个 OID
常量（descr / containedIn / class / serial），而 `backend/tests/test_oid_sources.py`
的闭包纪律是：**产品用到的每个 OID，要么能在 `vendor/mibs` 原文里逐字找到，
要么在 KNOWN_UNDOCUMENTED 里写清为什么没有原文**。

四个 OID 都是 IETF 标准 MIB，**有原文**——照 2026-10-15 补 IF-MIB / LLDP-MIB 的
先例落盘，而不是往例外表里登记。登记例外适合 56813 那种**真没有公开 MIB** 的私有子树；
对有原文的标准 MIB 登记例外，等于把「可核」降级成「大概可核」。

## 抽取方式（与 IF-MIB 完全同一条路径）

- 从 `https://www.rfc-editor.org/rfc/rfc4133.txt` 取 RFC 正文（纯文本，不是 base64）；
- 找 `ENTITY-MIB DEFINITIONS ::= BEGIN` 到闭合 `END` 的模块段；
- **只剔除 RFC 分页页眉页脚两类行**（复用 `fetch_ietf_mibs.strip_page_furniture`，
  正则泛化、剔除形态逐条打印），其余逐行原样保留，不做任何空白折叠；
- 不往文件里加头部注释，出处记在 `vendor/mibs/README.md` 的来源表里。

RFC 全文的字节数与 sha256 一并打印，任何人重跑都能得到同一份文件。
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_ietf_mibs import (  # noqa: E402
    MIB_DIR,
    check_shape,
    fetch,
    sha256,
    strip_page_furniture,
)

RFC_URL = "https://www.rfc-editor.org/rfc/rfc4133.txt"
RFC_NO = 4133
NAME = "ENTITY-MIB"


def main() -> int:
    MIB_DIR.mkdir(parents=True, exist_ok=True)
    print(f"=== 从 RFC {RFC_NO} 正文抽出 {NAME}（只剔除分页页眉页脚）===")
    data = fetch(RFC_URL)
    print(f"  RFC {RFC_NO} 全文 {len(data)} 字节 / sha256 {sha256(data)[:16]}…")
    lines = data.decode("utf-8", errors="replace").splitlines()
    start = next((i for i, ln in enumerate(lines)
                  if ln.strip().startswith(f"{NAME} DEFINITIONS")), None)
    if start is None:
        raise SystemExit(f"RFC {RFC_NO} 里找不到 {NAME} 的模块首行")
    end = next((i for i in range(start, len(lines)) if lines[i].strip() == "END"), None)
    if end is None:
        raise SystemExit(f"{NAME} 在 RFC {RFC_NO} 里没有闭合的 END")
    kept, dropped_shapes = strip_page_furniture(lines[start:end + 1])
    module = ("\n".join(kept) + "\n").encode("utf-8")
    check_shape(NAME, module)
    target = MIB_DIR / NAME
    target.write_bytes(module)
    dropped = end + 1 - start + 1 - len(kept)
    print(f"  {NAME:<36} {len(module):>6} 字节  sha256 {sha256(module)[:16]}…")
    print(f"      源：RFC {RFC_NO}（{len(data)} 字节）"
          f"　剔除 {dropped} 行分页产物，命中 {len(dropped_shapes)} 种形态：")
    for shape in dropped_shapes:
        print(f"      · {shape.strip()!r}")
    print(f"\n落盘 {target.relative_to(Path(__file__).resolve().parents[2]).as_posix()}")
    print("接下来：`make_mib_manifest.py --write` 登记清单（合法新增，"
          "来源记 README、CHANGELOG 已记）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
