"""trap-target 下发：票据、dry-run 与 apply（B3）。

## 本期范围

- 只服务 `trap` 单形态（2026-11-06 拍板，V7 §21.6.2）。
- **`MAX_SWITCHES_PER_TICKET = 1`**：拍板 5 本期只要求 `.27` 闭环；批量下发随下一阶段，
  改这个常量要同时补批量限速（V7 §21.6.5：批内持锁时长之和不超过一个 `P`）。
- **dry-run 会连设备（SSH 只读）**、**apply 会写设备**，所以必须：
  ① 先比 sysname，不符一条命令都不跑；② 每台只用一条 SSH，把「读现状 → 下发 → 读回」放在同一登录上；
  ③ dry-run 不写设备；apply 只写 `target-host` 一条，`save` 默认不勾；
  ④ 逐台结果进 `response_body` 与 `audit_logs`。
- **apply 必须走 `ops` 队列**（`netpulse.trap_target_apply`），与 `enforce` 互不调用；
  每台持 per-host 锁，续租失败立即停止写设备。

## 票据状态

`api_idempotency.op_state`：`planned` → `applying` → `applied` / `failed` / `refused`。
幂等键是 `ticket_id`（按 client 分区），指纹含**设备集合 + 包 id + 形态 + 目标地址 + 用户名**。
换一台设备或换一个目标地址 = 另一张票据 ⇒ `409 fingerprint`。
**`notify-view` 这类前置状态不进指纹**：它不是本包下发的东西，进指纹会让别人改一次 group
就废掉所有历史票据（V7 §21.6.5）。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from netpulse import config_pack as cp
from netpulse import db
from netpulse.auth import expires_in_seven_days
from netpulse.cli_feedback import parse_cli_feedback
from netpulse.errors import ApiError
from netpulse.models import ApiClient, ApiIdempotency, Switch, TaskRun
from netpulse.running_config import checksum_of
from netpulse.services import _audit

TASK_NAME = "trap_target_apply"

#: 本期只对一台（拍板 5）。批量是下一阶段，届时按 `P` 预算算批大小。
MAX_SWITCHES_PER_TICKET = 1

PACK_ID = cp.TRAP_TARGET_ID
PACK = cp.get_pack(PACK_ID)


class DeviceReadError(Exception):
    def __init__(self, code: str, detail: dict | None = None):
        super().__init__(code)
        self.code = code
        self.detail = detail or {}


def enabled() -> bool:
    """`CONFIG_PUSH_ENABLED` 只认显式 `=1`，与 `snmp_enabled()` 同口径。"""
    return os.environ.get("CONFIG_PUSH_ENABLED", "").strip() == "1"


def fingerprint(*, switch_ids: list[int], address: str, user: str,
                pack: cp.ConfigPack = PACK, risk_confirmed: bool = False) -> str:
    payload = {
        "pack": pack.id,
        "form": pack.form,
        "switch_ids": sorted(int(item) for item in switch_ids),
        "address": address.strip(),
        "user": user.strip(),
    }
    # **确认位在 True 时才编进指纹**（无论哪个包）：同一台设备「确认前」与
    # 「确认后」是两张票；不传（False）时指纹与历史票据保持逐字节兼容——
    # trap-target 的既有票不受影响，pack 2 的闸门测试见 test_config_pack_link_trap。
    if risk_confirmed:
        payload["risk_confirmed"] = True
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class DeviceSession:
    """一台设备**一条 SSH**：读现状、下发、读回都在这条连接上。

    为什么不能分三次 `fetch_running_config` / `connect`：apply 的八步里
    「读现状 → 下发 → 读回」必须落在同一条登录上——换一次登录就换了一个 VTY，
    读回也不再是刚下发的那台设备的同一会话。plan 的 B4 判据也要求「持锁覆盖整台全部动作」。
    """

    def __init__(self, switch, keys):
        from netpulse.enforce_service import close_channel, connect

        self.switch = switch
        self._close_channel = close_channel
        try:
            self.channel = connect(switch, keys)
        except Exception as exc:  # noqa: BLE001 —— 连不上是逐台结果，不是整个票失败
            raise DeviceReadError(cp.DEVICE_UNREACHABLE, {"error": type(exc).__name__}) from exc
        try:
            self._check_sysname()
        except Exception:
            self.close()
            raise

    def _check_sysname(self) -> None:
        prompt = str(getattr(self.channel.conn, "base_prompt", "") or "").strip()
        if prompt and prompt != self.switch.name:
            raise DeviceReadError(cp.SYSNAME_MISMATCH, {
                "prompt": prompt, "name": self.switch.name})

    def _display(self, command: str, read_timeout: int) -> str:
        try:
            return str(self.channel.conn.send_command(command, read_timeout=read_timeout))
        except Exception as exc:  # noqa: BLE001
            raise DeviceReadError(cp.DEVICE_UNREACHABLE, {"error": type(exc).__name__}) from exc

    def read_config(self) -> str:
        from netpulse.running_config import config_problem, normalize_config, sysname_of

        text = normalize_config(self._display("display current-configuration", 120))
        problem = config_problem(text)
        if problem:
            raise DeviceReadError(cp.DEVICE_UNREACHABLE, {"config_problem": problem})
        found = sysname_of(text)
        if found != self.switch.name:
            raise DeviceReadError(cp.SYSNAME_MISMATCH, {
                "config_sysname": found, "name": self.switch.name})
        return text

    def read_trap_all(self) -> str:
        return self._display("display snmp-agent trap all", 60)

    def read_engine_id(self) -> str:
        return self._display("display snmp-agent local-engineid", 20)

    def read_targets(self) -> str:
        return self._display("display snmp-agent target-host", 60)

    def read_facts(self) -> cp.DeviceFacts:
        config = self.read_config()
        return cp.DeviceFacts(
            switch_id=self.switch.id,
            name=self.switch.name,
            ip_address=self.switch.ip_address,
            vendor=self.switch.vendor,
            firmware=self.switch.firmware_version,
            engine_id_db=self.switch.snmp_engine_id,
            config_text=config,
            trap_all_text=self.read_trap_all(),
            live_engine_id=self.read_engine_id(),
        )

    def send_config_line(self, command: str, *,
                         confirm_prompt: str | None = None) -> str:
        """下发一条全局命令。视图错误是 `ValueError`，连接错误是 `DeviceReadError`。

        `confirm_prompt` 透传给通道：回显里真出现该提示才补发应答（B 例外通道，
        V200R010 的交互式开关），非交互固件行为不变。
        """
        try:
            return self.channel.send_config_line(command, confirm_prompt=confirm_prompt)
        except ValueError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise DeviceReadError(cp.DEVICE_UNREACHABLE, {"error": type(exc).__name__}) from exc

    def close(self) -> None:
        try:
            self._close_channel(self.channel)
        except Exception:  # noqa: BLE001 —— 关连接失败不该盖住真正的结果
            pass


def read_device(switch, keys) -> cp.DeviceFacts:
    """dry-run 的单台读取入口（只读）。apply 复用 `DeviceSession`。"""
    session = DeviceSession(switch, keys)
    try:
        return session.read_facts()
    finally:
        session.close()


def _item(switch_id: int, name: str, ip_address: str, state: str, *,
          reason: str | None = None, detail: dict | None = None,
          commands: list[str] | None = None, undo: list[str] | None = None) -> dict:
    item = {
        "switch_id": switch_id,
        "name": name,
        "ip_address": ip_address,
        "state": state,
        "reason": reason,
        "reason_text": cp.guidance(reason) if reason else "",
        "detail": detail or {},
    }
    # **只有 `planned` 带命令**：`refused` 带命令会诱导人直接复制执行，
    # 而本包明确不补 group / 不补全局 trap enable（V7 §21.6.5 步骤 5）。
    if commands:
        item["commands"] = commands
        item["undo_commands"] = undo or []
    return item


def _claim(session: Session, *, client_id: int, ticket_id: str, digest: str,
           now: datetime) -> tuple[ApiIdempotency | None, dict | None]:
    """占票。返回 `(row, None)` 表示要算；`(None, existing_body)` 表示直接复用。"""
    row = ApiIdempotency(
        client_id=client_id,
        idem_key=ticket_id,
        request_fingerprint=digest,
        op_state="planned",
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
            select(ApiIdempotency).where(
                ApiIdempotency.client_id == client_id,
                ApiIdempotency.idem_key == ticket_id,
            )).one()
        if existing.request_fingerprint != digest:
            raise ApiError(409, "fingerprint")
        if existing.op_state == "failed":
            existing.request_fingerprint = digest
            existing.op_state = "planned"
            existing.response_body = None
            existing.response_status = None
            existing.created_at = now
            existing.expires_at = expires_in_seven_days(now)
            session.commit()
            return existing, None
        if not existing.response_body:
            raise ApiError(409, "in_progress")
        return None, json.loads(existing.response_body)
    session.commit()
    return row, None


def _normalize_inputs(ticket_id, switch_ids, address, user):
    if not isinstance(ticket_id, str) or not (1 <= len(ticket_id.strip()) <= 64):
        raise ApiError(400, "ticket_id")
    ticket_id = ticket_id.strip()
    if not isinstance(switch_ids, (list, tuple)) or not switch_ids:
        raise ApiError(400, "switch_ids")
    try:
        ids = sorted({int(item) for item in switch_ids})
    except (TypeError, ValueError) as exc:
        raise ApiError(400, "switch_ids") from exc
    if len(ids) > MAX_SWITCHES_PER_TICKET:
        raise ApiError(400, "too_many_switches")
    try:
        cp.validate_target(address, user)
    except ValueError as exc:
        raise ApiError(400, str(exc)) from exc
    return ticket_id, ids, address.strip(), user.strip()


def dry_run(engine, *, client_id: int, client_name: str, ticket_id: str,
            switch_ids, address: str, user: str, keys, now: datetime,
            ip_source: str | None = None, reader=None,
            pack_id: str = PACK_ID, risk_confirmed: bool = False) -> dict:
    """只读走查：逐台读现状、跑前置，写 `planned` / `noop` / `refused`。

    `reader` 只给测试注入用（生产必须走 `read_device`）；它不改变任何判据。
    `pack_id`（2026-11-07，B 例外通道）：按注册表选包；需要风险确认的包
    **必须**显式 `risk_confirmed=True`，否则 400——不悄悄放行。
    """
    if not enabled():
        raise ApiError(409, "config_push_disabled")
    try:
        pack = cp.get_pack(pack_id)
    except ValueError as exc:
        raise ApiError(400, "pack") from exc
    if pack.requires_risk_confirmation and not risk_confirmed:
        raise ApiError(400, "risk_confirmation_required", {
            "pack": pack.id,
            "next": ("本包含撤销形态受限的写命令。确认回滚语义（正向下发原值，"
                     "零残留需重启）后，带 `risk_confirmed: true` 重试；确认记录进审计。")})
    ticket_id, ids, address, user = _normalize_inputs(ticket_id, switch_ids, address, user)
    digest = fingerprint(switch_ids=ids, address=address, user=user,
                         pack=pack, risk_confirmed=risk_confirmed)
    reader = reader or (lambda switch: read_device(switch, keys))

    with Session(engine) as session:
        row, existing = _claim(
            session, client_id=client_id, ticket_id=ticket_id, digest=digest, now=now)
        if existing is not None:
            return existing

        items: list[dict] = []
        for switch_id in ids:
            switch = session.get(Switch, switch_id)
            if switch is None:
                items.append(_item(switch_id, "", "", "refused",
                                   reason=cp.SWITCH_NOT_FOUND))
                continue
            if not switch.is_active:
                items.append(_item(switch.id, switch.name, switch.ip_address, "refused",
                                   reason=cp.SWITCH_INACTIVE))
                continue
            if (switch.vendor or "").lower() != "huawei":
                items.append(_item(switch.id, switch.name, switch.ip_address, "refused",
                                   reason=cp.UNSUPPORTED_VENDOR,
                                   detail={"vendor": switch.vendor}))
                continue
            try:
                facts = reader(switch)
            except DeviceReadError as exc:
                items.append(_item(switch.id, switch.name, switch.ip_address, "refused",
                                   reason=exc.code, detail=exc.detail))
                continue
            except Exception as exc:  # noqa: BLE001 —— 一台读失败不许影响另一台
                items.append(_item(switch.id, switch.name, switch.ip_address, "refused",
                                   reason=cp.DEVICE_UNREACHABLE,
                                   detail={"error": type(exc).__name__}))
                continue

            result = pack.plan(facts, address=address, user=user)
            if (not result.prereq.ok
                    and result.prereq.code == cp.FIRMWARE_NOT_TESTED
                    and risk_confirmed):
                # B 例外通道的第二种用法：`risk_confirmed` 显式豁免固件白名单
                # （pack 的 tested_firmwares 没有本代证据，票据确认后仍可走查）。
                # 豁免记录进 detail 与审计；不带确认位时维持 refused。
                result = pack.plan(facts, address=address, user=user,
                                   skip_firmware_gate=True)
            if not result.prereq.ok:
                items.append(_item(switch.id, switch.name, switch.ip_address, "refused",
                                   reason=result.prereq.code, detail=result.prereq.detail))
                continue
            if result.noop_reason:
                items.append(_item(switch.id, switch.name, switch.ip_address, "noop",
                                   reason=result.noop_reason, detail=result.prereq.detail))
                continue
            items.append(_item(
                switch.id, switch.name, switch.ip_address, "planned",
                detail=result.prereq.detail,
                commands=list(result.commands),
                undo=list(result.undo_commands)))

        summary = {
            "planned": sum(1 for item in items if item["state"] == "planned"),
            "noop": sum(1 for item in items if item["state"] == "noop"),
            "refused": sum(1 for item in items if item["state"] == "refused"),
        }
        plan = {
            "ticket_id": ticket_id,
            "pack": pack.id,
            "form": pack.form,
            "target_address": address,
            "security_name": user,
            "dry_run_digest": digest,
            "op_state": "planned",
            "created_at": db.iso(now),
            "items": items,
            "summary": summary,
        }
        if risk_confirmed:
            # 进票据与审计：这张票是在例外通道下创建的（pack 2 的撤销形态受限，
            # 或 pack 1 显式豁免了固件白名单——都意味着操作者已知并接受风险）。
            plan["risk_confirmed"] = True
        body = json.dumps(plan, ensure_ascii=False)
        row.op_state = "planned"
        row.response_status = 200
        row.response_body = body
        audit_detail = {
            "pack": pack.id,
            "form": pack.form,
            "target_address": address,
            "security_name": user,
            "dry_run_digest": digest,
            "risk_confirmed": bool(risk_confirmed),
            "summary": summary,
            "items": [
                {"switch_id": item["switch_id"], "state": item["state"],
                 "reason": item["reason"]}
                for item in items
            ],
        }
        _audit(
            session, client_name, "trap_target_dry_run", "trap_target", ticket_id,
            audit_detail,
            now,
            ip_source,
        )
        session.commit()
        return plan


#: apply 等 per-host 锁的上限。手动票不抢占正在跑的采集轮；等不到就记失败。
LOCK_WAIT_SEC = 10.0


def _ticket_row(session: Session, client_id: int, ticket_id: str) -> ApiIdempotency | None:
    return session.scalars(
        select(ApiIdempotency).where(
            ApiIdempotency.client_id == client_id,
            ApiIdempotency.idem_key == ticket_id,
        )).one_or_none()


def _enqueue(client_id: int, ticket_id: str, digest: str, ip_source: str | None) -> None:
    from netpulse.celery_app import trap_target_apply

    trap_target_apply.apply_async(
        args=[client_id, ticket_id, digest, ip_source], queue="ops")


def _write_lock():
    """写路径的 per-host 锁：**Redis 不可用时必须拒绝写**，不许降级成进程内锁。"""
    from netpulse.host_lock import LOCK_TTL_SEC, RedisHostLock, redis_client

    client = redis_client()
    if client is None:
        raise RuntimeError("redis_unavailable")
    client.ping()
    return RedisHostLock(client, ttl_sec=LOCK_TTL_SEC)


def _default_renewer(lock):
    from netpulse.host_lock import Renewer

    return Renewer(lock)


def request_apply(engine, *, client_id: int, client_name: str, ticket_id, digest,
                  confirm: bool, now: datetime, ip_source: str | None = None,
                  enqueue=None) -> dict:
    """apply 的入口：只做票据状态迁移与入队，**不连设备**。

    真正下发在 `netpulse.trap_target_apply`（`ops` 队列）。这样 HTTP 不会被一台
    设备的 SSH 拖住，且 `ops` 与 `enforce` 的进程隔离不被绕过。
    """
    if not enabled():
        raise ApiError(409, "config_push_disabled")
    if confirm is not True:
        raise ApiError(400, "confirm")
    if not isinstance(ticket_id, str) or not (1 <= len(ticket_id.strip()) <= 64):
        raise ApiError(400, "ticket_id")
    ticket_id = ticket_id.strip()
    if not isinstance(digest, str) or not re_full_sha(digest):
        raise ApiError(400, "dry_run_digest")

    with Session(engine) as session:
        row = _ticket_row(session, client_id, ticket_id)
        if row is None:
            raise ApiError(409, "ticket")
        if row.op_state in ("applied", "failed", "refused") and row.response_body:
            return json.loads(row.response_body)
        if row.op_state == "applying":
            raise ApiError(409, "in_progress")
        if row.op_state != "planned":
            raise ApiError(409, "ticket_state")
        if row.request_fingerprint != digest:
            raise ApiError(409, "fingerprint")
        plan = json.loads(row.response_body or "{}")
        if not any(item.get("state") == "planned" for item in plan.get("items", [])):
            raise ApiError(409, "nothing_to_apply")
        # 纵深防御：需要风险确认的包，票据里必须带着 dry-run 时的确认位。
        # 没有就说明票据不是经例外通道创建的，不许 apply。
        try:
            apply_pack = cp.get_pack(plan.get("pack") or PACK_ID)
        except ValueError as exc:
            raise ApiError(409, "ticket") from exc
        if apply_pack.requires_risk_confirmation and not plan.get("risk_confirmed"):
            raise ApiError(409, "risk_confirmation_required")

        # 条件更新防止两个 apply 同时入队。`rowcount != 1` 说明被别人先拿走了。
        updated = session.execute(
            update(ApiIdempotency)
            .where(ApiIdempotency.id == row.id, ApiIdempotency.op_state == "planned")
            .values(op_state="applying", response_status=202))
        if updated.rowcount != 1:
            session.rollback()
            raise ApiError(409, "in_progress")
        session.commit()

    try:
        (enqueue or _enqueue)(client_id, ticket_id, digest, ip_source)
    except Exception as exc:  # noqa: BLE001 —— broker 不可用时必须回退到 planned
        with Session(engine) as session:
            session.execute(
                update(ApiIdempotency)
                .where(ApiIdempotency.client_id == client_id,
                       ApiIdempotency.idem_key == ticket_id,
                       ApiIdempotency.op_state == "applying")
                .values(op_state="planned", response_status=None))
            session.commit()
        raise ApiError(503, "ops_enqueue") from exc

    return {"ticket_id": ticket_id, "op_state": "applying", "enqueued": True}


def re_full_sha(value: str) -> bool:
    return bool(value) and len(value) == 64 and all(ch in "0123456789abcdef" for ch in value)


def _duration(started: datetime, finished: datetime) -> float:
    try:
        return round(max(0.0, (finished - started).total_seconds()), 3)
    except TypeError:
        # 入口与任务都应当传 naive UTC；混用 aware/naive 时宁可记 0，也不让整票失败。
        return 0.0


def _apply_item(item: dict, state: str, *, reason: str | None = None,
                detail: dict | None = None, **extra) -> None:
    item["state"] = state
    item["reason"] = reason
    item["reason_text"] = cp.guidance(reason) if reason else ""
    if detail is not None:
        item["detail"] = detail
    item.update(extra)


def apply_ticket(engine, *, client_id: int, ticket_id: str, digest: str, keys,
                 now: datetime, ip_source: str | None = None,
                 session_factory=None, lock=None, renewer_factory=None) -> dict:
    """执行一张已 `planned` 的票。**由 `ops` worker 调用，不直接连 HTTP。**

    关键纪律（每条都对应一次真实事故的形状）：
    - per-host 锁覆盖整台全部动作；拿不到锁 → 该台 `failed`，**不抢采集的锁**；
    - **续租失败立即停止写设备**（写前、写后各查一次）；Redis 不可用时写路径直接拒绝；
    - 逐台结果**立即写回 `response_body`**，进程被杀也能按「是否已写入」判断恢复；
    - `save` 不勾：`startup_saved=false`，不调 Netmiko `save_config()`；
    - 读回三项是成功门禁，不是可选检查。
    """
    started = now
    with Session(engine) as session:
        row = _ticket_row(session, client_id, ticket_id)
        if row is None:
            raise ApiError(409, "ticket")
        if row.op_state in ("applied", "failed", "refused") and row.response_body:
            return json.loads(row.response_body)
        if row.op_state != "applying":
            raise ApiError(409, "ticket_state")
        if row.request_fingerprint != digest:
            raise ApiError(409, "fingerprint")
        plan = json.loads(row.response_body or "{}")
        items = plan.get("items", [])
        planned = [item for item in items if item.get("state") == "planned"]
        if not planned:
            return _finalize(session, row, plan, started, ip_source, client_id)

        if lock is None:
            try:
                lock = _write_lock()
            except Exception as exc:  # noqa: BLE001 —— Redis 不可用，写路径必须拒绝
                for item in planned:
                    _apply_item(item, "failed", reason="redis_unavailable",
                                detail={"error": type(exc).__name__})
                final = _finalize(session, row, plan, started, ip_source, client_id)
                return final

        renewer = (renewer_factory or _default_renewer)(lock)
        try:
            renewer.start()
        except Exception as exc:  # noqa: BLE001 —— 续租起不来就不许写设备
            for item in planned:
                _apply_item(item, "failed", reason="lock_error",
                            detail={"error": type(exc).__name__})
            return _finalize(session, row, plan, started, ip_source, client_id)
        try:
            for item in planned:
                try:
                    _apply_one(session, row, plan, item, keys=keys,
                               address=plan.get("target_address"),
                               user=plan.get("security_name"),
                               lock=lock, renewer=renewer,
                               session_factory=session_factory)
                except Exception as exc:  # noqa: BLE001 —— 单台意外不许让票永久卡在 applying
                    _apply_item(item, "failed", reason="apply_error",
                                detail={"error": type(exc).__name__})
                # 逐台立即落盘：进程被杀时能看出做到哪一台（V7 §21.6.5 步骤 8）。
                row.response_body = json.dumps(plan, ensure_ascii=False)
                session.commit()
        finally:
            renewer.stop()

        return _finalize(session, row, plan, started, ip_source, client_id)


def _apply_one(session: Session, row: ApiIdempotency, plan: dict, item: dict, *,
               keys, address: str, user: str, lock, renewer,
               session_factory=None) -> None:
    switch_id = int(item["switch_id"])
    started = time.monotonic()
    switch = session.get(Switch, switch_id)
    if switch is None:
        _apply_item(item, "failed", reason=cp.SWITCH_NOT_FOUND)
        item["duration_sec"] = round(time.monotonic() - started, 3)
        return
    if not switch.is_active:
        _apply_item(item, "failed", reason=cp.SWITCH_INACTIVE)
        item["duration_sec"] = round(time.monotonic() - started, 3)
        return

    deadline = time.monotonic() + LOCK_WAIT_SEC
    try:
        acquired = lock.try_acquire(switch_id)
    except Exception as exc:  # noqa: BLE001 —— Redis 读失败时写路径必须拒绝
        _apply_item(item, "failed", reason="lock_error",
                    detail={"error": type(exc).__name__})
        item["duration_sec"] = round(time.monotonic() - started, 3)
        return
    while not acquired:
        if time.monotonic() >= deadline:
            _apply_item(item, "failed", reason="per_host_lock_busy")
            item["duration_sec"] = round(time.monotonic() - started, 3)
            return
        time.sleep(0.3)
        try:
            acquired = lock.try_acquire(switch_id)
        except Exception as exc:  # noqa: BLE001
            _apply_item(item, "failed", reason="lock_error",
                        detail={"error": type(exc).__name__})
            item["duration_sec"] = round(time.monotonic() - started, 3)
            return
    renewer.track(switch_id)
    dev = None
    before_sha = None
    # 票据里带包 id：apply 不再写死 trap-target（B 例外通道，pack 2 复用同一张票流程）。
    pack = cp.get_pack(plan.get("pack") or PACK_ID)
    commands_sent: list[str] = []
    try:
        dev = (session_factory or (lambda sw: DeviceSession(sw, keys)))(switch)
        facts = dev.read_facts()
        before_sha = checksum_of(facts.config_text)
        result = pack.plan(facts, address=address, user=user)
        if (not result.prereq.ok
                and result.prereq.code == cp.FIRMWARE_NOT_TESTED
                and plan.get("risk_confirmed")):
            # 与 dry-run 同口径：例外通道票据显式豁免固件白名单（审计已在
            # dry-run 记录确认）；apply 重读现状后按同一豁免重算。
            result = pack.plan(facts, address=address, user=user,
                               skip_firmware_gate=True)
        if not result.prereq.ok:
            _apply_item(item, "refused", reason=result.prereq.code,
                        detail=result.prereq.detail,
                        before_sha=before_sha, startup_saved=False)
            return
        if result.noop_reason:
            # 票据 planned 之后、apply 之前有人把配置补齐了：这一台没有可写的动作。
            # 记 `noop` 而不是 `applied`——`applied` 必须意味着设备接受了本包的命令。
            _apply_item(item, "noop", reason=result.noop_reason,
                        detail=result.prereq.detail,
                        commands_sent=[], undo_commands=[], before_sha=before_sha,
                        after_sha=before_sha, startup_saved=False)
            return
        if lock.renew_failed(switch_id):
            _apply_item(item, "failed", reason="lock_renew_failed",
                        before_sha=before_sha, startup_saved=False)
            return

        # 逐条下发（pack 2 最多三条：notify-view 追加 / 全局开关 / feature 开关），
        # 每条都过 CLI feedback 门禁；需要交互确认的包由 pack.confirm_prompt 声明，
        # 通道只在回显里真出现提示时才应答。
        for command in result.commands:
            echo = dev.send_config_line(command, confirm_prompt=pack.confirm_prompt)
            commands_sent.append(command)
            feedback = parse_cli_feedback(echo)
            if lock.renew_failed(switch_id):
                _apply_item(item, "failed", reason="lock_renew_failed",
                            detail={"cli_ok": feedback.ok,
                                    "feedback_errors": list(feedback.errors)},
                            commands_sent=list(commands_sent), before_sha=before_sha,
                            startup_saved=False)
                return
            if not feedback.ok:
                _apply_item(item, "failed", reason="cli_error",
                            detail={"feedback_errors": list(feedback.errors),
                                    "feedback_lines": list(feedback.error_lines)},
                                commands_sent=list(commands_sent), before_sha=before_sha,
                                startup_saved=False)
                return

        readback_ok, readback_detail = pack.readback_ok(dev, address=address, user=user)
        after_sha = before_sha
        try:
            after_sha = checksum_of(dev.read_config())
        except Exception:  # noqa: BLE001 —— 读回失败不改变已写入的事实
            pass
        if not readback_ok:
            _apply_item(item, "failed", reason="readback_mismatch",
                        detail={"readback": readback_detail},
                        commands_sent=list(commands_sent), before_sha=before_sha,
                        after_sha=after_sha, startup_saved=False)
            return
        _apply_item(item, "applied", reason=None,
                    detail={"readback": readback_detail},
                    commands_sent=list(commands_sent),
                    undo_commands=list(result.undo_commands),
                    before_sha=before_sha, after_sha=after_sha, startup_saved=False)
    except DeviceReadError as exc:
        _apply_item(item, "failed", reason=exc.code, detail=exc.detail,
                    before_sha=before_sha, startup_saved=False)
    except ValueError as exc:
        _apply_item(item, "failed", reason="system_view_failed",
                    detail={"error": str(exc)[:300]}, before_sha=before_sha,
                    startup_saved=False)
    except Exception as exc:  # noqa: BLE001 —— 单台异常不许让整票丢失其它台的结果
        _apply_item(item, "failed", reason="apply_error",
                    detail={"error": type(exc).__name__}, before_sha=before_sha,
                    startup_saved=False)
    finally:
        if dev is not None:
            dev.close()
        try:
            renewer.untrack(switch_id)
        except Exception:  # noqa: BLE001
            pass
        try:
            lock.release(switch_id)
        except Exception:  # noqa: BLE001 —— 释放失败不能盖住真正的下发结果
            pass
        item["duration_sec"] = round(time.monotonic() - started, 3)


def _finalize(session: Session, row: ApiIdempotency, plan: dict, started: datetime,
              ip_source: str | None, client_id: int) -> dict:
    finished = db.utcnow()
    items = plan.get("items", [])
    summary = {
        state: sum(1 for item in items if item.get("state") == state)
        for state in ("planned", "noop", "refused", "applied", "failed")
    }
    if summary["failed"]:
        final = "failed"
    elif summary["applied"] or summary["noop"]:
        # 只有 noop 的票也是「跑完了、没有可写的动作」；per-item 的 noop 才是
        # 「有没有真写设备」的真相，不许把它折成 applied。
        final = "applied"
    else:
        final = "refused"
    plan["op_state"] = final
    plan["summary"] = summary
    plan["finished_at"] = db.iso(finished)
    plan["duration_sec"] = _duration(started, finished)
    row.op_state = final
    row.response_status = 200
    row.response_body = json.dumps(plan, ensure_ascii=False)

    client = session.get(ApiClient, client_id)
    operator = client.client_name if client is not None else f"client:{client_id}"
    _audit(
        session, operator, "trap_target_apply", "trap_target", plan.get("ticket_id", ""),
        {
            "pack": plan.get("pack"),
            "form": plan.get("form"),
            "target_address": plan.get("target_address"),
            "security_name": plan.get("security_name"),
            "dry_run_digest": plan.get("dry_run_digest"),
            "summary": summary,
            "items": [
                {"switch_id": item.get("switch_id"), "state": item.get("state"),
                 "reason": item.get("reason"), "startup_saved": item.get("startup_saved")}
                for item in items
            ],
        },
        finished,
        ip_source,
    )
    session.add(TaskRun(
        task_name=TASK_NAME,
        switch_id=None,
        status=final,
        message=json.dumps({
            "ticket_id": plan.get("ticket_id"),
            "duration_sec": plan["duration_sec"],
            "summary": summary,
            "items": [
                {"switch_id": item.get("switch_id"), "state": item.get("state"),
                 "reason": item.get("reason")}
                for item in items
            ],
        }, ensure_ascii=False, default=str),
        started_at=started,
        finished_at=finished,
    ))
    session.commit()
    return plan
