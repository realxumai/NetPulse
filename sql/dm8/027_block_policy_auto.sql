-- 027：策略上的阶段 2 两个开关（2026-11-19 P5，D8）
--
-- `auto_restore` / `escalate_after` **只能人工显式开启**：
--   - auto_restore=1：隔离口只剩白名单设备时，按白名单 authorized_vlan 自动恢复；
--   - escalate_after=N（最小 1，典型 3）：未授权 MAC 连续 N 次成功周期扫描后自动 shutdown。
-- 两者默认都不开。`ENFORCE_MODE` 还必须为 `apply` 才写设备；off/dry_run 只判定、记事件。
--
-- 不把「次数」写死成 3：阈值是业务口径，改它不该改代码；也不接受 0/负数。
ALTER TABLE block_policies ADD COLUMN auto_restore TINYINT DEFAULT 0;
ALTER TABLE block_policies ADD COLUMN escalate_after INTEGER;

COMMIT;

SELECT COUNT(*) AS total,
       SUM(CASE WHEN auto_restore = 1 THEN 1 ELSE 0 END) AS auto_restore_on,
       SUM(CASE WHEN escalate_after IS NOT NULL THEN 1 ELSE 0 END) AS escalate_on
  FROM block_policies;
