# N1 执行记录（2026-10-27）

对应计划：`NetPulse 开发进度评估与后续计划 2026-10-27.md` §N1。
本文只记**实际做了什么、拿回了什么数**，不复述计划。

---

## 一、各项结果

| 项 | 状态 | 结论 |
|---|---|---|
| N1-1 新鲜采集 | **完成** | 74 成功 / 3 失败；**本轮新增 `mac_flap` = 0** |
| N1-2 清策略脏数据 | **完成** | 5 条 → 2 条；乱码 0；同端口重复 0 |
| N1-3 真机 dry_run | **阻塞** | 依赖 D10 试点范围；已交付候选清单 |
| N1-4 离线解除卡 | **完成** | 阻断记录展开行给出 IP + 恢复命令 + 不可 save 提示 |
| N1-5 静默失效横幅 | **完成** | 新接口 `/api/v1/collect/freshness` + 页头横幅 |

单测：**605 项全绿**（改动后实跑 11.6 秒）。

---

## 二、N1-1：这一轮采集真正说明了什么

### 采集结果

`round_id=manual-20261027T023515203327`，77 台，耗时 97 秒，`task_run=725`。

- 成功 **74**，失败 **3**：`2797`(241.51|17-2#_BZJ3)、`2813`(241.61|17-2#_BZJ)、`2878`(241.179|XH212)
- 三台失败原因一致：`partial_walk`，私有 L2MAM 表 `1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4`
  单包超过 15 秒未返回（2878 的 OID 空间是 `56813`，同一类超时）

### ★ 验收口径要改：「flap 下降」是个错误的指标

计划里写「`mac_flap` 是否从 581 显著下降」。**这条做不到，也不该按它验收**：
`detection_events` 是**追加表**，历史事件永远不会减少。实测 `flap_total` 35130 → 35130，
一条没动，但这**不代表没修好**。

正确的口径是**本轮新增**：

| | 本轮新增 |
|---|---|
| `mac_flap` | **0** |
| `unauthorized` | 230 |
| `uplink_only` | 138 |
| `collect_stale` | 77 |
| `skipped_protected` | 56 |
| `no_policy` | 26 |
| `skipped_cascade` | 10 |
| `offline` | 6 |

**新增 `mac_flap` = 0 才是「2797 标 uplink 让 flap 停掉」的证据。**

⚠ 但这条证据是**弱的**：2797 本轮采集失败，它的 FDB 是 18 小时前的旧数据。
真正让 flap 归零的可能只是「这一轮没采到它」。**2797 采成功之后必须再确认一次。**

### 白名单定位率

| | 评估时(10-27 03:00) | 本轮之后 |
|---|---|---|
| 已定位 | 658 | **671** |
| 未定位 | 253 | **240** |
| 占比 | 72.2% | **73.6%** |

上升 13 条，方向对，但**幅度很小**——说明「定位不到」不是靠多跑一轮就能解决的，
主要还是设备没接入（见下）。

### `ledger_located` 从 817 掉到 780（-37）——**这是预期行为，不是回归**

原因在 `settlement.py` 的「自愈」段（221-253 行）：位置指向**不可能是终端口**的口
（上联/下联/管理/干道）时，把 `current_switch_id` 抹掉。

2797 的 `GigabitEthernet0/0/23` 在 10-27 02:44 被标成 `uplink`，压在它上面的 MAC
这一轮就被自愈清空了 → 正好 37 条。**这说明修正真的生效了**，只是它体现在
`ledger_located` 而不是 `mac_flap` 上。

### ★ 138 条 `uplink_only` 事件：连是哪台都查不到

实测：这 138 条的 `switch_id` 全为 `NULL`、`port_role` 全为 `NULL`、`detail` 全为空。

也就是说——**运维看到一条「某设备在某上联口上、无法定位」，但不知道该去哪台设备上找。**
这不是「缺口」，这是这条告警本身没有可操作性。要补的最小信息是「至少哪台交换机看到过它」
（sightings 里本来有 `switch_id`，`terminal_places` 滤掉后没往外传）。

---

## 三、复算影响面：新鲜数据下风险**上升**了

来源：`recompute_blast_radius.py`，输入为本轮 230 条 `unauthorized`。

| 情景 | 结果 |
|---|---|
| **A：现有策略全启用**（2 条，均 `port` 级） | 下发 **0** 个（覆盖口本轮无事件） |
| **B：再加每台一条 `switch` 级 shutdown** | 下发 **25 个口 / 15 台** |

评估时的旧口径是 **11 个口 / 8 台**。新鲜数据下变成 **25 / 15**，**翻了一倍多**。

> 这正是评估里写「该值必须在新鲜采集之后重算」的原因——用旧快照会低估一半。

### ★ 候选里有 `3172`（名为 `test`）

`id=3172 / name=test / 192.127.241.27 / S5735S-S48T4X-A / snmp_l2mam`，
`admission_exempt=0`，本轮候选命中 `GigabitEthernet0/0/1`。

**这台就是评估里点名「不要拿它试点」的写实验机。** 现在它和真实接入交换机一样在候选里，
试点前必须先 `admission_exempt=1` 或显式排除。**未处理就开 apply，第一轮会关一台实验机。**

---

## 四、N1-2：策略清理做了什么、损失了什么

清理前 5 条、清理后 2 条：

```
197  演练-319-5      port 319:5   shutdown  enabled=0   ← 保留（最早）
229  演练-111-13     port 111:13  shutdown  enabled=0   ← 保留（关联真实阻断），原名 ??????-111-13
198/199/220                                                   ← 已删
```

删掉的三条依据：
- 198/199 与 197 同指 `319:5`、同名、`created_at` 只差 2 分钟；
- 三条对应的 `block_records` (64/65/66) 打的是**同一个伪造 MAC `02:00:00:00:00:01`**
  ——同一场演练连点三下，不是三次不同演练；
- 220 同指 `319:5`，名称在库里就是字面 `??-319-5`。

**有损之处**：`block_records.policy_id` 外键是 `SET NULL`，所以 65/66 的 `policy_id` 变空
（记录本身、MAC、端口、命令、结果都还在）。备份在
`block_policies_backup.json` / `block_records_backup.json`，ID 可直接 INSERT 回滚。

### ★ 发现：策略名称在设计上不可改

`policies.UPDATABLE_FIELDS = ("action", "max_consecutive_false")` —— **没有 `name`**。

所以「名称被 GBK 通道写坏」在现有接口下**无解**，改名只能一次性写库。我这次写了 SQL 并补了
两条 `audit_logs`（`policy.cleanup` / `policy.rename`）说明原因与备份路径。

这需要拍板：要么接受「建错名 = 只能删了重建」，要么把 `name` 加进可改字段。

`scope_key` 5 条仍全为 `NULL`（D12 未拍板），**唯一约束依然形同虚设**。

---

## 五、N1-4 / N1-5 的实现要点

### 离线解除卡（N1-4）

`block_records.py` 新增 `_recovery(record)`：**纯静态拼装**，不连设备。

命令形状（`shutdown` 动作）：
```
system-view
interface GigabitEthernet0/0/9
undo shutdown
quit
quit
```

**不带 `save`**，且 `note` 里再强调一遍——依据 `enforce_exec.py:38`
「不 save、不 write memory、设备重启后端口必须自动恢复」。卡片若让人顺手 save，
就把唯一兜底手段固化成故障了。

同时给列表补了 `switch_ip`（`outerjoin Switch.ip_address`）：**恢复的第一步是 SSH 到那台设备**，
原来只给了 `switch_name`。

### 静默失效横幅（N1-5）

新增只读接口 `GET /api/v1/collect/freshness` → `collect_health.freshness()`。

**为什么不能用 `collect_stale` 事件代替**：那个判断只在**跑采集的时候**执行，
采集真停了它自己永远不会被触发。实测：停了 18 小时，库里 `collect_stale` 一条都没新增。
横幅换了个方向问同一个问题——「距上次成功采集多久」，与有没有人在跑无关。

实测返回（P=**90 秒**，不是默认 60）：
```json
{"period_sec":90,"threshold_sec":180,"last_collect_at":"2026-10-27T02:35:15Z",
 "age_sec":452,"stale":true,"stale_count":77,"active_count":77}
```

### ★ 顺带发现：P=90 秒，但一轮采集要 97 秒

本轮实测 97 秒 > 90 秒周期。若 beat 按时触发，每轮都会被 `round_busy` 挡掉一半，
实际周期变成 97 秒+，而 `offline_miss_rounds = ceil(aging/P)+1` 仍按 90 秒推算
——**离线判定与实际轮次脱节**（当前方向是偏晚，安全；但 beat 真跑起来要复核）。

---

## 六、★ 重启把服务搞挂了，已修复脚本

`scripts/netpulse.ps1 restart` 实测**只停不起**：

```
Start-Process : 已添加项。字典中的关键字:"HTTPS_PROXY"所添加的关键字:"https_proxy"
```

根因：Windows 环境变量名不区分大小写，而 PS 5.1 的 `Start-Process` 组装环境块时用
区分大小写的字典。本机同时存在 `HTTP_PROXY`/`HTTPS_PROXY` 与 `http_proxy`/`https_proxy`
（代理工具写的），于是抛异常——**而且是在旧进程已经停掉之后**，`restart` 变成服务中断。

已修（`Start-Service` 里）：启动前删掉小写版的 `http_proxy/https_proxy/no_proxy/all_proxy`，
并给 `Start-Process` 包了 `try/catch`，失败时明确写「旧进程已经停了，服务当前不可用」。

⚠ **服务当前是由本次会话的后台任务托管的**（PID 随会话结束会消失）。
在任意普通 PowerShell 窗口执行 `.\scripts\netpulse.ps1 restart` 即可恢复常驻。

---

## 七、留给下一步的

1. **2797 / 2813 / 2878 连续 `partial_walk` 要查**——不是偶发，三台都是私有 L2MAM 超时。
   2797 是「标 uplink 是否让 flap 停掉」的验证对象，它采不到等于这条验收悬着。
2. **3172(`test`) 必须在试点前排除**。
3. **138 条 `uplink_only` 要把 `switch_id` 带出来**，否则告警不可操作。
4. **P=90s vs 单轮 97s** 要么调大周期，要么压采集耗时。
5. D10（试点台）/ D11（策略重建方式）/ D12（`scope_key`）/ D13（白名单 240 条）仍未拍板。

---

## 八、文件

| 文件 | 内容 |
|---|---|
| `run_collect_once.py` | 跑一轮采集 + 前后对照 |
| `recompute_blast_radius.py` | 用本轮事件重算影响面（A/B 两情景） |
| `export_dry_run_list.py` | 导出候选下发清单（N1-3 输入） |
| `clean_policies.py` | 策略清理，含审计写入 |
| `block_policies_backup.json` | 清理前 5 条策略全量 |
| `block_records_backup.json` | 清理前 4 条阻断记录全量 |
| `dry_run_candidate_list.json` / `.csv` | 25 个候选口 |
