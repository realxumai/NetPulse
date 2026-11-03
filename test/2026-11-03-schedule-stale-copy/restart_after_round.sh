#!/usr/bin/env bash
# 2026-11-03 让新代码生效的重启序列。**顺序照 CHANGELOG 11:11–11:24 那次上线的安全做法**：
# 停 beat（不再投新轮）→ 等在跑的那轮结算并释放轮次锁 → 停 worker/api → 依次起 worker/beat/api。
# 为什么不能直接 restart：`systemctl restart netpulse-worker` 会 SIGTERM 正在跑轮的那个进程，
# 半轮的写入回滚、`last_collect_time` 不推进，而残锁要等租约到期（最长 30 分钟）才消失。
set -uo pipefail

R=$(docker ps --format '{{.Names}}' | grep -i redis | head -1)
KEY_INFLIGHT=netpulse:collect:inflight
KEY_ROUND=netpulse:collect:round

exists() { docker exec "$R" redis-cli EXISTS "$1" | tr -d '\r'; }
pttl()    { docker exec "$R" redis-cli PTTL "$1" | tr -d '\r'; }

echo "=== 1) beat 已停（$(date '+%H:%M:%S')），等在跑的那轮释放 ==="
deadline=$(( $(date +%s) + 900 ))
while :; do
  inf=$(exists "$KEY_INFLIGHT"); rnd=$(exists "$KEY_ROUND")
  echo "$(date '+%H:%M:%S') inflight=$inf round=$rnd round_pttl_ms=$(pttl "$KEY_ROUND")"
  [ "$inf" = "0" ] && [ "$rnd" = "0" ] && break
  if [ "$(date +%s)" -ge "$deadline" ]; then
    echo "!! 等满 900 秒仍未释放。**不做后续停机**——残锁期间照常重启会把一轮拦腰切断。"
    echo "   人工确认：journalctl -u netpulse-worker | tail，以及是否只是 inflight 的 TTL 未到。"
    exit 1
  fi
  sleep 15
done

echo "=== 2) 停 worker / api（$(date '+%H:%M:%S')）==="
sudo -n systemctl stop netpulse-worker netpulse-api
sleep 3
systemctl is-active netpulse-worker netpulse-api

echo "=== 3) 依次起 worker → beat → api（$(date '+%H:%M:%S')）==="
sudo -n systemctl start netpulse-worker
sudo -n systemctl start netpulse-beat
sudo -n systemctl start netpulse-api
sleep 8
systemctl is-active netpulse-api netpulse-worker netpulse-beat

echo "=== 4) 首跳是否当场抢到（due 已过 = 立即）==="
sleep 25
echo "inflight=$(exists "$KEY_INFLIGHT") round=$(exists "$KEY_ROUND") pttl=$(pttl "$KEY_ROUND")"
echo "due=$(docker exec "$R" redis-cli GET netpulse:collect:due | tr -d '\r')  now=$(date +%s)"
echo "--- beat/worker 最近 20 行 ---"
journalctl -u netpulse-beat -u netpulse-worker --since "-1 min" --no-pager 2>/dev/null | tail -20
echo "=== 完成（$(date '+%H:%M:%S')）==="
