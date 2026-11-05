# 2026-11-05 时区统一：T4 存量回填与验证脚本

对应方案：`NetPulse 时区统一整改方案 2026-11-05.md` §4.4（T4）。

## 这些脚本解决什么

`models.py` 里 4 列的时间由**数据库默认值**写（`switches.created_at/updated_at`、
`switch_status.updated_at`、`topology_node_layout.updated_at`），而达梦会话是 `+08:00`，
于是库里同一行有两套口径（实测 `switches id=3173`：`last_collect_time` 01:17 / `updated_at` 09:17）。

代码侧（T1/T2）与 DDL 默认值（T3）已经改成 UTC，**但存量那 77×2 行还是 CST**。
这里就是把它们整体前移一个时区。

## 执行顺序（硬约束）

**先回填 → 再重启新代码。** 顺序反了会把新写入的 UTC 数据也减掉 8 小时，而且事后
分不出哪些行被推错了两次。

```
1. backend/.venv/bin/python test/2026-11-05-timezone/preflight.py    # 只读预演
2. sudo systemctl stop netpulse-beat netpulse-worker netpulse-api netpulse-maintenance-worker
3. backend/.venv/bin/python test/2026-11-05-timezone/backfill.py --yes
4. backend/.venv/bin/python test/2026-11-05-timezone/verify_utc.py   # 新写入是否 UTC
5. sudo systemctl start ...（按方案 §6 第 8 步）
```

## 判据（回填前后必须翻转）

| 判据 | 含义 | 回填前 | 回填后 |
|---|---|---|---|
| a | `abs(datediff(ss, max(updated_at), max(last_collect_time)))` | ≈ 28800 | < 3600 |
| b | `abs(datediff(ss, max(updated_at), sysdate))` | < 3600（贴墙上钟） | ≈ 28800 |

用**极值**而不是逐行配对：离线 8 小时的设备、或「长期没采到但被管理员改过」的设备
天然有偏差，逐行判会误报。

## 脚本自己踩过的坑（改脚本前先读）

- **`since` 必须减窗口**：`recent_writes()` 第一版把 `since` 写成「现在」，计数恒为 0，
  而 0 会被读成「安静窗口」——这是最危险的一种错（回填与新写入交错）。
- **`task_runs.started_at` 是 UTC，`sysdate` 是本地钟**：用 `started_at > sysdate - 15/1440`
  查「最近 15 分钟」永远返回空集（2026-11-05 实际踩过）。
- **偏移量不写死 8**：从 `sessiontimezone` 读，部署机不是 +08:00 时写死会把方向搞反。

## 已执行的部分（2026-11-05 11:35）

- **T3a DDL 已改且已执行**：`sql/dm8/019_utc_defaults.sql` 的 23 条 `ALTER` 全部成功，
  库内 23 个非分区时间列默认值已是 `CURRENT_TIMESTAMP AT TIME ZONE 'UTC'`。
- **T3b 未执行**：4 个分区列（`API_IDEMPOTENCY` / `AUDIT_LOGS` / `DETECTION_EVENTS`
  / `DEVICE_LOCATION_HISTORY`）的 `ALTER` 留在 `020_utc_defaults_partition.sql`，
  维护窗口用 `measure_alter.py` 逐表量耗时后再决定。
  **方案里写的「2 个分区列」是错的**，实际 4 个（前两张表也是按月分区）。
- **T4 未执行**：需要停服务，留给维护窗口。

## 2026-11-05 14:10 维护窗口：T3b + T4 全部执行完毕

服务已停（无 uvicorn/celery 进程），达梦(5236)/Redis(6379) 在线。

**T3b 已执行**：`measure_alter.py --yes` 逐表跑完，4 列全部改为
`CURRENT_TIMESTAMP AT TIME ZONE 'UTC'`。耗时 API_IDEMPOTENCY 178ms / AUDIT_LOGS 161ms /
DETECTION_EVENTS **84ms（103 万行）** / DEVICE_LOCATION_HISTORY 112ms —— 再次证明
`ALTER ... MODIFY ... DEFAULT` 只改元数据。服务停着没有锁竞争，所以都是一次过。
核验：全库 **27 个时间列默认值为 UTC 表达式，裸 `CURRENT_TIMESTAMP` 归零**。

**T4 已执行，但改了做法。** 计划落笔（11:30 T3a）到实际回填（14:10）之间，老代码
又跑了 2.5 小时，库里口径**分叉**了，原版「整表平移」会写坏数据。实测：

| 列 | 实测状态 | 处理 |
|---|---|---|
| `switches.created_at` | 77 行全 CST（均建于 10-12，早于 T3a） | 全部 −8h |
| `switches.updated_at` | **73 行 CST + 4 行已 UTC**（id 2811/2818/2876/3173，停机前几秒写的） | 只平移 73 行 |
| `switch_status.updated_at` | **77 行全 UTC**（每轮采集 upsert 覆盖，T3a 后已按 UTC 落库） | **不动** |

`backfill.py` 已改为**按行守卫**：`switches.updated_at` 只平移
`datediff(ss, last_collect_time, updated_at) > 14400`（>4h）的行；`switch_status`
移出平移范围、只备份作证据。`rollback.py` 也改为**按主键从备份表还原**（不再反向 +8h，
那会把 4 行已 UTC 的也加错）。

回填后判据：`a_switches` 8830→3、`b_switches` 20572→29461（≈8h），`switch_status`
未动（7→7）。逐行核对：73 行平移 = 备份−8h（零偏差）、4 行 UTC 的 `updated_at` 未变、
`created_at` 正确前移、无未来时间、`switch_status` 与备份零差异。
`verify_utc.py` 通过（探针 `created_at` = Python UTC、与本地钟差 8h、已回滚）。

**教训**：这类「改了 DDL 默认值但要等维护窗口才回填」的操作，中间只要有服务在跑，
存量数据就会分叉。回填必须按行判据（用同表的 UTC 参照列），不能假设「整表一个口径」。

## 实测记录：`ALTER ... MODIFY ... DEFAULT` 的代价

影子表（2,000 / 20,000 行）上都是 ≈ 50ms → **确实只改元数据、不重写行**。
但生产上 `device_ledger` 等了 3~5 秒、`switches` 第一次直接 `-6407 锁超时`：
它要**排他锁**，碰到采集的写事务就得等。所以「几十毫秒」的前提是「那一瞬间没人写它」。
