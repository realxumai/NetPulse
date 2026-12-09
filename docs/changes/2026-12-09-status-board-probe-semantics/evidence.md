# 取证与复核 · 2026-12-09

> 现场数据一律带采样时刻；设备 IP 按仓库约定做掩码（只保留网段与主机位），设备名与 ID 原样保留。
> MAC 不在本包取证范围内。

## 1. 现场快照（2026-12-09 08:31~08:40 本地 / 00:31~00:40 UTC）

命令：`status_service.list_status(now=UTC now, period_sec=150)`（与 `GET /api/v1/status/switches` 同一套派生逻辑）。

- 在册 `vendor=huawei, is_active=true`：77 台
- `fresh_counts = {fresh: 77}`
- `reach_counts = {online: 64, unreachable: 13}`；采样期间不可达数在 16→14→13 波动
- 停摆判定：`stalled=false`；阈值 `threshold_sec=300`（`2×P`，P=150，`interval_source=period`）
- 不可达行 `age_sec`：17~163 秒

不可达设备（ID / 名称 / 采样年龄 / `state_since` UTC）：

| ID | 名称 | age_sec | state_since (UTC) |
|---|---|---|---|
| 2612 | 241.50\|17-2#BZJ2 | 113 | 2026-12-08 11:58 |
| 2797 | 241.51\|17-2#_BZJ3 | 163 | 2026-12-08 11:28 |
| 2798 | 241.52\|17-2#_BZJ5 | 123 | 2026-12-08 11:31 |
| 2799 | 241.53\|17-2#_BZJ5 | 113 | 2026-12-08 11:34 |
| 2800 | 241.54\|17-2#_ZZJ | 23 | 2026-12-08 21:59 |
| 2801 | 241.55\|17-2#_ZZJ | 123 | 2026-12-08 21:58 |
| 2802 | 241.56\|17-2#_CSJ1 | 63 | 2026-12-08 21:59 |
| 2803 | 241.58\|17-2#_BZJ1 | 43 | 2026-12-08 11:22 |
| 2804 | 241.59\|17-2#BZJ1 | 43 | 2026-12-08 11:22 |
| 2809 | 241.45\|17-1#_CSJ3 | 123 | 2026-12-08 11:44 |
| 2810 | 241.46\|17-1#_CSJ3 | 43 | 2026-12-08 11:25 |
| 2818 | 241.66\|15-3#_DZJ | 163 | 2026-12-08 11:25 |
| 3172 | test | 103 | 2026-12-02 09:47 |

独立 `ping` 抽查（同一时段）：

| 管理 IP | 页面状态 | ping |
|---|---|---|
| 192.127.241.x（2612） | 不可达 | 不通 |
| 192.127.241.x（2802） | 不可达 | 不通 |
| 192.127.241.x（3172） | 不可达 | 不通 |
| 192.127.241.x（2805） | 在线 | 通 |
| 192.127.241.x（2817） | 刚恢复在线 | 通 |

结论：不可达是设备侧事实，不是探针或页面错误；`fresh` 只表示探测在 300 秒内完成。

**08:50 复核**：`2612` 已恢复 `online`（探测 23 秒前），但 CPU/内存仍是 12-08 11:50（13.0 小时前）的值——设备刚回来、负载还没轮到下一次读。这说明旧负载不是“不可达”独有的形状，**按年龄判断才是正确判据**。

## 2. 代码证据

| 事实 | 位置 |
|---|---|
| `reach` 与 `freshness` 正交计算 | `backend/netpulse/status_service.py` `reach_of()` |
| 失败也刷新 `observed_at` | `backend/netpulse/status_store.py` `record_sample()`（`row.observed_at = now`） |
| `load=None` 时保留旧负载值 | `backend/netpulse/status_store.py` `if attempted:` 分支 |
| 负载只在门控通过且采集成功且轮到本台时读 | `backend/netpulse/collect_worker.py` `poll_switch` 的负载段 |
| 前端“最后心跳”取 `observed_at` | `frontend/static/app.js` `heartbeatText()`；`frontend/static/index.html` 列定义 |
| 采样 `fresh` 使用在线绿 | `frontend/static/index.html` 采样列 `st-online`；`frontend/static/app.css` |
| V7 明写“不给最后一次读数时间” | V7 §26.6（2026-12-09 本次方案撤销） |

## 3. 负载最后读数推断（5m 桶）

取 `switch_status_history` 中 `granularity='5m' AND (cpu_samples>0 OR mem_samples>0)` 的最大 `bucket_at`：

| ID | 页面状态 | 页面显示 | 最后负载桶 (UTC) | 距采样时刻 |
|---|---|---|---|---|
| 3172 | 不可达 | CPU 4% / 内存 14% | 2026-12-02 09:30 | 159.2 小时 |
| 2612 | 不可达 | CPU 6% / 内存 49% | 2026-12-08 11:50 | 12.8 小时 |
| 2804 | 不可达 | CPU 7% / 内存 49% | 2026-12-08 06:45 | 17.9 小时 |
| 2802 | 不可达 | CPU 7% / 内存 49% | 2026-12-08 21:45 | 2.9 小时 |
| 111 | 在线 | 正常 | 2026-12-09 00:25 | 0.2 小时 |

说明：桶起点最多比真实读数早 5 分钟，因此回填只接受 ±5 分钟近似；5m 桶只保留 7 天，3172 在边界。

## 4. 口径算式

- 新鲜度阈值：`threshold_sec = 2 × max(P, 实测间隔)`；本次快照 `interval_source=period`，即 `2×150=300` 秒。
- 负载超龄阈值（本方案新增）：`load_stale_after_sec = 2 × LOAD_POLL_EVERY × P`；当前 `2×10×150=3000` 秒（50 分钟）。
- V7 §26.7 的“约 15 分钟”对应 `LOAD_POLL_EVERY=10, P=90`；当前 `P=150`，不得沿用 15 分钟。

## 5. 5 轮复核记录

复核窗口：**2026-12-09 08:31–08:55 本地（00:31–00:55 UTC）**。每轮：发现 → 修复 → 回归。

### 第 1 轮：事实核对

发现与修复：

1. **2612 在 08:50 已恢复 `online`，负载仍为 13.0 小时前**——旧负载不只发生在不可达时，判据必须是“读数年龄”，不能只看当前状态。已补 `proposal.md` §2.2、`evidence.md` §1。
2. **V7 §7.4 有两处 `switch_status` 表示**：模型代码块（约 4077 行）与 SQL DDL 块（约 4630 行）。只改一处会造成两套真相。已补 `proposal.md` §6、`tasks.md` T6。
3. `load_observed_at` 全仓 grep 0 命中；迁移编号 030 紧接 029——无重名、无编号冲突。
4. 前端夹具 `test/2026-10-30-status-list/test_status_list.js` 不依赖列名与样式类（grep 0 命中），新增渲染用例不会撞旧断言。
5. 复核快照：`3172` 探测 13 秒前、负载 159.4 小时前；`2804` 探测 113 秒前、负载 18.1 小时前——现象稳定复现。

回归：`python3 scripts/check-docs.py` PASS；`--self-test` PASS（6 项注入缺陷全部抓到）。

### 第 2 轮：工期与可执行性

发现与修复：

1. **`tests.test_status_store` 不存在**：`record_sample` 的现有往返用例在 `test_dm.py::StatusStoreTests`，受 `dm_batch_guard` 约束，采集运行中会整批 SKIP。改为新增 `backend/tests/test_status_load.py`（sqlite 内存库），时间戳语义可在不碰达梦的情况下钉住；达梦往返只作可选项。已补 `tasks.md` T2/T7。
2. **迁移脚本有 GBK 前置**：`sql/dm8` 既有脚本都注明“交 disql 前转 GBK”，漏了会把中文标点吃进注释。已补 `proposal.md` §6、`tasks.md` T1。
3. **schema 维护要停 maintenance worker**：RUNBOOK §6 写明“维护（改库 / 改 schema / 批量写）= beat + worker + maintenance-worker”。已补 `proposal.md` §6/§7、`tasks.md` T1。
4. **`disql` 不在宿主 PATH**，在达梦容器内 `/opt/dmdbms/bin/disql`。已写入 `tasks.md` T1。
5. 前端夹具基线：`node test/2026-10-30-status-list/test_status_list.js` → **通过 31 项、失败 0**，可在无代码改动时作回归基线。
6. 7 个 unit 与 `SERVICES` 数组一致（api / worker / enforce / maintenance / beat / ops / trap-listener）；model 改动全重启的判断成立。

回归：`python3 scripts/check-docs.py` PASS；`scripts/run-regression.sh docs` 结果见下。

### 第 3 轮：安全与风险

只读验证（未改库）：

- `switch_status` 当前 **77 行**，列清单确认**没有** `LOAD_OBSERVED_AT`。
- 回填用的相关子查询在 DM8 上可直接执行，返回：2612 → 12-08 11:50、2804 → 12-08 06:45、3172 → 12-02 09:30，与 5m 桶推断一致。
- 说明：验证的是 `SELECT` 形态；`UPDATE ... SET (子查询)` 仍按风险项保留 `MERGE` 备选。

发现与修复：

1. **滚动兼容**：静态文件立即生效、后端需重启，必然出现“新前端 + 旧后端”。新前端必须容忍缺 `load_observed_at` / `load_age_sec` / `load_stale`，退回原显示；D17 自检不许把新键列为必需。已补 `proposal.md` §4.4、`tasks.md` T5。
2. **`load_stale` 的 `NULL` 语义**：从未读过（时间戳为空）不是“超龄”，必须是 `None`/假值，否则页面会给“从未读过”的台加超龄样式。已补 `proposal.md` §4.3。
3. **迁移不可重跑**：`ALTER TABLE` 重复执行会报错；T1 先查列是否存在。回填 `UPDATE ... WHERE load_observed_at IS NULL` 可重复执行。已补 `proposal.md` §7。
4. **迁移锁窗口**：表仅 77 行，`ALTER TABLE` 短暂；按 RUNBOOK §6 停 beat / worker / maintenance，api 可不停。已补 `proposal.md` §7。
5. **`record_unconfigured` 清时间戳**：与现有清 `cpu/mem` 的行为一致，凭证缺口期间旧读数不保留——这是既有语义，不在本方案改变。

回归：`python3 scripts/check-docs.py` PASS；`--self-test` PASS。

### 第 4 轮：跨文档一致性

旧口径分布（live 文件）：

| 文件 | 「最后心跳」 | 「10 轮 ≈ 15 分钟」 |
|---|---|---|
| V7 | 4 处（9264 / 9315 / 9439 / 9442） | 1 处（9442 的“默认约 15 分钟”） |
| AGENTS.md | 1 处（第 47 行） | 1 处（第 47 行） |
| index.html | 3 处（注释 / 列表列 / 抽屉） | 0 |
| app.js | 1 处（告警提示框） | 0 |
| RUNBOOK.md | 0 | 0 |

发现与修复：

1. **9264 是 §26.3 的 2026-11-04 历史更正段**，不能改写；只改现行的 9315，并在 §26.7 注明 2026-12-09 更名。已补 `proposal.md` §6 跨文档表、`tasks.md` T6。
2. **15 分钟是 P=90 的例子**：本机 P=150 应为约 25 分钟。方案与新文档一律改为“按当前 `LOAD_POLL_EVERY × P` 现算”，AGENTS 第 47 行同步。
3. **§26.6“不给最后一次读数时间”是本次要撤销的决定**，不能只加一段说明；必须就地改写，并在 CHANGELOG 显式写撤销理由（AGENTS 规则）。已补 `tasks.md` T6。
4. **颜色预算不变**：`stale` 仍用中性琥珀，只有 `fresh` 从在线绿改中性；§26.7 的两处红判据不动。已补 `proposal.md` §3.1、`tasks.md` T6。
5. 9 处 live 旧称全部有落点（V7 4 + AGENTS 1 + index 3 + app 1）；RUNBOOK 无需改。

回归：`python3 scripts/check-docs.py` PASS；`--self-test` PASS；上述计数命令可重复。

### 第 5 轮：可执行性与验收

发现与修复：

1. **停服顺序**：RUNBOOK §5.6 给的是 `stop beat worker maintenance` 一条命令，但若在跑轮会被砍；§3.4 另有“先停 beat、等轮结算、再停 worker”的安全顺序。两者都写入 T1，按现场风险选。
2. **D17 契约自检只认既有键**（`state` / `observed_at` / `reach_state` / `freshness` / `availability` / `paused_info`），新键不能加进必需项，否则“新前端 + 旧后端”会整块不画。已补 T3。
3. **抽屉当前没有 CPU/内存**：只加“最后读数”会变成孤立字段；改为同时增加 `CPU` / `内存` / `最后读数` 三项。已补 `proposal.md` §4.4、T5。
4. **DM8 回退形态与迁移后校验 SQL** 已写死（`MERGE` + `total/unknown/known`），不用临场发明。已补 `proposal.md` §4.1、T1。
5. **`load_age_sec` 的时区与负数**：明确用 `_aware`/`_naive` 归 UTC、`max(0, …)`，避免时钟回拨出现负年龄。已补 `proposal.md` §4.3、T3。
6. **验收覆盖面**：补 4K/125% 与 ≤960px 窄屏；前端 `loadText` / `memText` / `loadTitle` 已导出，夹具可直接断言（`statusSortValue` 未导出，排序走 `onStatusSortChange`）。

最终回归：

- `python3 scripts/check-docs.py` → PASS
- `python3 scripts/check-docs.py --self-test` → PASS（6 项注入缺陷全部抓到）
- `node test/2026-10-30-status-list/test_status_list.js` → 通过 31 项、失败 0（基线；代码改动后需重跑并加新用例）
- `bash scripts/run-regression.sh docs` → OK 1 / SKIP 1 / FAIL 0（SKIP = archive 为空，已知口径）

## 6. 上线后验收记录（2026-12-09 09:00–09:11 本地 / 01:00–01:11 UTC）

**迁移**：`030_switch_status_load_observed_at.sql` 执行成功（停 beat / worker / maintenance → 转换 GBK → 容器内 `disql`）。校验结果：`total=77 / unknown=1 / known=76`；未知的是 `818`（从未读过负载）。

**回填**：`3172 → 2026-12-02 09:30 UTC`（159.7 小时前）、`2804 → 12-08 06:45`、`2612 → 12-09 00:55`。

**重启**：7 个 unit 全部 `active`；顺序 worker → beat，其余 `restart`。

**读侧实际值**（`list_status`，P=150）：

| ID | reach | CPU / 内存 | load_age_sec | load_stale | load_observed_at |
|---|---|---|---|---|---|
| 111 | online | 16 / 23 | 10 | false | 2026-12-09 01:10:41 UTC |
| 2802 | online | 7 / 49 | 12352 | **true** | 2026-12-08 21:45 UTC |
| 3172 | unreachable | 4 / 14 | 574852 | **true** | 2026-12-02 09:30 UTC |

`summary.load_stale_after_sec = 3000`（2×10×150）。

**写入链路**：对 111 手动探测（`probe=True`，只读 SNMP）后 `load_observed_at` 从 00:50 前进到 01:10:41，CPU 13→16，`bucket_at=None`（手动探测不写历史桶）——证明只有 `attempted` 才前进。周期路径也已验证：重启后 **9 台**的 `load_observed_at` 在 01:05 UTC 之后前进，说明 worker 正常写；未读到的台保持旧时间戳。

**界面宽度**：CPU / 内存列由 80px 调到 140px，避免“12.8 小时前读数”溢出；窄屏仍按既有规则隐藏这两列。

**静态资源**：`GET /` 200，响应含「最后探测」3 处、「数据新鲜度」6 处、`st-fresh` 4 处；`/app.js` 200。

**回归**：`test_status_load` 4 项 + `test_status_split` 14 项（含 5 项新负载用例）+ `test_status_probe` 43 项，合计 **61 项**全过；前端夹具 34 项全过；V7 dedup PASS；`check-docs` / `--self-test` PASS；`run-regression docs` OK 1 / SKIP 1 / FAIL 0（SKIP = archive 为空）。

**未做**：浏览器内 4K/125% 与窄屏的人工验收（无登录凭据）；文案、颜色、排序已由静态资源与前端夹具覆盖，截图/目视验收待人工补。