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
-- 分区表 4 列（T3b）：**只在维护窗口执行**。
--
-- 达梦分区表上 `ALTER ... MODIFY ... DEFAULT` 是否只是元数据操作**没有实测过**，
-- 所以先量一次再决定一次做还是分表做：
--   python3 test/2026-11-05-timezone/measure_alter.py --table API_IDEMPOTENCY
-- 数据量（2026-11-05）：API_IDEMPOTENCY 0 行 / AUDIT_LOGS 2,758 /
-- DEVICE_LOCATION_HISTORY 2,677 / DETECTION_EVENTS 923,678。
-- 前两张小、可先做；`detection_events` 近百万行，即使只改元数据也可能排到
-- 表锁后面，所以整体留维护窗口。
--
alter table API_IDEMPOTENCY          modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table AUDIT_LOGS               modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table DETECTION_EVENTS         modify CREATED_AT     default (current_timestamp at time zone 'UTC');
alter table DEVICE_LOCATION_HISTORY  modify CHANGED_AT     default (current_timestamp at time zone 'UTC');
