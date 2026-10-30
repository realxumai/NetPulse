# 2026-10-30 采集常驻前的归因与定参（阶段 A）

对应计划「五、建议的下一步」第 1 条：**先归因 13 台不可达 + 定 `P`（同一次窗口），再决定何时常驻采集**。
本目录同时承载阶段 D 的 24h 长跑留档。

**全程只读**：SNMP 只 GET / Walk，`/usr/bin/ping` 单包；不写设备配置、不 `save`、`ENFORCE_MODE=off`。

## A1 13 台逐台复测（本地 2026-10-30 11:27）

脚本：`diagnose_unreachable.py`，输出：`probe_result.json`。
方法：每台 **3 个 ping 包**（`-c 1 -W 1 -w 2`，间隔 1 秒）+ **SNMP GET `sysUpTime.0`**（4 秒 × 重试 1 次，
与 `status_probe.GATE_SNMP_*` 一致）+ 一次 `sysDescr.0` 旁证。凭证走 `services._probe_credentials`
（`switches` 上的解析快照，即采集真正用的那一份）。控制组：`3172`、`111` 同跑一遍。

| `switches.id` | IP | 轮内 DB 状态 | ping 3 包 | `sysUpTime` 秒 | **推算开机（本地）** | 象限 |
|---|---|---|---|---|---|---|
| 2612 | .241.50 | unreachable | 3/3 | 10061 | **10-30 08:39:12** | SNMP+ICMP |
| 2797 | .241.51 | unreachable | 3/3 | 6979 | **10-30 09:30:46** | SNMP+ICMP |
| 2798 | .241.52 | unreachable | 3/3 | 10372 | **10-30 08:34:01** | SNMP+ICMP |
| 2799 | .241.53 | unreachable | 3/3 | 10103 | **10-30 08:38:30** | SNMP+ICMP |
| 2800 | .241.54 | unreachable | 3/3 | 10506 | **10-30 08:31:47** | SNMP+ICMP |
| 2801 | .241.55 | unreachable | 3/3 | 10506 | **10-30 08:31:47** | SNMP+ICMP |
| 2802 | .241.56 | unreachable | 3/3 | 9804 | **10-30 08:43:30** | SNMP+ICMP |
| 2803 | .241.58 | unreachable | 3/3 | 11018 | **10-30 08:23:15** | SNMP+ICMP |
| 2804 | .241.59 | unreachable | 3/3 | 11021 | **10-30 08:23:15** | SNMP+ICMP |
| 2815 | .241.63 | unreachable | 3/3 | 11082 | **10-30 08:22:25** | SNMP+ICMP |
| 2816 | .241.64 | unreachable | 3/3 | 11083 | **10-30 08:22:25** | SNMP+ICMP |
| 2817 | .241.65 | unreachable | 3/3 | 10544 | **10-30 08:31:24** | SNMP+ICMP |
| 2818 | .241.66 | unreachable | 3/3 | 10544 | **10-30 08:31:24** | SNMP+ICMP |
| 3172（控制） | .241.27 | online | 3/3 | 247978 | 10-27 14:33 | SNMP+ICMP |
| 111（控制） | .241.26 | online | 3/3 | 1133123 | 10-17 08:41 | SNMP+ICMP |

**★ 第一条结论是我自己先踩的坑**：`sysUpTime` 是 **TimeTicks（百分之一秒）**，
`_ticks_to_seconds()` 要除 100。我第一遍把 1,006,109 读成「1,006,109 秒 = 11.6 天」，
据此写下了「设备没重启、是假阴性」——**方向反了**。实际 10,061 秒 = 2 小时 47 分，
**这 13 台在 10-30 早上真的重启过**。修正后的开机时刻见上表最后一列。
（这正是 AGENTS.md「先查探针、先查口径」那一类：数字看着合理，口径错了结论就反。）

## A2 全网最近开机时刻：19 台成对滚动重启

按 `switch_status.uptime_seconds` 反推开机时刻（本地 10-30），最近的一批是：

| 开机时刻 | 设备（成对） | 房间 |
|---|---|---|
| 07:43:56 / 07:44:14 | 2810 / 2809 | 17-1#_CSJ3 |
| 08:19:02 / 08:19:38 | 2805 / 2813 | 17-2#_BZJ |
| **08:22:25** | **2815 / 2816** | 15-3#_DZJ |
| **08:23:15** | **2803 / 2804** | 17-2#BZJ1 |
| **08:31:24** | **2817 / 2818** | 15-3#_DZJ |
| **08:31:47** | **2800 / 2801** | 17-2#_ZZJ |
| **08:34:01** | **2798** | 17-2#_BZJ5 |
| **08:38:30** | **2799** | 17-2#_BZJ5 |
| **08:39:12** | **2612** | 17-2#BZJ2 |
| **08:43:30** | **2802** | 17-2#_CSJ1 |
| **09:30:46** | **2797** | 17-2#_BZJ3 |

- 加粗的 13 台 = `switch_status` 里那 13 台 `unreachable`；
- 08:19 那对（2805/2813）**在轮次开始前 5 分钟就已起来**，所以那一轮它们**成功**；
- 07:43 那对（2809/2810）更早，也成功；
- 成对两台的 uptime **精确到秒相同** → 同时断电/同时重启，且这两台在 LLDP 里互为邻居
  （`2815↔2816`、`2817↔2818`、`2803↔2804`、`2800↔2801`），是同一组堆叠/同一路供电。

**19 台在 07:43–09:30 之间成批重启，其余 58 台（含控制组 3172 起于 10-27、111 起于 10-17）没有重启。**
成因不在 NetPulse 侧（本轮 `ENFORCE_MODE=off`，不下发任何配置、不 `save`，只做 SNMP 读）；
最可能是外部批量操作（供电/固件/上联 PoE 断电）——但这只是推断，**没有设备侧日志可证**。

## A3 轮次上下文（`task_runs` 1062）与分诊结论

| 项 | 值 |
|---|---|
| 轮次 | `manual-20261030T002425046612`（UTC 00:24:25 → 00:26:19，本地 08:24:25 → 08:26:19） |
| 墙钟 | **113.991 秒**（`P=90` 时期） |
| 结果 | 64 成功 / 13 `unreachable`，错误串统一 `icmp_failed: exit=1` |
| 13 台的 mac 段耗时 | **10.4–12.5 秒**（成功台中位 `mac+side` 7.78 秒）→ 每台跑满门控预算（ping 2s + SNMP 8s） |
| 副本数 | **8**（`backend/.runtime/collect_replicas.json` 不存在 → `configured_workers()` 回落 `DEFAULT_COLLECT_WORKERS`） |
| 对照轮 770（10-28 01:35 UTC） | 76 成功 / 1 失败（2877 `partial_walk`），110.6 秒——那时 13 台**全部成功** |

**结论（已按 A1 修正后的口径重写）：13 台是「真不可达」，不是假阴性。**
08:24:25 那一轮开始时：`2803/2804` 刚起来 70 秒、`2815/2816` 刚起来 2 分钟（VRP 的 SNMP agent 还没就绪），
其余 9 台还在关机/重启过程中；到 08:26:19 轮次结束前它们都还没恢复，所以两通道都不通。
**这一轮的状态判定是正确的**——设备状态看板就应该把它们记成不可达。

**仍然成立的观测性缺口（A6 要补）**：`gate()` 在 ICMP 失败时 `last_error` 只写
`icmp_failed: exit=N`，**SNMP 侧的错误被丢弃**。这次归因只能靠事后查 uptime 才分辨出
「设备关机」与「网络抖动」，详见 `status_probe.py:138`。

## A4 恢复 `W=19`（本地 11:29）

`POST /api/v1/wizard/replicas {"value":19,"n":78,"period_sec":90,"confirm":true}`（一次性验收账号
`status-verify` 走 HTTP，验完即 `off`）。

- `backend/.runtime/collect_replicas.json` → `{"value": 19}`
- 审计 `audit_logs.id=83760`：`replica.confirm`，`{"old": null, "new": 19, "n": 78, "period_sec": 90}`
- `collect_worker` 每轮现读副本数（`configured_workers()`），**写文件即生效，不需要重启 worker**

## A5 手工轮实测与定 `P`（本地 11:29:39 → 11:31:31）

脚本 `run_round_and_time.py`；`task_runs.id=1177`：

| 指标 | 值 |
|---|---|
| 墙钟（task_run 口径） | **111.578 秒**（脚本轮询口径 112.9 秒） |
| 结果 | **77 成功 / 0 失败**（含此前的 13 台，恢复后全部采到） |
| mac 段 | 中位 10.53s，p95 12.48s，max 13.76s，Σ787s |
| side 段 | 中位 9.64s，p95 22.89s，max 49.93s，Σ913s |
| 逐台 `mac+side` | 中位 20.42s，p95 34.72s，max 58.92s |

**`W` 从 8 提到 19 只把墙钟从 114.0 压到 111.6 秒**——因为这台机器（开发机，
`nproc=8`，load 2.7–2.9）已经饱和：并发从 8 提到 19，逐台耗时同步涨了约 3 倍
（1062 轮 mac 中位 3.36s → 1177 轮 10.53s），吞吐上去了、墙钟没降。

**定 `P`**：按拍板口径 `ceil(p95_round × 1.2 / 30) × 30 = ceil(111.578 × 1.2 / 30) × 30 = 150`。
`POST /api/v1/wizard/period {"period_sec":150,"confirm":true}`，审计 `audit_logs.id=83762`；
文件 → `{"value": 19, "period_sec": 150}`。

**为什么不用 90**：112 秒的轮次放进 90 秒周期，beat 轮会一直撞上全局轮次锁被跳过，
表现为「周期是 90 实际约 112」，还会让 `round_busy` 变成常态。150 秒给的余量是 34%。
**代价**：终端离线判定从 `ceil(300/90)+1=5` 轮变成 `ceil(300/150)+1=3` 轮（450 秒），更快，不是更慢。

**这是开发机口径，不是生产建议值**：同一套数据在生产机上墙钟约为这里的 1/4~1/5
（历史 10-28 实测 W=19 时 61–69 秒）。**换机部署后要重新按同一公式量一次。**

## 附：本目录脚本

- `diagnose_unreachable.py` — A1 只读复测（非 online 台 + 控制组），产出 `probe_result.json`
- `run_round_and_time.py` — A5 手工轮实测（POST `/api/v1/collect/round` 并轮询到结束，记墙钟与逐台耗时）
- `sink.py` — 停摆演练用的本机 Webhook 录音机（每个 POST 原样追加一行 JSON，**不验签**）
- `drill_check.py` — 只读核对：最近 `task_runs` / `switch_status` 分布 / 启用的告警通道（**不打印配置**）

## D 常驻采集与停摆演练（2026-10-30，本地 14:06 起）

`/etc/netpulse.env` 的 `SNMP_COLLECT_ENABLED` 改 1，三 unit 重启（**beat 必须重启**——
`beat_schedule()` 在模块导入时求值一次）。`ENFORCE_MODE=off` 全程未动。

| 项 | 值 |
|---|---|
| `P` | **150 秒**（A5 实测定，文件 `collect_replicas.json`） |
| `W` | **19** |
| 单轮墙钟 | **99.4 / 114.5 秒**（两个样本，`task_runs` 的 `duration_sec`） |
| 首轮 | 75 成功 / 2 不可达（2802、2809，A1 那批重启设备里的两台） |
| 恢复轮 | **77/77 成功、114.5 秒、零丢弃** |

### D1 停摆演练（两次，第一次没打到）

**第一次**（只停 worker，06:14:00–06:22:40）**没验到停摆**：beat 把 4 个 `collect_tick`
排进了队列，重启后 worker 先跑轮次，`status_maintenance` 在另一个槽里读到的
`observed_at` 已经是新的 → `collect_stalled=false`。那一班摘要仍然是 `ok`，
发出去的是两条 `recovered`（2802 / 2809 回到在线）。

**第二次**（**先停 beat 再停 worker**，06:26:07–06:31:07）：

| 时刻（UTC） | 动作 | 结果 |
|---|---|---|
| 06:26:07 | `systemctl stop netpulse-beat netpulse-worker` | 不再投新轮次 |
| 06:31:07 | 查 `/api/v1/collect/freshness` | `age_sec=364`、`stale=true` |
| 06:31:10 | `systemctl start netpulse-worker`（beat 仍停） | — |
| 06:31:26 | `celery call netpulse.status_maintenance --queue collect` | 摘要 `ok`，投递到 `127.0.0.1:18080` |
| 06:32:04 | `systemctl start netpulse-beat` | — |
| 06:32:05 | 恢复后第一班维护 | `skipped / duplicate`（同指纹在 TTL 内不重发） |
| 06:32:05 → 06:33:59 | 恢复后第一轮 | **77/77 成功、114.5 秒**，`stale` 回 `false` |

收到的载荷（`/tmp/sink.jsonl` 第 2 条）：

```json
{"version":1,"kind":"netpulse.digest","window_sec":600,
 "events":[{"type":"collect_stalled","since":"2026-10-30T06:21:26Z",
            "last_collect_at":"2026-10-30T06:25:03Z","age_sec":383,"threshold_sec":300}],
 "summary":{"total":77,"online":77,"collect_enabled":true,"collect_stalled":true,
            "last_collect_at":"2026-10-30T06:25:03Z","period_sec":150,...}}
```

**关键判据**：`online=77` 与 `collect_stalled=true` **同时成立**——没有出现
「77 台同时离线」（§26.3 判据 3）。两条载荷的 `X-NetPulse-Signature` 都对原始
body 字节验过（`hmac.compare_digest` 全过）。

### D2 演练中发现并修掉的缺陷：beat 轮漏传跨进程轮次锁

第一次演练重启 worker 时，4 个排队的 `collect_tick` 在 `concurrency=2` 下落在两个
子进程里，**两轮真的重叠**（06:22:41–06:24:14 与 06:23:48–06:25:03 区间相交），
前一轮 15 台、后一轮 37 台记 `drop: not_ready / per-host lock busy`。

根因：`celery_app.collect_tick()` 调 `tick()` 时没传 `round_lock`，落到
`process_round_lock()`（`client=None`，**只在同进程互斥**）。修法与反向验证见
`CHANGELOG.md` 与 `tests/test_collect_beat.py::CollectTickWiringTests`。

**判据提醒**：两轮的 `status` 都是 `partial`，与平时那 2 台真不可达**长得一样**；
要看 `started_at/finished_at` 是否相交，以及 `failed[].reason` 是不是
`not_ready / per-host lock busy`。

**★ 这段窗口的 `offline` 事件不可当基线**：06:15–06:35 共 42 条 `detection_events.event_type='offline'`，
其中 **06:20–06:29 占 36 条**，而今天其余时段是 0 条。成因与重叠轮次一致——
补跑窗口里 3 分钟内结算了 5 轮（1284/1285/1290/1291/1292），
`miss_rounds` 按轮次推进而不是按 150 秒推进，阈值 `ceil(300/150)+1=3` 两三轮就跨过。
`ENFORCE_MODE=off` 所以只出事件、没有下发。**24h 基线从 06:32 修好之后的轮次起算**；
被误判的台账行在随后两轮 77/77 成功里自然回 0。

### D3 演练收尾

- 通道行按 `name` 直删（`alert_channels` 无 DELETE 端点）；审计行保留。
- 接收端进程停掉（`18080` 已释放），`/tmp/sink.jsonl` 留档。
- **演练期间不要跑整包单测**：周期采集在写库，§4.3.8 记过「7.2 秒拖到 435.9 秒」。

