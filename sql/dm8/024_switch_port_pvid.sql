-- 024：switch_ports 增加实时 PVID 两列（2026-11-19，隔离 VLAN 改造 P3）
--
-- 隔离动作 `port default vlan <id>` 的效果**不能**用 `access_vlan` 判：
-- 那一列来自配置备份，端口下发后不回写（AGENTS 单一真相原则）。`admin_status`
-- 也只回答 shutdown 这条动作。所以采集一轮的真实 PVID 必须单独落库。
--
--   pvid             Q-BRIDGE `dot1qPvid.<bridge_port>`，经 `dot1dBasePortIfIndex`
--                    映射到 ifIndex 后按 switch_id + port_ifindex 写
--   pvid_observed_at 「这个 PVID 值来自哪一刻的采集」
--
-- 写入纪律：
--   - 只在该列真的采到时写（pvid 与 pvid_observed_at 同一次写入）；
--   - 列残 / 读不到 / 本轮没采（T4 降频）时**保留旧值**，不写 NULL；
--   - NULL 表示「从未采到」，与「PVID=1」不同。
-- 有未释放 isolate 记录的交换机每轮都采这一档（绕过 T4 降频），见 collect_worker。
--
-- 本脚本不回填历史行（回填值不是观测值）。新列可空、无默认值。
ALTER TABLE switch_ports ADD COLUMN pvid INTEGER;
ALTER TABLE switch_ports ADD COLUMN pvid_observed_at TIMESTAMP;

COMMIT;

SELECT COUNT(*) AS total,
       SUM(CASE WHEN pvid IS NULL THEN 1 ELSE 0 END) AS pvid_null
  FROM switch_ports;
