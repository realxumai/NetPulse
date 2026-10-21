# 2026-10-21 `shutdown` 固件白名单扩充 · 实测留档

**目的**：把 `checks.SHUTDOWN_TESTED_FIRMWARES` 从 2 条扩到 8 条。
这是退场计划 `test/2026-10-21-shutdown-first/` 的**第 1 步**。

**为什么必须先扩它**：`shutdown` 原来只有 2 种固件实测过（**10 台**），而 `isolate_vlan`
的固件白名单有 8 条（71 台）——**删掉 `isolate_vlan` 不会扩大可阻断面**，得先把 `shutdown`
扩到同样 8 种固件，减法才成立。

## 怎么跑

```powershell
cd backend
# 全部（每台约 30~60 秒）
.\.venv\Scripts\python.exe ..\test\2026-10-21-shutdown-whitelist\probe_shutdown.py
# 只跑指定设备
.\.venv\Scripts\python.exe ..\test\2026-10-21-shutdown-whitelist\probe_shutdown.py 2815
```

**跑之前先重跑一轮采集**（`POST /api/v1/collect/round`）：脚本有两条硬前置——
`switch_ports.mac_count` 必须是 0（口上有终端就等于真的踢人），
`switches.last_collect_time` 必须在 **30 分钟内**（旧值不算数）。

**全程不下发 `save`**：没保存的配置重启后自动失效，这是最后一道兜底。
任何一步判据不过就立刻 `undo shutdown`，`finally` 里再兜底查一次——
**绝不把端口留在 down 状态**。

## 结果：7/8 通过（跳过的 1 台是硬条件挡下的）

| 固件 | 设备 | 口（ifIndex） | 结论 |
|---|---|---|---|
| `V100R006C05` | 319 | `Ethernet0/0/1` (5) | **通过** |
| `V200R010C00SPC600` | 111 | `GigabitEthernet0/0/1` (5) | **跳过**：`mac_count=1`，口上有终端。该固件 2026-10-17 已实测入册，**不影响覆盖** |
| `V200R019C10SPC500` | 848 | `GigabitEthernet0/0/9` (14) | **通过** |
| `V200R020C10SPC500` | 882 | `GigabitEthernet0/0/8` (13) | **通过** |
| `V200R021C00SPC100` | 2873 | `GigabitEthernet0/0/38` (43) | **通过** |
| `V200R021C01SPC200` | 2820 | `GigabitEthernet0/0/22` (27) | **通过** |
| `V200R021C10SPC600` | 2815 | `GigabitEthernet0/0/18` (23) | **通过** |
| `V200R022C00SPC500` | 2892 | `GigabitEthernet0/0/10` (15) | **通过**（回归） |

每台的命令原文与回显在 `evidence/sd_<id>_<port>.txt`，判据结果在 `results.json`。

**四段判据全过才算通过**：

1. 下发 `shutdown` → 回显无 `Error:`；
2. 读回：配置里出现**独立一行 ` shutdown`**；SNMP `ifAdminStatus=2`、**`ifOperStatus=2`**；
   CLI PHY 列是 `*down`（星号 = 管理性关闭）；
3. `undo shutdown` → 回显无 `Error:`；读回配置里**没有** `shutdown` 行；`ifOperStatus` 回到 1；PHY 回到 up；
4. **running-config 哈希逐字节回基线**（下发后已变、恢复后与基线完全相同）。

## 本轮踩到的一处端口名陷阱

`switch_ports.port_name` **有时是 MAC 表 `Learned-From` 列的短名**（2815 那时是 `GE0/0/18`），
而设备接口视图**只认全名**（`GigabitEthernet0/0/18`）。用短名时
`interface GE0/0/18` 报 `Error: Wrong parameter found at '^' position.`，
**进接口视图就失败，命令一条都没发出去**；采集刷新成全名后才通过。
**阻断下发用的端口名必须能进接口视图**——407 那台 CE 的 24 个 `GE*` 口是短名，这条路上要单独处理。

## 采集侧的事实

本轮的 `mac_count` 来自 **2026-10-21 02:23 UTC 手工重跑的一轮采集**（`task_runs#272`，
**77/77 成功**，2 分 33 秒），不是库里 2 小时前的旧值。
上一轮（2026-10-21 00:06 UTC）曾有 **17 台 `partial_walk` 失败**（集中在 `192.127.241.45–.66`），
本轮**全部成功**——那次是瞬时问题，不是设备缺陷。

## 是否已回写 V7

| 内容 | 状态 |
|---|---|
| `shutdown` 清单 8 条、覆盖 71/77 台 | **已回写**，V7 §5.6 第 2 条、§15.9.2 ⑤、§十八（2026-10-21 10:5x） |
| 端口名短名/全名的陷阱 | **已回写**，V7 §5.6 第 2 条、§15.9.2 ⑤ |
| 「入册 ≠ 全网可阻断」（剩 6 台测不了） | **已回写**，V7 §十五 与 `AGENTS.md` |
| 清单内容断言 | **已落进单测**，`backend/tests/test_enforce_draft.py`（8 条逐一验可发、4 种测不了的逐一验拒绝） |

## 清理条件

第 5 步（删除 `isolate_vlan` 代码）完成、且 V7 与 `CHANGELOG.md` 已回写后可删本目录。

## 敏感信息

本目录**不含**真机 IP、community、口令、Token；设备只用 `switch_id` 指代。
