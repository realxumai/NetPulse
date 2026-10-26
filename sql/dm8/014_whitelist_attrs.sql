-- 014：whitelists 增加资产属性列（V7 §5.3.1、§7.4、§8.7）
--
-- 为什么加：白名单页原来只到「设备名 / 类型 / 部门 / 使用人」，现场做资产
-- 核对时这四项对不上 CMDB。补四列：
--   ① `device_model`（设备型号）与既有的 `device_type`（类型）**不是一回事**：
--      类型是 PC / 打印机 / 摄像头这种分类，型号是 S5735S-S48T4X-A、
--      ThinkPad T14 这种具体规格。混进一列会让分类字段既当类别又当规格，
--      后面按类型统计时必然被型号值污染。
--   ② `location`（位置）是**物理位置**（楼栋 / 楼层 / 区域 / 工位），
--      与 `department`（部门）正交：一台设备"属于研发部"和"放在 3F 东区 305"
--      是两个独立事实，可以一个知道一个不知道。
--   ③ `asset_code`（资产编码）是资产台账的主键。**这里不加唯一约束**——
--      编码的唯一性由外部 CMDB 保证；本地加 UNIQUE 会在"换机沿用编码"
--      时先撞约束，把正常运维动作挡在门外，而换机恰恰是最常见的场景。
--   ④ `remark`（备注）自由文本，记「临时借用」「待报废」「无资产标签」
--      这类没有列能表达的事。
--
-- **「最近一次所在交换机 IP / 端口」不加列。** 它是采集观测事实，真相来源是
-- `device_ledger.current_switch_id` / `current_port_name`，每轮采集持续刷新。
-- 在 whitelists 上存一份副本会立刻与台账分叉（违反单一真相原则，见 AGENTS.md
-- 「端口下发的变更不回写 switch_ports 配置列」同一条思路），而且白名单里
-- 有 20 条在离线状态、位置本来就该为空，存副本等于把「当时那一刻」固化下来。
-- 所以列表接口现查现拼：whitelists LEFT JOIN device_ledger LEFT JOIN switches。
--
-- 容量口径与既有列一致：`checks.CHAR_CAP` 里的**字符数 × 3**
-- （本实例 `LENGTH_IN_CHAR=0`，VARCHAR 按字节算）。
--   device_model 100 字符 → 300；location 100 → 300；
--   asset_code   50  字符 → 150；remark   200 → 600。
--
-- 回填纪律与 006 / 012 / 013 相同：**加列时不回填历史行**。
-- NULL 表示「没填」，与空字符串区分开——空串是"人确认了没有"，NULL 是"没录"。
ALTER TABLE whitelists ADD COLUMN device_model VARCHAR(300);
ALTER TABLE whitelists ADD COLUMN location VARCHAR(300);
ALTER TABLE whitelists ADD COLUMN asset_code VARCHAR(150);
ALTER TABLE whitelists ADD COLUMN remark VARCHAR(600);

COMMIT;

-- 校查
SELECT COUNT(*) AS total,
       SUM(CASE WHEN device_model IS NULL THEN 1 ELSE 0 END) AS model_null,
       SUM(CASE WHEN location IS NULL THEN 1 ELSE 0 END) AS location_null,
       SUM(CASE WHEN asset_code IS NULL THEN 1 ELSE 0 END) AS asset_null,
       SUM(CASE WHEN remark IS NULL THEN 1 ELSE 0 END) AS remark_null
  FROM whitelists;
