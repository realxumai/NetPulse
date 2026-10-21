-- 011：switches 增加 admission_exempt
--
-- 服务器区整台不做准入。人在登记页标记，不按名称或描述推断。
-- 本脚本只加列，不把任何一台写成不做准入。

ALTER TABLE switches ADD admission_exempt TINYINT DEFAULT 0;

SELECT COLUMN_NAME, DATA_DEFAULT
  FROM USER_TAB_COLUMNS
 WHERE TABLE_NAME = 'SWITCHES'
   AND COLUMN_NAME = 'ADMISSION_EXEMPT';
