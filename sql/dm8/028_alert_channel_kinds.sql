-- 028：告警通道的类别（2026-11-19 P5，D9）
--
-- 设备状态摘要与准入摘要**分开投递**，通道用 `kinds` 声明收哪一类：
--   - `device_status`：原有通道（默认值）只收设备状态；
--   - `admission`：准入事件（隔离/恢复/保持/升级 shutdown/人工等待）。
-- 可以同时包含两者，用逗号分隔（`device_status,admission`）。
--
-- **默认只收设备状态**：新列加进来不能让现有通道突然开始收到准入事件——
-- 那会让本来只发状态告警的群收到「某个口被隔离了」，是行为扩大而不是兼容。
ALTER TABLE alert_channels ADD COLUMN kinds VARCHAR(64) DEFAULT 'device_status';

COMMIT;

SELECT COUNT(*) AS total,
       SUM(CASE WHEN kinds LIKE '%admission%' THEN 1 ELSE 0 END) AS admission_on
  FROM alert_channels;
