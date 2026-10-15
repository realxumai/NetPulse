"""试 LLDP 乱码值能被哪种编码解回去——**只为取证，不定解码策略**。

背景：A6（2026-10-14）发现未纳管设备的 `lldpRemSysName` 是乱码
`å\xad\x9dæ\x84\x9fè¾¹ç\x95\x8cNSG`，当时写「解码策略待定，本轮不自行拍板」。
2026-10-15 的核对里发现：**`lldpRemPortId`（列 7）也出现乱码**
（`\x00+g\xcf$R` / `` `\xcf\x84\x83\x08j `` / `4syj)g`），
所以这不只是 sysName 一列的事。

本脚本对每一批乱码值试 utf-8 / gbk / gb18030 / big5 / shift_jis，
**结论是「哪些被排除」，不是「该用哪个」**——
判据必须可证伪：只有当某个编码能把全部乱码值解成可打印的中文、且别的都解不通时，
才有资格谈采用；而「解得通」本身不等于「解对了」。

纯本地计算，不连设备。
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
A6 = ROOT / "test" / "2026-10-14-a-class-test-plan" / "a6_lldp_verify.json"

CANDIDATES = ("utf-8", "gbk", "gb18030", "big5", "shift_jis", "cp1252")
# 明确的接口名形态，用来当「这一行本来就是好的」对照组。
PORT_NAME = __import__("re").compile(r"^[A-Za-z][\w.-]*\d+/\d+/\d+$")


def looks_like_name(value: str) -> bool:
    return bool(PORT_NAME.match(value))


def try_all(value: str) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for codec in CANDIDATES:
        try:
            out[codec] = value.encode("latin-1").decode(codec)
        except (UnicodeEncodeError, UnicodeDecodeError, LookupError):
            out[codec] = None
    return out


def printable(text: str | None) -> bool:
    if text is None:
        return False
    return all(ch.isprintable() or ch in "\t" for ch in text) and any(
        "\u4e00" <= ch <= "\u9fff" for ch in text)


def main() -> int:
    data = json.loads(io.open(A6, encoding="utf-8").read())
    suspect: dict[str, list[str]] = {}
    good: list[str] = []
    for switch_id, switch in data["per_switch"].items():
        for oid, value in switch.get("7", {}).get("sample", []):
            if looks_like_name(value):
                good.append(value)
                continue
            suspect.setdefault(switch_id, []).append(value)

    print(f"列 7 取样：接口名形态 {len(good)} 条，疑似乱码 "
          f"{sum(len(v) for v in suspect.values())} 条\n")
    for switch_id, values in suspect.items():
        for value in values:
            print(f"  [{switch_id}] {value!r}")
            for codec, decoded in try_all(value).items():
                mark = "✔ 可解成中文" if printable(decoded) else "✘"
                print(f"      {mark} {codec:<10} {decoded!r}")

    print("\n=== 汇总 ===")
    for codec in CANDIDATES:
        ok = sum(1 for values in suspect.values() for v in values
                 if printable(try_all(v)[codec]))
        total = sum(len(v) for v in suspect.values())
        print(f"  {codec:<10} {ok}/{total} 条能解出中文")

    print("\n**本脚本不下结论。** 「某个编码能解通」只说明它不是被排除的那个；")
    print("设备到底用 UTF-8 还是 GBK 上报，要靠更多样本或现场比对才能定——")
    print("A6 已经写过「解码策略待定，本轮不自行拍板」，这里维持同一口径。")
    return 0


if __name__ == "__main__":
    sys.exit(main())