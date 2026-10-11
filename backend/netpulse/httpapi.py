"""一期 HTTP。没有解除阻断，没有 trunk，没有 enforce。"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from netpulse.auth import (
    bearer,
    login,
    parse_json,
    principal_from_token,
    user_from_session,
    verify_hmac,
)
from netpulse.db import utcnow
from netpulse.errors import ApiError, StoreDown
from netpulse.services import (
    confirm_replicas,
    change_own_password,
    create_manual_whitelist,
    create_switch,
    create_whitelist,
    deactivate_switch,
    device_view,
    list_audits,
    list_devices,
    list_events,
    list_ports,
    list_switches,
    list_whitelists,
    preview_replicas,
    replica_state,
    set_manual_whitelist_status,
    set_port_role,
    set_whitelist_status,
)


def create_app(*, engine, nonce, replicas, master_keys, master_raw: bytes, clock=utcnow, static_dir=None):
    app = FastAPI()
    app.state.engine = engine
    app.state.nonce = nonce
    app.state.replicas = replicas
    app.state.keys = master_keys
    app.state.master_raw = master_raw
    app.state.clock = clock

    @app.exception_handler(ApiError)
    async def on_api_error(_request, exc: ApiError):
        return JSONResponse({"code": exc.status, "message": exc.message}, status_code=exc.status)

    @app.exception_handler(StoreDown)
    async def on_store(_request, _exc: StoreDown):
        return JSONResponse({"code": 503, "message": "nonce store"}, status_code=503)

    @app.post("/api/v1/session")
    async def open_session(request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            token = login(session, body.get("username") or "", body.get("password") or "", master_raw, clock())
            session.commit()
        return {"token": token}

    @app.put("/api/v1/session/password")
    async def change_password(request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = change_own_password(
                    session,
                    user,
                    body.get("current_password") or "",
                    body.get("new_password") or "",
                    body.get("confirm_password") or "",
                    clock(),
                    request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches")
    async def add_switch(request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = create_switch(
                    session,
                    operator=user.username,
                    name=body.get("name") or "",
                    ip_address=body.get("ip_address") or "",
                    vendor=body.get("vendor") or "",
                    model=body.get("model"),
                    community=body.get("snmp_community"),
                    ssh_username=body.get("ssh_username"),
                    ssh_password=body.get("ssh_password"),
                    keys=master_keys,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches/{switch_id}/ports")
    async def add_port(switch_id: int, request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            data = set_port_role(
                session,
                operator=user.username,
                switch_id=switch_id,
                port_ifindex=int(body.get("port_ifindex")),
                port_name=body.get("port_name") or "",
                role=body.get("role") or "",
                now=clock(),
                ip_source=request.client.host if request.client else None,
            )
            session.commit()
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches/{switch_id}/deactivate")
    async def retire(switch_id: int, request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            data = deactivate_switch(
                session,
                operator=user.username,
                switch_id=switch_id,
                reason=body.get("reason") or "",
                now=clock(),
                ip_source=request.client.host if request.client else None,
            )
            session.commit()
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/wizard/replicas")
    async def wizard_preview(n: int, period_sec: int, request: Request):
        with Session(engine) as session:
            user_from_session(session, bearer(request.headers), master_raw, clock())
        try:
            return preview_replicas(n, period_sec)
        except ValueError as exc:
            raise ApiError(400, "wizard") from exc

    @app.post("/api/v1/wizard/replicas")
    async def wizard_confirm(request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = confirm_replicas(
                    session,
                    replicas,
                    operator=user.username,
                    value=body.get("value"),
                    confirm=body.get("confirm") is True,
                    n=int(body.get("n") or 0),
                    period_sec=int(body.get("period_sec") or 0),
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/external/whitelists")
    async def add_white(request: Request):
        raw = await request.body()
        return await _external_write(request, raw, "POST", create_whitelist, mac=None)

    @app.put("/api/v1/external/whitelists/{mac}/status")
    async def white_status(mac: str, request: Request):
        raw = await request.body()
        return await _external_write(request, raw, "PUT", set_whitelist_status, mac=mac)

    @app.get("/api/v1/external/devices/{mac}")
    async def read_device(mac: str, request: Request):
        now = clock()
        with Session(engine) as session:
            client, secret = principal_from_token(session, bearer(request.headers), master_keys, now)
            verify_hmac(secret, "GET", request.url.path, request.headers, b"", now, nonce, client.id)
            payload = device_view(session, mac)
            session.commit()
        return JSONResponse(payload)

    async def _external_write(request: Request, raw: bytes, method: str, fn, mac: str | None):
        now = clock()
        path = request.url.path
        with Session(engine) as session:
            client, secret = principal_from_token(session, bearer(request.headers), master_keys, now)
            verify_hmac(secret, method, path, request.headers, raw, now, nonce, client.id)
            body = parse_json(raw)
            kwargs = {
                "client_id": client.id,
                "client_name": client.client_name,
                "path": path,
                "body": body,
                "headers": request.headers,
                "now": now,
                "ip_source": request.client.host if request.client else None,
            }
            if mac is not None:
                kwargs["mac"] = mac
            try:
                payload, status = fn(session, **kwargs)
                session.commit()
            except Exception:
                session.rollback()
                raise
        return JSONResponse(payload, status_code=status or 200)

    def _session_user(session, request: Request):
        return user_from_session(session, bearer(request.headers), master_raw, clock())

    @app.get("/api/v1/switches")
    async def switches(request: Request):
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": list_switches(session)}

    @app.get("/api/v1/switches/{switch_id}/ports")
    async def ports(switch_id: int, request: Request):
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": list_ports(session, switch_id)}

    @app.get("/api/v1/whitelists")
    async def whites(request: Request):
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": list_whitelists(session)}

    @app.post("/api/v1/whitelists")
    async def add_manual_white(request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = create_manual_whitelist(
                    session,
                    operator=user.username,
                    body=body,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.put("/api/v1/whitelists/{mac}/status")
    async def manual_white_status(mac: str, request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = set_manual_whitelist_status(
                    session,
                    operator=user.username,
                    mac=mac,
                    status=body.get("status") or "",
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/devices")
    async def devices(request: Request):
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": list_devices(session)}

    @app.get("/api/v1/events")
    async def events(request: Request):
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": list_events(session)}

    @app.get("/api/v1/audit-logs")
    async def audits(request: Request):
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": list_audits(session)}

    @app.get("/api/v1/wizard/replicas/current")
    async def wizard_current(request: Request):
        with Session(engine) as session:
            _session_user(session, request)
        return {"code": 0, "message": "ok", "data": replica_state(replicas)}

    if static_dir:
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="ui")

    return app
