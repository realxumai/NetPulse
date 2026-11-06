#!/usr/bin/env bash
# NetPulse 单机服务的启动 / 停止 / 重启 / 状态（Linux 版，对应 netpulse.ps1）。
#
# **★ 2026-11-02 起本脚本委托给 systemd 的 unit 列表**（V7 §11.1；当时是
# netpulse-api / netpulse-worker / netpulse-beat 三个，2026-11-04 加了
# netpulse-enforce-worker 与 netpulse-maintenance-worker，见下面 `SERVICES`）。
# 原先它只 `nohup python -m netpulse.main` 起一个 Web 进程，
# 于是出现「以为重启了、跑的却还是旧采集」：改代码或改 `P` 之后 `restart` 只换掉 API 进程，
# worker 仍是旧代码、beat 仍是旧周期（`beat_schedule()` 在模块导入时求值一次）。
# 现在 start/stop/restart 一律覆盖 `SERVICES` 里的全部服务，**不再有半启动这条路**。
#
# 需要 sudo：这些 unit 是系统级服务（V7 §11.1 定的部署形态）。本机已配 NOPASSWD，
# 没配的话脚本会把 sudo 的提示原样透给你。
#
# 只管 NetPulse 自己的服务，不管达梦、不管 Redis 容器（它们各自的 restart policy 负责），
# 但启动前会把两者当作前置条件探测一次（--no-check 跳过）。
#
# 用法：
#   ./scripts/netpulse.sh status
#   ./scripts/netpulse.sh start
#   ./scripts/netpulse.sh restart
#   ./scripts/netpulse.sh logs [--service netpulse-beat]
#   ./scripts/netpulse.sh enable            # 开机自启 SERVICES 里的全部服务
#   ./scripts/netpulse.sh foreground [--port 8090]   # 临时实例，**不含采集**，见该分支的警告
#   ./scripts/netpulse.sh init-admin                # 新建库首次管理员（随机口令只打印一次）
# 行尾必须是 LF（与仓库其他文件一致），改动后不要引入 CRLF。
set -u
IFS=$'\n\t'

ACT=status
PORT=0
NOCHECK=0
ONE_SERVICE=""
SERVICE_DIR=/etc/systemd/system
ENV_FILE=/etc/netpulse.env

# 这些服务是一个整体：少一个就是「半启动」，所以不允许分开列。
# **新增 unit 时只改这一行**（`status`/`start`/`stop`/`restart`/`enable` 都遍历它）。
#
# **★ 2026-11-06 唯一例外：`netpulse-trap-listener` 故意不进这个数组**（计划拍板 3）。
# 理由是它的开关是 `TRAP_LISTENER_ENABLED`（代码缺省关、只认显式 `=1`）——
# 放进数组就变成「装完即启，看到未开启就退出，`Restart=always` 每 5 秒重启一次」，
# 而 `status` 会显示一串 `activating`，看起来像服务坏了。
# 它要单独管：先在 `/etc/netpulse.env` 里显式写 `TRAP_LISTENER_ENABLED=1`，
# 再 `sudo systemctl enable --now netpulse-trap-listener`。
# 数组加不加由人工另行拍板——**别顺手加**，加了就等于替运维做了这个决定。
SERVICES=(netpulse-api netpulse-worker netpulse-enforce-worker netpulse-maintenance-worker netpulse-beat)

while [ $# -gt 0 ]; do
    case "$1" in
        start|stop|restart|status|enable|foreground|logs|init-admin) ACT=$1 ;;
        --port|-p) shift; PORT=${1:-0} ;;
        --service) shift; ONE_SERVICE=${1:-} ;;
        --no-check) NOCHECK=1 ;;
        *) echo "未知参数：$1" >&2; exit 2 ;;
    esac
    shift
done

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(dirname "$SCRIPT_DIR")
BACKEND="$ROOT/backend"
PYTHON="$BACKEND/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON=$(command -v python3)
PWD_FILE="$ROOT/dm8/netpulse.pwd"
RUNTIME="$BACKEND/.runtime"

# 需要 root 时才加 sudo；已经是 root 就不套一层。
SUDO=""
if [ "$(id -u)" -ne 0 ]; then SUDO="sudo"; fi

# 端口与采集开关都读 /etc/netpulse.env——**它是运行参数的唯一真相**（V7 §11.1），
# 脚本不再生造一份默认值，否则「脚本里看到的」和「服务实际跑出来的」又会分叉。
env_value() { # $1=KEY
    [ -r "$ENV_FILE" ] || return 0
    sed -n "s/^$1=//p" "$ENV_FILE" | tail -n1 | tr -d "\"' \t\r"
}

ENV_PORT=$(env_value NETPULSE_PORT)
[ -n "${ENV_PORT}" ] || ENV_PORT=8080
if [ "$PORT" -le 0 ]; then
    if [ -n "${NETPULSE_PORT:-}" ]; then PORT=$NETPULSE_PORT; else PORT=$ENV_PORT; fi
fi

units_installed() {
    local s
    for s in "${SERVICES[@]}"; do
        [ -f "$SERVICE_DIR/$s.service" ] || return 1
    done
    return 0
}

init_admin() {
    # 2026-11-05 B0-2：建表脚本不再写死 admin/admin。
    # 随机口令只在终端出现一次，**绝不**写进 /etc/netpulse.env 或任何文件。
    if [ ! -x "$PYTHON" ]; then
        echo "找不到 Python：$PYTHON" >&2; exit 1
    fi
    local user="${NETPULSE_ADMIN_USER:-admin}"
    echo "新建库首次管理员：$user（已存在则不改动）"
    echo "口令随机生成，只显示这一次；请立即保存，之后只能走改密接口重置。"
    (cd "$BACKEND" && PYTHONPATH="$BACKEND" NETPULSE_ADMIN_USER="$user" \
        "$PYTHON" -m netpulse.ensure_user)
}

install_hint() {
    echo "unit 没装到 $SERVICE_DIR/。装机步骤（一次即可）："
    echo "  sudo cp $SCRIPT_DIR/systemd/netpulse*.service $SERVICE_DIR/"
    echo "  sudo install -m 600 -o root -g root $SCRIPT_DIR/systemd/netpulse.env $ENV_FILE"
    echo "  sudo systemctl daemon-reload"
    # **不要在这里手写 unit 名单**：漏一个新 unit 就等于「装机装不出它」，
    # 而现象只是「那个队列没人消费」，跟服务没装一样难查。
    echo "  sudo systemctl enable --now ${SERVICES[*]}"
}

# 判「能不能连」就直接 TCP 连一次，超时 1.5 秒。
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
    echo "  这不是本脚本要停的东西：本脚本只停 systemd 的三个 unit。"
    echo "  要换端口跑临时实例：./scripts/netpulse.sh foreground --port 8091"
}

# 周期采集登记的判据：**只读那个开关，不改它**。
# 关掉 ≠ 坏了（V7 §27 同一条口径），所以这里只报状态，不做「帮他打开」的事。
collect_switch_line() {
    local v
    v=$(env_value SNMP_COLLECT_ENABLED)
    if [ "$v" = "1" ]; then
        local p="?"
        [ -r "$RUNTIME/collect_replicas.json" ] && p=$(sed -n 's/.*"period_sec"[ ]*:[ ]*\([0-9]*\).*/\1/p' "$RUNTIME/collect_replicas.json" | head -n1)
        echo "周期采集：开（SNMP_COLLECT_ENABLED=1，P=${p} 秒；改 P 后必须重启 beat，本脚本的 restart 已包含）"
    elif [ -z "$v" ]; then
        echo "周期采集：关（$ENV_FILE 里没有 SNMP_COLLECT_ENABLED，代码默认关）"
    else
        echo "周期采集：关（SNMP_COLLECT_ENABLED=$v）——beat 只会登记 status-maintenance，不会自动轮"
    fi
}

show_status() {
    local s st en bad=0
    for s in "${SERVICES[@]}"; do
        st=$($SUDO systemctl is-active "$s" 2>/dev/null)
        en=$($SUDO systemctl is-enabled "$s" 2>/dev/null)
        printf '  %-16s %s（开机自启：%s）\n' "$s" "${st:-unknown}" "${en:-unknown}"
        [ "$st" = active ] || bad=1
    done
    local pid; pid=$(listener_pid)
    if [ -n "$pid" ]; then
        echo "  Web 监听：端口 $PORT，PID $pid"
    elif port_listening; then
        echo "  Web 监听：端口 $PORT 被别人占着（看不到 PID），NetPulse 未必在跑"
    else
        echo "  Web 监听：端口 $PORT 没有监听"
    fi
    collect_switch_line
    echo "  beat 最近一次投递："
    $SUDO journalctl -u netpulse-beat --no-pager -n 200 2>/dev/null \
        | grep -E "Sending due task" | tail -n 2 | sed 's/^/    /'
    echo "  worker 最近一轮结果："
    $SUDO journalctl -u netpulse-worker --no-pager -n 300 2>/dev/null \
        | grep -E "collect_tick.*succeeded" | tail -n 1 | sed 's/^/    /'
    [ "$bad" -eq 0 ] && return 0 || return 1
}

prereqs() {
    local missing=0
    if ! units_installed; then
        echo "  - unit 没安装。"; install_hint; missing=1
    fi
    if [ ! -r "$ENV_FILE" ]; then
        echo "  - 运行参数文件不可读：$ENV_FILE（三个 unit 的 EnvironmentFile 都指向它）"
        echo "      装机：sudo cp $SCRIPT_DIR/systemd/netpulse.env $ENV_FILE"
        missing=1
    fi
    if [ "$NOCHECK" -eq 0 ]; then
        if ! tcp_probe 127.0.0.1 5236; then
            echo "  - 达梦在 127.0.0.1:5236 连不上（TCP 探测超时或拒绝）。api 一起来就会报错。"
            echo "      它是独立服务，不归本脚本管：先确认 dm8/docker-compose.yml 那套起着。"
            echo "      容器在跑却报这条，先查 docker ps 的端口映射与 IPv4 可达性，别急着重建容器。"
            missing=1
        fi
        # Redis 只挡得住采集，挡不住界面：它不可用时读可降级、写必须拒绝（V7 §2.4），
        # 界面还得开着让人看出「停摆」，所以这一条**只提示、不算失败**。
        if ! tcp_probe 127.0.0.1 6379; then
            echo "  提示：Redis 在 127.0.0.1:6379 连不上。worker/beat 的 ExecStartPre 会等它，"
            echo "        等不到就按 RestartSec 重试——**采集不会跑**，但界面照常能开。"
            echo "        起来一份：docker compose -f $ROOT/docker-compose.redis.yml up -d"
        fi
    fi
    return $missing
}

systemctl_do() { # $1=start|stop|restart|enable
    local act=$1 s failed=""
    if ! units_installed; then
        echo "三个 unit 没安装，本脚本不代替 systemd 起进程。"; install_hint; return 1
    fi
    if ! $SUDO systemctl "$act" "${SERVICES[@]}"; then
        echo "$act 失败（sudo 可能被拒绝，或 unit 有问题）。看：systemctl status netpulse-api"
        return 1
    fi
    if [ "$act" = stop ]; then
        sleep 1
        for s in "${SERVICES[@]}"; do
            [ "$($SUDO systemctl is-active "$s" 2>/dev/null)" = active ] && failed="$failed $s"
        done
        if [ -n "$failed" ]; then
            echo "仍在跑：$failed"; return 1
        fi
        echo "已停：${SERVICES[*]}"
        return 0
    fi
    # start/restart 后确认端口真的在听——旧脚本踩过的坑是「绑定失败但脚本报成功」。
    local i=0 pid=""
    while [ $i -lt 40 ] && [ -z "$pid" ]; do
        sleep 0.25
        pid=$(listener_pid)
        i=$((i+1))
    done
    for s in "${SERVICES[@]}"; do
        local st; st=$($SUDO systemctl is-active "$s" 2>/dev/null)
        printf '  %-16s %s\n' "$s" "${st:-unknown}"
        [ "$st" = active ] || failed="$failed $s"
    done
    if [ -n "$failed" ]; then
        echo "没起来：$failed"
        echo "  看日志：journalctl -u netpulse-worker -n 50   （就绪门等不到 Redis 会在这里说明）"
        return 1
    fi
    if [ -n "$pid" ]; then
        echo "已启动：界面 http://127.0.0.1:$PORT/，PID $pid"
    else
        echo "三个服务都是 active，但端口 $PORT 10 秒内没监听——看 journalctl -u netpulse-api"
        return 1
    fi
    collect_switch_line
    echo "  采集是不是真跑起来了别看这句，要等一轮落地：./scripts/netpulse.sh status"
    return 0
}

show_logs() {
    local s="${ONE_SERVICE:-netpulse-beat}"
    echo "── $s（journald，最近 40 行）──"
    # `--utc -o short-iso-precise` **不能省**：2026-11-05 起日志正文是 UTC，
    # 而行首那个时间戳是 journald 自己打的、按**本机时区**显示，改不动。
    # 不加 --utc 就会看到「行首 11:58 / 正文 03:58Z」——同一行两个时区，比原来更难读。
    $SUDO journalctl -u "$s" --utc -o short-iso-precise --no-pager -n 40 2>&1 | tail -n 40
}

case "$ACT" in
    status) show_status ;;
    start)
        if ! prereqs; then
            echo "前置条件不满足（见上），确实要跳过检查就加 --no-check。"; exit 1
        fi
        systemctl_do start
        ;;
    restart)
        # **停不下去就不算重启完成**：旧写法只看 API 进程，worker/beat 会带着旧代码继续跑。
        # 现在交给 systemd，它自己保证三个都被换掉；这里只负责**说清楚换了哪三个**。
        if ! prereqs; then
            echo "前置条件不满足（见上），确实要跳过检查就加 --no-check。"; exit 1
        fi
        systemctl_do restart
        ;;
    stop) systemctl_do stop ;;
    enable)
        if ! units_installed; then echo "unit 没安装。"; install_hint; exit 1; fi
        if ! $SUDO systemctl enable "${SERVICES[@]}"; then
            echo "设置开机自启失败（sudo 被拒绝？）"; exit 1
        fi
        echo "已设为开机自启：${SERVICES[*]}"
        ;;
    logs) show_logs ;;
    init-admin) init_admin ;;
    foreground)
        echo "!! 这是**临时实例**：只起 Web 进程，**不启 worker 与 beat**，"
        echo "!! 所以这一条命令**不会让周期采集跑起来**（周期采集走 systemd 三个 unit）。"
        echo "!! 用途是在不改 /etc/netpulse.env、不碰生产服务的前提下看界面或调试代码。"
        if [ ! -x "$BACKEND/.venv/bin/python" ]; then
            echo "虚拟环境不在：$BACKEND/.venv"; exit 1
        fi
        if port_listening; then
            foreign_listener_hint
        fi
        # 环境也从同一份文件读，避免「临时实例的开关和生产不一样」。
        if [ -r "$ENV_FILE" ]; then
            set -a; . "$ENV_FILE"; set +a
        fi
        echo "前台启动（端口 $PORT），Ctrl+C 停止。"
        (cd "$BACKEND" && NETPULSE_PORT="$PORT" exec "$PYTHON" -m netpulse.main)
        ;;
esac
