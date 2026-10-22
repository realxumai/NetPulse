-- 012：switches 增加整机序列号列（V7 §4.3.1、§7.3、§7.4）
--
-- 为什么加：交换机登记页面要按台账核对在册设备的序列号（报修 / 资产盘点 / 换机比对）。
-- 此前库里只有型号与固件版本，两者都不唯一——同型号同固件的 77 台无法互认。
--
-- 值从哪来：ENTITY-MIB（RFC 4133）`entPhysicalSerialNum`，**只认 chassis 行**
-- （`entPhysicalClass = 3` 且 `entPhysicalContainedIn = 0` 且 serial 非空）。
-- 部件行（module / port / fan）上的号一律不选：2026-10-21 真机实测里，
-- 407（CE，V600R023）的光模块行带自己的部件号 `A4FBLBM`，111 / 2815 的 MPU
-- module 行还复制了整机号——「这行有号」不代表「这行是整机」。
-- 实测三台（111 S5720 / 2815 FutureMatrix S5735 / 407 eKitEngine S310）chassis
-- 判据全部成立；3172（V200R022）ENTITY 子树不响应（四列全 timeout），
-- 那台按「读不到」留空，不由探测或采集写入。
--
-- 回填纪律与 006 相同：**加列时不回填历史行**，也不在 .sql 里对全网发 SNMP。
-- 存量行的回填路径只有两条：对每台跑一次「重新探测」
-- （POST /switches/{id}/probe-mac-source），或等周期采集旁路列回写。
-- 探测 / 采集读不到时保持 NULL 不覆盖——分不清「没读到」与「设备真没有」时，不猜。
--
-- 长度 64：RFC 的 SnmpAdminString SIZE(0..32)，华为 ESN 实测 19 位
-- （21980106002SJ8602179）、FutureMatrix / CE 实测 12 位；留 64 字节余量。
ALTER TABLE switches ADD COLUMN serial_number VARCHAR(64);

COMMIT;

-- 校查
SELECT COUNT(*) AS total,
       SUM(CASE WHEN serial_number IS NULL THEN 1 ELSE 0 END) AS null_cnt
  FROM switches;
