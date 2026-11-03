# 停摆判据整改方案（2026-11-03）——**已拍板并落地，代码与文档已改**

> **落地状态（同日 12:51）**：三项拍板 = **A + C 叠加 / 上界 1800 秒 / 附带缺陷另立排查**。
> 已改：`collect_health.interval_state()`（阈值用最长轮、覆盖率分母用中位轮，共用
> `_valid_round_lengths()` 一段取数）· `status_service.schedule_stall_decision()` + `summary.schedule`
> · 六个消费方一次改齐 · `app.js` `stallBasisText()` 与 `index.html` 两处文案
> · 新增 `backend/tests/test_stale_threshold.py`（20 条）· V7 §2.5.2/§26.3/§26.5/§26.8.1/§27.2/§26.1 与
> AGENTS、CHANGELOG 回写。**未做**：服务重启（新后端未生效）、真机 20 轮窗口与停 beat 故障注入、
> 连达梦那批用例（已在 `DmFixture.setUp` 钉住 `_valid_round_lengths → []`，等停采窗口再跑）。
> 写测试时抓到并修掉的一个真缺陷：**间隔缓存原本存算好的 dict，`P=3000` 的调用会拿到
> `P=150` 那次算的 1800**——改为只缓存轮长列表，`P` 与上界由调用方现算。

出处：同目录 `NOTES.md`。一句话问题：**排程已改锚定（间隔 = `max(P, 轮长)`，实测 234~630 秒），
而「采集停摆」仍按 `2×P = 300` 秒判，且 `age` 从轮次**起始**起算 —— 阈值比一轮还短，
于是横幅常红、77 行全成「采样过期」、每小时 77 条假 `collect_stale`、每小时一条假 Webhook。**

## 一、先否定一个前提

**不是逐台独立排程，所以文案不必改成逐台。** 现在仍是「整轮 + barrier」：一个 `collect_tick`
把 77 台收齐再结算，`miss_rounds` 按轮推进，Redis `due` 只有一个（全局），
`urge` 只有一个（催整轮）。逐台的只有旁路列档位、负载两列的错峰、per-host 锁与 LPT 派发顺序，
它们都在**一轮之内**，不改变整轮节奏。

真要做成 SolarWinds NPM 那种「实体 × PollerType × 周期、`NextPoll` 逐台排、锚在上次结束」，
代价是**换掉结算模型**（跨台同轮比对、`mac_flap`、barrier 分母、按轮推进的缺席判据都要改成时间基准），
那是 B16 重开条件里写明的「先重算分母口径再议」那一档，不在本方案范围。
**所以本方案只动判据与文案，不动排程形态。**

## 二、§1.6 参照（动笔前已查，AGENTS 要求）

| 产品 | 它怎么判「数据陈旧 / 采集坏了」 | 取什么、不取什么 |
|---|---|---|
| SolarWinds NPM | **不跟轮询间隔走**：SNMP 持续轮询错误固定 `PollerErrorMonitoringPeriodInMinutes = 10 分钟` 才转 Critical | 取「阈值可以是运维拍的固定值、跟 P 解耦」这一形态（候选 B）；不取它的 Down 入口（ICMP 为主），§26.3 已定反 |
| Zabbix | 接口级 Available / Not available / Unknown，判无数据用 `nodata()`，模板里通常是**该监控项间隔的若干倍** | 取「按间隔倍数」这一形态（候选 A 的形状）；不引入它的三态模型 |
| Netdisco | 设备页分开记 `Latest Discover / Arpnip / Macsuck` 时间戳，**用「陈旧度」报表而不是 up/down** | 取「把时间戳与判定分开呈现」——本方案要求横幅把间隔与阈值都摆出来；不取「不判定」 |
| LibreNMS | `/devices` 只有 Status + Up/Down Time，存活靠 fping | 不取（ICMP 为主与 §26.3 冲突） |

**结论：没有可直接照抄的实现**——它们都没有「整轮 barrier」这个单位，所以「间隔 = `max(P, 轮长)`」
这个量在它们那里不存在。本节阈值口径为自写，理由见下。

## 三、候选方案

### A. 阈值按**实测间隔**现算（推荐主项）

`threshold_sec = 2 × 有效间隔`，`有效间隔 = max(P, 近 40 个有效轮的最长轮长)`，
新增 `collect_health.effective_interval_sec(period_sec, session|engine)`：

- **判据与 `round_lease_sec()` 逐字同源**（`settled` / `duration_sec>0` /
  **覆盖在册目标一半以上** / 非全失败），两处不许分叉 —— 后者是 2026-11-02 已经踩过的形状：
  单台探针轮会把 `max` 顶到上限，所以「覆盖一半」这条必须带着。
- **读不到一律退回 `2×P`，绝不因为算不出间隔而挡住判定**（同 `round_lease_sec` 的兜底纪律）。
- **夹上界**：`有效间隔` 夹在 `[P, STALL_INTERVAL_CAP_SEC=1800]`，与租约的 `cap_sec` 同口径，
  防止某轮异常长把停摆检出拖到半小时外。
- 消费方一处不改逻辑、只改拿阈值的路子：`freshness()` 的 `threshold_sec`、
  `is_collect_stale()` / `_row()` 的逐行过期、`stale_collect_events()` 的事件文案、
  `alert_digest` 的 `collect_stalled` 门、`port_panel_service` 的 `stale`。

代价（要认）：**真停摆的检出延迟从 5 分钟涨到约 2 个间隔（本机 ~14 分钟）**。
换来的是「正常运行时不报警」——横幅现在的红是 100% 常亮，常亮的告警等于没有告警，
且 §26 判据 ③ 的「停摆时全部降为采样过期」被长期占用，运维分不清「这次是真停了」。

### B. 阈值固定（SolarWinds 形态）

新增 `COLLECT_STALL_THRESHOLD_SEC`（默认 900），与 `P`、与轮长**彻底解耦**。

优点：一个数、界面一句话解释得清、检出延迟可预期。
缺点：废止「阈值 = 2×P」这条跟随配置的既有语义（V7 §26 与 §2.5 要改写），
且设备数/旁路列档位一变就要人工重拍；`P` 向导页那个 `params_source` 回落横幅的逻辑也得跟着改。

### C. 全局「停摆」改用**排程状态**，时间判据只留给逐台（推荐与 A 叠加）

排程自己就是「轮子有没有在转」的权威：`due` 已过、`inflight` 不在、且没有新的结算 →
**这才是「采集停了」**。`CollectScheduler.state()` 已经在读这四键（`GET /api/v1/collect/round` 也返回了），
把它接进 `status_service`：

```
schedule_stalled = due is not None and now - due > 宽限(= 看门狗 3 跳 + 一个 P) and not inflight
```

优点：**与轮长无关**，长轮机器不误报、真停了 ≤1 分钟级发现；直接兑现 §26 判据 ③ 的本意
（「轮子停了」与「设备真关机」分开）。
缺点/边界：① **Redis 读不到时必须兜底回 A**（读不到≠停摆，§2.4「读可降级」那条）；
② 它**检测不到「轮子在跑但 0 成功」**（2026-10-30 那次 fd 泄漏），那一类继续由 §26.8
已有的 `last_round.attempted>0 && success==0` 覆盖 —— 两条判据是**互补，不是替代**，
界面必须分两行显示，不许合成一条「采集有问题」。

### D. 只改文案不改判据（= V7 第 7473 行的现取舍）

横幅照旧常红，只在文案里加一句「当前一轮实测 435 秒 > 阈值 300 秒，常亮属正常」。
**明确不推荐**：假 `collect_stale` 事件（77 条/小时、24h 1848 条）与每小时一条假 Webhook
继续写进客户侧，而 `detection_events` 被灌满是 V7 §26.4 点过名的既有故障形状。

## 四、推荐组合与最小改动面

**A + C（C 只作为横幅新增一行事实，不改 A 的时间判据地位）**，外加文案：

1. `collect_health.py` 新增 `effective_interval_sec()`（复用 `round_lease_sec` 的取数块，
   **同一段查询只留一份**，两者都从它拿），`freshness()` 与 `is_collect_stale()` 的阈值改为
   `2 × effective_interval_sec(...)`，并把 `interval_sec` 一起返回。
2. `status_service._row()` 用同一个阈值（否则 77 行仍全灰）；`stale_collect_events()` 的
   `detail` 文案改成实际用的那个数（**别再印 `2×P` 而与真实阈值不符** —— §2756 那次
   「P=60s / P=150s」的教训就是文案是唯一能证明线上跑的是哪份代码的硬判据）。
3. `status_service.summary` 增 `schedule_state`（`due_in_sec` / `inflight` / `watchdog_sec`），
   横幅文案改为：`采集节奏：P=150 秒、实测间隔 630 秒 → 停摆阈值 1260 秒；距上次成功采集 551 秒`。
   **台账页横幅（`index.html:140`）与设备状态页告警框（`app.js:592`）两处一起改**，
   `threshold_sec` 仍由服务端下发，前端不做算术（D15 不变）。
4. D16 那条硬判据**保留**：真停摆时仍然全部降为「采样过期」并单独报停摆，只是「真停摆」现在
   按新阈值与排程状态判。

不动的东西（写清楚，防止顺手改）：`last_collect_time` **继续写轮次起始时刻**（它是整轮结算的
时间基准，改它会牵动 §4.5 缺席判据与 §26 覆盖率分母），界面改为标注「最后心跳 = 本轮起始，
比该台真实读数最多早一个轮长」；排程形态、`due/urge/inflight` 三键、轮次锁与续租、
`miss_rounds` 与离线阈值 `ceil(MAC_AGING/P)+1`（按轮计，**锚定后排程已保证间隔恒 ≥ P，不受影响**）全部不动。

## 四点五、落地时新查到的第二条 casualty（本方案原来没写，必须补进判据）

**覆盖率分母也是「每 `P` 一轮」的近似**：`_window_payload` 里
`expected = round(窗口秒数 / P)`。实测 24 小时 `task_runs` 有 251 轮（平均 344 秒一轮），
`5m` 桶合计样本 251 → 覆盖率 `251 / 576 = 43.6%`，**低于 `MIN_COVERAGE=50%`**
→ `displayable=False` → **24h / 7d / 180d 三列可用性百分比在正常运行时整块不显示**。
这条比横幅常红更难发现：横幅至少会亮，这三列只是安静地变成「样本不足」。

**改法**：`expected = 窗口秒数 / cadence_sec`，`cadence_sec = max(P, 中位有效轮长)`。
**为什么这里用中位而阈值用最长轮**：取上界会把应有轮次算少、把覆盖率抬向恒 100%，
而 AGENTS 判据 ② 明令防的正是「覆盖率永远 100%」。两处都从同一个
`interval_state()` 取数，统计量不同——**同一批数字里两个统计量不许互填**（AGENTS 有现成教训）。

判据 ②「按请求窗口算、不按已有行算」**没有退**：分母仍然来自请求的窗口；
应用整段没跑时 `samples=0` → 覆盖率 0%，缺口照样看得见。

## 五、待拍板（三项，拍完才写代码）

1. **阈值口径**：A（2×实测间隔，推荐）/ B（固定 900 秒）/ A+C（推荐）。
2. **停摆上界** `STALL_INTERVAL_CAP_SEC`：1800（与轮次租约同口径，推荐）/ 900 / 不设。
3. `NOTES.md` 结论四那两件（一轮无 `task_runs` 行、`StaleDataError` 回滚整轮结算）
   是**另立排查任务**还是并进本方案。建议另立 —— 它会让某一轮的阈值计算样本少一轮，与本判据无关。

## 六、落地后的验证（不许只看单测）

1. 单测：新函数三条（读不到退回 `2×P`；探针轮不算有效间隔，与 `round_lease_sec` 同一条用例形状；
   夹上界）；`stale_collect_events` 文案与实际阈值一致的一条断言。
2. 只读探针复跑本目录 `probe_live.py`：**预期 77/77 超阈值 → 0/77**、
   `collect_stale` 从 77 条/小时 → 0 条/小时。
3. 真机 20 轮窗口：横幅在正常运行时不红；**故障注入**：`systemctl stop netpulse-beat`
   （保留在跑的轮结算完）→ 应在 ≤2 个间隔（A）或 ≤1 分钟（C 那一行）内变红，
   并且**不许**出现「77 台同时离线」（仍然全部标「采样过期」，D16）。
4. 按 AGENTS：新增/改动的 HTTP 字段要真发一次请求核（`/api/v1/collect/freshness`、
   `/api/v1/status/overview`、`/api/v1/collect/round`），或跑
   `test/2026-10-29-p6-verify/scan_endpoint_names.py`。
5. 文档回写：V7 §2.5.2（阈值随间隔）、§26（`2×P` 两处）、§27.2（摘要同一条门）、
   §1.6 表 SolarWinds/Zabbix/Netdisco 三行的取用，以及 `CHANGELOG.md` 带秒级时间戳。
