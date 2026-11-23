# NOTES：`.26` 上用产品执行器跑一次隔离（P3）

## 目的

不是再做一遍设备实验，而是让 2026-11-19 恢复的**产品代码**走真机：
`enforce_exec.execute(requested_action='isolate_vlan', target_vlan=3500)` 完成
「预检 → 快照 → `port default vlan 3500` → 回显 → 读回 → 链路 up」，
再用**产品采集解析器**（`walk_side_columns` + `parse_bridge_ifindex/parse_pvid`）
读回实时 PVID，最后恢复原 PVID、删除 VLAN、比对 running-config 哈希。

## 环境

| 项 | 值 |
|---|---|
| 设备 | `switches.id=111`，sysname `241.26\|4#3F_ICN`，`192.127.241.26` |
| 固件 | `V200R010C00SPC600`（在隔离白名单 8 条内） |
| 端口 | `GigabitEthernet0/0/9`（ifIndex 13），原 PVID 321 |
| 隔离目标 | VLAN 3500（临时创建，跑完删除） |
| 安全 | per-host Redis 锁、连上先比 sysname、全程不 `save`、finally 恢复 |

## 结论（2026-11-19 16:40）

- 首次执行被**产品自身的预检误拒**：`reason=vlan_carried`，一条命令未发。
  原因：`display vlan <vid>` 的**表头图例**固定含 `TG: Tagged;`，而
  `vlan_carried_by_trunk` 当时扫全文。已改为只读首列等于 VID 的行（含缩进续行），
  回归用例 `test_enforce_exec.py::ParseTests::test_vlan_carried_ignores_header_legend`。
- 修复后复跑：`execute` 返回 `success / tested_isolate`，命令
  `interface GigabitEthernet0/0/9` + `port default vlan 3500`；PHY/Protocol 均 up；
  SNMP 读回 `dot1qPvid=3500`（bridge=52、rows=52）；全程未 `save`。
- 恢复 `port default vlan 321`、`undo vlan batch 3500` 后
  running-config sha256 `d7d0362155ab67ac9f13fd199b02da09aa0c0e4112f91112db519e351db89480`
  与基线逐字节相同。
- `undo vlan batch` 在 R010 上**有 `Continue?[Y/N]` 交互**，脚本用
  `send_config_line(..., confirm_prompt='Continue?')` 应答；不应答时命令被静默取消。

## 证据

- `evidence/p3-20261119-163622.log`：修复前被 `vlan_carried` 拒绝的一次。
- `evidence/p3-20261119-164054.log`：修复后成功的一次（含 PVID 与最终哈希）。

## 回写

结论已回写 V7 §5.2 / §5.5 / §15.9.2 / §30.30 与 `CHANGELOG.md`
（2026-11-19 16:56:20）。`.27` 未做写入：其固件 `V200R024C00SPC500` 不在隔离白名单。
