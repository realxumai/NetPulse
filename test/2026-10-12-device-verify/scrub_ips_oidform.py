r"""补上 scrub_ips.py 的一个漏洞：OID 索引形态的三段式 IP。

`snmp_summary.json` 里 ARP 的键长这样：
    "ip": "3.6.1.2.1.4.22.1.2.57.192.127.241"
                        └ifIndex └最后一段 IP 已被上游截掉

scrub_ips.py 的 SUBNETS 是 `192\.127\.\d{1,3}\.\d{1,3}`，要求**四段**，
所以这里的三段 `192.127.241` 一处都没匹配到——网段还是暴露在外面。

处理原则与 scrub_ips.py 一致：替换成由 md5 派生的、形状相同的占位，
**保持 OID 的段数不变**（这里是 3 段，就还 3 段），否则索引语义就变了。
映射由原串决定，同一个地址在任何文件里都映射到同一个占位，可交叉比对。
"""

import hashlib
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent

# 与 scrub_ips.py 同一网段列表，但允许**最后一段缺省**（OID 截断形态）
PATTERNS = [
    re.compile(r"192\.127\.(\d{1,3})(?:\.(\d{1,3}))?"),
]


def placeholder(original: str) -> str:
    """按原串的段数产出同形状的占位。2 段就回 2 段，3 段就回 3 段。"""
    digest = hashlib.md5(original.encode()).hexdigest()
    octets = [int(digest[i * 2:i * 2 + 2], 16) % 254 + 1 for i in range(3)]
    tail = [str(n) for n in octets[: len(original.split(".")) - 2]]
    return ".".join(["192", "127"] + tail)


def scrub(text: str) -> tuple[str, int]:
    out, pos, count = [], 0, 0
    for pat in PATTERNS:
        while True:
            m = pat.search(text, pos)
            if not m:
                break
            out.append(text[pos:m.start()])
            out.append(placeholder(m.group(0)))
            pos = m.end()
            count += 1
    out.append(text[pos:])
    return "".join(out), count


def main() -> int:
    total = 0
    for path in sorted(HERE.glob("*.json")) + sorted(HERE.glob("*.txt")):
        text = path.read_text(encoding="utf-8")
        new, count = scrub(text)
        if count == 0:
            continue
        path.write_text(new, encoding="utf-8")
        print(f"{path.name:<28} 替换 {count} 处")
        total += count
    print(f"\n合计 {total} 处")

    # 复验：不该再有裸的 `192.127.` 后面不带完整四段的东西
    left = 0
    for path in sorted(HERE.glob("*.json")) + sorted(HERE.glob("*.txt")):
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"192\.127\.", line):
                print(f"  仍存在 {path.name}:{i}  {line.strip()[:80]}")
                left += 1
    print("复验残留：", left or "无")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
