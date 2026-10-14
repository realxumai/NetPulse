-- 006：switches 增加固件版本列（V7 §5.2 第 6 条、§5.6 第 2 条、§7.3）
--
-- 为什么加：`isolate_vlan` 的固件白名单以**固件版本**为键，不以型号为键——
-- §4.3.1 已实测同型号不同固件行为不同（S5735S-L 两台，一台走私有表一台走 CLI），
-- 按型号套结论会把一台的结论安到另一台上。
--
-- 2026-10-14 定案走方向②（§5.6 第 2 条）：`isolate_vlan` 只在已实测支持该命令的
-- 固件上执行，其余固件一律降级为 `shutdown`，且降级必须在 block_records 与
-- detection_events 里显式留痕（§5.2 第 6 条）。判定要拿这台的固件串，库里得先有它。
--
-- 值从哪来：`mac_probe.parse_sysdescr()` 一直都在从 sysDescr 里按 `V<三位>R<三位>`
-- 抽这个串，只是此前没落库。回写与 `model` 同一条纪律：**认不出时保持原值不动，
-- 不用 NULL 覆盖**——覆盖掉之后就分不清是「这次没读到」还是「设备真没有固件版本」。
--
-- 顺带解决 §十八 的一条遗留：固件升级后不会自动重探 mac_source，原先缺的就是
-- 「一份能比对的固件快照」。现在快照有了，**「版本一变就自动重探」仍未实现**。
--
-- 长度 32：实测最长的是 V200R022C00SPC500 / V600R023C00SPC500，18 字符。
-- 不设 NOT NULL，与 ORM 的 nullable 语义一致；存量行留 NULL 表示「还没探测过」。

ALTER TABLE switches ADD COLUMN firmware_version VARCHAR(32);

COMMIT;

-- 核查
SELECT COUNT(*) AS total,
       SUM(CASE WHEN firmware_version IS NULL THEN 1 ELSE 0 END) AS null_cnt
  FROM switches;
