-- 015：whitelists 增加 hostname 列（V7 §5.3.1、§7.4、§8.7）
--
-- 为什么加：白名单页要能看「这台设备的主机名」。现场核对资产时 MAC 和 IP
-- 都认不出是哪台机器，主机名（`FIN-PC-003`）是人能一眼对上的东西。
--
-- **与既有的 `device_name` 不是一回事，不做合并**：
--   - `device_name` 是运维起的名字（「三楼财务打印机」），只有人知道；
--   - `hostname` 是机器自报的名字（`FIN-PC-003`），理论上设备自己知道。
-- 合并成一列会让「这台机器自己叫什么」和「我们管它叫什么」互相覆盖。
--
-- **这一列只能人工登记，没有自动来源。** `device_ledger.hostname` 虽然存在，
-- 但建库至今 930 行全为空，且 `collect_store.py` 明确声明不写它（那里写的是
-- 「ip / hostname / vendor_oui / device_type / department / owner 由 IP 采集
-- 通道与人工维护」——而终端主机名的采集通道至今没接）。交换机 ARP 表只给
-- MAC↔IP，拿不到终端主机名；要自动获取必须接 DHCP lease、DNS PTR 或 NetBIOS
-- 其中一条，三条都不在当前范围内。
--
-- **所以不做「台账回落」**（不像 `ip_address` / `last_switch_ip` 那样从
-- `device_ledger` 现查）。原因不是怕多一次 JOIN，而是：一旦回落，编辑弹窗里
-- 显示空框、列表上却显示有值，用户会以为"保存没生效"，这比空着更难解释。
-- 等终端主机名采集真正落地时，再按 IP 那套做法（`hostname` + `hostname_source`
-- 两个字段一起返回）重构，而不是现在先埋一个半截的回落。
--
-- 容量口径与既有列一致：`checks.CHAR_CAP` 里的**字符数 × 3**
-- （本实例 `LENGTH_IN_CHAR=0`，VARCHAR 按字节算）。
--   hostname 100 字符 → 300。取 100 是按「人输入」的实际长度，不是按 DNS 规范
--   的 253——真有人贴一条 200 字符的 FQDN 进来，那更可能是贴错了一整行日志。
--
-- 回填纪律与 006 / 012 / 013 / 014 相同：**加列时不回填历史行**。
-- NULL 表示「没填」，与空字符串区分开——空串是"人确认了没有"，NULL 是"没录"。
ALTER TABLE whitelists ADD COLUMN hostname VARCHAR(300);

COMMIT;

-- 校查：新列存在且历史 293 行全部为 NULL（没有意外回填）。
SELECT COUNT(*) AS total,
       SUM(CASE WHEN hostname IS NULL THEN 1 ELSE 0 END) AS hostname_null
  FROM whitelists;
