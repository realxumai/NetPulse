# §30.15 IFNET 从「缺件」降为「离线未证实」— 验收留档（2026-11-09）

## 用户报的三件事

1. `.26` 在能力自检列表显示「**缺 IFNET 开关，未证实**，可下发」——这个状态是怎么来的？
   能不能更准确？
2. 「**走查**」是什么意思？
3. 点了「在此下发（预填这台）」，预选 `snmp-link-trap`，走查却回
   `noop 无需下发：链路 trap 的三块前置在本设备上已全部就绪；本包没有可写的动作`
   —— 与列表的状态**直接矛盾**。

## 查到的原因

### ① 「缺 IFNET 开关」的成因

`trap_capability()` 只读**离线配置备份文本**，判据是「有没有
`snmp-agent trap enable feature-name IFNET` 这一行」。这与设备开没开是两件事：

- 该 feature 出厂 `Default=off`；
- 裸 `snmp-agent trap enable` 会把 `display snmp-agent trap all` 里各 feature 的
  **Current 列**置 `on`；
- **Current 列不进 running config**，配置备份里永远看不到它。

真库 77/77 台配置都没有这行（零区分度），但：
- `.27`（192.127.241.27）没有这行，11-06 拔插 GE0/0/2 仍收到 link_down / link_up
  （9 条 trap 里 4 条是链路 up/down）；
- `.26`（192.127.241.26）连设备读 `trap all`，IFNET 的 linkDown/linkUp
  **Current = on**。

所以旧口径的「缺」是**离线证据不足被写成了缺件**。

### ② 「走查」

dry-run 的旧中文名。它做的事：连设备读 `display current-configuration`、
`display snmp-agent trap all`、`local-engineid`，算出「还缺哪几块、将要发哪些
命令」，**一条写命令都不发**。名字既像巡检又像排查，看不出「只读」。

### ③ 为什么列表说缺、走查说够

**同一条事实，两套判据**：

| 判据 | 证据来源 | `.26` 读数 | 结论 |
|---|---|---|---|
| 能力页（离线） | 配置备份文本里有没有显式行 | 没有 | 缺件 → `push_route` → 可下发 |
| 指令包（在线） | 设备 `trap all` 的 Current 列 | on | 三块就绪 → `noop` |

两者都不是 bug，是证据等级不同。修法不是把两句话都改委婉，而是让它们**同源**：
离线读不到 Current 列，就不许拿它判缺件。

## 改法（用户拍板：降为「未证实」，不算缺件）

### 后端

- `switch_capability.trap_capability()`：`missing` 不含 `IFNET 开关`；新增
  `detail.unverified`。`state` / `pushable` / `push_route` 只由 `missing` 决定。
- `_TRAP_DRAFT_MAP` / `_PUSH_ROUTES` 里的 `"IFNET 开关"` 映射**保留**（在线确认
  Current=off 时才用得上），中文串仍逐字不可改。
- `config_pack.trap_feature_state()`：先剔纯分隔符 token、再去名字尾部冒号。
  原实现遇 `linkDown : off : on` 会把冒号当一列，`parts[2]` 落在 Default 列，
  「出厂 off、此刻 on」读成 off ⇒ 多发一条 feature enable（真机上是一次多余写）。
  真机格式是 `test/2026-10-17-p0-plan/trap_all.txt` 的三列空格分隔。
- `config_pack.ALREADY_CONFIGURED`：补一句读数来源，两处不一致时以设备侧为准。

### 前端

- 列表：状态回「具备」；IFNET 变独立灰标「IFNET 待核」，不与「可下发」角标混排。
- 抽屉：文案改「离线证据覆盖不到，不是缺件」，写清能证明什么 / 为什么不能 /
  拿什么证明。
- 两个入口分开：
  - 「在此下发（预填这台）」——只在 `push_route.order` 非空时出现；
  - 「连设备核对（只读预演）」——任何 trap 台都有，固定用 `snmp-link-trap`
    （只有它的 `plan()` 读 `trap all`；旧实现预选 `trap-target`，白名单外先吃
    `firmware_not_tested`，说核对却读不到东西）。
- 术语：「走查」→「只读预演」；对话框区分 `verify` / `push`，核对不出现
  「确认下发」按钮。
- 过渡态：前端读磁盘即时生效、后端要重启。旧进程仍把 IFNET 挂在 `missing` 里，
  抽屉用 `capLegacyIfnetJudge()` 直说「判据来自旧版 API，重启后提示消失」，
  并要求以核对读数为准——不装作没有矛盾。

## 真库前后对比（只读，未连设备）

| 指标 | 改前 | 改后 |
|---|---|---|
| `.26`（R010） | partial，缺 IFNET，pushable ✅ | **ok / 具备**，IFNET 待核 |
| `.27`（R024） | partial，缺 IFNET，pushable ❌ | **ok / 具备**，IFNET 待核 |
| 全网 `pushable` | 1（唯一那台就是 `.26` 的假可通过） | 0 |
| trap ok / partial | 0 / 77 | 2 / 75 |

## 验收

- `test_capability_ifnet.py` 20 条，含：
  - `OfflineOnlineAgreementTests`：同一台设备「离线判 ok」⇔「指令包无写动作」，
    并反证「只有 Current=off 才需要写」；
  - `TrapAllParsingTests`：真机格式 / 冒号格式 / 小写名 / 缺 feature 四种。
- `test/2026-11-09-ifnet-unverified/render.mjs` **26 条**真 Vue + Element Plus
  挂载（三个场景）：
  1. `.26` 形态 → 具备 + IFNET 待核、无「可下发」、无「在此下发」、
     有「连设备核对」、页面无「走查」；
  2. 真缺 target-host → 「可下发」+「在此下发」照旧，核对入口并存；
  3. 核对走一遍 → 对话框只读语义、预选 `snmp-link-trap`、预演真发请求、
     `noop` 原因可读、无「确认下发」。
- 后端全量回归见 `scripts/run-regression.sh be`（本次 1464 条）。

## 边界

`unverified` 只表示「离线证据覆盖不到」，**不表示设备已开或已关**。定性只能连设备
读 `trap all` 或看 `trap_events` 页；能力页永远不拿配置文本冒充在线读数。
本次全程未连设备、未下发命令、未写生产库。
