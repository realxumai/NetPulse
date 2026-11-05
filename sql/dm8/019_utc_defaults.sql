-- 时间列默认值改为 UTC 表达式（2026-11-05，时区统一 T3）
--
-- 为什么：`DEFAULT CURRENT_TIMESTAMP` 取的是**数据库会话时间**，达梦会话是 +08:00，
-- 而应用层写的是 UTC。两者混在同一张表里——实测同一条 `switches` 记录
-- `last_collect_time` 01:17 / `updated_at` 09:17，差 8 小时。
--
-- 为什么仍保留数据库默认值（不是改由 ORM 独扛）：`default=` 只对 ORM / Core INSERT
-- 生效，手写 SQL、导入脚本、以后新加的写入路径都拿不到。DDL 这一层是安全网。
-- 应用侧同时改成 `default=utcnow`（T1），两条腿都要有。
--
-- **只影响之后插入的行，不改存量**。存量回填是 T4，见
-- `test/2026-11-05-timezone/`。
--
-- 幂等：可重复执行。查看现状：
--   select table_name, column_name, data_default from all_tab_columns
--    where data_default like '%AT TIME ZONE%' order by 1, 2;
--
-- 非分区表 23 列（本次执行，秒级；`ALTER` 只改元数据，不重写行）
--
alter table ALERT_CHANNELS           modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table API_CLIENTS              modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table API_TOKENS               modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table BLOCK_POLICIES           modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table BLOCK_RECORDS            modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table CONFIG_BACKUPS           modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table CREDENTIAL_PROFILES      modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table CREDENTIAL_PROFILES      modify UPDATED_AT     default (current_timestamp at time zone 'UTC');
alter table DEVICE_LEDGER            modify FIRST_SEEN     default (current_timestamp at time zone 'UTC');
alter table DEVICE_LEDGER            modify LAST_SEEN      default (current_timestamp at time zone 'UTC');
alter table LLDP_NEIGHBORS           modify COLLECTED_AT   default (current_timestamp at time zone 'UTC');
alter table PORT_CONFIG_SNAPSHOTS    modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table SWITCHES                 modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table SWITCHES                 modify UPDATED_AT     default (current_timestamp at time zone 'UTC');
alter table SWITCHES_DELETED_LOG     modify DELETED_AT     default (current_timestamp at time zone 'UTC');
alter table SWITCH_STATUS            modify UPDATED_AT     default (current_timestamp at time zone 'UTC');
alter table SWITCH_SVIS              modify COLLECTED_AT   default (current_timestamp at time zone 'UTC');
alter table TASK_RUNS                modify STARTED_AT     default (current_timestamp at time zone 'UTC');
alter table TOPOLOGY_NODE_LAYOUT     modify UPDATED_AT     default (current_timestamp at time zone 'UTC');
alter table USERS                    modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table WHITELISTS               modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table WHITELISTS               modify UPDATED_AT     default (current_timestamp at time zone 'UTC');
alter table WHITELIST_BINDINGS       modify CREATED_AT     default (current_timestamp at time zone 'UTC');
