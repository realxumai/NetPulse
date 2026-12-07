"""一期业务。不写阻断，不改 trunk，不把采集失败记进 miss_rounds。"""

import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from netpulse.auth import hash_password, verify_password
from netpulse.checks import (
    AUTH_PROTOCOLS,
    CHAR_CAP,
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
from netpulse import audit_actions
from netpulse import db
from netpulse.db import reload
from netpulse.errors import ApiError
from netpulse.fingerprint import request_fingerprint
from netpulse.guard import phase1_enforce_jobs
from netpulse.iprange import expand_ip_range
from netpulse.mac_probe import is_huawei
from netpulse.snmp_source import CollectionNotReady, probe
from netpulse.mac_probe import probe_fast
from netpulse.mac import normalize_mac
from netpulse.models import (
    ApiClient,
    ApiIdempotency,
    ApiToken,
    AuditLog,
    ConfigBackup,
    CredentialProfile,
    DetectionEvent,
    DeviceLedger,
    LldpNeighbor,
    Switch,
    SwitchDeleted,
    SwitchPort,
    Whitelist,
)
from netpulse.cli_feedback import parse_port_config
from netpulse.collect_columns import port_comment
from netpulse.running_config import (
    ConfigReadError,
    block_for,
    checksum_of,
    fetch_running_config,
    interface_blocks,
    is_access_user_port,
    is_management_port,
    orient_from_roots,
    reverse_observations,
    suggest_role,
)
from netpulse.wizard import capacity_advice, w_init

PORT_ROLES = frozenset({
    "user", "uplink", "downlink", "trusted", "phone", "ap", "unknown", "management",
})
WHITELIST_STATUS = frozenset({"active", "disabled"})
# 「配置证据有多新」的唯一判据。access_vlan 没有列级时间戳，能说明「这份值何时
# 被设备证实」的只有该台 switches.last_backup_time；超过这个天数只允许标 stale。
WHITELIST_VLAN_FRESH_DAYS = 7

# 批量登记时同时探测几台。
#
# **不是 V7 §2.2 里的 K_i，也不要往那个公式上靠。** K_i 算的是「稳态周期采集需要同时
# 占多少条会话」，这里算的是「一次性扫一段网段的最优并发」，两者生命周期不同：采集
# 是常驻的、每轮都要准点跑完；批量登记是人在界面上点一下、跑完就结束。把 K_i 的结论
# 搬过来会让日常维护窗口里的登记变得极慢，或者反过来把稳态采集撑爆。
#
# 取 4：每台的探测开一次 SNMP 会话，CLI 那一级还会开一次 SSH。更高时目标网段的
# agent 在几台同时应答下容易丢包，失败率上升，而且**丢包在结果里长得和「设备不可达」
# 一模一样**——归因时会先怀疑设备而不是探针，这正是 AGENTS.md 那条 must 要防的事。
# 更低只是白等：探测之间彼此独立，没有共享状态要保护，串行没有任何正确性好处。
BATCH_PROBE_WORKERS = 4

# 批量重探的单批台数上限。**这一条是权威值**，界面按时间预算算出的分段可能比它小
# （见前端 PROBE_REPROBE_* 常量），但不会比它大——两边不一致时用户会先在前端看到
# 「超了」却不知道真正的界在哪，这样提交后才吃后端的拒绝。
BATCH_REPROBE_LIMIT = 64

# 批量重探的单台预算（秒）。**必须不小于批量登记的 mac_probe.BATCH_PROBE_BUDGET（60）。**
# 这两个数字用途不同，但很容易被"顺手统一"掉：
# 批量登记里探不通就「不登记」，判错只影响这一台能不能进台账；
# 批量重探是**写操作**，判错会把库里已有的正确结论覆盖成 unknown——
# 现场 21 台里有 2 台（320、362）只有走 CLI 才读得到 FDB，
# 预算不够就会把它们判成不可达，`probe_mac_source` 照样落库，把一条对的结论改错。
# 取 75 是盖住实测最坏 40.3 秒之后仍留出余量，
# 这样预算充足时快路径与完整判据（_probe_async）逐级等价，不会比单台按钮少给机会。
# 代价是最坏情况下每一批更慢，界面按这个数分段（见前端 PROBE_BATCH_PER_SWITCH）。
BATCH_REPROBE_BUDGET = 75.0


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
    stmt = select(Switch.id).where(Switch.is_active == True, Switch.vendor == "huawei")  # noqa: E712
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


def _reference_count(session: Session, profile_id: int) -> int:
    """单个凭证的引用数（§30.28 D3）：两条 COUNT where 引用列 = pid，
    不再 `GROUP BY` 全表——单条接口只为匹配一个 id，扫全表是浪费。"""
    total = 0
    for column in (Switch.snmp_profile_id, Switch.ssh_profile_id):
        total += int(session.scalar(select(func.count()).where(column == profile_id)) or 0)
    return total


def get_credential_profile(session: Session, profile_id: int) -> dict | None:
    """单条凭证直查（§30.28 D3）：`session.get` 一次命中，附单 id 引用数。"""
    row = session.get(CredentialProfile, profile_id)
    if row is None:
        return None
    return credential_profile_public(row, referenced=_reference_count(session, profile_id))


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


def _switch_probe_credentials(keys, ip_address: str, snmp_profile: CredentialProfile | None,
                              ssh_profile: CredentialProfile | None) -> dict:
    """从**档案行**解出探测凭证，不从 switches 行。

    批量登记时设备还没入库，switches 上那套解析快照还不存在（那是 resolve_profile 写的），
    所以只能拿档案现解一次。凭证只在这次探测调用内使用，不落库、不回传。

    字段与 _probe_credentials 保持一致，mac_probe 只认这一套名字。
    """
    def plain(profile: CredentialProfile | None, column: str):
        if profile is None:
            return None
        value = getattr(profile, column, None)
        return decrypt(keys, value) if value else None

    return {
        "ip_address": ip_address,
        "snmp_version": (snmp_profile.snmp_version if snmp_profile else None) or "v2c",
        "community": plain(snmp_profile, "snmp_community_encrypted"),
        "v3_user": snmp_profile.snmp_v3_user if snmp_profile else None,
        "auth_protocol": snmp_profile.snmp_auth_protocol if snmp_profile else None,
        "auth_key": plain(snmp_profile, "snmp_auth_key_encrypted"),
        "priv_protocol": snmp_profile.snmp_priv_protocol if snmp_profile else None,
        "priv_key": plain(snmp_profile, "snmp_priv_key_encrypted"),
        "ssh_port": (ssh_profile.ssh_port if ssh_profile else None) or 22,
        "ssh_username": ssh_profile.ssh_username if ssh_profile else None,
        "ssh_password": plain(ssh_profile, "ssh_password_encrypted"),
    }


def _fit_name(raw: str | None, ip_address: str) -> tuple[str, bool]:
    """把设备自报的 sysName 压成一条能入库的名字。返回 (值, 是否被截断)。

    应用层按**字符数**卡，列宽是字节、达梦这台实例 `LENGTH_IN_CHAR=0`（§17.2）。
    sysName 上限 255 而 `CHAR_CAP['name']` 是 100，所以会超。

    **超长截断，不拒绝。** 名字太长是设备的命名风格问题，拦住它等于让一台好设备
    进不了台账。截断这件事必须随结果返回出去——不然看的人无从判断台账上那条名字
    是设备就这么叫的，还是我们自己砍了一半。
    """
    candidate = _clean(raw) or ip_address
    limit = CHAR_CAP["name"]
    if len(candidate) <= limit:
        return candidate, False
    return candidate[:limit], True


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
    probed: dict | None = None,
) -> dict:
    """登记一台交换机。**先探测再入库**——探不通的地址不进台账，见 V7 §4.3.1。

    「探不通」直接取 `mac_probe.probe()` 的结论，不另写一套判活：那个函数跑完
    三级判据，返回 `snmp` / `snmp_l2mam` / `cli` 就是「至少有一条路进得去」，
    `unknown` 才是都进不去。再叠一层 ping 或端口判活只会得到一个**不同的、更弱的**
    结论（ping 通不代表 SNMP 放行），还得多发一批包。

    `name` 传空就**用设备的 sysName 回填**，见 `_fit_name`。已经填了的一律不动——
    台账里的名称是人工维护的标签，设备改一次名字就跟一次会让「这台是 A 楼那台」
    这种记法失效。见 probe_mac_source 里的 _apply_identity，两处走同一套回填规则。

    `SNMP_PROBE_ENABLED=0` 时整段探测跳过，退回「登记即成功」。
    **不要为了让这个函数在测试里好跑而反过来判它**——测试本来就该压住这个开关，
    见 AGENTS.md 那条 must。
    """
    if vendor != "huawei":
        raise ApiError(400, "vendor")
    require_chars("name", name)
    if not ip_address or len(ip_address) > 50:
        raise ApiError(400, "ip_address")
    # 2026-11-05 B2-3（H-07）：登记一台交换机 = 让服务端主动去连这个地址。
    # 不校验就等于把 SNMP/SSH 客户端变成 SSRF 探针。与批量登记共用同一判据。
    from netpulse.iprange import validate_managed_ip

    ip_address = validate_managed_ip(ip_address)
    # SNMP 是一期唯一采集主路径，不绑定等于登记一台注定采集失败的设备。见 §7.6.6
    if snmp_profile_id is None:
        raise ApiError(400, "snmp_profile_id")
    profile = session.get(CredentialProfile, snmp_profile_id)
    if profile is None or profile.kind != "snmp":
        raise ApiError(400, "snmp_profile_id")
    if not profile.enabled:
        raise ApiError(409, "snmp_profile_id")
    # 原先这里**不校验** SSH 档案，于是传一个 kind='snmp' 的档案 id 也照收，
    # resolve_profile 按 snmp 分支走，把值写进了 ssh_* 几列。
    # rebind_switch_credentials 一直是对的，这里照它的口径补上。
    ssh_profile = None
    if ssh_profile_id is not None:
        ssh_profile = session.get(CredentialProfile, ssh_profile_id)
        if ssh_profile is None or ssh_profile.kind != "ssh":
            raise ApiError(400, "ssh_profile_id")
        if not ssh_profile.enabled:
            raise ApiError(409, "ssh_profile_id")

    found: dict | None = probed
    probe_reason: str | None = None
    if probed is not None:
        # 调用方已经探过了（批量登记按 IP 逐台并发探测）。**不要再探一次**——
        # 同一台探两遍不只是慢一倍：第二次的结论可能与第一次不同，
        # 于是「决定要不要登记」用的是第一次的结论、真正落库的是第二次的。
        probe_reason = "probed_by_caller"
    elif probe_enabled():
        try:
            found = probe(0, _switch_probe_credentials(keys, ip_address, profile, ssh_profile))
        except CollectionNotReady as exc:
            # 采样夹具没过，不连设备。**不因此拒绝登记**——「还没能力探测」和
            # 「探了没通」是两件事，前者只会在 §15.1 之前发生。
            probe_reason = str(exc)
    else:
        probe_reason = "probe_disabled"

    if found is not None:
        source = found.get("mac_source")
        if source not in MAC_SOURCES:
            raise ApiError(502, "mac_source")
        if source == MAC_SOURCE_UNKNOWN:
            # SNMP 与 SSH 都进不去。登记它等于往台账里塞一台注定采不到 MAC 的设备，
            # 而 §4.3 的空表语义随后会把指向它的台账行静默推进 miss_rounds。
            raise ApiError(502, "device_unreachable", {
                "ip_address": ip_address,
                "sys_name": found.get("sys_name"),
                "model": found.get("model"),
            })

    wanted = (name or "").strip()
    if wanted:
        resolved_name, truncated = _fit_name(wanted, ip_address)
        name_from = "input"
    else:
        resolved_name, truncated = _fit_name((found or {}).get("sys_name"), ip_address)
        name_from = "sysname" if (found or {}).get("sys_name") else "ip_address"
    require_chars("name", resolved_name)

    # 型号：设备自报的优先。认不出时保持请求体给的值，不拿 None 覆盖。
    resolved_model = (found or {}).get("model") or model
    source_value = (found or {}).get("mac_source") or MAC_SOURCE_UNKNOWN

    row = Switch(
        name=resolved_name,
        ip_address=ip_address,
        vendor="huawei",
        model=resolved_model,
        # 固件版本同样「认不出就留空，不用 None 覆盖」——新建的行本来就是空，
        # 这里写的是探测当场读到的值。它现在是 **shutdown 固件实测白名单**的键（checks.SHUTDOWN_TESTED_FIRMWARES）
        firmware_version=(found or {}).get("firmware"),
        # 整机序列号同纪律：探测读到 chassis 行的号就写，读不到就是 NULL。
        # 判据与实测见 collect_columns.parse_entity_serial 与 V7 §4.3.1。
        serial_number=(found or {}).get("serial"),
        snmp_profile_id=profile.id,
        ssh_profile_id=ssh_profile.id if ssh_profile else None,
        is_active=True,
        arp_via_cli=False,
        mac_source=source_value,
        mac_source_checked_at=now if source_value != MAC_SOURCE_UNKNOWN else None,
    )
    # **SAVEPOINT，必须在 session.add 之前开。**
    # 顺序很要紧：`session.add(row)` 只是把对象挂进 session，真正的 INSERT 发生在
    # 下一次 flush。而 `begin_nested()` 自己就会触发一次 autoflush——所以 savepoint
    # 开在 add 之后的话，那个 INSERT 是在**任何 savepoint 之外**执行的，撞唯一约束时
    # IntegrityError 直接冲出去，整段事务作废。savepoint 开在 add 之前，INSERT 才落在
    # 它里面，回滚只影响这一台。
    #
    # 用 SAVEPOINT 而不是 `session.rollback()`：整段批量登记是一个事务（路由层最后
    # commit 一次），裸 rollback 会把本段里**已经登记成功的那些行**一起回滚掉。
    # 单个调用时看不出问题，一旦嵌在批量里就是「第 50 台失败 → 前 49 台全部消失，
    # 而接口仍然报「登记 49 台」」。
    savepoint = session.begin_nested()
    try:
        session.add(row)
        session.flush()
    except IntegrityError as exc:
        # 回滚到 savepoint，段内此前的登记不动。转成 409 上抛给调用方处理。
        savepoint.rollback()
        # **不要在 rollback 之后再 expunge。** rollback 已经把这个 pending 对象
        # 从 session 里摘掉了，再 expunge 会抛
        # `Instance ... is not present in this Session`——把一个本该翻译成
        # 「这台已存在」的冲突，换成了一条谁也看不懂的内部错误。
        raise ApiError(409, "ip_address") from exc
    else:
        # **只在成功时 commit savepoint。** 写进 finally 会在 rollback 之后再 commit
        # 一次，把 savepoint 重新拉回「已提交」状态，随后 resolve_profile 的
        # INSERT 就在一个已经结束的 savepoint 里执行——达梦报 -6607 外键冲突，
        # 而错误栈指向的是 resolve_profile，和真正的病因隔着两层。
        savepoint.commit()
    session.expunge(row)
    saved = reload(session, Switch, ip_address=ip_address)
    resolve_profile(session, operator=operator, profile_id=profile.id, keys=keys, now=now, ip_source=ip_source)
    if ssh_profile is not None:
        resolve_profile(session, operator=operator, profile_id=ssh_profile.id, keys=keys, now=now,
                        ip_source=ip_source)
    _audit(session, operator, "switch.create", "switch", saved.id,
           {"ip_address": ip_address, "vendor": "huawei", "snmp_profile_id": int(profile.id),
            "ssh_profile_id": int(ssh_profile.id) if ssh_profile else None,
            "name_from": name_from, "name_truncated": truncated, "mac_source": source_value,
            # 固件版本既留在审计里，也落 switches.firmware_version（§7.3）。
            # 后者是 **shutdown 固件实测白名单**的键，见 checks.SHUTDOWN_TESTED_FIRMWARES 与 006_firmware_version.sql
            "firmware": (found or {}).get("firmware"),
            # 序列号同 firmware：既留审计，也落 switches.serial_number（012_switch_serial.sql）
            "serial": (found or {}).get("serial")},
           now, ip_source)
    return {"id": int(saved.id), "name": saved.name, "name_from": name_from,
            "name_truncated": truncated, "ip_address": saved.ip_address,
            "vendor": saved.vendor, "model": saved.model,
            "firmware_version": saved.firmware_version,
            "serial_number": saved.serial_number,
            "mac_source": source_value,
            "mac_source_checked_at": _iso(saved.mac_source_checked_at),
            "probed": found is not None, "probe_reason": probe_reason,
            "snmp_profile_id": int(saved.snmp_profile_id or 0),
            "ssh_profile_id": int(saved.ssh_profile_id or 0)}


def _apply_identity(switch: Switch, found: dict) -> tuple[dict, bool, bool]:
    """把探测到的设备身份回填到一行 switches 上。返回 (结论, name 变了, 型号变了)。

    **名称的回填规则只有一条：当前值不是人填的就改，是人填的就不动。**
    判据是「当前 name 等于 ip_address」——那是登记时探不到 sysName 用的兜底值，
    等于说这一格从来没有人替它做过决定，可以放心交给设备名接管。
    反过来，只要操作者在界面上填过别的字，一律保持原样。

    **不跟着设备改名**：设备侧把 sysName 改掉之后，重探不会把台账里的名字一起改掉。
    台账的名字是运维之间的称呼，「三楼那台」这类叫法必须能活过设备改名。

    型号认不出时保持原值不动。拿 None 去覆盖，会把人工填过的型号抹成空，
    之后再也分不清是「这次没读到」还是「设备真的没有型号」。固件版本同理。
    """
    summary: dict = {"name": None, "name_changed": False, "name_truncated": False,
                     "model": None, "model_changed": False,
                     "firmware_version": None, "firmware_changed": False,
                     "serial_number": None, "serial_changed": False}
    sys_name = (found.get("sys_name") or "").strip()
    if sys_name and (switch.name or "").strip() == (switch.ip_address or "").strip():
        fitted, truncated = _fit_name(sys_name, switch.ip_address)
        switch.name = fitted
        summary["name"] = fitted
        summary["name_changed"] = True
        summary["name_truncated"] = truncated

    model = found.get("model")
    if model and model != (switch.model or "").strip():
        switch.model = model
        summary["model"] = model
        summary["model_changed"] = True

    # 固件版本同样「认不出就不动」。它现在不只是备查：**`shutdown` 固件实测白名单**
    # （`checks.SHUTDOWN_TESTED_FIRMWARES`）拿这一列当键，每次阻断都要直接读这一行，
    # 审计日志是留痕不是查询接口，替代不了。「只留在审计里备查」是 2026-10-14 定案前的
    # 旧理由，已随定案撤销。
    firmware = found.get("firmware")
    if firmware and firmware != (switch.firmware_version or "").strip():
        switch.firmware_version = firmware
        summary["firmware_version"] = firmware
        summary["firmware_changed"] = True

    # 序列号同纪律「读不到就不动」。值的来源与选取判据（ENTITY-MIB chassis 行，
    # 部件行的号不选）见 mac_probe._read_serial 与 collect_columns.parse_entity_serial。
    serial = found.get("serial")
    if serial and serial != (switch.serial_number or "").strip():
        switch.serial_number = serial
        summary["serial_number"] = serial
        summary["serial_changed"] = True
    return summary, summary["name_changed"], summary["model_changed"]


def batch_register_switches(
    session: Session,
    *,
    operator: str,
    ip_range: str,
    vendor: str,
    snmp_profile_id: int,
    ssh_profile_id: int | None = None,
    keys,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    # `probe_fast` 的单台总时限。**2026-10-15 N4 真机实测（`test/2026-10-15-onboard-batch-timing/`），
    # 本注释原先按「默认 8 秒」推的 4.3 分钟已作废**——预算现为 60 秒，且整批从来不是那个数：
    #   不通地址单台中位 43.532 秒、最大 44.413 秒（≤ 本预算）；
    #   128 地址批实测墙钟 916.96 秒（含 48 台可达）~ 1393.88 秒（125 不通），即 15.3~23.2 分钟；
    #   按前端口径 3 个/段串行提交，全 /24 85 段 = 3207 秒（53.5 分钟）。
    # **分段的作用是把「单次请求」压进前端 BATCH_SECONDS=45 秒**（`BATCH_CHUNK`），
    # 不是把整批压进几分钟——单请求挂太久会被浏览器或代理掐断，那时界面上只剩一句
    # 「请求失败」，而服务端其实什么都没说。见 §4.3.6 与 V7 §18 的 N4 实测段（含分段公式的结构性张力）。
    """按 IP 范围批量登记。**登记的前提是凭证真的能进这台设备**，见 V7 §4.3.1。

    前提条件直接取 `probe()` 的结论：snmp / snmp_l2mam / cli 三者取一就是
    「至少有一条路进得去」，unknown 判为不可达并跳过，不进台账。单独 ping 一遍
    判不出这个——ping 通而 SNMP 视图不放行是现场常见配置（§4.3.1 记的那台）。

    **并发只用在网络探测上，落库全部回到调用线程。**
    `probe()` 是纯网络 I/O（PySNMP + Netmiko），把它丢进线程池并发跑；
    SQLAlchemy 的 Session 不是线程安全的，所以写库这一步一次都没有离开当前线程。
    「把整段 IP 按 IP 哈希到固定队列」那套在这里同样不适用，见 AGENTS.md 的 must。

    **一台失败不影响其余。** 每台单独 catch，失败原因按台记进结果里。
    整段 60 台里有一台 community 不对就作废另外 59 台，是不能接受的。

    返回结果**按 IP 顺序**排列，与扫描顺序一致，查问题时能对着网段逐行看。
    """
    if vendor != "huawei":
        raise ApiError(400, "vendor")
    addresses = expand_ip_range(ip_range)

    profile = session.get(CredentialProfile, snmp_profile_id)
    if profile is None or profile.kind != "snmp":
        raise ApiError(400, "snmp_profile_id")
    if not profile.enabled:
        raise ApiError(409, "snmp_profile_id")
    ssh_profile = None
    if ssh_profile_id is not None:
        ssh_profile = session.get(CredentialProfile, ssh_profile_id)
        if ssh_profile is None or ssh_profile.kind != "ssh":
            raise ApiError(400, "ssh_profile_id")
        if not ssh_profile.enabled:
            raise ApiError(409, "ssh_profile_id")

    # 已经登记过的直接挑出来，不浪费一次探测。含已停用的——ip_address 上有唯一约束，
    # 停用的那一行仍然挡着，重新登记必然 409，先说清楚比事后撞 409 省事。
    existing = {
        str(row.ip_address): row
        for row in session.scalars(
            select(Switch).where(Switch.ip_address.in_(addresses))
        )
    }

    if not probe_enabled():
        # 开关关着就不探测。整段按「未探测」登记，不假装跑过——结果里逐台标 probed=false。
        return _batch_result(session, addresses, existing, profile, ssh_profile,
                             keys=keys, operator=operator, now=now, ip_source=ip_source,
                             allow_unreachable=True)

    def probe_one(address: str) -> tuple[str, dict | None, str | None]:
        credentials = _switch_probe_credentials(keys, address, profile, ssh_profile)
        try:
            # **用 probe_fast，不是 probe。** 完整判据对一个不通的地址要等满
            # 25~40 秒（10-13 实测，见 mac_probe._probe_async_fast 的 docstring），
            # 一段 127 个地址的网段里绝大多数是空的，
            # 那样整段要 13~21 分钟，单个 HTTP 请求根本撑不到。
            # **★ 原注释「快路径实测降到 2.5 秒」是错的（2026-10-15 N4 实测更正）**：
            # 现场 /24 实测不通地址中位 **43.532 秒**（带 SSH 档案，n=205）/
            # **23.586 秒**（不挂档案试跑，n=5）。快路径省不下来的两级原因：
            # 四级 SNMP 每级等满 4 秒 ≈ 23.6 秒；带档案时最后落在 SSH 连接上，
            # **完整判据的 40.3 秒同样落在这里**，两条路径在这一档几乎同价
            # （差值分解：快路径 21 秒 vs 完整判据 14.6 秒——快路径把剩余预算当
            # conn_timeout 下传、完整判据固定 15 秒先收掉，由两组实测差值反推、非直接测量）。
            # 「2.5 秒」在仓库里查不到可复现的样本口径，最接近无路由地址秒回 ICMP 那类
            # （V7 §18 已两次把那类样本判为「基准样本选错」）。
            # 快路径现在的真实价值：单台总时限被钉死在 BATCH_PROBE_BUDGET，逐级递减不越界。
            # 证据 test/2026-10-15-onboard-batch-timing/ 与 V7 §18 的 N4 实测段。
            # 代价：走 CLI 的老设备会被判为不可达，见 mac_probe.BATCH_PROBE_BUDGET 的说明。
            return address, probe_fast(credentials), None
        except CollectionNotReady as exc:
            return address, None, str(exc)
        except Exception as exc:  # noqa: BLE001
            # 一台设备把整个线程打死会让整段没有结论。按台吞掉，理由写进结果。
            return address, None, f"{type(exc).__name__}: {exc}"

    # max_workers 见 CHANGELOG 同日条目。4 台的依据：每台的探测会开一次 SNMP 会话，
    # CLI 那一级还会开一次 SSH。并发更高时目标网段的 agent 容易丢包，失败率上升；
    # 并发更低只是白等，探测之间彼此独立，没有共享状态要保护。
    with ThreadPoolExecutor(max_workers=BATCH_PROBE_WORKERS) as pool:
        probed = dict((address, (result, reason))
                      for address, result, reason in pool.map(probe_one, addresses))

    reachable: dict[str, dict] = {}
    unreachable: dict[str, str] = {}
    for address, (result, reason) in probed.items():
        if result is None:
            unreachable[address] = reason or "probe_failed"
            continue
        if result.get("mac_source") in MAC_SOURCES - {MAC_SOURCE_UNKNOWN}:
            reachable[address] = result
        else:
            # 三条路都进不去：sys_name / model 照样带出去，界面上要能看到「这台探到了
            # 但进不去」，和「这台压根没响应」区分得开。
            unreachable[address] = "device_unreachable"

    return _batch_result(session, addresses, existing, profile, ssh_profile,
                         reachable=reachable, unreachable=unreachable,
                         keys=keys, operator=operator, now=now, ip_source=ip_source)


def _batch_result(session: Session, addresses: list[str], existing: dict,
                  profile: CredentialProfile, ssh_profile: CredentialProfile | None,
                  *, keys, operator: str, now: datetime, ip_source: str | None,
                  reachable: dict[str, dict] | None = None,
                  unreachable: dict[str, str] | None = None,
                  allow_unreachable: bool = False) -> dict:
    """把探测结论逐台落库并汇总。可达的一律登记；已有的、不可达的原样报回去。

    `allow_unreachable=True` 是 SNMP_PROBE_ENABLED=0 那条路径：没探测就没有结论，
    此时按一期最早的行为登记（凭据对不对由后续采集或手动重探去暴露），并在结果里
    逐台标 `probed: false`。**不能因为「探不到」就把开关的作用扩大成「不许登记」**，
    那个开关管的是探测，不是登记。
    """
    reachable = reachable or {}
    unreachable = unreachable or {}
    results: list[dict] = []
    registered = 0
    skipped = 0
    failed = 0
    for address in addresses:
        row = existing.get(address)
        if row is not None:
            skipped += 1
            results.append({
                "ip_address": address, "registered": False, "skipped": True,
                "reason": "already_registered", "switch_id": int(row.id), "name": row.name,
                "is_active": bool(row.is_active),
            })
            continue
        found = reachable.get(address)
        if found is None and not allow_unreachable:
            failed += 1
            results.append({
                "ip_address": address, "registered": False, "skipped": False,
                "reason": unreachable.get(address) or "probe_failed",
                "sys_name": None, "model": None, "is_huawei": False,
            })
            continue
        # **用 SAVEPOINT，不用 session.rollback()。**
        # 整段是**一个**事务（路由层最后才 commit 一次），`session.rollback()`
        # 会把本段里已经登记成功的那些行一起回滚掉——那台失败在第 50 位的话，
        # 前面 49 台就白登了，接口还会返回「登记 49 台」。SAVEPOINT 只回滚这一台。
        # 外层再套一层 SAVEPOINT：create_switch 自己那次失败（比如 409）
        # 已经回滚了内层，但**校验类**的 ApiError（400 name、409 档案停用等）
        # 是在 flush 之前抛的，此时本台可能只改动了内存里的对象。
        # 这一层保证「一台失败」在任何路径下都只影响这一台。
        # create_switch 内部自己也会开一层，两层各自独立，层级顺序不要调换。
        savepoint = session.begin_nested()
        try:
            created = create_switch(
                session,
                operator=operator,
                # **不传 name。** 名字由设备自报的 sysName 决定，走的是和单个登记
                # 一样的回填路径。让调用方先填一遍就等于把回填绕过去了。
                name="",
                ip_address=address,
                vendor="huawei",
                model=None,
                snmp_profile_id=int(profile.id),
                ssh_profile_id=int(ssh_profile.id) if ssh_profile else None,
                keys=keys,
                now=now,
                ip_source=ip_source,
                # 探测结论直接用批量阶段探出来的那份，**不要在这一台再探一遍**。
                probed=found,
            )
        except ApiError as exc:
            # 登记这一台失败（例如两段范围里同一个 IP 出现了两次）。
            # 记下来继续走下一台，不让一台的问题带走整段。
            if savepoint.is_active:
                savepoint.rollback()
            failed += 1
            results.append({
                "ip_address": address, "registered": False, "skipped": False,
                "reason": exc.message, "http_status": exc.status,
                "sys_name": (found or {}).get("sys_name"), "model": (found or {}).get("model"),
                "is_huawei": is_huawei((found or {}).get("vendor_oid")),
            })
            continue
        else:
            # 同 create_switch：只在成功时 commit。写进 finally 会在 rollback 之后
            # 再次 commit，把 savepoint 拉回已提交状态，后续操作就在一个已经结束的
            # savepoint 里跑——表现为一连串与病因无关的约束冲突。
            if savepoint.is_active:
                savepoint.commit()
        registered += 1
        results.append({
            "ip_address": address, "registered": True, "skipped": False,
            "switch_id": created["id"], "name": created["name"],
            "name_from": created["name_from"], "name_truncated": created["name_truncated"],
            "model": created["model"], "mac_source": created["mac_source"],
            "sys_name": (found or {}).get("sys_name"),
            "is_huawei": is_huawei((found or {}).get("vendor_oid")),
            "probed": created["probed"], "reason": created["probe_reason"],
        })
    _audit(session, operator, "switch.batch_register", "switch", "-",
           {"total": len(addresses), "registered": registered, "skipped": skipped,
            "failed": failed, "snmp_profile_id": int(profile.id),
            "ssh_profile_id": int(ssh_profile.id) if ssh_profile else None},
           now, ip_source)
    return {
        "total": len(addresses),
        "registered": registered,
        "skipped": skipped,
        "failed": failed,
        "results": results,
    }


def probe_mac_source(
    session: Session,
    *,
    operator: str,
    switch_id: int,
    keys,
    now: datetime,
    ip_source: str | None = None,
    probed: dict | None = None,
) -> dict:
    """重新探测这台设备的 MAC 采集路径，把结论落到 switches 上。见 V7 §4.3.1。

    `probed` 非 None 表示「调用方已经探过了」（批量重探并发阶段的结果），**不要再探一次**。
    与 `create_switch` 的同名参数同一口径：同一台探两遍不只是慢一倍，第二次的结论可能
    与第一次不同，于是「决定要不要登记」用的是第一次的结论、真正落库的是第二次的。
    这个坑在批量登记时踩过（见 `batch_register_switches` 的同名字段）。

    落库而不是每轮判断：采集 worker 是多副本常驻的，内存缓存会让每个副本各探一次，
    进程重启后又回到未探测。存库则所有副本读同一行、跨重启存活、结论可追溯。
    参照 LibreNMS 的 devices.features（§1.6）。

    同一趟 SNMP 还补全 `switches.model`（sysDescr）与 `switches.name`（sysName）——
    **两者都由采集回写，不由人工填**，见 V7 §7.3 与 §4.3.1。回填规则见 _apply_identity：
    名称只在还是 IP 兜底值时才被设备名接管，人工填的一律不动。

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
            "name": switch.name,
            "probed": False,
            "reason": "probe_disabled",
        }

    if probed is not None:
        # 调用方已经并发探过了。这里只负责落库，**不再发起任何设备连接**。
        found = probed
    else:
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
                "name": switch.name,
                "probed": False,
                "reason": str(exc),
            }

    source = found.get("mac_source")
    if source not in MAC_SOURCES:
        raise ApiError(502, "mac_source")

    previous = switch.mac_source or MAC_SOURCE_UNKNOWN
    switch.mac_source = source
    switch.mac_source_checked_at = now if source != MAC_SOURCE_UNKNOWN else None

    identity, name_changed, model_changed = _apply_identity(switch, found)
    # 固件这一列是 2026-10-14 才加的，存量设备普遍为空。**要能说清「这一台原来有没有固件」**，
    # 否则界面上只能显示「探测成功」，看不出这次到底补上了什么。
    # 与 model 同一条纪律：认不出时保持原值不动，所以 firmware_changed 为假可能意味着
    # 「没变」也可能是「没读出来」——firmware 字段是设备这次自报的，null 就是没读出来。
    firmware_changed = bool(identity["firmware_changed"])

    session.flush()
    _audit(
        session, operator, "switch.probe_mac_source", "switch", str(switch.id),
        {
            "mac_source": {"from": previous, "to": source},
            "model": {"to": found.get("model"), "changed": model_changed},
            # 名称只在还是 IP 兜底值时才被接管，见 _apply_identity
            "name": {"to": identity["name"], "changed": name_changed},
            "sys_name": found.get("sys_name"),
            # 固件版本现在也落 switches.firmware_version（§7.3），理由见 _apply_identity。
            # 顺带补上了 §十八 那条遗留缺的「比对基线」，但「版本一变就自动重探」仍未实现。
            "firmware": found.get("firmware"),
            # 序列号同 firmware 一条纪律：读不到不覆盖，落 switches.serial_number（§7.3）。
            "serial": {"to": found.get("serial"),
                       "changed": bool(identity["serial_changed"])},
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
        "name": switch.name,
        "name_changed": name_changed,
        "name_truncated": identity["name_truncated"],
        "sys_name": found.get("sys_name"),
        "firmware": found.get("firmware"),
        "firmware_version": switch.firmware_version,
        "firmware_changed": firmware_changed,
        "serial": found.get("serial"),
        "serial_number": switch.serial_number,
        "serial_changed": bool(identity["serial_changed"]),
        "probed": True,
        "changed": previous != source,
    }


def batch_probe_switches(
    session: Session,
    *,
    operator: str,
    switch_ids: list,
    keys,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    """对台账里已登记的设备批量重新探测，逐台落库。见 V7 §4.3.1。

    与批量登记（`batch_register_switches`）共用三条纪律，不要在实现时简化掉：

    **1. 并发只用在网络探测上，落库全部回到调用线程。** `probe_fast` 是纯网络 I/O
    （PySNMP + Netmiko），可以丢进线程池并发跑；SQLAlchemy 的 Session 不是线程安全的，
    写库这一步一次都不能离开当前线程。

    **2. 一台失败不影响其余。** 每台单独 catch，失败原因按台记进结果。整段 60 台里
    有一台 community 不对就作废另外 59 台，是不能接受的。

    **3. SAVEPOINT，不用 session.rollback()。** 整段是一个事务（路由层最后 commit 一次），
    裸 rollback 会把本段里已经落库的设备一起回滚掉——而接口还会返回「成功 N 台」。

    **顺序按请求给的 id 顺序返回，不按完成顺序**，查问题时能对着选择列表逐行看。
    """
    ids: list[int] = []
    for raw in switch_ids or []:
        # 去重但**保序**。界面上同一台被选两次没有意义，后端也不该因此探两次。
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ApiError(400, "switch_ids") from None
        if value not in ids:
            ids.append(value)

    if not ids:
        raise ApiError(400, "switch_ids")
    if len(ids) > BATCH_REPROBE_LIMIT:
        raise ApiError(400, "switch_ids", {"count": len(ids), "limit": BATCH_REPROBE_LIMIT})

    found_rows = {
        int(row.id): row
        for row in session.scalars(select(Switch).where(Switch.id.in_(ids)))
    }

    # 逐台校验放在**探测之前**：不存在的、已停用的、非华为的都不该占一次网络往返。
    # 原因码与单台接口的 404 同义（"switch"），界面上两种情况的处置是一样的。
    targets: list[Switch] = []
    skipped: dict[int, str] = {}
    for switch_id in ids:
        row = found_rows.get(switch_id)
        if row is None or not row.is_active or row.vendor != "huawei":
            skipped[switch_id] = "switch"
        else:
            targets.append(row)

    # 探测关闭时**照样逐台走 probe_mac_source**：它自己会返回 probed=false +
    # reason=probe_disabled。**不要在这里提前返回**，否则界面拿到的是「批量接口坏了」
    # 而不是「主动探测没开」——这两件事的处置完全不同。
    if probe_enabled() and targets:
        # 凭证在主线程构造：解密要用 session 里读出来的密文，线程里拿不到。
        prepared = [(int(row.id), _probe_credentials(keys, row)) for row in targets]

        def probe_one(item) -> tuple[int, dict | None, str | None]:
            switch_id, credentials = item
            try:
                return switch_id, probe_fast(credentials, budget=BATCH_REPROBE_BUDGET), None
            except CollectionNotReady as exc:
                # 采样夹具没过，不连设备。与「探了没通」是两件事。
                return switch_id, None, str(exc)
            except Exception as exc:  # noqa: BLE001
                # 一台设备把整个线程打死会让整段没有结论。按台吞掉，理由写进结果。
                return switch_id, None, f"{type(exc).__name__}: {exc}"

        with ThreadPoolExecutor(max_workers=BATCH_PROBE_WORKERS) as pool:
            probed = {sid: (result, reason) for sid, result, reason in pool.map(probe_one, prepared)}
    else:
        probed = {}

    results: list[dict] = []
    ok = 0
    failed = 0
    unchanged = 0
    firmware_filled = 0
    serial_filled = 0
    for switch_id in ids:
        row = found_rows.get(switch_id)
        if switch_id in skipped:
            failed += 1
            results.append({
                "switch_id": switch_id, "probed": False, "reason": skipped[switch_id],
            })
            continue
        result, reason = probed.get(switch_id, (None, None))
        # 与批量登记同一套 savepoint 嵌套：外层保证「一台失败」在任何路径下都只影响这一台，
        # 内层由 probe_mac_source 自己开。
        savepoint = session.begin_nested()
        try:
            # 探到了就把结论交给 probe_mac_source 落库，**不在这一层再探一遍**
            # （probed= 参数）。探不通（result is None）时同样传 None，
            # 让它走「未探测」的早退分支，而不是在这里自己造一份结论。
            data = probe_mac_source(
                session,
                operator=operator,
                switch_id=switch_id,
                keys=keys,
                now=now,
                ip_source=ip_source,
                probed=result,
            )
        except ApiError as exc:
            if savepoint.is_active:
                savepoint.rollback()
            failed += 1
            results.append({
                "switch_id": switch_id, "probed": False,
                "reason": exc.message, "http_status": exc.status,
            })
            continue
        except Exception as exc:  # noqa: BLE001
            if savepoint.is_active:
                savepoint.rollback()
            failed += 1
            results.append({
                "switch_id": switch_id, "probed": False,
                "reason": f"{type(exc).__name__}: {exc}",
            })
            continue
        else:
            if savepoint.is_active:
                savepoint.commit()

        if data.get("probed"):
            ok += 1
            if not data.get("changed"):
                unchanged += 1
            # 固件从空变成有值单独计一个数：这一列是 10-14 才加的，存量设备普遍为空，
            # 界面上的「本次补上 N 台固件」比「探测成功 N 台」有用得多。
            if data.get("firmware_changed"):
                firmware_filled += 1
            # 序列号从空变成有值同样单独计数：10-22 才加的列，存量设备普遍为空，
            # 「本次补上 N 台序列号」对资产核对比「探测成功 N 台」有用。
            if data.get("serial_changed"):
                serial_filled += 1
            results.append({
                "switch_id": switch_id, "probed": True, "reason": None,
                "name": data.get("name"),
                "ip_address": (row.ip_address if row is not None else None),
                "mac_source": data.get("mac_source"),
                "mac_source_checked_at": data.get("mac_source_checked_at"),
                "changed": bool(data.get("changed")),
                "model": data.get("model"), "model_changed": bool(data.get("model_changed")),
                "firmware": data.get("firmware"),
                "firmware_version": data.get("firmware_version"),
                "firmware_changed": bool(data.get("firmware_changed")),
                "serial": data.get("serial"),
                "serial_number": data.get("serial_number"),
                "serial_changed": bool(data.get("serial_changed")),
                "name_changed": bool(data.get("name_changed")),
            })
        else:
            # probe_disabled / §15.1 未通过都走这里。**不算 failed**：
            # 「没探测」不是「探测失败」，把它算进失败数会让人以为设备出了问题。
            results.append({
                "switch_id": switch_id, "probed": False,
                "reason": reason or data.get("reason") or "probe_failed",
                "name": data.get("name"),
                "ip_address": (row.ip_address if row is not None else None),
            })

    _audit(session, operator, "switch.batch_probe", "switch", "-",
           {"total": len(ids), "probed": ok, "unchanged": unchanged, "failed": failed,
            "firmware_filled": firmware_filled,
            "serial_filled": serial_filled,
            "switch_ids": ids},
           now, ip_source)
    return {
        "total": len(ids),
        "probed": ok,
        "unchanged": unchanged,
        "failed": failed,
        "firmware_filled": firmware_filled,
        "serial_filled": serial_filled,
        "results": results,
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
    """登记端口角色。**只改 `role`，不改 `port_name`**（2026-10-21 起，V7 §5.6 第 2 条「端口名自检」）。

    名字的真相是 SNMP `ifName`，由采集轮询回写；这个 ifIndex 还没采到时才用登记值建行，
    下一轮采集即被 `ifName` 覆盖。响应里的 `port_name` 是**库里的值**，`port_name_changed`
    告知调用方名字有没有被写入。
    """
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
        # 这个 ifIndex 还没被采到，行必须有个名字（`port_name` 非空），先用登记值建行。
        # **下一轮采集就会用 `ifName` 覆盖它**（`collect_worker._update_ports`）——
        # 登记值只活到那一轮，不能拿它当这台设备认得的接口视图名。
        port = SwitchPort(switch_id=switch_id, port_ifindex=port_ifindex, port_name=port_name, role=role)
        session.add(port)
        session.flush()
        name_changed = True
    else:
        port.role = role
        # **名字不由人工改（2026-10-21，单一真相）**：`switch_ports.port_name` 的真相来源是
        # SNMP `ifName`，由采集轮询回写（与「端口下发的变更不回写 `switch_ports`，一律由
        # 采集回写」同一条原则）。人工填的名字覆盖它，正是 2815 那次
        # `interface GE0/0/18` 报 `Error: Wrong parameter` 的成因——名字一旦与设备认的写法
        # 不符，**快照、下发、解除整条链在那台上一条命令都发不出去**。
        name_changed = False
    _audit(
        session,
        operator,
        "port.role",
        "switch_port",
        f"{switch_id}:{port_ifindex}",
        {"role": role, "port_ifindex": port_ifindex, "port_name_changed": name_changed},
        now,
        ip_source,
    )
    # 返回**库里的名字**，不是传进来的那个：调用方看到的必须是将被下发用的值。
    return {"switch_id": switch_id, "port_ifindex": port_ifindex,
            "port_name": port.port_name, "role": role,
            "port_name_changed": name_changed}


_ORIENT_ROLES = frozenset({"unknown", "uplink", "downlink"})


def mark_clear_link_roles(
    session: Session,
    *,
    operator: str,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    """从已标记的顶层交换机沿 LLDP 标上联和下联。没有顶层就拒绝，不猜。"""
    roots = {
        int(row)
        for row in session.scalars(
            select(Switch.id).where(
                Switch.is_active == True,  # noqa: E712
                Switch.vendor == "huawei",
                Switch.is_top == True,  # noqa: E712
            )
        )
    }
    if not roots:
        raise ApiError(409, "no_top")
    neighbors = session.scalars(
        select(LldpNeighbor).where(
            LldpNeighbor.matched_switch_id != None,  # noqa: E711
            LldpNeighbor.local_port_ifindex != None,  # noqa: E711
        )
    ).all()
    ports = {
        (row.switch_id, row.port_ifindex): row
        for row in session.scalars(select(SwitchPort)).all()
    }
    grouped: dict[tuple[int, int], set[int]] = {}
    for neighbor in neighbors:
        port = ports.get((neighbor.switch_id, neighbor.local_port_ifindex))
        if port is None or port.link_type not in ("trunk", "hybrid"):
            continue
        if is_management_port(port.port_name):
            continue
        grouped.setdefault(
            (neighbor.switch_id, int(neighbor.local_port_ifindex)), set(),
        ).add(int(neighbor.matched_switch_id))
    observations = [
        (switch_id, ifindex, next(iter(peer_ids)))
        for (switch_id, ifindex), peer_ids in grouped.items()
        if len(peer_ids) == 1
    ]
    known = {(switch_id, ifindex) for switch_id, ifindex, _peer in observations}
    ports_by_switch: dict[int, list[tuple[int, str]]] = {}
    for (switch_id, ifindex), port in ports.items():
        if port.link_type not in ("trunk", "hybrid") or is_management_port(port.port_name):
            continue
        ports_by_switch.setdefault(switch_id, []).append((ifindex, port.port_name))
    reverse_links = []
    for neighbor in neighbors:
        if neighbor.matched_switch_id is None or not neighbor.remote_port_id:
            continue
        reverse_links.append((
            int(neighbor.switch_id),
            int(neighbor.matched_switch_id),
            neighbor.remote_port_id,
        ))
    pending: dict[tuple[int, int], set[int]] = {}
    for switch_id, ifindex, peer_id in reverse_observations(reverse_links, ports_by_switch):
        if (switch_id, ifindex) in known:
            continue
        pending.setdefault((switch_id, ifindex), set()).add(peer_id)
    for (switch_id, ifindex), peer_ids in pending.items():
        if len(peer_ids) != 1:
            continue
        observations.append((switch_id, ifindex, next(iter(peer_ids))))
    oriented = orient_from_roots(observations, roots)
    uplink = downlink = unchanged = kept = 0
    for (switch_id, ifindex), role in oriented.items():
        port = ports[(switch_id, ifindex)]
        if port.role not in _ORIENT_ROLES:
            kept += 1
            continue
        if port.role == role:
            unchanged += 1
            continue
        port.role = role
        _audit(
            session, operator, "port.role", "switch_port", f"{switch_id}:{ifindex}",
            {"role": role, "port_ifindex": ifindex, "source": "lldp"},
            now, ip_source,
        )
        if role == "uplink":
            uplink += 1
        else:
            downlink += 1
    return {
        "uplink": uplink,
        "downlink": downlink,
        "unchanged": unchanged,
        "ambiguous": len(observations) - len(oriented),
        "kept_role": kept,
    }


def _target_switch_ids(switch_id, switch_ids) -> list[int] | None:
    """把「点名的交换机」收敛成一个去重后的 id 列表；没点名时返回 `None`。

    `switch_ids` 只接受列表。传字符串会被逐字符迭代，最后得到一堆单字符 id、
    查不到任何交换机却**不报错**——静默把「限定一台」变成「一台都没有」。
    """
    if switch_ids is not None and not isinstance(switch_ids, (list, tuple)):
        raise ApiError(400, "switches")
    raw: list = []
    if switch_id is not None:
        raw.append(switch_id)
    if switch_ids:
        raw.extend(switch_ids)
    if not raw:
        return None
    if len(raw) > 200:
        raise ApiError(400, "switches")
    out: list[int] = []
    for item in raw:
        try:
            value = int(item)
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "switch") from exc
        if value not in out:
            out.append(value)
    return out


def mark_access_ports_user(
    session: Session,
    *,
    operator: str,
    now: datetime,
    ip_source: str | None = None,
    switch_id: int | None = None,
    switch_ids: list | None = None,
) -> dict:
    """在册华为的物理口：access 或没写 link type 的标成 user。管理口与整台豁免的不动。

    `switch_id` / `switch_ids` 给了就**只动点名的交换机**——逐台开启准入要用它
    （V7 §5.2.1 第 1 条的「角色要人工确认过的」），不传则保持原来的全网行为。
    点名的交换机必须存在、`is_active` 且 `vendor='huawei'`，否则**整单拒绝**：
    静默跳过会让操作者以为「这台已经标过了」。
    """
    wanted = _target_switch_ids(switch_id, switch_ids)
    if wanted is not None:
        for value in wanted:
            switch = session.get(Switch, value)
            if switch is None or not switch.is_active or switch.vendor != "huawei":
                raise ApiError(404, "switch")
    stmt = (
        select(SwitchPort, Switch)
        .join(Switch, Switch.id == SwitchPort.switch_id)
        .where(Switch.is_active == True, Switch.vendor == "huawei")  # noqa: E712
    )
    if wanted is not None:
        stmt = stmt.where(Switch.id.in_(wanted))
    rows = session.execute(stmt).all()
    updated = skipped_management = skipped_exempt = 0
    for port, switch in rows:
        if getattr(switch, "admission_exempt", False):
            if is_access_user_port(port.port_name, port.link_type):
                skipped_exempt += 1
            continue
        if is_management_port(port.port_name) and port.link_type in (None, "access"):
            skipped_management += 1
        if not is_access_user_port(port.port_name, port.link_type):
            continue
        if port.role == "user":
            continue
        port.role = "user"
        updated += 1
    _audit(
        session, operator, "port.role", "switch_port",
        "access-user" if wanted is None else f"access-user:{','.join(str(x) for x in wanted)}",
        {
            "role": "user",
            "updated": updated,
            "source": "access-or-unspecified",
            "switch_ids": wanted if wanted is not None else "all",
        },
        now, ip_source,
    )
    return {
        "updated": updated,
        "skipped_management": skipped_management,
        "skipped_admission_exempt": skipped_exempt,
        "switch_ids": wanted,
    }


def set_port_roles(
    session: Session,
    *,
    operator: str,
    switch_id: int,
    items: list[dict],
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    """按 ifIndex 改角色。不改端口名，也不新建端口。"""
    if not items or len(items) > 128:
        raise ApiError(400, "ports")
    switch = session.get(Switch, switch_id)
    if switch is None or not switch.is_active or switch.vendor != "huawei":
        raise ApiError(404, "switch")
    updated = []
    for item in items:
        role = item.get("role") or ""
        if role not in PORT_ROLES:
            raise ApiError(400, "role")
        try:
            ifindex = int(item.get("port_ifindex"))
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "port") from exc
        port = session.scalars(
            select(SwitchPort).where(
                SwitchPort.switch_id == switch_id,
                SwitchPort.port_ifindex == ifindex,
            )
        ).one_or_none()
        if port is None:
            raise ApiError(404, "port")
        if port.role == role:
            continue
        port.role = role
        _audit(
            session, operator, "port.role", "switch_port", f"{switch_id}:{ifindex}",
            {"role": role, "port_ifindex": ifindex}, now, ip_source,
        )
        updated.append({"port_ifindex": ifindex, "role": role})
    return {"switch_id": switch_id, "updated": len(updated), "ports": updated}


def apply_link_fields(session: Session, switch_id: int, text: str) -> dict:
    """用一份完整配置改已有端口的链路列。对不上的端口保持原样。"""
    from netpulse.running_config import config_problem
    problem = config_problem(text)
    if problem:
        raise ConfigReadError(problem)
    blocks = interface_blocks(text)
    ports = session.scalars(
        select(SwitchPort).where(SwitchPort.switch_id == switch_id)
    ).all()
    updated = 0
    unmatched = []
    counts = {"trunk": 0, "access": 0, "hybrid": 0, "unspecified": 0}
    for port in ports:
        body = block_for(port.port_name, blocks)
        if body is None:
            unmatched.append(port.port_name)
            continue
        parsed = parse_port_config(body)
        port.link_type = parsed.link_type
        port.access_vlan = parsed.access_vlan
        port.native_vlan = parsed.native_vlan
        port.allowed_vlans = parsed.allowed_vlans
        key = parsed.link_type or "unspecified"
        counts[key] = counts.get(key, 0) + 1
        updated += 1
    return {
        "ports_updated": updated,
        "ports_unmatched": len(unmatched),
        "link_counts": counts,
    }


def store_config_backup(session: Session, switch_id: int, text: str, now: datetime) -> dict:
    """checksum 与上一份相同就不再插一行。Oxidized 也是配置变了才留新版本。"""
    digest = checksum_of(text)
    latest = session.scalars(
        select(ConfigBackup)
        .where(ConfigBackup.switch_id == switch_id)
        .order_by(ConfigBackup.id.desc())
    ).first()
    if latest is not None and latest.checksum == digest:
        return {
            "stored": False,
            "id": int(latest.id),
            "checksum": digest,
            "size_bytes": latest.size_bytes,
        }
    row = ConfigBackup(
        switch_id=switch_id,
        content=text,
        size_bytes=len(text.encode("utf-8")),
        checksum=digest,
        created_at=now,
    )
    session.add(row)
    session.flush()
    return {
        "stored": True,
        "id": int(row.id),
        "checksum": digest,
        "size_bytes": row.size_bytes,
    }


def backup_switch_config(
    session: Session,
    *,
    operator: str,
    switch_id: int,
    keys,
    now: datetime,
    ip_source: str | None = None,
    conn_timeout: int | None = None,
) -> dict:
    """读一台的当前配置，存备份，并修正该台已有端口的链路字段。不改 role。"""
    switch = session.get(Switch, switch_id)
    if switch is None or not switch.is_active or switch.vendor != "huawei":
        raise ApiError(404, "switch")
    credentials = _probe_credentials(keys, switch)
    try:
        text = fetch_running_config(credentials, switch.name, conn_timeout=conn_timeout)
    except ConfigReadError as exc:
        raise ApiError(409, exc.reason, exc.data) from exc
    saved = store_config_backup(session, switch_id, text, now)
    applied = apply_link_fields(session, switch_id, text)
    # **核实时刻**（§30.11）：只要上面成功从设备读到了配置，就证明这份文本
    # 与设备此刻一致——`stored` 为假只是「内容没变、不新增版本行」，不代表
    # 没核对过。所以这里无条件刷新，绝不能只在新增版本行时才写。
    # 能力自检页用它判配置证据时效；读失败会抛异常、整台事务回滚，这一列不动。
    switch.last_backup_time = now
    _audit(
        session, operator, "config.backup", "switch", switch_id,
        {
            "checksum": saved["checksum"],
            "stored": saved["stored"],
            "ports_updated": applied["ports_updated"],
            "ports_unmatched": applied["ports_unmatched"],
        },
        now, ip_source,
    )
    return {
        "switch_id": switch_id,
        "name": switch.name,
        "stored": saved["stored"],
        "backup_id": saved["id"],
        "checksum": saved["checksum"],
        "size_bytes": saved["size_bytes"],
        **applied,
    }


CONFIG_BACKUP_SORT_COLUMNS = {
    "id": ConfigBackup.id,
    "created_at": ConfigBackup.created_at,
    "size_bytes": ConfigBackup.size_bytes,
    "switch_id": ConfigBackup.switch_id,
}


def list_config_backups(session: Session, switch_id: int | None = None, limit: int = 50,
                        offset: int = 0, sort: str | None = None,
                        order: str | None = None, with_total: bool = False):
    """配置备份分页（2026-11-23）。默认 `id` 倒序（新的在前），`limit` 夹到 1..500。

    `with_total=True` 时返回 `(items, total)`；缺省仍返回列表，老调用方不受影响。
    以前这里默认 `limit=50` 且界面不传参，超 50 份会**静默截断**——比 devices/events
    那两处还隐蔽（那两处至少有警示条）。
    """
    base = select(ConfigBackup)
    if switch_id is not None:
        base = base.where(ConfigBackup.switch_id == switch_id)
    try:
        take = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        take = 50
    try:
        skip = max(0, int(offset))
    except (TypeError, ValueError):
        skip = 0
    # 排序字段走白名单；非法值给 400，不悄悄回落（同审计页口径）。
    sort_key = (sort or "").strip()
    column = CONFIG_BACKUP_SORT_COLUMNS.get(sort_key)
    if sort_key and column is None:
        raise ApiError(400, "sort")
    if column is not None:
        descending = str(order or "").strip().lower() == "descending"
        order_by = (column.desc() if descending else column.asc(),
                    ConfigBackup.id.desc())
    else:
        order_by = (ConfigBackup.id.desc(),)
    rows = session.scalars(base.order_by(*order_by).offset(skip).limit(take)).all()
    items = [_backup_public(row) for row in rows]
    if with_total:
        total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
        return items, int(total)
    return items


def get_config_backup(session: Session, backup_id: int) -> dict:
    row = session.get(ConfigBackup, backup_id)
    if row is None:
        raise ApiError(404, "backup")
    data = _backup_public(row)
    data["content"] = row.content
    return data


def latest_config_block_names(session: Session, switch_ids) -> dict[int, frozenset[str]]:
    """每台**最新一份**配置备份里的接口块名集合，键 `switch_id`。

    判定层用它校验「下发用的端口名进不进得了这台设备的接口视图」（V7 §5.1 端口名自检）。
    **判定层不碰库，所以数据只能由有 session 的这一层算好传进去。**

    **没有备份、或解析不出接口块的台，不进返回值** —— 调用方按「缺项就不校验」处理。
    宁可少拦一层（名字真错时执行器会响亮失败，回显解析记 `result=failed`），
    也不拿一份过期的备份去误拒一个本该阻断的端口：**漏拦截比多一次失败更糟**。

    判据是**块名**而不是「全名」：2815（V200R021）只认全名、407（V600R023）只认短名，
    两台方向相反，设备只认 `display current-configuration` 里那行 `interface X` 的写法。
    """
    wanted = {int(sid) for sid in switch_ids}
    if not wanted:
        return {}
    out: dict[int, frozenset[str]] = {}
    rows = session.scalars(
        select(ConfigBackup)
        .where(ConfigBackup.switch_id.in_(wanted))
        .order_by(ConfigBackup.id.desc())
    ).all()
    for row in rows:
        if row.switch_id in out:
            continue                       # id desc，第一条就是这台最新的
        text = row.content or ""
        names = frozenset(name for name, _ in interface_blocks(text))
        if names:
            out[int(row.switch_id)] = names
    return out


def _backup_public(row: ConfigBackup) -> dict:
    created = db.iso(row.created_at)
    return {
        "id": int(row.id),
        "switch_id": int(row.switch_id),
        "size_bytes": row.size_bytes,
        "checksum": row.checksum,
        "created_at": created,
    }


def set_topology_tops(
    session: Session,
    *,
    operator: str,
    switch_ids: list,
    is_top: bool,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    """标记或取消顶层交换机。允许多台。不从 LLDP 推断。"""
    if not switch_ids or len(switch_ids) > 200:
        raise ApiError(400, "switches")
    flag = bool(is_top)
    updated = []
    for raw in switch_ids:
        try:
            switch_id = int(raw)
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "switch") from exc
        switch = session.get(Switch, switch_id)
        if switch is None or not switch.is_active or switch.vendor != "huawei":
            raise ApiError(404, "switch")
        if bool(switch.is_top) == flag:
            continue
        switch.is_top = flag
        _audit(
            session, operator, "switch.top", "switch", switch_id,
            {"is_top": flag}, now, ip_source,
        )
        updated.append(switch_id)
    return {"is_top": flag, "updated": updated}


def set_admission_exempt(
    session: Session,
    *,
    operator: str,
    switch_ids: list,
    admission_exempt: bool,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    """标记或取消整台不做准入。不从名称推断。采集和 LLDP 仍包括这些交换机。"""
    if not switch_ids or len(switch_ids) > 200:
        raise ApiError(400, "switches")
    flag = bool(admission_exempt)
    updated = []
    for raw in switch_ids:
        try:
            switch_id = int(raw)
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "switch") from exc
        switch = session.get(Switch, switch_id)
        if switch is None or not switch.is_active or switch.vendor != "huawei":
            raise ApiError(404, "switch")
        if bool(switch.admission_exempt) == flag:
            continue
        switch.admission_exempt = flag
        _audit(
            session, operator, "switch.admission_exempt", "switch", switch_id,
            {"admission_exempt": flag}, now, ip_source,
        )
        updated.append(switch_id)
    return {"admission_exempt": flag, "updated": updated}


def set_collect_pause(session: Session, *, operator: str, switch_id: int, paused,
                      note: str | None, now: datetime,
                      ip_source: str | None = None) -> dict:
    """人工停采 / 恢复采集（V7 §10.1、§26.4）。**这是唯一的跨轮开关。**

    **不自动停**：不按连续失败次数停、不按「长期不在线」停、不按时间窗停。
    自动停采在设备恢复后会让它永久采不到，而那种沉默比误报更难发现
    （2026-10-29 用户拍板）。也**不走 `deactivate`**——那会写
    `switches_deleted_log`、置 `is_active=0`，且没有恢复入口，语义是「已退役」。

    停采后的效果：不进轮次分母、不投递任务、`miss_rounds` 不增不减；
    看板显示「人工停采（自 <时间>）」且**不显示可用性百分比**（分母是 0）。
    """
    switch = session.get(Switch, switch_id)
    if switch is None or not switch.is_active:
        raise ApiError(404, "switch")
    if not isinstance(paused, bool):
        raise ApiError(400, "paused")
    switch.collect_paused = paused
    # 时间戳每次都写：停采时它是「自何时起」，恢复时它是「何时恢复的」。
    switch.collect_paused_at = now
    # 备注只在停采时有意义；恢复时清掉，免得界面上留一句「换设备」配着在采的设备。
    switch.collect_paused_note = ((note or "").strip()[:255] or None) if paused else None
    _audit(session, operator, "switch.collect_pause", "switch", switch.id,
           {"paused": paused, "note": switch.collect_paused_note or ""}, now, ip_source)
    return {
        "id": int(switch.id),
        "collect_paused": bool(switch.collect_paused),
        "collect_paused_at": _iso(now),
        "collect_paused_note": switch.collect_paused_note,
    }


def probe_switch_status(session: Session, *, operator: str, switch_id: int, keys,
                        now: datetime, ip_source: str | None = None,
                        icmp=None, gate_fn=None, lock=None,
                        lock_wait_sec: float = 10.0) -> dict:
    """单台手动刷新状态（V7 §26.2 表格第二行）。**只做门控，只更新 `switch_status`。**

    四条约束，每条都对应一种做错的姿势：

    - **不写历史桶、不结算 MAC、不推进 `miss_rounds`**（`record_sample(probe=True)`）：
      手动探测不是一轮采集，把它算进可用性分母会污染 24h/7d 的曲线。
    - **等 per-host 锁，不抢占正在跑的那一轮**：拿不到锁就等（最多
      `lock_wait_sec` 秒），等不到给 409——`dry_run` 时代就有「手动动作不打断
      周期动作」这条纪律。
    - **写审计 `switch.status_probe`**：它是人工动作。
    - ICMP 通道与采集轮**同一个**（`icmp_probe.channel` 的进程内单例），
      不另做一套自检。
    """
    import time as _time

    from netpulse import icmp_probe, status_probe, status_store
    from netpulse.host_lock import MemoryHostLock, lock_mode, redis_client

    switch = session.get(Switch, switch_id)
    if switch is None or not switch.is_active or switch.vendor != "huawei":
        raise ApiError(404, "switch")
    gap = status_probe.snmp_credential_gap(switch)
    if gap is not None:
        result = status_store.record_sample(
            session, switch_id, status_probe.unconfigured(f"snmp_credential_gap: {gap}"),
            now=now, period_sec=1, probe=True)
        _audit(session, operator, "switch.status_probe", "switch", switch.id,
               {"state": "unconfigured", "reason": gap}, now, ip_source)
        return result
    credentials = _probe_credentials(keys, switch)

    # **等锁，不抢占**。周期轮正在采这台时，探测在门外等；等不到就 409。
    if lock is None:
        # 与采集轮同一把锁（§2.4）。Redis 不可用时**读侧可降级**到进程内锁——
        # 探测是只读动作，和采集的读侧同一档。
        kind = lock_mode()
        if kind == "memory":
            lock = MemoryHostLock()
        else:
            from netpulse.host_lock import RedisHostLock

            try:
                redis = redis_client()
                # **`redis_client()` 是惰性的**（它自己的 docstring：连不上不抛），
                # 所以「Redis 不可用就降级」这条判据必须靠一次 ping 才成立。
                # 不 ping 时 `redis` 永远非 None，单副本开发机（没起 Redis）上
                # 每一次「刷新这台」都是 `StoreDown` → 503，而界面只说「nonce store」。
                if redis is not None:
                    redis.ping()
            except Exception:                      # noqa: BLE001
                redis = None
            lock = MemoryHostLock() if redis is None else RedisHostLock(
                redis, ttl_sec=60)
    deadline = _time.monotonic() + max(0.0, lock_wait_sec)
    while not lock.try_acquire(switch.id):
        if _time.monotonic() >= deadline:
            raise ApiError(409, "per_host_lock_busy")
        _time.sleep(0.3)
    try:
        if icmp is None:
            sample_ips = [row[0] for row in session.execute(
                select(Switch.ip_address).where(
                    Switch.vendor == "huawei",
                    Switch.is_active == True,  # noqa: E712
                    Switch.last_collect_time.is_not(None),
                ).order_by(Switch.last_collect_time.desc()).limit(3))]
            icmp = icmp_probe.channel(sample_ips)
        gate_result = (gate_fn or status_probe.gate)(credentials, icmp=icmp)
        # 负载两列（V7 §26.6，P4）：**开关关着时一个包都不发**，`load=None` 表示
        # 「这次没读负载」，`record_sample` 就不动库里已有的那两列。
        # 读了但整趟抛错要如实写成「未采到」——门控结果已经拿到了，
        # 不能因为负载读失败把这次手动刷新整个报成失败。
        load = None
        if status_probe.load_poll_enabled() and gate_result.passed:
            try:
                load = status_probe.read_load(credentials)
            except Exception as exc:                # noqa: BLE001
                load = {"enabled": True, "cpu": None, "mem": None, "entity": None,
                        "reason": f"load_error:{type(exc).__name__}"}
        result = status_store.record_sample(
            session, switch_id, gate_result, now=now, period_sec=1,
            probe=True, load=load)
        _audit(session, operator, "switch.status_probe", "switch", switch.id,
               {"state": gate_result.state, "snmp_ok": gate_result.snmp_ok,
                "icmp_ok": gate_result.icmp_ok, "sends": False,
                "load": None if load is None else
                {"cpu": load.get("cpu"), "mem": load.get("mem"),
                 "reason": load.get("reason")}}, now, ip_source)
        return result
    finally:
        lock.release(switch.id)


def deactivate_switch(session: Session, *, operator: str, switch_id: int, reason: str, now: datetime, ip_source: str | None = None) -> dict:
    switch = session.get(Switch, switch_id)
    if switch is None or not switch.is_active:
        raise ApiError(404, "switch")
    switch.is_active = False
    session.add(SwitchDeleted(switch_id=switch.id, switch_name=switch.name, operator=operator, reason=reason, deleted_at=now))
    _audit(session, operator, "switch.deactivate", "switch", switch.id, {"reason": reason}, now, ip_source)
    return {"id": int(switch.id), "is_active": False}


def _whitelist_payload(row: Whitelist) -> dict:
    created = db.iso(row.created_at)
    return {
        "code": 0,
        "message": "ok",
        "data": {
            "id": int(row.id),
            "mac_address": row.mac_address,
            "device_name": row.device_name,
            "hostname": row.hostname,
            "device_type": row.device_type,
            "device_model": row.device_model,
            "location": row.location,
            "department": row.department,
            "owner": row.owner,
            "asset_code": row.asset_code,
            "remark": row.remark,
            "authorized_vlan": row.authorized_vlan,
            "vlan_source": row.vlan_source,
            "vlan_initialized_at": db.iso(row.vlan_initialized_at),
            "vlan_observed_at": db.iso(row.vlan_observed_at),
            "status": row.status,
            "effective": row.status == "active",
            "created_at": created,
        },
    }


API_TOKEN_DAYS = 30
API_TOKEN_MAX_DAYS = 365


def create_api_client(session: Session, *, operator: str, body: dict, now: datetime,
                      ip_source: str | None = None) -> dict:
    """登记一个外部调用方。见 V7 §8.1 / §8.2。

    `client_name` 唯一：幂等的归属是 `client_id`，两个系统共用一个名字会让
    「这是谁写的」永远分不清（§8.2 第 2 条）。重名返回 `409`。
    """
    name = (body.get("client_name") or "").strip()
    if not name or len(name) > 64:
        raise ApiError(400, "client_name")
    row = ApiClient(client_name=name, created_at=now)
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ApiError(409, "client_name") from exc
    _audit(session, operator, "api_client.create", "api_client", row.id,
           {"client_name": name}, now, ip_source)
    return {"id": row.id, "client_name": name, "created_at": db.iso(row.created_at)}


def issue_api_token(session: Session, client_id: int, *, operator: str, body: dict,
                    now: datetime, keys, ip_source: str | None = None) -> dict:
    """签发一个外部 Token。**明文只在这里出现一次。**

    - `token` 入库只存 SHA-256；`hmac_secret` 用 `credential_profiles` 同一套
      Fernet 密钥加密（`APP_MASTER_KEY`），列表接口永不回显。
    - **空 scope 直接 `400`**：发一个什么都干不了的 Token，只会被当成「权限没生效」
      来排查，比不发更糟。清单外的值同样 `400`，不静默丢弃。
    - 过期时间默认 `API_TOKEN_DAYS`（30 天），范围 1–365 天。**不设为永不过期**——
      外部系统没有人会回来续期，永不过期等于把泄露变成永久。
    """
    from netpulse.auth import parse_scopes, token_hash

    client = session.get(ApiClient, client_id)
    if client is None:
        raise ApiError(404, "client")
    scopes = parse_scopes(body.get("scopes"))
    if not scopes:
        raise ApiError(400, "scopes")
    try:
        days = int(body.get("expires_days", API_TOKEN_DAYS))
    except (TypeError, ValueError) as exc:
        raise ApiError(400, "expires_days") from exc
    if days < 1 or days > API_TOKEN_MAX_DAYS:
        raise ApiError(400, "expires_days")
    raw = "npt_" + secrets.token_urlsafe(32)
    secret = secrets.token_hex(32)
    expires_at = now + timedelta(days=days)
    row = ApiToken(
        token_hash=token_hash(raw),
        client_id=client_id,
        scopes=",".join(scopes),
        hmac_secret_encrypted=encrypt(keys, secret),
        expires_at=expires_at,
        is_active=True,
        created_at=now,
    )
    session.add(row)
    session.flush()
    # 审计里**只记作用域与到期**，不记 token / secret。审计表不是密钥仓库。
    _audit(session, operator, "api_token.issue", "api_token", row.id,
           {"client_id": client_id, "scopes": scopes,
            "expires_at": db.iso(expires_at)}, now, ip_source)
    return {
        "id": row.id,
        "client_id": client_id,
        "client_name": client.client_name,
        "token": raw,
        "hmac_secret": secret,
        "scopes": scopes,
        "expires_at": db.iso(expires_at),
        "notice": "token 与 hmac_secret 只在本次响应里出现，请立刻保存",
    }


def list_api_clients(session: Session) -> list[dict]:
    """调用方列表。**永不返回 token 或 secret**，只给数量。"""
    clients = session.scalars(select(ApiClient).order_by(ApiClient.id)).all()
    if not clients:
        return []
    counts = dict(session.execute(
        select(ApiToken.client_id, func.count()).group_by(ApiToken.client_id)
    ).all())
    return [
        {
            "id": row.id,
            "client_name": row.client_name,
            "created_at": db.iso(row.created_at),
            "token_count": int(counts.get(row.id, 0) or 0),
        }
        for row in clients
    ]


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
    # `approval_ticket_id` 是外部入口的必填幂等键，不能按系统字段拒绝；
    # `status` / `source` 由本入口固定为 active / api，历史行为是忽略，保持不变。
    blocked = [
        key for key in (
            "vlan_source", "vlan_initialized_at", "vlan_observed_at",
            "ip_address", "ip_source", "ip_observed_at",
            "last_switch_ip", "last_switch_port",
        )
        if key in body
    ]
    if blocked:
        raise ApiError(400, blocked[0])
    authorized_vlan = _authorized_vlan(body["authorized_vlan"]) if "authorized_vlan" in body else None
    bind_type = body.get("bind_type") or "global"
    if bind_type != "global" or body.get("bindings"):
        raise ApiError(400, "bindings")
    fingerprint = request_fingerprint(
        "POST", path, mac,
        extra=f"authorized_vlan={authorized_vlan}" if "authorized_vlan" in body else None,
    )
    replay, status, done = _claim(session, client_id, ticket, fingerprint, now)
    if done:
        return replay, status
    row = Whitelist(
        mac_address=mac,
        device_name=body.get("device_name"),
        device_type=body.get("device_type"),
        department=body.get("department"),
        owner=body.get("owner"),
        authorized_vlan=authorized_vlan,
        vlan_source="manual" if authorized_vlan is not None else None,
        vlan_initialized_at=now if authorized_vlan is not None else None,
        vlan_observed_at=None,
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
    _audit(session, client_name, "whitelist.create", "whitelist", saved.id,
           {"mac_address": mac, "authorized_vlan": authorized_vlan,
            "vlan_source": saved.vlan_source}, now, ip_source)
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
    """`w_init` 是 15 秒占位。`capacity` 是已测批次，不足 3 批不出建议副本数。

    两条都不写 `COLLECT_REPLICAS`。确认仍要人勾选。
    """
    return {
        "w_init": w_init(n, period_sec),
        "t_onboard_sec": 15,
        "writes_collect_replicas": False,
        "capacity": capacity_advice(),
    }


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
    """当前 `W` + **它是不是回落值**。

    以前这里直接 `store.get()`，没配时回 `null`，而采集侧实际用 8——
    页面上「null」和「8」都看不出「没人确认过」，与「确认过 8」无法区分。
    现在透出 `source` 与 `default`，让回落这件事在接口上可见。
    """
    from netpulse.stores import workers_state

    return workers_state(store)


def period_state(store) -> dict:
    """当前的采集周期 `P` + 来源。**只读**，不写。"""
    from netpulse.stores import period_state as read_period_state

    state = read_period_state(store)
    try:
        stored = store.get_period()
    except Exception:  # noqa: BLE001 —— 读不到就是没配
        stored = None
    return {
        "period_sec": state["period_sec"],
        "stored": stored,
        "source": state["source"],
        "default": state["default"],
    }


def confirm_period(session: Session, store, *, operator: str, period_sec: int,
                   confirm: bool, now: datetime, ip_source: str | None = None) -> dict:
    """写采集周期 `P`。**必须人工确认**（与副本数同一条纪律）。

    范围 `[30, 3600]` 秒：低于 30 秒连一轮都跑不完（现架构的墙钟下限约 65~67 秒），
    高于 3600 秒（��小时）会让「终端离线」的判定慢到没有意义。
    """
    from netpulse.stores import MAX_COLLECT_PERIOD_SEC, MIN_COLLECT_PERIOD_SEC

    if confirm is not True:
        raise ApiError(400, "confirm")
    if not isinstance(period_sec, int) or isinstance(period_sec, bool):
        raise ApiError(400, "period_sec")
    if period_sec < MIN_COLLECT_PERIOD_SEC or period_sec > MAX_COLLECT_PERIOD_SEC:
        raise ApiError(400, "period_sec")
    old = store.get_period()
    _audit(
        session,
        operator,
        "collect_period.confirm",
        "collect_period",
        "netpulse:COLLECT_PERIOD_SEC",
        {"old": old, "new": period_sec, "source": "wizard"},
        now,
        ip_source,
    )
    session.flush()
    store.set_period(period_sec)
    return {"period_sec": period_sec, "old": old}


def _utc_naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _current_vlan_view(*, has_port: bool, access_vlan, last_backup_time, now: datetime):
    """白名单列表的「当前位置 VLAN」四元组。**纯计算**，方便钉住 stale 判据。

    `known` 要求端口行存在、`access_vlan` 非空、且该台有配置备份时刻——缺任何
    一项都只能说「不知道」。`stale` 只在 known 时才有意义，按 7 天配置证据窗口算。
    """
    observed_at = _utc_naive(last_backup_time)
    known = bool(has_port and access_vlan is not None and observed_at is not None)
    stale = bool(known and observed_at < (now - timedelta(days=WHITELIST_VLAN_FRESH_DAYS)))
    return access_vlan, observed_at, known, stale


def _iso(value) -> str | None:
    return db.iso(value)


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
        "firmware_version": row.firmware_version,
        "serial_number": row.serial_number,
        "is_active": bool(row.is_active),
        "is_top": bool(row.is_top),
        "admission_exempt": bool(row.admission_exempt),
        # **不再回 `switches.status`**（V7 §2.5、§26.3，D12）：那一列有建表默认值
        # `'online'`、全仓没有写入方，回给前端就是一个恒真的假值。设备状态由
        # §二十六 的 `switch_status` 按「本轮观测到的事实」给。
        "collect_paused": bool(row.collect_paused),
        "collect_paused_at": _iso(row.collect_paused_at),
        "collect_paused_note": row.collect_paused_note,
        "snmp_profile_id": int(row.snmp_profile_id) if row.snmp_profile_id else None,
        "snmp_profile_name": snmp_profile.name if snmp_profile else None,
        "ssh_profile_id": int(row.ssh_profile_id) if row.ssh_profile_id else None,
        "ssh_profile_name": ssh_profile.name if ssh_profile else None,
        "credential_state": _credential_state(row, snmp_profile, row.snmp_profile_revision),
        "credential_resolved_at": _iso(row.credential_resolved_at),
        # §30.26：台账页「Trap 下发」抽屉按 `row.snmp_user` 预填 securityname，
        # 但本函数一直没回这个字段 ⇒ 明明登记过 v3 用户，界面却显示「既没有登记、
        # 也没有配置备份，请手填」。与能力自检端点的 `snmp_user` 同名，两个入口
        # 才不会给出相反结论。只回用户名，不回任何凭据。
        "snmp_user": getattr(row, "snmp_v3_user", None),
        "mac_source": row.mac_source or MAC_SOURCE_UNKNOWN,
        "mac_source_checked_at": _iso(row.mac_source_checked_at),
        "mac_via_snmp": row.mac_source in MAC_SOURCES_VIA_SNMP,
        "last_collect_time": _iso(row.last_collect_time),
    }


def list_switches(session: Session) -> list[dict]:
    rows = session.scalars(select(Switch).order_by(Switch.id)).all()
    profiles = _profile_views(session)
    # 端口数只给列表做一件事：端口面板入口在没有端口的台上置灰（V7 §25.5）。
    # 一条 group by 取全量，不按台循环查——台账一屏 200 行时那是 200 次查询。
    counts = dict(
        session.execute(
            select(SwitchPort.switch_id, func.count()).group_by(SwitchPort.switch_id)
        ).all()
    )
    out = []
    for row in rows:
        item = switch_public(row, profiles)
        item["port_count"] = int(counts.get(int(row.id), 0))
        out.append(item)
    return out


def list_ports(session: Session, switch_id: int) -> list[dict]:
    switch = session.get(Switch, switch_id)
    if switch is None:
        raise ApiError(404, "switch")
    rows = session.scalars(
        select(SwitchPort).where(SwitchPort.switch_id == switch_id).order_by(SwitchPort.port_ifindex)
    ).all()
    peers: dict[int, list[dict]] = {}
    neighbors = session.scalars(
        select(LldpNeighbor).where(LldpNeighbor.switch_id == switch_id)
    ).all()
    for neighbor in neighbors:
        if neighbor.local_port_ifindex is None:
            continue
        peers.setdefault(int(neighbor.local_port_ifindex), []).append({
            "remote_sys_name": neighbor.remote_sys_name,
            "matched_switch_id": neighbor.matched_switch_id,
        })
    out = []
    for row in rows:
        mac_count = row.mac_count or 0
        port_peers = peers.get(int(row.port_ifindex), [])
        suggestion = suggest_role(
            row.port_name, row.link_type, mac_count, bool(row.suspect_cascade), port_peers,
        )
        out.append({
            "port_ifindex": row.port_ifindex,
            "port_name": row.port_name,
            "description": port_comment(row.port_name, row.description),
            "role": row.role,
            # 管理态 / 运行态（2026-10-26 加）。**这两列本来就在库里**（`admin_status`
            # 是 `block_effect` 的判据，见 V7 §5.2 第 5 条），只是列表接口一直没往外给，
            # 于是「这个口关没关、线还在不在」在端口角色页上完全看不见——运维要判断
            # 一个没配置的口能不能关，只能 SSH 上去 `display interface`。
            #
            # **两个值必须一起看，只给一个会造成误判**：
            #   `admin=down`               → 人在配置里关的（shutdown）
            #   `admin=up` + `oper=down`   → 没关，但物理链路不通（网线没插 / 对端断电）
            #   `admin=up` + `oper=up`     → 活着的口；**没配置也活着**，正是 2797
            #                                `GE0/0/23` 这一类（`link_type` 空、345 个 MAC）
            "admin_status": row.admin_status,
            "oper_status": row.oper_status,
            # **`last_poll_time` 是「这两个状态是不是真的」的前提。**
            # 端口行也可能是 `set_port_role` 在采集之前建的（那时 `admin_status`
            # 取的是模型默认值 `up`），不带上这个时间，前端会把「没采过」画成「up」。
            "last_poll_time": db.iso(row.last_poll_time),
            "mac_count": mac_count,
            "suspect_cascade": bool(row.suspect_cascade),
            "link_type": row.link_type,
            "access_vlan": row.access_vlan,
            "allowed_vlans": row.allowed_vlans,
            "neighbors": port_peers,
            "suggestion": suggestion,
        })
    return out


def _optional_text(value) -> str | None:
    """空白归一成 NULL。

    空串与 NULL 在库里是两个意思：空串是「人确认了这里没有」，NULL 是「没录」。
    手工入口只能表达「填了 / 没填」，所以空白一律记 NULL（见 014 的注释）。
    """
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


# 白名单上**人可维护**的资产属性。位置两项不在其中——它们是采集观测事实，
# 由 `list_whitelists` 现查台账拼出来，不接受写入（见 `update_manual_whitelist`）。
WHITELIST_ATTR_FIELDS = (
    "device_name",
    "device_type",
    "department",
    "owner",
    "device_model",
    "location",
    "asset_code",
    "remark",
    # 主机名（2026-10-26 加）。**放在人工字段里，不跟 IP / 位置一起做台账回落**：
    # 台账 `device_ledger.hostname` 现在 930 行全空、采集通道也不产出终端主机名，
    # 回落等于永远拿不到值；更糟的是将来台账一旦有值，编辑弹窗里会是空框而列表
    # 上有值，看起来像"保存没生效"。宁可是空的，也不给一个说不清来源的值。
    "hostname",
)

# 改了就等于换设备、或者与别的入口重复的键。出现即 `400`，**不静默忽略**。
WHITELIST_IMMUTABLE_FIELDS = (
    "mac_address",
    "bind_type",
    "bindings",
    "status",
    "source",
    "approval_ticket_id",
    # 采集观测事实（2026-10-26 加 ip_*）。IP 与位置一样由采集写、人改不了，
    # 收进来的话白名单上就会出现一个与台账分叉的副本。
    "ip_address",
    "ip_source",
    "ip_observed_at",
    "last_switch_ip",
    "last_switch_port",
    # VLAN 来源与两个时间戳由系统写：人工/API 只能改 `authorized_vlan` 本身。
    # 请求体出现这些键一律 400，不静默忽略——否则调用方会以为自己指定了来源。
    "vlan_source",
    "vlan_initialized_at",
    "vlan_observed_at",
)


def _authorized_vlan(value) -> int | None:
    """白名单授权 VLAN 的整数校验。`None` 是清空，**空串与字符串数字都不行**。

    不接受 `"321"` / `"3500"`：JSON 里它是字符串，说明调用方没有按契约传整数；
    宽松转换会让「字符串 0」「空串」这类值在前后端之间产生两套解释。布尔值在
    Python 里是 int 的子类，必须显式排除，否则 `true` 会被当成 VLAN 1。
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiError(400, "authorized_vlan")
    if not 1 <= value <= 4094:
        raise ApiError(400, "authorized_vlan")
    return value


# 白名单单次最多读多少行。**前端据此判断有没有被截断**（取回条数 == 上限
# 就说明后面还有），所以这个数与 `frontend/static/app.js` 的 `whiteLimit`
# 是同一件事的两半，改一处必须改另一处。
#
# 取 5000 而不是「不设上限」：一次全量读回是为了让前端本地做筛选 / 排序 /
# 分页（293 条时切页零延迟），但如果白名单将来涨到几万条，全量塞进浏览器
# 反而会把页面拖死。到那个量级应该改成后端分页查询，而不是继续调大这个数。
WHITELIST_LIST_LIMIT = 5000


def list_whitelists(session: Session, limit: int = WHITELIST_LIST_LIMIT) -> list[dict]:
    """白名单全量列表（供前端做本地筛选 / 排序 / 分页）。

    **「最近一次所在交换机 IP / 端口」现查台账，不在 whitelists 上存副本**：
    位置是采集观测事实，真相在 `device_ledger`（每轮采集刷新），白名单上再存
    一份会立刻与台账分叉（单一真相原则）。台账没有行、或从没定位成功
    （`current_switch_id` 为空，即 `mac_flap` 那类）时这两个字段是 `None`——
    **空白是答案，不是缺陷**，不要在前端补「未知」之类的猜测。

    **终端 IP 同理，取 `device_ledger.ip_address`（2026-10-26 加）**，不新建
    列。IP 与位置是同一类东西：都属于「采集看到的」，人改不了。附带 `ip_source`
    与 `ip_observed_at` 两个凭据字段，因为 IP 的可信度**不是均质的**：
    `snmp` 表示 ARP 就采自这台终端所在的交换机（最硬）；`l3_reverse` 表示这个
    IP 是从另一台（三层）交换机的 ARP 反查来的（见 `_fill_arp_ips`）——地址可能
    已经漂给别人。列表据此在悬浮提示里说明来源，运维看到怪 IP 才知道该不该信。
    `ip_observed_at` 为空说明这一行从没观测到 IP，不是「IP 是空字符串」。

    **「最后看到」取 `device_ledger.last_seen`（2026-12-02 加）**，语义是
    「采集最后一次真的在某台交换机上读到这个 MAC 的时刻」（`persist_switch()`
    里只有该轮 `seen` 集合包含它才刷新）。所以：在线设备每轮采集（默认 90 秒）
    刷新一次，看上去是「刚刚」；设备下线后停住不动，正好回答「最后一次发现它
    工作是什么时候」。**它不是「本次上线时刻」**：掉线重连不会重新计时，
    系统里也没有存过那个点。列名用「最后看到」而不是「上线时间」，就是为了
    不让人把在线设备那个一直在变的值读成固定时刻。没有台账行、或台账行
    `last_seen` 为空（从没被采集看到）时返回 `None`，前端显示 `—`。

    排序保持 `id DESC`（入库倒序，新加的在前），前端点表头排序是在内存里
    重排这份结果；用户点「重置」清掉排序后回到的就是这个顺序。
    """
    rows = session.execute(
        select(
            Whitelist,
            Switch.ip_address,
            Switch.last_backup_time,
            DeviceLedger.current_port_name,
            DeviceLedger.ip_address,
            DeviceLedger.ip_source,
            DeviceLedger.ip_observed_at,
            DeviceLedger.last_seen,
            SwitchPort.id,
            SwitchPort.access_vlan,
        )
        .outerjoin(DeviceLedger, DeviceLedger.mac_address == Whitelist.mac_address)
        .outerjoin(Switch, Switch.id == DeviceLedger.current_switch_id)
        .outerjoin(
            SwitchPort,
            and_(
                SwitchPort.switch_id == DeviceLedger.current_switch_id,
                SwitchPort.port_ifindex == DeviceLedger.current_port_ifindex,
            ),
        )
        .order_by(Whitelist.id.desc())
        .limit(limit)
    ).all()
    stamp = db.utcnow()
    result = []
    for (row, switch_ip, last_backup, port_name, device_ip, device_ip_source,
         device_ip_observed_at, last_seen, port_id, access_vlan) in rows:
        current_vlan, current_observed_at, known, stale = _current_vlan_view(
            has_port=port_id is not None,
            access_vlan=access_vlan,
            last_backup_time=last_backup,
            now=stamp,
        )
        result.append({
            "id": int(row.id),
            "mac_address": row.mac_address,
            "device_name": row.device_name,
            "hostname": row.hostname,
            "device_type": row.device_type,
            "device_model": row.device_model,
            "location": row.location,
            "department": row.department,
            "owner": row.owner,
            "asset_code": row.asset_code,
            "remark": row.remark,
            "ip_address": device_ip,
            "ip_source": device_ip_source,
            "ip_observed_at": _iso(device_ip_observed_at),
            "last_switch_ip": switch_ip,
            "last_switch_port": port_name,
            "last_seen": _iso(last_seen),
            "authorized_vlan": row.authorized_vlan,
            "vlan_source": row.vlan_source,
            "vlan_initialized_at": _iso(row.vlan_initialized_at),
            "vlan_observed_at": _iso(row.vlan_observed_at),
            "current_vlan": current_vlan,
            "current_vlan_observed_at": _iso(current_observed_at),
            "current_vlan_known": known,
            "current_vlan_stale": stale,
            "status": row.status,
            "source": row.source,
            "approval_ticket_id": row.approval_ticket_id,
            "created_at": _iso(row.created_at),
        })
    return result


def create_manual_whitelist(
    session: Session,
    *,
    operator: str,
    body: dict,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    mac = _mac(body.get("mac_address") or "")
    attrs = {}
    for field in WHITELIST_ATTR_FIELDS:
        value = _optional_text(body.get(field))
        require_chars(field, value)
        attrs[field] = value
    blocked = [key for key in WHITELIST_IMMUTABLE_FIELDS if key in body and key != "mac_address"]
    if blocked:
        raise ApiError(400, blocked[0])
    authorized_vlan = _authorized_vlan(body["authorized_vlan"]) if "authorized_vlan" in body else None
    if (body.get("bind_type") or "global") != "global" or body.get("bindings"):
        raise ApiError(400, "bindings")
    row = Whitelist(
        mac_address=mac,
        **attrs,
        authorized_vlan=authorized_vlan,
        vlan_source="manual" if authorized_vlan is not None else None,
        vlan_initialized_at=now if authorized_vlan is not None else None,
        vlan_observed_at=None,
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
    _audit(session, operator, "whitelist.create", "whitelist", saved.id,
           {"mac_address": mac, "source": "manual", "authorized_vlan": authorized_vlan,
            "vlan_source": saved.vlan_source}, now, ip_source)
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


def update_manual_whitelist(
    session: Session,
    *,
    operator: str,
    mac: str,
    body: dict,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    """改白名单的资产属性（2026-10-26）。PATCH 语义：**只改请求里出现的键**。

    这是「导入 293 条种子之后再补型号 / 位置 / 资产编码」的入口。之前白名单
    只有创建和改状态两个写口，补一个字段也得删了重建，会把 `created_at` 和
    这条路攒下的审计一起丢掉。

    拒绝（`400`，**不静默忽略**）的键与理由：
      - `mac_address`：改 MAC 等于换一台设备，不是「编辑」；
      - `bind_type` / `bindings`：端口级绑定要另走派生入口（判定层还没接上
        「绑定口内放行」的正向语义，此时把 global 改成 port 会让这个 MAC
        从豁免掉回 `unauthorized`，比不改更糟）；
      - `status`：有专门的 `PUT /whitelists/{mac}/status`。两处都能改会让审计里
        出现 `whitelist.update` 与 `whitelist.status` 两种动作，追溯时说不清
        「这次停用是谁改的」；
      - `source` / `approval_ticket_id`：来源与工单由系统写，不由人填；
      - `ip_address` / `ip_source` / `ip_observed_at` / `last_switch_ip` /
        `last_switch_port`：采集观测事实，只读（见 `list_whitelists`）。

    **值没变就不写审计**：反复保存同一个表单不该在审计里堆出一串空改动。
    """
    normalized = _mac(mac)
    row = session.scalars(select(Whitelist).where(Whitelist.mac_address == normalized)).one_or_none()
    if row is None:
        raise ApiError(404, "whitelist")
    blocked = [key for key in WHITELIST_IMMUTABLE_FIELDS if key in body]
    if blocked:
        raise ApiError(400, blocked[0])
    changed = {}
    if "authorized_vlan" in body:
        value = _authorized_vlan(body["authorized_vlan"])
        before = row.authorized_vlan
        if value is None:
            if before is not None or row.vlan_source is not None or row.vlan_initialized_at is not None:
                changed["authorized_vlan"] = {"from": before, "to": None, "vlan_source": None}
                row.authorized_vlan = None
                row.vlan_source = None
                row.vlan_initialized_at = None
                row.vlan_observed_at = None
        elif before != value:
            changed["authorized_vlan"] = {"from": before, "to": value,
                                          "vlan_source": "manual"}
            row.authorized_vlan = value
            row.vlan_source = "manual"
            row.vlan_initialized_at = now
            row.vlan_observed_at = None
    for field in WHITELIST_ATTR_FIELDS:
        if field not in body:
            continue
        value = _optional_text(body.get(field))
        require_chars(field, value)
        before = getattr(row, field)
        if before != value:
            changed[field] = {"from": before, "to": value}
            setattr(row, field, value)
    if not changed:
        return _whitelist_payload(row)["data"]
    row.updated_at = now
    _audit(
        session,
        operator,
        "whitelist.update",
        "whitelist",
        row.id,
        {"mac_address": normalized, "changed": changed},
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


# ---- 列表服务端分页（2026-11-23 列表口径统一）----
# 以前 devices / events 写死 `limit=200`，界面只能一次拉全量再截断；
# 现在 limit/offset + total + 白名单列排序。**排序字段不接受任意列名**：
# 非法值给 400，而不是悄悄回落到默认序（那会让表头箭头与数据对不上）。
LIST_MAX_LIMIT = 500

DEVICE_SORT_COLUMNS = {
    "id": DeviceLedger.id,
    "mac_address": DeviceLedger.mac_address,
    "ip_address": DeviceLedger.ip_address,
    "status": DeviceLedger.status,
    "miss_rounds": DeviceLedger.miss_rounds,
    "switch_id": DeviceLedger.current_switch_id,
    "port_ifindex": DeviceLedger.current_port_ifindex,
    "port_name": DeviceLedger.current_port_name,
    "last_seen": DeviceLedger.last_seen,
}

EVENT_SORT_COLUMNS = {
    "id": DetectionEvent.id,
    "created_at": DetectionEvent.created_at,
    "event_type": DetectionEvent.event_type,
    "severity": DetectionEvent.severity,
    "mac_address": DetectionEvent.mac_address,
    "port_name": DetectionEvent.port_name,
    "port_role": DetectionEvent.port_role,
    "switch_id": DetectionEvent.switch_id,
}


def _page_bounds(limit, offset, default: int = 200):
    try:
        take = max(1, min(int(limit), LIST_MAX_LIMIT))
    except (TypeError, ValueError):
        take = default
    try:
        skip = max(0, int(offset))
    except (TypeError, ValueError):
        skip = 0
    return take, skip


def _numeric_ip_key(value):
    """与前端 `compareIpText` 同一口径：按每段数值比，段数不同补 0。

    服务端分页必须自己排 IP：SQL 字符串序会把 `…241.11` 排到 `…241.5` 前面，
    而「按 IP 找邻居」正是这一列唯一的用途。
    """
    key = []
    for piece in str(value or "").split("."):
        try:
            key.append(int(piece))
        except ValueError:
            key.append(0)
    while len(key) < 4:
        key.append(0)
    return tuple(key)


def page_devices(session: Session, *, limit=200, offset=0, sort: str | None = None,
                 order: str | None = None, query: str | None = None,
                 status: str | None = None, switch_id: int | None = None):
    """终端台账分页，返回 `(items, total)`（2026-11-23）。

    `total` 是**过滤后的全集条数**，界面拿它算页数；不能用这一页的条数代替。
    """
    conditions = []
    if status:
        conditions.append(DeviceLedger.status == str(status))
    if switch_id is not None:
        conditions.append(DeviceLedger.current_switch_id == int(switch_id))
    text = (query or "").strip().lower()
    if text:
        like = "%" + text + "%"
        conditions.append(or_(
            func.lower(DeviceLedger.mac_address).like(like),
            func.lower(DeviceLedger.ip_address).like(like),
            func.lower(DeviceLedger.current_port_name).like(like),
            func.lower(DeviceLedger.hostname).like(like),
        ))
    take, skip = _page_bounds(limit, offset)
    sort_key = (sort or "").strip()
    column = DEVICE_SORT_COLUMNS.get(sort_key)
    if sort_key and sort_key != "ip_address" and column is None:
        raise ApiError(400, "sort")
    descending = str(order or "").strip().lower() == "descending"
    base = select(DeviceLedger).where(*conditions)
    if sort_key == "ip_address":
        # IP 的数值序在 Python 里排：只取 (id, ip) 两列，排完切页再按 id 取行，
        # 避免把整行拉进内存，也不依赖达梦特有的字符串函数。
        pairs = session.execute(
            select(DeviceLedger.id, DeviceLedger.ip_address).where(*conditions)).all()
        pairs.sort(key=lambda item: (_numeric_ip_key(item[1]), int(item[0])),
                   reverse=descending)
        total = len(pairs)
        page_ids = [int(pid) for pid, _ in pairs[skip: skip + take]]
        if page_ids:
            found = session.scalars(
                select(DeviceLedger).where(DeviceLedger.id.in_(page_ids))).all()
            by_id = {int(row.id): row for row in found}
            rows = [by_id[pid] for pid in page_ids if pid in by_id]
        else:
            rows = []
    else:
        total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
        if column is not None:
            order_by = (column.desc() if descending else column.asc(),
                        DeviceLedger.id.desc() if descending else DeviceLedger.id.asc())
        else:
            order_by = (DeviceLedger.id.desc(),)
        rows = session.scalars(base.order_by(*order_by).offset(skip).limit(take)).all()
    macs = [row.mac_address for row in rows]
    states = {}
    if macs:
        found = session.scalars(select(Whitelist).where(Whitelist.mac_address.in_(macs))).all()
        states = {item.mac_address: item.status for item in found}
    items = [
        {
            "id": int(row.id) if row.id is not None else None,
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
    return items, int(total or 0)


def page_events(session: Session, *, limit=200, offset=0, sort: str | None = None,
                order: str | None = None, event_type: str | None = None,
                severity: str | None = None, query: str | None = None,
                switch_id: int | None = None, located: bool | None = None,
                since=None, until=None):
    """告警分页，返回 `(items, total)`（2026-11-23）。口径同 `page_devices`。

    **`since` / `until` 不是可选优化，是硬需要**：现场 `detection_events` 已 847 万行
    且没有保留期，不带时间窗的 `COUNT(*)` 实测 **9.7~10.2 秒**（界面上就是点了没反应）。
    界面默认最近 24 小时，「全部时间」显式可选并标注慢。

    **`located`（2026-11-24，信噪比）**：`True` 只留 `switch_id` 非空的行，`False`
    只留空行，`None` 不过滤。现场实测近 24h 131527 行里只有 4857 行（3.7%）带交换机，
    因为 `uplink_only` / `multi_port_same_switch` 这两个分支**本来就没有位置**
    （`settlement` 的 `place is None`：MAC 只在本机非终端口上被看到，物理上无法定位到
    某个接入端口）。按时间倒序时它们会把能定位的告警整页挤掉——界面默认走 `located=True`，
    「未定位」作为单独一档显式打开。
    """
    conditions = []
    if event_type:
        conditions.append(DetectionEvent.event_type == str(event_type))
    if severity:
        conditions.append(DetectionEvent.severity == str(severity))
    if switch_id is not None:
        conditions.append(DetectionEvent.switch_id == int(switch_id))
    if located is not None:
        conditions.append(
            DetectionEvent.switch_id.is_not(None) if located
            else DetectionEvent.switch_id.is_(None))
    start, end = _naive_utc(since), _naive_utc(until)
    if start is not None:
        conditions.append(DetectionEvent.created_at >= start)
    if end is not None:
        conditions.append(DetectionEvent.created_at <= end)
    text = (query or "").strip().lower()
    if text:
        like = "%" + text + "%"
        # **不搜 `detail`**：在达梦它是大字段，`lower()` 的可用性没有实证；
        # 一条搜索把整页打成 500，比少搜一列糟得多。
        conditions.append(or_(
            func.lower(DetectionEvent.mac_address).like(like),
            func.lower(DetectionEvent.port_name).like(like),
        ))
    take, skip = _page_bounds(limit, offset)
    sort_key = (sort or "").strip()
    column = EVENT_SORT_COLUMNS.get(sort_key)
    if sort_key and column is None:
        raise ApiError(400, "sort")
    descending = str(order or "").strip().lower() == "descending"
    base = select(DetectionEvent).where(*conditions)
    if column is not None:
        order_by = (column.desc() if descending else column.asc(),
                    DetectionEvent.id.desc() if descending else DetectionEvent.id.asc())
    else:
        order_by = (DetectionEvent.created_at.desc(), DetectionEvent.id.desc())
    # **计数必须带时间窗**（2026-11-23 实测）：`detection_events` 现场 847 万行且
    # **没有保留期**，全表 COUNT 实测 9.7~10.2 秒。改成直接对基础表计数**并没有变快**
    # （`select_from(subquery)` 与直连表两种写法都测过，都是 10 秒级）——真正把请求
    # 压到 0.63 秒的是界面默认带的 24 小时 `since`。「全部时间」仍可选，但那是显式的
    # 慢查询，界面选项已标注「较慢」。别把这里的直接计数当成性能修复删掉：它只是少了
    # 一层物化，快慢取决于时间窗。
    total = session.scalar(
        select(func.count()).select_from(DetectionEvent).where(*conditions)) or 0
    rows = session.scalars(base.order_by(*order_by).offset(skip).limit(take)).all()
    items = [
        {
            "id": int(row.id) if row.id is not None else None,
            "event_type": row.event_type,
            "mac_address": row.mac_address,
            # 2026-11-24（告警页字段链路 P1）：这四列一直入表、一直没出接口。
            # `ip_address` 目前只有 `ip_mac_conflict` 会写（历史行大多为空），
            # `ip_source` 至今无写入点——都**如实透传**，不在序列化层编值。
            "ip_address": row.ip_address,
            "ip_source": row.ip_source,
            "switch_id": row.switch_id,
            "port_ifindex": row.port_ifindex,
            "port_name": row.port_name,
            "port_role": row.port_role,
            "source_channel": row.source_channel,
            "severity": row.severity,
            # `handled` 目前恒 false（无写入口，处置闭环未设计）；
            # 达梦 TINYINT 归一到布尔，前端按三态之前先按布尔用。
            "handled": bool(row.handled),
            "detail": row.detail,
            "created_at": _iso(row.created_at),
        }
        for row in rows
    ]
    return items, int(total or 0)


#: 列表分页上限（2026-11-23 从 200 放到 500，与界面页长上限一致）。
#: **两处钳位必须同为 500**：这里与 `httpapi.audit_logs` 的 `min(int(limit), …)`
#: 各钳一次，只改一处就会在界面上表现为「选了 500 只回来 200」。
AUDIT_MAX_LIMIT = 500


def _naive_utc(value):
    """入站时间串解析后是 aware UTC，库里的 `created_at` 是 naive UTC。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


AUDIT_SORT_COLUMNS = {
    "created_at": AuditLog.created_at,
    "username": AuditLog.username,
    "action": AuditLog.action,
    "target_type": AuditLog.target_type,
    "target_id": AuditLog.target_id,
}


def list_audits(
    session: Session,
    *,
    limit=50,
    offset=0,
    actor_kind: str | None = None,
    action: str | None = None,
    target_type: str | None = None,
    since=None,
    until=None,
    sort: str | None = None,
    order: str | None = None,
) -> tuple[list[dict], int]:
    """审计日志分页。返回 `(items, total)`，`total` 是**过滤后的全集条数**——
    前端拿它算页数，不能用 `len(items)` 代替（那只是这一页）。

    `actor_kind` 按用户名前缀分类（见 `actor_kind_of`）；`since` / `until`
    是服务端已解析好的时间（aware 或 naive 均可），内部归一到 naive UTC。
    """
    if actor_kind:
        kind = str(actor_kind).strip().lower()
        if kind not in audit_actions.ACTOR_KINDS:
            raise ApiError(400, "actor_kind")
    else:
        kind = None
    try:
        take = max(1, min(int(limit), AUDIT_MAX_LIMIT))
    except (TypeError, ValueError):
        take = 50
    try:
        skip = max(0, int(offset))
    except (TypeError, ValueError):
        skip = 0
    conditions = []
    if kind:
        conditions.append(audit_actions.actor_condition(AuditLog.username, kind))
    if action:
        conditions.append(AuditLog.action == str(action))
    if target_type:
        conditions.append(AuditLog.target_type == str(target_type))
    start, end = _naive_utc(since), _naive_utc(until)
    if start is not None:
        conditions.append(AuditLog.created_at >= start)
    if end is not None:
        conditions.append(AuditLog.created_at <= end)
    total = session.scalar(
        select(func.count()).select_from(AuditLog).where(*conditions))
    # 表头排序（2026-11-23）：字段走白名单，非法值给 400 而不是悄悄回落——
    # 悄悄回落会让界面箭头指着一列、数据其实按另一列排。
    sort_key = (sort or "").strip()
    column = AUDIT_SORT_COLUMNS.get(sort_key)
    if sort_key and column is None:
        raise ApiError(400, "sort")
    if column is not None:
        descending = str(order or "").strip().lower() == "descending"
        order_by = (column.desc() if descending else column.asc(),
                    AuditLog.id.desc() if descending else AuditLog.id.asc())
    else:
        order_by = (AuditLog.created_at.desc(), AuditLog.id.desc())
    rows = session.scalars(
        select(AuditLog).where(*conditions)
        .order_by(*order_by)
        .offset(skip).limit(take)).all()
    return [
        {
            "id": int(row.id) if row.id is not None else None,
            "username": row.username,
            "actor_kind": audit_actions.actor_kind_of(row.username),
            "action": row.action,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "detail": row.detail,
            "created_at": _iso(row.created_at),
        }
        for row in rows
    ], int(total or 0)
