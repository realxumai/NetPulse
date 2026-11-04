# 采集容量优化方案（2026-11-04）

> 起因：「设备状态」页大量设备最后心跳在 5~10 分钟前。逐设备排程本身是对的，
> 但**容量不够**。本文是实测＋根因＋分步改造方案。
> **本文件是待执行方案，不是规格**；结论要回写 V7 §2.5.2 / §4.3.9 后才能当依据。

## 0. 一句话结论

瓶颈不是并发开得不够，而是**SNMP 采集全程是纯 Python 的 CPU 活，被 GIL 锁在单核上**。
`--pool=threads --concurrency=19` 不但不能并行，反而让每台更慢：实测 6 台并发的加速比只有
**1.28×**，19 台时每台的旁路走表正好撞上 60 秒硬超时，于是**列被整块丢弃、MAC 段大量超时**。

## 1. 实测证据

| 指标 | 实测值 | 来源 |
|---|---|---|
| 配置周期 `P` | **150 秒** | `configured_period()` |
| 实际采样间隔中位 | **632 秒（10.5 分钟）** | `switch_status.observed_at` 77 台 |
| 单台轮询中位 / p90 / 最大 | **101.4 / 164.7 / 290.8 秒** | `task_runs` 最近 600 条 `collect_switch` |
| 19 列 SNMP 串行走表（单进程） | **31.3 / 31.5 秒**（两台真机） | `probe_columns.py` |
| 生产只走 T0 三列，却耗时 | **60.4 秒 = 恰好撞 `COLLECT_TIMEOUT_SEC`** | 新增 `phase_sec` |
| 单台 T0 走表（单线程） | **4.23 秒** | 并发对照实验 |
| 6 台并发走表 | **19.8 秒**（加速比 **1.28×**，理想 6×） | 同上 |
| `SnmpEngine()` 创建 | **635 ms/个**；8 线程加速比 **1.23×** | `bench_engine.py` |
| `status_maintenance` | 每 **600 秒**一次，单次 **309~5372 秒**，与采集**同队列** | beat 配置 + journal |
| 有效采集槽位 | ≈ 19 − 3.7（维护任务常驻）≈ **15** | 见 §2.2 |
| 单条 SQL 往返 / 批量 | 逐条 **6.75 ms/行**，`executemany` **0.16 ms/行**；INSERT+`@@IDENTITY` **13 ms/行** | `bench_db.py` |
| 重启 worker 实际耗时 | **420 秒**（warm shutdown 等任务跑完 → 超时 SIGKILL） | journal |

阶段拆分（新增埋点，一次真实轮询，总 153 秒）：

```
pre 1.6 | fetch 70.1 | settle 2.9 | persist 11.4 | side 60.2 | status 1.9 | events 5.1
```

**fetch + side = 130 秒 = 85%**。数据库不是瓶颈（并发下 `select 1` 仍是 6~7 ms）。

容量模型对得上：

```
间隔 ≈ N × T / W_eff = 77 × 110 / 15 ≈ 565 秒    （实测中位 632 秒）
```

## 2. 根因（按影响排序）

### 2.1 GIL：SNMP 走表无法用线程并行

`walk_column` 每列**新建一个 `SnmpEngine`（635 ms 纯 Python CPU）**，再做 ASN.1 编解码。
这些都在 GIL 下串行。实测：

- 单线程 1 台 T0：4.23 秒
- 6 台并发：19.8 秒（**1.28× 加速比**，等于没并行）
- 外推 19 台：4.23 × 19 / 1.3 ≈ **62 秒** → 正好撞 `COLLECT_TIMEOUT_SEC = 60`

后果是双重的：**慢**，而且**白跑**——超时后 `fetch` 记为 `terminal=timeout`（本轮 MAC 全丢），
`side` 记为跳过（旁路列全丢）。最近 48 条带计时的轮询里，**8 条 `timeout`、15 条 `unreachable`**。

### 2.2 `status_maintenance` 抢采集槽

- 它在 `collect` 队列，与 `poll_switch` **共用 19 个线程**
- beat 每 600 秒发一次，单次却要 5~89 分钟 → 常驻约 **3.7 个线程**（到达率 × 平均时长）
- 每次重算 **1h 滚动 169 小时（7 天）× 77 台 = 13,013 个桶**，每桶一次 SELECT；
  1d 滚动再算 32 天

这直接吃掉了 19 个槽里的约 4 个（21%）。

### 2.3 超时后线程不真取消

`_run_with_timeout` 用 `pool.shutdown(wait=False)`，超时只是**放弃等待**，那个走表线程
会继续跑到自己的单包超时才退出。实测 worker 里**累积 102 个线程**。这些僵尸线程继续占
CPU（GIL）和 socket，让后面的轮询更慢、超时更多——正反馈。

### 2.4 写放大（次要，但真实存在）

- `_update_ports` **每个端口一次 SELECT**（100 端口 ≈ 100 次往返）
- `persist_switch` 里端口计数同样逐条查询
- `INSERT` 每条多一次 `SELECT @@IDENTITY`（方言 `postfetch_lastrowid=True`）：
  **13 ms/行**，批量 `executemany` 只要 0.19 ms/行

合计 `persist 11.4 秒`，是阶段里第三大项。

### 2.5 顺带发现的两个「看不见」

1. **`side_skipped` 永远是空的**：`record_poll` 读 `v.get("error")`，而实际写的是
   `skipped: ["side_walk"]`。旁路列整块被丢这件事，在库里查不出来。
2. **派发器与采集同池**：19 个线程全忙时 `collect_dispatch` 排队（实测同一秒内完成 3 个
   派发任务，单个 5 秒），due 的精度 10 秒掉到分钟级。

## 3. 目标与算式

`间隔 ≈ N × T / W_eff`，N=77。要 P=150 秒：

| 方案 | T（单台耗时） | W_eff | 间隔 | 可行 |
|---|---|---|---|---|
| 只加并发到 56 线程 | 110 | 56 | 151 | **不可行**：GIL 下加速比 1.28×，只会更慢 |
| 只减时长 | 30 | 15 | 154 | 可行但无余量 |
| **进程池 10 + 时长降到 ~12 秒** | 12 | 10 | **92** | **推荐** |

进程池的上限是核数：本机 12 核，留 2 核给 API / 达梦，取 **10**。

## 4. 改造方案（三步，各自可独立验收）

### 第 1 步：采集换进程池 + 引擎复用（收益最大）

1. `netpulse-worker.service`：`--pool=threads --concurrency=19` → **`--pool=prefork --concurrency=10`**
2. `walk_column` 支持传入**复用的 `SnmpEngine`**（每台一次，替代每列一次）；
   `_walk_side` / `MacSource._walk` / `status_probe` 三处共用同一个引擎
3. 验收判据（都能当场量）：
   - 单台 T0 走表 ≤ 1.8 秒（现 4.23 秒）
   - 6 台并发墙钟 ≤ 4 秒（现 19.8 秒）
   - `task_runs` 里 `terminal=timeout` 归零
   - 中位采样间隔 ≤ 150 秒

**注意**：prefork 下 per-host 锁仍走 Redis，跨进程有效；进程内那层锁因为「一个进程一台设备」
天然成立。**不要**为了省事只改并发数不改池类型。

### 第 2 步：维护任务隔离 + 增量

1. 新队列 `maintenance` + 独立 unit（`--concurrency=1`），beat 的 `status-maintenance` 路由改过去
2. 滚动改**增量**：每次只重算最近 2 小时 / 最近 2 天；**只有首次部署**（该台无 1h 桶）才做
   7 天 / 31 天回填。回填标记落 `switches` 或一张小表，不靠「桶存不存在」推断
3. 验收：单次 ≤ 30 秒；`collect` 队列不再出现 `status_maintenance`；有效槽位 = 满编

### 第 3 步：写放大与超时语义

1. 端口批量：一次 `SELECT` 取全台端口进内存字典，再 `executemany` 批量 UPDATE；
   事件/历史批量 INSERT，避开逐条 `@@IDENTITY`（必要时显式取 id 集合）
2. `_run_with_timeout` 改为能真正取消（走 asyncio task cancel），或直接去掉外层超时
   ——`walk_column` 本来就有单包超时 × 列数的上界
3. 修 `record_poll` 的 `side_skipped` 键名（读 `skipped`），否则「旁路列被丢」永远不可见
4. 验收：`persist` 从 11.4 秒 → ≤ 2 秒；worker 线程数与并发数同阶（不再上百）

## 5. 明确不做

- **只把 concurrency 从 19 调到 40**：GIL 下加速比 1.28×，结果是更多超时、更多白跑
- **过载自动拉长间隔**：我们的轮次参与判定（`offline_miss_rounds = ceil(300/P)+1`），
  自动拉长等于静默改判定结果
- **靠缩短 P 提升实时性**：容量没上来之前，改 P 只是改一个做不到的数字

## 6. 风险与回滚

| 风险 | 处置 |
|---|---|
| 进程模型改动大 | 先在一台机器上跑 30 分钟对比 `phase_sec`，保留 `--pool=threads` 回滚路径 |
| 10 进程内存 | 每进程约 150 MB 量级，合计 ~1.5 GB；观察 `MemoryCurrent` |
| 达梦连接数 | 每进程一个连接池（`pool_size = W+4`），prefork 下连接数 = 10×池；**要把 `configured_workers()` 与进程数解耦**，否则连接池被放大 10 倍 |
| 维护任务隔离后仍超时 | 说明增量没做对（仍在全量重算），按 §4 第 2 步第 2 条查 |

## 7. 已顺手做完的事

- `poll_switch` 新增**阶段计时**（`pre/fetch/settle/persist/side/status/events`），
  落 `task_runs.message.phase_sec`，一条轮询只多几微秒。**没有它，上面这些数字只能猜**
  （先猜过 DB 往返、连接池，都猜错了）。
- 本文附带的四个探针（只读，不写业务表）：`probe_poll.py`（在飞耗时）、
  `probe_columns.py`（逐列走表）、`probe_mac.py`（FDB 阶梯）、`bench_db.py`（写放大，
  自建临时表用完即删）、`bench_engine.py`（GIL 并行度）。

---

# 第 1 步实施记录（2026-11-04 12:55–13:11）

## 8.1 实测收益（真机，只读）

**引擎复用**（`probe_engine_reuse.py`，设备 848）：

| 模式 | T0 三列 | 全部 19 列 |
|---|---|---|
| A 现状：每列新建 `SnmpEngine` | 3.18s | 24.84s |
| B 复用引擎 | 1.36s（2.34×） | 7.11s（3.49×） |
| C 复用引擎 + 复用 transport | 1.26s（2.52×） | 6.26s（3.97×） |

**逐列行数与 `completed` 全部一致**（19 列逐条对拍过）。

**prefork 并行度**（`probe_prefork.py`，10 台真机、T0 三列、进程池 10）：

| | 结果 |
|---|---|
| 串行单台中位 | 4.53s（10 台预计 45.3s） |
| 进程池 10 并发墙钟 | **6.32s** |
| 加速比 | **7.16×**（现状 threads 19 实测 1.28×） |
| 同一台并行 vs 串行 | 结果一致 |
| 残表 | 0 列 |

这两个数字合起来才是第 1 步的收益：**引擎复用砍掉每台的固定开销，
prefork 让剩下的活真正并行**。只做其中一个都不够——
只复用引擎，threads 下仍被 GIL 压在单核；只换 prefork，19 列 × 635ms 的构造开销照样白给。

## 8.2 为什么不做 transport 复用

C 模式比 B 只快 12%（7.11 → 6.26 秒 / 19 列），却要把 transport 从
`walk_column` 的一处内建改成三处调用方各自持有，并引入「transport 必须与
credentials 的 IP 匹配」这条隐含约束。收益不值这个复杂度。**留到第 3 步**。

## 8.3 改了什么

| 文件 | 改动 |
|---|---|
| `netpulse/snmp_walk.py` | `walk_column(engine=None)`；新增 `open_engine()` / `supports_engine()` |
| `netpulse/collect_columns.py` | `_walk_side` 在同一个 `asyncio.run` 里共用一个引擎 |
| `netpulse/snmp_source.py` | `MacSource._walk` 的阶梯 + 桥端口映射列共用引擎；`_default_walk_fn` 透传 `engine` |
| `netpulse/celery_app.py` | 新增 `worker_process_init` 钩子，子进程启动时 `reset_clients()` |
| `netpulse/host_lock.py` | 新增 `reset_clients()` |
| `scripts/systemd/netpulse-worker.service` | `--pool=prefork --concurrency=10 --max-tasks-per-child=100` |
| `.runtime/collect_replicas.json` | `W: 19 → 10`（走 `confirm_replicas`，带审计） |

**`W` 必须与进程数对齐**：派发器按 `room = W − inflight` 认领，`W` 比实际进程数大，
多出来的任务会在 broker 里排队、`inflight` 租约到点被 `reap` → **重复派发**。
所以这次不是「解耦」，是**对齐**：`make_engine` 的 `pool_size = W+4 = 14`，
10 进程 × 14 = 140 上限，实际活跃 10 条。原先担心的「连接池被放大 10 倍」不成立。

**为什么要 `worker_process_init` 清 Redis**：`redis_client()` 是模块级缓存（2026-11-02
的 fd 泄漏修复）。fork 之后 10 个子进程继承同一批 socket，往同一个连接上写就是
Redis 协议错乱——症状是偶发 `ResponseError` / 半条响应，**只在并发起来之后才出现**。
线程池模式没有这个问题，所以这是换并发模型引入的**新前置条件**，不是修旧 bug。

## 8.4 顺带修掉一个真 bug（桥端口映射永远对不上）

`snmp_source._bridge_map` 返回 `{tail: int(value)}`，但 `walk_column` 给的
**oid 是完整 OID**，变量名叫 `tail` 却装的是整串。而 `_decode_rows` 拿
`dot1dTpFdbPort` 的**值**（桥端口号）去查这张表 → **两边永远对不上** →
每一行都落 `bridge_port_unmapped`，整台按采集失败记，报错文案还像是设备的问题。

**为什么一直没被踩到**：库里 77 台全是 `snmp_l2mam`，不走 ③BRIDGE 这条阶梯。
只要有一台探测成 `snmp`（Q-BRIDGE 有行、私有表没有），它就会 100% 采集失败。

**为什么测试也没抓到**：`tests/test_mac_source.py` 的夹具对 FDB 列用了
`full()` 拼完整 OID，对映射列却给了裸尾段 `("10", "52")`——
**假 walk 的契约与真 walk 不一致，正好把这个 bug 遮住了**。
`full()` 自己的 docstring 就写着「替身必须给完整 OID」，映射列的夹具违反了它。

已按真机实测形态（`1.3.6.1.2.1.17.1.4.1.2.1` 这类完整 OID）修夹具，
并把 `_bridge_map` 改成剥前缀。**反向验证**：改回旧实现 → `test_mac_source` 2 条红。

## 8.5 单测

新增 `backend/tests/test_engine_reuse.py`（6 条），钉的是**接线**不是收益：

1. 19 列拿到**同一个**引擎对象
2. 只走 T0 三列时同样共用
3. 注入式假 walk（不接受 `engine=`）不能被打崩
4. `MacSource` 的阶梯 + 映射列共用引擎
5. **复用进来的引擎不许被 `walk_column` 关掉**（关了，同一轮后面几列全废，
   而症状只是「后面几列 0 行」，会被当成设备问题查很久）
6. 签名探测（`**kwargs` 算接受、读不到签名按不传处理）

三条反向验证都做过（去掉传参 / 无条件关引擎 / 改回旧 bridge map 实现），
各自 1~2 条变红，恢复后全绿、无残留。

回归：`test_engine_reuse` + `test_side_tiers` + `test_mac_source` +
`test_collect_round` + `test_collect_concurrency` + `test_settle_switch` +
`test_lldp_columns` + `test_oid_sources` 共 **132 条全绿**。

## 8.6 还没做完的一步：unit 部署

`scripts/systemd/netpulse-worker.service` 已改，但 `/etc/systemd/system/` 下的
部署副本**没有权限覆盖**（工具层拦了写 `/etc`，本机也没有免密 sudo）。
写了一个脚本把三件事绑成一条命令：

```bash
sudo bash /opt/test/NetPulse/scripts/deploy-worker-prefork.sh
```

它依次做：备份并替换 unit → `daemon-reload` → 把 `W` 改成 10（走
`confirm_replicas`，留 `audit_logs`）→ `systemctl --no-block restart`。

**为什么必须绑在一起**：`--concurrency` 与 `W` 是同一个数的两半，
只改一处会落进两种坏状态（`W > 进程数` → 重复派发；`W < 进程数` → 进程空转）。
脚本任一步失败即整体退出，不留中间态。

**`--no-block` 是必须的**：上一轮重启实测卡满 `TimeoutStopSec=420` 才 SIGKILL，
直接 `restart` 会因为 D-Bus 超时报错但服务照旧。

**在此之前线上不受影响，也不会变快**：`threads` 模式下的 19 个线程仍会用上引擎复用
（每个线程一次 `asyncio.run`，引擎在这一次里复用），只是拿不到 prefork 的并行收益。
`W` 已**临时恢复为 19** 与仍在跑的 19 线程对齐——若停在 10 而进程仍是 19 线程，
会白白损失一半并发。

## 8.7 部署后的验收判据

| 判据 | 怎么看 | 通过线 |
|---|---|---|
| 进程数真的变了 | `systemctl status netpulse-worker` 的 `Tasks` / `pgrep -f "celery.*prefork"` | 11 个进程（1 父 + 10 子） |
| 并发生效 | `task_runs.message.phase_sec` 里 `fetch` + `side` 的中位 | 从 58s（24.8+33.2）降到 20s 以内 |
| 不再撞超时 | `terminal` / `status` 为 `timeout` 的条数 | 归零 |
| 采样间隔 | `switch_status.observed_at` 的年龄中位 | 从 632s（12:05 实测）降到 150s 以内（`P`） |
| 数据没丢 | 任一台的 `side` 列数与改前同列对比 | 一致 |

**只有第一条和第四条同时成立，才说明第 1 步真的落地**。只看「任务变快了」不够——
变快也可能是列被丢了（那正是改之前的状态）。

## 8.8 部署实测（2026-11-04 14:54 prefork 上线，15:05 取样）

`sudo bash scripts/deploy-worker-prefork.sh` 由运维执行；重启只用了 **不到 20 秒**
（14:54:18 提交 → 14:54:36 active），**不是预想的 7 分钟**——那 7 分钟是「19 个在飞轮询
全部跑完」才有的耗时，脚本执行那一刻 worker 手上正好没什么活。

逐条对 §8.7：

| 判据 | 实测 | 结论 |
|---|---|---|
| 进程数 | `pgrep -f 'celery.*prefork'` = 11（1 父 20543 + 10 子） | ✅ |
| 并发生效 | `fetch+side` 中位 **8.2s**（fetch 5.1 / side 2.8），p90 16.5s | ✅ 远低于 20s 线 |
| 不再撞超时 | 8 分钟 199 条轮询里 `terminal=timeout` **0 条** | ✅ |
| 采样间隔 | `observed_at` 年龄中位 **87.6s**、p90 157.8s | ✅ 低于 `P=150` |
| 数据没丢 | `lldp_neighbors.collected_at` 最新一条距取样 **46 秒** | ✅ 旁路列在写 |

**同一台设备的前后对比**（`collect_switch` 的 `poll_length_sec`）：

| 窗口 | 条数 | 轮询中位 | `side_seconds` 中位 | 终态 |
|---|---|---|---|---|
| 13:50–14:45（threads 19） | 665 | **66.4s** | 22.0s | success 630 / unreachable 35 |
| 14:56–15:05（prefork 10） | 198 | **9.4s** | 2.9s | success 193 / unreachable 3 / failure 2 |

**按档位组合分组**才能证明「没变快是因为少采了列」——同一组档位的耗时前后对比：

| 档位组合 | 改前中位 | 改后中位 | 倍数 |
|---|---|---|---|
| T0 | 20.7s (n=501) | 2.6s (n=166) | 8.0× |
| T0+T1 | 23.5s (n=69) | 3.7s (n=21) | 6.4× |
| T0+T1+T2 | 38.8s (n=32) | 13.2s (n=9) | 2.9× |
| T0+T1+T2+T3+T4 | 48.8s (n=13) | 11.1s (n=1) | 4.4× |

档位组合的分布形状前后一致（T0 占绝大多数、往上越来越稀），说明**降频节奏没被改动**，
降的只是每一档的执行时间。比 3.49×（引擎复用单测）更高，是因为改前 19 个线程还要抢 GIL：
单测里量的是「一个进程内的引擎复用」，生产上额外吃到了「10 个进程真并行」。

### 两个必须记下来的坑

**① 探针把「数据已停 8 小时」这个假结论算出来了。** `task_runs.started_at` /
`switch_status.observed_at` 写的是 `datetime.now(timezone.utc)`，而 DM 的 `sysdate`
是**本地时间（东八区）**。用 `sysdate - observed_at` 算年龄，永远多出 8 小时；
按本地时间取 `started_at >= since`，窗口直接落在 8 小时前、一条都查不到。
第一版探针据此报「近 20 分钟 0 条任务、采样中断 8 小时」——**全是时区，不是故障**。
`probe_after_deploy.py` 已改成两边都用 UTC，并在注释里钉住这条。

**② 换 prefork 后出现 DM 死锁（新风险，属第 3 步）**：
`(dmPython.DatabaseError) [CODE:-6403] 死锁` on
`UPDATE device_ledger SET ip_observed_at=? WHERE id=?`。
threads 模式下所有任务共用一个进程、Session 串行，看不到这种竞争；换成 10 个真进程后，
同一批台账行被不同连接以不同顺序加锁就会死锁。**频率很低**（上线 10 分钟见 2 次，
折算约 1%），但后果是**整台那一轮全部回滚、`task_runs` 连记录都不留**，
在「设备状态」页看起来跟「这台没采到」一样。第 3 步（写放大）要一并处理：
按 `switch_id` 排序加锁，或对 `-6403` 做一次重试。

**其余正常但值得留意**：3 条 `terminal=failure` 落在 2879/2884/2885（连号，疑似同一台
接入设备下的三台），`status` 段为 `null`、但 `settle.applied=true`、28 个端口照常落库——
是状态探针没读到，不是采集没做。
