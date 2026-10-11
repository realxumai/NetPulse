# NetPulse 轻量级网络准入产品设计与技术方案 V7

> 本文档在冻结的 V6 上改采集与下发的实现来源。V6 已闭合的护栏、结算、容量公式和数据模型继续有效。V7 只改一件事：交换机 CLI、标准 MIB、任务队列若已有可引用的成熟实现，就引用该实现，不自写协议栈。哪些能直接依赖、哪些只能改写语义，见 §1.6。

编号说明：`P0-1~P0-4`/`P1-1~P1-7`（V3 审计）、`V4-P0-x`/`V4-P1-x`/`V4-P2-x`（V4 审计）含义不变且均已闭合。V5 审计使用 `V5-P0-x`/`V5-P1-x`/`V5-P2-x`。V6 使用 `V6-P0-x`/`V6-P1-x`/`V6-P2-x`。已分配到 `V6-P0-4`、`V6-P1-12`、`V6-P2-6`，不要复用，也不要另起一套。V7 不新开审计编号。

---

## 一、 V5 → V6 修订摘要

### 1.1 阻断级问题（V5-P0）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P0-1 | §7.5 对已存在的列 `ADD COLUMN`，DDL 直接执行失败 | 外键先 `DROP CONSTRAINT` 再重建。`is_active` 只在 §7.4 添加一次，§7.5 不得再 `ADD COLUMN`（V6-P0-3） |
| V5-P0-2 | §7.2 标题 20 张实际 21 张且漏 `role_permissions`（实为 22 张）；§1.2 称"补齐全部 DDL"但仅给了 10 张 | 现行 **25** 张，空库只执行 §7.4 的全量 `CREATE`。不再用「未给出 DDL 则沿用 V5」建库 |
| V5-P0-3 | 并发度表只预算 MAC 表轮询，漏掉 V5 自己新增的通道三（每台每轮一次 SSH/SNMP） | K 按 §2.2 分项相加。禁止未推导的常数 `1.2`，也禁止把 CLI 回退写成 `K=2.2`（V6-P0-1） |
| V5-P0-4 | `miss_rounds` 未规定"采集失败不递增"，熔断/超时/队列丢弃同样误判离线 | 仅成功采集后结算，且只动 `current_switch_id` 为本机的行；阈值大于 MAC 老化时间（V6-P0-2） |

### 1.2 高风险问题（V5-P1）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P1-1 | 通道三"天然覆盖所有纳管网段"过度声明 | §4.4 明确纯 L2 接入交换机无 SVI、ARP 表为空，IP 需从有 SVI 的 L3 设备反查 |
| V5-P1-2 | 幂等键按 token 维度唯一，Token 轮换会导致重复写入 | 改为 `(client_id, idem_key)`。`client_id` 取自 Token 所属 `api_clients`，不取自请求体（V6-P1-2） |
| V5-P1-3 | §15.2"按全网规模测"在 PoC 阶段不可执行 | 新增**负载仿真验证**独立项（模拟设备 + 延迟注入），与真机解析验证分离 |
| V5-P1-4 | `isolate_vlan_id` 一列三义 | 拆为 `isolate_vlan_id` + `precheck_status` + `precheck_time` |
| V5-P1-5 | `switches.is_active` 未进 ORM，模型与 DDL 再次漂移 | §7.3 补出完整 `SwitchModel`，并声明"§7.3 为权威模型，§7.4/7.5 DDL 与之一致" |
| V5-P1-6 | 达梦按字节计长，中文字段静默截断 | 现行方案是实例参数 `LENGTH_IN_CHAR=1`（按字符），不是把模型长度乘 3。超长不得假设为静默截断（V6-P1-6） |
| V5-P1-7 | `binding_violation` 事件类型未定义 | §7.3 补出 `detection_events.event_type` 完整枚举 |

### 1.3 中等问题（V5-P2）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P2-1 | 阈值覆盖示例无意义（话机/AP 口本就永不阻断） | 明确 `suspect_cascade` 作用域**仅 `role=user`**；示例改为办公区用户口 |
| V5-P2-2 | "阻断下发 5–15s"未计 per-host 锁 | 阻断等待锁释放。不取消正在运行的 SSH。对外不承诺固定 5–15s（V6-P1-1） |
| V5-P2-3 | 未定义并发写入同一幂等键的竞态 | 只有插入成功的一方执行。冲突且响应未回填时返回 `409`，不把空 body 当作首次结果（V6-P1-2） |
| V5-P2-4 | DM8 分页建议属未落地建议 | 改为 ORM 层限制 offset 深度，深翻页改 keyset 分页 |
| V5-P2-5 | P0 验证 1–2 周跑 6 项偏乐观 | 明确 go/no-go 门槛**仅 §15.1 与 §15.2**，其余可延后 |

### 1.4 初稿审计修订（V6-P0 / V6-P1 / V6-P2）

§1.1–§1.3 是相对 V5 的修订意图。按该初稿再审计后，下列条款改为正文中的写法。冲突时以正文为准。

| 编号 | 问题 | 现行条款 |
|---|---|---|
| V6-P0-1 | `K=1.2` 与分项加总不符；「合并为一次 SSH」与 `K=2.2` 并存；「退回 SNMP」仍沿用 `T=4s` | §2.2、§2.3、§10.2 |
| V6-P0-2 | 每台交换机成功采集都给「表里没有的 MAC」加 `miss_rounds`，多交换机一轮就会把在线终端判离线；该列没有 DDL | §4.5、§7.3、§7.4 |
| V6-P0-3 | §7.4 与 §7.5 各 `ADD COLUMN is_active` 一次，脚本不能整段执行；未给 DDL 的表被写成沿用 V4，从而丢掉 V5 的 `miss_rounds` | §7.2、§7.4、§7.5 |
| V6-P1-1 | 5–15s 建立在 Celery 抢占 Netmiko 之上，运行时做不到；锁没有租约 | §2.4、§10.1 |
| V6-P1-2 | `client_name` 可被同名系统串单，也未规定取自 Token；`in_progress` 会被当成空的首次响应 | §7.3、§8.1、§8.2 |
| V6-P1-3 | 预检拆列时丢掉了「VLAN 存在、上行 trunk 已放行」；过期阈值和策略优先级都没有 | §5.2、§5.5 |
| V6-P1-4 | trunk 改 access 后快照无法还原；解除阻断不要求存在未释放记录；`suspect_cascade` 只置位不清 | §5.4、§5.6、§8.6、§九 |
| V6-P1-5 | 多台 L3 命中同一 MAC、IP-MAC 冲突、SNMP VLAN context 都没有规则 | §4.4、§15.7 |
| V6-P1-6 | 3 倍放大没有进入权威模型；达梦是否按字节计长取决于 `LENGTH_IN_CHAR`；软删除没有进入调度 | §7.5、§10.1、§17.2 |
| V6-P1-7 | 固定 3 轮短于常见 300s MAC 老化，静默终端会抖动 | §4.5 |
| V6-P1-8 | 每小时 12 万次 upsert 被写成 12 万行 | §十四 |
| V6-P2-1 | 超过 200 台「另行评估」，容量表却给出 500 台建议值；20 台与 50 台同 P 同 S，延迟承诺却不同 | §2.3、§10.2 |
| V6-P2-2 | 发现延迟把 `P` 与 `S` 相加 | §2.1 |
| V6-P2-3 | 示例时间戳 `1789012345` 不是文中写的 `2026-09-10T13:12:25Z` | §8.5 |
| V6-P2-4 | `users.role` 与 RBAC 两套权限并存 | §8.1 |
| V6-P2-5 | 幂等记录 7 天后可重放；时间窗内没有 nonce | §8.1、§8.2 |
| V6-P2-6 | 时序图在策略判断前投递阻断，并把 ARP 同时画进 SSH 与 SNMP | §6.1 |

### 1.5 复审修订

§1.4 落盘后再审，下面几条仍会在开启阻断后误动作，或写了规则却没有可执行的数据。

| 编号 | 问题 | 现行条款 |
|---|---|---|
| V6-P0-4 | 单台采集一返回就投递阻断，本轮另一台交换机上的同一 MAC 来不及合并；时序图仍把 `miss_rounds` 画在单台成功分支里 | §4.5、§6.1、§6.2 |
| V6-P1-9 | 锁租约 30 秒，会话仍在跑时锁会过期，第二路 SSH 可以进来；按 IP 哈希到固定队列后，热分片使 `S = N×T×K/W` 不再成立 | §2.4、§3.1、§10.1 |
| V6-P1-10 | 「同一范围只一条启用策略」靠应用层检查，数据库里多个 NULL 互不冲突；把 global 策略「对该端口降级」没有落点 | §5.2、§5.7、§7.3 |
| V6-P1-11 | Trap 的 60 秒最小间隔会把周期轮询推迟，`P=60s` 的承诺不成立；Trap 成功若也对缺席 MAC 加一轮，离线会快于老化时间 | §3.3、§4.5 |
| V6-P1-12 | 「接入 VLAN 的网关」和「上联 trunk」没有可查询的定义；`ip_mac_conflict` 未声明不阻断；CLI 失败仍可能留下未释放的阻断记录 | §4.4、§5.5、§5.6、§6.2、§6.3 |

### 1.6 开源实现复用（V7）

功能点若在下列项目里已有可运行的模块，实现时引用该模块，或按其公开的 MIB 叶名与 CLI 序列改写成 Python。不从零写 SNMP 编解码、SSH 驱动或任务代理。

| 项目 | 许可与现状 | 直接依赖 | 只借用语义，不拷贝源码 |
|---|---|---|---|
| PySNMP（lextudio） | 库，锁定版本后依赖 | SNMP GET/WALK、Trap 接收 | — |
| Netmiko | 库，锁定版本后依赖 | `ConnectHandler`、`device_type`、分页与配置视图 | 不调用 `save_config()` |
| Celery + Redis | 库，锁定版本后依赖 | `collect` / `enforce` 队列、beat | 不用 `revoke` 去拆正在跑的 SSH |
| Netdisco 与 `SNMP::Info` | Netdisco 为 BSD-3-Clause；`SNMP::Info` 为可商用的 BSD 风格许可 | 不把 Perl 进程嵌进运行时 | MAC、ARP、LLDP、ifIndex 的叶名与方法语义 |
| netdisco-mibs | 仓库供 Netdisco 以外使用；厂商 MIB 正文仍归厂商 | 只带 PoC 证明需要的 MIB 文件，保留原文版权头 | 不把整库打进镜像 |
| PacketFence | GPL-2.0。拷贝 `lib/pf/Switch/*.pm` 会使衍生代码承担 GPL 义务 | 不作为 Python 进程的依赖，不把 `.pm` 放进本仓库 | `_getMacAtIfIndex`、`parseTrap`、`_setVlan` 的行为，用 Python 重写 |
| FreeNAC | 2009 年起维护模式，面向思科 VMPS | 不依赖、不拷贝 | 不采用。发现与 VLAN 改写已由 Netdisco / PacketFence 覆盖 |
| ntc-templates（TextFSM） | Apache-2.0，锁定版本后依赖 | 只解析华为 VRP 的 CLI 回退文本 | 不用于华为以外的设备，也不用于海康摄像头 |

自写范围只留这些项目没有、或与本方案冲突的部分：`miss_rounds` 结算、端口角色护栏、`suspect_cascade`、`scope_key`、阻断前快照、误判抑制、对外幂等，以及 §二十一 的上联 trunk 追加。Netdisco 只发现链路，不改配置；没有可整段搬进来的「沿上联给每个 trunk 追加一个 VLAN」模块。这些不从 PacketFence 的 RADIUS、802.1X 或 captive portal 搬过来。

依赖按锁定版本落盘，不把第三方源码拆进仓库，也不放虚拟环境。直接依赖写在 `backend/requirements.txt`：`fastapi==0.143.0`、`uvicorn==0.54.0`、`sqlalchemy==2.1.4`、`pysnmp==7.1.30`、`netmiko==4.8.0`、`ntc-templates==9.3.0`、`celery[redis]==5.6.3`、`redis==6.4.0`、`cryptography==50.0.2`、`dmPython==2.5.38`。`redis` 停在 6.4.0，是因为 Celery 5.6.3 带上的 kombu 5.6 要求 `redis>=4.5.2,<6.5`。PyPI 包名是 `pysnmp`，不是 `pysnmp-lextudio`，也不是 `pysnmplib`。传递依赖的 wheel 在 `vendor/wheels`，当前是 Windows 上的 CPython 3.14。离线安装：`python -m pip install --no-index --find-links=vendor/wheels -r backend/requirements.txt`。`ntc-templates==9.3.0` 里的模板文件是 `huawei_vrp_display_mac-address.textfsm`。PyPI 没有 `sqlalchemy-dm`，连接用 `dmPython`，建表用 `sql/dm8/001_schema.sql`，不靠 ORM 建表。前端只锁定 Vue 3，包是 `vendor/npm/vue-3.5.43.tgz`，不提交 `node_modules`。PacketFence 与 FreeNAC 的源码仍然不进仓库。

---

## 二、 产品定位与 SLA 口径

NetPulse 是面向中小企业及分支机构的**轻量级、无 Agent、交换机侧驱动的网络准入控制**系统。旁路可以做少量按需运维，第一项是沿上联 trunk 追加一个 VLAN（§二十一）。它不参与准入判定，也不把本产品变成第二套网管。

**第一版只适配华为 VRP。** 思科、H3C、锐捷、中兴只在 §九 留 TODO，不写驱动，不采集，不阻断，也不进入 trunk 路径。后期再单独立项。

### 2.1 延迟构成（V6-P0-1 / V6-P2-2）

工人按周期循环。某一台的再次访问间隔是 `max(P, S)`，不是 `P+S`。

```
S = Σ(T_round,i) / W
发现延迟（最坏）= max(P, S)
```

- `P`：轮询周期。`S`：一轮全网净空。`W`：采集 worker 数。
- `T_round,i`：设备 i 在一个周期里占用工人的秒数。周期采集只算一次墙钟时间：SNMP walk 用 `T_snmp`，这一轮改走 CLI 就改用该次合并会话的实测秒数。配置备份按 `T_backup × P/3600` 摊进同一个 `T_round`。`K_i` 不乘这几项。
- 判定耗时相对 `P` 可忽略，不单独进承诺。
- **SLA 成立的前提是 `S ≤ P`。** 此时最坏发现延迟就是 `P`。`S > P` 表示一轮收不完，该档承诺无效，必须加大 `W` 或加长 `P` 后重算。
- 设备之间 `T_round,i` 可以不同。全网同构、且每台每轮只有一份工时 `T` 时，退化为 `S = N × T / W`。全网 CLI 回退包络里，这份工时写成 `T × K(P)`，见 §2.3。禁止再写 `S = Σ(T_i × K_i) / W` 并把 `K_i` 取成 `K_ssh = P/3600`。
- 工人副本数按 §2.5。`K_i` 只数 SSH，用来对照交换机 VTY，不进入 `S`。

> V5 只算了 MAC 表一次会话。通道三若再占一次 SSH，并发会被低估。K 必须留下，用来管 VTY。留下 K 不等于把它乘进 SNMP 的工人时间。

### 2.2 采集会话数 K（V6-P0-1，V7 改基线）

`K_i` 只数 **SSH 会话**。PySNMP 的 walk 不占 VTY，计入 `+0`。这个 `K` 用来管 VTY，不用来乘 `T_snmp` 算副本。副本数见 §2.5。禁止未分项的常数。

V7 基线（标准 MIB 能读到 MAC 的设备）：

| 采集项 | 周期 | 计入 `K_i` | 实现 |
|---|---|---|---|
| MAC 表，SNMP | 等于 `P` | `+0` | PySNMP，叶名见 §4.3 |
| ARP，SNMP | 与 MAC 同轮 | `+0` | 同 V6 |
| LLDP，SNMP | 30 分钟 | `+0` | `LLDP-MIB`，见 §十二 |
| 配置备份，SSH | 1 小时 | `+ P/3600` | Netmiko，不保存 |
| MAC 表改走 CLI 的那一台 | 该轮 | `+1` | 只加这一台 |

因此 SNMP 主路径：

```
K_ssh(P) = P/3600
```

`P = 60/90/120` 时，`K_ssh` 分别是 `0.0167 / 0.025 / 0.033`。这个数很小，是因为默认不再为 MAC 或 LLDP 建 SSH。它不是新的魔法系数。

**撤销 V6「每台每轮 MAC SSH 记 +1、LLDP 记 P/1800」作为默认基线。** 理由：`SNMP::Info` 与 Netdisco 的 macsuck / discover 已经用标准 MIB 做完这两件事，再为它们占 VTY 是自写路径。CLI 回退只保留 MAC，以及合并不了的 ARP。MAC 的标准表为空或 walk 失败时，该台当轮 `K_i += 1`（只计 VTY）。`T_round` 用这次合并会话的实测秒数，不再乘 `K_i`。LLDP 第一版不走 CLI：walk 成功且是 0 行，记成功的空表；walk 失败记失败，不加 `K_i`。

**ARP 或 MAC 退回 CLI 时：**

1. 同一台需要 CLI 的命令合并进同一次 Netmiko 会话。已经因为 MAC 回退加过 `+1` 的，不再为 ARP 加第二次。`T_i` 改为合并会话的实测值 `T_merge`。
2. 只有必须第二条连接时，该设备再 `K_i += 1`。禁止把全网写成 `K=2.2`。

SNMP walk 的耗时记为 `T_snmp`，由 §15.2 实测。实测之前不把它写成 4 秒，也不把任何实测前的数字写成建议 `W`。向导用 15 秒占位预填初值，§2.3 各档默认 `P` 下是 8 / 18 / 48。这三个数不是建议值，见 §2.5。worker 仍要跑完这些 walk，只是它们不占 SSH 的 `K`。

### 2.3 分档 SLA

发现延迟的定义仍是 §2.1：`S ≤ P` 时最坏就是 `P`。SNMP 主路径在 §2.5 的样本够用之前，没有建议 `W`，也没有可对外的发现延迟承诺。向导按 15 秒占位预填，20 / 50 / 200 台在本表默认 `P` 下是 8 / 18 / 48。这三档是初值，不计入这里。

下面这张表保留 V6 已经核算过的数字，名称改为 **CLI 回退包络**：每台每轮仍要一次 MAC SSH、`T = 4s`、`K(P) = 1 + P/1800 + P/3600`。它只在「全网都退回 CLI」时使用。此时每台 `T_round = T × K(P)`，与 §2.1 是同一式。建议 `W` 取 `ceil(N × T × K(P) / P / 0.7)`。

| 纳管规模 | 端口数 | `P` | `K` | 理论 `W` | **建议 `W`** | `S` | **发现延迟（最坏）** |
|---|---|---|---|---|---|---|---|
| ≤ 20 台 | ≤ 500 | 60s | 1.050 | 1.40 | **2** | 42s | **≤ 2 分钟**（上界 = `P`） |
| ≤ 50 台 | ≤ 1500 | 60s | 1.050 | 3.50 | **5** | 42s | **≤ 2 分钟**（上界 = `P`） |
| ≤ 200 台 | ≤ 5000 | 90s | 1.075 | 9.56 | **14** | 61s | **≤ 2 分钟**（上界 = `P` = 90s） |
| > 200 台 | — | — | — | — | 不给建议值 | — | 先按公式核算，再做 §15.2，通过前没有承诺 |

20 台与 50 台的 `P` 相同且 `S < P`，发现延迟上界相同。超过 200 台不在本表给出 `W`，避免两套数字里有一套被当成已经承诺的配置。

阻断下发不放进这张表。口径只在 §2.4，不写固定的 5–15 秒。

**并发度是 SLA 的前提，不是运维可选项。** 全网 CLI 回退时，worker 数不得低于本表建议值。SNMP 主路径不适用这张表。`T` 或 `K` 实测变大后必须重算，重算前原承诺失效。

### 2.4 阻断下发与锁等待（V6-P1-1）

- 阻断任务走独立的 `enforce` 队列，不跟采集任务排同一条队列。
- 采集队列有容量上限。超限时丢弃低优先级设备的本轮采集，并计数告警。丢弃的设备不更新 `miss_rounds`（§4.5）。「低优先级」定义为：`last_collect_time` 更新的设备先被丢弃，从未采集成功的设备最后丢弃。
- **不抢占正在运行的采集会话。** Celery 取消不了已经阻塞在 Netmiko 里的 SSH；强行断开会把 VTY 留在配置视图。抢占不进入本方案。
- 同一交换机同时只有一个会话，靠 Redis per-host 锁。锁的值是持有者标识，释放时核对标识，避免误删别人的锁。
- 锁租约 `LOCK_TTL = COLLECT_TIMEOUT_SEC + 15`。`COLLECT_TIMEOUT_SEC` 默认 **30**（单次采集超时，§15.2 按长尾回填，不许用平均 `T=4s` 代替）。续租放在独立定时任务上，每 10 秒一次，直到会话结束。执行 Netmiko 或 SNMP 的线程不负责续租。只有进程不再续租（崩溃）时，锁才在一个 `LOCK_TTL` 后过期。续租失败就停止写设备。超时必须先关掉 SSH 套接字，再由同一持有者释放锁。不允许会话还活着、锁已经过期（V6-P1-9）。per-host 锁和 §二十一 的票据锁都按这一条续租。
- 阻断到达时若锁被占用，则等待到持有者释放，再加上下发本身的时间。不等待「租约刚好到期」来抢同一台还在采集的设备。

对外口径：**空闲设备上，下发时间就是 CLI 往返；设备正在采集时，还要加上剩余的采集时间，最坏是一次 `COLLECT_TIMEOUT_SEC`。** 不承诺「一律 5–15 秒」。

### 2.5 采集副本数：初值、建议、人工确认

`worker-collect` 的份数可以人工配置，配置项是 `COLLECT_REPLICAS`。它是常驻副本数：进程随部署启动后一直在，队列空着就等待，单次任务结束不注销容器。`beat` 仍然只能是 1 个。`worker-enforce` 不使用这个数。

应用保存目标值，并写 `audit_logs`。不挂载 Docker socket，不自己创建或停止容器。界面用 Celery 心跳看到的在跑份数对照目标值；不一致就显示尚未生效。增减常驻副本是部署动作，按已经确认的目标值执行。

**向导初值。** 初始配置时填写计划纳管台数 `N` 和周期 `P`。页面预填，提交前可以改：

```
T_onboard = 15
W_init = max(1, ceil(N × T_onboard / P / 0.7))
```

`T_onboard` 只表示向导先按单次采集 15 秒占位。15 秒约为单次超时 30 秒的一半，用来让第一天的副本偏宽。它不是 `T_snmp`，不能写入 §2.3 的建议配置，也不能当成发现延迟承诺。按 §2.3 各档的默认 `P` 预填时，20 台为 **8**，50 台为 **18**，200 台为 **48**。`N` 或 `P` 不同就重算，不把这三个数当成第二张容量表。提交后写入 `COLLECT_REPLICAS`。操作者取自登录身份，不取自表单里的名字。

**积压当天可见。** 不等 24 小时样本。某一轮自投递起超过 `P` 仍有设备没有进入终态（成功、失败、丢弃、超时、熔断），或者 `collect` 队列长度持续大于 0，界面就显示本轮赶不上。这只提示，不改 `COLLECT_REPLICAS`。

**运行后的建议。** 建议值每次按日志现算，不新增表。耗时用已有的 `task_runs.started_at` 与 `finished_at`。`task_name` 区分 `collect_snmp`、`collect_cli` 和 `config_backup`。

默认观察窗口 `REPLICA_ADVICE_WINDOW = 24h`，每台 `is_active = true` 的交换机至少 `REPLICA_ADVICE_MIN_SAMPLES = 20` 次成功的周期采集。两个数可以改。样本不够就只提示不足，不给出建议数。失败记录不用来把耗时算短。单台耗时取成功样本的 P95。窗口内没有备份样本时，备份项先不加，并在建议里说明。

工人负载按工时相加。每台只取一个周期采集 P95：`collect_snmp` 与 `collect_cli` 的成功样本放在一起，实际跑了哪条路径就用哪次的秒数，不再乘 `K_cli` 或 `K_ssh`。

```
Load = Σ(T_p95,i / P) + Σ(T_backup,i / 3600)
W_rec = max(1, ceil(Load / 0.7))
S = Load × P / W
```

`K_ssh = P/3600` 继续只说明备份占多少 VTY，不进入 `Load`。备份样本按上式第二项摊进每秒工时；窗口内没有备份样本时，这一项先不加，并在建议里说明。

建议同时展示 `N`、`P`、各台 P95、`Load`，以及用 `W_rec` 算出的 `S`。目标是 `S ≤ P` 且占用率不超过 70%。这是该目标下的最小整数。发现延迟的上界仍然是 `P`，不是比 `P` 更小的数。某一台的 P95 已经大于 `P` 时，建议里标出这一台；继续加副本覆盖不了这一台。

**确认。** 采用建议值要再确认一次。确认前不改 `COLLECT_REPLICAS`。确认后写审计：旧值、新值、当时的 `Load`。操作者取自登录身份。也可以不采用建议，直接改成别的正整数。全网都退回 CLI 时，已经在用的副本数不得低于 §2.3 的包络；向导初值可以低于该包络，因为初值还不是承诺。

---

## 三、 核心架构与技术栈

* **后端**：Python 3.10+ / FastAPI
* **协议交互**：PySNMP（锁定版本）做全部 SNMP；Netmiko（锁定版本）做全部 SSH。不自写 SNMP 编解码，不自写 Paramiko 会话层。
* **异步与调度**：Celery + Redis。队列为 `collect`（采集）、`enforce`（阻断）、`ops`（§二十一）。同一 `worker-enforce` 镜像里起两个进程，一个只消费 `enforce`，一个只消费 `ops`。不另起镜像，不另写代理。
* **数据库**：SQLAlchemy + 达梦 DM8。模型只用标准类型。建表语句见 §7.4。以后换库只改 SQL，不改模型。
* **前端**：Vue 3 + Element Plus + Vis-network（大规模拓扑外接 dagre/elkjs）
* **部署**：Docker Compose（api / worker-collect / worker-enforce / beat / trap-listener / nginx）

### 3.1 采集调度
所有 `worker-collect` 消费**同一个** `collect` 队列，不按 `switch_ip` 哈希到固定队列。哈希分片会把热设备压在一个 worker 上，§2.1 的 `S = Σ(T_round,i)/W` 就不再是上界（V6-P1-9）。阻断走 `enforce` 队列。同一台设备的串行只靠 §2.4 的 per-host 锁。全局速率限制、超时熔断与指数退避仍然保留。

**会话内合并**只用于 CLI 回退（§2.2）：该设备需要的 MAC 与 ARP 命令在同一次 Netmiko 会话里连续下发，发完退出到用户视图。基线路径的 MAC、ARP、LLDP 都走 PySNMP，不进这次 SSH。采集与阻断都禁止调用 `save_config()`，也禁止下发 `write memory` / `save`。唯一可以保存启动配置的路径是 §二十一，而且仍然禁止 `save_config()`。

**并发度是架构参数**：目标副本数是 `COLLECT_REPLICAS`，算法在 §2.5。向导初值不是建议 `W`。建议值未经确认不得改目标。全网都退回 CLI 时，已经在用的副本数不得低于 §2.3 的包络。调度只拉取 `is_active = true` 且 `vendor = huawei` 的设备。其他品牌不入库为可调度交换机。

一轮的收口是 beat 按 `P` 投递的 barrier 任务。它不在时钟到达时把还在执行的交换机当成失败。分母是本轮 `is_active = true` 且 `vendor = huawei` 的设备。终态有五种：成功、失败、丢弃、超时、熔断。超时就是 `COLLECT_TIMEOUT_SEC`。熔断设备在投递前就记为「熔断」，barrier 不再等它的任务。barrier 等到这些设备都进入终态，再读缓冲并做 §4.5。还在跑的不结算。超时、失败、丢弃、熔断一样：`miss_rounds` 不增不减，也不刷新 `last_collect_time`。上一轮 barrier 还没结束时，不投递下一轮采集，也不投递下一轮 barrier。不用 Celery `chord` 当结算器：默认 `chord` 在子任务失败时不调用回调，一台交换机失败会让整轮停在那里，缺席 MAC 无法结算。

### 3.2 Trap Listener
UDP 162，由锁定版本的 PySNMP 接收并解码。不自写 BER 解析。容器需 `NET_BIND_SERVICE` 或 host network。部分交换机 Trap 目的端口不可改，需在设计期确认（已列入 §十五 PoC）。

### 3.3 Trap 洪峰抑制
linkUp/linkDown 在 STP 收敛、核心上联口震荡时会成片产生，若每个 Trap 都触发一次全表采集将形成任务风暴。抑制策略：

1. **按端口去抖**：同一 `(switch_id, port_ifindex)` 在 10s 窗口内的多个 Trap 合并为一次采集；
2. **Trap 不再叠一次采集**：同一设备距最近一次 MAC 表采集不足 60 秒时，Trap 触发直接丢掉，**不推迟**已经排好的周期轮询。周期点到了就按 `P` 采集（V6-P1-11）；
3. **上行口丢弃**：`role` 为 `uplink` 的端口产生的 Trap 不触发采集；
4. **队列有界**：采集队列设容量上限，超限丢弃低优先级设备本轮采集并计数告警。

### 3.4 移植边界

| 能力 | 做法 |
|---|---|
| SNMP walk / set | PySNMP。叶名用标准 MIB 的文字名 |
| SSH 显示与配置 | Netmiko `ConnectHandler`。`device_type` 见 §九 |
| 队列 | Celery。`collect` 与 `enforce` 分开。`enforce` 与 `ops` 分属同一镜像里的两个进程。采集 worker 仍共用一个 `collect` |
| MAC / ARP / LLDP / ifIndex | MAC 对照 `SNMP::Info::Bridge` 的 `qb_fw_port()`（`dot1qTpFdbPort`）。ARP 对照 `at_paddr`、`at_netaddr`。LLDP 对照 `LLDP-MIB`。`fw_mac` / `fw_port` 不用于采 MAC |
| 厂商私有叶 | 端口映射用 `hwL2IfPortIfIndex`，Q-BRIDGE 有行时也用。没有该叶才用 `dot1dBasePortIfIndex`。MIB 文件从 netdisco-mibs 取用，保留版权头 |
| 改 VLAN、关端口的命令顺序 | 阅读 PacketFence 的 `pf::Switch` 后用 Python 重写。不提交其 Perl 源码 |
| 策略、结算、快照、幂等 | 本方案自写，见 §1.6 |

---

## 四、 检测模型：三通道冗余

### 4.1 为什么不能只靠 SNMP Trap
1. 标准 MIB-II **无"新 MAC 出现"事件**；要拿到需先开 port-security，而其违约动作是 err-disable（等于交换机自己 `shutdown`），与本产品策略引擎竞争。
2. Trap 走 UDP，**不可靠、会丢包**；Listener 重启窗口内事件永久丢失。

### 4.2 通道一：linkUp/linkDown Trap（近实时弱信号）
- 依赖 `snmp-server enable traps linkupdown`。Trap 是 IF-MIB 的 `linkUp` / `linkDown`，变量绑定里取 `ifIndex`。
- 解码后的语义与 PacketFence `parseTrap` 相同：只要 `up` 或 `down` 加上 `ifIndex`。这个语义在 Python 里实现。
- 端口 up ⇒ "可能有设备接入"，触发一次该设备的 MAC 表采集，**而非直接判定违规**。
- 受 §3.3 洪峰抑制约束。

### 4.3 通道二：MAC 地址表轮询对账（确定性主通道）
- 周期仍按规模选择 `P`（20/50 台 60 秒，200 台 90 秒）。这是轮询间隔，不是 CLI 包络里的 worker 数。
- **主路径是 PySNMP**，只走华为 VRP 的 `Q-BRIDGE-MIB`：
  - 在基础 community 上 walk `dot1qTpFdbPort`。索引是 `dot1qFdbId` 与 MAC，VLAN 取 FDB 索引，对照 `SNMP::Info::Bridge` 的 `qb_fw_port()`。
  - 桥端口号优先用 `SNMP::Info::Layer3::Huawei` 写明的 `hwL2IfPortIfIndex`。Q-BRIDGE 有行时也用这一叶。没有该叶时才用 `dot1dBasePortIfIndex` 做端口号映射。`dot1dTpFdbPort` 不用来采 MAC。
  - `community@vlan` 在华为上为空，不能单独当作这张表为空。基础 community 的 `dot1qTpFdbPort` 有行，就停在 SNMP。
  - 接口名用 `IF-MIB` 的 `ifName`。
- `dot1qTpFdbPort` 为空，或这次 walk 失败时，才退回 Netmiko：`display mac-address`。退回的那一台当轮 `K_i += 1`。
- **CLI 文本只用 ntc-templates。** 模板是 `huawei_vrp_display_mac-address`。同一回退会话里若还要读 ARP，用实机输出能匹配的 `huawei_vrp_display_arp_brief` 或 `huawei_vrp_display_arp_all`。库版本锁定。VRP V200 与 V600 分开取现场样本，样本未通过前该型号不得进入 CLI 回退。解析失败，或条目没有端口，本轮记失败，不用残表结算。这套模板不用于华为以外的设备。海康摄像头不采集。
- CLI 文本解析只服务这条回退。SNMP 与 CLI 同时成功时以 SNMP 为准。`vendor` 不是 `huawei` 的设备不进入本通道，见 §九。
- 产出新增 / 迁移 / 消失三类变更。**仅在变更时写 `device_location_history`**。语义对齐 Netdisco 的位置变化（出现、迁移、消失），不搬它的表结构。每轮只 update 台账。

### 4.4 通道三：跨网段 IP 采集与对账（V5-P1-1 修订）

**数据源的真实约束（V6 修正过度声明）**：

**纯 L2 接入交换机通常没有 VLAN SVI，其 ARP 表为空**。V5 表述的"从各纳管交换机采集 ARP 表，天然覆盖所有纳管网段"是过度声明——接入交换机上根本没有可采集的 ARP 条目。

**V6 修正后的采集层次**：

| 交换机类型 | ARP 表内容 | 采集方式 |
|---|---|---|
| 纯 L2 接入（无 SVI） | **空** | 不采集；该设备下终端的 IP 从**其上联 L3 设备**的 ARP 表反查（按 MAC 匹配） |
| 汇聚 / 核心 / 网关（有 SVI） | 该 VLAN 全部活跃终端 | **优先 SNMP** `ipNetToMediaPhysAddress`；CLI `display arp` 作回退 |

**采集优先级**（同一 MAC 只留一条当前 IP）：

1. **SNMP 优先**：有 SVI 的华为设备用 PySNMP 读 `IP-MIB` 的 `ipNetToMediaPhysAddress`（`SNMP::Info` 的 `at_paddr` / `at_netaddr`）。新设备若只实现 `ipNetToPhysicalPhysAddress`，用同一张表的新叶，不另写扫描器。不占 SSH，不计入 K。
2. **CLI 回退**：仅当该设备 SNMP 不可用。命令 `display arp`，经 Netmiko 下发。与 MAC 的 CLI 回退合并为一次 SSH（§2.2）；合并不了才给该设备再 `K_i += 1`。
3. **本地 ARP 扫描**：只填 NetPulse 主机所在网段、且上面两级都没有的条目。

**网关是哪一台**（V6-P1-12）：采集 L3 设备时把 SVI 写入 `switch_svis(switch_id, vlan_id)`。按交换机在同一个事务里替换，提交前其他会话仍看见旧行。接入端口 `access_vlan = V` 时，网关是 `switch_svis.vlan_id = V` 的那些 L3。先只保留这些设备上的 ARP；仍有多条时，取本轮内存观察里时间最新的一条。没有匹配 SVI 时，退化为本轮全部观察里时间最新的一条。比较不依赖一张不存在的 ARP 历史表。写入台账时同时写 `ip_observed_at`。`switch_svis` 只表示三层网关，不证明二层 VLAN 已经建好。

**`ip_mac_conflict` 的定义**：同一次采集窗口、同一 VLAN 内，同一个 IP 对应两个不同 MAC。同一 MAC 换成新 IP 只更新台账，不算冲突。这个事件**只告警，不投递 `enforce`**。端口阻断只看未授权 MAC 和 §5 的策略。

**来源标记**：结果写入 `device_ledger.ip_address`、`ip_source`（`snmp` / `cli` / `scan` / `l3_reverse`）和 `ip_observed_at`。L2 端口上的终端用 `l3_reverse`。事件表上的 `ip_source` 只是当次事件的副本。

### 4.5 在线/离线判定（V6-P0-2 / V6-P1-7）

`miss_rounds` 在 `device_ledger` 上，一行 MAC 一个计数。结算必须等本轮成功结果收齐，**禁止**每台交换机返回时就把「本表没有的 MAC」加一。那样做，其他交换机的成功采集会把仍在线的终端打成离线。

一次全网调度使用一个 `round_id`。本轮结束后，只根据**本轮采集成功的交换机**结算：

1. MAC 只出现在一台交换机的非上行口：`miss_rounds = 0`，`status = online`，更新 `current_switch_id` 与端口。位置变化时写 `device_location_history`（`appear` / `move`）。
2. 同一轮出现在两台及以上交换机的非上行口：记 `mac_flap`，`miss_rounds = 0`，**不改** `current_port_*`，**不投递** `enforce`。
3. 本轮所有成功表里都没有，且 `current_switch_id` 属于本轮成功采集的交换机：`miss_rounds += 1`（同一 `round_id` 只加一次）。
4. `current_switch_id` 指向的交换机本轮没有成功结果（失败、丢弃、超时或熔断）：该 MAC 的 `miss_rounds` **不增不减**。这些交换机不更新 `last_collect_time`。终态的定义在 §3.1。

Trap 或其它非周期触发的成功采集可以更新 `last_collect_time`，MAC 出现时也可以归零并更新位置，但**不得**因为这次采集给缺席 MAC 加 `miss_rounds`。加一只属于周期结算。本轮周期采集成功时，结算只用这份周期表。周期点之前 60 秒内的另一份成功表，只在本轮周期没有成功时顶上，并且不把这台交换机当成失败。

**投递 `enforce` 必须在本轮结算完成之后**（V6-P0-4）。单台交换机的采集回调只把 MAC 表放进本轮缓冲。先合并、判 `mac_flap`、重算 `suspect_cascade`，再决定告警或阻断。白名单放行先于级联口判断：已授权 MAC 即使在 `suspect_cascade` 口上也不告警、不阻断。

离线阈值对齐交换机 MAC 老化，不用固定的 3 轮。`MAC_AGING_SEC` 默认 **300**，按型号在 PoC 回填。

```
offline_miss_rounds = ceil(MAC_AGING_SEC / P) + 1
miss_rounds >= offline_miss_rounds  →  status = offline，history 记 disappear
```

`P = 60/90/120` 时，阈值分别是 **6 / 5 / 4**。静默终端要先度过老化时间，才允许被标离线。

离线不产生 `unauthorized` 告警。台账行还在时，再次出现按上线或迁移处理，不当成新设备。

**采集健康度是另一路信号：**

```
now - last_collect_time > 2 × P  →  switches.status = stale，事件类型 stale_collection
```

终端 `offline` 与交换机 `stale` 不得互相推导。

---

## 五、 阻断模型

### 5.1 端口角色与白名单式护栏

`switch_ports.role` 取值：`uplink / trusted / user / phone / ap / unknown`。

**白名单式（deny-by-default）**：

| role | 可否执行 `shutdown` / `isolate_vlan` |
|---|---|
| `user` | ✅ 可（且需策略显式放开） |
| `uplink` / `trusted` | ❌ 永不 |
| `phone` / `ap` | ❌ 永不（承载 PoE 与话机，关断影响面大） |
| `unknown` | ❌ 永不，**降级为 `alert`** |

**只有显式标注为 `user` 的端口才可能被阻断**。不确定时不阻断。新纳管端口在人工确认前一律 `unknown`，这是安全默认。

### 5.2 动作分级与策略选择（V6-P1-3）

1. `alert`：仅告警（**上线默认，也是无策略命中时的动作**）
2. `isolate_vlan`：切隔离 VLAN（需预检通过，见 5.5）
3. `shutdown`：关闭端口（最激进）

`shutdown` 与 `isolate_vlan` **都不下发保存命令**（不 `write memory` / 不 `save`）。设备重启后端口回到重启前的启动配置。会保存启动配置的只有 §二十一 里读回成功的那一跳，阻断任务不能复用。

**选择规则**（只看 `enabled = true`）：

1. 候选范围：`port`（`switch_id` + `port_ifindex` 都命中）优先于 `switch`（只命中交换机），再优先于 `global`。
2. 同一范围只允许一条启用中的策略。启用时写入 `scope_key`：`global`、`switch:{switch_id}` 或 `port:{switch_id}:{port_ifindex}`。禁用时把 `scope_key` 置为 NULL。该列唯一。达梦的 UNIQUE 必须允许多个 NULL，多条禁用策略才能共存；这一点由 §15.6 确认。两条启用中的同一范围在数据库层冲突并返回 `409`。不能只靠先 SELECT 再 INSERT（V6-P1-10）。
3. 没有候选：动作就是 `alert`，不投递 `enforce` 任务。
4. 只有动作不是 `alert`、且端口没有 `suspect_cascade` / `enforce_suppressed`、且本轮没有 `mac_flap` 时才入阻断队列。告警只写 `detection_events`。`skipped_protected`、`skipped_cascade`、`binding_violation` 也只写 `detection_events`，不写 `block_records`。
5. 同一 `switch_id` 与 `port_ifindex` 已有 `block_records.result = success` 且 `released = false`，并且采集仍看到阻断效果时，不再投递 `enforce`。`shutdown` 看 `admin_status` 仍是 down；`isolate_vlan` 看 `access_vlan` 仍是这条记录对应的策略 VLAN。解除成功并把 `released` 写成 true 之后，下一轮才允许再次下发。采集看到端口已经回到启动配置时，记录保持 `released = false`。从一致变成不一致的那一轮写 `detection_events`，`event_type = block_drift`。之后的轮次在再次下发成功前不重复写。下一轮允许再入队。下发前另写一份 `port_config_snapshots`。设备确认成功后，把这条记录的 `snapshot_id` 改到新快照，旧快照行保留。同一端口不另插第二条未释放成功记录。再下发仍然不保存。要停掉自动阻断，走解除接口或 `enforce_suppressed`。

白名单 `valid_to` 已过或 `status != active` 时，该 MAC 视为未授权，再走上面的策略。判定以当时联查白名单为准，不以 `device_ledger.is_authorized` 缓存为准。

### 5.3 白名单绑定语义

| 白名单类型 | MAC 出现在绑定端口 | MAC 出现在其他端口 |
|---|---|---|
| `bind_type=global` | 放行 | 放行 |
| `bind_type=port` | 放行 | **放行但记 `binding_violation` 事件并告警，不阻断** |

设计取舍：绑定外**不阻断**。理由是便携设备跨工位接入是常态，绑定更多是资产管理诉求而非安全诉求；若绑定外即阻断，误伤率会高到无法运营。若后续确需强制绑定，应作为独立策略项并默认关闭。

### 5.4 单端口多 MAC 保护（V5-P2-1 修订）

**作用域仅限 `role='user'` 的端口**。`uplink`/`trusted`/`phone`/`ap`/`unknown` 端口本就永不阻断，对其计算 `suspect_cascade` 无意义——V5 的示例（"话机端口设为 3"）是错的，因为话机端口早已不可阻断。

**V6 规则**：
1. 每轮结算时重算 `role='user'` 端口的 MAC 数。大于阈值（端口 `mac_count_threshold` 优先于全局 `PORT_MAC_THRESHOLD`，默认 5）则 `suspect_cascade = true`；**小于或等于阈值则清除为 false**。标记不是粘住的。
2. `suspect_cascade` 端口上的未授权 MAC **只告警、禁止自动阻断**，需人工确认；
3. 阈值覆盖示例：**办公区用户口设为 3**（允许话机+PC 共口），**服务器区用户口设为 1**。

### 5.5 隔离 VLAN 预检（V5-P1-4 修订）

**V5 的缺陷**：把"预检结论"塞进 `switch_ports.isolate_vlan_id`，一列三义——既可能是"预检通过且 VLAN=X"，也可能是"预检失败"，还可能是"从未预检"。无法区分状态，也无法判断结果是否过期。

**V6 拆为三列**：

| 列 | 含义 |
|---|---|
| `isolate_vlan_id` | **预检通过的 VLAN 号**（仅在 status='pass' 时有效） |
| `precheck_status` | `pass` / `fail` / `unknown`（默认） |
| `precheck_time` | 预检完成时间 |

**怎样才是 `pass`**（两条都要满足。第 2 条尚未读完，或出口叶样本未通过时，保持 `unknown`，不记 `fail`）：

1. 当场只读能在这台华为上看到策略指定的 VLAN。用 Q-BRIDGE-MIB 的 `dot1qVlanStaticName`。叶名要由 §15.1 的华为样本确认；确认前这一条不能判 `pass`。看不到就 `fail`，并说明要先在设备上建好该 VLAN。第一版不下发创建 VLAN 的命令。`switch_svis` 不能代替这次读取。
2. 需要跨交换机到达时，最短上联都放行了这个 VLAN。远端终点是其他已纳管华为上、本次预检已经读到 `dot1qVlanStaticName` 且含该 VLAN 的交换机，不用 `switch_svis`。还有华为这次还没读完时，本条保持 `unknown`，不把未读当成没有。全部读完且没有任何远端含该 VLAN：上联集合为空，本条记 `pass`，只在本机隔离。空集合禁止猜一条 trunk，也禁止改 trunk（V6-P1-12）。存在远端终点时，只检查通往它的最短上联；等长的两条都要放行，更长的旁路不查。回到已经离开的交换机的边不延伸。没有简单路径，或跳数大于 `TRUNK_VLAN_MAX_HOPS = 8`，则 `fail`。这些边上的 `collected_at` 须在 60 分钟内，否则该边不能用。本机隔离不看邻居时间。
   「是否放行」与第 1 条同一次 SNMP 只读，不读 `switch_ports.allowed_vlans`，也不调用 §二十一。候选叶是 Q-BRIDGE-MIB 的 `dot1qVlanStaticEgressPorts`。端口号优先用 `hwL2IfPortIfIndex`，没有该叶再用 `dot1dBasePortIfIndex`。§15.1 的华为样本确认该叶对得上放行集合之前，存在远端终点时本条不能判 `pass`。本机隔离不读这一叶。

`PRECHECK_TTL = 1 小时`。`now - precheck_time > PRECHECK_TTL`，或 VLAN / 上联 allowed VLAN 刚被改过，都视为过期，必须重跑。过期期间 `precheck_status` 可以留着旧值，执行端认时间，不认过期的 `pass`。

**执行规则**：`isolate_vlan` 之前必须同时满足：`precheck_status = pass`、未过期、端口 `link_type = access`、`voice_vlan` 为空、预检 VLAN 与策略 VLAN 一致。任一不满足就拒绝并降级 `alert`。下发时再查一次第 2 条用过的邻居。已超过 60 分钟，则这次降级 `alert`，并把该端口 `precheck_status` 置为 `unknown`、清空 `precheck_time`。本机隔离不看邻居时间。不把 trunk / hybrid 口改成 access 来凑隔离。预检只读：上联没放行时不得顺手改 trunk。要追加 VLAN 只能走 §二十一，阻断路径不能调用它。

### 5.6 配置快照与回滚（V6-P1-4）

1. `shutdown` 或 `isolate_vlan` 下发**前**，把该端口写入 `port_config_snapshots`：`link_type`、`access_vlan`、`native_vlan`、`allowed_vlans`（文本，不用数组）、`voice_vlan`、`admin_status`、`port_role`。
2. 下发通道按动作分开，两条都不写启动配置：
   - `shutdown`：写凭证是 `snmp_write_community_encrypted`，或 SNMPv3 的 `snmp_v3_user` 加上已加密的 auth/priv。这些列有值时，用 PySNMP 把 `IF-MIB` 的 `ifAdminStatus` 设为 `down(2)`。这只改运行态。写凭证为空，或 SET 被拒绝，再经 Netmiko 下发 `shutdown`。禁止用 `snmp_community_encrypted` 做 SET。
   - `isolate_vlan`：经 Netmiko 下发 §九 的命令。效果对照 PacketFence 的 `_setVlan`（把 access VLAN 改成策略 VLAN），命令在本方案里重写。不使用它的 RADIUS CoA。
   - 解除阻断走原通道：SNMP 把 `ifAdminStatus` 设回 `up(1)`，或按快照把 access VLAN 设回 `original_vlan`。
3. 设备确认成功后才插入 `block_records`，`result = success`，`released = false`，并带上 `snapshot_id` 与 `original_vlan`。该端口已有未释放成功记录时，不另插一行，按 §5.2 第 5 条把 `snapshot_id` 改到新快照。设备返回失败时也留一行审计，但 `result = failed` 且 `released = true`，不能被解除接口当成未释放阻断。纯告警、`skipped_*` 和 `block_drift` 不写 `block_records`。
4. **单一真相原则**：下发给设备的变更**不回写** `switch_ports` 的配置列，一律由采集轮询回写。
5. 解除阻断必须指向一条 `result = success` 且 `released = false` 的 `block_records`。按它当前的 `snapshot_id` 恢复。没有这条记录就拒绝，返回 `409`。运行态已经等于该快照时，把记录标 `released = true`，不再下发恢复命令。运行态不同则按快照恢复，设备确认成功后才标 `released`。恢复失败则保持 `released = false`，在 `audit_logs.detail` 记下失败原因。这条记录仍可再次解除。

### 5.7 误判保护

人工把 `block_records.is_false_positive` 标为真之后，按 `(policy_id, switch_id, port_ifindex)` 统计**连续**误判次数。中间若有一条 `result = success` 且未被标误判的记录，计数清零。达到 `max_consecutive_false`（默认 3）时，把该端口的 `enforce_suppressed` 置为 true 并告警，**不修改**策略行的 `action`。global 策略没有「只对一个端口改动作」的列，改原策略会波及所有端口（V6-P1-10）。该口此后只告警，直到人工清除 `enforce_suppressed`。已经下发的阻断仍按 §5.6 从对应快照回滚。

---

## 六、 核心时序图

### 6.1 检测链路（三通道 + 采集健康度分离）

```mermaid
sequenceDiagram
    autonumber
    participant SW as 交换机
    participant TL as Trap Listener
    participant MQ as Redis 队列
    participant SCH as SSH 调度器
    participant ENG as 检测引擎
    participant DB as 数据库

    Note over SW,TL: 通道一：Trap 不结算 miss_rounds，也不推迟周期轮询
    SW->>TL: UDP linkUp(ifIndex)
    TL->>TL: 10s 去抖。距上次 MAC 采集不足 60s 则丢弃。uplink 丢弃
    TL->>MQ: 仅在需要时投递 collect_task

    Note over MQ,ENG: 通道二：所有采集 worker 共用一个队列
    MQ->>SCH: 周期采集（per-host 锁，持有者续租）
    SCH->>SW: 仅华为。基础 community 上走 Q-BRIDGE。标准表为空或 walk 失败才 Netmiko
    alt 采集成功
        SW-->>SCH: MAC 列表
        SCH-->>ENG: 放入本轮缓冲。此处不加 miss_rounds
        ENG->>DB: update switch.last_collect_time
    else 失败、丢弃、超时或熔断
        SCH-->>DB: 不改 miss_rounds，不更新 last_collect_time
    end

    Note over ENG,DB: 本轮收口之后才结算，才允许阻断
    ENG->>ENG: 合并成功 MAC 表。多口冲突记 mac_flap
    ENG->>DB: 按 4.5 结算 miss_rounds，重算 suspect_cascade
    ENG->>ENG: 白名单放行优先，再匹配策略
    alt 需要阻断
        ENG->>DB: insert detection_events
        ENG->>MQ: 投递 enforce_task
    else 仅告警或放行
        ENG->>DB: 需要时 insert detection_events
    end

    Note over SCH,DB: 通道三：有 SVI 的 L3。冲突只告警
    SCH->>SW: SNMP ARP，带 VLAN context，并写 switch_svis
    SW-->>ENG: mac 到 ip
    ENG->>DB: 回填 ip_address、ip_source、ip_observed_at
```

### 6.2 阻断链路（白名单式护栏 + 预检）

```mermaid
sequenceDiagram
    autonumber
    participant ENG as 检测引擎
    participant POL as 策略引擎
    participant SNAP as 配置快照
    participant SCH as SSH 调度器
    participant DEV as 交换机
    participant DB as 数据库

    ENG->>POL: 本轮结算后的 MAC@switch@port
    POL->>DB: 读 role、白名单、suspect_cascade、enforce_suppressed、策略

    alt role 非 user
        POL->>DB: detection_events skipped_protected
    else 白名单有效且绑定允许
        POL-->>ENG: allow
    else bind_type=port 且端口不在绑定内
        POL->>DB: detection_events binding_violation
        POL-->>ENG: allow
    else suspect_cascade 或 enforce_suppressed
        POL->>DB: detection_events，只告警
    else 本轮 mac_flap
        POL->>DB: detection_events mac_flap，不阻断
    else 该端口已有未释放的成功阻断
        POL-->>ENG: 不投递 enforce
    else 动作是 alert 或无策略
        POL->>DB: detection_events
    else 动作不是 alert
        alt isolate_vlan 但预检或端口类型不通过
            POL->>DB: detection_events，只告警，不改端口
        else shutdown，或 isolate_vlan 且预检通过
            POL->>SNAP: 下发前快照
            POL->>SCH: enforce，等待锁，持有者续租
            SCH->>DEV: shutdown 优先 SNMP set。isolate_vlan 走 CLI。都不保存
            alt 设备返回成功
                POL->>DB: block_records result=success，released=false
            else 设备返回失败
                POL->>DB: block_records result=failed，released=true
            end
            Note over POL,DB: 不回写 switch_ports
        end
    end
```

### 6.3 手动解除阻断 / 外部接口联动

```mermaid
sequenceDiagram
    autonumber
    participant ITSM as ITSM/OA
    participant API as FastAPI /external
    participant AUTH as 鉴权(幂等+签名)
    participant SNAP as 配置快照
    participant SCH as SSH 调度器
    participant DEV as 交换机
    participant DB as 数据库

    ITSM->>API: POST /external/ports/unblock（Bearer + HMAC + Nonce）
    API->>AUTH: 验签、nonce、身份与 client_id 均取自 Token
    API->>DB: insert api_idempotency(client_id, idem_key, 响应为空)
    alt 唯一约束冲突
        API->>DB: 回查既有行
        alt 响应已回填
            API-->>ITSM: 返回首次响应，不再执行
        else 仍在执行
            API-->>ITSM: 409，请稍后重试
        end
    else 插入成功，只有这一方继续
        API->>DB: 查找 result=success 且 released=false 的记录
        alt 没有可解除的记录
            API->>DB: 回填 409
            API-->>ITSM: 409
        else 有记录
            API->>SNAP: 按 snapshot_id 读取
            API->>SCH: enqueue enforce（等待锁，不抢占）
            SCH->>DEV: 按快照恢复端口
            alt 设备确认恢复成功
                API->>DB: 标记 released，写 audit_logs，回填幂等响应
                API-->>ITSM: 回执
            else 恢复失败
                API->>DB: 保持 released=false，在 audit_logs.detail 记下原因，回填失败
                API-->>ITSM: 失败。该记录仍可再次解除
            end
        end
    end
```

---

## 七、 数据模型

### 7.1 设计约束

- **MAC 归一化**：所有入口统一转为小写冒号分隔 `aa:bb:cc:dd:ee:ff`，入库前正则校验。连字符 `AA-BB-CC-DD-EE-FF` 和思科点分 `aabb.ccdd.eeff` 都要先转成这一格式。
- **端口标识**：`port_ifindex`（定位用）+ `port_name`（展示用），阻断与绑定以 ifIndex 为准。
- **时间**：达梦列类型是 `TIMESTAMP`。应用层写入 UTC。`updated_at` 由 SQLAlchemy `onupdate` 维护，不建数据库触发器。
- **数据库**：开发库就是达梦 DM8。ORM 只用标准 SQLAlchemy 类型，见 §17.1。空库只执行 §7.4 的 25 张 `CREATE`。§7.5 只处理已经建过、外键仍是 `ON DELETE CASCADE` 的旧库。以后换库只改这两处 SQL，不改 §7.3 的模型。
- **审计留存**：审计与历史类表**禁止** `ON DELETE CASCADE`，设备删除走软删除。
- **写入时机**：`device_location_history` **仅在新增/迁移/消失时写入**。
- **模型与 DDL 一致**：§7.3 是权威 ORM 定义。§7.3 没有整表重写的模型，以 V5 的对应模型为准，再叠加本节写出的列。**不要退回 V4**（V4 的 `device_ledger` 没有 `miss_rounds`）。这些列已经写进 §7.4 的 `CREATE`，空库不再执行 `ADD COLUMN`。主键与外键在 DDL 里都是 `BIGINT`；ORM 仍写 `Integer`。四张分区表的 ORM 仍以 `id` 为逻辑主键。达梦 DDL 的主键是 `(id, 时间列)`，只为满足分区约束。应用按 `id` 更新和删除。不把 `created_at` 加进 `api_idempotency` 的业务唯一索引。
- **软删除**：不提供 `DELETE FROM switches`。`is_active = false` 后，采集、Trap 触发、阻断都跳过该设备。

### 7.2 表清单（25 张）

**核心资产**：`switches`、`switch_ports`、`switch_svis`、`port_config_snapshots`
**白名单与台账**：`whitelists`、`whitelist_bindings`、`device_ledger`、`device_location_history`
**检测与阻断**：`detection_events`、`block_policies`、`block_records`
**拓扑**：`lldp_neighbors`
**权限与鉴权**：`users`、`roles`、`permissions`、`user_roles`、`role_permissions`、`api_clients`、`api_tokens`、`api_idempotency`
**运维与审计**：`audit_logs`、`config_backups`、`alert_channels`、`task_runs`、`switches_deleted_log`

> 初稿写 23 张，并把未给 DDL 的表退回 V4，会丢掉 V5 才有的 `miss_rounds`。该做法已撤销。空库只执行 §7.4，25 张表都在那里 `CREATE`。`api_clients` 用来给幂等键一个稳定主体。`switch_svis` 是第 25 张表，用来定义「这个 VLAN 的网关是哪台 L3」（V6-P1-12）。不为此再增加第 26 张表。

### 7.3 关键模型定义

```python
# ---------- 交换机：补 is_active（V5-P1-5） ----------
class SwitchModel(Base):
    __tablename__ = 'switches'
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(300), nullable=False)
    ip_address = Column(String(50), nullable=False, unique=True)
    vendor = Column(String(50))          # 第一版只接受 huawei。其他品牌见 §九 TODO
    model = Column("model", String(100), quote=True)  # 达梦 MODEL 是保留字，必须加引号
    snmp_version = Column(String(10), default='v2c')
    snmp_community_encrypted = Column(String(255))       # 只读。禁止用于 SET
    snmp_write_community_encrypted = Column(String(255)) # 写 community。空则 shutdown 走 Netmiko
    snmp_v3_user = Column(String(64))
    snmp_auth_protocol = Column(String(20))              # 如 SHA
    snmp_auth_key_encrypted = Column(String(255))
    snmp_priv_protocol = Column(String(20))              # 如 AES
    snmp_priv_key_encrypted = Column(String(255))
    ssh_port = Column(Integer, default=22)
    ssh_username = Column(String(150))
    ssh_password_encrypted = Column(String(255))
    status = Column(String(20), default='online')
    is_active = Column(Boolean, default=True)    # 软删除。false 时不再采集、不再阻断
    arp_via_cli = Column(Boolean, default=False) # 仅 ARP 走 CLI 时 K_i += 1。已因 MAC 回退加过 1 的，合并进同一次 SSH，不再加第二次。K 不乘 T_round
    last_collect_time = Column(DateTime(timezone=True), nullable=True)
    last_backup_time = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ---------- 端口：预检三列拆分（V5-P1-4）+ 级联标记 ----------
class SwitchPortModel(Base):
    __tablename__ = 'switch_ports'
    __table_args__ = (
        UniqueConstraint('switch_id', 'port_ifindex', name='uq_port_ifindex'),
        Index('ix_port_role', 'role'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    port_name = Column(String(192), nullable=False)
    description = Column(String(765))
    role = Column(String(20), default='unknown')   # 仅 'user' 可被阻断
    admin_status = Column(String(10), default='up')
    oper_status = Column(String(10), default='down')
    link_type = Column(String(20), default='access')  # access/trunk/hybrid，采集回写
    access_vlan = Column(Integer)                  # 由采集回写，下发不回写
    native_vlan = Column(Integer)                  # 由采集回写，下发不回写
    allowed_vlans = Column(Text)                   # 文本，不用数组。由采集回写，下发不回写
    voice_vlan = Column(Integer)                   # 非空则禁止 isolate_vlan
    poe_enabled = Column(Boolean, default=False)
    mac_count = Column(Integer, default=0)
    suspect_cascade = Column(Boolean, default=False)   # 每轮重算。大于阈值置位，小于或等于阈值清除
    enforce_suppressed = Column(Boolean, default=False)  # 误判达阈值后只告警，不改策略 action
    mac_count_threshold = Column(Integer, default=5)
    isolate_vlan_id = Column(Integer)              # 仅 precheck_status='pass' 时有效
    precheck_status = Column(String(10), default='unknown')   # pass/fail/unknown（V6 拆分）
    precheck_time = Column(DateTime(timezone=True), nullable=True)   # 过期需重跑
    last_poll_time = Column(DateTime(timezone=True), nullable=True)


class SwitchSviModel(Base):
    """L3 设备上的 SVI。按交换机在同一事务里替换，用来判断接入 VLAN 的网关。"""
    __tablename__ = 'switch_svis'
    __table_args__ = (UniqueConstraint('switch_id', 'vlan_id', name='uq_switch_svi'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    vlan_id = Column(Integer, nullable=False)
    collected_at = Column(DateTime(timezone=True), default=utcnow)


class PortConfigSnapshotModel(Base):
    __tablename__ = 'port_config_snapshots'
    __table_args__ = (Index('ix_snapshot_port_time', 'switch_id', 'port_ifindex', 'created_at'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='RESTRICT'), nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    port_name = Column(String(192))
    link_type = Column(String(20))
    access_vlan = Column(Integer)
    native_vlan = Column(Integer)
    allowed_vlans = Column(Text)           # 不用 ARRAY
    voice_vlan = Column(Integer)
    admin_status = Column(String(10))
    port_role = Column(String(20))
    reason = Column(String(64))
    consumed = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ---------- 检测事件：补完整枚举（V5-P1-7） ----------
class DetectionEventModel(Base):
    __tablename__ = 'detection_events'
    __table_args__ = (
        Index('ix_event_time_type', 'created_at', 'event_type'),
        Index('ix_event_mac', 'mac_address'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    event_type = Column(String(30), nullable=False)
    # 枚举：unknown_device / unauthorized / binding_violation / ip_mac_conflict /
    #       mac_flap / mac_move / port_down / stale_collection /
    #       skipped_protected / skipped_cascade / block_drift
    mac_address = Column(String(17))
    ip_address = Column(String(50))
    ip_source = Column(String(20))     # V6 新增：snmp/cli/scan/l3_reverse
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    port_ifindex = Column(Integer)
    port_name = Column(String(192))
    port_role = Column(String(20))
    source_channel = Column(String(20))     # trap/poll/scan
    severity = Column(String(10), default='info')
    handled = Column(Boolean, default=False)
    detail = Column(Text)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ---------- 台账：补齐 V5 已有列与 V6 新列（V6-P0-2） ----------
# 其余列沿用 V5 DeviceLedgerModel，不要退回 V4。
class DeviceLedgerModel(Base):
    __tablename__ = 'device_ledger'
    __table_args__ = (Index('ix_device_last_seen', 'last_seen'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17), nullable=False, unique=True)
    ip_address = Column(String(50), index=True)
    ip_source = Column(String(20))          # snmp/cli/scan/l3_reverse
    ip_observed_at = Column(DateTime(timezone=True))  # 本轮选中的那条 ARP 的时间
    hostname = Column(String(300))
    vendor_oui = Column(String(300))
    device_type = Column(String(150))
    fingerprint = Column(String(100))
    department = Column(String(150))
    owner = Column(String(150))
    current_switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    current_port_ifindex = Column(Integer)
    current_port_name = Column(String(192))
    status = Column(String(20), default='online')   # online/offline
    miss_rounds = Column(Integer, default=0)        # 见 §4.5，禁止每台交换机各自加一
    is_authorized = Column(Boolean, default=False)  # 缓存。判定以联查白名单为准
    first_seen = Column(DateTime(timezone=True), default=utcnow)
    last_seen = Column(DateTime(timezone=True), default=utcnow)


# ---------- 策略：补 CHECK 约束（V4-P2-22） ----------
class BlockPolicyModel(Base):
    __tablename__ = 'block_policies'
    __table_args__ = (
        CheckConstraint(
            "(scope_type = 'global' AND switch_id IS NULL AND port_ifindex IS NULL) OR "
            "(scope_type = 'switch' AND switch_id IS NOT NULL AND port_ifindex IS NULL) OR "
            "(scope_type = 'port' AND switch_id IS NOT NULL AND port_ifindex IS NOT NULL)",
            name='ck_policy_scope'),
        UniqueConstraint('scope_key', name='uq_policy_scope_key'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(300), nullable=False)
    scope_type = Column(String(20), default='global')
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'))
    port_ifindex = Column(Integer)
    action = Column(String(20), default='alert')
    isolate_vlan_id = Column(Integer)      # 策略指定的隔离 VLAN（与预检结论比对）
    enabled = Column(Boolean, default=True)
    scope_key = Column(String(80))         # 仅 enabled 时非空，UNIQUE；禁用置 NULL
    max_consecutive_false = Column(Integer, default=3)
    created_at = Column(DateTime(timezone=True), default=utcnow)
```

```python
# ---------- 调用方主体：幂等键挂在这里，不挂在 Token 上（V6-P1-2） ----------
class ApiClientModel(Base):
    __tablename__ = 'api_clients'
    id = Column(Integer, primary_key=True, autoincrement=True)
    client_name = Column(String(64), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# 本类取代 V4 的 ApiTokenModel。V4 的 client_name 列不再作为身份。
class ApiTokenModel(Base):
    __tablename__ = 'api_tokens'
    id = Column(Integer, primary_key=True, autoincrement=True)
    token_hash = Column(String(128), nullable=False, unique=True)
    client_id = Column(Integer, ForeignKey('api_clients.id'), nullable=False)
    scopes = Column(String(255))
    hmac_secret_encrypted = Column(String(255))
    expires_at = Column(DateTime(timezone=True))
    last_used_at = Column(DateTime(timezone=True))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ---------- 幂等：按 client_id 唯一。响应为空表示仍在执行 ----------
class ApiIdempotencyModel(Base):
    __tablename__ = 'api_idempotency'
    __table_args__ = (UniqueConstraint('client_id', 'idem_key', name='uq_idem'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    client_id = Column(Integer, ForeignKey('api_clients.id'), nullable=False)
    idem_key = Column(String(64), nullable=False)      # approval_ticket_id / ticket_id
    request_fingerprint = Column(String(64))           # SHA-256 十六进制。不一致则 409
    op_state = Column(String(20))                      # 仅 §二十一：planned/applying/applied/failed/refused
    response_status = Column(Integer)                  # 空 = in_progress
    response_body = Column(Text)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    expires_at = Column(DateTime(timezone=True))
```

> Token 轮换时多个 Token 指向同一个 `api_clients` 行，幂等键不变。`client_name` 在 `api_clients` 上唯一，两个系统不能共用一个名字。请求体里的名字一律忽略。
>
> 并发时只有插入成功的请求可以执行副作用。冲突后若 `response_body` 仍为空，返回 `409`，调用方稍后用同一键重试。用 `INSERT` 捕获达梦的唯一约束错误，再按同一规则回查。不写 `ON CONFLICT`。`op_state` 只给 §二十一 使用。白名单和解除阻断保持 NULL，仍按响应体是否为空判断进行中。

> §7.3 的 `CheckConstraint` 需补充导入：`from sqlalchemy import CheckConstraint`。

### 7.4 达梦建表语句

可执行脚本是 `sql/dm8/001_schema.sql`，在业务用户 `NETPULSE` 下执行。`sql/dm8/002_legacy_fk.sql` 只给旧库，空库不执行。脚本文件保存为 UTF-8。这台镜像里的 disql 读脚本时按 GBK 预扫描，UTF-8 的 `。` `，` `（）` `「」` 会把换行吃进注释，随后把 `BIGINT` 报成 `-2007`。交给 disql 之前先转成 GBK。转码只为通过预扫描，实例 `GLOBAL_CHARSET` 仍是 UTF-8。达梦把 `MODEL` 当作保留字，不加引号就建不了表，查询也写不成。交换机型号列因此写成 `"model"`，ORM 使用 `quote=True`。

```sql
-- 达梦 DM8。空库只执行本段。不要再执行 §7.5，也不要再 ADD COLUMN。
-- 自增 BIGINT IDENTITY，布尔 TINYINT，大字段 CLOB，时间 TIMESTAMP。主键和外键都是 BIGINT。
-- 水平分区表的主键必须包含分区键。四张分区表因此使用 (id, 时间列)。能出现汉字的 VARCHAR 已按 UTF-8 乘 3，见 §17.2。
-- api_idempotency 的业务唯一索引不含时间列，写成 GLOBAL。
-- §15.6 若达梦拒绝这个 GLOBAL 唯一索引，则这张表不分区，按 expires_at 删除过期行。
-- 初始分区上界是 2026-11-01。早于该时刻的行进第一分区，之后由 INTERVAL 按月自动增加。

-- 1. 交换机
CREATE TABLE switches (
    id                              BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                            VARCHAR(300) NOT NULL,
    ip_address                      VARCHAR(50)  NOT NULL UNIQUE,
    vendor                          VARCHAR(50),
    "model"                         VARCHAR(100),
    snmp_version                    VARCHAR(10) DEFAULT 'v2c',
    snmp_community_encrypted        VARCHAR(255),
    snmp_write_community_encrypted  VARCHAR(255),
    snmp_v3_user                    VARCHAR(64),
    snmp_auth_protocol              VARCHAR(20),
    snmp_auth_key_encrypted         VARCHAR(255),
    snmp_priv_protocol              VARCHAR(20),
    snmp_priv_key_encrypted         VARCHAR(255),
    ssh_port                        INTEGER DEFAULT 22,
    ssh_username                    VARCHAR(150),
    ssh_password_encrypted          VARCHAR(255),
    status                          VARCHAR(20) DEFAULT 'online',
    is_active                       TINYINT DEFAULT 1,
    arp_via_cli                     TINYINT DEFAULT 0,
    last_collect_time               TIMESTAMP,
    last_backup_time                TIMESTAMP,
    created_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. 用户。role 列保留，但不再参与鉴权。
CREATE TABLE users (
    id             BIGINT IDENTITY(1,1) PRIMARY KEY,
    username       VARCHAR(150) NOT NULL UNIQUE,
    password_hash  VARCHAR(255) NOT NULL,
    role           VARCHAR(20) DEFAULT 'viewer',
    is_active      TINYINT DEFAULT 1,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 3. 端口。native_vlan 与 allowed_vlans 只由采集回写。
CREATE TABLE switch_ports (
    id                    BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id             BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex          INTEGER NOT NULL,
    port_name             VARCHAR(192) NOT NULL,
    description           VARCHAR(765),
    role                  VARCHAR(20) DEFAULT 'unknown',   -- 仅 'user' 可被阻断
    admin_status          VARCHAR(10) DEFAULT 'up',
    oper_status           VARCHAR(10) DEFAULT 'down',
    link_type             VARCHAR(20) DEFAULT 'access',    -- access/trunk/hybrid
    access_vlan           INTEGER,                        -- 由采集回写
    native_vlan           INTEGER,                        -- 由采集回写
    allowed_vlans         CLOB,                           -- 文本，禁止用数组。由采集回写
    voice_vlan            INTEGER,                        -- 非空则禁止 isolate_vlan
    poe_enabled           TINYINT DEFAULT 0,
    mac_count             INTEGER DEFAULT 0,
    suspect_cascade       TINYINT DEFAULT 0,
    enforce_suppressed    TINYINT DEFAULT 0,
    mac_count_threshold   INTEGER DEFAULT 5,
    isolate_vlan_id       INTEGER,          -- 仅 precheck_status='pass' 且未过期时有效
    precheck_status       VARCHAR(10) DEFAULT 'unknown',   -- pass/fail/unknown
    precheck_time         TIMESTAMP,
    last_poll_time        TIMESTAMP,
    CONSTRAINT uq_port_ifindex UNIQUE (switch_id, port_ifindex)
);
CREATE INDEX ix_port_role ON switch_ports(role);

-- 4. 某台 L3 上有哪些 SVI。网关判断和 §二十一 的终点只用这张表。
CREATE TABLE switch_svis (
    id           BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id    BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    vlan_id      INTEGER NOT NULL,
    collected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_switch_svi UNIQUE (switch_id, vlan_id)
);

-- 5. 端口配置快照。RESTRICT：误执行 DELETE 时不能把回滚数据级联掉。
CREATE TABLE port_config_snapshots (
    id             BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id      BIGINT NOT NULL REFERENCES switches(id) ON DELETE RESTRICT,
    port_ifindex   INTEGER NOT NULL,
    port_name      VARCHAR(192),
    link_type      VARCHAR(20),
    access_vlan    INTEGER,
    native_vlan    INTEGER,
    allowed_vlans  CLOB,             -- 文本，禁止用数组类型
    voice_vlan     INTEGER,
    admin_status   VARCHAR(10),
    port_role      VARCHAR(20),
    reason         VARCHAR(64),
    consumed       TINYINT DEFAULT 0,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_snapshot_port_time
    ON port_config_snapshots(switch_id, port_ifindex, created_at);

-- 6. 白名单
CREATE TABLE whitelists (
    id                 BIGINT IDENTITY(1,1) PRIMARY KEY,
    mac_address        VARCHAR(17) NOT NULL UNIQUE,
    device_name        VARCHAR(300),
    device_type        VARCHAR(150),
    department         VARCHAR(150),
    owner              VARCHAR(150),
    bind_type          VARCHAR(20) DEFAULT 'global',
    status             VARCHAR(20) DEFAULT 'active',
    valid_from         TIMESTAMP,
    valid_to           TIMESTAMP,
    approval_ticket_id VARCHAR(64),
    source             VARCHAR(20) DEFAULT 'manual',
    created_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_wl_ticket ON whitelists(approval_ticket_id);

-- 7. 白名单端口绑定
CREATE TABLE whitelist_bindings (
    id            BIGINT IDENTITY(1,1) PRIMARY KEY,
    whitelist_id  BIGINT NOT NULL REFERENCES whitelists(id) ON DELETE CASCADE,
    switch_id     BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex  INTEGER NOT NULL,
    port_name     VARCHAR(192),
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_wl_binding UNIQUE (whitelist_id, switch_id, port_ifindex)
);

-- 8. 终端台账
CREATE TABLE device_ledger (
    id                    BIGINT IDENTITY(1,1) PRIMARY KEY,
    mac_address           VARCHAR(17) NOT NULL UNIQUE,
    ip_address            VARCHAR(50),
    ip_source             VARCHAR(20),
    ip_observed_at        TIMESTAMP,
    hostname              VARCHAR(300),
    vendor_oui            VARCHAR(300),
    device_type           VARCHAR(150),
    fingerprint           VARCHAR(100),
    department            VARCHAR(150),
    owner                 VARCHAR(150),
    current_switch_id     BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    current_port_ifindex  INTEGER,
    current_port_name     VARCHAR(192),
    status                VARCHAR(20) DEFAULT 'online',
    miss_rounds           INTEGER DEFAULT 0,
    is_authorized         TINYINT DEFAULT 0,
    first_seen            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_seen             TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_device_ip   ON device_ledger(ip_address);
CREATE INDEX ix_device_seen ON device_ledger(last_seen);

-- 9. 位置历史。主键含 changed_at，满足分区键必须进入主键。
CREATE TABLE device_location_history (
    id            BIGINT IDENTITY(1,1) NOT NULL,
    mac_address   VARCHAR(17) NOT NULL,
    switch_id     BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex  INTEGER,
    port_name     VARCHAR(192),
    ip_address    VARCHAR(50),
    change_type   VARCHAR(20),
    changed_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (id, changed_at)
)
PARTITION BY RANGE (changed_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_dlh_mac_time ON device_location_history(mac_address, changed_at);

-- 10. 检测事件。主键含 created_at。
CREATE TABLE detection_events (
    id              BIGINT IDENTITY(1,1) NOT NULL,
    event_type      VARCHAR(30) NOT NULL,
    mac_address     VARCHAR(17),
    ip_address      VARCHAR(50),
    ip_source       VARCHAR(20),
    switch_id       BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex    INTEGER,
    port_name       VARCHAR(192),
    port_role       VARCHAR(20),
    source_channel  VARCHAR(20),
    severity        VARCHAR(10) DEFAULT 'info',
    handled         TINYINT DEFAULT 0,
    detail          CLOB,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_event_time_type ON detection_events(created_at, event_type);
CREATE INDEX ix_event_mac ON detection_events(mac_address) GLOBAL;

-- 11. 策略。禁用时 scope_key 必须为 NULL。达梦 UNIQUE 要允许多个 NULL。
CREATE TABLE block_policies (
    id                      BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                    VARCHAR(300) NOT NULL,
    scope_type              VARCHAR(20) DEFAULT 'global',
    switch_id               BIGINT REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex            INTEGER,
    action                  VARCHAR(20) DEFAULT 'alert',
    isolate_vlan_id         INTEGER,
    enabled                 TINYINT DEFAULT 1,
    scope_key               VARCHAR(80),
    max_consecutive_false   INTEGER DEFAULT 3,
    created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_policy_scope_key UNIQUE (scope_key),
    CONSTRAINT ck_policy_scope CHECK (
        (scope_type = 'global' AND switch_id IS NULL AND port_ifindex IS NULL) OR
        (scope_type = 'switch' AND switch_id IS NOT NULL AND port_ifindex IS NULL) OR
        (scope_type = 'port'   AND switch_id IS NOT NULL AND port_ifindex IS NOT NULL)
    )
);

-- 12. 阻断记录
CREATE TABLE block_records (
    id                BIGINT IDENTITY(1,1) PRIMARY KEY,
    policy_id         BIGINT REFERENCES block_policies(id) ON DELETE SET NULL,
    mac_address       VARCHAR(17),
    switch_id         BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex      INTEGER,
    port_name         VARCHAR(192),
    action_taken      VARCHAR(20),
    cmd_sent          CLOB,
    original_vlan     INTEGER,
    snapshot_id       BIGINT REFERENCES port_config_snapshots(id) ON DELETE SET NULL,
    result            VARCHAR(20),
    is_false_positive TINYINT DEFAULT 0,
    operator          VARCHAR(150),
    ticket_id         VARCHAR(64),
    released          TINYINT DEFAULT 0,
    released_by       VARCHAR(150),
    released_at       TIMESTAMP,
    created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_block_time ON block_records(created_at);
CREATE INDEX ix_block_port ON block_records(switch_id, port_ifindex);

-- 13. LLDP 邻居。按 switch_id 在同一事务里替换。
CREATE TABLE lldp_neighbors (
    id                  BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id           BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    local_port_ifindex  INTEGER,
    remote_sys_name     VARCHAR(300),
    remote_chassis_id   VARCHAR(100),
    remote_port_desc    VARCHAR(300),
    matched_switch_id   BIGINT,
    collected_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_lldp_neighbor UNIQUE (switch_id, local_port_ifindex, remote_chassis_id)
);
CREATE INDEX ix_lldp_switch_time ON lldp_neighbors(switch_id, collected_at);

-- 14–17. RBAC
CREATE TABLE roles (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    code        VARCHAR(32) NOT NULL UNIQUE,
    name        VARCHAR(192) NOT NULL,
    description VARCHAR(765)
);
CREATE TABLE permissions (
    id    BIGINT IDENTITY(1,1) PRIMARY KEY,
    code  VARCHAR(64) NOT NULL UNIQUE,
    name  VARCHAR(192) NOT NULL
);
CREATE TABLE user_roles (
    id       BIGINT IDENTITY(1,1) PRIMARY KEY,
    user_id  BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_id  BIGINT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    CONSTRAINT uq_user_role UNIQUE (user_id, role_id)
);
CREATE TABLE role_permissions (
    id            BIGINT IDENTITY(1,1) PRIMARY KEY,
    role_id       BIGINT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_id BIGINT NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
    CONSTRAINT uq_role_perm UNIQUE (role_id, permission_id)
);

-- 18. 调用方主体。client_name 唯一，Token 只引用它。
CREATE TABLE api_clients (
    id           BIGINT IDENTITY(1,1) PRIMARY KEY,
    client_name  VARCHAR(64) NOT NULL UNIQUE,
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 19. Token。身份是 client_id，没有 client_name 列。
CREATE TABLE api_tokens (
    id                      BIGINT IDENTITY(1,1) PRIMARY KEY,
    token_hash              VARCHAR(128) NOT NULL UNIQUE,
    client_id               BIGINT NOT NULL REFERENCES api_clients(id),
    scopes                  VARCHAR(255),
    hmac_secret_encrypted   VARCHAR(255),
    expires_at              TIMESTAMP,
    last_used_at            TIMESTAMP,
    is_active               TINYINT DEFAULT 1,
    created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 20. 幂等。op_state 只给 §二十一。
-- 主键含 created_at。业务唯一仍是 (client_id, idem_key)，不把 created_at 加进该索引。
CREATE TABLE api_idempotency (
    id                    BIGINT IDENTITY(1,1) NOT NULL,
    client_id             BIGINT NOT NULL REFERENCES api_clients(id),
    idem_key              VARCHAR(64) NOT NULL,
    request_fingerprint   VARCHAR(64),
    op_state              VARCHAR(20),
    response_status       INTEGER,
    response_body         CLOB,
    created_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    expires_at            TIMESTAMP,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE UNIQUE INDEX uq_idem ON api_idempotency(client_id, idem_key) GLOBAL;

-- 21. 审计。主键含 created_at。
CREATE TABLE audit_logs (
    id           BIGINT IDENTITY(1,1) NOT NULL,
    username     VARCHAR(150),
    action       VARCHAR(64) NOT NULL,
    target_type  VARCHAR(32),
    target_id    VARCHAR(64),
    detail       CLOB,
    ip_source    VARCHAR(64),
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_audit_time ON audit_logs(created_at);
CREATE INDEX ix_audit_user ON audit_logs(username) GLOBAL;

-- 22. 配置备份。RESTRICT，避免误删交换机时级联掉备份。
CREATE TABLE config_backups (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id   BIGINT NOT NULL REFERENCES switches(id) ON DELETE RESTRICT,
    content     CLOB NOT NULL,
    size_bytes  INTEGER,
    checksum    VARCHAR(64),
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_backup_time ON config_backups(created_at);

-- 23. 告警通道
CREATE TABLE alert_channels (
    id            BIGINT IDENTITY(1,1) PRIMARY KEY,
    name          VARCHAR(192) NOT NULL,
    channel_type  VARCHAR(20) NOT NULL,
    config_json   CLOB,
    enabled       TINYINT DEFAULT 1,
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 24. 任务运行。RESTRICT。
CREATE TABLE task_runs (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    task_name   VARCHAR(100) NOT NULL,
    switch_id   BIGINT REFERENCES switches(id) ON DELETE RESTRICT,
    status      VARCHAR(20) DEFAULT 'running',
    message     CLOB,
    started_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP
);
CREATE INDEX ix_task_name_time ON task_runs(task_name, started_at);

-- 25. 软删除留痕。不引用 switches，避免和「禁止 DELETE」互相卡住。
CREATE TABLE switches_deleted_log (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id   BIGINT,
    switch_name VARCHAR(300),
    operator    VARCHAR(150),
    reason      VARCHAR(765),
    deleted_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 界面默认账号。登录用户名 admin，口令原文 admin。库存 pbkdf2，不存明文。
-- users.role 仍不参与鉴权，这里保持列默认 viewer。已有同名用户时不覆盖口令。
INSERT INTO users (username, password_hash, is_active)
SELECT 'admin', 'pbkdf2_sha256$200000$674d03171415ece0$cbcdafcbc720c417ed9b9e881f880282beb391a8e53e86e09eeea2ea1220ec78', 1
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM users WHERE username = 'admin');
```

### 7.5 旧库外键修正（V5-P0-1 修订）

空库不要执行本节。`switches_deleted_log`、`is_active` 和全部 25 张表的 `CREATE` 只在 §7.4。

本节只用于已经按旧脚本建过、`config_backups.switch_id` 或 `task_runs.switch_id` 仍是 `ON DELETE CASCADE` 的库。要改的是级联行为，不是再加一列。列不全的旧库按空库重建，不在这里逐列 `ADD`。

旧库若 `api_tokens` 仍有 `client_name`、没有 `client_id`：按 `client_name` 去重插入 `api_clients`，回填 `client_id`。之后鉴权只读 `client_id`。新库的 `api_tokens` 在 §7.4 里直接带 `client_id`。

```sql
-- 先查出外键名再删除，然后按下面的名字重建。不写 DROP CONSTRAINT IF EXISTS。
-- SELECT constraint_name FROM user_constraints
--  WHERE table_name = 'CONFIG_BACKUPS' AND constraint_type = 'R';
-- ALTER TABLE config_backups DROP CONSTRAINT <constraint_name>;
ALTER TABLE config_backups ADD CONSTRAINT config_backups_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;

-- task_runs 同样先查后删，再执行：
ALTER TABLE task_runs ADD CONSTRAINT task_runs_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;
```

> 删除一台交换机的唯一路径：`UPDATE switches SET is_active = false`，并插入 `switches_deleted_log`。不执行 `DELETE FROM switches`。`port_config_snapshots`、`config_backups`、`task_runs` 使用 `ON DELETE RESTRICT`，避免有人误删时把回滚数据和审计级联掉。

---

## 八、 对外集成接口规范

### 8.1 鉴权

- `Authorization: Bearer <token>`，token 存哈希，支持过期与 scope 限制。外部接口只认 `api_tokens.scopes`。人机界面只认 `roles` / `permissions` / `user_roles` / `role_permissions`。`users.role` 不再参与鉴权（V6-P2-4）。
- **身份不可自报**：`operator` 取自 Token 主体。`client_id` 取自该 Token 的 `api_tokens.client_id`。请求体里的操作者、`client_name` 一律忽略。
- **防重放**：`X-Timestamp`（Unix 秒，UTC）+ `X-Nonce` + `X-Signature`（HMAC-SHA256，覆盖 method、path、body、timestamp、nonce），时间窗 ±5 分钟。同一 `client_id` 的 nonce 在 Redis 里保留 10 分钟，重复 nonce 直接拒绝。
- **HMAC 字节**：方法大写、路径、十进制时间戳、nonce 这四段用换行 `\n` 连成一段，编码为 UTF-8，然后再接上原始 body 的字节。body 为空时，第四段后面仍保留那个换行，后面是零字节。签名是这些字节的 HMAC-SHA256，十六进制小写。无时区的时间按 UTC 解释。
- **高危操作**：`policy:write`、`credential:write`、`ops:trunk-vlan` 需 scope 授权并二次确认。`ops:trunk-vlan` 的 dry-run 只读设备，apply 才改配置，见 §二十一。

### 8.2 幂等

1. **幂等键只取 body 字段**（`approval_ticket_id` / `ticket_id`）。请求头 `Idempotency-Key` 仅作兼容，与 body 不一致时返回 `400`。
2. 归属是 `client_id`，不是 `token_id`，也不是请求里的名字。Token 轮换不影响幂等；两个系统不能共用一个 `client_name`。
3. 插入成功的一方才执行。`response_body` 为空表示还在执行。
4. 冲突后：指纹不同返回 `409`；响应已回填则原样返回首次的 status 与 body，不重复执行；响应仍为空也返回 `409`，不得把空 body 当成成功。白名单和解除阻断的 `request_fingerprint` 存规范化字符串的 SHA-256，十六进制小写，64 字符。原文不入库。顺序固定：方法大写、请求路径、MAC 先归一化为小写冒号、PUT 的 `status` 小写。各段之间用一个换行 `\n` 连接后再哈希。开通没有 `status`，只有三段。同一 `approval_ticket_id` 先开通再停用，哈希不同，返回 `409`。停用使用新的票据号。开通的重放仍返回第一次的响应。解除阻断按本条。§二十一 不把已经回填的 dry-run 响应当成 apply 已经完成，见第 7 条。
5. 用 `INSERT` 捕获达梦的唯一约束错误，然后按同一规则回查。不写 `ON CONFLICT`。
6. `expires_at` 默认 7 天。清理前若 `whitelists.approval_ticket_id` 或 `block_records.ticket_id` 已经有对应业务行，幂等行可以删；之后同一键重放时先查业务表，查到就返回既有结果，不再插入。查不到则拒绝，要求新的票据号，避免静默再执行一次。
7. 例外仅 §二十一，而且只靠 `op_state` 的条件更新，不靠第二条 `INSERT`。指纹仍只含起点 `switch_id`、`port_ifindex` 和 `vlan_id`，不含 `confirm` 与 `dry_run_digest`。同一 `ticket_id` 只有一行。dry-run 把该行写成 `planned` 并填上 `response_body`。apply 执行 `UPDATE ... SET op_state = 'applying' WHERE op_state = 'planned'`，并且指纹与 `dry_run_digest` 都匹配；影响行数是 1 的一方才写设备。写入方同时持有 Redis 锁，键是 `client_id` 与 `ticket_id`。续租按 §2.4，放在独立定时任务上，每 10 秒一次，TTL 用 `LOCK_TTL`。续租失败就停止写设备。锁还在时，另一支 apply 返回 `409`，响应里带当前 `op_state`，不写设备，也不把 dry-run 正文当成成功。「已经写入」指 `response_body` 里已经有该跳的提交结果。只拿到锁，或只把 `op_state` 改成 `applying`，都不算写入。锁过期且还没有任何跳写入：条件更新回 `planned`。已经有跳写入：条件更新为 `failed`，返回已记录的部分结果，不自动撤回。`applied`、`failed`、`refused` 的重放只返回已记录的结果。抢到 `applying` 之后要重走路径；现场摘要不一致且尚未写入任何跳时，把 `op_state` 改回 `planned`。白名单和解除阻断不使用这条例外。

### 8.3 接口清单

| 方法 | 路径 | 幂等键 | 端口定位方式 |
|---|---|---|---|
| POST | `/api/v1/external/whitelists` | `approval_ticket_id` | — |
| PUT | `/api/v1/external/whitelists/{mac}/status` | `approval_ticket_id` | — |
| GET | `/api/v1/external/devices/{mac}` | — | — |
| POST | `/api/v1/external/ports/unblock` | `ticket_id` | **`port_ifindex`** |
| POST | `/api/v1/external/ops/trunk-vlan:dry-run` | `ticket_id` | 起点 **`port_ifindex`** |
| POST | `/api/v1/external/ops/trunk-vlan:apply` | `ticket_id` | 起点 **`port_ifindex`**，body 另带 `dry_run_digest` |

### 8.4 端口定位：ifIndex 为准

- 接口主参数为 `port_ifindex`（整数）。
- 保留 `port_name` 作兼容，但**服务端必须解析为 ifIndex 并校验存在性**，解析不到返回 `404`，**严禁猜测或模糊匹配**。
- 响应回显 `port_ifindex` + `port_name`，便于调用方核对。

### 8.5 示例：OA 审批通过同步白名单

```http
POST /api/v1/external/whitelists HTTP/1.1
Authorization: Bearer <token>
X-Timestamp: 1789045945
X-Nonce: 7f3c1a0e
X-Signature: <hmac-sha256>
Content-Type: application/json

{
  "mac_address": "AA-BB-CC-DD-EE-FF",
  "device_name": "研发部-张三的笔记本",
  "device_type": "Windows Laptop",
  "department": "研发部",
  "owner": "张三",
  "bind_type": "global",
  "approval_ticket_id": "OA-2026-100801",
  "bindings": []
}
```

> `X-Timestamp: 1789045945` 对应 `2026-09-10T13:12:25Z`，响应 `created_at` 是 1 秒后的 `2026-09-10T13:12:26Z`。MAC 入库前归一化为 `aa:bb:cc:dd:ee:ff`。思科点分格式 `aabb.ccdd.eeff` 同样要在入库前转成这一格式。一期只接受 `bind_type = global` 且 `bindings` 为空。`status` 只接受 `active` 和 `disabled`，停用写 `disabled`。

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "id": 1024,
    "mac_address": "aa:bb:cc:dd:ee:ff",
    "status": "active",
    "effective": true,
    "created_at": "2026-09-10T13:12:26Z"
  }
}
```

### 8.6 示例：解除端口阻断

```json
POST /api/v1/external/ports/unblock
{
  "switch_ip": "192.168.1.254",
  "port_ifindex": 5,
  "port_name": "GigabitEthernet0/5",
  "ticket_id": "IT-2026-8831"
}
```

没有 `result = success` 且 `released = false` 的 `block_records` 时返回 `409`，不改端口。`result = failed` 的行不能用来恢复。运行态已经等于该记录当前快照时，把记录标 `released = true`，不再下发恢复命令。`operator` 由 Token 主体回填。`restored` 回显该记录 `snapshot_id` 指向的快照，不回显端口当前值。

### 8.7 人机界面（一期）

一期页面用会话 Token，不用外部 HMAC。任一启用用户可以登录。登录后从右上角用户名打开「修改密码」或「退出登录」。修改密码要填写当前口令、新口令和确认口令，审计不记录口令原文。空库执行 `sql/dm8/001_schema.sql` 时写入默认界面用户 `admin`，口令是 `admin`，库中只存 `pbkdf2` 哈希；已有同名用户时不覆盖。`users.role` 仍不参与鉴权，角色表还没有灌入。页面不提供阻断、隔离 VLAN、解除阻断、trunk 追加或拓扑。

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/v1/session` | 登录，返回会话 Token |
| PUT | `/api/v1/session/password` | 已登录用户修改自己的口令。必须提交当前口令。当前口令错误返回 `400`，不使会话失效 |
| GET、POST | `/api/v1/switches` | 列表与登记。登记只接受 `vendor=huawei`。响应不含 community 或 SSH 口令 |
| POST | `/api/v1/switches/{id}/deactivate` | 停用并写 `switches_deleted_log`，不删除行 |
| GET、POST | `/api/v1/switches/{id}/ports` | 列端口、手工写角色 |
| GET、POST | `/api/v1/whitelists` | 界面上的全局白名单。`source=manual`，不走外部幂等键 |
| PUT | `/api/v1/whitelists/{mac}/status` | 界面上启用或停用 |
| GET | `/api/v1/devices` | 台账列表。没有采集时为空 |
| GET | `/api/v1/events` | 告警列表。只读 |
| GET | `/api/v1/audit-logs` | 审计列表 |
| GET | `/api/v1/wizard/replicas` | 预览 `W_init`，不写 `COLLECT_REPLICAS` |
| GET | `/api/v1/wizard/replicas/current` | 读当前已保存的副本数 |
| POST | `/api/v1/wizard/replicas` | `confirm=true` 才写入 |

列表最多返回 200 行。静态页面在 `frontend/static`，Vue 3.5.43 与 Element Plus 2.14.7 用各自锁定包里的浏览器构建。Vis-network 不在这一期。

---

## 九、 厂商适配

第一版只实现华为 VRP。纳管只接受 `vendor = huawei`。其他品牌的请求返回 `400`，不入库。Netmiko 的 `device_type = huawei` 由代码按 `vendor` 选定，不作为请求字段，也不另加列。

| 厂商 | Netmiko `device_type` | MAC 主路径 | MAC 的 CLI 回退 | 验证 |
|---|---|---|---|---|
| 华为 VRP | `huawei` | 基础 community 上的 `dot1qTpFdbPort`，索引是 `dot1qFdbId` + MAC。端口映射优先 `hwL2IfPortIfIndex`，否则 `dot1dBasePortIfIndex`。`community@vlan` 为空不单独触发 CLI | `display mac-address`，由 ntc-templates 的 `huawei_vrp_display_mac-address` 解析 | 待现场 V200、V600 样本通过 |

> CLI 列是回退，不是主路径。分页用该驱动的 `screen-length 0 temporary`，不自写分页状态机。验证责任在 §15.1。`pf::Switch::Huawei` 的 RADIUS / CoA 不采用。

**隔离 VLAN**：`port access vlan N`。只对 `link_type = access` 且没有 voice VLAN 的端口下发。trunk / hybrid 口拒绝，不先改成 access。`shutdown` 优先是 `ifAdminStatus = down(2)`，不是 CLI。

**ARP 的 CLI 回退**：`display arp`。

**TODO（后期，本版不实现）**：思科 IOS/IOS-XE、思科 NX-OS、H3C Comware、锐捷 RGOS、中兴交换机。这里不写它们的 `device_type`、MIB 上下文或命令。海康摄像头不是交换机，不登录，后期也不作为交换机适配。

**共识要点**：阻断下发**不保存配置**，设备重启后端口自动恢复。任何会话都不得调用 `save_config()`。唯一会保存启动配置的是 §二十一，而且只保存读回已经成功的那一跳。

---

## 十、 SSH 调度器与容量规划

### 10.1 调度规则

- 所有采集 worker 共用一个 `collect` 队列。不按 IP 哈希分队列。
- **per-host 锁**（Redis，带持有者标识、续租和 `LOCK_TTL`）：同一交换机同时只有一个会话。续租在独立定时任务上，不在被 Netmiko 或 SNMP 堵住的线程上。续租失败则停止写设备。阻断和 §二十一 都等待锁，不取消正在运行的采集。超时先关 SSH 再解锁。运维任务一次只锁当前这一跳，写完或失败后释放，再处理下一台。
- **队列**：采集走 `collect`，阻断走 `enforce`，上联 VLAN 追加走 `ops`。同一 `worker-enforce` 镜像里两个进程，一个只消费 `enforce`，一个只消费 `ops`。不新增镜像，不自动改副本数。不把 `ops` 算进 `K_ssh`，也不因此改 §2.2、§2.3。
- 只调度 `is_active = true` 且 `vendor = huawei` 的交换机。
- **超时与熔断**：`CIRCUIT_FAILS = 5`。同一台连续 5 次失败或超时，投递前记为终态「熔断」。丢弃不计数，也不清零。一次成功就清零。熔断后的休息时间是 `min(P × 2^k, 15 分钟)`，k 从 0 开始。试探成功后关闭熔断。熔断期间不改 `miss_rounds`，也不刷新 `last_collect_time`。超过 `2 × P` 记 `stale_collection`。
- **Netmiko 为同步阻塞库**：只在 Celery worker 里用，且只用于 CLI 回退、配置备份、`isolate_vlan` 和 §二十一 的逐跳追加。正因为阻塞，所以不做会话抢占。SNMP walk 超时只结束这一次请求；有 SSH 套接字时才先关套接字再解锁。

### 10.2 并发度容量表（V6-P0-1）

```
W ≥ Σ(T_round,i) / P
```

`T_round,i` 的定义在 §2.1。下表是 **CLI 回退包络**，不是 SNMP 主路径的建议配置。数字沿用 V6 已核算的结果：每台每轮一次 MAC SSH，`T = 4s`，`K(P) = 1 + P/1800 + P/3600`，包络内 `T_round = T × K(P)`，占用率不超过 70%。SNMP 主路径的副本数按 §2.5 的工时相加，不把 `T_snmp` 乘上 `K_ssh`。样本不够前，向导初值 8 / 18 / 48 不是这张表的替代，也不是建议 `W`。

| 规模 N | P | K | 理论下限 W | **建议配置** | S | 占用率 |
|---|---|---|---|---|---|---|
| 20 | 60s | 1.050 | 1.40 | **2** | 42s | 70% |
| 50 | 60s | 1.050 | 3.50 | **5** | 42s | 70% |
| 200 | 90s | 1.075 | 9.56 | **14** | 61s | 68% |

超过 200 台不给建议配置。全网 CLI 回退时，把 N、实测会话秒数和实际 `K(P)` 代入包络，确认 `S ≤ P` 之后再做 §15.2。通过之前没有可对外的 W。SNMP 主路径超过 200 台同样不给建议值，按 §2.5 的 `T_p95` 核算。

ARP 改走 CLI 时，先按 §2.2 合并进同一次 SSH，用实测 `T_merge` 重算，不要把全网 K 写成 2.2。只有合并不了的设备才 `K_i += 1`。SNMP 仍然是控制 SSH 会话数的主要手段。

LLDP（30 分钟）与配置备份（1 小时）已经在 `P/1800` 与 `P/3600` 里。周期一改，K 跟着改，上表作废。

---

## 十一、 部署形态

| 容器 | 职责 | 备注 |
|---|---|---|
| nginx | 静态资源 + 反向代理 | |
| api | FastAPI | 多副本 |
| worker-collect | 采集/对账 | 常驻。份数是 `COLLECT_REPLICAS`（§2.5）。任务结束不注销。全网 CLI 回退时，已生效的份数不得低于 §10.2 包络 |
| worker-enforce | 同一镜像两个进程：一个只消费 `enforce`，一个只消费 `ops` | 不新增镜像。trunk 的 SSH 不占住阻断进程。两者都等待 per-host 锁，不抢占正在运行的会话 |
| beat | 定时调度 | **单实例**（否则任务重复） |
| trap-listener | UDP 162 | 需 `NET_BIND_SERVICE` 或 host network |

**主密钥管理**：`APP_MASTER_KEY` 经环境变量/Docker Secret 注入，用于 Fernet 加密 SNMP community、SSH 口令与 HMAC 签名密钥；支持双密钥并存轮换。

---

## 十二、 拓扑采集说明

LLDP 用 PySNMP 读 `LLDP-MIB` 的 `lldpRemTable`（`lldpRemChassisId`、`lldpRemPortId`、`lldpRemSysName`），方法语义对照 `SNMP::Info::LLDP`。不为此再开一次 SSH。拓扑为**尽力而为**，不保证 100% 还原：
- 需对端开启 LLDP 并回应；下行终端不回邻居，拓扑只覆盖设备间链路。第一版只有 SNMP。walk 成功且是 0 行，记成功的空表。walk 失败记失败，不占 SSH，不加 `K_i`，不编造命令。以后要做 CLI，先在 §15.5 锁定 ntc 模板，样本通过前不启用。
- 多级匹配：`sysName` → SNMP 反查 → IP，未匹配的标记**孤儿链路**（虚线 + 低置信度）。
- 节点标注"采集时间"，避免展示过期数据。
- Vis-network 自带布局在大规模下不足，建议外接 `dagre`/`elkjs` 预计算坐标。
- 采集策略：按 `switch_id` 在同一个事务里替换，配合唯一约束防止重复膨胀。提交前其他会话仍看见旧行。
- 这条拓扑也是 §二十一 的路径来源。链路不完整、是孤儿或置信度低时，只把已知跳写进预览，拒绝下发。读到 0 行时的处理见 §21.3。

---

## 十三、 分期路线与工作量

| 阶段 | 周期(2–3人) | 交付内容 |
|---|---|---|
| **P0 验证** | 1–2 周 | §十五 **go/no-go 门槛项**（15.1 / 15.2），其余项可延后 |
| **一期 MVP** | 6–8 周 | 按 §7.4 在达梦建库、只纳管华为、用 IF-MIB 发现端口并标注角色、PySNMP 轮询 MAC、台账、白名单、告警（**仅 alert**）、日志审计、对外只读接口、向导填写 `COLLECT_REPLICAS` 初值（§2.5）。不写 SNMP/SSH 协议栈。其他品牌不在本期 |
| **二期阻断** | 5–7 周 | 策略引擎、配置快照与回滚、`ifAdminStatus` / 隔离 VLAN、解除阻断、Netmiko 回退、Celery 的 `collect` 与 `enforce`、预检、误判保护。按 §2.2 用 SNMP 采 LLDP，只入库，供 §5.5 使用，不出拓扑图 |
| **三期增强** | 4–6 周 | 终端指纹（先用公开 OUI，不捆绑 Fingerbank）、MAC 轨迹、IP-MAC 对账、LLDP 拓扑展示、上联 trunk 追加一个 VLAN（先 dry-run，§二十一）、SPAN 探针 |

> **P0 验证的 go/no-go 门槛（V5-P2-5 修订）**：仅 §15.1（MAC 表解析）与 §15.2（并发实测）是立项门槛。§15.3~15.5 可与一期并行推进，不阻塞立项——原计划要求 1–2 周内跑完全部 PoC，在真实环境下不现实。数据库不再单列阶段：一期就用达梦。§15.6 是建库前提，不通过就不能执行 §7.4。以后换数据库，只改 §7.4 与 §7.5 的建表语句。

---

## 十四、 容量与归档

以 200 交换机 / 5000 端口 / 3000 终端估算：
- 采集并发：SNMP 主路径不把 14 个 worker 当建议值。14 只属于全网 CLI 回退、200 台、`P=90s` 的包络（§10.2，`K=1.075`）。
- MAC 表轮询 90s 一轮：`device_ledger` 每轮约 3000 次 upsert，每小时约 12 万**次写**。表仍约 3000 行，upsert 不新增行。
- **`device_location_history` 仅在变更时写入**：稳态下每小时约数百至数千行，不随轮次线性增长。
- `detection_events`、`audit_logs`、`device_location_history`、`api_idempotency` 按月做达梦范围分区，再定期归档。分区写在 §7.4 的 `CREATE` 里。四张表的主键都包含时间列。`api_idempotency` 的业务唯一索引仍是 `(client_id, idem_key)`，写成 `GLOBAL`，不含 `created_at`。
- `switches_deleted_log` 为审计留存，**永不归档**（体积小）。
- 阻断下发为事件驱动低频操作，非瓶颈。

---

## 十五、 开工前 PoC 清单

### 15.1 MAC 表输出解析 【go/no-go 门槛】

**检测链路的地基，优先级高于 CLI 下发。** 主路径是 MIB，不是文本解析。

- 取华为 VRP，用 PySNMP 走 §4.3 的 `dot1qTpFdbPort`，与同一时刻的 `display mac-address` 对账。MAC 集合和 `ifIndex` 一致，主路径才算通过。
- 基础 community 上的标准表为空，或 walk 失败，才记录退回 CLI，并确认该设备的 `K_i` 按 §2.2 加 1。`community@vlan` 为空不作为回退条件。没有确认过的私有 OID 不要写进基线。
- CLI 回退用锁定版本的 ntc-templates，模板 `huawei_vrp_display_mac-address`。用现场 V200、V600 各一份原始输出做夹具：MAC 与端口都齐，才允许回退。缺端口或解析失败则本轮失败。
- 通用项：空表、超过 5000 条时的 walk 时长、非法 MAC 跳过。CLI 侧还要看分页是否被 Netmiko 驱动处理完。
- 预检第 1 条先确认 `dot1qVlanStaticName` 能列出这台华为上的 VLAN。样本未通过前，这一条不能判 `pass`。
- 预检第 2 条在存在远端 VLAN 时，确认 `dot1qVlanStaticEgressPorts` 对得上该华为 trunk 的放行集合，并且端口号能经 `hwL2IfPortIfIndex`（没有该叶则 `dot1dBasePortIfIndex`）映射到 ifIndex。样本未通过前，这一条不能判 `pass`。本机以外都没有该 VLAN 时不依赖这一叶。
- 其他品牌不在本项。不拿它们做通过门槛。

### 15.2 检测延迟与并发度实测 【go/no-go 门槛】

**必须用负载仿真，不能只测单台，也不能只靠几台真机**（V5-P1-3）：

1. 真机实测 `T_snmp`（单台标准 MIB walk）。CLI 回退设备另测 `T`，不得用 4 秒回填 SNMP；
2. **模拟 N 台设备**并注入延迟。SNMP 主路径按 §2.5 的 `Load` 核算 `S = Load × P / W`，再看 `S ≤ P`。walk 每轮算一次工时，不乘 `K_ssh`。向导的 15 秒不能回填成 `T_snmp`。只有模拟「全网 CLI 回退」时才比对 §10.2 的 2 / 5 / 14；
3. 测量 per-host 锁等待的尾延迟，回填 `COLLECT_TIMEOUT_SEC`。不验证「取消正在运行的 SSH」——该手段不在方案内。

> V4/V5 的 SLA 错误都源于"用单台测时延推算全网"。本项的核心是**验证规模化后的调度行为**，不是验证单台时延。

### 15.3 CLI 下发验证

在华为 VRP 上验证两条通道：`ifAdminStatus` 的 down/up，以及 Netmiko 的 `shutdown`、恢复管理状态、`port access vlan`。确认会话里没有 `save`，也没有 `save_config()`。其他品牌不在本项。

### 15.4 阻断回滚验证

对 access 口下发 `isolate_vlan` 后，按 `snapshot_id` 恢复 `access_vlan`。另取一个 trunk 口，确认动作被拒绝且模式未被改成 access。验证不保存配置时，设备重启后端口回到启动配置。

### 15.5 拓扑还原度

开启 LLDP 统计链路还原率，覆盖 sysName 不匹配场景。第一版只验证 SNMP 的 `lldpRemTable`。walk 成功且 0 行记成功空表。walk 失败记失败，不因此做 CLI，也不增加 `K_i`。以后的 CLI 要先在这里锁定 ntc 模板。

### 15.6 达梦建库 【一期前提，非立项门槛】

空库只用达梦方言执行 §7.4，跑通 CRUD、外键级联和分页。§7.5 只在旧库仍有 `ON DELETE CASCADE` 时执行，并确认先从 `user_constraints` 查出约束名再删除。`TIMESTAMP` 读写的是 UTC。本开发实例 `LENGTH_IN_CHAR` 改不成 1，中文往返按 §17.2 的加宽列验证：100 个汉字写入 `VARCHAR(300)` 必须成功，101 个必须失败而不是被截短。确认 UNIQUE 列上多个 NULL 可以共存（`block_policies.scope_key` 依赖这一点）。确认四张分区表的主键都包含时间列，并且 `INTERVAL` 按月自动建分区。确认 `IDENTITY` 在分区表上全表唯一。若达梦按分区各发一套 `IDENTITY`，或根本不允许 `IDENTITY` 出现在复合主键里，改为序列生成 `id`，主键仍是 `(id, 时间列)`。确认 `api_idempotency` 的 `GLOBAL` 唯一索引 `(client_id, idem_key)` 能拒绝同一票据在另一个月再插一行。达梦若拒绝这个不含分区列的唯一索引，则这张表不分区，改为按 `expires_at` 删除；不要把 `created_at` 加进该唯一索引。方言执行不了这些语句时，先改方言或只改 DDL，不把 §7.3 改成达梦专用类型。2026-10-11 在 `dm8-NetPulse` 上已通过：25 张表建齐；`switches.name` 写入 100 个「测」后 `LENGTH` 为 100、`LENGTHB` 为 300，101 个报 `-6169` 而不是截短；两条 `scope_key` 为 NULL 的策略可以共存；`audit_logs` 跨月两行的 `id` 是 1 和 2，并自动出现新分区；同一 `(client_id, idem_key)` 跨月第二行报 `-6602`。这台库因此不改用序列，也不取消 `api_idempotency` 的分区。删除交换机后，`ON DELETE CASCADE` 的端口行一并消失。`ORDER BY id LIMIT 1 OFFSET 1` 返回了第二行。

### 15.7 ARP 的 VLAN context 与 IP 归属 【非门槛】

在华为设备上读取 ARP，并造两台 L3 同时拥有同一 MAC 的样本，确认按 §4.4 选中接入 VLAN 的网关，而不是后写覆盖。第一版不实现其他品牌的 VLAN context。

测试床是华为 VRP 真机。其他品牌不作为本项门槛。

### 15.8 上联 trunk 追加一个 VLAN 【非门槛，三期】

在华为 VRP 上按固件分开取样本（至少 V200 与 V600 各一份）。对同一 trunk 先读出现行放行集合，再确认厂商命令是「追加一个 VLAN」还是「用本次提交的列表替换整表」。替换语义下，写入集合必须等于当前集合并上这一个 VLAN。样本未通过的固件不得 apply。同时记录该固件的保存命令和确认提示；记录完成前不得发送 `save`。

路径上出现非华为交换机时 apply 拒绝。不为这些品牌编写命令。海康摄像头不进入本项。

本项不阻塞立项，但阻塞 §二十一 的 apply。dry-run 可以先按 LLDP 出路径。

---

## 十六、 安全与合规

- **凭证**：SSH 口令、SNMP 读 community、SNMP 写 community、SNMPv3 的 auth/priv、HMAC 签名密钥一律加密存储；严禁明文落库。读 community 不得用于 SET。
- **日志脱敏**：口令与密钥字段强制脱敏。
- **个人信息合规**：终端台账含员工姓名、IP、MAC、轨迹，属个人信息，需最小化采集、访问控制与保留期限说明（《个人信息保护法》）。等保 2.0 访问控制项可作卖点。
- **越权防护**：高危权限需 RBAC 授权 + 二次确认 + 全量审计。
- **审计不可删**：设备删除走软删除并留痕（§7.5）。
- **代码许可**：运行时只依赖 PySNMP、Netmiko、Celery。PacketFence 与 FreeNAC 的源码不进入仓库。从 netdisco-mibs 取用的文件保留上游版权头。`SNMP::Info` 只提供叶名和方法语义，不把 Perl 模块嵌进进程。

---

## 十七、 达梦 DM8 类型约定（V5-P1-6 修订）

开发库是达梦。ORM 与 DDL 的对应关系如下。模型保持标准 SQLAlchemy 类型；只有建表语句使用达梦类型。

### 17.1 ORM 与建表语句

| ORM（§7.3） | 达梦 DDL（§7.4） | 说明 |
|---|---|---|
| `Integer` 主键，`autoincrement` | `BIGINT IDENTITY(1,1)` | 自增列。分区表的 ORM 仍以 `id` 为逻辑主键；DDL 主键是 `(id, 时间列)` |
| `Integer` 外键 | `BIGINT` | 与主键同宽。空库不再写 `INTEGER` 外键 |
| `Boolean` | `TINYINT` | 0 与 1。达梦建表不用布尔字面量 |
| `Text` | `CLOB` | 大字段 |
| `DateTime(timezone=True)` | `TIMESTAMP` | 达梦无带时区类型。应用层写 UTC，不建触发器 |
| `String(n)` | `VARCHAR(n)` | 长度语义见 §17.2 |
| `ForeignKey(..., ondelete=...)` | `ON DELETE RESTRICT` / `CASCADE` / `SET NULL` | 级联行为由 §15.6 实测 |

### 17.2 中文字段长度（V6-P1-6）

DM8 的 `VARCHAR(n)` 按字节还是按字符，由实例参数 `LENGTH_IN_CHAR` 决定：`0` 为字节（UTF-8 下一个汉字占 3 字节，GB18030 下是 2 字节），`1` 为字符。超长是报错还是截断也取决于实例，不能写成「必然静默截断」。

**现行方案：**

开发实例 `dm8-NetPulse` 上，`LENGTH_IN_CHAR` 是只读参数，值为 0，`SP_SET_PARA_VALUE` 返回 `-836`，写入 `dm.ini` 后 `FILE_VALUE` 仍是 0。`GLOBAL_CHARSET = 1`（UTF-8）。因此不能按字符计长。能出现汉字的 `VARCHAR` 按原字符容量乘 3，写在 §7.3、§7.4 和 `sql/dm8/001_schema.sql`。MAC、IP、哈希、枚举、票据号仍是原宽度。`device_name` 的字符容量仍是 100，列宽是 300。

1. 若实例能把 `LENGTH_IN_CHAR` 设为 1，`VARCHAR(n)` 按字符计长，列宽改回字符容量，不乘 3。当前这台实例做不到。
2. 应用层按字符数校验。超长直接拒绝，不依赖数据库截断。
3. 模型里的 `Text`（`detail`、`cmd_sent`、`content`、`response_body`、`message`）在 §7.4 写成 `CLOB`。
4. §15.6 用中文姓名、部门名做往返：写进去的字符数必须原样读出；再写一条超过列长的值，确认请求失败而不是被截短。
5. 实例若不能打开 `LENGTH_IN_CHAR`，同时改 §7.3 与 §7.4 的列宽并记入变更日志。只在 DAO 里乘 3、模型仍写 `String(100)`，不算修复。当前开发实例已经按这一条加宽。没有单独的换库阶段。以后换数据库，只替换建表语句。

---

## 十八、 已知限制与遗留问题

- 所有修订**仅在文档层面完成，尚未经真机验证**，验证前提见 §十五。
- §10.2 的 `T = 4s` 只属于 CLI 回退包络，仍是估算。SNMP 主路径的建议副本数要等 §2.5 的样本。向导里的 `T_onboard = 15s` 只用于预填初值（默认档为 8 / 18 / 48），不是 `T_snmp`。某一台改走 CLI 后，`T_round` 改为该次实测秒数，`K_i` 只加 VTY，重算前 SLA 无效。
- 阻断没有固定的 5–15 秒承诺。设备正在采集时要等锁，最坏是一次 `COLLECT_TIMEOUT_SEC`（默认 30 秒，待 §15.2 回填）。
- 端口 `role` 需人工标注。首次纳管全部为 `unknown`，即**全部不可阻断**。这是有意的安全默认，意味着"上线即具备自动阻断"不成立，二期已含人工梳理成本。
- `bind_type=port` 绑定外行为为"放行 + 告警"；若客户要求强制绑定，需另立策略项且默认关闭（§5.3）。
- DHCP 指纹仍需三期引入 SPAN 探针，届时架构不再是纯交换机侧（§十三）。
- **L2 接入交换机的 IP 归属依赖 L3 设备反查**（§4.4），若汇聚层未纳管，该部分终端将无 IP 记录。纳管范围应至少覆盖所有有 SVI 的三层设备。
- **上联 trunk 追加 VLAN 尚未经真机验证。** 只覆盖华为，命令语义以 §15.8 为准。未锁定前不能 apply。路径上有非华为交换机则拒绝。本功能不开启 GVRP / MVRP。

---

## 十九、 V6 相对 V5 的关键取舍

下列取舍在 V7 中仍然有效。第 1 条的默认分项已由 §2.2 改成 SNMP 主路径；全网 CLI 回退时仍用这里的公式。

1. **会话数 K 按分项相加**：CLI 回退包络是 `K(P) = 1 + P/1800 + P/3600`。CLI 命令合并进同一次 SSH，用实测 `T` 重算，不把 K 翻倍。
2. **通道三按设备类型分层**：L2 没有 ARP。多台 L3 命中时先选接入 VLAN 的网关。`ip_source` 写在 `device_ledger`。
3. **离线只在本轮成功结果上结算**，并且只处理 `current_switch_id` 落在本轮成功交换机上的行。阈值是 `ceil(MAC 老化 / P) + 1`，不是固定 3 轮。采集失败由 `last_collect_time` 超过 `2 × P` 单独告警。
4. **预检仍是两条**：本机 VLAN 表里要有该 VLAN。需要跨交换机时，最短上联要已放行；本机以外都没有该 VLAN 时，第 2 条为 `pass`。1 小时过期。trunk 与 voice VLAN 口不做 `isolate_vlan`。远端终点是 VLAN 表，不是 `switch_svis`。细则在 §5.5。
5. **幂等键是 `(client_id, idem_key)`**。`client_id` 来自 Token。插入成功者执行；进行中的冲突返回 `409`。
6. **这台开发库改不了 `LENGTH_IN_CHAR`**。能出现汉字的 `VARCHAR` 按 UTF-8 乘 3，见 §17.2。以后若实例能按字符计长，再把列宽改回字符容量。
7. **审计留存 DDL**：外键先删后建；`is_active` 只添加一次；不提供交换机的物理删除。
8. **阻断晚于本轮结算**：先合并 MAC、判漂移和级联，再投递 `enforce`。Trap 不推迟周期轮询，也不给缺席 MAC 加轮次。

---

## 二十、 V7 相对 V6 的关键取舍

1. **MAC、ARP、LLDP 的默认采集改为 PySNMP**，叶名对照 `SNMP::Info`。MAC 与 ARP 的 CLI 只在标准表为空或 walk 失败时使用。LLDP 第一版不走 CLI。
2. **SSH 的默认 K 改为 `P/3600`**（只剩配置备份）。撤销「每台每轮为 MAC 记一次 SSH、为 LLDP 记 `P/1800`」。工人净空是 `S = Σ(T_round,i) / W`，`T_round` 是该设备这一轮的墙钟秒数。撤销把 `W ≥ Σ(T_i×K_i)/P` 用于 SNMP 主路径。§2.3 的 2 / 5 / 14 只属于 CLI 回退包络，包络内 `T_round = T × K(P)`。
3. **`shutdown` 优先写 `ifAdminStatus`**。`isolate_vlan` 仍走 Netmiko，命令对照 PacketFence `_setVlan` 的效果后自行重写。
4. **不引入第二套协议栈或代理**。不把 PacketFence、FreeNAC 的源码放进仓库。FreeNAC 不作为参考实现。
5. **一轮收口用 beat 的 barrier 任务**，不用会在子任务失败时跳过回调的 Celery `chord`。它等到本轮华为设备进入成功、失败、丢弃、超时或熔断。上一轮未结束时不投下一轮。
6. **华为 VRP 的 CLI 回退解析器定为 ntc-templates**，模板 `huawei_vrp_display_mac-address`。SNMP 仍是主路径。第一版没有第二种交换机。海康不使用该库。
7. **轻量运维的第一项是上联 trunk 追加一个 VLAN**（§二十一）。与阻断分开，先 dry-run。只改通向「已有该 VLAN 的 SVI」的最短上联。回到已经离开的交换机的边不延伸；没有简单路径，或跳数大于 8，才整单拒绝。隔离预检不复用这条 SVI 终点，见 §5.5。apply 用 `op_state` 从 `planned` 到 `applying` 的条件更新互斥。不把它写成 GVRP/MVRP，也不调用 `save_config()`。
8. **开发库改为达梦 DM8。** 撤销「先用 PostgreSQL、四期再适配达梦」。ORM 仍用标准类型。建表语句直接按 §十七 写成达梦语法。以后换库只改 SQL。
9. **采集副本数可人工配置。** 向导按台数和 `T_onboard = 15s` 预填初值；§2.3 默认周期下 20 / 50 / 200 台为 8 / 18 / 48。运行满样本后按各台 P95 工时给建议值，确认后才写入 `COLLECT_REPLICAS`。样本未到之前，轮次超过 `P` 或采集队列积压就提示。应用不自己启停容器。周期采集的工时不再乘 `K_ssh` 或 `K_cli`。
10. **第一版只适配华为 VRP。** 思科、H3C、锐捷、中兴只保留 TODO，不写命令，也不纳管。原因：先把一条厂商路径做成可核对的样本，避免多套未验证命令同时进入实现。

---

## 二十一、 轻量运维：上联 trunk 追加一个 VLAN

操作者在接入交换机的一条 trunk 上要放行一个新 VLAN 时，沿 LLDP 上联，把**同一个 VLAN** 追加到路径上每一跳对应的 trunk。这是按需的 SSH，不是周期采集，不进入 `K_ssh`，也不改变 §2.2 和 §2.3。

它不判断终端该不该进网，不写 `block_records`，也不由 `enforce` 任务触发。预检发现上联没放行时仍然只降级为 `alert`（§5.5），不能调用本节。

### 21.1 不做的事

- 不开启 GVRP、MVRP 或 VTP。这些协议会在基础链路上扩散 VLAN；隔离 VLAN 一旦登记过宽，二层范围会变大。产品不下发打开它们的命令。
- 不创建 VLAN，不删除 VLAN，不改 native VLAN、access VLAN、`link_type` 或 `role`。一次只追加一个 VLAN。
- 不把放行列表替换成「只剩这一个 VLAN」。华为部分 VRP 上，`port trunk allow-pass vlan <id>` 会覆盖整表。本节不把这串文字当成追加命令。§15.8 确认是追加语义时，才允许只提交这一个 VLAN；确认是替换语义时，提交的集合必须等于「本次读到的集合 ∪ {新 VLAN}」。确认不了的固件不得 apply。
- 第一版每一跳都必须是已纳管的华为。路径上出现其他品牌或未纳管设备，dry-run 标出该跳，apply 整单拒绝。不为这些品牌编写命令。
- 海康摄像头不是交换机，不登录，不解析。
- 不调用 Netmiko `save_config()`。准入路径仍然禁止 `write memory` / `save`。

### 21.2 谁来调用

人机界面和外部接口走同一套服务。外部路径：

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/v1/external/ops/trunk-vlan:dry-run` | 只读走查，写出计划 |
| POST | `/api/v1/external/ops/trunk-vlan:apply` | 按同一票据执行计划 |

两支都要求 scope `ops:trunk-vlan`。`operator` 与 `client_id` 取自 Token，不取自请求体。幂等键是 body 里的 `ticket_id`。指纹是起点 `switch_id`、起点 `port_ifindex`、`vlan_id`。换 VLAN 或换起点视为另一张票据，返回 `409`。

`vlan_id` 只接受 1–4094。起点必须是已纳管、`is_active = true` 的交换机上的端口，并用 `port_ifindex` 定位。

票据状态写在 `api_idempotency.op_state`：`planned` → `applying` → `applied` 或 `failed`。也可以停在 `refused`（路径不完整或命令未锁定）。同一 `(client_id, ticket_id)` 只有一行。不靠第二条 `INSERT` 区分 dry-run 和 apply。规则：

1. 第一次必须是 dry-run。没有这一行时直接 apply 返回 `409`，不为 apply 再插一行。
2. dry-run 插入一行。`response_body` 仍为空时再次调用返回 `409`。
3. 走查结束把 `op_state` 写成 `planned`，并把计划与 `dry_run_digest` 写入 `response_body`。`op_state = planned` 且还没有任何跳被写入时，同一指纹可以再跑 dry-run，覆盖计划和摘要。
4. apply 的 body 必须带 `confirm: true` 和上一次 dry-run 的 `dry_run_digest`。缺 `confirm` 返回 `400`。指纹或摘要与该行不一致时返回 `409`，`op_state` 保持 `planned`，不写设备。
5. apply 的互斥是一条条件更新：`op_state` 从 `planned` 改为 `applying`，并且指纹与 `dry_run_digest` 都匹配。影响行数是 1 的一方才写设备，并持有 §8.2 第 7 条的 Redis 锁。锁还在时，另一支 apply 返回 `409`，响应带 `op_state`，不得再写。
6. 抢到 `applying` 的一方按 §21.3 重走一遍。现场摘要与票据不一致、且尚未写入任何跳：把 `op_state` 改回 `planned`，返回 `409`。锁过期且还没有任何跳写入，同样改回 `planned`。已经有跳写入时改为 `failed`，返回已记录的部分结果，不自动撤回。「已经写入」指 `response_body` 里已经有该跳的提交结果，见 §21.4。`applied`、`failed`、`refused` 的重放只返回记录下来的结果。

计划和结果放在已有的 `api_idempotency.response_body` 与 `audit_logs.detail`（`action` 取 `trunk_vlan_dry_run` 或 `trunk_vlan_apply`）。不新增第 26 张表。`op_state` 必须是列，不能只放在 JSON 里，否则条件更新无法作为互斥。

### 21.3 路径怎么走

任务名 `trunk_vlan_append`，进 `ops` 队列，由只消费 `ops` 的那个进程执行。不新增容器。

终点是 `switch_svis` 里已经有目标 `vlan_id` 的交换机。路径只保留落在「从起点交换机到这样一台交换机的最短路径」上的 LLDP 上联。两条上联都在某条最短路径上时，两条都保留。不在这些路径上的旁路上联不改。已经拥有该 VLAN 的交换机是终点，不再向更远处扩散。

LLDP 的周期是 §2.2 的 30 分钟。新鲜度只看这条路径要用的边。起点交换机自己的 `switch_svis` 已有该 VLAN 时，计划只有点名的那一跳，不因为其他邻居过期而拒绝。这一跳的放行集合按 §21.4 当场读取。

0 行是空结果。同一事务提交前，其他会话仍看见上一份完整结果。SVI 为 0 只说明这台没有三层网关，接入交换机可以留在路径上。

本轮 LLDP 任务尚未进入成功、失败、丢弃、超时、熔断：60 分钟内有上一轮成功结果就用上一轮，否则返回 `409`，不把票据写成 `refused`。本轮已经成功：用本轮，包括 0 行邻居。本轮是失败、丢弃、超时或熔断：60 分钟内有上一轮就用上一轮，否则 `refused`。

1. 起点端口必须 `role = uplink`、`link_type = trunk`、`oper_status = up`。否则整单 `refused`。`user` / `unknown` / `phone` / `ap` / `trusted` 以及 access、hybrid 都不改。起点交换机自己的 `switch_svis` 已有该 VLAN 时，不再向更远处扩散。点名的端口尚未放行，计划里只保留这一跳；已经放行则这一跳为 `noop`。起点还没有该 VLAN 时，点名的端口还必须落在一条最短路径上，否则整单拒绝。
2. 用 §十二 的 LLDP 建图。对端不在资产里、对端端口对不上 `port_ifindex`、链路是孤儿或低置信度、或者 `collected_at` 早于 60 分钟，这条边不能用。采用哪一轮邻居，按本节上面的新鲜度规则。本轮尚未终态且没有 60 分钟内的上一轮时返回 `409`，不写 `refused`。因此找不到任何到达终点的简单路径时，apply 才 `refused`。起点自己已有该 VLAN 时，不要求再找到更远的终点。
3. 起点还没有该 VLAN 时，在可用边上做最短路径。会把已经离开的交换机再连回去的边不拿来延伸。没有任何简单路径到达终点时，整单拒绝。
4. 这条最短路径的跳数大于 `TRUNK_VLAN_MAX_HOPS = 8` 时，整单拒绝。跳数从起点端口算起。起点自己已有该 VLAN 时，计划只有点名的那一跳，不按 8 跳去找更远的终点。
5. 同一端口落在多条最短路径上时只处理一次。

路径不完整、命令未锁定，或出现不允许改的端口时，dry-run 仍返回已经认出的跳和原因，apply 整单拒绝。不把「已知的前半段」先推上去。不开启 GVRP 或 MVRP。

`dry_run_digest` 是规范化 JSON 的 SHA-256，十六进制小写。每一跳包含 `switch_id`、`port_ifindex`、排序后的现行 VLAN 集合、动作（`append` 或 `noop`）、对端 `switch_id` 与 `port_ifindex`（结束则为空），以及不完整的原因。VLAN 集合来自这一次会话读到的运行配置，不来自 `switch_ports.allowed_vlans`。

### 21.4 怎么改设备

执行顺序是从接入侧到远端，一跳一跳来。每一跳单独占用该交换机的 per-host 锁。续租按 §2.4，放在独立定时任务上，间隔 10 秒，`LOCK_TTL` 仍是 `COLLECT_TIMEOUT_SEC + 15`。续租失败则停止写设备。超时先关 SSH 再解锁。不把多台的锁一起握住。每一跳读回结束后，马上把该跳结果写入 `response_body`，再处理下一跳。正文里还没有该跳的提交结果时，恢复先读设备：集合里已经有目标 VLAN，则这一跳记 `noop`，不再写，也不保存；集合对不上计划里的旧集合，也对不上「计划里的旧集合并上这个 VLAN」，则记 `failed`，不自动撤回。

这一跳的会话里：

1. 先读现行放行集合。已经包含目标 VLAN 则记 `noop`，不写、不保存。
2. 按 §15.8 锁定的语义提交「只增加这一个 VLAN」的变更。禁止发出效果等于「放行集合 = {新 VLAN}」的命令。
3. 再读一次。成功的判据是新集合等于旧集合并上这个 VLAN，不能多，也不能少。
4. 读回不一致：这一跳记失败，不保存，后面的跳不再碰。
5. 读回一致并且集合确实变了：才允许保存这一跳的启动配置，使重启后还在。保存命令和确认提示只用 §15.8 记下来的交互，不用 `save_config()`。华为样本未通过前不发送 `save`。
6. 保存失败：停止后续跳。审计写明这一跳的运行配置已改、启动配置未保存。不自动撤回已经成功的跳。撤回同样是在改 trunk。

成功写入的交换机，把该交换机全部端口的 `precheck_status` 置为 `unknown` 并清空 `precheck_time`。上联放行刚被改过，旧的 `pass` 不能继续用于 `isolate_vlan`（§5.5）。不在这里回写 `native_vlan` 或 `allowed_vlans`。下一轮采集才更新这两列。

锁被运维占用时，该交换机的周期采集会等到锁释放。若因此错过本轮，按 §4.5 视作这台采集失败：`miss_rounds` 不增不减。

```mermaid
sequenceDiagram
    participant OP as 操作者
    participant API
    participant Q as ops队列
    participant SW as 交换机
    OP->>API: dry-run，ticket_id 与起点、VLAN
    API->>Q: 只读走查
    Q->>SW: 持 per-host 锁，读放行集合
    Q-->>API: 路径与 dry_run_digest
    API-->>OP: planned
    OP->>API: apply，同一 ticket_id 与 digest
    API->>Q: 从接入侧逐跳追加
    Q->>SW: 写入并读回，一致后才保存这一跳
    Q-->>API: applied 或停在失败跳
```

### 21.5 与准入的边界

`shutdown` 和 `isolate_vlan` 仍不保存配置。本节的保存不能被阻断任务复用。`ops` 任务不得调用阻断，阻断任务不得调用本节。

交付放在三期，因为路径依赖 LLDP。二期阻断不包含这项功能。apply 还要等 §15.8 通过。
