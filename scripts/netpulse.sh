#!/usr/bin/env bash
# NetPulse 本机服务的启动 / 停止 / 重启 / 状态（Linux 版，对应 netpulse.ps1）。
#
# 原本只有一条命令：cd backend && .venv/bin/python -m netpulse.main
# 这个脚本把它包起来，补上手工做的三件事：
#   1. 停的时候按监听端口找 PID，不按进程名杀；
#   2. 启动前检查前置条件（.venv / 口令文件 / 达梦 5236 能不能连上）；
#   3. 日志落到 backend/.runtime/（已在 .gitignore 里）。
#
# 只管应用进程，不管达梦，也不管 Redis。用法：
#   ./scripts/netpulse.sh status
#   ./scripts/netpulse.sh start [--port 8081] [--no-check]
#   ./scripts/netpulse.sh foreground
# 行尾必须是 LF（与仓库其他文件一致），改动后不要引入 CRLF。
set -u
IFS=$'\n\t'

ACT=status
PORT=0
NOCHECK=0
while [ $# -gt 0 ]; do
    case "$1" in
        start|stop|restart|status|foreground) ACT=$1 ;;
        --port|-p) shift; PORT=${1:-0} ;;
        --no-check) NOCHECK=1 ;;
        *) echo "未知参数：$1" >&2; exit 2 ;;
    esac
    shift
done

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(dirname "$SCRIPT_DIR")
BACKEND="$ROOT/backend"
PYTHON="$BACKEND/.venv/bin/python"
PWD_FILE="$ROOT/dm8/netpulse.pwd"
RUNTIME="$BACKEND/.runtime"
LOG_OUT="$RUNTIME/server.out.log"
LOG_ERR="$RUNTIME/server.err.log"

if [ "$PORT" -le 0 ]; then
    if [ -n "${NETPULSE_PORT:-}" ]; then PORT=$NETPULSE_PORT; else PORT=8080; fi
fi

# 判「能不能连」就直接 TCP 连一次，超时照 ps1 的 1.5 秒。
tcp_probe() { # $1=host $2=port
    "$PYTHON" - "$1" "$2" <<'PYEOF' 2>/dev/null
import socket, sys
s = socket.socket()
s.settimeout(1.5)
try:
    s.connect((sys.argv[1], int(sys.argv[2])))
except Exception:
    sys.exit(1)
s.close()
PYEOF
}

# 找到占着端口的进程 PID；不是 netpulse 就输出空（别误杀无关进程）。
listener_pid() {
    local pid
    if command -v ss >/dev/null 2>&1; then
        pid=$(ss -lptn "sport = :$PORT" 2>/dev/null | sed -n 's/.*pid=\([0-9]*\).*/\1/p' | head -n1)
    else
        pid=$(lsof -t -i TCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -n1)
    fi
    [ -n "$pid" ] || return 0
    if tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q netpulse; then
        echo "$pid"
    fi
}

# 端口上有没有监听者（不管能否看到 pid）。非 root 用户看不到别人进程的 pid，
# `listener_pid` 会给空，但端口确实被占着——这两种情况必须分开。
port_listening() {
    ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]$PORT$"
}

foreign_listener_hint() {
    echo "端口 $PORT 已经有监听，但看不到它所属的进程（多半由其他用户启动）。"
    echo "  当前用户：$(id -un)。提权确认：sudo ss -lptn 'sport = :$PORT'"
    echo "  停止：sudo kill <PID>；或用 --port 换一个端口。"
}

show_status() {
    local pid; pid=$(listener_pid)
    if [ -n "$pid" ]; then
        echo "在跑：PID $pid，端口 $PORT"; return 0
    fi
    if ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]$PORT$"; then
        echo "端口 $PORT 被其他进程占着，但不是 NetPulse。"; return 1
    fi
    echo "没在跑：端口 $PORT 没有监听。"; return 2
}

stop_svc() {
    local pid; pid=$(listener_pid)
    if [ -z "$pid" ]; then
        if port_listening; then
            # **不能当「没有可停的进程」返回成功**：调用方（restart）会接着 start，
            # 新进程绑定失败退出，而旧进程继续跑旧代码——2026-10-30 实测踩到。
            foreign_listener_hint; return 1
        fi
        echo "没有可停的 NetPulse 进程。"; return 0
    fi
    echo "停止 PID $pid…"
    kill "$pid" 2>/dev/null || true
    local i=0
    while [ $i -lt 20 ]; do
        sleep 0.25
        [ -z "$(listener_pid)" ] && [ -z "$(ss -ltn 2>/dev/null | awk '{print $4}' | grep -E "[:.]$PORT$")" ] && break
        i=$((i+1))
    done
    if [ -n "$(ss -ltn 2>/dev/null | awk '{print $4}' | grep -E "[:.]$PORT$")" ]; then
        # 最常见成因：进程属于别的用户（例如 root 起的），`kill` 无权限但不报错。
        # 必须把「谁还占着」说出来——否则调用方只能看到一句「已启动/已在跑」。
        local owner
        owner=$(ps -o user= -p "$pid" 2>/dev/null | tr -d ' ')
        echo "端口没有在预期时间内释放，请手工确认占用进程。"
        echo "  仍占用：PID $pid，属主 ${owner:-未知}（当前用户：$(id -un)）"
        [ "$owner" = "root" ] && [ "$(id -un)" != "root" ] \
            && echo "  需要提权：sudo kill $pid（或用 --port 换端口）"
        return 1
    fi
    echo "已停。"; return 0
}

prereqs() {
    local missing=0
    if [ ! -x "$PYTHON" ]; then
        echo "  - 虚拟环境不在：$PYTHON"
        echo "      装依赖：cd backend && python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt"
        missing=1
    fi
    if [ ! -f "$PWD_FILE" ]; then
        echo "  - 达梦口令文件不在：$PWD_FILE"
        echo "      它是 NETPULSE_PASSWORD 的默认值；也可以改用环境变量 NETPULSE_PASSWORD"
        missing=1
    fi
    if [ ! -f "$RUNTIME/master.key" ]; then
        # 不是错。首次启动会自己生成，凭证密文都用它加密，删掉等于全部凭证读不出来。
        echo "  提示：master.key 还没有，首次启动会自动生成。生成后不要删。"
    fi
    if [ "$NOCHECK" -eq 0 ]; then
        if ! tcp_probe 127.0.0.1 5236; then
            echo "  - 达梦在 127.0.0.1:5236 连不上（TCP 探测超时或拒绝）。应用启动即报错。"
            echo "      它是独立服务，不归本脚本管：先确认 dm8/docker-compose.yml 那套起着。"
            echo "      容器在跑却报这条，先查 docker ps 的端口映射与 IPv4 可达性，别急着重建容器。"
            missing=1
        fi
    fi
    return $missing
}

start_svc() {
    if ! prereqs; then
        echo "前置条件不满足（见上），确实要跳过检查就加 --no-check。"; return 1
    fi
    if [ -n "$(listener_pid)" ]; then
        echo "已经在跑了。要重启请用 restart。"; return 0
    fi
    if port_listening; then
        # 端口被看不到 pid 的进程占着（别人启的）。直接往下走会让新进程绑定失败、
        # 10 秒后才在错误日志里看到 Errno 98，提示方向完全指错。
        foreign_listener_hint; return 1
    fi
    mkdir -p "$RUNTIME"
    echo "启动 NetPulse：端口 $PORT，日志 $LOG_OUT"
    (cd "$BACKEND" && NETPULSE_PORT="$PORT" nohup "$PYTHON" -m netpulse.main \
        >> "$LOG_OUT" 2>> "$LOG_ERR" & echo $! > "$RUNTIME/netpulse.pid")
    local pid i=0
    pid=$(listener_pid)
    while [ $i -lt 40 ] && [ -z "$pid" ]; do
        sleep 0.25
        pid=$(listener_pid)
        i=$((i+1))
    done
    if [ -n "$pid" ]; then
        echo "已启动：PID $pid，界面 http://127.0.0.1:$PORT/"
        echo "  日志：tail -n 30 '$LOG_OUT'"
        return 0
    fi
    echo "10 秒内没有监听端口，启动多半失败了。看错误日志："
    [ -f "$LOG_ERR" ] && tail -n 20 "$LOG_ERR" | sed 's/^/  /'
    return 1
}

case "$ACT" in
    status) show_status ;;
    start) start_svc ;;
    stop) stop_svc ;;
    restart)
        # **停不下去就不能开新的**。旧写法是 `stop_svc >/dev/null; start_svc`：
        # 停失败的提示被丢掉、返回值被忽略，start 接着打印「已经在跑了」并返回 0，
        # 结果是「以为重启了、跑的还是旧代码」（2026-10-30 实测踩到，见 CHANGELOG）。
        if ! stop_svc; then
            echo "重启中止：旧进程没有停下，新进程未启动（当前跑的仍是旧代码）。" >&2
            exit 1
        fi
        start_svc
        ;;
    foreground)
        echo "前台启动（端口 $PORT），Ctrl+C 停止。"
        (cd "$BACKEND" && NETPULSE_PORT="$PORT" exec "$PYTHON" -m netpulse.main)
        ;;
esac
