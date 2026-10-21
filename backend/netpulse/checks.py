"""按字符数卡住人可读字段。列宽是字节，达梦这台实例按字节计。"""

from datetime import timedelta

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

# 预检结论的有效期（V7 §5.5）。**这是唯一一处定义**：预检服务写 `precheck_time`、
# 执行端判过期，两边必须用同一个数，否则「写的时候算 1 小时、读的时候算 30 分钟」
# 这种漂移会让过期的 `pass` 继续生效。
#
# 过期不等于「立刻失效」：过期内 `precheck_status` 可以留着旧值，
# 但**执行端认时间，不认过期的 `pass`**（§5.5「执行规则」）。
PRECHECK_TTL = timedelta(hours=1)

# `isolate_vlan` 的固件实测白名单。见 V7 §5.6 第 2 条，2026-10-14 定案走**方向②**。
#
# **键是 `switches.firmware_version`，不是型号。** §4.3.1 已经证明同型号不同固件行为不同
# （S5735S-L 两台，一台走私有表一台走 CLI），按型号套结论会把一台的结果安到另一台上。
#
# **清单初始为空，这是有意的保守默认，不是待补的缺陷**：空清单的语义就是
# 「全网一律降级为 shutdown」。降级**必须显式留痕**（`block_records.action_taken`
# 写实际执行的 `shutdown`，`detection_events.detail` 写
# `requested=isolate_vlan executed=shutdown reason=firmware_not_confirmed`）——
# `isolate_vlan` 保留二层可达性而 `shutdown` 是断链路，静默换掉等于运维以为做了隔离、
# 实际把人踢下线了。
#
# **入册条件是实测**：要像 §十五 那样留下命令原文、回显与恢复路径，再把固件串写进来，
# 并记 CHANGELOG。**官方文档说支持不算数**（V200R010 的 `ssh server key-exchange`
# 就是查不到实测才不敢写成结论的先例）。
# **不做自动探测**：判定能力要发写命令，发错会让端口留在半个状态。
#
# 2026-10-14 实测那台（S5735S-S48T4X-A / V200R022C00SPC500）**不在清单里**：
# `isolate-port vlan <id>` / `port isolate vlan <id>` / `isolate-port enable` 三条全部
# `Error: Wrong parameter`，唯一被接受的是 `port-isolate enable` → 落成
# `port-isolate enable group 1`，那是**二层隔离组**、不涉及 VLAN，与 `isolate_vlan`
# 语义不同（§5.6 第 2 条记了为什么不改用它：隔离效果一条都没验过）。
#
# 2026-10-17 入册一个（V200R010C00SPC600 / S5720-52P-LI-AC，见 §15.9.2）：
# **入册的不是「找到了隔离命令」，而是「改 PVID 这条路径实测通过」** ——
# 该固件上同样只有端口隔离组（`display port-isolate ?` → `group`，无 `isolate` 命令族），
# 但 `isolate_vlan` 的语义本来就不需要专用命令：把端口 access VLAN 改成策略 VLAN
# （PacketFence `_setVlan` 的语义），落到 VRP 上就是 `port default vlan <id>`。
# ⚠ §九 原先写的 `port access vlan N` 是**思科 IOS 语法**，华为 VRP 实测 `Unrecognized`，
# 照它实现会因为「Netmiko 对不存在的命令不抛异常」而把失败判成成功。已订正。
#
# **实测证据（`test/2026-10-17-port-ge09/`）**：`port default vlan 177` 的
# 下发 → 读回（`access_vlan` = 177）→ 恢复（回 321 且 running-config 哈希逐字节回基线）
# 三段全过，且**实测中链路保持 up**（`ifOper=1`、PHY `up`、配置里无 `shutdown`）——
# **这一条是它区别于 `shutdown` 的全部价值**：终端被挪进没有三层网关的 VLAN，
# 失去三层连通性而二层仍在同一广播域。若链路也 down 了，它就退化成 `shutdown`。
#
# **为什么 V200R022C00SPC500 仍然不在清单里**：它只测过隔离组，
# `port default vlan` 的下发与恢复**一次都没验过**——而 `.27` 至今没在那台机上测过这一条。
# **「同型号/同族」不构成入册理由，一个固件串一条实测。**
#
# ── 2026-10-21 扩充：7 条实测入册（3-5）──────────────────────────────────
# 脚本 `test/2026-10-21-firmware-whitelist/probe_pvid_change.py` 对每条固件各取**一台**，
# 在一个**没有终端的 access 口**上走 §15.9.2 的 C3-1 ~ C3-10：
# 下发 → 读回（`access_vlan` = 目标）→ **链路保持 up**（`ifOper=1`、PHY `up`、
# 配置里无 `shutdown`）→ 改回 → **running-config 哈希逐字节回基线**。
# 全程**不下发 save**（没保存的配置重启后自动失效，这是最后一道兜底）。
#
# | 固件 | 设备 | 口 | 原 PVID → 测试 VLAN |
# |---|---|---|---|
# | `V100R006C05` | 319 `241.21` | `Ethernet0/0/1` | 300 → 195 |
# | `V200R010C00SPC600` | 111 `241.26` | `GigabitEthernet0/0/1` | 321 → 195（回归复跑） |
# | `V200R019C10SPC500` | 848 `241.32` | `GigabitEthernet0/0/9` | 300 → 189 |
# | `V200R020C10SPC500` | 882 `241.40` | `GigabitEthernet0/0/8` | 195 → 190 |
# | `V200R021C00SPC100` | 2873 `241.173` | `GigabitEthernet0/0/38` | 180 → 178 |
# | `V200R021C01SPC200` | 2820 `241.68` | `GigabitEthernet0/0/22` | 195 → 191 |
# | `V200R021C10SPC600` | 2815 `241.63` | `GigabitEthernet0/0/18` | 300 → 190 |
# | `V200R022C00SPC500` | 2892 `241.194` | `GigabitEthernet0/0/10` | 180 → 179 |
#
# **目标 VLAN 的两个前提**：**存在**（`display vlan <id>`）且**无三层网关**（无 `Vlanif<id>`）——
# 有网关的话终端换过去照样能出网，「隔离」是假的。
#
# **仍然不在清单里的三种固件（2026-10-21 实测受阻，原因逐条记在 §15.9.2）**：
# - `V200R008C00SPC500`：**全网只有 821 一台**，它 7 个 up 的 access 口**全都挂着真实终端**；
# - `V200R011C10SPC600`：**全网只有 2876 一台**，2 个 up 的口各挂 1 个终端；
# - `V200R019C00SPC500`：851 / 853 / 881 三台，up 的口**全都挂着真实终端**。
# 这三种的**每个 up 口都动不得**（动了就是真的踢人），而 down 的口**测不出「链路保持 up」**——
# §5.6 第 2 条要求三段全过，缺一段就**不入册**。
# **「同型号/同族」不构成入册理由，一个固件串一条实测。**
ISOLATE_VLAN_CONFIRMED_FIRMWARES: frozenset[str] = frozenset({
    "V100R006C05",
    "V200R010C00SPC600",
    "V200R019C10SPC500",
    "V200R020C10SPC500",
    "V200R021C00SPC100",
    "V200R021C01SPC200",
    "V200R021C10SPC600",
    "V200R022C00SPC500",
})

# 已实测可以下发 `shutdown` 的固件。**与上面的隔离清单是两回事**：
# `shutdown` 是通用命令，两个固件上都实测过完整的「下发 → 独立 ` shutdown` 行 → `*down`
# → 幂等 `Info: ... has already been shutdown.` → `undo shutdown` → 哈希回基线」，
# 所以两个都在这里。§15.9.1 的逐条对照见 V7。
#
# **键是精确固件串，不做前缀/通配**（§5.6 第 2 条给了理由：
# 通配会把一份实测结论扩到没测过的固件上）。全网 12 种固件，
# 所以入册两个只覆盖 2 台，**其余 10 种一律 `firmware_not_tested`、不下发**。
SHUTDOWN_TESTED_FIRMWARES: frozenset[str] = frozenset({
    "V200R022C00SPC500",   # 2026-10-14 实测，.27 / S5735S-S48T4X-A
    "V200R010C00SPC600",   # 2026-10-17 实测，.26 / S5720-52P-LI-AC
})

# 阻断动作枚举。**`alert` 必须是默认**，且 `isolate_vlan` 排第二不是第一
# ——三级降级（alert → isolate_vlan → shutdown）只有在误报率被证明可控后才逐步放开。
BLOCK_ACTIONS = ("alert", "isolate_vlan", "shutdown")
# 固件能力判定排在 §5.5 预检之前：连隔离 VLAN 这台设备都不认时，先降级动作再谈预检。
FIRMWARE_NOT_CONFIRMED = "firmware_not_confirmed"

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
