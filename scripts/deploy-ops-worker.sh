#!/usr/bin/env bash
# 上线 ops 队列的单槽 worker（B3，2026-11-06）。
#
# **与 maintenance 的部署脚本不同：这里没有 beat 条目**，所以**不要重启 beat**。
# 唯一的对齐点是 `celery_app.task_routes["netpulse.trap_target_apply"]` 必须是 `ops`；
# 只改路由不装 unit，消息会堆在 `ops` 队列里没人消费（现象是「apply 一直 applying」，
# 而 API 侧看不出来）。
#
# 用法（需要 root）：sudo bash scripts/deploy-ops-worker.sh
#
# 回滚：删掉 /etc/systemd/system/netpulse-ops-worker.service → daemon-reload；
#       把 `scripts/netpulse.sh` 的 `SERVICES` 数组里那一项去掉（如果已加）。
set -euo pipefail

ROOT=${NETPULSE_ROOT:-/opt/test/NetPulse}
UNIT=netpulse-ops-worker.service
SRC="$ROOT/scripts/systemd/$UNIT"
DST="/etc/systemd/system/$UNIT"
PY="$ROOT/backend/.venv/bin/python"

say() { printf '\n=== %s ===\n' "$1"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "需要 root：sudo bash $0" >&2
  exit 1
fi

say "1/5 代码侧自检：trap_target_apply 必须路由到 ops"
ROUTE=$(runuser -u "${NETPULSE_USER:-xumai}" -- env PYTHONPATH="$ROOT/backend" "$PY" - <<'PYEOF'
from netpulse.celery_app import app
print(app.conf.task_routes["netpulse.trap_target_apply"]["queue"])
PYEOF
)
echo "task_routes=trap_target_apply -> $ROUTE"
if [ "$ROUTE" != "ops" ]; then
  echo "路由不是 ops：先改 celery_app.py 再部署" >&2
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
grep -q -- '-Q ops ' "$DST" || { echo "unit 里没有 -Q ops" >&2; exit 1; }

say "3/5 daemon-reload"
systemctl daemon-reload

say "4/5 enable --now（首次启动；已在跑就 restart）"
if systemctl is-active --quiet "$UNIT"; then
  systemctl restart "$UNIT"
else
  systemctl enable --now "$UNIT"
fi

say "5/5 确认没有 beat 条目（本队列不欢迎定时任务）"
if runuser -u "${NETPULSE_USER:-xumai}" -- env PYTHONPATH="$ROOT/backend" "$PY" - <<'PYEOF'
from netpulse.celery_app import beat_schedule
names = {name for name, entry in beat_schedule().items()
         if entry.get("options", {}).get("queue") == "ops"
         or entry.get("task", "").endswith("trap_target_apply")}
raise SystemExit(0 if not names else 1)
PYEOF
then
  echo "beat 里没有 ops 条目（符合预期）"
else
  echo "beat 里出现了 ops 条目：本阶段不该有，先查再继续" >&2
  exit 1
fi

cat <<EOF

观察：
  systemctl status $UNIT --no-pager | head -20
  journalctl -u $UNIT -n 40 --no-pager
  # 期望看到 "consuming from queue: ops"

验收（只读 SQL）：
  task_name='trap_target_apply' 应出现一行，status ∈ applied/failed/refused，
  message 里有 duration_sec 与逐台 state。
  **`applying` 长时间不结束 = worker 没在消费**，先看本 unit 的 journal。

注意：装了 unit 之后，若希望 `netpulse.sh start/stop/restart` 也管理它，
把 `scripts/netpulse.sh` 的 `SERVICES` 数组加一项 `netpulse-ops-worker`（一行）。
未加之前它和 trap-listener 一样要单独 `systemctl` 管理。
EOF
