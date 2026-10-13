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
# snmp 与 snmp_l2mam 都是 SNMP、都不占 SSH，区别只在用哪张表：
#   snmp       Q-BRIDGE 的 dot1qTpFdbPort（标准表，部分固件没实现）
#   snmp_l2mam 华为私有 HUAWEI-L2MAM-MIB 的 hwdbDynFdbTable
#              根 1.3.6.1.4.1.2011.5.25.42.2.1.3，索引 = MAC6+VLAN+VSI名
# 两者都不占 SSH 时，K_i 不加，具体判据见 §2.2。
MAC_SOURCES = frozenset({"unknown", "snmp", "snmp_l2mam", "cli"})
MAC_SOURCE_UNKNOWN = "unknown"
# 不占 SSH 会话的两个取值。K_i 只看这个，不看具体是哪张 MIB。
MAC_SOURCES_VIA_SNMP = frozenset({"snmp", "snmp_l2mam"})

# 华为私有 HUAWEI-L2MAM-MIB 里的动态 MAC 地址表。索引布局见 vendor/mibs/README.md：
#   hwdbDynFdbTable ::= { hwL2MAMObjects 3 }
#   索引 = [MAC 6 字节][VLAN][VSI 名长度][VSI 名各字节]
# 第 1 列 hwDynFdbMac 是 not-accessible 的索引对象，agent 不供，
# 要拿索引必须从可访问的列（hwDynFdbPort，列 4）反推。
L2MAM_DYN_FDB_ENTRY = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.1"
L2MAM_DYN_FDB_PORT = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4"
# 索引的最少段数：MAC 6 + VLAN 1 + VSI 名长度 1。**不是固定段数**——
# 后面还要跟「VSI 名长度」那么多个字节，VSI 名为空时正好 8 段（V600 实测），
# 非空时 9 段（V200 实测）。写死成 9 会让 V600 设备的行全部解不出来，
# 于是「192 行」被当成「空表」，而空表语义会把在线终端打成离线。见 §4.3.2。
L2MAM_INDEX_MIN_SEGMENTS = 8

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
