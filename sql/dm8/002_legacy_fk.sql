-- 只用于已经按旧脚本建过、外键仍是 ON DELETE CASCADE 的库。
-- 空库不要执行本文件。列不全的旧库按 001_schema.sql 重建。
-- 先查出外键名并 DROP，再执行下面的 ADD CONSTRAINT。本文件里的查询是注释。
--
-- 2026-10-15 实测（`test/2026-10-15-offline-fixtures/run_legacy_002_007.py`，场景 A）：
--   执行前 config_backups 的外键 = CASCADE（删父记录成功，子记录跟着没）
--   原样执行本文件 → 外键变成 CONFIG_BACKUPS_SWITCH_ID_FKEY / NO ACTION
--                   → 删父记录被 [-6607] 违反参考约束 挡住
--   **条数 1 → 1**：达梦的 ADD CONSTRAINT 是**替换**同列旧外键，不是并存。
-- 所以下面那句「先手工 DROP」并不必要，直接跑也能改掉行为；
-- 保留它是因为多一条外键的库（更早的手工改法）仍需要先清干净。
--
-- 另一件事：**本文件描述的那个库状态在 git 里不存在**——001_schema.sql 的第一个
-- 提交（117f003）里 config_backups / task_runs 就已经是 RESTRICT 了。
-- 所以它一直没有可复现的目标库，也就一直没有执行记录（没有受害者就没有人踩到）。
-- 验证用的 CASCADE 形态是合成的，见 legacy_001_fk_cascade.sql。

-- 先查出外键名再删除，然后按下面的名字重建。不写 DROP CONSTRAINT IF EXISTS。
-- SELECT constraint_name FROM user_constraints
--  WHERE table_name = 'CONFIG_BACKUPS' AND constraint_type = 'R';
-- ALTER TABLE config_backups DROP CONSTRAINT <constraint_name>;
ALTER TABLE config_backups ADD CONSTRAINT config_backups_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;

-- task_runs 同样先查后删，再执行：
ALTER TABLE task_runs ADD CONSTRAINT task_runs_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;
