# 告警页字段链路补全（2026-11-24 计划）

## 这个目录是什么

`告警页字段链路补全修改计划 2026-11-24.md` 是**执行计划，不是规格**；与本仓库其他
`test/` 产物一样随时可删。判据与结论以 V7 与 `CHANGELOG.md` 为准；执行中发现的新事实
回写 V7，不回写这份计划。

## 清理条件

P1-P4 全部验收完成、结论回写 V7 与 CHANGELOG 之后，本目录只留 jsdom 验收脚本与
真机取证数据；计划正文可删。执行期间不要删。

## 状态

- 2026-11-24 计划制定，未开始执行。批次顺序 P1 → P2 → P3 → P4，P2 必须先于 P3 上线。
- 2026-11-24 09:36 复核完成，修订 6 处（详见主文档末尾「复核记录」）：
  最重的三条——P2 生产路径只有 `persist_switch`（`persist_round` 已无生产调用）；
  P4 原方案会与全局 `.stale-banner` 叠红且拉取逻辑多余，已缩小为两条展示规则；
  `enforce_skipped` 中文不写死原因码。
- **2026-11-24 10:0x 四批全部落地**（代码 + 测试 + CHANGELOG + V7 + AGENTS）。
  验收脚本两个都在本目录：`verify_events_api.py`（12 项 ASGI 断言全 PASS）、
  `render.mjs`（22 项 jsdom 断言全 PASS）。
- **V7 落点修正**：计划里 P4 写的 §26.8 实际是状态页的「告警提示框」（§26.8.1 专指设备
  状态页），告警页空态规范与字段契约一起落在 **§8.7**（列表页规范）。P2 落 §27.4。

## 待做（重启 —— 受管 shell 做不了，需宿主机执行）

- P1 改 api → `sudo systemctl restart netpulse-api`（建议 `--no-block` + 轮询
  `ActiveEnterTimestamp`）；P2 改 `collect_store` → `sudo systemctl restart netpulse-worker`
  （**只重启 api 无效**，温关机最长约 7 分钟）。
- **2026-11-24 10:04 实测**：受管 shell 里 `systemctl restart --no-block netpulse-api` 报
  `Method call timed out` 且 `ActiveEnterTimestamp` 未变（进程没换）；随后 `stop` 报
  `Connection timed out`。按纪律停手，未再重试。三个 unit 保持 `active`，服务未中断。
- 未重启期间的界面表现（预期，不是 bug）：前端已是新代码 → 交换机列对旧后端响应
  （没有 `switch_name`）显示 `#id`；`offline` 行位置仍为空。
- 生效判据：`ActiveEnterTimestamp` 晚于 `services.py`（09:47:46）/ `collect_store.py`
  （09:50:03）的 mtime；接口侧可看 `/api/v1/events` 首行是否含 `switch_name`。

## 第五批（2026-11-24 11:0x）：默认只看可定位告警

**起因**：重启后用户反馈「新列出来了但数据都是 -，还是看不出告警来自哪台交换机哪个口」。

**归因（只读实测，脚本 `diagnose_missing_location.py` / `diagnose_detail.py`）**：

- 不是字段链路问题，后端已生效（api/worker 10:51:05 重启 > mtime 09:47），有位置的行
  解名完全正常（`sw=818 → 8.2|Router / 192.127.8.2`）。
- 真因是**信噪比 26:1**：近 6h 无位置 31594 / 有位置 1229；近 24h 131527 行里只有
  4857 行（3.7%）带 `switch_id`。
- 96% 是 `uplink_only`（MAC 只在本机非终端口可见，物理上没有接入端口，
  `settlement.py:219-230` 的 `place is None` 分支）——**设计如此，不是丢数据**。
- **顺手发现的量级异常**（未处理，见下）：`uplink_only` 63083 行 + `unauthorized`
  63083 行，只有 228 个不同 MAC（平均 276 次/个），同批双写；去重键含 `switch_id`
  导致同一 MAC 在 ~12 台上各写一条/小时 ⇒ ≈20 万行/天，表已 855 万行。
- `ip_address` 24h 内 0 条（只有 `ip_mac_conflict` 写它，这类事件没发生），IP 列全空是预期。

**落地**：`page_events(located=)` + 端点 `located=1|0`；界面默认 `located=1`、
「含未能定位」开关、两个成因码翻中文、位置列印「仅上联可见」而非「—」、空态指出路口。

**验收**：`test_list_paging.EventLocatedFilterTests` 4 例；`verify_events_api.py` 15 项
（新增 located 三态）；`render.mjs` 34 项（新增请求 URL 带 `located=1`、勾选后不带）。
真库实测默认档 4870 条（每条带交换机名 + 端口），未定位档 127070 条。

**未做（需拍板）**：去重键去掉 `switch_id` / 不再双写、给 `uplink_only` 补「在哪些
交换机被看到」的证据、虚拟化 MAC（`00:50:56` / `fe:fc:fe`）免告警。这三项都改写入侧，
历史行无法回填。

## 噪声治理方案（2026-11-24 11:3x）

方案文档：`告警噪声治理方案 2026-11-24.md`。**未开始实施——2026-11-24 内部评审决定
「先不动，等评审通过」，但已确认范围 = P1+P2+P3（含 TTL 拉长），代码未改。**

补充实测（决定方案的关键三条）：

- **去重本身是生效的**（Redis 里 6424 把键、TTL 正常），但键按台分片：单 MAC 当前 1 小时
  **92 把键 = 46 台 × 2 侧**，24h 最高 **986 行**。所以「每轮写一条」的判断是错的，
  实际是「每台每小时一条」。
- **152 / 295 个 MAC 在台账里有真实接入位置**（如 `00:12:31:b2:c6:f0 → sw=320 /
  GigabitEthernet0/0/18`）——它们在别的台上联口被看到是二层正常传播，不是未授权。
- **白名单不是 bug**：近 10 分钟事件命中全局有效白名单的 **0 个**；24h 里那 63 个是
  白名单加上之前的历史行。
- 方案据此推翻 V7（约 9616 行）「非终端事件不能塌成一把键」的旧理由：被吞掉的行与被保留
  的行**逐字段相同**，且键里的台号**从未落库**，保住的不是信息而是 46 份副本。

> 以上两节（第五批、噪声治理方案）的数字是**当时各自时刻的实测**，属历史留痕。
> 2026-11-24 14:30 三次复核已把它们统一到同一快照，见下节。

## 三次复核 + 开发计划（2026-11-24 14:30）

**用户要求**：复核治理方案 → 遇问题修复 → 回归 → 形成可执行的开发计划落盘。
**结果**：方案修订 12 处、回归实跑通过、**产品代码一行未动**、新增可执行开发计划。

- 修订后的方案：`告警噪声治理方案 2026-11-24.md`（§九 有完整三次复核记录）。
- **新交付**：`告警噪声治理开发计划 2026-11-24.md` —— step-by-step 实施卡，
  每步精确到文件/函数/行号/改法/测试/验收/重启/回退/文档回写，带勾选框。
- **只读核验脚本**：`verify_noise_plan.py`（统一快照，达梦用两次 COUNT + `CASE`，
  `CASE` 回字符串 `'0'`，判断要 `int()`）。

**统一快照（14:30，唯一验收基线）**：24h 总 **130115** / 有位置 **4794** /
无位置 **125321**；`uplink_only` 62475 + 无位置 `unauthorized` 62475 + 无位置
`offline` 371；`multi_port_same_switch` **0 行**；Redis 7308 键 / 462 个
(source,mac)，平均 **15.8 台**、最大 **47 台**；P3 目标 84 个 MAC 对应
**17323 行 = 27.7%**。

**12 处修订中最重的四条**：
1. 数字口径混用（三次测量 131527/126166/121309 打架）→ 统一快照。
2. **P3 量级高估一倍**：把 MAC 数比例（37%）当行数降幅（27.7%），
   「降约一半」→「降约 28%」，目标 ~572 → ~0.55 千。
3. **P3 影响面漏判**：`persist_decision_events` 有 **4 处生产调用 + 1 处单测**
   （1207/1888/1917/celery_app:823/test_collect_wave:168），改为
   **显式开关默认关、只 1888 传 True**。
4. **§八 P3 判据不可执行**：「在上联口那台的新行消失」——无位置行没有
   `switch_id`；改成「`uplink_only` 新行消失 + 接入位置那台有位置行仍在」。

**另补**：P1 的 `filter_events` 要改 3 处（不止 pipeline）、`ttl_sec` 显式覆盖
分支零调用方须补单测、V7 §27.4 还有两句会被推翻、P3 代码 `located.get()`
真值判断 bug、**P1 回退要精确删 `:0:` 新键**（TTL 21600 会继续挡 6 小时）。

**回归（实跑 7m15s）**：后端 `ran=1815 failures=0 errors=0`（排除 151 条在线连库例）、
前端 **OK 19 / SKIP 7 / FAIL 0**。

**状态**：治理方案 P1/P2/P3 **仍未实施**，等评审通过后按开发计划 §4 顺序执行。
重启需宿主机（受管 shell 两次 `Connection timed out`，按纪律停手）。

## 实施记录

### P1 已落地（2026-11-24 15:04）

- `event_dedupe.py`：新增 `_terms()` 统一「有无位置」判据 + `TTL_UNLOCATED_SEC=21600`
  + `UNLOCATED_SLOT=0`；`key_for` 签名不变、改为转调；`_iter_keys` yield `(index,key,ttl)`；
  `filter_events` 的 `ttl_sec` 改 `int | None = None`（三处 ①pipeline ②zip 解包 ③claims 一并改）。
  `release()` 未动。
- `tests/test_write_amp.py`：翻转 `test_non_terminal_event_uses_polling_switch_and_reason`
  → `test_non_terminal_event_ignores_polling_switch`（两个台号期望同一把 `:0:` 键）；
  新增 reason 分键、TTL 双档（3600 vs 21600）、decision 侧塌 `:0:`、`ttl_sec=60` 全覆盖 4 条。
  模块 docstring 第 6 行同步。
- 回归实跑（6m23s）：后端 `ran=1819 failures=0 errors=0`（基线 1815 + 新增 4 例），
  前端 **OK 19 / SKIP 7 / FAIL 0**。
- 文档：V7 §27.4 三处回写 + 新「2026-11-24 翻转」段（含代价与回退形状）；
  `CHANGELOG.md` 15:04:07 一条。
- **未做**：重启 worker（需宿主机）、6 小时观察、真库行数与 TTL 双档核对。

**重启后的验收（P1）**：

```bash
# 生效判据：晚于 event_dedupe.py mtime
systemctl show -p ActiveEnterTimestamp --value netpulse-worker
# Redis 抽查：同一 (MAC, 原因) 每侧只有 1 把 :0: 键；无位置 TTL≈21600、有位置≈3600
redis-cli --scan --pattern 'netpulse:evt:unauth:*:0:*' | head
```

**安全绳**：`located=1` 的 24h 计数不许低于 **4794**（掉下去 = 误杀，立即回退）。
**回退**：revert 本步 commit + 重启 worker + **按形状精确删 `:0:` 键**
（`^netpulse:evt:unauth:(settle|decision):0:`），禁止全量 `DEL`。

### P2 已落地（2026-11-24 15:34）

- `collect_store.py`：新增 `UNPLACED_REASONS`（P2/P3 共用一份）；`persist_switch`（唯一生产路径）
  与 `persist_round`（整轮版，无生产调用，防复用）两个事件循环都加跳过。
  **判据比计划多一个条件**：`event_type == "unauthorized"`——`mac_flap` 现在不带 `reason`，
  但那是 `settlement` 的实现细节；少这一个条件，将来 `mac_flap` 带上 `reason` 就会静默
  丢掉抖动告警（写测试时真被咬到一次，见 `test_mac_flap_is_still_written` 第二个用例）。
- `tests/test_noise_settle_side.py`（7 例）：两类不落库 / 有位置照落 / `mac_flap` 照落 /
  输入未被裁剪 / 判据串与 `settlement` 一致。
- 回归实跑：后端 `ran=1826 failures=0 errors=0`，前端 **OK 19 / SKIP 7 / FAIL 0**。

### P3 已落地（2026-11-24 15:36）

- `persist_decision_events` 加 `suppress_located_unplaced=False`（默认关），返回写库条数
  （原来是 `len(events)`——抑制后两者不再相等，返回值必须如实）。批量只读查一次台账，
  判据用 `in located_macs` 集合。`collect_worker` 周期采集主路径传 `True`，其余 3 处未动。
- `tests/test_noise_decision_side.py`（10 例，假 session 不连库）：默认关全落 / 有位置跳过 /
  台账没有照落 / `switch_id=0` 也不漏判 / 有位置 `unauthorized` 照落 /
  其他类型一律不过滤 / `outcome_events` 形态不受影响 / 无可查时不发查询。
- **未做（上线前必须做）**：达梦 `FOR UPDATE` 与新增无锁 `select` 同事务不阻塞——
  这需要在**测试库**跑，不能在生产的 `device_ledger` 上持有 `FOR UPDATE`（会与采集
  自己的 `ledger_rows_locked` 抢锁，可能把采集打成 `LedgerRace`）。

> **2026-11-24 15:59 已确认**：用户确认本库即开发测试环境，直接在本库跑
> `probe_p3_lock.py`。`switch_id=2822` 40 行样本：① 同事务 `ledger_rows_locked`
> （FOR UPDATE）之后跑 P3 那条 `select` → 21 ms 返回 40 个有位置 MAC；② 另一会话
> 持锁期间普通读 → 33 ms 返回。**两种形态均不阻塞**（阈值 2 s），达梦默认读已提交、
> 普通 SELECT 不加锁读。P3 的上线前置条件清空。

### 与计划的三处偏差（必须知道）

1. **P2/P3 没有单独 commit**。`collect_store.py` 里还压着上一批（告警页四批）的未提交改动，
   `git add` 是整文件粒度，任何提交都会把两者绑死；P1 那笔（`8a6d6c0`）是干净的。
   要拆的话先决定上一批怎么提交。
2. **三步无法分次上线**：P3 的开关是代码里写死 `True`（计划就是这么定的），没有环境变量，
   所以 worker 重启一次 = P1+P2+P3 同时生效，计划里「每步之间留一个完整观察周期」做不到。
   降幅只能看合并效果；回退仍可分步（三处代码互不依赖）。
3. **P3 的达梦阻塞确认未做**（见上）。建议：先在测试库确认，再重启 worker。

### 重启后体检（2026-11-24 16:02:33，`check_live_effect.py`）

- **worker 已换新代码**：`ActiveEnterTimestamp 16:02:33` > 三个源文件 mtime（14:56 / 15:34 / 15:44）；
  重启后日志无 error / traceback / LedgerRace，`collect_dispatch` 与 `poll_switch` 正常出结果。
- **P1 生效**：Redis 里已有 **420 把 `:0:` 新键**，TTL `17459~18939`（从 21600 倒数）；
  有位置键 210 把、TTL `264~3590`（3600 档）——**双档确实不同**；
  旧口径键 1067 把（TTL ≤2862）在 1 小时内自然过期，正是预期的新旧混合态。
- **P2 生效**：16:02:33 后新行 6 条，**全部有位置**（`unauthorized` 3 / `no_policy` 2 /
  `skipped_protected` 1）；无位置 `unauthorized` 新行 **0**。
- **P3 尚不可单独观测**：`uplink_only` 新行 0——被 P1 的 6 小时去重挡在前面，
  要等新键首次过期（约 6 小时后）才能看出「台账有位置的 MAC 不再出现」。
- **安全绳**：24h `located` = **4997**（≥ 4794）。注意这个窗口里绝大多数是无位置旧行，
  真正的判据是 24 小时后再量一次。
- **`netpulse-api` 仍是旧代码**：`10:51:05` < `services.py 11:04:17` / `httpapi.py 11:04:28`，
  所以告警页的 `located=1` 默认过滤与后端补的 `switch_name` **都没生效**
  （前端发 `located=1`、旧端点忽略未知参数 → 页面仍是全量列表）。**需重启 `netpulse-api`**。
- 脚本时区坑：库里 `created_at` 是 **UTC-naive**，用本地时间比会差 8 小时、窗口落到未来、
  结果全是 0。`check_live_effect.py` 已按「本地输入 → 换算 UTC」处理。

## 上线 16 小时实测（2026-11-25 08:15，`check_16h_effect.py`）

等长窗口对比：生效前 `11-23 15:49 ~ 11-24 08:02 UTC`（79571 行窗口）vs
生效后 `11-24 08:02 ~ 11-25 00:15 UTC`（16.2 小时，worker 重启 16:02:33 本地）。

| 项 | 生效前 | 生效后 | 变化 |
|---|---|---|---|
| 总行数 | 79 571 | 3 696 | −95.4% |
| 有位置 | 3 409（210.2 行/h） | 3 454（213.0 行/h） | **持平（安全绳通过）** |
| 无位置 | 76 162（4 697 行/h） | **242（14.9 行/h）** | **−99.7%（0.3%）** |

- **P2 判据**：`unauthorized` 39 533 行（其中 38 002 无位置）→ **1 479 行、全部有位置**。
  settle 侧那份副本不再写，判定侧那份还在（正是要留的那份）。
- **offline 位置判据**：`offline` 292 行（158 无位置）→ **281 行全有位置**，补全生效。
- **P3 判据**：生效后 242 行无位置事件来自 128 个 MAC，台账能查到 127 个、
  **全部 `current_switch_id` 为空**；「台账已定位在别台」的漏网 **0 个**
  （生效前同口径 217 个 MAC）。⇒ P3 抑制的正是该抑制的那一批，没有误伤真无位置。
- **P1 判据**：Redis 522 把键全为新形态——无位置 `:0:` 352 把 TTL `2378~20733`（21600 档），
  有位置 170 把 TTL `11~3534`（3600 档）；**旧形态键 0 把**（3600 早已自然过期）。
- **安全绳**：24h `located` = **5 273**（≥ 4794，未下降）；最近 1h 总 212 行 / 无位置仅 2 行。

**mtime 提示**：`collect_store.py` 是 `16:43:29`、晚于 worker 启动 `16:02:33`——那是我在
分组提交时误把工作区备份放进 `/tmp`（跨调用被清）、`git checkout` 后又照 diff 逐行重建
造成的**等价重写**（`py_compile` + 65 例 + 全量回归 1836 全绿验证），不是漏重启；
运行中进程加载的 15:44 版本与之逐行等价。

### 顺带发现（与本次改动无关，待单列排查）

17 台 `status=online` 的设备 `last_collect_time` 停在 635~1224 分钟前（`241.4x/241.5x`
段的那批）。`collect_paused` 全为 `False`、`is_active` 全为 `True`；`collect_dispatch`
每 10 秒一轮、每轮都把它们 claim 进去、`reaped` 恒空——它们卡在
「采集不成功 → 永远最旧 → 永远被优先挑中」的循环里。改动不碰调度与采集执行，
`collect_stale` 事件照常产生（215 行/16h，告警页可见），所以不是静默丢失。
下一步应查 `poll_switch` 对这些 id 的终态（SNMP 超时/凭证/profile 版本），不要当降噪回归。

## 清理条件（更新）

本目录计划正文可在「告警页字段链路四批 + 噪声治理 P1~P3 全部验收完成、
结论回写 V7 与 CHANGELOG」之后删除；**执行期间不要删**。验收脚本
（`verify_events_api.py` / `render.mjs` / `verify_noise_plan.py` / `diagnose_*.py`）
与真机取证数据保留。
