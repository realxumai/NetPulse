# 2026-11-02 「启动项目之后采集自动开始」落地与验证

## 验证目的

回答并验证一个问题：**用仓库的启动入口把项目起起来之后，周期采集是不是自己就开始跑了。**
上一份留档（`test/2026-11-02-alert-box/NOTES.md` 与 `CHANGELOG.md` 11:29:51 那条）只做到
「运行时手工拉起 Redis」，仓库文件一行没动，所以这次要验的是**代码与部署参数层面的因果**。

改了什么见 `CHANGELOG.md` 的 12:12:52 条目。这里只记**怎么验**与**验到什么**。

## 环境（占位化的口径说明，真实 IP/MAC 不在本文件展开）

- 单机 Linux，KDE 开发机，达梦 DM8 与 Redis 都是 docker 容器（`dm8-NetPulse` / `netpulse-redis-1`）。
- 在册华为交换机 **77 台**，`SNMP_COLLECT_ENABLED=1`、`LOAD_POLL_ENABLED=1`、`ENFORCE_MODE=off`、
  `W=19`、`P=150`（`backend/.runtime/collect_replicas.json`）。
- 本机墙钟是生产口径的 **4~5 倍**（AGENTS/V7 §2.5 已记），所以这里的轮长**不能**用来定 `P`。

## 做法

1. `sudo cp scripts/systemd/netpulse-*.service /etc/systemd/system/ && sudo systemctl daemon-reload`
   —— **只覆盖 unit，不动 `/etc/netpulse.env`**（运行参数的唯一真相在装机现场，脚本/仓库都不该顺手改它）。
2. `sudo systemd-analyze verify` 三个 unit。
3. `./scripts/netpulse.sh restart`（新的启动入口，三个服务一起）。
4. 证据分三层取，**逐层不可互替**：
   - journald：`beat` 有没有投 `collect-huawei`；`worker` 的 `collect_tick` 返回值；
   - 库内只读查询：`verify_autostart.py`；
   - **`/usr/bin/ping` 独立复核**：只用于「把不可达归因到设备之前先查探针」，不走产品路径。

**全程没有调用 `POST /api/v1/collect/round`。** 只要轮次是 beat 投出来的，才叫「自动开始」；
手工轮会伪造这条结论（V7 §4.3.8 明写手工轮刻意绕开 `SNMP_COLLECT_ENABLED`）。

## 结论（全部为实测，时间戳本机 CST）

| 时刻 | 事实 |
|---|---|
| 11:52:23 | 旧 worker 温关机：在跑的轮次跑完才退，`succeeded in 510.83s`，`round_id=20261102T034352975678`。**证明 `TimeoutStopSec` 180→420 救回了这一轮**（按 180 秒会被 SIGKILL 在写库中途） |
| 11:52:26 | 三个 `ExecStartPre` 就绪门各退 0，日志分别 `TCP 就绪：127.0.0.1:5236` / `6379` / `6379` |
| 11:52:29 | beat 一起来就投 `collect-huawei`（`SNMP_COLLECT_ENABLED=1` → `beat_schedule()` 登记成功） |
| 11:52:31 | 新 worker `netpulse@localhost ready` 并收到 `collect_tick` |
| 11:54:59 / 11:57:29 | 两次 beat 落地为 `round_busy`，0.032 / 0.005 秒返回——**全局轮次锁挡住了重叠**（W2-4 那条），不叠加、不重复推 `miss_rounds` |
| 11:59:17 | 新一轮 `succeeded in 406.797s`，`dispatched=True`，`round_id=20261102T035232187708` |
| 库内 | `task_runs` 该轮 `settled: true`，成功 62 / 不可达 15；`switches.last_collect_time` 与 `switch_status.observed_at` 同步前进到 `03:52:32Z` / `03:59:59Z`（naive UTC） |

**所以：用新入口启动项目之后，采集确实自动开始，并且落到了库里。**

## 顺带核实的一次真实故障（不是本次改动造成）

重启后不可达从 **1 台涨到 15 台**（`192.127.241.45/46/50~61/63/64` 一段），`last_error` 两条通道都写：
`icmp_failed: exit=1; snmp_get_failed: sysUpTime.0 无响应`（A6 那条文案纪律生效）。

按 AGENTS「探针报的数字在归因到设备之前，先查探针」，用 shell 的 `/usr/bin/ping -c 2 -W 1`
逐台独立打（**不走产品的门控路径**）：**15/15 全部不通**，对照 `.26` / `.21` 通（RTT 3~5 ms）。

**判读**：设备侧/网络侧真实事件，不是门控误判，也不是本次重启的副作用；产品如实降为
`unreachable` 是**对的行为**。**这一段 IP 连续，值得现场查那一段的上联或供电。**
注意这**不等于** §15.1 判据 1（真机断电）已完成——没有人工断电的起止时刻。

## 遗留（不要在下一轮当成已解决）

1. **轮次锁租约 300 秒 < 慢轮 406~510 秒**（`collect_shell.tick()`，`max(180, 2×P)`），
   且**轮次锁没有续租**（per-host 锁有 `Renewer`，轮次锁没有）。本次没重叠纯属 beat 的
   150 秒节奏正好落在过期点之前。**采集现在连续跑，撞上它的概率上升**。三条候选修法待拍板。
2. **本机 `P=150` 达不到**：轮长 406 秒 ⇒ 每三轮只有一轮真跑，另两次 `round_busy`。
   新鲜度判据 `age > 2×P = 300 秒`（`collect_health.py`）会被这轮长突破，
   所以这台机器**会周期性显示「采样过期 / 停摆」**——那是开发机口径，**别为此调大 `P`**，
   也别拿这台的覆盖率当基线。
3. `scripts/netpulse.ps1` / `netpulse_manager.ps1`（Windows 时代）**没跟着改**，
   现在与 sh 版语义不一致。留作历史不删，但别照它教人部署。

## 是否已回写 V7

**已回写。** V7 §11.1 补三条：启动入口收归 systemd、就绪门的取舍（含「api 为何不等 Redis」的理由）、
轮长以实测为准 + `TimeoutStopSec=420`；并把「unit 没有任何 Redis/达梦依赖」与
「重启策略要写进 compose」两条纪律标成已落地。AGENTS.md 的 systemd 那条同步。
`CHANGELOG.md` 记 12:12:52 一条。
