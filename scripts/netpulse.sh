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
# **★ 依赖容器不归本脚本启停，但启动前必须过它们这一关（2026-11-26 改口径）。**
# 根目录 `docker-compose.yml` 里达梦与 Redis 都是 `restart: "no"`（人工拍板，见 V7 §11.1
# 第 1 条的撤销框）——**开机后不会有任何策略把它们带回来**。原先这句注释写的是「它们各自的
# restart policy 负责」，那句话现在反过来不成立了，照它做就会得到「七个 unit 全 active、
# 界面能开、采集零轮次」。所以 `start` / `restart` 之前先查三层：
# **容器在不在 → 起没起 → 宿主端口通不通**，缺就拒绝并打印该跑的 `up -d` 命令。
# 只想先把环境查清楚不动服务：`precheck`。
#
# 用法：
#   ./scripts/netpulse.sh status
#   ./scripts/netpulse.sh precheck              # 只查 unit / /etc/netpulse.env / 两个依赖容器
#   ./scripts/netpulse.sh start                 # 检查通过才启动（--no-check 跳过检查）
#   ./scripts/netpulse.sh start --allow-no-redis  # Redis 缺也起：界面要开着看「采样过期」，但采集不会跑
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
ALLOW_NO_REDIS=0
ONE_SERVICE=""
SERVICE_DIR=/etc/systemd/system
# 允许测试指向夹具：`NETPULSE_ENV_FILE=... scripts/netpulse.sh precheck`。
# 生产一律是 /etc/netpulse.env（各 unit 的 EnvironmentFile 也写死它）。
ENV_FILE=${NETPULSE_ENV_FILE:-/etc/netpulse.env}

# 这些服务是一个整体：少一个就是「半启动」，所以不允许分开列。
# **新增 unit 时只改这一行**（`status`/`start`/`stop`/`restart`/`enable` 都遍历它）。
#
# **2026-11-27 人工拍板：`netpulse-trap-listener` 纳入 SERVICES。**
# 从此 start/stop/restart/status/enable 都覆盖 trap 接收端，不再需要单独 systemctl。
# 功能仍由 `TRAP_LISTENER_ENABLED=1` 控制；未显式开启时 `prereqs()` 会在启动前拒绝，
# 避免出现「其他服务已启动、trap 却干净退出」的半启动状态。
SERVICES=(netpulse-api netpulse-worker netpulse-enforce-worker netpulse-maintenance-worker netpulse-beat netpulse-ops-worker netpulse-trap-listener)

while [ $# -gt 0 ]; do
    case "$1" in
        start|stop|restart|status|enable|foreground|logs|init-admin|precheck) ACT=$1 ;;
        --port|-p) shift; PORT=${1:-0} ;;
        --service) shift; ONE_SERVICE=${1:-} ;;
        --no-check) NOCHECK=1 ;;
        --allow-no-redis) ALLOW_NO_REDIS=1 ;;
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
#
# **★ 2026-11-29 三态读取（`test/2026-11-29-trap-no-events/` §六 B）。**
# 该文件是 `root:root 600`，而 unit 由 systemd(PID1) 以 root 读 `EnvironmentFile=`
# 再降权到 `User=`，所以「普通用户读不到」是**正常配置**，不是文件坏了（RUNBOOK §5.3）。
# 旧实现 `[ -r ] || return 0` 把「读不到」和「键不存在」折成同一个空值，于是
# `precheck` 会报「TRAP_LISTENER_ENABLED 没开」——把人引去改一个其实已经 =1 的键。
# 现在：直接可读就读；不可读则 `sudo -n cat`（**非交互**，不会卡在口令提示上）；
# 仍失败就显式报「读不到」并给出处置，**绝不折成空值**。
ENV_CONTENT=""     # 最近一次成功读到的全文（只在进程内使用，不打印）
ENV_LOAD_HOW=""    # direct | sudo | ""（未读）
ENV_LOAD_WHY=""    # missing_file | unreadable | sudo_denied | read_error
ENV_READ_STATE=""  # ok | missing | unreadable（env_value 的返回值三态）
PREREQ_ENV_PROBLEM=""  # unreadable | trap_off（prereqs 留给 precheck 分处置用）
env_load() {
    ENV_CONTENT=""; ENV_LOAD_HOW=""; ENV_LOAD_WHY=""
    if [ ! -e "$ENV_FILE" ]; then ENV_LOAD_WHY="missing_file"; return 1; fi
    if [ -r "$ENV_FILE" ]; then
        if ENV_CONTENT=$(cat -- "$ENV_FILE" 2>/dev/null); then ENV_LOAD_HOW="direct"; return 0; fi
        ENV_LOAD_WHY="read_error"; return 1
    fi
    # `-n` 不能省：状态查询与 precheck 常在非交互终端里跑，等口令会挂住。
    if [ -z "$SUDO" ]; then ENV_LOAD_WHY="unreadable"; return 1; fi
    if ENV_CONTENT=$($SUDO -n cat -- "$ENV_FILE" 2>/dev/null); then
        ENV_LOAD_HOW="sudo"; return 0
    fi
    ENV_LOAD_WHY="sudo_denied"; return 1
}

env_value() { # $1=KEY；值放 ENV_VALUE（**不要写成 $(env_value …)，那会把三态留在子 shell 里丢掉**）
    ENV_VALUE=""; ENV_READ_STATE=""
    if ! env_load; then ENV_READ_STATE="unreadable"; return 0; fi
    if ! printf '%s\n' "$ENV_CONTENT" | grep -q "^$1="; then ENV_READ_STATE="missing"; return 0; fi
    ENV_READ_STATE="ok"
    ENV_VALUE=$(printf '%s\n' "$ENV_CONTENT" | sed -n "s/^$1=//p" | tail -n1 | tr -d "\"' \t\r")
}

# 「读不到」与「文件不存在」的处置不同：前者是权限问题（服务不受影响），后者要装机。
# 两种都必须给出**具体命令**，不许只说一句不可读。
env_unreadable_hint() { # $1=行首缩进
    local p=${1:-  }
    if [ "$ENV_LOAD_WHY" = "missing_file" ]; then
        echo "${p}- 运行参数文件不存在：$ENV_FILE（各 unit 的 EnvironmentFile 都指向它）"
        echo "${p}  装机：sudo install -m 600 -o root -g root $SCRIPT_DIR/systemd/netpulse.env $ENV_FILE"
        return
    fi
    echo "${p}- 运行参数文件读不到：$ENV_FILE（$ENV_LOAD_WHY）。"
    echo "${p}  unit 由 PID1 以 root 读入后再降权，**服务本身不受影响**；"
    echo "${p}  受影响的是本脚本要读开关：请用 \`sudo ./scripts/netpulse.sh ...\` 重跑，"
    echo "${p}  或让当前用户能非交互读取（\`sudo -n cat $ENV_FILE\` 成功）。"
    echo "${p}  **不要 chmod / 改属主 / cp 模板覆盖**（RUNBOOK §5.3）。"
}

# trap 接收端已纳入 SERVICES（2026-11-27 人工拍板）。它仍保留显式开关，
# 但启动前必须拦下来：否则其他 unit 已经启动，接收端却因开关关闭而干净退出，
# 形成难以解释的半启动状态。
require_trap_listener_enabled() {
    local v
    env_value TRAP_LISTENER_ENABLED; v=$ENV_VALUE
    if [ "$ENV_READ_STATE" = unreadable ]; then
        env_unreadable_hint "  "
        echo "    无法确认 TRAP_LISTENER_ENABLED 是否为 1，按**未确认**拦下。"
        return 1
    fi
    if [ "$v" = "1" ]; then return 0; fi
    if [ "$ENV_READ_STATE" = missing ]; then
        echo "  - trap 接收端未开启：$ENV_FILE 里没有 TRAP_LISTENER_ENABLED（代码默认关）"
    else
        echo "  - trap 接收端未开启：TRAP_LISTENER_ENABLED='$v'，需要显式设置为 1"
    fi
    echo "    已纳入 SERVICES，未开启时拒绝 start/restart，避免其他服务先起来。"
    return 1
}

env_value NETPULSE_PORT; ENV_PORT=$ENV_VALUE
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
    # **`root:root 600` 是目标形态，不是待修的权限问题**：unit 由 systemd(PID1) 以 root
    # 读 `EnvironmentFile=` 后再降权到 `User=xumai`，所以普通用户直接跑本脚本读不到
    # 属于正常（RUNBOOK §5.3）。本脚本会自动改试 `sudo -n cat`；仍失败就报「读不到」，
    # 处置是**用 sudo 跑脚本**，不是 chmod / 改属主。
    echo "  # $ENV_FILE 保持 root:root 600：unit 由 root 读入后降权，服务不受影响；"
    echo "  # 普通用户直接跑本脚本读不到它属正常，请用 sudo 跑本脚本，不要 chmod。"
    # **不要在这里手写 unit 名单**：漏一个新 unit 就等于「装机装不出它」，
    # 而现象只是「那个队列没人消费」，跟服务没装一样难查。
    # 用 printf 而不是 `${SERVICES[*]}`：本脚本 `IFS=$'\n\t'`，`[*]` 会按第一个 IFS 字符
    # （换行）连接——打印出来是七行，**照抄进终端只会起第一个**。
    printf '  sudo systemctl enable --now'; printf ' %s' "${SERVICES[@]}"; printf '\n'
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
    echo "  这不是本脚本要停的东西：本脚本只停 SERVICES 里的 ${#SERVICES[@]} 个 unit。"
    echo "  要换端口跑临时实例：./scripts/netpulse.sh foreground --port 8091"
}

# 周期采集登记的判据：**只读那个开关，不改它**。
# 关掉 ≠ 坏了（V7 §27 同一条口径），所以这里只报状态，不做「帮他打开」的事。
collect_switch_line() {
    local v
    env_value SNMP_COLLECT_ENABLED; v=$ENV_VALUE
    case "$ENV_READ_STATE" in
        unreadable)
            echo "周期采集：不知道（$ENV_FILE 读不到：$ENV_LOAD_WHY；用 sudo 跑本脚本再查）"
            return ;;
        missing)
            echo "周期采集：关（$ENV_FILE 里没有 SNMP_COLLECT_ENABLED，代码默认关）"
            return ;;
    esac
    if [ "$v" = "1" ]; then
        local p="?"
        [ -r "$RUNTIME/collect_replicas.json" ] && p=$(sed -n 's/.*"period_sec"[ ]*:[ ]*\([0-9]*\).*/\1/p' "$RUNTIME/collect_replicas.json" | head -n1)
        # **2026-11-06 更正**：原来这里写「改 P 后必须重启 beat」，那是 2026-11-02 锚定排程之前的口径。
        # 11-03 起 beat 只投固定的 10 秒看门狗（`COLLECT_WATCHDOG_SEC`），`P` 由
        # `collect_schedule.finish()` **每轮结算时现读**，所以改 P 从下一轮就生效。
        # **仍要重启的是 `SNMP_COLLECT_ENABLED`**：它在 `beat_schedule()` 里决定要不要注册
        # `collect-huawei`，而 `beat_schedule()` 在 import 时求值一次。两件事不要混成一句，
        # 混了的后果是「为了改 P 顺手重启 beat」或「以为改了开关不用重启」。
        echo "周期采集：开（SNMP_COLLECT_ENABLED=1，P=${p} 秒；改 P 不用重启 beat，改开关要重启 beat）"
    elif [ -z "$v" ]; then
        echo "周期采集：关（SNMP_COLLECT_ENABLED 键值为空，代码默认关）"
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
        # **2026-11-06**：看不到 PID 不等于「被别人占着」。在 `hidepid`、受限命名空间或
        # 非 root 的 `ss` 里，端口确实在听但 Process 列是空的，而 api 本身是好的——
        # 原句会把人引去查「谁抢了 8080」，方向从一开始就错了。用 systemd 状态交叉判一次。
        if [ "$($SUDO systemctl is-active netpulse-api 2>/dev/null)" = active ]; then
            echo "  Web 监听：端口 $PORT 在听（PID 不可见；systemctl 显示 netpulse-api active）"
        else
            echo "  Web 监听：端口 $PORT 被别人占着（看不到 PID），且 netpulse-api 不是 active"
        fi
    else
        echo "  Web 监听：端口 $PORT 没有监听"
    fi
    collect_switch_line
    echo "  beat 最近一次投递："
    $SUDO journalctl -u netpulse-beat --no-pager -n 200 2>/dev/null \
        | grep -E "Sending due task" | tail -n 2 | sed 's/^/    /'
    # **2026-11-06 修**：原来这里 grep 的是 `collect_tick.*succeeded`，而 2026-11-03 改为
    # 逐设备轮询之后，采集任务叫 `netpulse.poll_switch`（派发器是 `netpulse.collect_dispatch`），
    # `collect_tick` 已经不存在了——这个 grep **永远返回空**，于是采集跑得好好的，
    # `status` 那行也是空白。空白会被读成「采集没跑」，而这恰好是最需要看准的一处。
    #
    # 除最后一条原文，另给一个「最近 5 分钟成功台次」：最后一条可能是两小时前的，
    # 单看它分不出「刚采过」和「停了很久」。台次而不是台数——同一台 5 分钟内可能采两次。
    echo "  worker 最近一次采集（poll_switch）："
    $SUDO journalctl -u netpulse-worker --no-pager -n 600 2>/dev/null \
        | grep -E "poll_switch.*succeeded" | tail -n 1 | sed 's/^/    /'
    local recent
    recent=$($SUDO journalctl -u netpulse-worker --since "-5 min" --no-pager 2>/dev/null \
        | grep -c "poll_switch.*succeeded")
    # 括号里的归因只在「开关确实是 1」时成立；读不到 env 或开关为 0 时不许照挂
    # （否则「不知道」会被写成「开关=1 而这里是 0 ⇒ 采集没在跑」这条假结论）。
    local hint=""
    env_value SNMP_COLLECT_ENABLED
    [ "$ENV_READ_STATE" = ok ] && [ "$ENV_VALUE" = "1" ] \
        && hint="（开关=1 而这里是 0 ⇒ 采集没在跑，按 RUNBOOK §7 查）"
    echo "    最近 5 分钟成功 ${recent:-0} 台次${hint}"
    [ "$bad" -eq 0 ] && return 0 || return 1
}

# ── 依赖容器的三层检查：在不在 → 起没起 → 端口通不通 ──────────────────
# 为什么不照旧只探端口（2026-11-26 改）：根目录合并后的 `docker-compose.yml` 里
# 两个服务都是 `restart: "no"`，**开机后没有任何策略会把它们带回来**，而七个 unit 是
# systemd `enabled` 的。于是「5236/6379 连不上」在这种情况下九成是**没人 up**，
# 只报端口不通会把人引去查网络、防火墙、设备——RUNBOOK §7 那条「先分三段：
# 机器没开 / 依赖没起 / 进程活着但不干活」说的就是这件事。
COMPOSE_FILE="$ROOT/docker-compose.yml"
# service 名（compose 里的键）  期望容器名  宿主端口
DEP_SPECS=(
    "dm_NetPulse|dm8-NetPulse|5236"
    "redis|netpulse-redis-1|6379"
)

DOCKER_SEEN=""
docker_available() {
    if [ -n "$DOCKER_SEEN" ]; then return "$DOCKER_SEEN"; fi
    if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
        DOCKER_SEEN=0
    else
        DOCKER_SEEN=1
    fi
    return "$DOCKER_SEEN"
}

# 先按 compose 标签找（服务名唯一，且不依赖容器名的命名规则），
# 找不到再按容器名兜底——手工 `docker run` 起来的实例没有标签。
docker_ids() { # $1=ps 参数(-a 或空) $2=svc $3=cname
    local ids
    ids=$(docker ps $1 -q \
            --filter "label=com.docker.compose.service=$2" 2>/dev/null)
    [ -n "$ids" ] || ids=$(docker ps $1 -q --filter "name=^${3}\$" 2>/dev/null)
    printf '%s' "$ids"
}

# 打印四态之一：absent / stopped / listening_failed / ready
dep_state() { # $1=svc $2=cname $3=port
    local svc=$1 cname=$2 port=$3 exist run
    if ! docker_available; then
        if tcp_probe 127.0.0.1 "$port"; then echo ready; else echo unknown; fi
        return
    fi
    exist=$(docker_ids -a "$svc" "$cname")
    [ -n "$exist" ] || { echo absent; return; }
    run=$(docker_ids "" "$svc" "$cname")
    [ -n "$run" ] || { echo stopped; return; }
    if tcp_probe 127.0.0.1 "$port"; then echo ready; else echo listening_failed; fi
}

# $1=svc 的回显文案前缀，让「不知道」和「没有」在输出里分得开
dep_report() { # $1=svc $2=cname $3=port $4=hard(1=缺了就不许启动)
    local svc=$1 cname=$2 port=$3 hard=$4 st
    st=$(dep_state "$svc" "$cname" "$port")
    case "$st" in
        ready)
            echo "  ✓ $cname（$svc）运行中，127.0.0.1:$port 可连"
            return 0 ;;
        absent)
            echo "  - 容器不存在：$svc（应叫 $cname）。从没 up 过，或已被 compose down 掉。" ;;
        stopped)
            echo "  - 容器在但**没在跑**：$cname（restart: no，开机不会自己回来）。" ;;
        listening_failed)
            echo "  - 容器在跑，但 127.0.0.1:$port 连不上。先查端口映射：docker port $cname"
            echo "      以及容器内服务是否就绪：docker logs --tail 40 $cname —— **别急着重建容器**。" ;;
        unknown)
            # docker 不可用且端口也不通：只能报「不知道」，不许写成「容器不在」——
            # 那会让人去 `up -d`，而真实原因可能是 dockerd 没起来。
            echo "  ? 查不到 $svc 的容器状态（本机 docker 命令或守护进程不可用），"
            echo "    且 127.0.0.1:$port 也不通。先确认 dockerd 在不在：systemctl is-active docker" ;;
    esac
    if [ "$svc" = "dm_NetPulse" ]; then
        echo "      起它：docker compose -f $COMPOSE_FILE up -d dm_NetPulse"
        echo "      达梦不通时 api 一起来就全是错，所以这一条**没有降级选项**。"
        return 1
    fi
    echo "      起它：docker compose -f $COMPOSE_FILE up -d redis"
    if [ "$ALLOW_NO_REDIS" -eq 1 ]; then
        echo "      已加 --allow-no-redis：Redis 坏时界面更该开着让人看见「采样过期」（V7 §2.4），"
        echo "      但 **worker/beat 的采集不会跑**，这不算启动成功。"
        return 0
    fi
    echo "      没有 Redis，服务起来也只是「全 active、采集零轮次」那种最难查的形态"
    echo "      （RUNBOOK §7 第一行）。确实要先只开界面：加 --allow-no-redis。"
    return 1
}

prereqs() {
    local missing=0 spec
    if ! units_installed; then
        echo "  - unit 没安装。"; install_hint; missing=1
    fi
    # **env 可读性与 trap 开关永远检查**：`--no-check` 只跳过下面依赖容器那一段。
    # 跳过它等于放行「起得来但不采集 / 接收端干净退出」的半启动状态。
    PREREQ_ENV_PROBLEM=""
    if ! env_load; then
        env_unreadable_hint "  "
        PREREQ_ENV_PROBLEM="unreadable"
        missing=1
    elif ! require_trap_listener_enabled; then
        PREREQ_ENV_PROBLEM="trap_off"
        missing=1
    fi
    if [ "$NOCHECK" -eq 0 ]; then
        echo "依赖容器检查（达梦 / Redis，见 $COMPOSE_FILE；两个都是 restart: no，开机不自启）："
        for spec in "${DEP_SPECS[@]}"; do
            IFS='|' read -r d_svc d_cname d_port <<< "$spec"
            dep_report "$d_svc" "$d_cname" "$d_port" 1 || missing=1
        done
    fi
    return $missing
}

systemctl_do() { # $1=start|stop|restart|enable
    local act=$1 s failed=""
    if ! units_installed; then
        echo "unit 没安装（应装：${SERVICES[*]}），本脚本不代替 systemd 起进程。"; install_hint; return 1
    fi
    # **2026-11-06 加**：Celery 收到 SIGTERM 是温关机（跑完手上任务再退），worker 与 enforce
    # 的 `TimeoutStopSec=420`。有一台正在跑长任务时，`stop`/`restart` 停在原地**最长 7 分钟
    # 是正常的**，不打印这句就会被读成卡死。**别因此 kill -9**：那会留下 per-host 锁与
    # inflight 租约与 per-host 锁（TTL 300 秒）：残留会让个别设备最多晚 5 分钟
    # 才重新被采（inflight 由 reap() 第一跳回收）。**2026-11-06 更正**：这里原写
    # 「轮次锁上界 30 分钟」，那是整轮时代的口径——逐设备化后全局 RoundLock
    # 已不在生产路径上，别再按 30 分钟去等。现象仍是
    # 「服务全 active、界面正常、采集零轮次」——与 RUNBOOK §7 第一条同一个坑。
    if [ "$act" = stop ] || [ "$act" = restart ]; then
        echo "（$act：Celery 温关机，有长任务时最长等 420 秒；不要 kill -9，会留残锁）"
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
    elif port_listening; then
        # **2026-11-06**：看不到 PID 但端口在听，是「不可见」不是「没起来」。
        # 原写法会在这里 return 1，把一次成功的启动报成失败。
        echo "已启动：界面 http://127.0.0.1:$PORT/（PID 不可见，端口在听）"
    else
        echo "${#SERVICES[@]} 个服务都是 active，但端口 $PORT 10 秒内没监听——看 journalctl -u netpulse-api"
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

# **测试钩子**：`NETPULSE_SCRIPT_LIB=1` 时只定义函数、不执行任何动作，
# 供 `test/2026-11-29-trap-no-events/check_env_value.sh` 直接调用 env_value /
# require_trap_listener_enabled / prereqs——断言跑的是真函数，不是源码文本。
if [ "${NETPULSE_SCRIPT_LIB:-0}" = "1" ]; then
    return 0 2>/dev/null || exit 0
fi

case "$ACT" in
    status) show_status ;;
    precheck)
        # 只查环境不动服务：开机后 / 交接前 / 怀疑「active 但没采集」时先跑这一条。
        if prereqs; then
            echo "前置条件满足，可以 start/restart。"
        else
            # **「读不到」与「开关没设 1」处置不同**（§六 B 第 4 条）：
            # 前者是权限，重跑要提权；后者才去 sudoedit 改键。混成一句会把人引错方向。
            case "${PREREQ_ENV_PROBLEM:-}" in
                unreadable)
                    echo "前置条件不满足：**$ENV_FILE 读不到（$ENV_LOAD_WHY）**，不是开关没开。"
                    echo "  按上面的提示用 sudo 重跑本脚本；不要改文件权限。" ;;
                trap_off)
                    echo "前置条件不满足：文件可读，但 TRAP_LISTENER_ENABLED 不是 1"
                    echo "  （缺失或为 0，见上面那条）——用 \`sudoedit $ENV_FILE\` 改成 1。" ;;
            esac
            echo "前置条件不满足（见上面的 - / ? 行）。"
            if [ -z "${PREREQ_ENV_PROBLEM:-}" ]; then
                echo "  按 RUNBOOK §6：先起依赖容器，再 start。"
            fi
            exit 1
        fi
        ;;
    start)
        if ! prereqs; then
            echo "前置条件不满足（见上）。跳过全部检查加 --no-check；只想先开界面加 --allow-no-redis。"; exit 1
        fi
        systemctl_do start
        ;;
    restart)
        # **停不下去就不算重启完成**：旧写法只看 API 进程，worker/beat 会带着旧代码继续跑。
        # 现在交给 systemd，它自己保证 SERVICES 里的 unit 都被换掉；这里只负责**说清楚换了哪些**。
        if ! prereqs; then
            echo "前置条件不满足（见上）。跳过全部检查加 --no-check；只想先开界面加 --allow-no-redis。"; exit 1
        fi
        systemctl_do restart
        ;;
    stop) systemctl_do stop ;;
    enable)
        if ! units_installed; then echo "unit 没安装。"; install_hint; exit 1; fi
        if ! require_trap_listener_enabled; then exit 1; fi
        if ! $SUDO systemctl enable "${SERVICES[@]}"; then
            echo "设置开机自启失败（sudo 被拒绝？）"; exit 1
        fi
        echo "已设为开机自启：${SERVICES[*]}"
        ;;
    logs) show_logs ;;
    init-admin) init_admin ;;
    foreground)
        echo "!! 这是**临时实例**：只起 Web 进程，**不启 worker 与 beat**，"
        echo "!! 所以这一条命令**不会让周期采集跑起来**（周期采集由 systemd 的 beat/worker 负责）。"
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
        else
            echo "!! 读不到 $ENV_FILE（root:root 600），**临时实例不会继承生产开关**；"
            echo "!! 要和生产一致请用 sudo 跑这条命令（以 root 运行即可直读）。"
        fi
        echo "前台启动（端口 $PORT），Ctrl+C 停止。"
        (cd "$BACKEND" && NETPULSE_PORT="$PORT" exec "$PYTHON" -m netpulse.main)
        ;;
esac
