# RUNBOOK.md — NetPulse 启停与运维执行手册

**给谁看**：要启动、停止、重启 NetPulse 的人与 AI Agent。

**什么时候必须读**：任何一次启停；改完代码或运行参数要生效；以及怀疑「服务在跑，但没采集」的时候。

**权威性**：**命令与判据以本文件为准**；设计与约束以 `NetPulse 轻量级网络准入产品设计与技术方案 V7.md` 为准（下文简称 V7），两者冲突时以 V7 为准并回来改本文件。每次改本文件必须记 `CHANGELOG.md`（带秒级时间戳）。

**最后核对**：2026-11-06 17:51，本机实跑，输出见 §3.5。17:43–17:51 专门复核了「整机重启后靠什么把服务拉回来」（结论见 **§2.1**）；那一轮还查出 §3.4 / §5.7 的**全局轮次锁判据已随 11-03 逐设备化失效**，以及 §6「整机下线」与 Redis 重启策略冲突，均已更正。

---

## 1. 全景：一共几样东西

| # | 组件 | 谁管 | 少了它的症状 |
|---|---|---|---|
| 1 | **达梦 DM8** `127.0.0.1:5236` | `docker-compose.yml` 的 `dm_NetPulse`（容器名 `dm8-NetPulse`），**`restart: "no"` = 手动启动**（2026-11-26），**不归 netpulse.sh** | `netpulse-api` 起不来：就绪门等 90 秒后退 1，`RestartSec` 循环重试 |
| 2 | **Redis** `127.0.0.1:6379` | `docker-compose.yml` 的 `redis`（容器名 `netpulse-redis-1`），**`restart: "no"` = 手动启动**（2026-11-26），**不归 netpulse.sh** | 界面能开、**采集零轮次**；worker/beat 卡在就绪门空转重试 |

> 依赖容器的 compose 文件 **2026-11-26 由两份合并为根目录一份** `docker-compose.yml`（原 `docker-compose.redis.yml` + `dm8/docker-compose.yml`，两份已删），**两个容器都改成 `restart: "no"`**。**开机后不会自己回来**，见 §6 的开机流程。
| 3 | `netpulse-api` | systemd | 界面与接口全没；**采集照跑**（worker 不依赖它） |
| 4 | `netpulse-worker` | systemd | beat 照投，**没人消费**；队列积压，采集停 |
| 5 | `netpulse-maintenance-worker` | systemd | 状态滚动 / 清理 / 告警摘要不跑，界面数字**停在某个时刻** |
| 6 | `netpulse-enforce-worker` | systemd | `ENFORCE_MODE=off` + `ENFORCE_DISPATCH=inline`（本机现状）时它本来就空转，**停了无影响**；只有 `apply` + `celery` 才需要它 |
| 7 | `netpulse-beat` | systemd | **什么都不投**：采集完全停，维护班车也停 |
| 8 | `netpulse-trap-listener` | systemd，**已在 `scripts/netpulse.sh` 的 `SERVICES` 里**（2026-11-27 人工拍板） | trap 事件不收；**不影响采集**。功能仍由 `TRAP_LISTENER_ENABLED=1` 控制，未开启时脚本拒绝 `start/restart`，避免半启动 |
| 9 | `netpulse-ops-worker` | systemd（2026-11-07 起**在** `SERVICES` 里） | `trap-target:apply` 一直停在 `applying`：消息进了 `ops` 队列但没人消费，**API 侧没有任何错误**（见 §5.8） |

**一句话**：3–9 是一个整体（脚本里的 `SERVICES`，共 7 个 unit），1–2 是脚本只检查、不负责启停的依赖容器。

**启动顺序**（3→7 的顺序已由 systemd 的 `After=` 与就绪门编码，1–2 必须人工确认）：

```
达梦 5236 ─┐
Redis 6379 ─┴→ netpulse-api ─→ worker / maintenance / enforce / beat
```

- **api 的就绪门只等 5236，不等 Redis**：Redis 不可用时读可降级、写必须拒绝（V7 §2.4），这时界面更要开着让人看见「采样过期 / 停摆」。把可降级的依赖做成启动前置条件，等于自己把它升级成致命的。
- **worker / beat / maintenance / enforce 的就绪门等 6379**：broker 断了它们无事可做，而 Celery 自带重连会让 `systemctl status` 永远 `active`——「进程活着但零轮次」正是最难查的形态，让就绪门退 1 反而可见。

**整机重启时谁负责把它们拉回来**（这是 §2.1 的前提，**2026-11-26 口径已变**）：`docker.service` 是 `enabled`，但**两个依赖容器都是 `restart: "no"`，Docker 不会替它们回来**——达梦与 Redis 从此**一律人工起**（`docker compose -f /opt/test/NetPulse/docker-compose.yml up -d`）。本机 2026-11-27 复核：其余六个 unit 均为 `enabled`，由 systemd 拉回；`netpulse-trap-listener` 已安装但仍是 `disabled`，需按 §5.1 通过脚本 `enable/start` 纳入。若某台机把其他 unit 设为 `disabled`，它不会自启，`status` 会因此返回 1（§5.2）。依赖没起时，开机后的默认形态就是本手册最难查的那一种：**unit 全 `active`、界面能开、采集零轮次**（api 卡在 5236 就绪门反复退 1，worker/beat 卡在 6379）——**别只看 `systemctl is-active` 判定链路是好的**，按 §6 的顺序先起容器再跑 §3 四条判据。

---

## 2. 日常：五条命令

```bash
cd /opt/test/NetPulse

./scripts/netpulse.sh status      # 只读。任何操作前先跑这个
./scripts/netpulse.sh start
./scripts/netpulse.sh restart
./scripts/netpulse.sh stop
./scripts/netpulse.sh logs --service netpulse-worker
```

- **必须走这个脚本**，不要 `systemctl start netpulse-api` 单起一个，也不要 `nohup python -m netpulse.main`：
  那两种都会得到「界面是新的、采集没跑」的半启动状态。要临时只看界面、不碰生产服务，用 `./scripts/netpulse.sh foreground --port 8091`（**它明确不含 worker/beat，周期采集不会跑**）。
- 需要 root；不是 root 时脚本自己套 `sudo`（本机已配 NOPASSWD）。
- `start` / `restart` 之前先过**依赖检查三层**（2026-11-26 改）：**容器在不在 → 起没起 → 宿主端口通不通**，两个依赖都要过才启动。缺什么直接打印该跑的命令（`docker compose -f docker-compose.yml up -d dm_NetPulse` / `… up -d redis`）。
  - 为什么不再只探端口：两个容器自 2026-11-26 起是 `restart: "no"`，**开机后没有策略会把它们带回来**，所以「端口不通」的常见原因就是「没人 up」；只报端口会把人引去查网络和设备。
  - 只查不动服务：`./scripts/netpulse.sh precheck`（开机后 / 交接前 / 怀疑「active 但没采集」时先跑它）。
  - **`--allow-no-redis`**：Redis 缺也允许起，用于「先把界面开着看『采样过期』」（V7 §2.4 的读可降级口径）。这条**不算启动成功**——worker/beat 的采集不会跑。达梦没有这个降级选项：api 一起来就全是错。
  - `--no-check` 只在「确认依赖在、但探测被环境挡住」时用。
- **`stop` / `restart` 会等很久**：Celery 收 SIGTERM 是**温关机**（跑完手上任务再退），`netpulse-worker` 与 `netpulse-enforce-worker` 的 `TimeoutStopSec=420`。
  **最长 7 分钟是正常的，不是卡死。绝对不要因为等不及就 `kill -9`**——见 §5.7。
- 新增 unit 时**只改脚本里 `SERVICES` 那一行**（`status`/`start`/`stop`/`restart`/`enable` 都遍历它）；手写名单漏一个，现象只是「那个队列从不消费」。

### 2.1 整机重启后：**不需要跑 `start`，更不要一开机就跑**（2026-11-06 复核）

**结论：依赖容器必须人工起；依赖就绪后，已 `enable` 的 unit 由 systemd 拉回，不需要再跑 `netpulse.sh start`。** 先执行 `docker compose -f /opt/test/NetPulse/docker-compose.yml up -d`（两个容器都是 `restart: "no"`），再由 systemd 拉起已 `enable` 的 unit——各自的 `ExecStartPre` 就绪门等 5236 / 6379，等不到就按 `Restart=always` 重试。本机 trap-listener 在按 §5.1 执行脚本 `enable/start` 前不会自启。

`./scripts/netpulse.sh start` 对这些已经 `active` 的 unit 是**幂等空操作**：2026-11-06 实测跑一次后，`netpulse-worker` 的 `ExecMainStartTimestamp` 前后都是 `Thu 2026-11-05 17:21:10 CST`，进程没被换掉。`netpulse-trap-listener` 自 2026-11-27 起也在 `SERVICES` 里，`start/stop/restart/status/enable` 都会覆盖它；但启动前仍要求 `/etc/netpulse.env` 显式设置 `TRAP_LISTENER_ENABLED=1`，否则脚本直接拒绝，避免其他服务先起来。若某台机的 enforce-worker 是 `disabled`，`start` 能补起它但不会改变自启状态，下次开机仍缺（§5.2）。

上次开机（2026-11-05 `uptime -s` = 17:20:11）的实录：`17:21:10` systemd 打印 `Started` 起 api / worker / beat，`maintenance` 的 `ExecMainStartTimestamp` 同为 17:21:10；`17:21:11` 就绪门打印「TCP 就绪：127.0.0.1:5236 / 6379」，**约 60 秒核心链路就自愈完成**；`enforce-worker` 是 `17:30:29` 才被人工起来的（`ExecMainStartTimestamp` 实证）。

```bash
# 开机后的正确动作
sleep 120                            # 或反复跑 status 等 7 个 unit 都 active
./scripts/netpulse.sh status        # 只读，反复跑安全
# 按 §3 四条硬判据验收；确实有 unit 没起来，才跑 ./scripts/netpulse.sh start
```

**为什么不能一开机就 `start`**：`prereqs()` 现在分三层查（容器在不在 → 起没起 → 1.5 秒 TCP 探测），**只有第三层的失败可能是假的**——达梦容器在跑但还没监听，脚本报「前置条件不满足」，而此时 systemd 正用自己的 90 秒就绪门等着、超时后自动重试，照着脚本报的错反复 `restart` 反而打断自愈（每次都可能触发 Celery 温关机，最长 420 秒）。反过来，**前两层报「容器不存在 / 没在跑」是真的**：`restart: "no"` 意味着开机后确实没人起它们，这条不会自己好，按 §6 先 `up -d`。确认依赖在、只是探测被环境挡住时才加 `--no-check`。

同理，刚开机时 §3.3 的「最近 5 分钟成功 0 台次」也是正常的：服务才起、due 刚被补采，**至少等 3~5 分钟**再拿这个数判「采集没在跑」。

---

## 3. 启动后的验收：四条硬判据

**`systemctl is-active` 全绿不等于起来了。** 2026-11-02 实测过「五个 unit 全 `active`、界面能打开、采集零轮次 **97 分钟**」——那 97 分钟里 74 分钟是整机停机、14 分钟是 Redis 没起，但当时从状态上看不出来。四条都过才算启动完成。

**开机场景的两个前置说明**：① 先按 §2.1 等 2 分钟，刚开机的 §3.3 台次数没有判据意义；② `status` 只要有**一个** unit 不是 `active` 就返回 1。本机 2026-11-27 复核：其余六个 unit 均为 `enabled`，正常开机应自动回来；trap-listener 仍需先按 §5.1 执行脚本 `enable/start`。若某台机把某个 unit 设为 `disabled`，开机后它不会自启，此时退出码 1 只表示「有 unit 没起来」，不代表核心链路坏了——用下面四条判据判，不要只看退出码。

### 3.1 界面与接口真的在响应

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/                  # 期望 200
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/api/v1/collect/freshness   # 期望 401
```

**`/api/v1/collect/freshness` 返 401 是对的**（未登录）；返 **404 = 这版后端没有这个端点**，多半是「静态文件已换、后端进程还没重启」——静态文件改了立刻生效、后端必须重启才换代码，「新前端 + 旧后端」是真实会出现的状态。

> `status` 若写「端口在听（PID 不可见；systemctl 显示 netpulse-api active）」，那是权限或命名空间导致 `ss` 看不到 PID，**不是服务没起**，用上面的 `curl` 判定。

### 3.2 beat 在投任务

```bash
./scripts/netpulse.sh status    # 看「beat 最近一次投递」
```

期望是每 10 秒一条 `Sending due task collect-huawei (netpulse.collect_dispatch)`。没有这一条 → 见 §7 第 1 行。

### 3.3 worker 在采

```bash
./scripts/netpulse.sh status    # 看「最近 5 分钟成功 N 台次」
```

期望 N > 0。本机 77 台在册、`W=10`、`P=150`，实测 5 分钟约 **140 台次**。**开关是 1 而这里是 0 = 采集没在跑**，按 §7 查。例外：**刚开机的头 3~5 分钟**这个数天然是 0（§2.1），那时先按 §3.2 / §3.4 判。

### 3.4 排程与在跑（Redis）

```bash
docker exec netpulse-redis-1 redis-cli ZCARD netpulse:collect:due                  # ≈ 在册台数（本机 77）
docker exec netpulse-redis-1 redis-cli HLEN  netpulse:collect:inflight             # 0..W（本机 W=10）
docker exec netpulse-redis-1 redis-cli ZCARD netpulse:collect:inflight_exp         # 与 inflight 同数
docker exec netpulse-redis-1 redis-cli GET   netpulse:collect:dispatch:heartbeat   # epoch 秒，300 秒内应有更新
```

- `due` 比在册台数**少几台是正常的**：正在跑的那几台已从 due 摘出、在 `inflight` 里。
- **`inflight` 是 hash，不是 set**：用 `SCARD` 会报 `WRONGTYPE`，那不是故障。
- ⚠️ **`netpulse:collect:round` 不要再拿它当判据**（2026-11-06 更正）。全局轮次锁是「整轮」时代的产物，11-03 逐设备化后 `RoundLock` / `RoundRenewer` 只剩 `host_lock.py` 里的类定义，**生产路径没有调用点**（`poll_switch_task` 不传 `round_lock`）；这个 key **恒为空**，本机 `TTL` 实测 `-2`（键不存在）。旧版写「有值 = 有一轮在跑、接近 1800 是残锁」是骗人的，会让人干等 30 分钟而漏掉真正原因。真正会残留的是 `netpulse:hostlock:{id}` 与 `inflight_exp`，见 §5.7。
- 开机后 `inflight` / `inflight_exp` 会从 RDB 带回旧条目，但 `reap()` 按**绝对 epoch** 比对，`collect_dispatch` 第一跳（10 秒内）就把过期的清掉并把 `due` 提前，**不需要人工干预**。

### 3.5 本机历史实录（2026-11-06 17:35，可作对照；当时 trap 尚未纳入 SERVICES）

```
  netpulse-api     active（开机自启：enabled）
  netpulse-worker  active（开机自启：enabled）
  netpulse-enforce-worker active（开机自启：disabled）
  netpulse-maintenance-worker active（开机自启：enabled）
  netpulse-beat    active（开机自启：enabled）
  Web 监听：端口 8080 在听（PID 不可见；systemctl 显示 netpulse-api active）
周期采集：开（SNMP_COLLECT_ENABLED=1，P=150 秒；改 P 不用重启 beat，改开关要重启 beat）
  beat 最近一次投递：
    … Scheduler: Sending due task collect-huawei (netpulse.collect_dispatch)
  worker 最近一次采集（poll_switch）：
    … Task netpulse.poll_switch[…] succeeded in 7.9s: {'dispatched': True, …}
    最近 5 分钟成功 140 台次
```

17:51 复测：`/`=200、`/api/v1/collect/freshness`=401、5 个 unit 全 `active`、`status` 退出码 0、「最近 5 分钟成功 139 台次」——判据仍成立。同一台机器上 `Web 监听` 那行在 17:51 变成了「端口 8080，PID 3717965」（能看见 PID 了）：**PID 可见性随提权 / 命名空间变化，两种输出都正常**，判「界面在不在」只用 §3.1 的 `curl`。

---

## 4. 改了什么 → 重启什么

**这一节是「避免遗漏」的核心**。判断方法是问两个问题：这份代码/配置**在哪个进程里**，它**什么时候读**。

| 改动 | 必须做什么 | 为什么 |
|---|---|---|
| `frontend/static/*`（html/js/css） | **什么都不用做**，刷新浏览器 | `StaticFiles` 每次请求读盘 |
| 后端 Python（`httpapi*` / `*_service` / 接口） | `restart` | 代码在 import 时加载 |
| 采集 / 结算 / 落库（`collect_worker` / `collect_store` / `collect_schedule` …） | `restart`（worker 必须换） | 只重启 api 不会换采集代码——这是「界面新、采集旧」的经典成因 |
| Celery 任务签名 / `task_routes` / `beat_schedule()` | `restart`（beat 必须换） | `beat_schedule()` 在 **import 时求值一次** |
| `/etc/netpulse.env` 任意一行 | `restart` 全部 7 个 | 环境变量只在启动时读一次 |
| `SNMP_COLLECT_ENABLED` 0↔1 | **`restart` beat**（worker 一起更稳） | 它决定 beat 要不要注册采集看门狗 |
| `collect_replicas.json` 的 `period_sec`（P） | **不用重启**，下一轮生效 | 每轮结算时现读（2026-11-03 起） |
| `collect_replicas.json` 的 `value`（W） | 改 unit 的 `--concurrency` + `daemon-reload` + `restart` worker | 两处必须相等，**只改一处等于没改** |
| `scripts/systemd/*.service` | `cp` 到 `/etc/systemd/system/` + `daemon-reload` + `restart` 对应 unit | systemd 读的是 `/etc` 那份 |
| `sql/dm8/*.sql` | 手工按编号执行，**不重启** | 建表脚本不由服务加载 |
| 依赖（`requirements.txt` / wheels） | 装进 `backend/.venv` 后 `restart` | — |

> **`restart` 一律指 `./scripts/netpulse.sh restart`**（一次换 7 个）。只重启其中一个时用 `sudo systemctl restart netpulse-xxx`，并确认改动确实只影响那一个。

---

## 5. 七个最容易漏的点

### 5.1 `netpulse-trap-listener` 已纳入 `SERVICES`，但功能仍需显式开关

2026-11-27 人工拍板后，`start/stop/restart/status/enable` 都覆盖 trap 接收端，不再需要单独 `systemctl` 启停。功能仍由 `TRAP_LISTENER_ENABLED=1` 控制：未开启时进程会干净退出，因此脚本在 `prereqs()` 里提前拒绝 `start/restart`，避免其他 unit 已启动、trap 却退出这种半启动状态。

**恢复顺序固定为：开关 → 防火墙 → 依赖就绪 → enable/restart → 基础验收**。不要只改仓库模板或只执行 `start`。**恢复接收端不以「哪台设备能发」为前提**——它只管起来、在听；有设备发就能收到，没有就在那监听等着，页面空列表显示「接收端在跑，但一个包都没收到」是已知形状，不是故障。端口两处一致即可：`TRAP_LISTEN_PORT` / firewalld 放行。设备发不发（`target-host` + `notify-view`）与宿主机 UDP/162 → 本机 4162 的转发只影响「端到端有没有事件」，是可选验证，见本节末尾。

```bash
cd /opt/test/NetPulse

# 1. 显式开启 trap；不要 cp 仓库模板覆盖现网 env
sudoedit /etc/netpulse.env
#    TRAP_LISTENER_ENABLED=1
#    TRAP_LISTEN_PORT=4162

# 2. 放行防火墙 UDP（脚本同时写运行时与 permanent）
sudo bash scripts/open-trap-firewall.sh 4162
sudo firewall-cmd --zone=public --query-port=4162/udp
sudo firewall-cmd --permanent --zone=public --query-port=4162/udp

# 3. 起依赖容器并等 5236/6379 真的可连（up -d 返回不代表端口已开）
docker compose -f /opt/test/NetPulse/docker-compose.yml up -d
bash scripts/netpulse-wait-tcp.sh 90 127.0.0.1:5236 127.0.0.1:6379
sudo ./scripts/netpulse.sh precheck

# 4. env 已修改：设置开机自启并 restart 全部 7 个 unit
sudo ./scripts/netpulse.sh enable
sudo ./scripts/netpulse.sh restart
#    Celery 温关机最长等 420 秒；不要 kill -9。

# 5. 基础验收——不需要任何设备参与（journald 对普通用户不可见，必须 sudo）
systemctl is-active netpulse-trap-listener
systemctl is-enabled netpulse-trap-listener
sudo ss -lunp | grep -E ':4162[[:space:]]'
sudo journalctl -u netpulse-trap-listener -n 30 --utc -o short-iso --no-pager
#    等价：sudo ./scripts/netpulse.sh logs --service netpulse-trap-listener
#    期望：「USM 注册：{'local': N, 'device': M}；…；失败：0」+「trap listener 监听 UDP/4162」
#    后一行打在 bind 之前，「在听」只认 ss。M 为 0 = engineID 没回填，不算恢复完成。
#    再隔 ≥ 10 秒读两次 GET /api/v1/trap/stats：published_at 推进、reconcile.ok=true。
#    packets_seen=0 时页面写「接收端在跑，但一个包都没收到」，是正常态。
```

**恢复完成的判据就是步骤 5 这几行**。`packets_seen` 是进程内累计值，没有设备在发时它就是 0——**0 不算未恢复**。`active` 但 `published_at` 不推进 / 页面「从未上报」是 listener 写不到 Redis：回步骤 3 起好 Redis 再 `sudo systemctl restart netpulse-trap-listener`，**不回滚**。

`start` 只补起当前未 active 的 unit，**不会把已 active 的 unit 切换到新 env，也不会设置开机自启**；只有确认 env 未改、仅 listener 处于 inactive 时才能用 `start` 补起，随后仍要单独 `enable`。修改 `/etc/netpulse.env` 后按 §4 的表执行 `restart`。

**env 可读性说明**：`root:root 600` 是 `install_hint` 的正常形态，systemd 由 PID1 以 root 读取 `EnvironmentFile=`，再降级到 unit 的 `User=`，unit 本身不受影响。**2026-11-29 起脚本自己处理这件事**：`env_value()` 直接读不到时改试 `sudo -n cat`（非交互，不会卡在口令提示上），仍失败才报「读不到（`sudo_denied`）」并显式给出处置——**报的是「读不到」，不是「开关没开」**（旧实现把两者折成同一个空值，会把已经 `=1` 的键报成 `0`，`precheck` 还会挂一句「先起依赖容器」的假归因，均已修）。日常仍建议 `sudo ./scripts/netpulse.sh ...`；读不到时**不要靠放宽 env 权限解决**。反向用例：`test/2026-11-29-trap-no-events/check_env_value.sh`（`scripts/run-regression.sh scripts`）。

**端到端验证（可选，不属于恢复）**：只在需要证明「设备发了 → 落库了」时做。它依赖两样本包管不了的东西——宿主机 UDP/162 → 本机 4162 的转发（本机是 VMware 虚拟机，这条转发在本机内查不到、也改不了，只能在本机 `sudo tcpdump -ni any udp port 4162` 挂着、让授权测试机真发一次）与设备侧 `target-host` + `notify-view`（§21.6 的下发能力，默认关，是另一份授权，这里只读核、不下发）。做法：在授权测试机（`.26` `id=111` 或 `.27` `id=3172`，留档里只有这两台配过）上只读核 `display snmp-agent target-host` / `ping 192.127.32.11` / `display current-configuration | include notify-view` / `display trapbuffer`，然后在一个 `role='user'`、`mac_count=0` 的口上插拔一次（拔下约 2 秒再插回，验证快速恢复；`link_down`/`link_up` 按事件类型分开去抖，不互相合并；listener 重启后 ≥ 60 秒再做）。预期 `trap_events` 新增两行 `accepted`、`switch_id`/`source_ip` 对得上，`rejected = packets_seen − decoded_ok` 增量为 0。完整判据、计数伴生与分诊表见 `test/2026-11-29-trap-no-events/NOTES.md` §六 C。

`netpulse.sh status` 会显示 trap-listener，`stop/restart` 也会停/重启它。若确实要单独停用 trap，先把 `TRAP_LISTENER_ENABLED` 改成 `0`，再执行 `sudo systemctl stop netpulse-trap-listener`；此时 `netpulse.sh status` 会因这一个 unit 非 `active` 返回 1，这是预期行为，不要为了消除红色把它重新开启。

**回滚口径（2026-11-29 定）**：**只有 listener 进入重启循环（`NRestarts` 持续增长 / journal 每 5 秒一条 `Started`·`Failed`）才回滚**，且先看 journal 最后一条异常——5236 / 6379 连不上是依赖没起，回步骤 3，不回滚。`active` 且端口在听只是没事件，是期望状态，**保留**——恢复已完成，要不要追「设备为什么没发」看上面的端到端验证。回滚顺序固定：`stop` 止血 → 开关改回 `0` 并 `sudo systemctl restart netpulse-trap-listener`（它读到 0 干净退出）→ `disable` → 防火墙 `--remove-port=4162/udp` 运行时 + permanent 各一次 → 重跑预检与 §3 判据对照。开关只有 listener 读，其余 6 个 unit 不用动；**开关为 0 时 `netpulse.sh restart` 会被拒，回滚只能直接 `systemctl`**；不要 `docker compose down`、不要 `kill -9`。逐项命令与验收见 `test/2026-11-29-trap-no-events/NOTES.md` §六 A.2。

**★ 2026-11-07 新增判据「注册上几台」**（`netpulse:trap:registration`）：USM 注册摘要以前只在
journald 的启动行里，界面读不到——`device: 77` 与 `device: 0` 在页面上同形。现在 listener 每写一次
计数快照就一并写这个键，`GET /api/v1/trap/stats` 的 `data.published.registration` 能读到：

```bash
docker exec netpulse-redis-1 redis-cli get netpulse:trap:registration
# 重启到新代码后期望（三个字段，别漏 devices_without_engine_id）：
# {"registered": {"local": 2, "device": 77}, "skipped": {}, "devices_without_engine_id": 0}
# 这是 trap_usm.describe() 的原样输出；少一个字段说明读的不是同一份摘要。
docker exec netpulse-redis-1 redis-cli get netpulse:trap:count:published_at   # 先看快照是不是新的
journalctl -u netpulse-trap-listener -n 20 --no-pager | grep 'USM 注册'       # 再对启动行
```

**读出来是 `nil` 不等于「注册 0 条」**：可能是旧代码 listener 在跑（根本不写这个键）、Redis 挂了、
或快照早就不刷新了；接口里字段为 `null` 同样是「不知道」，**不许折成 `{'device': 0}`**。
**改了 `switches.snmp_engine_id` 必须重启本 unit**：USM 注册只在 `main()` 里算一次，
不重启的话库里 77/77 也没有任何效果。若同时改了 `trap_stats.py`，**api 也要一起重启**
（`sudo systemctl restart netpulse-api netpulse-trap-listener`）——只有这两个进程 import 它，
别为此跑 `netpulse.sh restart`。

**批量下发前的离线预筛（2026-11-07）**：`python -m netpulse.trap_readiness` 逐台判
「补 `notify-view` 够不够」，加 `--all` 看明细、`--json` 给机器读。

```bash
cd /opt/test/NetPulse/backend && .venv/bin/python -m netpulse.trap_readiness
```

**它不连设备、不写库、不下发**：`config_push.dry_run` 读的是 SSH 实时配置，
这里读的是 `config_backups` 的最后一份（本机 75 份停在 10-19、2 份 10-28），
结论一律是「截至最后一份备份」，**不许当成此刻的设备状态**。
本机实测 `one_line_candidate 74 / needs_view_setup 3 / notify_view_present 0`，
`needs_view_setup` 是 `851` / `853` / `2876`（group 行连 `read-view` 都没有）。
**草稿恒为不可执行**（`executable=false` + `verification_pending=true`），
预筛结果不是下发许可；第二个指令包尚未注册（V7 §21.6.5、PLAN §8 第 4 条）。

### 5.2 `netpulse-enforce-worker` 的开机自启由部署决定

本机 2026-11-27 实况：`is-active=active`、`is-enabled=enabled`。`ENFORCE_DISPATCH=inline` 时它仍然空转，是否保留开机自启属于部署决策，**agent 不要擅自 `enable` 或 `stop`**：

- 要它在开机时也起：`sudo systemctl enable netpulse-enforce-worker`（先确认这真是需要的）。
- 要它与「`ENFORCE_MODE=off` + `ENFORCE_DISPATCH=inline`（代码缺省）」的现状一致：`sudo systemctl stop netpulse-enforce-worker`（它空转但不影响正确性）。

**历史开机证据**（2026-11-06 查 `ExecMainStartTimestamp`）：上次开机 17:20:11，其余 unit 17:21:10 自动起来，而它当时是 **17:30:29 才被人工启动**——也就是说「`disabled` 时开机不自启」不是理论风险，已经发生过一次。若某台机仍设为 `disabled`，后果是 `status` 因它 `inactive` 而**返回 1**，但不影响核心链路；`./scripts/netpulse.sh start` 能把它补起来，**却不会 `enable`**，下次开机照样缺。别把「跑一次 start 之后全绿」当成修好了。

### 5.3 `/etc/netpulse.env` 与仓库模板**已经不同**，不要 `cp` 覆盖

2026-11-29 只读复核：本机 `/etc/netpulse.env` 为 `root:root 600`；运行中 api 进程的环境
（api 启动时间晚于 env 文件修改时间）显示 `TRAP_LISTENER_ENABLED=0`、`TRAP_LISTEN_PORT=4162`，
而仓库模板是 `TRAP_LISTENER_ENABLED=1`。本机还有
`COLLECT_TERMINAL_ONLY_LEDGER=all`、`COLLECT_EVENT_DEDUPE=all`（写放大改造**已全网开**），
模板里为空（=关）。

**不要 `cp` 模板覆盖现网 env**：会把现场参数替换成装机默认值，且不会替你完成 firewalld、
`enable` 或 `restart`。改参数用 `sudoedit /etc/netpulse.env`；按 §4 的表，env 改动后
`restart` 全部 7 个 unit。属主 `root:root 600` 是正常形态，不要为了脚本可读而放宽权限——
2026-11-29 起 `scripts/netpulse.sh` 对读不到的情况自动试 `sudo -n cat`，失败就按「读不到」报处置（§5.1）。

### 5.4 「P」和「采集开关」是两件事，而且仓库里还有旧注释

- **改 `P`（`period_sec`）：不用重启 beat**，下一轮生效。beat 只投固定的 10 秒看门狗，`P` 由结算时现读。
- **改 `SNMP_COLLECT_ENABLED`：必须重启 beat**，因为它在 `beat_schedule()` 里决定要不要注册看门狗。
- ⚠️ **`scripts/systemd/netpulse-beat.service` 的注释仍写着「改 P 之后必须重启 beat」，那是 2026-11-02 锚定排程之前的口径**，V7 §11.1 已更正。以本文件为准，别照着旧注释做多余动作（多重启一次 beat 不坏，但没必要；真正会打断采集的是 `restart` 里的 worker 温关机）。

### 5.5 `W` 与 `--concurrency` 是同一件事的两个副本

`W`（`backend/.runtime/collect_replicas.json` 的 `value`）与 unit 里的 `--concurrency=10` **必须相等**：

- `W` > 进程数：多出的任务在队列里排队 → `inflight` 租约到点被 reap → **重复派发**。
- `W` < 进程数：进程空转。

跑 `scripts/deploy-worker-prefork.sh` 会一起改；手改必须两处都改，然后 `daemon-reload` + `restart netpulse-worker`。

### 5.6 要在同一个库上跑批量写（含 DM 单测），先停采集

V7 §4.3.8 记过「7.2 秒拖到 435.9 秒」；2026-11-04 更出过事故：`unittest discover` 卷进 `test_dm.py`，它的 `tearDown` 按水位线删 `task_runs`，把当时**真机的行删了约 55 行**，而界面看不出异常。

```bash
# 安全顺序：两班都停（maintenance 也在写库）
sudo systemctl stop netpulse-beat netpulse-worker netpulse-maintenance-worker
# … 跑批量写 / 单测 …
./scripts/netpulse.sh start
```

`test_dm.py` 现在有闸门（`task_runs` 最近 300 秒有写入就整批 SKIP），但**SKIP 不算通过**，别拿它当「跑过了」。

### 5.7 断电 / 强杀之后：真正会残留什么（2026-11-06 整节更正）

**整机重启可能是「断电式停机」**：正常 `reboot` 时 systemd 会向各 unit 发 SIGTERM 并等各自的 `TimeoutStopSec`（worker / enforce 显式写了 420 秒；`/etc/systemd/system.conf` 里注释掉的全局缺省 90 秒只作用于没显式设置的 unit），Celery 来得及温关机释锁。但强制重启、长按电源，或某台设备卡住超过 420 秒被 SIGKILL，锁就来不及释放。Redis 的 RDB 在 docker 匿名卷 `/var/lib/docker/volumes/…/_data`（`appendonly=no`，`save 3600 1 300 100 60 10000`），**机器重启会保留**（容器没被删，重启后 `start` 仍挂同一个卷），所以锁会被带回；RDB 的 TTL 按绝对时间存，重启时已过期的直接不加载。

> **⚠ 但「`down` 之后 `up` 会带回」是错的（2026-11-26 实测更正）。** `docker compose down` 不带 `-v` 时**不删**那个匿名卷——它只是变成孤儿卷留在磁盘上（`docker volume ls -f dangling=true` 查得到一个 10-28 建的 `com.docker.volume.anonymous`）。可 `up -d` 重建容器时**没有「上一个容器」可取**，于是挂的是一个**全新的空匿名卷**：`down` + `up` 等于 Redis 从零开始，锁 / `due` 排程 / `inflight` / `urge` / 告警去重键全丢。**要停一段时间用 `docker compose stop`，别顺手 `down`**；已经 `down` 过，就按 §3 重新确认排程而不是假设状态还在。

会残留的三样，影响都比旧口径小得多：

| 残留 | 后果 | 自愈 |
|---|---|---|
| `netpulse:hostlock:{switch_id}`（TTL 300 秒） | 只挡**那一台**，最长 5 分钟；停机超过 5 分钟则早已过期 | 等 TTL |
| `netpulse:collect:inflight` / `inflight_exp` | 开机瞬间看着「有任务在跑」 | `collect_dispatch` 每 10 秒一跳的 `reap()` 按绝对 epoch 回收并把 due 提前，**第一跳就清掉** |
| `netpulse:collect:due`（score 是绝对 epoch） | 停机期间全部变 overdue → 开机后一次**全量补采** | 正常行为，受 `room = W − inflight` 限流，不是重复派发故障 |

即使 Redis 数据**整个丢了**也能起来：`collect_dispatch` 里 `due_total == 0` 会走 `seed_if_empty()` 按在册设备补种，另有每 60 秒一次的 `reconcile_due()` 对账补种（2026-11-05 B3-1）。**不需要人工往 Redis 里写任何键**。

**旧版这条已不成立**：~~全局 `netpulse:collect:round` 残锁让采集 30 分钟不恢复、beat 全是 `round_busy`~~。它是「整轮」时代的锁，逐设备化后生产路径不再调用（§3.4），`collect_health.round_lease_sec()` 也只剩单测在测。旧文档把这条同时写进了 §3.4 / §7 / §8，危害是让人**干等 30 分钟**，而真正原因往往是 Redis 根本没起（§6）。

判据（查真正存在的东西）：

```bash
docker exec netpulse-redis-1 redis-cli --scan --pattern 'netpulse:hostlock:*' | wc -l
docker exec netpulse-redis-1 redis-cli HLEN  netpulse:collect:inflight
docker exec netpulse-redis-1 redis-cli ZCARD netpulse:collect:inflight_exp
```

**只能等 TTL 自己过期，绝对不要 `DEL` 任何锁 key**——那是绕过 owner 比对去删别人的锁。per-host 锁最长 5 分钟；**超过 5 分钟还挡着就别再等了**，去按 §7 第一行查 Redis 连通性与 beat 是否在投。

### 5.8 `netpulse-ops-worker` 是本批次才装的，**而装它必须在宿主机的真 root 下做**（2026-11-07）

`ops` 队列（`trap_target_apply`）是 2026-11-07 才有的第 5 个常驻进程。**没装它时，
`POST …/trap-target:apply` 会一直停在 `applying`**——消息进了 `ops` 队列但没人消费，
API 侧看不出任何错误（这正是 `deploy-ops-worker.sh` 开头那句注释说的形态）。

装它只有一条命令，但**必须在宿主机执行**：

```bash
sudo bash /opt/test/NetPulse/scripts/deploy-ops-worker.sh
```

**为什么不能在受管 shell 里装**（2026-11-07 实测，省得下次又试一遍）：本机受管 shell 是
`uid=0` 但 **`CapEff=0000000000000000`（能力位全丢）**，而 `/etc/systemd/system` 的属主是
`nobody:nobody`、`/etc/netpulse.env` 同理 ⇒ **写 `/etc` 一律 `Permission denied`**。
同一个原因还让 `sudo` 不可用（`/etc/sudo.conf`）与 `runuser -u xumai` 报
`无法设置 组: Operation not permitted`（没有 `CAP_SETGID`）。**所以「能 `systemctl restart`
不等于能装 unit」**：前者走 D-Bus 操作已有 unit，后者要新建文件。

部署脚本已按这两条改成「`runuser` 不可用就退化成本用户自检」+「写不了 `/etc` 就在第 2 步早失败
并打印正确命令」，**不再是那种看起来像"用户不存在"的静默卡住**。

装完的两条验收（缺一条都不算装了）：

```bash
systemctl status netpulse-ops-worker --no-pager | head -5     # active (running)
journalctl -u netpulse-ops-worker -n 40 --no-pager | grep -i "queues"   # 只应有 ops
```

只想临时确认「这个队列有人消费」而不装 unit，可以前台跑 30 秒看 banner 里的 `[queues] ops`
（2026-11-07 实跑过这条：`Connected to redis://127.0.0.1:6379/0` → `ready` → `[queues] .> ops`）。
**但临时跑出来的进程不要留着**——它与将来 systemd 拉起的那个是同一队列上两个消费者。

---

## 6. 停机的四种粒度

| 目的 | 命令 | 影响 |
|---|---|---|
| 只想停采集，界面留着看 | `sudo systemctl stop netpulse-beat netpulse-worker` | 界面与历史照常；`due` 不再推进 |
| 维护（改库 / 改 schema / 批量写） | 上面 + `netpulse-maintenance-worker` | 见 §5.6 |
| 全停（保留依赖） | `./scripts/netpulse.sh stop` | 7 个 unit 全停；达梦与 Redis 照跑 |
| 整机下线 | 全停 + `docker compose stop`（一份 `docker-compose.yml`，两个服务） | Redis / 达梦也停；**⚠ 现在两个容器都不自启，见下方警告** |

> **⚠ 2026-11-26 起这一行的后果变了：两个容器都是 `restart: "no"`，开机后达梦和 Redis 都不会自己回来。**
> 合并前是「Redis `unless-stopped`（人工 `stop` 过就不回来）+ 达梦 `always`（会回来）」，开机后是「库在、broker 没起」；
> 现在两个都不回来 —— 而 7 个 systemd unit 是 `enabled` 的，于是开机后必然出现 §7 第一行那种最难查的形态：
> **unit 全 `active`、界面能开、采集零轮次**（api 卡在 5236 就绪门反复退 1，worker/beat 卡在 6379）。
> `netpulse.sh start/restart` 的 `prereqs()` 会拒绝在依赖不通时继续，不会照样打印「已启动」；只有 §3.3 / §3.4 能确认采集真的在跑。
>
> **开机后的固定顺序**（没有别的路，策略已经不做这件事了）：
> `docker compose -f /opt/test/NetPulse/docker-compose.yml up -d` → `./scripts/netpulse.sh precheck`（把「容器在不在 / 起没起 / 端口通不通」一次查完）→ 等约 2 分钟 → `./scripts/netpulse.sh status` + §3 四条判据。
> **停一段时间请用 `stop`（保住 Redis 匿名卷，见 §5.7 的更正），确认要销毁容器才 `down`。**
> 无论走哪条路，开机后都按 §2.1 跑一次 `status` + §3 四条判据。

**想干净地停（不留队列积压）**，按依赖反序手动停：

```bash
sudo systemctl stop netpulse-beat                                                  # 1 先断投递
sudo systemctl stop netpulse-worker netpulse-enforce-worker netpulse-maintenance-worker   # 2 温关机
sudo systemctl stop netpulse-api                                                   # 3 最后关界面
```

`netpulse.sh stop` 是一次并行停 7 个，日常够用（消息留在 Redis，重启后消费）。

**不要用 `disable` 代替 `stop`**：`disable` 只取消开机自启，进程还在跑。反之 `stop` 不改变开机自启——所以 `stop` 之后重启机器，服务会自己回来（`enable` 过的那些）。

---

## 7. 症状 → 先查哪

| 症状 | 按顺序查 |
|---|---|
| 服务全 `active`、界面能开、**采集零轮次** | ① `docker ps` 里 Redis 在不在、6379 通不通（**2026-11-26 起两个容器都是 `restart: "no"`，开机场景第一个要怀疑的就是「没人起它们」**，§6；一条命令把三层查完：`./scripts/netpulse.sh precheck`）② `/etc/netpulse.env` 的 `SNMP_COLLECT_ENABLED=1` ③ beat 启动后有没有「Sending due task collect-huawei」④ `inflight_exp` / `hostlock` 残留（§5.7，最长 5 分钟）⑤ `journalctl -u netpulse-worker -n 50` 有没有 `Errno 24`（fd 上限） |
| `netpulse-api` 起不来、反复 restart | `journalctl -u netpulse-api -n 50`：就绪门会打「等待 90s 超时，仍未就绪: 127.0.0.1:5236」；再确认达梦容器 |
| `status` 说「端口被别人占着」 | 先 `curl http://127.0.0.1:8080/`：**200 就是 PID 不可见的显示问题**，不是被抢 |
| worker 日志全是 `Too many open files` | `LimitNOFILE=65535` 是否在 unit 里；`ls /proc/<pid>/fd \| wc -l` 与对端是不是全指 6379 |
| 界面数字停在某个时刻 | `netpulse-maintenance-worker` 在不在（滚动/清理/摘要都在它那班车上）；api 只是读库 |
| 重启后采集迟迟不恢复 | 先按 §6 查 Redis 是不是被人工 `stop` 过没回来；再看 `inflight` / `hostlock` 残留（§5.7，**最长 5 分钟**，不要按旧的「30 分钟残锁」干等）；不要急着重启第二遍 |
| 开机后 `status` 返回 1、有 unit `inactive` | 先看是哪一个 unit；若是部署时有意设为 `disabled` 的 unit（§5.2），开机后需要 `start` 补起，但它不会因此变成开机自启。再用 §3 四条判据确认核心链路 |
| 刚开机「最近 5 分钟成功 0 台次」 | 服务才起、due 在补采，等 3~5 分钟再看（§2.1）；仍为 0 才按本表第一行查 |
| 阻断没下发 | 先看 `ENFORCE_MODE`（`off` 只判定，`enforce_held`）；再确认 `netpulse-enforce-worker` 只在 `apply`+`celery` 时才需要 |
| trap 收不到 | ① `netpulse.sh status` 里 trap-listener 是否 `active`（§5.1）② `TRAP_LISTENER_ENABLED=1` ③ 端口三处是否一致 ④ firewalld 放行（`--add-port` 必须带 `--permanent`，否则重启即失效） |
| 前端报「契约自检失败 / 整块不画」 | 后端是旧代码：静态立即生效、后端要 `restart` |

---

## 8. 禁止事项（每条都对应过一次真实事故）

1. **不要**用 `systemctl` 单起一个 unit 或 `nohup` 起 Web 来代替 `start` —— 半启动。
2. **不要** `kill -9` 采集/阻断 worker —— 会留 `netpulse:hostlock:*`（TTL 300 秒）与 `inflight` 租约，个别设备最多晚 5 分钟才被重新采；更麻烦的是强杀会打断正在落库的一轮。
3. **不要**在采集运行时跑 DM 批量写（含 `unittest discover`）。
4. **不要**用仓库模板 `cp` 覆盖 `/etc/netpulse.env` —— 会静默关掉已开的灰度。
5. **不要**只改 `--concurrency` 或只改 `W` —— 两处是一件事。
6. **不要**给 Python 解释器 `setcap`、不要改 `sysctl`（ICMP 相关）—— 每次升级都会静默失效。
7. **不要**把 `ENFORCE_MODE` 从 `off` 改成 `dry_run` / `apply` 图省事 —— 那会让「建了一条 `shutdown` 策略」等于「每轮去连那台设备」。
8. **不要**在启动流程里清理 Redis 锁 key（尤其 `netpulse:hostlock:*`）—— 那是绕过 owner 比对删别人的锁，§5.7 的原则不变；`netpulse:collect:round` 已不接线，别再为它写清理逻辑。
9. **不要**把 `SNMP_PROBE_ENABLED` 与 `SNMP_COLLECT_ENABLED` 合并 —— 探测默认开、采集默认关，合并会让单测真发包。

---

## 9. 本文件怎么维护

- **加 / 删 unit**：先改 `scripts/netpulse.sh` 的 `SERVICES`，再改本文件 §1 / §2 / §4 / §6，最后记 `CHANGELOG.md`。
- **判据变了**（任务名、Redis 键名、就绪门、端口）：§3 与 §7 一起改，**只改一处等于留下一个骗人的判据**。
  （本轮就是因此改的：`status` 一直在 grep 已不存在的 `collect_tick`，采集正常时也打空。）
- **采集模型变了**（整轮 ↔ 逐设备）：§3.4 / §5.7 / §7 / §8 里锁与 Redis 键的口径要一起重核。2026-11-06 就是这样查出「全局轮次锁早已不接线、文档还在教人等 30 分钟」的——**类定义还在，不代表生产路径还在调用它**。
- **文档里的事实要带日期**：本文件写「本机现状」的地方都是 2026-11-06 实测，换机器或换部署后要重核。
- **整机重启是独立场景**：改容器 restart policy、`is-enabled`、`After=` / 就绪门、`DefaultTimeoutStopSec` 任一项，都要回来重核 §1 / §2.1 / §6。
