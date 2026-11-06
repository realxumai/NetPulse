"""接口变化时刻：由 `ifLastChange` 反出绝对时刻，**不依赖 Trap**。

## 为什么要有这个模块

轮询 `ifOperStatus` 只能回答「现在是 down」。
「什么时候变的」只能定位到**两次轮询之间**，宽度就是该台的实测间隔
（`.27` 2026-11-06 实测 `P=150` ⇒ 逐次 160.0 ± 0.1 秒）——
对「这个口在 14:11:47 断的」这类问题，轮询给不出答案。
**更糟的是「断一下又回来」整段可能一次都没被采到**：同一轮实测里 36 秒的 down
完整落在两次轮询之间，库里与界面与「从没断过」逐字相同（判据见 V7 §4.3 的延迟实测框）。

`ifLastChange`（`1.3.6.1.2.1.2.2.1.9`，`ifEntry` 第 9 个子列）是 `TimeTicks`，
IF-MIB 原文：

    "The value of sysUpTime at the time the interface entered its current
     operational state.  If the current state was entered prior to the last
     re-initialization of the local network management subsystem, then this
     object contains a zero value."

两个由此而来的硬要求：

1. **值 0 是有效值，不是「没实现」。** 0 表示「该口自 NMS 子系统上次初始化以来没变过」。
   `.27` 实测 57 行里 55 行是 0，就是这个原因。
   **把 0 当成「没采到」，会把一次「55 个口没变化」误报成「55 个口缺数据」**
   —— 与「残表当整表」同族：两者在返回值上都长得一模一样。
2. **必须同时拿到 `sysUpTime`**（`1.3.6.1.2.1.1.3.0`），否则只有相对量没有绝对时刻。

## 时间基准的三个坑

- **TimeTicks 是 1/100 秒**，不是毫秒。换算错一个数量级就是 100 倍误差，
  而算出来的时刻**看起来仍然像一个合理的时间戳**，不会报错。
- **`sysUpTime` 与 `ifLastChange` 不在同一个包里。** walk 一列要几包，
  两个 OID 各走一次，两者之间存在墙钟差。**偏差上限 = 取这两个值的间隔**，
  所以采集侧要尽量把两次取数挨在一起，并把采样时刻记下来（`sampled_at`）。
- **★ 华为 `.27`（V200R022C00SPC500）实测：`ifLastChange` 比 `sysUpTime` 的时间基早一个逐台常数 `K ≈ 285.5` 秒**
  （2026-11-06 判别实验，判据与数据见 V7 §4.3「★ 换算式的逐台偏差 `K`」）。
  即本固件写的是 `ifLastChange = sysUpTime_at_event − K`，**IF-MIB 那句原文在这台不成立**。
  **`K` 不许写死在代码里**（单台单固件）：未逐台标定时这一列**只给相对量**
  （「stamp 变了 ⇒ 自上次采样以来变过」与「两次 stamp 之差」不受偏差影响），
  要绝对时刻必须先标定。**接线时漏掉这一项，算出的时刻会系统性地早几分钟，而看起来仍然合理。**

## 本模块只做纯换算

**不碰网络、不碰数据库。** 采集侧读到什么值就传进来，
换算与判读在这里集中一处——理由与 V7 §4.3 一致：采集、解码、入库各司其职，
同一套解码器不许在几处各写一遍（AGENTS.md 对 walk 的要求，理由相同）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

# TimeTicks 的单位：1/100 秒。**不是毫秒**——
# 用毫秒换算算出来的时刻仍然「看起来合理」，不会报错，只会差 100 倍。
TICKS_PER_SECOND = 100

# `ifLastChange` 的「没变过」哨兵值。见 IF-MIB 原文（模块说明）。
NEVER_CHANGED = 0


@dataclass(frozen=True)
class IfChange:
    """一个接口的变化时刻。

    `changed_at is None` 表示**该口自 NMS 子系统上次初始化以来没有变过**
    （`ifLastChange == 0`），**不是**「没采到数据」。
    这两个含义在下游必须分开处理，否则一次「55 个口没变化」
    会被渲染成「55 个口缺数据」。
    """

    ifindex: int
    raw_ticks: int
    changed_at: datetime | None
    sampled_at: datetime

    @property
    def never_changed(self) -> bool:
        return self.changed_at is None

    @property
    def age_seconds(self) -> float | None:
        """距采样时刻过去了多久。`None` ⇒ 从没变过。"""
        if self.changed_at is None:
            return None
        return (self.sampled_at - self.changed_at).total_seconds()


def decode_if_last_change(ifindex: int, raw, sys_uptime_ticks: int,
                          sampled_at: datetime) -> IfChange:
    """把一格 `ifLastChange` 解成 `IfChange`。

    参数
    ----
    ifindex          端口的 ifIndex
    raw              设备返回的值。**可能是 `int`，也可能是字符串**——
                     pysnmp 对 `TimeTicks` 给的是 `TimeTicks`/`Unsigned32` 对象，
                     实际拿到手常常是字符串，所以两种都要收。
    sys_uptime_ticks 同一轮读到的 `sysUpTime`（ticks）
    sampled_at       采集时刻（带时区）

    异常
    ----
    ValueError
        `ifLastChange` **大于** `sysUpTime`。这在协议上不可能发生
        （变化时刻不能晚于当前），出现就是两列取自**设备重启前后**
        或读到了别的设备。**必须报错，不要静默夹逼**——
        静默夹逼会把一次「采到脏数据」渲染成一个看似正常的时间戳。
    """
    try:
        ticks = int(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"ifLastChange 不是整数：{raw!r}") from exc
    if ticks < 0:
        raise ValueError(f"ifLastChange 为负：{ticks}")
    if ticks > sys_uptime_ticks:
        raise ValueError(
            f"ifLastChange({ticks}) > sysUpTime({sys_uptime_ticks})："
            f"两列不是同一时刻的快照，或读到了别的设备")

    if ticks == NEVER_CHANGED:
        return IfChange(ifindex=ifindex, raw_ticks=ticks, changed_at=None,
                        sampled_at=sampled_at)

    delta = timedelta(seconds=(sys_uptime_ticks - ticks) / TICKS_PER_SECOND)
    return IfChange(ifindex=ifindex, raw_ticks=ticks,
                    changed_at=sampled_at - delta, sampled_at=sampled_at)


def changed_since(prev: dict[int, int], cur: dict[int, int]) -> set[int]:
    """本轮相比上一轮，**哪些口的 `ifLastChange` 变了**。

    这比比较 `ifOperStatus` 强在哪：
    - 上下两次都采样到同一侧（都是 up 或都是 down）时，
      `ifOperStatus` **看不出任何差别**，而 `ifLastChange` 会变（端口抖了一下又回来）；
    - 只采样一侧时，两种做法都能看出来。

    ⚠ **只认「变大」**：设备重启后 `ifLastChange` 会被清成更小的值，
    那是**计数器归零**而不是「接口变了」。
    把重启当成一次接口变化，会凭空造出一批假事件。
    """
    out = set()
    for idx, value in cur.items():
        before = prev.get(idx)
        if before is not None and value > before:
            out.add(idx)
    return out