-- 004：交换机 MAC 采集路径分叉（V7 §4.3.1）
--
-- ⚠ **本脚本已被 005 接续。** 它建立的是**两级**约束
--   ('unknown', 'snmp', 'cli')；V7 §4.3.1 后来加了华为私有 MIB 一级，
--   变成 ('unknown', 'snmp', 'snmp_l2mam', 'cli')。
--   **旧库必须连着跑 004 再跑 005**，只跑 004 会让 `snmp_l2mam` 写不进去。
--   001_schema.sql 里已经是四级约束，不需要再跑这两个脚本。
--
-- 001_schema.sql 已含这两列，本脚本供**已建好的旧库**增量使用。
-- 建表脚本与本脚本只差这一段，不要两处都跑。
--
-- mac_source 默认 'unknown' 而不是 'snmp'：一台没探测过的设备若直接按 SNMP 采 FDB，
-- 在不提供 dot1qTpFdbTable 的固件上会拿到一次「成功但 0 行」的结果。§4.3 的空表语义
-- 会把它当成「这台交换机没有 MAC」，于是按 §4.5 把指向它的台账行推进 miss_rounds，
-- 静默把在线终端打成离线。见 V7 §4.3.1。
--
-- CHECK 约束加不上就多半是列里有非法值，所以先加列、再清理、最后加约束。
-- mac_source 不设 NOT NULL，与 ORM 的 nullable 语义保持一致。

ALTER TABLE switches ADD COLUMN mac_source VARCHAR(10) DEFAULT 'unknown';

ALTER TABLE switches ADD COLUMN mac_source_checked_at TIMESTAMP;

UPDATE switches SET mac_source = 'unknown'
 WHERE mac_source IS NULL OR mac_source NOT IN ('unknown', 'snmp', 'cli');

ALTER TABLE switches ADD CONSTRAINT ck_switches_mac_source
    CHECK (mac_source IN ('unknown', 'snmp', 'cli'));

COMMIT;

-- 核查
SELECT COUNT(*) AS total,
       SUM(CASE WHEN mac_source = 'unknown' THEN 1 ELSE 0 END) AS unknown_cnt,
       SUM(CASE WHEN mac_source = 'snmp'    THEN 1 ELSE 0 END) AS snmp_cnt,
       SUM(CASE WHEN mac_source = 'cli'     THEN 1 ELSE 0 END) AS cli_cnt
  FROM switches;