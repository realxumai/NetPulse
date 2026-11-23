"""按字符数卡住人可读字段。列宽是字节，达梦这台实例按字节计。"""

from netpulse.errors import ApiError

CHAR_CAP = {
    "device_name": 100,
    "name": 100,
    "profile_name": 100,
    "department": 50,
    "owner": 50,
    "device_type": 50,
    # 白名单资产属性（2026-10-26，sql/dm8/014_whitelist_attrs.sql）。
    # 型号与「类型」分开：类型是分类，型号是规格。
    "device_model": 100,
    "location": 100,
    "asset_code": 50,
    "remark": 200,
    # 主机名（2026-10-26，sql/dm8/015_whitelist_hostname.sql）。FQDN 上限 253
    # 个字符，这里卡 100 是按「人输入」的实际长度取的，不是按 DNS 规范——真有人
    # 贴一条 200 字符的 FQDN 进来，那更可能是贴错了一整行日志。
    "hostname": 100,
    "port_name": 64,
    "username": 50,
    "snmp_v3_user": 21,
}

# SNMP 版本与算法枚举。见 V7 §7.6.9。
# 枚举取「PySNMP 支持」与「华为 VRP 支持」的交集，不是把库的枚举照抄过来。
# PySNMP 另有 SHA-2 系列，华为 authentication-mode 只有 md5 / sha，故不开放。
SNMP_VERSIONS = frozenset({"v1", "v2c", "v3"})
AUTH_PROTOCOLS = frozenset({"MD5", "SHA"})
PRIV_PROTOCOLS = frozenset({"DES", "3DES", "AES-128", "AES-192", "AES-256"})
PROFILE_KINDS = frozenset({"snmp", "ssh"})

# ★ `isolate_vlan` 已于 2026-11-19 恢复（计划 P3，V7 §5.2 恢复条件②已拍板）。
#
# ISOLATE_VLAN_CONFIRMED_FIRMWARES：隔离动作的固件白名单，**9 条**，
# 来源 `test/2026-10-21-firmware-whitelist/results.json`（2026-11-19 从 8 份
# `c3_*.txt` 重建；2026-11-20 追加 `.27` 的 R024；校验
# `test/2026-11-19-plan/check_isolate_evidence.py`）。
# 入册只认行为证据：下发 → 读回 → 链路仍 up → 恢复 → 配置块回基线。
# **R024 这一条是用户授权的测试环境例外**：`.27` 是纯测试机、口上是测试笔记本，
# 明确同意可断网；仍然是单台单口、只改 VLAN、链路保持 up、跑完立刻回 321。
ISOLATE_VLAN_CONFIRMED_FIRMWARES: frozenset[str] = frozenset({
    "V100R006C05",         # 319
    "V200R010C00SPC600",   # 111
    "V200R019C10SPC500",   # 848
    "V200R020C10SPC500",   # 882
    "V200R021C00SPC100",   # 2873
    "V200R021C01SPC200",   # 2820
    "V200R021C10SPC600",   # 2815
    "V200R022C00SPC500",   # 2892
    "V200R024C00SPC500",   # 3172（`.27`，2026-11-20）
})

#: 隔离 VLAN 预检的有效期（V7 §5.5）。写 `precheck_time` 与判过期用同一个数。
PRECHECK_TTL = 3600

# 已实测可以下发 `shutdown` 的固件。**与上面的隔离清单是两回事**：
# `shutdown` 是通用命令，每个固件上都实测过完整的「下发 → 独立 ` shutdown` 行 → `*down`
# → 幂等 `Info: ... has already been shutdown.` → `undo shutdown` → 哈希回基线」，
# 2026-10-21 退场时两个清单同以 8 条入册。**现在不相同了**：本清单 2026-10-27 起为 9 条，
# 隔离清单冻结在 8 条。§15.9.1 的逐条对照见 V7。
#
# **键是精确固件串，不做前缀/通配**（§5.6 第 2 条给了理由：
# 通配会把一份实测结论扩到没测过的固件上）。全网 13 种固件，
# 入册 9 条覆盖 **71 台**，**其余 4 种一律 `firmware_not_tested`、不下发**
# （821 / 2876 / 851 / 853 / 881 那批口上全挂着真实终端，407 不是 VRP）。
#
# **2026-10-21 扩充**（退场计划第 1 步，`test/2026-10-21-shutdown-whitelist/`）：
# 在**没有终端的 up access 口**上走「下发 → 读回 down → `undo shutdown` → 读回 up →
# **哈希逐字节回基线**」，7/8 通过（111 那台的候选口当时挂着终端，按硬条件跳过；
# 它的固件 10-17 已实测过，不影响覆盖）。**全程不下发 `save`。**
#
# **2026-10-27 扩充 1 条**（`test/2026-10-27-progress-review/`）：.27 换机后固件变成
# `V200R024C00SPC500`（原机 `V200R022C00SPC500`），闸门把它拦成 `firmware_not_tested`，
# 于是在**挂着真终端的口**上（试点台 `GE0/0/3`，MAC `24:97:ed:1b:d3:29`）重做一遍：
# 下发→` shutdown` 行→`ifAdmin/ifOper=2`→PHY `*down`→哈希变→`undo shutdown`→
# **哈希逐字节回基线**（与 `config_backups` 的 checksum 同一个值，两条通道互证）。
# **这一条全网只有 1 台设备**（.27 自己），入册不会扩大任何生产设备的可阻断面。
SHUTDOWN_TESTED_FIRMWARES: frozenset[str] = frozenset({
    "V200R022C00SPC500",   # 2026-10-14 实测，.27 / S5735S-S48T4X-A
    "V200R010C00SPC600",   # 2026-10-17 实测，.26 / S5720-52P-LI-AC
    "V100R006C05",         # 2026-10-21 实测，319
    "V200R019C10SPC500",   # 2026-10-21 实测，848
    "V200R020C10SPC500",   # 2026-10-21 实测，882
    "V200R021C00SPC100",   # 2026-10-21 实测，2873
    "V200R021C01SPC200",   # 2026-10-21 实测，2820
    "V200R021C10SPC600",   # 2026-10-21 实测，2815
    "V200R024C00SPC500",   # 2026-10-27 实测，.27 换机后 / S5735S-S48T4X-A
})

# 阻断动作枚举。**`alert` 必须是默认**。
# 2026-11-19 起 `isolate_vlan` 恢复（计划 P3）：隔离只在
# `ISOLATE_VLAN_CONFIRMED_FIRMWARES` 的 9 条固件上执行（2026-11-20 补 `.27`），其余固件仍
# `firmware_not_tested`、一条命令都不发。历史行不再一律 `action_disabled`：
# 有目标 VLAN 且能读到实时 PVID 就正常判，两者都不可知才保守跳过并留痕
# （`block_effect_unknown`，见 enforce_plan）。
BLOCK_ACTIONS = ("alert", "shutdown", "isolate_vlan")

# 单台交换机**单轮**最多投递多少个阻断决策。超出部分只记 `skipped_quota` 告警，不投递。
# 为什么需要：隔离动作时代靠预检天然限流，`shutdown` 没有这道闸；
# 一次误判或一条配错范围的策略就可能把整台打满。**不设上限等于没有最后一道保险。**
MAX_BLOCKS_PER_SWITCH_PER_ROUND = 5

# MAC 采集路径。默认 'unknown' 不是 'snmp'：未探测就按 SNMP 采，在不提供 FDB 表的固件上
# 会拿到一次「成功但 0 行」的结果，被 §4.3 的空表语义当成「这台交换机没有 MAC」，
# 于是按 §4.5 把指向它的台账行推进 miss_rounds，静默把在线终端打成离线。见 V7 §4.3.1。
#
# snmp 与 snmp_l2mam 都是 SNMP、都不占 SSH，区别在**要不要做端口映射**：
#   snmp       标准表，**优先 Q-BRIDGE 的 dot1qTpFdbPort，兜底 BRIDGE-MIB 的
#              dot1dTpFdbPort**（2026-10-13 新增）。两者返回的都是桥端口号，
#              都要经 dot1dBasePortIfIndex 映射成 ifIndex。
#              Q-BRIDGE 实测在这批固件上恒 0 行（用原文真身复核过），
#              所以现场真正命中的是 BRIDGE-MIB 那一列。
#   snmp_l2mam 华为私有 HUAWEI-L2MAM-MIB 的 hwdbDynFdbTable
#              根 1.3.6.1.4.1.2011.5.25.42.2.1.3，索引 = MAC6+VLAN+VSI名
#              **hwDynFdbPort 返回的就是 ifIndex，不需要映射**。
# 两者都不占 SSH 时，K_i 不加，具体判据见 §2.2。
MAC_SOURCES = frozenset({"unknown", "snmp", "snmp_l2mam", "cli"})
MAC_SOURCE_UNKNOWN = "unknown"
# 不占 SSH 会话的两个取值。K_i 只看这个，不看具体是哪张 MIB。
MAC_SOURCES_VIA_SNMP = frozenset({"snmp", "snmp_l2mam"})

# 标准 FDB 表（与厂商无关）——与下面的厂商私有表一起构成探测的取数阶梯：
#     ① QBRIDGE_FDB_PORT  ② 私有 L2MAM_FDB_PORTS  ③ BRIDGE_FDB_PORT  ④ CLI
#
# **①③ 记的都是 mac_source='snmp'**，因为这两列返回的都是**桥端口号**，
# 都要经 `dot1dBasePortIfIndex` 映射成 ifIndex；而 L2MAM 路径返回的直接就是
# ifIndex。这就是 `snmp` 与 `snmp_l2mam` 必须分开存的原因，见 §4.3.4——
# **按「要不要做端口映射」划分，不是按「哪份 MIB」划分。**
#
# **这两条 OID 从 vendor/mibs 原文逐级拼出来，不抄不记（2026-10-13 教训）**：
#   Q-BRIDGE-MIB:  qBridgeMIB=1.3.6.1.2.1.17.7 → qBridgeMIBObjects{1}
#                  → dot1qTp{2} → dot1qTpFdbTable{2} → dot1qTpFdbEntry{1}
#                  → dot1qTpFdbPort{2}  = 1.3.6.1.2.1.17.7.1.2.2.1.2
#   BRIDGE-MIB:    dot1dBridge=1.3.6.1.2.1.17 → dot1dTp{4} → dot1dTpFdbTable{3}
#                  → dot1dTpFdbEntry{1} → dot1dTpFdbPort{2} = 1.3.6.1.2.1.17.4.3.1.2
# `tests/test_rules.py::test_standard_fdb_oids_derive_from_mib` **对着原文推导一遍**
# 再跟这两个常量比对——两处各写一份数字必然走散，而走散的代价是
# 「拿不存在的 OID 去测，得出『设备没有这张表』」（见 QBRIDGE_FDB 曾经的错值）。
QBRIDGE_FDB_PORT = "1.3.6.1.2.1.17.7.1.2.2.1.2"
BRIDGE_FDB_PORT = "1.3.6.1.2.1.17.4.3.1.2"
# 标准表兜底。**两棵私有子树都不认的设备（第三个企业号）会落到这一级**，
# 命中就记 'snmp' 而不是退去占一个 SSH 会话。见 §4.3.1。
STANDARD_FDB_FALLBACK = BRIDGE_FDB_PORT

# 华为私有 HUAWEI-L2MAM-MIB 里的动态 MAC 地址表。索引布局见 vendor/mibs/README.md：
#   hwdbDynFdbTable ::= { hwL2MAMObjects 3 }
#   索引 = [MAC 6 字节][VLAN][VSI 名长度][VSI 名各字节]
# 第 1 列 hwDynFdbMac 是 not-accessible 的索引对象，agent 不供，
# 要拿索引必须从可访问的列（hwDynFdbPort，列 4）反推。
#
# **有两棵子树要查，不是只有一棵。** 见下面 L2MAM_FDB_PORTS。
HUAWEI_L2MAM_ENTERPRISE = "1.3.6.1.4.1.2011"    # 华为自有（vendor/mibs/huawei/HUAWEI-MIB:2876）
FUTUREMATRIX_ENTERPRISE = "1.3.6.1.4.1.56813"  # 华为智选 FutureMatrix，见下

# 私有 FDB 表的根与可读列。**企业号根与表号之后的路径完全一致**，
# 所以按「企业根」分别拼出两套 OID，而不是各写一条完整串。
L2MAM_FDB_PORT_SUFFIX = "5.25.42.2.1.3.1.4"   # hwdbDynFdbPort 的相对路径
# 两棵子树的 FDB 可读列，**按 sysObjectID 落到哪棵树的顺序**列出：
#   .51（S5735S-L24P4S-A2，sysObjectID 1.3.6.1.4.1.56813.2.23.994）只有 56813 那棵有行；
#   .26（S5720-52P-LI-AC，  sysObjectID 1.3.6.1.4.1.2011.2.23.425）只有 2011 那棵有行。
# 实测：两棵树互斥，各自只在一台设备上有 20+ 行，另一棵恒 0 行。
#
# **为什么要加第二棵（2026-10-13）**：这批是**华为智选 FutureMatrix S5735S-L 系列**
# ——华为认证、经华为渠道销售、挂在华为 support 文档站下，产品线属于华为；
# 但设备由 FutureMatrix 生产，**上报自己的企业号 56813**（sysDescr 版权行也是
# FutureMatrix Co., Ltd.）。这不是「非华为设备」，而是**同一产品线、不同厂商号**。
# 只查 2011 会让这整批走 CLI——每台多占一个 SSH 会话（§2.2 的 K_i），
# 而它们的 FDB 表其实完全可读。
L2MAM_FDB_PORTS = (
    f"{HUAWEI_L2MAM_ENTERPRISE}.{L2MAM_FDB_PORT_SUFFIX}",
    f"{FUTUREMATRIX_ENTERPRISE}.{L2MAM_FDB_PORT_SUFFIX}",
)
# 兼容旧引用（单台、只查华为那棵）。**新代码一律用 L2MAM_FDB_PORTS 遍历**，
# 留着这个是为了让「两棵树都查」这件事在代码里只有一个真源。
L2MAM_DYN_FDB_ENTRY = f"{HUAWEI_L2MAM_ENTERPRISE}.5.25.42.2.1.3.1.1"
L2MAM_DYN_FDB_PORT = L2MAM_FDB_PORTS[0]

# 索引的最少段数：MAC 6 + VLAN 1 + VSI 名长度 1。**不是固定段数**——
# 后面还要跟「VSI 名长度」那么多个字节，VSI 名为空时正好 8 段（V600 实测），
# 非空时 9 段（V200 实测）。写死成 9 会让 V600 设备的行全部解不出来，
# 于是「192 行」被当成「空表」，而空表语义会把在线终端打成离线。见 §4.3.2。
#
# **VLAN 那一段可以是 0..4094，不是 0..255。** 解码器原来按 0..255 卡，
# 于是 VLAN 300 的行**被静默丢弃**：现场 .26 实测 424 行里丢了 46 行（10.8%）。
# 详见 §4.3.2 的 VLAN 段说明。
L2MAM_INDEX_MIN_SEGMENTS = 8
# VLAN ID 的上限。802.1Q 定义为 12 位，0..4094；4095 是保留值。
L2MAM_VLAN_MAX = 4094

# SSH 会话协商成功后，这两个算法里取实际生效的那个。算法名取自 paramiko 3.5.1 的
# Transport._kex_info，V7 §9 已核实现场 V200R010 只提供 SHA-1 系列的这两个。
SSH_KEX_ALGORITHMS = (
    # 强算法在前。新设备落在前面三行，老设备才退到 SHA-1 那两个。
    "diffie-hellman-group14-sha256",
    "diffie-hellman-group-exchange-sha256",
    "ecdh-sha2-nistp256",
    "diffie-hellman-group14-sha1",
    "diffie-hellman-group-exchange-sha1",
)
# paramiko 3.5.1 仍然实现这两个，但 1024 位（ssh-dss 主机密钥 / group1 交换组）
# 不因设备需要而放开。见 V7 §16。
SSH_DISABLED_ALGORITHMS = ("ssh-dss", "diffie-hellman-group1-sha1")

# USM 要求口令型密钥不短于 8 字符（Net-SNMP 的 -a 建用户报同一下限）。
USM_KEY_MIN = 8

# ---------------------------------------------------------------- IF-MIB 接口表
#
# ★ 接口变化时刻（2026-10-16 新增，V7 §4.3 已回写并实测）。
#
# **`ifLastChange` 是 `ifEntry` 的第 9 个子列 → `.9`，不是 `.32`。**
# `.32` 是 `ifHCOutUcastPkts`（一个 64 位流量计数器）。
#
# **本仓库已经因为「凭印象写 OID」栽过 5 次，这是第 6 次**：
# 第一次写成 `.32`，实测 `rows=0`——**不报错、不提示，只给一个空的返回值**，
# 现象与「设备没这张表」完全一样。下面每个数字都对着 `vendor/mibs/huawei/IF-MIB`
# 的 `IfEntry` 定义逐列数出来的：
#   ifIndex=1 / ifDescr=2 / ifType=3 / ifMtu=4 / ifSpeed=5 /
#   ifPhysAddress=6 / ifAdminStatus=7 / ifOperStatus=8 / **ifLastChange=9**
# `tests/test_oid_sources.py` 有一组测试对着原文数一遍再比对，
# 免得常量改了没人发现。
IF_LAST_CHANGE = "1.3.6.1.2.1.2.2.1.9"
# 换算要一并读它：`ifLastChange` 的值是「设备启动后过了多少 tick」，
# 只有拿到**同一时刻**的 `sysUpTime` 才反得出绝对时刻。
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
#
# ⚠ **`ifName` 在 `ifXTable`，不在 `ifTable`**：整棵 ifX 子树挂在
# `ifMIB = 1.3.6.1.2.1.31` 之下，而 `interfaces = 1.3.6.1.2.1.2` 是另一棵树。
# 历史教训见 `test/2026-10-13-measure-plan/resolve_oids.py` 顶部注释：
# 把 `ifMIB` 写成 `1.3.6.1.2.1.2` 会让整棵 ifX 子树被挪到 ifTable 底下，
# `ifName` 解成 `…2.1.1.1.1`（错的）。
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"
IF_ALIAS = "1.3.6.1.2.1.31.1.1.1.18"
IF_OPER_STATUS = "1.3.6.1.2.1.2.2.1.8"
IF_ADMIN_STATUS = "1.3.6.1.2.1.2.2.1.7"
# ARP 三列对着 RFC1213-MIB 的 ipNetToMediaEntry：PhysAddress=2、NetAddress=3、Type=4。
# IfIndex 在索引第一段，不单独再 walk。
ARP_PHYS = "1.3.6.1.2.1.4.22.1.2"
ARP_NET = "1.3.6.1.2.1.4.22.1.3"
ARP_TYPE = "1.3.6.1.2.1.4.22.1.4"
# LLDP-MIB（IEEE 802.1AB-2005）。PortId 是列 7，不是列 4。
LLDP_REM_CHASSIS_SUBTYPE = "1.0.8802.1.1.2.1.4.1.1.4"
LLDP_REM_CHASSIS = "1.0.8802.1.1.2.1.4.1.1.5"
LLDP_REM_PORT_ID = "1.0.8802.1.1.2.1.4.1.1.7"
LLDP_REM_PORT_DESC = "1.0.8802.1.1.2.1.4.1.1.8"
LLDP_REM_SYS_NAME = "1.0.8802.1.1.2.1.4.1.1.9"
LLDP_LOC_PORT_ID = "1.0.8802.1.1.2.1.3.7.1.3"
# Q-BRIDGE 的 PVID。索引是桥端口号，要配 dot1dBasePortIfIndex 才能写成 ifIndex。
DOT1Q_PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"
# ENTITY-MIB（RFC 4133）的整机序列号三列。**`vendor/mibs` 里没有这份 MIB**，
# OID 逐级对着 RFC 4133 原文核过：entityMIB ::= { mib-2 47 }，
# entityMIBObjects {1} → entityPhysical {1} → entPhysicalTable {1} → entPhysicalEntry {1}，
# 列号：entPhysicalDescr {2} / entPhysicalContainedIn {4} / entPhysicalClass {5} /
# entPhysicalSerialNum {11}（physicalIndex 是单段索引）。
# 选取判据与真机实测（111 / 2815 / 407，2026-10-21）见
# `collect_columns.parse_entity_serial` 与 V7 §4.3.1，参照实现见 V7 §1.6。
ENT_PHYS_DESCR = "1.3.6.1.2.1.47.1.1.1.1.2"
ENT_PHYS_CONTAINED_IN = "1.3.6.1.2.1.47.1.1.1.1.4"
ENT_PHYS_CLASS = "1.3.6.1.2.1.47.1.1.1.1.5"
ENT_PHYS_SERIAL = "1.3.6.1.2.1.47.1.1.1.1.11"
# 交换机 CPU / 内存（HUAWEI-ENTITY-EXTENT-MIB，2026-10-29 补原文后从原文解出）。
# `hwEntityStateEntry` 的 INDEX 是 `entPhysicalIndex`（单段），所以值 OID 是「列 + 实体号」。
# 两个叶子都是 `Integer32 (0..100)`、`read-only`，单位是百分比。
#
# **来源必须可核**：`vendor/mibs/huawei/HUAWEI-ENTITY-EXTENT-MIB`（V3.84）
# 第 904 / 924 行，由 `test/2026-10-13-measure-plan/resolve_oids.py` 解出，
# `backend/tests/test_oid_sources.py` 钉住。**不许照 Zabbix 模板或网上编号抄**。
# 取值前先看开关：`LOAD_POLL_ENABLED` 默认 0，真机实测通过才开（V7 §15.11.1）。
HW_ENTITY_CPU_USAGE = "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.5"
HW_ENTITY_MEM_USAGE = "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.7"

# FutureMatrix（华为智选）同一张表挂在它自己的企业号 56813 下（V7 §15.11.1、§4.3.4）。
# **这两个数字没有 MIB 原文可核**——56813 没有公开 MIB，登记在
# `KNOWN_UNDOCUMENTED` 里。依据是实测而不是推断：
#   - 全网 77 台逐台探过：23 台在 2011 树、**54 台在 56813 树**、0 台两棵都没有；
#   - 56813 树的表结构与 2011 逐段同构（同 83 行、同 entPhysicalIndex 值域、
#     负载同样落在 `entPhysicalClass=9` 的行）；
#   - 2026-10-29 真机对拍：`switches.id=3172`（V200R024C00SPC500）SNMP 7/13
#     与 `display cpu-usage` / `display memory-usage` 的 7% / 13% 逐字相同。
HW_ENTITY_CPU_USAGE_FM = "1.3.6.1.4.1.56813.5.25.31.1.1.1.1.5"
HW_ENTITY_MEM_USAGE_FM = "1.3.6.1.4.1.56813.5.25.31.1.1.1.1.7"

# 取数顺序：2011 在前、56813 在后。两棵树在设备上**互斥**（§4.3.4 实测），
# 先走那棵有原文的，读不到（0 行）才退到 56813——与 FDB 的取数阶梯同一个形态。
HW_ENTITY_LOAD_TREES = (
    (HW_ENTITY_CPU_USAGE, HW_ENTITY_MEM_USAGE),
    (HW_ENTITY_CPU_USAGE_FM, HW_ENTITY_MEM_USAGE_FM),
)


def derive_security_level(auth_protocol: str | None, priv_protocol: str | None) -> str:
    """由 auth / priv 两列推导 USM 安全级别，不单独存列。见 V7 §7.6.9.2。"""
    from netpulse.errors import ApiError

    if priv_protocol and not auth_protocol:
        raise ApiError(400, "snmp_auth_protocol")
    if not auth_protocol:
        return "noAuthNoPriv"
    return "authPriv" if priv_protocol else "authNoPriv"


def require_enum(field: str, value: str | None, allowed) -> None:
    from netpulse.errors import ApiError

    if value is None:
        return
    if value not in allowed:
        raise ApiError(400, field)


def require_min_chars(field: str, value: str | None, minimum: int) -> None:
    from netpulse.errors import ApiError

    if value is None:
        return
    if len(value) < minimum:
        raise ApiError(400, field)


def require_chars(field: str, value: str | None) -> None:
    if value is None:
        return
    cap = CHAR_CAP[field]
    if len(value) > cap:
        raise ApiError(400, field)
