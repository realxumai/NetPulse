"""一期业务。不写阻断，不改 trunk，不把采集失败记进 miss_rounds。"""

import json
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from netpulse.auth import hash_password, verify_password
from netpulse.checks import require_chars
from netpulse.crypto import encrypt
from netpulse.db import reload
from netpulse.errors import ApiError
from netpulse.fingerprint import request_fingerprint
from netpulse.guard import phase1_enforce_jobs
from netpulse.mac import normalize_mac
from netpulse.models import (
    ApiIdempotency,
    AuditLog,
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


def create_switch(
    session: Session,
    *,
    operator: str,
    name: str,
    ip_address: str,
    vendor: str,
    model: str | None,
    community: str | None,
    ssh_username: str | None,
    ssh_password: str | None,
    keys,
    now: datetime,
    ip_source: str | None = None,
) -> dict:
    if vendor != "huawei":
        raise ApiError(400, "vendor")
    require_chars("name", name)
    if ssh_username is not None:
        require_chars("username", ssh_username)
    if not ip_address or len(ip_address) > 50:
        raise ApiError(400, "ip_address")
    row = Switch(
        name=name,
        ip_address=ip_address,
        vendor="huawei",
        model=model,
        snmp_community_encrypted=encrypt(keys, community) if community else None,
        ssh_username=ssh_username,
        ssh_password_encrypted=encrypt(keys, ssh_password) if ssh_password else None,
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
    _audit(session, operator, "switch.create", "switch", saved.id, {"ip_address": ip_address, "vendor": "huawei"}, now, ip_source)
    return {"id": int(saved.id), "name": saved.name, "ip_address": saved.ip_address, "vendor": saved.vendor, "model": saved.model}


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


def switch_public(row: Switch) -> dict:
    return {
        "id": int(row.id),
        "name": row.name,
        "ip_address": row.ip_address,
        "vendor": row.vendor,
        "model": row.model,
        "is_active": bool(row.is_active),
        "status": row.status,
        "last_collect_time": _iso(row.last_collect_time),
    }


def list_switches(session: Session) -> list[dict]:
    rows = session.scalars(select(Switch).order_by(Switch.id)).all()
    return [switch_public(row) for row in rows]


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
