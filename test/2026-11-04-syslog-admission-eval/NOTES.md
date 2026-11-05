# NOTES — syslog 触发准入：增量评估（2026-11-04）

## 目的

回答用户的诉求：**已登记交换机的官网资料里，syslog 能不能承载"设备接入交换机"的事件，
用它来触发准入判断。**

本轮是 2026-10-30 那轮（`test/2026-10-30-syslog-eval/`，判据在 V7 §22.7 / §15.12）的**增量复核**：
只做①按现场具体型号+固件逐份查官网、②用库里 `config_backups` 原文回答"现场有没有日志服务器"、
③补核 §1.6 全部开源项目的 syslog/trap 能力（2026-10-30 留的那笔债）、④用 2026-11-03/04 之后的
逐设备排程与 prefork 实测重算成本与延迟。

**未连设备、未下发任何命令、未改任何产品代码。**

## 做了什么

1. **只读查库 ×3**（`inventory_readonly.py`、`scan_backups_readonly.py`、`scan_backups_detail.py`，
   输出 `inventory_out.txt` / `config_backups_scan_out.txt` / `config_backups_detail_out.txt`）：
   77 台的型号×固件组合、2485 个端口行的角色构成、近 400 条 `collect_switch` 的单台耗时、
   77 台最新一份 `config_backups` 原文里的 `info-center` / `snmp-agent` / `mac-address` 全部命中行。
2. **读代码**：`collect_schedule.py`（逐设备 due/inflight/urge 三键与 Lua 抢跑）、
   `celery_app.py:116-194`（派发器每 10 秒、`room = W − inflight`）、`if_change.py`（`ifLastChange` 已能出精确时刻）。
3. **联网核实**：华为官方文档 15 份（含 3 份互证"通道 2 = loghost"）、
   RFC 1493 / 4188、Oxidized / LibreNMS / PacketFence / Netdisco / ntopng / SolarWinds 六家上游。
4. **本地 MIB 一手核对**：`vendor/mibs/huawei/HUAWEI-SWITCH-L2MAM-EXT-MIB`（`hwMacTrapAlarm`）
   与 `vendor/mibs/huawei/BRIDGE-MIB`（确认标准 BRIDGE-MIB 只有 newRoot / topologyChange）。

## 结论（一句话）

**判定不接 syslog（判据不变）；触发这一半 syslog 也没有独立收益——
A 信号 Trap 形态更好（varbind 带 ifIndex、INFORM 有应答、命令已真机核过），
B 信号按官方口径是 NOTIFICATION 而非日志，且现场 51 台的日志主机通道被显式限到 warning，
informational 级的 MAC 事件本来就被挡。真正该先做的是"降 `P`"的容量实测：
prefork 之后单台只要 4.65 秒、`W=10` 只用掉约 24% 槽位，`P=150 → 90` 不改设备就能把最坏延迟砍到 90 秒。**

## 证据强度

| 项 | 强度 |
|---|---|
| 77 台型号×固件、2485 端口、单台耗时 4.65/10.89 秒 | **库里真值**（只读 SELECT） |
| 51 台已配 loghost、3 个目的地、51 台 `channel 2 log level warning`、0 台 MAC 通知 / 0 台 target-host | **库里设备原文**（备份时间 2026-10-19~10-28，**是一次性人工备份，非持续刷新**） |
| 命令形态 `mac-address trap notification { aging \| learn \| all }`、接口视图、缺省未使能、interval 缺省 10 秒 | **【文档】** EDOC1100213108 / EDOC1100407960 逐字；款型归属由 EDOC1100407954 钉住 |
| `mac-address notification { aging \| learning \| all }` 属 CloudEngine 新平台族 | **【文档】** EDOC1100411508 |
| 通道 2 = loghost = 日志主机 | **【文档】** EDOC1100407960 表 1 / EDOC1100409148 参数表 / EDOC1100559988 表 6-4 三份互证 |
| 华为日志名是 `IFNET/4/IF_STATE` + `IFNET/4/LINK_STATE`（`LINK_UPDOWN`、`PHY_UPDOWN` 是 H3C 形态） | **【文档】** 四版日志参考逐字相同 |
| MAC 变化是 Trap（`hwMacTrapAlarm`），不是 syslog | **【文档 + 本地 MIB 原文】**，`MACCHANGE_TRAPINFO` 只有论坛帖 |
| `hwMacTrapMacInfo` 的字节布局 | **【未核实】** 无公开定义，必须真机样本 |
| 标准 BRIDGE-MIB 无 newMacAddress / ageMacAddress | **【本地 MIB 原文 + RFC 1493/4188】** |
| `V200R008C00SPC500`（1 台）该版文档 | **【取不到】** 官网无该版本在线文档 |
| `V100R006C05`（3 台）无该命令页 | **【文档负向证据】**，仍需真机 `?` 核 |
| 「日志 ID 中间那位 = BSD severity，4=warning、5=informational」 | **【常规推论】**，未在现场日志样本上复核 |
| Oxidized `extra/syslog.rb` → `RestClient.next` | **【源码逐字读到】**（GitHub Contents API，raw 域名本机不可达） |

## 三条容易踩的坑（本轮真实踩过/差点踩到）

1. **`model` 是达梦保留字**，裸 SQL 里必须写 `"model"`（与 `sql/dm8/001_schema.sql:61` 一致）——
   第一次跑就 `[CODE:-2007]`。
2. **`task_name` 是 `collect_switch`，不是 `poll_switch`**（celery 任务名 `netpulse.poll_switch`
   与库里 `task_runs.task_name` 不同名）。按 `poll_switch` 查会拿到 0 行，
   而"0 行"与"这轮没采到"在返回值上一样——第一版脚本就在这里静默拿到空样本。
3. **WebFetch 的一处摘要把"通道 2"读成"日志缓冲区"**，与三份文档表格相反（通道 4 才是 logbuffer）。
   **单句摘要不能当结论**，这种"参数名/编号"必须多取一份原文交叉——本仓库第 7 次同款形状。
   另：不要把 SNMP 章那句"不支持发送 Log 日志信息"外推成"MAC 事件不发 syslog"，它说的是通道方向。

## 脱敏

管理 IP、loghost 目的地址一律脱敏到前两段（脚本内 `mask_ip` / `re.sub`）。
**本轮没有 MAC 出现在输出里**，不涉及既有"MAC 不脱敏"例外。
`switches.ip_address`、口令、community、凭证档案内容一律未读取、未打印。

## 回写

- `V7 §22.7`：追加「2026-11-04 增量复核」块（前提反转、现场 51/77 已有 loghost 且通道 2 限 warning、
  命令形态澄清、日志名纠正、syslog vs Trap 对照、推荐"先降 P 再谈事件源"）。
- `V7 §4.1`：更正第 1 条——私有 `hwMacTrapAlarm` 是不需要 port-security 的 MAC 学习/老化 notification。
- `V7 §15.12`：九条必测项按本轮证据标注已关闭 / 仍开放，并收敛为四条。
- `V7 §1.6`：Oxidized / LibreNMS / PacketFence / Netdisco / ntopng / SolarWinds 六行各补一句
  「syslog/trap 事件源核查见 §22.7」。
- `CHANGELOG.md`：一条记录（含"为什么改"与撤销的那几条旧说法）。

## 清理条件

本目录可随时删除：判据以 `V7 §22.7 / §15.12 / §4.1` 与 `CHANGELOG.md` 为准。
脚本是纯只读查库，可复用；**不要在采集之外再往库里写任何东西**。

## 来源清单

华为：
- EDOC1100407954 案例适用的产品和版本说明
- EDOC1100213108 配置 MAC 地址告警功能（S300/S500/S2700/S5700/S6700/S7700 族）
- EDOC1100407960 V200R024C00 命令参考（`mac-address trap_notification`、`info-center_channel`、`info-center_source_channel`、`info-center_loghost`）
- EDOC1100277021 V200R022C00 配置指南-以太网交换 / EDOC1100276706 SNMP 配置注意事项
- EDOC1100064951 V200R013 命令参考（`snmp-agent trap enable feature-name l2ifppi trap-name hwmactrapalarm`）
- EDOC1100409148 YunShan `info-center monitor channel` / EDOC1100559988 V600R025C10 配置指南-系统管理
- EDOC1000178147 V200R011C10 日志参考 / EDOC1100459413 V200R024C10 日志参考
- EDOC1100333396 MIB 参考 BRIDGE-MIB / EDOC1000017231 V100R006 命令参考 / EDOC1100411508 CE V600R024C00
- 官方论坛（`L2IFPPI/5/MACCHANGE_TRAPINFO`，仅作旁证）https://forum.huawei.com/enterprise/cn/zh/forum-797.html

开源：
- https://github.com/ytti/oxidized/blob/master/extra/syslog.rb
- https://docs.librenms.org/Extensions/Syslog/ 与 /Extensions/SNMP-Trap-Handler/
- https://github.com/inverse-inc/packetfence/blob/devel/lib/pf/task/pfsnmp.pm
- https://github.com/netdisco/netdisco/wiki/Wishlist 与 https://github.com/netdisco/netdisco/issues/18
- https://www.ntop.org/guides/ntopng/advanced_features/syslog.html
- https://documentation.solarwinds.com/en/success_center/orionplatform/content/lm/lm-explore-olv.htm

一手 MIB/RFC：`vendor/mibs/huawei/HUAWEI-SWITCH-L2MAM-EXT-MIB`、`vendor/mibs/huawei/BRIDGE-MIB`、RFC 1493、RFC 4188。
