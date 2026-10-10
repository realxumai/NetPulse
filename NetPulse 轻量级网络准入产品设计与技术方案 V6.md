# NetPulse 轻量级网络准入产品设计与技术方案 V6

> 本文档由 V5 审计修订而来。V6 的核心目标：修正 V5 中**审计留存 DDL 无法执行**、**表数量与 DDL 覆盖声明不符**、**并发度容量未计入通道三开销**、**轮次计数仍会误判设备离线**四个阻断级问题，并补齐 L2 设备无 ARP 表、幂等键跨 Token 失效、达梦中文字段长度等技术准确性缺陷。初稿审计中未闭合的条目见 §1.4，正文以 §1.4 之后的条款为准。

编号说明：`P0-1~P0-4`/`P1-1~P1-7`（V3 审计）、`V4-P0-x`/`V4-P1-x`/`V4-P2-x`（V4 审计）含义不变且均已闭合。V5 审计使用 `V5-P0-x`/`V5-P1-x`/`V5-P2-x`。V6 使用 `V6-P0-x`/`V6-P1-x`/`V6-P2-x`。已分配到 `V6-P0-4`、`V6-P1-12`、`V6-P2-6`，不要复用，也不要另起一套。

---

## 一、 V5 → V6 修订摘要

### 1.1 阻断级问题（V5-P0）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P0-1 | §7.5 对已存在的列 `ADD COLUMN`，DDL 直接执行失败 | 外键先 `DROP CONSTRAINT` 再重建。`is_active` 只在 §7.4 添加一次，§7.5 不得再 `ADD COLUMN`（V6-P0-3） |
| V5-P0-2 | §7.2 标题 20 张实际 21 张且漏 `role_permissions`（实为 22 张）；§1.2 称"补齐全部 DDL"但仅给了 10 张 | 现为 **24** 张（含 `switches_deleted_log`、`api_clients`）。未给出 DDL 的表以 **V5 模型**为基线，不退回 V4 |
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

---

## 二、 产品定位与 SLA 口径

NetPulse 是面向中小企业及分支机构的**轻量级、无 Agent、交换机侧驱动的网络准入控制**系统。

### 2.1 延迟构成（V6-P0-1 / V6-P2-2）

工人按周期循环。某一台的再次访问间隔是 `max(P, S)`，不是 `P+S`。

```
S = Σ(T_i × K_i) / W
发现延迟（最坏）= max(P, S)
```

- `P`：轮询周期。`S`：一轮全网净空。`T_i`：设备 i 的单次会话耗时。`K_i`：该设备每轮会话数（含摊销）。`W`：采集 worker 数。
- 判定耗时相对 `P` 可忽略，不单独进承诺。
- **SLA 成立的前提是 `S ≤ P`。** 此时最坏发现延迟就是 `P`。`S > P` 表示一轮收不完，该档承诺无效，必须加大 `W` 或加长 `P` 后重算。
- 设备之间 `T_i`、`K_i` 可以不同。全网同构时才退化为 `S = N × T × K / W`。禁止再使用不含 `K` 的 `W ≥ N×T/P`。

> V5 只算了 MAC 表一次会话。通道三若再占一次 SSH，并发会被低估。K 必须留下。留下 K 不等于可以写一个对不上分项的常数。

### 2.2 采集会话数 K（V6-P0-1）

基线是：通道二 MAC 走一次 SSH，通道三 ARP 走 SNMP。在此基础上 K 只能由下表相加，禁止再引入未列出的余量。

| 采集项 | 周期 | 计入 `K_i` |
|---|---|---|
| MAC 表，SSH（通道二基线） | 等于 `P` | `+1` |
| ARP，SNMP（通道三基线） | 与 MAC 同轮 | `+0` |
| LLDP | 30 分钟 | `+ P/1800` |
| 配置备份 | 1 小时 | `+ P/3600` |

因此基线（ARP 走 SNMP）：

```
K(P) = 1 + P/1800 + P/3600
```

| `P` | `K(P)` |
|---|---|
| 60s | 1.050 |
| 90s | 1.075 |
| 120s | 1.100 |

LLDP 与配置备份必须错开轮询高峰，但摊销项仍然留在公式里，避免周期被改短后有人忘了重算。

**ARP 退回 CLI 时：**

1. 默认与 MAC 表合并在同一次 SSH 里连续下发。`K_i` **不加 1**。该设备的 `T_i` 改为合并会话的实测值 `T_merge`，禁止用把 K 翻倍来代替变长的 `T`。
2. 只有合并做不到（必须第二条连接）时，该设备 `K_i += 1`。只改这一台，然后用 `Σ(T_i×K_i)` 重算 `W`。禁止把全网写成 `K=2.2`。

**完全没有 CLI 时：** 通道二改为 SNMP `dot1dTpFdbTable` / `dot1qTpFdbTable`（按 VLAN context 取）。这时 K 里没有 MAC 那一次 SSH，`T` 也不得继续用 4 秒。该模式不进入 §2.3 的建议表，必须先实测再承诺。

容量表使用的 `T = 4s` 只描述「MAC 一次 SSH、ARP 走 SNMP」。它是估算，§15.2 回填之前不是实测值。

### 2.3 分档 SLA（对外承诺以此为准）

建议 `W` 取 `ceil(N × T × K(P) / P / 0.7)`，目标占用率不超过 70%。`T = 4s`，`K` 用 §2.2 基线。

| 纳管规模 | 端口数 | `P` | `K` | 理论 `W` | **建议 `W`** | `S` | **发现延迟（最坏）** |
|---|---|---|---|---|---|---|---|
| ≤ 20 台 | ≤ 500 | 60s | 1.050 | 1.40 | **2** | 42s | **≤ 2 分钟**（上界 = `P`） |
| ≤ 50 台 | ≤ 1500 | 60s | 1.050 | 3.50 | **5** | 42s | **≤ 2 分钟**（上界 = `P`） |
| ≤ 200 台 | ≤ 5000 | 90s | 1.075 | 9.56 | **14** | 61s | **≤ 2 分钟**（上界 = `P` = 90s） |
| > 200 台 | — | — | — | — | 不给建议值 | — | 先按公式核算，再做 §15.2，通过前没有承诺 |

20 台与 50 台的 `P` 相同且 `S < P`，发现延迟上界相同。超过 200 台不在本表给出 `W`，避免两套数字里有一套被当成已经承诺的配置。

阻断下发不放进这张表。口径只在 §2.4，不写固定的 5–15 秒。

**并发度是 SLA 的前提，不是运维可选项。** worker 数不得低于本表建议值。`T` 或 `K` 实测变大后必须重算，重算前原承诺失效。

### 2.4 阻断下发与锁等待（V6-P1-1）

- 阻断任务走独立的 `enforce` 队列，不跟采集任务排同一条队列。
- 采集队列有容量上限。超限时丢弃低优先级设备的本轮采集，并计数告警。丢弃的设备不更新 `miss_rounds`（§4.5）。「低优先级」定义为：`last_collect_time` 更新的设备先被丢弃，从未采集成功的设备最后丢弃。
- **不抢占正在运行的采集会话。** Celery 取消不了已经阻塞在 Netmiko 里的 SSH；强行断开会把 VTY 留在配置视图。抢占不进入本方案。
- 同一交换机同时只有一个会话，靠 Redis per-host 锁。锁的值是持有者标识，释放时核对标识，避免误删别人的锁。
- 锁租约 `LOCK_TTL = COLLECT_TIMEOUT_SEC + 15`。`COLLECT_TIMEOUT_SEC` 默认 **30**（单次采集超时，§15.2 按长尾回填，不许用平均 `T=4s` 代替）。持有者每 10 秒续租，直到会话结束。只有进程不再续租（崩溃）时，锁才在一个 `LOCK_TTL` 后过期。超时必须先关掉 SSH 套接字，再释放锁。不允许会话还活着、锁已经过期（V6-P1-9）。
- 阻断到达时若锁被占用，则等待到持有者释放，再加上下发本身的时间。不等待「租约刚好到期」来抢同一台还在采集的设备。

对外口径：**空闲设备上，下发时间就是 CLI 往返；设备正在采集时，还要加上剩余的采集时间，最坏是一次 `COLLECT_TIMEOUT_SEC`。** 不承诺「一律 5–15 秒」。

---

## 三、 核心架构与技术栈

* **后端**：Python 3.10+ / FastAPI
* **协议交互**：PySNMP（锁定版本）、Netmiko（多厂商 SSH）
* **异步与调度**：Celery + Redis，**双队列**（`collect` 采集 / `enforce` 阻断）
* **数据库**：SQLAlchemy + PostgreSQL（达梦 DM8 为独立适配里程碑）
* **前端**：Vue 3 + Element Plus + Vis-network（大规模拓扑外接 dagre/elkjs）
* **部署**：Docker Compose（api / worker-collect / worker-enforce / beat / trap-listener / nginx）

### 3.1 SSH 调度器
所有 `worker-collect` 消费**同一个** `collect` 队列，不按 `switch_ip` 哈希到固定队列。哈希分片会把热设备压在一个 worker 上，§2.1 的 `S = Σ(T_i×K_i)/W` 就不再是上界（V6-P1-9）。阻断走 `enforce` 队列。同一台设备的串行只靠 §2.4 的 per-host 锁。全局速率限制、超时熔断与指数退避仍然保留。

**会话内合并**只用于「该设备 ARP 必须走 CLI」的回退（§2.2）：MAC 与 ARP 在同一次 SSH 里连续下发，发完退出到用户视图。基线路径的 ARP 走 SNMP，不进这次 SSH。

**并发度是架构参数**：`worker-collect` 副本数按 §2.3 配置，不得低于该值。调度只拉取 `switches.is_active = true` 的设备。

### 3.2 Trap Listener
UDP 162。容器需 `NET_BIND_SERVICE` 或 host network。部分交换机 Trap 目的端口不可改，需在设计期确认（已列入 §十五 PoC）。

### 3.3 Trap 洪峰抑制
linkUp/linkDown 在 STP 收敛、核心上联口震荡时会成片产生，若每个 Trap 都触发一次全表采集将形成任务风暴。抑制策略：

1. **按端口去抖**：同一 `(switch_id, port_ifindex)` 在 10s 窗口内的多个 Trap 合并为一次采集；
2. **Trap 不再叠一次采集**：同一设备距最近一次 MAC 表采集不足 60 秒时，Trap 触发直接丢掉，**不推迟**已经排好的周期轮询。周期点到了就按 `P` 采集（V6-P1-11）；
3. **上行口丢弃**：`role` 为 `uplink` 的端口产生的 Trap 不触发采集；
4. **队列有界**：采集队列设容量上限，超限丢弃低优先级设备本轮采集并计数告警。

---

## 四、 检测模型：三通道冗余

### 4.1 为什么不能只靠 SNMP Trap
1. 标准 MIB-II **无"新 MAC 出现"事件**；要拿到需先开 port-security，而其违约动作是 err-disable（等于交换机自己 `shutdown`），与本产品策略引擎竞争。
2. Trap 走 UDP，**不可靠、会丢包**；Listener 重启窗口内事件永久丢失。

### 4.2 通道一：linkUp/linkDown Trap（近实时弱信号）
- 依赖 `snmp-server enable traps linkupdown`。
- 端口 up ⇒ "可能有设备接入"，触发一次该设备的 MAC 表采集，**而非直接判定违规**。
- 受 §3.3 洪峰抑制约束。

### 4.3 通道二：MAC 地址表轮询对账（确定性主通道）
- 周期按 §2.3 分档配置。
- 命令：`show mac address-table`（思科 IOS/IOS-XE/NX-OS）、`display mac-address`（华为 VRP / H3C Comware）、锐捷 RGOS 待 PoC 确认。
- **解析是检测链路的地基**，多厂商输出格式差异见 §十五 PoC 第 1 项。
- 产出新增 / 迁移 / 消失三类变更。**仅在变更时写 `device_location_history`**，每轮只 update 台账。

### 4.4 通道三：跨网段 IP 采集与对账（V5-P1-1 修订）

**数据源的真实约束（V6 修正过度声明）**：

**纯 L2 接入交换机通常没有 VLAN SVI，其 ARP 表为空**。V5 表述的"从各纳管交换机采集 ARP 表，天然覆盖所有纳管网段"是过度声明——接入交换机上根本没有可采集的 ARP 条目。

**V6 修正后的采集层次**：

| 交换机类型 | ARP 表内容 | 采集方式 |
|---|---|---|
| 纯 L2 接入（无 SVI） | **空** | 不采集；该设备下终端的 IP 从**其上联 L3 设备**的 ARP 表反查（按 MAC 匹配） |
| 汇聚 / 核心 / 网关（有 SVI） | 该 VLAN 全部活跃终端 | **优先 SNMP** `ipNetToMediaPhysAddress`；CLI `display arp` 作回退 |

**采集优先级**（同一 MAC 只留一条当前 IP）：

1. **SNMP 优先**：有 SVI 的设备读 `ipNetToMediaPhysAddress`。思科多 VLAN 必须带 VLAN context（`community@vlan` 或 SNMP context），否则表是残的。不占 SSH，不计入 K。
2. **CLI 回退**：仅当该设备 SNMP 不可用。命令 `display arp` / `show ip arp`。与 MAC 合并为一次 SSH（§2.2）；合并不了才给该设备 `K_i += 1`。
3. **本地 ARP 扫描**：只填 NetPulse 主机所在网段、且上面两级都没有的条目。

**网关是哪一台**（V6-P1-12）：采集 L3 设备时把 SVI 写入 `switch_svis(switch_id, vlan_id)`，按交换机先删后插。接入端口 `access_vlan = V` 时，网关是 `switch_svis.vlan_id = V` 的那些 L3。先只保留这些设备上的 ARP；仍有多条时，取本轮内存观察里时间最新的一条。没有匹配 SVI 时，退化为本轮全部观察里时间最新的一条。比较不依赖一张不存在的 ARP 历史表。写入台账时同时写 `ip_observed_at`。

**`ip_mac_conflict` 的定义**：同一次采集窗口、同一 VLAN 内，同一个 IP 对应两个不同 MAC。同一 MAC 换成新 IP 只更新台账，不算冲突。这个事件**只告警，不投递 `enforce`**。端口阻断只看未授权 MAC 和 §5 的策略。

**来源标记**：结果写入 `device_ledger.ip_address`、`ip_source`（`snmp` / `cli` / `scan` / `l3_reverse`）和 `ip_observed_at`。L2 端口上的终端用 `l3_reverse`。事件表上的 `ip_source` 只是当次事件的副本。

### 4.5 在线/离线判定（V6-P0-2 / V6-P1-7）

`miss_rounds` 在 `device_ledger` 上，一行 MAC 一个计数。结算必须等本轮成功结果收齐，**禁止**每台交换机返回时就把「本表没有的 MAC」加一。那样做，其他交换机的成功采集会把仍在线的终端打成离线。

一次全网调度使用一个 `round_id`。本轮结束后，只根据**本轮采集成功的交换机**结算：

1. MAC 只出现在一台交换机的非上行口：`miss_rounds = 0`，`status = online`，更新 `current_switch_id` 与端口。位置变化时写 `device_location_history`（`appear` / `move`）。
2. 同一轮出现在两台及以上交换机的非上行口：记 `mac_flap`，`miss_rounds = 0`，**不改** `current_port_*`，**不投递** `enforce`。
3. 本轮所有成功表里都没有，且 `current_switch_id` 属于本轮成功采集的交换机：`miss_rounds += 1`（同一 `round_id` 只加一次）。
4. `current_switch_id` 指向的交换机本轮没有成功结果：该 MAC 的 `miss_rounds` **不增不减**。失败交换机不更新 `last_collect_time`。

Trap 或其它非周期触发的成功采集可以更新 `last_collect_time`，MAC 出现时也可以归零并更新位置，但**不得**因为这次采集给缺席 MAC 加 `miss_rounds`。加一只属于周期结算。若本轮周期点之前 60 秒内已经有一份成功 MAC 表，结算用那一份，不把这台交换机当成失败。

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

`shutdown` 与 `isolate_vlan` **都不下发保存命令**（不 `write memory` / 不 `save`）。设备重启后端口回到重启前的启动配置。

**选择规则**（只看 `enabled = true`）：

1. 候选范围：`port`（`switch_id` + `port_ifindex` 都命中）优先于 `switch`（只命中交换机），再优先于 `global`。
2. 同一范围只允许一条启用中的策略。启用时写入 `scope_key`：`global`、`switch:{switch_id}` 或 `port:{switch_id}:{port_ifindex}`。禁用时把 `scope_key` 置为 NULL。该列唯一。PostgreSQL 和达梦的 UNIQUE 都允许多个 NULL，所以多条禁用策略可以共存，两条启用中的同一范围会在数据库层冲突并返回 `409`。不能只靠先 SELECT 再 INSERT（V6-P1-10）。
3. 没有候选：动作就是 `alert`，不投递 `enforce` 任务。
4. 只有动作不是 `alert`、且端口没有 `suspect_cascade` / `enforce_suppressed`、且本轮没有 `mac_flap` 时才入阻断队列。告警只写 `detection_events`。`skipped_protected`、`skipped_cascade`、`binding_violation` 也只写 `detection_events`，不写 `block_records`。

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
1. 每轮结算时重算 `role='user'` 端口的 MAC 数。超过阈值（端口 `mac_count_threshold` 优先于全局 `PORT_MAC_THRESHOLD`，默认 5）则 `suspect_cascade = true`；**低于阈值则清除为 false**。标记不是粘住的。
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

**怎样才是 `pass`**（两条都要满足，缺一即 `fail`）：

1. 该交换机上存在策略指定的 VLAN；
2. 上联集合里的每个端口都放行了这个 VLAN。上联集合 = 同一交换机上 `role = uplink` 且 `oper_status = up` 的端口。集合为空则 `fail`，不允许猜一个 trunk（V6-P1-12）。

`PRECHECK_TTL = 1 小时`。`now - precheck_time > PRECHECK_TTL`，或 VLAN / 上联 allowed VLAN 刚被改过，都视为过期，必须重跑。过期期间 `precheck_status` 可以留着旧值，执行端认时间，不认过期的 `pass`。

**执行规则**：`isolate_vlan` 之前必须同时满足：`precheck_status = pass`、未过期、端口 `link_type = access`、`voice_vlan` 为空、预检 VLAN 与策略 VLAN 一致。任一不满足就拒绝并降级 `alert`。不把 trunk / hybrid 口改成 access 来凑隔离。

### 5.6 配置快照与回滚（V6-P1-4）

1. `shutdown` 或 `isolate_vlan` 下发**前**，把该端口写入 `port_config_snapshots`：`link_type`、`access_vlan`、`native_vlan`、`allowed_vlans`（文本，不用数组）、`voice_vlan`、`admin_status`、`port_role`。
2. 设备确认成功后才插入 `block_records`，`result = success`，`released = false`，并带上 `snapshot_id` 与 `original_vlan`。设备返回失败时也留一行审计，但 `result = failed` 且 `released = true`，不能被解除接口当成未释放阻断。纯告警和 `skipped_*` 不写 `block_records`。
3. **单一真相原则**：下发给设备的变更**不回写** `switch_ports` 的配置列，一律由采集轮询回写。
4. 解除阻断必须指向一条 `result = success` 且 `released = false` 的 `block_records`。按它的 `snapshot_id` 恢复。没有这条记录就拒绝，返回 `409`。恢复成功后把该记录标 `released`。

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
    participant MQ as Redis 双队列
    participant SCH as SSH 调度器
    participant ENG as 检测引擎
    participant DB as 数据库

    Note over SW,TL: 通道一：Trap 不结算 miss_rounds，也不推迟周期轮询
    SW->>TL: UDP linkUp(ifIndex)
    TL->>TL: 10s 去抖。距上次 MAC 采集不足 60s 则丢弃。uplink 丢弃
    TL->>MQ: 仅在需要时投递 collect_task

    Note over MQ,ENG: 通道二：所有采集 worker 共用一个队列
    MQ->>SCH: 周期采集（per-host 锁，持有者续租）
    SCH->>SW: show mac address-table
    alt 采集成功
        SW-->>SCH: MAC 列表
        SCH-->>ENG: 放入本轮缓冲。此处不加 miss_rounds
        ENG->>DB: update switch.last_collect_time
    else 失败、丢弃或熔断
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
    else 动作是 alert 或无策略
        POL->>DB: detection_events
    else 动作不是 alert
        alt isolate_vlan 但预检或端口类型不通过
            POL->>DB: detection_events，只告警，不改端口
        else shutdown，或 isolate_vlan 且预检通过
            POL->>SNAP: 下发前快照
            POL->>SCH: enforce，等待锁，持有者续租
            SCH->>DEV: CLI，不保存配置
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
            DEV-->>SCH: 结果
            SCH-->>API: 结果
            API->>DB: 标记 released，写 audit_logs，回填幂等响应
            API-->>ITSM: 回执
        end
    end
```

---

## 七、 数据模型

### 7.1 设计约束

- **MAC 归一化**：所有入口统一转为小写冒号分隔 `aa:bb:cc:dd:ee:ff`，入库前正则校验。连字符 `AA-BB-CC-DD-EE-FF` 和思科点分 `aabb.ccdd.eeff` 都要先转成这一格式。
- **端口标识**：`port_ifindex`（定位用）+ `port_name`（展示用），阻断与绑定以 ifIndex 为准。
- **时间**：统一 `TIMESTAMPTZ` 存储 UTC，`updated_at` 补 DB 侧触发器。
- **数据库兼容**：ORM 仅用标准 SQLAlchemy 类型。**注意区分**：§7.4 的参考 DDL 使用 PostgreSQL 语法（`SERIAL` / `TIMESTAMPTZ`），达梦映射见 §十七；"标准类型"约束针对 ORM 层，不是禁止 DDL 使用 PG 类型。
- **审计留存**：审计与历史类表**禁止** `ON DELETE CASCADE`，设备删除走软删除。
- **写入时机**：`device_location_history` **仅在新增/迁移/消失时写入**。
- **模型与 DDL 一致**：§7.3 是权威 ORM 定义，§7.4/§7.5 的 DDL 必须与之一致，任何字段变更须同步两处。§7.3 没有整表重写的模型，以 V5 的对应模型为准，再叠加这里写出的列。**不要退回 V4**（V4 的 `device_ledger` 没有 `miss_rounds`）。
- **软删除**：不提供 `DELETE FROM switches`。`is_active = false` 后，采集、Trap 触发、阻断都跳过该设备。

### 7.2 表清单（25 张）

**核心资产**：`switches`、`switch_ports`、`switch_svis`、`port_config_snapshots`
**白名单与台账**：`whitelists`、`whitelist_bindings`、`device_ledger`、`device_location_history`
**检测与阻断**：`detection_events`、`block_policies`、`block_records`
**拓扑**：`lldp_neighbors`
**权限与鉴权**：`users`、`roles`、`permissions`、`user_roles`、`role_permissions`、`api_clients`、`api_tokens`、`api_idempotency`
**运维与审计**：`audit_logs`、`config_backups`、`alert_channels`、`task_runs`、`switches_deleted_log`

> 初稿写 23 张，并把未给 DDL 的表退回 V4，会丢掉 V5 才有的 `miss_rounds`。现行基线是 V5 模型。`api_clients` 用来给幂等键一个稳定主体。`switch_svis` 是第 25 张表，用来定义「这个 VLAN 的网关是哪台 L3」（V6-P1-12）。

### 7.3 关键模型定义

```python
# ---------- 交换机：补 is_active（V5-P1-5） ----------
class SwitchModel(Base):
    __tablename__ = 'switches'
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    ip_address = Column(String(50), nullable=False, unique=True)
    vendor = Column(String(50))          # cisco/huawei/h3c/ruijie
    model = Column(String(100))
    snmp_version = Column(String(10), default='v2c')
    snmp_community_encrypted = Column(String(255))
    ssh_port = Column(Integer, default=22)
    ssh_username = Column(String(50))
    ssh_password_encrypted = Column(String(255))
    status = Column(String(20), default='online')
    is_active = Column(Boolean, default=True)    # 软删除。false 时不再采集、不再阻断
    arp_via_cli = Column(Boolean, default=False) # ARP 走 CLI。默认同一次 SSH 合并，不因此把 K 加 1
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
    port_name = Column(String(64), nullable=False)
    description = Column(String(255))
    role = Column(String(20), default='unknown')   # 仅 'user' 可被阻断
    admin_status = Column(String(10), default='up')
    oper_status = Column(String(10), default='down')
    link_type = Column(String(20), default='access')  # access/trunk/hybrid，采集回写
    access_vlan = Column(Integer)                  # 由采集回写，下发不回写
    voice_vlan = Column(Integer)                   # 非空则禁止 isolate_vlan
    poe_enabled = Column(Boolean, default=False)
    mac_count = Column(Integer, default=0)
    suspect_cascade = Column(Boolean, default=False)   # 每轮重算，低于阈值必须清除
    enforce_suppressed = Column(Boolean, default=False)  # 误判达阈值后只告警，不改策略 action
    mac_count_threshold = Column(Integer, default=5)
    isolate_vlan_id = Column(Integer)              # 仅 precheck_status='pass' 时有效
    precheck_status = Column(String(10), default='unknown')   # pass/fail/unknown（V6 拆分）
    precheck_time = Column(DateTime(timezone=True), nullable=True)   # 过期需重跑
    last_poll_time = Column(DateTime(timezone=True), nullable=True)


class SwitchSviModel(Base):
    """L3 设备上的 SVI。按交换机先删后插，用来判断接入 VLAN 的网关。"""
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
    port_name = Column(String(64))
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
    #       mac_flap / mac_move / port_down / stale_collection
    mac_address = Column(String(17))
    ip_address = Column(String(50))
    ip_source = Column(String(20))     # V6 新增：snmp/cli/scan/l3_reverse
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    port_ifindex = Column(Integer)
    port_name = Column(String(64))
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
    hostname = Column(String(100))
    vendor_oui = Column(String(100))
    device_type = Column(String(50))
    fingerprint = Column(String(100))
    department = Column(String(50))
    owner = Column(String(50))
    current_switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    current_port_ifindex = Column(Integer)
    current_port_name = Column(String(64))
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
    name = Column(String(100), nullable=False)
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
    request_fingerprint = Column(String(64))           # 不一致则 409
    response_status = Column(Integer)                  # 空 = in_progress
    response_body = Column(Text)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    expires_at = Column(DateTime(timezone=True))
```

> Token 轮换时多个 Token 指向同一个 `api_clients` 行，幂等键不变。`client_name` 在 `api_clients` 上唯一，两个系统不能共用一个名字。请求体里的名字一律忽略。
>
> 并发时只有插入成功的请求可以执行副作用。冲突后若 `response_body` 仍为空，返回 `409`，调用方稍后用同一键重试。达梦没有 `ON CONFLICT`，用 `INSERT` 并捕获唯一约束冲突，回查规则与 PostgreSQL 相同。

> §7.3 的 `CheckConstraint` 需补充导入：`from sqlalchemy import CheckConstraint`。

### 7.4 变更与新增表的参考 DDL

```sql
-- 端口（预检三列 + 级联标记 + 链路类型）
-- 已有库时改为 ADD COLUMN，不要对已存在的 switch_ports 再 CREATE。
CREATE TABLE switch_ports (
    id                    SERIAL PRIMARY KEY,
    switch_id             INTEGER NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex          INTEGER NOT NULL,
    port_name             VARCHAR(64) NOT NULL,
    description           VARCHAR(255),
    role                  VARCHAR(20) DEFAULT 'unknown',   -- 仅 'user' 可被阻断
    admin_status          VARCHAR(10) DEFAULT 'up',
    oper_status           VARCHAR(10) DEFAULT 'down',
    link_type             VARCHAR(20) DEFAULT 'access',    -- access/trunk/hybrid
    access_vlan           INTEGER,                        -- 由采集回写
    voice_vlan            INTEGER,                        -- 非空则禁止 isolate_vlan
    poe_enabled           BOOLEAN DEFAULT FALSE,
    mac_count             INTEGER DEFAULT 0,
    suspect_cascade       BOOLEAN DEFAULT FALSE,
    enforce_suppressed    BOOLEAN DEFAULT FALSE,
    mac_count_threshold   INTEGER DEFAULT 5,
    isolate_vlan_id       INTEGER,          -- 仅 precheck_status='pass' 且未过期时有效
    precheck_status       VARCHAR(10) DEFAULT 'unknown',   -- pass/fail/unknown
    precheck_time         TIMESTAMPTZ,
    last_poll_time        TIMESTAMPTZ,
    CONSTRAINT uq_port_ifindex UNIQUE (switch_id, port_ifindex)
);
CREATE INDEX ix_port_role ON switch_ports(role);

-- 交换机：这两列在全库脚本里只出现这一次。列已存在则跳过，不要在 §7.5 再写。
ALTER TABLE switches ADD COLUMN is_active    BOOLEAN DEFAULT TRUE;
ALTER TABLE switches ADD COLUMN arp_via_cli  BOOLEAN DEFAULT FALSE;

-- 台账：V5 只在 ORM 里写了 miss_rounds，这里补上 DDL。ip_source 写在台账上。
ALTER TABLE device_ledger ADD COLUMN miss_rounds     INTEGER DEFAULT 0;
ALTER TABLE device_ledger ADD COLUMN ip_source       VARCHAR(20);
ALTER TABLE device_ledger ADD COLUMN ip_observed_at  TIMESTAMPTZ;

-- 某台 L3 上有哪些 SVI。网关判断只用这张表，不猜上联设备名。
CREATE TABLE switch_svis (
    id           SERIAL PRIMARY KEY,
    switch_id    INTEGER NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    vlan_id      INTEGER NOT NULL,
    collected_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_switch_svi UNIQUE (switch_id, vlan_id)
);

-- 端口配置快照。RESTRICT：误执行 DELETE 时不能把回滚数据级联掉。
CREATE TABLE port_config_snapshots (
    id             SERIAL PRIMARY KEY,
    switch_id      INTEGER NOT NULL REFERENCES switches(id) ON DELETE RESTRICT,
    port_ifindex   INTEGER NOT NULL,
    port_name      VARCHAR(64),
    link_type      VARCHAR(20),
    access_vlan    INTEGER,
    native_vlan    INTEGER,
    allowed_vlans  TEXT,             -- 文本，禁止用数组类型
    voice_vlan     INTEGER,
    admin_status   VARCHAR(10),
    port_role      VARCHAR(20),
    reason         VARCHAR(64),
    consumed       BOOLEAN DEFAULT FALSE,
    created_at     TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_snapshot_port_time
    ON port_config_snapshots(switch_id, port_ifindex, created_at);

-- 阻断记录（含误判标记与原 VLAN）
CREATE TABLE block_records (
    id                SERIAL PRIMARY KEY,
    policy_id         INTEGER REFERENCES block_policies(id) ON DELETE SET NULL,
    mac_address       VARCHAR(17),
    switch_id         INTEGER REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex      INTEGER,
    port_name         VARCHAR(64),
    action_taken      VARCHAR(20),
    cmd_sent          TEXT,
    original_vlan     INTEGER,
    snapshot_id       INTEGER REFERENCES port_config_snapshots(id) ON DELETE SET NULL,
    result            VARCHAR(20),
    is_false_positive BOOLEAN DEFAULT FALSE,
    operator          VARCHAR(50),
    ticket_id         VARCHAR(64),
    released          BOOLEAN DEFAULT FALSE,
    released_by       VARCHAR(50),
    released_at       TIMESTAMPTZ,
    created_at        TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_block_time ON block_records(created_at);
CREATE INDEX ix_block_port ON block_records(switch_id, port_ifindex);

-- 检测事件：补 ip_source
ALTER TABLE detection_events ADD COLUMN ip_source VARCHAR(20);

-- 策略：补 scope 约束
ALTER TABLE block_policies ADD COLUMN scope_key VARCHAR(80);
-- 禁用时必须把 scope_key 写成 NULL。多个 NULL 不互相冲突；启用中的同一个 key 只能有一行。
ALTER TABLE block_policies ADD CONSTRAINT uq_policy_scope_key UNIQUE (scope_key);

ALTER TABLE block_policies ADD CONSTRAINT ck_policy_scope CHECK (
    (scope_type = 'global' AND switch_id IS NULL AND port_ifindex IS NULL) OR
    (scope_type = 'switch' AND switch_id IS NOT NULL AND port_ifindex IS NULL) OR
    (scope_type = 'port'   AND switch_id IS NOT NULL AND port_ifindex IS NOT NULL)
);

-- 调用方主体。client_name 唯一，Token 只引用它。
CREATE TABLE api_clients (
    id           SERIAL PRIMARY KEY,
    client_name  VARCHAR(64) NOT NULL UNIQUE,
    created_at   TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE api_tokens ADD COLUMN client_id INTEGER REFERENCES api_clients(id);
-- 已有库：按 api_tokens.client_name 去重插入 api_clients，再回填 client_id。之后鉴权只读 client_id。

-- 幂等记录。response_body 为空表示仍在执行，不是一份可以返回的成功响应。
CREATE TABLE api_idempotency (
    id                    SERIAL PRIMARY KEY,
    client_id             INTEGER NOT NULL REFERENCES api_clients(id),
    idem_key              VARCHAR(64) NOT NULL,
    request_fingerprint   VARCHAR(64),
    response_status       INTEGER,
    response_body         TEXT,
    created_at            TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    expires_at            TIMESTAMPTZ,
    CONSTRAINT uq_idem UNIQUE (client_id, idem_key)
);

-- RBAC
CREATE TABLE roles (
    id          SERIAL PRIMARY KEY,
    code        VARCHAR(32) NOT NULL UNIQUE,
    name        VARCHAR(64) NOT NULL,
    description VARCHAR(255)
);
CREATE TABLE permissions (
    id    SERIAL PRIMARY KEY,
    code  VARCHAR(64) NOT NULL UNIQUE,
    name  VARCHAR(64) NOT NULL
);
CREATE TABLE user_roles (
    id       SERIAL PRIMARY KEY,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_id  INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    CONSTRAINT uq_user_role UNIQUE (user_id, role_id)
);
CREATE TABLE role_permissions (
    id            SERIAL PRIMARY KEY,
    role_id       INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_id INTEGER NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
    CONSTRAINT uq_role_perm UNIQUE (role_id, permission_id)
);

-- LLDP 邻居（唯一约束 + 先删后插）
CREATE TABLE lldp_neighbors (
    id                  SERIAL PRIMARY KEY,
    switch_id           INTEGER NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    local_port_ifindex  INTEGER,
    remote_sys_name     VARCHAR(100),
    remote_chassis_id   VARCHAR(100),
    remote_port_desc    VARCHAR(100),
    matched_switch_id   INTEGER,
    collected_at        TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_lldp_neighbor UNIQUE (switch_id, local_port_ifindex, remote_chassis_id)
);
CREATE INDEX ix_lldp_switch_time ON lldp_neighbors(switch_id, collected_at);
```

### 7.5 审计留存修正（V5-P0-1 修订）

**V5 的错误**：对 `config_backups.switch_id` 与 `task_runs.switch_id` 执行 `ADD COLUMN`——这两列在 V4 中已存在（且均为 `ondelete='CASCADE'`），重复加列会直接报错。要改的是**外键级联行为**，必须先删约束再重建。

```sql
-- is_active 的 ADD COLUMN 只在 §7.4。这里再写一遍会在列已存在时报错（V6-P0-3）。

-- switch_id 早已存在，禁止 ADD COLUMN，改为重建外键
ALTER TABLE config_backups DROP CONSTRAINT IF EXISTS config_backups_switch_id_fkey;
ALTER TABLE config_backups ADD CONSTRAINT config_backups_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;

ALTER TABLE task_runs DROP CONSTRAINT IF EXISTS task_runs_switch_id_fkey;
ALTER TABLE task_runs ADD CONSTRAINT task_runs_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;

-- 3) 删除动作本身留痕
CREATE TABLE switches_deleted_log (
    id          SERIAL PRIMARY KEY,
    switch_id   INTEGER,
    switch_name VARCHAR(100),
    operator    VARCHAR(50),
    reason      VARCHAR(255),
    deleted_at  TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);
```

> `IF EXISTS` 是 PostgreSQL 语法；达梦下需先 `SELECT constraint_name FROM user_cons_columns` 查到真实约束名再删除（`DROP CONSTRAINT IF EXISTS` 在 DM8 中可用性待 PoC §15.6 确认）。
>
> 删除一台交换机的唯一路径：`UPDATE switches SET is_active = false`，并插入 `switches_deleted_log`。不执行 `DELETE FROM switches`。`port_config_snapshots`、`config_backups`、`task_runs` 使用 `ON DELETE RESTRICT`，避免有人误删时把回滚数据和审计级联掉。

---

## 八、 对外集成接口规范

### 8.1 鉴权

- `Authorization: Bearer <token>`，token 存哈希，支持过期与 scope 限制。外部接口只认 `api_tokens.scopes`。人机界面只认 `roles` / `permissions` / `user_roles` / `role_permissions`。`users.role` 不再参与鉴权（V6-P2-4）。
- **身份不可自报**：`operator` 取自 Token 主体。`client_id` 取自该 Token 的 `api_tokens.client_id`。请求体里的操作者、`client_name` 一律忽略。
- **防重放**：`X-Timestamp`（Unix 秒，UTC）+ `X-Nonce` + `X-Signature`（HMAC-SHA256，覆盖 method、path、body、timestamp、nonce），时间窗 ±5 分钟。同一 `client_id` 的 nonce 在 Redis 里保留 10 分钟，重复 nonce 直接拒绝。
- **高危操作**：`policy:write`、`credential:write` 需 scope 授权并二次确认。

### 8.2 幂等

1. **幂等键只取 body 字段**（`approval_ticket_id` / `ticket_id`）。请求头 `Idempotency-Key` 仅作兼容，与 body 不一致时返回 `400`。
2. 归属是 `client_id`，不是 `token_id`，也不是请求里的名字。Token 轮换不影响幂等；两个系统不能共用一个 `client_name`。
3. 插入成功的一方才执行。`response_body` 为空表示还在执行。
4. 冲突后：指纹不同返回 `409`；响应已回填则原样返回首次的 status 与 body，不重复执行；响应仍为空也返回 `409`，不得把空 body 当成成功。
5. PostgreSQL 用唯一约束冲突检测。达梦用 `INSERT` 捕获唯一约束错误，然后按同一规则回查。不写达梦不支持的 `ON CONFLICT`。
6. `expires_at` 默认 7 天。清理前若 `whitelists.approval_ticket_id` 或 `block_records.ticket_id` 已经有对应业务行，幂等行可以删；之后同一键重放时先查业务表，查到就返回既有结果，不再插入。查不到则拒绝，要求新的票据号，避免静默再执行一次。

### 8.3 接口清单

| 方法 | 路径 | 幂等键 | 端口定位方式 |
|---|---|---|---|
| POST | `/api/v1/external/whitelists` | `approval_ticket_id` | — |
| PUT | `/api/v1/external/whitelists/{mac}/status` | `approval_ticket_id` | — |
| GET | `/api/v1/external/devices/{mac}` | — | — |
| POST | `/api/v1/external/ports/unblock` | `ticket_id` | **`port_ifindex`** |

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

> `X-Timestamp: 1789045945` 对应 `2026-09-10T13:12:25Z`，响应 `created_at` 是 1 秒后的 `2026-09-10T13:12:26Z`。MAC 入库前归一化为 `aa:bb:cc:dd:ee:ff`。思科点分格式 `aabb.ccdd.eeff` 同样要在入库前转成这一格式。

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

没有 `result = success` 且 `released = false` 的 `block_records` 时返回 `409`，不改端口。`result = failed` 的行不能用来恢复。`operator` 由 Token 主体回填。`restored` 回显该记录 `snapshot_id` 指向的快照，不回显端口当前值。

---

## 九、 多厂商适配矩阵

| 厂商 | Netmiko 驱动 | MAC 表查询 | 阻断命令 | 分页处理 | 验证状态 |
|---|---|---|---|---|---|
| 思科 IOS/IOS-XE | 内置 | `show mac address-table` | `int X / shutdown` | `terminal length 0` | 待 PoC |
| 思科 NX-OS | 内置 | `show mac address-table` | `int X / shutdown` | `terminal length 0` | 待 PoC |
| 华为 VRP | 内置 | `display mac-address` | `int X / shutdown` | `screen-length 0 temporary` | 待 PoC |
| H3C Comware | 内置 | `display mac-address` | `int X / shutdown` | `screen-length 0 disable` | 待 PoC |
| 锐捷 RGOS | 可能需自定义驱动 | `show mac-address-table` | `int X / shutdown` | `terminal length 0` | **待 PoC 确认** |

> 上表均为**设计假设**，验证责任在 §十五 PoC 第 1、2 项。

**隔离 VLAN 命令差异**：`switchport access vlan N`（思科）、`port access vlan N`（华为/H3C）。只对 `link_type = access` 且没有 voice VLAN 的端口下发。trunk / hybrid 口拒绝，不先改成 access。

**ARP 采集命令**（通道三 CLI 回退）：`show ip arp`（思科）、`display arp`（华为/H3C）。

**共识要点**：所有阻断下发均**不保存配置**，设备重启后端口自动恢复。

---

## 十、 SSH 调度器与容量规划

### 10.1 调度规则

- 所有采集 worker 共用一个 `collect` 队列。不按 IP 哈希分队列。
- **per-host 锁**（Redis，带持有者标识、续租和 `LOCK_TTL`）：同一交换机同时只有一个会话。阻断等待锁，不取消正在运行的采集。超时先关 SSH 再解锁。
- **双队列**：采集走 `collect`，阻断走 `enforce`。
- 只调度 `is_active = true` 的交换机。
- **超时与熔断**：连续失败 N 次熔断并指数退避。熔断期间不改 `miss_rounds`，也不刷新 `last_collect_time`。超过 `2 × P` 记 `stale_collection`。
- **Netmiko 为同步阻塞库**：只在 Celery worker 里用。正因为阻塞，所以不做会话抢占。

### 10.2 并发度容量表（V6-P0-1）

```
W ≥ Σ(T_i × K_i) / P
```

同构基线（ARP 走 SNMP，`T = 4s`，`K(P) = 1 + P/1800 + P/3600`）时，建议值取占用率不超过 70%：

| 规模 N | P | K | 理论下限 W | **建议配置** | S | 占用率 |
|---|---|---|---|---|---|---|
| 20 | 60s | 1.050 | 1.40 | **2** | 42s | 70% |
| 50 | 60s | 1.050 | 3.50 | **5** | 42s | 70% |
| 200 | 90s | 1.075 | 9.56 | **14** | 61s | 68% |

超过 200 台不给建议配置。把 N、实测 T、实际 K 代入公式，并确认 `S ≤ P` 之后，再做 §15.2。通过之前没有可对外的 W。

ARP 改走 CLI 时，先按 §2.2 合并进同一次 SSH，用实测 `T_merge` 重算，不要把全网 K 写成 2.2。只有合并不了的设备才 `K_i += 1`。SNMP 仍然是控制 SSH 会话数的主要手段。

LLDP（30 分钟）与配置备份（1 小时）已经在 `P/1800` 与 `P/3600` 里。周期一改，K 跟着改，上表作废。

---

## 十一、 部署形态

| 容器 | 职责 | 备注 |
|---|---|---|
| nginx | 静态资源 + 反向代理 | |
| api | FastAPI | 多副本 |
| worker-collect | 采集/对账 | 副本数按 §10.2 配置 |
| worker-enforce | 阻断/解除 | 高优队列，等待 per-host 锁 |
| beat | 定时调度 | **单实例**（否则任务重复） |
| trap-listener | UDP 162 | 需 `NET_BIND_SERVICE` 或 host network |

**主密钥管理**：`APP_MASTER_KEY` 经环境变量/Docker Secret 注入，用于 Fernet 加密 SNMP community、SSH 口令与 HMAC 签名密钥；支持双密钥并存轮换。

---

## 十二、 拓扑采集说明

LLDP 拓扑为**尽力而为**，不保证 100% 还原：
- 需对端开启 LLDP 并回应；下行终端不回邻居，拓扑只覆盖设备间链路。
- 多级匹配：`sysName` → SNMP 反查 → IP，未匹配的标记**孤儿链路**（虚线 + 低置信度）。
- 节点标注"采集时间"，避免展示过期数据。
- Vis-network 自带布局在大规模下不足，建议外接 `dagre`/`elkjs` 预计算坐标。
- 采集策略：按 `switch_id` **先删后插**，配合唯一约束防止重复膨胀。

---

## 十三、 分期路线与工作量

| 阶段 | 周期(2–3人) | 交付内容 |
|---|---|---|
| **P0 验证** | 1–2 周 | §十五 **go/no-go 门槛项**（15.1 / 15.2），其余项可延后 |
| **一期 MVP** | 6–8 周 | 纳管、端口发现（含角色标注）、MAC 表轮询、台账、白名单、告警（**仅 alert**）、日志审计、对外只读接口 |
| **二期阻断** | 5–7 周 | 策略引擎、配置快照与回滚、隔离 VLAN/`shutdown`、解除阻断、SSH 调度器与双队列、预检、误判保护 |
| **三期增强** | 4–6 周 | 终端指纹、MAC 轨迹、IP-MAC 对账、拓扑图、SPAN 探针 |
| **四期适配** | 3–4 周 | 达梦 DM8 适配与回归 |

> **P0 验证的 go/no-go 门槛（V5-P2-5 修订）**：仅 §15.1（MAC 表解析）与 §15.2（并发实测）是立项门槛。§15.3~15.6 可与一期并行推进，不阻塞立项——原计划要求 1–2 周内跑完 6 项，在真实环境下不现实。

---

## 十四、 容量与归档

以 200 交换机 / 5000 端口 / 3000 终端估算：
- 采集并发需求 14 个 worker（§10.2，`K=1.075`）。
- MAC 表轮询 90s 一轮：`device_ledger` 每轮约 3000 次 upsert，每小时约 12 万**次写**。表仍约 3000 行，upsert 不新增行。
- **`device_location_history` 仅在变更时写入**：稳态下每小时约数百至数千行，不随轮次线性增长。
- `detection_events`、`audit_logs`、`device_location_history`、`api_idempotency` 需按月分区 + 定期归档。
- `switches_deleted_log` 为审计留存，**永不归档**（体积小）。
- 阻断下发为事件驱动低频操作，非瓶颈。

---

## 十五、 开工前 PoC 清单

### 15.1 MAC 表输出解析 【go/no-go 门槛】

**检测链路的地基，优先级高于 CLI 下发。** 解析不过则主通道失效。

- **华为 VRP**：`display mac-address` 多种格式（brief / 带 VLAN / 带接口），部分条目**不携带接口字段**，需回退 `display mac-address vlan N` 或改用 SNMP `dot1dTpFdbTable`。
- **H3C Comware**：过滤 MAC 类型（dynamic/static/dynamic-blackhole），只取 dynamic。
- **思科 IOS**：`Vlan/Mac Address/Type/Ports`，注意多接口条目（= 漂移）。
- **锐捷 RGOS**：命令与格式待确认。
- 通用项：分页截断、空表、超长表（>5000 条）性能、非法 MAC 跳过。

### 15.2 检测延迟与并发度实测 【go/no-go 门槛】

**必须用负载仿真，不能只测单台，也不能只靠几台真机**（V5-P1-3）：

1. 真机实测 `T`（单台采集耗时）；
2. **模拟 N 台设备**（如 containerlab 或 netmiko 模拟器）+ 注入响应延迟，验证 20/50/200 台规模下队列行为与实际 W 占用率，比对 §10.2 表格；
3. 测量 per-host 锁等待的尾延迟，回填 `COLLECT_TIMEOUT_SEC`。不验证「取消正在运行的 SSH」——该手段不在方案内。

> V4/V5 的 SLA 错误都源于"用单台测时延推算全网"。本项的核心是**验证规模化后的调度行为**，不是验证单台时延。

### 15.3 CLI 下发验证

对四厂商各一台（真机或模拟器）验证 `shutdown`/`no shutdown`/`port access vlan`/配置备份，确认锐捷是否需自定义驱动。

### 15.4 阻断回滚验证

对 access 口下发 `isolate_vlan` 后，按 `snapshot_id` 恢复 `access_vlan`。另取一个 trunk 口，确认动作被拒绝且模式未被改成 access。验证不保存配置时，设备重启后端口回到启动配置。

### 15.5 拓扑还原度

开启 LLDP 统计链路还原率，覆盖 sysName 不匹配场景。

### 15.6 达梦方言验证

SQLAlchemy + DM8 dialect 跑通 CRUD、外键级联、分页、`TIMESTAMPTZ` 替代类型。确认实例为 `LENGTH_IN_CHAR=1`，中文姓名按字符数原样读回，超长写入失败而不是被截短（§17.2）。同时确认 `DROP CONSTRAINT IF EXISTS` 的可用性（§7.5），以及 UNIQUE 列上多个 NULL 可以共存（`block_policies.scope_key` 依赖这一点）。

### 15.7 ARP 的 VLAN context 与 IP 归属 【非门槛】

在思科多 VLAN 设备上用带 context 的 SNMP 读取 ARP，核对不带 context 时会缺哪些 VLAN。再造两台 L3 同时拥有同一 MAC 的样本，确认按 §4.4 选中接入 VLAN 的网关，而不是后写覆盖。

测试床建议：containerlab / CML（思科）、HCL（H3C）、少量真机。

---

## 十六、 安全与合规

- **凭证**：SSH 口令、SNMP community、HMAC 签名密钥一律加密存储；严禁明文落库。
- **日志脱敏**：口令与密钥字段强制脱敏。
- **个人信息合规**：终端台账含员工姓名、IP、MAC、轨迹，属个人信息，需最小化采集、访问控制与保留期限说明（《个人信息保护法》）。等保 2.0 访问控制项可作卖点。
- **越权防护**：高危权限需 RBAC 授权 + 二次确认 + 全量审计。
- **审计不可删**：设备删除走软删除并留痕（§7.5）。

---

## 十七、 达梦 DM8 兼容说明（V5-P1-6 修订）

### 17.1 类型映射

| PostgreSQL | 达梦 DM8 | 说明 |
|---|---|---|
| `SERIAL` | `BIGINT IDENTITY(1,1)` | 自增列 |
| `BOOLEAN` | `BIT` 或 `TINYINT` | DM8 无原生布尔 |
| `TEXT` | `CLOB` | 大字段 |
| `TIMESTAMPTZ` | `TIMESTAMP` + 应用层统一 UTC | **DM8 无带时区类型**，须由应用层保证 UTC |
| `VARCHAR(n)` | `VARCHAR(n)` | 长度语义取决于 `LENGTH_IN_CHAR`，见 §17.2 |
| `ON DELETE RESTRICT/CASCADE` | 支持 | 需实测级联行为 |
| `INDEX` | 支持 | — |
| `DROP CONSTRAINT IF EXISTS` | 待确认 | 见 §7.5，PoC §15.6 验证 |

### 17.2 中文字段长度（V6-P1-6）

DM8 的 `VARCHAR(n)` 按字节还是按字符，由实例参数 `LENGTH_IN_CHAR` 决定：`0` 为字节（UTF-8 下一个汉字占 3 字节，GB18030 下是 2 字节），`1` 为字符。超长是报错还是截断也取决于实例，不能写成「必然静默截断」。

**现行方案：**

1. 达梦实例设置 `LENGTH_IN_CHAR = 1`，使 `VARCHAR(n)` 按字符计长。权威模型保持现有字符长度（如 `device_name` 100），不把列宽乘 3。
2. 应用层按字符数校验。超长直接拒绝，不依赖数据库截断。
3. 已是 `TEXT` 的字段（`detail`、`cmd_sent`、`content`、`response_body`、`message`）在达梦映射为 `CLOB`。
4. §15.6 用中文姓名、部门名做往返：写进去的字符数必须原样读出；再写一条超过列长的值，确认请求失败而不是被截短。
5. 目标库若不能打开 `LENGTH_IN_CHAR`，适配里程碑要同时改 §7.3 与 §7.4 的列宽并记入变更日志。只在 DAO 里乘 3、模型仍写 `String(100)`，不算修复。

---

## 十八、 已知限制与遗留问题

- 所有修订**仅在文档层面完成，尚未经真机验证**，验证前提见 §十五。
- §10.2 的 `T = 4s` 仍是估算。`K(P)` 由 §2.2 的分项相加得到，不是另一个估算常数。`T` 变大或某设备改走 CLI 后必须重算，重算前 SLA 无效。
- 阻断没有固定的 5–15 秒承诺。设备正在采集时要等锁，最坏是一次 `COLLECT_TIMEOUT_SEC`（默认 30 秒，待 §15.2 回填）。
- 端口 `role` 需人工标注。首次纳管全部为 `unknown`，即**全部不可阻断**。这是有意的安全默认，意味着"上线即具备自动阻断"不成立，二期已含人工梳理成本。
- `bind_type=port` 绑定外行为为"放行 + 告警"；若客户要求强制绑定，需另立策略项且默认关闭（§5.3）。
- DHCP 指纹仍需三期引入 SPAN 探针，届时架构不再是纯交换机侧（§十三）。
- **L2 接入交换机的 IP 归属依赖 L3 设备反查**（§4.4），若汇聚层未纳管，该部分终端将无 IP 记录。纳管范围应至少覆盖所有有 SVI 的三层设备。

---

## 十九、 V6 相对 V5 的关键取舍

1. **会话数 K 按分项相加**：`K(P) = 1 + P/1800 + P/3600`。ARP 走 SNMP 时不加会话；CLI 回退默认并进同一次 SSH，用实测 `T` 重算，不把 K 翻倍。
2. **通道三按设备类型分层**：L2 没有 ARP。多台 L3 命中时先选接入 VLAN 的网关。`ip_source` 写在 `device_ledger`。
3. **离线只在本轮成功结果上结算**，并且只处理 `current_switch_id` 落在本轮成功交换机上的行。阈值是 `ceil(MAC 老化 / P) + 1`，不是固定 3 轮。采集失败由 `last_collect_time` 超过 `2 × P` 单独告警。
4. **预检仍是两条**：VLAN 存在，且上联 trunk 已放行。1 小时过期。trunk 与 voice VLAN 口不做 `isolate_vlan`。
5. **幂等键是 `(client_id, idem_key)`**。`client_id` 来自 Token。插入成功者执行；进行中的冲突返回 `409`。
6. **达梦用 `LENGTH_IN_CHAR=1`** 让 `VARCHAR(n)` 按字符计长。不再把「列宽乘 3」当作现行方案。
7. **审计留存 DDL**：外键先删后建；`is_active` 只添加一次；不提供交换机的物理删除。
8. **阻断晚于本轮结算**：先合并 MAC、判漂移和级联，再投递 `enforce`。Trap 不推迟周期轮询，也不给缺席 MAC 加轮次。
