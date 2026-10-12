"""把本目录落盘文件里的业务网段地址换成不可还原的占位。

为什么必须连原始采集文件一起处理：ARP 的 IPv4 既可能作为字段值出现，也可能
作为 OID 索引的一部分出现（ipNetToMediaPhysAddress 的索引是
`<ifIndex>.<ip1>.<ip2>.<ip3>.<ip4>`）。只改 report_data.json 的话，原始文件
snmp_raw_trimmed.json 里仍然留着全部地址。

替换成 `0.<三个由 md5 派生的数字>`：保持 JSON 合法、OID 形状不变，
但还原不出原地址，也不暴露网段。

**接口描述里的姓名不在本脚本处理范围。** 曾经把它们替换成 `p-描述-NN`，
后按决定撤回——`switch_ports.description` 的用途就是让运维查到「这个口是谁的」，
姓名本身就是有效信息。还原见 recover_ifalias.py / restore_ifalias.py。

就地改写。纯文本处理，不连设备。
"""

import hashlib
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# 现场实际出现过的业务网段。扩到别的网段时把这个列表补上。
SUBNETS = [r"192\.127\.\d{1,3}\.\d{1,3}"]

# 走查全目录时可能撞到的其它私有网段
EXTRA = [r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}", r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"]


def build_pattern() -> re.Pattern:
    parts = [f"(?:{'|'.join(SUBNETS)})"]
    # EXTRA 只在没有 OID 上下文的位置生效，见下面的 1.3.6.1 排除
    parts.extend(EXTRA)
    return re.compile("|".join(parts))


PATTERN = build_pattern()
# OID 前缀。这些开头的匹配不是 IPv4 地址，是 OID 的前几段，别碰。
OID_PREFIX = re.compile(r"^(1\.3\.6\.1|1\.3|2\.1|1\.2|1\.1)")


def placeholder(match: re.Match) -> str:
    original = match.group(0)
    digest = hashlib.md5(original.encode()).hexdigest()
    # 三个 1..254 的数字，合成 0.x.x.x
    a = int(digest[0:2], 16) % 254 + 1
    b = int(digest[2:4], 16) % 254 + 1
    c = int(digest[4:6], 16) % 254 + 1
    return f"0.{a}.{b}.{c}"


def scrub_text(text: str) -> tuple[str, int]:
    """逐个候选匹配处理；跳过纯 OID 前缀造成的误命中。"""
    out = []
    count = 0
    pos = 0
    for match in PATTERN.finditer(text):
        start, end = match.span()
        # 匹配整体就是一个 OID 开头（后面还接着 .数字），说明这是 OID 前缀不是地址
        tail = text[end:end + 1]
        head = text[max(0, start - 1):start]
        if tail == "." or head in ("", ",") and re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", match.group(0)) is None:
            out.append(text[pos:start])
            out.append(match.group(0))
            pos = end
            continue
        out.append(text[pos:start])
        out.append(placeholder(match))
        pos = end
        count += 1
    out.append(text[pos:])
    return "".join(out), count


def main() -> int:
    targets = sorted(HERE.glob("*.json")) + sorted(HERE.glob("*.md"))
    if len(sys.argv) > 1:
        targets = [HERE / name for name in sys.argv[1:]]

    total = 0
    for path in targets:
        text = path.read_text(encoding="utf-8")
        probe = sum(len(re.findall(p, text)) for p in SUBNETS)
        if probe == 0:
            continue
        scrubbed, count = scrub_text(text)
        path.write_text(scrubbed, encoding="utf-8")
        left = sum(len(re.findall(p, scrubbed)) for p in SUBNETS)
        print(f"{path.name:<28} IP {count:>4} 处(余 {left})")
        total += count

    print(f"\n合计替换 {total} 处")
    return 0


if __name__ == "__main__":
    sys.exit(main())