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

  **★ 2026-11-07 修正（本模块自己踩了上面那条）**：旧版 `decode_if_last_change()`
  的签名里**根本没有 `K`**，默认按 `K=0` 算并直接给出 `changed_at`——
  换句话说是「文档警告的那个 bug，代码原样实现了一遍」。现在改成：
  **不显式给 `k_seconds` 就绝不返回绝对时刻**（`absolute_time="uncalibrated"`）；
  要按标准 IF-MIB 语义算（`K=0`）必须**显式传 `k_seconds=0.0`**，
  把「我确认过这台没有偏差」变成一次看得见的决定，而不是默认值。

## 为什么 `K` 不能从一份离线快照里算出来

`age = sysUpTime − ifLastChange` 恒等于 `K + 距上次真实变化的时长`。
**一个方程、两个未知数**：静止 14 小时的口读出来 `age≈50900s`，既可能是
`K=285.5` + 「14 小时没变」，也可能是 `K=0` + 「14 小时零 4 分 45 秒没变」，
两种解释给出的读数逐字相同。分离它们**必须有已知时刻的可控事件**
（物理插拔 / `shutdown` + `undo shutdown`），事后立刻读一次 `age`：
此时「距变化 ≈ 0」，观测值才是 `K + 检测延迟`。

⇒ **`age` 的观测值是 `K` 的上界，不是 `K` 本身**（检测延迟 ≥ 0）。
`observed_k_upper_bound()` 把这个方向写进代码：取多次事件复位值的最小值，
而不是中位数。`.27` 16 次事件落在 285.3~288.1 秒（2 秒采样粒度），
所以严格结论是 **`K ≤ 285.3` 秒**；文档里的 `≈285.5` 只是取整近似，
**不是这 16 个观测的统计量**（实测中位 286.5），不能当精确值。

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

#: 绝对时刻的三种状态。**不是布尔**：`changed_at is None` 同时可能是
#: 「这个口从没变过」和「这台还没标定 K」，两者在下游的处理完全相反
#: （前者是正常结论，后者是「不许渲染成时刻」）。
ABSOLUTE_NEVER = "never_changed"
ABSOLUTE_UNCALIBRATED = "uncalibrated"
ABSOLUTE_CALIBRATED = "calibrated"


@dataclass(frozen=True)
class IfChange:
    """一个接口的 `ifLastChange` 解码结果。

    `changed_at is None` 有两种**含义不同**的原因，靠 `absolute_time` 分开：
    - `ABSOLUTE_NEVER`：设备给的 stamp 是 0，该口自 NMS 子系统上次初始化以来没变过；
    - `ABSOLUTE_UNCALIBRATED`：stamp 非 0，但这台**没有标定 K**，不许给绝对时刻。

    把两者都折成 `None`、或者把「未标定」按 `K=0` 折成一个时刻，
    都会让下游说不出「55 个口没变化」和「这 55 个口暂时报不出时刻」的区别。
    `raw_age_seconds` 是**未扣 K** 的 `(sysUpTime − ifLastChange)/100`，
    即使未标定也可用（差值判据与「变没变」不受偏差影响）。
    """

    ifindex: int
    raw_ticks: int
    sampled_at: datetime
    changed_at: datetime | None
    absolute_time: str
    k_seconds: float | None
    raw_age_seconds: float | None

    @property
    def never_changed(self) -> bool:
        return self.absolute_time == ABSOLUTE_NEVER

    @property
    def uncalibrated(self) -> bool:
        return self.absolute_time == ABSOLUTE_UNCALIBRATED

    @property
    def age_seconds(self) -> float | None:
        """**已扣除 K** 的「进入当前状态多久了」。未标定 / 从没变过都是 `None`。"""
        if self.changed_at is None:
            return None
        return (self.sampled_at - self.changed_at).total_seconds()


def observed_k_upper_bound(ages_seconds) -> float:
    """从「已知事件后立刻读到的多个 `age`」给 `K` 的**上界**。

    `age = K + 检测延迟`，检测延迟 ≥ 0 ⇒ 每次观测都 **≥** `K`。
    所以 `min(观测)` 才是能拿到的最紧上界；**取中位数会系统性高估 K**。
    样本为空时抛 `ValueError`，不许悄悄返回 0（那等于凭空标定了一台）。
    """
    values = [float(a) for a in ages_seconds]
    if not values:
        raise ValueError("没有一次已知事件后的 age 观测，无法标定 K")
    if any(v < 0 for v in values):
        raise ValueError("age 为负：sysUpTime 与 ifLastChange 不是同一时刻的快照")
    return min(values)


def decode_if_last_change(ifindex: int, raw, sys_uptime_ticks: int,
                          sampled_at: datetime,
                          k_seconds: float | None = None) -> IfChange:
    """把一格 `ifLastChange` 解成 `IfChange`。

    参数
    ----
    ifindex          端口的 ifIndex
    raw              设备返回的值。**可能是 `int`，也可能是字符串**——
                     pysnmp 对 `TimeTicks` 给的是 `TimeTicks`/`Unsigned32` 对象，
                     实际拿到手常常是字符串，所以两种都要收。
    sys_uptime_ticks 同一轮读到的 `sysUpTime`（ticks）
    sampled_at       采集时刻（带时区）
    k_seconds        **该台已标定的时间基偏差（秒）**。`None` ⇒ 未标定，
                     函数**只给相对量、绝不给 `changed_at`**。
                     确认该台符合标准 IF-MIB（无偏差）要显式传 `0.0`，
                     「不传」不等于「K=0」——这正是 2026-11-07 修掉的那个 bug。

    换算（V7 §4.3）：`变化时刻 = 采集时刻 − (sysUpTime − ifLastChange − K)`

    异常
    ----
    ValueError
        - `ifLastChange` **大于** `sysUpTime`：协议上不可能（变化时刻不能晚于当前），
          出现就是两列取自**设备重启前后**或读到了别的设备。**必须报错，
          不要静默夹逼**——静默夹逼会把一次「采到脏数据」渲染成看似正常的时间戳。
        - `K > age`：算出的变化时刻会**晚于采样时刻**，同样是脏标定，必须报错。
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
    if k_seconds is not None and k_seconds < 0:
        raise ValueError(f"K 为负：{k_seconds}")

    if ticks == NEVER_CHANGED:
        return IfChange(ifindex=ifindex, raw_ticks=ticks, sampled_at=sampled_at,
                        changed_at=None, absolute_time=ABSOLUTE_NEVER,
                        k_seconds=k_seconds, raw_age_seconds=None)

    raw_age = (sys_uptime_ticks - ticks) / TICKS_PER_SECOND
    if k_seconds is None:
        # ★ 未标定：只带相对量。`changed_at` 必须是 None，不许按 K=0 猜一个时刻。
        return IfChange(ifindex=ifindex, raw_ticks=ticks, sampled_at=sampled_at,
                        changed_at=None, absolute_time=ABSOLUTE_UNCALIBRATED,
                        k_seconds=None, raw_age_seconds=raw_age)

    age = raw_age - k_seconds
    if age < 0:
        raise ValueError(
            f"K({k_seconds}s) > age({raw_age}s)：标定值大于距变化的时长，"
            f"算出的变化时刻会晚于采样时刻（该台可能刚重启 / K 标错）")
    return IfChange(ifindex=ifindex, raw_ticks=ticks, sampled_at=sampled_at,
                    changed_at=sampled_at - timedelta(seconds=age),
                    absolute_time=ABSOLUTE_CALIBRATED,
                    k_seconds=k_seconds, raw_age_seconds=raw_age)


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