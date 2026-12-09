# 任务：状态看板探测语义与负载时效 · 2026-12-09

> 唯一进度真相。方案见 `proposal.md`，取证与复核见 `evidence.md`；本文件只勾进度，不写结论。
> 状态为「待拍板」时**不许开工**；D1–D5 已按推荐定稿，D6 仍需人工决定（不阻塞代码）。
>
> 标记：`【人-决策】` 拍板 / `【人-操作】` 特权或生产操作 / `【人-验收】` 审阅放行；无标记 = agent 可执行。

## 决策门

- [x] 【人-决策】D6 `3172 test` 长期不可达：人工停采、停用，还是保持现状（用户 2026-12-09：暂不处理）

## P0 方案与取证（本包自身）

- [x] 根因定位：状态/新鲜度正交口径（`proposal.md` §2.1）
- [x] 根因定位：负载读取条件与旧值保留路径（`proposal.md` §2.2）
- [x] 方案 A1 + B1 定稿；D3–D5 按推荐（`proposal.md` §3–§4、§9）
- [x] 5 轮复核与回归（`evidence.md` §5）
- [x] 【人-验收】审阅本包并放行代码改动

## T1 迁移与回填

- [x] 新增 `sql/dm8/030_switch_status_load_observed_at.sql`（`proposal.md` §4.1），文件头写明 UTF-8 与 GBK 转换要求
- [x] 迁移前 `SELECT` 预演：确认 `switch_status` 行数、`load_observed_at` 不存在
- [x] 【人-操作】按 RUNBOOK §5.6 停 `netpulse-beat`、`netpulse-worker`、`netpulse-maintenance-worker`；担心砍在跑轮时先按 §3.4 安全停
- [x] 迁移脚本转 GBK；交容器内 `/opt/dmdbms/bin/disql` 执行
- [x] 【人-操作】执行 030；失败不 `COMMIT`，改用 `MERGE` 形态（`proposal.md` §4.1）
- [x] 执行回填后的校验 `SELECT`：`total` / `unknown` / `known` 与预期一致
- [x] 【人-操作】先起 `netpulse-worker`，再起 `netpulse-beat` 与 `netpulse-maintenance-worker`

验收：`SELECT COUNT(*) FROM switch_status` 与迁移前一致；`load_observed_at` 非空行数不少于近 7 天有负载读数的台数。

## T2 写侧（后端）

- [x] `models.SwitchStatusModel` 增加 `load_observed_at`（`proposal.md` §4.1）
- [x] `status_store.record_sample()`：`attempted` 时写值 + 写 `now`；`load=None` 时两者都不动（`proposal.md` §4.2）
- [x] `status_store.record_unconfigured()`：清值 + 清时间戳
- [x] 新增 `backend/tests/test_status_load.py`（sqlite 内存库，不连达梦、不连设备）：
  - `test_load_not_attempted_keeps_timestamp`：`load=None` 时时间戳与旧值都不变
  - `test_load_attempted_null_updates_timestamp`：读到 NULL 时值清空、时间戳更新
  - `test_load_values_update_timestamp`：读到值时值 + 时间戳同时更新
  - `test_unconfigured_clears_timestamp`：未配置清值 + 清时间戳
- [x] 可选：在 `test_dm.py::StatusStoreTests` 补一条达梦往返，遵守 `dm_batch_guard`

验收：`backend/.venv/bin/python -m unittest tests.test_status_load -v` 全绿；不连设备、不连达梦。

## T3 读侧（后端接口）

- [x] `status_service._row()` 下发 `load_observed_at` / `load_age_sec` / `load_stale`（`proposal.md` §4.3）；`load_age_sec` 用 `_aware`/`_naive` 归一 UTC 并 `max(0, …)`
- [x] `list_status()` summary 下发 `load_stale_after_sec = 2 × LOAD_POLL_EVERY × P`，不写死
- [x] `test_status_split.py` 增加读侧用例：超龄判定、`None` 语义、阈值随 `P` 变化
- [x] D17：**不许把新键加入 `statusContractIssue()` 必需项**（`app.js` 约 522 行），旧后端缺新键时必须照旧渲染

验收：`tests.test_status_split` 全绿；接口响应里 `load_age_sec` 与库内时间一致。

## T4 前端 P1（文案与颜色）

- [x] `index.html`：列表/抽屉「最后心跳」→「最后探测」；「采样」→「数据新鲜度」
- [x] `index.html`：采样 `fresh` 从 `.st-online` 改为 `.st-fresh`；抽屉同改
- [x] `app.css`：新增 `.st-fresh` 中性色；绿色只保留给「在线」
- [x] `app.js`：汇总条 `statusFreshRows()` 的 `fresh` 改用 `.st-fresh`
- [x] `app.js`：告警提示框“先看『采样』列与『最后心跳』”同步改名
- [x] `index.html`：表下加一行图例（`proposal.md` §3.1）
- [x] 前端夹具补“不可达 + 新鲜”渲染用例

验收：`node test/2026-10-30-status-list/test_status_list.js` 全绿；浏览器里无绿色「新鲜」与「网络不可达」并排。

## T5 前端 P2（负载年龄）

- [x] `app.js` `loadText()` / `memText()`：按 `proposal.md` §4.4 的四种形态渲染
- [x] `app.js` `loadTitle()`：补“最后读数 <绝对时间>，不是当前值”与超龄阈值说明
- [x] 抽屉增加 `CPU` / `内存` / `最后读数` 三项（当前没有负载值）；`DETAIL_LIVE_KEYS` 增加新字段
- [x] `statusSortValue()`：`load_stale` 时 `cpu_percent` / `mem_percent` 返回 `null`（沉底）
- [x] 前端夹具补“超龄负载沉底”“不可达时带年龄”用例
- [x] 滚动兼容用例：新前端 + 旧接口（缺 `load_observed_at` / `load_age_sec` / `load_stale`）不报错、退回原显示

验收：夹具全绿；3172 一类行不再显示裸数字。

## T6 文档与日志

- [x] V7 §7.4 第 27 张表增加 `load_observed_at`：模型代码块与 SQL DDL 块两处都改（约 4077 / 4630 行）
- [x] V7 §26.3（约 9315 行）：「最后心跳」→「最后探测」
- [x] V7 §26.6（约 9387 行）：**撤销**“不给最后一次读数时间，库里没有它”，写明 2026-12-09 撤销理由
- [x] V7 §26.7 列表列（约 9439 行）：改「最后探测」「数据新鲜度」；CPU/内存段（约 9442 行）补读数年龄，把“最多 15 分钟”改成按当前 `LOAD_POLL_EVERY × P` 现算
- [x] V7 §26.7 颜色：`fresh` 改中性、`stale` 仍琥珀；颜色预算两处红不变
- [x] V7 §30 历史段（约 9264 行）**不改写**，只在 §26.7 注明 2026-12-09 更名
- [x] `AGENTS.md` 第 47 行：列名改名、“10 轮 ≈ 15 分钟”改“按当前 P 换算”；第 244 行补“旧值带年龄、超龄沉底”
- [x] `CHANGELOG.md`：新增 2026-12-09 条目（≤5 行），**显式写撤销 §26.6 旧句的理由**
- [x] `docs/changes/README.md` 总表登记本包（本步已完成）

验收：`python3 scripts/check-docs.py` 与 `--self-test` 均退出 0；V7 现行章节不再出现「最后心跳」。

## T7 回归

- [x] 后端：`tests.test_status_load`（sqlite）+ `tests.test_status_split`；`test_dm.py::StatusStoreTests` 仅在 `dm_batch_guard` 放行时跑（采集运行时不裸跑 discover）
- [x] 前端：`node test/2026-10-30-status-list/test_status_list.js`
- [x] 文档：`scripts/run-regression.sh docs`
- [x] 反向用例：`python3 scripts/check-docs.py --self-test`

验收：三态口径 OK；SKIP 要写明环境原因，不算通过。

## T8 上线与现场验收

- [x] 【人-操作】迁移 030 已执行并校验
- [x] 【人-操作】重启 7 个 unit（api / worker / enforce / maintenance / beat / ops / trap-listener）
- [x] 验收 `3172 test` 的 CPU/内存带年龄（回填成功时约 12-02 09:30 UTC）
- [x] 验收 2612 / 2804 等不可达行：旧值带年龄，排序沉底
- [ ] 验收状态列与数据新鲜度列的图例、颜色；4K/125% 与窄屏（≤960px）都看一遍（未做：无登录凭据，浏览器验收待人工）
- [x] 观察一轮采集：`unreachable` 数量、`collect_snmp` 轮次与改动前一致；`load_observed_at` 只在新读到负载时前进

验收：`evidence.md` §6 记录迁移后实际读数与界面截图/文字。

## T9 收尾

- [x] V7 回写章节号逐条核对（§7.4 / §26.3 / §26.6 / §26.7 / §26.8）
- [x] CHANGELOG 条目与 commit 对应
- [x] 本包状态改为「已落地」
- [ ] 满一个自然月后再移入 `docs/changes/archive/2026-12/`
- [x] D6 若有结论，补记到 `README.md` 未决栏与 `evidence.md`
