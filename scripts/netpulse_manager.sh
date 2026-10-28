#!/usr/bin/env bash
# NetPulse 服务管理交互菜单（包装 scripts/netpulse.sh，对应 netpulse_manager.ps1）。
# 前端页面由后端静态托管，前后台同一个 Python 进程（默认端口 8080），
# 所以对「前后台」统一做 启动 / 状态 / 重启 / 停止。
set -u

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(dirname "$SCRIPT_DIR")
SH="$SCRIPT_DIR/netpulse.sh"
RUNTIME="$ROOT/backend/.runtime"

show_log() {
    local out="$RUNTIME/server.out.log" err="$RUNTIME/server.err.log"
    if [ -f "$out" ]; then
        echo; echo "[日志] server.out.log 最近 30 行："; tail -n 30 "$out"
    else
        echo; echo "还没有 server.out.log（服务可能从未启动）。"
    fi
    if [ -f "$err" ]; then
        echo "[错误日志] server.err.log 最近 20 行："; tail -n 20 "$err"
    fi
}

"$SH" status > /dev/null 2>&1 || true
while true; do
    clear
    echo "============================================================"
    echo "          NetPulse 服务管理"
    echo "   前端页面由后端静态托管，单一进程即「前后台」"
    echo "   默认端口 8080（可用环境变量 NETPULSE_PORT 覆盖）"
    echo "============================================================"
    echo
    echo "   1. 启动服务（后台运行）"
    echo "   2. 查看状态（前后台）"
    echo "   3. 重启服务（后台运行）"
    echo "   4. 停止服务"
    echo "   5. 前台启动（调试用，Ctrl+C 停止）"
    echo "   6. 查看最近日志"
    echo "   0. 退出"
    echo
    read -r -p "请选择 [0-6]：" choice
    case "$choice" in
        1) echo "[启动] 后台运行 NetPulse …"; "$SH" start ;;
        2) echo "[状态] 前后台 …"; "$SH" status ;;
        3) echo "[重启] 停止并重新后台启动 …"; "$SH" restart ;;
        4) echo "[停止] 关闭 NetPulse …"; "$SH" stop ;;
        5) "$SH" foreground ;;
        6) show_log ;;
        0) echo "退出。"; exit 0 ;;
        *) echo "无效选择，请重新输入。" ;;
    esac
    echo
    read -r -p "按 Enter 返回菜单：" _ || exit 0
done
