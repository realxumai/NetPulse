-- 设备状态看板增量脚本（V7 §二十六、§7.4 第 27/28 张表、§7.5）。
--
-- 给**已按 001~015 建过 26 张表**的库用。空库不要执行本文件：001_schema.sql
-- 已经带这两张表与 switches 的三列。在业务用户 NETPULSE 下执行；
-- 本文件保存为 UTF-8，交给 disql 之前先转成 GBK（同 §7.4 的说明）。
--
-- 跑完只代表「能建表」。第一份状态数据要等下一轮采集（§26.2），
-- 本脚本不发任何网络请求、不改任何既有行的值。
--
-- **为什么需要这两张表**（而不是复用已有的）：
--   - `task_runs` 一轮一行、`switch_id` 留空，按台拆开等于把每轮 JSON 重新展开；
--   - `switches.status` 是永真的假值（有默认值 'online'、全仓没有写入方，§2.5）；
--   - 不建「每轮每台一行」的原始表：P=90 秒时一天 960 轮 × 77 台 ≈ 7.4 万行，
--     半年 1350 万行，而看板只用到桶——原始样本进 5 分钟桶后即丢。

-- 1. 设备状态：一行一台，保存**最近一次采样**。看板直接读，不聚合。
-- 只存观测到的事实；「采样过期 / 轮询停摆 / 人工停采」全在读时派生（§26.3）。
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

-- 2. 状态历史：桶聚合。三级粒度同表同结构，靠 granularity 区分。
-- samples 是可用性分母（**实际尝试的轮次**）。覆盖率**不存列**：它必须按请求窗口和
-- 当时的 P 读时算，存成列会在「应用整段没跑」时把缺口抹掉（§26.5）。
-- ⚠ up_samples 只计 state='online'（SNMP 通）；「可达」= up_samples + snmp_down_samples，
--   读时相加（§26.5）。别按列名把 up_samples 当成可用性的分子。
-- 粒度保留：5m 7 天 / 1h 30 天 / 1d 180 天（§26.6），由 status_cleanup 删。
CREATE TABLE switch_status_history (
    id                   BIGINT IDENTITY(1,1) NOT NULL,
    switch_id            BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    bucket_at            TIMESTAMP NOT NULL,          -- 桶起点（UTC），5m 对齐到 :00/:05/:10…
    granularity          VARCHAR(4) NOT NULL,         -- 5m / 1h / 1d
    samples              INTEGER NOT NULL,
    period_sec           INTEGER NOT NULL,            -- 写桶时生效的 P，用来解释「为什么这个桶只有 3 个样本」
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

-- 3. switches 的三列：人工停采（§10.1、§26.4）。
-- **唯一的跨轮开关是人工停采**，任何自动熔断都不许再加回来。
-- 加列不回填：NULL 与 0 同义（未停采），存量设备一律按「在采」处理。
-- 这里没有引用约束，所以可以逐列 ADD；但达梦对 ADD COLUMN ... REFERENCES 的限制
-- （[CODE:-2751]，见 003_credentials.sql）仍要记住，以后加外键列照样得分两句。
ALTER TABLE switches ADD COLUMN collect_paused TINYINT DEFAULT 0;
ALTER TABLE switches ADD COLUMN collect_paused_at TIMESTAMP;
ALTER TABLE switches ADD COLUMN collect_paused_note VARCHAR(765);

COMMIT;

-- 校验：两张表齐了，且 switches 多了三列。
SELECT COUNT(*) AS tables_created
  FROM user_tables
 WHERE table_name IN ('SWITCH_STATUS', 'SWITCH_STATUS_HISTORY');
SELECT COUNT(*) AS new_columns
  FROM user_tab_columns
 WHERE table_name = 'SWITCHES'
   AND column_name IN ('COLLECT_PAUSED', 'COLLECT_PAUSED_AT', 'COLLECT_PAUSED_NOTE');
-- 存量行必须是「未停采」——这一列要是回填成 NULL，下面的 0 会变成 0 行。
SELECT COUNT(*) AS total,
       SUM(CASE WHEN collect_paused IS NULL OR collect_paused = 0 THEN 1 ELSE 0 END) AS not_paused
  FROM switches;
