-- 008：去掉 switch_ports.link_type 的默认值
--
-- 2026-10-19 的旁路采集没有读 `port link-type`。列上的默认值 access
-- 把没观察到的配置写成了 access，PVID 又被写进 access_vlan。
-- 界面「链路」列就是这一列。id=111（192.127.241.26）的
-- GigabitEthernet0/0/8 与 GigabitEthernet0/0/52 在 2026-10-17 的
-- running-config 里是 trunk，库里仍显示 access。
--
-- 本脚本只去掉默认值。不改已有行。那 2301 行留到后续单独修正。
-- 空库若已按现行 001_schema.sql 建表，本列本来就没有默认值，再执行一次也只是把默认值明确成空。

ALTER TABLE switch_ports MODIFY link_type VARCHAR(20) DEFAULT NULL;

-- 核查：DATA_DEFAULT 应为空。不改写已有行。
SELECT COLUMN_NAME, DATA_DEFAULT
  FROM USER_TAB_COLUMNS
 WHERE TABLE_NAME = 'SWITCH_PORTS'
   AND COLUMN_NAME = 'LINK_TYPE';
