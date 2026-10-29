"""把 checks.py 里三处「两清单固件串完全相同 / 同样的 8 条」的过时说法改成与代码一致的口径。

只动注释，不动任何常量与逻辑；同时修掉两处 `\t`est/ （TAB 吞掉了 t）。
"""
import io
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PATH = "/opt/test/NetPulse/backend/netpulse/checks.py"
src = io.open(PATH, encoding="utf-8", newline="").read()
assert "\r\n" not in src, "文件里有 CRLF，先查清楚再改"

PAIRS = [
    (
        "# 白名单的 8 个固件串从 \test/2026-10-21-firmware-whitelist/results.json 取（它们与\n"
        "# SHUTDOWN_TESTED_FIRMWARES **固件串完全相同**），预检设计与实测证据在 V7 §15.9.2。\n",
        "# 白名单的 8 个固件串从 test/2026-10-21-firmware-whitelist/results.json 取，**就取那 8 条**。\n"
        "# **别再照抄「与 SHUTDOWN_TESTED_FIRMWARES 固件串完全相同」**：隔离清单随退场冻结在 8 条，\n"
        "# 而 SHUTDOWN_TESTED_FIRMWARES 2026-10-27 起是 9 条（多一条 V200R024C00SPC500，只在 .27 那台上实测过\n"
        "# **shutdown**，隔离预检在那台上一次都没跑过）。抄 9 条等于把没有证据的能力写进白名单。\n"
        "# 预检设计与实测证据在 V7 §15.9.2，两清单分叉的理由见 V7 §5.2 恢复条件 ③。\n",
    ),
    (
        "# **删掉的是代码，不是证据：证据在 \test/ 与 V7 里，删干净就再也拼不回来。",
        "# **删掉的是代码，不是证据：证据在 test/ 与 V7 里，删干净就再也拼不回来。",
    ),
    (
        "# 所以两个清单现在有同样的 8 条。§15.9.1 的逐条对照见 V7。\n",
        "# 2026-10-21 退场时两个清单同以 8 条入册。**现在不相同了**：本清单 2026-10-27 起为 9 条，\n"
        "# 隔离清单冻结在 8 条。§15.9.1 的逐条对照见 V7。\n",
    ),
    (
        "# 已覆盖 8 种固件（71/77 台）。接口、界面与引擎都只认 `alert` / `shutdown`——\n",
        "# 已覆盖 8 种固件（71/77 台；**2026-10-27 起本清单是 9 条，覆盖台数不变**，\n"
        "# 见上面「2026-10-27 扩充 1 条」那段注释）。接口、界面与引擎都只认 `alert` / `shutdown`——\n",
    ),
]

for old, new in PAIRS:
    count = src.count(old)
    assert count == 1, (count, old[:60])
    src = src.replace(old, new)

assert "SHUTDOWN_TESTED_FIRMWARES **固件串完全相同**" not in src
io.open(PATH, "w", encoding="utf-8", newline="").write(src)
print("done")
