# 固件命令字典 · 13 种固件只读普查（2026-11-07 16:51–18:10，含三轮修订）

**目的（用户口径）**：「把各种不同固件对应的命令都记录好，后期做设备能力自查、
命令下发都用得到」。全程只做**只读取证 + 结构化留档**，**没有下发任何配置、
没有注册第二个指令包、没有改 `config_pack.PACKS` 的下发判据**。

产出：

| 文件 | 作用 |
|---|---|
| `backend/netpulse/firmware_profiles.py` | 生产侧查询 API（能力自查 / 下发前查表 / 连接超时） |
| `backend/netpulse/firmware_profiles.json` | 13 种固件 / 77 台的机器可读字典（**不含管理 IP 与密钥**） |
| `backend/netpulse/firmware_capability.py` | 按固件把「配置前置 / feature 开关 / 撤销风险」摆在一起的只读报告 |
| `backend/tests/test_firmware_profiles.py`、`test_firmware_capability.py` | 证据分级、精确匹配、恒不可执行、大小写宽容、撤销否证 |
| `backend/netpulse/trap_stats.py`、`trap_listener.py` | `ignored_type` 按源 IP 分桶（补 `.26` 实验暴露的观测空白） |
| 本目录 `probe-*.json` / `backup-matrix.json` / `recheck-baseline.json` | 原始留档（管理 IP 与密钥已脱敏） |

**是否已回写 V7**：是，见 V7 §21.6.10；`CHANGELOG.md` 同轮记录。

---

## 1. 结论速览

- **13 种固件 / 77 台全部真机只读实测**（`live_probe=13`、`backup_only=0`）。
  前两轮判「全网段不可达」的 2 种固件实为 **SSH 建链超时误判**：TCP 22 全通、
  banner 正常，`conn_timeout` 从 10/12s 提到 30s 后两台都读到了完整回显（§7）。
- **`config_pack.LINK_FEATURES = (FMRuMngRuPortLinkUp, FMRuMngRuPortLinkDown)`
  只在 2 种固件上查得到**（`RUMNG` feature）：`V200R021C10SPC600`（20 台）、
  `V200R024C00SPC500`（1 台）。**11 种固件（56 台）实测根本没有这两个名字**，
  硬编码会让它们永远判 `missing_feature_trap_switch`。
- **13 种实测固件都有 `IFNET` 段的链路通知**，Default 一律 `off`；只有 `.27`
  （R024）被人工开到 Current=`on`。**V600R023（YunShan）是全小写
  `linkup` / `linkdown`**，`config_pack.trap_feature_state()` 原先按
  `parts[0] == feature` 精确匹配会静默失配（本轮已改为小写比对）。
- **同固件内部语法也不一致**：`V100R006C05` / `V200R019C00SPC500` /
  `V200R019C10SPC500` 的 `mib-view` 根、全局开关、行首缩进在组内就有两种写法。
  ⇒ 字典只给**代际默认值**，下发前必须逐台读 running config。
- **写命令的撤销形态已有否证**：`undo snmp-agent trap enable feature-name IFNET`
  会留下不可再撤的 `undo …` 行（10-14 事故实证，§8）。⇒ 要求零残留时，
  第二个指令包**不能用这条命令**，不是「再验证一遍」的问题。
- 本轮**没有验证任何写命令**（不进 `system-view`）。所有草案恒
  `executable=False / verification_pending=True`，`PACKS` 仍只有 `trap-target`。

---

## 2. 方法与硬边界

| 项 | 做法 |
|---|---|
| 抽样 | 每种固件 1 台（`is_active`，按 id 升序取最小）；首轮 13 台 |
| 命令 | **白名单 6 条 `display`**，反向用例 9 条写形态/全文读必须被守卫拦下 |
| 禁止 | `system-view`、`save`、任何 `undo` / `snmp-agent` 配置命令、`display current-configuration`（全文含 cipher）、**`?` 帮助探针**（§8） |
| 连接 | 逐台串行、每台一个短连接、连上先比 `base_prompt` 与台账 `switches.name`；`conn_timeout` 缺省 **30s**（§7） |
| 落盘 | cipher / community 一律打码；`trap all` 全文不落盘，只留行数 + sha256 + 解析结果 |
| 副作用 | 不写库、不改配置、不发 trap；周期采集在跑也安全 |
| 失败 | 超时 ⇒ `unreachable` + 原因，**不填猜测值、不按同代固件外推** |

`display snmp-agent trap all` 坚持**整表读回后本地过滤**，不用 `| include`：
实测每台 27–107 个 feature、217–1338 行，用 `| include link` 会把没有 feature 名
的那一行和表头一起切掉。单次耗时 <1 秒，11-06 那次超时是同一实验里连读四回
叠加，不是命令本身慢。

**三轮补测**：首轮 13 台里 5 台 `NetmikoTimeoutException`；按网段优先级换同固件
其它设备补测又拿下 3 种（`R021C00` / `R021C01` / `R021C10`）；剩 2 种在
TCP 层复核后确认是**建链慢**而非不可达，`slow_retry.py` 用 30s 重读成功 ⇒ 13/13。

---

## 3. 固件 × 命令/能力对照表

### 3.1 只读回显与链路 trap（真机实测 13 种）

| 固件 | 台数 | 抽样 id | `display version` 形态 | feature 数 | 链路通知（feature / 名字 / Default→Current） | `FMRuMngRuPortLink*` |
|---|---:|---:|---|---:|---|---|
| V100R006C05 | 3 | 319 | `VRP (R) software, Version 5.70 (S2700 …)` | 27 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R008C00SPC500 | 1 | 821 | `VRP … 5.160 (S5700 …)` | 50 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R010C00SPC600 | 1 | 111 | `VRP … 5.170 (S5720 …)` | 60 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R011C10SPC600 | 1 | 2876 | `VRP … 5.170 (S5700 …)` | 57 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R019C00SPC500 | 3 | 851 | `VRP … 5.170 (S5735 …)` | 77 | `IFNET / linkUp,linkDown / off→off` | 无 |
| **V200R019C10SPC500** | 5 | **405** | `VRP … 5.170 (S5720S-28P-LI-AC …)` | **80** | `IFNET / linkUp,linkDown / off→off` | 无 |
| **V200R020C10SPC500** | 4 | **340** | `VRP … 5.170 (S5735-L24P4S-A1 …)` | **78** | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R021C00SPC100 | 3 | 2894 | `VRP … 5.170` 系 | 82 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R021C01SPC200 | 26 | 2877 | `VRP … 5.170` 系 | 83 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R021C10SPC600 | 20 | 2808 | `VRP … 5.170` 系 | 84 | `IFNET / linkUp,linkDown / off→off` | **有**（`RUMNG / on→on`） |
| V200R022C00SPC500 | 8 | 406 | `VRP … 5.170 (S6730 …)` | 107 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R024C00SPC500 | 1 | 3172 | `VRP … 5.170 (S5735 …)` | 89 | `IFNET / linkUp,linkDown / off→`**`on`** | **有**（`RUMNG / on→on`） |
| V600R023C00SPC500 | 1 | 407 | **`Version 1.23.0.1 (S310 …)`**（无 VRP 字样） | 72 | `IFNET /`**`linkup,linkdown`**`/ off→off` | 无 |

> `.27`（R024）的 `IFNET linkUp/linkDown` 是 11-06 人工打开过的，
> **不是该固件的出厂状态**；Default 列仍是 `off`。
> 加粗两行是第三轮慢登录补测拿下的，`trap all` 分别 711 / 761 行、命令回显无错误。

### 3.2 配置语法代际（13 种均有配置文本证据）

| 固件 | securityname | group 行 | mib-view 根 | cipher 形态 | 额外行 | 全局 trap 开关 |
|---|---|---|---|---|---|---|
| V100R006C05 | **`u2`** | `privacy  read-view HWview`（双空格、行首缩进） | **`iso`**（组内另有 `iso`+`lldpRemEntry`） | **`%@%@`** | — | 备份无 |
| V200R008C00SPC500 | `u1` | `privacy read-view HWview` | `internet`, `lldpRemEntry` | `%^%#` | — | 备份无 |
| V200R010C00SPC600 | `u1` | 同上 | 同上 | `%^%#` | — | **`trap disable`**（显式行） |
| V200R011C10SPC600 | `u1` | **`privacy`（无 read-view）** | **无 mib-view** | `%^%#` | — | 备份无 |
| V200R019C00SPC500 | `u1` | **`noauthentication`（无 read-view）** | 组内：无 / `internet` | `%^%#` | — | 备份无 |
| V200R019C10SPC500 | `u1` | 同上 | 组内：`internet` / `internet`+`iso`；抽样实测 `internet`,`lldpRemEntry` | `%^%#` | — | 组内：`trap enable` / 无 |
| V200R020C10SPC500 | `u1` | 同上 | `internet`, `lldpRemEntry` | `%^%#` | **`protocol source-status`** | 备份无 |
| V200R021C00SPC100 | `u1` | 同上 | 同上 | `%^%#` | `protocol source-status` | 备份无 |
| V200R021C01SPC200 | `u1` | 同上 | 同上 | `%^%#` | `protocol source-status` | 备份无 |
| V200R021C10SPC600 | `u1` | 同上 | 同上 | `%^%#` | `protocol source-status` | 备份无 |
| V200R022C00SPC500 | `u1` | 同上 | 同上 | `%^%#` | `protocol source-status` | 备份无 |
| V200R024C00SPC500 | `u1` | 同上 | 同上 | `%^%#` | `protocol source-status` | **`trap enable`**（人工补） |
| V600R023C00SPC500 | `u1` | 同上 | 同上 | **`%+%##`** | `protocol source-status` **+ `proxy protocol source-status`** | 备份无 |

**老 VRP 省略 `group` 关键字的形状**（V100R006C05，已脱敏）：

```
 snmp-agent usm-user v3 u2 nms01 authentication-mode sha <redacted> privacy-mode des56 <redacted>
```

即「用户名后面直接跟组名」；`config_pack.usm_user_group()` 已支持，
但**读回命令不能重写整行**（会改掉别人的认证参数）。

`display snmp-agent sys-info version` 也分代：老 VRP 回
`SNMP version running in the system: SNMPv3`；R019 起回
`Polling: SNMPv1:disable … / Trap: SNMPv1:disable …` 两段；YunShan 又只回
`SNMPv3` 一行 ⇒ 解析器不能按固定行数取。

### 3.3 组内不一致（**必须逐台读配置**）

| 固件 | 不一致的字段 |
|---|---|
| V100R006C05 | `mib_view_roots`（`iso` / `iso`+`lldpRemEntry`）、行首缩进（6 / 7 行） |
| V200R019C00SPC500 | `mib_view_roots`（无 / `internet`+`lldpRemEntry`） |
| V200R019C10SPC500 | `global_trap_switch`（`trap enable` / 无）、`mib_view_roots`（含 `iso` / 不含） |

### 3.4 连接参数（**命令下发的硬前置**）

| 固件 | 实测建链 | 建议 `conn_timeout` | 说明 |
|---|---:|---:|---|
| V200R019C10SPC500 | 17.66 s | **≥30 s** | 10/12 s 必假失联 |
| V200R020C10SPC500 | 14.73 s | **≥30 s** | 产品默认 15 s 正好压在边缘 |
| 其余 11 种 | 未记录 | `None`（不许默认回落） | 调用方须显式决定 |

产品 `enforce_service.connect()` 默认 `conn_timeout=15`；**本轮没有改这个默认值**
（会改变全网采集节奏，需要单独评估），只在字典 `profile.connection` 与
`fp.min_conn_timeout_for(fw)` 里把结论交给后期的能力自查 / 命令下发消费。

---

## 4. 命令清单（后期能力自查 / 下发用）

### 4.1 能力自查：6 条只读命令（13 种固件实测被接受）

```
display version
display current-configuration | include snmp-agent
display snmp-agent sys-info version
display snmp-agent local-engineid
display snmp-agent target-host
display snmp-agent trap all
```

- 13 种固件全部实测被接受；YunShan 的回显格式另见 §3.2。
- `trap all` 一律整表读回、本地按 feature 分段解析；链路通知的名字**按固件查字典**
  （`firmware_profiles.link_trap_names_for(fw)`），不要写 `linkUp`。
- **严禁用 `?` 探命令形态**：参数已完整时 `?` 会直接执行（§8）。
  能力自查命令只能来自这份白名单或产品模板。

### 4.2 下发：8 类命令草案（**全部未验证，恒 `executable=False`**）

| 类别 | 模板 | 代际差异 / 硬约束 |
|---|---|---|
| 开链路 feature | `snmp-agent trap enable feature-name IFNET` | 13 种实测固件都有 `IFNET` 段；**命令是否在配置视图被接受、是否需要交互确认，本轮没测**。撤销形态已有否证（下一行） |
| 关链路 feature | `undo snmp-agent trap enable feature-name IFNET` | **不可再撤的残留行**（10-14 事故实证，§8）⇒ **禁用**。要求零残留的指令包不能含这条写命令 |
| 补 notify-view | `<GROUP_LINE> notify-view <VIEW>` | **逐字追加**，不重写整行（会悄悄改掉 `privacy` / `read-view`）。`<VIEW>` 从该台 `read-view` 取；3 台连 read-view 都没有 ⇒ 先建 view |
| 撤 notify-view | `<ORIGINAL_GROUP_LINE>` | **正向重下发原 group 行**，不用 `undo`（`.26` 单变量实验实测） |
| 全局开关 | `snmp-agent trap enable` | `V200R010` 实测弹 `Warning: … Continue? [Y/N]:`；产品 `NetmikoChannel.send_config_line()` 答不了 `Y` ⇒ 命令被静默取消、配置一个字节没变 |
| 撤全局开关 | `snmp-agent trap disable` | **正向下发原值**，不用 `undo` |
| 下发 target-host | `snmp-agent target-host trap address udp-domain <NAC_IP> params securityname <USER> v3 privacy` | `<USER>` 在 V100R006C05 是 **`u2`** 不是 `u1`；用产品模板 `TRAP_TARGET.commands()` 生成，不手抄 |
| 撤 target-host | `undo snmp-agent target-host trap address udp-domain <NAC_IP> params securityname <USER>` | **形态与正向不同**：只到 `securityname <USER>`，不带 `v3 privacy`（V7 §21.6.5 三写法对照表）；照抄正向去 undo 会失败 |

**写命令风险台账**（`profile.write_hazards`，随 `drafts()` 一起返回）四条：
`undo_feature_switch_leaves_residue`（blocking）、`help_probe_can_execute`（blocking）、
`global_trap_enable_is_interactive`（caution）、`undo_target_host_shape_differs`（caution）。

**已由历史实跑验证过的写命令**（与本轮只读普查分开记）：

- `V200R010C00SPC600`（`.26` 单变量实验）：`target-host` 下发/撤销、`notify-view`
  追加/正向撤销、交互式全局开关。结论是「`notify-view` 是**出站**硬阻塞」，
  **不是链路事件会发**（这台 `IFNET linkUp/linkDown` 仍是 off）。
- `V200R024C00SPC500`（`.27` B4）：`trap-target` 的 dry-run → apply → undo 全链，
  running config 哈希回基线；同一台另有 10-14 事故留下的 `undo …` 残留行。

---

## 5. 字典怎么用

```python
from netpulse import firmware_profiles as fp
from netpulse import firmware_capability as fc

fp.coverage()                                      # 13 live / 0 backup / 77 台
p = fp.profile_for("V200R010C00SPC600")            # 精确串匹配，不做前缀/通配
p.link_trap_names()                                # ('linkDown', 'linkUp')
p.self_check(trap_all_text)                        # 按本固件名字解析 Current 列
p.drafts()                                         # executable=False + blocking_hazards
fp.min_conn_timeout_for("V200R019C10SPC500")        # 30；未测过返回 None
fc.capability_report(fw, config_text=cfg, trap_all_text=txt)   # 三关只读报告
```

- `self_check()` **只判 feature 开关这一关**，返回里 `scope` 明写
  `NOT an outbound-readiness verdict`。
- `capability_report()` 把 `trap_readiness.inspect_config()`（配置前置）、
  `firmware_profiles.self_check()`（feature 开关）、`write_hazards`（撤销风险）
  摆在一起，`checks` 里 `feature_switch_reversibility` 恒为 `fail`，
  `verdict` 恒为 `inspection_only`，**从不给「可以下发」结论**。
- 未建档固件：`profile_for()` 返回 `None`、`link_trap_names_for()` 返回空元组，
  能力自查必须拒绝，**不许回退到 `config_pack.LINK_FEATURES`**。
- 重建数据：`build_profiles.py` 读四份留档重新生成 `firmware_profiles.json`。

---

## 6. 未验证项 / 不许外推

1. **本轮一条写命令都没发**：`snmp-agent trap enable feature-name IFNET` 的
   语法接受度（受控实验）、交互确认、以及「打开后链路事件是否真能出站」，
   仍未分离；**但它的撤销形态已被 10-14 事故否证**（§8），不是待验证项。
2. 每种固件只抽 1 台；同一固件组内语法已证实会变（§3.3）。
3. 备份证据停在 **2026-10-19 / 10-28**，真机证据是 **2026-11-07 只读快照**；
   所有结论带「截至该次读数」，不是「此刻」。
4. 第二个指令包**仍未注册**；`TRAP_TESTED_FIRMWARES` 仍是 1/77。
   本轮不改 `config_pack.prerequisites()` 的任何下发判据，只提供查表数据
   与只读报告；`trap_feature_state()` 仅修了大小写静默失配。
5. `trap_stats` 的 `ignored_by_source` 是**进程内计数 + 快照**，不是持久化事件；
   进程重启后归零，不参与 `reconcile()` 对账。

---

## 7. 「全网段不可达」是如何被推翻的（超时归因）

首轮 13 台抽样 5 台超时，换机补测后剩 2 种（9 台）被记成「全网段不可达」。
本轮先做 TCP 层复核：

- 9 台 **22 端口全通**，且都回 `SSH-2.0--` banner ⇒ 不是路由 / ACL / 设备宕机；
- 全库 `config_backups` 最新 2026-10-28、绝大多数停在 10-19 ⇒ 备份时效是另一件事，
  不能拿来当「网段不通」的证据。

再对 `id=405` 逐组试 netmiko 参数（同设备、同凭据）：

| 参数组 | 结果 |
|---|---|
| `conn_timeout=25, timeout=30` | **OK 15.9 s** |
| `conn_timeout=10, timeout=60` | FAIL 10.1 s `No existing session` |
| `+ banner_timeout=30, auth_timeout=30` | FAIL 10.1 s |
| `+ global_delay_factor=2` | FAIL 10.1 s |

⇒ **只有 `conn_timeout` 起作用**：这两代设备的 paramiko SSH transport 建链要
15~17 秒，与 `timeout` / `banner_timeout` / `auth_timeout` / `global_delay_factor`
全无关。`slow_retry.py` 用 30s 重读，`id=405` 17.66s、`id=340` 14.73s 均 `ok`，
13/13 覆盖。**产品 `connect()` 默认 15s 正好压在边缘**，后期做能力自查或命令下发
必须显式传 ≥30s（字典 `profile.connection` / `fp.min_conn_timeout_for()`）。

> 教训与 §8 同源：**「超时」和「不可达」在日志里长得一样**，判据必须落到
> 更低的层（TCP banner / 参数归因），否则会把 9 台设备误标成不能覆盖的固件。

---

## 8. 写命令撤销的否证，以及 `.26` 基线只读复核

### 8.1 为什么不去 `.26` 重跑一次写验证

上一轮把「逐代验证 `snmp-agent trap enable feature-name IFNET` 能否撤销」列为下一步。
回查 `test/2026-10-14-trap-readonly/NOTES.md` 后确认，这个问题在 `.27`
（V200R024C00SPC500）上**已经由一次事故完整实证**：

1. `?` 探针因 `trap-name` 可选、帮助给了 `<cr>` 而**把命令真实执行了** ⇒
   `snmp-agent trap enable feature-name IFNET` 在该固件上**被接受**；
2. `undo snmp-agent trap enable feature-name IFNET` ⇒ 原行消失，但配置里
   **多出 `undo …` 这一行本身**；
3. 再发一次同样的 `undo`，回显为空、无任何效果（undo 撤不掉 undo）；
4. VRP 全局视图没有「删除某行配置」的操作 ⇒ **running config 无法零残留**。
   启动配置干净（全程未 save），重启后残留消失，但生产交换机不能为做实验重启。

`.26` 是目前唯一一台「running config 逐字节回基线、零残留」的干净实验台
（V7 §21.6.9）。在它身上重复一次只会永久留下同一条 `undo …` 残留，
且得不到任何新信息。⇒ 本轮**不做写验证**，改为把这条否证写进字典与能力自查。

### 8.2 `.26` 只读复核（0 条写命令）

`recheck_baseline.py` 连上 `.26` 只发 3 条 `display`，结果：

| 项 | 读数 |
|---|---|
| running config `sha256` | `ae6e9018…d347eea39`，**与五次实跑基线逐字节相同** |
| SNMP 行数 | 11（`snmp-agent trap disable` 显式行在） |
| target-host | 空；notify-view 无 |
| `trap all` | 853 行；`IFNET / linkDown,linkUp = off/off` |
| 结论 | `baseline_intact` |

⇒ 上一轮「零残留」结论至今仍成立；本轮也没有动过它。

---

## 9. 文件清单与复跑

| 文件 | 说明 |
|---|---|
| `probe.py` | 只读普查主脚本；`--firmware` 单台；`--conn-timeout` 缺省 30；有守卫自检 |
| `probe-13.json` / `probe-13.log` | 首轮 13 台（8 ok / 5 假失联） |
| `retry.py` / `probe-retry.json` / `retry.log` | 换机补测（3 ok / 2 种仍假失联） |
| `slow_retry.py` / `probe-slow.json` / `slow_retry.log` | **30s 慢登录补测（2 ok ⇒ 13/13）** |
| `recheck_baseline.py` / `recheck-baseline.json` | `.26` 零写入基线复核（§8.2） |
| `offline_backup_matrix.py` / `backup-matrix.json` | 77 份最新备份的语法矩阵 |
| `build_profiles.py` | 合并四份留档 → `backend/netpulse/firmware_profiles.json` |
| `probe-pilot.json` | 单台先验留档（`.26`） |

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-firmware-probe/probe.py --firmware V200R010C00SPC600  # 单台
.venv/bin/python ../test/2026-11-07-firmware-probe/probe.py --conn-timeout 30             # 13 种
.venv/bin/python ../test/2026-11-07-firmware-probe/slow_retry.py                          # 慢登录补测
.venv/bin/python ../test/2026-11-07-firmware-probe/recheck_baseline.py                    # .26 只读复核
.venv/bin/python ../test/2026-11-07-firmware-probe/offline_backup_matrix.py
.venv/bin/python ../test/2026-11-07-firmware-probe/build_profiles.py
.venv/bin/python -m unittest tests.test_firmware_profiles tests.test_firmware_capability
```

**敏感信息**：留档里的管理 IP 已替换为 `<redacted>`（按 `switch_id` 可查台账），
cipher / community 在解析前打码；**产品数据文件不含任何 IP 与密钥**。
`network_rank()` 里的网段前缀是补测排序逻辑，不是设备地址，故保留。
