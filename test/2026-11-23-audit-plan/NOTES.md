# 自动动作审计 + 180 天保留 + 审计页可用性 — 开发计划（2026-11-23）

## 背景与已拍板的决策

2026-11-23 评估结论（对话留档）：**不把阻断明细合并进审计页，也不新开「阻断日志」页**。
三本账保持分工——`detection_events`（观测/判定）、`block_records`（设备变更证据+状态）、
`audit_logs`(谁在什么时候做了什么)。缺的是「自动动作」在审计里的**归属指针**与审计页的可用性。

用户拍板（2026-11-23）：

1. **自动操作的成功与失败均需审计并记录**。
2. **审计保留 180 天**。
3. 其余按推荐做：
   - 自动下发（apply）成功/失败写 `audit_logs`，`actor=system:<组件>`，带 `request_id`/`trigger`；
   - **C1 已拍板（2026-11-23，按推荐）**：新阻断记录的 `block_records.operator` 统一改写为
     `system:enforce`（动作主体就是 enforce），原触发者（`system:collect` / `system:isolate_watch`）
     降为 detail 里的 `operator_source` 字段保留触发链；历史 12 条**不回改**；
   - **C2 已拍板（2026-11-23，按推荐）**：操作时间线入口放在「台账 → 交换机详情抽屉」
     （那里已有端口面板与配置备份），不放设备状态页；
   - 审计页加筛选（操作者类型/动作/对象类型/时间）与分页（现在只回最新 200 条、无筛选）；
   - 阻断记录页加「操作者 / 触发 / 关联编号」三列与「自动/人工」筛选。

## 语义规范（写进 V7 的新章节 §8.8）

### actor 命名

| 类别 | `username` 取值 | `ip_source` | 例子 |
|---|---|---|---|
| 人工（登录用户） | 真实用户名 | 必填（`request.client.host`） | `admin` |
| 系统自动 | `system:<组件>`，组件名固定枚举：`system:enforce`（自动阻断下发，**含 collect 轮与 trap 探测轮两条投递路径**）、`system:isolate_watch`（自动恢复/升级的**审计 action 归属**；其产生的 `block_records.operator` 也是 `system:enforce`，见 C1）、`system:maintenance`、`system:config_push` | `null` | `system:enforce` |
| CLI 一次性脚本 | `cli:<工具名>`（既有约定） | `null` | `cli:engine-id-backfill` |
| 外部客户端 | `client:<client_id>` | 请求源 IP | `client:5` |

**不用 `ui-console` 当 actor**——它是人机界面的内部 client_id，不是「谁」。

### 什么进审计

| 动作 | 记录位置 | 新审计 action |
|---|---|---|
| 自动阻断下发成功 | `block_records` + `audit_logs` | `block.apply` |
| 自动阻断下发失败（回显错/读回不一致/护栏拒绝/执行异常） | `block_records(result=failed)` + `audit_logs` | `block.apply_failed` |
| 自动恢复 / 升级 shutdown | 已有 `isolate.auto_restore` / `isolate.auto_shutdown`，**不动**，只补 `request_id` 字段进 detail | （不变） |
| 前置拒绝（`firmware_not_tested`、`skipped_*`、`enforce_held`、`409/400`） | 只 `detection_events`，**不进审计** | — |
| 观测/判定（`unauthorized` 等） | 只 `detection_events` | — |
| 人工动作（解除、标误判、改策略、改白名单、登录、配置下发） | 已有，不动 | — |

判据一句话：**真正尝试过改设备或系统配置的动作进审计；判定与拒绝不进。**
「失败也进」的边界：只要走到「连设备/尝试写」那一步就进 `block.apply_failed`；
连 SSH 都没开的（前置拒绝）不进。

### 审计行结构（不改表结构，`detail` JSON 扩展）

`audit_logs` 现有六列够用，不加列。自动动作的 `detail` 统一形状：

```json
{
  "request_id": "uuid4 或 round-token",   // 同一次任务产生的多条审计共用
  "trigger": "periodic|trap_probe|manual",
  "policy_id": 454,
  "block_record_id": 557,
  "mac_address": "24:97:ed:1b:d3:29",
  "switch_id": 3172,
  "port_ifindex": 8,
  "port_name": "GigabitEthernet0/0/2",
  "action_taken": "isolate_vlan",
  "commands": ["interface GigabitEthernet0/0/2", "port default vlan 3500"],
  "snapshot_id": 612,
  "result": "success|failed",
  "reason": "",
  "operator_source": "system:collect"   // block_records.operator 原值，保留证据链
}
```

**幂等**：同一次任务对同一 `block_record_id` 只写一条。审计写入失败不重试第二条、
不回滚已完成的设备动作；失败通过 `task_runs.message.audit_error` 显式可见
（教训同 `settings_audit_failed`：界面不能因审计失败而显示整页报错）。

### 保留期

- `audit_logs` 保留 **180 天**，由 `status_maintenance` 班车新增一步 `audit_purge`
  （完全照抄 `trap_events.run_purge` 的形态：函数 + 自己的 `task_runs`、
  0 行删除也记、失败先 rollback 再写失败行、不抛异常给父任务）。
- 现有 `3121` 行、月分区；180 天清理对容量无压力。
- **不 DROP PARTITION**（与 `status_rollup.cleanup` 同一条理由的变体：
  分区是自然月、保留期是 180 天滚动，二者不对齐，逐行删最稳）。
- **删除不可逆、删除前无归档导出**（用户已拍板 180 天，这里只把后果写明：
  如将来要归档，另做导出脚本，不搭本班车）。

## 改动清单

### A1. `audit_actions.py`（新模块）— 审计语义的单一出口

- `ACTOR_SYSTEM_ENFORCE = "system:enforce"` 等常量；
- `audit_block_apply(session, outcome_item, *, operator, trigger, request_id, now)`：
  成功/失败各写一条（`block.apply` / `block.apply_failed`），detail 按上面统一形状；
- `audit_write_guarded(...)` **必须用 SAVEPOINT，不能裸 try/except**（复核修正）：
  自动路径与阻断记录**同一个事务**（`poll_switch` 整任务一次 commit），
  审计 INSERT 若在 flush/commit 时失败，异常会把整个事务打回滚——**阻断记录一起消失**，
  变成「端口被关、库无记录」——这正是 `enforce_service._tally` 注释里描述过的事故形状。
  所以：`savepoint = session.begin_nested()` → `add` → `flush` → 成功才 `savepoint.commit()`；
  失败 `savepoint.rollback()` 后把 `audit_error` 字符串塞进返回值、**外层事务不动**。
  **SAVEPOINT 必须在 `add` 之前开**（`begin_nested` 触发 autoflush，先 add 后开会把
  INSERT 落在 savepoint 外——仓库已有先例与注释：`services.py:791` 批量登记）。
  达梦 savepoint 可用性照既有先例，不新验。

### A2. `enforce_service.py` — 两个落库点接审计

`run_enforce` 结果循环里（`celery_app` 与 `collect_worker` 两条投递路径都汇到这）：

- `outcome.result == success` → `audit_block_apply(..., action="block.apply")`；
- `outcome.result == failed`（含 `failed_record` 已写的）→ `block.apply_failed`；
- **`degraded` 不存在（复核修正）**：`enforce_exec` 里没有 degraded 结果
  （grep 零命中，`RESULT_` 只有 success/failed/dry_run）——它是 §5.2 第 6 条
  **废除降级后**在 `outcome_events` / `sent` 统计里残留的兼容枚举。审计侧按
  `outcome_events` 同口径镜像：`degraded` 若出现按 `block.apply`（result 字段
  写 `degraded`），**不按 failed 记**（原计划那句「按 failed 记」会把事件层与
  审计层记成两个矛盾的事实）。防御代码写完要有反向断言。
- `operator` 由调用方传入（`system:enforce`），原 `system:collect` 只留在
  detail 的 `operator_source` 里作为历史证据。
- **C1 落点**：`block_records.operator` 新行统一写 `system:enforce`；
  `operator_source`（触发者原值，如 `system:collect`）写进本次审计的 `detail`
  与 `task_runs.message`。**注意 `block_records` 没有这一列，不建列**——
  触发链只存在于审计 detail 与 `task_runs.message.isolate/trigger`，需要回溯时从
  审计行查（这正是「审计是归属指针」的用途）。`isolate_watch` 的 `_escalate`
  产出的 `shutdown` 记录 operator 同样改为 `system:enforce`，
  审计 action 仍保留 `isolate.auto_shutdown` 不变。
- **`isolate_watch` 的 `_escalate` 走自己的 `execute()`**（不经过 `run_enforce`），
  已有 `isolate.auto_shutdown` 审计——本批只给它补 `request_id`/`trigger` 字段，不改 action 名。

`request_id` 取值（复核修正：**两条投递路径都要传**）：
- inline 路径（`collect_worker._dispatch_enforce`，默认）：`poll_switch` 的 `token`；
  `trigger` 由 `probe` 推导（`probe=True` → `trap_probe`，否则 `periodic`）。
  `_dispatch_enforce` 现在不知道这两样，**要加参数**（调用链
  `poll_switch → _dispatch_enforce → EnforceContext`）。
- **celery 路径（`ENFORCE_DISPATCH=celery`）拿不到 token**（复核发现）：
  `decision_payload` 只有决策字段，`enforce_round_task` 在 worker 里无从推导轮次。
  修法：给 `decision_payload` 增加 `request_id` / `trigger` 两个纯字符串字段
  （**无凭证、无敏感值**，符合「决策里不含凭证」的既有约束），由 `_dispatch_enforce`
  在序列化时带上；`EnforceContext` 相应增加 `trigger` / `request_id` 字段。
- 人工批量解除等场景取 `uuid4`。

### A3. `celery_app.py` — 维护班车新增 `audit_purge`

- 新函数放 `audit_actions.py`：`run_audit_purge(session, now=...)`，
  形态照抄 `trap_events.run_purge`（含 `task_name='audit_purge'` 的 `task_runs` 行）；
- `status_maintenance` 里在 `trap_events_purge` 之后插一步，`try/except` 独立、
  自己 `commit`，失败进 `errors` 列表；
- 保留 180 天：`RETENTION_DAYS = 180`。

### A4. `block_records.py` — 列表契约扩展

`list_block_records` 返回项新增（只加不改，老字段不动）：

- `"operator_kind"`：`"manual" | "system" | "cli" | "client"`（按 `operator` 前缀推导）；
- `"operator_source"`：**不逐行反查审计（复核修正，禁止 N+1）**。规则按行内自足：
  - `operator` 含 `:` 但**不是** `system:enforce`（历史行，如 `system:collect`）→
    `operator_source = operator` 本身（触发者就是当时的 operator，无需查审计）；
  - `operator == "system:enforce"`（新行）→ 按本页记录号**批量**查一次审计
    （`target_type='block_record' AND target_id IN (...)`），从 detail JSON 取
    `operator_source`；查不到为 `null`，**不猜**；
  - 人工行 → `null`。
- `"trigger"`：同一批量查询里顺带取（detail JSON 的 `trigger` 字段）；查不到为 `null`；
- `"related"`：`{snapshot_id, audit_id}`（复核收缩：`event_id` 没有稳定的外键式关联——
  `isolate_applied` 事件的 detail 是字符串拼接 `block_record_id=N`，靠 LIKE 反查既贵又脆，
  首版不做，事件层已有「告警」页）；
- **operator 字段本身不动**——历史行的 `system:collect` 保持原值（审计证据不改）。
  例外是**新写入的行**：自本批上线起 `operator` 统一为 `system:enforce`（C1）。

### A5. HTTP 端点

| 端点 | 改动 |
|---|---|
| `GET /api/v1/audit-logs` | 加查询参数：`actor_kind`（manual/system/cli/client，按 `username` 前缀，`ix_audit_user` GLOBAL 索引可走前缀）、`action`、`target_type`、`since`/`until`（**naive UTC**，格式错 400——§26.9 第 4 条的时区教训）、`limit`(默认 50、夹到 [1,200])、`offset`；返回加 `total`（前端分页要） |
| `GET /api/v1/block-records` | 加 `operator_kind` 过滤参数（其余不动） |
| `GET /api/v1/timeline`（新） | 只读聚合。**复核修正：`audit_logs` 没有 `switch_id` 列，不能直接按台过滤**——audit 源只能经关联进来：先按 `switch_id` 取 `block_records`，再取 `target_type='block_record' AND target_id IN (记录号)` 的审计行（**批量 IN，禁止逐行 N+1**）；policy 类审计（如 454 的 `policy.update`）首版不进时间线。`detection_events` 840 万行**没有 `switch_id` 索引**（只有 `ix_event_time_type` / `ix_event_mac`），按台过滤会扫整个分区——首版事件源只取「与该台阻断记录关联」的行（`event_type IN ('isolate_applied','enforce_sent','enforce_failed','block_drift')` + `created_at` 加下界），或走新增迁移 `029`：`CREATE INDEX ix_event_switch ON detection_events(switch_id, created_at)`（**加索引是唯一一处 DDL，不动列、不动表**，写进批次 2）。行按时间倒序，带 `source: audit|block|event` |

- **落地前必须真发请求或跑 `scan_endpoint_names.py`**（AGENTS 的 must：本仓库无 HTTP 层测试）。

### A6. 前端（`frontend/static/`）

1. **审计页**：筛选栏（操作者类型下拉、动作下拉、时间范围）+ 分页（el-pagination）；
   操作者列加「系统/人工」标签色。页面提示文案写明「自动动作 2026-11-23 起入审计」。
2. **阻断记录页**：加「操作者」「触发」「关联」三列；筛选加「自动/人工/全部」。
3. **操作时间线**：挂在「台账 → 交换机详情抽屉」（**C2 拍板**；那里已有端口面板与
   配置备份，查一台的完整操作史最自然），只读、按 `switch_id` 拉
   `/api/v1/timeline`，时间倒序列出三类条目并标注来源；设备状态页不放。

### A7. V7 / CHANGELOG / AGENTS 回写

- V7 新增 **§8.8「自动动作审计语义」**：actor 枚举、什么进/不进、detail 统一形状、
  保留期、幂等与失败语义；§五十（5060 行接口表）补 `GET /api/v1/timeline` 与
  `audit-logs` 新参数；§7.4 表清单不变（**不加表、不加列**）。
- CHANGELOG 记一条（精确到秒）。
- AGENTS「不可回退的约束」补一条：「自动阻断成功与失败都必须留审计指针，
  actor 固定为 `system:enforce`；`ui-console` 不是 actor」。

## 不做什么（明确排除）

- **不**把 `block_records` 复制进审计（避免可变状态双写）。
- **不**改 `audit_logs` 表结构（不加列、不加表、不动分区）。
  唯一 DDL 是 `detection_events` 的 `(switch_id, created_at)` 索引（迁移 029）。
- **不**给 `detection_events` 的观测类事件写审计。
- **不**回改历史 12 条 `block_records.operator`（`system:collect` 是当时的事实）。
- **不**做审计修改/删除接口（只追加）。
- **不**在时间线里做 policy 级审计的按台展开（`policy.update` 首版不进时间线）。

## 复核记录（2026-11-23，已修入上文）

1. **审计失败隔离（关键）**：原稿的 `audit_write_guarded` 只写「不打断业务事务」，
   但同会话里 INSERT 失败发生在 flush/commit，整个事务（含阻断记录）会被打回滚
   ——「端口被关、库无记录」。改用 SAVEPOINT（`begin_nested`，在 `add` 之前开），
   先例是 `services.py:791`。
2. **`degraded` 处理写错**：`enforce_exec` 已无 degraded 结果（降级 2026-10-21 废除），
   原稿「按 failed 记」与事件层 `outcome_events`（按成功类记）矛盾。改为镜像事件层口径。
3. **celery 投递路径拿不到 token/trigger**：`decision_payload` 无此字段，
   补两个纯字符串字段并经 `EnforceContext` 传递。
4. **timeline 对 `audit_logs` 不可直接按台过滤**（无 `switch_id` 列）、
   `detection_events` 按 `switch_id` 过滤无索引（840 万行）：
   收缩为「block_records 直查 + 审计经记录号批量关联 + 事件经新索引」，并加迁移 029。
5. **A4 反查禁止 N+1**：`operator_source`/`trigger` 改为按页批量一次查询；
   `related.event_id` 因关联是字符串 LIKE 而不可靠，首版去掉。

## 测试与验收

| 层 | 用例 |
|---|---|
| 单测（新 `tests/test_audit_actions.py`） | ① 成功下发写一条 `block.apply`，detail 形状齐全；② 失败下发写 `block.apply_failed`；③ **审计 flush 抛异常（SAVEPOINT 内）时阻断记录仍提交**、`audit_error` 有值——这条是本批最关键的回归钉；④ 同 request_id + 同 block_record 不重复写；⑤ `run_audit_purge` 0 行也写 `task_runs`、失败先 rollback；⑥ 前置拒绝（`firmware_not_tested`）不写审计；⑦ `decision_payload` 携带并还原 `request_id`/`trigger`（celery 路径不丢）；⑧ `degraded` 结果若出现记 `block.apply` 且 result=degraded（与事件层同口径） |
| 既有单测影响 | `test_enforce_service` / `test_isolate_watch` / `test_trap_probe` 均断言审计条数的地方需对齐新增的 `block.apply` 行；`test_dm` 的 `MigrationScriptTests` 若对 029 迁移有感（静态断言），同步 |
| HTTP 端点 | `scan_endpoint_names.py` 扫一遍 + 真发请求（curl 带 session token） |
| 前端 | 浏览器实测：审计页筛选/分页、阻断记录新列、时间线抽屉；与 D11/D17 同口径的契约自检（缺 `total` 字段分页不画） |
| 真机（`.27`，apply 已在跑） | 拔插一次 → 下一轮 `block.apply` 审计行出现（成功或失败都验）；故意造一次失败（如临时把固件串改错走 `firmware_not_tested` 造不出「失败」，改用拔掉 SSH 可达性模拟 `channel_failed`） |
| 回归 | `scripts/run-regression.sh all` 三态口径 OK；`dedup_check.py` 过 |

## 批次与顺序

1. **批次 1（纯后端语义）**：A1 + A2 + A3 + 单测 → 回归。**零前端、零表结构变更**，可独立上线。
   含 C1 的 operator 改写（`system:enforce`）与 `operator_source` 进审计 detail。
2. **批次 2（API + 前端 + 迁移）**：A4 + A5 + A6 + `sql/dm8/029_event_switch_index.sql`
   （`detection_events(switch_id, created_at)` 局部索引——唯一 DDL，不加列、不加表）
   → 端点扫描 + 浏览器验证。
   时间线入口按 C2 放台账详情抽屉。
3. **批次 3（文档）**：A7（V7 §8.8、AGENTS、CHANGELOG）随批次 1/2 各记一次。

预计代码量：后端 ~350 行（含单测）、前端 ~200 行。

## 已拍板（2026-11-23）

- **C1**：按推荐——`block_records.operator` 新行统一 `system:enforce`，
  触发链（`system:collect` / `system:isolate_watch`）写进审计 detail 的 `operator_source`；
  `block_records` **不建新列**；历史 12 条不回改。
- **C2**：按推荐——操作时间线放「台账 → 交换机详情抽屉」。
- 自动操作成功与失败均进审计；审计保留 180 天。

## 批次 1 执行结果（2026-11-23 12:02）

- 新增 `backend/netpulse/audit_actions.py`（SAVEPOINT 包裹的 `block.apply`/`block.apply_failed`、180 天 `run_audit_purge`）。
- `enforce_service.run_enforce` 接审计；`block_records.operator` 新行 `system:enforce`；
  `EnforceContext` / `decision_payload` 增 `request_id`/`trigger`；collect inline 与 celery 两条路径都带上。
- `isolate_watch` 恢复/升级审计补 `request_id`/`trigger`/`operator_source`，并新增
  `isolate.auto_restore_failed` / `isolate.auto_shutdown_failed`。
- `status_maintenance` 增 `audit_purge` 一步。
- 验证：新 `tests/test_audit_actions.py` 9 条；全量后端 **1771 用例 0 失败**；
  DM8 真库跑通 SAVEPOINT + 审计 INSERT（整体回滚不落库）与 `audit_purge`
  （`task_runs id=495721`，`deleted=0`、`cutoff=2026-05-27T04:02:50Z`）。
- V7 §8.8、AGENTS 新增 must、CHANGELOG 12:02:06。worker 与 maintenance-worker 已重启。
- **未做（批次 2）**：`audit-logs` 筛选分页、`block-records` 新列与筛选、`/api/v1/timeline`、
  迁移 029、前端三处、时间线抽屉。**未做（真机）**：`.27` 下一次真实阻断的 `block.apply` 行——
  当前 557 仍未释放，需等漂移/新设备才能自然产生。

## 批次 2 执行结果（2026-11-23 12:56）

- **`GET /audit-logs`**：`actor_kind`（`manual`/`system`/`cli`/`client`，非法 400）、`action`、
  `target_type`、`since`/`until`（UTC，格式错 400）服务端筛选；`limit` 默认 50 夹到 `[1,200]`；
  返回 `{items,total,limit,offset}`。前缀判据集中在 `audit_actions.actor_kind_of/actor_condition`，
  `username IS NULL` 归人工（SQL 与 Python 两处同口径，`test_timeline.py` 钉住）。
- **`GET /block-records`**：新增 `operator_kind` 过滤（非法 400）与
  `operator_kind`/`operator_source`/`trigger`/`related{snapshot_id,audit_id}` 四个字段。
  触发来源按 `target_type='block_record' AND target_id IN (...)` **批量**取最新一条审计；
  历史行 `operator` 即来源；`system:enforce` 无审计时 `operator_source=null`（不知道）。
- **`GET /api/v1/timeline`**：挂 `httpapi_protected.protected`（`test_asgi_smoke` 的
  B2-5 ratchet 一开始就抓到了写在 `httpapi.py` 的版本并报红，已迁走）。三类来源
  `block`/`audit`/`event`；审计经记录 id 关联；事件只取四类且带 `created_at` 下界；
  `AUDIT` 无 `switch_id` 列的限制与绕法写进模块 docstring。
- **迁移 029**：`CREATE INDEX ix_event_switch ON detection_events(switch_id, created_at)`，
  `test/apply_sql.py` 执行通过（`user_indexes` 1 行）。
- **前端**：审计页筛选（主体/动作/对象/起止时间）+ 分页（`total` 缺失整块不画）；
  阻断页新增操作者/触发来源/关联三列与主体筛选；台账行新增「时间线」按钮 + 抽屉
  （空态写「没有阻断相关记录，或审计超过 180 天」，不写「什么都没发生」）。
- **验证**：`tests/test_timeline.py` 13 例；`scan_endpoint_names.py` 无未解析名；
  `verify_batch2_api.py` 真发四个请求（含两条 400）；puppeteer 实测三处页面：
  审计 50 行 + 分页「共 3122 条」、阻断列齐全、`.27`（name=test）抽屉 20 条
  （首条 11-23 08:07 隔离 VLAN 3500）；全量回归 **1784 用例 0 失败 / SKIP 7**。
- 一处 404 是 `favicon.ico`，与本批无关。
- **仍未做（真机）**：`.27` 下一次真实阻断的 `block.apply` 行（557 未释放）；
  自动升级 shutdown 未上真机；环境里 `ENFORCE_MODE=apply` 待回 `off`。
