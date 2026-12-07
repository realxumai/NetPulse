"""新增端点的统一鉴权 router（2026-11-05 B2-5，H-11）。

**为什么不改现有 70 条路由**：它们逐条手写 `user_from_session(...)`，全部有校验，
一次性迁移面大、风险中，列 P3。本期只立一条纪律：**此后新增的端点必须挂在
`protected` 上**，由 `test_asgi_smoke.py` 的路径基线 ratchet 钉住——新增一个
没挂鉴权的 `/api/v1/` 路由，测试立刻红。

`require_session` 从 `request.app.state` 取 engine / 主密钥 / 时钟，不复制
`create_app` 的闭包参数，避免再出现「两处真相不同步」的静默失效。
"""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from netpulse.auth import bearer, user_from_session


def require_session(request: Request) -> str:
    """校验 Bearer 会话并返回用户名；未登录 / 已撤销 / 过期一律 401。"""
    state = request.app.state
    with Session(state.engine) as session:
        return user_from_session(
            session, bearer(request.headers), state.master_raw, state.clock()
        ).username


#: 新端点一律 `@protected.get/post/...`，不要再手写 `user_from_session`。
protected = APIRouter(dependencies=[Depends(require_session)])


#: 能力页归因每台最多保留的历史备份份数（§30.28 D1）。归因只需判断「历史里
#: 是否有一份具备过」，留最近 5 份足够，不必无界读入全部历史正文。
_HISTORICAL_KEEP = 5


def _append_historical(historical: dict, backup) -> None:
    """把一份历史备份正文挂到对应 switch_id，**每台最多保留 `_HISTORICAL_KEEP` 份**。"""
    bucket = historical.setdefault(backup.switch_id, [])
    if len(bucket) < _HISTORICAL_KEEP:
        bucket.append(backup.content)


# —— trap 事件（第 30 张表，2026-11-06）——
#
# 这两个端点**挂在这里而不是 `create_app` 里的 `@app.get`**：按本模块开头的纪律，
# 新增端点走统一鉴权。它们需要的 engine / Redis / 时钟全在 `app.state` 上，
# 所以不需要 `create_app` 的闭包参数；序列化与查询复用 `httpapi` 里那两个 helper
# （函数内 import，避开「httpapi → httpapi_protected → httpapi」的循环）。


@protected.get("/api/v1/trap/events")
async def trap_event_list(request: Request, limit: int = 15, offset: int = 0,
                          source_ip: str | None = None,
                          switch_id: int | None = None,
                          port_ifindex: int | None = None,
                          event_type: str | None = None,
                          outcome: str | None = None,
                          include_suppressed: bool = False,
                          since: str | None = None,
                          until: str | None = None,
                          sort: str | None = None,
                          order: str | None = None):
    """收到过的 trap，新的在前。**只读**：不连设备、不催采集、不改库。

    `include_suppressed` 缺省为假时**不返回被我们主动挡掉的结局**
    （上行口 / 去抖 / 近采 / 自激 / 队列满），但它们仍在库里——
    「收到了但被我挡了」与「设备没发」必须分得开。

    `undecoded` / `ifindex_mismatch` / `misconfigured_mibs` **不会被折叠**：
    那是故障证据，比事件本身更值得看。

    `total` 是**过滤后的全集条数**（先计数再切页）。界面拿它算页数，
    不要用 `len(items)` 代替——那只是这一页。
    """
    from netpulse import trap_events
    from netpulse.db import utcnow
    from netpulse.httpapi import parse_moment, switch_brief_map, trap_event_json

    since_at = parse_moment(since, utcnow()) if since else None
    until_at = parse_moment(until, utcnow()) if until else None
    state = request.app.state
    with Session(state.engine) as session:
        rows, total = trap_events.query(
            session, limit=limit, offset=offset,
            source_ip=source_ip, switch_id=switch_id,
            port_ifindex=port_ifindex, event_type=event_type,
            outcome=outcome, include_suppressed=include_suppressed,
            since=since_at, until=until_at, sort=sort, order=order,
        )
        switches = switch_brief_map(session, [row.switch_id for row in rows])
    return {"code": 0, "message": "ok", "data": {
        "items": [trap_event_json(row, switches) for row in rows],
        "total": total,
        "limit": max(1, min(int(limit), 500)),
        "offset": max(0, int(offset)),
    }}


@protected.get("/api/v1/trap/stats")
async def trap_stats_view(request: Request, hours: int = 24):
    """接收端健康度 + 库内结局分布。

    **`published` 为 null 表示「listener 从未上报」，不是「收到 0 条」。**
    两者在排障上处置相反（去查进程 vs 去查设备），所以不许把 null 折成 0。

    `published.published_at` 是快照时刻。**用它算陈旧**：
    `packets_seen=0` 且 `published_at` 很新 = 进程活着但一包没来；
    `published_at` 停在半小时前 = 进程大概率已经不在。
    """
    from datetime import timedelta

    from netpulse import trap_events
    from netpulse import trap_stats as trap_stats_store
    # `DEVICE_SIDE_SUPPRESSION` 在 `trap_throttle`，**不在 `trap_stats`**。
    # 2026-11-06 真库联调时这里写成了 `trap_stats_store.DEVICE_SIDE_SUPPRESSION`，
    # 直接 500（AttributeError）——而 401 掩盖了它，单测也没打到这个端点。
    # 现在由 `TrapEndpointShapeTests` 钉住。
    from netpulse import trap_throttle
    from netpulse.db import utcnow
    from netpulse.httpapi import last_trap_ingest

    window = max(1, min(int(hours), 24 * 30))
    since_at = utcnow() - timedelta(hours=window)
    state = request.app.state
    with Session(state.engine) as session:
        counts = trap_events.count_by_outcome(session, since=since_at)
        ingest = last_trap_ingest(session)
    return {"code": 0, "message": "ok", "data": {
        "published": trap_stats_store.read_published(state.redis),
        "counts": counts,
        "window_hours": window,
        "last_ingest": ingest,
        "device_side_suppression": trap_throttle.DEVICE_SIDE_SUPPRESSION,
    }}


# —— trap destination 下发（人机界面，2026-11-07 P3，V7 §21.6.4）——
#
# 外部路径 `/api/v1/external/ops/trap-target:*` 要 HMAC 签名 + `ops:trap-target`
# scope，而 `hmac_secret` 只发给机器调用方——**前端不该、也拿不到它**。所以人机
# 界面另开一套会话鉴权的入口，**判据 / 幂等 / 状态机一行不复制**，全部复用
# `config_push` 里那两个函数，只有「调用者是谁」从 Token 换成会话用户。
#
# 票据的 `client_id` 固定为一个内部 client（`ui-console`）：`api_idempotency.client_id`
# 是 NOT NULL 外键，人机界面没有 client 记录。**username 仍逐条写进 `audit_logs`**，
# 所以「是谁点的」不会因为共用 client_id 而丢——反过来，若把 username 塞进
# `client_name` 当 client 用，`api_clients` 会变成一张用户表，那是概念错位。
#
# **一次能选几台不在这里定**：`config_push.MAX_SWITCHES_PER_TICKET` 是拍板 5 的
# 落点（本期 = 1，只要求 `.27` 闭环，批量随下一阶段），本端点只做一次**带原因的
# 早退**——让人看到「为什么点不动」，而不是让 `dry_run` 抛一个没有下一步的 400。
# **绝不在此另立一个更大的数**：两处上限不同步，界面上会先放行再被拒。


UI_CLIENT_NAME = "ui-console"


def _ui_client_id(state, now) -> int:
    """取（必要时建）内部 client 的 id。**独立事务**，不与 dry-run 的长事务混一起。"""
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from netpulse.models import ApiClient

    with Session(state.engine) as session:
        row = session.scalars(
            select(ApiClient).where(ApiClient.client_name == UI_CLIENT_NAME)).first()
        if row is not None:
            return row.id
        client = ApiClient(client_name=UI_CLIENT_NAME, created_at=now)
        session.add(client)
        try:
            session.commit()
        except IntegrityError:
            # 并发首次调用：另一边刚插进去。**不吞掉、不建临时 client**，
            # 回滚后按名字重查——两边拿到同一个 id 才是对的。
            session.rollback()
            # §30.26：原用 `.one()`，并发首建时对方可能尚未提交，查不到就抛
            # `NoResultFound` → 6 个新增端点里随机 500。改 `.first()` + 明确的
            # 可重试错误；查不到不是「数据坏了」，别伪装成 500。
            from netpulse.errors import ApiError

            again = session.scalars(
                select(ApiClient).where(ApiClient.client_name == UI_CLIENT_NAME)).first()
            if again is None:
                raise ApiError(503, "client_init")
            return again.id
        return client.id


def _new_ticket_id() -> str:
    import uuid

    return "ui-" + uuid.uuid4().hex[:24]


@protected.post("/api/v1/ops/trap-target:dry-run")
async def trap_target_dry_run_ui(request: Request, username: str = Depends(require_session)):
    """只读走查（人机界面）。**会连设备读三份原文，不写设备、不改库里的端口表。**

    结果与外部路径**同一个形状**（`items[].state` = `planned` / `noop` / `refused`，
    外加 `dry_run_digest`），前端因此不需要两套渲染。
    """
    from starlette.concurrency import run_in_threadpool

    from netpulse import config_push
    from netpulse.auth import parse_optional_json
    from netpulse.errors import ApiError

    state = request.app.state
    now = state.clock()
    body = parse_optional_json(await request.body())
    ids = body.get("switch_ids")
    if not isinstance(ids, list) or not ids:
        raise ApiError(400, "switch_ids")
    if len(ids) > config_push.MAX_SWITCHES_PER_TICKET:
        # **拒绝而不是截断**：截断会让人以为「选中的都查过了」，而少查的那几台
        # 在界面上不会出现任何痕迹——正是本仓库反复吃亏的那类静默。
        raise ApiError(400, "too_many_switches", {
            "limit": config_push.MAX_SWITCHES_PER_TICKET, "got": len(ids),
            "next": ("本期一次只对一台设备下发（拍板 5）；批量下发随下一阶段开放。"
                     "先只勾一台，其余分批重复。")})
    ticket_id = body.get("ticket_id") or _new_ticket_id()
    client_id = _ui_client_id(state, now)

    data = await run_in_threadpool(
        config_push.dry_run,
        state.engine,
        client_id=client_id,
        client_name=username,
        ticket_id=ticket_id,
        switch_ids=ids,
        address=body.get("target_address"),
        user=body.get("security_name"),
        keys=state.keys,
        now=now,
        ip_source=request.client.host if request.client else None,
        # B 例外通道（2026-11-07 拍板）：可选选包 + 显式风险确认。
        # 缺省仍是 trap-target；需要确认的包不带 `risk_confirmed` 会被 400，
        # 确认记录进票据与审计，界面/调用方必须有意为之。
        pack_id=body.get("pack") or "trap-target",
        risk_confirmed=body.get("risk_confirmed") is True,
    )
    return {"code": 0, "message": "ok", "data": data}


@protected.post("/api/v1/ops/trap-target:apply")
async def trap_target_apply_ui(request: Request, username: str = Depends(require_session)):
    """按同一票据入队下发（人机界面）。

    **只做状态迁移与入队**，SSH 在 `ops` worker 里跑（`CONFIG_PUSH_ENABLED` 关着时
    这里直接 `409`，且不连设备）。重复 apply 同一票据返回已有结果，不会二次入队。
    """
    from fastapi.responses import JSONResponse
    from starlette.concurrency import run_in_threadpool

    from netpulse import config_push
    from netpulse.auth import parse_optional_json

    state = request.app.state
    now = state.clock()
    body = parse_optional_json(await request.body())
    client_id = _ui_client_id(state, now)
    data = await run_in_threadpool(
        config_push.request_apply,
        state.engine,
        client_id=client_id,
        client_name=username,
        ticket_id=body.get("ticket_id"),
        digest=body.get("dry_run_digest"),
        confirm=body.get("confirm") is True,
        now=now,
        ip_source=request.client.host if request.client else None,
    )
    return JSONResponse(status_code=202, content={
        "code": 0, "message": "accepted", "data": data})


@protected.get("/api/v1/ops/trap-target/tickets/{ticket_id}")
async def trap_target_ticket(request: Request, ticket_id: str,
                             username: str = Depends(require_session)):
    """读一张票的当前状态与逐台结果（前端轮询用）。

    **`result` 为 null 有两种含义**，界面必须分开说，不能都画成「没有结果」：
    票还没被 worker 接手（`op_state=applying` 且 `response_body` 还是 dry-run 的计划），
    或者票压根不存在（`404`）。
    """
    import json as _json

    from sqlalchemy import select

    from netpulse.db import iso
    from netpulse.errors import ApiError
    from netpulse.models import ApiIdempotency

    state = request.app.state
    client_id = _ui_client_id(state, state.clock())
    with Session(state.engine) as session:
        row = session.scalars(
            select(ApiIdempotency).where(
                ApiIdempotency.client_id == client_id,
                ApiIdempotency.idem_key == ticket_id)).first()
        if row is None:
            raise ApiError(404, "ticket")
        body = None
        if row.response_body:
            try:
                body = _json.loads(row.response_body)
            except ValueError:
                # 库里那一行坏了也要能读状态，**不许把 500 当成「票不存在」**。
                body = None
        data = {
            "ticket_id": ticket_id,
            "op_state": row.op_state,
            "response_status": row.response_status,
            "created_at": iso(row.created_at),
            "result": body,
        }
    return {"code": 0, "message": "ok", "data": data}


# —— 下发后的二次核对与保存启动配置（§30.16，2026-11-09）——
#
# 两个都是**下发之后**的独立动作，各自有闸门：
# - `:verify` 只读，连设备重读原文，按包的目标给出逐项核对；
# - `:save` 是一次真实的写（写 flash 启动配置），必须 `confirm:true`，
#   成功与否只认设备回显，审计无论成败都落。

@protected.post("/api/v1/ops/trap-target:verify")
async def trap_target_verify_ui(request: Request, username: str = Depends(require_session)):
    """按票据重读设备，核对「现在是不是这个样子」。**只读，不写设备。**"""
    from starlette.concurrency import run_in_threadpool

    from netpulse import config_push
    from netpulse.auth import parse_optional_json
    from netpulse.errors import ApiError

    state = request.app.state
    body = parse_optional_json(await request.body())
    ticket_id = body.get("ticket_id")
    if not isinstance(ticket_id, str) or not ticket_id.strip():
        raise ApiError(400, "ticket_id")
    data = await run_in_threadpool(
        config_push.verify_ticket,
        state.engine,
        client_id=_ui_client_id(state, state.clock()),
        ticket_id=ticket_id,
        keys=state.keys,
    )
    return {"code": 0, "message": "ok", "data": data}


@protected.post("/api/v1/ops/trap-target:save")
async def trap_target_save_ui(request: Request, username: str = Depends(require_session)):
    """把一台的运行配置存成启动配置（`save`）。**独立的写操作，必须显式确认。**"""
    from starlette.concurrency import run_in_threadpool

    from netpulse import config_push
    from netpulse.auth import parse_optional_json
    from netpulse.errors import ApiError

    state = request.app.state
    body = parse_optional_json(await request.body())
    if body.get("confirm") is not True:
        raise ApiError(400, "confirm")
    data = await run_in_threadpool(
        config_push.save_startup_config,
        state.engine,
        client_id=_ui_client_id(state, state.clock()),
        client_name=username,
        switch_id=body.get("switch_id"),
        keys=state.keys,
        now=state.clock(),
        ip_source=request.client.host if request.client else None,
        ticket_id=body.get("ticket_id"),
        confirm=True,
    )
    return {"code": 0, "message": "ok", "data": data}


# —— 设备能力自检（§26，2026-11-08）——
#
# **只读**：一次查询取在册设备 + 全部配置备份（最新一份判能力、历史份做残缺
# 归因与修复参考，见 `switch_capability`）。页面加载**不连设备**。
#
# 「在线」只有一个定义，与「设备状态」页同源：读状态探测写入的 `switch_status`
# （`state == online` 且样本未过期，判法共用 `status_service.reach_of`）。
# 2026-11-09 之前这里按 `switches.last_collect_time` 判——那是**配置采集**的节奏
# （现场 73/77 台超过一天才采一次），同一时刻状态页 76 台在线、本页只有 4 台。
# 过期样本不叫失联：`reach` 说「最后一次答话是什么状态」，`freshness` 说这份
# 结论有多旧，两页都必须能把「不知道」说出来。
#
# **配置判据的时效（§30.11，2026-11-09）**：`config_backups` 只在配置变化时插新行，
# 「配置没变」的台版本时间可以停在 21 天前；但每次成功读到设备配置都会刷新
# `switches.last_backup_time`（内容未变也刷新，见 `backup_switch_config`），
# 那一刻就是「这份文本与设备此刻一致」的证据。所以时效判 `max(版本, 核实)`，
# 两个时刻都随行返回：只读旧 `backup.created_at` 会把刚一键备份核对过的 72 台
# 误标「超龄，读数不可当真」，把 `backup_at` 改成今天则是伪造版本。


@protected.post("/api/v1/switches/{switch_id}/isolate-vlan:check")
async def isolate_vlan_check(switch_id: int, request: Request):
    """当场核对隔离 VLAN（P2，2026-11-19）。**只读一条 `display vlan`，不写库。**

    页面加载仍只读配置备份；这个端点只在人点「当场核对」时调用。走 per-host
    锁，拿不到就返回 `unknown`（不是「不存在」）。失败时保留离线读数作证据，
    但 `state` 只能是 `unknown`。
    """
    from starlette.concurrency import run_in_threadpool
    from sqlalchemy import select

    from netpulse import isolate_check
    from netpulse import isolate_vlan as iv
    from netpulse import switch_capability as sc
    from netpulse.auth import parse_optional_json
    from netpulse.errors import ApiError
    from netpulse.models import ConfigBackup, Switch

    state = request.app.state
    body = parse_optional_json(await request.body())
    vlan_id = body.get("vlan_id", iv.DEFAULT_ISOLATE_VLAN)
    if isinstance(vlan_id, bool) or not isinstance(vlan_id, int) or not 1 <= vlan_id <= 4094:
        raise ApiError(400, "vlan_id")

    with Session(state.engine) as session:
        switch = session.get(Switch, switch_id)
        if switch is None or not switch.is_active:
            raise ApiError(404, "switch")
        if (switch.vendor or "").lower() != "huawei":
            raise ApiError(400, "vendor")
        backup = session.scalars(
            select(ConfigBackup).where(ConfigBackup.switch_id == switch_id)
            .order_by(ConfigBackup.id.desc()).limit(1)).first()

    live = await run_in_threadpool(
        isolate_check.check_vlan, switch, state.keys, vlan_id=vlan_id)
    cap = sc.isolate_capability(
        backup.content if backup is not None else None,
        vlan_id=vlan_id,
        firmware=switch.firmware_version,
        live=live,
    )
    return {"code": 0, "message": "ok", "data": {
        "switch_id": switch.id,
        "name": switch.name,
        "ip_address": switch.ip_address,
        "firmware": switch.firmware_version,
        "vlan_id": vlan_id,
        "live": live,
        "capability": sc.capability_json(cap),
    }}


@protected.get("/api/v1/switch-capabilities")
async def switch_capability_list(request: Request):
    from sqlalchemy import select

    from netpulse import app_settings
    from netpulse import config_pack as cp
    from netpulse import status_service as st
    from netpulse import switch_capability as sc
    from netpulse.collect_health import freshness
    from netpulse.db import iso, utcnow
    from netpulse.models import ConfigBackup, Switch, SwitchStatusModel
    from netpulse.stores import DEFAULT_COLLECT_PERIOD_SEC, configured_period

    state = request.app.state
    now = utcnow()
    with Session(state.engine) as session:
        switches = session.scalars(
            select(Switch).where(Switch.is_active == True)  # noqa: E712 —— 达梦不认 `IS 1`
            .order_by(Switch.id)).all()
        # 在线口径（与设备状态页同一把尺子，见上方注释）：状态探测样本 + 统一阈值。
        # 阈值取 `freshness()` 算好的那一个，逐行过期与状态页横幅才不会各说各话。
        store = getattr(state, "replicas", None)
        period_sec = (configured_period(store) if store is not None
                      else DEFAULT_COLLECT_PERIOD_SEC)
        status_threshold = int(freshness(session, now, period_sec=period_sec)
                               .get("threshold_sec") or 2 * period_sec)
        statuses = {row.switch_id: row for row in session.scalars(
            select(SwitchStatusModel))}
        # 一次取全部备份，按 id 升序走一遍：每台**最大 id** 那份是「最新备份」
        # （与 max(id) join 同口径），其余是历史备份——归因（丢失 vs 未配置过）
        # 只用它们。**历史份每台只留最近 N 份正文**（§30.28 D1）：归因只需
        # 「历史里是否有一份具备过」，留最近 5 份足以判「曾经具备」，不必把
        # 每台的全部历史正文读进内存（备份会持续增长，无上限是隐患）。
        all_backups = session.scalars(
            select(ConfigBackup).order_by(ConfigBackup.id)).all()
        backups: dict = {}
        historical: dict = {}
        for backup in all_backups:
            kept = backups.get(backup.switch_id)
            if kept is None or backup.id > kept.id:
                if kept is not None:
                    _append_historical(historical, kept)
                backups[backup.switch_id] = backup
            else:
                _append_historical(historical, backup)
        # 同固件具备样本（修复参考用）：固件 → [(设备名, 最新备份原文)]。
        # 自己也在列表里，但当前文本判 partial/none 时不可能通过 OK 探针，
        # 不会把设备自己的现状当成「同固件样本」回灌。
        peers_by_fw: dict = {}
        for sw in switches:
            backup = backups.get(sw.id)
            if backup is not None and sw.firmware_version:
                peers_by_fw.setdefault(sw.firmware_version, []).append(
                    (sw.name, backup.content))
        # 配置模板库（§30.6 双层）：enabled 行建索引，修复参考查表优先、
        # 字典/同固件备份回退。模板表百行级，一次全取。
        from netpulse.config_templates import template_index

        tpl_index = {
            key: [{"item_key": t.item_key, "command": t.command,
                   "undo_command": t.undo_command,
                   "evidence_level": t.evidence_level,
                   "write_verified": bool(t.write_verified),
                   "source_detail": t.source_detail,
                   "hazard_note": t.hazard_note}
                  for t in rows_]
            for key, rows_ in template_index(session).items()
        }

        rows = []
        summary = {"total": len(switches), "online": 0, "offline": 0,
                   "status_unknown": 0, "stale_backup": 0,
                   "trap": {sc.OK: 0, sc.PARTIAL: 0, sc.NONE: 0, sc.NO_BACKUP: 0},
                   "isolate_vlan": {sc.OK: 0, sc.PARTIAL: 0, sc.NONE: 0,
                                    sc.NO_BACKUP: 0, sc.UNKNOWN: 0},
                   "pushable": 0, "isolate_pushable": 0}
        for sw in switches:
            backup = backups.get(sw.id)
            judged = sc.judge(
                backup.content if backup is not None else None,
                firmware=sw.firmware_version,
                backup_at=backup.created_at if backup is not None else None,
                verified_at=sw.last_backup_time,
                now=now,
            )
            # 在线 = 状态探测说可达 **且** 样本没过期；采样过期不是失联（那是
            # 「不知道」），不能拿它去填「失联」那一格。
            reach, status_fresh, status_age = st.reach_of(
                statuses.get(sw.id), now=now, threshold_sec=status_threshold,
                paused=bool(sw.collect_paused))
            online = reach == sc.STATUS_ONLINE and status_fresh == "fresh"
            status_known = status_fresh == "fresh"
            if online:
                summary["online"] += 1
            elif status_known:
                summary["offline"] += 1
            else:
                summary["status_unknown"] += 1
            if judged["backup_stale"] or backup is None:
                # 汇总的「证据超龄/缺失」= 配置证据超龄或压根没备份——两种都
                # 意味着读数带时效。页面标签文案已随 §30.11 改成「证据超龄」。
                summary["stale_backup"] += 1
            caps = {}
            for code, cap in judged["capabilities"].items():
                cap_json = sc.capability_json(cap)
                # 归因：残缺/无才给（配置丢失 vs 未配置过），按历史备份判过
                # 「具备」没有——线索不是定论，前端要注明。
                cap_json["cause"] = sc.cause_for(
                    code, cap.state, historical.get(sw.id, []))
                # 修复参考：只对残缺/无给。**查表优先**（config_templates，
                # 全件命中才用）；否则 trap 走固件字典、其余走本机历史/
                # 同固件具备设备的真实备份行。
                if code == "isolate_vlan":
                    # 隔离 VLAN 的下一步是独立 `isolate-vlan` 包（detail.push），
                    # 不复用 trap 的固件字典 / 同固件备份参考。
                    cap_json["remediation"] = None
                elif cap.state in (sc.PARTIAL, sc.NONE):
                    if code == "trap_send":
                        missing = cap_json["detail"].get("missing") or []
                        cap_json["remediation"] = (
                            sc.remediation_from_templates(
                                code, sw.firmware_version, missing, tpl_index)
                            or sc.trap_remediation(missing, sw.firmware_version))
                    else:
                        cap_json["remediation"] = (
                            sc.remediation_from_templates(
                                code, sw.firmware_version, None, tpl_index)
                            or sc.peer_reference_for(
                                code, sw.firmware_version,
                                peers_by_fw.get(sw.firmware_version, []),
                                own_historical=historical.get(sw.id, [])))
                else:
                    cap_json["remediation"] = None
                caps[code] = cap_json
            summary["trap"][caps["trap_send"]["state"]] += 1
            if caps["trap_send"]["pushable"]:
                summary["pushable"] += 1
            summary["isolate_vlan"][caps["isolate_vlan"]["state"]] += 1
            if caps["isolate_vlan"]["pushable"]:
                summary["isolate_pushable"] += 1
            rows.append({
                "switch_id": sw.id,
                "name": sw.name,
                "ip_address": sw.ip_address,
                "firmware": sw.firmware_version,
                "online": online,
                # 在线/失联/未知三分：`reach` 是最后一次答话的状态，`status_fresh`
                # 说这份结论新不新。界面不许把「过期」画成「失联」。
                "reach": reach,
                "status_fresh": status_known,
                "status_at": iso(statuses[sw.id].observed_at)
                if sw.id in statuses else None,
                "status_age_sec": status_age,
                "last_collect_at": iso(sw.last_collect_time),
                "backup_at": iso(judged["backup_at"]),
                "backup_stale": judged["backup_stale"],
                # §30.11：版本时间 / 核实时刻 / 证据时刻三者分开给，界面不许
                # 拿 `verified_at` 覆盖 `backup_at`，也不许只显示其中一个。
                "verified_at": iso(judged["verified_at"]),
                "evidence_at": iso(judged["evidence_at"]),
                "evidence_age_days": judged["evidence_age_days"],
                "unchanged_verified": judged["unchanged_verified"],
                "capabilities": caps,
                # §30.16：trap 下发表单的安全名预填来源。
                # `snmp_user` 是**交换机台账**（`switches.snmp_v3_user`，SNMP 轮询
                # 就在用的那个 v3 用户）；`trap_users` 是这台最新配置备份里出现过的
                # usm-user 候选。两者都不是判据：真正的核对在 dry-run 里逐行做
                # （不存在 → `usm_user_missing`），所以这里只叫「候选」。
                "snmp_user": sw.snmp_v3_user,
                "trap_users": cp.usm_users(backup.content) if backup is not None else [],
            })
    #: §30.14：地址与「它是哪来的」一起给。页面要能说清「网页设置覆盖了
    #: env」「文件里的值坏了已回落」——只给一个 address，运维改了 env 却
    #: 看不到效果时无从判断。
    addr = app_settings.state()
    return {"code": 0, "message": "ok", "data": {
        "receive_address": addr["address"],
        "receive_address_source": addr["source"],
        "receive_address_warning": addr["warning"],
        "receive_address_env_conflict": addr["env_conflict"],
        "receive_address_updated_at": addr["updated_at"],
        #: 状态样本的过期阈值（秒），与「设备状态」页横幅同一个数。
        #: 旧字段 `online_window_sec` 是采集窗口，已随在线口径统一而退役。
        "status_window_sec": status_threshold,
        "backup_stale_days": sc.BACKUP_STALE_DAYS,
        "summary": summary,
        "rows": rows,
    }}


# —— trap 接收地址（§30.14，2026-11-09）——
#
# 用户现场要「在网页里设」，而不是每次改 `/etc/netpulse.env` 再重启 API。
# 存储走 `app_settings`（`.runtime/app_settings.json`，不新增表）；
# **写必须显式 confirm + 落审计**，与副本数向导同一条纪律。这里只改产品
# 自己的接收地址判据，**不碰任何设备配置**，也不放松下发的 dry-run 闸门。


@protected.get("/api/v1/settings/trap-receive-address")
async def trap_receive_address_get(request: Request):
    """当前生效地址 + 来源。**只读**，不写文件、不连设备。"""
    from netpulse import app_settings

    return {"code": 0, "message": "ok", "data": app_settings.state()}


@protected.post("/api/v1/settings/trap-receive-address")
async def trap_receive_address_set(request: Request,
                                   username: str = Depends(require_session)):
    """保存 / 清除网页设置。`address` 为空串或 null = 清除（回落 env）。

    文件写完才落审计；审计写不进去时**不谎报成功**，返回带生效值的
    `settings_audit_failed`——页面据此重新拉一次真实状态，不会把「已写入
    但没审计」显示成「没改」。
    """
    from netpulse import app_settings
    from netpulse.auth import parse_optional_json
    from netpulse.errors import ApiError
    from netpulse.services import _audit

    body = parse_optional_json(await request.body()) or {}
    if not isinstance(body, dict) or body.get("confirm") is not True:
        raise ApiError(400, "settings_confirm")
    raw = body.get("address")
    clearing = raw is None or (isinstance(raw, str) and not raw.strip())

    state = request.app.state
    before = app_settings.state()
    try:
        after = (app_settings.clear(operator=username, now=state.clock())
                 if clearing else
                 app_settings.save(raw, operator=username, now=state.clock()))
    except ValueError as exc:
        raise ApiError(400, "receive_address") from exc
    except OSError as exc:
        raise ApiError(500, "settings_write_failed") from exc

    try:
        with Session(state.engine) as session:
            _audit(
                session, username,
                "settings.trap_receive_address.clear" if clearing
                else "settings.trap_receive_address.set",
                "settings", "trap_receive_address",
                {"old": before["address"], "new": after["address"],
                 "source_before": before["source"],
                 "source_after": after["source"],
                 "env_address": after["env_address"]},
                state.clock(),
                request.client.host if request.client else None,
            )
            session.commit()
    except Exception as exc:  # noqa: BLE001 —— 审计失败不能伪装成「没改」
        raise ApiError(500, "settings_audit_failed", {
            "address": after["address"], "source": after["source"],
            "reason": type(exc).__name__,
        }) from exc
    return {"code": 0, "message": "ok", "data": after}


# —— 配置模板库（§30.6 双层，2026-11-08）——
#
# **只读**：种子导入走 CLI（`python -m netpulse.config_templates`），编辑
# （Phase B 与下发预填一起）会带审计。这里给页面/工具按固件与能力查模板，
# 证据字段（evidence_level / write_verified / hazard_note / source）必须随行——
# 「可维护」不豁免「可溯」。


@protected.get("/api/v1/config-templates")
async def config_template_list(request: Request):
    from sqlalchemy import select

    from netpulse.models import ConfigTemplate

    clauses = []
    capability = request.query_params.get("capability_code")
    firmware = request.query_params.get("firmware_version")
    if capability:
        clauses.append(ConfigTemplate.capability_code == capability)
    if firmware:
        clauses.append(ConfigTemplate.firmware_version == firmware)
    only_enabled = request.query_params.get("enabled") != "all"

    stmt = select(ConfigTemplate).order_by(
        ConfigTemplate.capability_code, ConfigTemplate.firmware_version,
        ConfigTemplate.item_key)
    if clauses:
        stmt = stmt.where(*clauses)
    if only_enabled:
        stmt = stmt.where(ConfigTemplate.enabled == True)  # noqa: E712 —— 达梦不认 `IS 1`

    with Session(request.app.state.engine) as session:
        rows = [{
            "id": t.id,
            "firmware_version": t.firmware_version,
            "capability_code": t.capability_code,
            "item_key": t.item_key,
            "command": t.command,
            "undo_command": t.undo_command,
            "placeholders": t.placeholders,
            "evidence_level": t.evidence_level,
            "write_verified": bool(t.write_verified),
            "source": t.source,
            "source_detail": t.source_detail,
            "hazard_note": t.hazard_note,
            "enabled": bool(t.enabled),
        } for t in session.scalars(stmt)]
    return {"code": 0, "message": "ok", "data": {
        "total": len(rows), "rows": rows}}


# —— 配置备份页「一键备份」（§30.10，2026-11-09）——
#
# 一次人工触发的批量短任务：**POST 立刻 202 + batch_id，GET 轮询过程状态**。
# 与 `ops/trap-target:apply` 的票据轮询同一形状，但状态放进程内（不新增表、
# 不进 Celery）——理由写在 `backup_batch` 模块头。
#
# 三个端点的顺序不能调：`current` 必须排在 `{batch_id}` 前面，否则会被
# 后面的动态段吞成 `batch_id="current"`。


def _backup_scope(state) -> dict:
    """取「此刻在线」的设备集合与跳过原因。**只读**：不连设备、不催采集、不改库。

    与能力自检页 / 设备状态页同一把尺子（§30.9）：`switch_status` + `freshness()`
    阈值 + `status_service.reach_of()`。整个筛选留在会话内完成，避免把 ORM 对象
    带到会话外再触发懒加载。
    """
    from sqlalchemy import select

    from netpulse import backup_batch
    from netpulse.collect_health import freshness
    from netpulse.db import utcnow
    from netpulse.models import Switch, SwitchStatusModel
    from netpulse.stores import DEFAULT_COLLECT_PERIOD_SEC, configured_period

    now = utcnow()
    with Session(state.engine) as session:
        switches = session.scalars(select(Switch).order_by(Switch.id)).all()
        store = getattr(state, "replicas", None)
        period_sec = (configured_period(store) if store is not None
                      else DEFAULT_COLLECT_PERIOD_SEC)
        threshold = int(freshness(session, now, period_sec=period_sec)
                        .get("threshold_sec") or 2 * period_sec)
        statuses = {row.switch_id: row for row in session.scalars(
            select(SwitchStatusModel))}
        return backup_batch.select_online(
            switches, statuses, now=now, threshold_sec=threshold)


@protected.post("/api/v1/config-backups:batch")
async def config_backup_batch(request: Request, username: str = Depends(require_session)):
    """起一个「全部在线设备备份一次」的批次。并发数后端 clamp 到 1..8。

    **不在请求里跑 SSH**：77 台 × 若干秒会把 Web 线程池占满。这里只做筛选、
    落一条批次审计、起后台线程，然后 202 返回首帧状态。
    """
    from fastapi.responses import JSONResponse
    from functools import partial

    from netpulse import backup_batch
    from netpulse.auth import parse_optional_json
    from netpulse.errors import ApiError
    from netpulse.services import _audit

    state = request.app.state
    body = parse_optional_json(await request.body()) or {}
    concurrency = backup_batch.clamp_concurrency(body.get("concurrency"))

    # 先判重再写审计：重复点击不该在审计表里留一条「开始」却什么都没做。
    running = backup_batch.running_id()
    if running is not None:
        raise ApiError(409, "batch_running", {"batch_id": running})

    picked = _backup_scope(state)
    if not picked["targets"]:
        # 0 台不是故障，但必须说清为什么：全都失联 / 状态未知 / 暂停也是事实。
        raise ApiError(409, "no_online_switch", picked["scope"])

    ip_source = request.client.host if request.client else None
    runner = partial(backup_batch.run_one, engine=state.engine, keys=state.keys,
                     clock=state.clock, operator=username,
                     ip_source=ip_source, conn_timeout=30)
    try:
        data = backup_batch.start(
            targets=picked["targets"], scope=picked["scope"],
            concurrency=concurrency, runner=runner,
            operator=username, now=state.clock())
    except backup_batch.BatchRunning as exc:
        # 两个请求同时挤进判重与 start 之间时兜底。
        raise ApiError(409, "batch_running", {"batch_id": exc.batch_id}) from exc
    # §30.26：审计必须写在**批次登记成功之后**。`start()` 在 `_LOCK` 里判重，
    # 而上面的 `running_id()` 是另一次独立检查；两个并发 POST 都通过快判时，
    # 先写审计的那个会在 start() 被拒，审计表里就留下一条什么都没做的
    # "config.backup.batch/start"（V7 §30.10 明令避免的假发起记录）。
    with Session(state.engine) as session:
        _audit(session, username, "config.backup.batch", "batch", "start",
               {"online": len(picked["targets"]), "concurrency": concurrency,
                "scope": picked["scope"]},
               state.clock(), ip_source)
        session.commit()
    return JSONResponse(status_code=202, content={
        "code": 0, "message": "accepted", "data": data})


@protected.get("/api/v1/whitelists/vlan-init/preview")
async def whitelist_vlan_preview(request: Request, refresh_observed: bool = False):
    """授权 VLAN 初始化的只读预演（P1，2026-11-19）。**不写库、不连设备。**

    `refresh_observed`（2026-12-02）与落库口同一参数：勾上它，预览里
    `already_set` 的行会变成可写，页面据此显示「计划写入 N 条」。不传时
    与 CLI 默认一致——已有观测值不重写、人工值永不覆盖。

    写库走下面 `POST /api/v1/whitelists/vlan-init/apply`（页面）或
    `python -m netpulse.whitelist_vlan --confirm YES`（CLI），两条路径共用
    `whitelist_vlan.apply_position()`。挂 `protected` 而不是 `create_app` 里
    的手写会话校验，遵守 2026-11-05 B2-5 的端点鉴权纪律。
    """
    from netpulse.db import iso
    from netpulse.whitelist_vlan import plan

    state = request.app.state
    with Session(state.engine) as session:
        result = plan(session, now=state.clock(),
                      refresh_observed=bool(refresh_observed))
    return {
        "code": 0,
        "message": "ok",
        "data": {
            "total": len(result.decisions),
            "writes": len(result.writes),
            "refresh_observed": bool(refresh_observed),
            "counts": result.counts(),
            "items": [
                {
                    "mac_address": item.mac,
                    "authorized_vlan": item.vlan,
                    "vlan_source": item.source,
                    "vlan_observed_at": iso(item.observed_at),
                    "before": item.before,
                    "category": item.category,
                    "detail": item.detail,
                }
                for item in result.decisions
            ],
        },
    }


@protected.post("/api/v1/whitelists/vlan-init/apply")
async def whitelist_vlan_apply(request: Request,
                               username: str = Depends(require_session)):
    """把白名单行的**当前位置**落库为授权 VLAN（2026-12-02）。

    与 CLI 同一套判据、同一个落库函数（`apply_position`）：只写终端 access 口、
    有配置证据的行；人工值永不覆盖；默认不重写已有 `observed` 值。
    `confirm: true` 是硬门槛——这条请求会改几百行的授权属性，与「保存一个表单」
    不是同一量级的动作。

    返回写入数与七类计数；`written=0` 不是错误（确实没有可写的行）。
    审计记一条汇总 `whitelist.vlan_init`，operator 是当前登录用户。
    """
    from netpulse.auth import parse_optional_json
    from netpulse.errors import ApiError
    from netpulse.whitelist_vlan import Busy, apply_position

    body = parse_optional_json(await request.body()) or {}
    if not isinstance(body, dict) or body.get("confirm") is not True:
        # 独立错误码，不复用 `confirm`：那个码在前端已经指向「副本数向导」的文案，
        # 两者共用会让授权 VLAN 落库被提示成「先勾选确认，才会写入副本数」。
        raise ApiError(400, "vlan_init_confirm")
    refresh = body.get("refresh_observed") is True

    state = request.app.state
    with Session(state.engine) as session:
        try:
            result, written = apply_position(
                session,
                operator=username,
                now=state.clock(),
                refresh_observed=refresh,
                ip_source=request.client.host if request.client else None,
            )
        except Busy as exc:
            raise ApiError(409, "authorized_vlan_init_running") from exc
    return {"code": 0, "message": "ok", "data": {
        "written": written,
        "total": len(result.decisions),
        "refresh_observed": refresh,
        "counts": result.counts(),
    }}


@protected.get("/api/v1/config-backups:batch/current")
async def config_backup_batch_current(request: Request):
    """最近一个批次 + 当前在线快照。进页面 / F5 之后靠它把进度接回来。

    API 重启会让内存里的任务一起消失，此时 `task=null`：界面清空进度，
    不会挂着一个永远「进行中」的批次。
    """
    from netpulse import backup_batch

    return {"code": 0, "message": "ok", "data": {
        "task": backup_batch.current(),
        "scope": _backup_scope(request.app.state)["scope"],
    }}


@protected.get("/api/v1/config-backups:batch/{batch_id}")
async def config_backup_batch_status(batch_id: str, request: Request):
    """一个批次的过程状态快照（前端每秒轮询）。含逐台结果与并发峰值。"""
    from netpulse import backup_batch
    from netpulse.errors import ApiError

    data = backup_batch.snapshot(batch_id)
    if data is None:
        raise ApiError(404, "batch_not_found")
    return {"code": 0, "message": "ok", "data": data}


# —— 阶段 2 隔离看护（2026-11-19 P5）——————————————


@protected.post("/api/v1/block-records/{record_id}/watch/reset")
async def reset_isolate_watch(record_id: int, request: Request,
                              username: str = Depends(require_session)):
    """把 `manual_wait` 复位成 `isolated`。

    **只改看护状态**：不清台账、不连设备、不解除阻断。解除仍走
    `POST /block-records/{id}/release`（那条要读设备比对快照）。
    """
    from netpulse.isolate_watch import reset_manual_wait

    state = request.app.state
    with Session(state.engine) as session:
        try:
            data = reset_manual_wait(
                session, record_id, operator=username, now=state.clock(),
                ip_source=request.client.host if request.client else None,
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
    return {"code": 0, "message": "ok", "data": data}


# —— 操作时间线（V7 §8.8，2026-11-23 批次 2）——————————————


@protected.get("/api/v1/timeline")
async def switch_timeline_view(request: Request, switch_id: int,
                               port_ifindex: int | None = None, limit: int = 50):
    """一台交换机（可窄到一个端口）的操作时间线，倒序。**只读**。

    三个来源用 `source` 区分：`block` / `audit` / `event`。审计只保留 180 天、
    记录本身没有保留期，所以「记录在、审计缺」是可能的——审计缺失不代表动作
    没发生，界面文案要把这两件事说清。
    """
    from netpulse.timeline import switch_timeline

    state = request.app.state
    with Session(state.engine) as session:
        data = switch_timeline(
            session, switch_id=switch_id, port_ifindex=port_ifindex,
            limit=limit, now=state.clock(),
        )
    return {"code": 0, "message": "ok", "data": data}


# —— 系统能力开关清单（V7 §8.9，2026-11-23）————————————


@protected.get("/api/v1/system/switches")
async def system_switches_view(request: Request):
    """当前生效的系统能力开关、默认值、重启要求与联动关系。**只读**。

    清单是显式白名单（`system_switches.overview`），凭证类环境变量不在其中。
    """
    from netpulse.system_switches import overview

    state = request.app.state
    return {"code": 0, "message": "ok",
            "data": overview(state.replicas, now=state.clock())}
