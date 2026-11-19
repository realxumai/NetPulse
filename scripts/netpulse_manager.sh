#!/usr/bin/env bash
# NetPulse 服务管理交互菜单（包装 scripts/netpulse.sh）。
#
# **★ 2026-11-02 起「服务」指 systemd 的三个 unit**（api / worker / beat，V7 §11.1），
# 不是单个 Web 进程。原先这个菜单只有「启动 / 停止 / 重启 / 前台」四项且只作用于
# `python -m netpulse.main`，于是「重启服务」根本不会重启 worker 与 beat——
# 改了采集代码或改了周期 `P`，界面看着是新的，beat 仍按旧schedule 投、worker 仍跑旧代码。
# 现在每一项都覆盖三个服务，并单列「临时实例（不含采集）」与日志入口。
set -u

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SH="$SCRIPT_DIR/netpulse.sh"

pause() { echo; read -r -p "按 Enter 返回菜单：" _ || exit 0; }

while true; do
    clear
    echo "============================================================"
    echo "          NetPulse 服务管理"
    echo "   服务 = SERVICES 6 个 unit：api / worker / enforce / maintenance / beat / ops（另加可选 trap-listener）"
    echo "   **少一个就不算「采集在跑」**：beat 投任务、worker 执行、api 只是让人看见"
    echo "   运行参数只有一份：/etc/netpulse.env（改完要 restart 才生效）"
    echo "============================================================"
    echo
    echo "   1. 启动服务（三个一起，含周期采集）"
    echo "   2. 查看状态（三服务 + 采集开关 + 最近一轮结果）"
    echo "   3. 重启服务（三个一起；改代码或改 P 之后用这一条）"
    echo "   4. 停止服务（三个一起）"
    echo "   5. 设为开机自启"
    echo "   6. 查看日志（选一个服务）"
    echo "   7. 临时实例：只起界面，**不启采集**（调试用）"
    echo "   0. 退出"
    echo
    read -r -p "请选择 [0-7]：" choice
    case "$choice" in
        1) echo "[启动] api + worker + beat …"; "$SH" start ;;
        2) echo "[状态] 三个服务 …"; "$SH" status ;;
        3) echo "[重启] 三个服务一起换掉 …"; "$SH" restart ;;
        4) echo "[停止] 关闭三个服务 …"; "$SH" stop ;;
        5) echo "[开机自启] …"; "$SH" enable ;;
        6)
            echo "看哪个服务的日志？ 1=api 2=worker 3=beat 4=enforce 5=maintenance 6=ops"
            read -r -p "请选择 [1-6]：" which
            case "$which" in
                1) "$SH" logs --service netpulse-api ;;
                2) "$SH" logs --service netpulse-worker ;;
                3) "$SH" logs --service netpulse-beat ;;
                4) "$SH" logs --service netpulse-enforce-worker ;;
                5) "$SH" logs --service netpulse-maintenance-worker ;;
                6) "$SH" logs --service netpulse-ops-worker ;;
                *) echo "无效选择。" ;;
            esac
            ;;
        7)
            echo "临时实例的端口（直接 Enter 用 8090）："
            read -r -p "> " tp
            if [ -n "$tp" ]; then
                "$SH" foreground --port "$tp"
            else
                "$SH" foreground --port 8090
            fi
            ;;
        0) echo "退出。"; exit 0 ;;
        *) echo "无效选择，请重新输入。" ;;
    esac
    pause
done
