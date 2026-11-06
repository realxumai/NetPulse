"""用户态 UDP 载荷记录器——**替代 tcpdump 的那一层**（沙箱不给 RAW socket）。

```bash
backend/.venv/bin/python test/2026-11-06-trap-arms/udp_recorder.py --seconds 240 --out rx-xxx.ndjson
```

## 为什么需要它

11-06 上午与 15:49 这两次都出现同一个形状：**设备侧确实翻了端口，接收端 0 条**。
「包没到」与「到了但 USM 静默丢掉」在只看接收端时**完全同形**——
这正是 V7 §3.2 那条纪律（`packets_seen>0 且 decoded_ok=0` 不许写成「设备没发」）的现场。

`tcpdump` 在本沙箱里被拒（`You don't have permission to perform this capture`，
RAW socket 不给）。所以这一层自己实现：**绑 4162，把每个数据报原样 hex 落盘**。
它做到 pcap 的两件事——**数得到包**、**原始字节留档可重放**（6.4.2 那条证据链就是靠重放做的）。

## 它与接收端不能同时绑同一端口

先停接收端再起它。两者切换期间到达的包会丢（内核无监听即丢），所以**切换要在拔插之前完成**。
"""

from __future__ import annotations

import argparse
import json
import selectors
import signal
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
_stop = False


def _on_signal(_signum, _frame):
    global _stop
    _stop = True


def _kernel_counters() -> str:
    """内核 UDP/IP 计数的一行摘要——**窗口活着的证据**。

    没有它，一份空文件有两种含义：①真的没有包；②记录器早就死了/端口没绑上。
    2026-11-06 的 `--port 162,4162` 崩进程那次就是 ②，被误读成 ①。
    `InDatagrams` 是**整个网络命名空间**的 UDP 入包总数，与有没有监听无关，
    所以它能把「包进了虚拟机的网络栈」与「包没进虚拟机」分开。
    """
    fields = {}
    try:
        rows = [ln.split() for ln in open("/proc/net/snmp").read().splitlines()
                if ln.startswith("Udp:")]
        if len(rows) >= 2:
            fields.update(dict(zip(rows[0][1:], rows[1][1:])))
    except OSError:
        pass
    try:
        rows = [ln.split() for ln in open("/proc/net/netstat").read().splitlines()
                if ln.startswith("IpExt:")]
        if len(rows) >= 2:
            ext = dict(zip(rows[0][1:], rows[1][1:]))
            fields["InOctets"] = ext.get("InOctets", "?")
            fields["InNoRoutes"] = ext.get("InNoRoutes", "?")
            fields["InAddrErrors"] = ext.get("InAddrErrors", "?")
    except OSError:
        pass
    keys = ("InDatagrams", "NoPorts", "InErrors", "RcvbufErrors",
            "InOctets", "InNoRoutes", "InAddrErrors")
    return " ".join(f"{k}={fields.get(k, '?')}" for k in keys)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="4162",
                    help="逗号分隔，可同时绑多个端口（162,4162）——**宿主机那条转发到底转给哪个端口，"
                         "10:21 之后没人再核过**，两个都绑才能把这件事一次问清")
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--seconds", type=float, default=240)
    ap.add_argument("--out", default="udp-capture.ndjson")
    ap.add_argument("--beat-interval", type=float, default=10.0,
                    help="心跳间隔（秒）：把内核 UDP 计数与自身存活状态写进 `<out>.beat`，"
                         "空白窗口必须能自证「我活着且确实没有包」")
    args = ap.parse_args()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    ports = [int(p) for p in str(args.port).split(",") if p.strip()]
    out_path = HERE / args.out
    socks = []
    bound, failed = [], []
    for port in ports:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # 拔插一时来一串时不要因为缓冲小而丢包（内核默认 212KB 够用，这里明确给大一点）。
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        except OSError:
            pass
        try:
            sock.bind((args.bind, port))
        except OSError as exc:
            # ★ 一个端口绑不上**不许拖垮整条窗口**：162 需要 CAP_NET_BIND_SERVICE，
            # 4162 不需要，两者权限面不同。2026-11-06 的 `--port 162,4162` 就是
            # 在这里整体崩掉——4162 从未被绑上，窗口却是「已开」，事后 0 条被读成
            # 「没有包到达」。一个端口失败赔进去两轮误判，代价太大。
            sock.close()
            failed.append(port)
            print(f"  ! 端口 {port} 绑定失败：{exc}（跳过，其余端口照收）")
            continue
        socks.append(sock)
        bound.append(port)

    if not socks:
        print("★ 没有任何端口绑上，窗口不成立——这份 0 条不能当作『没有包到达』")
        return 2

    sel = selectors.DefaultSelector()
    for sock in socks:
        sel.register(sock, selectors.EVENT_READ)

    print(f"记录器已绑 {args.bind}:{bound}"
          + (f"（失败的端口：{failed}）" if failed else "")
          + f"，窗口 {args.seconds:.0f}s → {out_path.name}")
    count = 0
    started = datetime.now(timezone.utc)
    beat_path = out_path.with_name(out_path.name + ".beat")
    last_beat = 0.0
    with out_path.open("w", encoding="utf-8") as fh, \
            beat_path.open("w", encoding="utf-8") as beat:
        while not _stop:
            elapsed = (datetime.now(timezone.utc) - started).total_seconds()
            if elapsed > args.seconds:
                break
            if elapsed - last_beat >= args.beat_interval:
                last_beat = elapsed
                line = (f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} "
                        f"t={elapsed:5.0f}s got={count:3d} bound={bound} "
                        f"{_kernel_counters()}")
                beat.write(line + "\n")
                beat.flush()
            for key, _ in sel.select(timeout=0.5):
                payload, peer = key.fileobj.recvfrom(65535)
                count += 1
                row = {"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                       "dst_port": key.fileobj.getsockname()[1],
                       "src": f"{peer[0]}:{peer[1]}", "len": len(payload),
                       "hex": payload.hex()}
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                fh.flush()
                print(f"  [{count:3d}] {row['at']} ← {row['src']} →{row['dst_port']} "
                      f"{row['len']} 字节 flags=0x{payload[3]:02x} "
                      f"msgID={payload[11] if len(payload) > 11 else '?'}")
    sel.close()
    for sock in socks:
        sock.close()
    print(f"窗口结束：共 {count} 个数据报 → {out_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
