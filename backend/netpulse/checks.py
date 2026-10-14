"""按字符数卡住人可读字段。列宽是字节，达梦这台实例按字节计。"""

from netpulse.errors import ApiError

CHAR_CAP = {
    "device_name": 100,
    "name": 100,
    "profile_name": 100,
    "department": 50,
    "owner": 50,
    "device_type": 50,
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
