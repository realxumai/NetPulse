"""解析 pktmon 导出的 pcapng，统计各端口的包并打出 5-tuple。

## 为什么不直接读 etl2txt 的文本

`pktmon etl2txt` 输出的是**元数据与流计数器**，**不含数据帧本身**
（1225 个格式化事件里没有一个是数据包）。数据帧要么走 `etl2pcap` 转成 pcapng，
要么就得自己解 ETL 的二进制结构。**pcapng 简单得多**，所以走它。

## 为什么必须自带解析器

本机没有 `tshark` / `dumpcap`（装 Wireshark 之前一直都没有），
`pcapng` 是公开格式，一个块头 + 固定偏移就够了。
**不引入新依赖**——`vendor/wheels` 是锁定的，测试脚本也不该动它。

## 这一步回答的是本轮唯一的问题

> **161 上有包、162 上没包** → 过滤器在工作 → 设备侧确实不发
> **两个都没包** → 抓包链路坏了 → 换手段再来

**只看 162 的零包得不出任何结论**，这是 10-16 排掉「抓包工具坏了」的同一招。
"""

from __future__ import annotations

import json
import struct
import sys
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SHB, IDB, EPB, SPB = 0x0A0D0D0A, 1, 6, 3
LINKTYPE_ETHERNET = 1


def parse_pcapng(path: Path):
    """返回 [(ts_float, linktype, raw_frame), ...]。"""
    data = path.read_bytes()
    off, out, tsresol = 0, [], 6
    while off + 12 <= len(data):
        btype, blen = struct.unpack_from("<II", data, off)
        if blen < 12 or off + blen > len(data):
            break
        body = data[off + 8: off + blen - 4]
        if btype == IDB:
            linktype = struct.unpack_from("<H", body, 0)[0]
            # options 里找 if_tsresol（code 9），默认 6（微秒）
            p = 8
            while p + 4 <= len(body):
                code, olen = struct.unpack_from("<HH", body, p)
                if code == 0:
                    break
                if code == 9 and olen >= 1:
                    tsresol = body[p + 4]
                p += 4 + ((olen + 3) // 4) * 4
            tsresol = 1 << (tsresol & 0x7F) if (tsresol & 0x80) else 10 ** tsresol
        elif btype == EPB and len(body) >= 20:
            _iface, hi, lo, caplen = struct.unpack_from("<IIII", body, 0)
            frame = body[20: 20 + caplen]
            ts = (hi << 32 | lo) / tsresol
            out.append((ts, LINKTYPE_ETHERNET, frame))
        elif btype == SPB and len(body) >= 4:
            caplen = struct.unpack_from("<I", body, 0)[0]
            out.append((0.0, LINKTYPE_ETHERNET, body[4: 4 + caplen]))
        off += blen
    return out


def dissect(frame: bytes) -> dict | None:
    """Ethernet II → IPv4 → UDP/TCP。VLAN tag 也剥掉。"""
    if len(frame) < 14:
        return None
    etype = struct.unpack_from("!H", frame, 12)[0]
    pos = 14
    while etype in (0x8100, 0x88A8):                       # VLAN tag
        etype = struct.unpack_from("!H", frame, pos + 2)[0]
        pos += 4
    if etype != 0x0800 or len(frame) < pos + 20:
        return None
    ihl = (frame[pos] & 0x0F) * 4
    proto = frame[pos + 9]
    src = ".".join(str(b) for b in frame[pos + 12: pos + 16])
    dst = ".".join(str(b) for b in frame[pos + 16: pos + 20])
    info = {"src": src, "dst": dst, "proto": proto}
    l4 = pos + ihl
    if proto == 17 and len(frame) >= l4 + 8:               # UDP
        sp, dp, ulen = struct.unpack_from("!HHH", frame, l4)
        info.update(sport=sp, dport=dp, ulen=ulen, payload=frame[l4 + 8:])
    elif proto == 6 and len(frame) >= l4 + 4:               # TCP
        sp, dp = struct.unpack_from("!HH", frame, l4)
        info.update(sport=sp, dport=dp, payload=b"")
    return info


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    pcap = Path(sys.argv[1])
    if not pcap.exists():
        print(f"没有 {pcap}")
        return 2
    pkts = parse_pcapng(pcap)
    print(f"pcapng {pcap.name}：{pcap.stat().st_size} 字节，解析出 {len(pkts)} 个数据帧\n")

    ports = Counter()
    detail = []
    for ts, _lt, frame in pkts:
        d = dissect(frame)
        if not d:
            ports["非 IP/解析失败"] += 1
            continue
        for p in (d.get("sport"), d.get("dport")):
            if p is not None:
                ports[p] += 1
        detail.append((ts, d))

    print("=== 按端口统计 ===")
    for p, n in sorted(ports.items(), key=lambda kv: -kv[1]):
        print(f"    端口 {str(p):<10} {n:>6}")

    print()
    print("=== 判据 ===")
    on161 = sum(1 for _, d in detail if d.get("dport") == 161 or d.get("sport") == 161)
    on162 = sum(1 for _, d in detail if d.get("dport") == 162 or d.get("sport") == 162)
    print(f"    161（对照，我们的 GET 响应）{on161:>6} 个")
    print(f"    162（目标，设备的 INFORM）{on162:>6} 个")
    if on161 and not on162:
        print("\n    ★ 对照有包、目标无包 → **过滤器在工作，设备侧确实没有发包**")
    elif on161 and on162:
        print("\n    ★ 对照有包、目标也有包 → **设备发了，但 PySNMP 没收到** → 接收端 USM 配置问题")
    elif not on161:
        print("\n    ★ 对照也没包 → **抓包链路本身坏了**，本轮结论无效，换手段重来")
    else:
        print("\n    ★ 两个都没包，且 161 也没有 → 本轮判据不成立")

    if on162:
        print()
        print("=== 162 上的包（前 5 条全文）===")
        for ts, d in detail:
            if d.get("dport") == 162 or d.get("sport") == 162:
                print(f"  {d['src']}:{d.get('sport')} -> {d['dst']}:{d.get('dport')} "
                      f"ulen={d.get('ulen')}")
                print("   ", d.get("payload", b"").hex())
                break

    print()
    print("=== 前 5 条任意包（看过滤器到底抓到了什么）===")
    for ts, d in detail[:5]:
        print(f"    {d['src']}:{d.get('sport')} -> {d['dst']}:{d.get('dport')} "
              f"proto={d['proto']}")
    Path(str(pcap) + ".parsed.json").write_text(
        json.dumps([{"t": ts, **{k: v for k, v in d.items() if k != "payload"},
                     "payload_hex": d.get("payload", b"").hex()}
                    for ts, d in detail], ensure_ascii=False, indent=1),
        encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())