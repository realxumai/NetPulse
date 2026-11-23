-- 029：detection_events 按台取时间线（2026-11-23，批次 2，V7 §8.8）
--
-- 台账详情抽屉的「操作时间线」要按 `switch_id` 取这台的四类阻断事件
-- （isolate_applied / enforce_sent / enforce_failed / block_drift）。
-- 这张表 840 万行，现有索引只有 `(created_at, event_type)` 与 `mac_address`，
-- 按台过滤会扫整个时间分区。
--
-- **只加索引，不动列、不动表**：时间线读路径另带 `created_at` 下界，
-- 分区裁剪仍然生效；本地索引（不写 GLOBAL），与 `ix_event_time_type` 一致。
CREATE INDEX ix_event_switch ON detection_events(switch_id, created_at);

COMMIT;

SELECT COUNT(*) AS ix_rows
  FROM user_indexes
 WHERE index_name = 'IX_EVENT_SWITCH';