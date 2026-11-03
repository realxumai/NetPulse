# 轮次锁修复方案（2026-11-02 起意，**已于 20:5x 拍板、21:5x 落地**）

制定时间：**2026-11-02 20:0x**。本文件是**代码改动方案**，与同目录链上的
`../2026-11-02-collect-stall-diagnosis/REMEDIATION-PLAN.md`（那是**文档更正**计划，已执行完）
不是一件事：**那份改的是四处文档，这份改的是采集的互斥语义。**

依据的事实全部来自 `../2026-11-02-collect-stall-diagnosis/NOTES.md` 结论四（已经二次审计更正）
与 V7 §5.6 line 2702~2710。

---

## 一、要修什么（三条，按依赖顺序）

| # | 问题 | 实测依据 | 性质 |
|---|---|---|---|
| **C1** | `collect_stale` 事件用的是默认 60 秒而不是配置的 `P` | 轮长 400 秒时几乎每台每小时记一条「采集过期」（实测 6 小时 385 条） | **bug 修复**，一行级，不走 §1.6 |
| **C2** | 轮次锁租约 `max(180, 2×P)=300` 秒 **< 实测轮长上界 517.9 秒** | 同一 40 轮窗口 **19 次重叠、最大 190.6 秒**；并行轮当场丢 39 台（`reason=not_ready`） | 设计改动（参数口径），走 §1.6 |
| **C3** | 轮次锁**没有续租**（per-host 锁有 `Renewer`，轮次锁没有） | 锁 TTL 在 17:02:33 还剩 23 秒、17:03:04 变 293 秒且 owner 变更——**旧锁到期、新 owner 抢到，旧轮次还要 2 分钟** | 设计改动（新增机制），走 §1.6 |

**不做的第 4 条**：V7 候选修法里的「结算前比对 owner」——见第三节理由。

---

## 二、§1.6 参照核查（AGENTS 的前置步骤，已查一手源码）

仓库锁定的 `redis==6.4.0`，读的是 `backend/.venv/lib64/python3.11/site-packages/redis/lock.py`：

- `Lock.extend(additional_time, replace_ttl=False)`（line 287）：对**已持有**的锁加时；
  `replace_ttl=False` 是「在现有 TTL 上**再加**」，`True` 是「把 TTL 重置为该值」。
- `Lock.reacquire()`（line 319）：把 TTL 重置回构造时的 `timeout`。
- 两者都先要求 `self.local.token is not None`（**本地记着自己拿到的那个 token**），
  否则抛 `LockError`；Lua 比对 token 失败抛 **`LockNotOwnedError`**
  （`backend/.venv/lib64/python3.11/site-packages/redis/exceptions.py:91`，
  是同一文件 line 80 的 `LockError` 的子类——**已按仓库纪律读一手源码核过，不是凭印象**）。
- **§1.6 表里 Celery + Redis 那一行现在写的是**「`collect` / `enforce` 队列、beat；
  不用 `revoke` 去拆正在跑的 SSH」——**没有覆盖锁**，本方案要把它补成一行的具体做法。

**三选一的落点（AGENTS 要求必须三选一，不许含糊）**：

| 选项 | 判定 |
|---|---|
| **只借用语义，不拷贝源码** | ✅ **选这个**。取 redis-py 的两条语义：① 续租**必须**用「自己拿到锁时那一个 token」比对，不现读 Redis；② token 比对失败要能**区分「不是我的锁」与「Redis 断了」**两种失败（前者停止写设备，后者按既有降级纪律处理）。 |
| 直接依赖 | ❌ 不引入 `redis.lock.Lock` 作实现。理由：本仓库的锁已经是**自研的两层结构**（进程内 + `RedisHostLock` + `RoundLock`），换成 redis-py 的 `Lock` 会把 per-host 锁已有的 `renew_failed()`「续租失败就停止写设备」这套语义丢掉，而那条是 §2.4 第 4 条硬纪律；`RoundLock` 现在用的是裸 `SET NX EX` + 三条 Lua，与 redis-py 的 `threading.local` token 模型不同源，混用会出现「两套 owner 真相」。 |
| 不采用 | ❌ 不适用——必须借语义，否则续租实现容易写成「现读 owner 再比」，那正是 §2.4 明令禁止的。 |

**同时要避开的一个陷阱**：redis-py 的 `extend()` 在锁已丢失时**抛异常**；本仓库 per-host 锁的
`Renewer` 是**记 `renew_failures` 供取数方查询**（不抛给采集线程）。**轮次锁要跟 per-host 锁的
既有形状走（记状态、由调用方查），不要跟 redis-py 的形状走（抛）**——否则同一进程里两套锁
对「续租失败」的反应不一样，出问题很难对齐。

Celery 本身**不提供**轮次互斥（§1.6 已核过 autoscale/worker.py，它只有并发与预取量），
所以这一层只能自研，**已留痕**：AGENTS 要求「查不到也要留痕」。

---

## 三、逐条设计

### C1 `collect_stale` 传对周期

```
collect_worker.py:1430
-        extra = stale_collect_events(session, switch_ids, moment)
+        extra = stale_collect_events(session, switch_ids, moment,
+                                    period_sec=period_sec)
```

**用函数里已有的局部变量 `period_sec`，不要再调一次 `configured_period()`**（第二次自审核出来的）：
同一函数 line 1297 已经有 `period_sec = configured_period()`，且 line 1421 给状态滚动传的就是它——
`stale_collect_events` 和它同作用域。**再读一次不是"更保险"，是新增一个分叉点**：`P` 的真相来源是
文件（`backend/.runtime/collect_replicas.json`），一轮跑四百多秒，中途有人改 `P` 的话
「本轮滚动用的 `P`」和「本轮判过期用的 `P`」就不是一个数。

**其余消费 `2 × P` 判据的地方核过，都传了**（所以 C1 只改这一处，不存在"改一处漏三处"）：
`stale_collect_events` 全仓**只有 collect_worker.py:1430 一个调用点**，别处走的是
`freshness()` / `is_collect_stale()`——`status_service.py:231` 与 `:359`、`alert_digest.py:116`、
`httpapi.py:1123`、`httpapi.py:929`（→ `build_port_panel`，`period_sec=configured_period(replicas)`）
**全部显式传 `P`**，只有事件这一条吃的是 `DEFAULT_PERIOD_SEC = 60`（阈值 120 秒）。

回归用例：`test_dm.py` 里造一台 `last_collect_time = moment - 250 秒`、`P=150` →
**修复前**会产出 1 条 `collect_stale`（阈值 120 秒），**修复后**必须 0 条；
反向用例（`- 400 秒`）两条都必须有。**只跑正向会得出过度泛化的结论（AGENTS 明令要配反向）。**

### C2 租约取 `max(180, 2×P, 实测轮长上界)`，上界**现算不写死**

**为什么不能写死 518**：那个数是这台开发机下午那批轮的观测值，换设备数、换旁路列档位、
换墙钟口径它就变了；写死等于把「一次实测」当「永久结论」，正是 §1.6「查了但不确定不要猜」
和「通用库枚举≠设备能力」那条要防的形状。

**取法（新增一个只读函数）**：

```
netpulse/collect_health.py（或 host_lock.py，倾向前者，它已经是「新鲜度/周期」的家）

def round_lease_sec(period_sec: int, *, session=None, engine=None,
                    window: int = 40, cap_sec: int = 1800) -> int:
    """轮次锁租约 = max(180, 2×P, 近 window 个有效轮 duration_sec 的最大值)，再夹在 cap_sec 以下。
    有效轮 = task_runs.task_name='collect_snmp' 且 message.settled=true
             且 counts.failure != 77 且 duration_sec 存在
             **且 counts.success ≥ 在册目标的一半**（见下面第 2 条）。
    读不到（首轮/库里没有/DB 出错）就退回 max(180, 2×P)——**这条兜底是硬要求**。"""
```

- **窗口口径直接复用诊断脚本 `rounds_lib.py` 里那条定义**，两处必须逐字一致——
  否则「文档说的上界」与「代码用的上界」会分叉，就是 AGENTS「并排表每个数都要有一手出处」
  在同一条链上的反面。
- **★ 必须加「覆盖目标一半以上」这一条过滤**（自审时发现的方案缺陷）：`task_runs` 里混着
  **单台探针轮**（P0-3 对账、手工复核某一台），`dispatch_order`（`collect_worker.py:1169` 起）
  的 docstring 已经为同一件事写过纪律——「只认覆盖了本轮目标一半以上的轮次……拿它们当历史
  会让绝大多数台『没历史』」。**租约取的是 max 而不是中位，被污染的方向更危险**：
  一台慢探针轮就能把租约顶到上限。用 `counts.success ≥ 在册目标/2` 过滤，
  **并且要配反向用例**：插一条 `counts={'success':1,'failure':1}` 但 `duration_sec=900` 的行，
  断言租约**不**因此变大。
- **★ 手工侧拿锁时没有 session**（自审时发现的第二个方案缺陷）：
  `manual_collect.py:112-115` 的顺序是 **先 `try_acquire`，再 `with Session(self._engine)`**；
  而 `collect_shell.tick()` 那边 session 是入参、拿锁前就有。所以函数签名必须同时接受
  `session` 或 `engine`（有 session 用 session，只有 engine 就临时开一个），
  **且 DB 读失败绝不能阻塞整轮**——退回 `max(180, 2×P)` 才算写完。
  （把「读上界」做成硬依赖会让手工轮在 DB 抖动时直接跑不起来，那是新增故障面。）
- **`cap_sec=1800` 是硬上限**，防止一次异常长的轮把租约顶到半小时——那会让 beat 在真实停摆后
  30 分钟才投下一轮。**注意别拿间隔当轮长**：诊断里那个 1793 秒是**轮次间隔**（start-to-start），
  不是 `duration_sec`；本机观测到的最长**轮长**是 **517.9 秒**（id 4519）。上限取值属**待拍板项 D2**。

- 调用点两处，都要改，**漏一处等于没修**：`collect_shell.py:82`（beat 轮，session 已在手）与
  `manual_collect.py:115`（手工轮，**拿锁时还没有 session，要传 `engine=self._engine`**）。
  **这条已有前科**：2026-10-30 修的就是「beat 侧漏传锁」，
  且当时是靠 `CollectTickWiringTests` 钉住的——**所以 C2 必须同样补一条接线测试**
  （断言两个入口都调 `round_lease_sec`，而不是各写一份 `max(180, 2*P)`；
  测试要**分别**断言 beat 入口和手工入口，一条只测其中一个的用例挡不住「漏一处」这种错）。


### C3 给轮次锁加续租（复用 per-host 那套形状）

`RoundLock` 现在只有 `try_acquire` / `release`，**`release()` 已经是 Lua 比对 owner 的**
（`host_lock.py` 里用 `_RELEASE_LUA`），所以续租的 Lua 与 owner 存储都不是从零起：

1. `RoundLock.renew()`：`EVAL` 一条新 Lua——`if redis.call('GET', KEYS[1]) == ARGV[1]
   then redis.call('PEXPIRE', KEYS[1], ARGV[2]) return 1 end return 0`；
   **owner 用 `self._owner`（自己拿到锁时那一个），绝不现读 Redis**（§2.4 第 3 条，
   per-host 锁的 `owner()` docstring 已写明「没拿过就返回空串——比对必然失败」，照这个做）。
2. `RoundRenewer`：照 `Renewer`（`host_lock.py:221`）的形状做**独立定时线程**，
   间隔沿用 `RENEW_INTERVAL_SEC = 10.0`（同文件 line 48），`interval < ttl` 由调用方保证。
   **为什么不复用 `Renewer`**：它是 `switch_id` 集合的多把锁语义（`track/untrack`），
   轮次锁是单把；硬套会让 `track(switch_id)` 传一个假 id，读代码的人会误会「轮次锁也按台」。
3. **续租失败必须被看见并停止危险动作**：`RoundLock.renew_failed() -> bool`，
   与 per-host 的 `renew_failed(switch_id)` 同名单复数。语义按 §2.4 第 4 条映射到轮次层面——
   **「停止写设备」在轮次锁这里 = 本轮不再投递 `enforce`**（阻断是唯一会写设备的下游，
   `ENFORCE_MODE=off` 时本来就是空转）。
   ⚠ **不要在这里顺手改成「本轮直接放弃结算」**：`miss_rounds` 只在成功轮结算时更新是
   一条独立硬判据，放弃结算会让采样缺口变大，那是另一个设计。
4. **接线位置**：`run_collect_round()` 里拿锁之后 `start()`、`finally` 里 `stop()`+`release()`。
   `RoundLock` 是**调用方传进来的**（`httpapi.py:112` 手工轮、`celery_app.py:120` beat 轮），
   续租器**不能**在调用方各建一份——建在 `RoundLock` 内部由 `try_acquire` 成功时启动，
   才能保证「只有拿到锁的那一方续租」。
5. **降级路径不动**：`client is None`（Redis 不可用）时 `RoundLock` 回落进程内锁，
   续租器**不启动**（进程内锁没有过期概念）；这条与「单副本才允许降级」的既有纪律一致。
   ⚠ **但"降级"有两条路，只看 `client is None` 会漏掉第二条**（第二次自审查出来的）：
   `host_lock.py:382-385` 是 `set()` **抛异常**时直接 `_fallback_acquire()` 返回 `True`，
   此时 **`self.client` 仍然不是 `None`**，而 Redis 里那把 key 根本不是我拿下的。
   照原设计续租器会启动 → 一条比对 owner 的 `PEXPIRE` 必然返回 `0` →
   `renew_failed()` 恒真 → **本轮 enforce 被静默取消**，而且如果 Redis 只是抖了一下，
   别的进程可能正拿着真锁。所以 `RoundLock` 要自己记一个 `self._degraded`
   （在 `_fallback_acquire()` 里置真），**续租器只在 `client is not None and not degraded`
   时启动**，并让 `degraded` 与 `renew_failed()` 一样可查。
   现成的对照形状：per-host 那边已经有 `DegradableHostLock.degraded`
   （`collect_worker.py:279/294/311`，line 1529 写进 `result["lock_degraded"]`），
   **轮次锁这一半目前没有对应物**——`release()` 在 `host_lock.py:401-412` 只判
   `client is None or not owner`，走的正是「记状态、由调用方查」而不是抛。
   回归用例：让 `client.set` 抛一次、`client.eval` 保持可用，断言
   ① `try_acquire()` 仍返回 `True`（不新增故障面）② 续租器**没有**启动
   ③ `degraded` 为真。**这条不配反向用例就等于没配**：把条件写反（只在 `client` 非空时启动）
   的单测在正常路径全绿。

**为什么不做候选 4「结算前比对 owner」**：C3 之后，锁在整轮期间都被我方续着，
「结算时锁已易手」只在**续租连续失败**时才可能出现——而那恰好由 3 的 `renew_failed()`
覆盖了（停止投递 enforce）。再加一道结算前比对会引入一个新问题：**比对失败时这条轮的数据
到底算不算？** 要么丢弃（违反「`miss_rounds` 只在成功轮结算」的稳定性），要么照算（那这道闸
只是装饰）。**两种都要单独设计，不塞进本次**。此为**待拍板项 D1**。

---

## 四、待拍板项

| # | 要拍的 | 备选 | 我的推荐 |
|---|---|---|---|
| **D1** | 是否同时做「结算前比对 owner」 | 做 / 不做 | **不做**，理由见 C3 末尾 |
| **D2** | `cap_sec` 取多少 | 900 / 1800 / 不设 | **1800**（3 倍于观测到的最长轮，又远小于会让真实停摆被掩盖的量级） |
| **D3** | 窗口 `window` 取多少轮 | 20 / 40 / 60 | **40**，与诊断报告用的窗口一致，且 `dispatch_order` 读的也是「最近若干轮」这一族数据 |
| **D4** | `round_lease_sec` 放哪个模块 | `collect_health.py` / `host_lock.py` | **`collect_health.py`**（它已经是周期与新鲜度的家；`host_lock.py` 不该知道 `task_runs`） |

---

## 五、落地顺序与验收

1. **C1 先做**（纯 bug，一行级，独立可回归）→ 记 CHANGELOG。
2. **C2**（租约现算 + 两处调用点 + 接线测试）→ V7 §5.6 与 §2.5 的 `P` 相关表述回写 → 记 CHANGELOG。
3. **C3**（`renew` + `RoundRenewer` + `renew_failed` 停止投递 + 单测）→ V7 §2.4（两层锁纪律）
   与 §5.6 回写 → §1.6 的 Celery+Redis 行补「只借用语义」那条具体做法 → 记 CHANGELOG。
4. **真机验收（关键，单测过不等于这关过）**：
   - **A（重叠归零）**：跑 ≥20 个有效轮，用 `overlap_scan.py`（已入库，CST/UTC 双标）复跑
     → **主口径重叠 0 次**为通过；>0 就回去看租约是否真的取到了上界。
   - **B（租约数值可见）**：`redis-cli ttl netpulse:collect:round` 在轮中**不应跌破 ~250 秒**
     （10 秒续一次、租约 ≥ 上界的证据）。
   - **C（反向用例，防「护栏静默失效」）**：手工把 `round_lease_sec` 的返回值压回 300 秒，
     A/B 两条**必须变红**；只验正向等于没验（AGENTS 明令）。
   - **D（不破坏既有判据）**：`miss_rounds` 推进次数、barrier 分母、
     `CollectTickWiringTests`、`ClientReuseTests` 全绿；
     **`SNMP_COLLECT_ENABLED=1` 且周期采集在跑时，不要在同一库上跑批量写测试**（§4.3.8
     记过「7.2 秒拖到 435.9 秒」）。
5. **开发机口径提醒**：本机墙钟是生产的 4~5 倍，**这套改动的参数值不能拿去定生产的 `P`**；
   C2 现算租约在生产的取值由生产数据决定，本方案不预设。

---

## 六、风险与红线

- **绝不引入自动停采**：唯一跨轮开关是人工 `switches.collect_paused`（AGENTS 硬条款）。
  续租失败**不是**停采理由，只是「本轮不投递 enforce」的理由。
- **`timeout` 与 `TimeoutStopSec=420` 的关系要重新看**：租约拉到 1800 秒后，
  worker 被 SIGKILL 时锁会残留最长 30 分钟，**beat 会在半小时内一直 `round_busy`**。
  这是 C2 的**直接副作用**，必须写进 V7 §11.1 那条（现在的 420 秒是按轮长 ≤511 秒定的）。
  → 缓解：C3 的续租让正常路径几乎不留残锁；异常路径（进程被 KILL）只能靠 TTL 自然到期，
  **不要为此把锁 key 做「启动时清理」**，那会绕过 owner 比对、把别人正在跑的轮次的锁删掉。
- **不动 per-host 锁**：它的两层 + 续租 + `renew_failed` 已经落地，本次只补轮次锁这一半。
- **文档四处同步**：这条事实已经扩散在 V7 / CHANGELOG / AGENTS.md / test NOTES 四处
  （上一轮审计刚踩过），改完要按锚文本 grep 四处一起更新，**不要写行号**（V7 行号会漂移）。

---

## 七、执行记录（2026-11-02 21:51，**C1+C2+C3 已落地**）

用户指示「复核这份方案，做好修复与回归，然后再次落盘」。D1~D4 按第二/四节的推荐值执行：
**D1 不做结算前比对、D2 `cap_sec=1800`、D3 窗口 40 轮、D4 函数放 `collect_health.py`**。

### 7.1 复核时查出的七处「方案与代码不符 / 照方案写会落地即坏」（都已改掉，正文第三节不回改，留作历史）

| # | 方案原话 | 实况 | 处理 |
|---|---|---|---|
| ① | 「新写一条 Lua——`PEXPIRE` 比对 `self._owner`」 | **`_RENEW_LUA` 早就存在**（`host_lock.py:64`，`get` 比对 owner 后 `expire`），per-host 锁在用 | 复用现成脚本。**两条脚本意味着两个真相** |
| ② | 未提 | `RoundLock.try_acquire(ttl_sec)` **把租约用完就丢**，续租无处取值 | 新增 `self._ttl_sec`（拿锁时记下来） |
| ③ | 「`run_collect_round()` 里拿锁之后 `start()`」 | **它根本看不到锁**：`tick()` 与 `manual_collect._run()` 都没往下传 | 改锁自己启停续租器（§7.2），并新增 `run_collect_round(round_lock=None)` |
| ④ | 「本轮不再投递 `enforce`」 | 那只是整轮里的一个 `if`，**只有连达梦跑完整轮才走到**——与 2026-10-29「`load_inputs` 漏搬 trunk 列、护栏静默失效而单测全绿」同形 | 抽成模块级 `enforce_dispatch_decision()`，四种组合直接测 |
| ⑤ | 「续租失败就记状态、由调用方查」 | **初版实现把「锁丢了」与「Redis 断了」当成一件事**（都停掉续租线程）→ 一次抖动就**亲手把 518 秒租约变成本轮余下时间没有互斥**，正是本次要修的重叠 | 拆成 `ok` / `lost` / `error`：`lost` 停手、`error` 继续试；**两者都置粘性位、都挡下发**（保守一致） |
| ⑥ | 未提 | `release()` 先清状态后停线程 → 在途那一跳拿着**空 owner** 记一次失败，把假信号留给**下一个**用同一对象的轮次 | 改成「捕获 → `stop()` 等在途跳结束 → 再清粘性位」 |
| ⑦ | 我回写 V7 §11.1 时先写了「双峰 300/450 会**收敛成 `P`**」 | **过度推断**：锁不再中途失效后，下一轮只能在本轮结束后的第一个 tick 起跑，间隔应变成「轮长向上取整到 `P` 的整数倍」，**平均比修复前更长** | 就地改成「这是推断，重启后实测再回写」。**错的是我的推断，不是数据** |

### 7.2 实现落点（六个文件）

- `netpulse/collect_health.py`：`round_lease_sec()` + 三个常量（`LEASE_MIN_SEC=180` / `LEASE_CAP_SEC=1800` / `LEASE_WINDOW_ROUNDS=40`）。
- `netpulse/collect_shell.py:82`、`netpulse/manual_collect.py`：两处 `max(180, 2*configured_period())` 都换成 `round_lease_sec(...)`（beat 传 `session=`，手工传 `engine=`），并把锁交给 `run_collect_round(round_lock=lock)`。
- `netpulse/host_lock.py`：`RoundLock` 加 `renew/renew_ex/renew_failed/renewal_running/degraded/_ttl_sec`，`_fallback_acquire` 标记降级；新增 `RoundRenewer`。
- `netpulse/collect_worker.py`：C1 那行 + `enforce_dispatch_decision()` + 两个可见性字段。
- `netpulse/task_runs.py`：`round_lock_degraded` / `round_lock_renew_failed` / `enforce_held_round_lock` **只在为真时写入**（与既有 `lock_degraded` 同写法）。
- 测试：`tests/test_round_lease.py`（新增 24 条）+ `tests/test_collect_beat.py`（`RoundLeaseTests` / `RoundLockWiringTests`，21 条）。

### 7.3 已验证 / 未验证

**已验证**：非 DB 全量 **699 条绿**；`compileall` 过；端点名扫描 91 个闭包全局名零缺名；
真 Redis 四条语义（自 owner 把 TTL 20→300、**错 owner 返回 0 且不改 TTL**、易手后 stale release 删不掉别人 key、真 owner 删除成功）——
用的是自检键，**没碰线上 `netpulse:collect:round`**；真库现算 `P=150` → window 40 得 **512 秒**、window 400 得 **518 秒**；
**改前基线**（旧代码仍在跑）CST 18:30 之后 27 轮 **2 次重叠 / 最大 16.8 秒**。

**未验证（三条，都要如实说）**：
① 验收 **A/B 未跑**——新代码要 `systemctl restart netpulse-worker netpulse-beat` 才生效，且要攒 ≥20 个有效轮（本机约 2 小时）。
跑法：`./backend/.venv/bin/python test/2026-11-02-roundlock-fix/verify_live.py --since "<重启时刻 UTC naive>" --watch 90`（A/B/D 一起出，退出码判过没过）。
② **验收 C（反向用例）需要重启两次**（把 `cap_sec` 临时压到 300 再放开），交给人执行。
③ `test_dm.py` / `test_offline_rest.py` / `test_running_config.py` **没跑**——周期采集正在同一库上跑，
AGENTS 明令此时不做批量写（§4.3.8 记过 7.2→435.9 秒）。
> **更正（22:43 复核 7.3 时写错的一句）**：这三条**并不覆盖 `run_collect_round` 的整轮路径**——
> 全仓没有任何单测端到端跑过它（`test_dm` 跑的是 `run_round(...)` + 离线 `fetch`）。
> 真正的缺口只有两块：**`record_round` 在达梦上的往返**（新增三个键）与
> **`ManualCollector` 那两条现在会经过 `round_lease_sec(engine=…)` / `round_lock=lock` 的用例**。
> 这两块已用**只读**探针补了一部分：`round_lease_sec(150, engine=真达梦)` 返回 512/600；
> `stale_collect_events(真库 77 台, period_sec=60/150)` 不抛方言错。
> **顺带抓到一个"修复尚未上线"的活证据**：本小时库里已写满 **77 条 / 77 台 `collect_stale`**
> （全表 9117 条），把「每台每小时最多一条」的去重键占满——这正是 C1 那个 120 秒尺子的 footprint，
> worker 一重启就该停止增长（**列为窗口结束后的第二条判据**）。

**红线仍然有效**：不引入自动停采；不动 per-host 锁的两层结构；残锁最长 30 分钟要认（不许改成启动清 key）；
本机墙钟是生产 4~5 倍，这套参数不拿去定生产的 `P`。

---

## 八、上线验收窗口（2026-11-02 22:43 补，**需要用户点头的两件事排进一个窗口**）

要点头的就两件：**停 / 起 `netpulse-worker` 与 `netpulse-beat`**（新代码只有重启才生效），
以及**为此暂停周期采集约 15 分钟**。API 不动，界面全程可用。
推荐把两件事排在**同一个维护窗口**里做完——它们互相挡路：连达梦的批量写会把在跑的轮次拖慢（§4.3.8），
而验收 A/B 需要的恰恰是「没人在旁边拖它」的干净轮次。

### 8.1 窗口时序（总预算约 2 小时 20 分；C2 可砍）

| 步 | 动作 | 命令 / 判据 | 时长 |
|---|---|---|---|
| 1 | **等当前轮收尾再停**（别在半轮上砍） | `systemctl stop netpulse-beat` 先停投轮，再 `systemctl stop netpulse-worker`（`TimeoutStopSec=420` 够一轮跑完；**若 420 秒后被 SIGKILL，会留残锁，最长 30 分钟自然过期——不许手工清 key**） | ≤ 6 分钟 |
| 2 | **跑那三条连达梦的用例**（只有这一刻能跑） | `./backend/.venv/bin/python -m unittest tests.test_dm tests.test_offline_rest tests.test_running_config`（161 条；夹具自己压 `SNMP_PROBE_ENABLED=0` / `LOAD_POLL_ENABLED=0`） | 5~10 分钟 |
| 3 | **恢复上线**（新租约 + 续租生效） | `systemctl start netpulse-worker netpulse-beat`，**记下启动时刻（UTC naive）当作 `--since`** | 1 分钟 |
| 4 | 攒 ≥20 个有效轮，跑 **A / B / D** | `./backend/.venv/bin/python test/2026-11-02-roundlock-fix/verify_live.py --since "<步 3 的时刻>" --min-rounds 20 --watch 120` | ≈ 100 分钟 |
| 5 | **C1（检测器反向，已完成）** | 对**修复前**窗口跑同一脚本必须报红——22:43 已实测：CST 18:30 之后 27 轮 **2 次重叠 / 最大 16.8 秒**，B 也正确报「TTL 269/294 < 383」 | 0 |
| 6 | **C2（互斥机制反向，可选）** | 见 8.3 | ≈ 45 分钟 |
| 7 | 回写与收尾 | 见 8.4 | — |

**步 4 的 100 分钟是估算**：现算租约 403 秒、最近 12 轮轮长 212.5 / 226.5 / 296.4 秒（min/中位/max），
锁不再中途失效之后**间隔≈轮长向上取整到 tick（150 秒）的整数倍**，所以 20 轮约 20×300 秒。
这条与 §11.1 那句推断同源，**跑完要用实测把它钉死或推翻**。

### 8.2 停采那 15 分钟里界面会怎样（要先说清，免得被读成新故障）

- 状态横幅会红：`age` 一路上涨超过 `2×P`。**这是真的停采，不是误报**——V7 §27 那条「决定 ≠ 故障」的口径在这里不适用，因为我们做的是**人工维护窗口**，与「关掉开关」同类。
- **可用性数字不会失真**：§26 判据①「分母 = 实际尝试的轮次」，停采期间零尝试就不进分母；**不许**为了好看补投轮。
- 台账不会被推 `miss_rounds`（判据：只在成功轮结算），所以窗口结束后不会冒出「一批终端突然离线」。
- 停之前若正好有人在页面上点「手工轮」，会拿到 `round_busy` 或空轮——**窗口期在组内说一声**。

### 8.3 验收 C 的拆分（**这是本节新查出来的一条**）

复核时才发现：**只把 `cap_sec` 压到 300 不会变红**——续租器每 10 秒就把租约拉回去，
`2×P=300` 那档在轮长 220~300 秒的现状下也不触发过期。**不构成反向用例**。所以 C 拆两条：

- **C1 = 检测器能不能抓到重叠**：**已在步 5 完成**，代价 0（拿修复前的数据跑就行）。它证明
  `overlap_scan` / `verify_live` 不是「恒绿的脚本」。
- **C2 = 线上真的靠续租才不重叠**（要证明的是机制，不是脚本）：临时做**两处**改动并重启——
  ① `host_lock.RoundLock._start_renewer()` 改成直接 `return`（**停掉续租**）；
  ② **把两个入口的租约临时压成 150 秒（一个 `P`）**，走 `lock.try_acquire(150)`，
     **不要试图改 `cap_sec`**——见下条，那样压不下去。
  跑 ≥8 轮，**A 必须报重叠、B 必须报 TTL 跌破 `150-20`**；然后 `git checkout -- backend/netpulse/...` 撤干净，
  **核对 `git diff` 只剩预期文件** + 复跑 699 条非 DB 单测 + 再重启一次恢复。
- **★ 为什么 ② 不能改 `cap_sec`（写这一节时我自己算错了一次）**：`round_lease_sec()` 的形状是
  `max(base, min(ceil(观测轮长), cap_sec))`，而 `base = max(180, 2×P)` = **300 秒**——
  把 `cap_sec` 设成 180 之后 `min(403, 180)=180`，可外层 `max(300, 180)` 又把它抬回 **300**。
  **这是有意的设计**（上限只夹「历史观测」那一段，不夹运维拍的 `2×P`），
  单测 `test_cap_only_clamps_the_history_not_two_p` 钉的就是这条——**所以反向用例必须绕开 cap，从 `try_acquire` 的入参走**。
  另一个连带事实：**只停续租、租约仍为 300 秒也不够**——最近 12 轮轮长 212.5 / 226.5 / 296.4 秒，
  都没越过 300（今天下午 400~517 秒那批才越过），**A 可能整段不变红**，那会是「反向用例白跑 45 分钟」。
  所以 ② 要给 150 秒：**轮长 > 租约**这一条必须被真的构造出来，反向用例才有意义。
  **只有 C2 值 45 分钟吗？见 8.5**——它的判据在单测层已有反向（`_the_set_call_failing_does_not_start_a_renewer`、
  粘性位、两条接线断言），C2 的增量只是「线上也演示过一次」。

### 8.4 跑完之后要回写什么（四处，按锚文本）

1. **V7 §11.1**：把「间隔变成轮长向上取整到 `P` 的整数倍、平均比修复前更长」从**推断**改成实测数
   （给窗口内间隔的中位与分布，**别只给众数**——上一轮就栽过一次）。
2. **V7 §5.6 ①**：标注验收 A/B 的结果与窗口时间戳。
3. **V7 §26 / §27 相关处**：记「本小时 `collect_stale` 从 77 条/小时回落」这条 C1 的**线上生效证据**
   （步 4 期间对照 `detection_events` 按小时计数，若仍写满 77 条说明 worker 没换代码）。
4. **`CHANGELOG.md`** 秒级条目 + 本目录 `NOTES.md` 状态改「已验收」+ `test/2026-11-02-collect-stall-diagnosis/NOTES.md` 的 P1 行去掉「待跑」。

### 8.5 我的推荐

**做步 1~5 + 7，C2 砍掉**，理由是窗口成本主要花在两次额外重启与 45 分钟观察，
而它要证的「护栏不是静默失效」已经有三层证据：单测反向、真 Redis 四条语义、修复前窗口实测报红。
**若用户更看重「线上演示过一次」**，那就把 C2 排在步 6，窗口延长到约 3 小时——两件事都不违反红线。

### 8.6 失败时的分诊顺序（先查探针，再怀疑代码）

A 不通过时**别改代码**，按这个顺序查：① `journalctl -u netpulse-beat` 看新代码有没有真的加载；
② 现算租约值（`round_lease_sec` 在窗口内每轮都会变，取窗口内最大值与轮长最大值对比）；
③ `verify_live.py` 的 `--since` 是不是记错时区（库 naive UTC / 日志 CST，差 8 小时，**上一轮已栽过一次**）；
④ 三种配对口径是不是只有 `adjacent` 红而 `byid` 绿（那可能是探针窗口边界效应不是重叠）；
⑤ 以上都排除，才去看是不是 `error` 分支把续租停掉了（库里 `round_lock_renew_failed` 计数 + Redis 日志）。

---

## 九、窗口执行结果（2026-11-03 01:04，**A/B/D 全过；C2 按推荐未做**）

用户睡前授权「按推荐顺序把这本计划全部做完」，并预先定了两条处置原则：**失败只记录并按 §8.6 分诊**、
**必须等满 20 轮**（不降样本量）。中途没有出现过需要输入的弹窗（`sudo` 免口令已实测）。

### 9.1 时序（全部按 §8.1 走完）

| 步 | 实际时刻（UTC naive） | 结果 |
|---|---|---|
| 1 | 15:16:06 停 beat → 15:16:45 在跑的 #4834 结算并自释锁 → 15:17:05 停 worker | 停完后 `TTL(netpulse:collect:round) = -2`，**没有残锁** |
| 2 | 15:17:5x 跑 `tests.test_dm tests.test_offline_rest tests.test_running_config` | **161 条全过，36.5 秒**；`record_round` 五条与 `ManualCollector` 两条都在里面且未跳过 |
| 3 | 15:19:07 起 worker、15:19:09 起 beat（`NRestarts=0`） | `SINCE_UTC = 2026-11-02 15:19:09` |
| 4 | 15:19:36 起头 4 分钟连采 21 次 TTL | **398→399 全程不掉**（当时现算租约 403 秒）；15:23:0x 轮结束、key 由 `release()` 删掉 |
| 5 | 后台等满 20 轮 → `verify_live.py --min-rounds 20 --watch 150`（17:02:06 收尾） | **A 通过 / B 通过 / D 全 0**，退出码 0；日志 `verify-window.log` |

### 9.2 验收读数

- **A（重叠归零）通过**：20 个有效轮、id **#4861..#4916**、轮长 **214.1 / 224.4 / 239.2** 秒（min/中位/max）；
  相邻、任一对、连续 id 三种配对口径**都是 0 次**，**峰值同时在跑 = 1**。
  改前对照用同一脚本：CST 18:30 之后 27 轮 **2 次 / 最大 16.8 秒**（诊断窗口是 40 轮 19 次 / 190.6 秒）。
- **B（TTL 不跌破）通过**：75 次采样 **375 / 385 秒**（min/max），当时现算租约 **385 秒**、判据下界 365 秒。
- **D**：`round_lock_degraded`、`round_lock_renew_failed`、`enforce_held_round_lock` 在 20 轮里**全为 0**，
  且 `record_round` 只在为真时写入的形状被线上验证（轮次记录里只有 `lock_mode`）。
- **C1 的线上生效判据是事件文案不是条数**：`detail` 从「超过 2×P（**P=60s**）」（UTC 10~15 时）
  变成「**P=150s**」（UTC 16 时）——这是新代码真在跑的唯一硬证据。

### 9.3 三条计划里没预料到的新事实

1. **间隔被 tick 钉死在 300 秒 = `2×P`**（min 299 / 中位 300 / max 300），不是§8.1 推断的「散成一串台阶」。
   每轮跑完空等 60~86 秒才赶上下一个 tick，本机利用率 ≈ **75%**；
   生产上轮长 < `P` 时间隔就等于 `P`，**没有这个空档**，所以这条代价是本机墙钟口径的产物。
2. **正因如此 `collect_stale` 条数没降**（仍 77 条/小时）：`age` 压在 `2×P` 线上，7/19 个间隔略超 300 秒就整点占满。
   **语义已经对了**（用的是 300 秒而不是 120 秒），但**这反过来抬高了诊断 P2 的价值**——
   修完互斥后「间隔 = 2×P」在慢机器上是常态，横幅分不清「压线」与「真停摆」就等于没有信息量。
3. **我原来的预测错了两次，都记下来**：① 预测「生效后只剩 17 台不可达各一条/小时」——前提是间隔 ≈ 250 秒，实测 300 秒；
   ② 看到 UTC 17:00 桶 **0 条**几乎当成「降下来了」，其实那一桶只覆盖到 17:02，**是不完整桶**。
   教训：**按小时计数当证据前先确认桶完整**，与 AGENTS「探针报的数字先查探针」同源。

### 9.4 剩余未做（如实记）

- **C2（机制反向：停续租 + 租约压到 150 秒）按推荐未做**——它的判据在单测层已有反向用例，
  检测器侧的反向已由 §9.2「改前对照」提供。要做就照 §8.3 的**修正版**（不能走 `cap_sec`）。
- 本机墙钟仍是生产 4~5 倍：**本轮所有数值只能用于本机互斥语义的验证，不能拿去定生产的 `P`**。
- 服务当前健康：三个 unit active、worker 日志 17:00 后无 warning 及以上、轮次照常结算（#4921 dur 234.2s）。
