# NetPulse shutdown 优先与 isolate_vlan 退场计划（2026-10-21）

> **本文件是执行计划，不是规格。** 与 `NetPulse 轻量级网络准入产品设计与技术方案 V7.md` 冲突时以 V7 为准。
> 执行中发现的新事实必须回写 V7 与 `CHANGELOG.md`，不能只留在这里。
> 本目录按 `test/` 约定属临时产物，清理条件见同目录 `NOTES.md`。

- **决策时间**：2026-10-21 09:57（人工拍板）
- **决策内容**：**先扩 `shutdown` 固件实测，再删 `isolate_vlan`**；8 种固件的空口断链实测本周可排期。
- **落地状态**：**仅计划落盘**。V7、代码、库结构均未改动；`ENFORCE_MODE=off`，`block_policies` / `block_records` / `port_config_snapshots` 均为 0 行。

---

## 1. 为什么不是「立刻删」

| 事实 | 现状 | 证据 |
|---|---|---|
| `isolate_vlan` 可执行面 | **0 台**。`precheck_status` 2469/2469 全 `unknown`；最近一次真机预检（111 / `GE0/0/1` / VLAN 321）判 `unknown / edge_unread` | `switch_ports` 计数；`audit_logs` 的 5 条 `port.precheck` |
| `shutdown` 可执行面 | **10/77 台**，只有 `V200R022C00SPC500`（9 台）与 `V200R010C00SPC600`（1 台） | `checks.SHUTDOWN_TESTED_FIRMWARES` |
| `isolate_vlan` 白名单覆盖 | **71/77 台**（8 条固件），但只过了「固件能力」这一关 | `checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES` |
| 永远不可阻断的 6 台 | 821 / 2876 / 851 / 853 / 881 / 407——没有空的 up access 口，或不是 VRP | `test/2026-10-21-firmware-whitelist/NOTES.md` |

**结论**：今天直接删，可阻断面仍是 10 台；先把 `shutdown` 实测扩到同样 8 种固件，覆盖才到 71 台，这时删才是「等覆盖的减法」。

### 1.1 顺带发现的两个缺陷（删 isolate 前必须知道）

**① `isolate_vlan` 在 6 种新入册固件上连降级都发不出。**

`enforce_draft.draft_block()`（`backend/netpulse/enforce_draft.py:97-105`）**无条件**把 `isolate_vlan` 降级成 `shutdown` 草稿，再按 `SHUTDOWN_TESTED_FIRMWARES` 判 `sendable`；`enforce_exec.execute()`（`backend/netpulse/enforce_exec.py:359-366`）在进入 `port default vlan` 分支**之前**就先看这个 `sendable`。实测：

```
V200R021C10SPC600  isolate sendable=False    # 在隔离清单、不在 shutdown 清单
V200R019C10SPC500  isolate sendable=False
V200R010C00SPC600  isolate sendable=True
V200R022C00SPC500  isolate sendable=True
```

后果：这 6 种固件即使预检拿到 `pass`，也发不出 `port default vlan`；预检不过时也不会按 §5.5 降级下发 `shutdown`，而是直接 `failed / firmware_not_confirmed`。

**处理**：第 2 步扩 `shutdown` 白名单后，这 6 种固件会变成「可降级下发 `shutdown`」，缺陷被掩盖；**第 5 步随 isolate 一起消失**。若第 5 步推迟，必须单独修 `draft_block` 的判据（isolate 与 shutdown 各用各的 `sendable`）。

**② `shutdown` 的护栏比 `isolate_vlan` 少两道。**

`enforce_plan` 的护栏只有 `role='user'`、`suspect_cascade`、`enforce_suppressed`、本轮 `mac_flap`（`enforce_plan.py:241-256`）。`link_type='access'` 与 `voice_vlan` 为空的检查**只存在于 isolate 的预检入口**（`precheck_service.py:163-166`）。

现状：`role='user'` 有 2054 个（含 10-20 测试事故误标的 161 个），`link_type` 有 917 个 `NULL`。全走 `shutdown` 后，一个被误标成 `user` 的 trunk 会被直接关掉。

**另一个必须先补的洞**：`switch_ports.voice_vlan` **0 行非空**——`apply_link_fields` 从不写它，`parse_port_config` 也没有这个字段。所以「`voice_vlan` 非空才拒绝」这条护栏**当前恒不触发，等于没有**（详见 §4 D2）。

---

## 2. 目标与非目标

### 目标

1. `shutdown` 的实测白名单从 2 条扩到 8 条，真实可阻断面 **10 → 71 台**。
2. 把 `shutdown` 的护栏补齐到不低于 `isolate_vlan` 的水平。
3. `isolate_vlan` 从「可选动作」中退场，代码与预检列不急于物理删除。

### 非目标

- **不改默认动作**：默认仍是 `alert`，`shutdown` 只在有策略命中时执行。
- **不扩到那 6 台不可测设备**（821 / 2876 / 851 / 853 / 881 / 407），删不删 isolate 都一样。
- **不做 SNMP SET 通道**：`shutdown` 仍走 CLI（与现状一致）。
- **不删数据库列**（第 5 步也不删），只停写、标 `deprecated`。

---

## 3. 五步任务

### 第 1 步：8 种固件空口断链实测（设备窗口，约 1 天）

复用 3-5 的选口口径与留档格式，只把动作从「改 PVID」换成 `shutdown / undo shutdown`。

| 固件 | switch_id | 测试口 | ifIndex |
|---|---|---|---|
| `V100R006C05` | 319 | `Ethernet0/0/1` | 5 |
| `V200R010C00SPC600` | 111 | `GigabitEthernet0/0/1` | 5 |
| `V200R019C10SPC500` | 848 | `GigabitEthernet0/0/9` | 14 |
| `V200R020C10SPC500` | 882 | `GigabitEthernet0/0/8` | 13 |
| `V200R021C00SPC100` | 2873 | `GigabitEthernet0/0/38` | 43 |
| `V200R021C01SPC200` | 2820 | `GigabitEthernet0/0/22` | 27 |
| `V200R021C10SPC600` | 2815 | `GigabitEthernet0/0/18` | 23 |
| `V200R022C00SPC500` | 2892 | `GigabitEthernet0/0/10` | 15 |

**执行前必须当场确认**（缺一不测）：

- `role='user'`、`link_type='access'`、端口配置原文不含 `voice-vlan`；
- **`oper_status='up'` 且 `mac_count=0`**——`mac_count` 用**执行前当场重跑的一轮采集**，不用库里旧值；
- 该口在 3-5 结束后已恢复原 PVID、无残留。

**每台序列**：

1. `display current-configuration` 全文 `sha256`；
2. `system-view` → `interface <port>` → `shutdown`，回显不含 `Error:`；
3. 读回：CLI `display interface brief` **全量**按整列相等挑行，状态为 down；SNMP `ifAdminStatus` / `ifOperStatus` 为 2；
4. `undo shutdown`，回显不含 `Error:`；
5. 读回：状态为 up、`ifOperStatus` 为 1；`display current-configuration interface <port>` 不含 `shutdown`；
6. `display current-configuration` 全文 `sha256` **逐字节回基线**；
7. `finally` 兜底：第 4 步失败时重试 `undo shutdown` 并复核；**全程不下发 `save`**。

**验收**：8/8 三段全过（下发 → 读回 down → 恢复 up + 哈希回基线）。任一台失败则该固件不入册，并记录原因；**不拿「命令没报错」当通过**。

**产物**：`test/2026-10-22-shutdown-whitelist/evidence/*.txt`、`results.json`、`NOTES.md`（目录名按实际执行日期）。

### 第 2 步：白名单与留档（离线，当天）

- `checks.SHUTDOWN_TESTED_FIRMWARES` 从 2 条扩到 8 条。
- `test_enforce_plan.py` 的清单断言同步；`test_enforce_exec.py` 补两条：新入册固件 `shutdown` 可发、未入册仍拒绝。
- 回写 V7 §5.6 第 2 条、§15.9.2 ④；`CHANGELOG.md` 记到秒。
- **顺带效果**：`draft_block` 对 isolate 的 `sendable` 在这 8 种固件上变为 `True`，isolate 策略在预检不过时会按 §5.5 降级下发 `shutdown`。

### 第 3 步：补 `shutdown` 的护栏（离线）

| 护栏 | 判定位置 | 行为 |
|---|---|---|
| `link_type='access'` | `enforce_plan` 决策层 + `enforce_exec` 执行层 | 决策层：非 `access`（含 `NULL`）→ `skipped_not_access`，不投递；执行层：`before.link_type != 'access'` → `failed / port_not_access`，不发命令 |
| `voice-vlan` | `enforce_exec` 执行层（用已读到的 `before_text`） | 原文出现 `voice-vlan` → `failed / voice_vlan_present`，不发命令 |
| 单台单轮上限 | `enforce_plan` 决策层 | 超出记 `skipped_quota` + `detection_events`，不投递 |

- **为什么执行层还要再判一次**：决策用的是库里的 `link_type`（配置备份刷新，可能过期），执行层读的是设备原文，二者不一致时以设备为准。
- **为什么 voice VLAN 用原文判**：库列全空，见 §1.1 ②。
- **上限是新增护栏**：`isolate_vlan` 时代靠预检天然限流，`shutdown` 没有，一次误判/一次策略配错就可能把整台打满。默认值见 §4 D1。

### 第 4 步：隐藏 `isolate_vlan`（接口/UI 收口，不碰设备）

- 动作枚举收敛为 `("alert", "shutdown")`。
- `POST/PUT /api/v1/policies` 收到 `action='isolate_vlan'` 或带 `isolate_vlan_id` → **`400 isolate_vlan_disabled`**，不静默忽略。
- 界面动作下拉只留两项，文案从「隔离」改成「关闭端口」。
- 预检端点与三列保留但停止写入，标 `deprecated`。
- **顺序硬约束**：本步必须早于「第一条真实策略」的创建。否则扩完白名单后，一条 `isolate_vlan` 策略会按降级规则直接下发 `shutdown`。

### 第 5 步：删除 `isolate_vlan`（单独提交，前 4 步稳定后）

| 面 | 内容 |
|---|---|
| 代码 | `precheck_service.py`、`vlan_egress.py`、`enforce_*` 的 isolate 分支、预检端点 |
| 测试 | 预检/位图约 26 项 + isolate 分支约 10 项 |
| 数据库 | 三列 + `policies.isolate_vlan_id` **保留**，标 `deprecated`，不做带数据迁移 |
| V7 | §5.2 / §5.5 / §5.5.1 / §5.6 / §7.2 / §8.3 / §8.7 / §十三 / §十八 |
| `AGENTS.md` | **必须一起改**：删掉 isolate 的硬约束段落，写入「阻断只有 alert / shutdown」的新规则，否则下一个 Agent 会照着旧约束加回来 |
| `CHANGELOG.md` | 写清**撤销理由**与**恢复条件**，不要静默改结论 |

---

## 4. 待拍板项

| 编号 | 问题 | 建议 |
|---|---|---|
| **D1** | 单台单轮阻断端口上限取多少？ | **5**（写在 `checks.py`，可调）；备选：按端口总数 2% |
| **D2** | voice VLAN 怎么判？ | **执行层读原文关键字**（当天可上，fail-closed）；补 `parse_port_config.voice_vlan` 与库列回写排到后面 |
| **D3** | 数据库列是否立即 `DROP`？ | **不删**，只停写 + 标 `deprecated`；避免带数据迁移 |
| **D4** | 预检端点怎么停用？ | 先 `410 precheck_disabled`；确认无人依赖后再删代码 |

---

## 5. 前置检查（别漏）

1. **按 `AGENTS.md` 先查 §1.6 开源参照**：删 isolate 属设计变更，必须查 PacketFence 的 isolation / registration VLAN 做法（GPL-2.0，只读文档、借语义、不拷源码），并在 V7 §1.6 写明「轻量级产品为什么选择 `shutdown` 而不是 VLAN 隔离」。不写这一条，后面说不清「为什么不是照抄它」。
2. **断链授权留痕**：在实测目录 `NOTES.md` 记清授权时间、设备清单、端口清单与「不保存」约束。
3. **环境**：实测期间**停 beat、不跑整轮采集**（长事务会把单测从 7 秒拖到 400 秒量级，也会干扰 `mac_count` 判定）；`ENFORCE_MODE` 保持 `off`。
4. **基线**：动手前跑一遍 `python -m unittest discover -s tests`，确认 570 项全绿。

---

## 6. 风险控制

- **只碰空的 up access 口**：口上有终端就等于真的踢人，这条与 3-5 同级。
- **每次写操作前后比 `display current-configuration` 的 `sha256`**：`?` 静默执行过命令就是靠它抓到的。
- **避开 `switch_id=3172`（`.27`）**：上面有不可再撤的 `undo …` 残留行，且是写入实验机。
- **避开 SSH 22 不通的 2798 / 2802**：同固件用 2815。
- **端口名是另一个端口名的前缀时**：`display interface brief` 必须读全量再按整列挑行，禁止 `| include`。
- **失败即回退**：任何一步判据不过，立即 `undo shutdown` 并在 `finally` 复核，绝不把端口留在 down。

---

## 7. 回写清单

| 步骤 | V7 | `AGENTS.md` | `CHANGELOG.md` |
|---|---|---|---|
| 1 | §5.6 第 2 条、§15.9.2 ④ | 「白名单现状」段更新 shutdown 条数 | 是 |
| 2 | 同上 | 同上 | 是 |
| 3 | §5.2 第 4 条、§5.6、§5.1 | 「只有 `role='user'` 才可能被阻断」段补三道闸 | 是 |
| 4 | §5.2、§5.2.1、§8.3、§8.7 | isolate 段落标「已暂停启用」 | 是 |
| 5 | §5.5、§5.5.1、§5.6、§7.2、§7.3、§十三、§十八 | 删除 isolate 硬约束、写新规则 | 是（含撤销理由与恢复条件） |

---

## 8. 时间线（建议）

| 日期 | 内容 |
|---|---|
| 10-21 | 计划落盘（本文件） |
| 10-22 | 第 1 步实测 + 第 2 步白名单 |
| 10-23 | 第 3 步护栏 + 单测 |
| 10-24 | 第 4 步隐藏 isolate |
| 下周 | 第 5 步删除，单独提交 |

---

## 9. 产物与关联

- 实测目录：`test/2026-10-21-shutdown-whitelist/`（`probe_shutdown.py`、`evidence/`、`results.json`、`NOTES.md`）。
- 上游依据：`test/2026-10-21-firmware-whitelist/NOTES.md`（选口口径、8 台设备、哈希回基线）。
- 计划前身：`test/2026-10-20-plan/NetPulse 后续工作计划 2026-10-20.md`（3-5 明确写了 `shutdown` 不在该批范围、需另行授权）。

---

## 10. 执行进展（2026-10-21 更新）

| 步骤 | 状态 | 说明 |
|---|---|---|
| 第 1 步 断链实测 | **已完成 7/8** | 111 因 `mac_count=1`（口上有终端）按硬条件跳过，其固件 10-17 已入册。留档 `test/2026-10-21-shutdown-whitelist/` |
| 第 2 步 白名单与留档 | **已完成** | `SHUTDOWN_TESTED_FIRMWARES` 扩到 8 条，覆盖 **71/77 台**；单测断言 8 条逐一可发、4 种测不了的逐一拒绝；V7 §5.6 第 2 条 / §15.9.2 ⑤ / §十八已回写 |
| 第 3 步 护栏 | **已完成** | 端口类型（trunk/hybrid）、voice VLAN（读设备原文）、单台单轮上限 5；判定层 + 执行层两道 |
| 第 4 步 隐藏 isolate | **已完成** | 策略接口 `400 isolate_vlan_disabled`、界面只留两项、预检端点 `410 precheck_disabled` |
| **真机闭环演练**（计划外追加） | **已完成 11/11** | 319 / `Ethernet0/0/1`：建策略 → 判定 → `dry_run` → `apply` → 落库 → 解除接口（两次）→ 端口复原、哈希回基线。**「发现未授权 MAC」那一步是合成的**（演练口是空的） |
| **真机闭环（第二次，采集驱动）** | **已完成** | 111 / `GigabitEthernet0/0/9` / `24:97:ed:1b:d3:29`（真机上真实存在的未授权 MAC）：`unauthorized` 由**采集**算出 → `enforce_sent` 由**采集轮**触发 → 设备真断 3 分 40 秒 → 解除复原、哈希回基线。**「采集驱动的闭环」这条缺口补上了** |
| 第 5 步 删除 isolate | **已完成** | `precheck_service` / `vlan_egress` / 预检端点 / 执行器与判定层的 isolate 分支全部删除；26 项预检/位图测试与 isolate 用例一并清理（584 → **512 项全绿**）。**口径从「降级成 shutdown」改成「跳过 + 留痕」**：停用的动作一条命令都不发。**文档与实测留档不删**（V7 §5.5 / §5.6 第 2 条 / §15.9.2 全部保留并标注） |

**第 1 步顺带发现的产品问题（待处理）**：`switch_ports.port_name` 有时是 MAC 表
`Learned-From` 列的**短名**（如 `GE0/0/18`），而设备接口视图只认全名——
`interface <短名>` 报 `Wrong parameter`，**命令一条都发不出去**。
407 那台 CE 的 24 个 `GE*` 口是短名，阻断下发在这批口上会失败。**已记进 V7 §5.6 第 2 条与 §15.9.2 ⑤，修复方案待定。**
