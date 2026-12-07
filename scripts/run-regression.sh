#!/usr/bin/env bash
# NetPulse 全量回归：前端静态校验 + jsdom 验收 + 后端离线单测，一条命令跑完，三态收口。
#
# 为什么要有这个脚本（2026-11-04）：
#   当天发现四个前端校验脚本已经死了 3 周——
#     · 三个把仓库根写死成 Windows 路径 `D:/test/NetPulse`，迁到 Linux 后必然 ENOENT；
#     · 一个要求两个实例 + 会话 token，缺了就 exit 2。
#   更糟的是 `2026-10-26-location-aggregate` 那三条断言早就退化成"源码里有没有
#   Eth-Trunk 这个词"，其中一条还被函数里的注释喂饱了——**把排除分支改成
#   `if (false)` 都照样全绿**。
#   它们的断言本身不算错，错的是没人跑：单跑某一条时，那行红字很容易被当成
#   "环境没准备好"划过去。所以给一个统一入口 + 统一口径。
#
# 三态口径（与各脚本内部一致）：
#   OK   退出码 0，且输出里没有 SKIP            → 真的验了、真的过了
#   SKIP 退出码 0，但输出里有 SKIP              → 环境不具备，**不算通过**
#   FAIL 退出码非 0                             → 红了，必须看
#
# 2026-11-10 两处修正（§30.27）：
#   · 后端改走 `scripts/regression_runner.py`：`unittest discover` 会把
#     `test_dm.py` 的批量写用例和两组没有闸门的连库类一起卷进来，库静止时
#     真会删真机轮次的 `task_runs`。runner 显式排除它们，其余一模一样。
#     旧的「整个后端因 skipped=N 判 SKIP」也撤了：常态那 14 条零散 skip
#     不是「176 条整批没跑」，不该把整个后端标成 SKIP 还归因给采集窗口。
#   · 前端把 `*.mjs` 的 jsdom 验收纳入（原来只发现 `*.js`，11-09/11-10 新增的
#     12 个 `.mjs` 一个都没跑）。四个无法自动验收的历史资产显式标 SKIP 并写明
#     原因，不放进发现集合，也不允许被当成绿。
#
# 用法：
#   scripts/run-regression.sh        # 前后端 + 脚本用例 + 文档分层都跑
#   scripts/run-regression.sh fe     # 只跑前端
#   scripts/run-regression.sh be     # 只跑后端
#   scripts/run-regression.sh scripts # 只跑 scripts/netpulse.sh 的用例
#   scripts/run-regression.sh docs   # 只跑文档判据（含 --self-test 反向用例）
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WHAT="${1:-all}"

ok=0; skipped=0; failed=0
failed_names=()

hr() { printf '%s\n' "------------------------------------------------------------------------"; }

NODE_BIN="node"
[ -x /home/xumai/.workbuddy/binaries/node/versions/22.22.2/bin/node ] \
  && NODE_BIN=/home/xumai/.workbuddy/binaries/node/versions/22.22.2/bin/node

# 两个**已知不可自动验收**的历史资产：SKIP 不算通过，也不许伪装成 FAIL。
# 分别要 puppeteer-core + CDP :9222、要 `/tmp/np_batch_token.txt` 外部会话。
# 2026-11-29：原另外两个「旧 UI 文案断言」脚本已按 §30.15/§30.16 后文案重写
# 并转绿，移出这份名单、回到发现集合里正常验收——别再让「改过文案」成为
# 长期 SKIP 的借口（SKIP 不算通过，等于这两个脚本白挂着）。
HISTORICAL_SKIPS=(
  "test/2026-11-09-ui-smoke/smoke.mjs|需要 puppeteer-core 与浏览器 CDP :9222（沙箱走 jsdom）"
  "test/2026-11-09-batch-backup-smoke/smoke.mjs|需要外部会话 token 文件 /tmp/np_batch_token.txt"
)

run_fe() {
  echo "[前端] 静态校验 + jsdom 验收（不连设备、不写库）"
  hr
  local item rel reason f out code
  for item in "${HISTORICAL_SKIPS[@]}"; do
    rel="${item%%|*}"; reason="${item#*|}"
    skipped=$((skipped + 1))
    printf '  %-62s SKIP  %s\n' "$rel" "$reason"
  done
  # 用 for 而不是 `while read < <(...)`：这里的沙箱不提供 /dev/fd 进程替换。
  # 测试目录名只有字母数字与连字符，不含空格，按空白切分是安全的。
  for f in $(find "$ROOT/test" \( -name '*.js' -o -name '*.mjs' \) \
               | grep -E '/(check_|test_|pp_contract|render|smoke)' \
               | grep -Ev 'ui-smoke/smoke|batch-backup-smoke/smoke' \
               | sort); do
    rel="${f#"$ROOT"/}"
    out="$(cd "$ROOT" && "$NODE_BIN" "$f" 2>&1)"
    code=$?
    if [ "$code" -ne 0 ]; then
      failed=$((failed + 1)); failed_names+=("$rel")
      printf '  %-62s FAIL(exit=%s)\n' "$rel" "$code"
      printf '%s\n' "$out" | grep -E 'FAIL|Error|error' | head -3 | sed 's/^/       /'
    elif printf '%s' "$out" | grep -q 'SKIP'; then
      skipped=$((skipped + 1))
      printf '  %-62s SKIP  %s\n' "$rel" \
        "$(printf '%s' "$out" | grep -m1 'SKIP' | sed -E 's/^ *SKIP +//' | cut -c1-60)"
    else
      ok=$((ok + 1))
      printf '  %-62s OK    %s\n' "$rel" \
        "$(printf '%s' "$out" | grep -oE '((通过|合计) ?[0-9]+|[0-9]+ 通过|ALL OK)' | tail -1)"
    fi
  done
}

run_be() {
  echo
  echo "[后端] 离线全量 unittest（runner 已排除在线连库套件）"
  hr
  local out code result
  out="$(cd "$ROOT/backend" && SNMP_PROBE_ENABLED=0 LOAD_POLL_ENABLED=0 PYTHONPATH=. \
        .venv/bin/python "$ROOT/scripts/regression_runner.py" 2>&1)"
  code=$?
  result="$(printf '%s\n' "$out" | grep '^RESULT ' | tail -1)"
  if [ "$code" -ne 0 ]; then
    failed=$((failed + 1)); failed_names+=("backend/tests")
    printf '  %-58s FAIL(exit=%s)\n' "backend/tests" "$code"
    printf '%s\n' "$out" | tail -25 | sed 's/^/       /'
  else
    ok=$((ok + 1))
    printf '  %-58s OK    %s\n' "backend/tests" "${result:-退出码 0}"
    # 零散 skip 只作提示，不再把整个后端判成 SKIP（旧口径会给出错误的归因）。
    printf '%s\n' "$result" | grep -oE 'skipped=[0-9]+' | grep -v 'skipped=0' \
      | sed 's/^/       提示：/' || true
  fi
}

run_scripts() {
  echo
  echo "[脚本] netpulse.sh 的 env 三态读取（反向用例跑真函数，不是源码文本）"
  hr
  local rel="test/2026-11-29-trap-no-events/check_env_value.sh" out code
  out="$(cd "$ROOT" && bash "$rel" 2>&1)"; code=$?
  if [ "$code" -ne 0 ]; then
    failed=$((failed + 1)); failed_names+=("$rel")
    printf '  %-62s FAIL(exit=%s)\n' "$rel" "$code"
    printf '%s\n' "$out" | grep -E 'FAIL|期望|实际' | head -6 | sed 's/^/       /'
  elif printf '%s' "$out" | grep -q 'SKIP'; then
    skipped=$((skipped + 1))
    printf '  %-62s SKIP  %s\n' "$rel" \
      "$(printf '%s' "$out" | grep -m1 'SKIP' | sed -E 's/^ *SKIP[：: ]+//' | cut -c1-60)"
  else
    ok=$((ok + 1))
    printf '  %-62s OK    %s\n' "$rel" \
      "$(printf '%s' "$out" | grep -oE 'OK：.*' | tail -1)"
  fi
}

run_docs() {
  echo
  echo "[文档] 分层与计划管理判据（AGENTS.md「文档分层与计划管理」）"
  hr
  local out code
  out="$(cd "$ROOT" && python3 scripts/check-docs.py --self-test 2>&1)"; code=$?
  if [ "$code" -ne 0 ]; then
    failed=$((failed + 1)); failed_names+=("scripts/check-docs.py --self-test")
    printf '  %-58s FAIL(exit=%s)\n' "check-docs 反向用例" "$code"
    printf '%s\n' "$out" | grep -E 'FAIL' | head -3 | sed 's/^/       /'
  else
    ok=$((ok + 1))
    printf '  %-58s OK    %s\n' "check-docs 反向用例" "注入缺陷全部被抓到"
  fi
  out="$(cd "$ROOT" && python3 scripts/check-docs.py 2>&1)"; code=$?
  if [ "$code" -ne 0 ]; then
    failed=$((failed + 1)); failed_names+=("scripts/check-docs.py")
    printf '  %-58s FAIL(exit=%s)\n' "check-docs 当前仓库" "$code"
    printf '%s\n' "$out" | grep -E 'FAIL' | head -5 | sed 's/^/       /'
  elif printf '%s' "$out" | grep -q 'SKIP'; then
    skipped=$((skipped + 1))
    printf '  %-58s SKIP  %s\n' "check-docs 当前仓库" \
      "$(printf '%s' "$out" | grep -m1 'SKIP' | sed -E 's/^ *SKIP +//' | cut -c1-50)"
  else
    ok=$((ok + 1))
    printf '  %-58s OK    %s\n' "check-docs 当前仓库" "三条判据全过"
  fi
}

case "$WHAT" in
  fe)     run_fe ;;
  be)     run_be ;;
  scripts) run_scripts ;;
  docs)   run_docs ;;
  all)    run_fe; run_be; run_scripts; run_docs ;;
  *)      echo "用法：$0 [all|fe|be|scripts|docs]" >&2; exit 2 ;;
esac

echo
hr
echo "  合计：OK $ok / SKIP $skipped / FAIL $failed"
if [ "$failed" -gt 0 ]; then
  echo "  红了："
  printf '    - %s\n' "${failed_names[@]}"
  exit 1
fi
if [ "$skipped" -gt 0 ]; then
  echo
  echo "  注意：SKIP 不算通过。历史资产按各自原因整理或补齐环境；check-docs 的 SKIP 是归档判据尚无样本。别把 SKIP 当绿。"
fi
