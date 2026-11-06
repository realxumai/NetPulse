#!/usr/bin/env bash
# 放行 trap 接收端的 UDP 端口（firewalld）。
#
# ```bash
# sudo bash scripts/open-trap-firewall.sh 4162
# ```
#
# ## 为什么需要这个脚本
#
# 2026-11-06 花了两轮「0 条」才定位到：`firewalld` 的 `public` zone（`ens33` 就挂在它上面）
# 默认只放行 `ssh` / `mdns` / `dhcpv6-client` 和一个 `51820/udp`（WireGuard），
# **没有 trap 的 4162/udp**。包在 netfilter 层被丢，于是：
#
# - `tcpdump` **看得到**（AF_PACKET 钩子在 netfilter 之前）；
# - 应用 socket **收不到**；`usmStats*` 一个都不涨 ⇒ 看起来像「USM 认证失败」或「设备没发」；
# - docker 桥在 `docker` zone（trusted），从容器发出去的包能收到 ⇒ 会误判成「入站没问题」。
#
# 这条纪律要记牢：**「tcpdump 有包、应用没包」= 先查 netfilter**，别先查 USM。
#
# ## 为什么必须 `--permanent`
#
# `firewall-cmd --add-port` 不带 `--permanent` 只写运行时，**重启即失效**。
# 11-05 那次「上午能收、晚上重启后收不到」就是这个形态：
# `/etc/firewalld/zones/` 里从来没有 4162，运行时那条在重启时被丢掉。
# 所以这里两样都写：先运行时（立即生效），再永久（活过重启）。
set -euo pipefail

PORT="${1:-4162}"
PROTO="${2:-udp}"

if ! command -v firewall-cmd >/dev/null 2>&1; then
    echo "未安装 firewalld，跳过（若用 nftables/iptables 请手工放行 ${PORT}/${PROTO}）"
    exit 0
fi

if [[ "$(firewall-cmd --state 2>/dev/null || echo not-running)" != "running" ]]; then
    echo "firewalld 未运行，无需放行"
    exit 0
fi

# ens33 这类物理网卡挂在哪个 zone，就放行哪个 zone。**不要写死 public**：
# 换机器、换发行版缺省 zone 会变，写死就会「脚本跑成功、包还是 0 条」。
mapfile -t ZONES < <(firewall-cmd --get-active-zones --quiet 2>/dev/null | awk '/^[a-zA-Z]/{z=$1} /interfaces:/{for(i=2;i<=NF;i++) if ($i !~ /^(docker|br-|veth|virbr)/) print z}' | sort -u)
if [[ ${#ZONES[@]} -eq 0 ]]; then
    echo "找不到承载物理网卡的 zone，退回到默认 zone"
    mapfile -t ZONES < <(firewall-cmd --get-default-zone)
fi

for zone in "${ZONES[@]}"; do
    if firewall-cmd --zone="$zone" --query-port="${PORT}/${PROTO}" --quiet 2>/dev/null; then
        echo "运行时已放行：zone=${zone} ${PORT}/${PROTO}"
    else
        firewall-cmd --zone="$zone" --add-port="${PORT}/${PROTO}" >/dev/null
        echo "运行时已放行：zone=${zone} ${PORT}/${PROTO}（本次开机有效）"
    fi
    if firewall-cmd --permanent --zone="$zone" --query-port="${PORT}/${PROTO}" --quiet 2>/dev/null; then
        echo "永久配置已有：zone=${zone} ${PORT}/${PROTO}"
    else
        firewall-cmd --permanent --zone="$zone" --add-port="${PORT}/${PROTO}" >/dev/null
        echo "永久配置已写入：zone=${zone} ${PORT}/${PROTO}（重启后仍然有效）"
    fi
done

echo
echo "复核（运行时）："
for zone in "${ZONES[@]}"; do
    echo "  ${zone}: $(firewall-cmd --zone="$zone" --list-ports 2>/dev/null)"
done
