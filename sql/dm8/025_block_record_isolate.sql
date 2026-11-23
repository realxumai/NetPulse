-- 025：block_records 增加 isolated VLAN 目标（2026-11-19，隔离 VLAN 改造 P3）
--
-- 隔离动作的阻断记录必须能回答「当时把它挪进了哪个 VLAN」，否则：
--   - `block_effect` 无从判断端口是否还在隔离态；
--   - 人工解除时草稿没有目标；
--   - 升级为 shutdown 后原始信息丢失。
--
--   original_vlan     阻断前快照里的 access VLAN（已有列）
--   isolate_vlan_id   本次 request 的隔离目标 VLAN（本列新增）
--
-- 历史行可空、不回填：旧记录的目标只可能出现在 `cmd_sent` 的
-- `port default vlan N` 里，读取方按需从那里解析；解析不出按「未知」处理，
-- 不得猜成 3500。
ALTER TABLE block_records ADD COLUMN isolate_vlan_id INTEGER;

COMMIT;

SELECT COUNT(*) AS total,
       SUM(CASE WHEN isolate_vlan_id IS NULL THEN 1 ELSE 0 END) AS isolate_null
  FROM block_records;
