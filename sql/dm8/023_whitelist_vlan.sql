-- 023：whitelists 增加授权 VLAN 四列（2026-11-19，隔离 VLAN 改造 P1）
--
-- 白名单需要一条「这台设备被授权使用哪个 VLAN」的静态属性，供隔离 VLAN 恢复时
-- 作为目标 VLAN（计划 D1/D3）。**它是授权属性，不是采集观测值**：
--   - 初始化一次后人工维护，不随每轮采集自动刷新；
--   - 「当前位置的 VLAN」仍只在 switch_ports.access_vlan，本表不存副本；
--   - 列表接口把两者分成 current_vlan / authorized_vlan 两列展示。
--
-- 四列全部可空、不写默认值。NULL 表示「没有授权 VLAN」，与「授权 VLAN=1」不同，
-- 也不允许把 NULL 猜成 1 或端口原 VLAN。判定路径本期不读这些列（P1 只做数据与界面）。
--
-- 来源与时间戳的语义不许混用：
--   vlan_source          manual / observed / observed_stale
--   vlan_initialized_at  「这条授权值何时被写入」
--   vlan_observed_at     「这个值来自哪一刻的配置证据」
-- 初始化时 observed 要求终端在线且配置证据新鲜；离线或证据超龄只能写
-- observed_stale，保留已知值但不冒充实时。
--
-- 回填纪律与 006 / 012 / 013 / 014 / 015 相同：**本脚本不回填历史行**。
-- 初始化由 `python -m netpulse.whitelist_vlan` 单独执行（默认 dry-run）。
ALTER TABLE whitelists ADD COLUMN authorized_vlan INTEGER;
ALTER TABLE whitelists ADD COLUMN vlan_source VARCHAR(20);
ALTER TABLE whitelists ADD COLUMN vlan_initialized_at TIMESTAMP;
ALTER TABLE whitelists ADD COLUMN vlan_observed_at TIMESTAMP;

COMMIT;

-- 校查：四列存在，且历史行没有被本脚本意外回填。
SELECT COUNT(*) AS total,
       SUM(CASE WHEN authorized_vlan IS NULL THEN 1 ELSE 0 END) AS vlan_null,
       SUM(CASE WHEN vlan_source IS NULL THEN 1 ELSE 0 END) AS source_null,
       SUM(CASE WHEN vlan_initialized_at IS NULL THEN 1 ELSE 0 END) AS initialized_null,
       SUM(CASE WHEN vlan_observed_at IS NULL THEN 1 ELSE 0 END) AS observed_null
  FROM whitelists;
