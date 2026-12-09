"""与 V7 §7.3 对齐的模型。不调用 create_all，表已经在达梦里。"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base

from netpulse.db import utcnow

Base = declarative_base()

# 时间默认值**一律由 Python 写 UTC**（V7 §3240）。三条纪律，改之前先读：
#
# ① 不许用 `server_default` + SQLAlchemy 的 `func` 取库当前时间：那是**数据库会话的**
#    CURRENT_TIMESTAMP，
#    达梦会话是 +08:00，写进去的行会与代码写的 UTC 混在同一张表里（实测同一条
#    `switches` 记录 `last_collect_time` 01:17 / `updated_at` 09:17）。快照见
#    《NetPulse 时区统一整改方案 2026-11-05.md》§1.2（2026-11-26 起在
#    `docs/changes/2026-11-05-timezone-unification/`）。
# ② 不许写成 `default=utcnow()`（**带括号**）：SQLAlchemy 只在类定义期求值一次，
#    得到的是常量——全表时间会冻结在进程启动的那一刻。要传**函数对象**。
# ③ `onupdate` 传 `func` 表达式同样是 DB 侧语义（编译出来是 `SET t=CURRENT_TIMESTAMP`），
#    要改成 Python 侧回调，同样必须传函数对象。
#
# 测试 `tests/test_utc_timestamps.py` 钉的是「`default.arg` 可调用」而不是值——
# sqlite 的 CURRENT_TIMESTAMP 本来就是 UTC，任何断言落库值的测试**改前改后都绿**。


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(150), nullable=False, unique=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class CredentialProfile(Base):
    """SNMP / SSH 凭证预设。凭证的唯一真相，switches 只引用。见 V7 §7.6。"""

    __tablename__ = "credential_profiles"
    __table_args__ = (
        UniqueConstraint("name", name="uq_credential_profile_name"),
        CheckConstraint("kind IN ('snmp', 'ssh')", name="ck_credential_profile_kind"),
        # 安全级别由 auth / priv 两列推导，不另存列。USM 规定 priv 必须与 auth 同时存在。见 §7.6.9.2
        CheckConstraint(
            "snmp_priv_protocol IS NULL OR snmp_auth_protocol IS NOT NULL",
            name="ck_credential_profile_snmp",
        ),
        Index("ix_credential_profile_kind", "kind", "enabled"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(300), nullable=False)
    kind = Column(String(10), nullable=False)
    vendor = Column(String(50), nullable=False)
    description = Column(String(765))
    # SNMP 字段，仅 kind='snmp' 使用。枚举与必填规则见 §7.6.9
    snmp_version = Column(String(10), default="v2c")
    snmp_community_encrypted = Column(String(255))
    snmp_write_community_encrypted = Column(String(255))
    snmp_v3_user = Column(String(64))
    snmp_auth_protocol = Column(String(20))
    snmp_auth_key_encrypted = Column(String(255))
    snmp_priv_protocol = Column(String(20))
    snmp_priv_key_encrypted = Column(String(255))
    # SSH 字段，仅 kind='ssh' 使用
    ssh_port = Column(Integer, default=22)
    ssh_username = Column(String(150))
    ssh_password_encrypted = Column(String(255))
    enabled = Column(Boolean, default=True)
    revision = Column(Integer, default=1)
    created_by = Column(String(150))
    updated_by = Column(String(150))
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Switch(Base):
    __tablename__ = "switches"
    __table_args__ = (
        # MAC 采集路径。snmp 与 snmp_l2mam 都是 SNMP、都不占 SSH，区别只在用哪张表；
        # snmp_l2mam 是华为私有 HUAWEI-L2MAM-MIB 的 hwdbDynFdbTable。见 §4.3.1
        CheckConstraint(
            "mac_source IN ('unknown', 'snmp', 'snmp_l2mam', 'cli')",
            name="ck_switches_mac_source",
        ),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(300), nullable=False)
    ip_address = Column(String(50), nullable=False, unique=True)
    vendor = Column(String(50))
    model = Column("model", String(100), quote=True)
    # 引用档案，不是真相。下方 *_encrypted 是解析快照，不接受请求体直填。见 §7.6.3
    snmp_profile_id = Column(Integer, ForeignKey("credential_profiles.id", ondelete="RESTRICT"))
    ssh_profile_id = Column(Integer, ForeignKey("credential_profiles.id", ondelete="RESTRICT"))
    snmp_version = Column(String(10), default="v2c")
    snmp_community_encrypted = Column(String(255))
    snmp_write_community_encrypted = Column(String(255))
    snmp_v3_user = Column(String(64))
    snmp_auth_protocol = Column(String(20))
    snmp_auth_key_encrypted = Column(String(255))
    snmp_priv_protocol = Column(String(20))
    snmp_priv_key_encrypted = Column(String(255))
    ssh_port = Column(Integer, default=22)
    ssh_username = Column(String(150))
    ssh_password_encrypted = Column(String(255))
    snmp_profile_revision = Column(Integer)
    ssh_profile_revision = Column(Integer)
    credential_resolved_at = Column(DateTime(timezone=True))
    status = Column(String(20), default="online")
    is_active = Column(Boolean, default=True)
    # 人工标记的顶层交换机。多台并列，彼此靠路由相连，不从 LLDP 推断谁是顶。
    is_top = Column(Boolean, default=False)
    # 人工标记的整台不做准入。服务器区用这个，不按名称推断。
    admission_exempt = Column(Boolean, default=False)
    arp_via_cli = Column(Boolean, default=False)
    # MAC 采集路径。一次探测后落库，不由请求体直填。取值 unknown / snmp / snmp_l2mam / cli，见 §4.3.1
    #
    # 默认 unknown 而不是 snmp：一台没探测过的设备若按 SNMP 采 FDB，在不提供该表的固件上
    # 会拿到一次「成功但 0 行」的结果。§4.3 的空表语义会把它当成「这台交换机没有 MAC」，
    # 于是按 §4.5 把指向它的台账行推进 miss_rounds，静默把在线终端打成离线。
    mac_source = Column(String(10), default="unknown")
    mac_source_checked_at = Column(DateTime(timezone=True))
    # 固件版本，探测顺带从 sysDescr 按 V<三位>R<三位> 抽出后落库（§4.3.1）。
    # 用途一：**`shutdown` 的固件实测白名单**（`checks.SHUTDOWN_TESTED_FIRMWARES`）——
    # 键是它，不是型号。
    # 用途二：§十八「固件升级后不会自动重探」的比对基线。
    # 认不出时保持原值不动，不用 None 覆盖——与 model 同一条纪律。
    firmware_version = Column(String(32))
    # 整机序列号。来源 ENTITY-MIB（RFC 4133）chassis 行的 `entPhysicalSerialNum`，
    # 判据 `entPhysicalClass == 3 且 entPhysicalContainedIn == 0 且 serial 非空`
    # （部件行的号一律不选）。探测与旁路列采集回写；列残 / 空表 / 无 chassis 行
    # 保持原值不动——与 model / firmware「不用 None 覆盖」同一条纪律。
    # 真机实测与参照实现见 V7 §4.3.1、§1.6。
    serial_number = Column(String(64))
    # SNMPv3 引擎 ID（十六进制串，实测 20 字节 / 40 字符）。见 V7 §7.6.9.7、§21.6.2。
    # 迁移 `sql/dm8/007`：**只加列，不回填**（回填要逐台 SSH，塞不进 .sql）。
    #
    # 为什么轮询侧不存、接收侧必须存：PySNMP 做客户端时每次查询都能现场做
    # engineID discovery；而 trap-listener 是常驻进程，usmUser 必须先于收包
    # 存在。v3 **TRAP** 的权威引擎是**发送方**，接收端要为每台设备各配一条
    # 绑定其 engineID 的 usmUser——而 USM 密钥本地化（RFC 3414 A.2）依赖
    # engineID，传错则口令再对也验签失败，且**设备侧一切正常、只是静默收不到**。
    #
    # 取值来源**只有一个**：SSH 读 `display snmp-agent local-engineid`。
    # **不能走 SNMP**——`snmpEngineID.0`（1.3.6.1.6.3.10.2.1.1.1.0）华为 VRP
    # 不实现，而 1.3.6.1.2.1.1.5.0 是 sysName，照抄会把设备名写进本列且不报错。
    #
    # 明文存，不加密：engineID 不是密钥，只是 agent 的身份标识，公开可读；
    # 它不进 credential_profiles，也不进任何 *_encrypted 列。
    # 认不出时保持原值不动，**不用 NULL 覆盖**——与 model / firmware 同一条纪律。
    #
    # 空值门禁按路线分支（§21.6.5 步骤 3）：TRAP 路线为空即 `refused`
    # （权威引擎是发送方，必须逐台绑）；INFORM 路线为空不构成 `refused`。
    snmp_engine_id = Column(String(128))
    # 旁路列**已尝试过**的档位，逗号分隔（如 `T0,T1,T2,T3,T4`）。见 V7 §4.3.8。
    #
    # 它记的是「试过了」而不是「成功了」：试过但没走完的档位仍按自己的 N 轮
    # 重试，**不会每轮都试**。只增不减。
    #
    # 为什么必须有这一列（2026-10-22 实测 77 台）：降频要知道「哪些档位从来没
    # 采过」，而**现有数据判断不了**——ARP 那档只有 6 台有回填（回填要求该 MAC
    # 在台账里且当前就在这台上），LLDP 那档有 3 台本来就没有邻居。
    # 迁移见 `sql/dm8/013_side_tiers.sql`。
    side_tiers_done = Column(String(64))
    last_collect_time = Column(DateTime(timezone=True))
    last_backup_time = Column(DateTime(timezone=True))
    # 人工停采（V7 §10.1、§26.4）。**唯一的跨轮开关是它**，自动熔断已按 §10.1 撤销。
    # NULL 与 0 同义：未停采。停采的台不进 barrier 分母、不写状态历史。
    collect_paused = Column(Boolean, default=False)
    collect_paused_at = Column(DateTime(timezone=True))
    collect_paused_note = Column(String(765))
    # 逐设备轮询（2026-11-03，V7 §2.5.2）。**每台自己的轮询计数**：
    # T1~T4 档位与负载降频从「全局轮次取模」改成「本台计数取模」，
    # Redis 丢失/进程重启都不打乱；`last_poll_token` 是落库幂等键
    # （同一 token 重试不重复推进 `miss_rounds`）。见 sql/dm8/018。
    poll_seq = Column(BigInteger, default=0)
    last_poll_token = Column(String(64))
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SwitchPort(Base):
    __tablename__ = "switch_ports"
    __table_args__ = (
        UniqueConstraint("switch_id", "port_ifindex", name="uq_port_ifindex"),
        Index("ix_port_role", "role"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey("switches.id", ondelete="CASCADE"), nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    port_name = Column(String(192), nullable=False)
    description = Column(String(765))
    role = Column(String(20), default="unknown")
    admin_status = Column(String(10), default="up")
    oper_status = Column(String(10), default="down")
    # 没读到 `port link-type` 之前必须是 NULL。禁止用 access 充当设备配置。
    link_type = Column(String(20))
    access_vlan = Column(Integer)
    native_vlan = Column(Integer)
    allowed_vlans = Column(Text)
    voice_vlan = Column(Integer)
    poe_enabled = Column(Boolean, default=False)
    mac_count = Column(Integer, default=0)
    suspect_cascade = Column(Boolean, default=False)
    enforce_suppressed = Column(Boolean, default=False)
    mac_count_threshold = Column(Integer, default=5)
    # 隔离动作三列（2026-11-19 恢复写入）：`isolate_vlan_id` 记该口被划入的 VLAN，
    #   `precheck_status` / `precheck_time` 由成功下发回写为 pass/now。
    #   **不 `DROP`**：列上还有 2026-10-21 之前的历史值（`precheck_status='unknown'`）。
    #   语义与恢复条件见 V7 §5.2 / §5.5。
    isolate_vlan_id = Column(Integer)
    precheck_status = Column(String(10), default="unknown")
    precheck_time = Column(DateTime(timezone=True))
    # 实时 PVID（2026-11-19，sql/dm8/024）。只由采集轮写：列采到才写，
    # 列残 / 本轮没采（T4 降频）保留旧值。**不是 `access_vlan` 的副本**——
    # 后者来自配置备份、隔离下发后不回写；`block_effect` 只认这一列。
    pvid = Column(Integer)
    pvid_observed_at = Column(DateTime(timezone=True))
    last_poll_time = Column(DateTime(timezone=True))


class Whitelist(Base):
    __tablename__ = "whitelists"
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17), nullable=False, unique=True)
    device_name = Column(String(300))
    device_type = Column(String(150))
    department = Column(String(150))
    owner = Column(String(150))
    # 资产属性（2026-10-26 加，见 sql/dm8/014_whitelist_attrs.sql）。
    # `device_model` 是型号（S5735S-S48T4X-A），与 `device_type`（PC / 打印机
    # 这类分类）不是一回事；`location` 是物理位置，与 `department` 正交；
    # `asset_code` 的**唯一性不在本库保证**（换机沿用编码是常态，加 UNIQUE 会挡运维）。
    #
    # **「最近一次所在交换机 IP / 端口」不在这张表**：那是采集观测事实，
    # 真相在 `device_ledger.current_switch_id` / `current_port_name`，白名单上
    # 存副本必然与台账分叉。列表接口现查现拼（`services.list_whitelists`）。
    device_model = Column(String(300))
    location = Column(String(300))
    asset_code = Column(String(150))
    remark = Column(String(600))
    # 主机名（2026-10-26 加，见 sql/dm8/015_whitelist_hostname.sql）。
    #
    # **与 `device_name` 是两个东西，不要合并**：`device_name` 是运维给这台
    # 设备起的名字（「三楼财务打印机」），主机名是机器自报的名字
    # （`FIN-PC-003`）。前者只有人知道，后者理论上设备自己知道。
    #
    # **这一列目前只能人工登记，没有自动来源**——`device_ledger.hostname`
    # 虽然存在，但全表 930 行为空，且 `collect_store` 明确不写它。终端主机名
    # 从交换机 ARP 里读不到，要拿得接 DHCP lease / DNS PTR / NetBIOS 其中一条，
    # 当前都没接（见 §5.3.1）。**所以不做「台账回落」**：能回落的话，编辑弹窗
    # 里是空框、列表上有值，看起来像保存失败。
    hostname = Column(String(300))
    # 授权 VLAN（2026-11-19，见 sql/dm8/023_whitelist_vlan.sql）。
    # **这是授权属性，不是采集观测值**：初始化一次后人工维护，不随每轮采集刷新。
    # 当前位置的 VLAN 仍只在 `switch_ports.access_vlan`，列表接口现查现拼。
    #
    # `vlan_source` 只认 `manual` / `observed` / `observed_stale`：
    #   `observed`        = 初始化时该台配置证据新鲜、终端在线；
    #   `observed_stale`  = 初始化时证据超龄或终端离线，值保留但不冒充实时；
    #   `manual`          = 人工或外部 API 显式设置。
    # 两个时间戳不许混用：`vlan_initialized_at` 是「这条授权值何时被写入」，
    # `vlan_observed_at` 是「这个值来自哪一刻的配置证据」。
    authorized_vlan = Column(Integer)
    vlan_source = Column(String(20))
    vlan_initialized_at = Column(DateTime(timezone=True))
    vlan_observed_at = Column(DateTime(timezone=True))
    bind_type = Column(String(20), default="global")
    status = Column(String(20), default="active")
    valid_from = Column(DateTime(timezone=True))
    valid_to = Column(DateTime(timezone=True))
    approval_ticket_id = Column(String(64))
    source = Column(String(20), default="manual")
    created_at = Column(DateTime(timezone=True))
    updated_at = Column(DateTime(timezone=True))


class DeviceLedger(Base):
    __tablename__ = "device_ledger"
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17), nullable=False, unique=True)
    ip_address = Column(String(50))
    ip_source = Column(String(20))
    ip_observed_at = Column(DateTime(timezone=True))
    hostname = Column(String(300))
    vendor_oui = Column(String(300))
    device_type = Column(String(150))
    fingerprint = Column(String(100))
    department = Column(String(150))
    owner = Column(String(150))
    current_switch_id = Column(Integer, ForeignKey("switches.id"))
    current_port_ifindex = Column(Integer)
    current_port_name = Column(String(192))
    status = Column(String(20), default="online")
    miss_rounds = Column(Integer, default=0)
    is_authorized = Column(Boolean, default=False)
    first_seen = Column(DateTime(timezone=True))
    last_seen = Column(DateTime(timezone=True))


class DetectionEvent(Base):
    __tablename__ = "detection_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    event_type = Column(String(30), nullable=False)
    mac_address = Column(String(17))
    ip_address = Column(String(50))
    ip_source = Column(String(20))
    switch_id = Column(Integer)
    port_ifindex = Column(Integer)
    port_name = Column(String(192))
    port_role = Column(String(20))
    source_channel = Column(String(20))
    severity = Column(String(10), default="info")
    handled = Column(Boolean, default=False)
    detail = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False)


class ApiClient(Base):
    __tablename__ = "api_clients"
    id = Column(Integer, primary_key=True, autoincrement=True)
    client_name = Column(String(64), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True))


class ApiToken(Base):
    __tablename__ = "api_tokens"
    id = Column(Integer, primary_key=True, autoincrement=True)
    token_hash = Column(String(128), nullable=False, unique=True)
    client_id = Column(Integer, ForeignKey("api_clients.id"), nullable=False)
    scopes = Column(String(255))
    hmac_secret_encrypted = Column(String(255))
    expires_at = Column(DateTime(timezone=True))
    last_used_at = Column(DateTime(timezone=True))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True))


class ApiIdempotency(Base):
    __tablename__ = "api_idempotency"
    __table_args__ = (UniqueConstraint("client_id", "idem_key", name="uq_idem"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    client_id = Column(Integer, ForeignKey("api_clients.id"), nullable=False)
    idem_key = Column(String(64), nullable=False)
    request_fingerprint = Column(String(64))
    op_state = Column(String(20))
    response_status = Column(Integer)
    response_body = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(150))
    action = Column(String(64), nullable=False)
    target_type = Column(String(32))
    target_id = Column(String(64))
    detail = Column(Text)
    ip_source = Column(String(64))
    created_at = Column(DateTime(timezone=True), nullable=False)


class SwitchDeleted(Base):
    __tablename__ = "switches_deleted_log"
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer)
    switch_name = Column(String(300))
    operator = Column(String(150))
    reason = Column(String(765))
    deleted_at = Column(DateTime(timezone=True))


class SwitchSvi(Base):
    """三层 SVI。静态 VLAN 名不写这里：这张表没有 name 列，混进去会把「有 VLAN」当成「有网关」。"""

    __tablename__ = "switch_svis"
    __table_args__ = (UniqueConstraint("switch_id", "vlan_id", name="uq_switch_svi"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey("switches.id", ondelete="CASCADE"), nullable=False)
    vlan_id = Column(Integer, nullable=False)
    collected_at = Column(DateTime(timezone=True))


class LldpNeighbor(Base):
    """一轮 LLDP 远端邻居。按 switch_id 整表替换。

    `local_port_ifindex` 只在能用 `lldpLocPortId` 对上 `ifName` 时填写。
    对不上就留空，不把 LLDP 的 localPortNum 填进 ifIndex 列。
    """

    __tablename__ = "lldp_neighbors"
    __table_args__ = (
        UniqueConstraint(
            "switch_id", "local_port_ifindex", "remote_chassis_id",
            name="uq_lldp_neighbor",
        ),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey("switches.id", ondelete="CASCADE"), nullable=False)
    local_port_ifindex = Column(Integer)
    remote_sys_name = Column(String(300))
    remote_chassis_id = Column(String(100))
    remote_port_desc = Column(String(300))
    # 对端在 lldpRemPortId 里报出的本机端口名，例如 XGigabitEthernet0/0/1。
    remote_port_id = Column(String(100))
    matched_switch_id = Column(Integer)
    collected_at = Column(DateTime(timezone=True))


class DeviceLocationHistory(Base):
    """MAC 位置变化。只在 appear / move / disappear 时写一行。"""

    __tablename__ = "device_location_history"
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17), nullable=False)
    switch_id = Column(Integer)
    port_ifindex = Column(Integer)
    port_name = Column(String(192))
    ip_address = Column(String(50))
    change_type = Column(String(20))
    changed_at = Column(DateTime(timezone=True), nullable=False)


class WhitelistBinding(Base):
    __tablename__ = "whitelist_bindings"
    __table_args__ = (
        UniqueConstraint("whitelist_id", "switch_id", "port_ifindex", name="uq_wl_binding"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    whitelist_id = Column(Integer, ForeignKey("whitelists.id", ondelete="CASCADE"), nullable=False)
    switch_id = Column(Integer, ForeignKey("switches.id", ondelete="CASCADE"), nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    port_name = Column(String(192))
    created_at = Column(DateTime(timezone=True))


class BlockPolicy(Base):
    __tablename__ = "block_policies"
    __table_args__ = (UniqueConstraint("scope_key", name="uq_policy_scope_key"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(300), nullable=False)
    scope_type = Column(String(20), default="global")
    switch_id = Column(Integer)
    port_ifindex = Column(Integer)
    action = Column(String(20), default="alert")
    # 隔离目标 VLAN（2026-11-19 恢复 isolate 动作，P3/D10）。策略级字段：
    #   - `action='isolate_vlan'` 时必填（新建不填默认 3500），1–4094；
    #   - 非 isolate 时必须为空（接口 400，不静默忽略）。
    # 本机隔离、同台共用一个 VLAN；实际是否执行还要过固件白名单与端口预检。
    isolate_vlan_id = Column(Integer)
    # 阶段 2 两个开关（2026-11-19 P5，sql/dm8/027）：**只能人工显式开启**。
    # `auto_restore=1` 才按白名单 authorized_vlan 自动恢复；
    # `escalate_after=N`（最小 1）才在未授权连续 N 次成功扫描后尝试 shutdown。
    # 两者都不开时系统只告警/保持隔离，一条写命令都不发。
    auto_restore = Column(Boolean, default=False)
    escalate_after = Column(Integer)
    enabled = Column(Boolean, default=True)
    scope_key = Column(String(80))
    max_consecutive_false = Column(Integer, default=3)
    created_at = Column(DateTime(timezone=True))


class PortConfigSnapshot(Base):
    """阻断前快照。字段只来自端口配置原文，没出现的保持空。"""

    __tablename__ = "port_config_snapshots"
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    port_name = Column(String(192))
    link_type = Column(String(20))
    access_vlan = Column(Integer)
    native_vlan = Column(Integer)
    allowed_vlans = Column(Text)
    voice_vlan = Column(Integer)
    admin_status = Column(String(10))
    port_role = Column(String(20))
    reason = Column(String(64))
    consumed = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True))


class BlockRecord(Base):
    __tablename__ = "block_records"
    id = Column(Integer, primary_key=True, autoincrement=True)
    policy_id = Column(Integer)
    mac_address = Column(String(17))
    switch_id = Column(Integer)
    port_ifindex = Column(Integer)
    port_name = Column(String(192))
    action_taken = Column(String(20))
    cmd_sent = Column(Text)
    original_vlan = Column(Integer)
    # 隔离动作的目标 VLAN（2026-11-19，sql/dm8/025）。升级为 shutdown 时**保留**，
    # 否则 `block_effect` 与解除草稿都失去目标。历史行可空，回退读 `cmd_sent`。
    isolate_vlan_id = Column(Integer)
    snapshot_id = Column(Integer)
    result = Column(String(20))
    is_false_positive = Column(Boolean, default=False)
    operator = Column(String(150))
    ticket_id = Column(String(64))
    released = Column(Boolean, default=False)
    released_by = Column(String(150))
    released_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True))


class IsolateWatch(Base):
    """阶段 2 的按端口状态（2026-11-19 P5，sql/dm8/026）。

    **一个端口一行**，不按 MAC 建行：同口同时存在白名单与未授权设备时，
    按单条 MAC 判会得出相反结论。`consecutive_scans` 只由该台**成功的周期轮**
    推进；失败/不可达/被跳过/同 token 不 +1，trap 探测不 +1，无 MAC 清零。
    """

    __tablename__ = "isolate_watch"
    __table_args__ = (
        UniqueConstraint("switch_id", "port_ifindex", name="uq_isolate_watch_port"),
        UniqueConstraint("block_record_id", name="uq_isolate_watch_record"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    block_record_id = Column(Integer, nullable=False)
    last_unauthorized_mac = Column(String(17))
    consecutive_scans = Column(Integer, default=0)
    last_scan_token = Column(String(64))
    # isolated / restored / manual_wait
    state = Column(String(20), default="isolated")
    hold_enforce = Column(Boolean, default=False)
    first_seen = Column(DateTime(timezone=True))
    last_seen = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ConfigBackup(Base):
    __tablename__ = "config_backups"
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    size_bytes = Column(Integer)
    checksum = Column(String(64))
    created_at = Column(DateTime(timezone=True))


class TaskRun(Base):
    """一轮任务的收尾记录。见 V7 §2.5.3 与 §7.4 第 25 张表。

    建表语句 **ON DELETE RESTRICT**：删交换机前要先回看任务记录，
    所以这里不写级联。`switch_id` 为空表示「整轮」粒度——单台失败原因在
    `message` 的 JSON 里按台列出，不占一行一台。
    """

    __tablename__ = "task_runs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    task_name = Column(String(100), nullable=False)
    switch_id = Column(Integer)
    status = Column(String(20))
    message = Column(Text)
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))


class SwitchStatusModel(Base):
    """设备状态：一行一台，保存最近一次采样（V7 §7.4 第 27 张、§26.3）。

    **只存观测到的事实**。「采样过期 / 轮询停摆 / 人工停采」全在读时派生，
    所以这里没有 `status` 一类的派生列——派生值入库就会和事实脱钩。
    """

    __tablename__ = "switch_status"
    __table_args__ = (
        CheckConstraint(
            "state IN ('online', 'snmp_down', 'unreachable', 'unconfigured')",
            name="ck_switch_status_state",
        ),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey("switches.id", ondelete="CASCADE"),
                       nullable=False, unique=True)
    # 本轮门控的时间，**不是写入时间**。采样是否过期只按它算（§26.3）
    observed_at = Column(DateTime(timezone=True), nullable=False)
    state = Column(String(20), nullable=False)
    # 当前这段状态从什么时候开始。状态不变就不动它——「持续时长」列读这一列，
    # 不去翻历史表
    state_since = Column(DateTime(timezone=True), nullable=False)
    # ICMP 三列：icmp_ok 为 NULL 表示**这条通道不可用**（自检失败），与「探测失败」不同
    icmp_ok = Column(Boolean, nullable=True)
    icmp_rtt_ms = Column(Integer, nullable=True)
    snmp_ok = Column(Boolean, nullable=True)
    uptime_seconds = Column(BigInteger, nullable=True)   # sysUpTime.0 ÷ 100
    # 负载两列：NULL = 未启用或没采到。**不许写 0**（0% 是「闲着」，不是「不知道」）
    cpu_percent = Column(Integer, nullable=True)
    mem_percent = Column(Integer, nullable=True)
    # 负载最后**尝试**读取的时刻（不是写入时间；`updated_at` 每次探测都会刷新）。
    # NULL = 从未读过。`load=None`（本轮没轮到 / 设备不可达）时**不动**这一列，
    # 否则会把旧读数伪装成新读数（V7 §26.6，2026-12-09）。
    load_observed_at = Column(DateTime(timezone=True), nullable=True)
    # 门控通过之后，本轮完整采集是否成功。门控通而 walk 失败时 state 仍是 online，
    # 靠这一列区分「设备在线」与「这台的数据是新的」
    collect_ok = Column(Boolean, nullable=True)
    last_error = Column(String(255), nullable=True)
    round_no = Column(BigInteger, nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SwitchStatusHistoryModel(Base):
    """状态历史：桶聚合，5m / 1h / 1d 同表（V7 §7.4 第 28 张、§26.6）。

    `samples` 是可用性的分母（**实际尝试的轮次**）。覆盖率**不存列**：
    它必须按请求窗口与当时的 `P` 读时算，存成列会在「应用整段没跑」时把缺口抹掉。
    """

    __tablename__ = "switch_status_history"
    __table_args__ = (
        UniqueConstraint("switch_id", "granularity", "bucket_at", name="uq_ssh_bucket"),
        CheckConstraint("granularity IN ('5m', '1h', '1d')", name="ck_ssh_granularity"),
        Index("ix_ssh_switch_gran_time", "switch_id", "granularity", "bucket_at"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey("switches.id", ondelete="CASCADE"),
                       nullable=False)
    bucket_at = Column(DateTime(timezone=True), nullable=False)   # 桶起点，UTC
    granularity = Column(String(4), nullable=False)
    samples = Column(Integer, nullable=False, default=0)
    period_sec = Column(Integer, nullable=False)
    up_samples = Column(Integer, nullable=False, default=0)
    snmp_down_samples = Column(Integer, nullable=False, default=0)
    unreachable_samples = Column(Integer, nullable=False, default=0)
    state_changes = Column(Integer, nullable=False, default=0)
    rtt_sum_ms = Column(BigInteger, nullable=True)
    rtt_samples = Column(Integer, nullable=True)
    cpu_sum = Column(BigInteger, nullable=True)
    cpu_samples = Column(Integer, nullable=True)
    mem_sum = Column(BigInteger, nullable=True)
    mem_samples = Column(Integer, nullable=True)


class AlertChannel(Base):
    """告警外发通道。见 V7 §7.4 第 24 张表、§二十七。

    `config_json` 存的是**整块 Fernet 密文**，不是明文 JSON：载荷里有 URL
    （可能带 token）、Basic 口令与 HMAC 密钥三处敏感项。列表接口永不回它。
    """

    __tablename__ = "alert_channels"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(192), nullable=False)
    channel_type = Column(String(20), nullable=False, default="webhook")
    config_json = Column(Text)
    # 收哪一类摘要（2026-11-19 P5，sql/dm8/028）：默认只收设备状态；
    # 准入事件要通道显式含 `admission` 才投，不能因为加列而扩大现有通道的行为。
    kinds = Column(String(64), default="device_status")
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class TopologyNodeLayout(Base):
    """拓扑版面校准基线：一行一台交换机的英寸坐标（V7 §7.4 第 29 张、§24.2 修订）。

    坐标来自人工在 Visio 里整理过的导出文件（按 `User.switchId` 匹配，IP 兜底），
    是「人工确认过的业务事实」，不是运行参数——所以进表、写审计，不落
    .runtime / Redis（仓库口径：运行参数不进表，业务事实进表）。
    导出与页面共用这一份；`x_in/y_in` 是 Visio 原生英寸，**不存像素、不存格点**。
    """

    __tablename__ = "topology_node_layout"
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey("switches.id", ondelete="CASCADE"),
                       nullable=False, unique=True)
    x_in = Column(Float, nullable=False)
    y_in = Column(Float, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    updated_by = Column(String(150), nullable=False)


class TrapEvent(Base):
    """收到的一条 trap（V7 §3.2 / §3.4，2026-11-06；编号已弃用，按表名引用）。

    在此之前 trap 只进 Redis 的 `netpulse:trap:recent`（LPUSH + LTRIM 500 条）
    与每分钟一行 `task_runs`——**前者是环形缓冲、后者只有计数**，
    「昨天那个口 up 过没有」没有任何地方能回答。本表是那个问题的持久答案。

    **`switch_id` 故意不加外键**（与其余表不同）：事件是审计证据，级联删会丢掉
    「当时它发过什么」；`SET NULL` 更糟，抹掉 id 之后连是哪台都对不上，
    而 IP 可能已被复用。允许指向已删除设备，查询 join 不到就退回 `source_ip`。

    `outcome` 决定这一行是不是「链路事件」以外的形状：
    `accepted` / `suppressed_*` / `undecoded` / `ifindex_mismatch` 都会落，
    `ignored_type`（VTY 登录那种）**不落行只计数**（§3.3 第 0 条）。
    """

    __tablename__ = "trap_events"
    #: 达梦是 `BIGINT IDENTITY`；sqlite 只有 `INTEGER PRIMARY KEY` 才自增，
    #: 所以单测那条链上换成 INTEGER（`with_variant` 只影响 sqlite 方言）。
    #: 不这么写的话 `TrapEvent.__table__.create(sqlite)` 出来的 BIGINT 主键
    #: 会报 `NOT NULL constraint failed`——**只在单测里发生，现场不会**，
    #: 而那种红会让人误以为是业务代码的问题。
    id = Column(BigInteger().with_variant(Integer, "sqlite"),
                primary_key=True, autoincrement=True)
    received_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    source_ip = Column(String(50), nullable=False)
    switch_id = Column(Integer)
    trap_oid = Column(String(128))
    event_type = Column(String(20))
    port_ifindex = Column(Integer)
    port_name = Column(String(192))
    admin_status = Column(Integer)
    oper_status = Column(Integer)
    outcome = Column(String(30), nullable=False)
    reason = Column(String(255))
    security_name = Column(String(64))
    engine_id = Column(String(128))
    msg_id = Column(BigInteger)
    sys_uptime_ticks = Column(BigInteger)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class ConfigTemplate(Base):
    """固件配置模板（V7 §30.6，2026-11-08 双层拍板；编号已弃用，按表名引用）。

    字典 `firmware_profiles.json` 是**证据底账**（代码管理、普查可重建、恒
    executable=False）；本表存**可下发模板**，初始值从字典与同固件具备备份
    导入，运营可维护——纳入 NTP/时区/syslog 之后不再需要发版才能改模板。
    粒度：固件 × 能力 × 缺件键，唯一索引强制一行一把锁，人工修订走 UPDATE。

    证据纪律：`write_verified=1` 才表示**写形态**真机验证过，字典与备份导入
    的行恒 0（字典是只读普查、备份只是文本证据）；`hazard_note` 随行带撤销
    残留等警示。下发闸门不因本表放松：dry-run→apply、逐台读 running config。
    """

    __tablename__ = "config_templates"
    id = Column(BigInteger().with_variant(Integer, "sqlite"),
                primary_key=True, autoincrement=True)
    #: 精确匹配 `switches.firmware_version`（同宽 VARCHAR(32)），无前缀通配。
    firmware_version = Column(String(32), nullable=False)
    #: trap_send / syslog_center / clock_timezone / ntp_server（§30.1 判据码）。
    capability_code = Column(String(30), nullable=False)
    #: 缺件键：notify_view / enable_link_traps / global_trap_enable / target_host /
    #: loghost / timezone / ntp_server。trap 的 missing 文案 → 键的映射在
    #: `switch_capability._TRAP_DRAFT_MAP`，改文案必须两边同步。
    item_key = Column(String(60), nullable=False)
    #: 正向下发形态，占位符 `<XXX>` 由下发时按台填（表里只存形态不存值）。
    command = Column(String(1500), nullable=False)
    #: 撤销参考。**不许默认可用**——残留风险看 `hazard_note`，逐固件实测前恒存疑。
    undo_command = Column(String(1500))
    #: 逗号分隔占位符名（NAC_IP,USER,...），给下发预填表单用。
    placeholders = Column(String(300))
    #: live_probe / backup_only / manual（与固件字典同一套语义）。
    evidence_level = Column(String(20), nullable=False)
    #: 该写形态真机验证过 =1；导入行恒 0。
    write_verified = Column(Boolean, nullable=False, default=False)
    #: firmware_dictionary / peer_backup / manual——值怎么来的必须可溯。
    source = Column(String(30), nullable=False)
    #: 来源设备名 / 普查说明 / 录入说明。
    source_detail = Column(String(300))
    #: 随行警示（撤销残留、同固件语法分叉等），展示时必须带出。
    hazard_note = Column(String(900))
    enabled = Column(Boolean, nullable=False, default=True)
    #: manual 行记录录入人；导入行 system。
    created_by = Column(String(150))
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ux_config_templates", firmware_version, capability_code, item_key,
              unique=True),
        Index("idx_config_templates_fw", firmware_version, capability_code),
    )
