#!/usr/bin/env bash
# 只读：fd 与到 6379 的连接数的**可复现**测法。
#
# 为什么要这个脚本：原 NOTES 写「fd 132/24，到 6379 的连接稳定 78 个（两次采样无增长）」，
# 没写命令、没写 PID、没写时刻，「132/24」的斜杠是什么也没说——无法复现。
# 且 `ss` 在容器网络下**同一条连接会出现两行**（本地侧 + 容器侧），78 很可能是行数而不是连接数。
#
# 本脚本只读：不重启服务、不改容器、不动内核参数（ICMP/net.ipv4 那些红线一律不碰）。
set -uo pipefail

SAMPLES="${1:-2}"
SLEEP_SEC="${2:-30}"

snap() {
  local tag="$1"
  echo "=== ${tag} | $(date '+%Y-%m-%d %H:%M:%S %Z') ==="
  for unit in netpulse-api netpulse-worker netpulse-beat; do
    local pids
    pids=$(systemctl show -p MainPID --value "$unit" 2>/dev/null)
    if [ -z "$pids" ] || [ "$pids" = "0" ]; then
      # Celery worker 的 MainPID 可能只是父进程，子进程另数
      echo "  $unit: MainPID 为空/0（unit 未跑或命名不同）"
      continue
    fi
    local nfd limit_nofile
    nfd=$(ls "/proc/$pids/fd" 2>/dev/null | wc -l)
    limit_nofile=$(grep -i '^Max open files' "/proc/$pids/limits" 2>/dev/null | awk '{print $4}')
    echo "  $unit: PID=$pids fd=${nfd} LimitNOFILE=${limit_nofile}"
  done
  echo "  到 6379 的 ESTAB 行数（本地侧，含容器侧会翻倍）："
  ss -tn state established '( dport = :6379 )' 2>/dev/null | tail -n +2 | wc -l
  echo "  到 6379 的连接按进程聚合（客户端侧，这才是「谁握了多少条」）："
  # 第一版这里用 sed 提取进程名，遇到**没有 users: 字段**的行（容器侧/其他 netns）
  # 不匹配，于是把整行原样打出来，看起来像「一堆 1 条的连接」。必须先过滤再聚合。
  # ss 的实际字段是 users:(("python3.11",pid=3387,fd=12))——pid 外面**没有引号**，
  # 第二版按 "pid= 匹配，结果一行都不出，也是探针错。
  ss -tnp state established '( dport = :6379 )' 2>/dev/null | tail -n +2 \
    | sed -n 's/.*users:(("\([^"]*\)",pid=\([0-9]*\).*/pid=\2 \1/p' \
    | sort | uniq -c | sort -rn | head -8
  echo "  口径提醒：上面的「行数」= 客户端 socket + redis 侧 socket **各一行**，"
  echo "            去重后的连接条数 = 按 users 聚合那一栏的和。原 NOTES 的「78 个」没写是哪个。"
  redis_name=$(docker ps --format '{{.Names}}' 2>/dev/null | grep -i redis | head -1)
  if [ -n "$redis_name" ]; then
    echo "  Redis 容器（$redis_name）侧看到的连接数（对照用，别与上面混）："
    docker exec "$redis_name" redis-cli info clients 2>/dev/null | tr -d '\r' \
      | grep -E '^(connected_clients|total_connections_received)' \
      || echo "    （取不到：需要更高权限）"
  else
    echo "  !! 没找到 redis 容器名，本行**未验证**——不要引用旧 NOTES 的 StartedAt/RestartCount"
  fi
}

for i in $(seq 1 "$SAMPLES"); do
  snap "采样 $i/$SAMPLES"
  [ "$i" -lt "$SAMPLES" ] && sleep "$SLEEP_SEC"
done

echo
echo "写法要求：文档里引用本段时，必须写「命令 + PID + 时刻 + 客户端侧行数」，"
echo "不要写「132/24」这种没单位的比值；连接数要区分**行数**与**去重后的条数**。"
echo "红线：LimitNOFILE 是兜底不是修复，泄漏源是否彻底消除仍未验证——这一条不因数字变好而撤销。"
