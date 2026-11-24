"""一期 HTTP。不做 trunk 追加；拓扑**只读推导与导出**（V7 §二十四，不碰设备、不写库）；
阻断判定/执行与解除阻断已接线，但默认 `ENFORCE_MODE=off`——不设这个变量就不连任何设备（V7 §5.6.1）。"""


import hashlib
import json
import logging
from datetime import datetime as _dt
from datetime import timedelta as _td
from datetime import timezone

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.auth import (
    bearer,
    login,
    parse_json,
    parse_optional_json,
    principal_from_token,
    require_scope,
    revoke_session,
    session_parts,
    user_from_session,
    verify_hmac,
)
from netpulse.alert_channels import (
    create_channel,
    list_channels,
    test_channel,
    update_channel,
)
from netpulse.block_records import list_block_records
from netpulse.collect_health import freshness
from netpulse.db import iso, utcnow
from netpulse.enforce_service import mode as enforce_mode
from netpulse.errors import ApiError, StoreDown
from netpulse.false_positive import mark_false_positive
from netpulse.policies import create_policy, disable_policy, list_policies, update_policy
from netpulse.release_service import run_release
from netpulse.status_service import (
    dashboard_enabled,
    list_status,
    series as status_series,
    switch_detail,
    unreachable_hour_histogram,
)
from netpulse.task_runs import recent_runs
from netpulse.services import (
    _audit,
    confirm_replicas,
    confirm_period,
    change_own_password,
    batch_register_switches,
    batch_probe_switches,
    create_api_client,
    create_credential_profile,
    create_manual_whitelist,
    create_switch,
    create_whitelist,
    deactivate_credential_profile,
    deactivate_switch,
    set_collect_pause,
    device_view,
    issue_api_token,
    list_api_clients,
    list_audits,
    list_credential_profiles,
    list_devices,
    list_events,
    page_devices,
    page_events,
    AUDIT_MAX_LIMIT,
    backup_switch_config,
    get_config_backup,
    get_credential_profile,
    list_config_backups,
    list_ports,
    list_switches,
    list_whitelists,
    WHITELIST_LIST_LIMIT,
    preview_replicas,
    period_state,
    probe_mac_source,
    probe_switch_status,
    rebind_switch_credentials,
    replica_state,
    resolve_profile,
    set_manual_whitelist_status,
    set_admission_exempt,
    set_topology_tops,
    mark_access_ports_user,
    mark_clear_link_roles,
    set_port_role,
    set_port_roles,
    set_whitelist_status,
    update_credential_profile,
    update_manual_whitelist,
)
from netpulse.port_panel_service import build_port_panel
from netpulse.stores import configured_period


#: 登录失败限速（2026-11-05 B0-6）。同一 IP+用户名 5 次 / 5 分钟。
#: 只防在线爆破，不替代 RBAC；口令本身是 PBKDF2 200k 轮，单次试错约 50ms。
LOGIN_FAIL_MAX = 5
LOGIN_FAIL_WINDOW_SEC = 300

#: 请求体上限（B0-5）。.vsdx 版面上传单独放宽，静态资源与 JSON 走通用上限。
#: **Content-Length 早拒拦不住 chunked 无长度的大 body**；完整流式计数列 B6。
MAX_BODY_BYTES = 1 * 1024 * 1024
MAX_LAYOUT_BODY_BYTES = 10 * 1024 * 1024

_LOG = logging.getLogger(__name__)


def login_fail_key(ip: str | None, username: str) -> str:
    """把 IP+用户名哈希进键名，避免用户输入直接当 Redis key 的一部分。"""
    digest = hashlib.sha256(f"{ip or 'unknown'}|{username}".encode("utf-8")).hexdigest()[:32]
    return f"netpulse:login:fail:{digest}"


def check_login_throttle(redis_client_, key: str) -> None:
    """读失败计数，达上限抛 429。

    Redis 故障时**不阻断登录**（可用性优先，界面仍要能进），但记 warning：
    这时限速会失效，属于已知折中，不是静默放行。
    """
    if redis_client_ is None:
        return
    try:
        if int(redis_client_.get(key) or 0) >= LOGIN_FAIL_MAX:
            raise ApiError(429, "login_throttled")
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001 —— 读降级
        _LOG.warning("login throttle read failed: %s", exc.__class__.__name__)


def note_login_failure(redis_client_, key: str) -> None:
    if redis_client_ is None:
        return
    try:
        pipe = redis_client_.pipeline()
        pipe.incr(key)
        pipe.expire(key, LOGIN_FAIL_WINDOW_SEC)
        pipe.execute()
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("login throttle write failed: %s", exc.__class__.__name__)


def clear_login_failures(redis_client_, key: str) -> None:
    if redis_client_ is None:
        return
    try:
        redis_client_.delete(key)
    except Exception:  # noqa: BLE001
        pass


def audit_login(session, username: str, action: str, ip, now) -> None:
    """登录审计绝不因审计写失败而改变登录结果（401 不能被 500 盖掉）。

    只记用户名 / IP / 结果，**绝不记口令或 token**。
    """
    try:
        _audit(session, username, action, "session", "-",
               {"ip": ip or "unknown"}, now, ip)
        session.commit()
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("login audit failed: %s", exc.__class__.__name__)
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass


def apply_security_headers(response, path: str):
    """安全头 + 静态缓存策略的**唯一落点**（早返回的 413 也要带上）。"""
    if path.startswith("/vendor/"):
        response.headers["Cache-Control"] = "public, max-age=604800, immutable"
    elif path == "/" or path in ("/index.html", "/app.js", "/app.css"):
        response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    # `'unsafe-eval'` 不是疏漏：vendor/vue.global.prod.js 是**完整版**构建，
    # 运行时用 Function(...)() 编译 index.html 里的 text/x-template 模板；
    # 禁掉它整站会白屏。要去掉得换 CSP 兼容构建并预编译模板，与
    # 「不引前端构建链」的离线约束冲突，现态保留并显式记录。
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; "
        "script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; "
        "object-src 'none'; base-uri 'self'; form-action 'self'"
    )
    return response


class BodySizeLimitMiddleware:
    """流式请求体限长（C3，2026-11-11）。

    `_security_policy` 只按 `Content-Length` 早拒，拦不住 **chunked 无长度** 的
    大 body——那类请求没有长度头，`int(length)` 这一分支直接跳过。这里包一层
    纯 ASGI 中间件：先流式读 body，累计字节数，一旦越过上限立即回 413 并
    **停止继续读后续分块**（不把超大 body 整块读进内存）；未超限则把读到的
    分块原样重放给下游的 BaseHTTPMiddleware。

    为什么是「先读再重放」而不是「包 receive 计数」：包 `receive` 计数到超限
    时只能给下游喂 `http.disconnect`，下游端点 `await request.body()` 会抛
    `ClientDisconnect`，被异常处理器转成 500，413 根本发不出去。自己读、自己
    判、超限时不进下游，才既拦得住又不会把超限请求送进端点。

    **两个致命前提（2026-11-11 首页白屏事故）**：

    1. **没有 body 的请求必须原样透传 `receive`。** Starlette 的 `FileResponse`
       会一边发 body、一边并发 `listen_for_disconnect(receive)`，一收到
       `http.disconnect` 就取消正在发送的 body。若我们自己造 disconnect，静态
       资源（`/app.js`、`/app.css`、`/vendor/*`）就会变成「200 + `Content-Length`
       正确 + 实际 0 字节」——首页 JS/CSS 全空、整站白屏，而 `navigator` 里只看
       得到 200，极难归因。
    2. **重放队列耗尽后必须回到原始 `receive`**，不能自造 `disconnect`。原始
       `receive` 在 body 读完后会**阻塞到对端真正断开**，正是 `FileResponse`
       需要的语义。

    注意：这个中间件必须排在 BaseHTTPMiddleware **之外**（即离 server 更近），
    否则 body 已经被 BaseHTTPMiddleware 读走，计数形同虚设。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        cap = MAX_LAYOUT_BODY_BYTES if path == "/api/v1/topology/layout" else MAX_BODY_BYTES

        # 先探第一条消息。**无 body 的请求（GET/HEAD 静态资源占绝大多数）原样透传**：
        # 只把这条消息塞回队首，其余一律走原始 receive。
        first = await receive()
        first_body = first.get("body", b"") if first["type"] == "http.request" else b""
        if first["type"] != "http.request" or (
                not first_body and not first.get("more_body", False)):
            pending = [first]

            async def passthrough_receive():
                if pending:
                    return pending.pop(0)
                return await receive()

            await self.app(scope, passthrough_receive, send)
            return

        chunks = []
        total = 0
        message = first
        while True:
            body = message.get("body", b"")
            total += len(body)
            if total > cap:
                response = apply_security_headers(
                    JSONResponse({"code": 413, "message": "body_too_large"},
                                 status_code=413), path)
                await response(scope, receive, send)
                return
            chunks.append((body, message.get("more_body", False)))
            if not message.get("more_body", False):
                break
            message = await receive()
            if message["type"] != "http.request":
                break

        replayed = list(chunks)

        async def replay_receive():
            if replayed:
                body, more = replayed.pop(0)
                return {"type": "http.request", "body": body, "more_body": more}
            # 交回原始 receive：等真正的 disconnect，别自造（见类注释第 2 条）。
            return await receive()

        await self.app(scope, replay_receive, send)


def _int_or_400(body: dict, field: str) -> int:
    """请求体里的人工输入：`int("abc")` 是 ValueError，不能变 500（§30.27）。"""
    try:
        return int(body.get(field) or 0)
    except (TypeError, ValueError):
        raise ApiError(400, field) from None


def parse_moment(value, default):
    """入站时间串 → **aware UTC**（T5）。

    - 无时区的入参按 **UTC** 解释（V7 §4491 的约定；前端发的是 `toISOString()`）；
    - 带 `Z` / 带偏移的按它自己换算；
    - **默认值也要过一遍**：`clock()` 给的是 naive UTC，如果只有 `to` 带 `Z`，
      `end <= start` 就在做 naive/aware 比较，抛 `TypeError`——端点是 **500 不是 400**。

    返回值统一 aware 是有意的：`status_service.series()` 内部会用 `_naive()` 换回
    naive UTC 再查桶，桶窗口与改造前**完全一致**，变的只是比较不再炸。
    """
    if not value:
        moment = default
    else:
        try:
            moment = _dt.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise ApiError(400, "time") from exc
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def time_window(from_at, to, *, now, default_hours: int = 24):
    """`/series` 的窗口：解析两端 + 校验顺序。缺省最近 `default_hours` 小时。"""
    start = parse_moment(from_at, now - _td(hours=default_hours))
    end = parse_moment(to, now)
    if end <= start:
        raise ApiError(400, "time")
    return start, end


def switch_brief_map(session, ids) -> dict:
    """`switch_id` → `{name, ip_address}`。只查用得到的那些，不做全表扫描。

    `trap_events.switch_id` 允许指向已删除设备（审计证据不级联删），
    查不到就是 `None`——界面退回显示 `source_ip`，**不许因此把这一行藏掉**。
    """
    ids = {value for value in ids if value}
    if not ids:
        return {}
    from netpulse.models import Switch

    return {row.id: {"name": row.name, "ip_address": row.ip_address}
            for row in session.execute(
                select(Switch).where(Switch.id.in_(ids))).scalars()}


def trap_event_json(row, switches) -> dict:
    """一行 trap 事件 → 契约。时间走 `iso()`（带 Z），前端不做时区换算。"""
    info = switches.get(row.switch_id) if row.switch_id else None
    return {
        "id": row.id,
        "received_at": iso(row.received_at),
        "source_ip": row.source_ip,
        "switch_id": row.switch_id,
        "switch_name": info["name"] if info else None,
        "switch_ip": info["ip_address"] if info else None,
        "trap_oid": row.trap_oid,
        "event_type": row.event_type,
        "port_ifindex": row.port_ifindex,
        "port_name": row.port_name,
        "admin_status": row.admin_status,
        "oper_status": row.oper_status,
        "outcome": row.outcome,
        "reason": row.reason,
        "security_name": row.security_name,
        "engine_id": row.engine_id,
        "msg_id": row.msg_id,
        "sys_uptime_ticks": row.sys_uptime_ticks,
    }


def last_trap_ingest(session):
    """最近一行 `task_runs(task_name='trap_ingest')`。

    **它是「库这一侧」的证据**，与 Redis 快照互补：快照回答「此刻累计多少」，
    这一行回答「上一分钟有没有活着」。两个都读不到才是真的没跑过。
    """
    from netpulse.models import TaskRun

    row = session.execute(
        select(TaskRun).where(TaskRun.task_name == "trap_ingest")
        .order_by(TaskRun.id.desc()).limit(1)).scalars().first()
    if row is None:
        return None
    summary = None
    try:
        summary = json.loads(row.message) if row.message else None
    except (ValueError, TypeError):
        summary = None  # 坏 JSON 不许让接口 500
    return {
        "id": row.id,
        "status": row.status,
        "started_at": iso(row.started_at),
        "finished_at": iso(row.finished_at),
        "summary": summary,
    }


def create_app(*, engine, nonce, replicas, master_keys, master_raw: bytes, clock=utcnow, static_dir=None):
    # 2026-11-05 B0-5：关掉 HTTP 文档端点。app.openapi() 仍可调用（契约测试要用），
    # 只是不再通过 /docs /redoc /openapi.json 对外暴露接口全貌。
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.engine = engine
    app.state.nonce = nonce
    app.state.replicas = replicas
    app.state.keys = master_keys
    app.state.master_raw = master_raw
    app.state.clock = clock
    # 采集是**单入口**（2026-11-03，锚定排程）：原来这里有一个 `ManualCollector`，
    # 会在 Web 进程里并行跑一整轮。现在两个「跑一轮」按钮只置
    # `netpulse:collect:urge`——真正的轮次由 beat 看门狗 + `collect_schedule`
    # 的 due 键排，当前轮结算后立即投下一轮（gap=0 一次），**不再有第二条采集路径**。
    # 这样 10-30 那类「两个入口漏传锁」的事故从结构上消失；轮次锁保留为纯保险。
    from netpulse.host_lock import redis_client

    _redis = redis_client()
    app.state.redis = _redis

    @app.middleware("http")
    async def _security_policy(request: Request, call_next):
        """统一安全头 + 请求体限长 + 静态缓存策略（2026-11-05 B0-5）。

        **为什么在 `create_app` 顶层**：原来的 `_static_cache_policy` 只注册在
        `if static_dir` 分支里，API-only 部署与契约测试构造的 app 完全没有中间件，
        安全头会静默消失。安全基线不能依赖「有没有传静态目录」。
        """
        path = request.url.path
        cap = MAX_LAYOUT_BODY_BYTES if path == "/api/v1/topology/layout" else MAX_BODY_BYTES
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > cap:
            return apply_security_headers(
                JSONResponse({"code": 413, "message": "body_too_large"}, status_code=413), path)
        return apply_security_headers(await call_next(request), path)

    # C3（2026-11-11）：流式 body 限长中间件。**必须加在 `_security_policy`
    # （BaseHTTPMiddleware）之后**——`add_middleware` 每次前置，后加者离 server
    # 更近、更靠外，这样才能在 BaseHTTPMiddleware 读 body 之前截住 chunked 大包。
    app.add_middleware(BodySizeLimitMiddleware)

    # 2026-11-05 B2-5：新端点的统一鉴权 router。当前为空，include 不产生路由；
    # 放在 `app.mount("/", ...)` 之前，将来加端点才不会被静态挂载吞掉。
    from netpulse.httpapi_protected import protected

    app.include_router(protected)

    def _request_urge(session, user, request) -> dict:
        """置催采标志（两个按钮共用）。判据与审计在 `collect_urge.urge`。"""
        from netpulse.collect_urge import urge

        return urge(
            session,
            redis=_redis,
            period_sec=period_state(replicas)["period_sec"],
            engine=engine,
            user=user,
            now=clock(),
            ip_source=request.client.host if request.client else None,
        )

    @app.exception_handler(ApiError)
    async def on_api_error(_request, exc: ApiError):
        body = {"code": exc.status, "message": exc.message}
        if exc.data:
            body["data"] = exc.data
        return JSONResponse(body, status_code=exc.status)

    @app.exception_handler(StoreDown)
    async def on_store(_request, _exc: StoreDown):
        return JSONResponse({"code": 503, "message": "nonce store"}, status_code=503)

    @app.post("/api/v1/session")
    async def open_session(request: Request):
        body = parse_json(await request.body())
        username = body.get("username") or ""
        # 反代场景**不**读 X-Forwarded-For：那个头可被伪造，会直接绕过限速。
        # 等 B5 上 HTTPS 反代时，和 trusted proxy 白名单一起处理。
        client_ip = request.client.host if request.client else None
        key = login_fail_key(client_ip, username)
        check_login_throttle(_redis, key)
        with Session(engine) as session:
            now = clock()
            try:
                token = login(session, username, body.get("password") or "", master_raw, now)
            except ApiError:
                note_login_failure(_redis, key)
                audit_login(session, username, "login.failure", client_ip, now)
                raise
            clear_login_failures(_redis, key)
            audit_login(session, username, "login.success", client_ip, now)
        return {"token": token}

    @app.delete("/api/v1/session")
    async def close_session(request: Request):
        """2026-11-05 B2-2：真正撤销会话，不只是前端清 localStorage。

        先把 `jti` 拉黑再到库里写审计；撤销写失败（`ApiError 503`）时**不**记
        「已登出」，免得审计里出现一条假的止血记录。
        """
        raw = bearer(request.headers)
        username, exp, jti = session_parts(raw, master_raw, clock())
        client_ip = request.client.host if request.client else None
        revoke_session(jti, exp, clock())
        # 审计写失败不能把「已撤销」变成一次 500（那样调用方会以为撤销没生效，
        # 反复重试；而撤销本身已经成功了）。整个 with 都要包在 try 里：
        # `Session(engine)` 构造失败发生在进 audit_login 之前。
        try:
            with Session(engine) as session:
                _audit(session, username, "logout", "session", "-",
                       {"ip": client_ip or "unknown"}, clock(), client_ip)
                session.commit()
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("logout audit failed: %s", exc.__class__.__name__)
        return {"code": 0, "message": "ok"}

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

    @app.get("/api/v1/credential-profiles")
    async def credential_profiles(request: Request, kind: str | None = None):
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": list_credential_profiles(session, kind)}

    @app.post("/api/v1/credential-profiles")
    async def add_credential_profile(request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = create_credential_profile(
                    session,
                    operator=user.username,
                    keys=app.state.keys,
                    now=clock(),
                    kind=body.get("kind") or "",
                    name=body.get("name") or "",
                    vendor=body.get("vendor") or "huawei",
                    description=body.get("description"),
                    version=body.get("version"),
                    community=body.get("community"),
                    write_community=body.get("write_community"),
                    v3_user=body.get("v3_user"),
                    auth_protocol=body.get("auth_protocol"),
                    auth_key=body.get("auth_key"),
                    priv_protocol=body.get("priv_protocol"),
                    priv_key=body.get("priv_key"),
                    ssh_port=body.get("ssh_port"),
                    ssh_username=body.get("ssh_username"),
                    password=body.get("password"),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/credential-profiles/{profile_id}")
    async def credential_profile(profile_id: int, request: Request):
        with Session(engine) as session:
            _session_user(session, request)
            item = get_credential_profile(session, profile_id)
            if item is not None:
                return {"code": 0, "message": "ok", "data": item}
        raise ApiError(404, "credential_profile")

    @app.put("/api/v1/credential-profiles/{profile_id}")
    async def edit_credential_profile(profile_id: int, request: Request):
        body = parse_json(await request.body())
        # 只传 body 里真实存在的键。传 None 会被 update_credential_profile 读成
        # 「把这个字段清空」，从而把没打算改的凭证抹掉。
        fields = {
            key: body[key]
            for key in (
                "kind", "name", "description", "version", "community", "write_community",
                "v3_user", "auth_protocol", "auth_key", "priv_protocol", "priv_key",
                "ssh_port", "ssh_username", "password",
            )
            if key in body
        }
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = update_credential_profile(
                    session,
                    operator=user.username,
                    profile_id=profile_id,
                    keys=app.state.keys,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                    **fields,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/credential-profiles/{profile_id}/deactivate")
    async def retire_credential_profile(profile_id: int, request: Request):
        body = parse_optional_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = deactivate_credential_profile(
                    session,
                    operator=user.username,
                    profile_id=profile_id,
                    now=clock(),
                    reason=body.get("reason") or "",
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/credential-profiles/{profile_id}/resolve")
    async def resolve_credential_profile(profile_id: int, request: Request):
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = resolve_profile(
                    session,
                    operator=user.username,
                    profile_id=profile_id,
                    keys=app.state.keys,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches")
    async def add_switch(request: Request):
        """登记一台。**整个函数放线程池**——create_switch 现在会先探测再入库，
        CLI 那一级要开 SSH、VRP 还会分页，整趟可能几十秒。跑在事件循环上会卡住
        整个服务，而且探测内部用 asyncio.run 驱动 PySNMP，在事件循环里调用直接抛
        RuntimeError。与 probe-mac-source 是同一个理由。
        """
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = await run_in_threadpool(
                    create_switch,
                    session,
                    operator=user.username,
                    name=body.get("name") or "",
                    ip_address=body.get("ip_address") or "",
                    vendor=body.get("vendor") or "",
                    model=body.get("model"),
                    snmp_profile_id=body.get("snmp_profile_id"),
                    ssh_profile_id=body.get("ssh_profile_id"),
                    keys=master_keys,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches/batch")
    async def add_switches_batch(request: Request):
        """按 IP 范围批量登记。探不通的不进台账，见 V7 §4.3.1。

        **请求体会挂很久**：每个地址跑一遍完整的三级探测，一个 Cidr 的代价是
        「地址数 × 探测耗时 ÷ 4」。所以 `iprange.SCAN_LIMIT` 卡在 128，界面也据此
        提示用户分段提交。不要为了「让接口快一点」把探测砍成只 ping —— 那会得到
        一个和实际纳管条件不同的结论。

        整个函数放线程池，理由同 add_switch。
        """
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = await run_in_threadpool(
                    batch_register_switches,
                    session,
                    operator=user.username,
                    ip_range=body.get("ip_range") or "",
                    vendor=body.get("vendor") or "",
                    snmp_profile_id=body.get("snmp_profile_id"),
                    ssh_profile_id=body.get("ssh_profile_id"),
                    keys=master_keys,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches/mark-admission-exempt")
    async def mark_admission_exempt(request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            data = set_admission_exempt(
                session,
                operator=user.username,
                switch_ids=body.get("switch_ids") or [],
                admission_exempt=bool(body.get("admission_exempt")),
                now=clock(),
                ip_source=request.client.host if request.client else None,
            )
            session.commit()
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches/mark-top")
    async def mark_top(request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            data = set_topology_tops(
                session,
                operator=user.username,
                switch_ids=body.get("switch_ids") or [],
                is_top=bool(body.get("is_top")),
                now=clock(),
                ip_source=request.client.host if request.client else None,
            )
            session.commit()
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches/batch-probe")
    async def batch_probe(request: Request):
        """对**已登记**的设备批量重新探测，逐台落库。

        与 `switches/batch`（批量登记）是两件事，不要合并：那个是往台账里加行，
        探不通就不加；这个是对已经在册的设备刷新结论，探不通的**照旧留在台账里**，
        只是 `mac_source` 保持原样。这是台账从 `unknown` 刷成真结论、
        以及回填 `firmware_version` 的入口。

        **请求体会挂很久**：每台一次真探测，并发 4，见 services 的 BATCH_REPROBE_BUDGET。
        所以界面上按时间预算分段提交，后端另有单批台数上限 `BATCH_REPROBE_LIMIT`。
        不要为了「让接口快一点」把探测砍成只 ping —— 那会得到一个与纳管条件不同的结论，
        而且这里判错会**覆盖掉库里已有的正确结论**。

        整个函数放线程池，理由同 add_switch。
        """
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = await run_in_threadpool(
                    batch_probe_switches,
                    session,
                    operator=user.username,
                    switch_ids=body.get("switch_ids") or [],
                    keys=master_keys,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.put("/api/v1/switches/{switch_id}/credentials")
    async def rebind_credentials(switch_id: int, request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = rebind_switch_credentials(
                    session,
                    operator=user.username,
                    switch_id=switch_id,
                    keys=master_keys,
                    now=clock(),
                    snmp_profile_id=body.get("snmp_profile_id"),
                    ssh_profile_id=body.get("ssh_profile_id"),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches/{switch_id}/probe-mac-source")
    async def probe_switch_mac_source(switch_id: int, request: Request):
        """重新探测 MAC 采集路径，顺带用 sysDescr 补全型号。结论落到 switches，不在请求体里传。

        **整个探测放线程池，不要跑在事件循环上。** 三级判据里 CLI 那一级要开一次
        SSH 会话（VRP 还会分页翻页），整趟可能几十秒。跑在事件循环上会把整个服务
        卡住，其他请求全部排队；而且探测内部用 asyncio.run 驱动 PySNMP，在事件
        循环里调用会直接抛 RuntimeError。
        """
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = await run_in_threadpool(
                    probe_mac_source,
                    session,
                    operator=user.username,
                    switch_id=switch_id,
                    keys=master_keys,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches/{switch_id}/config-backup")
    async def backup_switch(switch_id: int, request: Request):
        """读当前配置并修正链路字段。放线程池：SSH 读整份配置会超过数秒。"""
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            try:
                data = await run_in_threadpool(
                    backup_switch_config,
                    session,
                    operator=user.username,
                    switch_id=switch_id,
                    keys=master_keys,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/config-backups")
    async def config_backups(request: Request, switch_id: int | None = None,
                             limit: int = 50, offset: int = 0,
                             sort: str | None = None, order: str | None = None):
        """配置备份分页（2026-11-23）。**响应从裸数组改为 `{items,total}`**。

        以前默认 `limit=50` 且界面不传参，一台的备份超 50 份会静默截断，
        而且连「可能还有」的提示都没有。
        """
        applied = max(1, min(int(limit), 500))
        skip = max(0, int(offset))
        with Session(engine) as session:
            _session_user(session, request)
            items, total = list_config_backups(
                session, switch_id, limit=applied, offset=skip,
                sort=sort, order=order, with_total=True)
        return {"code": 0, "message": "ok", "data": {
            "items": items, "total": total, "limit": applied, "offset": skip}}

    @app.get("/api/v1/config-backups/{backup_id}")
    async def config_backup(backup_id: int, request: Request):
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": get_config_backup(session, backup_id)}

    @app.post("/api/v1/port-roles/mark-access-users")
    async def mark_access_users(request: Request):
        """不传 `switch_id` / `switch_ids` 就是全网，传了就只动点名的（V7 §5.2.1）。"""
        body = parse_optional_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            data = mark_access_ports_user(
                session,
                operator=user.username,
                now=clock(),
                ip_source=request.client.host if request.client else None,
                switch_id=body.get("switch_id"),
                switch_ids=body.get("switch_ids"),
            )
            session.commit()
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/port-roles/orient-links")
    async def orient_links(request: Request):
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            data = mark_clear_link_roles(
                session,
                operator=user.username,
                now=clock(),
                ip_source=request.client.host if request.client else None,
            )
            session.commit()
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches/{switch_id}/port-roles")
    async def change_port_roles(switch_id: int, request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            data = set_port_roles(
                session,
                operator=user.username,
                switch_id=switch_id,
                items=body.get("ports") or [],
                now=clock(),
                ip_source=request.client.host if request.client else None,
            )
            session.commit()
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches/{switch_id}/ports")
    async def add_port(switch_id: int, request: Request):
        body = parse_json(await request.body())
        # 2026-11-05 B4（L-03）：`int(None)` / `int("abc")` 直接 500。
        # 前端 addPort 死代码已删，但接口本身仍须对畸形输入回 400。
        try:
            port_ifindex = int(body.get("port_ifindex"))
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "port") from exc
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            data = set_port_role(
                session,
                operator=user.username,
                switch_id=switch_id,
                port_ifindex=port_ifindex,
                port_name=body.get("port_name") or "",
                role=body.get("role") or "",
                now=clock(),
                ip_source=request.client.host if request.client else None,
            )
            session.commit()
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/switches/{switch_id}/collect-pause")
    async def collect_pause(switch_id: int, request: Request):
        """人工停采 / 恢复采集（V7 §10.1、§26.4）。**唯一的跨轮开关，只能人工操作。**

        请求体 `{"paused": true|false, "note": "…"}`。**`paused` 必须是布尔**：
        缺省、`"true"`、`1` 一律 `400`——把「没说」当成「停采」会让一台设备
        在没有人为它做决定的情况下退出采集，而且没有任何地方记着是谁停的。
        """
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = user_from_session(session, bearer(request.headers), master_raw, clock())
            data = set_collect_pause(
                session,
                operator=user.username,
                switch_id=switch_id,
                paused=body.get("paused"),
                note=body.get("note"),
                now=clock(),
                ip_source=request.client.host if request.client else None,
            )
            session.commit()
        return {"code": 0, "message": "ok", "data": data}


    # ---- 告警外发通道（V7 §二十七）。本阶段 API-only，没有界面。----
    #
    # 四个端点都要求会话登录；写操作写审计。**列表永不返回明文或密文**，
    # `url_host` 也只到 `scheme://host:port`——path 与查询串常带 token。

    @app.get("/api/v1/alert-channels")
    async def alert_channel_list(request: Request):
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok",
                    "data": list_channels(session, master_keys)}

    @app.post("/api/v1/alert-channels")
    async def alert_channel_create(request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = create_channel(
                    session, operator=user.username, body=body, keys=master_keys,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.put("/api/v1/alert-channels/{channel_id}")
    async def alert_channel_update(channel_id: int, request: Request):
        """只改 `name` / `enabled`。**不允许改 config**（§27.7）：
        换 URL 或换口令等于重新建一条，要重新走一次审计留痕。
        """
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = update_channel(
                    session, operator=user.username, channel_id=channel_id,
                    body=body, keys=master_keys, now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/alert-channels/{channel_id}/test")
    async def alert_channel_test(channel_id: int, request: Request):
        """用**库里那份配置**试发一条（§27.6，SolarWinds Simulate 的语义）。

        整段放线程池：最坏 3 次 × 3 秒超时 + 两次 5 秒间隔 ≈ 19 秒，
        跑在事件循环上会把整个服务卡住（同 probe-mac-source 的理由）。
        请求体只收一个 `note`，**没有任何配置字段**——试的是已保存的那一份。
        """
        body = parse_optional_json(await request.body())
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = await run_in_threadpool(
                    test_channel,
                    session, operator=user.username, channel_id=channel_id,
                    keys=master_keys, now=clock(),
                    ip_source=request.client.host if request.client else None,
                    note=body.get("note") if isinstance(body, dict) else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    # ---- 设备状态看板（V7 §二十六）。总开关关掉一律 404，**不是空数组**——
    # 空数组会被前端读成「全网没有交换机」，那是比 404 更糟的假结论（§26.8）。----

    def status_guard():
        if not dashboard_enabled():
            raise ApiError(404, "status_disabled")

    def _switch_exists(session, switch_id: int) -> None:
        from netpulse.models import Switch

        if session.get(Switch, switch_id) is None:
            raise ApiError(404, "switch")

    @app.get("/api/v1/status/switches")
    async def status_switches(request: Request, include_inactive: int = 0):
        status_guard()
        with Session(engine) as session:
            _session_user(session, request)
            data = list_status(session, now=clock(),
                               period_sec=configured_period(replicas),
                               include_inactive=bool(include_inactive))
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/status/switches/{switch_id}")
    async def status_switch_detail(switch_id: int, request: Request,
                                   offset_min: int = 0):
        """`offset_min` = 浏览器与 UTC 的分钟差，只给不可达时段分布的钟点轴用（§26.7）。

        界面必须传：桶存的是 UTC，不传就按 UTC 聚合，东八区的「晚 8 点关机」会画在
        「中午 12 点」那一格。缺省 0 是给脚本与旧调用方的，不是给页面用的。
        """
        status_guard()
        with Session(engine) as session:
            _session_user(session, request)
            data = switch_detail(session, switch_id, now=clock(),
                                 period_sec=configured_period(replicas))
            if data is None:
                raise ApiError(404, "switch")
            data["unreachable_hours"] = unreachable_hour_histogram(
                session, switch_id, offset_min=max(-840, min(840, offset_min)))
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/status/switches/{switch_id}/series")
    async def status_switch_series(switch_id: int, request: Request,
                                   granularity: str = "5m",
                                   from_at: str | None = None, to: str | None = None):
        """曲线桶数组（§26.7）。`from_at` / `to` 是 ISO 时间；缺省给最近 24 小时。

        两端一律归一成 aware UTC 再比较（`time_window`）——原来一端无时区、一端带 `Z`
        时 `end <= start` 会抛 `TypeError`，调用方拿到的是 500 而不是 400。
        """
        status_guard()
        start, end = time_window(from_at, to, now=clock())
        with Session(engine) as session:
            _session_user(session, request)
            _switch_exists(session, switch_id)
            data = status_series(session, switch_id, granularity=granularity,
                                 from_at=start, to=end)
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/status/switches/{switch_id}/probe")
    async def status_switch_probe(switch_id: int, request: Request):
        """单台手动刷新：只做门控、只更新最新态。**不写历史桶、不结算 MAC**（§26.2）。

        **必须放线程池**：门控与负载读内部用 `asyncio.run` 驱动 PySNMP，而 `status_probe`
        的两个入口都是同步函数——跑在事件循环上直接抛
        `RuntimeError: asyncio.run() cannot be called from a running event loop`，
        点一次「刷新」就是一个 500。和 `probe_mac_source` 同一处理。
        """
        status_guard()
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = await run_in_threadpool(
                    probe_switch_status,
                    session, operator=user.username, switch_id=switch_id,
                    keys=app.state.keys,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/status/refresh")
    async def status_refresh(request: Request):
        """整网刷新：**催一轮**，不并行跑轮（2026-11-03 起）。

        旧行为是投一条与 beat 并行的采集轮（`ManualCollector`）。现在采集是
        单入口（beat 看门狗 + 锚定排程）：这个按钮只置催采标志，
        **当前轮结算后立即投下一轮**（间隔 0，一次），点几次也只算一次。
        """
        status_guard()
        with Session(engine) as session:
            user = _session_user(session, request)
            data = _request_urge(session, user, request)
            session.commit()
        return JSONResponse(status_code=202, content={
            "code": 0, "message": "已请求，当前轮结束后立即开始", "data": data})

    @app.post("/api/v1/switches/{switch_id}/deactivate")
    async def retire(switch_id: int, request: Request):
        body = parse_optional_json(await request.body())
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
                    n=_int_or_400(body, "n"),
                    period_sec=_int_or_400(body, "period_sec"),
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/wizard/period")
    async def wizard_period(request: Request):
        """当前采集周期 `P`。**只读**。"""
        with Session(engine) as session:
            _session_user(session, request)
        return {"code": 0, "message": "ok", "data": period_state(replicas)}

    @app.post("/api/v1/wizard/period")
    async def wizard_confirm_period(request: Request):
        """写采集周期 `P`。**`confirm=true` 才写**（与副本数同一条纪律）。"""
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = confirm_period(
                    session,
                    replicas,
                    operator=user.username,
                    period_sec=_int_or_400(body, "period_sec"),
                    confirm=body.get("confirm") is True,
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
        return await _external_write(request, raw, "POST", create_whitelist, mac=None,
                                     scope="whitelist:write")

    @app.put("/api/v1/external/whitelists/{mac}/status")
    async def white_status(mac: str, request: Request):
        raw = await request.body()
        return await _external_write(request, raw, "PUT", set_whitelist_status, mac=mac,
                                     scope="whitelist:write")

    @app.get("/api/v1/external/devices/{mac}")
    async def read_device(mac: str, request: Request):
        now = clock()
        with Session(engine) as session:
            client, secret, scopes = principal_from_token(
                session, bearer(request.headers), master_keys, now)
            verify_hmac(secret, "GET", request.url.path, request.headers, b"", now, nonce, client.id)
            # 先验签（你是谁），再判 scope（你能干什么）。
            require_scope(scopes, "device:read")
            payload = device_view(session, mac)
            session.commit()
        return JSONResponse(payload)

    @app.post("/api/v1/external/ops/trap-target:dry-run")
    async def trap_target_dry_run(request: Request):
        """trap destination 只读走查（B3，§21.6.4）。

        **会连设备**（SSH 只读三份原文），所以放线程池；每台一条 SSH、先比 sysname。
        `CONFIG_PUSH_ENABLED` 缺省关，关着返回 `409 config_push_disabled`。
        **本端点不写设备、不写 `switch_ports`**；逐台结果进 `api_idempotency.response_body`
        与 `audit_logs`。
        """
        raw = await request.body()
        now = clock()
        with Session(engine) as session:
            client, secret, scopes = principal_from_token(
                session, bearer(request.headers), master_keys, now)
            verify_hmac(secret, "POST", request.url.path, request.headers, raw, now, nonce, client.id)
            # 先验签（你是谁），再判 scope（你能干什么）。
            require_scope(scopes, "ops:trap-target")
            body = parse_json(raw)
            client_id = client.id
            client_name = client.client_name
        from netpulse import config_push

        data = await run_in_threadpool(
            config_push.dry_run,
            engine,
            client_id=client_id,
            client_name=client_name,
            ticket_id=body.get("ticket_id"),
            switch_ids=body.get("switch_ids"),
            address=body.get("target_address"),
            user=body.get("security_name"),
            keys=master_keys,
            now=now,
            ip_source=request.client.host if request.client else None,
            # B 例外通道（2026-11-07 拍板）：外部端点与会话端点同口径——可选选包
            # + 显式风险确认。缺省仍是 trap-target；需要确认的包不带
            # `risk_confirmed` 会被 400，确认位进指纹 / 票据 / 审计。
            pack_id=body.get("pack") or "trap-target",
            risk_confirmed=body.get("risk_confirmed") is True,
        )
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/external/ops/trap-target:apply")
    async def trap_target_apply_endpoint(request: Request):
        """按 dry-run 票据下发 trap destination（B3，§21.6.4/§21.6.5）。

        **只做票据状态迁移与入队**（`planned → applying`），SSH 在 `ops` worker 的
        `netpulse.trap_target_apply` 里跑。必须带 `confirm: true` 与 `dry_run_digest`；
        同一票据重复 apply 返回已有结果，不会重复写设备。
        """
        raw = await request.body()
        now = clock()
        with Session(engine) as session:
            client, secret, scopes = principal_from_token(
                session, bearer(request.headers), master_keys, now)
            verify_hmac(secret, "POST", request.url.path, request.headers, raw, now, nonce, client.id)
            require_scope(scopes, "ops:trap-target")
            body = parse_json(raw)
            client_id = client.id
            client_name = client.client_name
        from netpulse import config_push

        data = config_push.request_apply(
            engine,
            client_id=client_id,
            client_name=client_name,
            ticket_id=body.get("ticket_id"),
            digest=body.get("dry_run_digest"),
            confirm=body.get("confirm") is True,
            now=now,
            ip_source=request.client.host if request.client else None,
        )
        return JSONResponse(status_code=202, content={
            "code": 0, "message": "accepted", "data": data})

    async def _external_write(request: Request, raw: bytes, method: str, fn, mac: str | None,
                              scope: str):
        now = clock()
        path = request.url.path
        with Session(engine) as session:
            client, secret, scopes = principal_from_token(
                session, bearer(request.headers), master_keys, now)
            verify_hmac(secret, method, path, request.headers, raw, now, nonce, client.id)
            # 先验签（你是谁），再判 scope（你能干什么）。漏掉一处的后果是
            # 「有 Token 就能写」，而 Token 是发给外部系统的。
            require_scope(scopes, scope)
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

    @app.get("/api/v1/switches/{switch_id}/port-panel")
    async def port_panel(switch_id: int, request: Request):
        """端口面板的布局契约（V7 §二十五）。**只读**：现查库，不连设备、不改库。

        不复用 `/ports`：那个接口的形状服务端口角色表格（含 `suggestion` 等交互
        字段），面板要的是「布局 + 压缩后的格子」，两套形状混在一起会让两边都
        改不动（§25.5）。`period_sec` 与 `/collect/freshness` 取同一个 `P`，
        否则同一条横幅和面板的 `stale` 会说两种话。
        """
        with Session(engine) as session:
            _session_user(session, request)
            data = build_port_panel(
                session, switch_id, now=clock(), period_sec=configured_period(replicas),
            )
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/whitelists")
    async def whites(request: Request, limit: int | None = None):
        """全量列表 + `limit` 覆盖值。

        `limit` 只做**向下**限制（1..`WHITELIST_LIST_LIMIT`），不能借参数把
        上限抬上去；传 0 或负数夹到 1，传超上限夹到上限。前端固定传上限值，
        这样「取回条数 == 上限」就是「可能还有更多」的可靠信号。
        """
        if limit is None:
            room = WHITELIST_LIST_LIMIT
        else:
            room = max(1, min(limit, WHITELIST_LIST_LIMIT))
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": list_whitelists(session, limit=room)}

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

    @app.patch("/api/v1/whitelists/{mac}")
    async def manual_white_update(mac: str, request: Request):
        """补白名单的资产属性（型号 / 位置 / 资产编码 / 备注）。

        PATCH 语义：只改请求里出现的键。`mac_address`、`bind_type`、`status`
        等一律 `400`（见 `services.update_manual_whitelist` 的说明）。
        """
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = update_manual_whitelist(
                    session,
                    operator=user.username,
                    mac=mac,
                    body=body,
                    now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/devices")
    async def devices(request: Request, limit: int = 200, offset: int = 0,
                      sort: str | None = None, order: str | None = None,
                      query: str | None = None, status: str | None = None,
                      switch_id: int | None = None):
        """终端台账分页（2026-11-23 列表口径统一）。

        响应从裸数组改为 `{items,total}`（与审计/trap 同形）。`total` 是**过滤后的
        全集条数**；`sort` 只接受服务端白名单里的列，非法值 400——悄悄回落会让
        表头箭头指着一列、数据其实按另一列排。
        """
        applied = max(1, min(int(limit), 500))
        skip = max(0, int(offset))
        with Session(engine) as session:
            _session_user(session, request)
            items, total = page_devices(
                session, limit=applied, offset=skip, sort=sort, order=order,
                query=query, status=status, switch_id=switch_id)
        return {"code": 0, "message": "ok", "data": {
            "items": items, "total": total, "limit": applied, "offset": skip}}

    @app.get("/api/v1/events")
    async def events(request: Request, limit: int = 200, offset: int = 0,
                     sort: str | None = None, order: str | None = None,
                     event_type: str | None = None, severity: str | None = None,
                     query: str | None = None, switch_id: int | None = None,
                     located: bool | None = None,
                     since: str | None = None, until: str | None = None):
        """告警分页（2026-11-23）。响应与 `devices` 同形 `{items,total}`。

        **`since` / `until`（UTC 串）强烈建议带上**：现场这张表 847 万行且无保留期，
        全表 `COUNT(*)` 实测约 10 秒；界面默认最近 24 小时。

        `located=1` 只返回 `switch_id` 非空的行（界面默认），`located=0` 只返回未定位的
        那批（`uplink_only` / `multi_port_same_switch`），不带则不过滤。
        """
        applied = max(1, min(int(limit), 500))
        skip = max(0, int(offset))
        start = parse_moment(since, clock()) if since else None
        end = parse_moment(until, clock()) if until else None
        if start is not None and end is not None and end < start:
            raise ApiError(400, "time_range")
        with Session(engine) as session:
            _session_user(session, request)
            items, total = page_events(
                session, limit=applied, offset=skip, sort=sort, order=order,
                event_type=event_type, severity=severity, query=query,
                switch_id=switch_id, located=located, since=start, until=end)
            # 交换机名/IP 在端点层补，与 trap 事件端点（httpapi_protected 同款）
            # 同构：query 保持纯模型查询，派生字段归序列化。
            # 查不到（设备已删、switch_id 为 NULL）就给 None，**不许藏行**。
            switches = switch_brief_map(
                session, [item["switch_id"] for item in items])
            for item in items:
                info = switches.get(item["switch_id"]) if item["switch_id"] else None
                item["switch_name"] = info["name"] if info else None
                item["switch_ip"] = info["ip_address"] if info else None
        return {"code": 0, "message": "ok", "data": {
            "items": items, "total": total, "limit": applied, "offset": skip}}

    @app.get("/api/v1/audit-logs")
    async def audits(request: Request, actor_kind: str | None = None,
                     action: str | None = None, target_type: str | None = None,
                     since: str | None = None, until: str | None = None,
                     sort: str | None = None, order: str | None = None,
                     limit: int = 50, offset: int = 0):
        """审计日志分页。`total` 是过滤后的全集条数，不是这一页。

        `actor_kind` = `manual` / `system` / `cli` / `client`，按 `username`
        前缀分类（V7 §8.8）。时间串按 UTC 解释，格式错给 400（`parse_moment`）。
        """
        now = clock()
        start = parse_moment(since, now) if since else None
        end = parse_moment(until, now) if until else None
        if start is not None and end is not None and end < start:
            raise ApiError(400, "time_range")
        with Session(engine) as session:
            _session_user(session, request)
            items, total = list_audits(
                session, limit=limit, offset=offset, actor_kind=actor_kind,
                action=action, target_type=target_type, since=start, until=end,
                sort=sort, order=order,
            )
        return {"code": 0, "message": "ok", "data": {
            "items": items, "total": total,
            # 钳位与 `services.AUDIT_MAX_LIMIT` 同源（2026-11-23 放到 500）。
            # **两处各钳一次**，只改一处就会表现为「选了 500 只回 200」。
            "limit": max(1, min(int(limit), AUDIT_MAX_LIMIT)), "offset": max(0, int(offset)),
        }}

    @app.get("/api/v1/policies")
    async def policies(request: Request):
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": list_policies(session)}

    @app.post("/api/v1/policies")
    async def add_policy(request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = create_policy(
                    session, operator=user.username, body=body, now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.put("/api/v1/policies/{policy_id}")
    async def edit_policy(policy_id: int, request: Request):
        """只改动作参数。作用域字段一律 `400`，见 `update_policy` 与 V7 §5.2.1。"""
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = update_policy(
                    session, policy_id, operator=user.username, body=body, now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/api-clients")
    async def api_clients(request: Request):
        """外部调用方列表。**只给数量，永不回 token / secret。**"""
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": list_api_clients(session)}

    @app.post("/api/v1/api-clients")
    async def add_api_client(request: Request):
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = create_api_client(
                    session, operator=user.username, body=body, now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/api-clients/{client_id}/tokens")
    async def add_api_token(client_id: int, request: Request):
        """签发 Token。**明文只回一次**：库里只有哈希与加密后的签名密钥。"""
        body = parse_json(await request.body())
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = issue_api_token(
                    session, client_id, operator=user.username, body=body, now=clock(),
                    keys=master_keys,
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/collect/freshness")
    async def collect_freshness(request: Request):
        """采集新鲜度，给页头横幅用。**只读**：不连设备、不改库。

        ⚠ 不能用 `collect_stale` 事件代替这条：那个判断只在**跑采集的时候**执行，
        采集一旦停摆，它自己永远不会被触发，库里最后一条就停在停摆前那一轮。
        实测（2026-10-27）：采集停了 18 小时，页面上没有任何迹象，`stale_collect_events`
        一条都没新增。横幅必须独立地问「距离上次成功采集过了多久」。
        """
        with Session(engine) as session:
            _session_user(session, request)
            params = period_state(replicas)
            data = freshness(session, clock(), period_sec=params["period_sec"],
                             params_source=params["source"])
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/collect/round")
    async def start_collect_round(request: Request):
        """请求立即采集（催一轮）。**202 = 已请求，不是已开始**。

        不写 `COLLECT_REPLICAS`、不注册 beat、不改端口、不下发阻断。
        是否真的阻断仍由执行端在下一轮判定时决定（§5.6）。
        """
        with Session(engine) as session:
            user = _session_user(session, request)
            data = _request_urge(session, user, request)
            session.commit()
        return JSONResponse(status_code=202, content={
            "code": 0, "message": "已请求，当前轮结束后立即开始", "data": data})

    @app.get("/api/v1/collect/round")
    async def collect_round_status(request: Request):
        """锚定排程的只读快照：下一轮什么时候跑 / 有没有在跑 / 有没有催采。

        替代原来的「手工轮进度」。字段见 `collect_schedule.CollectScheduler.state()`；
        Redis 读不到时字段全为 null（不是 500）——这只影响展示，不影响采集。
        """
        with Session(engine) as session:
            _session_user(session, request)
        if _redis is None:
            return {"code": 0, "message": "ok", "data": None}
        from netpulse.collect_schedule import Scheduler

        return {"code": 0, "message": "ok", "data": Scheduler(_redis).state()}

    @app.get("/api/v1/task-runs")
    async def task_runs(request: Request, limit: int = 20):
        """最近 N 轮，新的在前。见 V7 §2.5.3。"""
        with Session(engine) as session:
            _session_user(session, request)
            return {"code": 0, "message": "ok", "data": recent_runs(session, limit)}

    @app.post("/api/v1/policies/{policy_id}/disable")
    async def stop_policy(policy_id: int, request: Request):
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = disable_policy(
                    session, policy_id, operator=user.username, now=clock(),
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/block-records")
    async def block_records(request: Request, released: bool | None = None,
                            switch_id: int | None = None,
                            operator_kind: str | None = None,
                            sort: str | None = None, order: str | None = None,
                            limit: int = 200, offset: int = 0):
        """阻断记录列表，新的在前。**只读**，不连设备也不改库。

        `released` 是库里的释放标记，**不是「端口现在是否还关着」**——那要看执行端的
        `block_effect`。`dry_run` 之后这里不会多出行（没写库），只有 `apply` 才写。
        `operator_kind` = `manual` / `system` / `cli` / `client`（V7 §8.8）。

        **响应形状 2026-11-23 起是 `{items,total}`**（原来裸数组）：不分页时只能
        靠「取回条数撞上限」猜截断，而 `total` 才是过滤后的全集条数。
        """
        with Session(engine) as session:
            _session_user(session, request)
            items, total = list_block_records(
                session, released=released, switch_id=switch_id,
                operator_kind=operator_kind, limit=limit, offset=offset,
                sort=sort, order=order, with_total=True,
            )
        return {"code": 0, "message": "ok", "data": {
            "items": items, "total": total,
            "limit": max(1, min(int(limit), 1000)), "offset": max(0, int(offset)),
        }}

    @app.post("/api/v1/block-records/{record_id}/false-positive")
    async def flag_false_positive(record_id: int, request: Request):
        with Session(engine) as session:
            _session_user(session, request)
            try:
                data = mark_false_positive(session, record_id, now=clock())
                if not data.get("updated"):
                    raise ApiError(404, "block_record")
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/block-records/{record_id}/release")
    async def release_block(record_id: int, request: Request):
        """解除阻断：**服务端自己读设备现状**（计划 3-3，V7 §5.6 第 5 条）。

        请求体里**不再接受** `current_config`。以前收它是为了少开一次 SSH，
        代价是「调用方说恢复了就算恢复了」——库里的 `released=true` 与设备上的
        `shutdown` 可以并存，而运维只看库里那一行。现在原文只来自设备。

        读设备放线程池：`ConnectHandler` + `display current-configuration` 是秒级阻塞，
        跑在事件循环上会把整个服务卡住（与 `probe-mac-source` 同一个理由）。
        """
        body = parse_optional_json(await request.body())
        if body.get("current_config") is not None:
            raise ApiError(400, "current_config")
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                data = await run_in_threadpool(
                    run_release,
                    session,
                    record_id,
                    operator=user.username,
                    now=clock(),
                    mode_value=enforce_mode(),
                    keys=master_keys,
                    ip_source=request.client.host if request.client else None,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/wizard/replicas/current")
    async def wizard_current(request: Request):
        with Session(engine) as session:
            _session_user(session, request)
        return {"code": 0, "message": "ok", "data": replica_state(replicas)}

    # ------------------------------------------------------------------
    # 拓扑（V7 §二十四，2026-10-28）。**只读**：不连设备、不写库。
    # 不进 §8.3 对外清单——走会话鉴权，与 §8.7 的口径一致。
    # ------------------------------------------------------------------

    @app.get("/api/v1/topology")
    async def topology(request: Request, root: int, hops: int = 3):
        """以 `root` 为根推子图。

        `hops` **夹紧不报错**（见 `topology_service.clamp_hops`）：它决定画多少，
        不是业务字段。`root` 不在册则 404 ——**空图会被读成「拓扑坏了」**，
        和「这台没有邻居」混在一起就没法排查了。
        """
        from netpulse.topology_service import load

        with Session(engine) as session:
            _session_user(session, request)
            data = load(session, root, hops, clock())
            # 校准基线叠加发生在 HTTP 层：`build()`/`load()` 保持纯函数（测试不连库），
            # 而基线是库里的业务事实。空基线时 payload 原样返回，不带 `layout` 块。
            from netpulse.topology_layout import overlay_layout

            data = overlay_layout(session, data)
        return {"code": 0, "message": "ok", "data": data}

    @app.get("/api/v1/topology/schema")
    async def topology_schema(request: Request):
        """契约字段表。前端没有构建、没有类型检查，**字段名靠约定对齐**——
        对不上时页面只会静默少显示。给一份可读的表，至少有个地方能查。"""
        from netpulse.topology_schema import schema_doc

        with Session(engine) as session:
            _session_user(session, request)
        return {"code": 0, "message": "ok", "data": schema_doc()}

    @app.get("/api/v1/topology/export.vsdx")
    async def topology_export_vsdx(request: Request, root: int, hops: int = 3):
        """导出 `.vsdx` 文件流。

        **本仓库第一条文件流路由**（此前 56 条路由里 `Content-Disposition` /
        `StreamingResponse` / `FileResponse` 零命中）。用 `Response` 直出字节而不是
        `FileResponse`：vsdx 渲染本来就在内存里出字节（`topology_export.render`），
        落一次临时盘再读回来只是多一次失败点。

        渲染放线程池：`vsdx` 是同步阻塞的（zip 解包、XML 拼装、落盘），
        跑在事件循环上会把整个服务卡住——与 `probe-mac-source`、`release` 同一个理由。
        """
        from fastapi.responses import Response

        from netpulse.topology_export import export_filename, render
        from netpulse.topology_layout import overlay_layout
        from netpulse.topology_service import load

        with Session(engine) as session:
            _session_user(session, request)
            data = overlay_layout(session, load(session, root, hops, clock()))
        body = await run_in_threadpool(render, data)
        return Response(
            content=body,
            media_type="application/vnd.ms-visio.drawing",
            headers={
                "Content-Disposition": f'attachment; filename="{export_filename(data["root"], data["hops"])}"',
                # 导出的是「这一刻的推导结果」，**不能被中间层缓存**：
                # 换根/换跳数都走同一个 URL 形态，缓存住就会拿到别人那张图。
                "Cache-Control": "no-store",
            },
        )

    # ------------------------------------------------------------------
    # 拓扑版面校准基线（V7 §24.2 修订，2026-10-30）。**写库**，走会话鉴权。
    # 上传收原始字节而不是 multipart：本仓库没有 multipart 先例，
    # 原始 body + 自查大小/魔数最贴现有惯例（外部接口的 HMAC 验签也是这么收的）。
    # ------------------------------------------------------------------

    @app.get("/api/v1/topology/layout")
    async def topology_layout_get(request: Request):
        """当前校准基线的概要。空基线返回 `count=0`，不是 404——
        「还没校准」是正常状态，不是错误。"""
        from netpulse.topology_layout import layout_summary

        with Session(engine) as session:
            _session_user(session, request)
            data = layout_summary(session)
        return {"code": 0, "message": "ok", "data": data}

    @app.post("/api/v1/topology/layout")
    async def topology_layout_upload(request: Request):
        """上传人工整理过的 `.vsdx` → 解析 → 整份替换基线 → 审计。

        **整份替换而不是增量合并**：上传的文件代表整张版面，半份基线会让没在文件里的
        台回到算法位置，与「我整理过的图」这个直觉不符。清空要走 DELETE。

        **解析不出节点时 400 且不动既有基线**（`LayoutFileError`）——
        「读不出」与「用户想清空」必须分开，否则一次格式兼容问题就把校准成果抹掉了。
        """
        from netpulse.topology_layout import match_upload, replace_topology_layout
        from netpulse.topology_layout_io import LayoutFileError, parse_layout_vsdx

        raw = await request.body()
        user = None
        with Session(engine) as session:
            user = _session_user(session, request)
            try:
                entries = await run_in_threadpool(parse_layout_vsdx, raw)
            except LayoutFileError as error:
                raise ApiError(400, f"layout_file: {error}") from error
            outcome = match_upload(session, entries=entries)
            if not outcome["positions"]:
                # 一台都对不上：**不写库**（空基线等于清空，而清空是 DELETE 的语义）。
                raise ApiError(
                    400, "layout_unmatched",
                    {"unmatched": outcome["unmatched"][:20]},
                )
            data = replace_topology_layout(
                session,
                operator=user.username,
                positions=outcome["positions"],
                now=clock(),
                ip_source=request.client.host if request.client else None,
            )
            session.commit()
        return {
            "code": 0,
            "message": "ok",
            "data": {
                "saved": data["saved"],
                "cleared": data["cleared"],
                "unmatched": outcome["unmatched"],
                "ignored": outcome["ignored"],
            },
        }

    @app.delete("/api/v1/topology/layout")
    async def topology_layout_clear(request: Request):
        """清除校准基线（回到算法布局）+ 审计。"""
        from netpulse.topology_layout import clear_topology_layout

        with Session(engine) as session:
            user = _session_user(session, request)
            data = clear_topology_layout(
                session,
                operator=user.username,
                now=clock(),
                ip_source=request.client.host if request.client else None,
            )
            session.commit()
        return {"code": 0, "message": "ok", "data": data}

    if static_dir:
        from pathlib import Path

        from fastapi.responses import HTMLResponse
        from fastapi.staticfiles import StaticFiles

        _root = Path(static_dir)
        # **首页把 app.js / app.css 的引用改写成带文件时间戳的 URL**（2026-10-26）。
        #
        # 起因：给白名单加了「IP 地址」列之后，用户刷新页面仍然看不到——服务端是
        # 对的（`curl` 拿到的 index.html 里就有这一列），问题在浏览器那一侧。
        # `no-cache` 只保证「每次请求都回源校验」，**不保证「会去请求」**：
        # 已经打开的标签页、前进/后退、恢复会话都不会重发请求，页面上跑的仍是
        # 几小时前的 app.js，而模板引用的是新的属性名，两代文件配在一起就是
        # 「列没出现」或者「整块列表空白」，且控制台未必报错。
        #
        # 带时间戳的 URL 把「要不要拿新的」变成 URL 的一部分：文件一改版本串就变，
        # 浏览器手里没有这个新 URL 的副本，怎么打开都是新的。只改写这**两个**文件
        # ——`vendor/` 下是锁定版本，不该跟着变（见下面的缓存策略）。
        @app.get("/", include_in_schema=False)
        @app.get("/index.html", include_in_schema=False)
        async def _ui_index():
            html = (_root / "index.html").read_text(encoding="utf-8")
            for asset in ("app.css", "app.js"):
                stamp = int((_root / asset).stat().st_mtime)
                html = html.replace(f'"/{asset}"', f'"/{asset}?v={stamp}"')
            return HTMLResponse(html)

        # 应用自己的三个文件**必须每次回源校验**，vendor/ 则可以长缓存。
        #
        # 为什么：这是个没有构建步骤的原生页面，index.html 与 app.js 是分开请求的，
        # 两者之间靠全局属性名约定（app.js 暴露 filteredSwitches / openRebind，
        # index.html 里的模板引用它们）。一旦浏览器拿**旧的 app.js 配新的 index.html**，
        # 模板引用的属性不存在，整个 section 渲染失败——表现是「列表不见了」，
        # 但控制台未必有刺眼的报错，很容易被当成后端挂了去查后端。
        #
        # StaticFiles 默认只发 ETag / Last-Modified，不发 Cache-Control，浏览器就按
        # 「距上次修改时间的 10%」启发式决定缓存多久。对一个上午刚改过的文件，
        # 那个值可以长到几十分钟，足够让开发期反复看到旧页面。
        #
        # no-cache 不是「不缓存」，是「每次都要问一次」；ETag 还在，正常回源返回 304，
        # 代价只有一次条件请求。vendor/ 下的 vue / element-plus 是锁定版本、永远不变，
        # 让它们长缓存才是划算的。
        # 缓存策略已上移到 create_app 顶层的 `_security_policy`：
        # 老的 `_static_cache_policy` 只在 static_dir 存在时注册，API-only 部署会漏。
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="ui")

    return app
