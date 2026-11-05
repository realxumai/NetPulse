#!/usr/bin/env bash
# NetPulse 全量回归：前端静态校验 + 后端单测，一条命令跑完，三态收口。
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
#   **后端的 SKIP 还有一个入口**：`unittest` 的跳过只在汇总行写 `OK (skipped=N)`，
#   非 `-v` 时单条原因一个字都不出现。2026-11-04 起 `run_be` 也认这个数——
#   「批量写套件因为采集在跑而整批没跑」必须是 SKIP，不能报 OK。
#
# 用法：
#   scripts/run-regression.sh        # 前后端都跑
#   scripts/run-regression.sh fe     # 只跑前端
#   scripts/run-regression.sh be     # 只跑后端
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WHAT="${1:-all}"

ok=0; skipped=0; failed=0
failed_names=()

hr() { printf '%s\n' "------------------------------------------------------------------------"; }

run_fe() {
  echo "[前端] 静态校验脚本（不连设备、不写库）"
  hr
  # 用 for 而不是 `while read < <(...)`：这里的沙箱不提供 /dev/fd 进程替换。
  # 测试目录名只有字母数字与连字符，不含空格，按空白切分是安全的。
  local f rel out code
  for f in $(find "$ROOT/test" -name '*.js' \
               | grep -E '/(check_|test_|pp_contract)' | sort); do
    rel="${f#"$ROOT"/}"
    out="$(cd "$ROOT" && node "$f" 2>&1)"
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
        "$(printf '%s' "$out" | grep -oE '((通过|合计) ?[0-9]+|[0-9]+ 通过)' | tail -1)"
    fi
  done
}

run_be() {
  echo
  echo "[后端] unittest discover -s tests -t tests"
  hr
  local out code n
  out="$(cd "$ROOT/backend" && SNMP_PROBE_ENABLED=0 LOAD_POLL_ENABLED=0 PYTHONPATH=. \
        .venv/bin/python -m unittest discover -s tests -t tests 2>&1)"
  code=$?
  # **退出码 0 不等于「全跑过了」**：unittest 的 skip 只打在汇总行
  # `OK (skipped=N)`，非 `-v` 时单条原因一个字都不出现。2026-11-04 加的
  # `tests/dm_batch_guard` 就是走这条路——「周期采集在跑 → 批量写套件整批 SKIP」，
  # 按本脚本的三态口径那必须是 **SKIP 而不是 OK**，否则「176 条没跑」会伪装成通过。
  n="$(printf '%s' "$out" | grep -oE '\(skipped=[0-9]+\)' | tail -1 | tr -dc '0-9')"
  if [ "$code" -ne 0 ]; then
    failed=$((failed + 1)); failed_names+=("backend/tests")
    printf '  %-58s FAIL(exit=%s)\n' "backend/tests" "$code"
    printf '%s\n' "$out" | tail -25 | sed 's/^/       /'
  elif [ "${n:-0}" -gt 0 ]; then
    skipped=$((skipped + 1))
    printf '  %-58s SKIP  %s 条被跳过\n' "backend/tests" "$n"
    printf '       汇总：%s\n' "$(printf '%s\n' "$out" | grep -E '^(Ran |OK|FAILED)' | tr '\n' ' ')"
    printf '       跳过原因多半是「周期采集正在写同一个库」；要真跑批量写套件，\n'
    printf '       按安全顺序 stop netpulse-beat netpulse-worker 再跑，或显式 NETPULSE_ALLOW_DM_BATCH=1。\n'
  else
    ok=$((ok + 1))
    printf '  %-58s OK    %s\n' "backend/tests" \
      "$(printf '%s' "$out" | tail -3 | grep -oE 'Ran [0-9]+ tests?' | tail -1)"
  fi
}

case "$WHAT" in
  fe)  run_fe ;;
  be)  run_be ;;
  all) run_fe; run_be ;;
  *)   echo "用法：$0 [all|fe|be]" >&2; exit 2 ;;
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
  echo "  注意：SKIP 不算通过。那几项要真验起来，得按脚本里的提示把环境准备好"
  echo "        （浏览器 CDP :9222、:8090 第二实例、会话 token），别把 SKIP 当绿。"
fi
