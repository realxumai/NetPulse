# NetPulse 轻量级网络准入产品设计与技术方案 V5

> 本文档由 V4 审计修订而来。V5 的核心目标：修正 V4 中**对外 SLA 与调度容量算术冲突**、**白名单端口绑定语义丢失**、**隔离 VLAN 无回滚载体**、**端口护栏存在缺口**、**单端口多 MAC 误伤**五个阻断级问题，并补齐幂等载体、误判计数、在线判定、审计留存等数据模型缺口。

编号说明：V3 审计的 `P0-1~P0-4` / `P1-1~P1-7` 与 V4 审计的 `V4-P0-x` / `V4-P1-x` 含义保持不变，均已闭合。V5 新增问题使用 `V5-Pn` 命名空间。

---

## 一、 V4 → V5 修订摘要

### 1.1 阻断级问题（V4-P0）

| 编号 | V4 的问题 | V5 修订方案 |
|---|---|---|
| V4-P0-1 | §二 SLA 60–180s 与 §十串行调度、§十五 200 台规模在算术上冲突；未给并发度 | §二 改为**按设备规模分档**的 SLA；§十 补**并发度容量表**与实测耗时基准；阻断下发走独立高优队列 |
| V4-P0-2 | `whitelist_bindings` 建了表但策略引擎从未读取，绑定语义未定义 | §五 定义绑定语义（绑定外放行、仅告警）；§六 阻断链路补第四个判定分支 |
| V4-P0-3 | `isolate_vlan` 无原 VLAN 回滚载体，恢复阻断会切错 VLAN | 新增 `port_config_snapshots` 表 + `block_records.original_vlan`；确立"下发不回写、采集负责回写"单一真相原则 |
| V4-P0-4 | 新纳管端口默认 `role='unknown'`，护栏只保护 uplink/trusted，缺口极大 | 护栏改**白名单式**：仅显式标注 `role=user` 的端口可执行阻断，其余一律降级 `alert` |
| V4-P0-5 | 单端口多 MAC（下挂级联/私网/AP/话机共口）按端口阻断造成误伤 | 新增单端口 MAC 数异常检测，疑似级联端口**禁止自动阻断**，仅告警待人工确认 |

### 1.2 高风险问题（V4-P1）

| 编号 | V4 的问题 | V5 修订方案 |
|---|---|---|
| V4-P1-1 | 通道三 ARP 扫描是二层操作，只能覆盖本 VLAN | 改为从各交换机采集 ARP/MAC 表反推 IP；ARP 扫描降级为本地网段补充 |
| V4-P1-2 | 幂等键无存储载体 | 新增 `api_idempotency` 表 |
| V4-P1-3 | `Idempotency-Key` 头与 body `approval_ticket_id` 双来源 | 收敛为单一来源（body 字段），请求头仅作兼容 |
| V4-P1-4 | §8.5 用 `port_name`，与 §7.1"以 ifIndex 为准"自相矛盾 | 接口改用 `port_ifindex`；保留 `port_name` 时强制解析并校验存在性 |
| V4-P1-5 | 误判降级机制不可实现（无计数载体） | `block_records` 增加 `is_false_positive`，按 (policy, port) 维度计数 |
| V4-P1-6 | 在线/离线判定缺失（V3 遗留未闭合） | 明确"离线 = 连续 3 轮轮询未出现"，不用墙钟时间差 |
| V4-P1-7 | 采集陈旧无告警 | 新增 `last_poll_time` 超阈值告警 |
| V4-P1-8 | `lldp_neighbors` 无唯一约束、无清理策略 | 加唯一约束 + 按设备先删后插 |
| V4-P1-9 | 审计类数据误用 `ondelete CASCADE` | `config_backups`/`task_runs` 改 `RESTRICT`，设备走软删除 |
| V4-P1-10 | 未约束 history 写入时机，写入放大未定义 | 明确"history 仅在变更时写" |
| V4-P1-11 | 模型 `DateTime(timezone=True)` 与 DDL `TIMESTAMP` 不同步 | 统一为 `TIMESTAMPTZ`，`updated_at` 补 DB 触发器 |
| V4-P1-12 | 细粒度权限静默降级为三值 role | 补回 RBAC 三表（`roles`/`permissions`/`user_roles`），或记为有意缩减——V5 选择补回 |
| V4-P1-13 | §7.4 DDL 缺 7 张表 | 补齐全部 20 张表 DDL |
| V4-P1-14 | DM8 兼容说明遗漏 TEXT/CLOB、TIMESTAMPTZ | 补全类型映射表 |

### 1.3 中等问题（V4-P2）

| 编号 | V4 的问题 | V5 修订方案 |
|---|---|---|
| V4-P2-18 | linkUp Trap 触发轮询风暴 | 按端口去抖 10s + 每设备最小轮询间隔 60s；`role=uplink` 的 Trap 直接丢弃 |
| V4-P2-19 | `is_authorized` 冗余字段同步风险 | 改读时计算，字段降级为缓存快照 + 每日对账 |
| V4-P2-20 | 示例时间戳不自洽（差 30 天） | 示例统一自洽，注明 `X-Timestamp` 为 Unix 秒 UTC |
| V4-P2-21 | PoC 未覆盖多厂商 MAC 表输出解析 | **提升为 PoC 第 1 项**，按厂商列解析验证清单 |
| V4-P2-22 | `block_policies` 缺 scope 约束 | 增加 CHECK 约束 |
| V4-P2-23 | `isolate_vlan_id` 双处定义 | 明确策略指定 vs 预检结论的优先级与冲突处理 |
| V4-P2-24 | 锐捷驱动结论未标注验证状态 | §九 增加"验证状态"列，未实测标 `待 PoC 确认` |

---

## 二、 产品定位与 SLA 口径（重算）

NetPulse 是面向中小企业及分支机构的**轻量级、无 Agent、交换机侧驱动的网络准入控制**系统。

### 2.1 延迟构成的完整分解

一次"违规设备被发现并处置"的端到端耗时由五段串行构成：

```
发现延迟 = 轮询等待 + 队列等待 + SSH 采集 + 判定 + SSH 下发
         ≈ P(轮询周期) + Q(排队) + T(采集) + D(判定) + T'(下发)
```

V4 的错误在于**只用单台设备的 T 去承诺全网 SLA**。实际最坏情况取决于一轮全网采集的净空时间 `S = N × T / W`（N=设备数，W=并发 worker 数）：

```
发现延迟(最坏) ≈ P + S + T + D
```

### 2.2 分档 SLA（对外承诺以此为准）

单台设备采集耗时基准 `T = 4s`（Netmiko 建连 + 命令 + 断连，2–6s 区间取中值），PoC 实测后修订：

| 纳管规模 | 端口数 | 建议并发 W | 轮询周期 P | 全网净空 S | **发现延迟(最坏)** | 阻断下发 |
|---|---|---|---|---|---|---|
| ≤ 20 台 | ≤ 500 | 2 | 60s | ~40s | **≤ 2 分钟** | 发现后 5–15s |
| ≤ 50 台 | ≤ 1500 | 4 | 60s | ~50s | **≤ 3 分钟** | 发现后 5–15s |
| ≤ 200 台 | ≤ 5000 | 14 | 90s | ~57s | **≤ 3 分钟** | 发现后 5–15s |
| > 200 台 | — | 需 PoC 重算 | — | — | 另行评估 | — |

> **并发度是 SLA 的前提，不是运维可选项。** 上表的 W 低于该值时，实际发现延迟将按 `P + N×T/W` 线性劣化。扩容到 200 台规模需要 14 个常驻 worker，这必须在方案选型阶段就纳入成本核算。

### 2.3 阻断下发的优先级承诺

- 阻断任务走**独立高优 Celery 队列**，不与采集任务同队列排队，避免采集积压饿死阻断。
- 采集任务队列设**有界长度**，超限时丢弃低优先级设备本轮采集（下一轮补采），保证队列始终可排空。
- 对已产生 `unauthorized` 事件的设备，其所在交换机的下一次采集**插队**。

### 2.4 口径声明

V4 曾表述"分钟级发现 + 秒级处置"，方向正确但粒度错误——它把单设备延迟误当成全网延迟。V5 改为**按规模分档**，且每档都写明其成立所需的并发前提。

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

**并发度是架构参数**：worker 副本数按 §二 表格配置，不得低于该值。

### 3.2 Trap Listener
UDP 162。容器需 `NET_BIND_SERVICE` 或 host network。部分交换机 Trap 目的端口不可改，需在设计期确认（已列入 §十五 PoC）。

### 3.3 Trap 洪峰抑制（V4-P2-18 修订）
linkUp/linkDown 在 STP 收敛、核心上联口震荡时会成片产生，若每个 Trap 都触发一次全表采集将形成任务风暴。抑制策略：

1. **按端口去抖**：同一 `(switch_id, port_ifindex)` 在 10s 窗口内的多个 Trap 合并为一次采集；
2. **最小轮询间隔**：任何触发源导致的采集，同一设备距上次采集不得短于 60s（linkUp 也不例外）；
3. **上行口丢弃**：`role` 为 `uplink` 的端口产生的 Trap 不触发采集；
4. **队列有界**：采集队列设最大长度，超限丢弃低优先级设备本轮采集并计数告警。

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
- 周期按 §二 分档配置。
- 命令：`show mac address-table`（思科 IOS/IOS-XE/NX-OS）、`display mac-address`（华为 VRP / H3C Comware）、锐捷 RGOS 待 PoC 确认。
- **解析是检测链路的地基**，多厂商输出格式差异见 §十五 PoC 第 1 项。
- 产出新增 / 迁移 / 消失三类变更。**仅在变更时写 `device_location_history`**，每轮只 update 台账（见 §十五）。

### 4.4 通道三：跨网段 IP 采集与对账（V4-P1-1 修订）

**V4 的错误**：ARP 扫描是二层操作，只能覆盖 NetPulse 主机所在 VLAN。真实企业网是多 VLAN 的，V4 的通道三实际上无法填满 IP、也无法发现跨网段冲突。

**V5 方案**：以交换机侧数据为准——
1. **主手段**：从各纳管交换机采集 ARP/MAC 表（SNMP `ipNetToMediaPhysAddress`，或 CLI `display arp`），反推 `mac → ip` 映射，天然覆盖所有纳管网段；
2. **补充手段**：ARP 扫描仅用于 NetPulse 主机**所在本地网段**，用于填补交换机 ARP 表因老化而缺失的条目。

这样通道三复用已有的 SSH/SNMP 通道，不引入新的部署依赖。

### 4.5 在线/离线判定（V4-P1-6 修订）

**离线 = 连续 3 轮轮询未出现该 MAC**，不使用 `last_seen` 与当前时间的墙钟差。

理由：单台设备一次 SSH 超时或熔断退避就会造成数分钟空窗，墙钟差会把采集失败误判成设备离线，从而产生大量假离线事件与无意义告警。轮次计数能天然容忍单轮失败。

---

## 五、 阻断模型

### 5.1 端口角色与白名单式护栏（V4-P0-4 修订）

`switch_ports.role` 取值：`uplink / trusted / user / phone / ap / unknown`。

**V4 的护栏缺陷**：只保护 `uplink` 与 `trusted`，而新纳管端口默认 `role='unknown'`。现实中用户接入端口首次纳管时都是 `unknown` 且数量占绝大多数，其中混有未标注的上行口与级联口——护栏在最需要它的时刻失效。

**V5 改为白名单式（deny-by-default 收紧）**：

| role | 可否执行 `shutdown` / `isolate_vlan` |
|---|---|
| `user` | ✅ 可（且需策略显式放开） |
| `uplink` / `trusted` | ❌ 永不 |
| `phone` / `ap` | ❌ 永不（承载 PoE 与话机，关断影响面大） |
| `unknown` | ❌ 永不，**降级为 `alert`** |

即：**只有显式标注为 `user` 的端口才可能被阻断**。不确定时不阻断。新纳管端口在人工确认前一律 `unknown`，这是安全默认。

### 5.2 动作分级

1. `alert`：仅告警（**上线默认**）
2. `isolate_vlan`：切隔离 VLAN（需预检通过，见 5.4）
3. `shutdown`：关闭端口（最激进）

`shutdown` **不下发保存命令**（不 `write memory` / 不 `save`），设备重启后端口自动恢复，作为最后一道兜底。

### 5.3 白名单绑定语义（V4-P0-2 修订）

**V4 的问题**：`whitelist_bindings` 建了表，但策略引擎从未读取，绑定语义也未定义——`bind_type=port` 与 `bind_type=global` 在运行时行为完全一致，功能形同虚设。

**V5 定义**：

| 白名单类型 | MAC 出现在绑定端口 | MAC 出现在其他端口 |
|---|---|---|
| `bind_type=global` | 放行 | 放行 |
| `bind_type=port` | 放行 | **放行但记 `binding_violation` 事件并告警，不阻断** |

设计取舍：绑定外**不阻断**。理由是便携设备跨工位接入是常态，绑定更多是资产管理诉求而非安全诉求；若绑定外即阻断，误伤率会高到无法运营。若后续确需强制绑定，应作为独立策略项并默认关闭。

### 5.4 单端口多 MAC 保护（V4-P0-5 修订）

接入侧常见一个端口挂多个 MAC：下挂非网管小交换机、无线 AP、私有 VLAN、promiscuous 端口、IP 电话 + PC 共口。这类端口上出现一个未授权 MAC，若按端口 `shutdown` 会**连带切断该端口下所有合法设备**。

**V5 规则**：
1. 检测引擎统计每个端口的 MAC 数，超过阈值 `PORT_MAC_THRESHOLD`（默认 5）标记该端口为 `suspect_cascade`；
2. `suspect_cascade` 端口上的未授权 MAC **只告警、禁止自动阻断**，需人工确认；
3. 阈值可按端口覆盖配置（如话机端口设为 3）。

### 5.5 隔离 VLAN 预检（V4-P2-23 修订）

`isolate_vlan` 执行前预检两项：交换机上存在该 VLAN、上行 trunk 已放行。预检结论存 `switch_ports.isolate_vlan_id`（该列存的是**预检结论**）；策略指定的 VLAN 存 `block_policies.isolate_vlan_id`。**两者冲突或预检不通过时拒绝执行**并降级为 `alert`，策略值优先、预检为一票否决。

### 5.6 配置快照与回滚（V4-P0-3 修订）

**V4 的问题**：§8.5 承诺"恢复 VLAN"，但全库无字段保存隔离前的 access VLAN；`switch_ports.access_vlan` 是实时镜像，下发后若回写则恢复时取不到原值，不回写则与设备状态长期不一致。

**V5 方案**：
1. 任何阻断类下发**前**，先快照该端口配置到 `port_config_snapshots`（`access_vlan`、`admin_status`、`port_role` 等）；
2. `block_records` 增加 `original_vlan` 冗余记录隔离前 VLAN，便于直接回滚；
3. **确立单一真相原则**：下发给设备的变更**不回写** `switch_ports` 的配置列，一律由采集轮询回写。

### 5.7 误判保护

`block_records.is_false_positive` 标记误判，按 `(policy_id, port)` 维度累计；连续达到 `max_consecutive_false`（默认 3）自动将该策略对该端口降级为 `alert` 并告警；提供全量回滚。

---

## 六、 核心时序图

### 6.1 检测链路（三通道冗余）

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
    SCH->>SW: show mac address-table
    SW-->>SCH: MAC 列表（需多厂商解析适配）
    SCH-->>ENG: 归一化后的 MAC 变更集

    ENG->>ENG: 统计每端口 MAC 数，标记 suspect_cascade
    ENG->>DB: update device_ledger（每轮）/ 仅变更时 insert history
    alt 出现未授权 MAC
        ENG->>DB: insert detection_events
        ENG->>MQ: 投递 enforce_task（高优队列）
    end

    Note over ENG,DB: 通道三：交换机 ARP/MAC 表反推 IP（跨 VLAN）
    MQ->>SCH: 采集 ARP 表
    SCH-->>DB: 回填 ip_address，检测 IP-MAC 冲突
```

### 6.2 阻断链路（白名单式护栏 + 绑定语义）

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

    alt role 非 user（含 uplink/trusted/phone/ap/unknown）
        POL->>DB: 记录 skipped_protected，降级 alert
    else 端口标记 suspect_cascade（单端口 MAC 数超阈值）
        POL->>DB: 记录 skipped_cascade，降级 alert，仅告警
    else 白名单命中且绑定匹配
        POL-->>ENG: allow
    else 白名单命中但 bind_type=port 且端口不在绑定内
        POL->>DB: 记 binding_violation 事件
        POL-->>ENG: allow（不阻断，仅告警）
    else 普通 user 端口且未授权
        POL->>POL: 查连续误判数，达阈值则降级 alert
        alt 动作非 alert
            POL->>SNAP: 下发前快照 access_vlan / admin_status
            POL->>SCH: 排队下发（enforce 高优队列）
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
    AUTH->>DB: 查 api_idempotency(ticket_id) 命中则返回首次结果
    AUTH->>DB: 校验 port_ifindex 存在性
    API->>SNAP: 读取下发前快照
    SNAP-->>API: original_vlan / admin_status
    API->>SCH: 排队下发 no shutdown / 恢复 VLAN（高优队列）
    SCH->>DEV: 恢复端口
    DEV-->>SCH: 结果
    SCH-->>API: 结果
    API->>DB: 写 audit_logs（操作人取自 Token）+ 更新幂等记录
    API-->>ITSM: 回执
```

---

## 七、 数据模型

### 7.1 设计约束

- **MAC 归一化**：所有入口（手工录入、批量导入、OA 接口、采集）统一转为小写冒号分隔 `aa:bb:cc:dd:ee:ff`，入库前正则校验并归一化。
- **端口标识**：同时保存 `port_ifindex`（定位用）与 `port_name`（展示用），阻断与绑定均以 ifIndex 为准。
- **时间**：统一 `TIMESTAMPTZ` 存储 UTC（V4-P1-11 修订：模型与 DDL 曾不一致），`updated_at` 补 DB 侧触发器保证绕过 ORM 的更新也能刷新。
- **数据库兼容**：仅使用标准 SQLAlchemy 类型，禁用 PG 独有类型（JSONB/UUID/数组），以兼容达梦 DM8。类型映射见 §十七。
- **审计留存**：审计与历史类表**禁止** `ON DELETE CASCADE`（V4-P1-9 修订），设备删除走软删除。
- **写入时机**：`device_location_history` **仅在新增/迁移/消失时写入**（V4-P1-10 修订）。

### 7.2 表清单（20 张）

**核心资产**：`switches`、`switch_ports`、`whitelist_bindings`、`port_config_snapshots`
**白名单与台账**：`whitelists`、`device_ledger`、`device_location_history`
**检测与阻断**：`detection_events`、`block_policies`、`block_records`
**拓扑**：`lldp_neighbors`
**权限与鉴权**：`users`、`roles`、`permissions`、`user_roles`、`api_tokens`、`api_idempotency`
**运维与审计**：`audit_logs`、`config_backups`、`alert_channels`、`task_runs`

> V4-P1-12 修订：V3 承诺的"细粒度权限分配"在 V4 中被静默降级为 `users.role` 三值。V5 补回 `roles`/`permissions`/`user_roles` 三表实现 RBAC。

### 7.3 关键模型变更（相对 V4）

```python
# ---------- 端口：白名单式护栏 + 级联疑似标记（V4-P0-4/P0-5） ----------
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
    mac_count = Column(Integer, default=0)                 # V5 新增
    suspect_cascade = Column(Boolean, default=False)       # V5 新增：疑似下挂交换机
    mac_count_threshold = Column(Integer, default=5)       # V5 新增
    isolate_vlan_id = Column(Integer)                # 存"预检结论"，见 §5.5
    last_poll_time = Column(DateTime(timezone=True), nullable=True)


# ---------- 端口配置快照：阻断可回滚的前提（V4-P0-3） ----------
class PortConfigSnapshotModel(Base):
    __tablename__ = 'port_config_snapshots'
    __table_args__ = (Index('ix_snapshot_port_time', 'switch_id', 'port_ifindex', 'created_at'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    port_name = Column(String(64))
    access_vlan = Column(Integer)          # 下发前的原 VLAN
    admin_status = Column(String(10))
    port_role = Column(String(20))
    reason = Column(String(64))            # trigger_block / manual_change
    consumed = Column(Boolean, default=False)   # 回滚后标记已消费
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ---------- 阻断记录：补误判标记与原 VLAN（V4-P1-5 / V4-P0-3） ----------
class BlockRecordModel(Base):
    __tablename__ = 'block_records'
    __table_args__ = (Index('ix_block_time', 'created_at'),
                      Index('ix_block_port', 'switch_id', 'port_ifindex')),
    id = Column(Integer, primary_key=True, autoincrement=True)
    policy_id = Column(Integer, ForeignKey('block_policies.id', ondelete='SET NULL'))
    mac_address = Column(String(17))
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    port_ifindex = Column(Integer)
    port_name = Column(String(64))
    action_taken = Column(String(20))
    cmd_sent = Column(Text)                        # 审计：实际下发命令
    original_vlan = Column(Integer)                # V5 新增：隔离前 VLAN
    snapshot_id = Column(Integer, ForeignKey('port_config_snapshots.id', ondelete='SET NULL'))
    result = Column(String(20))
    # success / failed / skipped_protected / skipped_cascade / skipped_false_positive
    is_false_positive = Column(Boolean, default=False)   # V5 新增：误判计数载体
    operator = Column(String(50))                  # system 或操作人（取自 Token）
    ticket_id = Column(String(64))
    released = Column(Boolean, default=False)
    released_by = Column(String(50))
    released_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), default=utcnow)
```

```python
# ---------- 幂等记录：V4 承诺幂等但无存储载体（V4-P1-2） ----------
class ApiIdempotencyModel(Base):
    __tablename__ = 'api_idempotency'
    __table_args__ = (UniqueConstraint('token_id', 'idem_key', name='uq_idem'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    token_id = Column(Integer, ForeignKey('api_tokens.id', ondelete='CASCADE'), nullable=False)
    idem_key = Column(String(64), nullable=False)   # approval_ticket_id / ticket_id
    request_fingerprint = Column(String(64))         # 请求体哈希，不一致则 409
    response_status = Column(Integer)
    response_body = Column(Text)                     # 首次响应留档
    created_at = Column(DateTime(timezone=True), default=utcnow)
    expires_at = Column(DateTime(timezone=True))     # 过期后可清理


# ---------- RBAC：补回 V3 承诺的细粒度权限（V4-P1-12） ----------
class RoleModel(Base):
    __tablename__ = 'roles'
    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(32), nullable=False, unique=True)   # admin/operator/viewer/auditor
    name = Column(String(64), nullable=False)
    description = Column(String(255))

class PermissionModel(Base):
    __tablename__ = 'permissions'
    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(64), nullable=False, unique=True)   # whitelist:write / policy:write
    name = Column(String(64), nullable=False)
    # 高危权限（如 policy:write / credential:write）需二次确认，V5 §十八

class UserRoleModel(Base):
    __tablename__ = 'user_roles'
    __table_args__ = (UniqueConstraint('user_id', 'role_id', name='uq_user_role'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    role_id = Column(Integer, ForeignKey('roles.id', ondelete='CASCADE'), nullable=False)

class RolePermissionModel(Base):
    __tablename__ = 'role_permissions'
    __table_args__ = (UniqueConstraint('role_id', 'permission_id', name='uq_role_perm'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    role_id = Column(Integer, ForeignKey('roles.id', ondelete='CASCADE'), nullable=False)
    permission_id = Column(Integer, ForeignKey('permissions.id', ondelete='CASCADE'), nullable=False)
```

```python
# ---------- LLDP 邻居：唯一约束 + 清理策略（V4-P1-8） ----------
class LldpNeighborModel(Base):
    __tablename__ = 'lldp_neighbors'
    __table_args__ = (
        UniqueConstraint('switch_id', 'local_port_ifindex', 'remote_chassis_id',
                         name='uq_lldp_neighbor'),
        Index('ix_lldp_switch_time', 'switch_id', 'collected_at'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    local_port_ifindex = Column(Integer)
    remote_sys_name = Column(String(100))
    remote_chassis_id = Column(String(100))
    remote_port_desc = Column(String(100))
    matched_switch_id = Column(Integer)   # sysName→IP 多级匹配结果，NULL 表示孤儿
    collected_at = Column(DateTime(timezone=True), default=utcnow)
    # 采集策略：按 switch_id 先删后插，避免重复膨胀（V4-P1-8）
```

```python
# ---------- 台账：授权状态改读时计算（V4-P2-19） ----------
class DeviceLedgerModel(Base):
    __tablename__ = 'device_ledger'
    __table_args__ = (Index('ix_device_last_seen', 'last_seen'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17), nullable=False, unique=True)
    ip_address = Column(String(50), index=True)
    hostname = Column(String(100))
    vendor_oui = Column(String(100))
    device_type = Column(String(50))
    fingerprint = Column(String(100))
    department = Column(String(50))
    owner = Column(String(50))
    current_switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    current_port_ifindex = Column(Integer)
    current_port_name = Column(String(64))
    status = Column(String(20), default='online')      # online/offline，见 §4.5
    miss_rounds = Column(Integer, default=0)           # V5 新增：连续未出现轮次，离线判定用
    is_authorized = Column(Boolean, default=False)     # 缓存快照，判定以读时联查白名单为准
    first_seen = Column(DateTime(timezone=True), default=utcnow)
    last_seen = Column(DateTime(timezone=True), default=utcnow)
```

### 7.4 变更与新增表的参考 DDL

```sql
-- 端口（护栏 + 级联疑似标记）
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
    isolate_vlan_id       INTEGER,
    last_poll_time        TIMESTAMPTZ,
    CONSTRAINT uq_port_ifindex UNIQUE (switch_id, port_ifindex)
);
CREATE INDEX ix_port_role ON switch_ports(role);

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

-- 阻断记录（补误判标记与原 VLAN）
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

-- 幂等记录
CREATE TABLE api_idempotency (
    id                    SERIAL PRIMARY KEY,
    token_id              INTEGER NOT NULL REFERENCES api_tokens(id) ON DELETE CASCADE,
    idem_key              VARCHAR(64) NOT NULL,
    request_fingerprint   VARCHAR(64),
    response_status       INTEGER,
    response_body         TEXT,
    created_at            TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    expires_at            TIMESTAMPTZ,
    CONSTRAINT uq_idem UNIQUE (token_id, idem_key)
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

### 7.5 审计留存修正（V4-P1-9）

`config_backups` 与 `task_runs` 在 V4 中为 `ON DELETE CASCADE`，删除设备会连带抹掉其配置备份与任务执行痕迹——与"高危操作全量审计"的要求冲突。V5 修订：

```sql
-- 设备改为软删除，删除交换机时 is_active=FALSE 而非物理删除
ALTER TABLE switches       ADD COLUMN is_active BOOLEAN DEFAULT TRUE;
ALTER TABLE config_backups ADD COLUMN switch_id INTEGER REFERENCES switches(id) ON DELETE RESTRICT;
ALTER TABLE task_runs      ADD COLUMN switch_id INTEGER REFERENCES switches(id) ON DELETE RESTRICT;

CREATE TABLE switches_deleted_log (   -- 删除动作本身留痕
    id          SERIAL PRIMARY KEY,
    switch_id   INTEGER,
    switch_name VARCHAR(100),
    operator    VARCHAR(50),
    reason      VARCHAR(255),
    deleted_at  TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);
```

---

## 八、 对外集成接口规范

### 8.1 鉴权

- `Authorization: Bearer <token>`，token 存哈希（`api_tokens.token_hash`），支持过期与 scope 限制。
- **身份不可自报**：`operator` 必须取自 Token 主体，忽略调用方传入值。
- **防重放**：`X-Timestamp`（Unix 秒，UTC）+ `X-Signature`（HMAC-SHA256 over method+path+body+timestamp），时间窗 ±5 分钟。
- **高危操作**：`policy:write`、`credential:write` 需 scope 授权并二次确认。

### 8.2 幂等（V4-P1-2 / V4-P1-3 修订）

**V4 的两个问题**：幂等只有口头承诺而无存储载体；`Idempotency-Key` 请求头与 body 内 `approval_ticket_id` 双来源，冲突时以谁为准未定义。

**V5 规则**：
1. **幂等键只取 body 字段**（`approval_ticket_id` / `ticket_id`）。请求头 `Idempotency-Key` 仅作兼容，若同时提供且与 body 不一致，返回 `400`。
2. 命中 `api_idempotency` 记录时，**直接返回首次响应体**（含原 status code），不重复执行。
3. 同一幂等键但 `request_fingerprint`（请求体哈希）不同 ⇒ 语义冲突，返回 `409`。
4. 记录设 `expires_at`（默认 7 天），过期后清理。

### 8.3 接口清单

| 方法 | 路径 | 幂等键 | 端口定位方式 |
|---|---|---|---|
| POST | `/api/v1/external/whitelists` | `approval_ticket_id` | — |
| PUT | `/api/v1/external/whitelists/{mac}/status` | `approval_ticket_id` | — |
| GET | `/api/v1/external/devices/{mac}` | — | — |
| POST | `/api/v1/external/ports/unblock` | `ticket_id` | **`port_ifindex`（V5 修订）** |

### 8.4 端口定位：ifIndex 为准（V4-P1-4 修订）

V4 的 unblock 示例传 `port_name`，与"阻断与绑定均以 ifIndex 为准"自相矛盾，且厂商重命名后必然切错口。

**V5 规则**：
- 接口主参数为 `port_ifindex`（整数）。
- 为兼容存量调用方保留 `port_name`，但**服务端必须解析为 ifIndex 并校验存在性**，解析不到直接返回 `404`，**严禁猜测或按名称模糊匹配**。
- 响应回显解析结果（`port_ifindex` + `port_name`），便于调用方核对。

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

> 示例中 `X-Timestamp: 1789012345` 对应 2026-09-10T13:12:25Z；下方响应的 `created_at` 与之保持自洽（V4-P2-20 修订：V4 示例的请求与响应时间相差约 30 天）。
>
> MAC 入库前归一化为 `aa:bb:cc:dd:ee:ff`；`bind_type=port` 时通过 `bindings[]` 传 `switch_ip` + `port_ifindex`（或 `port_name`，服务端解析），写入 `whitelist_bindings`。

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

### 8.6 示例：设备停用/退库

```http
PUT /api/v1/external/whitelists/aa:bb:cc:dd:ee:ff/status HTTP/1.1
Authorization: Bearer <token>
X-Timestamp: 1789012345
X-Signature: <hmac-sha256>

{
  "action": "suspend",
  "reason": "员工离职，设备收回退库",
  "approval_ticket_id": "OA-2026-109923"
}
```

### 8.7 示例：解除端口阻断

```json
POST /api/v1/external/ports/unblock
{
  "switch_ip": "192.168.1.254",
  "port_ifindex": 5,
  "port_name": "GigabitEthernet0/5",
  "ticket_id": "IT-2026-8831"
}
```

响应中 `operator` 由 Token 主体回填，忽略调用方传入值；`restored` 字段回显实际恢复的 VLAN（来自 `port_config_snapshots` 快照，而非当前值）。

---

## 九、 多厂商适配矩阵

| 厂商 | Netmiko 驱动 | MAC 表查询 | 阻断命令 | 分页处理 | 验证状态 |
|---|---|---|---|---|---|
| 思科 IOS/IOS-XE | 内置 | `show mac address-table` | `int X / shutdown` | `terminal length 0` | 待 PoC |
| 思科 NX-OS | 内置 | `show mac address-table` | `int X / shutdown` | `terminal length 0` | 待 PoC |
| 华为 VRP | 内置 | `display mac-address` | `int X / shutdown` | `screen-length 0 temporary` | 待 PoC |
| H3C Comware | 内置 | `display mac-address` | `int X / shutdown` | `screen-length 0 disable` | 待 PoC |
| 锐捷 RGOS | 可能需自定义驱动 | `show mac-address-table` | `int X / shutdown` | `terminal length 0` | **待 PoC 确认** |

> V4-P2-24 修订：锐捷驱动是否为 Netmiko 内置、以及上表命令是否准确，**均未经实测**。本表是设计假设而非结论，验证责任在 §十五 PoC 第 1、2 项。

**隔离 VLAN 命令差异**：`switchport access vlan N`（思科）、`port access vlan N`（华为/H3C）。trunk 口不可直接改 VLAN，须先转 access。

**共识要点**：所有阻断下发均**不保存配置**（不 `write memory` / 不 `save`），设备重启后端口自动恢复。

---

## 十、 SSH 调度器与容量规划

### 10.1 调度规则

- **按 switch_ip 哈希分片路由**到固定队列，保证同一设备任务串行。
- **per-host 分布式锁**（Redis）：同一交换机同时仅一个会话。
- **双队列隔离**：采集走 `collect` 队列，阻断走 `enforce` 高优队列，互不排队。
- **超时与熔断**：单设备连续失败 N 次熔断，指数退避；熔断期间该设备采集标记为陈旧并告警（§4.5 / 陈旧告警）。
- **Netmiko 为同步阻塞库**：仅在 Celery worker 内使用，FastAPI async 路径须经 `run_in_executor`。

### 10.2 并发度容量表（V4-P0-1 核心修订）

单台采集耗时基准 `T = 4s`。维持轮询周期 P 所需并发：`W ≥ N × T / P`。

| 规模 N | P | 理论下限 W | **建议配置** | worker 理论占用率 |
|---|---|---|---|---|
| 20 | 60s | 1.4 | 2 | 67% |
| 50 | 60s | 3.3 | 4 | 83% |
| 200 | 90s | 8.9 | **14** | 63% |
| 500 | 120s | 16.7 | 24 | 69% |

> 200 台需 **14 个常驻 worker**。这必须在方案选型与成本核算阶段确认，不能等到部署时才发现。若并发低于建议值，发现延迟按 `P + N×T/W` 线性劣化，§二 的分档 SLA 同时失效。

---

## 十一、 部署形态

| 容器 | 职责 | 备注 |
|---|---|---|
| nginx | 静态资源 + 反向代理 | |
| api | FastAPI | 多副本 |
| worker-collect | 采集/对账 | 副本数按 §10.2 配置 |
| worker-enforce | 阻断/解除 | 高优队列，副本数可少 |
| beat | 定时调度 | **单实例**（否则任务重复） |
| trap-listener | UDP 162 | 需 `NET_BIND_SERVICE` 或 host network |

**主密钥管理**：`APP_MASTER_KEY` 经环境变量/Docker Secret 注入，用于 Fernet 加密 SNMP community、SSH 口令与 HMAC 签名密钥；密钥轮换需支持双密钥并存过渡。

---

## 十二、 拓扑采集说明

LLDP 拓扑定位为**尽力而为**，不保证 100% 还原：
- 需对端设备也开启 LLDP 并回应；下行终端不回邻居，故拓扑只覆盖设备间链路。
- 设备识别采用多级匹配：`sysName` → SNMP 反查 → IP，未匹配的标记为**孤儿链路**，图中以虚线 + 低置信度展示。
- 节点标注"采集时间"，避免展示过期数据。
- Vis-network 自带物理布局在大规模下性能与效果均不足，建议外接 `dagre`/`elkjs` 预计算坐标。
- 采集策略：按 `switch_id` **先删后插**（V4-P1-8），配合唯一约束防止重复膨胀。

---

## 十三、 分期路线与工作量

| 阶段 | 周期(2–3人) | 交付内容 |
|---|---|---|
| **P0 验证** | 1–2 周 | §十五 PoC 清单 |
| **一期 MVP** | 6–8 周 | 交换机纳管、端口发现（含角色标注）、MAC 表轮询、台账、白名单、告警（**仅 alert 不阻断**）、日志审计、对外只读接口 |
| **二期阻断** | 5–7 周 | 策略引擎、配置快照与回滚、隔离 VLAN/`shutdown`、手动解除阻断、SSH 调度器与双队列、预检、误判保护 |
| **三期增强** | 4–6 周 | 终端指纹、MAC 轨迹、IP-MAC 对账、拓扑图、SPAN 探针（DHCP 指纹） |
| **四期适配** | 3–4 周 | 达梦 DM8 适配与回归 |

> 二期较 V4 预估多 1–2 周，因新增配置快照、级联端口保护、幂等存储与 RBAC 三表。
> 上述周期**前提是 P0 验证全部通过**；若锐捷需自研驱动或测试床不可得，需追加 2–3 周。

---

## 十四、 容量与归档

以 200 交换机 / 5000 端口 / 3000 终端估算：
- 采集并发需求 14 worker（§10.2）。
- MAC 表轮询 90s 一轮：`device_ledger` 每轮约 3000 次 upsert → 每小时约 12 万行。
- **`device_location_history` 仅在变更时写入**（V4-P1-10）：稳态下每小时约数百至数千行，不会随轮次线性增长。这是 V4 未约束、实际最易失控的一张表。
- `detection_events`、`audit_logs`、`device_location_history`、`api_idempotency` 需按月分区 + 定期归档。
- 阻断下发为事件驱动低频操作，非瓶颈。

---

## 十五、 开工前 PoC 清单（最高优先级）

### 15.1 MAC 表输出解析（V4-P2-21 修订：提升为第 1 项）

**这是检测链路的地基，优先级高于 CLI 下发。** 解析不过则三通道模型的主通道直接失效，方案退回 V4 状态。

按厂商逐项验证输出格式变体：
- **华为 VRP**：`display mac-address` 有多种格式（brief / 带 VLAN / 带接口），部分条目**不携带接口字段**，需回退到 `display mac-address vlan N` 或改用 SNMP `dot1dTpFdbTable`。
- **H3C Comware**：MAC 类型字段（dynamic/static/dynamic-blackhole）需过滤，只取 dynamic。
- **思科 IOS**：`show mac address-table` 输出含 `Vlan/Mac Address/Type/Ports`，注意多接口条目（MAC 出现在多个端口 = 漂移）。
- **锐捷 RGOS**：命令与输出格式待确认。
- 通用项：分页截断、空表、超长表（>5000 条）性能、非法 MAC 格式跳过。

### 15.2 检测延迟与并发度实测

实测单台采集耗时 `T`，代入 §10.2 验证各规模档的并发需求与 §二 分档 SLA 是否成立。**必须按全网规模测，不能只测单台**——V4 的 SLA 错误正源于此。

### 15.3 CLI 下发验证

对思科/华为/H3C/锐捷各一台真机（或模拟器）验证 `shutdown`、`no shutdown`、`port access vlan`、配置备份（分页处理），确认锐捷是否需要自定义驱动（§九 验证状态列）。

### 15.4 阻断回滚验证

下发 `isolate_vlan` 后，从 `port_config_snapshots` 快照恢复原 VLAN，验证端口可正常通信；验证设备重启后端口自动恢复（不保存配置是否生效）。

### 15.5 拓扑还原度

开启 LLDP 后统计真实链路还原率，覆盖 sysName 不匹配场景。

### 15.6 达梦方言验证

SQLAlchemy + DM8 dialect 跑通核心 CRUD、外键级联、`TIMESTAMPTZ` 替代类型与分页。

测试床建议：containerlab / CML（思科）、HCL（H3C）、少量真机。

---

## 十六、 安全与合规

- **凭证**：SSH 口令、SNMP community、HMAC 签名密钥一律加密存储；严禁明文落库。
- **日志脱敏**：报文、命令日志中的口令与密钥字段强制脱敏。
- **个人信息合规**：终端台账含员工姓名、IP、MAC、接入轨迹，属个人信息，需最小化采集、访问控制与保留期限说明（《个人信息保护法》）。可将等保 2.0 访问控制项作为产品卖点。
- **越权防护**：所有写操作身份取自 Token；`policy:write`、`credential:write` 等高危权限需 RBAC 授权 + 二次确认 + 全量审计。
- **审计不可删**：设备删除走软删除并留痕（§7.5），防止通过删设备抹掉操作痕迹。

---

## 十七、 达梦 DM8 兼容说明

V4 的兼容说明只覆盖了 `SERIAL` 与 `BOOLEAN`，遗漏了 `TEXT` 与带时区时间戳（V4-P1-14 修订）。完整映射：

| PostgreSQL | 达梦 DM8 | 说明 |
|---|---|---|
| `SERIAL` | `BIGINT IDENTITY(1,1)` | 自增列 |
| `BOOLEAN` | `BIT` 或 `TINYINT` | DM8 无原生布尔 |
| `TEXT` | `CLOB` | 大字段 |
| `TIMESTAMPTZ` | `TIMESTAMP` + 应用层统一 UTC | **DM8 无带时区类型**，须由应用层保证 UTC 语义 |
| `VARCHAR(n)` | `VARCHAR(n)` | 一致，注意达梦按字节计长 |
| `ON DELETE RESTRICT/CASCADE` | 支持 | 需实测级联行为 |
| `INDEX` | 支持 | — |
| 分页 `LIMIT/OFFSET` | 有限支持 | 建议改用 `ROW_NUMBER()` 统一写法 |

**约束**：DAO/Dialect 层收敛全部差异，业务 SQL 保持标准语法。达梦适配列为独立里程碑（§十三 四期），需完整回归 CRUD、外键级联、分页与时间语义。

---

## 十八、 已知限制与遗留问题（如实记录）

- 四个 P0 与五个 V4-P0 的修订**目前仅在文档层面完成，尚未经真机验证**。验证前提见 §十五。
- §二 分档 SLA 与 §10.2 并发度表**依赖实测基准 `T = 4s`**，该值尚未实测。T 显著大于 4s 将使所有档次 SLA 失效。
- 端口 `role` 需人工标注。首次纳管时全部为 `unknown`，即**全部不可阻断**。这是有意的安全默认，但意味着"上线即具备自动阻断能力"不成立，需要一次人工梳理成本，二期周期估算已含此项。
- `bind_type=port` 的绑定外行为为"放行 + 告警"，若客户要求强制绑定，需另立策略项且默认关闭（§5.3）。
- DHCP 指纹仍需三期引入 SPAN 探针，届时架构不再是纯交换机侧（§13）。

---

## 十九、 V5 相对 V4 的关键取舍

1. **SLA 从单一数字改为按规模分档**，并公开其并发前提——宁可承诺得保守而可兑现，不承诺做不到的"分钟级"。
2. **护栏从黑名单改白名单**：仅 `role=user` 可阻断，`unknown` 默认不阻断。把"不确定"映射到"不动作"，而非"按普通口处理"。
3. **绑定语义补全并明确"绑定外不阻断"**，承认便携设备跨工位接入是常态。
4. **新增配置快照机制**，让"恢复 VLAN"从口号变成有据可依的操作。
5. **级联端口自动识别并禁止自动阻断**，把边缘侧误伤纳入保护范围。
6. **通道三从 ARP 扫描改为交换机侧采集**，解决 V4 在多 VLAN 环境下根本无法工作的硬伤。
7. **补齐幂等存储、RBAC、误判计数、审计留存**四处载体缺口，使 V4 的安全承诺具备可实现的数据基础。
