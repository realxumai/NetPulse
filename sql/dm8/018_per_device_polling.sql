-- 逐设备独立轮询（V7 §2.5.2，2026-11-03 大改：整轮 → 每设备一台一个排程）。
--
-- 给**已按 001~017 建过库**的环境用。**空库也要执行本文件**：001_schema.sql
-- 尚未合并本增量（本文件是当前唯一来源，后续并入 001；见 V7 §30.27）。
-- 在业务用户 NETPULSE 下执行；本文件保存为 UTF-8，交给 disql 之前先转成 GBK（同 §7.4）。
--
-- **只增不改**：这两列旧代码不读（回滚后忽略），索引对新旧代码都只增开销。
--
-- switches.poll_seq：每台设备自己的轮询计数。原来 T1~T4 档位与负载降频按
-- `round_no % every`（全局轮次）算；整轮取消后改用每台自己的计数（`poll_seq % every`），
-- Redis 丢失或进程重启都不会打乱档位节奏。
--
-- switches.last_poll_token：一次轮询的幂等键。`persist_switch` 用它做 token 栅栏——
-- 同一个 token 重试不会把 `miss_rounds` 推进两次（那会把在线终端误判离线）。
--
-- task_runs(switch_id, started_at)：逐设备后 task_runs 从 576 行/天涨到约 4.4 万行/天
-- （77 台 × 576 次/天），180 天约 800 万行。按台查历史（中断判定、租约、界面）必须有这个索引。

ALTER TABLE switches ADD poll_seq BIGINT DEFAULT 0;
ALTER TABLE switches ADD last_poll_token VARCHAR(64);

CREATE INDEX idx_task_runs_switch_started ON task_runs (switch_id, started_at);

-- 校验：两列到位 + 索引到位。
SELECT column_name, data_type FROM user_tab_columns
 WHERE table_name = 'SWITCHES' AND column_name IN ('POLL_SEQ', 'LAST_POLL_TOKEN');
SELECT index_name, column_name FROM user_ind_columns
 WHERE table_name = 'TASK_RUNS' ORDER BY index_name, column_position;

COMMIT;
