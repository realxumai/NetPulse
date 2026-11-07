"""§4.3 `ifLastChange` 接线的**只读收益评估**：先回答「现在能不能标定 K」。

## 这个模块要纠正的一个提法

2026-11-07 上一轮把下一步写成「用已有样本算逐台 K 分布」。**这个提法不成立**，
查完离线留档后有两层原因，都必须写进可复跑的判据里，不能只写在文档里：

1. **全网 77 台的 `ifLastChange` 值从未落盘。** `switch_ports` 没有这一列、
   `sql/dm8/` 全目录没有 `last_change`、`collect_columns.py` 也没引 `IF_LAST_CHANGE`
   ⇒ 现场采集根本没采这一列。10-16 / 10-17 那两批「8 列含 ifLastChange」的
   波次留档里存的是**每轮耗时与行数**，只有 `with_if_last_change: true` 这个布尔，
   **没有一格列值**。所以「77 台逐台分布」在现有数据下是 0 台，不是 77 台。
2. **就算有列值，单份离线快照也标不出 K。**
   `age = sysUpTime − ifLastChange = K + 距上次真实变化的时长`：
   一个方程、两个未知数。静止 14 小时的口读出 `age≈50900s`，
   既可能是「K=285.5 + 14 小时没变」，也可能是「K=0 + 14 小时 4 分 45 秒没变」，
   **读数逐字相同**。分离它们必须有**已知时刻的可控事件**
   （物理插拔 / `shutdown` + `undo shutdown`），事后立刻读一次 age。

⇒ 逐台 `K` 标定是**现场动作**，不是离线计算；接线的前置没变，
   而且比原先写的更贵（77 台各需要一次可观测事件）。

## 唯一有真实值的样本

`test/2026-11-05-trap-retest/iflc-{watch,hold}-*.json`：`.27` 单台、`ifIndex 8`、
2026-11-06 两次判别实验共 200 个读数、16 次 stamp 前进。
`age` 复位值 285.3~288.1 秒（2 秒采样粒度）⇒ **`K ≤ 285.3` 秒是上界**
（`age = K + 检测延迟`，延迟 ≥ 0），不是「K = 285.5」。
**单台单固件，不许外推到另外 76 台。**

## 收益面怎么算（不连设备）

- 轮询间隔：从 `task_runs` 里该台 `collect_switch` 的相邻 `started_at` 实测；
- 短断开：从 `trap_events` 把同一 ifIndex 的 `link_down → link_up` 配成对，
  时长短于一个轮询间隔的就是**轮询盲区**（库里与界面与「从没断过」逐字相同）；
- 对照：`ifLastChange` 的**差值**能报「这个口变过」，
  但它只有一个格、存的是**最后一次**进入当前状态的时刻 ——
  down 的 stamp 会被 36 秒后的 up 覆盖 ⇒ **拿不到时刻、也拿不到断开时长**；
  trap 那一行带的是**瞬时事件**与时刻。两件事不许混着卖（PLAN §8 第 11 条）。

## 三条硬边界

**不写库、不改表、不下发、不连设备。** 本模块只读 `task_runs` / `trap_events` /
`switches` 与离线 json；没有 `--confirm`，代码里不出现 `commit()` / `add()`。
结论一律带「截至留档」的时效限定。

```bash
backend/.venv/bin/python -m netpulse.if_change_readiness
backend/.venv/bin/python -m netpulse.if_change_readiness --json
```
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from netpulse import if_change
from netpulse.models import Switch, SwitchPort, TaskRun, TrapEvent

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_DIR = ROOT / "test" / "2026-11-05-trap-retest"
SAMPLE_FILES = (
    "iflc-watch-20261106-001352.json",
    "iflc-hold-20261106-002308.json",
)
#: 判别实验留档里**做过已知时刻可控事件**的台。它是样本来源标注，不是 K 的适用范围。
SAMPLE_SWITCH_ID = 3172
COLLECT_TASK = "collect_switch"
#: 超过这个秒数就不当成「同一次断开」的配对，避免跨天把两根线凑成一对。
PAIR_MAX_SECONDS = 300.0


@dataclass(frozen=True)
class Assessment:
    switches_total: int
    column_present_in_model: bool
    fleet_calibratable: int
    sample_switch_id: int
    sample_rows: int
    sample_events: int
    k_observed_min: float | None
    k_observed_median: float | None
    k_observed_max: float | None
    k_upper_bound: float | None
    sample_granularity_seconds: float
    poll_gap_min: float | None
    poll_gap_median: float | None
    poll_gap_max: float | None
    trap_events_total: int
    down_up_pairs: int
    cross_port_pairs: int
    blind_pairs: int
    clean_blind_pairs: int
    pair_seconds_min: float | None
    pair_seconds_median: float | None
    pair_seconds_max: float | None
    unmatched_down: int
    notes: tuple[str, ...]


def column_present_in_model() -> bool:
    """`switch_ports` 有没有存 stamp 的列。接线那天这条会自己翻成 True。"""
    names = {c.name for c in SwitchPort.__table__.columns}
    return any("last_change" in n or "if_last_change" in n for n in names)


def read_k_observations(sample_dir: Path = SAMPLE_DIR):
    """从判别实验留档现算 `age` 复位值。**文件不在就返回空，不编数字。**

    只取「stamp 前进」后的第一个读数：此刻距真实变化 ≈ 0，
    `age` 才是 `K + 检测延迟`。静止期的 age 一律不参与标定。
    """
    ages: list[float] = []
    rows = 0
    for name in SAMPLE_FILES:
        path = sample_dir / name
        if not path.is_file():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        series = payload.get("rows") or []
        rows += len(series)
        for prev, cur in zip(series, series[1:]):
            if cur["if_last_change"] > prev["if_last_change"]:
                ages.append(float(cur["age_sec"]))
    return ages, rows


def calibratable_switches(session: Session,
                          sample_dir: Path = SAMPLE_DIR) -> set[int]:
    """能标定 `K` 的台 = **有落盘的列值** ∩ **有已知时刻的可控事件**。

    两条件缺一不可：没有列值就没东西可比；只有列值、没有可控事件，
    就是模块说明第 2 条那个「一个方程两个未知数」，仍然标不出 K。
    当前 `switch_ports` 没有列 ⇒ 交集为空（**这是推导出来的 0，不是写死的常数**）。
    """
    if not column_present_in_model():
        return set()
    ages, _ = read_k_observations(sample_dir)
    if not ages:
        return set()
    # 接线后才走到这里：留档里只有 `.27` 做过可控事件，其余 76 台不猜。
    # 届时应改成「逐台查落盘 stamp 非空」再与此集合取交集。
    return {SAMPLE_SWITCH_ID}


def poll_gaps(session: Session, switch_id: int = SAMPLE_SWITCH_ID,
              limit: int = 30) -> list[float]:
    """该台相邻 `collect_switch` 的实测间隔（秒）。只读 task_runs。"""
    rows = list(session.scalars(
        select(TaskRun)
        .where(TaskRun.task_name == COLLECT_TASK, TaskRun.switch_id == switch_id)
        .order_by(TaskRun.started_at.desc())
        .limit(limit)
    ))
    stamps = [r.started_at for r in rows if r.started_at is not None]
    return sorted((stamps[i] - stamps[i + 1]).total_seconds()
                  for i in range(len(stamps) - 1))


def pair_down_up(session: Session):
    """同一 ifIndex 的 `link_down → 下一个 link_up` 配成对。

    **不强行配对**：不同口交替插拔（11-07 02:01 那组就是 down if9 / up if17）
    会凑出假时长，所以只认同 ifIndex、且间隔在 `PAIR_MAX_SECONDS` 内的；
    配不上的 down 单独计数，不丢也不猜。
    **另记 `cross_port`**：一对 down→up 之间若夹了别的口的事件，
    这一对的时长就**不是单变量实测**（可能是「拔 A 插 B」的交替实验），
    不许和干净对混在一起报「短断开时长」。
    """
    events = list(session.scalars(
        select(TrapEvent).order_by(TrapEvent.received_at, TrapEvent.id)))
    pending: dict[int, tuple[object, bool]] = {}
    paired: list[tuple[float, bool]] = []   # (时长, 期间是否夹了别的口)
    unmatched = 0
    for event in events:
        idx = event.port_ifindex
        # 这一条事件对「其他口」尚未配对的 down 是一次插入 ⇒ 标脏。
        for other in list(pending):
            if other != idx:
                at, _ = pending[other]
                pending[other] = (at, True)
        if event.event_type == "link_down":
            if idx in pending:
                unmatched += 1
            pending[idx] = (event.received_at, False)
        elif event.event_type == "link_up" and idx in pending:
            at, dirty = pending.pop(idx)
            gap = (event.received_at - at).total_seconds()
            if 0 <= gap <= PAIR_MAX_SECONDS:
                paired.append((gap, dirty))
            else:
                unmatched += 1
    unmatched += len(pending)
    return paired, unmatched, len(events)


def assess(session: Session, sample_dir: Path = SAMPLE_DIR) -> Assessment:
    """只读取证。**没有写路径**：本函数不 commit、不 add、不改任何表。"""
    total = session.scalar(select(func.count()).select_from(Switch)) or 0
    ages, sample_rows = read_k_observations(sample_dir)
    gaps = poll_gaps(session)
    pairs, unmatched, event_total = pair_down_up(session)
    gap_median = statistics.median(gaps) if gaps else None
    durations = [d for d, _ in pairs]
    cross_port = sum(1 for _, dirty in pairs if dirty)
    blind = sum(1 for d in durations
                if gap_median is not None and d < gap_median)
    clean_blind = sum(1 for d, dirty in pairs
                      if not dirty and gap_median is not None and d < gap_median)

    notes = [
        "库里 switch_ports 无 last_change 列、sql/ 无该列、collect_columns 未引 IF_LAST_CHANGE "
        "⇒ 全网列值从未落盘，逐台 K 分布在现有数据下不可计算。",
        "单份离线快照 age = K + 距上次变化时长，一个方程两个未知数 ⇒ "
        "即使补齐列值也标不出 K；必须每台一次已知时刻的可控事件。",
        "唯一有值的样本是 .27 / ifIndex 8 / 单固件；K 的观测值是上界不是 K 本身。",
        "ifLastChange 只存最后一次进入当前状态的时刻，down 的 stamp 会被 up 覆盖 "
        "⇒ 差值只能答「变过」，答不了时刻与断开时长；trap 才是带时刻的瞬时事件。",
        "cross_port_pairs 是 down→up 期间夹了别的口事件的配对（疑似「拔 A 插 B」交替实验），"
        "其时长不是单变量实测；看短断开分布应读 clean_blind_pairs 那一列。",
        "结论均为「截至留档」的离线评估，不是设备此刻的读数。",
    ]
    if not ages:
        notes.append("⚠ 判别实验留档未找到 ⇒ K 观测不可得（不编数字）。")
    if not gaps:
        notes.append("⚠ 该台没有 collect_switch 轮次 ⇒ 轮询盲区判据不可得。")

    return Assessment(
        switches_total=int(total),
        column_present_in_model=column_present_in_model(),
        fleet_calibratable=len(calibratable_switches(session, sample_dir)),
        sample_switch_id=SAMPLE_SWITCH_ID,
        sample_rows=sample_rows,
        sample_events=len(ages),
        k_observed_min=min(ages) if ages else None,
        k_observed_median=statistics.median(ages) if ages else None,
        k_observed_max=max(ages) if ages else None,
        k_upper_bound=if_change.observed_k_upper_bound(ages) if ages else None,
        sample_granularity_seconds=2.0,
        poll_gap_min=gaps[0] if gaps else None,
        poll_gap_median=gap_median,
        poll_gap_max=gaps[-1] if gaps else None,
        trap_events_total=event_total,
        down_up_pairs=len(pairs),
        cross_port_pairs=cross_port,
        blind_pairs=blind,
        clean_blind_pairs=clean_blind,
        pair_seconds_min=min(durations) if durations else None,
        pair_seconds_median=statistics.median(durations) if durations else None,
        pair_seconds_max=max(durations) if durations else None,
        unmatched_down=unmatched,
        notes=tuple(notes),
    )


def main(argv: list[str] | None = None) -> int:  # pragma: no cover —— 运维入口
    ap = argparse.ArgumentParser(
        description="只读评估：ifLastChange 接线前，K 能不能标定、收益面多大")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)

    from netpulse.db import make_engine
    from netpulse.main import load_password

    engine = make_engine(load_password())
    with Session(engine) as session:
        result = assess(session)
    data = asdict(result)
    data["notes"] = list(result.notes)

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0

    print(json.dumps({k: v for k, v in data.items() if k != "notes"},
                     ensure_ascii=False, indent=2))
    print("\n判据与时效限定：")
    for i, note in enumerate(result.notes, 1):
        print(f"  {i}. {note}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
