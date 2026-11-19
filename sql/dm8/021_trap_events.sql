-- trap 事件表（V7 §3.2 / §3.4，2026-11-06；编号已弃用，按表名引用）
--
-- 给**已按 001~020 建过库**的库用。**空库也要执行本文件**：001 未带这张表，
-- 执行顺序见 001_schema.sql 头部清单（V7 §30.27）。
-- 在业务用户 NETPULSE 下执行；本文件保存为 UTF-8，交给 disql 之前先转成 GBK
-- （同 §7.4 的说明）。
--
-- **为什么需要这张表**：接收端（`netpulse/trap_listener.py`，B2）此前只写两个地方——
-- Redis 的 `netpulse:trap:recent`（LPUSH + LTRIM 500 条，**是环形缓冲不是账本**）
-- 和每分钟一行 `task_runs`（只有计数、没有事件）。于是「昨天 14:32 那个口 up 过没有」
-- 这个问题**没有任何地方能回答**：Redis 清一次就没了，task_runs 里只有数字。
-- 界面要做「最近收到了什么」，而界面的判据必须是持久事实，不是缓存内容。
--
-- **不建外键（SWITCH_ID 故意不加 REFERENCES）**，与其余表不同，理由三条：
--   ① 事件是审计证据。删交换机时把事件级联删掉，等于删掉「当时它发过什么」；
--   ② `SET NULL` 更糟：抹掉 id 之后连「这是哪台」都对不上了，而 IP 可能已被复用给别的设备；
--   ③ 外键会在每条 trap 插入时多做一次检查，而这条路径是按秒批量写的（见下）。
--   `switch_id` 允许指向已删除设备，查询时 join 不到就退回显示 `source_ip`——
--   数据保真优先于参照完整性。
--
-- **哪些行会进来**（判据在 `netpulse/trap_events.py::should_persist`）：
--   `accepted` 全落；`suppressed_*`（上行口/去抖/近采/自激/队列满）也落，界面默认折叠；
--   `undecoded` / `ifindex_mismatch` / `misconfigured_mibs` 落——它们是**故障证据**，
--   比事件本身更值得留。`ignored_type`（VTY 登录那种非链路事件）**不落行、只留计数**，
--   依 V7 §3.3 第 0 条：否则本表会在一次登录之后就被刷满。
--
-- **写入形态是批量**：内存缓冲 + 1 秒或 50 条 flush（`trap_events.py`）。
--   一包一 INSERT 会把接收端拖死，§4.3.8 记过「7.2 秒拖到 435.9 秒」。
--
-- **保留 90 天**：由 `purge_before()` 删，接在现有维护任务上（同 §26.6 的 status_cleanup）。
--   77 台正常插拔一天几十条，90 天几千条；真出震荡时这张表先涨，清理是兜底不是主要手段。

CREATE TABLE trap_events (
    id                BIGINT IDENTITY(1,1) PRIMARY KEY,
    received_at       TIMESTAMP NOT NULL,            -- UTC，**到达本机**的时间，不是设备发出时间
    source_ip         VARCHAR(50) NOT NULL,          -- trap 报文的源地址，接收时只有这个
    switch_id         BIGINT,                        -- 可空；由源地址事后回填/查询时 join（不塞进解析链路）
    trap_oid          VARCHAR(128),                  -- snmpTrapOID.0；未解开时为空
    event_type        VARCHAR(20),                   -- link_up / link_down / other / NULL（未解开）
    port_ifindex      INTEGER,                       -- 取自列实例后缀，并由 normalize() 断言等于值
    port_name         VARCHAR(192),                  -- ifDescr，设备上的口名（Gi0/0/2）
    admin_status      TINYINT,                       -- ifAdminStatus：1 up / 2 down；NULL = 报文里没有
    oper_status       TINYINT,                       -- ifOperStatus：1 up / 2 down；NULL = 报文里没有
    outcome           VARCHAR(30) NOT NULL,          -- accepted / suppressed_* / undecoded / ifindex_mismatch
    reason            VARCHAR(255),                  -- 可读原因（抑制原因、异常类型）
    security_name     VARCHAR(64),                   -- USM 用户名；v1/v2c 为空
    engine_id         VARCHAR(128),                  -- 报文的 msgAuthoritativeEngineID（哪台的权威引擎）
    msg_id            BIGINT,                        -- SNMP msgID；判「有没有丢包」用（§7 的 msgID 空洞）
    sys_uptime_ticks  BIGINT,                        -- sysUpTime.0，单位 10ms；设备重启会变小
    created_at        TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);

-- 列表默认按时间倒序翻页（`order by received_at desc, id desc`）。
CREATE INDEX idx_trap_events_received ON trap_events (received_at);

-- 「这个口最近怎么抖的」——按设备源地址 + 端口查历史，是本页最主要的第二个入口。
CREATE INDEX idx_trap_events_port ON trap_events (source_ip, port_ifindex, received_at);

-- 校验：表在第 30 张；列与 netpulse/models.py::TrapEvent 一致。
SELECT COUNT(*) AS table_count FROM user_tables WHERE table_name = 'TRAP_EVENTS';
SELECT column_name, data_type FROM user_tab_columns WHERE table_name = 'TRAP_EVENTS' ORDER BY column_id;

COMMIT;
