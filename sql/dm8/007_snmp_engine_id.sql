-- 007：switches 增加 SNMPv3 engineID 列（V7 §7.6.9.7、§21.6.2）
--
-- 为什么加：§7.6.9.7 原来写「不存 engineID」，那条讲的是**轮询侧**——PySNMP 做
-- 客户端时每次查询都能现场做 engineID discovery，所以没有存的理由。**Trap 接收侧
-- 不一样**：trap-listener 是常驻进程，USM 配置必须先于收包存在，没有「每次现场
-- discovery」这一说。按 net-snmp 官方 wiki，v3 **TRAP**（区别于 INFORM）的权威引擎
-- 是**发送方**，接收端必须为每台设备各配一条绑定其 engineID 的 usmUser：
--
--     createUser -e <该设备 engineID> <user> <auth> <authKey> <priv> <privKey>
--
-- 落到 PySNMP 7.1.30 是 config.add_v3_user(..., securityEngineId=<OctetString>)，
-- 不是 securityName ——usmUserEntry 的索引虽然是 (securityEngineId, securityName)，
-- 但 securityName 就是用户名（源码里 if securityName is None: securityName = userName）。
--
-- 真正的原因是密钥本地化。add_v3_user 里：
--     localAuthKey = AUTH_SERVICES[authProtocol].localize_key(masterAuthKey, securityEngineId)
--     localPrivKey = PRIV_SERVICES[privProtocol].localize_key(authProtocol, masterPrivKey, securityEngineId)
-- 用的是 securityEngineId。USM 密钥本地化（RFC 3414 A.2）依赖引擎 ID，同一个口令在不同
-- engineID 下派生出**不同的**本地化密钥。所以 engineID 传错，即使 authKey/privKey 口令
-- 完全正确也验签失败——net-snmp 的 createUser -e <engineID> 解决的不是索引，是本地化。
--
-- 已本地回环实测通过（A 正例收到 / B 不传收不到 / C 传错收不到），
-- 见 test/2026-10-14-trap-v3-loopback/ 与 V7 §15.10 第 6 条。真机未测。
--
-- 77 台设备共用两个采集档案与这条机制并不冲突：同一个 userName 配不同 securityEngineId
-- 调多次，即为每台设备注册一条。
--
-- 所以那条结论**收窄了适用范围，不是被推翻**：轮询侧仍然不存。
--
-- 为什么明文存，不加密：engineID 不是密钥。`snmpEngineID.0`（1.3.6.1.2.1.1.5.0）
-- 用一次普通 SNMP GET 就能公开读到，加密只会凭空造出一个新的读取障碍——而 §7.6.9.7
-- 对密钥本来就强调「NetPulse 侧不参与」，engineID 更没有理由例外。它不进
-- credential_profiles，也不进任何 *_encrypted 列。
--
-- 值从哪来：采集时顺带读一次 1.3.6.1.2.1.1.5.0 更新，不新增探测任务。这是
-- LibreNMS `devices.features` 那种「探测一次、落库复用」的做法（V7 §1.6）。
-- 回写纪律与 firmware_version 相同：**认不出时保持原值不动，不用 NULL 覆盖**。
--
-- 设备重建后 engineID 会变（§7.6.9.7 的原理由）。所以 §21.6.6 的 trap 接收端配置在
-- 本列为空时**拒绝 apply 并报错**，不静默配错——本列的值错了，接收端就会静默收
-- 不到那台的 trap，而设备侧一切正常，排查起来极难。
--
-- 长度 128：engineID 是 5~32 字节的十六进制串（实测形如 80007DB0304F9389D2360，
-- 即 20 字节 40 字符）。128 给足余量，且不设 NOT NULL，与 ORM 的 nullable 语义
-- 一致；存量行留 NULL 表示「还没探测过」，此时 §21.6 对该台记 refused。

ALTER TABLE switches ADD COLUMN snmp_engine_id VARCHAR(128);

COMMIT;

-- 核查
SELECT COUNT(*) AS total,
       SUM(CASE WHEN snmp_engine_id IS NULL THEN 1 ELSE 0 END) AS null_cnt
  FROM switches;