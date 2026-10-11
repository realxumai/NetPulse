-- 只用于已经按旧脚本建过、外键仍是 ON DELETE CASCADE 的库。
-- 空库不要执行本文件。列不全的旧库按 001_schema.sql 重建。
-- 先查出外键名并 DROP，再执行下面的 ADD CONSTRAINT。本文件里的查询是注释。

-- 先查出外键名再删除，然后按下面的名字重建。不写 DROP CONSTRAINT IF EXISTS。
-- SELECT constraint_name FROM user_constraints
--  WHERE table_name = 'CONFIG_BACKUPS' AND constraint_type = 'R';
-- ALTER TABLE config_backups DROP CONSTRAINT <constraint_name>;
ALTER TABLE config_backups ADD CONSTRAINT config_backups_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;

-- task_runs 同样先查后删，再执行：
ALTER TABLE task_runs ADD CONSTRAINT task_runs_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;
