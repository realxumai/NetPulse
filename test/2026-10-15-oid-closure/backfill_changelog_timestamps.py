"""回填 CHANGELOG 里 2026-10-15 早间那几条**编造的时间戳**。

**为什么要专门写脚本**：我先写进 CHANGELOG 的 `11:06:33` / `10:41:15` / `10:18:53`
三条都**晚于当时系统时钟**（`Get-Date` 读到 10:10），即**根本没取时钟就填了数**。
AGENTS.md 写明「取时间用 `Get-Date`」，回填时「用文件的 `LastWriteTime` 而不是估算时间，
避免编造」。所以这三条按各自条目所述改动的**文件写入时刻**回填，并在条目里标出回填依据。

只改时间戳前缀与两处已过时的正文（原文已落盘），不碰其余内容。
**按 LF 读写**（`.NET` 的写文本方法在 Windows 上默认 CRLF，AGENTS.md 明令禁止）。
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parents[2] / "CHANGELOG.md"

# (原时间戳, 回填时间戳, 回填依据)
BACKFILL = [
    ("2026-10-15 11:06:33", "2026-10-15 09:53:19",
     "`probe_lldp_encoding.py` 的写入时刻"),
    ("2026-10-15 10:41:15", "2026-10-15 10:04:28",
     "`check_oid_sources.py` 的写入时刻"),
    ("2026-10-15 10:18:53", "2026-10-15 09:36:53",
     "`sql/dm8/002_legacy_fk.sql` 的写入时刻"),
]

# 那条「原文文件仍然没拿到」已经被当晚取到原文推翻，改为指向新条目。
SUPERSEDED = """- **{ts}** **原文文件仍然没拿到，说明白就不含糊。** 本机网络不通
  （`raw.githubusercontent.com` 无法解析），`pysnmp` 自带的 MIB 集合里也没有 LLDP-MIB，
  **所以 `vendor/mibs` 里依然没有 LLDP-MIB 原文，PySNMP 仍加载不了它**——
  核实的是**列号**，不是「本地有原文」。检查器（`check_oid_sources.py`）里那三条 LLDP
  **仍留在例外表**，理由已从「完全无从核对」更新为「列号已与标准交叉印证，但原文文件仍缺」。"""

SUPERSEDED_NEW = """- **{ts}** **当时写的是「原文文件仍然没拿到」——这条当晚就被推翻，见下一节。**
  保留原判断是为了留痕：当时试过 `raw.githubusercontent.com`（无法解析）与 `pysnmp`
  自带的 MIB 集合（没有 LLDP-MIB），**只有这两条依据就说「取不到」，是不够的**——
  实际上 `www.ieee802.org` 一直是通的，**没试到它就下结论，属于把「我没找到」写成「不存在」**。"""


def main() -> int:
    text = io.open(CHANGELOG, encoding="utf-8", newline="").read()
    before = text

    for old, new, basis in BACKFILL:
        marker = f"**{old}**"
        count = text.count(marker)
        if not count:
            print(f"  跳过 {old}：未找到")
            continue
        text = text.replace(marker, f"**{new}**（时间戳回填：按{basis}）")
        print(f"  {old} → {new}  ×{count}")

    for old, new, _basis in BACKFILL:
        text = text.replace(
            SUPERSEDED.format(ts=f"**{new}**（时间戳回填）"),
            SUPERSEDED_NEW.format(ts=f"**{new}**（时间戳回填）"))

    if text == before:
        print("没有改动，检查匹配条件")
        return 1
    io.open(CHANGELOG, "w", encoding="utf-8", newline="\n").write(text)
    print("已写回（LF）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
