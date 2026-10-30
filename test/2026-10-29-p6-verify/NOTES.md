# 2026-10-29 P6 实点与端点名扫描

## 验证目的

1. `POST /api/v1/status/switches/{id}/probe` 为什么每次点「刷新这台」都是一个 500。
2. 「新前端 + 新后端」下设备状态详情抽屉（V7 §26.7）五段是否真的渲染。
3. 本仓库没有 HTTP 层测试，**端点函数体里引用了没 import 的名字**这类缺陷怎么在没有请求的情况下被发现。

## 环境与设备

- 本机 `python -m netpulse.main`，`http://localhost:8080`，达梦 DM8 开发库，77 台在册 `vendor=huawei`。
- 浏览器实点用 `admin` 账号（用户当场提供）；被点的那台是 `switches.id=111`（`192.127.241.26`，`4#3F_ICN`）。
- **只读动作**：SNMP GET `sysUpTime` + 一次 `/usr/bin/ping`，不写设备、不下发任何命令、不 `save`。

## 结论

1. **真因是缺 import，不是 `asyncio.run`。** `server.err.log` 的 traceback 落在 `httpapi.py:652`：
   `NameError: name 'probe_switch_status' is not defined`。P3 提交 `dc92d7f` 里这个端点就是坏的。
   `asyncio.run`（同步函数在事件循环里驱动 PySNMP）是修好 import 之后**紧接着会撞上的第二个**缺陷，
   两条都已修（`run_in_threadpool` + `session.rollback()`）。
2. **`scan_endpoint_names.py` 的作用与边界**：用 `dis` 取 `create_app` 每个端点闭包里的
   `LOAD_GLOBAL`，逐个查 `vars(netpulse.httpapi)` + `builtins`。它**只查名字解析**，
   不查参数个数、不查 SQL、不查权限——不能当 HTTP 测试用，只是「缺 import / 打错名字」这一类的兜网。
   属性名（`.get` 之类）不进 `LOAD_GLOBAL`，所以没有假阳性。
   **反向用例已配**：对 `git show HEAD:backend/netpulse/httpapi.py` 跑同一套逻辑，
   恰好报出 `['probe_switch_status']`；对工作区版本报「无」。
   工作区版本：`扫描到的全局名: 85 / 解析不出来的: （无）`。
3. **抽屉实点通过**（判据 6 的新后端分支）：列表 77 行全「采样过期」且无红色、停摆横幅出现（判据 3 第二次真实核到）；
   抽屉五段全渲染，`unreachable_hours` 已是 `{counts,from_at,to_at,days,buckets,offset_min}` 且 `offset_min=480` 原样回显，
   `summary.load_enabled` / `load_every_rounds` 到位，无 D17 报错条。
4. **★ 1h / 1d 桶 0 行**（`series?granularity=1h|1d` 返回空数组，5m 有行）：
   `netpulse.status_maintenance` 的 beat 没有进程在跑。**读侧算法是对的**（窗口里没桶就说「未采样」），
   缺的是部署。所以 24h / 7d / 180d 三列与时段分布图在 beat 起来之前永远是空。
5. **`LOAD_POLL_ENABLED` 默认 0 → 1**（用户 2026-10-29 拍板，依据 §15.11.1 三关全过）。
   连带要求测试夹具显式压 0，否则 `DmFixture` 的 10.255.8.x 会被真发 bulk walk。
6. **★ 第三个缺陷（10-30 早上复测时抓到）**：修好 import 并重启后，「刷新这台」**仍是 503**，
   19 毫秒返回 `{"code":503,"message":"nonce store"}` —— 根本没走到门控。真因是
   `services.probe_switch_status()` 用 `try: redis_client() except: None` 判 Redis 可用性，
   而 `redis_client()` **是惰性的**（docstring：连不上不抛），于是 `redis` 永远非 None、
   `RedisHostLock.try_acquire()` 抛 `StoreDown`。**本机 6379 没监听**（`ss -ltnp` 确认），
   所以「刷新这台 / 整网跑一轮 / 停采」三个写路径动作全部不可用。
   修法：拿锁前 `redis.ping()` 一次，连不上才回落 `MemoryHostLock`（§2.4「读可降级」）。
   反向可判定的单测：`test_dm.py::StatusStoreTests.test_probe_falls_back_to_memory_lock_when_redis_is_down`。
7. **「我已重启」不能当判据**：`ps -eo pid,lstart` 显示进程仍是 10-29 17:57:42 那个、
   `backend/.runtime/netpulse.pid` mtime 同为 17:57、`server.err.log` 里没有第二条
   `Started server process`，而 `services.py` 的 mtime 是 18:01:45 —— **晚于进程启动，说明跑的是旧代码**。
   查新代码是否生效就比这三样。

8. **★ 第四个缺陷（起 beat 后第一分钟抓到，2026-10-30）**：`status_maintenance` 的 `rollup_1h` 抛
   `TypeError: can't compare offset-naive and offset-aware datetimes`；`rollup_1d` 只回 `written=0`。
   成因：beat 传 aware UTC、`bucket_at` 读出来是 naive；单测全传 naive 常量所以全绿。
   修法：`status_rollup._naive()` 在三个任务入口归一；反向用例
   `test_dm.py::StatusStoreTests.test_rollup_accepts_aware_now_from_beat`（专门喂 aware `now`）。
   修复后 1h 写 1386 行、1d 写 154 行，重跑 `written=0`。
9. **部署补齐后 beat→worker 生产路径两次核到**：`celery call` 3.36 秒成功；
   08:31:21 beat 自动 `Sending due task status-maintenance`、worker 2.42 秒成功。
   Redis 用 `docker-compose.redis.yml`；worker 订阅 `collect`+`enforce`；
   **`SNMP_COLLECT_ENABLED` 保持默认关**，beat 只登记 `status-maintenance`。
10. **整网人工轮（判据 1 基线）**：77 台 114 秒，success 64 / unreachable 13（13 台 SNMP `sysUpTime.0`
    也无响应，门控顺序核过：ICMP 失败不会跳过 SNMP）。3172 online / ICMP 2ms / uptime 237056s。
    **三列百分比仍不显示**（每台只有 2 个样本、覆盖率 0.21%、`displayable=false`）——
    要出数必须让周期采集连续跑满窗口，这是时间问题、不是代码问题。

## 是否已回写 V7

**已回写**：

- V7 §26.9 落地状态段：判据 6 新后端分支已实点通过、判据 1 与旧后端分支仍未做、
  上面第 1 条（缺 import 的 500）与第 4 条（beat 缺口）都写进去了。
- V7 §26.8 开关表：`LOAD_POLL_ENABLED` 默认改 `1` 并写清前提；§15.11.1 的「开关」段同步。
- `AGENTS.md`：新增不可回退约束一条「新增或改动 HTTP 端点必须真发一次请求或跑本脚本」；
  第 20 行与 §15.11.1 那条约束的默认值表述更正。
- `CHANGELOG.md`：2026-10-29 17:53:58 一条（含对 17:32:29 那条归因的更正）+
  2026-10-30 08:00:39 一条（上面第 6、7 条：惰性的 `redis_client()` 让「读可降级」从不成立）+
  2026-10-30 08:33:12 一条（第 8–10 条：滚动时区缺陷、beat→worker 路径、整网基线轮）。
  第 6 条写进 V7 §26.9 的「实点抓到三处」清单，第 8 条成为第 4 条。

## 未做

- 判据 1（真机断电 → 一轮内 `unreachable`、恢复 → 一轮内回 `online`）：用户已授权停
  192.127.241.27（`test` 机，`switches.id=3172`）的电，基线轮已拿到 `online`，**等用户断电后跑第二轮**。
- 判据 6 的**旧后端分支**（要另起一个旧版进程才演得出来）。
- 停采 / 恢复按钮**没有点**：它会改 `switches.collect_paused`（影响那台设备进不进轮次分母），
  留给用户自己点，或明确授权后再点。
- **周期采集没开**（`SNMP_COLLECT_ENABLED` 仍为默认 0）：三列百分比要连续跑满窗口才出数，
  开不开是运维决定；beat 现在只跑 `status-maintenance`。
