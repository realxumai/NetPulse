"""把一轮的采样写进两张表（V7 §26.2、§26.6）。

## 写的是什么，不写什么

- `switch_status`：一行一台，**最近一次采样**。只写观测到的事实（`state` /
  `icmp_ok` / `snmp_ok` / `uptime_seconds` / 负载），**不写任何派生值**——
  「采样过期 / 轮询停摆 / 人工停采」全在读时算（§26.3）。
- `switch_status_history`：5 分钟桶 +1。1h / 1d 两级由 P2 的滚动任务重算整桶，
  不在这里写。

## 三条不能弄错的

1. **`state_since` 只在状态变化时改**：相同状态不刷新，否则「持续时长」永远显示
   0。比较用的是**覆盖前读出的库里的旧状态**——先覆盖再读就只能拿到新值。
2. **`cpu_percent` / `mem_percent` 没采到写 `None`，绝不写 0**：0% 是「闲着」，
   `None` 是「不知道」。把满负载交换机写成 0% 比留空危险得多。
3. **`up_samples` 统计的是 `state='online'` 的样本数**（SNMP 通），不是
   「可达」样本数。三列互斥求和必须等于 `samples`（`ck_ssh_samples`），所以
   「可达」要在读时用 `up_samples + snmp_down_samples` 算（§26.5）。
   `up_samples` 这个名字来自 DDL，**别照着字面理解成 availability 的分子**。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from netpulse import db
from netpulse.models import SwitchStatusHistoryModel, SwitchStatusModel
from netpulse.status_probe import (
    STATE_ONLINE,
    STATE_SNMP_DOWN,
    STATE_UNCONFIGURED,
    GateResult,
)

BUCKET_SEC = 300
GRANULARITY_5M = "5m"

#: 采集没成的原因写进 `last_error` 时的前缀。`failure` / `timeout` / `drop`
#: 三种都意味着「这台的数据不是新的」，但原因不同。
_COLLECT_FALSE = frozenset({"failure", "timeout", "drop"})


def bucket_start(now: datetime) -> datetime:
    """5 分钟桶起点（§26.6）。保留时区，不擅自换成 UTC 或本地时间。"""
    return now.replace(minute=(now.minute // 5) * 5, second=0, microsecond=0)


def _iso(value) -> str | None:
    return db.iso(value)


def _status_row(session, switch_id: int) -> SwitchStatusModel | None:
    return session.scalars(
        select(SwitchStatusModel).where(SwitchStatusModel.switch_id == switch_id)
    ).one_or_none()


def _bump_bucket(session, switch_id: int, *, state: str, now: datetime,
                 period_sec: int, changed: bool, rtt_ms: int | None,
                 cpu: int | None, mem: int | None) -> None:
    """5m 桶 +1。**先查再写**，不用 `ON CONFLICT` / `MERGE`（§26.6）。

    两个采集轮同时写同一桶的情况不存在——全局轮次锁保证一轮只跑一个（§2.5.2），
    所以这里的「查 + 写」没有竞态。
    """
    moment = bucket_start(now)
    row = session.scalars(
        select(SwitchStatusHistoryModel).where(
            SwitchStatusHistoryModel.switch_id == switch_id,
            SwitchStatusHistoryModel.granularity == GRANULARITY_5M,
            SwitchStatusHistoryModel.bucket_at == moment,
        )
    ).one_or_none()
    if row is None:
        row = SwitchStatusHistoryModel(
            switch_id=switch_id, bucket_at=moment, granularity=GRANULARITY_5M,
            samples=0, period_sec=max(1, int(period_sec)),
            up_samples=0, snmp_down_samples=0, unreachable_samples=0,
            state_changes=0, rtt_sum_ms=None, rtt_samples=None,
            cpu_sum=None, cpu_samples=None, mem_sum=None, mem_samples=None,
        )
        session.add(row)
    row.samples += 1
    if state == STATE_ONLINE:
        row.up_samples += 1
    elif state == STATE_SNMP_DOWN:
        row.snmp_down_samples += 1
    else:
        row.unreachable_samples += 1
    if changed:
        # 跨桶的那次翻转记在新桶，不重复记（旧状态已在 `switch_status` 里）。
        row.state_changes += 1
    if rtt_ms is not None:
        row.rtt_sum_ms = int(row.rtt_sum_ms or 0) + int(rtt_ms)
        row.rtt_samples = int(row.rtt_samples or 0) + 1
    if cpu is not None:
        row.cpu_sum = int(row.cpu_sum or 0) + int(cpu)
        row.cpu_samples = int(row.cpu_samples or 0) + 1
    if mem is not None:
        row.mem_sum = int(row.mem_sum or 0) + int(mem)
        row.mem_samples = int(row.mem_samples or 0) + 1


def record_sample(session, switch_id: int, gate: GateResult, *, now: datetime,
                  period_sec: int, round_no: int | None = None,
                  load: dict | None = None, probe: bool = False) -> dict:
    """写一台的 `switch_status` 与 5m 桶。**门控失败也要写**（§26.2）。

    `load` 是 `status_probe.read_load()` 的返回值。**没试这一轮就不要传**（`None`）：
    负载按 `LOAD_POLL_EVERY` 轮读一次，其余轮次沿用上一次的真读数（§4.3.9「这轮没采的
    列，旧值保留」那条承诺在这里同样成立）。
    **试过而没读到**要传一个 `{"cpu": None, ...}` 的字典——那是要如实写成 NULL 的
    「未采到」，不是「这轮没采」。两者在返回值上的区别就是这两个形状的区别。

    `probe=True` 是**单台手动刷新**（§26.2 表格第二行）：只更新最新态，
    **不写历史桶、不清 `collect_ok`**——手动探测不是一轮采集，不能把它算进
    分母，也不能把上一轮「采集成功/失败」的事实抹掉。
    """
    row = _status_row(session, switch_id)
    changed = row is not None and row.state != gate.state

    attempted = load is not None
    cpu = load.get("cpu") if attempted else None
    mem = load.get("mem") if attempted else None
    #: `attempted` 与“读到值”是两件事：读到 NULL 也是试过了，时间戳照样前进，
    #: 页面才能说“未采到（N 分钟前试过）”。`load=None` 时两者都不动。
    load_observed_at = now if attempted else None

    if row is None:
        row = SwitchStatusModel(
            switch_id=switch_id, observed_at=now, state=gate.state,
            state_since=now,
        )
        session.add(row)
    else:
        row.observed_at = now
        row.state = gate.state
        if changed:
            row.state_since = now
    row.icmp_ok = gate.icmp_ok
    row.icmp_rtt_ms = gate.icmp_rtt_ms
    row.snmp_ok = gate.snmp_ok
    row.uptime_seconds = gate.uptime_seconds
    if attempted:
        # **没试的轮次不动这两列**。写 NULL 会把上一轮的真读数抹掉，
        # 而「这轮没读负载」与「读了没读到」在页面上是两件事（后者才该显示「未采到」）。
        row.cpu_percent = cpu
        row.mem_percent = mem
        row.load_observed_at = load_observed_at
    if not probe:
        # 本轮还没结算采集成败；`finish_collect` 会补。先清成「不知道」，
        # 免得上一轮的 True 被当成本轮的结果。手动探测不动它。
        row.collect_ok = None
        if round_no is not None:
            row.round_no = int(round_no)
    row.last_error = (gate.last_error or "")[:255] or None

    if not probe:
        _bump_bucket(session, switch_id, state=gate.state, now=now,
                     period_sec=period_sec, changed=changed,
                     rtt_ms=gate.icmp_rtt_ms, cpu=cpu, mem=mem)
    return {"state": gate.state, "changed": bool(changed),
            "bucket_at": _iso(bucket_start(now)) if not probe else None}


def record_unconfigured(session, switch_id: int, why: str, *, now: datetime,
                        round_no: int | None = None) -> dict:
    """无可用 SNMP 凭证。**只写状态、不写历史样本、不写桶**（§26.3）。

    这是配置错误，不是设备故障：进分母会把「我们没配好」算成「设备不可用」。
    """
    row = _status_row(session, switch_id)
    changed = row is not None and row.state != STATE_UNCONFIGURED
    if row is None:
        row = SwitchStatusModel(
            switch_id=switch_id, observed_at=now, state=STATE_UNCONFIGURED,
            state_since=now,
        )
        session.add(row)
    else:
        row.observed_at = now
        row.state = STATE_UNCONFIGURED
        if changed:
            row.state_since = now
    row.icmp_ok = None
    row.icmp_rtt_ms = None
    row.snmp_ok = None
    row.uptime_seconds = None
    row.cpu_percent = None
    row.mem_percent = None
    row.load_observed_at = None
    row.collect_ok = None
    row.last_error = (why or "")[:255] or None
    if round_no is not None:
        row.round_no = int(round_no)
    return {"state": STATE_UNCONFIGURED, "changed": bool(changed)}


def finish_collect(session, switch_id: int, *, terminal: str,
                   error: str | None = None) -> bool:
    """结算这一台「门控通过之后，采集到底成没成」。返回是否写到了行。

    `collect_ok=True` 只给 `success`。`failure` / `timeout` / `drop` 记 False：
    三种都意味着本轮没有新数据。**`state` 一个字都不动**——设备答了 SNMP，
    它就是在线的，数据没读回来是另一个故障面（§26.3）。
    """
    row = _status_row(session, switch_id)
    if row is None:
        return False
    if terminal == "success":
        row.collect_ok = True
    elif terminal in _COLLECT_FALSE:
        row.collect_ok = False
        if error:
            row.last_error = str(error)[:255]
    else:
        # 门控判出的两种不可达也会走到这里；它们不是采集成败，不写 collect_ok。
        return False
    return True


def record_round(session, samples: dict[int, GateResult], terminals: dict[int, str],
                 *, now: datetime, period_sec: int, round_no: int | None = None,
                 load_by_switch: dict[int, dict] | None = None,
                 errors_by_switch: dict[int, str] | None = None,
                 skipped: dict[int, dict] | None = None) -> dict:
    """把一轮里所有拿到门控结果的设备写下去，再补 `collect_ok`。

    **`session` 必须是一个独立的 Session，不能是采集轮那个。** 这里出错会
    `rollback()`，而采集轮的会话里还有没提交的 MAC 结算——同一个会话出错回滚
    会把整轮结果一起丢掉。调用方按「写看板不影响主线」的原则另开一个会话。

    **一张表出问题不能把整轮采集带崩**：状态看板是辅助面，MAC 结算才是主线。
    出错只把原因放进返回值（`record_round.error`），调用方记进轮次结果，
    **不吞掉、也不重试**。
    """
    load_by_switch = load_by_switch or {}
    errors_by_switch = errors_by_switch or {}
    skipped = skipped or {}
    written = 0
    try:
        for switch_id in sorted(samples):
            record_sample(session, switch_id, samples[switch_id], now=now,
                          period_sec=period_sec, round_no=round_no,
                          load=load_by_switch.get(switch_id))
            written += 1
            terminal = terminals.get(switch_id)
            if terminal is not None:
                reason = None
                detail = skipped.get(switch_id) or {}
                if detail:
                    reason = detail.get("reason") or detail.get("detail")
                finish_collect(session, switch_id, terminal=terminal,
                               error=errors_by_switch.get(switch_id) or reason)
        session.flush()
        return {"written": written, "error": None}
    except SQLAlchemyError as exc:
        # 表还没建（016 没跑）时会走到这里。**如实报出来**，别让运维以为看板是空的。
        session.rollback()
        return {"written": 0, "error": f"{type(exc).__name__}: {exc}"[:300]}
