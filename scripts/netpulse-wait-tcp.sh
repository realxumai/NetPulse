#!/usr/bin/env bash
# systemd ExecStartPre 用的 TCP 就绪门：等若干 host:port 可连，等不到就退 1。
#
# 为什么需要它（2026-11-02 开机实测）：三个 unit 原先只 `After=network-online.target`，
# 跟 docker 没有任何顺序关系。本次开机 NetPulse 三个进程 11:11~11:12 就起来了，
# 而 `netpulse-redis-1` 容器 **11:21:14** 才起——中间 beat 与 worker 白重试 9 分钟
# （worker 打到 25/100 次重试）。Celery 自带重连，最后**确实自愈了**，所以这不是
# 正确性缺陷，只是空窗：那 9 分钟一次都没采，5m/1h 桶留下真实缺口。
#
# 这里用 bash 的 `/dev/tcp`，不依赖 python、redis-cli、nc——ExecStartPre 的 PATH 很干净，
# 少一个依赖就少一种「只有开机的服务看到、人工在终端里看不到」的差异。
#
# 用法：netpulse-wait-tcp.sh <最长等待秒> host:port [host:port ...]
# 退 1 是**有意的**：三个 unit 都带 `Restart=always`，起不来就按 `RestartSec` 再来一遍，
# 比让进程在里面空转重试更容易在 `systemctl status` 里看出来。
set -u

MAX_WAIT=${1:-90}
shift || true
if [ $# -eq 0 ]; then
    echo "用法：$0 <max_sec> host:port [host:port ...]" >&2
    exit 2
fi

deadline=$(( $(date +%s) + MAX_WAIT ))
while :; do
    missing=""
    for spec in "$@"; do
        host=${spec%%:*}
        port=${spec##*:}
        if (exec 3<>"/dev/tcp/${host}/${port}") 2>/dev/null; then
            exec 3<&- 3>&- 2>/dev/null || true
        else
            missing="${missing} ${spec}"
        fi
    done
    if [ -z "${missing}" ]; then
        echo "TCP 就绪：$*"
        exit 0
    fi
    now=$(date +%s)
    if [ "${now}" -ge "${deadline}" ]; then
        echo "等待 ${MAX_WAIT}s 超时，仍未就绪：${missing}" >&2
        # ★ 光报端口等于没报（2026-11-26 补）：这条消息出现在 journald 里，是开机场景下
        # **唯一会出现的一条**——systemd 自己重试，没人跑 netpulse.sh，所以 prereqs 里那些
        # 处置提示都到不了读者眼前。而两个依赖容器自 2026-11-26 起是 `restart: "no"`，
        # 开机根本不会自己回来，「端口不通」最常见的真实原因就是「没人 up」。
        # 只报端口会把人引去查网络与设备——RUNBOOK §7 明令先分「机器没开 / 依赖没起 /
        # 进程活着但不干活」三段，这一行就是把第二段直接递到手上。
        repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
        case "${missing}" in
            *6379*) echo "  先查 Redis 容器在不在跑（不是查网络）：docker ps -a --filter name=redis" >&2
                    echo "  起它：docker compose -f $repo/docker-compose.yml up -d redis" >&2 ;;
        esac
        case "${missing}" in
            *5236*) echo "  先查达梦容器在不在跑：docker ps -a --filter name=dm8-NetPulse" >&2
                    echo "  起它：docker compose -f $repo/docker-compose.yml up -d dm_NetPulse" >&2 ;;
        esac
        echo "  环境整体自查：$repo/scripts/netpulse.sh precheck" >&2
        exit 1
    fi
    sleep 2
done
