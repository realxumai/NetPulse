#!/usr/bin/env bash
# 反向用例：scripts/netpulse.sh 的 /etc/netpulse.env 三态读取（NOTES §六 B 第 5 条）。
#
# 直接 source 真脚本（NETPULSE_SCRIPT_LIB=1 只加载函数、不动作），用临时夹具与假 sudo
# 覆盖六种形态：root 可读 / 普通用户不可读但 sudo 可读 / sudo 被拒 / 键缺失 / 键=0 / 键=1。
# 断言跑的是**真函数**，不是源码文本；任一用例同时断言输出里不含夹具里的「凭据」哨兵。
#
# 三态口径（与 scripts/run-regression.sh 一致）：OK=全过；SKIP=环境不具备（root 无法模拟不可读）；
# FAIL=有用例失败（exit 1）。
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SH="$ROOT/scripts/netpulse.sh"
SECRET="do-not-print-me-7f3a"   # 夹具里的哨兵：任何输出都不许出现它
fails=0; passes=0; skips=0

ok()   { passes=$((passes + 1)); printf '  PASS  %s\n' "$1"; }
bad()  { fails=$((fails + 1));  printf '  FAIL  %s\n' "$1"; printf '        期望：%s\n        实际：%s\n' "$2" "$3"; }
skip() { skips=$((skips + 1));  printf '  SKIP  %s\n' "$1"; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# run_lib <env_file> <snippet> [额外 KEY=VALUE ...]
# 在新 bash 里加载真脚本，exports 里可设 SUDO=... 等；snippet 在加载后执行。
run_lib() {
    local envf=$1 snip=$2; shift 2
    env NETPULSE_SCRIPT_LIB=1 NETPULSE_ENV_FILE="$envf" NPF_SH="$SH" NPF_SNIP="$snip" "$@" \
        bash -c 'set --; source "$NPF_SH"; eval "$NPF_SNIP"' 2>&1
}

# ── 夹具 ────────────────────────────────────────────────────────────────
F_ONE="$TMP/key1.env";   printf 'TRAP_LISTENER_ENABLED=1\nSNMP_COLLECT_ENABLED=1\nNETPULSE_TEST_SECRET=%s\n' "$SECRET" > "$F_ONE"
F_ZERO="$TMP/key0.env";  printf 'TRAP_LISTENER_ENABLED=0\nNETPULSE_TEST_SECRET=%s\n' "$SECRET" > "$F_ZERO"
F_NOKEY="$TMP/nokey.env"; printf 'SNMP_COLLECT_ENABLED=0\nNETPULSE_TEST_SECRET=%s\n' "$SECRET" > "$F_NOKEY"
F_UNREAD="$TMP/unread.env"; printf 'TRAP_LISTENER_ENABLED=1\nNETPULSE_TEST_SECRET=%s\n' "$SECRET" > "$F_UNREAD"
cp "$F_UNREAD" "$TMP/unread-copy"   # 假 sudo 的可读副本（必须先复制再收紧权限）
chmod 000 "$F_UNREAD"

# 假 sudo：模拟「以 root 读到了」——不看权限，直接吐出一份同内容的可读副本。
# （不能让它 `cat` 原件：假 sudo 仍以当前用户运行，000 文件对属主也不可读。）
FAKE_SUDO="$TMP/fake-sudo"
printf '#!/usr/bin/env bash\n[ "$1" = "-n" ] && shift\nexec cat -- "%s"\n' "$TMP/unread-copy" > "$FAKE_SUDO"
chmod +x "$FAKE_SUDO"

# ── 1. 可直读（等价 root 可读）：state=ok / how=direct ──────────────────
out=$(run_lib "$F_ONE" 'env_value TRAP_LISTENER_ENABLED; echo "$ENV_READ_STATE|$ENV_LOAD_HOW|$ENV_VALUE"')
[ "$out" = "ok|direct|1" ] && ok "可直读：ok|direct|1" || bad "可直读" "ok|direct|1" "$out"

# ── 2. 不可读但 sudo 可读：state=ok / how=sudo ──────────────────────────
out=$(run_lib "$F_UNREAD" 'SUDO=$FAKE; env_value TRAP_LISTENER_ENABLED; echo "$ENV_READ_STATE|$ENV_LOAD_HOW|$ENV_VALUE"' FAKE="$FAKE_SUDO")
[ "$out" = "ok|sudo|1" ] && ok "不可读但 sudo 可读：ok|sudo|1" || bad "sudo 可读" "ok|sudo|1" "$out"

# ── 3. 不可读且 sudo 被拒：state=unreadable / why=sudo_denied ───────────
if [ "$(id -u)" -eq 0 ]; then
    skip "sudo 被拒：以 root 运行无法模拟不可读（真实环境用普通用户跑）"
else
    out=$(run_lib "$F_UNREAD" 'SUDO=false; env_value TRAP_LISTENER_ENABLED; echo "$ENV_READ_STATE|$ENV_LOAD_WHY|[$ENV_VALUE]"')
    [ "$out" = "unreadable|sudo_denied|[]" ] && ok "sudo 被拒：unreadable|sudo_denied" || bad "sudo 被拒" "unreadable|sudo_denied|[]" "$out"
    # 处置必须是「提权重跑」，不许说成「去改键」或「去装机」
    out=$(run_lib "$F_UNREAD" 'SUDO=false; require_trap_listener_enabled; echo rc=$?')
    case "$out" in
        *"sudo"*rc=1*) ok "sudo 被拒：处置指向提权（并返回 1）" ;;
        *) bad "sudo 被拒处置" "提示含 sudo 且 rc=1" "$out" ;;
    esac
    case "$out" in
        *装机*) bad "sudo 被拒处置" "不应出现「装机」（文件存在，不是缺失）" "$out" ;;
        *) ok "sudo 被拒：不误报为「文件不存在」" ;;
    esac
fi

# ── 4. 键缺失：state=missing ───────────────────────────────────────────
out=$(run_lib "$F_NOKEY" 'env_value TRAP_LISTENER_ENABLED; echo "$ENV_READ_STATE|$ENV_VALUE"')
[ "$out" = "missing|" ] && ok "键缺失：missing" || bad "键缺失" "missing|" "$out"
out=$(run_lib "$F_NOKEY" 'require_trap_listener_enabled; echo rc=$?')
case "$out" in
    *"没有 TRAP_LISTENER_ENABLED"*rc=1*) ok "键缺失：提示「文件里没有该键」并返回 1" ;;
    *) bad "键缺失提示" "含「没有 TRAP_LISTENER_ENABLED」且 rc=1" "$out" ;;
esac

# ── 5. 键=0：可读但未开启 ───────────────────────────────────────────────
out=$(run_lib "$F_ZERO" 'require_trap_listener_enabled; echo rc=$?')
case "$out" in
    *"TRAP_LISTENER_ENABLED='0'"*rc=1*) ok "键=0：提示 =0 并返回 1" ;;
    *) bad "键=0" "含 TRAP_LISTENER_ENABLED='0' 且 rc=1" "$out" ;;
esac

# ── 6. 键=1：放行 ──────────────────────────────────────────────────────
out=$(run_lib "$F_ONE" 'require_trap_listener_enabled; echo rc=$?')
[ "$out" = "rc=0" ] && ok "键=1：放行（rc=0）" || bad "键=1" "rc=0" "$out"

# ── 7. 文件不存在：missing_file，处置给装机命令 ─────────────────────────
MISS="$TMP/absent.env"
out=$(run_lib "$MISS" 'env_value X; echo "$ENV_READ_STATE|$ENV_LOAD_WHY"')
[ "$out" = "unreadable|missing_file" ] && ok "文件不存在：unreadable|missing_file" || bad "文件不存在" "unreadable|missing_file" "$out"
out=$(run_lib "$MISS" 'prereqs; echo rc=$?')
case "$out" in
    *"不存在"*"install -m 600"*) ok "文件不存在：处置给安装命令" ;;
    *) bad "文件不存在处置" "含「不存在」与 install 命令" "$out" ;;
esac

# ── 8. --no-check 不得跳过 env 检查（NOCHECK=1 仍要报） ─────────────────
out=$(run_lib "$MISS" 'NOCHECK=1; prereqs; echo "rc=$? problem=${PREREQ_ENV_PROBLEM:-}"')
case "$out" in
    *"不存在"*"problem=unreadable"*) ok "--no-check 仍检查 env（problem=unreadable）" ;;
    *) bad "--no-check 跳过 env" "仍输出文件不存在且 problem=unreadable" "$out" ;;
esac

# ── 9. precheck 的两种处置确实分得开（PREREQ_ENV_PROBLEM 取值） ─────────
out=$(run_lib "$F_ZERO" 'NOCHECK=1; prereqs >/dev/null; echo "problem=${PREREQ_ENV_PROBLEM:-}"')
[ "$out" = "problem=trap_off" ] && ok "开关=0 → problem=trap_off" || bad "trap_off 分支" "problem=trap_off" "$out"

# ── 10. 任何输出不得包含夹具里的凭据/全文（哨兵） ───────────────────────
leak=0
for envf in "$F_ONE" "$F_ZERO" "$F_NOKEY"; do
    for snip in 'collect_switch_line' 'require_trap_listener_enabled' 'prereqs' 'env_load; echo ok'; do
        out=$(run_lib "$envf" "$snip; NOCHECK=1" 2>&1)
        case "$out" in *"$SECRET"*) leak=1; printf '        泄漏来源：%s / %s\n' "$envf" "$snip" ;; esac
    done
done
[ "$leak" -eq 0 ] && ok "不打印 env 全文/凭据（哨兵未出现）" || bad "凭据泄漏" "输出不含 $SECRET" "见上方泄漏来源"

echo
if [ "$fails" -gt 0 ]; then
    echo "FAIL：$passes 通过 / $fails 失败 / $skips 跳过"
    exit 1
fi
if [ "$skips" -gt 0 ]; then
    printf 'SKIP：%s 通过 / %s 跳过（以 root 运行无法模拟「不可读」，请用普通用户重跑）\n' "$passes" "$skips"
    exit 0
fi
echo "OK：$passes 项全部通过"
