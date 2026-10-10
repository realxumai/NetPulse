# NetPulse 轻量级网络准入产品设计与技术方案 V6

> 本文档由 V5 审计修订而来。V6 的核心目标：修正 V5 中**审计留存 DDL 无法执行**、**表数量与 DDL 覆盖声明不符**、**并发度容量未计入通道三开销**、**轮次计数仍会误判设备离线**四个阻断级问题，并补齐 L2 设备无 ARP 表、幂等键跨 Token 失效、达梦中文字节截断等技术准确性缺陷。

编号说明：`P0-1~P0-4`/`P1-1~P1-7`（V3 审计）、`V4-P0-x`/`V4-P1-x`/`V4-P2-x`（V4 审计）含义不变且均已闭合。V5 审计的新问题使用 `V5-P0-x`/`V5-P1-x`/`V5-P2-x`，V6 新增问题使用 `V6-Pn`。

---

## 一、 V5 → V6 修订摘要

### 1.1 阻断级问题（V5-P0）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P0-1 | §7.5 对已存在的列 `ADD COLUMN`，DDL 直接执行失败 | 改为先 `DROP CONSTRAINT` 再重建外键；`is_active` 是新列，保留 `ADD COLUMN` |
| V5-P0-2 | §7.2 标题 20 张实际 21 张且漏 `role_permissions`（实为 22 张）；§1.2 称"补齐全部 DDL"但仅给了 10 张 | 更正为 **23 张**（含 `switches_deleted_log`）；补 `role_permissions`；§1.2 措辞改为"仅补变更与新增表" |
| V5-P0-3 | 并发度表只预算 MAC 表轮询，漏掉 V5 自己新增的通道三（每台每轮一次 SSH/SNMP） | §10.2 增加**合并负载列**；明确通道三优先走 SNMP、CLI 仅作回退并单独计入；§14 同步更新 |
| V5-P0-4 | `miss_rounds` 未规定"采集失败不递增"，熔断/超时/队列丢弃同样误判离线 | 仅在**成功采集**后递增；失败期间不递增不清零，改置数据陈旧标记 |

### 1.2 高风险问题（V5-P1）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P1-1 | 通道三"天然覆盖所有纳管网段"过度声明 | §4.4 明确纯 L2 接入交换机无 SVI、ARP 表为空，IP 需从有 SVI 的 L3 设备反查 |
| V5-P1-2 | 幂等键按 token 维度唯一，Token 轮换会导致重复写入 | 改为 `(client_name, idem_key)` 唯一 |
| V5-P1-3 | §15.2"按全网规模测"在 PoC 阶段不可执行 | 新增**负载仿真验证**独立项（模拟设备 + 延迟注入），与真机解析验证分离 |
| V5-P1-4 | `isolate_vlan_id` 一列三义 | 拆为 `isolate_vlan_id` + `precheck_status` + `precheck_time` |
| V5-P1-5 | `switches.is_active` 未进 ORM，模型与 DDL 再次漂移 | §7.3 补出完整 `SwitchModel`，并声明"§7.3 为权威模型，§7.4/7.5 DDL 与之一致" |
| V5-P1-6 | 达梦按字节计长，中文字段静默截断 | §17 增加中文字段放大系数（3 倍）与 CLOB 策略；PoC 增加中文写入回归 |
| V5-P1-7 | `binding_violation` 事件类型未定义 | §7.3 补出 `detection_events.event_type` 完整枚举 |

### 1.3 中等问题（V5-P2）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P2-1 | 阈值覆盖示例无意义（话机/AP 口本就永不阻断） | 明确 `suspect_cascade` 作用域**仅 `role=user`**；示例改为办公区用户口 |
| V5-P2-2 | "阻断下发 5–15s"未计 per-host 锁 | 口径补"需等锁释放，最坏追加一个采集周期"；enforce 可**抢占**采集会话 |
| V5-P2-3 | 未定义并发写入同一幂等键的竞态 | 唯一约束兜底 + 冲突后回查返回既有记录 |
| V5-P2-4 | DM8 分页建议属未落地建议 | 改为 ORM 层限制 offset 深度，深翻页改 keyset 分页 |
| V5-P2-5 | P0 验证 1–2 周跑 6 项偏乐观 | 明确 go/no-go 门槛**仅 §15.1 与 §15.2**，其余可延后 |

---

## 二、 产品定位与 SLA 口径

NetPulse 是面向中小企业及分支机构的**轻量级、无 Agent、交换机侧驱动的网络准入控制**系统。

### 2.1 延迟构成的完整分解

```
发现延迟 = 轮询等待 + 队列等待 + 采集耗时 + 判定
         ≈ P(轮询周期) + Q(队列等待，正常≈0) + S(全网净空) + T(单台采集) + D(判定)
```

其中一轮全网净空 `S = N × T × K / W`（N=设备数，T=单台采集耗时，**K=每轮每台的采集会话数**，W=并发 worker 数）。

> **K 是 V6 新增的关键参数（V5-P0-3 修订）。** V5 只算了 MAC 表轮询一个会话（K=1），但 V5 自己的通道三已改为"从各交换机采集 ARP/MAC 表"，这**额外增加一次会话**；若 LLDP 与配置备份同周期执行，K 还会更高。漏掉 K 会低估并发需求——这正是 V5 批评 V4 的同一类错误。

### 2.2 采集会话数 K 的构成与降低策略

| 采集项 | 会话类型 | 建议周期 | 是否计入 K |
|---|---|---|---|
| MAC 表轮询（通道二） | SSH 或 SNMP | 按 §2.3 分档 | **计入** |
| ARP 表采集（通道三） | **优先 SNMP**（毫秒级） | 与 MAC 表同轮 | SNMP 时不计入 K；仅 CLI 回退时计入 |
| LLDP 邻居（拓扑） | SSH | 30 分钟 | 摊销，≈0.02 |
| 配置备份 | SSH | 1 小时 | 摊销，≈0.01 |

**降低 K 的三项手段**：
1. **通道三优先 SNMP**：`ipNetToMediaPhysAddress` 不占 SSH 会话；CLI `display arp` 仅在 SNMP 不可用时按设备回退，并单独计入该设备的 K；
2. **采集合并**：同一设备的 MAC 表 + ARP 表在**一次 SSH 会话内**连续下发（Netmiko 支持多命令），使二者合并计 1 次会话；
3. **周期错峰**：LLDP 与配置备份错开轮询高峰，不与主通道同周期。

下表按 **K = 1.2**（SNMP 通道三 + 摊销项）估算，单台采集耗时 `T = 4s`：

### 2.3 分档 SLA（对外承诺以此为准）

| 纳管规模 | 端口数 | 建议并发 W | 轮询周期 P | 全网净空 S | **发现延迟(最坏)** | 阻断下发 |
|---|---|---|---|---|---|---|
| ≤ 20 台 | ≤ 500 | 2 | 60s | ~48s | **≤ 2 分钟** | 5–15s，见 2.4 |
| ≤ 50 台 | ≤ 1500 | 5 | 60s | ~48s | **≤ 3 分钟** | 5–15s，见 2.4 |
| ≤ 200 台 | ≤ 5000 | 17 | 90s | ~57s | **≤ 3 分钟** | 5–15s，见 2.4 |
| > 200 台 | — | 需负载仿真重算 | — | — | 另行评估 | — |

> 相比 V5，W 上调（2→2、4→5、14→17），因 V5 的表未计入通道三会话开销。**并发度是 SLA 的前提，不是运维可选项。**
>
> 若客户只能提供 SNMP 而无法启用 CLI 采集（通道三退回 SNMP），K=1.2 可回落至 1.05，W 相应下调约 12%。

### 2.4 阻断下发的优先级与锁等待（V5-P2-2 修订）

- 阻断任务走**独立高优 Celery 队列**，不与采集任务同队列排队。
- **采集队列设有容量上限**，超限丢弃低优先级设备本轮采集。
- **enforce 会话可抢占**：目标设备正被采集会话占用时，取消该采集会话（已下发命令不受影响，仅丢弃本次解析结果）转交 enforce，而非排队等待。这使"5–15s"成为可兑现的承诺。

> 若不支持抢占（如设备串口会话无法中断），阻断下发口径应改为"**5–15s；设备正被采集占用时需等锁释放，最坏追加一个采集周期 T**"。

---

## 三、 核心架构与技术栈

* **后端**：Python 3.10+ / FastAPI
* **协议交互**：PySNMP（锁定版本）、Netmiko（多厂商 SSH）
* **异步与调度**：Celery + Redis，**双队列**（`collect` 采集 / `enforce` 阻断）
* **数据库**：SQLAlchemy + PostgreSQL（达梦 DM8 为独立适配里程碑）
* **前端**：Vue 3 + Element Plus + Vis-network（大规模拓扑外接 dagre/elkjs）
* **部署**：Docker Compose（api / worker-collect / worker-enforce / beat / trap-listener / nginx）

### 3.1 SSH 调度器
按 `switch_ip` 哈希分片路由到固定队列，保证同一设备任务串行；per-host 分布式锁（Redis）；全局速率限制；超时熔断与指数退避。

**会话内合并**：同一设备的 MAC 表与 ARP 表在一次 SSH 会话内连续下发，避免 K 膨胀（见 §2.2）。

**并发度是架构参数**：worker 副本数按 §2.3 配置，不得低于该值。

### 3.2 Trap Listener
UDP 162。容器需 `NET_BIND_SERVICE` 或 host network。部分交换机 Trap 目的端口不可改，需在设计期确认（已列入 §十五 PoC）。

### 3.3 Trap 洪峰抑制
linkUp/linkDown 在 STP 收敛、核心上联口震荡时会成片产生，若每个 Trap 都触发一次全表采集将形成任务风暴。抑制策略：

1. **按端口去抖**：同一 `(switch_id, port_ifindex)` 在 10s 窗口内的多个 Trap 合并为一次采集；
2. **最小轮询间隔**：任何触发源导致的采集，同一设备距上次采集不得短于 60s（linkUp 也不例外）；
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

**采集优先级**：
1. **SNMP 优先**：`ipNetToMediaPhysAddress` 不占 SSH 会话（不计入 K，见 §2.2）；
2. **CLI 回退**：SNMP 不可用时按设备启用 `display arp` / `show ip arp`，该设备 K 上调 1；
3. **本地 ARP 扫描**：仅用于 NetPulse 主机所在网段，填补交换机 ARP 表老化缺失。

**L2 设备的 IP 归属**：L2 交换机下终端的 IP 通过"该 MAC 同时出现在某 L3 设备 ARP 表"的方式关联，需在 `device_ledger` 标注 `ip_source`（`snmp` / `cli` / `scan` / `l3_reverse`），便于排查 IP 归属错误。

### 4.5 在线/离线判定（V5-P0-4 修订）

**`miss_rounds` 仅在"成功采集该设备"后递增**；采集失败、被丢弃、熔断期间**不递增也不清零**，改置数据陈旧标记。

```
采集成功   → 若 MAC 未出现，miss_rounds += 1；若出现，miss_rounds = 0
采集失败   → miss_rounds 不变；switch.last_collect_time 不更新 → 触发陈旧告警
miss_rounds >= 3  → device_ledger.status = 'offline'
```

**理由**：V5 只是把误判来源从"墙钟差"换成了"轮次计数"——熔断、SSH 超时、队列丢弃（§2.4 明确允许丢弃）都会造成连续取不到 MAC，同样会把设备误判为离线。V6 限定"仅成功采集才递增"，使熔断与丢弃不影响在线判定，同时由 `last_collect_time` 陈旧告警独立反映采集健康度。

**采集健康度与终端离线是两个独立信号，不得混用**：
- 终端离线 ⇒ `device_ledger.status`
- 采集陈旧 ⇒ `switches.status` + `last_collect_time` 告警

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

### 5.2 动作分级

1. `alert`：仅告警（**上线默认**）
2. `isolate_vlan`：切隔离 VLAN（需预检通过，见 5.5）
3. `shutdown`：关闭端口（最激进）

`shutdown` **不下发保存命令**（不 `write memory` / 不 `save`），设备重启后端口自动恢复，作为最后一道兜底。

### 5.3 白名单绑定语义

| 白名单类型 | MAC 出现在绑定端口 | MAC 出现在其他端口 |
|---|---|---|
| `bind_type=global` | 放行 | 放行 |
| `bind_type=port` | 放行 | **放行但记 `binding_violation` 事件并告警，不阻断** |

设计取舍：绑定外**不阻断**。理由是便携设备跨工位接入是常态，绑定更多是资产管理诉求而非安全诉求；若绑定外即阻断，误伤率会高到无法运营。若后续确需强制绑定，应作为独立策略项并默认关闭。

### 5.4 单端口多 MAC 保护（V5-P2-1 修订）

**作用域仅限 `role='user'` 的端口**。`uplink`/`trusted`/`phone`/`ap`/`unknown` 端口本就永不阻断，对其计算 `suspect_cascade` 无意义——V5 的示例（"话机端口设为 3"）是错的，因为话机端口早已不可阻断。

**V6 规则**：
1. 检测引擎统计 `role='user'` 端口的 MAC 数，超过阈值（端口 `mac_count_threshold` 优先于全局 `PORT_MAC_THRESHOLD`，默认 5）标记为 `suspect_cascade`；
2. `suspect_cascade` 端口上的未授权 MAC **只告警、禁止自动阻断**，需人工确认；
3. 阈值覆盖示例：**办公区用户口设为 3**（允许话机+PC 共口），**服务器区用户口设为 1**。

### 5.5 隔离 VLAN 预检（V5-P1-4 修订）

**V5 的缺陷**：把"预检结论"塞进 `switch_ports.isolate_vlan_id`，一列三义——既可能是"预检通过且 VLAN=X"，也可能是"预检失败"，还可能是"从未预检"。无法区分状态，也无法判断结果是否过期。

**V6 拆为三列**：

| 列 | 含义 |
|---|---|
| `isolate_vlan_id` | **预检通过的 VLAN 号**（仅在 status='pass' 时有效） |
| `precheck_status` | `pass` / `fail` / `unknown`（默认） |
| `precheck_time` | 预检时间，超过阈值视为过期需重跑 |

**执行规则**：`isolate_vlan` 动作前，必须 `precheck_status='pass'` 且 `precheck_time` 未过期，且 `isolate_vlan_id` 与 `block_policies.isolate_vlan_id` 一致；否则拒绝执行并降级 `alert`。策略值优先，预检一票否决。

### 5.6 配置快照与回滚

1. 任何阻断类下发**前**，先快照该端口配置到 `port_config_snapshots`（`access_vlan`、`admin_status`、`port_role` 等）；
2. `block_records.original_vlan` 记录隔离前 VLAN，便于直接回滚；
3. **单一真相原则**：下发给设备的变更**不回写** `switch_ports` 的配置列，一律由采集轮询回写。

### 5.7 误判保护

`block_records.is_false_positive` 标记误判，按 `(policy_id, port)` 维度累计；连续达到 `max_consecutive_false`（默认 3）自动将该策略对该端口降级为 `alert` 并告警；提供全量回滚。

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

    Note over SW,TL: 通道一：linkUp Trap（近实时弱信号，经去抖与最小间隔抑制）
    SW->>TL: UDP linkUp(ifIndex)
    TL->>TL: 10s 去抖 + 60s 最小间隔 + role=uplink 丢弃
    TL->>MQ: 投递 collect_task(switch_id)

    Note over MQ,ENG: 通道二：MAC 表轮询对账（主通道）
    MQ->>SCH: 采集请求（按 switch_ip 串行 + 限速）
    SCH->>SW: show mac address-table（与 ARP 合并在同一 SSH 会话）
    SW-->>SCH: MAC 列表（需多厂商解析适配）
    alt 采集成功
        SCH-->>ENG: 归一化后的 MAC 变更集
        ENG->>DB: miss_rounds 重置 / 未出现则累加
        ENG->>DB: update switch.last_collect_time
    else 采集失败/被丢弃/熔断
        SCH-->>DB: miss_rounds 不变；触发陈旧告警
    end

    ENG->>ENG: 统计 role='user' 端口 MAC 数，标记 suspect_cascade
    ENG->>DB: update device_ledger（每轮）/ 仅变更时 insert history
    alt 出现未授权 MAC
        ENG->>DB: insert detection_events
        ENG->>MQ: 投递 enforce_task（高优队列）
    end

    Note over ENG,DB: 通道三：L3 设备 ARP 表反推 IP（L2 设备无 ARP 表）
    MQ->>SW: SNMP ipNetToMediaPhysAddress（不占 SSH 会话）
    SW-->>ENG: mac→ip（标注 ip_source）
    ENG->>DB: 回填 ip_address，检测 IP-MAC 冲突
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

    ENG->>POL: 违规事件（MAC@switch@port）
    POL->>DB: 读 port_role / suspect_cascade / 策略

    alt role 非 user
        POL->>DB: 记录 skipped_protected，降级 alert
    else 端口标记 suspect_cascade
        POL->>DB: 记录 skipped_cascade，降级 alert，仅告警
    else 白名单命中且绑定匹配
        POL-->>ENG: allow
    else 白名单命中但 bind_type=port 且端口不在绑定内
        POL->>DB: 记 binding_violation 事件
        POL-->>ENG: allow（不阻断，仅告警）
    else 普通 user 端口且未授权
        POL->>POL: 查连续误判数，达阈值则降级 alert
        alt 动作 = isolate_vlan
            POL->>DB: 校验 precheck_status=pass 且未过期且 VLAN 一致
            Note over POL,DB: 预检不通过 / 不一致 → 拒绝执行，降级 alert
        end
        alt 动作非 alert
            POL->>SNAP: 下发前快照 access_vlan / admin_status
            POL->>SCH: enqueue enforce（高优，可抢占采集会话）
            SCH->>DEV: 逐厂商 CLI（不保存配置）
            DEV-->>SCH: 结果
            SCH-->>POL: 结果
            Note over POL,DB: 不回写 switch_ports，由采集回写
        end
        POL->>DB: insert block_records（含 original_vlan）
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

    ITSM->>API: POST /external/ports/unblock（Bearer + HMAC）
    API->>AUTH: 验签、防重放、身份取自 Token
    API->>DB: insert api_idempotency(client_name, idem_key) ON CONFLICT DO NOTHING
    DB-->>API: 冲突则回查既有记录并直接返回首次结果
    API->>DB: 校验 port_ifindex 存在性
    API->>SNAP: 读取下发前快照
    SNAP-->>API: original_vlan / admin_status
    API->>SCH: enqueue enforce（高优，可抢占采集会话）
    SCH->>DEV: 恢复端口
    DEV-->>SCH: 结果
    SCH-->>API: 结果
    API->>DB: 写 audit_logs（操作人取自 Token）+ 回填幂等响应
    API-->>ITSM: 回执
```

---

## 七、 数据模型

### 7.1 设计约束

- **MAC 归一化**：所有入口统一转为小写冒号分隔 `aa:bb:cc:dd:ee:ff`，入库前正则校验。
- **端口标识**：`port_ifindex`（定位用）+ `port_name`（展示用），阻断与绑定以 ifIndex 为准。
- **时间**：统一 `TIMESTAMPTZ` 存储 UTC，`updated_at` 补 DB 侧触发器。
- **数据库兼容**：ORM 仅用标准 SQLAlchemy 类型。**注意区分**：§7.4 的参考 DDL 使用 PostgreSQL 语法（`SERIAL` / `TIMESTAMPTZ`），达梦映射见 §十七；"标准类型"约束针对 ORM 层，不是禁止 DDL 使用 PG 类型。
- **审计留存**：审计与历史类表**禁止** `ON DELETE CASCADE`，设备删除走软删除。
- **写入时机**：`device_location_history` **仅在新增/迁移/消失时写入**。
- **模型与 DDL 一致**：§7.3 是权威 ORM 定义，§7.4/§7.5 的 DDL 必须与之一致，任何字段变更须同步两处。

### 7.2 表清单（23 张）

**核心资产**：`switches`、`switch_ports`、`port_config_snapshots`
**白名单与台账**：`whitelists`、`whitelist_bindings`、`device_ledger`、`device_location_history`
**检测与阻断**：`detection_events`、`block_policies`、`block_records`
**拓扑**：`lldp_neighbors`
**权限与鉴权**：`users`、`roles`、`permissions`、`user_roles`、`role_permissions`、`api_tokens`、`api_idempotency`
**运维与审计**：`audit_logs`、`config_backups`、`alert_channels`、`task_runs`、`switches_deleted_log`

> V5-P0-2 修订：V5 标称 20 张但漏列 `role_permissions`（实为 22 张），且 §1.2 称"补齐全部 DDL"而实际只给了 10 张。V6 更正为 23 张（含 `switches_deleted_log`），并**仅对变更与新增表给出 DDL**（§7.4），未列出的表沿用 V4 定义。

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
    is_active = Column(Boolean, default=True)    # V6 新增：软删除标记
    arp_via_cli = Column(Boolean, default=False) # V6 新增：该设备是否需 CLI 回退采集 ARP（K 上调）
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
    access_vlan = Column(Integer)                  # 由采集回写，下发不回写
    poe_enabled = Column(Boolean, default=False)
    mac_count = Column(Integer, default=0)
    suspect_cascade = Column(Boolean, default=False)   # 仅 role='user' 参与判定
    mac_count_threshold = Column(Integer, default=5)
    isolate_vlan_id = Column(Integer)              # 仅 precheck_status='pass' 时有效
    precheck_status = Column(String(10), default='unknown')   # pass/fail/unknown（V6 拆分）
    precheck_time = Column(DateTime(timezone=True), nullable=True)   # 过期需重跑
    last_poll_time = Column(DateTime(timezone=True), nullable=True)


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


# ---------- 策略：补 CHECK 约束（V4-P2-22） ----------
class BlockPolicyModel(Base):
    __tablename__ = 'block_policies'
    __table_args__ = (
        CheckConstraint(
            "(scope_type = 'global' AND switch_id IS NULL AND port_ifindex IS NULL) OR "
            "(scope_type = 'switch' AND switch_id IS NOT NULL AND port_ifindex IS NULL) OR "
            "(scope_type = 'port' AND switch_id IS NOT NULL AND port_ifindex IS NOT NULL)",
            name='ck_policy_scope'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    scope_type = Column(String(20), default='global')
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'))
    port_ifindex = Column(Integer)
    action = Column(String(20), default='alert')
    isolate_vlan_id = Column(Integer)      # 策略指定的隔离 VLAN（与预检结论比对）
    enabled = Column(Boolean, default=True)
    max_consecutive_false = Column(Integer, default=3)
    created_at = Column(DateTime(timezone=True), default=utcnow)
```

```python
# ---------- 幂等：改按 client_name 唯一（V5-P1-2） ----------
class ApiIdempotencyModel(Base):
    __tablename__ = 'api_idempotency'
    __table_args__ = (UniqueConstraint('client_name', 'idem_key', name='uq_idem'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    client_name = Column(String(64), nullable=False)   # 而非 token_id：Token 轮换不影响幂等
    idem_key = Column(String(64), nullable=False)      # approval_ticket_id / ticket_id
    request_fingerprint = Column(String(64))           # 不一致则 409
    response_status = Column(Integer)
    response_body = Column(Text)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    expires_at = Column(DateTime(timezone=True))
```

> **为什么改成 `client_name` 而不是 `token_id`（V5-P1-2）**：OA 系统在凭证轮换或多副本部署下会使用不同 Token，按 `token_id` 唯一会让同一 `approval_ticket_id` 产生多条记录，导致白名单被重复写入、`approval_ticket_id` 失去幂等意义。业务键的归属应是**调用方系统**，不是某一次签发的凭证。
>
> **并发竞态（V5-P2-3）**：两条相同请求同时到达时，靠唯一约束兜底——`INSERT ... ON CONFLICT DO NOTHING` 后回查既有记录并返回首次响应。

> §7.3 的 `CheckConstraint` 需补充导入：`from sqlalchemy import CheckConstraint`。

### 7.4 变更与新增表的参考 DDL

```sql
-- 端口（预检三列 + 级联标记）
CREATE TABLE switch_ports (
    id                    SERIAL PRIMARY KEY,
    switch_id             INTEGER NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex          INTEGER NOT NULL,
    port_name             VARCHAR(64) NOT NULL,
    description           VARCHAR(255),
    role                  VARCHAR(20) DEFAULT 'unknown',   -- 仅 'user' 可被阻断
    admin_status          VARCHAR(10) DEFAULT 'up',
    oper_status           VARCHAR(10) DEFAULT 'down',
    access_vlan           INTEGER,                        -- 由采集回写
    poe_enabled           BOOLEAN DEFAULT FALSE,
    mac_count             INTEGER DEFAULT 0,
    suspect_cascade       BOOLEAN DEFAULT FALSE,
    mac_count_threshold   INTEGER DEFAULT 5,
    isolate_vlan_id       INTEGER,          -- 仅 precheck_status='pass' 时有效
    precheck_status       VARCHAR(10) DEFAULT 'unknown',   -- pass/fail/unknown
    precheck_time         TIMESTAMPTZ,                      -- 过期需重跑
    last_poll_time        TIMESTAMPTZ,
    CONSTRAINT uq_port_ifindex UNIQUE (switch_id, port_ifindex)
);
CREATE INDEX ix_port_role ON switch_ports(role);

-- 交换机：补软删除标记与 ARP 采集方式
ALTER TABLE switches ADD COLUMN is_active    BOOLEAN DEFAULT TRUE;
ALTER TABLE switches ADD COLUMN arp_via_cli  BOOLEAN DEFAULT FALSE;

-- 端口配置快照（阻断可回滚的前提）
CREATE TABLE port_config_snapshots (
    id            SERIAL PRIMARY KEY,
    switch_id     INTEGER NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex  INTEGER NOT NULL,
    port_name     VARCHAR(64),
    access_vlan   INTEGER,          -- 下发前原 VLAN
    admin_status  VARCHAR(10),
    port_role     VARCHAR(20),
    reason        VARCHAR(64),
    consumed      BOOLEAN DEFAULT FALSE,
    created_at    TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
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
ALTER TABLE block_policies ADD CONSTRAINT ck_policy_scope CHECK (
    (scope_type = 'global' AND switch_id IS NULL AND port_ifindex IS NULL) OR
    (scope_type = 'switch' AND switch_id IS NOT NULL AND port_ifindex IS NULL) OR
    (scope_type = 'port'   AND switch_id IS NOT NULL AND port_ifindex IS NOT NULL)
);

-- 幂等记录：按 client_name 唯一（Token 轮换不影响幂等）
CREATE TABLE api_idempotency (
    id                    SERIAL PRIMARY KEY,
    client_name           VARCHAR(64) NOT NULL,
    idem_key              VARCHAR(64) NOT NULL,
    request_fingerprint   VARCHAR(64),
    response_status       INTEGER,
    response_body         TEXT,
    created_at            TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    expires_at            TIMESTAMPTZ,
    CONSTRAINT uq_idem UNIQUE (client_name, idem_key)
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
-- 1) is_active 是新列，可以 ADD COLUMN（V5 这一行是对的，保留）
ALTER TABLE switches ADD COLUMN is_active BOOLEAN DEFAULT TRUE;

-- 2) switch_id 早已存在，禁止 ADD COLUMN，改为重建外键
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

---

## 八、 对外集成接口规范

### 8.1 鉴权

- `Authorization: Bearer <token>`，token 存哈希，支持过期与 scope 限制。
- **身份不可自报**：`operator` 必须取自 Token 主体，忽略调用方传入值。
- **防重放**：`X-Timestamp`（Unix 秒，UTC）+ `X-Signature`（HMAC-SHA256 over method+path+body+timestamp），时间窗 ±5 分钟。
- **高危操作**：`policy:write`、`credential:write` 需 scope 授权并二次确认。

### 8.2 幂等

1. **幂等键只取 body 字段**（`approval_ticket_id` / `ticket_id`）。请求头 `Idempotency-Key` 仅作兼容，与 body 不一致时返回 `400`。
2. 命中记录时**直接返回首次响应体**（含原 status code），不重复执行。
3. 同一键但 `request_fingerprint` 不同 ⇒ 语义冲突，返回 `409`。
4. 记录 `expires_at` 默认 7 天，过期清理。
5. **归属按 `client_name` 而非 `token_id`**（V5-P1-2）：Token 轮换不影响幂等。
6. **并发竞态**：`INSERT ... ON CONFLICT DO NOTHING` 后回查（V5-P2-3）。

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
X-Timestamp: 1789012345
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

> `X-Timestamp: 1789012345` 对应 2026-09-10T13:12:25Z，与响应 `created_at` 自洽。MAC 入库前归一化为 `aa:bb:cc:dd:ee:ff`。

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

响应中 `operator` 由 Token 主体回填；`restored` 回显实际恢复的 VLAN（来自 `port_config_snapshots` 快照，而非当前值）。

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

**隔离 VLAN 命令差异**：`switchport access vlan N`（思科）、`port access vlan N`（华为/H3C）。trunk 口须先转 access。

**ARP 采集命令**（通道三 CLI 回退）：`show ip arp`（思科）、`display arp`（华为/H3C）。

**共识要点**：所有阻断下发均**不保存配置**，设备重启后端口自动恢复。

---

## 十、 SSH 调度器与容量规划

### 10.1 调度规则

- **按 switch_ip 哈希分片路由**到固定队列，保证同一设备任务串行。
- **per-host 分布式锁**（Redis）：同一交换机同时仅一个会话。
- **双队列隔离**：采集走 `collect`，阻断走 `enforce` 高优队列。
- **enforce 可抢占**：目标设备被采集占用时取消该采集会话转交 enforce（§2.4）。
- **超时与熔断**：连续失败 N 次熔断并指数退避；熔断期间 `miss_rounds` 不递增，`last_collect_time` 停止更新触发陈旧告警。
- **Netmiko 为同步阻塞库**：仅在 Celery worker 内使用。

### 10.2 并发度容量表（V5-P0-3 修订）

V5 只按 MAC 表轮询算 `W ≥ N×T/P`，漏掉了通道三的会话开销。V6 引入会话数 `K`：

```
W ≥ N × T × K / P
```

按 `T = 4s`、`K = 1.2`（SNMP 通道三 + 摊销项，见 §2.2）：

| 规模 N | P | K | 理论下限 W | **建议配置** | 占用率 |
|---|---|---|---|---|---|
| 20 | 60s | 1.2 | 1.6 | **2** | 80% |
| 50 | 60s | 1.2 | 4.0 | **5** | 80% |
| 200 | 90s | 1.2 | 10.7 | **17** | 63% |
| 500 | 120s | 1.2 | 20.0 | **24** | 83% |

**K 的敏感性**：若通道三全部退回 CLI（`K=2.2`，每设备每轮两次 SSH），200 台所需 W 升至 **20**，即 `K` 翻倍使并发需求接近翻倍。因此**优先启用 SNMP 采集通道三是控制成本的首要手段**。

> LLDP 与配置备份已摊销进 K（周期 30min/1h，摊销后 ≈0.02/0.01），若二者周期缩短至与轮询同频，K 需重算。

---

## 十一、 部署形态

| 容器 | 职责 | 备注 |
|---|---|---|
| nginx | 静态资源 + 反向代理 | |
| api | FastAPI | 多副本 |
| worker-collect | 采集/对账 | 副本数按 §10.2 配置 |
| worker-enforce | 阻断/解除 | 高优队列，可抢占采集 |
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
- 采集并发需求 17 worker（§10.2，`K=1.2`）。
- MAC 表轮询 90s 一轮：`device_ledger` 每轮约 3000 次 upsert → 每小时约 12 万行。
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
3. 验证 enforce 抢占采集会话是否可行（§2.4）。

> V4/V5 的 SLA 错误都源于"用单台测时延推算全网"。本项的核心是**验证规模化后的调度行为**，不是验证单台时延。

### 15.3 CLI 下发验证

对四厂商各一台（真机或模拟器）验证 `shutdown`/`no shutdown`/`port access vlan`/配置备份，确认锐捷是否需自定义驱动。

### 15.4 阻断回滚验证

下发 `isolate_vlan` 后从快照恢复原 VLAN；验证设备重启后端口自动恢复（不保存配置是否生效）。

### 15.5 拓扑还原度

开启 LLDP 统计链路还原率，覆盖 sysName 不匹配场景。

### 15.6 达梦方言验证

SQLAlchemy + DM8 dialect 跑通 CRUD、外键级联、分页、`TIMESTAMPTZ` 替代类型，**以及中文字段写入（§17）**。同时确认 `DROP CONSTRAINT IF EXISTS` 语法可用性（§7.5）。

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
| `VARCHAR(n)` | `VARCHAR(n)` | **达梦按字节计长，中文需放大 3 倍**（见 17.2） |
| `ON DELETE RESTRICT/CASCADE` | 支持 | 需实测级联行为 |
| `INDEX` | 支持 | — |
| `DROP CONSTRAINT IF EXISTS` | 待确认 | 见 §7.5，PoC §15.6 验证 |

### 17.2 中文字段字节计长（V5-P1-6）

**问题**：DM8 的 `VARCHAR(n)` 按**字节**计长，UTF-8 下一个汉字占 3 字节。V4/V5/V6 的模型中大量字段存中文，例如：

| 字段 | 现有长度 | DM8 实际可存 |
|---|---|---|
| `device_name VARCHAR(100)` | 100 | **约 33 个汉字**，超出静默截断 |
| `department VARCHAR(50)` | 50 | 约 16 个汉字 |
| `owner VARCHAR(50)` | 50 | 约 16 个汉字 |
| `description VARCHAR(255)` | 255 | 约 85 个汉字 |

**风险**：超长中文会被**静默截断**，不报错——员工姓名、部门名、设备名被截断后，台账可读性受损且难以发现。

**V6 策略**：
1. **DAO 层统一放大 3 倍**：`device_name`→300、`department`→150、`owner`→150、`description`→765、`name`→300；
2. **PG 下无副作用**（按字符计长，空间充裕即可）；
3. **超长中文字段改用 `CLOB`**：`detail`、`cmd_sent`、`content`、`response_body`、`message` 等已有 `TEXT` 字段保持 CLOB；
4. **PoC §15.6 增加中文写入回归**：验证中文姓名、部门名写入后可完整读回，长度校验按**字符数**而非字节数在应用层实施。

---

## 十八、 已知限制与遗留问题

- 所有修订**仅在文档层面完成，尚未经真机验证**，验证前提见 §十五。
- §10.2 的 `T = 4s` 与 `K = 1.2` 均为**估算值**，实测后需回填；T 或 K 显著大于当前值将使 SLA 失效。
- 端口 `role` 需人工标注。首次纳管全部为 `unknown`，即**全部不可阻断**。这是有意的安全默认，意味着"上线即具备自动阻断"不成立，二期已含人工梳理成本。
- `bind_type=port` 绑定外行为为"放行 + 告警"；若客户要求强制绑定，需另立策略项且默认关闭（§5.3）。
- DHCP 指纹仍需三期引入 SPAN 探针，届时架构不再是纯交换机侧（§十三）。
- **L2 接入交换机的 IP 归属依赖 L3 设备反查**（§4.4），若汇聚层未纳管，该部分终端将无 IP 记录。纳管范围应至少覆盖所有有 SVI 的三层设备。

---

## 十九、 V6 相对 V5 的关键取舍

1. **引入会话数 K**，把通道三、LLDP、配置备份的采集开销纳入并发度计算——修掉 V5 照搬 V4 数字的同一类错误。
2. **通道三按设备类型分层**：L2 设备无 ARP 表，IP 需从 L3 设备反查；并标注 `ip_source` 便于排查归属错误。
3. **采集健康度与终端离线彻底分离**：`miss_rounds` 仅成功采集才递增，熔断/丢弃由 `last_collect_time` 陈旧告警独立反映。
4. **预检结论拆为三列**，消除一列三义；策略与预检不一致时拒绝执行。
5. **幂等键改按 `client_name` 归属**，使凭证轮换不影响幂等语义。
6. **中文字段在达梦下按 3 倍放大**，避免静默截断——这是跨库兼容中最容易被忽略的一类静默故障。
7. **修正审计留存 DDL**：从无法执行的 `ADD COLUMN` 改为约束重建。
