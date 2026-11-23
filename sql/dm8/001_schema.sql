-- NetPulse 空库建表。与 V7 §7.4 一致。
-- 在业务用户 NETPULSE 下执行，不要在 SYSDBA 下建这些表。
-- 本文件保存为 UTF-8。disql 读脚本时按 GBK 预扫描。UTF-8 的句号、逗号、括号、引号会把换行吃进注释，BIGINT 会被误报为语法错误。
-- 交给 disql 之前把本文件转成 GBK。转码只为通过预扫描。库字符集仍是 UTF-8。
-- 本开发实例 LENGTH_IN_CHAR 为只读且值为 0，GLOBAL_CHARSET=1（UTF-8）。
-- 能出现汉字的 VARCHAR 按原字符容量乘 3。MAC、IP、哈希、枚举、票据号保持原宽度。
-- ★ 空库部署顺序（2026-11-10 复核，V7 §30.27）：本文件只有 28 张表，且只并入了
-- 004/005/006/009/010/011/016 的增量；V7 §7.4 有 31 个 CREATE，config_templates
-- 还只在 022。**空库不能只执行本文件**：按编号执行
--   001 → 005 → 007 → 008 → 012 → 013 → 014 → 015 → 017 → 018 → 019 → 020 → 021 → 022 → 023 → 024 → 025
--   → 026 → 027 → 028（026 是 isolate_watch 新表；027/028 是策略与告警通道增量）
-- 002/003 是旧库外键与凭证修正，不要执行；004/006/009/010/011/016 已并入本文件，
-- 重复执行会报「列/表已存在」。各增量脚本头部若仍写「空库不要执行本文件」，以本节为准。
-- status_rollup_state 只有 §7.4 的 DDL、现场至今未建，需要时单独建。
-- 四张分区表：device_location_history、detection_events、api_idempotency、audit_logs。
-- 主键都含时间列。api_idempotency 的业务唯一索引是 GLOBAL (client_id, idem_key)，不含 created_at。

-- 达梦 DM8。本段是 28 张表的基线；后续增量清单见本文件头部。
-- 旧库外键修正 §7.5 不要执行；增量脚本的 ADD COLUMN 按头部清单执行。
-- 自增 BIGINT IDENTITY，布尔 TINYINT，大字段 CLOB，时间 TIMESTAMP。主键和外键都是 BIGINT。
-- 水平分区表的主键必须包含分区键。四张分区表因此使用 (id, 时间列)。
-- api_idempotency 的业务唯一索引不含时间列，写成 GLOBAL。
-- §15.6 若达梦拒绝这个 GLOBAL 唯一索引，则这张表不分区，按 expires_at 删除过期行。
-- 初始分区上界是 2026-11-01。早于该时刻的行进第一分区，之后由 INTERVAL 按月自动增加。

-- 1. 凭证档案。SNMP / SSH 预设的真相来源，见 V7 §7.6。
-- switches 有外键引用本表，所以它必须排在 switches 之前。
-- 加密列与 switches 上同名列口径一致。凭证明文与密文都不进列表与详情响应。
-- 版本、auth/priv 算法枚举与必填规则见 V7 §7.6.9。算法名不建 CHECK，只建下面两条约束。
CREATE TABLE credential_profiles (
    id                              BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                            VARCHAR(300) NOT NULL,
    kind                            VARCHAR(10)  NOT NULL,   -- snmp / ssh，决定另外半张表哪些列会被读
    vendor                          VARCHAR(50)  NOT NULL,   -- 一期只接受 huawei
    description                     VARCHAR(765),
    snmp_version                    VARCHAR(10) DEFAULT 'v2c',   -- v1 / v2c / v3
    snmp_community_encrypted        VARCHAR(255),               -- v3 下必须为空
    snmp_write_community_encrypted  VARCHAR(255),               -- v3 下必须为空。空则 shutdown 走 Netmiko
    snmp_v3_user                    VARCHAR(64),
    snmp_auth_protocol              VARCHAR(20),                -- MD5 / SHA。不开放 PySNMP 的 SHA-2，华为不支持
    snmp_auth_key_encrypted         VARCHAR(255),               -- 至少 8 字符
    snmp_priv_protocol              VARCHAR(20),                -- DES / 3DES / AES-128 / AES-192 / AES-256
    snmp_priv_key_encrypted         VARCHAR(255),               -- 至少 8 字符
    ssh_port                        INTEGER DEFAULT 22,
    ssh_username                    VARCHAR(150),
    ssh_password_encrypted          VARCHAR(255),
    enabled                         TINYINT DEFAULT 1,       -- 软删除。仍被引用时拒绝停用
    revision                        INTEGER DEFAULT 1,       -- 内容变更 +1
    created_by                      VARCHAR(150),
    updated_by                      VARCHAR(150),
    created_at                      TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    updated_at                      TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CONSTRAINT uq_credential_profile_name UNIQUE (name),
    CONSTRAINT ck_credential_profile_kind CHECK (kind IN ('snmp', 'ssh')),
    -- 安全级别由 auth / priv 两列推导，不另存列。USM 规定 priv 必须与 auth 同时存在，见 V7 §7.6.9.2
    CONSTRAINT ck_credential_profile_snmp CHECK (
        snmp_priv_protocol IS NULL OR snmp_auth_protocol IS NOT NULL
    )
);
CREATE INDEX ix_credential_profile_kind ON credential_profiles(kind, enabled);

-- 2. 交换机。snmp_profile_id / ssh_profile_id 引用凭证档案。
-- 档案不可物理删除，故用 RESTRICT；即使有人绕过应用层 DROP 档案，也不会留下悬空引用。
CREATE TABLE switches (
    id                              BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                            VARCHAR(300) NOT NULL,
    ip_address                      VARCHAR(50)  NOT NULL UNIQUE,
    vendor                          VARCHAR(50),
    "model"                         VARCHAR(100),
    snmp_profile_id                 BIGINT REFERENCES credential_profiles(id) ON DELETE RESTRICT,
    ssh_profile_id                  BIGINT REFERENCES credential_profiles(id) ON DELETE RESTRICT,
    snmp_version                    VARCHAR(10) DEFAULT 'v2c',
    snmp_community_encrypted        VARCHAR(255),     -- 解析快照，不是真相，见 V7 §7.6
    snmp_write_community_encrypted  VARCHAR(255),
    snmp_v3_user                    VARCHAR(64),
    snmp_auth_protocol              VARCHAR(20),
    snmp_auth_key_encrypted         VARCHAR(255),
    snmp_priv_protocol              VARCHAR(20),
    snmp_priv_key_encrypted         VARCHAR(255),
    ssh_port                        INTEGER DEFAULT 22,
    ssh_username                    VARCHAR(150),
    ssh_password_encrypted          VARCHAR(255),
    snmp_profile_revision           INTEGER,          -- 低于档案 revision 即待生效
    ssh_profile_revision            INTEGER,
    credential_resolved_at          TIMESTAMP,
    status                          VARCHAR(20) DEFAULT 'online',
    is_active                       TINYINT DEFAULT 1,
    is_top                          TINYINT DEFAULT 0, -- 人工标记的顶层交换机，默认否
    admission_exempt                TINYINT DEFAULT 0, -- 整台不做准入，默认否
    arp_via_cli                     TINYINT DEFAULT 0,
    -- MAC 采集路径，一次探测后落库，不由请求体直填。默认 unknown 而非 snmp，见 V7 §4.3.1
    mac_source                      VARCHAR(10) DEFAULT 'unknown',  -- unknown/snmp/snmp_l2mam/cli
    mac_source_checked_at           TIMESTAMP,
    -- 固件版本，探测回写（V<三位>R<三位>，实测最长 18 字符）。
    -- isolate_vlan 固件白名单的键是它，不是型号，见 V7 §5.2 第 6 条
    firmware_version                VARCHAR(32),
    last_collect_time               TIMESTAMP,
    last_backup_time                TIMESTAMP,
    -- 人工停采（V7 §10.1、§26.4）。**唯一的跨轮开关是它**，任何自动熔断都不许加回来。
    -- NULL 与 0 同义：未停采。
    collect_paused                  TINYINT DEFAULT 0,
    collect_paused_at               TIMESTAMP,
    collect_paused_note             VARCHAR(765),
    created_at                      TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    updated_at                      TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CONSTRAINT ck_switches_mac_source CHECK (mac_source IN ('unknown', 'snmp', 'snmp_l2mam', 'cli'))
);

-- 3. 用户。role 列保留，但不再参与鉴权。
CREATE TABLE users (
    id             BIGINT IDENTITY(1,1) PRIMARY KEY,
    username       VARCHAR(150) NOT NULL UNIQUE,
    password_hash  VARCHAR(255) NOT NULL,
    role           VARCHAR(20) DEFAULT 'viewer',
    is_active      TINYINT DEFAULT 1,
    created_at     TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);

-- 4. 端口。native_vlan 与 allowed_vlans 只由采集回写。
CREATE TABLE switch_ports (
    id                    BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id             BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex          INTEGER NOT NULL,
    port_name             VARCHAR(192) NOT NULL,
    description           VARCHAR(765),
    role                  VARCHAR(20) DEFAULT 'unknown',   -- 仅 'user' 可被阻断
    admin_status          VARCHAR(10) DEFAULT 'up',
    oper_status           VARCHAR(10) DEFAULT 'down',
    link_type             VARCHAR(20),                     -- access/trunk/hybrid。未读到 port link-type 时为 NULL，禁止默认 access
    access_vlan           INTEGER,                        -- 由采集回写
    native_vlan           INTEGER,                        -- 由采集回写
    allowed_vlans         CLOB,                           -- 文本，禁止用数组。由采集回写
    voice_vlan            INTEGER,                        -- 非空则禁止 isolate_vlan
    poe_enabled           TINYINT DEFAULT 0,
    mac_count             INTEGER DEFAULT 0,
    suspect_cascade       TINYINT DEFAULT 0,
    enforce_suppressed    TINYINT DEFAULT 0,
    mac_count_threshold   INTEGER DEFAULT 5,
    isolate_vlan_id       INTEGER,          -- ★ 已退场（2026-10-21）：保留但不再写入
    precheck_status       VARCHAR(10) DEFAULT 'unknown',   -- ★ 同上
    precheck_time         TIMESTAMP,        -- ★ 同上
    last_poll_time        TIMESTAMP,
    CONSTRAINT uq_port_ifindex UNIQUE (switch_id, port_ifindex)
);
CREATE INDEX ix_port_role ON switch_ports(role);

-- 5. 某台 L3 上有哪些 SVI。网关判断和 §二十一 的终点只用这张表。
CREATE TABLE switch_svis (
    id           BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id    BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    vlan_id      INTEGER NOT NULL,
    collected_at TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CONSTRAINT uq_switch_svi UNIQUE (switch_id, vlan_id)
);

-- 6. 端口配置快照。RESTRICT：误执行 DELETE 时不能把回滚数据级联掉。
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
    created_at     TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE INDEX ix_snapshot_port_time
    ON port_config_snapshots(switch_id, port_ifindex, created_at);

-- 7. 白名单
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
    created_at         TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    updated_at         TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE INDEX ix_wl_ticket ON whitelists(approval_ticket_id);

-- 8. 白名单端口绑定
CREATE TABLE whitelist_bindings (
    id            BIGINT IDENTITY(1,1) PRIMARY KEY,
    whitelist_id  BIGINT NOT NULL REFERENCES whitelists(id) ON DELETE CASCADE,
    switch_id     BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex  INTEGER NOT NULL,
    port_name     VARCHAR(192),
    created_at    TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CONSTRAINT uq_wl_binding UNIQUE (whitelist_id, switch_id, port_ifindex)
);

-- 9. 终端台账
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
    first_seen            TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    last_seen             TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE INDEX ix_device_ip   ON device_ledger(ip_address);
CREATE INDEX ix_device_seen ON device_ledger(last_seen);

-- 10. 位置历史。主键含 changed_at，满足分区键必须进入主键。
CREATE TABLE device_location_history (
    id            BIGINT IDENTITY(1,1) NOT NULL,
    mac_address   VARCHAR(17) NOT NULL,
    switch_id     BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex  INTEGER,
    port_name     VARCHAR(192),
    ip_address    VARCHAR(50),
    change_type   VARCHAR(20),
    changed_at    TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') NOT NULL,
    PRIMARY KEY (id, changed_at)
)
PARTITION BY RANGE (changed_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_dlh_mac_time ON device_location_history(mac_address, changed_at);

-- 11. 检测事件。主键含 created_at。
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
    created_at      TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') NOT NULL,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_event_time_type ON detection_events(created_at, event_type);
CREATE INDEX ix_event_mac ON detection_events(mac_address) GLOBAL;

-- 12. 策略。禁用时 scope_key 必须为 NULL。达梦 UNIQUE 要允许多个 NULL。
CREATE TABLE block_policies (
    id                      BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                    VARCHAR(300) NOT NULL,
    scope_type              VARCHAR(20) DEFAULT 'global',
    switch_id               BIGINT REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex            INTEGER,
    action                  VARCHAR(20) DEFAULT 'alert',
    isolate_vlan_id         INTEGER,          -- ★ 已退场（2026-10-21）：建策略时恒为 NULL
    enabled                 TINYINT DEFAULT 1,
    scope_key               VARCHAR(80),
    max_consecutive_false   INTEGER DEFAULT 3,
    created_at              TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CONSTRAINT uq_policy_scope_key UNIQUE (scope_key),
    CONSTRAINT ck_policy_scope CHECK (
        (scope_type = 'global' AND switch_id IS NULL AND port_ifindex IS NULL) OR
        (scope_type = 'switch' AND switch_id IS NOT NULL AND port_ifindex IS NULL) OR
        (scope_type = 'port'   AND switch_id IS NOT NULL AND port_ifindex IS NOT NULL)
    )
);

-- 13. 阻断记录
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
    created_at        TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE INDEX ix_block_time ON block_records(created_at);
CREATE INDEX ix_block_port ON block_records(switch_id, port_ifindex);

-- 14. LLDP 邻居。按 switch_id 在同一事务里替换。
CREATE TABLE lldp_neighbors (
    id                  BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id           BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    local_port_ifindex  INTEGER,
    remote_sys_name     VARCHAR(300),
    remote_chassis_id   VARCHAR(100),
    remote_port_desc    VARCHAR(300),
    remote_port_id      VARCHAR(100), -- 对端 lldpRemPortId 报出的端口名
    matched_switch_id   BIGINT,
    collected_at        TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CONSTRAINT uq_lldp_neighbor UNIQUE (switch_id, local_port_ifindex, remote_chassis_id)
);
CREATE INDEX ix_lldp_switch_time ON lldp_neighbors(switch_id, collected_at);

-- 15–18. RBAC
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

-- 19. 调用方主体。client_name 唯一，Token 只引用它。
CREATE TABLE api_clients (
    id           BIGINT IDENTITY(1,1) PRIMARY KEY,
    client_name  VARCHAR(64) NOT NULL UNIQUE,
    created_at   TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);

-- 20. Token。身份是 client_id，没有 client_name 列。
CREATE TABLE api_tokens (
    id                      BIGINT IDENTITY(1,1) PRIMARY KEY,
    token_hash              VARCHAR(128) NOT NULL UNIQUE,
    client_id               BIGINT NOT NULL REFERENCES api_clients(id),
    scopes                  VARCHAR(255),
    hmac_secret_encrypted   VARCHAR(255),
    expires_at              TIMESTAMP,
    last_used_at            TIMESTAMP,
    is_active               TINYINT DEFAULT 1,
    created_at              TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);

-- 21. 幂等。op_state 只给 §二十一。
-- 主键含 created_at。业务唯一仍是 (client_id, idem_key)，不把 created_at 加进该索引。
CREATE TABLE api_idempotency (
    id                    BIGINT IDENTITY(1,1) NOT NULL,
    client_id             BIGINT NOT NULL REFERENCES api_clients(id),
    idem_key              VARCHAR(64) NOT NULL,
    request_fingerprint   VARCHAR(64),
    op_state              VARCHAR(20),
    response_status       INTEGER,
    response_body         CLOB,
    created_at            TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') NOT NULL,
    expires_at            TIMESTAMP,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE UNIQUE INDEX uq_idem ON api_idempotency(client_id, idem_key) GLOBAL;

-- 22. 审计。主键含 created_at。
CREATE TABLE audit_logs (
    id           BIGINT IDENTITY(1,1) NOT NULL,
    username     VARCHAR(150),
    action       VARCHAR(64) NOT NULL,
    target_type  VARCHAR(32),
    target_id    VARCHAR(64),
    detail       CLOB,
    ip_source    VARCHAR(64),
    created_at   TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') NOT NULL,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_audit_time ON audit_logs(created_at);
CREATE INDEX ix_audit_user ON audit_logs(username) GLOBAL;

-- 23. 配置备份。RESTRICT，避免误删交换机时级联掉备份。
CREATE TABLE config_backups (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id   BIGINT NOT NULL REFERENCES switches(id) ON DELETE RESTRICT,
    content     CLOB NOT NULL,
    size_bytes  INTEGER,
    checksum    VARCHAR(64),
    created_at  TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE INDEX ix_backup_time ON config_backups(created_at);

-- 24. 告警通道
CREATE TABLE alert_channels (
    id            BIGINT IDENTITY(1,1) PRIMARY KEY,
    name          VARCHAR(192) NOT NULL,
    channel_type  VARCHAR(20) NOT NULL,
    config_json   CLOB,
    enabled       TINYINT DEFAULT 1,
    created_at    TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);

-- 25. 任务运行。RESTRICT。
CREATE TABLE task_runs (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    task_name   VARCHAR(100) NOT NULL,
    switch_id   BIGINT REFERENCES switches(id) ON DELETE RESTRICT,
    status      VARCHAR(20) DEFAULT 'running',
    message     CLOB,
    started_at  TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    finished_at TIMESTAMP
);
CREATE INDEX ix_task_name_time ON task_runs(task_name, started_at);

-- 26. 软删除留痕。不引用 switches，避免和「禁止 DELETE」互相卡住。
CREATE TABLE switches_deleted_log (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id   BIGINT,
    switch_name VARCHAR(300),
    operator    VARCHAR(150),
    reason      VARCHAR(765),
    deleted_at  TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);

-- 27. 设备状态：一行一台，保存**最近一次采样**。看板直接读，不聚合（V7 §26.3）。
-- 只存观测到的事实；「采样过期 / 轮询停摆 / 人工停采」全在读时派生。
CREATE TABLE switch_status (
    id              BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id       BIGINT NOT NULL UNIQUE REFERENCES switches(id) ON DELETE CASCADE,
    observed_at     TIMESTAMP NOT NULL,              -- 本轮门控的时间，不是写入时间
    state           VARCHAR(20) NOT NULL,            -- online / snmp_down / unreachable / unconfigured
    state_since     TIMESTAMP NOT NULL,              -- 当前这段状态从何时开始（「持续时长」列）
    icmp_ok         TINYINT,                         -- NULL = ICMP 通道不可用（自检失败），与「探测失败」不同
    icmp_rtt_ms     INTEGER,
    snmp_ok         TINYINT,
    uptime_seconds  BIGINT,                          -- sysUpTime.0 ÷ 100；读不到为 NULL
    cpu_percent     INTEGER,                         -- NULL = 未启用或未采到，禁止写 0
    mem_percent     INTEGER,                         -- 同上
    collect_ok      TINYINT,                         -- 门控通过后，完整采集是否成功
    last_error      VARCHAR(255),
    round_no        BIGINT,
    updated_at      TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CONSTRAINT ck_switch_status_state CHECK (state IN ('online', 'snmp_down', 'unreachable', 'unconfigured')),
    CONSTRAINT ck_switch_status_pct CHECK (
        (cpu_percent IS NULL OR (cpu_percent >= 0 AND cpu_percent <= 100))
        AND (mem_percent IS NULL OR (mem_percent >= 0 AND mem_percent <= 100))
    )
);

-- 28. 状态历史：桶聚合。三级粒度同表同结构，靠 granularity 区分。
-- samples 是可用性分母（实际尝试轮次）。覆盖率**不存列**：它必须按请求窗口和当时的 P
-- 读时算，存成列会在「应用整段没跑」时把缺口抹掉（V7 §26.5）。
-- ⚠ up_samples 只计 state='online'；「可达」= up_samples + snmp_down_samples（§26.5）。
CREATE TABLE switch_status_history (
    id                   BIGINT IDENTITY(1,1) NOT NULL,
    switch_id            BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    bucket_at            TIMESTAMP NOT NULL,          -- 桶起点（UTC），5m 对齐到 :00/:05/:10…
    granularity          VARCHAR(4) NOT NULL,         -- 5m / 1h / 1d
    samples              INTEGER NOT NULL,
    period_sec           INTEGER NOT NULL,            -- 写桶时生效的 P
    up_samples           INTEGER NOT NULL,
    snmp_down_samples    INTEGER NOT NULL,
    unreachable_samples  INTEGER NOT NULL,
    state_changes        INTEGER NOT NULL,            -- 桶内状态翻转次数（与上一桶末态比也算一次）
    rtt_sum_ms           BIGINT,
    rtt_samples          INTEGER,
    cpu_sum              BIGINT,
    cpu_samples          INTEGER,
    mem_sum              BIGINT,
    mem_samples          INTEGER,
    PRIMARY KEY (id, bucket_at),
    CONSTRAINT uq_ssh_bucket UNIQUE (switch_id, granularity, bucket_at),
    CONSTRAINT ck_ssh_granularity CHECK (granularity IN ('5m', '1h', '1d')),
    -- 三种态的次数必须恰好等于 samples：分母一旦对不上，可用性就开始说谎
    CONSTRAINT ck_ssh_samples CHECK (
        samples >= 0 AND period_sec > 0
        AND up_samples >= 0 AND snmp_down_samples >= 0 AND unreachable_samples >= 0
        AND up_samples + snmp_down_samples + unreachable_samples = samples
    )
)
PARTITION BY RANGE (bucket_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_ssh_switch_gran_time ON switch_status_history(switch_id, granularity, bucket_at);

-- 2026-11-05 B0-2：**建表脚本不再内置任何默认口令**。
-- 原来这里写死 admin / admin 的 PBKDF2 哈希。它已在 Git 历史里，删掉这一行并不能
-- 抹除历史——**已初始化的实例必须改密**：用现有账号登录走
-- PUT /api/v1/session/password，或由 DBA 用 hash_password() 生成新哈希直接更新
-- users.password_hash。**不要用 DELETE FROM users**（会丢审计关联）。
-- 新建库：执行 scripts/netpulse.sh init-admin，随机口令只在终端打印一次、不落盘、不写
-- /etc/netpulse.env。users.role 仍不参与鉴权，保持列默认 viewer。
