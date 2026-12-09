# AGENTS.md

## 交流语言（必须遵守）

**必须使用中文与用户交流。** 所有回复、提问、总结、解释一律用中文输出，包括进度说明与最终结论。技术标识符（字段名、命令、库名、枚举值如 `alert` / `shutdown` / `port_ifindex`）保留原文，不要翻译。

## 本仓库是什么

当前规格仍是 V7。一期骨架代码在 `backend/`，建表脚本在 `sql/dm8/`，锁定的 wheel 在 `vendor/wheels/`。不要删这些目录，也不要把虚拟环境提交进去。

- `NetPulse 轻量级网络准入产品设计与技术方案 V3.md` — 原始设计文档。**已被取代，不要在这里新增功能。**
- `NetPulse 轻量级网络准入产品设计与技术方案 V4.md` — 上一版规格，**已被 V5 取代，不要在这里新增设计**。
- `NetPulse 轻量级网络准入产品设计与技术方案 V5.md` — 上一版规格，**已被 V6 取代，不要在这里新增设计**。
- `NetPulse 轻量级网络准入产品设计与技术方案 V6.md` — 上一版规格，**已被 V7 取代，不要在这里新增设计**。
- `NetPulse 轻量级网络准入产品设计与技术方案 V7.md` — **当前规格**，所有设计改动都写在这里。
- `CHANGELOG.md` — 变更日志，**每次改动后必须维护**（见下节）。只保留当月条目，历史按月归档在 `docs/changelog/YYYY-MM.md`。
- `docs/changes/2026-10-20-followup-plan/NetPulse 后续工作计划 2026-10-20.md` — **执行计划，不是规格**（2026-11-26 从 `test/2026-10-20-plan/` 整目录搬入变更包，同目录有 `NOTES.md` 与该期的一次性探针 `side_walk_timing.py`）。记 2026-10-20 摸底得到的阶段完成度、缺口清单 A1–C7、四批计划与待拍板项 D1–D4。它一旦与 V7 冲突，以 V7 为准；执行中发现的新事实要回写 V7，不能只改这份计划。**它的清理条件不再是「test/ 随时可删」**，而是 `docs/changes/README.md` 的归档判据：全部批次落地 **且** 每条结论能在 V7 查到章节号 → 整包移入 `docs/changes/archive/`，**不许删文件代替收尾**（逐条回写状态见同目录 `NOTES.md`）。
- `AGENTS.md` — 本文件。
- `docs/changes/` — **在途与已归档的计划**（2026-11-26 新增，规则见下节「文档分层与计划管理」）。总表在 `docs/changes/README.md`，**任何动手之前先读它**：表里没有的包等于没拿到授权，状态 `待拍板` 的项不许「先按推荐做法做着」。
- `docs/adr/` — 决策记录，只记「为什么不是另一种做法」；判据与模板见 `docs/adr/README.md`。
- `docs/changelog/` — `CHANGELOG.md` 的历史月分卷（每月 1 日整段迁出，见下节「变更日志维护」）。
- `RUNBOOK.md` — **启停与运维执行手册（2026-11-06 新增）**。**任何一次启动 / 停止 / 重启、改完代码或运行参数要生效、怀疑「服务在跑但没采集」，先读它再动手。** 它给的是「命令 + 判据 + 改了什么要重启什么」，设计理由仍以 V7 §11.1 为准。**别凭记忆启停**：SERVICES 已是 7 个 systemd unit（含 `netpulse-trap-listener`，2026-11-27 起由脚本统一启停；功能仍要求 `TRAP_LISTENER_ENABLED=1`），`P` 与 `SNMP_COLLECT_ENABLED` 的重启要求不同，`stop` 因 Celery 温关机最长要等 420 秒——这几条都是踩过坑才写下来的。**整机重启后不要一开机就 `start`**：真正把服务拉回来的是 systemd 自启，但达梦与 Redis 必须先由人工启动；`start` 对已 `active` 的 unit 是幂等空操作，开机后先等 2 分钟再 `status` + RUNBOOK §3 四条判据（§2.1）。**依赖容器合并成根目录一份 `docker-compose.yml`（2026-11-26），两个服务都改成 `restart: "no"` = 手动启动**：整机重启后达梦与 Redis 都不会自己回来，`start` 也拉不起它们（不归脚本管），**开机后必须先 `docker compose -f /opt/test/NetPulse/docker-compose.yml up -d` 再跑判据**（RUNBOOK §1 / §6 / §2.1）；`netpulse-enforce-worker` 在本机已 `enabled`（2026-11-27 复核），其他部署可按需停用；停用某个 unit 后 `status` 会因此返回非 0（§5.2）。**全局轮次锁 `netpulse:collect:round` 在 11-03 逐设备化后已不在生产路径上**，别再按「残锁等 30 分钟」排查（RUNBOOK §3.4 / §5.7）。
- `backend/` — 一期骨架。**阻断执行已接线（2026-10-20，计划 3-2），但默认 `ENFORCE_MODE=off`，不连设备**：`off` 只判定并记 `enforce_held`，`dry_run` 读配置但不写库不发命令，`apply` 才真正下发（§5.6.1）。**解除阻断已改为服务端读设备（2026-10-20，计划 3-3，§5.6.2）**：`off` 时 `409` 且不连设备，`dry_run` 只读判定不改库，`apply` 一致才标 `released`；不一致时**只给补偿草稿、不发恢复命令**。**阻断记录有只读列表接口了（2026-10-22，W1-1，`GET /api/v1/block-records`）**——在此之前只有 `release` 与 `false-positive` 两个 POST，`apply` 之后运维既核对不了「发了什么命令」也拿不到记录号去解除，只能查库；列表的 `released` 是**库里的释放标记，不是「端口此刻还关着」**。**旁路列已按档位降频（2026-10-22，W2-1，V7 §4.3.9）**：T0（接口表判定列）每轮、T1 描述 5 轮、T2 ARP 10 轮、T3 LLDP 20 轮、T4 序列号等 60 轮，**整轮 176.7 → 60.7~69.7 秒**；「这轮没采的列，旧值保留」是硬承诺（描述列没采到时**不许清掉已有注释**）。**跨进程 per-host 锁已接线（2026-10-22，W2-2，V7 §2.4）**：**进程内 + Redis 两层都要拿**，释放与续租用 **Lua 比对 owner**（owner 必须是「自己拿到锁时那一个」，**不能现读 Redis**），续租是**独立定时任务**每 10 秒一次，**续租失败就停止写设备**；Redis 不可用时**读可降级、写必须拒绝**。**「锁键存在」不等于「锁有效」**——实测到 Redis 时钟跳变会让 TTL=75 秒的键凭空消失，所以**锁必须两层**。**周期采集已接 beat**（2026-10-22，W2-4，V7 §2.5.2）：周期 `P` 与副本数**同一个存储**（不进表），默认 **90 秒**（`P=60` 达不到：每轮 14.6~18.8 秒固定开销不随副本数变）。**★ 采集是逐设备独立轮询（2026-11-03 第二次大改，V7 §2.5.2）**：**没有“一轮”了**——每台在 Redis ZSET `netpulse:collect:due` 里有自己的 due，派发器（beat 每 10 秒投 `collect_dispatch`）把到期设备投成 `poll_switch` 任务；**一台慢设备只占一个 worker 槽**，下一轮 = 本台起始 + `max(P, 本台耗时)`。**★ collect worker 已换 prefork（2026-11-04，容量第 1 步，V7 §2.5 / §4.3.3.1）**：`--pool=prefork --concurrency=10 --max-tasks-per-child=100`。原来的 `--pool=threads --concurrency=19` 走不通——SNMP 走表是纯 Python CPU（含 `SnmpEngine()` 635ms/个），GIL 下 6 台并发加速比只有 **1.28×**，19 并发单台约 62 秒、正好撞 `COLLECT_TIMEOUT_SEC=60`，旁路列整块被丢；换 prefork 后 10 台并发实测 **7.16×**。**`--concurrency` 必须与 `W`（`configured_workers`）相等**：派发器按 `room = W − inflight` 认领，`W` 大于进程数会「排队 + 租约到期被 reap → 重复派发」，小于则进程空转；两处分别在 unit 与 `.runtime/collect_replicas.json`，**只改一处等于没改**（一键部署用 `scripts/deploy-worker-prefork.sh`）。**换 prefork 必须保留 `worker_process_init` 里的 `reset_clients()`**——`redis_client()` 是模块级缓存，fork 后子进程共用父进程那批 socket，协议错乱只在并发起来后才出现。同批做了**引擎复用**（`walk_column(engine=…)` + `open_engine()`，**只能在同一 `asyncio.run` 内复用**，19 列 24.84→7.11 秒、3.49×）。**enforce 必须单独一个 unit**（SSH 不能被采集进程挤占）。`P` 每台现读，**改 `P` 不用重启 beat**（`SNMP_COLLECT_ENABLED` 仍要）。跨设备移动/flap 用 **2×P 窗口**（Redis `netpulse:collect:flap:{mac}`），窗口内不改位置、不下发阻断。落库幂等靠 `switches.last_poll_token`，**同一 token 重试不许把 `miss_rounds` 推进两次**；
**★ 格式不一致的旧 token 不许参与字典序比较**（2026-11-20，V7 §2.5.2 / §30.33）：11-05 前是 32 位十六进制、恒大于新的 13 位毫秒前缀，未处理存量值让 **73/77 台从 11-05 起静默冻结 15 天**（台账/`poll_seq`/`last_collect_time` 不推进，检测仍出事件）；栅栏现按长度把旧值当「无 token」放行一次，写入新 token 后恢复单调比较；停摆阈值与覆盖率分母按该台自己的实测间隔（`interval_state` 逐设备版）。**前端两个「跑一轮」按钮只写全局 `urge` epoch**，不并行跑轮。**前端两个「跑一轮」按钮只写 `netpulse:collect:urge`（催采）、不再并行跑轮**；`ManualCollector` 已删除，轮次锁降级为保险。`collect_tick` 必须显式传 `RoundLock(redis_client())` **与** `CollectScheduler`——**漏传 `schedule` 会绕开 due 闸门，看门狗每 10 秒开一轮，`P` 下限被击穿**（2026-10-30 漏传锁的同类静默失效，单测全绿也看不出来）。`tick()` 的缺省 `process_round_lock()` **`client` 是 `None`、只在同进程互斥**，而 worker 是 `concurrency=2`，两个 tick 落在两个子进程里就各拿一把 → **两轮真重叠**（2026-10-30 停摆演练补跑实测到一次，15/37 台记 `drop: per-host lock busy`）。**`CollectTickWiringTests` 钉住这条接线，撤掉那行传参即红**——`TickMutexTests` 都自己构锁传进去，测不到「到底传没传」。**★ 轮次锁现在也有租约与续租（2026-11-02，V7 §2.5.2 / §5.6 ① / §2.4）**：租约由 `collect_health.round_lease_sec()` **现算** = `max(180, 2×P, 近 40 个有效轮最长轮长)`（本机 512~518 秒，上限 `cap_sec=1800`），**不要把上界写死**——写死等于把一次实测当永久结论；有效轮要过三条判据，其中**「覆盖在册目标一半以上」是专防单台探针轮把 `max` 顶到上限**（与 `dispatch_order` 同一口径），**读不到一律退回 `max(180, 2×P)`，绝不因为算不出上界而挡住这一轮**。续租由 `RoundRenewer` 每 10 秒一次，**只有真的拿到 Redis 那把 key 才启动**（`set()` 抛异常时 `try_acquire` 仍返回 `True` 但 `degraded` 为真且不起续租线程——那时 key 不是自己的，照常续租会让 `renew_failed()` 恒真并把本轮 `enforce` 静默取消）。**续租失败 → 本轮不投递 `enforce`**（§2.4 第 4 条在轮次层面的落点，判据抽成 `enforce_dispatch_decision()` 才测得到；`ENFORCE_MODE=off` 时不许报成「被锁挡的」），库里落 `round_lock_renew_failed` / `enforce_held_round_lock`；**但这只挡下发，不挡结算**（`miss_rounds` 只在成功轮结算仍是硬判据）。**代价要认**：租约变长后进程被 SIGKILL 会留**最长 30 分钟残锁**，期间 beat 全是 `round_busy`——**禁止改成「启动时清理锁 key」**（那是拿 owner 比对之外的路径删别人的锁）。接线测试（`RoundLockWiringTests`）钉住租约、传锁与传 `schedule` 三条，**漏一条都是静默失效**。**注意：周期采集一直跑时不要在同一库上跑批量写（含单测）**，§4.3.8 记过「7.2 秒拖到 435.9 秒」。**隔离动作 2026-11-19 已恢复**（`ENFORCE_MODE` 仍默认 `off`）：采集写实时
`switch_ports.pvid/pvid_observed_at`，**带未释放隔离记录的台强制每轮 T4**；
`block_effect` 三态（实时 PVID / 超龄 / 未知），`None` 只公告一次；
解除草的补偿目标取白名单 `authorized_vlan`。**★ 阶段 2 看护已落地（2026-11-19 P5，V7 §5.2.2 / §30.32）**：
`isolate_watch`（`026`，一端口一行）按端口聚合求值——**有未授权就不恢复；`mac_count>1` 或
`suspect_cascade` 一律转人工，永不自动 shutdown**；只剩白名单且策略 `auto_restore=1` 才
`port default vlan <authorized_vlan>`（**恢复只判 VLAN 存在**，`vlan_has_gateway` /
`vlan_carried` 是隔离预检、用在恢复上会拒掉正常业务 VLAN）；连续成功扫描达 `escalate_after`
且固件在 `SHUTDOWN_TESTED_FIRMWARES` 才升级 shutdown，失败保持隔离、不降级。**升级保留隔离前那份 `snapshot_id`**（换掉会让解除拿隔离态
PVID 与业务 VLAN 比、永远 `config_differs`；2026-11-20 `.26` 真机抓到，V7 §30.33）。
**整条链已真机走通**（隔离→自动恢复→3 轮升级 shutdown→人工恢复），`ENFORCE_MODE` 测完已回 `off`。
**计数只在 `persist_switch` 幂等栅栏通过后推进**（`commit_scans`），同 token 不重算、trap 探测不算扫描；
求值必须在**结算之后**（`assemble_round(isolate_fn=…)`），否则 `suspect_cascade` / `mac_flap` 用的是旧数据；
`mac_flap` 轮不升级、单台单轮升级受 `MAX_BLOCKS_PER_SWITCH_PER_ROUND` 配额、策略停用即关自动动作；
**看护行按 `(switch_id, port_ifindex)` 复用**（同口新记录重绑旧行——按 `block_record_id` 插入会撞唯一约束、回滚整轮）；
`manual_wait` **先于动作过滤**（升级后记录已是 `shutdown`，先按动作过滤会漏掉「人工 undo 后不许再关」）。
阶段 2 动作先于普通阻断，占用端口在 `plan_round` 记 `held_by_isolate_watch`（**trap 探测轮也要 held**，
否则人工 `undo shutdown` 后一次探测就会把口再关回去）。**恢复与升级复用普通阻断的护栏**
（`role='user'` + access、无 voice VLAN），并非只校验记录动作；**拿不到 per-host 锁的那批记录
一条命令都不发**（初版只标 `skipped` 却仍在循环里执行）。
**两个开关默认都关**，`ENFORCE_MODE=off` 时只写 `*_held` 事件、不连设备。
`.26` 真机验过恢复路径（PVID 3500→321、链路 up、哈希回基线、未 save）；
**自动升级 shutdown 未上真机**（会让测试口断链）。trunk 追加仍不做。**★ Trap destination 下发不再是「代码未写、属三期」（2026-11-07 更正）**：`config_pack.py` / `config_push.py`（dry-run + apply + per-host 锁 + 读回门禁 + 审计）/ `ops` 队列路由 / `POST /api/v1/switches/{id}/trap-target:dry-run|:apply` / `netpulse-ops-worker.service` 都已落地（V7 §21.6，2026-11-06/07）。**但默认可下发能力是关的**：`CONFIG_PUSH_ENABLED` 未写进 `/etc/netpulse.env` ⇒ 端点 `409`；`ops` worker **尚未安装**；`.27` 也**一次都没真跑过**（`api_idempotency` 空表）。形态是「人工发起 → 先 dry-run 后 apply → 默认不保存启动配置」。**★ syslog 作为准入事件源已两轮评估，结论是不做（2026-10-30 V7 §22.7 / 2026-11-04 增量复核 V7 §22.7.1，留档两轮各在 `test/`）——再有人问「能不能收交换机 syslog」先读 §22.7.1，不要重做**：判定侧仍只认 SNMP 表（§22.2 不变）；触发侧的 A 信号（端口 up/down）**Trap 形态严格更优**（varbind 直接给 `ifIndex`，不碰短名/全名坑；§21.6 当年选 INFORM 的唯一站得住理由是「有应答」，**该选型已于 2026-11-06 改回 trap**；命令已在 `.27` 真机核过，`info-center loghost` 一条没核过），B 信号（MAC 学习/老化）按官方与本地 MIB 一手是 `hwMacTrapAlarm` 的 **NOTIFICATION，不是 syslog**（`vendor/mibs/huawei/HUAWEI-SWITCH-L2MAM-EXT-MIB:280`；标准 BRIDGE-MIB 只有 `newRoot`/`topologyChange`，所以 §4.1 旧句「要拿到需先开 port-security」已更正）。**现场证据（读 `config_backups` 原文，不连设备）：51/77 台已配 `info-center loghost`、目的地只有 3 个，且 51 台一字不差写着 `info-center source default channel 2 log level warning`——通道 2 就是日志主机**，要收 informational 级的 MAC 事件就得抬这条全局缺省行，等于放大**别人**的日志流。**要提速先量「降 `P`」**（prefork 后单台耗时中位 **4.65 秒**、`77×4.65/150≈2.4` 只占 `W=10` 约 24%，`P=150→90` 不改设备就能把最坏发现延迟砍到 90 秒），**别先动设备配置**。唯一能让 syslog 重新有价值的条件是现有日志平台愿意**转发一份**IFNET 流过来（借数据，不给设备新增 loghost）。配置备份是人工触发的 SSH 只读，不进 beat，不下发。LLDP 邻居已随旁路列入库。
- `frontend/static/` — 一期界面。登录、华为登记、端口角色、全局白名单、台账、告警、审计、副本数向导，**外加「准入 → 阻断记录」页（2026-10-22，W1-1）**：列表、筛选、解除、标误判。**「看护」列（2026-11-19 P5）**：`isolated / restored / manual_wait` 三态分开显示，文案由服务端 `watch.next_step` 下发（页面不自己算阈值）；`manual_wait` 给「复位看护」按钮（`POST /block-records/{id}/watch/reset`，**只改看护状态，不解阻断、不连设备**）。策略表另有两列「白名单自动恢复 / 连续 N 次升级 shutdown」，默认都不开。**拓扑页与 Visio 导出已落地（2026-10-28，§二十四）**；**导出已模具化、版面可人工校准（2026-10-30，§24.7）**：节点用 Visio 内置「基本网络图」模具（模板 `backend/netpulse/templates/topology-template.vsdx`，由客户参考文件生成、真实 IP/设备名已清；参考文件本身含敏感数据，**不入库**），连线是动态连接线**手工胶接**（`Connect.create()` 写死自带模板的直线连接线，对已有模具的文件会走进库里带 `todo` 的坏分支，**别改回去**）；版面走「导出 → 人工在 Visio 里整理 → 上传 `POST /api/v1/topology/layout` 回写」闭环，基线存第 29 张表 `topology_node_layout`（**英寸坐标**），有基线时契约带 `layout` 块、页面与导出同用——**两个坐标系不许混用**（页面用 `PX_PER_INCH` 且 y 要取负，漏掉取负整张图会上下翻转）。**页面上拖动节点不保存**：只有人工整理并主动上传的文件才配当基线；**端口面板可视化已落地（2026-10-28，§二十五）**：台账 id 列前的图标按钮打开弹层，端口角色页有同一组件的折叠区，**只读**。**聚合口（`Eth-Trunk`）的成员与 trunk VLAN 读自该台最新一份 `config_backups`，不是此刻的设备**——库里没有成员关系列、聚合口的链路列也一直是空值（§25.9），所以界面必须显示备份时间，且**库里三列有值时以库为准**。**面板渲染前先做契约自检（2026-10-28，§25.10，D11）**：静态文件改了立刻生效、后端进程要重启才换代码，所以「新前端 + 旧后端」是会真实出现的状态；缺 `bays[].groups`、或有聚合口时缺 `logical[].members` / `config_backup_at`，界面**显式报错并整块不画**——不放任成「标题正常、正文空白」，那会被读成「这台交换机没有端口」这个假结论。**仍不提供「手动阻断」**——阻断只能由采集轮判定产生，界面只给「看」与「解除」。**「设备状态」页已落地（2026-10-29，V7 §二十六 P0–P4）**：导航「设备状态」，列表每台一行（状态 / 最后探测 / 运行时长 / 端口 up / CPU / 内存 / 24h·7d·180d 可用性）+ 停摆横幅，详情抽屉给可用性双条、5m·1h·1d 时间线、不可达时段分布、最近事件。**列表的筛选 / 排序 / 分页（2026-10-30）**：设备名与管理 IP 是**两列**（`min-width` 自适应），有筛选（搜名称 / IP、状态下拉、只看异常）、逐列排序与分页（**默认 20 行**；2026-11-23 全站列表口径统一：默认 20、页长可选 20/50/100/200/500、表头两态排序、行内操作列 `fixed="right"`）；排序对**过滤后的全集**生效再切页（与台账 2026-10-27 同一个坑：先切页再排只排当前页）；CPU / 内存 / 可用性的「未采到 / 超龄 / 样本不足 / 未启用」**两个方向都沉底**，不许乘排序方向、也不许折成 0。设备名点开详情抽屉，**「端口」那一格点开的是台账那一份端口弹层**（`openPortPanel` + `port-panel-body`，全页只有一处 `portPanelVisible`，**不许另造**）；整行绑了 `@row-click` 开详情，所以这两个格子必须 `@click.stop`。置灰用 `ports_total`（状态接口**没有**台账的 `port_count`，两边数的都是 `switch_ports` 行数），不要为此给接口加字段。**列表 30 秒自动刷新（2026-11-04，§26.3）**：此前**全前端没有任何定时器**，列表只在进页面 / 点「刷新列表」/ 重登时拉一次，而 `heartbeatText()` 用 `Date.now()` 在渲染那一刻算、`age_sec` / `freshness` 是服务端下发的快照——页面开着不动会一直写着「40 秒前 · 新鲜」，实际早已过期。判据 `shouldAutoRefresh()` 三条缺一不可：**在状态页 + 标签页前台 + 上一次已返回**（后台不拉、切回前台补一次；**跳过而不是排队**）；静默刷新**不置 `statusLoading`**（否则每 30 秒闪一次遮罩），失败时**必须显示「连续失败 N 次 · 数据停在 hh:mm:ss」**（静默吞掉会让「停在 14:32」与「此刻就是这样」长得一样）；抽屉开着只搬实时字段，**不覆盖**已加载的时间线 / 最近事件。`setInterval` 必须在 `onUnmounted` 清掉——setup 一直活着，漏掉就在别的页面上继续偷偷拉。**这是纯读，与「请求立即采集」是两件事**（后者过轮次锁、会催设备）。**判据四条不可退让**（详见下面「不可回退的约束」）：可用性分母 = 实际尝试的轮次、覆盖率按请求窗口算、停摆时全部降为「采样过期」且不许出现「77 台同时离线」、历史 180 天硬上限。**百分比由服务端算好下发，前端不做可用性算术**（D15）；渲染前先做 D17 契约自检（缺 `state` / `observed_at` / `availability.samples` / `coverage` / `collect_rate` 就整块不画并显式报错，同 D11）。**负载两列已接线（2026-10-29，P4）**，且 **`LOAD_POLL_ENABLED` 默认已改成 1**（2026-10-29 人工拍板，依据是 §15.11.1 三关全过）；显式设 0 时界面这两列显示「未启用」，读了没读到显示「未采到」，**两种都不许显示 0%**。**不是每轮读**：按 `round_no % LOAD_POLL_EVERY == switch_id % LOAD_POLL_EVERY` 逐台错开（默认 10 轮，按当前 `P` 换算；`P=150` 时约 25 分钟，`LOAD_POLL_EVERY` 可调），且**「这轮没读」保留旧值 / 「读了没读到」写 NULL，两种形状不许混**（V7 §26.6）。**离线夹具与批量写库必须显式压 `LOAD_POLL_ENABLED=0`**（见 `tests/test_dm.py::DmFixture`），否则单测会对着 10.255.8.x 真发 bulk walk。**判据 1（真机断电 → 一轮内 `unreachable`、恢复 → 一轮内回 `online`）尚未做过**——它需要有人真的断一台设备的电。**「trap 事件」页已落地（2026-11-06，V7 §3.2 末段）**：导航「准入 → trap 事件」，读第 31 张表 `trap_events`（**登记号 31、实际是库里第 30 张建成的表**——第 30 号 `status_rollup_state` 至今未建，**看表名，别拿号对库里的表数**）。顶部健康条必须按**五种形状**分开：从未上报 / 对账不平 / 快照陈旧（>60 秒，= 10 秒上报 × 6 次漏报）/ 一包没收到 / 收到了没解开。**列表为空时不许只说「没有事件」**——那会被读成「设备没发」，正是 V7 §3.2 反复要消灭的形状。`ignored_type`（VTY 登录那种）**不落行只计数**（§3.3 第 0 条），否则一次登录就把列表冲掉；`suppressed_*` 落库但默认折叠，`undecoded` / `ifindex_mismatch` **不折叠**（故障证据）。30 秒静默刷新只刷第一页、后台不拉、失败次数要显示。**「系统 → 能力开关」页（2026-11-23，V7 §8.9）**：只读清单（`GET /api/v1/system/switches`），19 项开关的 `raw / 生效 / 默认 / 联动 / 改动后重启哪些 unit` 全由服务端算好；**「未配置 ≠ 关」**（`TRAP_TRIGGERED_PROBE` 未配时跟随 `ENFORCE_MODE`），清单是显式白名单，凭据类环境变量不进入响应；**加新开关要同时改读取点、`system_switches.py` 清单与 V7 分组说明**。**列表统一与服务端分页（2026-11-23）**：主列表页一律「上方查询工具条 / 表头两态排序（对过滤后全集生效再切页）/ 分页默认 20、页长可选 20·50·100·200·500 / 行内操作列 `fixed="right"`」；数据无上界的一律服务端分页——`/api/v1/devices`、`/api/v1/events`、`/api/v1/audit-logs`、`/api/v1/config-backups` 的 `limit` 夹到 500，`/api/v1/block-records`（界面按 500）与 `/api/v1/trap/events` 同样返回 `{items,total}`（`devices`/`events`/`block-records`/`config-backups` 原来是裸数组或静默截断，已改）；**告警页必须带时间窗（默认最近 24 小时）**：`detection_events` 现场 847 万行且无保留期，全表 `COUNT` 实测 9.7~10.2 秒（直接计数与子查询一样慢），带 24h `since` 后 0.63 秒；「全部时间」显式标「较慢」；排序字段走服务端白名单、非法列 400（不悄悄回落），IP 排序按每段数值比；前端缺 `items`/`total` 时整块不画并显式报错（D11 同口径）。弹窗/明细小表不纳入。**告警页字段链路（2026-11-24）**：`/api/v1/events` 的 items 是 **16 键**，`switch_name`/`switch_ip` 由端点用 `switch_brief_map` 补（与 trap 端点同构，**派生列不进排序白名单**、`sort=switch_name` 给 400）；`offline` 行带最后已知位置（与 `device_location_history` **同一组表达式**，`unlocated` 后如实 NULL，历史不回填）；类型中文覆盖 **20 种**，新增 `event_type` 必须同步 `eventLabels` 与筛选项，否则页面直接露英文原串；空态必须区分「真没告警」与「采集停摆」（`.stale-banner` 已在每页，页内不叠红）。Vue 与 Element Plus 用 `vendor/npm` 里的锁定包，拓扑另用 `frontend/static/vendor/vis-network.min.js`。
- `test/` — **临时测试与验证工作区**（见下节）。PoC 脚本、解析样本、输出留档、一次性笔记放这里。

规则测试在 `backend/tests`，用标准库 `unittest`。单测通过也不等于 §15.1 或 §15.2 已经用真机通过。文档约束仍然要逐条对照。

**★ 不要用 `unittest discover` 裸跑全量后端单测**（2026-11-04 事故，V7 §4.3.8 ③）。`discover` 会把
`tests/test_dm.py` 一起卷进去，而它每个用例 `tearDown` 按「`setUp` 时的 `MAX(id)` 水位线」删 `task_runs`——
这个假设只在**静止的库**里成立；周期采集每 10 秒就在写这张表，于是当天那三分钟**真机的行被当成测试的行删了约 55 行**，
而采集没停、界面与可用性数字看不出任何异常（那两个读的是桶，不是 `task_runs`）。
现在 `DmFixture.setUpClass` 有闸门：**`task_runs` 最近 300 秒内有写入就整批 SKIP**，判据与原因在
`tests/dm_batch_guard.py`（`tests/test_dm_batch_guard.py` 钉的是「真的调了闸门」，不是「源码里有那个词」）。
要真跑批量写套件：按安全顺序 `systemctl stop netpulse-beat netpulse-worker`，或显式
`NETPULSE_ALLOW_DM_BATCH=1` 并自己承担并发删除的风险。`scripts/run-regression.sh` 已经改成
**认汇总行的 `OK (skipped=N)` 并报 SKIP**——非 `-v` 时 unittest 的跳过只出现在那一行，
整批没跑很容易被读成「全绿」。

## test/ 目录使用约定

`test/` 用于存放临时性的测试、验证、试验文件。它**不是测试套件**。不要在这里引入 pytest、unittest 或测试配置。

- `test/` 中的内容**不构成产品结论**，不参与交付。权威文档是 V7。可重复的规则测试放 `backend/tests`，不要放进这里。
- **命名带日期**（如 `2026-10-10-mac-parse-cisco/`），便于识别新旧与清理。
- 每个子目录放一份 `NOTES.md`，写清验证目的、设备型号/版本、结论、**是否已回写到 V7**。
- **结论必须回写**：若验证发现与 V7 冲突（如 §九 的 `device_type` 或 MIB 叶名有误、§15.2 的 `T_snmp`、§十五 的 PoC 结论），必须更新 V7 并记入 `CHANGELOG.md`，不能只留在 `test/`——这里的内容随时可清理。
- 敏感信息（真机 IP、community、口令、Token）一律用占位符。
- **这些校验脚本要能一条命令跑完**：`scripts/run-regression.sh [all|fe|be]`（2026-11-04 加）。
  三态口径统一为 **OK（退出码 0 且输出无 SKIP）/ SKIP（环境不具备，退出码 0）/ FAIL（退出码非 0）**，
  **SKIP 不算通过**。之所以定这个口径：2026-11-04 发现有四个脚本已经死了三周没人察觉——
  三个把仓库根写死成 `D:/test/NetPulse`（迁到 Linux 后必然 ENOENT），一个缺 token 时 `exit 2`
  与"断言失败"长得一样。单跑一条时，那行红字很容易被当成"环境问题"划过去，红久了就等于没人守。
- **脚本里不许写死仓库根**：用 `path.resolve(__dirname, "..", "..")`（ESM 用
  `path.dirname(fileURLToPath(import.meta.url))`）。**依赖环境的脚本要先 preflight**：
  缺浏览器 CDP / 第二实例 / token 时报 `SKIP` 并 `exit 0`，只有断言失败才 `exit 1`。
- **断言要真跑代码，别查源码文本**：`Eth-Trunk` 这类词在函数注释里也会出现，用
  `SRC.includes(...)` 会被注释喂饱——把分支改成 `if (false)` 都照样绿（真实案例见
  `test/2026-10-26-location-aggregate/NOTES.md`）。要么把函数抠出来 `new Function` 跑，
  要么断言行为。**墙钟时间断言不要写死绝对秒数**，改成同进程内量串行基准再比比值。
- **MAC 地址不在脱敏范围内，不要脱敏。** 本产品以 MAC 为核心识别键，夹具里的 MAC 是复核
  ntc-templates 解析、比对 SNMP↔CLI 两侧采集的唯一依据；抹掉就等于把证据变成不可复现的结论。
  2026-10-12 复查时发现 `snmp_raw_trimmed.json` / `snmp_summary.json` 里 42 条 ARP MAC 是
  6 字节原始值（形态 `m?<ç\x86ª\x86\x80`），**已确认保持原样是有意决定，不是遗漏**。
  准确成因：`collect_snmp.py:311` 的 ARP 分支**也调了 `token()`**，但入参是 PySNMP 的 latin-1
  字节串而非冒号分隔的十六进制，于是落到 `token()` 里 `len(parts) != 6` 的兜底分支——
  **兜底返回的是 `"m?" + clean[:8]`（原文前 8 字符），不是哈希**。同理，**端口描述里的员工姓名
  也不脱敏**。详见 `CHANGELOG.md` 与 `test/2026-10-12-device-verify/NOTES.md` §17。
- 复查脱敏时如果只看到「MAC 是原始值」就当成缺陷上报，属于重复劳动——**先查本条**。
- 可随时清理，清理前确认结论已回写。

## 变更日志维护（必须遵守）

**每次对项目文件做任何实质性修改后，必须同步更新 `CHANGELOG.md`。** 这是后续 Agent 追溯"某个结论/约束是什么时候、因为什么被改的"的唯一依据，漏记等于丢失上下文。

维护要求：

- **写在文件顶部当月分区的最前面**（`## YYYY-MM`，最新条目在上），条目标题格式 `### YYYY-MM-DD HH:mm:ss — 主题`。本项目**没有版本号、没有 git tag**，所以不做 `[未发布]` / 版本分区——此前那个 `## [未发布]` 是照 Keep a Changelog 抄了一半的产物，位置还放错了（11-09~11-11 的条目写在它上面），2026-11-19 已改掉，别再改回去。
- **每条记录必须带精确到秒的时间戳**，格式 `YYYY-MM-DD HH:mm:ss`（24 小时制），写在条目开头，如 `- **16:51:49** 新增 ...`。**不要使用纯日期**。
  取时间用 `Get-Date -Format "yyyy-MM-dd HH:mm:ss"`。回填历史条目时，用文件的 `LastWriteTime` 而不是估算时间，避免编造。
- 写清**改了什么**以及**为什么改**。"为什么"尤其重要：V6 的多处设计看起来绕（例如不用 Trap 做判定、默认只告警、SLA 宁保守不冒进、引入会话数 K），正是因为前几版的做法被审计否定了。不记原因，后人容易把它们当冗余"优化"掉。
- 涉及审计编号 `P0-x` / `P1-x` 的改动，编号必须原样沿用，不要新造编号。
- 只记录**实质性**变更：设计、约束、数据模型、接口、规则的增删改。错别字、排版、措辞润色不用记。
- 如果某次改动**撤销**了之前某条变更的动机，在当次条目里显式写明"撤销 XXX 的理由"，不要静默改掉结论。
- **按月分卷（2026-11-19 起）**：`CHANGELOG.md` **只保留当月**条目。每月 1 日把上月整段（从上月 `## YYYY-MM` 到当月分区之前）**原样迁**到 `docs/changelog/YYYY-MM.md`，不改写、不删减，并在主文件顶部的归档索引表加一行（`| 期间 | 归档文件 | 规模 |`）。**分卷是唯一允许批量搬动本文件的操作**，其余时候只加不改。迁移后必须核对两个文件的日期记录点总数与顺序等于迁移前（`2026-11-19` 那次切点落在列表项边界，521 个记录点、6473 行正文零丢失，可照抄这个校验口径）。
- **条目控制在 5 行以内**：结论 + 影响面 + 指向来源（`commit hash` / `test/<日期>/` / `V7 §x.y`）。长段推理写进 commit message，实测数据与判据写进 `test/<日期>/NOTES.md`，本文件不复述。**本文件是索引，不是正文**——2026-11 之前每条平均 43 行，单文件涨到 1.3 MB / 7361 行就是这么来的，翻检成本已经超过它带来的追溯价值。

## 文档分层与计划管理（必须遵守）

**agent 产出的计划是临时工件，规格才是长期工件**——这条是业内 SDD（Spec-Driven Development）收敛出的共同纪律，本仓库按下面五层执行。**任何新文档先按落点表选层再写，写错层等于制造第二个真相。**

| 层 | 文件 | 回答什么 | 生命周期 |
|---|---|---|---|
| 宪法 | `AGENTS.md`（本文件） | 不许破的规则 | 长期，改动须记 CHANGELOG |
| 规格 | V7 | **现在是什么** | 长期，唯一真相 |
| 日志 | `CHANGELOG.md` + `docs/changelog/` | 何时因什么改 | 追加式，按月分卷 |
| 手册 | `RUNBOOK.md` | 怎么启停、怎么验 | 长期 |
| 变更包 | `docs/changes/<包>/` | **打算改什么、改到哪了** | 临时，落地即归档 |
| 决策 | `docs/adr/NNNN-*.md` | 为什么不是另一种做法 | 不回改，只能被 supersede |
| 取证 | `test/<日期>-<slug>/` | 实测样本与脚本 | 随时可清理 |

**硬规则（逐条都是 present 判据，违反过就出事）：**

1. **禁止在仓库根目录新建带日期的 `*.md`。** 根目录只允许 `AGENTS.md` / `CHANGELOG.md` / `RUNBOOK.md` / V3~V7。审计、体检、方案、复核报告、取证报告一律进 `docs/changes/<包>/` 或 `test/<日期>/`。`scripts/check-docs.py` 会钉这条。
2. **一份计划一个目录**：`docs/changes/YYYY-MM-DD-<slug>/`，内含 `README.md`（状态 / 依据 / 已落地 / 未决 / 回写去向）+ `proposal.md` + `tasks.md`（+ 可选 `evidence.md`）。配套的多份文档（方案、实施情况、取证）**不许平铺靠文件名配对**——那样后来的人只能靠猜。
3. **开工前先读 `docs/changes/README.md` 的总表。** 表里没有的包 = 没有授权；状态是 `待拍板` 的项**不许「先按推荐做法做着」**，等人决定。计划里明写「宁可留在待审核，不擅自改判据」的，照这句执行。
4. **`tasks.md` 是唯一进度真相，做完成一项勾一项。** 结论一律回写 V7 对应章节 + `CHANGELOG.md`，`tasks.md` 里只留章节号引用。**计划正文不复制结论**，否则同一句话在 V7 / CHANGELOG / 计划三处各自漂移。
5. **归档条件是硬判据**：全部批次落地 **且** 结论已回写 V7（能在 V7 里查到对应章节号）→ 整包移入 `docs/changes/archive/YYYY-MM/`，原文不改写。任一条不满足就留在原地写明「卡在谁手上」——**不许用删文件代替收尾**。
6. **ADR 只在两个判据同时成立时才写**（日后会被反复问「为什么不 X」 + 反过来做代价不对称），条目少是健康的；**审计编号 `P0-x` / `V4-P1-x` 等既有编号不迁移成 ADR**，照原样引用。判据与模板在 `docs/adr/README.md`。
7. `test/` 沿用既有约定（日期目录 + `NOTES.md` + 结论必须回写 V7）。补充一条：`NOTES.md` 写明「已回写」且**没有任何 live 文件（AGENTS / V7 / RUNBOOK / scripts / backend）按路径引用**的目录，可整月移入 `test/_archive/YYYY-MM/` 或直接删除；**批量搬之前先跑引用检查**，`test/2026-11-03-v7-dedup/dedup_check.py` 与 `test/2026-10-29-p6-verify/scan_endpoint_names.py` 这类是被 AGENTS.md 当作现行工具引用的，搬走等于拆自己的校验手段。**边界**：变更包内**允许**保留该计划自带的一次性探针（如 `2026-10-20-followup-plan/side_walk_timing.py`），因为它是该计划结论的一手出处；**跨计划复用的脚本仍放 `test/`，可复用的规则测试仍放 `backend/tests`**——别因为建了 `docs/changes/` 就把工具目录搬空。

> **2026-11-26 首次执行**：根目录 9 份带日期的审计/方案/复核/取证文档，加上原先放在 `test/2026-10-20-plan/` 的那份执行计划，一起按角色配对搬入 `docs/changes/` 的四个包（`2026-10-20-followup-plan` / `2026-11-04-audit-remediation` / `2026-11-05-timezone-unification` / `2026-11-10-health-audit-review`）。**文件名与内容一字未改**——全仓引用这些文档的地方一律是《书名号 + 标题》而非路径，改名或改内容才会断链。判据由 `scripts/check-docs.py` 钉住，已并入 `scripts/run-regression.sh docs`。

## 版本规则

历史版本（V3、V4、V5、V6）是**有意保留的审计基线**：它们记录的是*当时的设想*，V7 记录的是*当前可落地的方案*。V3 中有若干表述是**故意保留的错误说法**（例如"实时阻断"），当后续版本写着"V3 的 X 表述在工程上无法兑现"时，那是有意保留的历史记录，不是待修复的疏漏。

**保持 V3、V4、V5、V6 冻结。** 所有变更写入 V7，包括对既有章节的修订。

## 方案计划前先查开源参照（必须遵守）

**任何新功能、或对既有设计做改动，在动笔写方案之前，先去 V7 §1.6 表里列出的开源产品查一遍有无可直接参照的内容。** 这条不是建议，是前置步骤：没查就写出来的方案，后面很难说清"为什么不是照抄它"。

- **查哪些项目**：V7 §1.6 表中列出的全部，包括 PySNMP、Netmiko、Celery + Redis、Netdisco 与 `SNMP::Info`、netdisco-mibs、PacketFence、FreeNAC、ntc-templates、Oxidized、NetBox、ntopng。该表是唯一入口——发现该表没有但功能相关的成熟项目，按同一口径补进 §1.6。
- **查完要落到 §1.6 的哪一列**：`直接依赖`、`只借用语义，不拷贝源码`、或 `不采用`。三选一，不允许含糊过去。
- **必须写具体做法，不写空话。** "参考了 NetBox 的模型设计"这种句子没有信息量。要写清楚**它具体怎么做**——用了哪个模块、哪个 MIB 叶、哪个命令序列、字段怎么组织、优先级怎么排，以及我们取哪一部分、不取哪一部分。凭证档案那一节就是照这个标准写的：Oxidized 的 `vars` / `vars_map` 分层与 GPG 加密 source、NetBox 核心不存设备凭证、ntopng 每台各存一份加默认值预填——三条都是查出来的具体做法，其中两条直接改变了设计。
- **必须核实，不许凭印象。** 这一点有现成教训：写凭证档案时预设 ntopng 采用"引用式档案"，实际查下来它是每台设备各存一份 SNMP 读/写 community 与 v3 九字段，另有 Preferences 默认值预填。预设错了，后面的设计理由就整段作废。**优先读一手材料**：本仓库 `backend/.venv` 里锁定版本的源码 > 项目官方命令参考 / 官方文档 > 官方文档站 > 二手文章。
- **通用库的枚举不等于设备支持的枚举。** 查 PySNMP 有什么算法不等于华为能用什么——两者的差集要在方案里显式写出来并取交集（V7 §7.6.9 就是这条的实例）。凡是把"库支持"直接当"可选"的选项，都要停一下。
- **★ 现场逆向留档是第四类证据，与官方文档不同级、不可混引（2026-11-03 补，依据 `solarwinds-npm-doc/` 那六份 NPM v2020.2.6 反编译材料）。** 它比官方文档有用的地方是**给了机制**（官方只给参数与形态），风险有两条：**① 版本必须锁**——材料描述的版本（Orion 2020.2.6）与现行产品文档（Observability Self-Hosted / NPM 2026.x）是同一条产品线的不同代，**引用时必须标对象版本与方法（反编译 / 注册表 / DB 取证），不许写成官方口径**；**② 它自己也会内部矛盾**——实测抓到 Q3 摘要写「设备不会向 NPM 推送」而 Q6 明确有 TrapService 在 UDP/162 落 `dbo.Traps`，准确表述要限定在**能证的那一层**（「状态与事件模型不接受推送」），另有一处 2000ms vs 2500ms 是**层级不同不是打架**（栈内缺省 vs 全局设置实际下发）。凡与官方文档或既有结论冲突，**谁都不自动赢**，把冲突与限定后的说法一并写进 §1.6。逆向材料里的现场真实 IP、主机名、绝对路径属**敏感信息，入库前必须脱敏或明确不入库**（MAC 与端口描述照既有例外不脱敏）。**反编译出来的源码一律不许拷进仓库**——对商业产品这不是许可义务而是侵权，比 GPL 边界更严。
- **查了但结论不确定的，不要猜。** 写明候选与各自的适用条件，把实测挂到 §十五 的某一项，实测前不得写成确定值（`AES-192` / `AES-256` 的 OID 族即是此例）。
- **查不到也要留痕。** 明确写"已查过 §1.6 全部项目，没有现成做法，本节为自写"，并给出自写理由。**没有这一条，"没查"和"查了没有"就分不出来了。**
- **许可边界照 §1.6 执行。** GPL 项目（PacketFence GPL-2.0、ntopng GPL-3.0）与维护模式项目（FreeNAC）只读文档、借语义，不作依赖、不拷源码、不放仓库。与 PacketFence 同样处理。
- **结论回写 V7 对应章节并记 `CHANGELOG.md`**，理由与"不采用某项目的原因"都要写。参照实现的事实会过期，写进文档才不会随记忆散失。

## 不可回退的约束（must）

以下每一条的存在，都是因为缺失它会让产品出问题（审计过程见 V6 §1.1、§1.2 与 §1.4；复用边界见 V7 §1.6）。任何触及检测、阻断或数据模型的改动都必须保持这些约束：

- **默认动作是 `alert`，绝不能是 `shutdown`。** 阻断动作现为 `alert` / `shutdown` / `isolate_vlan`，
  后两者只在**有策略命中**时才发。**永远不要引入默认阻断。**
  ① **`isolate_vlan` 曾退场（2026-10-21），2026-11-19 P3 已恢复**（V7 §5.2 / §30.30）：
  策略接口接受 `action='isolate_vlan'` 与目标 VLAN（缺省 3500）；**执行器只对 8 条
  `ISOLATE_VLAN_CONFIRMED_FIRMWARES` 下发 `port default vlan`**，成功要过「回显无 Error +
  读回 access_vlan == 目标 + 链路仍 up」三条；**任何失败都不降级 `shutdown`**（降级等于
  「温和的动作被悄悄换成断链路的动作」）；全程不 `save`。解除只给草稿、补偿目标取白名单
  `authorized_vlan`（没有授权 VLAN 时 `sendable=false`），**不自动下发恢复命令**。
  历史 `isolate_vlan` 记录若没有 `isolate_vlan_id`，从 `cmd_sent` 解析，**不猜 3500**。
  `block_effect` 用实时 PVID 三态，`None` 只公告一次、不重投。
  **`ENFORCE_MODE` 默认仍是 `off`**——动作可用不等于自动下发。
  ② **`shutdown` 的固件白名单**：`checks.SHUTDOWN_TESTED_FIRMWARES` 现共 **9 条**，覆盖 **71/77 台**
  （**2026-10-28 查库实测**：入册 9 条 / 在册 `is_active` 77 台 / 13 种固件 / 已覆盖 71 台；
  **第 9 条是 2026-10-27 入册的 `V200R024C00SPC500`**，所以「8 条」是 2026-10-21 到 2026-10-26 之间的旧口径，
  **也已不是隔离清单的条数**——`ISOLATE_VLAN_CONFIRMED_FIRMWARES` 2026-11-19 由 8 份证据重建，
  **2026-11-20 追加 `.27` 的 R024 后为 9 条**（`port default vlan` 真机证据，用户授权测试机例外），两清单条数自 2026-11-20 起相同、但依据不同；
  **`isolate-vlan` 下发包**的固件白名单是另一份（`config_pack.ISOLATE_VLAN_TESTED_FIRMWARES`），
  2026-11-20 亦按「创建/撤除/回基线」证据加入 R024；三份清单各自按自己的命令形态取证，**不能互推**）。
  **键是 `switches.firmware_version`，不是型号**；**不做前缀/通配**（通配会把一份实测结论扩到没测过的固件上）。
  **入册只认实测**，不认官方文档，也不做自动探测（判定能力要发**写**命令）。
  不在清单里的固件**一条命令都不发**（`firmware_not_tested`）。
  ③ **测固件能力时选口的两条硬条件**：`oper_status='up'` 且 **`mac_count=0`**（**口上有终端就等于真的踢人**）；
  `mac_count` 必须用**执行前当场重跑的采集**，不能用旧值。**全程不下发 `save`。**
  **唯一例外**：3172（`.27`）是用户指定的纯测试机、口上均为测试终端且可断网，2026-11-20 在
  `GE0/0/2`（`mac_count=1`）上补了 `port default vlan` 的 C3 证据（V7 §30.34）。生产设备仍守 `mac_count=0`。
  **唯一例外（2026-11-20）**：`.27` 是纯测试机且用户明确授权「口上测试终端可断网」，
  才在 `mac_count=1` 上补了 R024 的 `port default vlan` 证据；例外必须写进该次 `NOTES.md`，
  **不得把「测试机可断网」推广到生产设备**——生产上仍然只有 `mac_count=0` 才能测。
  ④ **四种固件入不了册**（是「测不了」不是「没测」）：`V200R008C00SPC500`（全网只有 821 一台，up 的口全挂终端）、
  `V200R011C10SPC600`（全网只有 2876 一台，同上）、`V200R019C00SPC500`（三台同上）、
  `V600R023C00SPC500`（**CE / YunShan OS 不是 VRP**，且无 access 口）。
  **别把「清单有 9 条」当成「全网 77 台都能阻断」**——那 6 台口上全挂着真实终端或不是 VRP，**测不了就不可用**。
  ⑤ **★ 端口名是另一个端口名的前缀时，设备端过滤与本地 `include` 一样会错**：
  `display interface brief | include Ethernet0/0/1` 会把 `Ethernet0/0/10`~`18` 一起捞出来。
  `NetmikoChannel.read_port_oper_line` 已改成**读全量再按整列相等挑行**——**别再改回 `| include`**
  （319 上因此把 `Ethernet0/0/1` 判成 `*down`，而 SNMP 的 `ifOper` 是 1）。见 V7 §5.6.1。
  ⑥ **★ 端口名必须是「设备接口视图里的那个名字」，而那个名字可能是短名也可能是全名**：
  判据是**设备配置原文里那行 `interface X` 的写法**（`display current-configuration` 下的块名），
  **不是「全名」**——两台真机实测方向**正好相反**：
  - 2815（`V200R021C10SPC600`）：`interface GE0/0/18` 报 `Error: Wrong parameter found at '^' position.`，**它要全名**；
  - 407（`V600R023C00SPC500`）：`interface GigabitEthernet1/0/1` 报**同样的错**，**它要短名**
    （实测 `GE1/0/1` 读回 9 行配置，`display interface brief` 里那口就叫 `GE1/0/1`）。
  **名字一错，快照、下发、解除整条链一条命令都发不出去**；而**把 407 的 24 个 `GE*` 口
  「归一化成全名」会把它改坏**。`switch_ports.port_name` 的真相来源是 SNMP `ifName`，
  它与块名**当前全库 2469/2469 逐字相等**，所以**不要动这个名字**。
  两道闸（2026-10-21 落地）：判定层 `reason=skipped_port_name_mismatch`（拿该台
  `config_backups` 的块名校验，**缺备份就不校验**，不拿过期备份误拒）；
  登记端口只改 `role` 不改 `port_name`（人工覆盖 `ifName` 正是 2815 那次报错的成因）。
  **同一个「短名 / 全名」陷阱也存在于 CLI 回退**（2026-10-29 实测修复）：
  `display mac-address` 的 `Learned-From` 是短名（`GE0/0/25`）、`switch_ports.port_name` 是
  `ifName` 全名（`GigabitEthernet0/0/25`），`collect_worker._sightings_from_names` 必须按
  `running_config.name_keys` 互认、**唯一命中才认**，且**整份解析一条都对不上时抛
  `CollectionFailed('cli_port_names')`**。2026-10-29 前它只做精确匹配，2825 上 **62 行全丢而本轮仍记
  `success`**（等于静默把 62 条在线终端判成离线）。**别改回精确匹配。** 见 V7 §4.3。
  见 V7 §5.6 第 2 条「端口名自检」与 §5.1 同名段。
- **阻断执行与判定是两个开关，`ENFORCE_MODE` 默认 `off`。** `off` 只判定、记 `enforce_held`、**一条 SSH 都不开**；`dry_run` 读端口配置但**不写库、不发命令**；`apply` 才走「快照 → 下发 → 回显 + 读回 → `block_records`」。**不要把 `off` 改成默认 `dry_run`**：那会让「建了一条 `shutdown` 策略」等于「每轮去连那台设备」。同端口只保留一条未释放成功记录（原地更新，`created_at` 不动）；失败写 `result='failed'` 且 `released=true`。见 V7 §5.6.1。
- **解除阻断的「当前配置」只能由服务端从设备读，不接受请求体里的 `current_config`。** 带这个字段直接 `400`。以前收它等于让调用方自己宣布「端口已恢复」——`released=true` 进库而设备上的 `shutdown` 还在，运维只看库里那一行。原文命令与快照同源：`display current-configuration interface <port>`。模式沿用 `ENFORCE_MODE`：`off` 一律 `409 enforce_off` 且**不连设备**；`dry_run` 读设备但**不改记录**；`apply` 才在**配置与快照一致**时标 `released=true`。响应里 `mark_released`（配置已一致）/ `released`（真改了库）/ `sendable`（补偿命令能否照抄）**三个布尔不许混用**，`dry_run` 下第一个是 `true` 而库一行没动。设备读不到**不抛 5xx**：返回 `released=false` 并写 `audit_logs.action='block.release'`（抛异常会把审计行一起回滚掉）；**空原文按读失败**，不当成「配置全是默认值」。**不一致时只给草稿、不发恢复命令**——`shutdown` 的补偿是 `undo shutdown`（固件在实测清单里时可照抄，`sendable=true`），而 PVID / trunk 放行这类补偿没有实测，**草稿不可发送**。**点一次解除不等于端口复原了**：第一次点它给的是草稿（设备还关着），人照草稿下发之后再点一次，配置一致才 `released=true`。见 V7 §5.6.2。
- **★ 自动动作必须留审计指针（2026-11-23，V7 §8.8）。** 自动阻断**成功与失败都写** `audit_logs`：
  成功 `block.apply`、失败 `block.apply_failed`，`username='system:enforce'`，detail 带
  `request_id` / `trigger` / `operator_source` / `block_record_id` / `commands` / `snapshot_id` / `result`。
  **判定与拒绝不进审计**（`unauthorized`、`enforce_held`、`skipped_*`、`firmware_not_tested` 只进
  `detection_events`）。**审计写入必须包 SAVEPOINT（`begin_nested` 在 `add` 之前开）**：它和
  `block_records` 同事务，裸 try/except 挡不住 flush 失败——那会把阻断记录一起回滚成
  「端口被关、库无记录」。`block_records.operator` 新行一律 `system:enforce`，触发者
  （`system:collect` / `system:isolate_watch`）只进审计的 `operator_source`；历史行不回改。
  **`ui-console` 不是 actor**，不许出现在 `username`。审计保留 **180 天**，由
  `status_maintenance` 的 `audit_purge` 清理（0 行也写 `task_runs`）。
  **查询侧**：`audit-logs` 的 `actor_kind` 与写入口径同一个前缀判定（**无前缀才是人**，
  `NULL` 也算人），`total` 是过滤后全集、不许拿 `len(items)` 代替；「台账 → 时间线」
  （`GET /api/v1/timeline`，挂 `protected`）**审计只能经记录 `target_id IN` 关联进来**
  （`audit_logs` 没有 `switch_id` 列），`detection_events` 只取四类且必须带时间下界
  （索引 `029`）。**「记录在、审计缺」显示成「不知道」，不许写成「没有触发者」**。
- **只有显式标注 `role='user'` 的端口才可能被阻断。** 护栏为白名单式（V4 审计 `V5-P0-4` 引入）：`uplink`/`downlink`/`trusted`/`phone`/`ap`/`unknown`/`management` 全部永不阻断，`unknown`（含新纳管端口）降级为 `alert`。`uplink` 只指朝上游的那一端。`downlink` 是朝下游交换机的口（**判据是朝向，不看 `link_type`——access 下联也算**，2026-10-26 现场定案：2894 `GE0/0/30` 是 access，下挂非网管 PoE 交换机带 6 个摄像头，关断等于整串掉电），不做准入，也不作为终端位置，更不是 trunk 追加的起点。**标 `downlink` 不等于不做准入**：`unauthorized` 只看白名单，与 `port.role`、与 `admission_exempt` 都无关，告警照常产生。`management` 是管理端口，不做准入，也不当上联。`switches.admission_exempt` 是整台交换机不做准入，端口角色即使是 `user` 也不下发。任何新增阻断路径都必须先过这一关。
- **★ 端口类型与 voice VLAN 两道闸（2026-10-21 新增，`isolate_vlan` 退场后补齐）**：`shutdown` 路径原先只认 `role='user'`，而 `link_type` 与 voice VLAN 的检查**只存在于隔离 VLAN 的预检里**，隔离退场后这两道闸会跟着消失，所以补到 `shutdown` 路径上。
  - **trunk / hybrid 不自动阻断**（`reason=skipped_not_access`），带 `port trunk allow-pass vlan` 的口同样排除。**判据是「没有 trunk 特征」不是「`link_type == 'access'`」**——VRP 上 access 是默认值，`display current-configuration` 常常不打印 `port link-type access`，全库 917 个 `link_type IS NULL` 的口绝大多数就是这种默认 access 口，要求显式 `access` 会把它们全误伤。
    **★ `load_inputs` 必须把 `link_type` / `allowed_vlans` 搬进 `PortState`**（2026-10-29 修复）：漏搬这两列不会报错，只会让 `is_access_port` 把真 trunk 口判成 access——**护栏静默失效，单测还全绿**（用例直接构造 `PortState`，测的是判定，不是数据到判定之间的那段路）。回归用例见 `test_dm.py::test_load_inputs_carries_trunk_columns_into_port_state`。
  - **带 voice VLAN 的口不自动阻断**（`reason=voice_vlan_present`）。**库里的 `switch_ports.voice_vlan` 恒为空**（没有任何解析器写它），所以判据只能读**设备原文**（`undo voice-vlan` 撤销行不算）。PC + 话机共口关断会把话机一起踢下线。
  - **执行器要再判一遍**（`enforce_exec.live_refusal_reason`），读的是设备原文而不是库里的 `link_type`（配置备份刷新，可能过期）；**拒绝时不写快照**。
  - **单台单轮最多 5 个**（`checks.MAX_BLOCKS_PER_SWITCH_PER_ROUND`），超出的记 `skipped_quota`，只写 `detection_events`，不写 `block_records`、不下发命令，下一轮重新判定。**`isolate_vlan` 时代靠预检天然限流，`shutdown` 没有这道闸。**
- **`miss_rounds` 只在一轮成功采集结算时更新。** 禁止每台交换机返回时给「本表没有的 MAC」加一。只处理 `current_switch_id` 落在本轮成功交换机上的台账行；采集失败、被丢弃、超时、不可达期间不增不减，也不刷新 `last_collect_time`。barrier 的分母是本轮 `vendor=huawei`、`is_active=true`、**`collect_paused=0`**、**且有可用 SNMP 凭证**的设备（没凭证是配置错，不是设备故障，不进分母）。终态是成功、失败、丢弃、超时、**不可达**（`unreachable` / `unreachable_snmp`）。上一轮 barrier 未结束时不投下一轮。不在时钟到达时把还在执行的交换机当成失败。离线阈值是 `ceil(MAC_AGING_SEC / P) + 1`（默认老化 300 秒），不是固定 3 轮。采集健康度看 `last_collect_time` 是否超过 `2 × P`（V6-P0-2、V6-P1-7）。
- **★ 跨轮自动熔断已撤销（2026-10-29，V7 §10.1）。不要加回来。** 原条款「连续 5 次失败 → 熔断，`min(P×2^k, 15 分钟)` 退避试探」会让**按班次开关机的设备**在关机 16 小时后仍被跳过，**恢复后第一轮采不到**；而且被跳过的轮次不进可用性分母，8 小时在线的台会显示成 90% 以上甚至接近 100%（事实是 33.3%）。现在的做法是**每轮门控**：取 per-host 锁后先 `/usr/bin/ping`（1 秒）→ SNMP GET `sysUpTime.0`（4 秒 × 2 次），都不通就记终态、**不 walk**（关机台从每轮吃 60 秒降到约 9 秒），下一轮从零开始。**恢复上界是一轮 `P`**。`CIRCUIT_FAILS` / `circuit_open()` / `backoff_seconds()` **按 §10.1 删除（P1 落地，本轮只改文档）**；`fail_counts` 只作只读指标。**唯一的跨轮开关是人工停采 `switches.collect_paused`**（接口 `POST /api/v1/switches/{id}/collect-pause`），**禁止任何自动停采**，也**不要用 `deactivate` 代替**（它写 `switches_deleted_log` 且没有恢复入口）。**门控两通道都失败时 `last_error` 必须同时写两条原因**（`icmp_failed: …; snmp_get_failed: sysUpTime.0 无响应`，2026-10-30 A6）：只留 `icmp_failed` 会把「设备真关机」读成「只是禁 ping」，2026-10-30 分诊 13 台 `unreachable` 时就只能靠事后补查 `sysUpTime` 才分辨出来。这条只影响错误文案，`state` / `reason` 仍以 SNMP 为准。
- **★ `switches.status` 是永真的假值，不要再读、不要写（2026-10-29，V7 §2.5）。** 它有建表默认值 `'online'`、全仓没有一处写入，却被 `switch_public()` 回给前端。§2.5 已改为**读时派生**「采样过期」，`switch_public()` 的 `status` 字段**按 §2.5 移除（P1 落地）**；列本身保留不删、不动默认值。需要状态的一方在请求时按时间戳算（V7 §26.3）。
- **★ 设备状态看板（V7 §二十六，2026-10-29 定案；P0–P4 已落地，`LOAD_POLL_ENABLED` 默认已改成 1）四条不可退让的判据**：① **可用性分母 = 实际尝试的轮次**，不是成功轮次、也不是应有轮次；`up = snmp_ok 或 icmp_ok`，并**另出采集成功率**（`collect_rate = snmp_up / samples` 由服务端下发，**「设备 100% 可用 / 采集 50% 成功」是可能同时成立的**——按列名把 `up_samples` 当可用性分子就把监控侧故障报成了设备故障）。② **覆盖率按请求窗口算、不按已有行算**——把「应有样本数」存进桶里会在应用整段没跑时抹掉缺口，覆盖率永远 100%。覆盖率 < 50% 或样本 < 5 **不显示百分比**（3 个样本画 100% 是假结论）。**分母是 `窗口 / cadence`，不是 `窗口 / P`（2026-11-03）**：锚定排程之后一轮实际是 `max(P, 轮长)`（本机 `P=150`、一轮 234~630 秒），照 `window/P` 算应有轮次会得到覆盖率恒 **43.6%** < 50% → **三列可用性在正常运行时整块不显示**。`cadence` 取**实测中位轮长**，而停摆阈值取**最长轮**（保守上界）——**同一批数字里的两个统计量不许互填**，上界都夹在 `1800` 秒。③ **采集停摆时全部行降为「采样过期」并单独报停摆**，**不许出现「77 台同时离线」**——逐台判据分不开「轮子停了」与「设备真关机」。**停摆阈值 = `2 × max(P, 实测间隔)`，实测那一路现读 `task_runs`（`collect_health.interval_state()`，2026-11-03 人工拍板）**：原来写死 `2×P=300` 秒而一轮实测 435~630 秒，且 `last_collect_time` 写的是**轮次起始**时刻（`persist_round(now=moment)`，所以 `age` 谷底是一个间隔不是 0），于是**正常运行时横幅 100% 常亮、`collect_stale` 每小时 77 条、Webhook 每小时推一条假停摆**——常亮的告警等于没有告警。读不到实测时退回 `2×P` 并把 `interval_source=fallback` **显式下发到界面**；**别把阈值改回写死的数**，也**别用缓存**（`round_lease_sec` 与 `stale_collect_events` 是写路径，显式 `use_cache=False`）。**另有一条与轮长无关的早判据**（§26.8.1）：`due` 过期超过 180 秒且 `inflight` 不在 → 界面单列「排程未投轮」；它与「轮子在跑但一台都没采到」是**两条不同的事，不许合并成一条「采集有问题」**，Redis 读不到时那条是「不知道」而不是停摆。④ 历史只留 **180 天硬上限**（5m 7 天 / 1h 30 天 / 1d 180 天），**不建原始轮次表**（一天 7.4 万行）。**外加时段分布的两条**（P3 收口时踩到）：**钟点轴按调用方传入的 `offset_min` 归格**（桶存 UTC，不传就把「夜里 0 点关机」画到「下午 16 点」，而这张图唯一的用途是看钟点规律）；**窗口由数据给（`unreachable_hours.days`），界面不许写死「180 天」**——小时桶只留 30 天，1d 桶聚不出钟点。**外加负载两列的一条**（P4，§26.6）：**不是每轮读**，按 `round_no % LOAD_POLL_EVERY == switch_id % LOAD_POLL_EVERY` 逐台错开（默认 10 轮），取数复用旁路列那一段的 per-host 锁与单台超时；**「这轮没读」（`load_by_switch` 里没有这台 → 保留旧值）与「读了没读到」（传 `{"cpu": None}` → 如实写 NULL、界面「未采到」）是两种形状**，混了要么让 CPU 每十分钟闪一次空白、要么把「没读到」画成 0%。**保留的旧值必须带 `load_observed_at` 年龄；超龄（`2×LOAD_POLL_EVERY×P`）或设备不可达/采集失败时标「N 前读数」并沉底**（2026-12-09，V7 §26.6）。文案纪律：**不写「离线」（写「SNMP 不可达」/「网络不可达」）、不写「正常」（写「在线」）、不知道的写「未启用 / 未采样 / 未采到」而不是 0**。
- **★ 告警外发是「10 分钟摘要 + 通用 Webhook」，本阶段 API-only（V7 §二十七，2026-10-30 定案）。** 复用第 24 张 `alert_channels`（`config_json` **整块 Fernet 密文**，主密钥同凭证那份）；四个端点：`GET/POST /api/v1/alert-channels`、`PUT /{id}`（**只改 `name`/`enabled`**，改 url 一律 `400 immutable_field`）、`POST /{id}/test`。**列表与任何响应都不许回显** url / path / 口令 / HMAC 密钥，`url_host` 只到 `scheme://host:port`；**坏密文（换了 `master.key`）标 `config_error`，不许让整张列表 500**，也不许拖垮别的通道。摘要**搭 `status_maintenance` 的 600 秒班车**，不新增 beat 条目；**没有事件就不发、没有心跳**；去重键带 3600 秒 TTL 但 **Redis 不可用时照发**（重复推送的代价小于漏推）；投递 3 次 × 间隔 5 秒 × 单次 3 秒、**3xx 不跟随**、每通道一条 `task_runs`、**失败不影响采集与滚动**（滚动先提交，摘要另起事务）。**`SNMP_COLLECT_ENABLED=0` 时不发「采集停摆」**（关掉不等于坏了，一期默认就关），与「人工停采不进异常事件」同一条口径：**决定 ≠ 故障**。`X-NetPulse-Signature` 对**原始 body 字节**签名，**头名按大小写不敏感取**——`urllib` 实际发的是 `X-netpulse-signature`，硬比字符串会读成 None（2026-10-30 冒烟实测）。
- **★ 状态滚动的入口必须把 `now` 归一到 naive UTC（2026-10-30，V7 §26.9 第 4 条）。** beat 传的是 `datetime.now(timezone.utc)`（aware），`bucket_at` 从达梦读出来是 naive；不做归一，`status_rollup_1h` 每 10 分钟抛 `TypeError: can't compare offset-naive and offset-aware datetimes`，**一天 144 次全失败**，而 `test_dm.py` 的滚动用例一律传 naive 常量、**全绿**。滚动改入口照 `status_rollup._naive()` 做，`test_rollup_accepts_aware_now_from_beat` 不许删。**1d 依赖 1h，1h 失败时 1d 只报 `written=0`**——「静默 0 行」与「真的没数据」在返回值上一样，查滚动问题必须三个任务一起看。
- **★ ICMP 只走 `/usr/bin/ping` 子进程，且只许降级不许判离线（2026-10-29，V7 §15.11.2）。** 本机 `net.ipv4.ping_group_range = 1 0`，非特权 ICMP socket 被禁（DGRAM `EACCES`、RAW `EPERM`）；`/usr/bin/ping` 带 `cap_net_raw`，普通用户可用。**禁止改 sysctl、禁止给 Python 解释器 `setcap`、禁止自写 raw socket。** 主判据永远是 SNMP（现场有禁 ICMP 的交换机）；ICMP 只作第二通道，**不许单独判离线**。启动自检四项，**只有第 4 项「对一台在册交换机 ping 通」是真判据**（前三项只证明二进制能跑，回环不需要 cap）。
- **★ CPU / 内存的 OID 走的是「先补原文再核」这条路（V7 §15.11.1，2026-10-29 三关全过）。** 早先 `vendor/mibs` 缺 `HUAWEI-ENTITY-EXTENT-MIB` 原文，`hwEntityCpuUsage` / `hwEntityMemUsage` **只算叶名线索**；不许凭 Zabbix 模板、网上编号或记忆写死数字。顺序固定：补原文 → `resolve_oids.py` 核 → 真机 GET（0<x≤100、**两台不同固件**、与 `display cpu-usage` 同量级）。**三关已过，所以 `LOAD_POLL_ENABLED` 默认改成 1（2026-10-29 拍板）**；但界面写法不变：**开关显式关掉写「未启用」、读了没读到写「未采到」，都不写 0%**。
- **并发度分两项。** `K_i` 只数 SSH，默认 `K_ssh(P) = P/3600`（MAC、ARP、LLDP 走 SNMP，只把每小时一次的配置备份摊进 VTY）。净空是 `S = Σ(T_round,i) / W`，`T_round` 是该设备这一轮的墙钟秒数。工人副本数按 V7 §2.5 的工时 `Load` 计算。周期采集每轮算一次，禁止把 `T_snmp` 或 `T_round` 乘上 `K_ssh` / `K_cli`。全网退回 CLI 时才使用 V6 的包络 `K(P) = 1 + P/1800 + P/3600`，此时 `T_round = T × K(P)`，已生效的副本数不得低于 2 / 5 / 14。禁止把这份包络当成 SNMP 主路径的建议 `W`。向导用 `T_onboard = 15s` 预填初值（默认档 8 / 18 / 48），这个数不是建议 `W`，也不是 `T_snmp`。建议值未经人工确认不得改 `COLLECT_REPLICAS`。应用不挂载 Docker socket，不自己启停容器。禁止使用未分项的常数 `1.2`。同一台的 CLI 回退合并进一次 SSH，用实测秒数作为 `T_round`，禁止把全网 K 写成 `2.2`（V6-P0-1，V7 §2.1、§2.2、§2.5）。
- **★ 台账两处加锁必须同一排序键；维护班车不在 `collect` 队列（2026-11-04，P1 止血 + 容量第 2 步，V7 §2.5 / §26.6 / §11.1）。**
  ① `collect_store.ledger_rows_locked()` 与 `collect_worker._fill_arp_ips()` **都按 `mac_address` 排序 `FOR UPDATE`**：达梦 `-6403` 的成因是同一张 `device_ledger` 被两种顺序加锁（后者原来是「按 ARP 表行序逐条无锁 SELECT 再 UPDATE」），**把它改成按 `id` 或 `switch_id` 排序等于把死锁换个方向**，判据是 `tests/test_deadlock_retry.py::ArpBackfillLockShapeTests::test_lock_order_is_the_same_column_as_persist_path`（两处 `_order_column` 必须相等）。重试的形状也是判据：**只对错误码 `-6403` 重试、上限 2 次**（文案里出现「死锁」不算）、每次回滚都 `event_dedupe.release()` 放键、**每次尝试各自停自己的续租线程**、中间那次**不许 `abort`**（清了 inflight 会被派发器 10 秒后重复投递）、两次都失败**必须写一行 `task_runs(status='deadlock')`**——在此之前整轮回滚且一行不留，界面与「这台没采到」完全一样。**「台账只有一处写 `ip_observed_at`」这条前提不许破**：新增写入口就要重新推一遍锁序。
  ② `netpulse.status_maintenance` 路由到 **`maintenance`** 队列、由 `netpulse-maintenance-worker`（`--concurrency=1`）消费。**`task_routes` 与 `beat_schedule()["status-maintenance"]["options"]["queue"]` 必须同时改**（beat 投消息时带的队列优先于路由表，只改一处两边都不报错、隔离等于没做）；上线用 `scripts/deploy-maintenance-worker.sh`，它第一步就自检这两半并**重启 beat**。这条挪走的理由是**派发器的 `room = W − inflight` 只数 `poll_switch` 的 claim**，同队列的长任务在容量算式里是隐形的。**以后往 `collect` 队列加任务，先回答「它要不要进 `room` 的账」。**
  ③ 维护班车的四行 `task_runs`（`status_rollup_1h` / `_1d` / `status_cleanup` / `alert_digest`）**现在写真实起止 + `message.duration_sec`**，父行 `task_name='status_maintenance'` 记整班时长、`guard` 与各步耗时；`rollup_hours` / `rollup_days` 用 `_existing_buckets()` **一次读回已有桶**（原来是 77 × 169 = 13,013 次逐桶 SELECT），判据是「问库次数不随桶数增长」+「`_bucket_row()` 零调用」（`tests/test_maintenance_queue.py`）。**`netpulse:maintenance:busy` 短锁拿不到就跳过并留一行、不排队**，**Redis 读不到时照跑**并记 `guard=degraded`（滚动幂等）。原注释「低频轻任务不值得单开 worker」「耗时不反映任何有用东西」**两句都已撤销**，不要改回去。
- **★ 写放大三项改造（2026-11-04，V7 §2.5.2 / §4.5 / §27.4）三条判据，收错任何一条都不是「少写几行」而是把检测改掉**：
  ① **台账只写有终端位置的 MAC**，但 **`unauthorized` 事件一条不少**（AGENTS 那条「`unauthorized` 只看白名单、
  与 `port.role` 无关，**告警照常产生**」没有因为省写入而松动），`switch_ports.mac_count` / `suspect_cascade`
  仍按**全部** sighting 数，跳过的行数走 `SettleOutcome.ignored_non_terminal` 计数进 `task_runs.message.settle`。
  **硬判据**：位置在本台的行即使这一轮只在干道/上联被看到，仍照旧复位 `miss_rounds=0` 并刷 `last_seen`——
  `P=150` 时离线阈值 `ceil(300/150)+1=3`，「非终端一律不更新已有行」会让在线终端三轮内被写成 `offline`
  并补一条假 `disappear`（`test_settle_switch.py::test_row_on_this_switch_seen_only_on_trunk_stays_online`
  与落库侧 `test_dm.py::WriteAmplificationDmTests::test_row_located_here_is_still_refreshed_when_only_on_trunk` 各钉一层）。
  ② **2×P 抖动窗口只记终端位置**——这条是**准入正确性**不是性能：全量记窗口时核心机 `Eth-Trunk1` 上看到的
  每个 MAC 都会让接入机判 `mac_flap`（**不定位、不出 `unauthorized`、不投递阻断**，汇聚机每轮续窗口、300 秒内
  永不失效）。这是 W3-4 在整轮里修掉的形状被 2026-11-03 逐设备化重新引入，而对照用例只走整轮 `settle()` 所以没红。
  判据**只许复用 `terminal_places` 那一处**，不许在窗口层另写一份角色白名单。
  ③ **`unauthorized` 与它的决策行按小时去重**（`event_dedupe.py`，settle / decision **各一把键**，合成一把会把
  判定侧整行吃掉；非终端那类键用**本轮 `switch_id` + `reason`**，因为事件里的 `switch_id`/`port_ifindex` 是 `NULL`）。
  **去重只决定「要不要再写这行告警」，不决定判定**——喂给 `plan_round` 的仍是全量事件。
  **两条时序判据**：占键必须晚于幂等栅栏（`switches.last_poll_token`）；占键必须与写库同生死
  （`poll_switch_task` 整任务一次 commit，`LedgerRace` 与任何异常回滚时 `event_dedupe.release()` 退键）。
  违背任一条的后果是**这一小时这条告警永久没有**，不是多一条重复。Redis 不可用照写。
  **灰度是名单不是布尔**（`runtime_flags.py`：`COLLECT_TERMINAL_ONLY_LEDGER` / `COLLECT_EVENT_DEDUPE`，
  空=关、`all`=全网、逗号=这些 `switches.id`），**代码默认关**，生效状态随 `task_runs.message.write_amp` 下发
  ——「台账行少了」与「判定坏了」必须在读数上分得开。改开关要**重启 worker**（环境变量只在启动时读一次）。
- **★ per-host 锁必须覆盖两段取数，且「派发顺序」与「归并顺序」是两件事（2026-10-29，D18 / D19）。**
  - **旁路列段也要持锁**：`collect_side_blobs` 的 `lock` 是**必填关键字**（显式传 `None` 只允许出现在离线调度夹具里），段内按台 `try_acquire → 续租登记 → 取数 → 查 `renew_failed` → finally 释放`；拿不到锁按 `side_walk` 跳过（记 `side_skipped`），**不影响 MAC 结算、不推进 `miss_rounds`**。**别把它改回可选默认 `None`**——W2-1 降频后旁路列是 `T_round` 的大头，补锁前锁只覆盖 `mac` 段、覆盖率 **46.5%**（`test/2026-10-28-p0-plan/lock_coverage.py`），漏传的表现是护栏静默失效而不是报错。
  - **派发用 LPT（慢的先派）**：`collect_worker.dispatch_order` 读最近若干轮 `task_runs.message.per_switch_sec`，逐台取 `mac+side` 的**中位**降序；**缺历史的台按已知台的中位处理**（不排最后、也不假设它快）。**只认覆盖了本轮目标一半以上的轮次**——`task_runs` 里混着单台探针轮，不过滤会让除那一台外全无历史，LPT **静默退化成按 id 排**。
  - **归并 / 结算顺序仍必须按 `switch_id` 排序**：`run_round(order=...)` 只改入池顺序；同一 MAC 出现在两台时要判 `mac_flap`，输入顺序变了结果就变（`test_run_round_dispatches_in_order_but_settles_by_switch_id` 钉住）。
  - **真机 A/B（2026-10-29，各 8 轮随机分配）**：中位 301.38 → **282.72 秒（−18.66 秒，6.2%）**，成功台数中位 76.5 / 76.0。**但这一轮跑在 CPU 饱和的开发机上（墙钟是生产口径的 4–5 倍），只可用于臂间比较，不足以改 `P`——`P` 仍 90**。
- **端口下发的变更不回写 `switch_ports` 配置列**，一律由采集轮询回写（单一真相原则）。阻断前必须快照到 `port_config_snapshots`，否则解除阻断时无原值可恢复（V4-P0-3）。
- **单端口 MAC 数大于阈值标记 `suspect_cascade`，该端口禁止自动阻断。** 每轮按当前 MAC 数重算，小于或等于阈值必须清除，禁止一次误标后永久粘住。下挂小交换机/AP/话机共口会导致按端口阻断连带切断合法设备（V4-P0-5，V6-P1-4）。
- **准入的 `shutdown` 与 `isolate_vlan` 绝不下发保存命令。** 不执行 `write memory` / `save`。设备重启后端口必须自动恢复——这是最后一道兜底。重启或人工把端口带回启动配置后，下一轮可以再次下发，仍然不保存。**例外只有两处，都不是准入路径**——V7 §二十一 上联 trunk 追加在读回成功后按 PoC 记录的命令保存这一跳；V7 §21.6 Trap destination 下发**默认不保存**，保存是 **per-operation 显式勾选项**（照 SolarWinds NCM 的形态），勾选后仍在读回一致才保存。任何路径都禁止调用 Netmiko `save_config()`。
  - **§21.6 比 §21.4 更保守，这是有意的**：§21.4 是"读回一致且确实变了就自动保存"，§21.6 改成"默认不勾、勾了才保存"。SolarWinds 官方社区里其人员给的理由是：*"If a change happens to cause problems, you can relatively quickly recover from it with a reboot of the device **as long as the change is not written to memory**"*。**把保存做成显式动作，比系统替操作者决定更稳。**
  - **默认不保存与防自激环冲突时以接收侧为准**：设备侧的"屏蔽 NetPulse 账号上报"若未保存，重启即失效，所以 §3.3 第 5 条要求**接收侧那半边不依赖设备侧任何配置**，必须始终生效。
- **检测以轮询为主，不是以 Trap 为主。** SNMP Trap 走 UDP 会丢包，且 MIB-II 根本没有"新 MAC 出现"这类事件。Trap 只作为"立即触发一次轮询"的信号，永远不是判定依据。Trap 不得推迟周期轮询，也不得给缺席 MAC 增加 `miss_rounds`（V6-P1-11）。
  - **P4 已把「立即触发」接成按台探测（2026-11-19；2026-11-20 起默认跟随准入）**：
    **不配 `TRAP_TRIGGERED_PROBE` 时跟随 `ENFORCE_MODE`**（`dry_run`/`apply` 为开，`off` 为关；
    显式 `=0` 可单独关、`=1` 强制开）——「开了准入」自动带上插拔加速，见 V7 §3.3。
    **只有 accepted 的链路事件写请求**（uplink / 刚采过 / 去抖三种抑制不写，
    2026-11-20 修掉了原先写在 `_record_event` 里绕开抑制的问题）。
    请求写 `netpulse:collect:trap_probe`（30 秒过期、同台 10 秒合并），
    派发器用 `claim_probe` 只避让 inflight、**不读写 `due`**；任务 `poll_switch(probe=True)`
    不推进 `poll_seq`、不刷新 `last_collect_time`、不写状态/可用性样本，结束只 `abort()`
    **绝不 `finish()`**。只有 `netpulse:isolate:ports` 里的未释放隔离口豁免 60 秒
    recent-collect，自激/上联/去抖/队列上限不豁免（V7 §3.3、§30.31）。
    开关或 `ENFORCE_MODE` 改动要**同时重启 `netpulse-trap-listener` 与 `netpulse-worker`**。
  - **Trap 的"立即触发一次轮询"是自写，不是抄 SolarWinds。** NPM 全站**没有**这条链路（唯一的即时轮询是人工 `Poll Now`），它的加速手段是 **fast-poll**——轮询失败后 120 秒内密集重试。引用时不要把这段说成业界通行做法。
  - **"trap 不可靠"是 RFC 层面的事实，不是任何厂商的书面结论。** SolarWinds 当前官方文档里**没有一页**说过它不可靠、需轮询兜底或两者会不一致。引就引协议层，**不要假借厂商背书**（V7 §1.6 SolarWinds 行末已标注）。
  - **Trap 接收用 PySNMP 的底层 API，不是 hlapi。** `pysnmp==7.1.30` 的 `hlapi/v3arch/asyncio/` 下只有 `ntforg.py`（发送），**没有接收接口**；Trap 接收只有 `pysnmp/entity/rfc3413/ntfrcv.py` 的 `NotificationReceiver(snmpEngine, cbFun, cbCtx=None)`。V7 §3.2 原先只写"由锁定版本的 PySNMP 接收"，没写层级。
  - **防自激环（V7 §3.3 第 5 条）**：NetPulse 自己下发配置所产生的 Trap 必须丢弃，否则批量下发会自激成任务风暴。**原前四条管的是端口级洪峰，自激环是设备级——总量在阈值之下，但每台被下发的设备都会触发一次自己的采集，量小不代表不成立。**必须双向做（接收侧按 per-host 锁名单丢弃 + 设备侧屏蔽自身账号上报），只做一侧都不够。
  - **收到未翻译的原始 TrapOID 是接收端的锅。** 文本里出现 `iso.3.6.1.6.3.1.1.4.1.0` 即 MIB 装载有问题，报错放弃处理，别去查设备。已实测：无 MIB 时 `snmpTrapOID.0` 就是数字 OID，**分不出 linkUp 和 linkDown**。
  - **v3 TRAP 接收端走 `securityEngineId`，不是 `securityName`（本仓库第 6 次同款错误，2026-10-14 实测更正）。** `securityName` 是**用户名**（源码 `if securityName is None: securityName = userName`），填 engineID 会让 `usmUserEntry` 索引对不上、**静默收不到任何 trap**。**成因与上面那条 OID 同款：凭印象写参数名，没打开源码。**照抄 net-snmp 的 `createUser -e <engineID>` 直接套到 PySNMP 上会错——两者参数不同源。
  - **engineID 传错时，口令全对也验签失败**，因为 PySNMP 在 `add_v3_user` 里当场做密钥本地化 `localize_key(masterKey, securityEngineId)`，而 **USM 密钥本地化依赖引擎 ID**（RFC 3414 A.2）。所以 `switches.snmp_engine_id` 存在**不是因为索引要对上，是因为本地化要用对引擎**。
  - **取值坑（均已实测）**：`OctetString(hexValue=...)` **不带 `0x` 前缀**（带了 pyasn1 `ValueError`）；engineID 必须传 `OctetString`，传裸字符串静默失败；PySNMP 7 **没有 `VbString`**，varbind 值必须传 pyasn1 的 `Integer`，方法是 `add_varbinds`（snake_case），`UdpTransportTarget` 在 `pysnmp.hlapi.v3arch.asyncio.transport`。
  - **本仓库第 6 次同款错误的共同形状**：拿一个没核实过的标识符（OID、参数名、命令语法）去测/去写，把"没核过"当成"就是这样"，再用它支持一个预设判断。**查源码时才发现的，说明前一次是凭印象。**
- **★ 本期 Trap destination 定 `trap`，`inform` 推迟（2026-11-06 19:45 用户拍板，见 V7 §21.6.2 决定框）。原「走 `inform`，不走 `trap`」的口径已作废。**
  依据**不是「trap 更好」，而是「trap 已被端到端证明、`inform` 在正确状态下从未测过」**：trap 臂 2026-11-06 16:55
  在 `.27` 真实插拔收齐 `link_down`/`link_up`（`trap_events` id=4/5，`ifIndex=8`）；`inform` 在 11-05 的 A/B
  **没有判别力**（两臂都跑在缺 `notify-view` 的配置代上），修好之后从未重测 ⇒ 它是「未测」，**不是「不通」**。
  **禁止用「trap 通」推出「inform 差」**，也**禁止拿 §21.6.8 那轮的 0 包当反证**——那次 0 包后来定因为
  firewalld 未放行 `4162/udp`（§21.6.9），与 PDU 类型无关。
  **代码约束**：`trap_usm.py` 的**双注册保留**（删掉会让将来的 `inform` 退回单注册静默失败）；
  `config_pack` 本期**只注册 `trap` 一个形态**，但接口保留 `form` 参数 ⇒ **重开只加一个包、不改骨架**。
  - **历史事实（2026-10-14 真机 `?` + 本地回环验证，选型已被推翻但这两条本身没错，将来重测 `inform` 还要用）**：
    华为 VRP **支持 `snmp-agent target-host inform`**；INFORM 的权威引擎在**接收方**、`createUser` **不需要 `-e`**；
    PySNMP **不用写应答代码**——`ntfrcv.py` 的 `process_pdu` 对 `CONFIRMED_CLASS_PDUS` 已内置
    `return_response_pdu`（**实测发送端拿到了应答**）。**⚠ 但"一条 usmUser 收全网"的准确含义是
    「`securityEngineId` 只配一次（或干脆不传）」，不是「engineID 可以随便填」**：实测**不传 → 收得到**
    （默认就是接收端自己那个）、**传错 → 收不到**（本地化密钥按错值算的）；照「随便填」实现成每台一个，
    就是**全网收不到且没有任何报错**。另：`inform` **不一定省得掉 engineID**——`.27` 的 `u1` 绑了自己的
    `local-engineid`（§15.10.1.3），所以推迟它**不会额外增加** engineID 负担，也不会减少。
  - **★ `switches.snmp_engine_id` 与 `sql/dm8/007_snmp_engine_id.sql` 是本期 TRAP 的硬前置，不是「inform 跑通后即可撤」。**
    `usmUser` 注册要用它做 USM 密钥本地化（`localize_key`，RFC 3414 A.2 / V7 §21.6.5 步骤 3），**传错即验签失败**；
    设备重建后会变 ⇒ 还要一条刷新路径。**★ 2026-11-07 已全量回填 77/77**（此前 1/77 只有 `id=3172`）：
    **不再用 SSH 逐台读，而是从 `config_backups` 里取**——`display current-configuration` 本来就带
    `snmp-agent local-engineid` 那一行，77 台的最新备份全部命中、77 个值互不重复。入口是
    `python -m netpulse.engine_id`（默认预演，`--confirm YES` 才写，幂等，可反复跑当刷新路径用）。
    **「最新备份 = 设备现值」不是假设，是被验证过的**：`.27` 的四份备份是 `…D87450`(10-19、10-27 06:04)
    → `…DE2240`(10-27 07:26、10-28)，而 11-06 设备实测正是 `…DE2240` ⇒ V7 §15.10.1.3 记的 `…D87450`
    **是旧值**，「值会变」在 4 份备份里就发生过一次，不是理论风险。
    回填后 listener 启动行变成 `USM 注册：{'local': 2, 'device': 77}；跳过：{}；失败：0`（`missing_engine_id` 归零）。
    **但「注册上 77 台」≠「77 台会发」**：截至最新备份，`target-host` **0/77**、`notify-view` **0/77**
    （全局 `trap enable` 只有 `id=850` 一台），所以设备侧仍然只有 `.27` 一条链在发。这两件事不许混着说。
    **★ 2026-11-07 复核：「全网只缺一个参数」的推论已撤销**——
    `python -m netpulse.trap_readiness` 逐台预筛是 **74 台 `one_line_candidate` /
    3 台 `needs_view_setup`（851/853/2876，连 `read-view` 都没有）/ 0 台已配**；
    另有 3 台老 VRP（319/820/822）`usm-user` 省略 `group` 关键字、用户名是 `u2`、
    视图写 `iso`，产品代码原先两处都误判，已修并单测钉住。
    **第二个指令包仍不注册**（`config_pack.PACKS` 只有 `trap-target`）：
    「未分离」这条理由 **2026-11-07 16:22 已解除**——用户授权 `.26`（`id=111`）做真机测试，
    C/A/B/D 四阶段单变量对照 `packets_seen` 增量 `C=0 / A=0 / B=+2 / D=0`，
    设备侧 `display trapbuffer` 证明 A/B/D 三阶段都产生了 VTY 登录/登出通知
    ⇒ 实测 `notify-view` 是**出站这一关**的硬阻塞（V7 §15.10.1.4 更正框、
    `test/2026-11-07-trap-single-var/NOTES.md`）。
    **但卡点换成三条更硬的，仍不许写成「照此一行即可」**：老固件的链路事件叫
    `IFNET` 下的 `linkDown`/`linkUp`（Default/Current 都 off）、没有
    `FMRuMngRuPortLink*`，而 `config_pack.LINK_FEATURES` 硬编码的正是后者；
    V200R010 的全局 `trap enable/disable` 是**交互式**（`Continue? [Y/N]`），
    产品 `NetmikoChannel.send_config_line()` 答不了 `Y` 会**静默取消且 running config 哈希不变**；
    `TRAP_TESTED_FIRMWARES` 仍 **1/77** ⇒ 要做的是**按固件代际的多行指令包**。
    预筛草稿恒带 `executable=False` / `verification_pending=True`，**不是下发许可**。
    **判据坑**：`ignored_type` 只进全局计数（`recent_push` 仅 `accepted` 才调），
    按 `netpulse:trap:recent` 里的源 IP 数包会把「设备发了」读成「设备没发」；
    计数快照每 10 秒发布一次，做阶段对照两端要各等 >10 秒，并用空白/回退对照。
    **`.26` 是干净的写入实验台**：V7 §十五明写 `.27` 不宜再做写入实验；
    `.26` 五次实跑 running config sha256 每次精确回到 `ae6e9018…`，不碰端口、不 save。
    **回填后必须重启 `netpulse-trap-listener`**：USM 注册只在 `main()` 里算一次，快照刷新不会重算它。
    **「注册上几台」现可从 `GET /api/v1/trap/stats` 的 `data.published.registration` 读到**
    （Redis `netpulse:trap:registration`，2026-11-07 接线；此前只在 journald 里，
    `device: 77` 与 `device: 0` 在页面上同形）。**改了 `trap_stats.py` 要 api 与 listener
    两个 unit 一起重启**（全库只有这两个进程 import 它），别为此跑 `netpulse.sh restart`；
    字段为 `null` 是「不知道」，**不是注册 0 台**。
- **验证「某参数不重要」必须配一个反向用例。** 本次只跑「不传 → 通过」会得出过度泛化的结论，而那个结论恰好会诱导出错误实现。**推不出「完全不重要」，只能证明「不重要」的一个方向。**
- **★ 新增或改动的 HTTP 端点，落地前必须真发一次请求，或跑 `test/2026-10-29-p6-verify/scan_endpoint_names.py` 扫一遍。** 本仓库**没有 HTTP 层测试**（无 TestClient / httpx），端点函数体里的全局名只有请求到达那一刻才解析，`import netpulse.httpapi` 对缺 import 完全无感。现成的教训：P3 提交的 `POST /api/v1/status/switches/{id}/probe` 引用了没 import 的 `probe_switch_status`，**每次点「刷新这台」都是一个 500，而 758 条单测全绿**（它们测的是 service 函数，不是端点）。该脚本用 `dis` 取每个端点闭包里的 `LOAD_GLOBAL` 逐个查模块命名空间，**并且要配反向用例**——对 HEAD 版跑它恰好报出 `probe_switch_status`，才说明脚本本身在工作。
- **`snmp-agent sys-info version` 的 Trap 行不是独立开关，而是随 target-host 联动（2026-10-14 实测，原结论已作废）。**
  `.27` 实测：配 inform v3 之前 Trap 行 `SNMPv3:disable` → 配完 **`enable`** → **undo 掉 target-host 后自动回到 `disable`**；
  （**这条是 10-14 用 `inform` 测的**。11-06 改用 `trap` 下发后没有逐条复核同一行，但它联动的是「有没有 target-host」，
  **与 `form` 无关**——所以下面那句判据照用，**要复核的是「trap 形态同样会点亮这一行」这个未经复核的点**，别当成已验。）
  而 running config 里 `sys-info version` **始终只有一行**（Polling 侧）。
  **所以「必须先单独下 `sys-info version trap v3`」是错的——那条命令不存在、也不该找。**
  版本与级别写在 target-host 的 `params` 里就够了。**读这一行仍有价值：Trap 行全 disable 就说明这台还没有 target-host，直接判 `refused`。**
- **「用报错信息当答案」比打 `?` 安全，优先用。** `Error: Incomplete command found at '^' position.` 里的 `^`
  指向的正是**第一个不被接受的位置**，由此直接得出「`params` 必填」「版本必填」等结论；
  `Error: Too many parameters found` 说明**参数给多了**（写 `undo` 时尤其有用）；
  `Error: The specified target host does not exist.` 说明**撤销的正确性可验证**（找不到对象 = 本来就没有），
  比「undo 无回显」好用。**`?` 一旦参数够全就会执行命令，报错则完全不会动任何东西——两者不可互换。**
- **「漏写 SNMP 版本会静默降级成 v1」在 `.27`（当时 `V200R022C00SPC500`）上不成立——设备直接拒绝。**
  （**这台 2026-10-27 已升到 `V200R024C00SPC500`，本条未在 024 代复测**；`TRAP_TESTED_FIRMWARES` 里那个
  `V200R024C00SPC500` 说的是 11-06 trap 下发实测的那一代，**不是本条的依据**。）
  实测漏写 `v3 privacy` 回 `Error:Incomplete command found at '^' position.`，`^` 落在用户名之后 → **版本是必填项**。
  **但这不等于全局结论**：官方文档 EDOC1100208827 明写 *"If no SNMP version is specified… SNMPv1 is used by default"*，
  **实测赢文档只能限定在这一台这一版上，其他固件（尤其 V600）仍按「可能静默降级」对待。**
  **写代码时不要把「本固件会静默降级」写进注释或错误处理**——按拒绝处理即可，**对不存在的行为做防御是另一类错误**。
- **★ 用 `?` 做 CLI 探针的安全判据只有一条：只对「还有必填参数没给」的那一层打 `?`。**
  此时命令不完整，帮助必然打印，不可能执行。（2026-10-14 三次安全探针全部符合，哈希前后一致。）
  **`?` 的边界**：末层给出的是**值格式**（如 `X.X.X.X  IP address of target host`）而不是关键字列表，
  说明该关键字是这层的最后一个——**此时 `?` 已经答不了「它后面还有什么」，只能真配一次看报错。**
  - **`?` 在参数已完整时不触发帮助，而是直接把命令执行掉。** `snmp-agent trap enable feature-name ifnet ?`
    就这么下发了一条真实配置——因为 `trap-name` 可选、帮助里给了 `<cr>`。**任何 `?` 探针列表都不能包含一条本身就能 `<cr>` 执行的命令。**
  - **裸 `snmp-agent trap enable` = 全局打开所有 trap**，且弹 `[Y/N]`。**绝不能发裸形态**；而这条提示本身也是陷阱——弹出后**后续命令的首字母会被当成 Y/N 的答案，整个序列错乱**。
- **`undo` 的参数形态可能与正向命令不同，**不要照抄。实测三写法：正向完整形式
  `… params securityname u1 v3 privacy` → **`Too many parameters`**；**`… params securityname u1`（截断到用户名）→ 成功**；
  不带 `params` → `Incomplete command`。**「不为反向操作另写模板」这条纪律的具体反例：形态相同不代表参数集合相同。**
  **且撤销后必须读回确认**——`trap enable` 那次撤销就留下了不可再撤的 `undo …` 残留行。
- **★ 定位"那台可写设备"不要用 `ssh_profile_id`。** 它是**共享档案**——`151` 绑着 **76 台**。按它查出来的第一条是另一台**生产设备**，本次因此在一台上进了 `system-view`。**按 `switches.id = 3172` 精确定位**，并在连上后**先比 sysname，不符立即断开、一条命令都不跑**。§15.9 记的写入实验机是 `id=3172`（S5735S-S48T4X-A / sysname `test`；**固件 2026-10-27 起升级为 `V200R024C00SPC500`（库里实测），此前是 `V200R022C00SPC500`**——10-14/10-16 那批 `?` 探针与写法坑测的是 022 那代，**引用那些结论时要标固件代**，别默认 024 也一样）。
- **★ 写类实验前后要比 running config 的哈希。** 本次就是靠它抓到了 `?` 静默执行导致的配置变化——**那一发无回显、不报错，只表现为哈希变了**，没有这道比对就发现不了。这是 §15.9「写动作与记录动作分离」的延伸：**记录动作本身也要能被校验**。
- **达梦两个已踩到的写法坑**：`model` 是**保留字**，`where(Switch.model == ...)` 报 `[CODE:-2007]`；布尔列**必须用 `== True` / `== False`，不能写 `.is_(True)`**。
  ~~`DMBoolean` 只重写了 `bind_processor`、没重写 `literal_processor`，所以 `.is_(True)` 生成 `= true`~~
  **2026-10-28 真库只读实测更正机制**：`DMDialect.supports_native_boolean = False`，SQLAlchemy 先把布尔字面量渲染成 `1`，
  于是 `.is_(True)` 编译出的是 **`switches.is_active IS 1`**（不是 `= true`）——达梦照样报 `[CODE:-2007] 语法分析出错`。
  **结论不变（`.is_()` 布尔不能用），但成因不同**：写修复时若按「生成 `= true`」去补 `literal_processor`，
  只会把 `IS 1` 变成 `IS true`，**`IS` 后面接值这件事本身就不合法**。
  **`.is_(None)` 不受影响**（渲染成 `IS NULL`，实测通过），`collect_store.py:171/185/197` 那三处是安全的。
  ~~待确认生产代码里有没有 `is_(True)` 的用法~~ **已闭合（2026-10-28）**：全仓（除 `.venv`）布尔 `is_()` **零调用点**，
  唯一命中是 `port_panel_service.py:224` 的 docstring 警示语本身。**不是潜伏缺陷，是已防住的写法约定。**
- **自动阻断必须晚于本轮 MAC 结算。** 单台采集回调只入缓冲。先合并本轮成功表、处理 `mac_flap` 与 `suspect_cascade`，再投递 `enforce`。同一端口已有未释放成功阻断、且采集仍看到阻断效果时，不再投递。采集看到端口已回到启动配置时写 `block_drift`，记录保持未释放，下一轮可以再下发，下发前重新快照。同一端口不保留两条未释放成功记录。采集 worker 共用一个 `collect` 队列，禁止按 IP 哈希到固定队列（V6-P0-4、V6-P1-9）。
- **MAC 地址在所有入口统一归一化为小写冒号格式**（`aa:bb:cc:dd:ee:ff`）。示例中出现的 `AA-BB-CC-DD-EE-FF` 必须在入库前归一化。
- **端口双字段存储** —— `port_ifindex`（定位用）与 `port_name`（展示用）。绑定与阻断都以 ifIndex 为准。各厂商命名不同（`Gi0/5` / `GigabitEthernet0/5` / `GE0/0/5`）。
- **调用方传入的身份不可信。** `operator` 与 `client_id` 必须取自 API Token 及其所属 `api_clients`，绝不能取自请求体。写接口以 `approval_ticket_id` / `ticket_id` 作为幂等键，分区键是 `client_id`（V6-P1-2）。
- **凭证必须加密存储，且只有一个真相。** V3 中明文的 `snmp_community` 列是已列明的缺陷，不要重新引入任何明文凭证字段。SNMP 与 SSH 凭证的真相来源是 `credential_profiles`（V7 §7.6），`switches` 只存 `snmp_profile_id` / `ssh_profile_id` 两个引用；`switches` 上原有的 `*_encrypted` 列降级为**解析快照**，由服务端在登记、改绑或显式 resolve 时写入，**任何路径都不接受请求体直填**。改档案 `revision + 1` 但**不自动改设备**——一次编辑不可能让 200 台同时换密码，做成自动生效只会表现为全网采集失败。轮换顺序固定为：先改设备 → 再改档案 → 再 resolve。被引用的档案拒绝停用（`409`），档案只停用不删除。列表与详情接口永不返回凭证明文或密文，只回 `has_*` 布尔。**算法枚举取「PySNMP 支持」与「华为 VRP 支持」的交集，不要把库的枚举照抄给界面**（V7 §7.6.9）：auth 只有 `MD5` / `SHA`，priv 只有 `DES` / `3DES` / `AES-128` / `AES-192` / `AES-256`。安全级别由 auth/priv 组合推导，不单独存列。`v3` 下写 community 必须为空。`AES-192` / `AES-256` 的 OID 族在 §15.1 实测前没有定论，不得写成确定值。
- **★ 单机部署是 systemd 一组 unit（2026-10-30 起，V7 §11.1；2026-11-27 复核为七个，含 ops-worker 与 trap-listener）。** unit 在 `scripts/systemd/`（`netpulse-api` / `netpulse-worker` / `netpulse-enforce-worker` / `netpulse-maintenance-worker` / `netpulse-beat` / `netpulse-ops-worker` / `netpulse-trap-listener`，装到 `/etc/systemd/system/`），**环境变量只有一份** `/etc/netpulse.env`（各 unit 共用 `EnvironmentFile`；`ENFORCE_MODE=off`、`SNMP_COLLECT_ENABLED` 与 `TRAP_LISTENER_ENABLED` 都在那里，**不散在 unit 文件里**——改运行参数不该改 unit，也不该被 `git checkout` 覆盖）。**`netpulse-trap-listener` 自 2026-11-27 起纳入 `SERVICES`，由脚本统一启停；功能仍要求显式 `TRAP_LISTENER_ENABLED=1`，未开启时脚本拒绝整组 `start/restart`，避免其他服务先起来。** **★ 改代码后七个 unit 都要重启**（2026-11-20）：`netpulse-ops-worker` 也会经 `main → httpapi → block_records` 导入新模型；只重启 api/worker 会让它停在旧模块缓存，任务 `ImportError` 且票据永久停在 `applying`（V7 §30.33 ④）。
  **★ 启动入口已收归 systemd（2026-11-02）**：`scripts/netpulse.sh` 与 `netpulse_manager.sh` 的 `start/stop/restart/status/enable/logs` 现在是 `sudo systemctl` 对 `SERVICES` 数组的包装（**新增 unit 只改数组那一行**，`install_hint` 也从它生成——手写名单漏一个，现象就是「那个队列从不消费」），**不再自己 `nohup` Web 进程**。旧写法只起 `python -m netpulse.main`，所以「重启服务」根本不会重启 worker/beat——改了采集代码会出现「界面是新的、beat 仍按旧 schedule 投」（`P` 自 2026-11-03 锚定排程起每轮现读，改 `P` 不再需要重启 beat；`SNMP_COLLECT_ENABLED` 仍需要）。`foreground` / `--port` 保留为**临时实例**（只 Web、不含周期采集，脚本会打印这句警告）。
  **同日起各 unit 各带 TCP 就绪门**（`scripts/netpulse-wait-tcp.sh 90 …`，并 `Wants=/After=docker.service`）：**api 只等达梦 5236、不等 Redis**——Redis 坏了读可降级、写必须拒绝，这种时候界面更要开着显示「采样过期」；**worker/beat 等 6379**——broker 断了它们无事可做，而 Celery 自带重连让 `systemctl status` 永远 `active`，「进程活着但零轮次」只能从日志看。**启动前的依赖检查已分三层（2026-11-26）**：`scripts/netpulse.sh` 的 `prereqs()` 按「容器在不在 → 起没起 → 端口通不通」判，缺就拒绝 `start`/`restart` 并打印该跑的 `docker compose up -d <svc>`；只查不动服务用 `precheck`；Redis 缺而要先开界面用 `--allow-no-redis`（**达梦没有降级选项**）。就绪门的超时消息同样附带处置命令。**注意脚本层与 unit 层的口径不一样是有意的**：unit 的 api 就绪门仍只等 5236 不等 6379（Redis 坏时界面更要开着），脚本层拦得严是因为 `start` 一次起整组服务，放行就等于制造「全 active、零轮次」。仓库模板 `scripts/systemd/netpulse.env` 的 `SNMP_COLLECT_ENABLED` 已改成 **1**（装机即自动采集；**代码默认值仍是关**，`snmp_enabled()` 只认显式 `=1`，离线夹具与单测不受影响，`ENFORCE_MODE=off` 不动）。Redis 容器的 `restart: unless-stopped` 当时写进了 compose 文件（**2026-11-26 两份 compose 合并为根目录 `docker-compose.yml`，两个服务一起改成 `restart: "no"`，开机自启这条已由人工撤掉**）——2026-11-02 实测过一次「三个 unit 全 active、界面能开、采集零轮次 97 分钟」，**但那 97 分钟不能记在 broker 头上**：按 `journalctl --list-boots` 复核，其中 **73 分 58 秒是整机停机**（09:52:34 关机、10:58:35 开机、11:03:52 又关机、11:11:49 再开机），机器只开着约 23 分钟，**Redis 真连不上是开机那两段的约 14 分钟**（42 条 `Connection refused` 也只覆盖这两段）。V7 §11.1 同一处已同步更正。**查这类空档一律先分三段——「机器没开 / 依赖没起 / 进程活着但不干活」，别把前两段合并成「依赖坏了」**；`RestartCount=0` + `unless-stopped` 只能证明容器此刻的策略对，不能当某段历史空档的归因。
  **★ `netpulse-worker` 的 `TimeoutStopSec` 已从 180 提到 420**：本机实测一轮 406~510 秒（生产口径的 4~5 倍），按 180 秒到点就是 SIGKILL，可能正好落在写库中途。**日志走 journald**（`journalctl -u netpulse-api -f`），不再写 `.runtime/server.*.log`（那份没有轮转，24h 观察窗口能到几百 MB）。**`--concurrency=2` 不是 `W`**：一轮之内的并发是工人池（`W=19`），Celery 进程数只决定同时能跑几个任务。**★ 改 `P` 不用重启 beat**（2026-11-03 锚定排程后每轮现读；本节前半句与仓库里旧的 unit 注释已作废）。只有 `SNMP_COLLECT_ENABLED` 这类 import 时读一次的开关切换才要 `systemctl restart netpulse-beat`。**★ fd 上限（2026-11-02）**：各 unit 都带 `LimitNOFILE=65535`；`redis_client()` **必须按 URL 复用**——每次新建且不关闭，1616 轮后攒 1022 个 ESTAB→6379，撞 1024 软限后每轮 77 台全记 `Errno 24`，症状是「设备全都不可达」而不是「Redis 挂了」（见 V7 §11.1、`tests/test_host_lock.py::ClientReuseTests`）。
- **开发库是达梦 DM8。** ORM 只使用标准 SQLAlchemy 类型，不使用 `JSONB`、UUID 列或数组，也不把模型写成达梦方言类型。建表语句以 V7 §7.4 为准。以后换库只改建表语句，不改模型。这台实例的 `LENGTH_IN_CHAR` 是只读 0，人可读字段的 `VARCHAR` 已按字符容量乘 3。不要把 `dm.ini` 改成 `LENGTH_IN_CHAR=1`，也不要为此重启达梦。
- **一期不做周期采集。** `SNMP_COLLECT_ENABLED` 默认关闭。即使打开，`MacSource.walk` 仍拒绝，不能把没有交换机写成采集失败。CLI 回退保持关闭。**`COLLECT_REPLICAS` 与 `P` 的真相来源是文件 `backend/.runtime/collect_replicas.json`**（`{"value": 19, "period_sec": 150}`，2026-10-30 拍板 P3；Redis 键 `netpulse:COLLECT_REPLICAS` / `netpulse:COLLECT_PERIOD_SEC` 只在多实例部署时才是真相，**两种存储不要同时改**），不新增表（§7.2 的第 26 张是 `credential_profiles`，与本条无关）。向导预览不写这个文件。**回落必须可见**：`GET /api/v1/wizard/replicas/current`、`/wizard/period`、`/collect/freshness` 都带 `source`（`stored` / `default_fallback`），页面横幅在回落时显式写「采集周期 P 用的是默认值」——回落 8 / 90 与「人工确认过 8 / 90」在数字上一样，不标出来分不清。应用不挂载 Docker socket。根目录 `docker-compose.yml`（2026-11-26 由 `docker-compose.redis.yml` 与 `dm8/docker-compose.yml` 合并）只提供 Redis 与达梦两个依赖容器，**都是 `restart: "no"`，一律人工起**。
  - **2026-10-13 修订**：本条原先写的是「一期不连接设备」。现在**人工触发的主动探测是真连设备的**——界面上点「重新探测」，会发 SNMP 读 sysDescr 与 FDB 表，读不到 CLI 表时还会开一次 SSH 跑 `display mac-address`。**为什么放开**：§15.1 的对账已达成（`hwdbDynFdbTable` 与 CLI 一致率 99.5%），探测又是人在界面上点一下、跑完就结束的单次只读动作，与「按周期自动采集并驱动结算」是两件风险完全不同的事。
  - **两个开关必须保持独立，不要合并。** `SNMP_COLLECT_ENABLED`（默认关）只管周期采集；`SNMP_PROBE_ENABLED`（**默认开**）只管主动探测。合并的后果是打开探测会连带让 celery beat 注册 60 秒一次的 `collect_tick`，一期那是空转。测试里也**必须**把 `SNMP_PROBE_ENABLED` 压成 0，否则单元测试会真的发包（实测耗时从 2 秒涨到 75 秒）。
  - **探测要放线程池。** `POST /switches/{id}/probe-mac-source` 里用 `run_in_threadpool` 包住整个 `probe_mac_source`。CLI 那一级要开 SSH 会话、VRP 还会分页翻页，整趟可能 20 秒以上；跑在事件循环上会把整个服务卡死，而且探测内部用 `asyncio.run` 驱动 PySNMP，在事件循环里调用直接抛 `RuntimeError`。
- **协议栈和队列不自写。** SNMP 只用锁定版本的 PySNMP，SSH 只用锁定版本的 Netmiko，任务只用 Celery。MAC / ARP / LLDP 的默认路径是标准 MIB，叶名对照 `SNMP::Info`。禁止把 PacketFence 或 FreeNAC 的源码放进仓库；FreeNAC 不作为参考实现。禁止调用 Netmiko `save_config()`。
- **第一版只适配华为 VRP。** 只调度 `vendor=huawei`。思科、H3C、锐捷、中兴是 TODO，不写驱动、不采集、不阻断、不改 trunk。路径上出现非华为交换机，trunk apply 整单拒绝。海康摄像头不登录。
- **华为 VRP 的 CLI 回退只用锁定版本的 ntc-templates。** MAC 模板是 `huawei_vrp_display_mac-address`。该固件的现场样本未通过前，不得让该型号走 CLI 回退。解析失败或条目没有端口时，本轮记失败，不用残表结算。不要把这套模板用于华为以外的设备。LLDP 第一版只有 SNMP。walk 成功且 0 行记成功空表；失败不加 `K_i`，不编造 `display lldp`。SNMP 主路径只 walk 基础 community 上的 `dot1qTpFdbPort`（索引含 `dot1qFdbId`）。**取数阶梯四级**：Q-BRIDGE `dot1qTpFdbPort`（记 `snmp`）→ 私有 `hwdbDynFdbPort` 的 2011/56813 **两棵都试**（记 `snmp_l2mam`）→ **标准 BRIDGE-MIB `dot1dTpFdbPort`（`1.3.6.1.2.1.17.4.3.1.2`，记 `snmp`）**→ CLI（记 `cli`）。第③级是**企业号不认识时的兜底**，命中就不要退去占 SSH 会话；它返回桥端口号，要经 `dot1dBasePortIfIndex` 映射，且索引里没有 VLAN，所以排在私有表后面。**别再把它记成「读不到 / 不采 MAC」**——那是 2026-10-13 拿不存在的 OID `.4.3.1.1.2` 测出来的错结论，见 V7 §4.3.1 更正框（这是本仓库第 5 次同款 OID 错误）。`hwL2IfPortIfIndex` 在 Q-BRIDGE 有行时也要用来做端口映射。`community@vlan` 为空不能单独触发 CLI。
- **SNMP walk 只有一份实现：`backend/netpulse/snmp_walk.py` 的 `walk_column()`。** 各处探测脚本
  不许各写一份 walk，逐表逐设备的差异用 `method` 参数表达（`"bulk"` / `"next"`），不靠复制粘贴改。
  **GETBULK 会把下一个列的条目混进同一个响应**（现场 YunShan / V600R023C00SPC500 的
  `hwdbDynFdbTable` 实测：`repetitions=64` 的第 4 包返回 64 个 varbind，落在目标列的只有 13 个，
  首个 OID 是 `…3.1.4.…` 而末个是 `…3.1.8.…`）。所以必须：① 先挑出**落在目标列**的 varbind
  （前缀用「目标列 + `.`」，不能只判 `startswith(base)`）；② 用其中**最后一个**的 OID 当下一包游标；
  ③ **只有整包一个目标列的 varbind 都没有**才判定到头。天真的写法（拿整包最后一个当游标、
  末个不在目标前缀就 break）会把同包内的目标列行一起丢掉，205 行读成 192 行，**表现为「设备
  少报了 13 条 MAC」，与真实覆盖缺口在现象上无法区分**。GETNEXT 一次一个 varbind，
  天然不受影响——所以现有走 GETNEXT 的代码是对的；**切 GETBULK 前必须先把这个模块用起来**。
  **GETBULK 已是默认取数方式**（全网 21 台 × 7 列实测都能走完，0 轮作废），
  GETNEXT 只在 GETBULK `completed` 为假或读到 0 行时兜底。见 V7 §4.3.3。
- **探针报的数字在归因到设备之前，先查探针。** 本仓库已经因为跳过这一步把「探针的错」
  当成「设备的缺陷」上报过**四次**：① V7 §4.3.1「私有 MIB 也不行，一条都没命中」——
  比对方法的产物（两次相隔 40 多分钟的抓取，而老化只有 300 秒；两侧 MAC 归一化不一致；
  索引切分错位）；② 「私有子树 0 个节点」——脚本只统计深度 ≤2 的节点，
  11,338 个 varbind 被筛成 0；③ 「V600 上少报 17 条 MAC，是稳定的覆盖缺口，
  不是老化、不是探针错」——**那句话写「不是探针错」时手上没有任何证据**，
  只是查设备比查自己容易，就先查了设备；④ 「407 的 GETBULK 实现不完整」——
  实际是 RFC 3416 §4.2.3 规定的表尾越界，**我的计数口径把必然当成了异常**。
  **四次的共同点都是先查了设备、没先查探针。** 排除法要真正排除**每一个**候选，
  不能只排除那个不方便查的；复现不了、换一种取数方式就变了的差异，默认先怀疑探针。
  **2026-10-17 又追加四次（合计八次），形态比前四次更基础——全是「拿没核实过的接口去问设备」**：
  ⑤ **`walk_column` 的 `rows` 里第一项是完整 OID，不是裸索引。** 拿 `…2.2.1.2.13`
  当索引再拼一次 OID，设备回 `No Such Instance`——**看着像设备没这列，其实是我拼错了**。
  ⑥ **PySNMP 的 varbind 是 `VarBind(oid, value)`：`vb[0]` 是 OID，`vb[1]` 才是值。**
  `int(vb[0])` 抛 `TypeError`，**若被 `except` 吞掉，几个值会一起变成 `null`，
  而设备回的是正常的 `= 1`**——**静默吞异常把「取值错」伪装成「没采到」**。
  仓库里 `probe_fdb_getnext.varbind_value()` 早写的就是 `varBinds[0][1]`，**该先查没查**。
  ⑦ **同一台设备两张表两种端口名格式**：`display interface brief` 的表头列是**全名**
  `GigabitEthernet0/0/9`、`display mac-address` 的 `Learned-From` 列是**短名** `GE0/0/9`。
  拿错格式得到的 **0 行与「表就是空的」在返回值上完全一样**。
  ⑧ **子串匹配会命中 IP 里的数字。** 判「VLAN 177 有没有网关」写成
  `"177" in display ip interface brief 的输出`，被 `192.127.177.251/24` 命中，
  得出一个**看起来合理的错误结论**。**只匹配 `^Vlanif177` 开头的行。**
  **这四次的共同点：前四次是「口径算错」，后四次是「接口本身没核实」。后者更该先读源码——
  仓库里往往已经有一份对的写法（如 `varBinds[0][1]`），只是没去看。**
- **统计量与判据不可互串，也不可跨判据填表（2026-10-17 三次，同属此类）**：
  ① **「P95 的 nearest-rank」与「中位数」是两件事，混用差一个数量级。** 把
     `p95_nearest_rank(逐台值)` 当「全网逐台 P95 的中位数」，77 台时它取**第 74 位**（38.4s）
     而不是**第 39 位**（4.64s）。**后果不只是数字错**：慢台阈值跟着变成 76.8s，于是算出「慢台 0 台」，
     而同一批日志里明明有一台 74.58s —— **自相矛盾的结论差点就这么通过了。**
     **判别办法：自己的数与被测脚本自己输出的数对不上，先怀疑自己用错统计量，别急着怀疑数据。**
  ② **`Load(P) = ΣT_p95 / P`，而 Σ 与 P 无关，所以 P 越大 `Load` 越小。** 写成 `mid * p / 60`
     就把方向弄反了。对照既有容量表那行 `Load(90) = 19.020 × 60 / 90` 就能看出来。
  ③ **绝对阈值与相对判据的数字不能互填。** 曾把「15 台已超 `COLLECT_TIMEOUT_SEC=30`」
     当成慢台数填进 `P95 > 2 × 本批中位` 的表里，**而且已经写进了 V7**。
     **并排表里的每一个数都要有一手出处的脚本背书。** 查法是**直接重跑当初那个脚本**
     （`design_numbers.py` 一跑就给出 A4′ 27 台 / 10-16 16 台）——
     **而 CHANGELOG 原本是对的，错的是新填的表**，这个反转不查到底就不知道。
- **CLI 探针只能问设备「支持什么」，不能反过来证明「不支持什么」。** 2026-10-17 差点又栽一次：
  接口视图 `port ?` 列出的 11 个关键字里没有隔离类，于是差点下结论「本设备没有隔离命令」——
  **但 `port ?` 只列 `port ` 带空格的关键字族，连字符形式的 `port-isolate` 根本不在这一层**，
  而 `.27` 上恰恰有 `port-isolate enable`。**探针问错了问题，答案干净，结论却是错的。**
  正确做法：**用 `display` 侧反推**（`display port-isolate ?` → `group`，`display isolate ?` → `Unrecognized`），
  并**配一条对照探针**（如 `display qos ?`）证明 `?` 本身工作正常。
  **`display` 是唯一可以放心打 `?` 的命令族**——它没有配置副作用，即使命令完整、真被执行了也不改配置。
  配置命令打 `?` 仍守 AGENTS.md 那条：只对「还有必填参数没给」的那一层打。
- **厂商命令必须对着真机核，不能凭印象，更不能跨厂商串。** 2026-10-17 在 V7 §九 发现
  `isolate_vlan` 写的是 **`port access vlan N`**，那是**思科 IOS `switchport access vlan` 那一族的语法**；
  华为 VRP 实测 `Error: Unrecognized command found at '^' position.`，正确命令是 **`port default vlan <1-4094>`**。
  **为什么一直没被发现**：§七 的快照解析、§5.6 的字段名、设备上真实存在的配置行**全都是 `port default vlan`**，
  所以这一行**与全文其他各处本来就自相矛盾**，只是一直没人拿它上真机验过。
  **且后果不是笔误级别**——§15.9 已实测「Netmiko 对不存在的命令不抛异常」，
  照原句实现会拿到一个**没有 `Error:` 的回显**、把失败判成成功，而设备什么都没变。
  **凡是要写进 §九 / §五 的设备命令，落地前必须有一次真机回显留档。**
- **视图内一律用 `Netmiko.send_command_timing`，不要用 `send_command`。** 后者等的是**用户视图**提示符
  `<sysname>`，而 `system-view` 一发出去提示符就变成 `[sysname]`，等不到就抛 `ReadTimeout`。
  另：**不要用 `dev.enable()` 进 `system-view`**——登录账号已是 privilege level 15 时 Netmiko
  认为已在特权态，`enable()` 直接返回而**并没有发命令**，紧随其后的 `interface` 就在用户视图被判 `Unrecognized`。
  改用 `send_command_timing("system-view")` 并**校验回显含 `Enter system view`** 再往下走。
- **写类脚本的汇总输出不能依赖回退逻辑，反过来也一样。** 2026-10-17 一次判据失败后
  设备已被正确回退，却因为本机控制台是 GBK、打 `⚠` 抛 `UnicodeEncodeError`
  把 `finally` 里的汇总整个打掉，**输出只剩半截、看不到设备实际状态**。
  开头就 `sys.stdout.reconfigure(encoding="utf-8", errors="replace")`；
  字段类型也要按解析器的真实返回比对——`parse_port_config` 的 `access_vlan` 是 **int 不是 str**，
  拿 `"321"` 去比会**恒为假并触发一次不必要的回退**。
- **OID 必须对着 `vendor/mibs` 的原文核，不靠记忆、不照网上的编号。** 用
  `python test/2026-10-13-measure-plan/resolve_oids.py` 跑一遍即可，它直接解析原文。
  **同一张 MIB 在 Observium 浏览器上就把 `hwdbDynFdbTable` 编成 `.29`。** 已因此踩过：
  ① `hwL2IfPortIfIndex` 一度记成 `…2011.5.25.41.1.1.1.1`，真身是
  `1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2`——`.41` 分支下根本不是二层接口表，
  据此得出的「这张表最贵、占 4.90 秒」量的不是这张表；
  ② `dot1dTpPort` 记成 `…17.1.4.1.1.1`，真身 `1.3.6.1.2.1.17.4.4.1.1`；
  ③ `dot1dBasePortTable` 记成 `…17.1.1.1`，那是 `dot1dBaseBridgeAddress.1`，
  据此得出的「这张表全 0 行、兜底接不住」也是错的——真身 `…17.1.4`，
  按列 `dot1dBasePortIfIndex`（`…17.1.4.1.2`）实测**六台全有行**。
  **测量还要认层级**：walk 一个 entry 会把该表所有列都拉一遍，那不是采集里会发生的事；
  `T_snmp` 的口径必须是**列级**求和。
- **walk 走完没有，必须说出来。** `report["completed"]` 只在
  `stop_reason == "end_of_column"` 时为真。**中途超时 / 设备报错 / 触到 row_cap
  三种情况下 `rows` 都是残表**，而残表和「表就这么小」在返回值上长得一模一样。
  现场抓到过：407 上一次 GETNEXT 只取到 47 行而整表约 205 行，单包超时被静默 break 了。
  **把残表当整表等于凭空造出一次「设备少报了 158 条 MAC」**，而且这次连跨列指标都不会非零。
  `completed` 为假时本轮按**采集失败**记，不更新 `last_collect_time`，
  不拿残表推进 `miss_rounds`。
- **★ 取数失败（整台异常）同样不许结算（2026-11-05 审计整改 B1-1，V7 §4.5 补注）。**
  逐设备路径 `poll_switch` 抓到取数异常时：**只写 `switch_status` / `task_runs`，
  直接返回，不调 `assemble_round`、不结算、不写事件、不写 flap 窗口**。
  上一版在这里吞掉异常后拿空表喂结算器，barrier 记 `success`，对本台全部台账行
  `miss_rounds+1`——SNMP 连续超时几轮后**在线终端整批误判 offline**；两条
  「失败不推进」单测走整轮路径，测不到逐设备路径，全绿也看不出来。
  回归钉在 `backend/tests/test_poll_switch_failure.py`（连续 5 次失败，
  `miss_rounds` 不变、无 `disappear`）。**同一条 must 的配套**：落库幂等栅栏
  是 `last_poll_token < token`（单调比较，2026-11-05 B3-2）——「不等于当前」
  挡不住「A 慢任务被 reap → B 新 token → A 后到」的双结算；
  `PortState` 必须带 `admin_status`（B3-3），否则 `block_effect` 恒真、
  手工 `undo shutdown` 之后系统永久不知情。
- **催采是「按台消费一次」，不是「删全局键」（2026-11-05 B1-2，V7 §4.3.8 补注）。**
  `netpulse:collect:urge` 是全局单键：第一台 `finish` 就 `GETDEL` 会让其余 76 台
  收不到这次催采。正确形态是 `netpulse:collect:urge:seen`（SET）：
  `request_urge` 只有 `SET NX` 真创建新一轮才清 seen；`_CLAIM_LUA` 对 seen
  里的台不提前；`_FINISH_LUA` `SADD` 本台后才把 due 写成 now。同批：
  **`_FINISH_LUA` 不许再写派发器心跳键**（worker 续心跳会把停摆判成未停摆）。
- **跨列指标只算「中途」。** GETBULK 的最后一个包越过表尾是 **RFC 3416 §4.2.3 规定的正常
  行为**（它返回游标的 N 个后继），所以**每次成功 walk 都必然**有一个包混进别的列。
  把表尾那次也算进「跨列」，这个指标**恒 ≥1、携带不了任何信息**——仓库里已经这么废掉过一版，
  还因为「所有样本都出现了 X」而误判成设备缺陷。`crossed_mid_walk` 只统计
  「某包越了列、而后面的包里又出现本列的行」，**正常应当是 0**（现场 21 台 × 7 列实测全 0）。
  **2026-11-11 订正（§30.28）**：这是**事件数**——一次「越列→回列」记 1 并复位，不是
  「跨列之后又收到多少个包」。旧实现 `pending_cross` 不复位，一次跨列会被记成后面每个
  正常包各一次（合成夹具曾钉住 5，与本节「次数」口径相反）。表尾整包无目标列仍不计入。
  **「所有样本都出现了 X」不等于「X 是异常」，要先问 X 是不是必然出现。**
  判设备缺陷之前先答三个问题：同样的行为在**别的设备**上出现吗？**这是规范允许的吗**？
  **计数口径本身对吗**？三条各漏一条，就会把客户端的 bug 写成设备的缺陷。
- **★ 时间一律 UTC，且默认值不许来自数据库（2026-11-05 时区统一，方案见 `NetPulse 时区统一整改方案 2026-11-05.md`）。**
  ① 新增时间列只用 `default=utcnow, onupdate=utcnow`——**传函数对象，不带括号**（带括号是类定义期
  常量，全表时间冻结在进程启动那一刻，比时区错得更糟）；**禁止 `server_default` / `func.now()`**：
  那是达梦会话的 `CURRENT_TIMESTAMP`，会话是 `+08:00`（实测同一条 `switches` 记录两列差 8 小时）。
  ② DDL 默认值写 `DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')`，不许写 `DEFAULT CURRENT_TIMESTAMP`：
  ORM 的 `default=` 只对 ORM / Core `INSERT` 生效，手写 SQL 与导入脚本拿不到。
  ③ 跨线时间串只有 `netpulse.db.iso()` 一个出口，**不许再抄 `strftime` / `isoformat()`**——
  不带 `Z` 的串会被浏览器按本地时区解析。
  ④ **单测测不出这条**：sqlite 的 `CURRENT_TIMESTAMP` 本来就是 UTC，任何「断言落库值」的用例
  改前改后都绿。判据只能钉机制（`tests/test_utc_timestamps.py` 钉 `callable(default.arg)`）。
  ⑤ **日志正文是 UTC，`journalctl` 行首是本地时间**——看日志用 `scripts/netpulse.sh logs`（带 `--utc`），
  直接 `journalctl` 会看到同一行两个时区。查库也不用再换算：`task_runs.started_at` 与日志正文同口径。
- **不得按 FDB 行数外推采集耗时。** 现场实测：821（S5700S，393 行）一轮 17.42 秒，
  852（S5720S，410 行）一轮 2.79 秒——**行数更少反而慢 6.2 倍**；
  406 与 819 同为 S6730，470 行与 39 行只差 1.5 倍。**耗时由 agent 的每包响应决定，
  不由表的大小决定。** V7 §十五 要测的「>5000 条 FDB 的设备」，
  其耗时不能从现有样本按比例推出来，只能等真的遇到那台设备再测。
  见 V7 §2.5、§4.3.3、§4.3.4。
- **上联 trunk 追加 VLAN 与阻断分开。** 先 dry-run，确认后再逐跳追加一个 VLAN。路径只包含通向「`switch_svis` 已有该 VLAN」的最短上联；等长的两条都保留，旁路上联不改。回到已经离开的交换机的边不延伸；没有简单路径，或跳数大于 8，才整单拒绝。起点自己已有该 VLAN 时，只处理点名的那一跳，不再向外扩散。新鲜度只看路径上的边。本轮 LLDP 尚未终态时，60 分钟内有上一轮就用上一轮，否则 `409` 且不写 `refused`；本轮成功则用本轮，0 行邻居也是成功。SVI 为 0 不拒绝。隔离预检的远端终点是 VLAN 表（`dot1qVlanStaticName`），不是 `switch_svis`；除本机外都没有该 VLAN 时，预检第 2 条为 `pass`。apply 用 `op_state` 从 `planned` 条件更新为 `applying`，并持有按票据的 Redis 锁。续租在独立定时任务上。`response_body` 里还没有该跳的提交结果算尚未写入：锁过期或续租失败则改回 `planned`；已经写入则 `failed`，不自动撤回。不开启 GVRP/MVRP，不把放行列表替换成只含这个 VLAN，不在预检失败或阻断时自动改 trunk。第一版不创建 VLAN。非华为交换机不得编造命令，apply 整单拒绝。见 V7 §5.5、§九、§二十一。

## 写作规范

- **改本仓库的文本文件一律用 Edit 工具或 Python 脚本改，不要用 PowerShell 的
  `Set-Content` / `Add-Content` / `WriteAllLines` / `WriteAllText`。** Windows 上
  `.NET` 的写文本方法默认写 `\r\n`，而仓库里存的一律是 LF，一次整块改写就会把
  整个文件污染。`.gitattributes` 只保证**入库**时归一化，工作区里的文件照样是 CRLF，
  于是 `git diff` 干净、但校验脚本一查就报行尾符不对，容易误判成别的问题。
  **这条已经踩了两次**（V7 / 建表语句 / CHANGELOG 一轮，CHANGELOG / NOTES 又一轮）。
  要在 PowerShell 里改也行，但改完必须逐字节把 `\r\n` 换回 `\n`。
- **★ 改 V7 / CHANGELOG 这类几千行的单文件文档，改完必须做一次「结构唯一性 + 差异规模」自检，判据不过就当次回写不成立。**
  现成事故：2026-11-03 修 §1.6 一个悬空编号时，发现工作区 V7 被**整份文档拼了两遍半**（15905 行 vs HEAD 7915 行，标题行出现 2 次且第 2 次**粘在被截断的表格行中间**）——根因是**用「整体写」（截断 + 拼接）的方式改单文件，改完只做了肉眼抽查**。
  所以：**跑 `python test/2026-11-03-v7-dedup/dedup_check.py`**（只读，退出码 0 才算过），它查 ① 标题行 / `### 1.6` / 表首列各计数、② `^## 汉字、` 章节行有无重复、③ 有无「表内硬换行」（`| ` 开头却不以 `|` 结尾——GFM 表格行到换行就结束，会让一张表断成两张）、④ **与 HEAD 的差异块数 ≤ 预期**、⑤ 行数与字节变化量、⑥ `HEAD − 工作区` 的行多重集必须逐条都是「被本次编辑替换掉的旧版原文」。
  **两条判断纪律**：**「两处内容不一样多」不能当「哪份是新的」的判据**——要用与 HEAD 的**序列比对**定完整副本，否则「删掉多余那份」会恰好删掉完整的那份；**能给出「差异块 ≤ 预期数」自检的才允许整体重写**，给不出就用定点替换。
- 与现有文档保持一致，使用中文。
- **审计编号必须保持稳定**，且**不要新造编号**。已分配编号见 `CHANGELOG.md` 的「审计编号索引」：`P0-x`/`P1-x`（V3 审计）、`V4-P0-x`/`V4-P1-x`/`V4-P2-x`（V4 审计）、`V5-P0-x`/`V5-P1-x`/`V5-P2-x`（V5 审计）。这些编号被 V6 §一 与多节交叉引用，改动会造成引用失效。V6 已分配 `V6-P0-1 ~ V6-P0-4`、`V6-P1-1 ~ V6-P1-12`、`V6-P2-1 ~ V6-P2-6`（见 V6 §1.4 与 §1.5）。这些编号不要复用，也不要另起一套。
- 改 V7 时同步改 `CHANGELOG.md`；**不要**为了省事去动 V3、V4、V5、V6。
- PoC 验证产物放 `test/`（带日期命名），但**结论必须回写 V7 对应章节**并记入 `CHANGELOG.md`。
- 时序图使用 Mermaid 代码块，必须保持语法有效——图能否正确渲染是本仓库唯一的"校验手段"。
- **文件系统为 Linux（2026-10-28 自 Windows 迁移）。** 文件名含空格与中文字符，shell 命令中要给路径加引号。仓库里存的一律是 LF，改完仍要确认没引入 CRLF。Windows 时代的启动脚本 `scripts/netpulse.ps1` / `netpulse_manager.ps1` 与 `vendor/wheels`（win_amd64 / cp314 轮子）保留不删；Linux 改用 `scripts/netpulse.sh` / `netpulse_manager.sh`，依赖装 `vendor/wheels-linux`（manylinux × cp311），版本口径仍以 `backend/requirements.txt` 为准。
