"""写放大三项改造的**灰度开关**（2026-11-04，V7 §2.5.2 / §4.5 / §27）。

形态只有一个：一个环境变量 = 一份「哪些设备生效」的名单。

| 环境变量 | 管什么 | 取值 |
|---|---|---|
| `COLLECT_TERMINAL_ONLY_LEDGER` | 任务 1（非终端不写台账）+ 任务 2（2×P 窗口只记终端位置） | 空=关；`all`=全网；`320,406`=只有这些 `switches.id` |
| `COLLECT_EVENT_DEDUPE` | 任务 3（`unauthorized` 与其决策行按小时去重） | 同上 |

**为什么按台而不是全局一个布尔**：本次要改的是写入量，不是判定；一台设备上「少写台账」
与「全网少写」的风险完全不同——先在实测最严重的两台（非终端 MAC 各 438 / 426 个）上验证
台账与告警都没变形，再谈全网。名单形态同时留住了这个顺序，不需要第二套机制。

**为什么不放进 `collect_replicas.json`**：那份文件是**容量决策**（`P` 与建议 `W`），
真相来源要求单一、且界面有向导写它有权限校验；灰度开关是运维参数，混进去等于
让「改 P」和「改灰度」共用一个文件、共担一次误写。**也不要新增表**（AGENTS §7.2 的表数纪律）。

**改完必须重启 worker 才生效**：环境变量只在进程启动时读一次
（`/etc/netpulse.env` 是三个 unit 共用的那一份，见 §11.1）。这与 `P` 不同——
`P` 每台现读、改 `P` 不用重启 beat（§2.5.2），**这两个开关不是**。

判据读不到时**一律按关**（保守）：名单解析不出一个整数就是「这个开关没开」，
而不是「抛异常把整轮采集中掉」。
"""

from __future__ import annotations

import os

ALL_SENTINEL = "all"

#: 本模块管理的开关名。**加新开关要同时加文档，不要在这里凑数**。
TERMINAL_ONLY = "COLLECT_TERMINAL_ONLY_LEDGER"
EVENT_DEDUPE = "COLLECT_EVENT_DEDUPE"


def _parse(raw: str | None) -> tuple[bool, set[int]]:
    """返回 `(全网生效, 逐台名单)`。**空/坏值 = 关**，不抛。"""
    if not raw:
        return False, set()
    text = raw.strip().lower()
    if not text:
        return False, set()
    if text == ALL_SENTINEL:
        return True, set()
    ids: set[int] = set()
    for piece in text.replace(";", ",").split(","):
        piece = piece.strip()
        if not piece:
            continue
        try:
            ids.add(int(piece))
        except ValueError:
            # 名单里混进坏值时**不要把整份丢掉**——丢掉等于「以为开了其实没开」，
            # 那正是这一层唯一会静默失效的形状。坏的那一个跳过，好的照常生效。
            continue
    return False, ids


def enabled_for(flag: str, switch_id: int | None) -> bool:
    """这一台是否吃到这个开关。`flag` 用本模块的常量名。"""
    all_on, ids = _parse(os.environ.get(flag))
    if all_on:
        return True
    return switch_id is not None and int(switch_id) in ids


def describe(flag: str) -> str:
    """给 `task_runs.message` 和界面用的一行文案（**别只回一个布尔**：
    「关了」与「只对 320/406 生效」必须分得开）。"""
    raw = os.environ.get(flag)
    all_on, ids = _parse(raw)
    if all_on:
        return "all"
    if not ids:
        return "off"
    return ",".join(str(i) for i in sorted(ids))
