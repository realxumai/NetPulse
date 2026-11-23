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
import re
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


#: `save` 成功的回显形态。**不能只认 `successfully`**：`V100R006C05`（241.21）
#: 保存成功后只说 `Now saving the current configuration to the slot 0 .`
#: ——`0` 与 `.` 之间还有一个空格，一个 `successfully` 都没有。
#: 2026-11-10 现场：设备**真的存进去了**（`display saved-configuration` 里
#: target-host 在位），票却判 `ok=False`，界面把 `[Y/N]` 那半句当失败原因展示，
#: 人以为是「卡在等 Y」。
_SAVE_OK_RX = re.compile(
    r"successfully|now saving the current configuration|"
    r"saved the configuration|configuration is saved", re.I)

#: 明确的失败字样。命中就不再往下猜，也**不许**被「配置复核」翻案——
#: 回显说没存成，配置却恰好一致（本来就是一致的），翻案会把真失败说成成功。
_SAVE_BAD_RX = re.compile(
    r"unrecognized command|wrong parameter|error:|failed|no enough space|"
    r"insufficient|permission denied|too many parameters", re.I)

#: 交互确认提示：`[Y/N]` / `[y/n]` / `(y/n)` / `[Y/N]:`。
_SAVE_ASK_RX = re.compile(r"\[\s*y\s*/\s*n\s*\]|\(\s*y\s*/\s*n\s*\)", re.I)


def _snmp_lines(text: str) -> list[str]:
    """配置文本里的 `snmp-agent` 行（去缩进、排序）。

    `display current-configuration` 的行首有空格，`display saved-configuration`
    没有；顺序也可能不同。所以按「集合」比，不按原文比。
    """
    return sorted(line.strip() for line in (text or "").splitlines()
                  if line.strip().startswith("snmp-agent"))


def fingerprint(*, switch_ids: list[int], address: str, user: str,
                pack: "cp.ConfigPack | cp.LinkTrapPack" = PACK, risk_confirmed: bool = False) -> str:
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

    def __init__(self, switch, keys, *, conn_timeout: int | None = None):
        from netpulse.enforce_service import close_channel, connect

        self.switch = switch
        self._close_channel = close_channel
        try:
            self.channel = (connect(switch, keys, conn_timeout=conn_timeout)
                            if conn_timeout else connect(switch, keys))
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

    def read_facts(self, *, read_trap: bool = True) -> cp.DeviceFacts:
        """读一台的下发前置事实。

        `read_trap=False` 只为不需要 trap 前置的包（隔离 VLAN）：仍读 running
        config，但**不执行** `display snmp-agent trap all` 与 engineID 读取。
        那两条失败会让「建 VLAN」被 trap 的故障挡住，两件事本无依赖。
        """
        config = self.read_config()
        return cp.DeviceFacts(
            switch_id=self.switch.id,
            name=self.switch.name,
            ip_address=self.switch.ip_address,
            vendor=self.switch.vendor,
            firmware=self.switch.firmware_version,
            engine_id_db=self.switch.snmp_engine_id,
            config_text=config,
            trap_all_text=self.read_trap_all() if read_trap else "",
            live_engine_id=self.read_engine_id() if read_trap else None,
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

    def _timing(self, conn, command: str, read_timeout: int) -> str:
        """发一条命令，**原始回显照收**（不剥提示符、不剥命令回显）。

        剥掉就看不到 `[Y/N]` 与 `Now saving …` 的相对位置，也就判不出
        「要不要答 Y」和「答完还没读完」这两件事。
        """
        return str(conn.send_command_timing(
            command, read_timeout=read_timeout,
            strip_prompt=False, strip_command=False))

    def _to_user_view(self, conn) -> str:
        """回到用户视图。下发刚结束时在 `[sysname]`，直接 `save` 会
        `Unrecognized command`。

        `find_prompt()` 可用时按提示符判（`>` 结尾即用户视图），否则退回
        「`return` 的回显里还有 `[` 就再退一层」。
        """
        text = ""
        find_prompt = getattr(conn, "find_prompt", None)
        # **最多两次**：下发命令都在系统视图，退一层就到用户视图；第二次是
        # 「上一次回显里还带 `[`」的兜底。多发一次会把 `save` 的回显吃掉
        # （老夹具 `[SW-1]` 那条用例正是这么暴露出来的）。
        for _ in range(2):
            if callable(find_prompt):
                try:
                    if str(find_prompt() or "").rstrip().endswith(">"):
                        break
                except Exception:  # noqa: BLE001 —— 读提示符失败不阻断保存
                    pass
            out = self._timing(conn, "return", 10)
            text += out
            if not callable(find_prompt) and "[" not in out:
                break
        return text

    def _drain_save_output(self, conn, text: str, *, rounds: int = 40) -> str:
        """把 `Y` 之后还在路上的回显读干净。

        实测（`V100R006C05` / 241.21）：`send_command_timing("Y")` **只回一个
        `Y`**，`Now saving the current configuration to the slot 0 .` 在**下一段**
        输出里（保存本身要 2 秒左右）。只调一次就下结论，必然把真保存读成失败——
        这就是 2026-11-10 用户看到的「按 Y 被拦住」。

        窗口 = 连续 10 次空读（约 5 秒）。太短会漏（0.9 秒实测不够），
        太长则每台慢 20 秒；漏了还有 `_saved_matches_running()` 兜底，
        所以这里宁可短一点。
        """
        read = getattr(conn, "read_channel", None)
        if not callable(read):
            return text
        empty_streak = 0
        for _ in range(rounds):
            if _SAVE_OK_RX.search(text) or _SAVE_BAD_RX.search(text):
                break
            try:
                chunk = read()
            except Exception:  # noqa: BLE001 —— 读通道断了不影响已读到的事实
                break
            if chunk:
                text += str(chunk)
                empty_streak = 0
                continue
            empty_streak += 1
            if empty_streak >= 10:      # 连续十次没东西，别再空等
                break
            time.sleep(0.5)
        return text

    def _saved_matches_running(self) -> tuple[bool, dict]:
        """`save` 之后的事实复核：**启动配置与运行配置的 snmp 段是否一致**。

        这是「重启后会不会丢」最硬的判据，比回显措辞可靠（回显可能被截断，
        这代固件还根本不说 `successfully`）。但它证明的是「现在两份一致」，
        不证明「这次写成功了」⇒ 只在**没有明确失败字样**时用它兜底，
        且结论里必须写清依据（`basis`）。
        """
        try:
            running = self.read_config()
            saved = self._display("display saved-configuration | include snmp-agent", 90)
        except DeviceReadError:
            return False, {}
        want, got = _snmp_lines(running), _snmp_lines(saved)
        detail = {"running_snmp_lines": len(want), "saved_snmp_lines": len(got)}
        return bool(want) and want == got, detail

    def save_startup(self) -> dict:
        """`save`：把运行配置写入启动配置（§30.16，用户明确要的「保存」按钮）。

        **与下发严格分开**：下发默认不保存（V7 §21.6.6 第 7 条），保存是一次独立
        的、显式的确认动作。五条实现纪律（4、5 是 2026-11-10 现场补的）：

        1. 先 `return` 回到用户视图——`save` 不是系统视图命令，在下发刚结束的
           会话里直接发会得到 `Unrecognized command`；
        2. `[Y/N]` 只在**回显里真出现**时才答 `Y`（老 VRP 会问，新固件直接存）；
        3. 判定只认回显里的成功字样，**不把「命令发出去了」当成保存成功**——
           这正是 2026-11-07 `trap enable` 假成功的同一类坑；
        4. **答完 `Y` 必须继续读通道**：保存的开始/结束字样在下一段输出里，
           一次 `send_command_timing` 就下结论，会把真保存读成失败；
        5. **成功形态不止 `successfully`**：`V100R006C05` 只说
           `Now saving the current configuration to the slot 0 .`。
           回显既无成功也无失败字样时，用「启动配置与运行配置的 snmp 段一致」
           复核，结论里写清依据 `basis`（`echo` / `saved_config`）。
        """
        conn = getattr(self.channel, "conn", None)
        if conn is None:
            raise DeviceReadError(cp.DEVICE_UNREACHABLE, {"error": "no_channel"})
        try:
            text = self._to_user_view(conn)
            text += self._timing(conn, "save", 30)
            if _SAVE_ASK_RX.search(text) and not _SAVE_OK_RX.search(text):
                text += self._timing(conn, "Y", 20)
            text = self._drain_save_output(conn, text)
        except DeviceReadError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise DeviceReadError(cp.DEVICE_UNREACHABLE,
                                  {"error": type(exc).__name__}) from exc

        if _SAVE_OK_RX.search(text) and not _SAVE_BAD_RX.search(text):
            return {"ok": True, "basis": "echo", "output": text[-1500:]}
        if _SAVE_BAD_RX.search(text):
            return {"ok": False, "reason": "cli_error", "output": text[-1500:]}
        matched, detail = self._saved_matches_running()
        if matched:
            return {"ok": True, "basis": "saved_config",
                    "detail": {"saved_config_recheck": detail},
                    "output": text[-1500:]}
        return {"ok": False, "reason": "save_unconfirmed",
                "detail": {"saved_config_recheck": detail},
                "output": text[-1500:]}

    def close(self) -> None:
        try:
            self._close_channel(self.channel)
        except Exception:  # noqa: BLE001 —— 关连接失败不该盖住真正的结果
            pass


def read_device(switch, keys, *, read_trap: bool = True) -> cp.DeviceFacts:
    """dry-run 的单台读取入口（只读）。apply 复用 `DeviceSession`。"""
    session = DeviceSession(
        switch, keys, conn_timeout=fp_timeout(getattr(switch, "firmware_version", None)))
    try:
        return session.read_facts(read_trap=read_trap)
    finally:
        session.close()


def _delivery_warnings(config_text: str, checks: list[dict] | None = None) -> list[str]:
    """§30.18：**「本包不用发命令」不等于「trap 送得到」**。

    `snmp-link-trap` 的判据里没有 target-host（pack 1 的职责），所以「三块前置
    就绪 ⇒ noop」会被读成「已经通了」。`241.21` 实测：预演无需下发、复核三项全过，
    设备上却一条 target-host 都没有，人跑去设备找接收地址找不到（2026-11-10）。

    本函数只出**一句话的实话**，不参与 `planned/noop` 判定、不改 `all_ok`：
    本包补不了 target-host，把送达问题变成阻断，只会让人连前置都补不上
    （顺序是「先 pack 2 后 pack 1」）。pack 1 自己就有 blocking 的 target_host
    核对项，不在这里重复说。
    """
    if checks and any(check.get("key") == "target_host" and check.get("blocking")
                      for check in checks):
        return []
    text = cp.delivery_warning(cp.trap_delivery_state(config_text))
    return [text] if text else []


def _item(switch_id: int, name: str, ip_address: str, state: str, *,
          reason: str | None = None, detail: dict | None = None,
          commands: list[str] | None = None, undo: list[str] | None = None,
          warnings: list[str] | None = None) -> dict:
    item = {
        "switch_id": switch_id,
        "name": name,
        "ip_address": ip_address,
        "state": state,
        "reason": reason,
        "reason_text": cp.guidance(reason) if reason else "",
        "detail": detail or {},
        # 恒为列表（可为空）：界面按 `item.warnings` 直说，不必猜有没有这个键。
        "warnings": warnings or [],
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


def _normalize_inputs(ticket_id, switch_ids, address, user, *, pack=None):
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
    # §30.13（2026-11-09）：**只有命令里真的要写 target-host 的包**才把 IPv4
    # 地址当必填。`snmp-link-trap` 补的是 notify-view / 全局 / IFNET 开关，界面
    # 不显示地址框、命令也不含地址；产品未配置 TRAP_RECEIVE_ADDRESS 时前端会
    # 传空串，旧逻辑在这里无条件校验就报 400 `target_address`（用户只看到字段名）。
    # 仍然守两条：securityname 必须合法（usm-user 前置要用），以及调用方只要
    # 传了非空地址就必须是合法 IPv4——票据指纹与审计会记它，脏值不许进。
    # §30.26：`config_pack` 只有 `PACKS` / `get_pack()`，没有 `PACK`。这里原来
    # 靠唯一调用点总是传 `pack` 短路才没炸，一旦 verify/save 复用本函数就是
    # `AttributeError`（还可能被上层吞成 `device_unreachable`）。用本模块的
    # `PACK`（`cp.get_pack(PACK_ID)`）兜底，语义与默认包一致。
    pack = pack or PACK
    raw_address = address if isinstance(address, str) else ""
    user_text = user.strip() if isinstance(user, str) else ""
    if getattr(pack, "needs_target_address", True) or raw_address.strip():
        try:
            cp.validate_target(raw_address, user_text)
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
    elif getattr(pack, "needs_user", True):
        try:
            cp.validate_user(user_text)
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
    return ticket_id, ids, raw_address.strip(), user_text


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
    ticket_id, ids, address, user = _normalize_inputs(
        ticket_id, switch_ids, address, user, pack=pack)
    digest = fingerprint(switch_ids=ids, address=address, user=user,
                         pack=pack, risk_confirmed=risk_confirmed)
    reader = reader or (lambda switch: read_device(
        switch, keys, read_trap=getattr(pack, "needs_trap_facts", True)))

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
            warnings = (_delivery_warnings(facts.config_text)
                        if getattr(pack, "needs_trap_facts", True) else [])
            if result.noop_reason:
                items.append(_item(switch.id, switch.name, switch.ip_address, "noop",
                                   reason=result.noop_reason, detail=result.prereq.detail,
                                   warnings=warnings))
                continue
            if not result.undo_commands:
                warnings.append("本固件没有已登记的撤销形态：票据不提供撤销参考，"
                                "恢复请按设备现行配置人工核对（§30.28）")
            items.append(_item(
                switch.id, switch.name, switch.ip_address, "planned",
                detail=result.prereq.detail,
                commands=list(result.commands),
                undo=list(result.undo_commands),
                warnings=warnings))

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
                detail: dict | None = None, reason_text: str | None = None,
                **extra) -> None:
    item["state"] = state
    item["reason"] = reason
    # `reason_text` 只在需要把**判定码**也写进那句话时覆盖（读回没判出结论时，
    # 人看不到 detail，码只能进这句话里）。
    item["reason_text"] = (reason_text if reason_text is not None
                           else (cp.guidance(reason) if reason else ""))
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
        dev = (session_factory or (lambda sw: DeviceSession(
            sw, keys, conn_timeout=fp_timeout(getattr(sw, "firmware_version", None)))))(switch)
        # 不读 trap 的包才传 `read_trap=False`；trap 包保持无参调用，
        # 现有测试/替身与生产路径的行为都不变。
        facts = (dev.read_facts() if getattr(pack, "needs_trap_facts", True)
                 else dev.read_facts(read_trap=False))
        before_sha = checksum_of(facts.config_text)
        result = pack.plan(facts, address=address, user=user)
        # 例外通道的豁免是**票据级**的：写前豁免了固件白名单，读回必须同口径，
        # 否则白名单外的固件写成功了也会被判 `readback_mismatch`（2026-11-10 `241.21`）。
        gate_override = False
        if (not result.prereq.ok
                and result.prereq.code == cp.FIRMWARE_NOT_TESTED
                and plan.get("risk_confirmed")):
            # 与 dry-run 同口径：例外通道票据显式豁免固件白名单（审计已在
            # dry-run 记录确认）；apply 重读现状后按同一豁免重算。
            gate_override = True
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

        readback_ok, readback_detail = pack.readback_ok(
            dev, address=address, user=user, skip_firmware_gate=gate_override)
        after_sha = None
        try:
            after_sha = checksum_of(dev.read_config())
        except Exception:  # noqa: BLE001 —— 读不到是「不知道」，不是「指纹 A → A」
            after_sha = None
        if not readback_ok:
            reason = cp.readback_reason(readback_detail)
            code = (readback_detail or {}).get("reason") or "unknown"
            _apply_item(item, "failed", reason=reason,
                        reason_text=(cp.guidance(reason) + f"（读回判定码：{code}）"
                                     if reason == cp.READBACK_BLOCKED else None),
                        detail={"readback": readback_detail,
                                "readback_config_failed": after_sha is None},
                        commands_sent=list(commands_sent), before_sha=before_sha,
                        after_sha=after_sha, startup_saved=False)
            return
        _apply_item(item, "applied", reason=None,
                    detail={"readback": readback_detail,
                            "readback_config_failed": after_sha is None},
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


# —— 下发后的二次核对与保存启动配置（§30.16，2026-11-09）——
#
# 用户问的是两件具体的事：① 下发完能不能当场再核一遍「到底对不对」；
# ② 能不能给一个按钮直接把这次的配置存成启动配置。
#
# 两条都属于「下发之后」的独立动作，**不并入 apply**：
# apply 的语义是「设备接受了本包的命令」，读回门禁已在 `_apply_one` 里做过；
# 再核一遍是另一个时刻的读数（人可能刚手工改过、或想确认现场），把它塞进
# apply 会让「有没有写成功」与「现在是不是还这样」混成一件事。
# 保存更是一次独立的写操作，必须单独确认、单独审计。

VERIFY_TASK_NAME = "trap_target_verify"


def _trap_verify_checks(pack, facts, *, address: str, user: str,
                        firmware: str | None) -> list[dict]:
    """按**包的目标**给出核对项。`blocking=False` 的是上下文读数，不参与结论。

    trap-target 的目标只有一件事：target-host 指到本机接收地址；
    snmp-link-trap 的目标是三块前置，其中 feature 开关的真值**只**在设备
    `display snmp-agent trap all` 的 Current 列（离线备份看不到，§30.15）。
    """
    from netpulse import firmware_profiles as fp
    from netpulse import switch_capability as sc

    cap = sc.trap_capability(facts.config_text, firmware=firmware)
    detail = cap.detail or {}
    missing = list(detail.get("missing") or [])
    targets = list(detail.get("target_hosts") or [])
    view_ok = "notify-view" not in missing
    global_ok = "全局开关在 disable" not in missing

    if pack.id == cp.TRAP_TARGET_ID:
        return [
            {"key": "target_host", "blocking": True,
             "label": "target-host 指向本机接收地址",
             "ok": bool(address) and address in targets,
             "detail": {"expected": address, "target_hosts": targets}},
            {"key": "notify_view", "blocking": False,
             "label": "notify-view 覆盖链路 trap（上下文）",
             "ok": view_ok, "detail": {"missing": missing}},
            {"key": "global_switch", "blocking": False,
             "label": "全局 snmp-agent trap enable（上下文）",
             "ok": global_ok, "detail": None},
        ]

    names = fp.link_trap_names_for(firmware)
    states = {name: cp.trap_feature_state(facts.trap_all_text, name) for name in names}
    feature_ok = bool(names) and all(
        state and state[1].lower() == "on" for state in states.values())
    return [
        {"key": "notify_view", "blocking": True,
         "label": "notify-view 覆盖链路 trap",
         "ok": view_ok, "detail": {"missing": missing}},
        {"key": "global_switch", "blocking": True,
         "label": "全局 snmp-agent trap enable",
         "ok": global_ok, "detail": None},
        {"key": "link_feature", "blocking": True,
         "label": "链路通知开关（设备 trap all 的 Current 列）",
         "ok": feature_ok,
         "detail": {"names": list(names),
                    "states": {k: list(v) if v else None for k, v in states.items()}}},
    ]


def verify_ticket(engine, *, client_id: int, ticket_id: str, keys,
                  session_factory=None) -> dict:
    """按票据**重读设备**核对结果。**只读**：一条写命令都不发。

    与 dry-run 的区别是时刻与目的：dry-run 是「还没写，算计划」；这里是
    「写完了／别人又改过，现在到底是不是这个样子」。所以判据取的是**设备此刻
    的原文**，而不是票据里的旧读数。
    """
    if not enabled():
        raise ApiError(409, "config_push_disabled")
    if not isinstance(ticket_id, str) or not ticket_id.strip():
        raise ApiError(400, "ticket_id")
    ticket_id = ticket_id.strip()

    with Session(engine) as session:
        row = _ticket_row(session, client_id, ticket_id)
        if row is None:
            raise ApiError(404, "ticket")
        plan = json.loads(row.response_body or "{}")
        if not plan.get("items"):
            raise ApiError(409, "ticket_state")
        try:
            pack = cp.get_pack(plan.get("pack") or PACK_ID)
        except ValueError as exc:
            raise ApiError(409, "ticket") from exc
        address = plan.get("target_address") or ""
        user = plan.get("security_name") or ""
        results = []
        for item in plan.get("items", []):
            switch = session.get(Switch, int(item.get("switch_id") or 0))
            entry = {"switch_id": item.get("switch_id"),
                     "name": item.get("name") or (switch.name if switch else ""),
                     "ip_address": item.get("ip_address") or (switch.ip_address if switch else ""),
                     "apply_state": item.get("state"),
                     "startup_saved": item.get("startup_saved")}
            if switch is None or not switch.is_active:
                entry.update({"ok": False, "state": "unknown",
                              "reason": cp.SWITCH_NOT_FOUND, "checks": []})
                results.append(entry)
                continue
            factory = session_factory or (
                lambda sw: DeviceSession(
                    sw, keys,
                    conn_timeout=fp_timeout(sw.firmware_version)))
            dev = None
            try:
                dev = factory(switch)
                facts = dev.read_facts()
                checks = _trap_verify_checks(
                    pack, facts, address=address, user=user,
                    firmware=switch.firmware_version)
                ok = all(check["ok"] for check in checks if check.get("blocking"))
                entry.update({"ok": ok, "state": "verified" if ok else "mismatch",
                              "checks": checks,
                              "warnings": _delivery_warnings(facts.config_text, checks),
                              "trap_all_read": bool(facts.trap_all_text)})
            except DeviceReadError as exc:
                entry.update({"ok": False, "state": "unreachable",
                              "reason": exc.code, "detail": exc.detail, "checks": []})
            except Exception as exc:  # noqa: BLE001 —— 一台读失败不影响另一台
                entry.update({"ok": False, "state": "unreachable",
                              "reason": cp.DEVICE_UNREACHABLE,
                              "detail": {"error": type(exc).__name__}, "checks": []})
            finally:
                if dev is not None:
                    dev.close()
            results.append(entry)

        _audit(session, f"client:{client_id}", VERIFY_TASK_NAME, "trap_target",
               ticket_id,
               {"pack": pack.id, "summary": [
                   {"switch_id": item["switch_id"], "state": item["state"],
                    "ok": item["ok"]} for item in results]},
               db.utcnow(), None)
        session.commit()

    return {
        "ticket_id": ticket_id,
        "pack": pack.id,
        "pack_label": pack.id,
        "verified_at": db.iso(db.utcnow()),
        "items": results,
        "all_ok": bool(results) and all(item.get("ok") for item in results),
    }


def fp_timeout(firmware: str | None) -> int | None:
    """慢固件的最小建链超时（未建档 ⇒ None，走默认）。"""
    from netpulse import firmware_profiles as fp

    return fp.min_conn_timeout_for(firmware)


def save_startup_config(engine, *, client_id: int, client_name: str,
                        switch_id: int, keys, now: datetime,
                        ip_source: str | None = None,
                        ticket_id: str | None = None,
                        confirm: bool = False,
                        session_factory=None, lock=None,
                        renewer_factory=None) -> dict:
    """把**这台设备**的运行配置存成启动配置（`save`）。

    三条闸门，缺一不可：`confirm is True`（显式确认）、厂商/在册校验、
    成功与否只看设备回显。审计无论成败都落一条——「谁在什么时候尝试过保存」
    本身就是现场排障要的证据。

    保存成功后若带了 `ticket_id`，把票据里该台的 `startup_saved` 置真，
    这样界面上的「重启后会丢」警示会消失（它读的就是这个字段）。

    **并发保护（§30.28 B3）**：`save` 与 `apply` 同用一把 per-host 写锁，进锁后才
    开 SSH——否则 `save` 可能和正在下发配置的 `apply_ticket` 同一台设备上并发写。
    Redis 不可用（拿不到锁）时按 `redis_unavailable` 拒绝，不降级成裸写。
    """
    if not enabled():
        raise ApiError(409, "config_push_disabled")
    if confirm is not True:
        raise ApiError(400, "confirm")
    try:
        switch_id = int(switch_id)
    except (TypeError, ValueError) as exc:
        raise ApiError(400, "switch_id") from exc

    with Session(engine) as session:
        switch = session.get(Switch, switch_id)
        if switch is None or not switch.is_active:
            raise ApiError(404, "switch")
        if (switch.vendor or "").lower() != "huawei":
            raise ApiError(400, "unsupported_vendor")
        name, ip_address, firmware = switch.name, switch.ip_address, switch.firmware_version

    # 写锁：与 apply_ticket 同一把。拿不到（Redis 不可用）就拒绝，不裸写。
    if lock is None:
        try:
            lock = _write_lock()
        except Exception as exc:  # noqa: BLE001 —— 写路径必须拒绝
            with Session(engine) as session:
                _audit(session, client_name, "trap_target_save_startup", "switch",
                       switch_id, {"ok": False, "reason": "redis_unavailable",
                                   "detail": {"error": type(exc).__name__}},
                       now, ip_source)
                session.commit()
            return {"switch_id": switch_id, "name": name, "ip_address": ip_address,
                    "firmware": firmware, "saved": False, "basis": None,
                    "reason": "redis_unavailable",
                    "detail": {"error": type(exc).__name__}, "output": "",
                    "elapsed_sec": 0.0}
    acquired = False
    renewer = None
    try:
        acquired = lock.try_acquire(switch_id)
    except Exception as exc:  # noqa: BLE001
        acquired = False
    if not acquired:
        with Session(engine) as session:
            _audit(session, client_name, "trap_target_save_startup", "switch",
                   switch_id, {"ok": False, "reason": "per_host_lock_busy"},
                   now, ip_source)
            session.commit()
        return {"switch_id": switch_id, "name": name, "ip_address": ip_address,
                "firmware": firmware, "saved": False, "basis": None,
                "reason": "per_host_lock_busy", "detail": {}, "output": "",
                "elapsed_sec": 0.0}

    renewer = (renewer_factory or _default_renewer)(lock)
    try:
        renewer.start()
    except Exception as exc:  # noqa: BLE001
        with Session(engine) as session:
            _audit(session, client_name, "trap_target_save_startup", "switch",
                   switch_id, {"ok": False, "reason": "lock_error",
                               "detail": {"error": type(exc).__name__}},
                   now, ip_source)
            session.commit()
        try:
            lock.release(switch_id)
        except Exception:  # noqa: BLE001
            pass
        return {"switch_id": switch_id, "name": name, "ip_address": ip_address,
                "firmware": firmware, "saved": False, "basis": None,
                "reason": "lock_error", "detail": {"error": type(exc).__name__},
                "output": "", "elapsed_sec": 0.0}
    renewer.track(switch_id)

    factory = session_factory or (
        lambda sw: DeviceSession(sw, keys, conn_timeout=fp_timeout(sw.firmware_version)))
    dev = None
    started = time.monotonic()
    try:
        dev = factory(switch)
        outcome = dev.save_startup()
    except DeviceReadError as exc:
        outcome = {"ok": False, "reason": exc.code, "detail": exc.detail, "output": ""}
    except Exception as exc:  # noqa: BLE001
        outcome = {"ok": False, "reason": "save_error",
                   "detail": {"error": type(exc).__name__}, "output": ""}
    finally:
        if dev is not None:
            dev.close()
        try:
            renewer.untrack(switch_id)
        except Exception:  # noqa: BLE001
            pass
        try:
            lock.release(switch_id)
        except Exception:  # noqa: BLE001 —— 释放失败不能盖住真正的保存结果
            pass
        try:
            renewer.stop()
        except Exception:  # noqa: BLE001
            pass

    elapsed = round(time.monotonic() - started, 3)
    with Session(engine) as session:
        _audit(session, client_name, "trap_target_save_startup", "switch", switch_id,
               {"ok": bool(outcome.get("ok")),
                "reason": outcome.get("reason"),
                "basis": outcome.get("basis"),
                "ticket_id": ticket_id,
                "elapsed_sec": elapsed,
                "output_tail": (outcome.get("output") or "")[-300:]},
               now, ip_source)
        if outcome.get("ok") and ticket_id:
            row = _ticket_row(session, client_id, ticket_id)
            # 只有已 applied 的票才配标 startup_saved（§30.27）：未 applied 的票
            # 被标上会让界面误清「重启后会丢」的警示。
            # **条件更新（§30.28 B3）**：`UPDATE ... WHERE op_state='applied'`，
            # 防止与并发中的 apply 回写互相覆盖（apply 在逐台写 response_body，
            # 这里的无条件读改写会把它刚写的 applied 结果覆盖回旧 plan）。
            if (row is not None and row.op_state == "applied"
                    and row.response_body):
                plan = json.loads(row.response_body)
                touched = False
                for item in plan.get("items", []):
                    if int(item.get("switch_id") or 0) == switch_id:
                        item["startup_saved"] = True
                        touched = True
                if touched:
                    session.execute(
                        update(ApiIdempotency)
                        .where(ApiIdempotency.id == row.id,
                               ApiIdempotency.op_state == "applied")
                        .values(response_body=json.dumps(plan, ensure_ascii=False)))
        session.commit()

    return {"switch_id": switch_id, "name": name, "ip_address": ip_address,
            "firmware": firmware, "saved": bool(outcome.get("ok")),
            # `basis`：凭什么判的。`echo` = 回显确认；`saved_config` = 回显没读到
            # 成功字样，但启动配置与运行配置的 snmp 段一致（这代固件不说
            # `successfully` 时的正路）。界面必须把这个区别说出来，
            # 否则「保存成功」在两种证据强度上被拉平。
            "basis": outcome.get("basis"),
            "reason": outcome.get("reason"), "detail": outcome.get("detail"),
            "output": outcome.get("output") or "", "elapsed_sec": elapsed}
