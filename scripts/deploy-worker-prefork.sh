#!/usr/bin/env bash
# 把采集 worker 切到 prefork（容量第 1 步，2026-11-04）。
#
# **为什么三件事必须一条命令做完**：unit 里的 `--concurrency` 与
# `.runtime/collect_replicas.json` 里的 `W` 是同一个数的两半。只改一处会落进两种坏状态：
#
#   W > 进程数 → 派发器按 W 认领，多出的任务在 broker 里排队；`claim` 已经在
#                `inflight` 里记了租约，到期被 `reap` 之后**同一台被重复派发**。
#   W < 进程数 → 进程空转，容量白买，采样间隔反而变长。
#
# 所以这里先换 unit、再把 W 改成同一个数、最后重启。任何一步失败就整体退出，
# 不留下「一个改了、另一个没改」的中间态。
#
# 用法（需要 root）：sudo bash scripts/deploy-worker-prefork.sh
#
# 回滚：把 unit 里的 `--pool=prefork --concurrency=10 --max-tasks-per-child=100`
#       换回 `--pool=threads --concurrency=19`，再把 W 改回 19，然后重启。
set -euo pipefail

ROOT=${NETPULSE_ROOT:-/opt/test/NetPulse}
WORKERS=${WORKERS:-10}
UNIT=netpulse-worker.service
SRC="$ROOT/scripts/systemd/$UNIT"
DST="/etc/systemd/system/$UNIT"
PY="$ROOT/backend/.venv/bin/python"
OWNER=${NETPULSE_USER:-xumai}

say() { printf '\n=== %s ===\n' "$1"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "需要 root：sudo bash $0" >&2
  exit 1
fi

say "1/4 备份并替换 unit"
if [ ! -f "$SRC" ]; then echo "找不到 $SRC" >&2; exit 1; fi
if [ -f "$DST" ]; then
  BACKUP="/tmp/$UNIT.$(date +%Y%m%d-%H%M%S).bak"
  cp "$DST" "$BACKUP"
  echo "已备份到 $BACKUP"
fi
cp "$SRC" "$DST"
grep -o -- '--pool=[a-z]* --concurrency=[0-9]*' "$DST" || { echo "unit 里没找到 pool/concurrency" >&2; exit 1; }

say "2/4 重新加载 systemd"
systemctl daemon-reload

say "3/4 把 W 改成 $WORKERS（与 --concurrency 对齐）"
# 走 confirm_replicas，留下 audit_logs——这是运行参数变更，必须可追溯。
runuser -u "$OWNER" -- env PYTHONPATH="$ROOT/backend" "$PY" - "$WORKERS" <<'PYEOF'
import sys
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from netpulse.db import make_engine
from netpulse.main import load_password
from netpulse.services import confirm_replicas
from netpulse.stores import default_replica_store, workers_state

value = int(sys.argv[1])
store = default_replica_store()
before = workers_state(store)["value"]
if before == value:
    print(f"W 已经是 {value}，跳过")
    raise SystemExit(0)
eng = make_engine(load_password())
try:
    with Session(eng) as session:
        out = confirm_replicas(
            session, store, operator="system:deploy-prefork", value=value,
            confirm=True, n=77, period_sec=150,
            now=datetime.now(timezone.utc))
        session.commit()
finally:
    eng.dispose()
print(f"W: {out['old']} -> {out['value']}")
PYEOF

say "4/4 重启 worker（--no-block：温关机会等手上的任务跑完，可能几分钟）"
# **不能直接 restart**：2026-11-04 实测卡满 TimeoutStopSec=420 才 SIGKILL，
# 同步调用会因为 D-Bus 超时报错，但服务其实还在重启中，看起来像失败了。
systemctl --no-block restart "$UNIT"

cat <<EOF

已提交重启。观察（约 2~3 分钟后）：
  systemctl status $UNIT --no-pager | head -20
  pgrep -fc 'celery.*prefork'                    # 期望 11（1 父 + $WORKERS 子）
  journalctl -u $UNIT -f                          # 看有没有 warm shutdown / 报错

数据侧验收（见 test/2026-11-04-capacity-plan/NOTES.md §8.7）：
  - task_runs.message.phase_sec 的 fetch+side 中位应从 58s 降到 20s 以内
  - status=timeout 的条数应归零
  - **同时**任一台的旁路列数要与改前一致（只看「变快了」不够，变快也可能是列被丢了）
EOF
