-- 010：lldp_neighbors 增加 remote_port_id
--
-- 对端用 lldpRemPortId 报出本机端口名。GE 与 XGE 末段相同时，本机索引用不上，
-- 就靠这个名字把邻居补到正确的口。本脚本只加列，不回填。

ALTER TABLE lldp_neighbors ADD remote_port_id VARCHAR(100);

SELECT COLUMN_NAME
  FROM USER_TAB_COLUMNS
 WHERE TABLE_NAME = 'LLDP_NEIGHBORS'
   AND COLUMN_NAME = 'REMOTE_PORT_ID';
