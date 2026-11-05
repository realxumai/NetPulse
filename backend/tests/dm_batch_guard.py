"""批量写套件（`test_dm.py`）与在线采集之间的闸门——**纯判据，可离线测**。

## 为什么要有这个文件

2026-11-04 18:52~18:58（CST）我用 `unittest discover` 跑全量后端单测，**把
`test_dm.py` 一起卷进去了**。它每个用例 `tearDown` 里那句

```python
session.query(TaskRun).filter(TaskRun.id > watermark).delete(...)
```

的水位线是「`setUp` 时 `MAX(id)`，之后新增的行都算本用例写的」——**在单用户的静止库里
够用，在采集正在写的库里不够用**（`test_dm.py` 第 226~230 行的注释早就写了这句话，
还记着 2026-10-20 误删一轮真机手工轮的事故）。后果实测：那三分钟 `task_runs` 少约
**55 行**（正常 24~35 行/分钟，实测 20 / 5 / 4），采集本身没停（`journalctl` 里
`poll_switch` 照常 `succeeded in 5s`），**丢的只是历史行**。

所以这里把判据抽出来：**库里最近还有别人在写 → 批量写套件直接 SKIP**，
宁可少跑 176 条并让「SKIP 不算通过」被看见，也不要静默删掉真机轮次的行。
`SKIP` 的出路有两条，都写在原因里：按安全顺序停 beat 与 worker，或显式设
`NETPULSE_ALLOW_DM_BATCH=1` 承担并发写入的风险。
"""

from __future__ import annotations

#: 判「最近有人在写」的窗口。必须 **大于两台设备之间的正常间隔**（本机 `P=150`、
#: 实测间隔中位 160 秒），否则采集刚跑完一台的间隙就被判成「静止」而放行。
#: 取 300 秒 = 2×`P`，与新鲜度判据同一口径。
LIVE_WINDOW_SEC = 300

#: 显式承担风险的开关（值必须是 `1`，不是「非空」）。
OVERRIDE_ENV = "NETPULSE_ALLOW_DM_BATCH"


def batch_write_allowed(age_sec, override=None, *, window_sec: int = LIVE_WINDOW_SEC):
    """返回 `(allowed: bool, reason: str)`。

    `age_sec` 是库里**最近一行 `task_runs` 距今的秒数**，`None` 表示一行都没有
    （空库 / 全新环境）——那时没有「别人的行」可删，放行。

    | 情况 | 结果 |
    |---|---|
    | 读不到（`age_sec is None`） | 放行，`reason="empty"` |
    | 最近写入超过 `window_sec` | 放行，`reason="quiet"` |
    | 窗口内还有写入 + 未开开关 | **拒绝**，`reason="live"` |
    | 窗口内还有写入 + `override == "1"` | 放行，`reason="override"` |
    """
    if age_sec is None:
        return True, "empty"
    if age_sec > window_sec:
        return True, "quiet"
    if str(override or "") == "1":
        return True, "override"
    return False, "live"


def skip_reason(age_sec, window_sec: int = LIVE_WINDOW_SEC) -> str:
    """SKIP 时要打印的话——**必须把出路写清楚**，否则只会被当成「环境问题」划过去。"""
    return (
        f"SKIP 批量写套件：`task_runs` 最近 {int(age_sec)} 秒内还有写入"
        f"（窗口 {window_sec} 秒），说明周期采集正在同一个库上跑。"
        f"`test_dm.py` 的用例会按水位线删 `task_runs`，并发时那把尺子量的是**别人的行**"
        f"（V7 §4.3.8；2026-11-04 实测丢了约 55 行真机轮次）。"
        f"要么按安全顺序 `systemctl stop netpulse-beat netpulse-worker` 再跑，"
        f"要么显式设 {OVERRIDE_ENV}=1 承担这个风险。"
    )
