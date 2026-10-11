"""与 V7 §7.3 对齐的模型。不调用 create_all，表已经在达梦里。"""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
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


class Switch(Base):
    __tablename__ = "switches"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(300), nullable=False)
    ip_address = Column(String(50), nullable=False, unique=True)
    vendor = Column(String(50))
    model = Column("model", String(100), quote=True)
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
    status = Column(String(20), default="online")
    is_active = Column(Boolean, default=True)
    arp_via_cli = Column(Boolean, default=False)
    last_collect_time = Column(DateTime(timezone=True))
    last_backup_time = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=_now())
    updated_at = Column(DateTime(timezone=True), server_default=_now())


class SwitchPort(Base):
    __tablename__ = "switch_ports"
    __table_args__ = (UniqueConstraint("switch_id", "port_ifindex", name="uq_port_ifindex"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey("switches.id"), nullable=False)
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
