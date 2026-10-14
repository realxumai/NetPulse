"""与 V7 §7.3 对齐的模型。不调用 create_all，表已经在达梦里。"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base
from sqlalchemy.sql import func

Base = declarative_base()


def _now():
    return func.now()


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(150), nullable=False, unique=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=_now())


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
    created_at = Column(DateTime(timezone=True), server_default=_now())
    updated_at = Column(DateTime(timezone=True), server_default=_now(), onupdate=_now())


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
    arp_via_cli = Column(Boolean, default=False)
    # MAC 采集路径。一次探测后落库，不由请求体直填。取值 unknown / snmp / snmp_l2mam / cli，见 §4.3.1
    #
    # 默认 unknown 而不是 snmp：一台没探测过的设备若按 SNMP 采 FDB，在不提供该表的固件上
    # 会拿到一次「成功但 0 行」的结果。§4.3 的空表语义会把它当成「这台交换机没有 MAC」，
    # 于是按 §4.5 把指向它的台账行推进 miss_rounds，静默把在线终端打成离线。
    mac_source = Column(String(10), default="unknown")
    mac_source_checked_at = Column(DateTime(timezone=True))
    # 固件版本，探测顺带从 sysDescr 按 V<三位>R<三位> 抽出后落库（§4.3.1）。
    # 用途一：§5.2 第 6 条判 isolate_vlan 的固件白名单——键是它，不是型号。
    # 用途二：§十八「固件升级后不会自动重探」的比对基线。
    # 认不出时保持原值不动，不用 None 覆盖——与 model 同一条纪律。
    firmware_version = Column(String(32))
    last_collect_time = Column(DateTime(timezone=True))
    last_backup_time = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=_now())
    updated_at = Column(DateTime(timezone=True), server_default=_now(), onupdate=_now())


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
    link_type = Column(String(20), default="access")
    access_vlan = Column(Integer)
    native_vlan = Column(Integer)
    allowed_vlans = Column(Text)
    voice_vlan = Column(Integer)
    poe_enabled = Column(Boolean, default=False)
    mac_count = Column(Integer, default=0)
    suspect_cascade = Column(Boolean, default=False)
    enforce_suppressed = Column(Boolean, default=False)
    mac_count_threshold = Column(Integer, default=5)
    isolate_vlan_id = Column(Integer)
    precheck_status = Column(String(10), default="unknown")
    precheck_time = Column(DateTime(timezone=True))
    last_poll_time = Column(DateTime(timezone=True))


class Whitelist(Base):
    __tablename__ = "whitelists"
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17), nullable=False, unique=True)
    device_name = Column(String(300))
    device_type = Column(String(150))
    department = Column(String(150))
    owner = Column(String(150))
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
