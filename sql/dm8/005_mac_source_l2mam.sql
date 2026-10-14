-- 005：MAC 采集路径增加华为私有 MIB 一级（V7 §4.3.1）
--
-- 背景：现场 S5720-52P-LI-AC / V200R010C00SPC600 的 Q-BRIDGE
-- dot1qTpFdbPort 在 agent 树里不存在（2026-10-14 按原文真身
-- 1.3.6.1.2.1.17.7.1.2.2.1.2 复核，抽检 12 台全部响应且确为 0 行，此结论维持），
-- 但动态 MAC 地址表可以从华为私有 HUAWEI-L2MAM-MIB 的 hwdbDynFdbTable 读到
-- （同一次抓取对账：SNMP 416 / CLI 418，交集 416，一致率 99.5%，
--   VLAN 与端口 ifIndex 各 400/400 吻合）。
--
-- ⚠ 原文这里还并列写着「dot1dTpFdbPort 在 agent 树里不存在」，**那一半是错的**，
--   2026-10-14 更正：原测用的 OID `.4.3.1.1.2` 不存在（`.4.3.1.1` 是
--   not-accessible 的 dot1dTpFdbAddress），真身 `1.3.6.1.2.1.17.4.3.1.2`
--   实测**全网 59 台可读设备全部有行、0 台空列**，现已升级为标准兜底表。
--   **本迁移本身不受影响**：新增的 'snmp_l2mam' 值与约束重建照样成立。
--
-- 所以取数路径现在是四级不是两级（V7 §4.3.1）：
--   unknown -> snmp(Q-BRIDGE) -> snmp_l2mam(私有 2011/56813 两棵)
--             -> snmp(BRIDGE-MIB 兜底) -> cli
--
-- snmp 与 snmp_l2mam 都不占 SSH 会话，K_i 只看是否走 SNMP，不看用哪张 MIB。
--
-- 先删约束再重建：CHECK 里加了新值，旧约束会拒绝它。
-- 列本身不加宽——'snmp_l2mam' 是 10 个字符，VARCHAR(10) 刚好，够用。

ALTER TABLE switches DROP CONSTRAINT ck_switches_mac_source;

-- 清掉可能存在的非法值，避免加约束失败
UPDATE switches SET mac_source = 'unknown'
 WHERE mac_source IS NULL
    OR mac_source NOT IN ('unknown', 'snmp', 'snmp_l2mam', 'cli');

ALTER TABLE switches ADD CONSTRAINT ck_switches_mac_source
    CHECK (mac_source IN ('unknown', 'snmp', 'snmp_l2mam', 'cli'));

COMMIT;

-- 核查
SELECT mac_source, COUNT(*) AS cnt
  FROM switches
 GROUP BY mac_source
 ORDER BY mac_source;