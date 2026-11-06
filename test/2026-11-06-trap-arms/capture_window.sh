#!/usr/bin/env bash
# B1.6 单臂的抓包窗口。**只读**：起 tcpdump + 台架接收端，到点各自收工。
#
#   bash test/2026-11-06-trap-arms/capture_window.sh <tag> [秒数]
#
# 三层观测里这一层负责 ① 与 ②（见 trap_rx.py 的注释）：
#   ① 接收端解出来几条 —— 包到了**且**凭据对得上
#   ② pcap 有几个包 —— 「包到了但解不开」与「包根本没到」的分界
# ③ 设备侧计数不在这个脚本里，用 state_snapshot.py 前后各取一次。
#
# **pcap 必须 -U（逐包落盘）**：窗口是被 kill 掉的，缓冲没刷就等于没抓。
set -u

TAG="${1:?需要 tag，例如 trap-arm / inform-arm}"
SECS="${2:-240}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PCAP="$HERE/pcap-$TAG.pcap"
NDJ="$HERE/rx-$TAG.ndjson"
RXL="$HERE/rx-$TAG.log"
TDL="$HERE/tcpdump-$TAG.log"

rm -f "$PCAP" "$NDJ" "$RXL" "$TDL"

echo "[$(date '+%H:%M:%S')] 抓包窗口开始：tag=$TAG 时长=${SECS}s"
echo "  pcap → $PCAP"
echo "  rx   → $NDJ"

tcpdump -i any -n -U -s0 'udp port 4162' -w "$PCAP" >"$TDL" 2>&1 &
TDPID=$!

"$ROOT/backend/.venv/bin/python" "$ROOT/test/2026-11-05-trap-retest/trap_rx.py" \
    --seconds "$SECS" --out "$NDJ" >"$RXL" 2>&1
RXRC=$?

sleep 1
kill -INT "$TDPID" 2>/dev/null
wait "$TDPID" 2>/dev/null

PKTS=$(tcpdump -r "$PCAP" -nn 2>/dev/null | wc -l)
DECODED=$( [ -f "$NDJ" ] && grep -c . "$NDJ" || echo 0 )

echo "[$(date '+%H:%M:%S')] 窗口结束：rx 退出码=$RXRC · pcap 包数=$PKTS · 解开条数=$DECODED"
echo "--- 接收端日志尾 ---"
tail -12 "$RXL" 2>/dev/null
if [ "$PKTS" -gt 0 ]; then
  echo "--- pcap 摘要（源/目的/长度/时间）---"
  tcpdump -r "$PCAP" -nn -tttt 2>/dev/null | head -20
fi
