# 2026-10-20 VLAN 出口位图（预检第 2 条）实测

**临时工作区**，不是测试套件。可重复的判据已放进 `backend/tests/test_vlan_egress.py`；
这里的产物用于复核位序结论，随时可删。

## 目的

V7 §5.5 预检第 2 条（「最短上联都放行这个 VLAN」）原先停在「样本未通过前不能判 `pass`」。
本轮要回答三件事：

1. `dot1qVlanStaticEgressPorts` 能不能用**定点 GET** 读到（不 walk 整列，理由见 §5.5）；
2. 它的 `PortList` 位序是 RFC（位 k = 桥端口 k+1）还是 0 起（位 k = 桥端口 k）；
3. 「读到了」与「放行」之间还隔着什么，哪些情况必须给 `unknown` 而不是 `pass` / `fail`。

## 涉及设备

12 种固件各至少一台（`switch_id` 直接查开发库，**IP 与 sysname 已按占位符处理**）：

| `switch_id` | 固件 |
|---|---|
| 319 / 820 / 822 | `V100R006C05` |
| 821 | `V200R008C00SPC500` |
| 111 | `V200R010C00SPC600` |
| 2876 | `V200R011C10SPC600` |
| 851 | `V200R019C00SPC500` |
| 405 | `V200R019C10SPC500` |
| 340 | `V200R020C10SPC500` |
| 362 | `V200R021C00SPC100` |
| 2820 | `V200R021C01SPC200` |
| 3173 | `V200R021C10SPC600` |
| 2825 | `V200R022C00SPC500` |
| 407 | `V600R023C00SPC500` |

VLAN 号按设备上「有 access 口、且被某条 trunk 的 `allowed_vlans` 放行」挑，否则判不出 TG 侧。
床号 2825 的 `178` 是个例外：`allowed_vlans` 里写着它，但设备上**根本没建这个 VLAN**
（`display vlan 178` → `Error: The VLAN does not exist.`），正好用来验 `absent` 分支。

## 方法：三条来源逐口对

| 来源 | 取法 | 作用 |
|---|---|---|
| `display vlan <vid>` 的 `UT:` / `TG:` | SSH，纯 `display` | 设备自己的运行态答案 |
| `dot1qVlanStaticUntaggedPorts.<vid>` / `dot1qVlanStaticEgressPorts.<vid>` | 定点 GET | 待验的位图 |
| `dot1dBasePortIfIndex` | walk（52 / 28 / 18 行） | 桥端口号 ↔ ifIndex |

端口短名（`GE0/0/13`）→ `switch_ports.port_name` → ifIndex → 桥端口号，再与两种偏移各自比对。
`display vlan` 的 `UT:` 不在行首（`93  common  UT:GE0/0/13(D) ...`），解析按子串找、续行沿用模式
——按行首匹配会一行都读不到，这个坑已在脚本里修掉。

## 结论

### 1. 两个叶的位序不同，必须各自实测

| 固件 | `…EgressPorts` | `…UntaggedPorts` |
|---|---|---|
| `V100R006C05` | **0** | 0 |
| `V200R008C00SPC500` | **1** | 0 |
| `V200R010C00SPC600` | **1** | 0 |
| `V200R011C10SPC600` | **1** | 0 |
| `V200R019C00SPC500` 及以后（含 `V600R023`） | 1 | 1 |

**踩过的错**：第一版探针只用 untagged 定位序（`egress_bits_*.json` 里的
`matches_rfc_1based` / `matches_shifted_0based` **是 untagged 的结论，不是 egress 的**），
再把同一偏移套给 egress，结果 `111 / VLAN 195` 被判成 `fail`——而它在 CLI 上明确放行。
错一位的效果是「拿邻口的答案当上联口的答案」。

因此：**同一条 entry 的多个 `PortList` 叶，各自实测，不许互相推断；也不许按版本号大小外推**
（`V600R023` 是 VRP8，与 VRP5 不构成同一序列；`V200R011` 与 `V200R019` 就差这一位）。

### 2. 没配过 VLAN 的口会出现在每一个 VLAN 的 egress 里

`dot1qVlanStaticEgressPorts` 是 `actual members ∪ {link_type 为空的端口}`：

| 设备 | `display vlan` | egress 多出来的口 | 该口是否 `link_type IS NULL` |
|---|---|---|---|
| 111 / VLAN 93 | `UT:{13..16} TG:{8,52}` | `17..47,49..51` | 全部是 |
| 362 / VLAN 7 | `UT:{1..33,37..46} TG:{48}` | `49..52` | 全部是 |
| 340 / VLAN 190 | `UT:{48} TG:{8}` | `21,22,24..27` | 全部是 |

**后果**：拿 egress 去问一个没配过 VLAN 的口「放不放行某 VLAN」，答案会是放行。
所以产品函数要求该口 `link_type = 'trunk'`，否则 `unknown / port_not_trunk`。

### 3. `absent` 要分两种

- egress `absent` + `dot1qVlanStaticName.<vid>` **也** `absent` → 这台没有这个 VLAN → `fail / vlan_absent`
  （2825 的 178、362 的 3000 都是这种）。
- egress `absent` + name 有值（**空串也算有值**）→ VLAN 在、是 egress 这一叶没实现 → `unknown / egress_absent`。
- 位图**全 0** 是确定的 `fail`（设备明确说这个 VLAN 没有任何出口端口）。

### 4. 端口映射只用 `dot1dBasePortIfIndex`

`hwL2IfPortIfIndex` 在 2820 / 2825 / 3173 / 362 上返回 **0 行**；有行的 7 台上与
`dot1dBasePortIfIndex` **逐条相同**。位图索引本来就是 `dot1dBasePort`，所以后者才是对的那张表。
`dot1dBasePortIfIndex` walk 未走完时（405 那次 `completed=false`，27/28 行）**不拿残表反查**，
直接 `unknown / bridge_table_incomplete`。

### 5. 产品函数真机验收

`check_live.py` 用 `netpulse.vlan_egress.check_uplink_egress` 问 3 台 3 种固件的上联口，
7/7 与 CLI 的 `allowed_vlans` 一致：

```
111  V200R010C00SPC600  GE0/0/52  vlan 195 -> pass    vlan 321 -> pass    vlan 4000 -> fail
362  V200R021C00SPC100  GE0/0/48  vlan 7   -> pass    vlan 3000 -> fail (vlan_absent)
2825 V200R022C00SPC500  GE0/0/25  vlan 192 -> pass    vlan 178  -> fail (vlan_absent)
```

## 文件

| 文件 | 用途 |
|---|---|
| `probe_egress_bits.py` | 第一版探针：walk PVID / 桥端口 / 私有映射，定点 GET egress / untagged / name，两种解码都打出来。**它的匹配标记只针对 untagged**，别拿它当 egress 的结论 |
| `verify_egress_offsets.py` | 定稿探针：`display vlan` 的 UT/TG 与两条位图逐口对，输出每种偏移的 `exact` / `missing` / `extra`，并检查「多出来的口是否全是 `link_type` 为空」 |
| `check_live.py` | 用**产品函数**问真机（只读），验收三态 |
| `read_vlan_cli.py` | 只读 `display vlan <id>`，用来确认「这个 VLAN 到底存不存在」 |
| `probe_static_vs_current.py` | 对比 Static / Current 两张表，用来排除「静态表 ≠ 运行态」这个假设（实测两者在本批设备上一致） |
| `egress_bits_<id>.json` | 12 台原始位图与两种解码 |
| `offset_verify.json` | 定稿判据的逐口结果（`cli_ut` / `cli_tg` / 各偏移的 missing/extra） |
| `static_vs_current_111.json` / `_362.json` | Static vs Current 对比 |
| `live_check.json` | 产品函数的真机验收记录 |

## 复现

```powershell
cd backend
.\.venv\Scripts\python.exe ..\test\2026-10-20-vlan-egress\verify_egress_offsets.py
.\.venv\Scripts\python.exe ..\test\2026-10-20-vlan-egress\check_live.py
```

两者都是只读（SNMP GET/walk + `display`）。`TIMEOUT=8 / RETRIES=1` 与产品默认一致——
4 秒 / 0 重试下 `407` 的 egress GET 会超时，**别把超时当成「这叶不存在」**。

## 回写情况

- **已回写 V7**：§5.5（位序表、两个叶不同、未配端口的行为、`absent` 分支、端口映射订正、真机验收）、
  §15.1（预检第 1 / 2 条标为已达成）、**§5.5.1（预检服务的实现，2026-10-20 接线）**、
  §8（接口表补 `POST /api/v1/switches/{id}/ports/{ifindex}/precheck`）。
- **已回写 `CHANGELOG.md`**（2026-10-20 16:08:26 与 16:37:56）。
- **仍未做**：跨进程 per-host 锁（§2.4）；**真机未跑**——预检要读 77 台，得排设备窗口；
  `isolate_vlan` 仍因固件白名单只有 `V200R010C00SPC600` 一台而全网降级 `shutdown`。

## 后续：预检服务（2026-10-20 16:37 接线）

位序结论落地之后，`switch_ports` 的三列（`precheck_status` / `precheck_time` /
`isolate_vlan_id`）**仍然没人写**——规则从 V5 就写着「执行端认时间，不认过期的 `pass`」，
落地的是路径。接线结果：

- `backend/netpulse/precheck_service.py`：`load_context()`（同步）→ `evaluate()`（异步）→
  `persist()`（同步）。**异步层不碰 ORM**：`commit()` 会 expire 实例，之后读列会发同步 SELECT。
- 端点 `POST /api/v1/switches/{id}/ports/{ifindex}/precheck`，body `{"vlan_id": N}`，
  放线程池（内部 `asyncio.run` 驱动 PySNMP）。
- 执行端 `enforce_exec.check_precheck_columns`：`pass` + 未过期 + VLAN 一致，任一不满足降级 `shutdown`；
  **缺三列也降级**。
- 离线单测 `backend/tests/test_precheck_service.py`（18 项）、达梦往返 `backend/tests/test_precheck_dm.py`（7 项）、
  执行端闸门 7 项。

**接线时定下的三条取舍**（V7 §5.5.1 有详述）：

1. **远端终点扫全部在用华为**，不扫「拓扑上连通的」——LLDP 缺失的那台本来就不在连通集合里，
   算进「没有远端终点」就是假 `pass`。
2. **每一跳查两端**——只查路径方向的本端口会漏掉「对端口不放行」，漏掉的后果是假通过。
3. **LLDP 邻接按无向处理**（补反向边）——不对称化会系统性缺边，把「其实有路」判成 `fail`。
   补出来的反向边没有本端口 → `unknown`。

## 真机验收（2026-10-20 16:55）

`live_precheck.py` 走**产品服务**跑一遍（只读设备，写三列 + 审计行）。
对象：111 / `V200R010C00SPC600` / `GE0/0/1`（`role=user`、`link_type=access`）/ VLAN 321。

| 步骤 | 结果 |
|---|---|
| 扫 77 台在用华为的 `dot1qVlanStaticName.321` | 6.0–19.8 秒（并发 8，慢台拖尾） |
| LLDP 过期时（库里最后一次采集 03:47） | `fail / no_path_or_too_long` —— **规则在起作用** |
| 刷新 111 / 3172 / 406 的 LLDP 后 | 路径 `[[111,3172],[111,406]]` |
| 逐跳判据 | `111→406` pass、`111→3172` pass、`3172→111` pass、`406→111` **unknown** |

最后那条 unknown 的原因是对端**没记录这条 LLDP 邻居**，反向边没有本端口——
**宁可 unknown 不假通过**（前三条 pass 与 CLI 一致）。

**两条被真机否掉的实现**（都已回写 V7 §5.5.1）：

1. **「远端终点按 VLAN 名字匹配」**——现场 VLAN 大多没名字（111 的 93 / 195 / 321 全是空串），
   这条会把预检永远卡在 `unknown`。802.1Q 的 VLAN 号是全局的，判据回到**按 VLAN 号**。
2. **沿用 `get_instance` 的默认外层 15 秒**——比传输层两次尝试（8 秒 × 2）还短，
   重试根本没发生（2887 / 2888 报「单包超过 15.0s 未返回」）。预检改用 `timeout=30`。

**新增脚本**：`live_precheck.py`（产品服务真机冒烟）、`refresh_lldp.py`（只读刷新某几台的 LLDP，
用来验证 60 分钟新鲜度门槛）。
