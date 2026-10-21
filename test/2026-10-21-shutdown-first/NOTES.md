# 2026-10-21-shutdown-first — 执行计划留档

## 本目录是什么

存放 **2026-10-21 拍板的执行计划**：先把 `shutdown` 的固件实测扩到 8 种，再让 `isolate_vlan` 退场。

**不是规格，也不是设备验证产物。** 判据与结论以
`NetPulse 轻量级网络准入产品设计与技术方案 V7.md` 与 `CHANGELOG.md` 为准。

| 文件 | 内容 |
|---|---|
| `NetPulse shutdown 优先与 isolate_vlan 退场计划 2026-10-21.md` | 决策依据、五步任务、验收判据、待拍板项 D1–D4、回写清单、执行进展 |
| `trial_block_chain.py` / `trial_results.json` | **真机闭环（第一次）**：判定层喂**合成**的未授权事件，其余全是产品代码 + 真实设备。11 步全过 |
| `trial_collect_driven.py` / `trial_collect_results.json` | **真机闭环（第二次，采集驱动）**：用真机上真实存在的未授权 MAC，`unauthorized` 事件**由采集算出**。**这是补上「发现那一步」的那一轮** |

## 两次真机闭环的区别（别混说）

| | 第一次（`trial_block_chain.py`） | 第二次（`trial_collect_driven.py`） |
|---|---|---|
| 目标口 | 319 / `Ethernet0/0/1`（**空的**） | 111 / `GigabitEthernet0/0/9`（**有真实设备**） |
| 「发现未授权 MAC」 | **合成事件** | **采集自己算出来的** |
| 驱动方式 | 脚本直接调判定层与执行器 | **采集轮**（`POST /api/v1/collect/round`） |
| 覆盖到的 | 判定 → 护栏 → 快照 → 下发 → 读回 → 落库 → 解除 → 复原 | 同左，**外加「发现 → 命中策略 → 投递」这一段** |
| 设备影响 | 空口，无人受影响 | **那台设备真的断了约 3 分 40 秒**（07:45:06 → 07:48:46），已复原 |

**第一次的口径限制（当时写进 V7 的）**：「没有事件就没有阻断可投」——**第二次把这条限制补掉了**。

## 验证目的 / 设备信息

**第二次闭环的设备**：111（`192.127.241.26` / S5720-52P-LI-AC / V200R010C00SPC600），
端口 `GigabitEthernet0/0/9`（ifIndex 13，`role='user'`、`link_type='access'`、无 voice VLAN、`mac_count=1`），
MAC `24:97:ed:1b:d3:29`（台账 `is_authorized=False`、**不在白名单**）。
策略：`port` 级 `shutdown`（`scope_key=port:111:13`），验证后**已停用**（`scope_key` 置 NULL）。

**四种模式各走一轮采集，事件类型一级一级变**：
`no_policy`（无策略）→ `enforce_held`（`off`，判定完成未投递）→ `enforce_dry_run`（读设备、给命令、不写不发）→ `enforce_sent`（`apply`，真下发 + 落库）。

**第一次闭环的设备**：319 / `Ethernet0/0/1`（ifIndex 5，空口），见 `test/2026-10-21-shutdown-whitelist/`。

**第 1 步的 8 个空 up access 口**（只列 `switch_id`，不写 IP）：

| 固件 | switch_id | 口 |
|---|---|---|
| `V100R006C05` | 319 | `Ethernet0/0/1` |
| `V200R010C00SPC600` | 111 | `GigabitEthernet0/0/1` |
| `V200R019C10SPC500` | 848 | `GigabitEthernet0/0/9` |
| `V200R020C10SPC500` | 882 | `GigabitEthernet0/0/8` |
| `V200R021C00SPC100` | 2873 | `GigabitEthernet0/0/38` |
| `V200R021C01SPC200` | 2820 | `GigabitEthernet0/0/22` |
| `V200R021C10SPC600` | 2815 | `GigabitEthernet0/0/18` |
| `V200R022C00SPC500` | 2892 | `GigabitEthernet0/0/10` |

选口硬条件：`oper_status='up'`、`mac_count=0`（**执行前当场重跑采集**）、`link_type='access'`、无 `voice-vlan`。
全程不下发 `save`。具体设备型号/版本见 `test/2026-10-21-firmware-whitelist/NOTES.md`。

## 是否已回写 V7

| 内容 | 状态 |
|---|---|
| 「先扩 `shutdown` 实测，再删 `isolate_vlan`」的决策 | **已回写**，V7 §5.2（`isolate_vlan` 暂停启用）与 §十八（2026-10-21 10:17） |
| `isolate_vlan` 当前 0 台可执行的事实 | **已回写**，V7 §5.2（两条理由：预检全 `unknown`、`enforce_draft` 的 `sendable` 缺陷） |
| `enforce_draft` 对 isolate 的 `sendable` 判据缺陷 | **已回写**，V7 §5.2 第 2 条；扩完 `shutdown` 白名单后被掩盖，第 5 步随 isolate 删除 |
| `switch_ports.voice_vlan` 全空、护栏恒不触发 | **已回写**，V7 §5.1 / §5.6.1 第 9 条（2026-10-21 10:17） |
| 端口类型护栏 + 单台单轮上限 | **已回写**，V7 §5.1 / §5.2 第 4 条 / §5.6.1 第 9 条 |
| 8 种固件 `shutdown` 实测结论 | **已回写**，V7 §5.6 第 2 条、§15.9.2 ⑤、§十八（2026-10-21 10:5x）；留档 `test/2026-10-21-shutdown-whitelist/` |
| 真机闭环演练（11 步）与「解除接口只给草稿、不下发」的事实 | **已回写**，V7 §5.6.1 末「真机闭环演练」小节、§十八（2026-10-21 11:01） |
| 端口名短名/全名的陷阱 | **已回写**，V7 §5.6 第 2 条、§15.9.2 ⑤ |
| 「采集驱动的闭环仍未验证」这个缺口 | **已回写**，V7 §5.6.1「当前缺口」与 §十八 |
| 第 5 步代码退场（`isolate_vlan` 从引擎里消失）与「停用动作不降级」的新口径 | **已回写**，V7 §5.2（第 6 条改写）、§5.5 / §5.5.1（标「已退场，代码已删」）、§5.6 第 2 条、§7.2 / §7.3（列标 deprecated）、§8.3（端点删除）、§十八；`AGENTS.md` 与 `sql/dm8/001_schema.sql` 同步 |
| **采集驱动的阻断闭环**（用真机上真实存在的未授权 MAC） | **已回写**，V7 §5.6.1 末「第二次：采集驱动的闭环」与 §十八（2026-10-21 15:50） |

## 清理条件

满足任一即可删本目录：

- 第 5 步完成，V7 与 `CHANGELOG.md` 已回写；
- 或决策被撤销、`isolate_vlan` 保留，且相关结论已回写 V7。

## 敏感信息

本目录**不含**真机 IP、community、口令、Token；设备只用 `switch_id` 指代。
MAC 地址不在脱敏范围内（本目录含一个真机 MAC：`24:97:ed:1b:d3:29`）。

## 关联

- `test/2026-10-21-firmware-whitelist/NOTES.md` — 8 台设备、选口口径、哈希回基线做法。
- `test/2026-10-20-plan/NetPulse 后续工作计划 2026-10-20.md` — 3-5 的范围边界（`shutdown` 需另行授权）。
