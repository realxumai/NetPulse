-- 配置模板表（V7 §30.6，2026-11-08；编号已弃用，按表名引用）
--
-- 给**已按 001~021 建过库**的库用，**空库也要执行本文件**（001 未带这张表，
-- 顺序见 001_schema.sql 头部清单）。在业务用户 NETPULSE 下执行；
-- 本文件保存为 UTF-8，交给 disql 之前先转成 GBK（同 §7.4 的说明）。
--
-- **为什么需要这张表**（2026-11-08 用户拍板「双层」）：固件命令字典
-- `firmware_profiles.json` 是**证据底账**——代码管理、普查脚本可重建、
-- 恒 executable=False，这是纪律不是缺陷；但「可下发的模板」要能持续运营
-- （纳入 NTP/时区/syslog、按现场核实改参数），不能每次都发版。
-- 本表存**可下发模板**，初始值从字典与同固件具备备份导入；字典不动，
-- 两层各管各的。能力页修复参考查表优先、字典/同固件备份回退（§30.5）。
--
-- **粒度**：固件 × 能力 × 缺件键，一行一条模板，唯一索引强制——同一把钥匙
-- 只有一把锁，人工修订是 UPDATE 不是新增一行。
--
-- **证据纪律**：write_verified=1 才表示这个**写形态**真机验证过（字典与
-- 备份导入的行恒 0——字典是只读普查，备份只是文本证据）；hazard_note 随行
-- 带撤销残留等警示（§21.6.10：feature 开关族 undo 必留残留）。
-- 下发闸门不因本表存在而放松：dry-run→apply、逐台读 running config。

CREATE TABLE config_templates (
    id                BIGINT IDENTITY(1,1) PRIMARY KEY,
    firmware_version  VARCHAR(32)   NOT NULL,   -- 与 switches.firmware_version 同宽；精确匹配，无前缀通配
    capability_code   VARCHAR(30)   NOT NULL,   -- trap_send / syslog_center / clock_timezone / ntp_server
    item_key          VARCHAR(60)   NOT NULL,   -- notify_view / enable_link_traps / global_trap_enable / target_host / loghost / timezone / ntp_server
    command           VARCHAR(1500) NOT NULL,   -- 正向下发形态，占位符 <XXX> 由下发时按台填
    undo_command      VARCHAR(1500),            -- 撤销参考；残留风险看 hazard_note，不许默认可用
    placeholders      VARCHAR(300),             -- 逗号分隔占位符名：NAC_IP,USER,...
    evidence_level    VARCHAR(20)   NOT NULL,   -- live_probe / backup_only / manual
    write_verified    TINYINT       DEFAULT 0 NOT NULL,   -- 该写形态真机验证过=1（导入恒 0）
    source            VARCHAR(30)   NOT NULL,   -- firmware_dictionary / peer_backup / manual
    source_detail     VARCHAR(300),             -- 来源设备名 / 普查说明 / 录入说明
    hazard_note       VARCHAR(900),             -- 随行警示（撤销残留、语法分叉等）
    enabled           TINYINT       DEFAULT 1 NOT NULL,   -- 软开关：停用即不进能力页修复参考与下发
    created_by        VARCHAR(150),             -- manual 行记录入人；导入行 system
    created_at        TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') NOT NULL,
    updated_at        TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') NOT NULL
);

-- 「同一固件同一能力同一缺件」只有一条模板；人工修订走 UPDATE。
CREATE UNIQUE INDEX ux_config_templates ON config_templates
    (firmware_version, capability_code, item_key);

-- 能力页按固件取一行的全部缺件模板；下发预填按 (固件, 能力) 取。
CREATE INDEX idx_config_templates_fw ON config_templates (firmware_version, capability_code);

-- 校验：表在第 31 张；列与 netpulse/models.py::ConfigTemplate 一致。
SELECT COUNT(*) AS table_count FROM user_tables WHERE table_name = 'CONFIG_TEMPLATES';
SELECT column_name, data_type FROM user_tab_columns WHERE table_name = 'CONFIG_TEMPLATES' ORDER BY column_id;

COMMIT;
