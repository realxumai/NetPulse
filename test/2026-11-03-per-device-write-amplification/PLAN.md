# 后续计划：降低逐设备轮询的写放大（审核修订版）

> **状态（2026-11-04）：任务 0~3 已执行并上线（08:36 起 `=all` 全网生效），读数与留档见同目录
> `NOTES.md`；任务 4（缩短持锁事务）依任务 0 的测量决定**不做**——单次轮询从 525s 掉到 19s 之后，
> 锁窗口不再是主要矛盾，理由写在 NOTES 的「与计划假设不同的三条事实」里。
> W 的 45→30→19 试验属容量决策，**没有自行调整**，仍是 `{"value": 19, "period_sec": 150}`。**

> 交付对象：接手本计划的另一个 agent。本文自带当前状态、证据、设计边界与验收口径，
> 不依赖上一轮对话。**先读「现状」「审核修正了什么」与「不要做什么」，再动代码。**
>
> 本版是对 `c58018f` 那版计划的审核结果落盘。原「任务 1 + 任务 2」重排为
> **任务 0（先归因）→ 任务 1（台账范围）→ 任务 2（flap 窗口）→ 任务 3（事件去重）**，
> 任务 4 是测量后再定的可选项。四条 P0 级修正见下一节，**没按修订版做会出正确性问题**。

## 现状（2026-11-03 17:24）

- 分支 `main`，HEAD `c58018f`（本地，未推送）。逐设备轮询已上线：
  `collect_dispatch`（beat 每 10s）→ `poll_switch`（Celery threads pool）→ `settle_switch` / `persist_switch`。
- 运行参数：`backend/.runtime/collect_replicas.json` = `{"value": 19, "period_sec": 150}`；
  worker unit：`--pool=threads --concurrency=19`。
- 服务四个 unit：`netpulse-api` / `netpulse-worker` / `netpulse-enforce-worker` / `netpulse-beat`
  （模板在 `scripts/systemd/`，环境变量只有一份 `/etc/netpulse.env`）。
- 最近两次相关提交：
  - `89e8545` 修派发额度被在途设备吃光 + `poll_length_sec` 改记整次任务墙钟；
  - `606a3a9` 记录 W=45 实测结果并回退到 19。
- **代码坐标（已逐条核对，行号会漂、锚文本不会）**：
  - `collect_worker.py::poll_switch`（约 1328 行起）；预读取台账锁在约 1440 行；
    `recent_switch_ids` 读窗口在约 1449 行；`remember_sightings` 写窗口在约 1486 行；
    旁路列段在约 1489~1533 行；决策事件落库在约 1565 行。
  - `settlement.py::settle_switch`（约 265 行起）；`places = terminal_places(seen)` 在约 302 行；
    `others`/`mac_flap` 分支在约 303~311 行；`miss_rounds` 复位在约 304 行；缺席结算在约 341~353 行；
    终端口判据 `is_terminal_place` 在约 73~98 行。
  - `collect_store.py::persist_switch`（约 439 行起）；幂等栅栏在约 465~473 行；
    **第二次** `ledger_rows_locked` 在约 477 行；逐行写入含 `last_seen = now` 在约 479~502 行；
    settle 侧事件落库在约 504~512 行。不加锁的预读助手 `ledger_for_switch` 在约 408 行。
  - `enforce_plan.py::_decide`：无位置的未授权 → `reason=uplink_only`/`multi_port_same_switch`
    约在 272~274 行；无策略 → `no_policy`（`KIND_ALERT`）约在 326 行。
  - `task_runs.py::record_poll` 在约 203 行，`POLL_TASK = "collect_switch"` 在约 200 行。
  - `celery_app.py::poll_switch_task` 在约 167 行：**整个任务只有一个 commit（约 207 行）**，
    `LedgerRace` 与任何异常都回滚整笔并 `schedule.abort`（约 208~216 行）。
- **V7 锚点（原计划的章节引用是错的，照它写会把结论落到别处）**：
  逐设备轮询在 **§2.5.2**（303 行起）；「终端口」判据与错值自愈在 **§4.5**（2164~2172 行）；
  角色表在 **§5.1**（2213 行起）。**§4.3.8 是「请求立即采集/催采」，§4.3.9 是旁路列降频**，
  §4.3.8 里那句「7.2 秒拖到 435.9 秒」讲的是别的事。

## 审核修正了什么（先读这张表）

| # | 原计划写法 | 问题 | 修订后的判据 |
|---|---|---|---|
| P0-1 | `places` 为空 → **不更新已有行** | 原本定位在本台、本轮只在干道/上联被看到的行不再复位 `miss_rounds`。`P=150` 时阈值 `ceil(300/150)+1 = 3`，**三轮约 7.5 分钟就把在线终端写成 `offline` 并补一条 `disappear`** | 跳过只适用于「该行当前不归属本台」的新行；`current_switch_id == 本台` 的行**照旧复位 `miss_rounds=0` / `status=online` / `last_seen`**。现成反例就是 `backend/tests/test_settle_switch.py:58-65`（行在本台 + 本轮只在 uplink） |
| P0-2 | 非终端 MAC **不发逐 MAC 事件** | 与 AGENTS 硬约束冲突：「**标 `downlink` 不等于不做准入**：`unauthorized` 只看白名单，与 `port.role` 无关，**告警照常产生**」；且 `test_enforce_plan.py:470-515` 钉住了 `uplink_only`/`multi_port_same_switch` 必须存在并进入判定层。砍事件 = 护栏少一层且不报错 | **任务 1 只收窄台账写入范围，事件一律保留**；降量交给任务 3 的 TTL 去重。要真砍必须人工拍板 + 改 AGENTS/V7 + 在 CHANGELOG 写「撤销 XXX 的理由」 |
| P0-3 | 任务 2 只给 `persist_switch` 写事件前去重 | **每个未授权 MAC 现在写两行** `detection_events`：settle 侧（`collect_store.py:504-512`）+ 决策侧（`collect_worker.py:1565` → `persist_decision_events`）。只去重前者，`< 100 行/分钟` 达不到；且 `message.settle.events` 与 `message.events` 是两个不同口径，不能拿前者当总量 | 去重必须**同时覆盖决策侧**（或把闸门提到事件产生处）。验收一律按 `event_type` 分组统计，不看单个计数器 |
| P0-4 | 2P flap 窗口（`remember_sightings` / `recent_switch_ids`）不进计划 | 窗口现在记**全部** sighting，而 `settle_switch` 在看 `places` **之前**先判 `others` → **核心机干道上看到的 MAC 会把接入机上同一 MAC 的结算冻结成 `mac_flap`：不改位置、不出 `unauthorized`、不投递阻断**，且汇聚机每 150 秒续一次窗口、`2P=300` 秒内永不解除。这正是 W3-4 用「按接口名排除聚合口」修掉的形状，但对照用例 `test_dm.py:2622-2650` 只走整轮 `settle()`，**逐设备路径没有覆盖** | 新增**任务 2**：窗口只写终端位置的 sighting。这条既是准入正确性，也是汇聚台每轮的 `mac_flap` 事件量与 Redis 写量 |
| P1-1 | 直接按「200~380 行台账」开工 | 归因未测：12 行/秒里 `unauthorized`、`uplink_only`、`no_policy`、`mac_flap`、`enforce_held`、`collect_stale` 各占多少不知道。settle 侧的 `unauthorized` 行**不存 `reason`**（`collect_store.py:507-511` 的构造里没有 `detail`），历史上只能靠 `switch_id IS NULL` 认 | 先做**任务 0**（只读测量），拿到分布再动代码；并顺手让新写的事件把 `reason` 存进 `detail`（成本一行） |
| P1-2 | 「缩集合」是行锁的唯一解 | `collect_worker.py:1440` 在**旁路列 walk 之前**取 `FOR UPDATE`，锁一直握到任务末尾 `session.commit()`（`celery_app.py:207`）。W=45 时 83 → 163 秒更像是**持锁时长**吃掉了并发，而不是行数 | 列为**任务 4（可选）**，任务 0 测出持锁窗口再决定，别在归因前动 |
| P1-3 | 目标值当绝对数用 | AGENTS 已注明本机（CPU 饱和的开发机）墙钟是生产口径的 4~5 倍，W=45 那批数只能用于臂间比较 | 验收必须写明测在哪台机器；跨机比较只比同机同口径的臂间差 |

## 为什么要做（实测证据）

单次 `poll_switch` 的耗时随「这台有多少 MAC」线性增长，原因是**每轮重写台账 + 每个未授权 MAC 每轮写两行事件**：

- `task_runs.message.settle` 实测：`ledger_updated` **200~380**，`events` **200~380**（一一对应，都只是 settle 侧）。
- 近 10 分钟 `detection_events` 写入 **7156 行（≈12 行/秒）**，`device_location_history` 为 0
  （0 是因为行早已存在，`appear` 只在新建行时写）。
- 并发实验：W 从 19 提到 45 后 `inflight` 能打满 45，但单次任务中位 **83 → 163 秒**、p90 232 秒，
  5 分钟成功次数 53 → 55（没涨），心跳中位 271~354 → **475 秒**。
- 结论：瓶颈是**数据库写与共享行锁**（上联/干道 MAC 会被多台同时看到，
  `ledger_rows_locked` 的 `mac IN (seen)` 那一支让每台都对同一个 MAC 行取 `FOR UPDATE`），不是 SNMP 并发。
  写放大修掉之前，加 W 只会放大锁等待。

**`ledger_updated` 当「真实 UPDATE 数」是成立的**，理由要写下来免得后人误读：
`persist_switch` 每行都执行 `target.last_seen = now`（`collect_store.py:501`），值必然变化，
SQLAlchemy 的 history 判定就会发一条 UPDATE；其余列同值时不发。所以**行数 ≈ UPDATE 数**，
而任务 1 里「`last_seen` 只对终端位置刷新」正是台账那一路的写入开关。

## 目标

把单次轮询的台账更新与事件写入量降一个数量级，使 W=45、P=150 的配置有可行性：

| 指标 | 现在 | 目标 | 口径 |
|---|---|---|---|
| 单次 `settle.ledger_updated` | 200~380 | 只随「本台终端 MAC」增长（多数台 < 100） | `task_runs.message.settle` |
| 单次 settle 侧 `settle.events` | 200~380 | 常规轮询 0~5 | 同上，**不等于** `message.events` |
| `detection_events` 写入率 | ~700/分钟 | < 100/分钟 | **按 `event_type` 分组**给数，两类写入都要算 |
| 跨台干道 MAC 造成的 `mac_flap` | 未测 | 汇聚台每台每轮 0 | 任务 2 的判据 |
| W=45 单次任务中位 | 163 秒（开发机） | 同机显著下降；绝对值 < 40 秒只在生产口径承诺 | 标明机器 |
| W=45 心跳中位 | 475 秒（开发机） | ≤ 180 秒（生产口径） | 标明机器 |

## 任务 0：先归因（只读，不改代码）

1. 事件分布（近 10 分钟，按类型）：
   `SELECT event_type, COUNT(*) FROM detection_events WHERE created_at >= ? GROUP BY event_type ORDER BY 2 DESC`
   再看 settle 侧 `unauthorized` 里 `switch_id IS NULL` 的占比（那就是 `uplink_only`/`multi_port_same_switch`）。
2. 台账分布：每台 `settle.ledger_updated` 与「本轮 sighting 数」并列，确认放大集中在少数汇聚/核心台。
3. 持锁窗口：从日志时间戳量 `ledger_rows_locked` 返回 → `session.commit()` 的实际间隔，
   与 `side_seconds` 对比，确认锁是否横跨旁路列段。
4. 交叉验证一次「非终端 sighting 占比」：按 `is_terminal_place` 的同一份判据（角色 + 聚合口名）在只读脚本里数，
   不要凭「上联口 MAC」的印象。
5. **产出物**：`test/2026-11-03-per-device-write-amplification/NOTES.md` 里一张表——每个目标数字后面要有脚本背书。
   按 AGENTS 的纪律，**任务 1~3 的取舍如果与这张表冲突，以表为准并回报，不要按计划文本硬做**。

## 任务 1：非终端 sighting 不再重写台账（**事件保留，不动告警**）

1. 判据（按修订版，不是原文）：
   - 本轮某 MAC 在本台的 sighting **全部落在非终端口**（`terminal_places(seen)` 为空）**且台账行的
     `current_switch_id` 不等于本台** → 不建行、不更新该行、不进 `ledger_rows_locked` 的 `macs` 集合；
   - 行**属于本台**时，即使本轮只在干道/上联看到，仍照旧 `miss_rounds=0`、`status=online`、
     `last_seen=now`（这是 P0-1 的硬要求，`test_settle_switch.py:58` 会盯它）；
   - `is_authorized` 与 `first_seen` 的维护**不要因为跳过而漏**：被跳过的行如果白名单状态变了要能看出来。
     推荐做法是仍写 `is_authorized`（同值不发 UPDATE，零成本），别省。
   - `SettleOutcome` 新增计数字段（例如 `ignored_non_terminal`），由 `poll_switch` 带进 `task_runs.message`，
     让「这台有多少非终端 MAC」可观测——**计数代替写入**。
2. 实现路径要**同时改两处**，谓词必须一致：`collect_worker.py` 约 1440 行的预读 `ledger_rows_locked`
   与 `collect_store.py` 约 477 行的再锁。两处不同步 = 一台锁 300 行、另一台锁 30 行，
   读起来像「已收窄」但锁还在。可选优化见任务 4。
3. `last_seen` 只在终端位置命中时刷新；**非终端的历史行保持不动**（不删除、不清成 NULL）。
   清空位置的既有自愈路径（`location_cleared` → `unlocated` 历史，`settlement.py` 约 355~374 行）**原样保留**，
   它和这条不冲突：那是「位置被证明不成立」，这是「不新增无位置的行」。
4. 既有口径不能破：
   - 终端 MAC 的 `miss_rounds` / `offline` / `move` / `mac_flap` 语义一个字不改；
   - `port_mac_counts` / `suspect_cascade` 仍按**全部 sighting**统计（级联判定要看上联口数量）；
   - `unauthorized` 事件**照旧产生**（含 `uplink_only` / `multi_port_same_switch`），
     阻断判定的输入一条不少（`plan_round` 只吃 `unauthorized`，见 `enforce_plan.py` 约 205 行）。
5. 测试：`test_settle_switch.py` 增「本轮只在 uplink + 行不属于本台 → 不建行、但有计数」；
   **`test_settle_switch.py:58-65` 与 `test_enforce_plan.py:470-515` 必须仍然全绿**——
   它们红了就说明按原文实现了。
6. 文档：V7 **§2.5.2**（逐设备轮询）与 **§4.5**（终端口判据/台账）补一句「非终端 sighting 不产生台账行，
   但仍计数、仍告警」；**不要**写到 §4.3.8。

**风险**：现场若靠「上联口 MAC 出现在台账」排查，会看不到新行。答复口径：上联口 MAC 本来不回答
「终端在哪」，看它用端口面板/LLDP；台账历史行不删、事件与计数仍在。

## 任务 2：2P flap 窗口只记终端位置（准入正确性，优先于降写入）

1. `remember_sightings` 只写 `terminal_places(sightings)` 的 `(mac, switch_id)`；
   读侧 `settle_switch` 的 `others` 语义不变（仍读同一份窗口）。
   **判据必须复用 `terminal_places` 这同一份实现**，不要在调用方另写一遍角色白名单——
   两份判据迟早走散，W3-4 的教训就是这么来的。
2. 效果：核心机 `Eth-Trunk1` 上的 MAC 不再让接入机把它判成跨设备抖动 →
   恢复「定位 + 出 `unauthorized` + 可阻断」这条链；同时省掉汇聚台每台每轮的 `mac_flap` 事件
   与 3×N 条 Redis 命令（`zadd`/`zremrangebyscore`/`expire` 每台 sighting 一次）。
3. **待拍板的一条行为变化**（要人确认，不能默认吞掉）：只在窗口里记终端位置之后，
   「从接入口搬到某处、现在全网只在干道上可见」的 MAC 会失去缺席保护（`settlement.py` 约 346 行那句
   `if recent.get(mac): continue`），于是照常推进 `miss_rounds`，**3 轮后标 `offline`**。
   推荐接受（那个终端确实不在任何接入口了），但要写进 V7 并配用例；不接受就把读侧限定为「终端位置读、
   缺席保护仍读全量」，代价是 Redis 写量不降。
4. 测试（新增，逐设备路径）：
   - 两台：核心 `Eth-Trunk1`（`role=unknown`）+ 接入 `GE0/0/7`（`role=user`）都看到同一 MAC →
     接入侧结算**不产 `mac_flap`、位置落在接入口、出 `unauthorized`**；
   - 反向用例：真正跨两台接入口的 MAC 仍必须判 `mac_flap`（防把这条改过头）；
   - 现有 `test_dm.py:2622`（整轮路径）与 `test_settle_switch.py:26-43`（窗口 flap）全绿。
5. 文档：V7 §2.5.2 的 2×P 窗口那句改成「**窗口按终端位置记账**」，并在 §4.5 的 W3-4 段补一句
   「逐设备路径同样成立，判据同一份」。

## 任务 3：`unauthorized` 及其决策行按小时 TTL 去重

1. 覆盖面（P0-3）：**settle 侧与决策侧都要去重**，两处共用同一个判定入口，别各写一套。
   推荐把去重提到事件产生处（`settle_switch` 之后、`persist_switch` / `persist_decision_events` 之前），
   这样两侧天然一致；若坚持在 `persist_switch` 内做，就必须同样改 `persist_decision_events` 的调用点。
2. 键：`netpulse:evt:unauth:{switch_id}:{mac}:{port_or_reason}`，`SET NX EX 3600`。
   **非终端那类事件的键不能用事件里的 `switch_id`/`port_ifindex`——它们是 `NULL`**，
   要拿本轮轮询的 `switch_id` + `reason` 当键成分，否则「哪台看到的」被抹平、跨台互相吞事件。
   TTL 取 3600 秒，与 §27 的 `DEDUPE_TTL_SEC`（`alert_digest.py:32`）同值。前缀与 §27 的
   `netpulse:alert:` 分开，别混一张键空间。
3. **时序两条硬规定**（这是原计划缺的，会直接导致丢告警）：
   - 必须在幂等栅栏（`collect_store.py:465-473`）判定 `applied=True` **之后**才占键——
     栅栏不过的那一次占键，等于把事件白白吃掉一小时；
   - 键必须**在事务提交成功后**才算数。`poll_switch_task` 整任务一次 commit（`celery_app.py:207`），
     `LedgerRace` 或任何异常都会回滚整笔（约 208~216 行），**先占键后回滚 = 这一小时的这条告警永久丢失**，
     与 §27「重复的代价小于漏推」相反。实现上任选一种并在 CHANGELOG 写清：
     ① 提交成功后由调用方补 `SET`；② 失败路径显式 `DELETE` 已占的键。别用「先占再写」的直觉版。
4. Redis 客户端**复用**：用 `poll_switch` 已有的 `runtime.redis`，或 `host_lock.redis_client()`
   （按 URL 复用）。**不得每轮新建**（AGENTS 里 1022 个 ESTAB → 6379 撞 fd 上限那条）。
5. **只去重 `unauthorized`（含其决策行）**。`offline` / `disappear` / `appear` / `move` / `mac_flap`
   一律不去重——它们是状态变化，每次出现都要留痕。
6. Redis 不可用时**照写**（与 §27 `_claim` 同一口径：`redis is None` 或异常 → 放行）。
7. 键含 switch 与 port，MAC 换端口/换设备自然另起一条，不需要清理任务。
8. 顺带（一行成本）：settle 侧写 `detection_events` 时把 `reason` 放进 `detail`，
   让 `uplink_only` 这类历史事件不必再用 `switch_id IS NULL` 反推。
9. 测试：同 `(mac, switch, port)` 连续两轮只写一条（settle 与决策各一条）；换端口/换设备各写一条；
   非终端事件按 switch+reason 区分、不互相吞；`offline`/`move` 不受影响；
   Redis 断时照写；**栅栏不过时不占键**；**回滚后键不残留**（后两条各是 P0，别漏）。
10. 文档：V7 §27 补「采集侧 `unauthorized`（含决策行）走同一条 1 小时 TTL」；
   `detection_events` 语义从「每次轮询的快照」改成「每小时内首次出现」，并在 CHANGELOG 显式写明
   这是撤销旧动机（原来就是每轮一行）。告警页 `services.py::list_events`（约 2810 行）取最新 200 条，
   去重后同一条列表能看到更多**种类**而不是更多**条数**——这句要写进 §27，免得读成「告警变少了」。

## 任务 4（可选，等任务 0 的数再决定）：缩短持锁事务

`collect_worker.py:1440` 取 `FOR UPDATE` 之后，同一事务还要跑完旁路列 walk（`side_seconds`，秒到几十秒）
才在 `celery_app.py:207` 提交。两个候选：

1. 结算 + 决策事件先提交，旁路列另起事务；
2. 预读改成不加锁的 `ledger_for_switch`（`collect_store.py:408`），只在 `persist_switch` 里加锁。

**代价各自写清**：候选 2 会让两台并发时用旧快照算 `miss_rounds` 再互写（今天从 1440 行起就持锁，
正是它挡住了这种覆盖），收窄之后跨台互写大幅减少、但没归零；任务 1 落地后先量，别提前动。
不许为了省锁去动「同一 token 重试不得把 `miss_rounds` 推进两次」那条幂等栅栏。

## 实施顺序

1. **任务 0** 出数 → 回报分布表，确认放大确实由「非终端台账 + 双份事件」构成。
2. **任务 1** → 跑 `test_settle_switch.py`、`test_dm.py` 相关用例 → 观察 `ledger_updated` 是否降到「本台终端数」。
3. **任务 2** → 验证跨两台（干道 + 接入口）那条链恢复，同时看 `mac_flap` 事件量。
4. **任务 3** → 观察 `events` 与 `detection_events` 按类型的写入率。
5. 以上稳定后再按 45 → 30 → 19 试 W，每次至少观察 20 分钟，记录：
   `task_runs.message.poll_length_sec` 中位/p90、`inflight`、`overdue`、心跳年龄分布、
   `detection_events` 每分钟写入数（分组）。
6. **灰度与回退**：任务 1/2/3 各挂一个可关的开关（环境变量或 `collect_replicas.json` 同族的运行时文件，
   不要新增表），默认按「关」上线、单台验证后再全网开。回退判据写成可执行的数：
   同一台连续 3 次轮询出现「本台终端 MAC 数没变但 `ledger_updated` 掉一半」或
   「台账在线终端数异常下跌」即关开关并回报。
7. 每次改完：V7 对应章节（**§2.5.2 / §4.5 / §27**，不是 §4.3.8）、AGENTS（若接线口径变化）、
   CHANGELOG 都要更新；V7 改完跑 `python test/2026-11-03-v7-dedup/dedup_check.py`
   （差异块预算先按实际块数核对，不允许盲目调大）。

## 验收（必须给数）

- 同一批 77 台、`P=150`，**标明测试机器**：
  - 单次 `settle.ledger_updated` 中位 < 100、`settle.events` 中位 < 5；
  - `detection_events` 总写入率 < 100 行/分钟，**并按 `event_type` 分组列出**；
  - W=45 时单次任务中位与心跳中位按同机臂间比较给出改善幅度，绝对值目标（< 40 秒 / ≤ 180 秒）
    只在生产口径机器上承诺；
  - **准入不回退**（离线夹具，不真机下发）：终端未授权仍能在窗口内触发一次 `enforce`；
    新增那条「核心干道 + 接入 user 口」的用例必须证明定位与 `unauthorized` 都回来了；
  - `miss_rounds` / `offline` / `move` / `mac_flap` 既有用例全绿（`test_rules.py`、`test_settle_switch.py`、
    `test_dm.py`），**且 `test_settle_switch.py:58-65`、`test_enforce_plan.py:470-515` 不许改红**；
  - 假离线专项：构造「本轮只在干道可见但行属于本台」的台，断言 `miss_rounds` 仍为 0、无 `disappear`。
- 若 W=45 仍不达标，**不要继续加 W**：先回报「写放大还剩多少」（分组数），
  再决定是否降旁路列频率（T2/T3/T4 拉长）或把 `P` 调到 300。

## 不要做什么

- 不要为了降写入把**终端**的 `miss_rounds` / `last_seen` 省掉；离线判定是硬判据。
- **不要把「不更新已有行」扩到属于本台的行**（P0-1）。
- **不要砍 `unauthorized` 事件本身**（P0-2，AGENTS「告警照常产生」）；要砍先拍板。
- 不要把 `mac_flap` / `offline` / `move` 纳入 TTL 去重。
- 不要把去重键的 `SET` 放在幂等栅栏之前或事务提交之前（P0-3 的两条时序）。
- 不要在周期采集运行时对同一库跑批量写（含单测，`DmFixture` 已有钉桩；历史事故见 V7 §4.3.8 那一句）。
- 不要改 `P` / `W` 的运行参数当「修复」——那是容量决策，需要拍板。
- 不要在调用方另写一份「非终端口」判据，必须复用 `is_terminal_place` / `terminal_places`。
- 不要动「同一 token 重试不许把 `miss_rounds` 推进两次」的栅栏，也不要动 per-host 两层锁与续租口径。

## 参考数据（可复现）

- 读最近轮询：
  `SELECT id, switch_id, status, message FROM task_runs WHERE task_name='collect_switch' ORDER BY id DESC`
  （`message` 里 `poll_length_sec`、`settle.ledger_updated`、`settle.events`、`events`；
  后两个 `events` 不同源，别混）。
- 事件写入率与分布：`SELECT event_type, COUNT(*) FROM detection_events WHERE created_at >= ? GROUP BY event_type`。
- settle 侧非终端未授权的历史行：`SELECT COUNT(*) FROM detection_events WHERE event_type='unauthorized'
  AND switch_id IS NULL AND created_at >= ?`（新实现写 `detail` 之后改用 `detail` 里的 `reason`）。
- 调度状态：Redis `ZCARD`/`ZCOUNT netpulse:collect:due`、`HLEN netpulse:collect:inflight`、
  `GET netpulse:collect:dispatch:heartbeat`；flap 窗口 `ZCARD netpulse:collect:flap:{mac}`（抽样几台）。
- 并发实验记录见 CHANGELOG `2026-11-03 17:06:19` 条目；本计划的审核过程见 `2026-11-03 17:2x` 条目。
