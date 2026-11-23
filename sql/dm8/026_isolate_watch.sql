-- 026：isolate_watch（阶段 2 按端口状态，2026-11-19 P5）
--
-- **按端口一行，不按 MAC 一行**：一个口上同时插入白名单与未授权设备时，
-- 按单条 MAC 判会得出相反结论（「恢复」与「关闭」同时成立）。唯一键
-- `(switch_id, port_ifindex)`；`block_record_id` 也唯一，一条隔离记录只对应一行。
--
-- 状态：
--   isolated    仍在隔离 VLAN 中，系统可继续判定
--   restored    已自动/人工恢复到授权 VLAN（端口不再处于隔离态）
--   manual_wait 已停止自动动作（升级 shutdown、入口嫌疑、固件不支持等），等人工
--
-- 计数口径：只有该台**成功的周期轮** +1；失败/不可达/被跳过/同 token 不 +1；
-- trap 探测不 +1（`task_runs.message.probe_reason='trap'` 排除）；无 MAC 清零。
CREATE TABLE isolate_watch (
    id                     BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id              BIGINT NOT NULL,
    port_ifindex           INTEGER NOT NULL,
    block_record_id        BIGINT NOT NULL,
    last_unauthorized_mac  VARCHAR(17),
    consecutive_scans      INTEGER DEFAULT 0,
    last_scan_token        VARCHAR(64),
    state                  VARCHAR(20) DEFAULT 'isolated',
    hold_enforce           TINYINT DEFAULT 0,
    first_seen             TIMESTAMP,
    last_seen              TIMESTAMP,
    created_at             TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    updated_at             TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CONSTRAINT uq_isolate_watch_port UNIQUE (switch_id, port_ifindex),
    CONSTRAINT uq_isolate_watch_record UNIQUE (block_record_id)
);

COMMIT;
