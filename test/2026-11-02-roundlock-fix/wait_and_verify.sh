#!/usr/bin/env bash
# 上线验收窗口的等待脚本（PLAN.md 第八节 步 4）。
# 只读：轮询 task_runs 数有效轮，攒够 20 轮后跑 verify_live.py，再补一份按小时的
# collect_stale 计数对照（C1 是否真的在线上生效）。
# 用法：nohup 或后台任务执行；输出进 verify-window.log。
set -uo pipefail

SINCE="2026-11-02 15:19:09"          # worker+beat 重启完成时刻（UTC naive）
NEED=20                              # 判据要求的**有效轮**下限（用户拍板：必须等满 20 轮）
BACKEND=/opt/test/NetPulse/backend
DIR=/opt/test/NetPulse/test/2026-11-02-roundlock-fix
LOG=$DIR/verify-window.log
PY=$BACKEND/.venv/bin/python

count_valid() {
  cd "$BACKEND" && $PY - "$SINCE" <<'PY' 2>/dev/null
import sys, datetime
sys.path.insert(0, ".")
sys.path.insert(0, "../test/2026-11-02-collect-stall-diagnosis")
import netpulse.dm_dialect  # noqa
from netpulse.db import make_engine
from netpulse.main import load_password
from rounds_lib import effective
since = datetime.datetime.strptime(sys.argv[1], "%Y-%m-%d %H:%M:%S")
print(sum(1 for r in effective() if r["started"] >= since))
PY
}

echo "=== 窗口开始 $(date -u '+%Y-%m-%d %H:%M:%S') UTC，SINCE=$SINCE，要求 ≥$NEED 有效轮 ===" > "$LOG"
while :; do
  N=$(count_valid || echo 0)
  N=${N:-0}
  echo "$(date -u '+%H:%M:%S') UTC  有效轮 = $N / $NEED" >> "$LOG"
  [ "$N" -ge "$NEED" ] && break
  sleep 90
done

echo "" >> "$LOG"
echo "--- verify_live.py（A 重叠 / B TTL / D 三信号）---" >> "$LOG"
cd /opt/test/NetPulse && $PY "$DIR/verify_live.py" --since "$SINCE" --min-rounds "$NEED" --watch 150 >> "$LOG" 2>&1
echo "verify_live 退出码 = $?" >> "$LOG"

echo "" >> "$LOG"
echo "--- collect_stale 按小时（C1 线上生效对照）---" >> "$LOG"
cd "$BACKEND" && $PY - <<'PY' >> "$LOG" 2>&1
import sys, datetime
sys.path.insert(0, ".")
import netpulse.dm_dialect  # noqa
from netpulse.db import make_engine
from netpulse.main import load_password
from sqlalchemy import text
now = datetime.datetime.now(datetime.timezone.utc)
with make_engine(load_password()).connect() as c:
    for h in range(11, now.hour + 1):
        a, b = datetime.datetime(2026, 11, 2, h, 0), datetime.datetime(2026, 11, 2, h + 1, 0)
        n, sw = c.execute(text("select count(*), count(distinct switch_id) from detection_events "
                               "where event_type='collect_stale' and created_at >= :a and created_at < :b"),
                          {"a": a, "b": b}).first()
        print(f"  UTC {h:02d}:00 桶: {n:>3} 条 / {sw:>2} 台")
print("  预期（C1 生效后）: 只剩「本轮没刷新 last_collect_time」的那些台（当前 unreachable 17 台）"
      "会每小时各记一条，而不是 77 条/小时")
PY

echo "=== 窗口结束 $(date -u '+%Y-%m-%d %H:%M:%S') UTC ===" >> "$LOG"
tail -40 "$LOG"
