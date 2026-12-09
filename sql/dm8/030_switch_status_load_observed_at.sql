-- 030：switch_status 增加负载最后尝试读取时间（2026-12-09，V7 §7.4 第 27 张表 / §26.6）
--
-- 起因：设备不可达后负载永不重读，`record_sample(load=None)` 按“这轮没试，旧值保留”
-- 保留 `cpu_percent` / `mem_percent`，而库里没有读数时间。实测 3172 的 CPU/内存
-- 已 159 小时未更新，页面仍显示 4% / 14%，看起来像当前值。
--
--   load_observed_at  最近一次**尝试**读取负载的时刻；NULL = 从未读过。
--                     不是写入时间：`updated_at` 每次探测都会刷新，不能代表负载读数。
--
-- 写入纪律（2026-12-09）：
--   - 本轮没轮到 / 设备不可达（`load=None`）时**不动** `cpu/mem` 与 `load_observed_at`；
--   - 读了但没读到（`{"cpu": None, ...}`）如实写 NULL，时间戳照常前进；
--   - 未配置凭证时清值 + 清时间戳。
--
-- 本文件保存为 UTF-8 和既有 sql/dm8 脚本一致；**交给 disql 前先转成 GBK**
-- （disql 按 GBK 预扫描，UTF-8 的标点会把换行吃进注释）。
-- 在业务用户 NETPULSE 下执行。
--
-- 执行顺序：本脚本 → 后端代码 → 前端静态文件 → 重启 7 个 unit。
-- 本脚本只跑一次（`ALTER TABLE` 不可重复执行）；T1 先查列是否存在。
-- 回填只填 NULL：重复执行不会覆盖上线后的真实读数。

ALTER TABLE switch_status ADD COLUMN load_observed_at TIMESTAMP;

COMMIT;

-- 回填：取该台 5m 桶里最后一次成功负载读数的桶起点（±5 分钟近似）。
-- 5m 桶只保留 7 天；回填不到就保持 NULL，界面显示“读数时间未知”。
UPDATE switch_status s
   SET load_observed_at = (
       SELECT MAX(h.bucket_at)
         FROM switch_status_history h
        WHERE h.switch_id = s.switch_id
          AND h.granularity = '5m'
          AND (h.cpu_samples > 0 OR h.mem_samples > 0))
 WHERE s.load_observed_at IS NULL;

COMMIT;

SELECT COUNT(*) AS total,
       SUM(CASE WHEN load_observed_at IS NULL THEN 1 ELSE 0 END) AS unknown,
       SUM(CASE WHEN load_observed_at IS NOT NULL THEN 1 ELSE 0 END) AS known
  FROM switch_status;