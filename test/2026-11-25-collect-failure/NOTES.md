# test/2026-11-25-collect-failure — 采集失败静默问题留档

## 是什么

17 台 `status=online` 设备长期（10~20h）无成功采集的**机制层诊断**与修改计划
（`采集失败静默诊断与修改计划 2026-11-25.md`），以及库恢复后的一键取证脚本
（`probe_fail_reason.py`，只读）。

## 状态（2026-11-25 11:15，已复核）

- **机制层已定案**：调度均匀（77 台全部被 claim 195~196 次/8.7h，无「优先挑中
  最旧」），真实机制 = 每轮走不到成功分支 + 失败全静默（零日志 / `_public` 剥 terminal /
  `report_summary` 无 `skipped` 键 / `reason` 恒 dispatched）+ 不结算不推进 + 照常重排空转
  （P=150，约 9 千次/天）。
- **分支未定**：A（凭证缺失，`unconfigured` 早返回，**不产生 `collect_stale`**）/
  B（取数失败，每小时一条 stale）——`probe_fail_reason.py` 的自洽性检验专判这条。
- **直接原因未取证**：达梦 09:09 开机后从未就绪（见下），库连不上。
- **计划已复核并改正 12 处**（见计划 §七；最硬的两条：`skipped` 键不存在、
  `switch_status` 无 `reason` 列）。
- **P1 已实施（2026-11-25 11:23）**：四条可观测出口 + `collect_failed` 事件 + 前端标签/筛选项，
  见下节。**P2（失败降频）仍待拍板，未动。**

## P1 实施记录（2026-11-25 11:23）

| # | 位置 | 改法 |
|---|---|---|
| 1 | `celery_app._public()` | 回 `terminal`（`reason` 是派发语义，不是采集结果） |
| 2 | `collect_worker._log_fetch_failure()` | 失败一行 WARNING，同台同 terminal `SET NX EX 600`；Redis 坏了退回进程内计数（**不退回静默**） |
| 3 | `collect_worker.poll_switch` `report_summary` + `task_runs.record_poll` | 带 `skipped`（`{switch_id:{terminal,reason,detail}}`）；成功轮写 `None` 不写空 dict |
| 4 | `collect_health.collect_failed_events()` | 新事件 `collect_failed`，每台每小时一条，detail 印 terminal + reason + 此前连续失败轮数 + 异常原文；带 `switch_id` |

- 前端：`app.js` `eventLabels.collect_failed = "采集失败"`，`index.html` 类型筛选加一项
  （手写 `el-option` 列表，不加就点不到）。
- **`unconfigured` 不写 `collect_failed`**：它在取数前早返回、属配置问题，混进来会让
  「补凭证」与「查网络」分不开。**不进 `alert_digest.ADMISSION_EVENT_TYPES`**。
- 测试：新增 `tests/test_collect_failure_visibility.py`（12 例）；
  `test_poll_switch_failure` 那条 `summary["events"] == 0` 改成查库断言
  「落下来的只有 `collect_failed`」——`events` 计的是全部事件行，含旁路，
  不能再当「没有结算产出」的替身。
- **离线状态**：达梦仍僵死，**没有一条线上证据**——「日志里能看到 terminal」「告警页出现采集失败」
  这两条验收要等库恢复 + 重启 worker 后才能判。

## 环境事故（今天独立发生，非产品回归）

- 整机 09:08:58 重启（VMware，上一 boot 08:41:33 结束）；
- 达梦**开机起从未就绪**：5236 监听正常、进程在，但 dmPython 新连接全部
  `[CODE:-70019] 网络通讯失败`；worker 09:09:13 首报、至 11:10 已 622+ 次，采集停摆；
  上一 boot 末期零 -70019 ⇒ 达梦自身坏状态（嫌疑：会话占满 / license /
  启动恢复未完成；受管 shell 读不了 /opt/dmdbms 日志）；
- **更正**：先前以为 09:47 曾成功连过一次库，其实那次 `AttributeError` 抛在
  `select(...)` 参数求值阶段，没连库——自开机起持续不可用；
- **处置需宿主机**：看 /opt/dmdbms/log 的 DMSERVER 日志 → 重启
  DmServiceDMSERVER；恢复后 due 积压 10 秒内集中补投、collect_stale 出峰值，
  都属预期。

## 取证后回写

- 结论（失败起点是否同时刻 / last_error 分布 / 与 11-24 16:02 P1~P3 上线的关系）
  写回本 NOTES 与 V7 §26.4；CHANGELOG 一条；随后按计划 §三 实施 P1。

## 2026-11-25 14:25 库恢复后的线上验收（P1 四条出口全部实证）

库恢复时刻：14:17:10 仍 `-70019`，14:18 起 `SELECT 1` / `switches=77` 0.05s 通过。
停机窗口 09:09〜14:18（约 5h9m）内**无 poll 行**，属外部故障，不进产品口径。

- **进程**：`netpulse-worker` 14:16:28 重启，晚于 223eb78 全部文件 mtime（11:19）⇒ 新代码在跑。
  `netpulse-api` / `-beat` 仍是 09:09 启动，但 api 侧最后一次改动是 11-24 16:43 的
  `ec636cf`，今天的 P1 只动 worker 侧模块（`collect_worker` / `collect_health` /
  `celery_app`）；`alert_digest.ADMISSION_EVENT_TYPES` 未含 `collect_failed` ⇒ **不必再重启**。
- **采集面**：77 台全部被 claim，74 台 `collect_ok=True` 且 `observed_at` 在 10 分钟内；
  余 3 台 `unreachable`（2797/2803/2804 = 192.127.241.51/58/59，`icmp_failed` +
  `sysUpTime.0 无响应`）——真不可达，不是静默失败。受管 shell 无 `CAP_NET_RAW`，
  `ping` 报 `prctl: Operation not permitted`，ICMP 只能以设备侧 `icmp_ok=False` 为准。
- **四条出口逐一实证**（都以 2804 为例）：
  1. Celery 返回值带 `terminal`：`{'dispatched': True, 'terminal': 'unreachable'}`；
  2. `task_runs.message` 落 `skipped`：`{2804: {terminal, reason, detail}}`，`poll_seq=1277`；
  3. journal 一条 WARNING：「取数失败：terminal=unreachable reason=unreachable detail=…」
     3 条 / 约 5 分钟（同台同 terminal 限频 600s 生效）；
  4. `collect_failed` 事件 3 条，detail 带「此前连续失败 50 轮」，未进摘要。
- **“17 台”这个数字复算不出来**：停机前 24h / 7d 窗口内「有 poll、ok=0」的台数为 **0**；
  按「最后一次 ok 早于停机前 10h」筛是 **6 台**：2612 / 2797 / 2802 / 2803 / 2804 / 2809。
  重启后 **2612 / 2802 / 2809 自愈**，2797 / 2803 / 2804 仍真不可达。口径以 6 台为准，
  17 台是 11-24 08:19 的旧观测值，与当下库内数据对不上，不再引用。
- **待观察**：2612 / 2802 / 2809 自愈说明「轮询在跑但取不到」至少有一部分是**进程内状态**，
  重启即消。若 24h 内复发，说明失败会按进程生命周期累积，P2（失败退避降频）要提前做。

## 2026-11-25 14:28 复核补充（本轮新证据，修正一处口径）

- **恢复时刻要说两句**：`v$instance` = `OPEN / NORMAL`；最后一条 `-70019` 在 **14:20:52**
  （worker 里还挂着停机期建立的旧连接），14:21 起零错误 ⇒ 准确口径是
  「**14:18 起可用、14:20:52 后零错误**」，上一节写「14:18 恢复」不完整。
- **三台不可达有对照，不必再怀疑宿主机**：`/dev/tcp` 到 241.51 / .58 / .59:22 **全 fail**，
  而同网段 241.60:22 **open** ⇒ 本机网络正常，问题在设备侧。受管 shell 无 `CAP_NET_RAW`，
  ICMP 仍只能以设备侧 `icmp_ok` 为准。
- **两个口径别混用**：24h 滚动窗「有 poll 且 ok=0」现为 **1 台（2797）**——它在
  11-24 03:53 之后就没成功过，所以**任何**窗口里都是 0；上一节「停机前窗口 0 台」对 2797
  不成立，是那次统计带了额外过滤（状态/窗口起点），以本次滚动窗结果为准。
  「最后 ok 早于停机前 10h = 6 台」回答的是另一个问题（哪些台在停机前就已掉队），两个都留。
- 采集面复核：30 分钟内 **74/77** 成功取数，`2612 / 2802 / 2809` 的 `last_collect` 在
  14:25~14:26，确认自愈；`#2804` 最新两轮 `skipped` 里 `terminal/reason/detail` 齐全。
- **api 确实不必重启**：全仓 grep，`collect_failed_events` 与 `_log_fetch_failure` 只被
  `collect_worker` 引用；前端走磁盘即时生效，`GET /app.js` 现为 318 769 B、含 3 处
  「采集失败」，与 `frontend/static/app.js` 字节数一致。
