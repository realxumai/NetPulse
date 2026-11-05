# P0 基线固化（2026-11-04 18:07:04 取，全程只读）

后面每一阶段都拿这一份比。**取法与判据同口径**，否则「改善了没有」分不清。
本文件是判断依据的快照，不是对外承诺；`test/` 随时可清理（清理条件见 `NOTES.md`）。

## 1. 版本与运行参数

| 项 | 值 | 取法 |
|---|---|---|
| HEAD | `e32ab3e`（工作区另有 `CHANGELOG.md` / V7 未提交改动 + 两个 `test/` 未跟踪目录） | `git rev-parse --short HEAD` |
| `W`（`configured_workers`） | 10 | `backend/.runtime/collect_replicas.json` = `{"value": 10, "period_sec": 150}` |
| `P` | 150 秒 | 同上 |
| worker 进程数 | 11（1 main + 10 `ForkPoolWorker`）→ **`W` 与进程数相等，C9 判据此刻成立** | `pgrep -fa 'celery'` |
| unit 状态 | api / worker / beat **active**；`netpulse-enforce-worker` **inactive**；`NRestarts=0` | `systemctl is-active` / `systemctl show` |
| worker 内存 | `MemoryCurrent` = 3,390,509,056 B（≈ 3.16 GiB，10 进程） | `systemctl show netpulse-worker -p MemoryCurrent` |
| 在册设备 | 77 台 `is_active` | 只读 SQL |
| `alert_channels` / `topology_node_layout` | **0 行 / 0 行** | 只读 SQL |

## 2. 采集节奏（近 3 小时，`task_runs` 逐台相邻 `collect_switch`）

| 项 | 值 |
|---|---|
| 样本 | n=4,534（另有 n=4,611 条带 `phase_sec` 的轮） |
| **真实间隔** | 中位 **160.0s** / p10 159.9 / p90 **208.1** / max **659.8** |
| `<150s` 占比 | **0.0%** —— 间隔下界是 `P`~`P+10`（`next_due = started_wall + max(P, 耗时)` + 10 秒一跳的派发），**所以中位贴 160 是地板，不是「余量不足」** |
| 派发侧（18:05 现读 Redis） | `due_total=77`、**`overdue=7`**、`inflight=0`、最老逾期 **9.9 秒** —— 都在一个派发跳之内 |
| **槽位利用率** | Σ 阶段中位 ≈ **7.28s** × 77 台 ÷ 150s ÷ 10 槽 ≈ **37%**（维护另占约 0.15 槽）。**判余量用这一条 + 尾部，不用中位对线 `P`** |

## 3. 单台一轮的阶段耗时（`task_runs.message.phase_sec`，近 3 小时）

| 阶段 | 中位 | p90 | max |
|---|---|---|---|
| `pre` | 0.06s | 0.11s | 2.98s |
| `fetch` | **4.00s** | 10.86s | 41.48s |
| `settle` | 0.11s | 0.19s | **37.67s** |
| `persist` | **0.41s** | 0.86s | **15.65s** |
| `side` | 2.41s | 10.47s | 72.77s |
| `status` | 0.09s | 0.85s | 33.45s |
| `events` | 0.20s | 0.39s | 5.99s |

**要点**：`persist` 的中位已经不是问题（11.4 秒是 14:54 换 prefork **之前** threads/19 时代的基线，
见 `test/2026-11-04-capacity-plan/NOTES.md` 第 33 行）。**max 那三个长尾值（37.67 / 15.65 / 33.45）
才是 P1/P3 的对象**——长事务是 `-6403` 的发生地。

## 4. 缺陷基线（这几条是「改前」的那一半）

| 缺陷 | 改前读数 | 取法 |
|---|---|---|
| 达梦 `-6403` 死锁 | **近 12 小时 32 次**，最近一次 **17:36:01**（prefork 之后仍在发生）；对照 8,717 条成功轮 ≈ 0.37%，**且失败轮没有 `task_runs` 行，真实率只会更高** | `journalctl -u netpulse-worker \| grep -c 'CODE:-6403'`；行数取自 `task_runs` |
| 投了没行 | 32 台次（同上口径，死锁轮整台回滚、`record_poll` 一起回滚） | 同上 |
| `side_skipped` 恒空 | `task_runs.message.side_skipped` 在正常轮里为空数组；**故障注入前无法证伪**，所以这条用「代码形状」定基线：`record_poll` 读 `v.get("error")`（`task_runs.py:225`），而 `side` 条目最终只带 `skipped`（`collect_worker.py:1603`） | 代码 + `task_runs` |
| 续租线程泄漏 | 每个 `poll_switch` 新建一个 `Renewer` 且从不 `stop()`；上限 `--max-tasks-per-child=100` → 单进程最多 100 个 `lock-renew` 线程 | `ps -L` 抽样 + 代码（全仓 `renewer.stop()` 只有 `host_lock.py:538`，不在该路径） |
| 维护耗时不可见 | `task_runs` 里 `status_rollup_1h` / `_1d` / `status_cleanup` / `alert_digest` 的 `started_at == finished_at` → **库里耗时恒为 0**（近 24h 有 49 条 1h 行） | 只读 SQL |
| 维护真实耗时 | 按 celery 自报 `succeeded in`：**14:54 之后 16 次全在 55.8~150.6 秒、互不重叠**；近 24h n=47 为 min 55.8 / 中位 635 / p90 3,258 / max 5,909（长尾是 prefork 之前） | `journalctl -u netpulse-worker` |
| 维护成本结构 | `rollup_hours` 每台每小时一次 `_bucket_row()` SELECT = **13,013 次**（77 × 169），按单条往返 6.75ms ≈ 88 秒；写侧 `written` 只有 77 行；`cleanup.deleted = {5m:0, 1h:0, 1d:0}` | 代码 + `task_runs.message` |
| 重叠保护 | `celery_app.py` 里 `expires` / `time_limit` **零处** | `grep` |

## 5. 写放大与准入的正确性读数（不许在改造中退化）

- `detection_events` 近 30 分钟 **1,553 行**，其中 **`mac_flap` 0 行**（改造前 24h 是 289,845 行、占 73.3%）。
- `task_runs.message.write_amp` 仍是 `terminal_only=all` / `dedupe=all`；`settle.ignored_non_terminal` 有计数。
- **这三条是 P3 的护栏**：改批量写之后，同一设备 30 分钟窗口的 `unauthorized` / `uplink_only` / `mac_flap`
  计数必须一致或差异可解释（判据见计划 §6.3）。

## 6. 回归基线（本轮没有重跑，原因见下）

`scripts/run-regression.sh` 最近一次完整留档是 **2026-11-04 16:00:58**：前端 **9 OK / 3 SKIP / 0 FAIL**
（174 断言）、后端 **957 项**。**SKIP 不算通过**，三个联机 UI 脚本本来就是 SKIP。

**为什么 P0 不重跑**：周期采集正在跑，而回归里有批量写库的用例——V7 §4.3.8 记过同一库上
「7.2 秒拖到 435.9 秒」。因此本计划的回归一律排在 **02:00–04:00** 窗口，或在**离线夹具**
（`SNMP_PROBE_ENABLED=0` / `LOAD_POLL_ENABLED=0`、不碰业务表）范围内单跑。
P1/P2/P3 新增的测试必须是后者，**不能把「跑一次全量回归」当成随手动作**。

## 7. 口径提醒

1. 中位 160s 是地板（`<150s` 占 0.0%），**不要拿它对线 `P` 判余量**；余量 = 利用率 37% + 尾部。
2. 早先的 p90 335.3 / max 1,618.9 是含 14:54 重启尖峰的窗口，引用要带窗口。
3. 「维护耗时 4,020~5,909 秒」是 prefork 之前 threads/19 的读数，已作废；按部署分段取。
4. `-6403` 的 0.37% 分母只含成功落库的轮，真实率更高。
5. `W=10` / `P=150` / 3.16 GiB 都是**这台开发机**的口径，换生产机（墙钟约 1/4~1/5）必须按同一公式重测。
6. 本文件所有百分比与中位都是**时点读数**，不做长期基线；每阶段结束时另取一份同口径读数。

## 8. 上线与验收读数（P1 / P2，2026-11-04 晚）

| 时刻（CST） | 动作 | 留痕 |
|---|---|---|
| 19:19:26 | `systemctl restart netpulse-worker`（P1 上线，温关机） | `ExecMainStartTimestamp`；重启后 `poll_switch` 4.3~8.5 秒照常 `succeeded` |
| 19:20:50 | `scripts/deploy-maintenance-worker.sh`：装 `netpulse-maintenance-worker`、`enable --now`、**重启 beat** | 日志 `[queues] .> maintenance`，`mingle: sync with 1 nodes` 后 `ready` |
| 19:29:09 | **第一班在新 worker 上跑** | `succeeded in 3.78s`，返回值带 `guard=redis` / `duration_sec=3.236` / 三步拆分 |

**判据达成情况**（计划 §5.5）：

- **整班 ≤ 20 秒（2B-1 之后的闸门）**：实测 **3.24 秒** ✔。拆分：`rollup_1h` 2.499（`read_sec` 1.932 / `sum_sec` 0.396）、`rollup_1d` 0.571、`cleanup` 0.019、`alert_digest` 0.09（`skipped: no_channel`）。
  对照改前 55.8~150.6 秒——**这是单班样本、不是受控 A/B**（同期 10 个采集槽在抢同一个达梦），
  但方向与「N+1 是大头」一致，且 2B-2 的触发条件（仍 > 20 秒）**没有满足，所以标记表 `status_rollup_state` 暂不建**。
- **库里第一次能读出耗时**：四行子记录 + 一行父记录 `task_name='status_maintenance'`，
  `started_at != finished_at` 全部成立（父行 span 3.24 秒）。
- **采集队列不再接这一班**：19:21 之后 `journalctl -u netpulse-worker | grep -c status_maintenance` = **0**。
- **`-6403` 归零判据仍挂着**：需要 24 小时窗口，最早明天 19:20 之后才有意义。

## 9. 两个基线数字被实测更正

| 项 | 基线里写的 | 实测 | 说明 |
|---|---|---|---|
| 逐桶 SELECT 次数 | 13,013（77 × 169） | **11,473**（= `buckets_checked`） | 理论值是「全部台 × 全部小时」；实际跳过「从未有过 5m 样本的台/小时」。按 6.75ms/条算是 **≈77 秒**，不是 88 秒 |
| 7 天 `5m` 行数 | ≈15.5 万（按 77 × 288 × 7） | **38,970 行**（全表，最早 10-29 07:45 UTC；按台中位 ≈506 行/6 天） | 那张表**只在有样本落地的桶里建行**；机器没开、beat/worker 没跑、整台停采的日子一个桶都没有（**10-31 与 11-01 两天全 0 行**）。15.5 万是「全天在线」的**设计上限**，不能拿来解释实测耗时 |

## 10. ★ 事故记录：P0 自己违反了本文件 §6

18:52~18:58（CST）我**裸跑了 `unittest discover`**，把 `tests/test_dm.py` 卷进在线库。
它的用例 `tearDown` 按「`setUp` 时的 `MAX(id)` 水位线」删 `task_runs`，而采集每 10 秒就在写这张表
——**水位线这把尺子在静止的库里才成立**。后果：那三分钟 `task_runs` 少 **约 55 行**
（正常 24~35 行/分钟，实测 20 / 5 / 4；id 空洞 8 处、缺 70 个 id），
而 `journalctl` 里 `poll_switch` 同期照常 `succeeded in 4~8s`——
**采集没停、界面与可用性也看不出异常**（那两个读的是 `switch_status_history` 的桶）。

已做的处置（不是纪律，是代码）：

1. `tests/dm_batch_guard.py` + `DmFixture.setUpClass`：**`task_runs` 最近 300 秒内有写入就整批 SKIP**，
   原因文案写清两条出路（停 beat/worker，或显式 `NETPULSE_ALLOW_DM_BATCH=1`）。
2. `tests/test_dm_batch_guard.py` **12 条**，其中接线那半**真的调用 `setUpClass()` 断言它抛 `SkipTest`**
   （撤掉 `raise` 立刻变红，已做突变验证）。
3. `scripts/run-regression.sh`：`run_be` 现在认汇总行 `OK (skipped=N)` 并**报 SKIP**——
   非 `-v` 时 unittest 的跳过只出现在那一行，整批没跑会被印成 OK。顺带补 `LOAD_POLL_ENABLED=0`。
4. V7 §4.3.8 加第 ③ 条、`AGENTS.md` 在「规则测试」那段后面加了醒目禁令。

**因此本计划的回归基线状态是**：`bash scripts/run-regression.sh be` → **Ran 880 tests / OK (skipped=14)**
→ 判定 **SKIP**。**`test_dm.py` 那一整套自 16:00:58 之后没有再真跑过**，要在停采窗口补。
