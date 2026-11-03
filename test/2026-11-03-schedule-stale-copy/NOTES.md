# 2026-11-03 排程改锚定后「采集已停摆」横幅常红（同目录 `PLAN.md`）

## 验证目的

用户问题：今天（11-03 11:46 提交 `1c7e3c1`）把采集排程改成锚定 + 催采，但设备状态页仍显示
「采集已停摆：距上次成功采集 N 分钟，阈值 300 秒」。要求查清 ① 现在的排程形态是什么，
② 是不是像 SolarWinds 那样每台各排各的，③ 如果是逐台排程，页面文案与设备列表的数据口径是否要改。

本目录留**只读探针**与结论；修复方案在 `PLAN.md`，**代码一行未改**（待拍板）。

## 方法（全部只读，不连设备、不写库、不改 P）

- `probe_live.py` —— 近 14 个有效轮的轮长/间隔/`scheduling`、`collect_stale` 事件量、逐台 age 分布。
  取数口径复用 `../2026-11-02-collect-stall-diagnosis/rounds_lib.py`（有效轮三判据、时间窗、CST/UTC 双标），**没另写一份**。
- `live.out` —— 上面那次运行的原始读数（CST 11:54 采样）。
- 另有 `journalctl -u netpulse-worker` 与 `redis-cli MGET` 的读数抄在本文件结论里；
  **日志里出现的设备管理 IP 属敏感信息，不往这里抄**。

## 环境事实（采样时刻）

`P=150` 秒（`backend/.runtime/collect_replicas.json`，`W=19`）、阈值 `2×P=300` 秒、
在册华为 77 台、`SNMP_COLLECT_ENABLED=1`、三个 systemd unit 全 `active`。

## 结论

### 一、现在的排程**不是**逐台独立排程，仍然是「整轮」

1. **单入口**：只有 beat 看门狗（固定 10 秒一跳，`COLLECT_WATCHDOG_SEC`）投 `collect_tick`；
   真实节奏由 Redis 三键 `netpulse:collect:due / urge / inflight` 决定。
2. **锚定**：`finish` 把下一轮排到 `本轮起始 + max(P, 本轮轮长)`。实测 `gap_sec=0.0`、
   间隔 ≈ 轮长（#5300 轮长 435.1s → 间隔 437.6s；#5327 轮长 335.6s → 间隔 279.3s）。
3. **barrier 仍在同一次调用里**：一个 tick 从头到尾收齐全轮再结算（日志里那跳 312~548 秒），
   所以「一轮」是硬单位，`miss_rounds` 按轮推进。
4. **确实是逐台的只有两处，且都不影响整轮节奏**：旁路列档位（T1/T2/T3/T4 按 `round_no % 5/10/20/60`）
   与负载两列（`round_no % LOAD_POLL_EVERY == switch_id % LOAD_POLL_EVERY`）；
   per-host 锁与 LPT 派发顺序也是逐台的，但那是**锁与顺序**，不是**排程**。

对照 SolarWinds NPM（`../2026-11-03-solarwinds-npm-polling/NOTES.md` 与 CHANGELOG 11-03 09:22 已登记）：
它的作业是 `Pollers` 表里「实体 × PollerType × 周期」的行，靠逐实体 `Interfaces.NextPoll` 排程、
`LastRunTime + Interval` 锚在上次结束，**根本没有「轮次」这个单位**，所以它不需要轮次锁。
我们做不到这一点的原因是结算模型：同一轮数据被算两次就会让 `miss_rounds` 推进两次、在线终端被误判离线。
**所以「改成每台独立排程」不是文案问题，是换结算模型**——不在本次范围内，也不建议本次动。

### 二、横幅常红的成因：`age` 从「本轮起始」起算，而阈值仍是 `2×P`

链路（逐行核对过）：`collect_worker.py:1285 moment = now or datetime.now(...)`（= 轮次起始）
→ `:1483 persist_round(session, outcome, now=moment)` → `collect_store.py:372 switch.last_collect_time = now`；
`collect_shell.py` 的 `apply_collect_clock` 同样用这个 `now`。
于是 `collect_health.freshness()` 里 `age = now − max(last_collect_time)` 的谷底**不是 0，而是上一轮的起始**：

- 一轮进行中：`age` 从「上一轮起始到现在」涨起，即 ≥ 一个间隔（实测 279~861 秒）；
- 一轮结算后：`age` ≈ 本轮轮长（实测 234~630 秒）。

阈值是 `2×P = 300` 秒，**比一轮本身还短**，所以 `stale` 恒真。CST 11:54 的实时读数：
**77/77 台超阈值，且 77 台 `last_collect_time` 是同一个值**（age min=max=551 秒）——
这台机器上横幅几乎一直红，不是「每轮后段红一下」。

**这不是新排程的回归**：旧实现（beat 每 `P` 投、间隔钉在 `2×P=300`）也红，只是红得更晚一点。
V7 第 7473 行已写明「轮长 > `P` 时『上次成功已超 2×P』会在正常运行时出现……不要因为它在长轮机器上常亮就调阈值」，
所以本条**是要修改一条已记录的判据取舍，必须人工拍板**，`PLAN.md` 给了候选与推荐。

### 三、同一条判据的下游有五个，全部一起常亮（这才是要拍的板）

| 消费方 | 位置 | 现在的实际表现 |
|---|---|---|
| 台账页横幅「采集已停」 | `httpapi.py:1124 freshness` + `index.html:140` | 常红，并显示 `stale_count/active_count` |
| 设备状态页告警框「采集已停摆」 | `status_service.py:231` + `app.js:592` | 常红 |
| 设备状态逐行「采样过期」 | `status_service.py:290`（`observed_at > 2×P`） | **77 行全灰成「采样过期」**，正是 §26 判据 ③ 想避免的形状 |
| `detection_events.collect_stale` | `collect_health.py:89`（每机每小时一条去重） | 实测 **77 条/小时、24 小时 1848 条**假事件 |
| Webhook 摘要 `collect_stalled` | `alert_digest.py:116` + `fingerprint` | 每小时向客户侧推一条「采集停摆」（TTL 3600 到期即再发） |

另外 `port_panel_service.py:394` 的 `stale` 用同一条 `2×P`，端口面板也会常标过期。

**★ 落地时新查到的第二条 casualty（原判断漏了，比横幅更难发现）**：覆盖率分母
`expected = 窗口/P` 同样是「每 `P` 一轮」的近似。实测 24 小时跑了 251 轮（平均 344 秒一轮），
`5m` 桶样本 251 ÷ `window/P=576` = **43.6% < `MIN_COVERAGE=50%`** → `displayable=False` →
**24h / 7d / 180d 三列可用性百分比在正常运行时整块不显示**。横幅至少会亮，这三列只是安静地变成
「样本不足」——这正是用户问「设备列表中数据是否也要改」时真正该改的那一处。改法与理由见 `PLAN.md` 第四节五。

## 结论五：本次已落地的范围与未验项

**已落地（同日 12:51，CHANGELOG 有完整条目）**：阈值与覆盖率分母改按实测间隔（`interval_state()`，
阈值用最长轮 / 分母用中位轮）、六个消费方一次改齐、`summary.schedule` 与「排程未投轮」一条、
前端两处文案（含「相对本轮起始」）、`test_stale_threshold.py` 20 条 + 34 个离线文件全过、
V7 / AGENTS / CHANGELOG 回写。

**未验（不许当已完成）**：① **服务未重启，新后端还没生效**（静态文件已生效 → 现在界面上是
「新前端 + 旧后端」，`stallBasisText` 走「阈值口径来自旧后端」那一支，这正是它该有的表现）；
② 连达梦那批用例没跑（`DmFixture` 已钉桩，等停采窗口）；③ 真机 20 轮窗口与「停 beat 故障注入」未做——
**横幅不常红 / `collect_stale` 归零 / 覆盖率恢复显示 这三条要用 `probe_live.py` 复跑核对，不能只看单测**；
④ 结论四那两件另立排查（已拍板）。

### 四、附带抓到两件与横幅无关的新事实（需另立排查，未在本方案内修）

1. **有一轮跑了 312.78 秒、Celery 报 `dispatched: True` 并返回 `round_id`，但 `task_runs` 里没有对应的
   `collect_snmp` 行**（CST 11:25:29 起那轮；`#5305` 之后直接是 `#5326`）。
   后果：告警框的 `last_round` 读的就是这张表，它会把「最近一轮」显示成几分钟前那轮。
2. **CST 11:39:49 一次 `collect_tick` 抛 `StaleDataError: UPDATE statement on table 'switches' expected
   to update 1 row(s); 0 were matched`**（部署以来唯一一次），抛出点在 `task_runs.py:139 session.flush()`，
   但报错的是先前 `apply_collect_clock` 那条对 `switches` 的批量 UPDATE —— 整个 Session 未提交，
   **那一轮的结算（含 `last_collect_time`、轮次记录）全部回滚**。
   这一轮的间隔因此变成 548 秒 + 下一跳 9 秒，`scheduling` 也就没有落进任何行。
   达梦 + SQLAlchemy 批量 UPDATE 的行数校验（`synchronize_session`）是排查入口，
   **与横幅常红是两条独立成因，不要混成一条**。

## 是否已回写 V7

**已回写（2026-11-03 12:51，同日拍板并落地）**：
V7 **§2.5.2**（「间隔恒 ≥ `P` 所以判据零改动」改成补正框）、**§26.3**（派生链表那一行 + 新增两条
「阈值 = `2 × max(P, 实测间隔)`」与「排程未投轮」的判据，并**显式撤销**前一天
「不要因为常亮就调阈值」那句）、**§26.5**（覆盖率公式 `窗口/cadence` 与两个统计量的分工、
班次算例加注）、**§26.1**（补查 SolarWinds `PollerErrorMonitoringPeriodInMinutes` /
Zabbix `nodata()` / Netdisco 陈旧度，并留「已查全部 §1.6 项目、此口径为自写」的痕）、
**§26.8.1**（告警框新增两行）、**§27.2**（摘要阈值口径 + 为什么不加排程事件）。
`AGENTS.md` 的设备状态看板判据 ②③ 与单入口段同步更正，`CHANGELOG.md` 记 12:51:20 一条。
本目录（`PLAN.md` / `NOTES.md`）是过程留档，**权威口径以 V7 与 CHANGELOG 为准**。

## 验证记录（做过与没做的）

**做过**：

- `verify_new_threshold.py`（本目录，只读，对着真库与真 Redis 跑一遍新代码）：
  `P=150` → 有效轮样本 40 轮、最长 629.162 秒、中位 283.276 秒 →
  **`interval_sec=630`（measured）→ 阈值 1260 秒**；`age=245 秒 → stale=False`；
  **`cadence_sec=284` → 24h 应有轮次 304，样例台覆盖率 83.9%、`displayable=True`、可用性 100%**
  （修复前是 43.6% / 不显示）。逐行分布 `online 60 / unreachable 17`，**没有被整表降成「采样过期」**。
  `schedule`：`due_in=-35.1`、`inflight=True`、`stalled=False` ✓——一轮正在跑时 `due` 必然过期，
  靠 `inflight` 压住，这条另有反向用例。
- 文案渲染（把 `app.js` 的 `stallBasisText` / `ageText` 抽出来喂真实读数）：
  `阈值 1260 秒（2 × 间隔 630 秒：实测一轮最长 629 秒，P = 150 秒）`；
  读不到实测 `阈值 300 秒（读不到实测轮长，按 2 × P = 150 秒判）`；
  新前端 + 旧后端 `阈值 300 秒（阈值口径来自旧后端：按 2 × P，重启后端服务后改按实测间隔）`；
  夹上界 `阈值 3600 秒（2 × 间隔 1800 秒：最长轮 2600 秒已夹在上界 1800 秒，P = 150 秒）`。
- 页面能挂载：浏览器打开 `http://127.0.0.1:8080/`，控制台**零 error / 零 warn**、登录页正常
  （`index.html` 改了三处，模板编译不过会整页空白）。**横幅本体在登录后，未取到实机截图**。
- `node --check frontend/static/app.js` 通过；
  `test/2026-10-29-p6-verify/scan_endpoint_names.py` 90 个全局名全部解析（本仓库没有 HTTP 层测试）。
- 34 个不连达梦的测试文件全过（新增 `test_stale_threshold.py` 20 条）；
  V7 结构自检 `dedup_check.py --max-diff-blocks 10` 全部判据通过
  （10 块逐块核对，`HEAD − 工作区` 的 11 行全是旧版原文）。

**没做（不许当已完成）**：

- ~~**服务未重启 → 新后端未生效**~~ **已消除（13:09:32 按安全顺序重启，读数见 `restart.log`
  与 CHANGELOG 13:54:42 一条）**。当时的判断照旧成立：重启走 `stop beat` → 等轮次锁释放
  （**实测 15 秒**）→ 停 worker/api → 依次起，不直接 restart worker（会切断在跑的轮、留残锁）。
  重启后 8 轮 `gap_sec=0`、间隔 186~211 秒、阈值 1260 秒、`collect_stale` 从 77 条/小时降到 17 条
  （= 当时真不可达的台数）。
- **但「横幅不常红」这一条午间没验到**：中午轮长 ~200 秒，本来就低于旧阈值 300 秒，
  常红只发生在轮长 > 300 秒的时段（上午/晚间 435~630 秒）。**要等长轮时段复跑 `probe_live.py`**。
- **连达梦那批用例没跑**（周期采集在同库上，批量写会互相拖慢；`DmFixture` 已钉桩）。
- 真机 20 轮窗口与「停 beat 故障注入」未做——「横幅不常红 / `collect_stale` 归零 / 覆盖率恢复显示」
  三条要靠复跑 `probe_live.py` 核对，不能只看单测。
- 结论四的两件（缺 `task_runs` 行 / `StaleDataError`）已拍板**另立排查任务**。
