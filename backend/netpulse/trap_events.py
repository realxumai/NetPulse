"""trap 事件的持久化（第 30 张表，V7 §3.2 / §3.4）。

## 为什么要有这一层

接收端原本只写两个地方：Redis 的 `netpulse:trap:recent`（LPUSH + LTRIM 500 条）
与每分钟一行 `task_runs`。前者是**环形缓冲**——重启就空、不能按时间区间查、
按口查还得全量拉回来自己筛；后者**只有计数没有事件**。
所以「昨天 14:32 那个口 up 过没有」这个问题，在 2026-11-06 之前**没有任何地方能回答**。

界面要回答它，而界面的判据必须是持久事实。本模块就是那条落库路径。

## 三条硬约束

**① 批量写，不是一包一 INSERT。** 一次插拔实测三条通知、批量下发时每秒十几到几十条；
§4.3.8 记过「一轮 7.2 秒被写库拖到 435.9 秒」。所以走内存缓冲 + 1 秒 / 50 条 flush，
**库慢不阻塞收包**——flush 失败把这一批放回缓冲，接收端照收不误。

**② 哪些结局进表是有判据的**，见 `should_persist()`。`ignored_type`（VTY 登录那种）
**不落行只留计数**（V7 §3.3 第 0 条）：落进来之后，一次登录就能把「最近事件」冲掉。

**③ 字段一律先截断再写。** 达梦对超长字符串是**整条命令报错**，而这条路径是批量写——
一条超长会把同批的 49 条一起弄丢。`_clip()` 就是这个护栏，别为了「保持原样」去掉它。

**④ `port_name` 有两个来源，设备优先。** 首选 varbind 的 `ifDescr`（设备自己说的口名）；
老固件（`V100R006C05`）**不发这个 varbind**，此时按 `(switch_id, port_ifindex)` 到
`switch_ports` 反查补名（`port_name_fallback`）。两条纪律：
① **绝不覆盖设备给的名字**——设备说 `Ethernet0/0/1`、台账写 `Ethernet0/0/1`，
以设备为准，台账只是补空；
② 台账是**采集快照**，不是设备的实时事实：ifIndex 被设备重编号时，补出来的名字可能
是旧的。所以「补名」只补空、不参与任何判定（去抖 / 抑制 / 准入都只看 ifIndex）。

## 失败时的代价，写清楚

库不可用时事件进缓冲、缓冲满（`BUFFER_LIMIT`）后**丢新的并计数**。
这是故意选的：保留先到的、丢弃后到的，与「缓冲满就拒收」同向。
读数在 `stats()` 里能看到 `dropped` / `failed`，**不要让它变成看不见的静默丢包**。
"""

from __future__ import annotations

import logging
import threading
from collections import deque
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from netpulse import db
from netpulse import trap_throttle as tt
from netpulse.db import utcnow
from netpulse.errors import ApiError
from netpulse.models import TaskRun, TrapEvent

log = logging.getLogger(__name__)

#: 攒多久刷一次。**1 秒**：页面上「刚插的线」最多晚 1 秒出现，
#: 而每秒一次 executemany 对达梦是噪声级负载（正常一天几十条）。
FLUSH_INTERVAL_SEC = 1.0

#: 一次 executemany 最多多少行。50 是折中：再多单条语句的失败面变大，
#: 再少会让「一次插拔 3 条」也各发一次往返。
BATCH_LIMIT = 50

#: 缓冲上限。**满了丢新的**，见模块头「失败时的代价」。
BUFFER_LIMIT = 2000

#: 保留天数。事件是审计证据，但不是无限账本；由 `status_maintenance` 每 10 分钟
#: 搭班车删一次（`run_purge`），0 行删除也记一行 `task_runs`。
RETENTION_DAYS = 90

#: 清理在 `task_runs` 里的任务名。与滚动那三条并列，便于按 task_name 查。
TASK_PURGE = "trap_events_purge"

#: 默认**不进列表**的结局（界面上「显示被抑制的事件」勾上才出现）。
#:
#: 它们都是「我们主动丢掉的」，与 `undecoded` / `ifindex_mismatch` 那种
#: 「收到了但读不懂」必须分开：后者是故障证据，默认就要看见。
SUPPRESSED_OUTCOMES = (
    tt.SELF_LOOP,
    tt.SUPPRESSED_UPLINK,
    tt.SUPPRESSED_RECENT_COLLECT,
    tt.SUPPRESSED_DEBOUNCE,
    tt.SUPPRESSED_QUEUE_FULL,
)


def should_persist(outcome: str, event_type: str | None = None) -> bool:
    """这个结局要不要落一行。

    **只排除两类**：

    1. `ignored_type`：非链路、非故障的事件（VTY 登录/登出、DATASYNC 配置变更），
       一次登录就产生两三条，落进来会把「最近事件」变成「谁登过交换机」。
       它仍然计数（`trap_stats` 的 `ignored_type`），页面上以「另有 N 条已忽略」出现。
    2. **被去重掉的故障重复**（`suppressed_debounce` 且 `event_type` 是故障类）：
       设备对同一条光功率告警是每 10 分钟重发一次，按「抑制落行」的规矩写，
       一天就是一个实体 144 行**内容完全相同**的记录。抑制已经在计数里，
       而「它还在报」由 30 分钟后的下一行 `accepted` 表达。**计数不丢、行不刷屏**。

    其余全部落：`accepted` 是正题；`suppressed_*` 证明「收到了但被规则挡了」；
    `undecoded` / `ifindex_mismatch` / `misconfigured_mibs` 是**故障证据**——
    少了这一类，「收到了没解开」在界面上就与「设备没发」同形，正是 §3.2 要消灭的形状。
    """
    if outcome == tt.IGNORED_TYPE:
        return False
    if outcome == tt.SUPPRESSED_DEBOUNCE and (event_type or "") in tt.FAULT_TYPES:
        return False
    return True


def event_type_of(trap_oid: str | None) -> str | None:
    """`snmpTrapOID.0` → `link_up` / `link_down` / `entity_fault` / `entity_resume`，
    其余给 `other`。空值给 None（未解开）。"""
    # §30.26：`trap_throttle.classify_trap()` 与 `trap_stats._bucket_oid()` 都
    # 先 strip，说明带空白的 OID 是承认过的输入形态。这里原来不 strip ⇒ 同一条
    # 报文 `decide()` 判成 `entity_fault`、本函数却给 `other`：故障事件落错类型，
    # 且 `should_persist()` 按 other 分支照旧落行，30 分钟内重发会刷屏。
    oid = (trap_oid or "").strip()
    if not oid:
        return None
    return tt.WHITELIST.get(oid, "other")


def _clip(value, length: int):
    """按列长截断。达梦超长是整条报错，而这里是批量写（见模块头第 ③ 条）。"""
    if value is None:
        return None
    text = value if isinstance(value, str) else str(value)
    return text[:length]


def _naive_utc(value: datetime | None) -> datetime:
    """库里的 TIMESTAMP 不带时区，写之前一律转 naive UTC（`db.utcnow()` 同口径）。"""
    if value is None:
        return utcnow()
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def build_row(
    *,
    received_at: datetime | None,
    source_ip: str,
    outcome: str,
    normalized=None,
    switch_id: int | None = None,
    detail: str = "",
    security_name: str | None = None,
    engine_id: str | None = None,
    msg_id: int | None = None,
    port_name_fallback: str | None = None,
) -> dict | None:
    """把一条判定结果摊成一行。**不落库、不碰库**，所以判据全部测得到。

    `normalized` 可以是 None（`undecoded` 时连归一都没成功），
    所有字段用 `getattr` 取——**不许为了省一次判空就让调用方传假对象**。

    `port_name_fallback` 是「varbind 里没有 `ifDescr` 时用什么补」。老 VRP
    （`V100R006C05`）不发 `ifDescr`，设备自己能查到的只有 ifIndex，于是 241.21
    的链路事件在界面上一直显示「端口 —」。补名由调用方按
    `(switch_id, port_ifindex)` 从端口台账查到再传进来——**本函数仍然不碰库**，
    这样这条路径照旧可以用假对象全测。**设备给了名字就不许盖**（见模块头第 ④ 条）。
    """
    # 两段式：这里先按结局粗筛（快路径，只需要 outcome）；`suppressed_debounce`
    # 要不要落行取决于 `event_type`，所以真正的那一刀在下面拿到 OID 之后（171 行）。
    # 别把这两行合并成一次调用——`event_type` 此时还没算出来。
    if not should_persist(outcome):
        return None

    trap_oid = getattr(normalized, "trap_oid", None)
    if isinstance(trap_oid, str):
        trap_oid = _clip(trap_oid, 128)
    else:
        trap_oid = None

    event_type = event_type_of(trap_oid)
    if not should_persist(outcome, event_type):
        return None

    reason = detail or getattr(normalized, "detail", "") or getattr(normalized, "reason", "")
    # 故障类事件的 `detail` 只是类型串（`entity_fault`），**存进 `reason` 列等于没信息**：
    # 同一条 OID（`129.2.1.9` / `hwEntityInvalid`）承载光功率、温度、电源等**多种**告警，
    # 区别全在设备原文的 `hwBaseTrapReasonDescr` 里。所以这一类优先用设备原文，
    # 并把 `hwBaseTrapProbableCause` 一起带上（设备侧同一原因码 = 同一类故障）。
    fault_text = getattr(normalized, "reason_descr", None)
    if fault_text and detail in tt.FAULT_TYPES:
        cause = getattr(normalized, "probable_cause", None)
        reason = fault_text if cause is None else f"{fault_text}（probable_cause={cause}）"

    # 名字优先级：`ifDescr`（链路事件）→ `entPhysicalName`（故障事件）→ 台账补名。
    # 前两者都是**设备说的**，台账是采集快照，所以台账永远排最后。
    port_name = (getattr(normalized, "if_descr", None)
                 or getattr(normalized, "entity_name", None)
                 or port_name_fallback)

    return {
        "received_at": _naive_utc(received_at),
        "source_ip": _clip(source_ip, 50),
        "switch_id": switch_id,
        "trap_oid": trap_oid,
        "event_type": event_type,
        "port_ifindex": getattr(normalized, "ifindex", None),
        "port_name": _clip(port_name, 192),
        "admin_status": getattr(normalized, "if_admin_status", None),
        "oper_status": getattr(normalized, "if_oper_status", None),
        "outcome": _clip(outcome, 30),
        "reason": _clip(reason, 255),
        "security_name": _clip(security_name, 64),
        "engine_id": _clip(engine_id, 128),
        "msg_id": msg_id,
        "sys_uptime_ticks": getattr(normalized, "sys_uptime", None),
        "created_at": utcnow(),
    }


class EventBuffer:
    """内存缓冲。**单实例**（listener 进程内），与 `TrapCounters` 同形态。

    线程安全：回调在事件循环线程、flush 在线程池里的另一个线程，
    两个线程都会碰 `deque`，所以加锁。锁里只做 `append` / `popleft`，不碰库。
    """

    def __init__(self, limit: int = BUFFER_LIMIT):
        self.limit = limit
        self._guard = threading.Lock()
        self._items: deque[dict] = deque()
        self._written = 0
        self._dropped = 0
        self._failed_batches = 0
        self.last_flush_at: datetime | None = None
        self.last_error: str | None = None

    # —— 写入侧 ——

    def add(self, row: dict | None) -> bool:
        """入队。`None` 直接忽略（调用方不必先判 `should_persist`）。"""
        if row is None:
            return False
        with self._guard:
            if len(self._items) >= self.limit:
                self._dropped += 1
                return False
            self._items.append(row)
            return True

    def drain(self, batch: int = BATCH_LIMIT) -> list[dict]:
        with self._guard:
            out = []
            while self._items and len(out) < batch:
                out.append(self._items.popleft())
            return out

    def requeue(self, rows: list[dict]) -> None:
        """写失败的这一批放回**队首**：先失败的先重试，晚到的排后面。"""
        if not rows:
            return
        with self._guard:
            self._items.extendleft(reversed(rows))
            while len(self._items) > self.limit:
                self._items.pop()
                self._dropped += 1

    def mark_written(self, count: int) -> None:
        with self._guard:
            self._written += count
            self.last_flush_at = utcnow()
            self.last_error = None

    def mark_failed(self, exc: BaseException) -> None:
        with self._guard:
            self._failed_batches += 1
            self.last_error = f"{type(exc).__name__}: {exc}"[:255]

    # —— 读数 ——

    def pending(self) -> int:
        with self._guard:
            return len(self._items)

    def stats(self) -> dict:
        with self._guard:
            return {
                "pending": len(self._items),
                "written": self._written,
                "dropped": self._dropped,
                "failed_batches": self._failed_batches,
                "limit": self.limit,
                "last_flush_at": self.last_flush_at,
                "last_error": self.last_error,
            }


def flush_once(buffer: EventBuffer, session_factory, batch: int = BATCH_LIMIT) -> int:
    """把最多 `batch` 行写进库。返回写入行数；失败返回 0 **且不抛**。

    **必须吞异常**：这条路径在 listener 的后台任务里，一次写库失败就把整个
    asyncio 任务掀掉的话，接收端会一起停——那是「库慢」升级成「收不到 trap」。
    """
    rows = buffer.drain(batch)
    if not rows:
        return 0

    # **`session_factory()` 必须在 try 里面**：连接池耗尽、库不可达、密码错，
    # 这三种都是工厂自己就抛，而它在 try 外面时这一秒的后台任务会直接死掉——
    # 「库慢」于是升级成「接收端停了」。单测
    # `test_flush_failure_keeps_the_rows_and_does_not_raise` 钉的就是这一点。
    session = None
    try:
        session = session_factory()
        session.execute(insert(TrapEvent), rows)
        session.commit()
        buffer.mark_written(len(rows))
        return len(rows)
    except Exception as exc:  # noqa: BLE001 —— 见 docstring：不许掀掉接收端
        log.exception("写 trap_events 失败（这一批 %d 条放回缓冲）", len(rows))
        if session is not None:
            try:
                session.rollback()
            except Exception:  # noqa: BLE001
                pass
        buffer.requeue(rows)
        buffer.mark_failed(exc)
        return 0
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass


# —— 查询（只读，给接口用） ——


def _filters(
    stmt,
    *,
    source_ip: str | None = None,
    switch_id: int | None = None,
    port_ifindex: int | None = None,
    event_type: str | None = None,
    outcome: str | None = None,
    include_suppressed: bool = False,
    since: datetime | None = None,
    until: datetime | None = None,
):
    if source_ip:
        stmt = stmt.where(TrapEvent.source_ip == source_ip)
    if switch_id is not None:
        stmt = stmt.where(TrapEvent.switch_id == switch_id)
    if port_ifindex is not None:
        stmt = stmt.where(TrapEvent.port_ifindex == port_ifindex)
    if event_type:
        stmt = stmt.where(TrapEvent.event_type == event_type)
    if outcome:
        stmt = stmt.where(TrapEvent.outcome == outcome)
    elif not include_suppressed:
        stmt = stmt.where(TrapEvent.outcome.not_in(SUPPRESSED_OUTCOMES))
    if since is not None:
        stmt = stmt.where(TrapEvent.received_at >= _naive_utc(since))
    if until is not None:
        stmt = stmt.where(TrapEvent.received_at <= _naive_utc(until))
    return stmt


#: 表头排序白名单（2026-11-23 列表口径统一）。非法值给 400 不回落。
TRAP_SORT_COLUMNS = {
    "received_at": TrapEvent.received_at,
    "source_ip": TrapEvent.source_ip,
    "switch_id": TrapEvent.switch_id,
    "port_ifindex": TrapEvent.port_ifindex,
    "event_type": TrapEvent.event_type,
    "outcome": TrapEvent.outcome,
    "reason": TrapEvent.reason,
    "security_name": TrapEvent.security_name,
}


def query(
    session,
    *,
    limit: int = 15,
    offset: int = 0,
    sort: str | None = None,
    order: str | None = None,
    **filters,
) -> tuple[list[TrapEvent], int]:
    """分页查。**先对全集计数再切页**（与台账 2026-10-27 同一个坑：先切页再算总数会算错）。

    默认排序 `received_at desc, id desc`——同一毫秒内的两条靠 id 兜底，
    否则翻页时会出现「第 2 页又看到第 1 页的那条」。表头排序走白名单，
    非法列名给 400（与审计/阻断记录同一口径）。
    """
    stmt = _filters(select(TrapEvent), **filters)
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    sort_key = (sort or "").strip()
    column = TRAP_SORT_COLUMNS.get(sort_key)
    if sort_key and column is None:
        raise ApiError(400, "sort")
    if column is not None:
        descending = str(order or "").strip().lower() == "descending"
        order_by = (column.desc() if descending else column.asc(),
                    TrapEvent.id.desc() if descending else TrapEvent.id.asc())
    else:
        order_by = (TrapEvent.received_at.desc(), TrapEvent.id.desc())
    rows = list(session.scalars(
        stmt.order_by(*order_by)
        .limit(max(1, min(int(limit), 500)))
        .offset(max(0, int(offset)))
    ).all())
    return rows, int(total or 0)


def count_by_outcome(session, *, since: datetime | None = None) -> dict:
    """窗口内按结局分组计数。页面的「另有 N 条已忽略 / 被抑制」用它。

    与 `trap_stats` 的进程内计数**不是一回事**：那个是本次进程启动以来的实时值，
    这个是库里的历史值。两者都摆出来，差得离谱就说明有窗口没落库。
    """
    stmt = select(TrapEvent.outcome, func.count()).group_by(TrapEvent.outcome)
    if since is not None:
        stmt = stmt.where(TrapEvent.received_at >= _naive_utc(since))
    return {outcome: int(count) for outcome, count in session.execute(stmt).all()}


def purge_before(session, cutoff: datetime) -> int:
    """删掉 `cutoff` 之前的行，返回删除条数。由维护任务调用（保留 90 天）。"""
    result = session.execute(delete(TrapEvent).where(TrapEvent.received_at < _naive_utc(cutoff)))
    return int(result.rowcount or 0)


def retention_cutoff(now: datetime | None = None) -> datetime:
    return (now or utcnow()) - timedelta(days=RETENTION_DAYS)


def run_purge(session: Session, *, now: datetime | None = None,
              clock=None) -> dict:
    """一次保留期清理，给 `celery_app.status_maintenance` 调用。

    ## 为什么必须是「函数 + 自己的 `task_runs`」

    这个仓库里已经有过两次同款缺陷：`beat_schedule()` 从来没被调用过、
    `RoundLock` 写好了但 `tick()` 漏传。**「函数存在」不等于「函数被用上」**，
    而 `purge_before` 初版正是这个形状——只有单测在调，生产没有任何调用点，
    表会无限长、而且界面上完全看不出来（一行都不报错）。

    所以这里除了删，还**每班写一行 `task_runs`**：0 行删除也记。
    否则「确实没有过期行」与「清理根本没跑」在库里长得一模一样。

    失败时先 `rollback()` 再写失败行——达梦上一句出错会让会话处于不可用状态，
    不 rollback 直接 add 会连带把这一行也写不进去。**调用方负责 `commit()`**。

    **★ 2026-11-07 去掉了函数末尾的 `session.flush()`**：它在 `try` 之外，
    一旦 flush 抛异常就违反上面「不抛异常给父任务」的契约；更糟的是父任务
    catch 后会 `rollback()`，把刚 `add` 的那条 `task_runs` 一起回滚掉
    ⇒ 清理失败在库里**一行都不剩**。父任务 `status_maintenance` 在调用后
    紧接着 `session.commit()`，commit 自带 flush，这里再 flush 一次是多余的。
    """
    clock = clock or utcnow
    started_at = clock()
    cutoff = retention_cutoff(now)
    try:
        removed = purge_before(session, cutoff)
        status = "ok"
        payload = {"deleted": removed, "cutoff": db.iso(cutoff)}
    except Exception as exc:                        # noqa: BLE001
        session.rollback()
        removed = 0
        status = "failed"
        payload = {"deleted": 0, "cutoff": db.iso(cutoff),
                   "error": f"{type(exc).__name__}: {exc}"[:300]}
    finished_at = clock()
    try:
        payload["duration_sec"] = round(
            (finished_at - started_at).total_seconds(), 3)
    except TypeError:                               # naive/aware 混用：宁可缺这个键
        pass
    session.add(TaskRun(
        task_name=TASK_PURGE,
        status=status,
        message=json.dumps(payload, ensure_ascii=False, default=str)[:4000],
        started_at=started_at,
        finished_at=finished_at,
    ))
    return {"task": TASK_PURGE, "status": status, **payload}
