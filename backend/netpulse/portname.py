r"""接口名的类别判断。**与 SNMP 解析无关，可以给任何一层用。**

## 为什么单独一个模块

「这个口能不能当终端接入口」这条判据有三个使用方，口径必须一致：

    settlement   位置候选（`device_ledger.current_port_*`）
    enforce_plan 阻断护栏（逻辑口永不下发 shutdown）
    collect_columns / collect_worker  端口表的 `port_kind`

放在 `collect_columns` 里会让纯判定模块（`settlement`）为了一个正则去 import
整个 SNMP 解析链；放在 `settlement` 里又会反过来让采集层依赖判定层。
只有这几行的规则，单独成文件最省事。

## 什么叫「聚合口」，以及它为什么不是终端位置

华为 VRP 的 `Eth-Trunk<N>`、`Bridge-Aggregation<N>`、`Ip-Trunk<N>` 是**多条物理链路
捆成的一条干道**。它朝下行交换机时，一条干道会把成百上千个终端 MAC 学在自己名下。

**现场证据（2026-10-26，活体 SNMP walk，只读）**：

| 交换机 | 接口 | 该口学到的 MAC | 当时 `switch_ports` 有没有这行 |
|---|---|---|---|
| 2895 `241.254|XH-HX|KeBao`（`is_top=1`） | `ifIndex 42` = `Eth-Trunk1` | **218** | **没有** |
| 819 `8.26\|DataCenter` | `ifIndex 65` = `Eth-Trunk2` | 11 | 没有 |
| 3173 `6.62\|10-1#APP` | `ifIndex 63` = `Eth-Trunk1` | 24 | 没有 |

`port_kind()` 原来只认物理口名（`GigabitEthernet` / `XGE` / `10GE` …），聚合口一律
`skip`，于是**端口表里根本没有这几行**。`settle` 拿不到 `role`，按「`unknown` 不算上联口」
处理，于是汇聚机干道上的 MAC 成了「终端位置候选」——这是「白名单里很多设备的所在
交换机 IP 是汇聚/网关」的直接原因，详见 `settlement._non_terminal` 的说明。

**这里只做名字判断，不改 `role`。** 「采集可以给出建议，但不能写 `role`」（V7 §5.2）
是硬约束：把 `Eth-Trunk1` 自动写成 `uplink` 等于替人下了一条可能反了的结论
（干道也可能朝服务器区）。所以聚合口在端口表里的 `role` 仍然是 `unknown`，
「不是终端位置」这件事由判定层按名字排除。
"""

from __future__ import annotations

import re

#: 聚合/干道接口。`Eth-Trunk1` / `Bridge-Aggregation1` / `Ip-Trunk1` / `Vbdif1`。
#: **必须带数字**：`Eth-Trunk` 后面没有编号的名字不是接口名（固件不会这么报）。
#: `Eth-Trunk1.100` 这类子接口也落在这里（子接口同样是干道上的逻辑口）。
_AGGREGATE = re.compile(r"^(?:Eth-Trunk|Bridge-Aggregation|Ip-Trunk|Vbdif)\d", re.IGNORECASE)


def is_aggregate_port(port_name: str | None) -> bool:
    """这个名字是不是聚合/干道口。**空名一律不是**（不知道就不猜）。"""
    return bool(_AGGREGATE.match((port_name or "").strip()))
