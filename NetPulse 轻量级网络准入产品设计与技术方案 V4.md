# NetPulse 轻量级网络准入产品设计与技术方案 V4

> 本文档由 V3 方案审计修订而来，核心目标：补齐 V3 中"功能点已定义但数据采集通道缺失"的问题，并解决检测实时性、阻断误伤、数据模型不足三大阻断性缺陷。

---

## 一、 V3 → V4 修订摘要

| 编号 | V3 存在的问题 | V4 修订方案 |
|---|---|---|
| P0-1 | 依赖 SNMP Trap 做"实时非法接入"监听，但标准 MIB 无此事件，且 UDP 会丢包 | 三通道检测模型：linkUp Trap（近实时）+ MAC 表轮询（兜底）+ 网段扫描（补充）。SLA 明确为分钟级 |
| P0-2 | 阻断动作可能关闭级联口/上行口，导致全网中断 | 新增 `switch_ports.role` 与策略引擎硬约束；阻断三级降级；默认仅告警 |
| P0-3 | "DHCP 指纹识别"无数据采集通道 | 一期仅保留 OUI + 主动指纹；DHCP 指纹降级至二期（需 SPAN 探针） |
| P0-4 | 数据模型仅 3 张表，远不足以支撑功能；MAC 唯一约束与端口绑定冲突；端口未存 ifIndex；MAC 未归一化 | 补齐至 16 张表；绑定关系独立成表；端口双存 ifIndex/ifName；MAC 入口统一归一化 |
| P1-1 | 多厂商 CLI 适配工作量被低估 | 给出适配矩阵与协议差异要点；锐捷需自定义驱动 |
| P1-2 | "隔离 VLAN"未提网络前置条件 | 增加隔离 VLAN 可用性预检 |
| P1-3 | 缺少 SSH 并发调度（设备会话数受限） | 新增 per-host 串行队列 + 限速调度器 |
| P1-4 | LLDP 拓扑被当作"自动生成保证" | 明确定位为"尽力而为"，增加 sysName→IP 多级匹配与孤儿链路降级 |
| P1-5 | 达梦 DM8 适配被一笔带过 | 限定仅用标准 SQLAlchemy 类型；DM8 适配列为独立里程碑 |
| P1-6 | 对外接口鉴权/幂等/越权未闭环 | 补齐幂等键、身份取自 Token、防重放 |
| P1-7 | 凭证存储与 162 端口部署细节 | 主密钥管理与端口映射方案 |

---

## 二、 产品定位与口径修正

NetPulse 是面向中小企业及分支机构的**轻量级、无 Agent、交换机侧驱动的网络准入控制**系统。

**能力口径（对外承诺以此为准）**：
- 违规接入**告警**：秒级（依赖 linkUp Trap，仅作弱信号，不可作为唯一依据）。
- 违规接入**发现**：≤ 60–180 秒（MAC 表轮询周期 + 采集与下发耗时）。
- 违规接入**阻断**：发现后 5–15 秒内下发（受 SSH 会话排队影响）。

> V3 的"实时阻断"表述在工程上无法兑现，V4 明确改为**分钟级发现 + 秒级处置**。

---

## 三、 核心架构与技术栈

* **后端**：Python 3.10+ / FastAPI
* **协议交互**：PySNMP（锁定版本，评估 pysnmp 6）、Netmiko（多厂商 SSH）
* **异步与调度**：Celery + Redis（定时对账、配置备份、阻断下发）
* **数据库**：SQLAlchemy + PostgreSQL（达梦 DM8 为独立适配里程碑）
* **前端**：Vue 3 + Element Plus + Vis-network（大规模拓扑外接 dagre/elkjs）
* **部署**：Docker Compose（api / worker / beat / trap-listener / nginx）

新增组件：
* **SSH 调度器**：按 `switch_ip` 串行队列 + 全局限速，避免触发设备 SSH 会话上限与 AAA 日志洪水。
* **Trap Listener**：UDP 162（容器需 `NET_BIND_SERVICE` 或 host network；部分交换机目的端口不可改，需设计期确认）。

---

## 四、 检测模型：三通道冗余（P0-1 修订）

### 4.1 为什么不能只靠 SNMP Trap
1. 标准 MIB-II **无"新 MAC 出现"事件**；要拿到需先开 port-security，而其违约动作是 err-disable（等于交换机自己 `shutdown`），与本产品策略引擎竞争。
2. Trap 走 UDP，**不可靠、会丢包**；Listener 重启窗口内事件永久丢失。

### 4.2 通道一：linkUp/linkDown Trap（近实时弱信号）
- 依赖交换机开启 `snmp-server enable traps linkupdown`（普遍默认支持）。
- 端口 up ⇒ "可能有设备接入"，作为触发**立即对该端口做一次 MAC 表查询**的信号，而非直接判定违规。

### 4.3 通道二：MAC 地址表轮询对账（确定性主通道，兜底丢包）
- 周期 30–60s：`show mac address-table`（思科 IOS/IOS-XE/NX-OS）、`display mac-address`（华为 VRP）、`display mac-address`（H3C Comware）、锐捷 RGOS 对应命令。
- 与本地台账比对，产出新增/迁移/消失三类变更，驱动检测与轨迹。

### 4.4 通道三：网段扫描（补充与对账）
- 按"系统设置"里的扫描网段做 ARP 扫描，填充 IP、发现 IP-MAC 冲突与休眠设备。

---

## 五、 阻断模型：三级降级 + 硬约束（P0-2 修订）

### 5.1 端口角色（switch_ports.role）
`uplink / trusted / user / phone / ap / unknown`。**uplink 与 trusted 端口永不执行阻断动作**——这是防止自我中断全网的头号护栏。

### 5.2 阻断动作分级
1. `alert`：仅告警（**上线默认**）
2. `isolate_vlan`：切隔离 VLAN（需交换机已配置且上行放行，见 P1-2 预检）
3. `shutdown`：关闭端口（最激进，仅对白名单外且 role=user 的端口）

初期全网默认 `alert`，人工确认误报率达标后再按端口/分组放开自动阻断。

### 5.3 误伤保护
连续 N 次误判自动降级为 alert；提供全量回滚；`shutdown` 不执行 `write memory`（设备重启后自恢复，天然一层兜底）。

---

## 六、 核心时序图

### 6.1 检测链路（三通道冗余）

```mermaid
sequenceDiagram
    autonumber
    participant SW as 交换机
    participant TL as Trap Listener
    participant MQ as Redis/Celery
    participant SCH as SSH 调度器
    participant ENG as 检测引擎
    participant DB as 数据库
    participant AL as 告警渠道

    Note over SW,TL: 通道一：linkUp Trap（近实时弱信号）
    SW->>TL: UDP linkUp(ifIndex)
    TL->>MQ: 投递 poll_port_task(ifIndex)

    Note over MQ,ENG: 通道二：MAC 表轮询对账（主通道，30-60s）
    MQ->>SCH: 请求采集 switch X 的 MAC 表
    SCH->>SW: show mac address-table（按 switch_ip 串行 + 限速）
    SW-->>SCH: MAC 列表
    SCH-->>ENG: 归一化后的 MAC 变更集

    ENG->>DB: upsert device_ledger / 写 device_location_history
    alt 端口 up 且查不到授权 MAC
        ENG->>DB: 写 detection_events（新增/迁移/冲突）
        ENG->>AL: 告警通知
    end

    Note over ENG,AL: 通道三：网段扫描（定时，补充 IP-MAC 对账）
    MQ->>ENG: ARP 扫描网段
    ENG->>DB: 填充 IP，检测 IP-MAC 冲突
```

### 6.2 阻断链路（三级降级 + 硬约束）

```mermaid
sequenceDiagram
    autonumber
    participant ENG as 检测引擎
    participant POL as 策略引擎
    participant SW as SSH 调度器
    participant DEV as 交换机
    participant DB as 数据库
    participant AL as 告警渠道

    ENG->>POL: 违规事件（MAC@switch@port）
    POL->>DB: 读 switch_ports.role 与端口策略

    alt role 为 uplink / trusted
        POL->>DB: 记录"跳过阻断（受保护端口）"
        POL-->>ENG: 返回 no_action
    else 白名单命中
        POL-->>ENG: 返回 allow
    else 普通 user 端口
        POL->>POL: 按当前全局/端口模式选择动作
        Note over POL: alert（默认）/ isolate_vlan / shutdown
        POL->>SW: 请求下发（串行队列）
        SW->>DEV: 逐厂商 CLI 下发
        Note over SW,DEV: 下发 shutdown 时不执行 write memory
        DEV-->>SW: 结果
        SW-->>POL: 执行结果
        POL->>DB: 写 block_records
        POL->>AL: 通知
    end
```

### 6.3 手动解除阻断 / 外部接口联动

```mermaid
sequenceDiagram
    autonumber
    participant ITSM as ITSM/OA
    participant API as FastAPI /external
    participant AUTH as 鉴权(幂等+签名)
    participant SCH as SSH 调度器
    participant DEV as 交换机
    participant DB as 数据库

    ITSM->>API: POST /external/ports/unblock（Bearer + HMAC）
    API->>AUTH: 验签、防重放、身份取自 Token
    AUTH->>DB: 校验幂等键(ticket_id)
    API->>SCH: 排队下发 no shutdown / 恢复 VLAN
    SCH->>DEV: 恢复端口
    DEV-->>SCH: 结果
    SCH-->>API: 结果
    API->>DB: 写 audit_logs（操作人取自 Token）
    API-->>ITSM: 回执
```

---

## 七、 数据模型（补全）

### 7.1 设计约束
- **MAC 归一化**：所有入口（手工录入、批量导入、OA 接口、采集）统一转为小写冒号分隔 `aa:bb:cc:dd:ee:ff`，入库前正则校验并归一化。
- **端口标识**：同时保存 `port_ifindex`（设备侧唯一整数，定位用）与 `port_name`（展示用），阻断与绑定均以 ifIndex 为准。
- **时间**：统一 UTC 存储（`DateTime(timezone=True)`），展示层转本地时区。
- **数据库兼容**：仅使用标准 SQLAlchemy 类型（Integer/String/Text/DateTime/Boolean），禁用 PG 独有类型（JSONB/UUID/数组），以兼容达梦 DM8。

### 7.2 表清单（16 张）
`switches`、`switch_ports`、`lldp_neighbors`、`whitelists`、`whitelist_bindings`、`device_ledger`、`device_location_history`、`detection_events`、`block_policies`、`block_records`、`audit_logs`、`users`、`api_tokens`、`config_backups`、`alert_channels`、`task_runs`。

### 7.3 SQLAlchemy 模型（核心）

```python
from datetime import datetime, timezone
from sqlalchemy import (Column, Integer, String, Text, Boolean, DateTime,
                        ForeignKey, UniqueConstraint, Index)
from sqlalchemy.orm import declarative_base

Base = declarative_base()

def utcnow():
    return datetime.now(timezone.utc)

# ---------- 交换机 ----------
class SwitchModel(Base):
    __tablename__ = 'switches'
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    ip_address = Column(String(50), nullable=False, unique=True)
    vendor = Column(String(50))          # cisco/huawei/h3c/ruijie
    model = Column(String(100))
    snmp_version = Column(String(10), default='v2c')
    snmp_community_encrypted = Column(String(255))   # 加密存储
    ssh_port = Column(Integer, default=22)
    ssh_username = Column(String(50))
    ssh_password_encrypted = Column(String(255))     # 加密存储
    status = Column(String(20), default='online')
    last_collect_time = Column(DateTime(timezone=True), nullable=True)
    last_backup_time = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

# ---------- 端口（含阻断硬约束角色） ----------
class SwitchPortModel(Base):
    __tablename__ = 'switch_ports'
    __table_args__ = (
        UniqueConstraint('switch_id', 'port_ifindex', name='uq_port_ifindex'),
        Index('ix_port_role', 'role'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    port_ifindex = Column(Integer, nullable=False)   # 定位用
    port_name = Column(String(64), nullable=False)    # 展示用
    description = Column(String(255))
    role = Column(String(20), default='unknown')     # uplink/trusted/user/phone/ap/unknown
    admin_status = Column(String(10), default='up')
    oper_status = Column(String(10), default='down')
    access_vlan = Column(Integer)
    poe_enabled = Column(Boolean, default=False)
    isolate_vlan_id = Column(Integer)                # 隔离 VLAN 可用性预检结果
    last_poll_time = Column(DateTime(timezone=True), nullable=True)
```

```python
# ---------- 白名单（绑定关系独立成表，支持同 MAC 多端口） ----------
class WhitelistModel(Base):
    __tablename__ = 'whitelists'
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17), nullable=False, unique=True)  # 归一化后
    device_name = Column(String(100))
    device_type = Column(String(50))
    department = Column(String(50))
    owner = Column(String(50))
    bind_type = Column(String(20), default='global')   # global / port
    status = Column(String(20), default='active')     # active/suspended/expired
    valid_from = Column(DateTime(timezone=True))
    valid_to = Column(DateTime(timezone=True))         # 授权有效期
    approval_ticket_id = Column(String(64), index=True)
    source = Column(String(20), default='manual')     # manual/import/oa_api
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

class WhitelistBindingModel(Base):
    """同一 MAC 可绑定多个允许端口（跨工位/跨楼层场景）"""
    __tablename__ = 'whitelist_bindings'
    __table_args__ = (UniqueConstraint('whitelist_id', 'switch_id', 'port_ifindex',
                                       name='uq_wl_binding'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    whitelist_id = Column(Integer, ForeignKey('whitelists.id', ondelete='CASCADE'), nullable=False)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    port_name = Column(String(64))
    created_at = Column(DateTime(timezone=True), default=utcnow)

# ---------- 终端台账 + 轨迹 ----------
class DeviceLedgerModel(Base):
    __tablename__ = 'device_ledger'
    __table_args__ = (Index('ix_device_last_seen', 'last_seen'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17), nullable=False, unique=True)
    ip_address = Column(String(50), index=True)
    hostname = Column(String(100))
    vendor_oui = Column(String(100))
    device_type = Column(String(50))
    fingerprint = Column(String(100))            # 一期：OUI + 主动探测
    department = Column(String(50))
    owner = Column(String(50))
    current_switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    current_port_ifindex = Column(Integer)
    current_port_name = Column(String(64))
    status = Column(String(20), default='online')
    is_authorized = Column(Boolean, default=False)
    first_seen = Column(DateTime(timezone=True), default=utcnow)
    last_seen = Column(DateTime(timezone=True), default=utcnow)

class DeviceLocationHistoryModel(Base):
    """MAC/IP 历史轨迹（借鉴 Netdisco）"""
    __tablename__ = 'device_location_history'
    __table_args__ = (Index('ix_dlh_mac_time', 'mac_address', 'changed_at'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17), nullable=False)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    port_ifindex = Column(Integer)
    port_name = Column(String(64))
    ip_address = Column(String(50))
    change_type = Column(String(20))     # appear/move/disappear
    changed_at = Column(DateTime(timezone=True), default=utcnow)
```

```python
# ---------- 检测事件 / 阻断 ----------
class DetectionEventModel(Base):
    __tablename__ = 'detection_events'
    __table_args__ = (
        Index('ix_event_time_type', 'created_at', 'event_type'),
        Index('ix_event_mac', 'mac_address'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    event_type = Column(String(30), nullable=False)
    # unknown_device / unauthorized / ip_mac_conflict / mac_flap / port_down
    mac_address = Column(String(17))
    ip_address = Column(String(50))
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    port_ifindex = Column(Integer)
    port_name = Column(String(64))
    port_role = Column(String(20))
    source_channel = Column(String(20))     # trap/poll/scan 溯源用
    severity = Column(String(10), default='info')
    handled = Column(Boolean, default=False)
    detail = Column(Text)
    created_at = Column(DateTime(timezone=True), default=utcnow)

class BlockPolicyModel(Base):
    __tablename__ = 'block_policies'
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    scope_type = Column(String(20), default='global')   # global/switch/port
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'))
    port_ifindex = Column(Integer)
    action = Column(String(20), default='alert')         # alert/isolate_vlan/shutdown
    isolate_vlan_id = Column(Integer)
    enabled = Column(Boolean, default=True)
    max_consecutive_false = Column(Integer, default=3)   # 连续误判自动降级为 alert
    created_at = Column(DateTime(timezone=True), default=utcnow)

class BlockRecordModel(Base):
    __tablename__ = 'block_records'
    __table_args__ = (Index('ix_block_time', 'created_at'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17))
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    port_ifindex = Column(Integer)
    port_name = Column(String(64))
    action_taken = Column(String(20))     # 实际执行的动作
    cmd_sent = Column(Text)               # 审计：实际下发命令
    result = Column(String(20))           # success/failed/skipped_protected
    operator = Column(String(50))         # system 或操作人（取自 Token）
    ticket_id = Column(String(64))
    released = Column(Boolean, default=False)
    released_by = Column(String(50))
    released_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), default=utcnow)

# ---------- 审计 / 用户 / Token ----------
class AuditLogModel(Base):
    __tablename__ = 'audit_logs'
    __table_args__ = (Index('ix_audit_time', 'created_at'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(50), index=True)
    action = Column(String(64), nullable=False)
    target_type = Column(String(32))
    target_id = Column(String(64))
    detail = Column(Text)
    ip_source = Column(String(64))
    created_at = Column(DateTime(timezone=True), default=utcnow)

class UserModel(Base):
    __tablename__ = 'users'
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(50), nullable=False, unique=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), default='viewer')     # admin/operator/viewer
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)

class ApiTokenModel(Base):
    """对外接口鉴权（P1-6）"""
    __tablename__ = 'api_tokens'
    id = Column(Integer, primary_key=True, autoincrement=True)
    token_hash = Column(String(128), nullable=False, unique=True)
    client_name = Column(String(64), nullable=False)
    scopes = Column(String(255))                  # 逗号分隔 scope 列表
    hmac_secret_encrypted = Column(String(255))    # 签名密钥（加密）
    expires_at = Column(DateTime(timezone=True))
    last_used_at = Column(DateTime(timezone=True))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)

# ---------- 运维辅助 ----------
class ConfigBackupModel(Base):
    __tablename__ = 'config_backups'
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    content = Column(Text, nullable=False)
    size_bytes = Column(Integer)
    checksum = Column(String(64))
    created_at = Column(DateTime(timezone=True), default=utcnow, index=True)

class AlertChannelModel(Base):
    __tablename__ = 'alert_channels'
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(64), nullable=False)
    channel_type = Column(String(20), nullable=False)   # wecom/dingtalk/email
    config_json = Column(Text)                          # webhook/收件人等
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)

class TaskRunModel(Base):
    """Celery 异步任务运行状态（系统设置菜单）"""
    __tablename__ = 'task_runs'
    __table_args__ = (Index('ix_task_name_time', 'task_name', 'started_at'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    task_name = Column(String(100), nullable=False)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'))
    status = Column(String(20), default='running')   # running/success/failed
    message = Column(Text)
    started_at = Column(DateTime(timezone=True), default=utcnow)
    finished_at = Column(DateTime(timezone=True))

class LldpNeighborModel(Base):
    """LLDP 邻居（拓扑尽力而为采集，P1-4）"""
    __tablename__ = 'lldp_neighbors'
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    local_port_ifindex = Column(Integer)
    remote_sys_name = Column(String(100))
    remote_chassis_id = Column(String(100))
    remote_port_desc = Column(String(100))
    matched_switch_id = Column(Integer)   # sysName→IP 多级匹配结果，NULL 表示孤儿
    collected_at = Column(DateTime(timezone=True), default=utcnow)
```

### 7.4 参考 DDL（PostgreSQL / 达梦 DM8 通用）

```sql
-- 交换机
CREATE TABLE switches (
    id                    SERIAL PRIMARY KEY,
    name                  VARCHAR(100) NOT NULL,
    ip_address            VARCHAR(50)  NOT NULL UNIQUE,
    vendor                VARCHAR(50),
    model                 VARCHAR(100),
    snmp_version          VARCHAR(10) DEFAULT 'v2c',
    snmp_community_encrypted VARCHAR(255),
    ssh_port              INTEGER DEFAULT 22,
    ssh_username          VARCHAR(50),
    ssh_password_encrypted   VARCHAR(255),
    status                VARCHAR(20) DEFAULT 'online',
    last_collect_time     TIMESTAMP,
    last_backup_time      TIMESTAMP,
    created_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 端口（阻断硬约束载体）
CREATE TABLE switch_ports (
    id                SERIAL PRIMARY KEY,
    switch_id         INTEGER NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex      INTEGER NOT NULL,
    port_name         VARCHAR(64) NOT NULL,
    description       VARCHAR(255),
    role              VARCHAR(20) DEFAULT 'unknown',
    admin_status      VARCHAR(10) DEFAULT 'up',
    oper_status       VARCHAR(10) DEFAULT 'down',
    access_vlan       INTEGER,
    poe_enabled       BOOLEAN DEFAULT FALSE,
    isolate_vlan_id   INTEGER,
    last_poll_time    TIMESTAMP,
    CONSTRAINT uq_port_ifindex UNIQUE (switch_id, port_ifindex)
);
CREATE INDEX ix_port_role ON switch_ports(role);

-- 白名单 + 绑定关系（支持同 MAC 多端口）
CREATE TABLE whitelists (
    id                 SERIAL PRIMARY KEY,
    mac_address        VARCHAR(17) NOT NULL UNIQUE,
    device_name        VARCHAR(100),
    device_type        VARCHAR(50),
    department         VARCHAR(50),
    owner              VARCHAR(50),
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

CREATE TABLE whitelist_bindings (
    id            SERIAL PRIMARY KEY,
    whitelist_id  INTEGER NOT NULL REFERENCES whitelists(id) ON DELETE CASCADE,
    switch_id     INTEGER NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex  INTEGER NOT NULL,
    port_name     VARCHAR(64),
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_wl_binding UNIQUE (whitelist_id, switch_id, port_ifindex)
);

-- 终端台账 + 轨迹
CREATE TABLE device_ledger (
    id                    SERIAL PRIMARY KEY,
    mac_address           VARCHAR(17) NOT NULL UNIQUE,
    ip_address            VARCHAR(50),
    hostname              VARCHAR(100),
    vendor_oui            VARCHAR(100),
    device_type           VARCHAR(50),
    fingerprint           VARCHAR(100),
    department            VARCHAR(50),
    owner                 VARCHAR(50),
    current_switch_id     INTEGER REFERENCES switches(id) ON DELETE SET NULL,
    current_port_ifindex  INTEGER,
    current_port_name     VARCHAR(64),
    status                VARCHAR(20) DEFAULT 'online',
    is_authorized         BOOLEAN DEFAULT FALSE,
    first_seen            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_seen             TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_device_ip   ON device_ledger(ip_address);
CREATE INDEX ix_device_seen ON device_ledger(last_seen);

CREATE TABLE device_location_history (
    id            SERIAL PRIMARY KEY,
    mac_address   VARCHAR(17) NOT NULL,
    switch_id     INTEGER REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex  INTEGER,
    port_name     VARCHAR(64),
    ip_address    VARCHAR(50),
    change_type   VARCHAR(20),
    changed_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_dlh_mac_time ON device_location_history(mac_address, changed_at);

-- 检测事件 / 阻断
CREATE TABLE detection_events (
    id              SERIAL PRIMARY KEY,
    event_type      VARCHAR(30) NOT NULL,
    mac_address     VARCHAR(17),
    ip_address      VARCHAR(50),
    switch_id       INTEGER REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex    INTEGER,
    port_name       VARCHAR(64),
    port_role       VARCHAR(20),
    source_channel  VARCHAR(20),
    severity        VARCHAR(10) DEFAULT 'info',
    handled         BOOLEAN DEFAULT FALSE,
    detail          TEXT,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_event_time_type ON detection_events(created_at, event_type);
CREATE INDEX ix_event_mac       ON detection_events(mac_address);

CREATE TABLE block_policies (
    id                      SERIAL PRIMARY KEY,
    name                    VARCHAR(100) NOT NULL,
    scope_type              VARCHAR(20) DEFAULT 'global',
    switch_id               INTEGER REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex            INTEGER,
    action                  VARCHAR(20) DEFAULT 'alert',
    isolate_vlan_id         INTEGER,
    enabled                 BOOLEAN DEFAULT TRUE,
    max_consecutive_false   INTEGER DEFAULT 3,
    created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE block_records (
    id            SERIAL PRIMARY KEY,
    mac_address   VARCHAR(17),
    switch_id     INTEGER REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex  INTEGER,
    port_name     VARCHAR(64),
    action_taken  VARCHAR(20),
    cmd_sent      TEXT,
    result        VARCHAR(20),
    operator      VARCHAR(50),
    ticket_id     VARCHAR(64),
    released      BOOLEAN DEFAULT FALSE,
    released_by   VARCHAR(50),
    released_at   TIMESTAMP,
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_block_time ON block_records(created_at);
```

> **DM8 适配说明**：`SERIAL` 需替换为达梦的 `IDENTITY(1,1)` 或 `BIGINT IDENTITY`，`BOOLEAN` 在 DM8 中按需映射为 `BIT` 或 `TINYINT`。这些差异统一收敛在 DAO/Dialect 层，业务 SQL 保持标准语法。**达梦适配列为独立里程碑**，需完整回归 CRUD、外键级联与分页。

---

## 八、 对外集成接口规范（V4，鉴权闭环）

### 8.1 鉴权（P1-6）
- `Authorization: Bearer <token>`，token 存哈希（`api_tokens.token_hash`），支持过期与 scope 限制。
- **身份不可自报**：V3 中 `operator` 字段由调用方传入可伪造，V4 强制取自 Token 主体，`operator` 字段废弃。
- **防重放**：请求头携带 `X-Timestamp` + `X-Signature`（HMAC-SHA256 over method+path+body+timestamp），时间窗 ±5 分钟。
- **幂等**：写接口以 `approval_ticket_id` / `ticket_id` 作为幂等键，重复请求返回首次结果而非重复执行。

### 8.2 接口清单

| 方法 | 路径 | 幂等键 | 说明 |
|---|---|---|---|
| POST | `/api/v1/external/whitelists` | `approval_ticket_id` | OA 审批通过同步白名单 |
| PUT | `/api/v1/external/whitelists/{mac}/status` | `approval_ticket_id` | 停用/退库注销 |
| GET | `/api/v1/external/devices/{mac}` | — | 查询设备状态与位置 |
| POST | `/api/v1/external/ports/unblock` | `ticket_id` | 手动解除阻断 |

### 8.3 示例：OA 审批通过同步白名单

```http
POST /api/v1/external/whitelists HTTP/1.1
Authorization: Bearer <token>
X-Timestamp: 1789012345
X-Signature: <hmac-sha256>
Idempotency-Key: OA-2026-100801
Content-Type: application/json

{
  "mac_address": "AA-BB-CC-DD-EE-FF",
  "device_name": "研发部-张三的笔记本",
  "device_type": "Windows Laptop",
  "department": "研发部",
  "owner": "张三",
  "bind_type": "global",
  "approval_ticket_id": "OA-2026-100801"
}
```

> MAC 入库前统一归一化为 `aa:bb:cc:dd:ee:ff`；`bind_type=port` 时可通过 `bindings[]` 传入 `switch_ip` + `port_name`，服务端解析为 ifIndex 后写入 `whitelist_bindings`。

响应（首次 201，重复请求 200 且返回同一资源）：

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "id": 1024,
    "mac_address": "aa:bb:cc:dd:ee:ff",
    "status": "active",
    "effective": true,
    "created_at": "2026-10-10T02:32:25Z"
  }
}
```

### 8.4 示例：设备停用/退库

```http
PUT /api/v1/external/whitelists/aa:bb:cc:dd:ee:ff/status HTTP/1.1
Authorization: Bearer <token>
X-Timestamp: 1789012999
X-Signature: <hmac-sha256>

{
  "action": "suspend",
  "reason": "员工离职，设备收回退库",
  "approval_ticket_id": "OA-2026-109923"
}
```

### 8.5 示例：解除端口阻断

```json
POST /api/v1/external/ports/unblock
{
  "switch_ip": "192.168.1.254",
  "port_name": "GigabitEthernet0/5",
  "ticket_id": "IT-2026-8831"
}
```
响应中 `operator` 由 Token 主体回填，忽略调用方传入值。

---

## 九、 多厂商适配矩阵（P1-1）

| 厂商 | Netmiko 驱动 | MAC 表查询 | 阻断命令 | 分页处理 |
|---|---|---|---|---|
| 思科 IOS/IOS-XE | 内置 | `show mac address-table` | `int X / shutdown` | `terminal length 0` |
| 思科 NX-OS | 内置 | `show mac address-table` | `int X / shutdown` | `terminal length 0` |
| 华为 VRP | 内置 | `display mac-address` | `int X / shutdown` | `screen-length 0 temporary` |
| H3C Comware | 内置 | `display mac-address` | `int X / shutdown` | `screen-length 0 disable` |
| 锐捷 RGOS | **需自定义驱动** | `show mac-address-table` | `int X / shutdown` | `terminal length 0` |

**隔离 VLAN 命令差异**：`switchport access vlan N`（思科）、`port access vlan N`（华为/H3C）。trunk 口不可直接改 VLAN，须先转 access。

**共识要点**：所有阻断下发均**不保存配置**（不 `write memory` / 不 `save`），设备重启后端口自动恢复。

---

## 十、 SSH 调度器设计（P1-3）

- **按 switch_ip 哈希分片路由**到固定 Celery 队列，保证同一设备任务串行。
- **per-host 分布式锁**（Redis）：同一交换机同时仅一个采集/下发会话。
- **全局速率限制**：如每秒最多 N 次 SSH 建连。
- **超时与熔断**：单设备连续失败 N 次进入熔断，指数退避。
- **Netmiko 为同步阻塞库**：FastAPI async 路径须经 `run_in_executor`；仅在 Celery worker 内使用。

---

## 十一、 部署形态

| 容器 | 职责 | 备注 |
|---|---|---|
| nginx | 静态资源 + 反向代理 | |
| api | FastAPI | 多副本 |
| worker | 采集/阻断/备份 | 按设备分片 |
| beat | 定时调度 | **单实例**（否则任务重复） |
| trap-listener | UDP 162 | 需 `NET_BIND_SERVICE` 或 host network |

**主密钥管理**：`APP_MASTER_KEY` 经环境变量/Docker Secret 注入，用于 Fernet 加密 SNMP community 与 SSH 口令；密钥轮换需支持双密钥并存过渡。

---

## 十二、 拓扑采集说明（P1-4）

LLDP 拓扑定位为**尽力而为**，不保证 100% 还原：
- 需对端设备也开启 LLDP 并回应；下行终端（PC/打印机）不回邻居，故拓扑只覆盖设备间链路。
- 设备识别采用多级匹配：`sysName` → SNMP 反查 → IP，未匹配上的标记为**孤儿链路**并在图上以虚线 + 低置信度样式展示。
- 拓扑节点标注"采集时间"，避免展示过期数据。
- Vis-network 自带物理布局在大规模下性能与效果均不足，建议外接 `dagre`/`elkjs` 预计算坐标。

---

## 十三、 分期路线与工作量

| 阶段 | 周期(2–3人) | 交付内容 |
|---|---|---|
| **P0 验证** | 1–2 周 | 见第十四节 PoC 清单，验证四个关键假设 |
| **一期 MVP** | 6–8 周 | 交换机纳管、端口发现、MAC 表轮询、台账、白名单、告警（**仅 alert 不阻断**）、日志审计、对外只读接口 |
| **二期阻断** | 4–6 周 | 策略引擎、隔离 VLAN/`shutdown`、手动解除阻断、SSH 调度器、隔离 VLAN 预检、误判保护 |
| **三期增强** | 4–6 周 | 终端指纹、MAC 轨迹、IP-MAC 对账、拓扑图、SPAN 探针（DHCP 指纹） |
| **四期适配** | 3–4 周 | 达梦 DM8 适配与回归 |

> 上述周期为乐观估算，**前提是 P0 验证全部通过**；若锐捷需自研驱动或测试床不可得，需追加 2–3 周。

---

## 十四、 开工前 PoC 清单（最高优先级）

1. **检测延迟实测**：在目标型号交换机上实测 linkUp Trap 与 MAC 表轮询的真实延迟，验证 60–180s 发现 SLA 是否成立。
2. **CLI 下发验证**：对思科/华为/H3C/锐捷各一台真机（或模拟器）验证 `shutdown`、`no shutdown`、`port access vlan`、配置备份（分页处理），确认是否需要自定义驱动。
3. **拓扑还原度**：开启 LLDP 后统计真实链路还原率，覆盖 sysName 不匹配场景。
4. **达梦方言验证**：SQLAlchemy + DM8 dialect 跑通核心 CRUD、外键级联与分页。

测试床建议：containerlab / CML（思科）、HCL（H3C）、少量真机。

---

## 十五、 容量与性能

以 200 交换机 / 5000 端口 / 3000 终端估算：
- MAC 表轮询 60s 一轮 → 每小时约 60 万行 upsert，需批量写入与索引优化。
- `detection_events`、`audit_logs`、`device_location_history` 需按月分区 + 定期归档。
- 阻断下发为低频操作（事件驱动），非瓶颈。

---

## 十六、 安全与合规

- **凭证**：SSH 口令与 SNMP community 一律加密存储；严禁明文落库（V3 中 `snmp_community` 明文为缺陷项）。
- **日志脱敏**：报文、命令日志中的口令与密钥字段强制脱敏。
- **个人信息合规**：终端台账含员工姓名、IP、MAC、接入轨迹，属个人信息，需最小化采集、访问控制与保留期限说明（《个人信息保护法》）。可将等保 2.0 访问控制项作为产品卖点。
- **越权防护**：所有写操作身份取自 Token；系统设置、策略下发、凭证管理等高危操作需二次确认并全量审计。

---

## 十七、 V4 相对 V3 的关键取舍

1. **放弃"实时阻断"承诺**，改为分钟级发现 + 秒级处置，口径与工程现实一致。
2. **默认不阻断**，阻断作为显式开启的高危动作，配套上行口保护与三级降级。
3. **检测从 Trap 驱动改为轮询驱动**，Trap 降级为触发器——这是可靠性与可行性的关键调整。
4. **数据模型从 3 张表扩到 16 张**，绑定关系、端口角色、轨迹、审计各自独立成表。
5. **对外接口从"能调通"升级为"可审计、可幂等、不可伪造"**。


