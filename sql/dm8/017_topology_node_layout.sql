-- 拓扑版面校准基线（V7 §二十四 2026-10-30 增量、§7.4、§7.5）。
--
-- 给**已按 001~016 建过库**的环境用。**空库也要执行本文件**：001_schema.sql
-- 尚未合并这张表（V7 §30.27；原注释「001 已带这张表」是错的，跳过它会让
-- 019 的 `alter table TOPOLOGY_NODE_LAYOUT` 直接报错、整条迁移链断掉）。
-- 在业务用户 NETPULSE 下执行；本文件保存为 UTF-8，交给 disql 之前先转成 GBK（同 §7.4）。
--
-- **这张表是什么**：人工在 Visio 里整理过导出的拓扑文件、上传回写后，每台交换机
-- 在画布上的英寸坐标。导出与前端页面都按它出图（§24.2「校准基线优先、算法布局兜底」）。
--
-- **为什么进表而不是 .runtime / Redis**：仓库的口径是「运行参数不进表，业务事实进表」。
-- 校准是人工确认过的业务事实（类似 switches.is_top），要跨副本一致、要审计追溯
-- （谁在何时校准的），所以要正规建表 + 迁移，写入走审计（action='topology.layout'）。
--
-- 坐标单位是 **Visio 原生英寸**（PinX/PinY 原样），不存像素、不存格点——
-- 换算只发生在两个消费端（导出直接用；页面乘像素系数）。
-- 本脚本不发任何网络请求、不改任何既有行。

CREATE TABLE topology_node_layout (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id   BIGINT NOT NULL UNIQUE REFERENCES switches(id) ON DELETE CASCADE,
    x_in        DOUBLE NOT NULL,                     -- Visio PinX（英寸）
    y_in        DOUBLE NOT NULL,                     -- Visio PinY（英寸）
    updated_at  TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    updated_by  VARCHAR(450) NOT NULL                -- 用户名；450 = 150 字符 × 3（§7.3 加宽规则）
);

-- 校验：表在第 29 张；列与 netpulse/models.py::TopologyNodeLayout 一致。
SELECT COUNT(*) AS table_count FROM user_tables WHERE table_name = 'TOPOLOGY_NODE_LAYOUT';
SELECT column_name, data_type FROM user_tab_columns WHERE table_name = 'TOPOLOGY_NODE_LAYOUT' ORDER BY column_id;

COMMIT;
