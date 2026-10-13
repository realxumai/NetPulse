"""一期业务。不写阻断，不改 trunk，不把采集失败记进 miss_rounds。"""

import json
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from netpulse.auth import hash_password, verify_password
from netpulse.checks import (
    AUTH_PROTOCOLS,
    MAC_SOURCES,
    MAC_SOURCES_VIA_SNMP,
    MAC_SOURCE_UNKNOWN,
    PRIV_PROTOCOLS,
    PROFILE_KINDS,
    SNMP_VERSIONS,
    USM_KEY_MIN,
    derive_security_level,
    require_chars,
    require_enum,
    require_min_chars,
)
from netpulse.crypto import decrypt, encrypt
from netpulse.collect_shell import probe_enabled
from netpulse.db import reload
from netpulse.errors import ApiError
from netpulse.fingerprint import request_fingerprint
from netpulse.guard import phase1_enforce_jobs
from netpulse.snmp_source import CollectionNotReady, probe
from netpulse.mac import normalize_mac
from netpulse.models import (
    ApiIdempotency,
    AuditLog,
    CredentialProfile,
    DetectionEvent,
    DeviceLedger,
    Switch,
    SwitchDeleted,
    SwitchPort,
    Whitelist,
)
from netpulse.wizard import w_init

PORT_ROLES = frozenset({"user", "uplink", "trusted", "phone", "ap", "unknown"})
WHITELIST_STATUS = frozenset({"active", "disabled"})


def _audit(session: Session, username: str, action: str, target_type: str, target_id: str, detail: dict, now: datetime, ip_source: str | None):
    session.add(
        AuditLog(
            username=username,
            action=action,
            target_type=target_type,
            target_id=str(target_id)[:64],
            detail=json.dumps(detail, ensure_ascii=False),
            ip_source=ip_source,
            created_at=now,
        )
    )


def change_own_password(session: Session, user, current_password: str, new_password: str, confirm_password: str, now: datetime, ip_source: str | None):
    if not isinstance(current_password, str) or not verify_password(current_password, user.password_hash):
        raise ApiError(400, "current_password")
    if not isinstance(new_password, str) or new_password.strip() == "" or len(new_password) > 128 or new_password == current_password:
        raise ApiError(400, "new_password")
    if new_password != confirm_password:
        raise ApiError(400, "confirm_password")
    user.password_hash = hash_password(new_password)
    _audit(session, user.username, "change_password", "user", user.username, {}, now, ip_source)
    return {"username": user.username}


def _claim(session: Session, client_id: int, key: str, fingerprint: str, now: datetime):
    from netpulse.auth import expires_in_seven_days

    row = ApiIdempotency(
        client_id=client_id,
        idem_key=key,
        request_fingerprint=fingerprint,
        op_state="running",
        response_body=None,
        created_at=now,
        expires_at=expires_in_seven_days(now),
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        existing = session.scalars(
            select(ApiIdempotency).where(ApiIdempotency.client_id == client_id, ApiIdempotency.idem_key == key)
        ).one()
        if existing.request_fingerprint != fingerprint:
            raise ApiError(409, "fingerprint")
        if not existing.response_body:
            raise ApiError(409, "in progress")
        return json.loads(existing.response_body), existing.response_status, True
    session.expunge(row)
    return None, None, False


def _finish(session: Session, client_id: int, key: str, status: int, body: dict):
    row = session.scalars(
        select(ApiIdempotency).where(ApiIdempotency.client_id == client_id, ApiIdempotency.idem_key == key)
    ).one()
    row.op_state = "done"
    row.response_status = status
    row.response_body = json.dumps(body, ensure_ascii=False)
    session.flush()
    return body, status


def huawei_ids(session: Session) -> list[int]:
    stmt = select(Switch.id).where(Switch.is_active == 1, Switch.vendor == "huawei")
    return [int(item) for item in session.scalars(stmt)]


# ---------- 凭证档案（V7 §7.6 / §7.6.9） ----------

# SNMP 与 SSH 各半张表。kind 决定拿哪一半去比对，见 _profile_row。
_PROFILE_SNMP_COLUMNS = (
    "snmp_version",
    "snmp_community_encrypted",
    "snmp_write_community_encrypted",
    "snmp_v3_user",
    "snmp_auth_protocol",
    "snmp_auth_key_encrypted",
    "snmp_priv_protocol",
    "snmp_priv_key_encrypted",
)
_PROFILE_SSH_COLUMNS = ("ssh_port", "ssh_username", "ssh_password_encrypted")
_PROFILE_CREDENTIAL_COLUMNS = _PROFILE_SNMP_COLUMNS + _PROFILE_SSH_COLUMNS


def _clean(value) -> str | None:
    """空串与 None 一样都当没填。界面上被清空的输入框会送空串。"""
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _reencrypt(keys, cipher: str | None) -> str | None:
    """档案里的密文解密后用主密钥重新加密。空值原样保留为 None。"""
    if not cipher:
        return None
    return encrypt(keys, decrypt(keys, cipher))


def _validate_snmp(
    *,
    version: str,
    community: str | None,
    write_community: str | None,
    v3_user: str | None,
    auth_protocol: str | None,
    auth_key: str | None,
    priv_protocol: str | None,
    priv_key: str | None,
) -> None:
    """按 §7.6.9.2 与 §7.6.9.6 校验 SNMP 档案的必填与互斥。"""
    require_enum("snmp_version", version, SNMP_VERSIONS)
    require_enum("snmp_auth_protocol", auth_protocol, AUTH_PROTOCOLS)
    require_enum("snmp_priv_protocol", priv_protocol, PRIV_PROTOCOLS)
    # 有 priv 必须有 auth。数据库层另有 ck_credential_profile_snmp，这里给出可读的字段名。
    derive_security_level(auth_protocol, priv_protocol)
    require_min_chars("snmp_auth_key", auth_key, USM_KEY_MIN)
    require_min_chars("snmp_priv_key", priv_key, USM_KEY_MIN)

    if version == "v3":
        # SNMPv3 没有写 community 这回事，读写由 VACM 视图控制。见 §7.6.9.6
        if not v3_user:
            raise ApiError(400, "snmp_v3_user")
        require_chars("snmp_v3_user", v3_user)
        if community:
            raise ApiError(400, "community")
        if write_community:
            raise ApiError(400, "write_community")
        return

    if not community:
        raise ApiError(400, "community")
    if v3_user:
        raise ApiError(400, "snmp_v3_user")
    if auth_protocol or auth_key or priv_protocol or priv_key:
        raise ApiError(400, "snmp_auth_protocol")


def _validate_ssh(*, username: str | None, password: str | None) -> None:
    if not username:
        raise ApiError(400, "ssh_username")
    require_chars("username", username)
    if not password:
        raise ApiError(400, "ssh_password")


def _profile_row(
    keys,
    *,
    kind: str,
    name: str,
    vendor: str,
    description: str | None,
    version: str | None,
    community: str | None,
    write_community: str | None,
    v3_user: str | None,
    auth_protocol: str | None,
    auth_key: str | None,
    priv_protocol: str | None,
    priv_key: str | None,
    ssh_port: int | None,
    ssh_username: str | None,
    password: str | None,
) -> tuple[dict, dict]:
    """返回 (入库值, 明文快照)。

    明文快照用于改档时判断「凭证内容是否真的变了」。必须比明文不能比密文——
    Fernet 每次加密都换随机 IV，同一段口令重加密后密文必然不同，
    比密文会把「只改了一句说明」误判成轮换。
    """
    require_enum("kind", kind, PROFILE_KINDS)
    if vendor != "huawei":
        raise ApiError(400, "vendor")
    require_chars("profile_name", name)
    if not name:
        raise ApiError(400, "name")

    snmp_fields = (community, write_community, v3_user, auth_protocol, auth_key, priv_protocol, priv_key)
    if kind == "snmp":
        # 不看 ssh_port：它在 DDL 上带 DEFAULT 22，SNMP 档案读回来也是 22，判不出调用方传了什么。
        if any(value is not None for value in (ssh_username, password)):
            raise ApiError(400, "ssh_username")
        _validate_snmp(
            version=version or "v2c",
            community=community,
            write_community=write_community,
            v3_user=v3_user,
            auth_protocol=auth_protocol,
            auth_key=auth_key,
            priv_protocol=priv_protocol,
            priv_key=priv_key,
        )
        snmp_version = version or "v2c"
    else:
        if any(value is not None for value in snmp_fields) or (version is not None and version != "v2c"):
            raise ApiError(400, "snmp_version")
        _validate_ssh(username=ssh_username, password=password)
        snmp_version = None

    values = {
        "name": name,
        "kind": kind,
        "vendor": "huawei",
        "description": description,
        "snmp_version": snmp_version,
        "snmp_v3_user": v3_user,
        "snmp_auth_protocol": auth_protocol,
        "snmp_priv_protocol": priv_protocol,
        "ssh_port": ssh_port if ssh_port is not None else (22 if kind == "ssh" else None),
        "ssh_username": ssh_username,
        "snmp_community_encrypted": encrypt(keys, community) if community else None,
        "snmp_write_community_encrypted": encrypt(keys, write_community) if write_community else None,
        "snmp_auth_key_encrypted": encrypt(keys, auth_key) if auth_key else None,
        "snmp_priv_key_encrypted": encrypt(keys, priv_key) if priv_key else None,
        "ssh_password_encrypted": encrypt(keys, password) if password else None,
    }
    plain = {
        "snmp_version": snmp_version,
        "snmp_community_encrypted": community,
        "snmp_write_community_encrypted": write_community,
        "snmp_v3_user": v3_user,
        "snmp_auth_protocol": auth_protocol,
        "snmp_auth_key_encrypted": auth_key,
        "snmp_priv_protocol": priv_protocol,
        "snmp_priv_key_encrypted": priv_key,
        "ssh_port": ssh_port,
        "ssh_username": ssh_username,
        "ssh_password_encrypted": password,
    }
    return values, plain


def _plain_of(row: CredentialProfile, keys, column: str):
    """把档案当前某一列还原成明文，用于和改动后的明文比对。"""
    value = getattr(row, column)
    if column.endswith("_encrypted"):
        return decrypt(keys, value) if value else None
    return value


def credential_profile_public(row: CredentialProfile, *, referenced: int = 0) -> dict:
    """只回 has_* 布尔，永不返回凭证明文或密文。见 §7.6.7。

    下面补的 version / v3_user / auth_protocol / priv_protocol / ssh_username
    **不是密钥**：版本号是枚举、用户名是账号名、算法名是公开的取值。之所以要回，
    是因为编辑对话框得让人看见「现在是什么」才能改——只给 has_* 的话，
    界面上是一片空白，操作者无从判断自己改成了什么。
    真正不能回的是 community、auth_key、priv_key、password 这四个密钥，
    它们在接口里只以 has_* 布尔出现。改动这三个列名时要一并复核本函数。
    """
    return {
        "id": int(row.id),
        "name": row.name,
        "kind": row.kind,
        "vendor": row.vendor,
        "description": row.description,
        "enabled": bool(row.enabled),
        "revision": int(row.revision),
        "security_level": derive_security_level(row.snmp_auth_protocol, row.snmp_priv_protocol)
        if row.kind == "snmp"
        else None,
        "referenced_switches": int(referenced),
        "has_read_community": bool(row.snmp_community_encrypted),
        "has_write_community": bool(row.snmp_write_community_encrypted),
        "has_auth_key": bool(row.snmp_auth_key_encrypted),
        "has_priv_key": bool(row.snmp_priv_key_encrypted),
        "has_password": bool(row.ssh_password_encrypted),
        # 以下四项是给编辑对话框用的非密钥字段，见上面的说明
        "version": row.snmp_version,
        "v3_user": row.snmp_v3_user,
        "auth_protocol": row.snmp_auth_protocol,
        "priv_protocol": row.snmp_priv_protocol,
        "ssh_port": row.ssh_port,
        "ssh_username": row.ssh_username,
        "created_by": row.created_by,
        "updated_by": row.updated_by,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _reference_counts(session: Session) -> dict[int, int]:
    counts: dict[int, int] = {}
    for column in (Switch.snmp_profile_id, Switch.ssh_profile_id):
        for profile_id, count in session.execute(
            select(column, func.count()).group_by(column)
        ):
            if profile_id is not None:
                counts[int(profile_id)] = counts.get(int(profile_id), 0) + int(count)
    return counts


def list_credential_profiles(session: Session, kind: str | None = None) -> list[dict]:
    stmt = select(CredentialProfile)
    if kind:
        require_enum("kind", kind, PROFILE_KINDS)
        stmt = stmt.where(CredentialProfile.kind == kind)
    rows = session.scalars(stmt.order_by(CredentialProfile.id)).all()
    counts = _reference_counts(session)
    return [credential_profile_public(row, referenced=counts.get(int(row.id), 0)) for row in rows]


def create_credential_profile(session: Session, *, operator: str, keys, now: datetime, **fields) -> dict:
    kind = _clean(fields.get("kind"))
    values, _plain = _profile_row(
        keys,
        kind=kind,
        name=_clean(fields.get("name")),
        vendor=_clean(fields.get("vendor")) or "huawei",
        description=_clean(fields.get("description")),
        version=_clean(fields.get("version")),
        community=_clean(fields.get("community")),
        write_community=_clean(fields.get("write_community")),
        v3_user=_clean(fields.get("v3_user")),
        auth_protocol=_clean(fields.get("auth_protocol")),
        auth_key=_clean(fields.get("auth_key")),
        priv_protocol=_clean(fields.get("priv_protocol")),
        priv_key=_clean(fields.get("priv_key")),
        ssh_port=fields.get("ssh_port"),
        ssh_username=_clean(fields.get("ssh_username")),
        password=_clean(fields.get("password")),
    )
    row = CredentialProfile(
        **values,
        enabled=True,
        revision=1,
        created_by=operator,
        updated_by=operator,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ApiError(409, "name") from exc
    session.expunge(row)
    saved = reload(session, CredentialProfile, name=values["name"])
    _audit(session, operator, "credential_profile.create", "credential_profile", saved.id,
           {"kind": saved.kind, "fields": sorted(_PROFILE_CREDENTIAL_COLUMNS)}, now, fields.get("ip_source"))
    return credential_profile_public(saved)


def update_credential_profile(session: Session, *, operator: str, profile_id: int, keys, now: datetime, **fields) -> dict:
    row = session.get(CredentialProfile, profile_id)
    if row is None:
        raise ApiError(404, "credential_profile")
    ip_source = fields.get("ip_source")
    touched = {key: _clean(fields[key]) for key in fields if key not in ("ip_source",)}
    values, plain_next = _profile_row(
        keys,
        kind=_clean(touched.get("kind")) or row.kind,
        name=_clean(touched.get("name")) or row.name,
        vendor="huawei",
        description=_clean(fields["description"]) if "description" in fields else row.description,
        version=_clean(touched.get("version")) if "version" in touched else row.snmp_version,
        community=_clean(fields["community"]) if "community" in fields else (
            decrypt(keys, row.snmp_community_encrypted) if row.snmp_community_encrypted else None),
        write_community=_clean(fields["write_community"]) if "write_community" in fields else (
            decrypt(keys, row.snmp_write_community_encrypted) if row.snmp_write_community_encrypted else None),
        v3_user=_clean(fields["v3_user"]) if "v3_user" in fields else row.snmp_v3_user,
        auth_protocol=_clean(fields["auth_protocol"]) if "auth_protocol" in fields else row.snmp_auth_protocol,
        auth_key=_clean(fields["auth_key"]) if "auth_key" in fields else (
            decrypt(keys, row.snmp_auth_key_encrypted) if row.snmp_auth_key_encrypted else None),
        priv_protocol=_clean(fields["priv_protocol"]) if "priv_protocol" in fields else row.snmp_priv_protocol,
        priv_key=_clean(fields["priv_key"]) if "priv_key" in fields else (
            decrypt(keys, row.snmp_priv_key_encrypted) if row.snmp_priv_key_encrypted else None),
        ssh_port=fields["ssh_port"] if "ssh_port" in fields else row.ssh_port,
        ssh_username=_clean(fields["ssh_username"]) if "ssh_username" in fields else row.ssh_username,
        password=_clean(fields["password"]) if "password" in fields else (
            decrypt(keys, row.ssh_password_encrypted) if row.ssh_password_encrypted else None),
    )
    changed = []
    # 只按 kind 选中的一半比对。ssh_port 在 DDL 上带 DEFAULT 22，SNMP 档案读回来也是 22，
    # 拿它参与比对会永远判成「变了」。
    scope = _PROFILE_SNMP_COLUMNS if row.kind == "snmp" else _PROFILE_SSH_COLUMNS
    for name in scope:
        if plain_next[name] != _plain_of(row, keys, name):
            changed.append(name)
    for name, value in values.items():
        setattr(row, name, value)
    row.updated_by = operator
    row.updated_at = now
    if changed:
        # 只有凭证内容变了才走版本。只改名字或说明不该把所有交换机标成待生效。
        row.revision = int(row.revision) + 1
    session.flush()
    _audit(session, operator, "credential_profile.update", "credential_profile", row.id,
           {"changed_fields": changed}, now, ip_source)
    return credential_profile_public(row)


def deactivate_credential_profile(session: Session, *, operator: str, profile_id: int, now: datetime,
                                  reason: str | None = None, ip_source: str | None = None) -> dict:
    row = session.get(CredentialProfile, profile_id)
    if row is None or not row.enabled:
        raise ApiError(404, "credential_profile")
    column = Switch.snmp_profile_id if row.kind == "snmp" else Switch.ssh_profile_id
    referenced = [int(item) for item in session.scalars(select(Switch.id).where(column == profile_id))]
    if referenced:
        # 停用会让这些交换机立刻失去凭证，表现为一批设备同时采集失败。见 §7.6.5
        raise ApiError(409, "credential_profile", {"referenced_switches": referenced})
    row.enabled = False
    row.updated_by = operator
    row.updated_at = now
    session.flush()
    _audit(session, operator, "credential_profile.deactivate", "credential_profile", row.id,
           {"reason": reason or ""}, now, ip_source)
    return {"id": int(row.id), "enabled": False}


def resolve_profile(session: Session, *, operator: str, profile_id: int, keys, now: datetime,
                    ip_source: str | None = None) -> dict:
    """把档案解析到引用它的全部交换机。

    不连接设备、不写设备配置、不占 per-host 锁、不计入 K_ssh。重复执行是幂等的。
    """
    profile = session.get(CredentialProfile, profile_id)
    if profile is None:
        raise ApiError(404, "credential_profile")
    column = Switch.snmp_profile_id if profile.kind == "snmp" else Switch.ssh_profile_id
    rows = session.scalars(select(Switch).where(column == profile_id)).all()
    for row in rows:
        if profile.kind == "snmp":
            row.snmp_version = profile.snmp_version
            row.snmp_community_encrypted = _reencrypt(keys, profile.snmp_community_encrypted)
            row.snmp_write_community_encrypted = _reencrypt(keys, profile.snmp_write_community_encrypted)
            row.snmp_v3_user = profile.snmp_v3_user
            row.snmp_auth_protocol = profile.snmp_auth_protocol
            row.snmp_auth_key_encrypted = _reencrypt(keys, profile.snmp_auth_key_encrypted)
            row.snmp_priv_protocol = profile.snmp_priv_protocol
            row.snmp_priv_key_encrypted = _reencrypt(keys, profile.snmp_priv_key_encrypted)
            row.snmp_profile_revision = profile.revision
        else:
            row.ssh_port = profile.ssh_port
            row.ssh_username = profile.ssh_username
            row.ssh_password_encrypted = _reencrypt(keys, profile.ssh_password_encrypted)
            row.ssh_profile_revision = profile.revision
        row.credential_resolved_at = now
    session.flush()
    _audit(session, operator, "credential_profile.resolve", "credential_profile", profile.id,
           {"kind": profile.kind, "revision": int(profile.revision), "switches": [int(r.id) for r in rows]},
           now, ip_source)
    return {
        "id": int(profile.id),
        "kind": profile.kind,
        "revision": int(profile.revision),
        "resolved": len(rows),
        "switches": [int(row.id) for row in rows],
    }


def rebind_switch_credentials(session: Session, *, operator: str, switch_id: int, keys, now: datetime,
                              snmp_profile_id: int | None = None, ssh_profile_id: int | None = None,
                              ip_source: str | None = None) -> dict:
    row = session.get(Switch, switch_id)
    if row is None or not row.is_active:
        raise ApiError(404, "switch")
    changed = []
    if snmp_profile_id is not None:
        profile = session.get(CredentialProfile, snmp_profile_id)
        if profile is None or profile.kind != "snmp":
            raise ApiError(404, "credential_profile")
        if not profile.enabled:
            raise ApiError(409, "credential_profile")
        row.snmp_profile_id = profile.id
        changed.append("snmp")
    if ssh_profile_id is not None:
        profile = session.get(CredentialProfile, ssh_profile_id)
        if profile is None or profile.kind != "ssh":
            raise ApiError(404, "credential_profile")
        if not profile.enabled:
            raise ApiError(409, "credential_profile")
        row.ssh_profile_id = profile.id
        changed.append("ssh")
    session.flush()
    # 改绑后立刻按档案重新解析一次，别留下指向新档案的旧快照
    for profile_id in (snmp_profile_id, ssh_profile_id):
        if profile_id is not None:
            resolve_profile(session, operator=operator, profile_id=profile_id, keys=keys, now=now,
                            ip_source=ip_source)
    session.refresh(row)
    _audit(session, operator, "switch.credentials", "switch", row.id, {"rebound": changed}, now, ip_source)
    return switch_public(row, _profile_views(session))


def _profile_views(session: Session) -> dict[int, CredentialProfile]:
    return {int(row.id): row for row in session.scalars(select(CredentialProfile))}


def create_switch(
    session: Session,
    *,
    operator: str,
    name: str,
    ip_address: str,
    vendor: str,
    model: str | None,
    snmp_profile_id: int,
    ssh_profile_id: int | None = None,
    keys,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    if vendor != "huawei":
        raise ApiError(400, "vendor")
    require_chars("name", name)
    if not ip_address or len(ip_address) > 50:
        raise ApiError(400, "ip_address")
    # SNMP 是一期唯一采集主路径，不绑定等于登记一台注定采集失败的设备。见 §7.6.6
    if snmp_profile_id is None:
        raise ApiError(400, "snmp_profile_id")
    profile = session.get(CredentialProfile, snmp_profile_id)
    if profile is None or profile.kind != "snmp":
        raise ApiError(400, "snmp_profile_id")
    if not profile.enabled:
        raise ApiError(409, "snmp_profile_id")
    row = Switch(
        name=name,
        ip_address=ip_address,
        vendor="huawei",
        model=model,
        snmp_profile_id=profile.id,
        ssh_profile_id=ssh_profile_id,
        is_active=True,
        arp_via_cli=False,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ApiError(409, "ip_address") from exc
    session.expunge(row)
    saved = reload(session, Switch, ip_address=ip_address)
    resolve_profile(session, operator=operator, profile_id=profile.id, keys=keys, now=now, ip_source=ip_source)
    if ssh_profile_id is not None:
        resolve_profile(session, operator=operator, profile_id=ssh_profile_id, keys=keys, now=now,
                        ip_source=ip_source)
    _audit(session, operator, "switch.create", "switch", saved.id,
           {"ip_address": ip_address, "vendor": "huawei", "snmp_profile_id": int(profile.id)}, now, ip_source)
    return {"id": int(saved.id), "name": saved.name, "ip_address": saved.ip_address,
            "vendor": saved.vendor, "model": saved.model,
            "snmp_profile_id": int(saved.snmp_profile_id or 0),
            "ssh_profile_id": int(saved.ssh_profile_id or 0)}


def probe_mac_source(
    session: Session,
    *,
    operator: str,
    switch_id: int,
    keys,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    """重新探测这台设备的 MAC 采集路径，把结论落到 switches 上。见 V7 §4.3.1。

    落库而不是每轮判断：采集 worker 是多副本常驻的，内存缓存会让每个副本各探一次，
    进程重启后又回到未探测。存库则所有副本读同一行、跨重启存活、结论可追溯。
    参照 LibreNMS 的 devices.features（§1.6）。

    同时用同一趟 SNMP 把 sysDescr 读回来补全 `switches.model`——**型号由采集回写，
    不由人工填**，见 V7 §7.3。sysDescr 走标准 MIB，不占 SSH。

    本函数**不结算**任何东西：不碰 miss_rounds，不刷新 last_collect_time。
    探测不通过时保持 unknown 且**不写** mac_source_checked_at——没有结论就没有时间戳，
    否则时间戳会让「已探测但两条路都不通」和「还没探测」看起来一样。
    """
    switch = session.get(Switch, switch_id)
    if switch is None or not switch.is_active or switch.vendor != "huawei":
        raise ApiError(404, "switch")

    if not probe_enabled():
        # 主动探测有独立开关 SNMP_PROBE_ENABLED，与周期采集的 SNMP_COLLECT_ENABLED 分开。
        # 周期采集一期保持关闭，AGENTS.md 那条 must 不动。见 collect_shell.probe_enabled。
        return {
            "switch_id": int(switch.id),
            "mac_source": switch.mac_source or MAC_SOURCE_UNKNOWN,
            "mac_source_checked_at": _iso(switch.mac_source_checked_at),
            "mac_via_snmp": switch.mac_source in MAC_SOURCES_VIA_SNMP,
            "model": switch.model,
            "probed": False,
            "reason": "probe_disabled",
        }

    try:
        found = probe(int(switch.id), _probe_credentials(keys, switch))
    except CollectionNotReady as exc:
        # 采样夹具没过，不连设备。结论保持 unknown，但不写成失败——
        # 「还没能力探测」和「探测了没通过」是两件事，后者要等 §15.1 通了才会发生。
        return {
            "switch_id": int(switch.id),
            "mac_source": MAC_SOURCE_UNKNOWN,
            "mac_source_checked_at": _iso(switch.mac_source_checked_at),
            "mac_via_snmp": False,
            "model": switch.model,
            "probed": False,
            "reason": str(exc),
        }

    source = found.get("mac_source")
    if source not in MAC_SOURCES:
        raise ApiError(502, "mac_source")

    previous = switch.mac_source or MAC_SOURCE_UNKNOWN
    switch.mac_source = source
    switch.mac_source_checked_at = now if source != MAC_SOURCE_UNKNOWN else None

    # 型号：认不出时保持原值不动。拿 None 去覆盖，会把人工填过的型号抹成空，
    # 之后再也分不清是「这次没读到」还是「设备真的没有型号」。
    model = found.get("model")
    model_changed = False
    if model and model != (switch.model or "").strip():
        switch.model = model
        model_changed = True

    session.flush()
    _audit(
        session, operator, "switch.probe_mac_source", "switch", str(switch.id),
        {
            "mac_source": {"from": previous, "to": source},
            "model": {"to": model, "changed": model_changed},
            # 固件版本不单独存列，只留在审计里备查。要做「固件升级后自动重探」
            # 才需要持久化 sysDescr 快照，那是 V7 §十八 的待补项。
            "firmware": found.get("firmware"),
        },
        now, ip_source,
    )
    return {
        "switch_id": int(switch.id),
        "mac_source": source,
        "mac_source_checked_at": _iso(switch.mac_source_checked_at),
        "mac_via_snmp": source in MAC_SOURCES_VIA_SNMP,
        "model": switch.model,
        "model_changed": model_changed,
        "firmware": found.get("firmware"),
        "probed": True,
        "changed": previous != source,
    }


def _probe_credentials(keys, switch: Switch) -> dict:
    """解密出这台设备的 SNMP / SSH 凭证，只在探测调用内使用，不落库、不回传。"""
    def plain(column):
        value = getattr(switch, column)
        return decrypt(keys, value) if value else None

    return {
        "ip_address": switch.ip_address,
        "snmp_version": switch.snmp_version,
        "community": plain("snmp_community_encrypted"),
        "v3_user": switch.snmp_v3_user,
        "auth_protocol": switch.snmp_auth_protocol,
        "auth_key": plain("snmp_auth_key_encrypted"),
        "priv_protocol": switch.snmp_priv_protocol,
        "priv_key": plain("snmp_priv_key_encrypted"),
        "ssh_port": switch.ssh_port or 22,
        "ssh_username": switch.ssh_username,
        "ssh_password": plain("ssh_password_encrypted"),
    }


def set_port_role(
    session: Session,
    *,
    operator: str,
    switch_id: int,
    port_ifindex: int,
    port_name: str,
    role: str,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    if role not in PORT_ROLES:
        raise ApiError(400, "role")
    require_chars("port_name", port_name)
    switch = session.get(Switch, switch_id)
    if switch is None or not switch.is_active or switch.vendor != "huawei":
        raise ApiError(404, "switch")
    port = session.scalars(
        select(SwitchPort).where(SwitchPort.switch_id == switch_id, SwitchPort.port_ifindex == port_ifindex)
    ).one_or_none()
    if port is None:
        port = SwitchPort(switch_id=switch_id, port_ifindex=port_ifindex, port_name=port_name, role=role)
        session.add(port)
        session.flush()
    else:
        port.role = role
        port.port_name = port_name
    _audit(
        session,
        operator,
        "port.role",
        "switch_port",
        f"{switch_id}:{port_ifindex}",
        {"role": role, "port_ifindex": port_ifindex},
        now,
        ip_source,
    )
    return {"switch_id": switch_id, "port_ifindex": port_ifindex, "port_name": port_name, "role": role}


def deactivate_switch(session: Session, *, operator: str, switch_id: int, reason: str, now: datetime, ip_source: str | None = None) -> dict:
    switch = session.get(Switch, switch_id)
    if switch is None or not switch.is_active:
        raise ApiError(404, "switch")
    switch.is_active = False
    session.add(SwitchDeleted(switch_id=switch.id, switch_name=switch.name, operator=operator, reason=reason, deleted_at=now))
    _audit(session, operator, "switch.deactivate", "switch", switch.id, {"reason": reason}, now, ip_source)
    return {"id": int(switch.id), "is_active": False}


def _whitelist_payload(row: Whitelist) -> dict:
    created = row.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.created_at else None
    return {
        "code": 0,
        "message": "ok",
        "data": {
            "id": int(row.id),
            "mac_address": row.mac_address,
            "status": row.status,
            "effective": row.status == "active",
            "created_at": created,
        },
    }


def _mac(value: str) -> str:
    try:
        return normalize_mac(value or "")
    except ValueError as exc:
        raise ApiError(400, "mac_address") from exc


def create_whitelist(session: Session, *, client_id: int, client_name: str, path: str, body: dict, headers: dict, now: datetime, ip_source: str | None = None):
    from netpulse.auth import idem_key

    mac = _mac(body.get("mac_address") or "")
    ticket = idem_key(body.get("approval_ticket_id"), headers)
    for field in ("device_name", "device_type", "department", "owner"):
        require_chars(field, body.get(field))
    bind_type = body.get("bind_type") or "global"
    if bind_type != "global" or body.get("bindings"):
        raise ApiError(400, "bindings")
    fingerprint = request_fingerprint("POST", path, mac)
    replay, status, done = _claim(session, client_id, ticket, fingerprint, now)
    if done:
        return replay, status
    row = Whitelist(
        mac_address=mac,
        device_name=body.get("device_name"),
        device_type=body.get("device_type"),
        department=body.get("department"),
        owner=body.get("owner"),
        bind_type="global",
        status="active",
        approval_ticket_id=ticket,
        source="api",
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ApiError(409, "mac_address") from exc
    session.expunge(row)
    saved = reload(session, Whitelist, mac_address=mac)
    payload = _whitelist_payload(saved)
    _audit(session, client_name, "whitelist.create", "whitelist", saved.id, {"mac_address": mac}, now, ip_source)
    return _finish(session, client_id, ticket, 200, payload)


def set_whitelist_status(session: Session, *, client_id: int, client_name: str, path: str, mac: str, body: dict, headers: dict, now: datetime, ip_source: str | None = None):
    from netpulse.auth import idem_key

    normalized = _mac(mac)
    status = (body.get("status") or "").lower()
    if status not in WHITELIST_STATUS:
        raise ApiError(400, "status")
    ticket = idem_key(body.get("approval_ticket_id"), headers)
    fingerprint = request_fingerprint("PUT", path, normalized, status)
    replay, stored, done = _claim(session, client_id, ticket, fingerprint, now)
    if done:
        return replay, stored
    row = session.scalars(select(Whitelist).where(Whitelist.mac_address == normalized)).one_or_none()
    if row is None:
        session.rollback()
        raise ApiError(404, "whitelist")
    row.status = status
    row.updated_at = now
    row.approval_ticket_id = ticket
    payload = _whitelist_payload(row)
    _audit(session, client_name, "whitelist.status", "whitelist", row.id, {"status": status, "mac_address": normalized}, now, ip_source)
    return _finish(session, client_id, ticket, 200, payload)


def device_view(session: Session, mac: str) -> dict:
    normalized = _mac(mac)
    ledger = session.scalars(select(DeviceLedger).where(DeviceLedger.mac_address == normalized)).one_or_none()
    if ledger is None:
        raise ApiError(404, "device")
    white = session.scalars(select(Whitelist).where(Whitelist.mac_address == normalized)).one_or_none()
    return {
        "code": 0,
        "message": "ok",
        "data": {
            "mac_address": ledger.mac_address,
            "ip_address": ledger.ip_address,
            "status": ledger.status,
            "miss_rounds": ledger.miss_rounds,
            "current_switch_id": ledger.current_switch_id,
            "current_port_ifindex": ledger.current_port_ifindex,
            "current_port_name": ledger.current_port_name,
            "whitelist_status": None if white is None else white.status,
            "enforce": phase1_enforce_jobs(),
        },
    }


def preview_replicas(n: int, period_sec: int) -> dict:
    return {"w_init": w_init(n, period_sec), "t_onboard_sec": 15, "writes_collect_replicas": False}


def confirm_replicas(session: Session, store, *, operator: str, value: int, confirm: bool, n: int, period_sec: int, now: datetime, ip_source: str | None = None) -> dict:
    if confirm is not True:
        raise ApiError(400, "confirm")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ApiError(400, "value")
    old = store.get()
    _audit(
        session,
        operator,
        "replica.confirm",
        "collect_replicas",
        "netpulse:COLLECT_REPLICAS",
        {"old": old, "new": value, "n": n, "period_sec": period_sec, "source": "wizard_init"},
        now,
        ip_source,
    )
    session.flush()
    store.set(value)
    return {"value": value, "old": old}


def replica_state(store) -> dict:
    return {"value": store.get()}


def _iso(value) -> str | None:
    if value is None:
        return None
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _credential_state(switch: Switch, profile: CredentialProfile | None, revision) -> str:
    """已生效 / 待生效 / 未绑定。见 §7.6.3。"""
    if profile is None:
        return "unbound"
    if revision is None:
        return "unbound"
    return "active" if int(revision) >= int(profile.revision) else "stale"


def switch_public(row: Switch, profiles: dict[int, CredentialProfile] | None = None) -> dict:
    profiles = profiles or {}
    snmp_profile = profiles.get(int(row.snmp_profile_id)) if row.snmp_profile_id else None
    ssh_profile = profiles.get(int(row.ssh_profile_id)) if row.ssh_profile_id else None
    return {
        "id": int(row.id),
        "name": row.name,
        "ip_address": row.ip_address,
        "vendor": row.vendor,
        "model": row.model,
        "is_active": bool(row.is_active),
        "status": row.status,
        "snmp_profile_id": int(row.snmp_profile_id) if row.snmp_profile_id else None,
        "snmp_profile_name": snmp_profile.name if snmp_profile else None,
        "ssh_profile_id": int(row.ssh_profile_id) if row.ssh_profile_id else None,
        "ssh_profile_name": ssh_profile.name if ssh_profile else None,
        "credential_state": _credential_state(row, snmp_profile, row.snmp_profile_revision),
        "credential_resolved_at": _iso(row.credential_resolved_at),
        "mac_source": row.mac_source or MAC_SOURCE_UNKNOWN,
        "mac_source_checked_at": _iso(row.mac_source_checked_at),
        "mac_via_snmp": row.mac_source in MAC_SOURCES_VIA_SNMP,
        "last_collect_time": _iso(row.last_collect_time),
    }


def list_switches(session: Session) -> list[dict]:
    rows = session.scalars(select(Switch).order_by(Switch.id)).all()
    profiles = _profile_views(session)
    return [switch_public(row, profiles) for row in rows]


def list_ports(session: Session, switch_id: int) -> list[dict]:
    switch = session.get(Switch, switch_id)
    if switch is None:
        raise ApiError(404, "switch")
    rows = session.scalars(
        select(SwitchPort).where(SwitchPort.switch_id == switch_id).order_by(SwitchPort.port_ifindex)
    ).all()
    return [
        {
            "port_ifindex": row.port_ifindex,
            "port_name": row.port_name,
            "role": row.role,
            "mac_count": row.mac_count or 0,
            "suspect_cascade": bool(row.suspect_cascade),
            "link_type": row.link_type,
            "access_vlan": row.access_vlan,
        }
        for row in rows
    ]


def list_whitelists(session: Session, limit: int = 200) -> list[dict]:
    rows = session.scalars(select(Whitelist).order_by(Whitelist.id.desc()).limit(limit)).all()
    return [
        {
            "id": int(row.id),
            "mac_address": row.mac_address,
            "device_name": row.device_name,
            "device_type": row.device_type,
            "department": row.department,
            "owner": row.owner,
            "status": row.status,
            "source": row.source,
            "approval_ticket_id": row.approval_ticket_id,
            "created_at": _iso(row.created_at),
        }
        for row in rows
    ]


def create_manual_whitelist(
    session: Session,
    *,
    operator: str,
    body: dict,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    mac = _mac(body.get("mac_address") or "")
    for field in ("device_name", "device_type", "department", "owner"):
        require_chars(field, body.get(field))
    if (body.get("bind_type") or "global") != "global" or body.get("bindings"):
        raise ApiError(400, "bindings")
    row = Whitelist(
        mac_address=mac,
        device_name=body.get("device_name"),
        device_type=body.get("device_type"),
        department=body.get("department"),
        owner=body.get("owner"),
        bind_type="global",
        status="active",
        approval_ticket_id=None,
        source="manual",
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ApiError(409, "mac_address") from exc
    session.expunge(row)
    saved = reload(session, Whitelist, mac_address=mac)
    _audit(session, operator, "whitelist.create", "whitelist", saved.id, {"mac_address": mac, "source": "manual"}, now, ip_source)
    return _whitelist_payload(saved)["data"]


def set_manual_whitelist_status(
    session: Session,
    *,
    operator: str,
    mac: str,
    status: str,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    normalized = _mac(mac)
    lowered = (status or "").lower()
    if lowered not in WHITELIST_STATUS:
        raise ApiError(400, "status")
    row = session.scalars(select(Whitelist).where(Whitelist.mac_address == normalized)).one_or_none()
    if row is None:
        raise ApiError(404, "whitelist")
    row.status = lowered
    row.updated_at = now
    _audit(
        session,
        operator,
        "whitelist.status",
        "whitelist",
        row.id,
        {"status": lowered, "mac_address": normalized, "source": "manual"},
        now,
        ip_source,
    )
    return _whitelist_payload(row)["data"]


def list_devices(session: Session, limit: int = 200) -> list[dict]:
    rows = session.scalars(select(DeviceLedger).order_by(DeviceLedger.id.desc()).limit(limit)).all()
    macs = [row.mac_address for row in rows]
    states = {}
    if macs:
        found = session.scalars(select(Whitelist).where(Whitelist.mac_address.in_(macs))).all()
        states = {item.mac_address: item.status for item in found}
    return [
        {
            "mac_address": row.mac_address,
            "ip_address": row.ip_address,
            "status": row.status,
            "miss_rounds": row.miss_rounds,
            "current_switch_id": row.current_switch_id,
            "current_port_ifindex": row.current_port_ifindex,
            "current_port_name": row.current_port_name,
            "whitelist_status": states.get(row.mac_address),
            "last_seen": _iso(row.last_seen),
        }
        for row in rows
    ]


def list_events(session: Session, limit: int = 200) -> list[dict]:
    rows = session.scalars(select(DetectionEvent).order_by(DetectionEvent.created_at.desc()).limit(limit)).all()
    return [
        {
            "id": int(row.id) if row.id is not None else None,
            "event_type": row.event_type,
            "mac_address": row.mac_address,
            "switch_id": row.switch_id,
            "port_ifindex": row.port_ifindex,
            "port_name": row.port_name,
            "port_role": row.port_role,
            "severity": row.severity,
            "detail": row.detail,
            "created_at": _iso(row.created_at),
        }
        for row in rows
    ]


def list_audits(session: Session, limit: int = 200) -> list[dict]:
    rows = session.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)).all()
    return [
        {
            "id": int(row.id) if row.id is not None else None,
            "username": row.username,
            "action": row.action,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "detail": row.detail,
            "created_at": _iso(row.created_at),
        }
        for row in rows
    ]
