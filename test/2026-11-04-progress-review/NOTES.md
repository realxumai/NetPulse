# 2026-11-04 进度评估（NOTES）

## 目的

对 `test/2026-11-02-progress-review/` 之后这两天（11-02 09:00 ～ 11-04 16:45）做对账：
容量改造到底落地没有、人工侧的账有没有往前走、完成度四档要不要改。
**不是规格，也不是对外承诺。**

## 触发这件事的原始问题

用户要求「评估当前项目开发进度」。距上轮评估只隔两天，但这两天有 8 个提交、
其中两条（prefork、写放大三项）改了采集的运行形态，所以按整轮评估的口径重做一遍实盘。

## 方法（全程只读）

- `git log` / `git status`：11-02 之后 8 个提交，工作区干净、与 `origin/main` 同步；
- **未跑单测**（周期采集在跑，§4.3.8）——「957 条全绿」引用今天 16:00:58 那次 `scripts/run-regression.sh` 的留档；
- 只读 SQL（纯 SELECT，达梦 `NETPULSE` 账号）：`switches` / `switch_ports` / `switch_status` /
  `device_ledger` / `whitelists` / `audit_logs` / `detection_events` / `task_runs` /
  `block_records` / `block_policies` / `alert_channels` / `api_clients` / `topology_node_layout` /
  `user_tab_columns`；
- 运行态：`systemctl is-active`、`systemctl show netpulse-worker`、`pgrep -fc celery`、
  `journalctl -u netpulse-worker`、`/etc/netpulse.env`、`backend/.runtime/collect_replicas.json`；
- 复用现成只读探针：`test/2026-11-04-capacity-plan/probe_after_deploy.py`（近 20 分钟耗时与采样年龄）。
  临时计数脚本放系统临时目录，**不入库**，避免污染 `test/`。

## 本轮新增的两条一手事实

1. **`status_maintenance` 在 prefork 下更成问题了**：`journalctl` 近 6 小时实测单次
   **4,020 / 5,372 / 5,909 秒**，beat 每 600 秒投一次，且 `celery_app.py:35` 仍把它路由到
   `collect` 队列——按工时它常驻约 7~10 个槽，等于 prefork 的全部并发（`--concurrency=10`）。
   这是「容量第 2 步现在最该做」的直接依据。
2. **维护类任务的耗时在库里读不出来**：`task_runs` 里 `status_rollup_1h` / `_1d` /
   `status_cleanup` / `alert_digest` 的 `started_at == finished_at`（实测逐条核过），
   所以库里算出来的耗时**恒为 0**，而 `message` 里 `"hours": 169` 说明 1h 滚动**仍在全量重算 7 天**。
   「静默 0」与「真的很快」在返回值上一样——这条属可观测性缺陷，容量第 2 步要一并修。

## 复核（同日 17:0x）：对「下一步建议」的二次核查

用户要求复核评估里的下一步建议是否恰当、正确、完善。复核过程中**发现自己的一处口径错误**，
并补了四条首版没有的读数，均已写进评估正文（§七 重排优先级、§八 加 4 条口径、新增 §九）。

**口径错误（最实质）**：首版把 `switch_status.observed_at` 的**年龄**（中位 94.5s）
当成**采样间隔**，据此写「间隔达标、容量有余量」。年龄是锯齿，天然比间隔小。
按 `task_runs` 逐台相邻两次 `collect_switch` 重算（近 3 小时、77 台、**3,948 个样本**）：

| 统计量 | 值 |
|---|---|
| 中位 | **160.0 秒**（= `P` 150 + 10 秒派发粒度） |
| p10 / p90 | 159.9 / **335.3 秒** |
| 最大 | **1,618.9 秒** |

结论从「达标」改成「**踩线，没有余量**」。这直接改了下一步顺序：容量第 2 步不是优化，是必须。

**复核新增读数**：

- `-6403` 死锁：`journalctl` 近 12 小时 **32 次**，最新 16:42:42；同期成功 `poll_switch` 8,026 条
  → 约 **0.4%**（分母只含成功轮，真实只会更高）。每次整台回滚、**`task_runs` 不留行**。
- 内存：`systemctl show netpulse-worker -p MemoryCurrent` = **3,415,203,840**（3.4 GB），
  `MemoryMax=infinity`；每进程约 300 MB，是改造方案预估（150 MB）的两倍。
- `netpulse-enforce-worker.service` = **`inactive`**；`ENFORCE_DISPATCH` 默认 `inline`
  （`collect_worker.py:1032`）——**切到 `celery` 前必须先起它，否则决策投进无人消费的队列**。
- 达梦连接：`ss -tn state established '( dport = :5236 )'` = **17 条**。
  连接池上限 10 × 14 = 140 属代码推算，**未验证**（`V$SESSIONS` 无查询权限）。

**没有改的结论**：容量第 1 步落地、写放大三项 `all`、`mac_flap` 归零、B1/B2/B3 不动代码、
本轮不跑单测——这几条复核后仍成立。

## 一个正向读数（值得单独留档）

写放大三项（`COLLECT_TERMINAL_ONLY_LEDGER` / `COLLECT_EVENT_DEDUPE` 均 `all`）生效后：
`detection_events` 近 30 分钟 5,219 行里 **`mac_flap` 为 0 行**；改造前 24 小时 `mac_flap`
**289,845 行、占全部事件 73.3%**（出处：`settlement.py:330` 附近的注释与 11-03 留档）。
这一条同时是**准入正确性**的证据——干道 MAC 不再把接入机上的终端冻结成 `mac_flap`。

## 是否已回写 V7

**没有，也不该有**：本轮未连设备、未改代码、未改运行参数，完成度百分比与容量结论都是
「对既有事实的重读与对账」。**§五 那两条新事实（维护任务抢槽的量化耗时、耗时不可测）
建议在容量第 2 步落地时随该步一并回写 V7 §2.5.2**，那时才有「改前/改后」的对照，
现在写进规格等于把一次读数当永久结论。

## 脱敏

本目录只含源码路径、表列名、库内计数与相对耗时，**不含真机 IP、community、口令或 Token**。
MAC 与端口描述按 `AGENTS.md` 的既有例外不在脱敏范围，本轮也没有引用任何具体 MAC。

## ★ 17:40 二次复核：本文的一条一手事实是错的

上面「本轮新增的两条一手事实」的第 1 条（**`status_maintenance` 常驻约 7~10 个槽**）**作废**，
错在**取数方法**，不是取数时间：

- 那三个数（4,020 / 5,372 / 5,909 秒）是**用日志行的时间差推出来的**，而 `journalctl` 里
  一个任务的 `received` 与 `succeeded` 之间隔着别的任务；更要紧的是**没有按配置分段**——
  14:54 换 prefork 是一个断点，跨断点取「近 6 小时」等于拿旧配置的读数说新配置的事。
- **正确取法**：celery 自己会打 `Task netpulse.status_maintenance[<uuid>] succeeded in Xs`，
  直接抓这个 X。按它统计近 24 小时 n=47：55.8 / 中位 635 / p90 3,258 / max 5,909；
  **分段后：14:54 之后 16 次全在 55.8~150.6 秒、无重叠**。
- **教训要写成判据**：任何「耗时」类结论，① 优先用被测程序自报的数，不用日志时间差推；
  ② 中间发生过部署就得**按部署时刻分段**，不许跨段取窗口。第 2 条与 memory 里
  「判『修复有没有上线』要先确认桶完整」是同一族错误。
- 同一条方法问题也影响了「间隔」：**中位 160s 是 `P` + 10 秒派发粒度的地板**（`<150s` 占 0.0%），
  所以它不携带「余量不足」的信息；余量要用**利用率 ≈37%** 与**尾部**判。
- 另一条新事实补上：**库里读不出维护耗时**（`started_at == finished_at`）确实成立，但
  `journalctl` 里 celery 自报的那行**一直都能读**——本轮是自己把可得的证据用坏了。

## 清理条件

下一步（容量第 2/3 步）落地并回写 V7 之后，本目录随时可清理（依 `test/` 约定）。
评估里的完成度百分比是判断，**不要当基线引用**。
