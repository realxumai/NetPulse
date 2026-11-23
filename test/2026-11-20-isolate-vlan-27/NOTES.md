# `.27` 隔离 VLAN 下发包入册（2026-11-20）

## 目的

`isolate-vlan` 指令包此前只认 `.26` 的 `V200R010C00SPC600`，`.27`（`V200R024C00SPC500`）
在能力页一直显示「不可下发」。本轮按包自身的命令形态在 `.27` 上取证，通过后把 R024
加入 `config_pack.ISOLATE_VLAN_TESTED_FIRMWARES`。

**注意两份清单不同**：这次入的是「创建 VLAN」这个**包**的白名单；
`checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES`（端口 `port default vlan` **动作**）当时仍是 8 条、
不含 R024——`.27` 上从未跑过 `port default vlan`。
（**同日 11:19 已补齐**：动作证据见下节「端口隔离动作与准入」。）

## 现场

| 项 | 值 |
|---|---|
| 设备 | `switches.id=3172`，sysname `test`，`192.127.241.27` |
| 固件 | `V200R024C00SPC500` |
| 操作 | 只 `vlan batch 3500` → 读回 → `undo vlan batch 3500` |
| 安全 | per-host Redis 锁、先比 sysname、**不碰端口、不 save** |

## 结果（`evidence/c3-pack-3172-*.log`）

- 基线 sha256 `a8550edc1ad71a9b4f8b85f2efb3e42f349e4351cb913c9bc89f310b91dfd5b9`
- 下发 `vlan batch 3500`：`done`；`display vlan 3500` 存在，`Ports` 列为空
- 创建后 sha256 `bf9f1e728d3900a87995aac2ff0575e4b9abc73b7d89c54e5da165a5b9a763a5`
- `undo vlan batch 3500`（R024 有 `Continue?[Y/N]`，需应答）：VLAN 不存在
- 最终 sha256 与基线**逐字节相同**；`display saved-configuration | include 3500` 为空

## 入册后的验证

- `GET /api/v1/switch-capabilities`：`isolate_pushable=2`；`.27` 行
  `state=none / summary=无 VLAN 3500 / pushable=true`
- 能力页 `.27` 行显示「无 VLAN 3500 / 可下发」
- 产品 dry-run（`pack=isolate-vlan`, `switch_ids=[3172]`）：`planned`，
  计划 `vlan batch 3500`，**未执行**
- 定向用例 `test_isolate_vlan` / `test_switch_capability` / `test_config_pack_registry` 105 条全过

## 清理

- `.27` 上 VLAN 3500 已撤除，运行配置回基线，未 save
- 能力页 dry-run 只生成一张 `planned` 票据，没有写设备；票据保留为审计
- 无端口改动、无策略改动、`ENFORCE_MODE` 仍 `off`

## 端口隔离动作与准入（同日 11:19 补）

**动作证据**（`test/2026-10-21-firmware-whitelist/`，`results.json` 8→9 条，
`evidence/c3_3172_GigabitEthernet0_0_2.txt`）：目标口 `GigabitEthernet0/0/2`（ifIndex 8，
access，原 PVID 321），跑 `port default vlan 3500` → 读回 3500、`ifOper=1`、无 `shutdown`
→ 改回 321 → 整机 sha256 逐字节回基线 `bf9f1e72…`（此时 3500 已存在）→ **未 save**。

**显式例外**：该口 `mac_count=1`（测试笔记本）。用户明确 `.27` 是纯测试机、口上均为测试用、
可断网；生产设备仍守住 `mac_count=0`。`ISOLATE_VLAN_CONFIRMED_FIRMWARES` 8→9。

**准入实测**：454 策略改 `isolate_vlan(3500)`（`switch:3172`）+ `ENFORCE_MODE=apply`
（临时，测完需回 `off`）。下一轮：
- `GE0/0/2` 未授权 MAC `24:97:ed:1b:d3:29` → `block_records` 555，`isolate_vlan/success`，
  `cmd_sent` 为 `interface GigabitEthernet0/0/2` + `port default vlan 3500`，`original_vlan=321`；
  设备侧 PVID 3500、链路 `up up`；
- `GE0/0/1` 白名单设备 `00:2b:67:cf:24:52` 仍 `port default vlan 321`，无阻断记录。

**恢复语义**：被隔离终端不会因事后加入白名单自动恢复；需要解除/人工恢复，或打开策略
`auto_restore` 并给白名单补 `authorized_vlan`。`.26` 的 R024 未跑过此动作，不受影响。
