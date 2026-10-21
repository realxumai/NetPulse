-- 009：switches 增加 is_top
--
-- 多台顶层交换机靠路由互联，LLDP 图里可以没有它们之间的边。
-- 人在登记页标记。默认否。本脚本只加列，不把任何一台写成顶层。

ALTER TABLE switches ADD is_top TINYINT DEFAULT 0;

SELECT COLUMN_NAME, DATA_DEFAULT
  FROM USER_TAB_COLUMNS
 WHERE TABLE_NAME = 'SWITCHES'
   AND COLUMN_NAME = 'IS_TOP';
