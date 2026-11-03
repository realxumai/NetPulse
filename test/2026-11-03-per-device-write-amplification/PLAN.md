# 后续计划：降低逐设备轮询的写放大（任务 1 + 2）

> 交付对象：接手本计划的另一个 agent。本文自带当前状态、证据、设计边界与验收口径，
> 不依赖上一轮对话。**先读「现状」与「不要做什么」，再动代码。**

## 现状（2026-11-03 17:10）

- 分支 `main`，HEAD `606a3a9`（本地，未推送）。逐设备轮询已上线：
  `collect_dispatch`（beat 每 10s）→ `poll_switch`（Celery threads pool）→ `settle_switch` / `persist_switch`。
- 运行参数：`backend/.runtime/collect_replicas.json` = `{"value": 19, "period_sec": 150}`；
  worker unit：`--pool=threads --concurrency=19`。
- 服务：`netpulse-api` / `netpulse-worker` / `netpulse-enforce-worker` / `netpulse-beat` 四个 unit。
- 最近两次相关提交：
  - `89e8545` 修派发额度被在途设备吃光 + `poll_length_sec` 改记整次任务墙钟；
  - `606a3a9` 记录 W=45 实测结果并回退到 19。
- 相关代码：`backend/netpulse/collect_worker.py::poll_switch`、`backend/netpulse/settlement.py::settle_switch`、
  `backend/netpulse/collect_store.py::persist_switch`、`backend/netpulse/task_runs.py::record_poll`。

## 为什么要做（实测证据）

单次 `poll_switch` 的耗时随"这台有多少 MAC"线性增长，原因是**每轮都重写台账 + 每轮都为每个
未授权 MAC 写一条事件**：

- `task_runs.message.settle` 实测：`ledger_updated` **200~380**，`events` **200~380**（一一对应）。
- 近 10 分钟 `detection_events` 写入 **7156 行（≈12 行/秒）**，`device_location_history` 为 0。
- 并发实验：W 从 19 提到 45 后，`inflight` 能打满 45，但**单次任务中位 83 → 163 秒、p90 232 秒**，
  5 分钟成功次数 53 → 55（没涨），心跳中位 271~354 → **475 秒**。
- 结论：瓶颈是**数据库写放大与共享行锁**（上联/干道 MAC 会被多台同时看到），不是 SNMP 并发。
  在写放大修掉之前，加 W 只会放大锁等待。

## 目标

把单次轮询的台账更新与事件写入量降一个数量级，使 W=45、P=150 的配置有可行性：

| 指标 | 现在 | 目标 |
|---|---|---|
| 单次 `ledger_updated` | 200~380 | 只随"本台终端 MAC"增长（多数台 < 100） |
| 单次 `events` | 200~380 | 常规轮询 0~5（上联/重复未授权不再逐轮写） |
| `detection_events` 写入率 | ~700/min | < 100/min |
| W=45 时单次任务中位 | 163 s | < 40 s |
| W=45 时心跳中位 | 475 s | ≤ 180 s |

## 任务 1：非终端 sighting 不落台账、不写逐 MAC 事件

**问题**：`settle_switch` 对**所有** sighting 都建/更新 `device_ledger` 行；上联口（`role=uplink`）、
干道口、管理口看到的 MAC 不是终端位置，却每轮被 `miss_rounds=0`、`status=online` 重写，
并产生一条 `unauthorized`（`reason=uplink_only`）事件。这些 MAC 还会被多台设备同时看到，
形成跨设备的行锁争用。

**设计**：

1. 在 `settle_switch` 里先算 `places = terminal_places(seen)`：
   - `places` 为空（只在上联/干道/管理口看到）→ **不创建台账行、不更新已有行、不发逐 MAC 事件**；
     只累加一个计数（返回在 `SettleOutcome` 的新字段，例如 `ignored_non_terminal`），由
     `poll_switch` 写进 `task_runs.message`，便于观测"这台有多少非终端 MAC"。
   - `places` 非空但同一台多个端口（`multi_port_same_switch`）→ 保持现状（这是真异常），
     但同样**只在状态变化时**写事件（见任务 2 的去重键，不重复写）。
2. `persist_switch` 的锁范围与写入范围同步收窄：`ledger_rows_locked(session, switch_id, macs)` 的
   `macs` 传**只有终端位置的 sighting MAC** + 本台现有行；不要再把所有 sighting 都塞进去。
3. `last_seen` 只在终端位置命中时更新；非终端 MAC 的历史行保持不动（不删除、不清零）。
   **不要**把已有行清成 NULL——那会让"这台设备下面有哪些终端"的历史凭空消失。
4. 既有口径不能破：
   - 终端 MAC 的 `miss_rounds` / `offline` / `move` / `mac_flap` 语义**一个字不改**；
   - `port_mac_counts` / `suspect_cascade` 仍按**全部 sighting**统计（级联判定要看上联口数量），
     **不要**因为不落台账就把计数也砍掉；
   - `unauthorized` 对**终端位置**仍要能触发阻断判定（`plan_round` 的输入不能少）。
5. 文档：V7 §4.3.8（逐设备轮询）/§4.3.9（旁路列）与 §26 的"台账只记终端位置"补一句；
   `test_settle_switch.py` 增加"上联-only 不建行、不写事件、但计数可见"的用例。

**风险**：如果现场依赖"上联口 MAC 出现在台账"做排查，会看不到新行。答复口径：
上联口 MAC 本来就不是"终端在哪"，要看它请用端口面板/LLDP；事件侧保留计数与日志。

## 任务 2：`unauthorized` 事件按 `(mac, switch, port)` 做 TTL 去重

**问题**：同一个未授权 MAC 只要还在网上，每轮（现在每台每 ~150s 一次）都会插一条
`detection_events`。这是写放大的另一半，也让"最近事件"页全是重复行。

**设计**：

1. 在 `persist_switch` 写 `unauthorized` 之前查 Redis：
   `netpulse:evt:unauth:{switch_id}:{mac}:{port_ifindex}`，`SET NX EX 3600`。
   - 新建成功 → 写事件；已存在 → 跳过事件，只把 `skipped_duplicate` 计数带回 `task_runs.message`。
   - TTL 取 **3600 秒**，与 §27 去重键 TTL 同值（"每小时最多报一次同一件事"）。
2. **只去重 `unauthorized`**。`offline` / `disappear` / `appear` / `move` / `mac_flap` **一律不去重**——
   它们是状态变化，每次出现都要留痕（`offline` 现在本来就只在跨过阈值那一次写）。
3. Redis 不可用时**照写**（重复优于漏报），与 §27 的降级口径一致；不得因为去重把事件吞掉。
4. 去重键要在 MAC 换端口/换设备时自然失效（key 含 switch 与 port），不需要清理任务。
5. 测试：
   - 同一 `(mac, switch, port)` 连续两轮只写一条；
   - 换端口/换设备会各写一条；
   - `offline`/`move` 不受去重影响；
   - Redis 断时仍写。
6. 文档：V7 §27（事件去重）补一句"采集侧 `unauthorized` 也走同一条 TTL"；
   `detection_events` 的语义从"每次轮询的快照"改成"每小时内首次出现"。

## 实施顺序

1. 任务 1（先落台账范围）→ 跑 `test_settle_switch.py`、`test_dm.py` 相关用例 → 上线观察
   `ledger_updated` 是否降到"本台终端数"。
2. 任务 2（事件去重）→ 观察 `events` 与 `detection_events` 写入率。
3. 两项都稳定后，再按 45 → 30 → 19 的顺序试 W，每次至少观察 20 分钟，记录：
   `task_runs.message.poll_length_sec` 中位/p90、`inflight`、`overdue`、心跳年龄分布、
   `detection_events` 每分钟写入数。
4. 每次改完：V7 对应章节、AGENTS（若接线口径变化）、CHANGELOG 都要更新；V7 改完跑
   `python test/2026-11-03-v7-dedup/dedup_check.py`（差异块预算先按实际块数核对，不允许盲目调大）。

## 验收（必须给数）

- 同一批 77 台、`P=150`：
  - 单次 `ledger_updated` 中位 < 100、`events` 中位 < 5；
  - `detection_events` 写入率 < 100 行/分钟；
  - W=45 时单次任务中位 < 40 秒、心跳中位 ≤ 180 秒；
  - 阻断链路不回退：终端未授权仍能在窗口内触发一次 `enforce`（用离线夹具验，不要真机下发）；
  - `miss_rounds` / `offline` / `move` / `mac_flap` 的既有用例全绿（`test_rules.py`、`test_settle_switch.py`）。
- 若 W=45 仍不达标，**不要继续加 W**：先回报"写放大还剩多少"，再决定是否降旁路列频率
  （T2/T3/T4 拉长）或把 `P` 调到 300。

## 不要做什么

- 不要为了降写入把**终端**的 `miss_rounds`/`last_seen` 也省掉；离线判定是硬判据。
- 不要把 `mac_flap`/`offline` 纳入 TTL 去重。
- 不要在周期采集运行时对同一库跑批量单测（`DmFixture` 已有钉桩；历史事故见 V7 §4.3.8）。
- 不要改 `P`/`W` 的运行参数作为"修复"——那是容量决策，需要拍板。

## 参考数据（可复现）

- 读最近轮询：
  `SELECT id, switch_id, status, message FROM task_runs WHERE task_name='collect_switch' ORDER BY id DESC`
  （`message` 里 `poll_length_sec`、`settle.ledger_updated`、`settle.events`）。
- 事件写入率：`SELECT COUNT(*) FROM detection_events WHERE created_at >= ?`（10 分钟窗口）。
- 调度状态：Redis `ZCARD/ ZCOUNT netpulse:collect:due`、`HLEN netpulse:collect:inflight`、
  `GET netpulse:collect:dispatch:heartbeat`。
- 并发实验记录见 CHANGELOG `2026-11-03 17:06:19` 条目。
