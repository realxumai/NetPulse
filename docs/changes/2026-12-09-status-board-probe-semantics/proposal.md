# 方案：状态看板探测语义与负载时效 · 2026-12-09

> 状态：待拍板。本文件回答「要改什么、为什么、备选与推荐」；结论回写 V7，进度只记在 `tasks.md`。

## 1. 现象

2026-12-09 08:31（本地）用户报告两件事：

1. 设备状态页显示 **16 台网络不可达**，但其中多台的「采样」列是绿色「新鲜」，「最后心跳」只有几秒到几十秒。看起来像「不可达」与「刚心跳」自相矛盾。
2. 这些不可达设备的 **CPU / 内存仍有数字**（不是「未采到」），但设备已经连不上。

## 2. 根因（代码与数据）

### 2.1 「不可达 + 新鲜」是两个正交维度，不是矛盾

| 维度 | 字段 | 含义 | 代码 |
|---|---|---|---|
| 状态 | `reach_state` | 最后一次探测的**结论**：SNMP `sysUpTime.0` 通 → `online`；ICMP 通而 SNMP 不通 → `snmp_down`；两者都不通 → `unreachable` | `status_service.reach_of()` |
| 新鲜度 | `freshness` | 这份结论**有多旧**：`age_sec > 阈值` 才 `stale`，否则 `fresh` | 同上；阈值由 `collect_health.freshness()` 下发 |
| 最后探测 | `observed_at` | 最后一次**探测尝试**的时刻；**失败也刷新** | `status_store.record_sample()` 每次写 `observed_at = now` |

所以「网络不可达 · 新鲜 · 37 秒前」= **37 秒前刚探过，结论是这台不通**。

实测（2026-12-09 08:31~08:40 本地）：全表 77 台，`fresh=77`；`unreachable` 13~14 台（采样期间在 16→14→13 波动）；不可达行 `age_sec` 17~163 秒，全部小于阈值 300 秒（2×P，P=150）。独立 `ping` 抽查：不可达的 `.50` / `.56` / `.27` 不通，在线的 `.60` / `.65` 通，与页面一致。

**误导点不在数据，在文案与颜色**：
- 「最后心跳」里的“心跳”通常指设备主动报活，这里是**我们发起的探测**；
- 采样列的 `fresh` 用了与「在线」相同的绿色（`.st-online`），会被读成“设备健康”。

### 2.2 CPU / 内存旧值无上限

负载读取条件（`collect_worker.poll_switch`）：

```
not probe and load_poll_enabled() and not fixture_mode
and terminal == "success"
and poll_seq % LOAD_POLL_EVERY == 0
```

设备不可达时 `terminal != "success"`，**永远走不到读负载**。`record_sample()` 收到 `load=None` 时按 V7 §26.6 的“这轮没试 → 保留上一次真读数”不动 `cpu_percent` / `mem_percent`（`status_store.py` 的 `if attempted:` 分支）。而库里**没有负载读数时间列**，页面无法判断这个数有多旧。

实测（截至 2026-12-09 08:40 本地）：

| 设备 | 页面状态 | 页面显示 | 最后一次真实 CPU 读数（5m 桶推断） |
|---|---|---|---|
| `3172 test` | 不可达 7 天 | CPU 4% / 内存 14% | 12-02 09:30 UTC，**159.2 小时前** |
| `2612` | 不可达 | CPU 6% / 内存 49% | 12-08 11:50 UTC，12.8 小时前 |
| `2804` | 不可达 | CPU 7% / 内存 49% | 12-08 06:45 UTC，17.9 小时前 |
| `2802` | 不可达 | CPU 7% / 内存 49% | 12-08 21:45 UTC，2.9 小时前 |

V7 §26.7 写的是“可能比最后心跳旧最多 `LOAD_POLL_EVERY` 轮（默认约 15 分钟）”——**只对在线且采集成功的设备成立**。设备一旦不可达或采集连续失败，旧值会无限期保留。这违反“不知道就写不知道”的文案纪律，是真缺陷。

**08:50 复核补充（状态会变，缺陷不变）**：`2612` 已恢复 `online`（探测 23 秒前），但它的 CPU/内存仍是 **13.0 小时前**的值——设备刚回来、负载还没轮到下一次读。所以“旧负载”不只发生在不可达时：**任何“很久没有成功读过负载”的设备都会命中**，页面必须按读数年龄判断，而不是只按当前状态判断。

## 3. P1：状态与新鲜度文案（定稿 A1）

### 3.1 改动

| 位置 | 现在 | 改为 |
|---|---|---|
| 列表列头 | `最后心跳` | `最后探测` |
| 列表列头 | `采样` | `数据新鲜度` |
| 详情抽屉 | `最后心跳` / `采样` | `最后探测` / `数据新鲜度` |
| 采样徽标颜色 | `fresh` 用 `.st-online`（绿） | 新增中性类 `.st-fresh`（灰），绿色只留给「在线」；`stale` 仍用中性琥珀，**颜色预算不变** |
| 汇总条 | `新鲜 N 台` 用绿色 | 同改中性色 |
| 表下说明 | 无 | 一行图例：**状态 = 最近一次探测的结论；数据新鲜度 = 这份结论有多旧。“网络不可达 · 新鲜”= 刚刚探测过，设备确实不通。** |
| 告警提示框 | “先看『采样』列与『最后心跳』” | “先看『数据新鲜度』列与『最后探测』” |

### 3.2 不做什么

- **不改** `reach_state` / `freshness` 的判定与阈值；
- **不改** `observed_at` 的写入语义（失败仍刷新）；
- **不合并**两列——拆维是 2026-11-04 的既定修复，合并会让「采集停了」重新盖掉「设备在不在线」。

### 3.3 备选与否决

| 备选 | 做法 | 否决理由 |
|---|---|---|
| A2 | A1 + 新鲜时也显示「37 秒前」 | 与「最后探测」列重复，且每行多一段噪声 |
| A3 | 只加图例/tooltip，不改列名与颜色 | 绿色仍会被读成健康；“心跳”一词仍然误导 |

## 4. P2：负载读数时间（定稿 B1）

### 4.1 数据模型

`switch_status` 增加一列（V7 §7.4 第 27 张表）：

| 列 | 类型 | 语义 |
|---|---|---|
| `load_observed_at` | `TIMESTAMP NULL` | **最近一次尝试读取负载的时刻**；`NULL` = 从未读过。不是“写入时间”，也不是 `updated_at`（后者每次探测都刷新，不能代表负载读数时间） |

迁移脚本 `sql/dm8/030_switch_status_load_observed_at.sql`：

```sql
ALTER TABLE switch_status ADD COLUMN load_observed_at TIMESTAMP;
COMMIT;

-- 回填：取该台 5m 桶中最后一次成功负载读数的桶起点（±5 分钟近似）
UPDATE switch_status s
   SET load_observed_at = (
       SELECT MAX(h.bucket_at)
         FROM switch_status_history h
        WHERE h.switch_id = s.switch_id
          AND h.granularity = '5m'
          AND (h.cpu_samples > 0 OR h.mem_samples > 0))
 WHERE s.load_observed_at IS NULL;
COMMIT;

SELECT COUNT(*) AS total,
       SUM(CASE WHEN load_observed_at IS NULL THEN 1 ELSE 0 END) AS unknown
  FROM switch_status;
```

回填边界：5m 桶只保留 7 天。`3172` 的最后一条桶正好在 7 天边界，**执行迁移时可能已被清掉**；回填不到就保持 `NULL`，界面显示“读数时间未知”，**不许拿 `updated_at` 冒充**。

**DM8 回退形态**（若相关子查询 `UPDATE` 不被接受）：脚本先只跑 `SELECT` 预演；失败不 `COMMIT`，改用：

```sql
MERGE INTO switch_status s
USING (SELECT switch_id, MAX(bucket_at) AS last_load
         FROM switch_status_history
        WHERE granularity = '5m'
          AND (cpu_samples > 0 OR mem_samples > 0)
        GROUP BY switch_id) h
ON (s.switch_id = h.switch_id AND s.load_observed_at IS NULL)
WHEN MATCHED THEN UPDATE SET s.load_observed_at = h.last_load;
COMMIT;
```

迁移后校验：

```sql
SELECT COUNT(*) AS total,
       SUM(CASE WHEN load_observed_at IS NULL THEN 1 ELSE 0 END) AS unknown,
       SUM(CASE WHEN load_observed_at IS NOT NULL THEN 1 ELSE 0 END) AS known
  FROM switch_status;
```

### 4.2 写入规则

| 本轮形状 | `cpu/mem` | `load_observed_at` | 页面 |
|---|---|---|---|
| 没轮到读负载 / 设备不可达（`load=None`） | **不动** | **不动** | 显示旧值 + 旧值的年龄 |
| 读了，读到至少一个值 | 写值 | 写 `now` | 显示值 + 年龄 |
| 读了，两个都没读到 | 写 `NULL` | 写 `now` | 「未采到」（tooltip 给尝试时间） |
| 未配置凭证（`record_unconfigured`） | 清 `NULL` | 清 `NULL` | 「未采到」 |

**关键退化防线**：`load=None` 时连 `load_observed_at` 也不能动，否则“这轮没轮到”会把年龄刷新成现在，等于把旧值伪装成新值。单测必须钉住。

### 4.3 读侧接口

`status_service._row()` 增加：

- `load_observed_at`（ISO，UTC + `Z`）；
- `load_age_sec`（`None` = 从未读过；计算时用 `_aware` / `_naive` 归一到 UTC，并 `max(0, …)`，时钟回拨不出现负数）；
- `load_stale`（服务端算，`load_age_sec > load_stale_after_sec`；**时间戳为 `NULL` 时是 `None`，不是 `True`**——“从未读过”不等于“超龄”）；
- `summary.load_stale_after_sec = 2 × LOAD_POLL_EVERY × P`（当前 2×10×150 = 3000 秒，约 50 分钟；**不写死 15 分钟**——V7 那个 15 是按 P=90 算的，本机 P=150）。

### 4.4 前端显示

| 条件 | CPU / 内存单元格 |
|---|---|
| `load_enabled = false` | 「未启用」 |
| 值为 `NULL` | 「未采到」；tooltip 写“最近一次尝试：…”或“从未读取” |
| 值非空且未超龄、设备在线 | `6%` |
| 值非空且（`load_stale` 或 `reach_state != online`） | `6%（12.8 小时前）`，中性/灰；tooltip 写“最后读数 <绝对时间>，不是当前值” |
| 抽屉 | 增加 `CPU` / `内存` / `最后读数` 三项（当前抽屉没有负载值）；规则同上，`最后读数` 显示绝对时间 + 年龄 |

排序：`statusSortValue()` 对 `cpu_percent` / `mem_percent` 在 `load_stale` 时返回 `null`，与「未采到 / 未启用」同向沉底（两个方向都不许翻到第一屏）。

**滚动兼容（必须）**：静态文件改了立即生效、后端要重启才换代码，“新前端 + 旧后端”是真实会出现的状态。旧接口没有 `load_observed_at` / `load_age_sec` / `load_stale` 时，前端必须退回当前行为（只显示值或「未采到」，不加年龄、不沉底、不报错）；D17 契约自检**不许**把新键列为必需项。

## 5. 已否决的负载备选

| 备选 | 做法 | 否决理由 |
|---|---|---|
| B2 | 门控失败时直接把 `cpu/mem` 写 `NULL` | 丢掉最后一次已知值；一次抖动就空白，恢复后要等最多 N 轮才再有读数——正是 §26.6 要避免的闪烁 |
| B3 | 仅前端：设备不可达时隐藏数字 | 无 DDL、可止血，但无法回答“最后一次读数是什么时候”；作为 B1 被卡住时的退路 |

## 6. 影响面

| 类别 | 内容 |
|---|---|
| 数据库 | `sql/dm8/030_switch_status_load_observed_at.sql`；V7 §7.4 第 27 张表**两处都要改**：模型代码块（`class SwitchStatusModel`，约 4077 行）与 SQL DDL 块（`CREATE TABLE switch_status`，约 4630 行） |
| 后端 | `models.SwitchStatusModel`、`status_store.record_sample()` / `record_unconfigured()`、`status_service._row()` / `list_status()` summary |
| 前端 | `index.html`（列头、图例、抽屉、CPU/内存单元格）、`app.js`（`loadText` / `memText` / `loadTitle` / `statusSortValue` / 汇总色 / 告警文案）、`app.css`（`.st-fresh`） |
| 文档 | V7 §26.3 / §26.6 / §26.7 / §26.8；`AGENTS.md` 设备状态页段；`CHANGELOG.md`；本包（逐处见下表） |

**跨文档落点**：

| 文件 | 位置 | 改什么 |
|---|---|---|
| V7 | §7.4 模型块（约 4077 行）与 SQL 块（约 4630 行） | 增加 `load_observed_at` |
| V7 | §26.3（约 9315 行） | 「最后心跳」→「最后探测」 |
| V7 | §26.6（约 9387 行） | **撤销**“不给最后一次读数时间，库里没有它”，改为写 `load_observed_at` 并写明撤销理由 |
| V7 | §26.7 列表列（约 9439 行）与 CPU/内存段（约 9442 行） | 列名改名；负载补读数年龄；把“最多 15 分钟”改为按当前 `LOAD_POLL_EVERY × P` 现算；fresh 改中性色、stale 仍琥珀 |
| V7 | §30 历史更正段（约 9264 行） | **不改写**（历史记录）；只在 §26.7 注明“2026-12-09 起该列更名为『最后探测』” |
| AGENTS.md | 第 47 行设备状态页段 | 列名改名；“10 轮 ≈ 15 分钟”改为“按当前 P 换算” |
| AGENTS.md | 第 244 行负载两列段 | 增加“旧值必须带读数年龄；超龄沉底” |
| RUNBOOK.md | — | 不改（无相关列名；迁移步骤按 §6 既有维护口径） |
| CHANGELOG.md | 顶部 2026-12 | **显式写“撤销 V7 §26.6 ‘不给最后一次读数时间’的理由”**（AGENTS 要求） |
| unit | **改 model 后 7 个 unit 全重启**（AGENTS 2026-11-20）：api / worker / enforce-worker / maintenance-worker / beat / ops-worker / trap-listener |
| 设备 | 无：不新增 SNMP 读、不连 SSH、不下发命令 |

**执行顺序**：迁移 030 → 后端代码 → 前端静态文件 → 重启 7 个 unit → 验收。代码先于迁移会写不存在的列，必须按这个顺序。

**迁移执行约定**（与 `sql/dm8` 既有脚本一致）：脚本保存为 UTF-8，但交给 `disql` 前必须转成 GBK（预扫描按 GBK，UTF-8 标点会把换行吃进注释）；容器内解释器在 `/opt/dmdbms/bin/disql`。按 RUNBOOK §5.6 / §6「维护（改库 / 改 schema / 批量写）」停 `netpulse-beat`、`netpulse-worker`、`netpulse-maintenance-worker`，迁移完先起 worker，再起 beat 与 maintenance。**若担心在跑轮被砍**，先按 RUNBOOK §3.4 的“安全停”顺序：先 `stop netpulse-beat` 止住投新轮，等当前轮结算完成，再停 worker / maintenance。

**工时估算**（agent 执行，不含人工窗口等待）：T1 迁移与校验 0.5 天；T2/T3 写读侧与单测 1 天；T4/T5 前端 1 天；T6 文档 0.5 天；T7/T8 回归与上线验收 1 天；合计约 4 个工作日。人工决策/迁移窗口另计。

## 7. 风险与回滚

| 风险 | 处置 |
|---|---|
| `ALTER TABLE switch_status` 在采集运行中短暂阻塞 `record_sample` | 按 RUNBOOK §6 停 `netpulse-beat` / `netpulse-worker` / `netpulse-maintenance-worker`，迁移完先起 worker，再起 beat 与 maintenance |
| `disql` 读 UTF-8 脚本把中文标点吃进注释 | 按 `sql/dm8` 既有约定，迁移前转 GBK；容器内 `disql` 在 `/opt/dmdbms/bin/disql` |
| DM8 不支持相关子查询 UPDATE | 迁移脚本先 `SELECT` 预演；失败不 `COMMIT`，改用 `MERGE INTO switch_status ... USING (...)` 形态 |
| 新代码先上、迁移没跑 | 接口/worker 写入报错；执行顺序与 T1/T2 门禁钉住 |
| 迁移重跑 | `ALTER TABLE` 不可重复执行；脚本只跑一次，T1 先查列是否存在。回填 `UPDATE ... WHERE load_observed_at IS NULL` 可重复执行 |
| `ALTER TABLE` 期间 api 读 `switch_status` | 表仅 77 行，阻塞窗口极短；仍按 RUNBOOK §6 停采集三件套，api 可不停 |
| `load=None` 刷新了时间戳 | 单测 `test_load_not_attempted_keeps_timestamp` 钉住；评审时重点看 |
| 颜色改动影响可读性 | `.st-fresh` 用既有中性色变量，不新增高饱和色；验收时看 4K/125% 与窄屏 |
| 回填时间只是 ±5 分钟近似 | 文案写“约”，不写成精确秒；回填不到的显示“未知” |

**回滚**：代码回滚后旧代码忽略新列，功能恢复原状；`load_observed_at` 列保留不删（删列会丢回填结果，且非必要）。前端静态文件回滚即刻生效。

## 8. 验收判据

1. `3172 test`：CPU/内存显示为 `4%（159 小时前）` 一类形态（或“未采到”），**不再出现裸数字**；设备不可达时 tooltip 明确“不是当前值”。
2. 所有 `reach_state != online` 的行：CPU/内存要么带读数年龄，要么是“未采到”；`load_stale` 的行在排序中沉底。
3. 状态列「网络不可达」+ 数据新鲜度「新鲜」同时出现时，表下图例能让读者得出“刚刚探测过、设备确实不通”。
4. 后端单测：`tests.test_status_split` + 新增 `record_sample` 时间戳用例全绿；不连设备、不连达梦。
5. 前端夹具：`node test/2026-10-30-status-list/test_status_list.js` 全绿（新增“不可达 + 新鲜”“负载超龄”用例）。
6. 文档回归：`python3 scripts/check-docs.py` 与 `--self-test` 都退出 0；`grep -rn "最后心跳"` 在现行代码与 V7 现行章节中为 0（历史 §30 段与 changelog 归档除外）。
7. 迁移校验：`SELECT` 计数与界面一致；3172 的 `load_observed_at` 若回填成功应约为 12-02 09:30 UTC（±5 分钟）。
8. 采集面：本轮改动前后 `collect_snmp` 的轮次、`unreachable` 判定、SNMP 包量无变化（只看不写）。

## 9. 决策记录

| 编号 | 决策 | 结论 | 依据 |
|---|---|---|---|
| D1 | P1 选型 | **A1** | 2026-12-09 用户指示按推荐 |
| D2 | P2 选型 | **B1** | 同上 |
| D3 | 负载超龄阈值 | **2 × LOAD_POLL_EVERY × P，现算，不写死** | 本机 P=150 时约 50 分钟；V7 的 15 分钟是 P=90 口径 |
| D4 | 超龄值排序 | **沉底**（与未采到同向） | 列回答“当前负载”，旧值不是当前值 |
| D5 | 历史回填 | **接受 ±5 分钟近似；回填不到留 NULL** | 5m 桶只留 7 天，3172 在边界 |
| D6 | `3172 test` 长期不可达 | **待定**（人工停采/停用） | 人工操作，不阻塞代码；见 tasks 决策门 |