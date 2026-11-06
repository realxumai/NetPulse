# trap 事件页与事件落库 · 验证留档（2026-11-06）

本目录是一次**验证**留下的证据，不是规格。判据以 V7 §3.2 / §3.4 与 `CHANGELOG.md` 为准。
按 `test/` 的清理约定，这里的东西随时可删；**读数与结论必须留在 V7 与 CHANGELOG 里**，
不能只活在这个目录。

## 一、为什么先做这一页（而不是先做 B3）

计划 §9 的执行序是 `B1 → B2-0 + B1.6 → B2 → B3 → B4 → B5`。B1.6 是
「`inform` 还是 `trap`」的对照臂，它决定 B3 指令包里那个词，**B3 因此被物理卡住**。
而 B1.6 的判读现在只能靠 `tcpdump` + 手数包——用户提的「在 web 端看到收到了什么」
正好是这件事的观测工具。所以它插在 B1.6 之前，不占 B3 的位置。

## 二、落库前的形状（为什么只做页面不够）

| 去处 | 保留 | 能回答什么 |
|---|---|---|
| Redis `netpulse:trap:recent` | LPUSH + LTRIM，500 条，无 TTL | 最近几条。重启即空、不能按时间区间查 |
| `task_runs(task_name='trap_ingest')` | 每分钟一行 | 这一分钟收到几个包。**没有事件内容** |
| `trap_events`（本轮新增） | 90 天（清理函数已备，未接维护任务） | 「昨天 14:32 那个口 up 过没有」 |

只做页面 = 展示一个环形缓冲。更糟的是空列表会被读成「设备没发」——
V7 §3.2 结尾专门写了这条纪律（`packets_seen>0 且 decoded_ok=0` 必须写成
「链路已通、接收端未解开」）。所以页面顶部必须有健康条。

## 三、端到端实跑（`verify_ingest.py`）

真 UDP 回环、真 `TrapListener`、sqlite 落库、**不连设备、不占 162**。
发端用 PySNMP 造两个包：一个 `linkDown`（白名单内）、一个 `hwUserLogin`（白名单外）。
用 **`trap` 形态**而不是 `inform`：`inform` 会多一次 engineID discovery（多一个入站包），
入口计数就对不上 2 了。

命令：

```
cd backend && PYTHONPATH=. ./.venv/bin/python ../test/2026-11-06-trap-events/verify_ingest.py
```

读数：

```
packets_seen = 2, decoded_ok = 2, rejected = 0
counts: accepted=1, ignored_type=1，其余 0
reconcile.ok = true（两条对账都平）
buffer: written=1, pending=0, dropped=0, failed_batches=0
rows: [link_down / ifIndex=8 / GigabitEthernet0/0/2 / admin=1 / oper=2 /
       outcome=accepted / security_name=u1]
```

**两个关键点**：
1. 非白名单那条**不落行但计数**（`ignored_type=1`）——这正是 §3.3 第 0 条要求的形状：
   不刷列表、但不许让链路通不通变成不可观测。
2. `security_name=u1` 落下来了。这是 observer 抓的 `securityName`，
   现场 77 台用了**两组**凭据（B2 实查 `local=2`），没有它就归因不了「是哪组凭据收下的」。

## 四、达梦上的批量落库（开发库）

021 已执行：

```
CREATE TABLE trap_events …                                  [0.14s]
CREATE INDEX idx_trap_events_received …                     [0.04s]
CREATE INDEX idx_trap_events_port …                         [0.03s]
SELECT COUNT(*) … user_tables WHERE table_name='TRAP_EVENTS'  → 1
SELECT column_name, data_type … user_tab_columns              → 17 列
总耗时 0.41s
```

`flush_once()` 写真行（3 条）**0.05 秒**，IDENTITY 自增正常（id 1/2/3），
`query(limit=2)` 返回「2 行 / total 3」（total 是全集，不是这一页），
`count_by_outcome` = `{'accepted': 3}`。**试跑数据已清除**（`delete` 3 行，表清零）。

> 为什么不在真机上验：`snmp_engine_id` 仍 77/77 为 NULL，TRAP 一条也收不到；
> `netpulse-trap-listener` 服务也没装（`/etc/systemd/system/` 只有 5 个旧 unit）。
> 所以本轮能验到的上限就是「代码路径 + 达梦批量写」。

## 五、自检

| 项 | 结果 |
|---|---|
| `backend/tests/test_trap_events.py` | 31 条全过 |
| trap 相关（events/listener/throttle/usm_plan/usm/receive_path） | **104 条全过** |
| `test_dm.MigrationScriptTests` | 5 条全过 |
| `test_asgi_smoke` + `test_http_security` | 14 条全过（新端点挂在 `protected` 上） |
| 前端静态校验（`scripts/run-regression.sh fe`） | 9 OK / 3 SKIP / 0 FAIL |

## 六、单测抓到的一个真 bug

`flush_once()` 原先把 `session_factory()` 写在 `try` **外面**。连接池耗尽 / 库不可达 /
密码错这三种情况都是**工厂自己就抛**，而它在 try 外面时，那一秒的后台任务会直接死掉——
「库慢」于是升级成「接收端停了」。`test_flush_failure_keeps_the_rows_and_does_not_raise`
用 `def broken(): raise RuntimeError` 钉住了它。

## 七、没做的（别读大）

1. `purge_before()` 没接进维护任务。90 天保留现在只是**一个可调用的函数**，
   没有定时任务在删。接的时候要跟 §26.6 的 `status_cleanup` 放一起，别另起一个 beat 条目。
2. 真机没验：engineID 未回填、listener unit 未安装、`TRAP_LISTENER_ENABLED=0`。
3. `trap_events` 与 `trap_events.switch_id` 的「事后回填」没做：现在的 `switch_id`
   是接收时用源 IP 在内存快照里查的，IP 改过的那台会记成 NULL（页面退回显示 `source_ip`）。
4. 页面没有「按 MAC 查」入口——本期事件里没有 MAC，那是 MAC trap 的活（未做）。
