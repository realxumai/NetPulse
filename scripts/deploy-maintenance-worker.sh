#!/usr/bin/env bash
# 上线 maintenance 队列的单槽 worker（容量第 2 步，2026-11-04）。
#
# **为什么必须「装 unit + 重启 beat」一起做**：`status_maintenance` 现在路由到
# `maintenance` 队列，而这条路由有两半——
#
#   celery_app.task_routes      → 只有**入队方**（beat）重启后才生效
#   beat_schedule() 里的 options.queue → 同上，且 **beat 的 options 优先于路由表**
#
# `app.conf.beat_schedule = beat_schedule()` 在**模块导入时求值一次**，
# 所以只装 unit、不重启 beat，会出现「新 worker 在听 maintenance、
# beat 仍把消息投进 collect」——**两边都不报错，隔离等于没做**，
# 而现象是「维护 worker 日志一条没有，采集 worker 照旧变慢」。
#
# 用法（需要 root）：sudo bash scripts/deploy-maintenance-worker.sh
#
# 回滚：删掉 /etc/systemd/system/netpulse-maintenance-worker.service →
#       daemon-reload → 把 celery_app.py 的 `task_routes` 与 beat 的 `options.queue`
#       一起改回 "collect" → 重启 beat 与 worker。
set -euo pipefail

ROOT=${NETPULSE_ROOT:-/opt/test/NetPulse}
UNIT=netpulse-maintenance-worker.service
SRC="$ROOT/scripts/systemd/$UNIT"
DST="/etc/systemd/system/$UNIT"
PY="$ROOT/backend/.venv/bin/python"

say() { printf '\n=== %s ===\n' "$1"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "需要 root：sudo bash $0" >&2
  exit 1
fi

say "1/5 代码侧自检：路由与 beat 必须是同一个队列"
# 这一步不看服务状态，只看**代码里两半有没有对齐**。不一致就直接退出，
# 因为那时装了 unit 也收不到消息（现象与「worker 没起」一样，更难查）。
ROUTING=$(runuser -u "${NETPULSE_USER:-xumai}" -- env PYTHONPATH="$ROOT/backend" "$PY" - <<'PYEOF'
from netpulse.celery_app import app

route = app.conf.task_routes["netpulse.status_maintenance"]["queue"]
beat = app.conf.beat_schedule["status-maintenance"]["options"]["queue"]
print(route, beat)
PYEOF
)
read -r ROUTE BEAT <<<"$ROUTING"
echo "task_routes=$ROUTE beat_options=$BEAT"
if [ "$ROUTE" != "maintenance" ] || [ "$BEAT" != "maintenance" ]; then
  echo "两半没对齐（都必须是 maintenance）：先改代码再部署" >&2
  exit 1
fi

say "2/5 备份并安装 unit"
[ -f "$SRC" ] || { echo "找不到 $SRC" >&2; exit 1; }
if [ -f "$DST" ]; then
  BACKUP="/tmp/$UNIT.$(date +%Y%m%d-%H%M%S).bak"
  cp "$DST" "$BACKUP"
  echo "已备份到 $BACKUP"
fi
cp "$SRC" "$DST"
grep -o -- '-Q maintenance .*--concurrency=[0-9]*' "$DST" >/dev/null \
  || { echo "unit 里没有 -Q maintenance / --concurrency" >&2; exit 1; }

say "3/5 daemon-reload"
systemctl daemon-reload

say "4/5 enable --now（首次启动；已在跑就 restart）"
if systemctl is-active --quiet "$UNIT"; then
  systemctl restart "$UNIT"
else
  systemctl enable --now "$UNIT"
fi

say "5/5 重启 beat 让新 schedule 生效"
# **不能省这一步**（见文件头）。`--no-block` 的理由同 deploy-worker-prefork.sh：
# 同步调用可能撞 D-Bus 超时，看起来像失败。
systemctl --no-block restart netpulse-beat.service

cat <<EOF

观察（约 1~2 个班次，即 10~20 分钟）：
  systemctl status $UNIT --no-pager | head -20
  journalctl -u $UNIT -n 40 --no-pager
  # 期望看到 "consuming from queue: maintenance"，以及每班一条 succeeded in …

验收读数（判据见 test/2026-11-04-next-steps-plan §5.5，只读 SQL）：
  task_name='status_maintenance'  ← 父行：整班 duration_sec、guard、steps 拆分
  task_name='status_rollup_1h'    ← 子行：read_sec / sum_sec / rows_5m / buckets_checked
  **started_at != finished_at** 必须成立：库里那四行原来恒等，
  「耗时」这件事第一次变成可查的事实。
  另：collect 队列不再出现 status_maintenance——
  journalctl -u netpulse-worker | grep status_maintenance 在部署后应为零新增。
EOF
