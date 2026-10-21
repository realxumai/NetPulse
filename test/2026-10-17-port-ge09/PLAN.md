# 后续工作计划 —— 以 `.26` 的 `GigabitEthernet0/0/9` 为测试口

- 制定：2026-10-17 15:33。本轮只读盘查已完成，结论见同目录 `NOTES.md`。
- 用户已拍板三件事：① **可以在 GE0/0/9 上做写实验**（会断掉 `002b-67cf-2452`）；
  ② **先实测再落地**；③ **`.27` 已调通，可继续用作测试交换机**。
- 本文件是**执行计划**，不是结论。执行出结论后回写 V7 对应章节并记 `CHANGELOG.md`。

## 执行进度

| 档 | 状态 | 说明 |
|---|---|---|
| **A** 只读确认 | ✅ **15:46~15:50 完成** | 哈希变化已归因（用户改的 `GE0/0/8` trunk）；`.27` 已通；写前四份原文已留；ifIndex=13 / `ifLastChange=645589` |
| **B** 写实验 | ✅ **15:50:59~15:51:53 完成** | **16 项判据全过**，54 秒。四项恢复首轮即过，哈希逐字节回基线。详见 `b_write_ops.json` / `b_evidence.txt` |
| C 隔离命令探针 | ✅ **15:56~16:03 完成** | 查清**本固件无专用隔离命令**（只有隔离组）；**查出 §九 写的 `port access vlan N` 是思科语法、不存在**；`port default vlan 177` 下发+恢复**实测通过且保持链路 up**。详见 `c_*` 各脚本与原文 |
| D 执行器 | ✅ **16:05~16:12 完成** | 新增 `backend/netpulse/enforce_exec.py` + 22 项单测；`checks.py` 两个清单更新；**单测 370 → 392 全绿**。已回写 V7 §5.6 第 3 条 |
| E1 第三批 `Load` | ✅ **16:06–16:54 完成** | 77 台 × 20 轮 / **48.4 分钟**。`Load(60)` = **12.810**、ΣT_p95 = 768.60、慢台 **19 台**（占 68%）、max **74.58s**、整台作废 0。**★ K=3 齐了，中位数 12.810 定案 → `W_rec` = 19 / 13 / 7** |
| E2 `ifLastChange` tick 落盘 | ⬜ 未执行 | 上面 A4 已取到 `ifLastChange`，但**只落了秒数没落 tick 整数**；`0` 是合法值不是失败 |
| E3 `dot1qVlanStaticEgressPorts` 定点 GET + 对账 | ⬜ 未执行 | **⚠ 本行原先错写成 `dot1qVlanCurrentEgressPorts`** —— 那是**运行态**（`.17.7.1.4.2`），而 §5.5 预检第 2 条要的是**配置态放行集合** `dot1qVlanStaticEgressPorts`（`.17.7.1.4.3`）。**又一次凭印象写 OID，已核 V7 §5.5 正文与 §15.1 门槛两处改正。** **禁止 walk 整列**（4094 行、65~67 秒），只定点 GET 一个 vid。目标：把 §5.5 预检第 2 条从 `unknown` 变成实测 |
| E4 PVID + `dot1dBasePortIfIndex` 成对原文 | ⬜ 未执行 | **不要把桥端口号当 ifIndex** |
| F 离线 | ⬜ 未执行 | 007 脚本、`.26` FDB 对账 |

> **基线已更新**：`0b634be8…`（257 行）**作废**，15:46 用户把 `GE0/0/8` 改成 trunk 导致 258 行。
> **现行基线 `5ee9137401ee58f9769859e92c31d15b9260b2cd11b902e04be0b94b0324c419`（258 行）。**
> 下面正文里凡写 `0b634be8…` 的判据，一律按此新基线读。

> **档 D 开工前须知（档 C 的两条产出直接改变它的设计）**：
> ① `isolate_vlan` 的命令是 **`port default vlan <id>`**，不是 `port access vlan`；
> ② `ISOLATE_VLAN_CONFIRMED_FIRMWARES` 的入册条件已改成
> 「该固件上 `port default vlan` 的下发/读回/恢复三段都实测通过」，
> **不要保留「找到隔离专用命令」那个条件——它会把清单永远锁死**（华为 VRP 本来就没有这个命令）；
> ③ `isolate_vlan` 新增两条预检（目标 VLAN 无 SVI 网关、目标 VLAN 不被 trunk 承载），
> 不满足即降级 `shutdown` 并在 `action_taken` 写明理由。

## 零、贯穿全程的护栏

| 护栏 | 内容 | 出处 |
|---|---|---|
| 定位设备 | 一律用 `switches.id`（`.26` = **111**、`.27` = **3172**）或 `ip_address`，**永不用 `ssh_profile_id`** | 151 是 76 台共享档案，2026-10-14 已踩 |
| sysname 护栏 | 连上先比：`.26` = `241.26\|4#3F_ICN`、`.27` = `test`。**不符立即断开、一条命令都不跑** | §15.9 |
| 哈希前后比 | 每个写动作前后各取一次 running-config sha256。`.26` 基线 **`0b634be8…f58c5ab`** | §15.9「写动作与记录动作分离」 |
| 哈希清不掉 | **停止后续所有写动作**，先查为什么 | 本目录 NOTES |
| 只碰 GE0/0/9 | `.26` 其它 UP 口（1/4/6/7/**8**/10/12/**52**）与 Vlanif241、NULL0、MEth0/0/1 **一律禁碰**。**GE0/0/52 是到 241.254 的唯一 trunk 上联且 STP ROOT** | NOTES §1.3 |
| **不保存** | 不 `save`、不 `write memory`、不调 Netmiko `save_config()`。误入 reboot 提问时第一问答 `N` | AGENTS.md |
| 只读项不写盘开关 | 不开 `SNMP_COLLECT_ENABLED`，不写 `netpulse:COLLECT_REPLICAS` | AGENTS.md |
| 敏感信息 | 口令不落盘、不入输出。**MAC 不脱敏** | AGENTS.md |
| 一个变量 | 一次实验只改一个东西，回显与读回全留档 | — |

## 档 A：写实验前的确认（只读，约 10 分钟）

| # | 做什么 | 判据 |
|---|---|---|
| A1 | 重取 `.26` running-config sha256 | **必须仍是 `0b634be8…f58c5ab`**。变了说明期间有人动过设备，重新取基线 |
| A2 | 确认 `.27` 已调通：22 通、`sysname` = `test`、取它的配置哈希基线 | 三条都满足才算对照组可用 |
| A3 | 记 `.26` 的 GE0/0/9 **写前**四份原文：端口配置原文、FDB（短格式 include）、LLDP 邻居、`display interface brief` 该口行 | 四份都留档，作为解除后的对账基准 |
| A4 | 记 `.26` 此刻的 `sysUpTime.0` 与 `ifLastChange`（GE0/0/9 的 ifIndex） | 用来算链路实际断/恢复时刻 |

**A2 的意义**：`.27` 是**唯一验证过写入的固件**（`V200R022C00SPC500`），
有它在才能做「同一动作在两个固件上的行为对照」。`.27` 的实验口仍用它自己的 `GE0/0/1`
（`.26` 的 `GE0/0/8` 接的就是它——**不要去动 `.26` 的 GE0/0/8**，描述写着 `use-for-test` 极易混淆）。

## 档 B：GE0/0/9 写实验 —— 第二个固件的写入行为（核心，约 30 分钟）

**目标**：把 V7 §十五 的 **A2「其他固件的写入行为」** 从「永久接受」捞回成「已有一个第二固件样本」。

按顺序做，**每步都留回显原文**：

| # | 动作 | 判据 |
|---|---|---|
| B1 | 下发 `interface GigabitEthernet0/0/9` + `shutdown`（独立一行，不带 `system-view`、不带 `save`） | 回显**无 `Error:`**。有 `Error:` 即失败，**停下查原因，不要接着发 `undo`** |
| B2 | 读回端口配置原文 | 出现**独立一行** ` shutdown`。`shutdown` 必须独立成行——嵌在别的行里不算（`parse_port_config` 已按这个口径实现） |
| B3 | `display interface brief \| include GE0/0/9` | PHY 从 `up` 变 **`*down`**（`*` 才是 administratively down；`down` 是物理 down） |
| B4 | LLDP 与 FDB 复查 | `display lldp neighbor brief` 该行消失；`display mac-address \| include GE0/0/9` 变 0 行。**注意用短格式**，用全名 include 会得到假的 0 行（NOTES §1.5） |
| B5 | **再发一次同样的命令** | 期望幂等。回显出现 `already been shutdown` 之类**只表示重复投递，不算首次成功**（`judge_shutdown_feedback` 已按这个口径实现） |
| B6 | 取 running-config sha256 | **必须与 A1 不同** —— 没变就是命令没生效，别急着往下走 |
| B7 | 解除：接口视图里 `undo shutdown` | 配置原文回到 B3 之前（**无独立 ` shutdown` 行**），sha256 回到 **`0b634be8…f58c5ab`** |
| B8 | **恢复验证（比 `.27` 那轮更严）** | ① PHY 回 `up`；② **等 30~60 秒**，FDB 里重新学到 `002b-67cf-2452 / 321`；③ LLDP 邻居回来；④ 最近 300 秒流量恢复。**四项缺一不算恢复成功** |

> **B8 是本轮比 2026-10-14 那轮加强的地方。** `.27` 那轮只比了配置哈希，
> 而「配置回到基线」与「链路真的通了」是两件事——被 down 过的端口可能要等老化才恢复转发。
> 只比哈希会把「配置好了但用户还没网」当成成功。

**回写位置**：V7 §15.9（写入类实测记录，第二固件）、§十五 的 A2 分类、CHANGELOG。

## 档 C：`isolate_vlan` 命令探针 —— 第二固件（**必须先查 §1.6**）

**这一步的收益最大**：现在 `ISOLATE_VLAN_CONFIRMED_FIRMWARES` **是空集**，
全网 `isolate_vlan` 一律降级成 `shutdown`（断链路）。测出一条就是解开一个锁。

**动笔前的强制前置**（AGENTS.md「方案计划前先查开源参照」）：

1. 查 V7 §1.6 表里的全部项目（NetBox、PacketFence、Oxidized、ntopng……），
   落到「直接依赖 / 只借用语义 / 不采用」三选一，**写具体做法**（哪个模块、哪个字段、优先级怎么排），
   查不到就明确写「已查全部，无现成做法，自写」并给理由。
2. **⚠ 通用库的枚举不等于设备支持的枚举**。库里没有隔离 VLAN 这个概念，
   所以这条大概率是「查不到现成做法」，**但必须留下查过的痕迹**。

**探针的安全判据（AGENTS.md ★，只对「还有必填参数没给」的那一层打 `?`）**：

- 参数够全时 `?` **不触发帮助，而是直接把命令执行掉**。2026-10-16 就这样下发过一条真实配置，
  **只表现为哈希变了，没有回显也没有报错**。
- **绝不能发裸 `port isolate enable`**（全局打开 + 弹 `[Y/N]`，弹出来后后续命令首字母会被当成答案）。
- `isolate-port`、`port isolate vlan`、`port-isolate enable` **都不放进草稿**
  —— `enforce_draft._FORBIDDEN` 已经挡了，保持。
- 优先用**报错信息**而不是 `?`：`Incomplete command found at '^' position.` 里的 `^`
  指向第一个不被接受的位置，比 `?` 安全（`?` 够全会执行）。

**入册口径**（这一条最容易做错）：

- 入册键是 **`switches.firmware_version` 精确串**，不是型号。
- 所以 V200R010C00SPC600 实测通过 = **只解 1 台**（全网该串就 1 台）。
- **不做前缀/通配、不按族推广**。`enforce_plan.firmware_supports_isolate` 的注释写了理由：
  通配会把一份实测结论扩到没测过的固件上。
- 因此这件事是 **「12 族 × 每族至少 1 台」的采样任务**。写进 NOTES 的待办，不要写成「已支持」。

**回写位置**：V7 §5.6 第 2 条、`checks.py` 的清单与注释、§1.6、CHANGELOG。

## 档 D：执行器落地（**实测之后才写**，约半天）

现状（已核对代码）：

| 层 | 文件 | 状态 |
|---|---|---|
| 投递决策 | `enforce_plan.plan_round` | ✅ 护栏 / 策略 / 固件降级 / `already_blocked` / `block_drift` 都齐了 |
| 命令草稿 | `enforce_draft.py` | ⚠ 齐全，但**只冻结 `V200R022C00SPC500` 一个固件**，且**不下发** |
| 解除判定 | `enforce_draft.decide_release` | ⚠ 快照一致就标 `released`，**不发恢复命令** |
| **执行器** | **缺** | 下发前读快照 → 下发 → 解析回显 → 落 `block_records` |

要补的就是最后一格，且顺序不可调换：

1. **下发前读设备侧 `display current-configuration interface <port>` → 写 `port_config_snapshots`**。
   字段真相在设备侧；拿库里的 `switch_ports` 副本冒充，会把端口恢复到「过期但看起来合法」的配置，
   那比不快照更糟（V4-P0-3、单一真相原则）。
2. 按 `enforce_draft` 下发，命令逐条过 `_check`（`save` / `system-view` / `port-isolate` 全禁）。
3. `parse_cli_feedback` → `judge_shutdown_feedback` 判回显。**只看异常是不够的**：
   Netmiko 对不存在的端口**不抛异常**，「下发成功」而设备上什么都没变。
4. **设备确认成功后才插 `block_records`**（§5.6 第 3 条）。
   纯告警、`skipped_*`、`block_drift` **都不写**。
5. `action_taken` 与 `requested_action` 分开存，**禁止静默替换**（降级要在详情里写明）。
6. **必须先有 dry-run**，且默认动作仍是 `alert`。

**固件白名单改造**：`draft_shutdown` 现在写死 `sendable = (firmware == TESTED_FIRMWARE)`，
要改成查 `ISOLATE_VLAN_CONFIRMED_FIRMWARES` 同一套机制，别再加一个只认单串的判断。

**回写位置**：V7 §5.6、§二十一、CHANGELOG。

## 档 E：与测试口无关的独立只读事项（可与 B~D 并行，互不干扰）

这些是 `test/2026-10-17-reconnect/NOTES.md` 里已经列好的缺口，**与 GE0/0/9 无关，不碰写**：

| # | 事项 | 说明 |
|---|---|---|
| E1 | **第三批 `Load`**（77 台 × 20 轮，约 45~75 分钟） | 复用 `a4_fleet_p95.py`，不改列和超时。`8/1`、并发 **3**（不要调到 12——实测 3→12 只快 1.58 倍而逐台 P95 被抬高）、含 `ifLastChange`。三批齐了才取中位数，**测量当天不改向导** |
| E2 | `ifLastChange` 的 tick 落盘 | 上一支脚本只落秒数。要整数，格式与 `collect_raw_varbinds` 的 lossless 相同。**`0` 是合法值**，不是「没采到」 |
| E3 | `dot1qVlanCurrentEgressPorts` 定点 GET 一台一次 | 只对已知存在的 VLAN 定点 GET，存 PortList 的 `hex`。**禁止 walk 整列**（4094 行、65~67 秒） |
| E4 | PVID 与 `dot1dBasePortIfIndex` 成对原文 | **不要把桥端口号当 ifIndex** |

## 档 F：离线项（不需要设备）

| # | 事项 |
|---|---|
| F1 | **`sql/dm8/007_snmp_engine_id.sql` 未在开发库执行** —— `switches` 表里没有 `SNMP_ENGINE_ID` 列。要么补执行，要么在 README 里写明「该脚本只在生产库跑」。同时订正 CHANGELOG 2026-10-15 那条「样本入库」：**值取到了，没进表** |
| F2 | `.26` 的 SNMP↔CLI FDB 对账（`display mac-address` 371 条 vs `hwdbDynFdbTable`）。这是 §15.1 的门槛，而这台是**新固件样本**，值得顺手过一次 |

## 执行顺序建议

```
档 A（10 分钟，只读确认）
  └─> 档 B（30 分钟，写实验，第二固件）──> 立即回写 V7 §15.9
        └─> 档 C（隔离命令探针）───────> 回写 V7 §5.6 + §1.6
              └─> 档 D（执行器，当天或次日）──> 回写 V7 §5.6
  └─> 档 E1（第三批 Load，45~75 分钟，可与 B/C/D 并行，互不干扰）
  └─> 档 F（离线）
```

**为什么 B 在 C 之前**：`shutdown` 已经验过的命令形态是基线，隔离命令是**未知形态**，
先在已知形态上确认写通道本身没问题（哈希会不会变、回显长什么样），再碰未知命令。
反过来做，两件事的失败原因会缠在一起。

## 明确不做

- 不在 `.26` 上试探 `port-isolate enable` / `isolate-port` / `port isolate vlan` 当作 `isolate_vlan` 的实现。
- 不在 `.26` 上做 trunk apply、不做 SNMP SET（A9 已定性：**只配了 read-view，`enforce` 只能走 CLI**）。
- 不动 `.26` 的 `GE0/0/52`（唯一上联 + STP ROOT）、`GE0/0/8`（`.27` 接入口）。
- 不动 SNMP 用户去试 AES-192/256。
- 不在 `V600R023C00SPC500` 上做 trunk apply。
- 不 walk `dot1qVlanCurrentEgressPorts`。
- 不把一次实测推广成一个固件族。