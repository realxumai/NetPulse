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
