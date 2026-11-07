# 固件命令字典 · 13 种固件只读普查（2026-11-07 16:51–17:10）

**目的（用户口径）**：「把各种不同固件对应的命令都记录好，后期做设备能力自查、
命令下发都用得到」。本轮只做**只读取证 + 结构化留档**，**没有下发任何配置、
没有注册第二个指令包、没有改 `config_pack.PACKS`**。

产出：

| 文件 | 作用 |
|---|---|
| `backend/netpulse/firmware_profiles.py` | 生产侧查询 API（能力自查 / 下发前查表） |
| `backend/netpulse/firmware_profiles.json` | 13 种固件 / 77 台的机器可读字典（**不含管理 IP 与密钥**） |
| `backend/tests/test_firmware_profiles.py` | 22 条单测，钉住证据分级、精确匹配、草案恒不可执行 |
| 本目录 `probe-13.json` / `probe-retry.json` / `backup-matrix.json` | 原始留档（管理 IP 已脱敏） |

**是否已回写 V7**：是，见 V7 §21.6.10；`CHANGELOG.md` 同轮记录。

---

## 1. 结论速览

- **13 种固件 / 77 台**：11 种真机只读实测（覆盖 68 台）、2 种 SSH 全网段不可达
  （`V200R019C10SPC500` 5 台 / `V200R020C10SPC500` 4 台，只有配置备份推断）。
  不可达的 9 台**不许按同代固件补齐**，字典里标 `backup_only`。
- **`config_pack.LINK_FEATURES = (FMRuMngRuPortLinkUp, FMRuMngRuPortLinkDown)`
  只在 2 种固件上查得到**（`RUMNG` feature）：`V200R021C10SPC600`（20 台）、
  `V200R024C00SPC500`（1 台）。**9 种固件（47 台）实测根本没有这两个名字**，
  另有 2 种（9 台）未验。硬编码会让这 47 台永远判 `missing_feature_trap_switch`。
- **11 种实测固件都有 `IFNET` 段的链路通知**，Default 一律 `off`；只有 `.27`
  （R024）被人工开到 Current=`on`。**V600R023（YunShan）是全小写
  `linkup` / `linkdown`**，`config_pack.trap_feature_state()` 按 `parts[0] == feature`
  精确匹配 ⇒ 用 `linkUp` 去查会失配。
- **同固件内部语法也不一致**：`V100R006C05` / `V200R019C00SPC500` /
  `V200R019C10SPC500` 的 `mib-view` 根、全局开关、行首缩进在组内就有两种写法。
  ⇒ 字典只给**代际默认值**，下发前必须逐台读 running config。
- 本轮**没有验证任何写命令**（不进 `system-view`）。所有草案恒
  `executable=False / verification_pending=True`，`PACKS` 仍只有 `trap-target`。

---

## 2. 方法与硬边界

| 项 | 做法 |
|---|---|
| 抽样 | 每种固件 1 台（`is_active`，按 id 升序取最小）；首轮 13 台 |
| 命令 | **白名单 6 条 `display`**，反向用例 9 条写形态/全文读必须被守卫拦下 |
| 禁止 | `system-view`、`save`、任何 `undo` / `snmp-agent` 配置命令、`display current-configuration`（全文含 cipher） |
| 连接 | 逐台串行、每台一个短连接、连上先比 `base_prompt` 与台账 `switches.name` |
| 落盘 | cipher / community 一律打码；`trap all` 全文不落盘，只留行数 + sha256 + 解析结果 |
| 副本来 | 不写库、不改配置、不发 trap；周期采集在跑也安全 |
| 失败 | 不可达 / 超时 ⇒ `unreachable` + 原因，**不填猜测值** |

`display snmp-agent trap all` 坚持**整表读回后本地过滤**，不用 `| include`：
实测每台 27–107 个 feature、217–1338 行，用 `| include link` 会把没有 feature 名
的那一行和表头一起切掉。单次耗时 <1 秒，11-06 那次超时是同一实验里连读四回
叠加，不是命令本身慢。

**补测**：首轮 5 台 `NetmikoTimeoutException` 全在 `192.127.241.x` 中段。
按网段优先级换同固件其它设备再试，又拿下 3 种（`R021C00` / `R021C01` / `R021C10`）；
`R019C10` 5 台、`R020C10` 4 台**全数试完仍不可达** ⇒ 如实留 `backup_only`。

---

## 3. 固件 × 命令/能力对照表

### 3.1 只读回显与链路 trap（真机实测 11 种）

| 固件 | 台数 | 抽样 id | `display version` 形态 | feature 数 | 链路通知（feature / 名字 / Default→Current） | `FMRuMngRuPortLink*` |
|---|---:|---:|---|---:|---|---|
| V100R006C05 | 3 | 319 | `VRP (R) software, Version 5.70 (S2700 …)` | 27 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R008C00SPC500 | 1 | 821 | `VRP … 5.160 (S5700 …)` | 50 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R010C00SPC600 | 1 | 111 | `VRP … 5.170 (S5720 …)` | 60 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R011C10SPC600 | 1 | 2876 | `VRP … 5.170 (S5700 …)` | 57 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R019C00SPC500 | 3 | 851 | `VRP … 5.170 (S5735 …)` | 77 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R021C00SPC100 | 3 | 2894 | `VRP … 5.170` 系 | 82 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R021C01SPC200 | 26 | 2877 | `VRP … 5.170` 系 | 83 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R021C10SPC600 | 20 | 2808 | `VRP … 5.170` 系 | 84 | `IFNET / linkUp,linkDown / off→off` | **有**（`RUMNG / on→on`） |
| V200R022C00SPC500 | 8 | 406 | `VRP … 5.170 (S6730 …)` | 107 | `IFNET / linkUp,linkDown / off→off` | 无 |
| V200R024C00SPC500 | 1 | 3172 | `VRP … 5.170 (S5735 …)` | 89 | `IFNET / linkUp,linkDown / off→`**`on`** | **有**（`RUMNG / on→on`） |
| V600R023C00SPC500 | 1 | 407 | **`Version 1.23.0.1 (S310 …)`**（无 VRP 字样） | 72 | `IFNET /`**`linkup,linkdown`**`/ off→off` | 无 |

> `.27`（R024）的 `IFNET linkUp/linkDown` 是 11-06 人工打开过的，
> **不是该固件的出厂状态**；Default 列仍是 `off`。

### 3.2 配置语法代际（含 2 种仅备份推断）

| 固件 | securityname | group 行 | mib-view 根 | cipher 形态 | 额外行 | 全局 trap 开关 |
|---|---|---|---|---|---|---|
| V100R006C05 | **`u2`** | `privacy  read-view HWview`（双空格、行首缩进） | **`iso`**（组内另有 `iso`+`lldpRemEntry`） | **`%@%@`** | — | 备份无 |
| V200R008C00SPC500 | `u1` | `privacy read-view HWview` | `internet`, `lldpRemEntry` | `%^%#` | — | 备份无 |
| V200R010C00SPC600 | `u1` | 同上 | 同上 | `%^%#` | — | **`trap disable`**（显式行） |
| V200R011C10SPC600 | `u1` | **`privacy`（无 read-view）** | **无 mib-view** | `%^%#` | — | 备份无 |
| V200R019C00SPC500 | `u1` | **`noauthentication`（无 read-view）** | 组内：无 / `internet` | `%^%#` | — | 备份无 |
| V200R019C10SPC500 ★ | `u1` | 同上 | 组内：`internet` / `internet`+`iso` | `%^%#` | — | 组内：`trap enable` / 无 |
| V200R020C10SPC500 ★ | `u1` | 同上 | `internet`, `lldpRemEntry` | `%^%#` | **`protocol source-status`** | 备份无 |
| V200R021C00SPC100 | `u1` | 同上 | 同上 | `%^%#` | `protocol source-status` | 备份无 |
| V200R021C01SPC200 | `u1` | 同上 | 同上 | `%^%#` | `protocol source-status` | 备份无 |
| V200R021C10SPC600 | `u1` | 同上 | 同上 | `%^%#` | `protocol source-status` | 备份无 |
| V200R022C00SPC500 | `u1` | 同上 | 同上 | `%^%#` | `protocol source-status` | 备份无 |
| V200R024C00SPC500 | `u1` | 同上 | 同上 | `%^%#` | `protocol source-status` | **`trap enable`**（人工补） |
| V600R023C00SPC500 | `u1` | 同上 | 同上 | **`%+%##`** | `protocol source-status` **+ `proxy protocol source-status`** | 备份无 |

★ = 真机不可达，只有截至 2026-10-19 的备份推断。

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

---

## 4. 命令清单（后期能力自查 / 下发用）

### 4.1 能力自查：6 条只读命令（11 种固件实测被接受）

```
display version
display current-configuration | include snmp-agent
display snmp-agent sys-info version
display snmp-agent local-engineid
display snmp-agent target-host
display snmp-agent trap all
```

- 2 种 `backup_only` 固件**未验**，不可假定被接受；YunShan 的回显格式另见 §3.2。
- `trap all` 一律整表读回、本地按 feature 分段解析；链路通知的名字**按固件查字典**
  （`firmware_profiles.link_trap_names_for(fw)`），不要写 `linkUp`。

### 4.2 下发：8 类命令草案（**全部未验证，恒 `executable=False`**）

| 类别 | 模板 | 代际差异 / 硬约束 |
|---|---|---|
| 开链路 feature | `snmp-agent trap enable feature-name IFNET` | 11 种实测固件都有 `IFNET` 段；**但命令是否在配置视图被接受、是否需要交互确认，本轮没测**。YunShan 的 trap 名小写只影响读回解析 |
| 关链路 feature | `undo snmp-agent trap enable feature-name IFNET` | **`.27` 上会留一条不可再撤的残留行**（V7 §21.6.3），不要用 |
| 补 notify-view | `<GROUP_LINE> notify-view <VIEW>` | **逐字追加**，不重写整行（会悄悄改掉 `privacy` / `read-view`）。`<VIEW>` 从该台 `read-view` 取；3 台连 read-view 都没有 ⇒ 先建 view |
| 撤 notify-view | `<ORIGINAL_GROUP_LINE>` | **正向重下发原 group 行**，不用 `undo`（`.26` 单变量实验实测） |
| 全局开关 | `snmp-agent trap enable` | `V200R010` 实测弹 `Warning: … Continue? [Y/N]:`；产品 `NetmikoChannel.send_config_line()` 答不了 `Y` ⇒ 命令被静默取消、配置一个字节没变 |
| 撤全局开关 | `snmp-agent trap disable` | **正向下发原值**，不用 `undo` |
| 下发 target-host | `snmp-agent target-host trap address udp-domain <NAC_IP> params securityname <USER> v3 privacy` | `<USER>` 在 V100R006C05 是 **`u2`** 不是 `u1`；用产品模板 `TRAP_TARGET.commands()` 生成，不手抄 |
| 撤 target-host | `undo snmp-agent target-host trap address udp-domain <NAC_IP> params securityname <USER>` | **形态与正向不同**：只到 `securityname <USER>`，不带 `v3 privacy`（V7 §21.6.5 三写法对照表）；照抄正向去 undo 会失败 |

**已由历史实跑验证过的写命令**（与本轮只读普查分开记）：

- `V200R010C00SPC600`（`.26` 单变量实验）：`target-host` 下发/撤销、`notify-view`
  追加/正向撤销、交互式全局开关。结论是「`notify-view` 是**出站**硬阻塞」，
  **不是链路事件会发**（这台 `IFNET linkUp/linkDown` 仍是 off）。
- `V200R024C00SPC500`（`.27` B4）：`trap-target` 的 dry-run → apply → undo 全链，
  running config 哈希回基线。

---

## 5. 字典怎么用

```python
from netpulse import firmware_profiles as fp

fp.coverage()                                      # 11 live / 2 backup / 13 种 / 77 台
p = fp.profile_for("V200R010C00SPC600")            # 精确串匹配，不做前缀/通配
p.link_trap_names()                                # ('linkDown', 'linkUp')
p.self_check(trap_all_text)                        # 按本固件名字解析 Current 列
p.drafts()                                         # executable=False, verification_pending=True
fp.self_check("未知固件", trap_all_text)            # not_tested，不回退硬编码
```

- `self_check()` **只判 feature 开关这一关**，返回里 `scope` 明写
  `NOT an outbound-readiness verdict`：`notify-view` / 全局 `trap enable` /
  `target-host` / engineID 都不在它管辖内。
- `backup_only` 固件的 `link_trap_names()` 返回**空元组** ⇒ 能力自查必须拒绝，
  不许回退到 `config_pack.LINK_FEATURES`。
- 重建数据：`build_profiles.py` 读三份留档重新生成 `firmware_profiles.json`。

---

## 6. 未验证项 / 不许外推

1. **2 种固件（9 台）没有真机数据**，字典里的命令草案是按同代 VRP5 推断，
   已在 `notes` 里明写「未经该固件真机验证，禁止直接下发」。
2. **本轮一条写命令都没发**：`snmp-agent trap enable feature-name IFNET` 的
   语法接受度、交互确认、撤销形态、是否真能让链路事件出站，全部未分离。
3. 每种固件只抽 1 台；同一固件组内语法已证实会变（§3.3）。
4. 备份证据停在 **2026-10-19 / 10-28**，真机证据是 **2026-11-07 只读快照**；
   所有结论带「截至该次读数」，不是「此刻」。
5. 第二个指令包**仍未注册**；`TRAP_TESTED_FIRMWARES` 仍是 1/77。
   本轮不改 `config_pack` 的任何下发判据，只提供查表数据。

---

## 7. 文件清单与复跑

| 文件 | 说明 |
|---|---|
| `probe.py` | 只读普查主脚本；`--firmware` 单台先验；有守卫自检 |
| `probe-13.json` / `probe-13.log` | 首轮 13 台（8 ok / 5 unreachable） |
| `retry.py` / `probe-retry.json` / `retry.log` | 换机补测（3 ok；2 种固件全数试完仍不可达） |
| `offline_backup_matrix.py` / `backup-matrix.json` | 77 份最新备份的语法矩阵 |
| `build_profiles.py` | 合并三份留档 → `backend/netpulse/firmware_profiles.json` |
| `probe-pilot.json` | 单台先验留档（`.26`） |

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-firmware-probe/probe.py --firmware V200R010C00SPC600  # 单台
.venv/bin/python ../test/2026-11-07-firmware-probe/probe.py                               # 13 种
.venv/bin/python ../test/2026-11-07-firmware-probe/offline_backup_matrix.py
.venv/bin/python ../test/2026-11-07-firmware-probe/build_profiles.py
.venv/bin/python -m unittest tests.test_firmware_profiles
```

**敏感信息**：留档里的管理 IP 已替换为 `<redacted>`（按 `switch_id` 可查台账），
cipher / community 在解析前打码；**产品数据文件不含任何 IP 与密钥**。
`network_rank()` 里的网段前缀是补测排序逻辑，不是设备地址，故保留。
