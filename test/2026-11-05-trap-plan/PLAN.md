# NetPulse trap 接收与配置下发 · 实施计划（2026-11-05）

> **这份文件是执行计划，不是规格。** 与 V7 冲突以 V7 为准；执行中新发现的事实必须回写 V7 并记 `CHANGELOG.md`，不能只留在这里。
> 本轮只出计划，未改代码、未连设备。
>
> **★ 2026-11-06 修订（用户拍板「先做 A：修订计划」）**：本文 §0 的阻塞段、§0 末的验收两层口径、
> §2.2 的两条现场事实、§4.2 的命令形态定稿、§5 步 0/1、§6 的三条判据、§8 的待拍板 6，
> **都已被 2026-11-06 的真机实测推翻或改写**，逐处标了「⚠ 11-06 更正」。
> 一手证据在 `test/2026-11-05-trap-retest/`（`NOTES.md` §五与 §六、`apply-trap-apply-20261106-*.json`、
> `baseline-config-20261106-usertrap-redacted.txt`、`/tmp/capture-C.pcap` 的 9 个真机 trap 包）。

## 0. 结论先行

两件事在 V7 里**都已有定稿设计**，本轮的工作是**落地**而不是新设计：

| 需求 | V7 落点 | 现状 |
|---|---|---|
| 接收交换机发来的 trap | §3.2 Trap Listener（V7:1149）、§3.3 洪峰抑制（V7:1158，防自激环第 5 条 V7:1165）、§4.2 判定语义（V7:1197）、§21.6.2 接收端凭据（V7:6559） | **产品侧零实现**（11-06 复核确认：`trap_listener.py` / `trap_usm.py` / `trap_throttle.py` **三个模块都不存在**，`scripts/systemd/` 里没有 listener unit，`TRAP_LISTENER_ENABLED` / `TRAP_LISTEN_PORT` 未定义，四个新单测里只有改造前的 `test_trap_usm.py` 在）。只有 `test/` 里的一次性 PoC 与一个守门单测 |
| 给选中交换机下发「设置 trap 接收服务器」 | §21.6 Trap destination 批量下发（V7:6549–6897），§21.6.4 端点（6787）、§21.6.5 设备侧八步（6800）、§21.6.6 防自激环（6886）、§21.6.7 与准入的边界（6892） | **只有设计，代码未写**（11-06 复核：`config_push.py` / `config_pack.py` 不存在，`httpapi.py` 里 `trap-target` 与 `trap/stats` **零命中**，`auth.py` 只有 `ops:trunk-vlan`，无 `ops` 队列与 worker unit）；AGENTS.md 现记为「三期」 |

~~**必须先说的阻塞**：……卡点确定在设备的事件生成侧。V7 明写「换一台能制造事件的设备」从「可能需要」变成「**确定需要**」。~~

**⚠ 11-06 更正：这段阻塞已被真机否证，整机不需要换。**
11-06 在**同一台 `.27`、同一个 `GE0/0/2`** 上实测到：设备发出 9 个 SNMPv3 trap，
`tcpdump` 在虚拟机 `udp port 4162` 抓到，源是 `192.127.241.27:64670`；
包里 `msgSecurityName=u1`、`msgAuthoritativeEngineID=8000DDED033CC786DE2240`（**与设备
`display snmp-agent local-engineid` 逐字相等**）、`engineBoots/Time` 正常递增，
**9/9 条的 HMAC-SHA-96 用开发库 profile 里的口令验签通过**（标准 RFC 3414 A.2.1 本地化）。
**真缺项是 v3 group 的 `notify-view`**——11-05 15:30 基线里那行是
`snmp-agent group v3 nms01 privacy read-view HWview`（**只有 read-view**），
11-06 补成 `… read-view HWview notify-view HWview` 之后，设备立刻开始发。
**缺 notify-view 时通知在出站前就被视图过滤器丢掉，所以四个计数器一个都不动**——
这才是「`Inform-PDU sent 0` / `notification count 0` / 162 上 0 包」这个形状的真正成因。

**连带作废两条昨天的结论（谁写的都要撤）**：
① 「A/B 两臂都 0 包 ⇒ **目的地类型（inform vs trap）这个候选已被排除**」**作废**——
两臂跑在缺 notify-view 的配置代上（`baseline-config-redacted.txt` 第 195 行 vs
`baseline-config-20261106-usertrap-redacted.txt` 第 194 行，`apply-*-undo` 留档的哈希
`9df01350…` 就是那一代），**设备当时对两种类型都不发**，这个对照**测不出任何差异**。
今天 `trap` 型已经端到端通；**`inform` 型在修复后从未重测，它是「未测」不是「不通」**。
② 「`Trap-PDU accepted and processed` 是接收侧、在 trap 实验里毫无解释力」**要收窄**：
它是混合计数段里的一行（同段 `GetResponse-PDU accepted` 显然是发出方向），
而 11-06 实测到它**随本地链路事件增长、静止段 Δ=0**（`phy-C-*.jsonl` 15 个采样点）
⇒ 这台固件上它只能读成「SNMP 实体发出并处理了一条 Trap-PDU」。

因此本计划的验收口径~~**分成两层，不许合并**~~改为：

**⚠ 11-06：原「不可验证」那一层已经可验证了，两层合并成一层，但新增一个前置。**

- **可验证（下发侧，不变）**：配置被接受、读回三项一致、可干净撤销、sha256 回基线。
- **可验证（接收侧，11-06 起）**：`.27` 真机端到端收得到通知——**已证到「包到虚拟机」这一层**，
  还差「我们自己的接收端把它解出来」这一层（见下）。本地回环仍保留，但它**只证明库能用，
  不证明双注册对真机有效**（回环里收发两端都由 PySNMP 建，engineID 怎么配都对得上）。
- **新增前置阻塞 B2-0（未定因，必须先复现再动手）**：11-06 台架的接收端**收到 0 条**，
  而同时刻 pcap 有包。已排除的两项要记牢：
  **不是 `msgFlags` 的锅**（我一度判它「少置 Authentication 位」——**错的**，
  PySNMP 7.1.30 `proto/mpmod/rfc3412.py` 的解码表写明 `msgFlags & 0x03 == 0x03 ⇒ securityLevel 3 = authPriv`，
  `0x04` 才是 reportable；设备的 `0x03` 完全合规）；**也不是口令的锅**（HMAC 9/9 验通）。
  剩下三个候选，**每个都要用计数器或 `secmod` 调试日志点名，不许挑一个先改代码**：
  `usmStatsUnknownEngineIDs`（非权威侧对陌生 engineID 的时间窗建立）、
  `usmStatsNotInTimeWindows`（v3 trap 的 `reportable=0`，接收端无法靠 Report 协商 boots/time）、
  `usmStatsDecryptionErrors`（AES-128 本地化的 32 字节扩展，我离线只做到 20 字节，**这一路尚未验证**）。
  ⚠ 11-06 第二次窗口（11:02–11:07）pcap **0 包**，所以那轮「0 条」**不能当结论**——
  **判据必须是「同一条报文同时被 pcap 抓到、且调试日志打出拒绝原因」，缺一不判**。


## 1. 本轮四项拍板（用户 2026-11-05 选定，均按推荐值）

1. **下发边界 = 先窄后通用**：同一套骨架（票据 → dry-run → apply → 读回 → 撤销），指令包可插拔；**第一波只注册 `trap-target` 一个指令包**，命令白名单写死在代码里，界面不给自由输入。
2. **验证路径 = 只验下发侧 + 回环验接收**；端到端另立待办，不在本轮。
   **⚠ 11-06 部分失效**：端到端在 11-06 已经可达（设备发、包到虚拟机），
   「另立待办」这条不再必要；但拍板的**精神保留**——**端到端判据要拆成两级**：
   「包到接收主机」已达成，「我们的接收端把它解开并计数」仍未达成（B2-0）。
   **不许用第二级没做完去否定第一级，也不许用第一级已通宣称第二级会通。**
3. **三期边界提前 = 确认提前，但开关关着落地**：listener 不进默认 `SERVICES` 自启、下发 scope 默认不发放；`CHANGELOG.md` / `AGENTS.md` 显式写明**撤销「一期不做 Trap」这条边界的理由**。
4. **trap 的去向 = 只记录 + 计数，不驱动采集**：不触发 `poll_switch`、不改 due、不进判定、不给任何台账行加 `miss_rounds`。

## 2. 现状盘点

### 2.1 已有的可复用件（不要另造）

| 能力 | 位置 |
|---|---|
| INFORM 双注册 usmUser 的目标形态 | `backend/tests/test_trap_usm.py:33-50`（含 `.27` 真实 engineID `8000DDED033CC786D87450`，判据是「两条本地化密钥不同」） |
| Netmiko 会话 + 视图内 `send_command_timing` + 双 `return` 收尾 | `backend/netpulse/enforce_exec.py:318-381`（`NetmikoChannel`） |
| VRP 回显判据（四种 `Error:` 形态、`Info:` 幂等不算首次成功、`None` 按失败） | `backend/netpulse/cli_feedback.py:43-112` |
| 写类任务的取凭证与连接 | `backend/netpulse/enforce_service.py:272-296`（`device_type="huawei_vrp"`，密码经 `services.py:1415` 的 `_probe_credentials` 解密，只在调用内使用、不落库不回传） |
| 幂等与票据状态 | `backend/netpulse/services.py:132-169`（`_claim`/`_finish`）+ `models.py:312-324`（`api_idempotency.op_state`） |
| per-host 两层锁 + 续租失败信号 | `backend/netpulse/host_lock.py:87-228`（`renew_failed()`） |
| 写端点范例（会话侧） | `backend/netpulse/httpapi.py:1404-1435`（`block-records/{id}/release`：`run_in_threadpool` + 显式拒收 `current_config`） |
| 一次性 PoC 脚本（抄逻辑，不拷文件） | `test/2026-10-16-p0-raw-varbinds/catch_device_inform.py`、`test/2026-10-14-trap-inform/loopback_inform.py`、`test/2026-10-17-p0-plan/apply_target_host.py` / `restore_baseline.py` / `run_capture.py` |

### 2.2 缺的部分

> **11-06 现场复核已完成（原「步 0」，用只读 `all_tab_columns` 与 grep，不改任何东西）**：
> 四条缺项**逐条坐实**，另新增一条真阻塞。

- **接收端**：无 `NotificationReceiver` 常驻进程；无监听 unit；`backend/netpulse/inform_engine.py:6` 只是一个 6 行纯函数（`inform_engine_ok()`），**不是接收器**。
  **11-06 复核补充**：`trap_listener.py` / `trap_usm.py` / `trap_throttle.py` 三个计划里的模块**全部不存在**；
  `scripts/systemd/` 现有 5 个 unit 里没有 listener；`TRAP_LISTENER_ENABLED` / `TRAP_LISTEN_PORT` 全仓零命中。
- **下发端**：无 `ops` 队列、无 `netpulse-ops-worker`、`auth.py:61-68` 里**没有 `ops:trap-target` scope**（只有 `ops:trunk-vlan`）、无 `trap_target_apply` 任务。
  **11-06 复核补充**：`httpapi.py` grep `trap-target` / `trap/stats` **零命中**（三个端点一个都没写），
  `config_push.py` / `config_pack.py` 不存在，`test_config_push.py` / `test_config_pack_registry.py` 不存在。
- **数据侧**：`switches.snmp_engine_id` 在 `models.py` **没有对应字段**，`sql/dm8/007_snmp_engine_id.sql` **未在开发库执行**（`test/2026-10-17-port-ge09/NOTES.md:62`、`PLAN.md:161`）；`test_dm.py:2263-2267` 钉着「007 不许出现回填 `UPDATE`」。
  **11-06 已坐实（不再是「待复核」）**：开发库 `switches` **40 列，无任何 engine 相关列**；
  `sql/dm8/007_snmp_engine_id.sql` 文件在但未执行。⇒ **B1 的「007 + 字段」是真实工作量，不是纸面风险**。
- **常驻服务形态**：`main.py:63-71` 只有 `uvicorn.run(build())`，`httpapi.py` 无 lifespan 后台任务，`celery_app.py:38-56` 只有 collect/enforce/maintenance 三条路由——**仓库里从来没有常驻 asyncio 进程，这是新增的第一类**。
- **★ 11-06 新增的缺项（原计划没有这一条，因为它假设阻塞在设备侧）**：**接收端解不开真机 trap**。
  台架 `trap_rx.py`（双注册 + 正确凭据 + 回环自证通过）对同一台 `.27` 的 9 个真机包**收到 0 条**。
  这一条**必须先定因再写 `trap_usm.py`**，否则 B2 交付的接收端会把同样的错带进产品代码，
  而产品的观测接口会把「解不开」显示成「设备没发」——**与 §15.10.1.4 那四轮误判同一个形状**。

### 2.3 落地前必须澄清的四处规格矛盾（V7 内部自相矛盾，不澄清就是实现一个矛盾的规格）

> 本节由 2026-11-05 的复核补过一轮：初版只登记了三处、且有两处行号写偏，下列行号已逐个 `sed` 回原文核过。
>
> **★ 11-06 复核：四处一处都没改，B1 仍是零进度**（只读 `grep -c`，计数与 11-05 一致）：
> `拒绝 apply 并报错` = **2 处**（B1 的完成判据是归零）、`apply 一律` 旧句 = **1 处**、
> `取值必须落在` 重复段 = **2 遍**。另注意 **V7 行号会漂移**——引用本节行号前先按锚文本重定位
> （教训已记在 `test/2026-11-03-v7-dedup/`：改大单文件后要跑 `dedup_check.py`）。

1. **apply 是否当前合法**：V7:6686 写「（`target-host` 之后还需哪些关键字、要不要配 `agent-engine`）都没验，**在验完之前 §21.6 的 apply 一律 `refused`**」；V7:6696 又写「INFORM 形态的完整语法**已于 2026-10-14 在 `.27` 上真机下发并读回验证**」，并给了完整命令与读回八字段。**前者已被后者推翻但未删**。→ 处理：把 6686 改成**只保留仍未验的 `agent-engine` 那半句**，判据取「`.27` 实测不加 `agent-engine` 也读回成功」——**这一点要先核**，核完才允许 apply 离开 `refused`。
2. **engineID 空是否 refused——旧句有两处，删一处会留下另一处继续矛盾**：V7:6692 写「该列为空时**拒绝 apply 并报错**」，V7:4495（§7.6.9.7）也写「trap 接收端配置在 `snmp_engine_id` 为空或与设备实际值不符时**拒绝 apply 并报错**」，而 §21.6.5 步骤 3（V7:6815-6819）写「走 INFORM 时该列为空**不构成 refused**，只是 usm-user 绑定了 engineID 时记一条 warning」。**后者是 2026-10-16 的更正**（原写法会让全网在册设备因为这一列是空而全部 refused）。→ 处理：两处旧句一起按步骤 3 改写，`grep -n "拒绝 apply 并报错"` 必须归零才算改完。
3. **同一段落重复**：「算法取值必须落在 §7.6.9 的交集里」在 V7:**6688** 与 V7:**6690** 逐字出现两遍，**带 `.27` 实测细节（`sha`+`aes128`、group `nms01`）的是 6688 那遍**，6690 是少了实测细节的第二遍。→ 处理：保留 6688，删 6690。
4. **`test_dm.py:2266` 的注释口径**：它写「回填要连设备读 SNMP」，而 V7:5963 与 V7:6645 都已定为**只能走 SSH 读 `display snmp-agent local-engineid`**（SNMP 侧 `snmpEngineID.0` 华为不实现，真机 GET 回 `No Such Instance`）。断言本身仍有效（007 不许出现 `UPDATE`），**只有注释是错的**——改注释不改判据。

四处都属于「文档回写」，改 V7 要跑 `test/2026-11-03-v7-dedup/dedup_check.py`（记忆里的教训：曾把整份 V7 拼成两遍半）。

## 3. 模块 A：trap 接收（`netpulse-trap-listener`）

### 3.1 进程形态

- 新增 `backend/netpulse/trap_listener.py`：**独立 asyncio 常驻进程**，`python -m netpulse.trap_listener`，**不进 Celery**（Celery 任务模型不适配长驻 socket）。
- 新增 `scripts/systemd/netpulse-trap-listener.service`：`User=xumai`、`EnvironmentFile=/etc/netpulse.env`、`Wants=/After=docker.service`、`ExecStartPre` 复用 `netpulse-wait-tcp.sh`（等 5236，Redis 不参与）、`Restart=always`、`LimitNOFILE=65535`、日志走 journald。
- **绑定 UDP/162 需要特权**：`User=xumai` 下 <1024 端口绑定要 `AmbientCapabilities=CAP_NET_BIND_SERVICE` + `CapabilityBoundingSet=CAP_NET_BIND_SERVICE`。本机 UDP/162 **实测空闲**（`ss -ultn`）。这是**给 unit 的能力授予，不是给 Python 解释器 `setcap`**（后者是 ICMP 那条禁令，二者不是一回事，写进 unit 注释防混淆）。
- **按拍板 3：不进 `SERVICES` 数组**，因此 `netpulse.sh start/stop/restart` 不覆盖它；启停用单独 `systemctl`。数组加不加由人工另行拍板。
- 开关：新增 `TRAP_LISTENER_ENABLED`（**代码缺省关**，与 `snmp_enabled()` 同口径——只认显式 `=1`）。监听端口 `TRAP_LISTEN_PORT`（默认 162）。

### 3.2 API 层级与凭据

- **层级定死**（V7:1152）：`hlapi/v3arch/asyncio/` **没有接收接口**（`ntforg` 是发的）。只用 `pysnmp/entity/rfc3413/ntfrcv.py::NotificationReceiver` + `pysnmp/carrier/asyncio/dgram/udp.py::open_server_mode`，版本仍是锁定的 `pysnmp==7.1.30`。
- **双注册**：每个 `securityName` 注册**两条 usmUser**（① 本地 engineID；② 该台设备自己的 engineID），照 `test_trap_usm.py:44-50` 的形态实现为 `backend/netpulse/trap_usm.py`，让单测与生产走**同一份代码**。少注册一条**不报错、只是那台静默收不到**（V7:6600-6620），所以判据必须继续钉在「两条本地化密钥不同」。
- **设备 engineID 的取值**：不并入周期采集，走 **SSH 读 `display snmp-agent local-engineid`（或 `display snmp-agent usm-user` 的 Engine ID 行）**，V7 §7.6.9.7:4489-4494 已定为「探测一次、落库复用」（借 LibreNMS `devices.features` 语义）。落点：`switches.snmp_engine_id` 列——**需要执行 `007` 并在 `models.py` 补字段**；**仍不许在 `.sql` 里加回填 `UPDATE`**（`test_dm.py:2263-2267`）。
- **口令来源**：与采集同一套——`credential_profiles`（`models.py:49-87`）经 `crypto.py` Fernet 解密，主密钥 `APP_MASTER_KEY`。**设备侧复用现有 `u1`，不新建用户、不改 auth/priv**（V7:6682：改坏即断采集）。
- **MIB 装载 + 未翻译 OID 自检**（V7:1156）：从 `vendor/mibs` 装载；若 trap 文本出现 `iso.3.6.1.6.3.1.1.4.1.0` 这类未解析符号名，**按接收端故障处理并放弃该条**，报 `misconfigured_mibs` 并计数——不许判成「设备发了条怪 trap」。

### 3.3 记录与抑制（拍板 4：只记录 + 计数）

- 语义归一（V7 §4.2:1197）：取 `snmpTrapOID.0` 判类型、`ifIndex.1` 取端口，归一为 `{trap_type, trap_ifindex, source_ip, received_at}`。**只做归一，不做判定**。
- **不新增表**（V7 §21.6.4:6798 的「不新增表」口径一并沿用）：
  - 近期事件进 Redis 环形列表 `netpulse:trap:recent`（`LPUSH`+`LTRIM`，上限 500 条，**读不到 Redis 时照常接收**，与告警摘要那条「Redis 不可用照发」同口径）；
  - 计数进 Redis（`netpulse:trap:count:{result}`，result ∈ `accepted` / `suppressed_*` / `self_loop_dropped` / `undecoded`）；
  - 每分钟（或每 N 条）落**一行** `task_runs(task_name='trap_ingest')` 汇总，避免高频写。时间一律 UTC，跨线串只走 `netpulse.db.iso()`。
- **§3.3 四条抑制先实现为纯函数**（照 `enforce_dispatch_decision()` 那条经验：**判据抽成函数才测得到**）→ `backend/netpulse/trap_throttle.py`：按端口 10s 去抖、距最近一次 MAC 采集 <60s 丢弃（**不推迟周期轮询**）、`role='uplink'` 丢弃、采集队列有界。**但要如实写清本期状态**：拍板 4 决定 trap 不驱动采集，于是四条抑制**全都失去了作用对象**——第 1、2 条本期只用于「计数与日志」（去抖命中记 `suppressed_debounce`），**第 3 条（上联口丢弃）与第 4 条（队列有界）连对象都没有**（前者要 `port.role` 才有意义、后者管的是采集队列容量）。实现形态是**判定函数存在且被单测覆盖、生产调用点为空**，界面与日志**不许写成「§3.3 四条抑制已生效」**，要写「四条抑制判据已就位，当前不驱动采集」。
- **Redis 读不到时的口径**（本期与下一期不同，必须分开定）：本期不驱动采集，自激环最坏的代价只是**近期列表里多出几条自己触发的通知**，所以 **Redis 读不到 → 照接收、照计数，并记 `self_loop_guard=degraded`**（与告警摘要那条「Redis 不可用照发」同口径：重复的代价小于漏掉）。**将来接采集那一轮必须改成 fail-close**（拿不到锁名单就不许触发采集），否则批量下发会自激成任务风暴——这句要跟着代码注释走，别只留在这里。
- **防自激环**（V7:1165 + §21.6.6:6886）：接收侧按「**该源 IP 正被 NetPulse per-host 锁持有** → 丢弃并计数」实现。**锁的判据只能取 Redis 那一层**——listener 是第三个进程，看不见采集/下发进程里的 `MemoryHostLock`，只读 `netpulse:lock:host:*` 那批键（判据抽成 `trap_throttle.held_by_us(source_ip)`，用 `scan_iter` + 短 TTL 缓存，**不许各进程各数一份**）。**设备侧那一半本期不做**——V7 明写屏蔽命令「待 §15.10 实测确认影响范围后再定」，**未定就是未定，不许编命令**；在 `response_body` / 日志里显式记 `device_side_suppression=not_implemented`，避免误读成双向已完成。

### 3.4 观测接口（最小）

- `GET /api/v1/trap/stats`：会话鉴权，返回监听状态、端口、计数、`self_loop_dropped`、`undecoded`、近期事件（**不含口令/community**）。前端页面本期不做，只在「设备状态」页留一个后续入口位；`GET` 端点属新增端点，**落地后必须真发一次请求**（AGENTS：本仓库无 HTTP 层测试，端点函数体里的全局名只有请求到达才解析，P3 的 `probe_switch_status` 500 就是前车之鉴）。
- **★ 11-06 追加两组字段（它们不是锦上添花，是把「没收到」与「解不开」分开的唯一手段）**：
  ① `usm.*` —— 六个 `usmStats*` 计数器的当前值（名字以 MIB 原文为准，见 §6 第 1 条）；
  ② `listener.delivered_vs_decoded` —— 同窗口内 pcap 抓到的包数与 `accepted` 数**并排下发**，
  界面写「链路已通、接收端未解开」而不是「设备没发」。
  **服务端下发原始计数，前端不做算术**（同 D15 那条纪律）。

## 4. 模块 B：配置下发（窄起步 + 指令包可插拔）

### 4.1 骨架

- `backend/netpulse/config_push.py`：**票据化两拍流程**，与 §21.6.4 完全同形态：
  - `POST /api/v1/external/ops/trap-target:dry-run` → 只读走查，写 `api_idempotency.op_state='planned'` 与逐台计划（`planned` / `noop` / `refused`）；
  - `POST /api/v1/external/ops/trap-target:apply` → 必须带 `confirm:true` + 上次 `dry_run_digest`，条件更新 `planned → applying`，逐台串行下发；
  - 状态机 `planned → applying → applied / failed / refused`（V7:6798），**第一次必须是 dry-run**。
  - 幂等键 = body `approval_ticket_id`；指纹 = 选中设备集合（`switch_id` 升序拼接取摘要）+ `trap_version`；集合或版本不同视为另一张票据 → `409`。`operator` / `client_id` **只从 Token 取，绝不从请求体取**（V7 §8.1、AGENTS「调用方传入的身份不可信」）。
  - scope 新增 `ops:trap-target`（`auth.py:61-68`）；`auth.py:65` 里 `ops:trunk-vlan` 的写法照抄。**scope 默认不发放**（拍板 3），没发的结果必须是 `403`，不是静默空返回。
  - **与 `ENFORCE_MODE` 的关系要一句话说死**（V7 未 gate `ops`，本计划补上）：`ENFORCE_MODE` 三档只管**阻断**（`shutdown` / 解除），**不 gate 本路径**；配置下发另有独立开关 `CONFIG_PUSH_ENABLED`（**代码缺省关**，只认显式 `=1`，与 `snmp_enabled()` 同口径）。**不要把 ops 绑到 `ENFORCE_MODE` 上**——那会让「设了 trap 接收服务器」等于「阻断进入 dry_run/apply」；也**不要让 ops worker 能调用 enforce**（V7 §21.6.7:6892）。apply 类写操作仍守与阻断同样的门禁形态：固件白名单 + 前置只读 + 读回校验 + 审计 + per-host 锁。
- `backend/netpulse/config_pack.py`：**指令包协议**（本期只有一个实现 `trap_target`）：字段为 `id` / `tested_firmwares`（白名单，精确匹配不做前缀）/ `prerequisites(switch)`（只读）/ `commands()` / `readback_verdict()` / `undo_commands()` / `save_policy`。
  - **界面与外部请求只能按 `id` 选包，不接受命令文本**（拍板 1 的窄起步）；将来加包 = 加注册项，不改骨架。
- 执行复用 `NetmikoChannel`（`enforce_exec.py:318-381`）：必要时把它提到 `netmiko_channel.py` 共用，**禁止复制第二份 `send_command_timing` 逻辑**。回显判据一律走 `cli_feedback.parse_cli_feedback`；`save` 只在勾选时按 §15.8 记下的交互发，**绝不调用 Netmiko `save_config()`**。

### 4.2 设备侧那一条命令（~~已定稿~~ **⚠ 11-06 重开：两条候选并列，B1.6 实测后定稿**）

~~已定稿，照 §21.6.3 / §21.6.5 执行~~——**定稿的前提（「trap 型收不到 vs inform 收得到」）在 11-05 是被错误实验支撑的，11-06 已撤**（见 §0 作废①）。现在的实情是：

| 形态 | 11-05（缺 notify-view 时代） | 11-06（补 notify-view 之后） |
|---|---|---|
| `inform` | 读回成功、**0 包** | **未重测**——「未测」不是「不通」 |
| `trap` | 读回成功、**0 包** | **读回成功 + 9 包真机到达虚拟机**（HMAC 9/9 验通） |

候选命令（两条都只有 `target-host` 一词之差，`undo` 截断形态两条相同）：

```
snmp-agent target-host {inform|trap} address udp-domain <NAC_IP> params securityname <user> v3 privacy
```

**定稿判据 = B1.6 重跑一次对照臂**（现在才有意义：设备真的会发了）：**只变目的地类型，其余逐字不变**，
每臂一次真实插拔 + pcap + `Trap-PDU`/`Inform-PDU sent` 计数。**在 B1.6 出结果之前，B3 的指令包不许写死形态**——
这条就是原 §9 那句「按错路线把骨架写完，返工的是整个 B3」的现成兑现。
**两条路线的接收端形态也不同**：`inform` 要应答（PySNMP 内置，无需自己写）、`trap` 不等应答且 `reportable=0`
⇒ **`inform` 天然能给「时间窗」一个协商机会，`trap` 没有**——这正是 B2-0 那个未定因的分支，
所以 **B1.6 与 B2-0 必须同轮跑**，分开跑会各缺一半解释力。

前置链 ~~`HWview` / `nms01` / `u1` `.27` 实测三条已存在，本期不下发前置对象~~
**⚠ 11-06 更正：这句是本计划最贵的一处错。**三条「对象存在」当时确实成立，**但 `nms01` 这个 group 缺 `notify-view`**——
`snmp-agent group v3 nms01 privacy read-view HWview` 里没有 `notify-view HWview`，
于是通知在出站前被视图过滤器整块丢掉，**且没有任何计数器动过**。
**「前置检查只查对象在不在、不查参数全不全」= 把四轮实验一次性废掉的那个错。**

⇒ **`config_pack.prerequisites(switch)` 的判据要按这个改**（这是可落地的判据，不是教训）：

1. 读**设备此刻的** group 行（SSH 只读，`display snmp-agent group v3` 或 running config 里那行），
   **逐字段判** `notify-view` 存在**且其值覆盖 trap OID**；
   缺 ⇒ 该台 **`refused`，原因写 `missing_notify_view`**，`response_body` 给补偿草稿但**标记为不可照抄**
   （补 `notify-view` 是改 group，不是本期这一个指令包的动作——**下发范围窄于修复范围时，宁可 refused，不许偷偷扩范围**）；
2. 同理 `u1` 必须**属于该 group**（`usm-user … group nms01` 那行）、`HWview` 必须**含 `internet`**；
3. **三项任一不满足就不发 `target-host`**——否则会得到「`applied` + 永久 0 包」，
   而界面显示成功、日志显示成功、计数器和昨天一样全是 0，**这正是四轮里没人发现的形状**。
4. **单测判据**（进 §6）：夹具里把 group 行改成只有 `read-view` ⇒ 该台必须是 `refused`；
   **把 `notify-view` 加回去 ⇒ `planned`**。反向用例必须配（「验证某参数不重要必须配反向用例」）。

撤销形态不变，仍是**实测过的截断写法**（V7:6864-6876）：

```
undo snmp-agent target-host {inform|trap} address udp-domain <NAC_IP> params securityname <user>
```

**版本与级别不能出现在 `undo` 里**（照抄正向会 `Too many parameters`；11-05 对 `trap` 型也实测确认同一规则）。撤销后一律读回确认，撤销同样不保存。

§21.6.5 的八步**逐条实现**，其中四条是硬门禁（步骤 6 的读回是成功判据，不是可选检查）：

- 步骤 2：`snmp-agent sys-info version` 不含 `v3` → 该台 `refused`，不写；
- 步骤 5：**只下发 `target-host` 一条，不产生任何 `trap enable`**（`sys-info version` 的 Trap 行随 target-host 自动联动；`trap enable` 会留不可撤销的 `undo …` 残留，且 `IFNET` 里根本没有 linkUp/linkDown）。
  **⚠ 11-06 补一条判据（这条纪律不改，但它现在需要配套检查才成立）**：今天设备恢复发送时，配置里**同时**多了
  `notify-view` 与全局 `snmp-agent trap enable` 两行，**两个变量一起变，真阻塞归谁还没分离**
  （一条旁证偏向 `notify-view`：11-05 15:30 还没有全局 `trap enable` 时，`display snmp-agent trap all` 里
  `FMRuMngRuPortLinkDown/Up` 的 Default 与 Current 两列**已经是 `on/on`**）。
  ⇒ **既然本期不发 `trap enable`，前置检查就必须自己把开关状态查实**：
  `prerequisites()` 读 `display snmp-agent trap all` 里链路那两个 feature 的 **`Current` 列**（**不是 `Default` 列**），
  不是 `on` ⇒ `refused missing_feature_trap_switch`。**「缺了就由 NetPulse 补一行全局 enable」这条路明确不走**——
  它不可撤销、且把「别人也在用的生产设备」的日志面放大。
- 步骤 6：**读回「目的地址 + 版本 v3 + 级别 privacy」三项全对才算 `applied`**，并有**行数护栏**（残表与「本来只有一行」在返回值上一样）；不一致 → `failed`。
- 步骤 7：**`save` 默认不勾**，不勾时记 `applied` 且 `startup_saved=false`，`response_body` 显式写「运行配置已改、启动配置未保存，重启后需重新下发」。
- 步骤 1/8：**per-host 锁必须覆盖整台的全部动作**（读现状 → 下发 → 读回 → 写 `response_body`），**续租失败立即停止写设备**（V7:6808，§2.4 第 4 条）并把该台记 `failed`——**这一条要在正文里显式复述，不许只靠「八步逐条实现」那句话间接带过**；每台结果**逐台立即写 `response_body`** 再处理下一台，中途进程被杀要能按「是否已写入」判断恢复（V7 §21.4 规则）。
- **记账两笔不能少**（复核时确认初版漏了）：① `audit_logs`——dry-run 与 apply **各一行**（**`action` 沿用 §21.2 的形态取 `trap_target_dry_run` / `trap_target_apply`**，V7:6483；注意仓库里另有一种点号风格如 `block.release`，**本期只用下划线这一种，不混用**；`operator` 与 `client_id` 取自 Token，`detail` 存逐台计划与结果），这是 §21.2 六条里既有的要求（V7:6483）；② `task_runs`——`netpulse.trap_target_apply` **每个任务一行、起止真实 + `message.duration_sec`**，形态照维护班车那条（父行记整班、子步骤记逐台）。时间一律 UTC，跨线串只走 `db.iso()`。

### 4.3 队列与并发

- 任务名 `trap_target_apply`，进**新队列 `ops`**（V7 §3.4:「`enforce` 与 `ops` 分属同一镜像里的两个进程」），新增 `scripts/systemd/netpulse-ops-worker.service`（`--pool=prefork --concurrency=1`，SSH 串行，与 enforce 同规格）。
- `celery_app.py` 的 `task_routes` 加 `netpulse.trap_target_apply → ops`。**本期无 beat 条目，所以不存在「routes 与 beat_schedule 两半都要改」那个坑**；但上线脚本要像 `deploy-maintenance-worker.sh` 那样**第一步自检「任务确实被路由到 ops 且 ops worker 确实在消费」**——只改一半是静默隔离失效。
- 限速按 §21.6.5：**每批台数上限 = 批内单台持锁时间之和不超过一个 `P`**，批间让出一个采集周期；全局并发另设粗闸（SolarWinds `Simultaneous Downloads = 25` 只作粗闸）。理由已实测过：否则 77 台串行 SSH 会把 per-host 锁占满，`last_collect_time` 超 `2 × P`，**误报全网 `collect_stale`**。第一波只有一台，天然满足，但**判据要写成函数并单测**，不留到批量那天现补。
- `P` 与副本数的真相来源仍是 `backend/.runtime/collect_replicas.json`（当前 `P=150`）。

### 4.4 界面（第一波）

多选设备 → 「下发 trap 接收服务器」→ 预览（逐台 `planned`/`noop`/`refused` 及原因）→ 勾「确认下发」→ 逐台结果 + `startup_saved` + 「撤销」入口。**沿用既有纪律**：写操作互斥（B4 那批）、渲染前契约自检（新前端 + 旧后端会出现，缺 `planned[]` 就整块报错不画，同 D11/D17）、时间用本地化显示、`401` 统一登出。

## 5. 第一波执行序列（`.27` / `switches.id=3172`）

**定位一律按 `switches.id=3172`，不许按 `ssh_profile_id`**（它是共享档案，151 绑 76 台，AGENTS 记过因此连到别人的生产设备）。

| 步 | 动作 | 判据 |
|---|---|---|
| 0 | 现场复核现状：`007` 是否已执行、库中 `snmp_engine_id` 是否存在、`.27` 是否 `is_active`、SNMP 档案齐全 | 输出事实，不符先修库。**11-06 已执行**：开发库 `switches` 40 列**无 `snmp_engine_id`**（`all_tab_columns` 只读查得）、`007` 未执行、`.27` 在册且每 160 秒采集成功 ⇒ B1 按这个结论开工，不再当风险挂着 |
| 1 | 只读体检（抄 `test/2026-10-17-p0-plan/step0_readonly_checkup.py` 的思路）：SSH 连上**先比 sysname==test，不符立即断开、一条命令都不跑**；存 `display current-configuration` 的 **sha256 基线**；读 `target-host` 现值、`sys-info version`、`usm-user`/`group`/`view`、`local-engineid` | sysname 一致 + 基线哈希记录。**11-06 已执行**（基线 `a28db48d…` 留档 `baseline-config-20261106-usertrap-redacted.txt`）。**本步判据要补两样**：① group 行读**全部参数**（`notify-view` 缺失正是四轮实验作废的根因，「对象存在」不等于「参数齐全」）；② 读 `display snmp-agent trap all` 的 **`Current` 列**（不是 `Default`），见 §4.2 步骤 5 |
| **2 前** | ★ **11-06 新增 B2-0：接收端未定因，先复现再写代码**——为什么 9 个真机包解出 0 条 | **判据：同一条报文必须同时被 pcap 抓到 + `secmod` 调试日志或 `usmStats*` 打出拒绝原因，缺一不判**。三个候选（`usmStatsUnknownEngineIDs` / `usmStatsNotInTimeWindows` / `usmStatsDecryptionErrors`）**逐个点名，不许挑一个先改代码**。⚠ 11-06 第二个窗口（11:02–11:07）pcap **0 包**，所以那次「0 条」**不作数**——**窗口内先确认有包进来再谈拒绝原因** |
| 2 | 起 listener，**回环验证**：本地发一条 v3 INFORM（sha+aes128）→ 断言解码、双注册、应答已发、抑制与自激环计数、未翻译 OID 分支 | 全部断言通过；这一步**先于任何写操作**。**⚠ 11-06 加限定**：回环**只证明库能用，不证明双注册对真机有效**（收发两端都由 PySNMP 建，engineID 怎么配都对得上）⇒ **回环通过 ≠ B2 通过**，必须再补一次真机（判据已由 B2-0 备好了） |
| 3 | `dry-run` → 该台 `planned`，**断言一条写命令都没发**（`display current-configuration` 哈希不变） | 哈希不变 + 库里只有 planned。**11-06 追加断言**：前置检查（`notify-view` / feature `Current`）不通过时该台必须是 **`refused`** 而不是 `planned`——**否则会得到「applied + 永久 0 包」这个四轮实验的原形状** |
| 4 | `apply`（1 台 1 批）→ 读回三项 + 行数护栏 → `applied`、`startup_saved=false` | 三项一致 + `response_body` 写明未保存 |
| 5 | 用接收侧计数确认 listener **没有**被这次下发打自激环（`.27` 不发 trap，所以这项只能记「未观测到」，**不许记成已通过**） | **⚠ 11-06 重写**：设备现在真的会发 ⇒ 这一步**第一次可观测**。判据改为：NetPulse 自己下发所产生的通知**必须被 `trap_throttle.held_by_us(source_ip)` 丢掉并计入 `self_loop_dropped`**；观测到「收到」而观测不到「丢弃」= **防护没生效**。**「未观测不许记成已通过」这条纪律原样保留** |
| 6 | 撤销 → `undo`（截断形态）→ 读回为空 → **sha256 回到基线**（`restore_baseline.py` 的判据） | 回到基线；若出现残留行必须显式记录。**11-06 已按此执行过一轮**（撤销后逐字回 `9df01350…`、无 `undo` 残留）。**⚠ 基线已换代**：当前基线 `a28db48d…` 含**人工补的两行**（`notify-view` + 全局 `trap enable`），它们**不是 NetPulse 下发的、也不在本期可撤销范围内** ⇒ 撤销判据只对 `target-host` 那一行生效，**界面与留档都不许报「已回到干净基线」** |
| 7 | 回写清单（**比初版多两节**）：V7 §21.6 与 §15.10 记实测结果与偏差；**§3.3 与 §4.2 必须按拍板 4 改写**——§4.2:1201 现写「端口 up ⇒ 触发一次该设备的 MAC 表采集」、§3.3 通篇是给「触发采集」设的闸门，本期实现成「只记录不驱动」，属于**对既有规格的收窄**，不写回去就是文档与实现两套口径。另记 `CHANGELOG.md`（秒级时间戳 + 为什么 + 显式写撤销「一期不做 Trap」这条边界的理由） | 回写完成；`grep -n '拒绝 apply 并报错'` 在 V7 里归零；`dedup_check.py` 退出码 0 |

**写类实验三条不可省**（AGENTS 既有纪律）：定位用 `switches.id`；连上先比 sysname；**前后比 running config 哈希**（`?` 静默执行那类事只有哈希能抓到）。全程不下发 `save`，除非第 7 步显式勾选并另立记录。

## 6. 验收判据（可执行，逐条对应改动）

1. **单测**（`backend/tests`，标准库 `unittest`，离线、不连设备）：
   - `test_trap_usm.py` 现有双注册判据不许退化；新增「listener 未装载 MIB 时把未翻译 OID 记 `undecoded` 且不写近期事件」。
   - **★ 11-06 新增（本条是今天那四轮误判的直接对策）**：listener **必须把 USM 的六个 `usmStats*` 计数器导出**
     （`UnsupportedSecLevels` / `UnknownUserNames` / `UnknownEngineIDs` / `WrongDigests` / `DecryptionErrors` / `NotInTimeWindows`，
     名字以 `pysnmp/smi/mibs/SNMP-USER-BASED-SM-MIB.py` 为准——**11-06 我按印象造过一个不存在的 `usmStatsReplays`**）。
     判据：**「解不开」与「没收到」在观测上必须分得开**。
     只报「收到 0 条」的接口是**不合格实现**——它会把 USM 层故障显示成「设备没发」，
     而这两种形状在四轮实验里被当成同一件事，代价是整条路线的归因错了四次。
     单测形态照 `enforce_dispatch_decision()` 那条经验：**判据抽成函数才测得到**
     （`trap_stats.usm_counters(eng)` 之类的纯读取函数，夹具里构造一次拒绝即可断言计数非零）。
   - `test_trap_throttle.py`：四条抑制 + 自激环（源 IP 在 per-host 锁名单 → `self_loop_dropped`），**含反向用例**（不在名单的源 IP 必须放行——「验证某参数不重要必须配反向用例」）。
   - `test_config_push.py`：dry-run 不写设备；`confirm`/digest 缺失 → `400`；指纹不符 → `409 fingerprint`；`sys-info version` 无 v3 → `refused`；读回三项不一致 → `failed`；`undo` 序列**不含** `v3 privacy`（把命令拼错要变红）。
     **★ 11-06 新增两条**：① group 行只有 `read-view`（缺 `notify-view`）⇒ **`refused missing_notify_view`，且一条命令都不发**；
     ② **反向用例**：把 `notify-view HWview` 加回去 ⇒ `planned`。两条缺一，前置检查等于没写。
   - `test_config_pack_registry.py`：`tested_firmwares` 精确匹配，**改成前缀匹配要变红**（同 `SHUTDOWN_TESTED_FIRMWARES` 的教训）。
     **★ 11-06 新增**：形态判据必须**参数化到 `{inform, trap}` 两值**且各自的 `undo` 截断模板分别断言——
     B1.6 定稿前**不许把任何一种写死**（写死 = 按错路线把 B3 骨架写完，返工整个 B3）。
   - 批量写库套件跑之前：**先 `systemctl stop netpulse-beat netpulse-worker`** 或显式 `NETPULSE_ALLOW_DM_BATCH=1`（`tests/dm_batch_guard.py` 的 300 秒闸门，11-04 因此删掉过约 55 行真机 `task_runs`）；**不要裸跑 `unittest discover`**。
2. **新增端点全部真发一次请求**（`trap-target:dry-run` / `:apply` / `GET /api/v1/trap/stats`），或跑 `test/2026-10-29-p6-verify/scan_endpoint_names.py` 并**配反向用例**。
3. **回归**：`scripts/run-regression.sh all`，口径 OK / SKIP / FAIL，**SKIP 不算通过**。
4. **文档自检**：改过 V7 后跑 `test/2026-11-03-v7-dedup/dedup_check.py`（差异块数 ≤ 预期、无表内硬换行）。
   **11-06 实测提醒**：工作区 V7 常带着**上一轮未提交**的回写，默认预算 8 会红——
   **先看逐块清单确认每一块都属于本次改动、再调预算**（今天按 11 跑过：多出 3 块是 11-05 那轮的 §15.10.1.3 / §15.10.1.4 / §21.6.3）。
5. **不合并判据**：~~`applied`（设备接受了配置）/ `startup_saved`（写了启动配置）/ `链路已通`（收得到通知）三个词不许互换~~
   **⚠ 11-06 扩成四个词，因为今天多出一层以前不存在的中间状态**：
   `applied`（设备接受了配置）/ `startup_saved`（写了启动配置）/ **`delivered`（包到达接收主机，pcap 可证）** /
   **`decoded`（接收端把它解开并计入 `accepted`）**。
   **11-06 的现场正是 `applied` + `delivered` 都成立而 `decoded` 不成立**——
   三分法会把这种情况误报成「设备没发」，四分法才能如实说「链路通、我们没解开」。
   界面、日志、`/trap/stats` 三处都按四个词分开显示，**同 `mark_released`/`released`/`sendable` 那条纪律**。

## 7. 不可回退约束对照（本轮逐项确认没破）

- Trap **永不做判定依据**，不推迟周期轮询，不给缺席 MAC 加 `miss_rounds`（§3.3 第 2 条、§4.1、§21.6.1）。本轮连采集都不触发（拍板 4）。
- 判定与阻断主路径仍是轮询；`ifLastChange`（`1.3.6.1.2.1.2.2.1.9`，V7 §4.3）这条**不依赖 trap 的替代信号**本轮不撤。
  **⚠ 11-06 更正原句的「已经可用」：它在设计上可用、代码里没接线**（`checks.py` 有 OID 常量但没人 walk、
  `if_change.py` 只被自己的单测引用、`switch_ports` 没列），而且 `.27` 实测到 stamp 比真实时刻早
  **逐台常数 `K ≈ 285.5` 秒**——**未标定 `K` 只能给相对量**。详见 `test/2026-11-05-trap-retest/NOTES.md` §五 与 V7 §4.3。
- 只写 SNMP agent 配置：**不改端口、不改 VLAN、不改 trunk、不动 `role`**（§21.6.7:6892）；`ops` 任务与 `enforce` 阻断任务**互不调用**。
- 默认动作仍是 `alert`，本轮不引入任何新的阻断路径。
- 凭证只有 `credential_profiles` 一个真相，接口永不回显明文/密文；复用 `u1`，**不改 auth/priv**。
- 时间一律 UTC，新增时间列用 `default=utcnow`（函数对象）+ DDL `AT TIME ZONE 'UTC'`，跨线串只走 `db.iso()`。
- 非华为设备本轮不进下发路径（一期只适配 VRP）。

## 8. 剩余待拍板 / 待补事实（**11-06 整节按优先级重排**，编号沿用不改语义）

> 排序按「**能不能开工**」而非「谁先被想到」：8.1/8.2 不定，B2/B3 就会返工。
> 括号里标原编号，便于与 11-05 那版的交叉引用对上。

1. **（原 8，★ 最高优先，未定因）接收端为什么解不开真机 trap** = **B2-0**。
   判据见 §6 第 1 条与 §5 的「2 前」行；候选已缩到 USM 层三个（`UnknownEngineIDs` / `NotInTimeWindows` / `DecryptionErrors`），
   **不许在定因之前写 `trap_usm.py`**——否则产品代码复刻台架的错，而观测接口会把「解不开」显示成「设备没发」。
2. **（原 6，★ 最高优先）`inform` 还是 `trap` = §4.2 未定稿**，判据是 **B1.6 重跑对照臂**。
   **11-05 那句「两臂都 0 包 ⇒ 目的地类型候选已排除」已作废**：两臂跑在**缺 `notify-view` 的配置代**
   （11-05 15:30 基线 `baseline-config-redacted.txt:195` 只有 `read-view HWview`；两臂 undo 后哈希回到 `9df01350…` 同一代），
   当时设备对两种类型都不发 ⇒ **那个对照测不出任何差异**，「换设备确定需要」一并作废（今天同一台就发出来了）。
3. **（原 9）`notify-view` 与全局 `snmp-agent trap enable` 谁是真阻塞——没分离**。两行是同时加的。
   一条旁证偏向 `notify-view`（11-05 还没有全局 enable 时 `FMRuMngRuPortLinkDown/Up` 的 Default/Current 已是 `on/on`）。
   在 `.27` 上做单变量分离要么撤不动（留不可再撤的 `undo` 行）、要么要撤掉人工补的行
   ⇒ **落点是「不分离也能开工」**：§4.2 前置检查两样都查实（`notify-view` + feature `Current`），
   把归因问题降级成"不影响正确性"。**但 V7 §15.10.1.4 回写时必须如实写「未分离」**，不许写成已判定。
4. **（原 11，建议排进 B1，成本极低）在册 77 台里有多少台缺 `notify-view`**——决定 §21.6 的**收益面**：
   全网都缺 ⇒ 单独"下发 trap destination"毫无意义（配了也不发），前置检查会大批 `refused`。
   判据来自 `config_backups` 原文（**读库不连设备**，与闲置端口巡检同一套路），一次只读普查即可。
5. **（原 10）全局 `trap enable` 的噪声量级与去向**：今天有 2 个包（10:18:58 / 10:19:03）**不对应任何插拔**
   ⇒ 全局开关让 ARP/STP 等 feature 也往接收端发。本期"只记录不驱动采集"能吞下这个量，
   但**接采集那一轮必须先有 §3.3 的去抖 + 类型过滤**，否则一次批量下发 = 每台几十条通知 × 触发轮询 = 任务风暴。
   **另记现场纪律**：这台是别人也在用的生产设备，`…/2` 的 auth-profile 在 11-05 15:30→17:38 之间被第三方改过。
6. **（原 5）`trap_version` 指纹包含什么**：设备集合摘要 + 指令包 `id` + 包内 `NAC_IP`/`user` 目标值。
   **11-06 补两项**：① 形态在 `inform`/`trap` 之间未定稿 ⇒ **指纹必须含目的地类型**，
   否则"从 inform 改成 trap"会被算成同一张票据而走 `noop`，把一次真实的形态变更静默吞掉；
   ② `notify-view` 这类**前置状态**的变化**不进指纹**（它不是本指令包要下发的东西，
   进指纹会让别人改一次 group 就废掉所有历史票据）。
7. **（原 1）`switches.snmp_engine_id`**：**已被 11-05 只读复测推成「必须启用」**（见 §10），
   且 11-06 现场复核坐实「库里没有这一列、`007` 未执行」⇒ 这是 B1 的真实工作量，不是纸面风险。
   `.27` 现值 `8000DDED033CC786DE2240` 与 V7 §15.10.1.3 记的 `…D87450` 不同，
   且 running config 里有**显式的** `snmp-agent local-engineid` 行（可被配置固定）
   ⇒ 双注册第②条件与刷新路径不是理论需求。**11-06 再补一条硬证据**：今天 9 个真机包里的
   `msgAuthoritativeEngineID` 与该值**逐字相等**，「trap 型发端用自己那个 EID」由推测升为实测。
8. **（原 2）listener 要不要纳入 `SERVICES` 数组**。当前推荐：**不纳入**（开关关着落地）。
9. **（原 3）设备侧屏蔽 NetPulse 账号上报的命令**——**V7 明确未定**，需单独一轮 §15.10 实测才写。
   11-06 起了全局 `trap enable` 之后这条**更要紧了**：自激面比只开 IFNET 时大一个量级。
10. **（原 4）`agent-engine` 是否必需**：**11-06 部分回答**——`trap` 形态不带 `agent-engine`
    已同时做到「读回八字段一致」与「真机发出 9 包」⇒ 对 trap 路线可判**非必需**。
    `inform` 路线仍未验，**不许外推**（单台单固件 + 单形态）。
11. **（原 7，11-06 新增）`ifLastChange` 要不要在本期接线** = `switch_ports` 加一列 + 每轮多采一列 +
    换算器接进结算 + **逐台 `K` 标定**（`.27` 实测 `K ≈ 285.5` 秒，判据见 V7 §4.3 与 `trap-retest/NOTES.md` §五）。
    它是把"端口变过"从 0~160 秒延迟里救出来的**最便宜的一条路**（不改设备、不加监听端口、不碰 §21.6），
    但**给不了中间那次短断开的时刻**（列只有一个格，up 的 stamp 会把 down 的覆盖掉）。
    当前推荐：**排在 B3 之后、作为 trap 收益的对照项**——trap 的增量价值现在应表述为
    「**瞬时事件**」而不是「精确时刻」，两件事不许混着卖。


## 9. 工作量与顺序

| 批次 | 内容 | 估算 |
|---|---|---|
| B1 | §2.3 **四处**（不是三处）V7 矛盾澄清 + `007`/`models.py` + 现场复核（步 0）。**11-06 追加三件**：① §15.10.1.4 的归因更正（「设备事件生成侧」→「`notify-view` 未配，出站前被过滤器丢弃」，并**显式撤销**「目的地类型候选已排除」那句）；② §21.6.5 步骤 5/6 的前置链判据补 `notify-view` 与 feature `Current`（§4.2）；③ 全网 `notify-view` 只读普查（§8 第 4 条） | **0.5 → 0.8 天**（步 0 已于 11-06 完成，省一半；回写量比初版大三处） |
| **B2-0** | **（11-06 新增，先于 B2）定因：接收端为什么解不开真机 trap**。台架加 `usmStats*` 导出 + `secmod` 日志，**pcap 与日志同窗**，三个候选逐个点名 | **0.3 天**（含一次插拔窗口）。**这一步不做，B2 就是白写** |
| **B1.6** | **（11-06 新增，先于 B3）重跑目的地类型对照臂**：设备此刻真的会发 ⇒ 这个对照**第一次有效**。每臂一次真实插拔 + pcap + `Trap-PDU`/`Inform-PDU sent` 计数，只变 `inform`↔`trap` 一个词 | **0.3 天**（需授权 + 现场配合）。**与 B2-0 同轮跑**（`inform` 有 Report 协商、`trap` 没有，正好各覆盖时间窗候选的一半） |
| B2 | 接收侧：`trap_usm` / `trap_throttle` / `trap_listener` / unit + 开关 + 回环验证（步 1-2）。**11-06 追加**：`usmStats*` 计数器导出进 `/trap/stats`（§6 第 1 条判据） | 2–3 天（不变，但**必须在 B2-0 之后**） |
| B3 | 下发骨架：`config_pack` / `config_push` / scope / `ops` 队列 + worker / 单测。**11-06 追加**：`prerequisites()` 四项查实（§4.2）+ 形态参数化不定稿（§8 第 6 条） | 3–4 天（不变，但**必须在 B1.6 之后**） |
| B4 | `.27` 第一波实测（步 3、4、5、6、7）+ 记录。**11-06 更新**：步 5（自激环）**第一次可观测**，不再是"只能记未观测到" | 0.5–1 天（需现场配合） |
| B5 | 界面多选与预览、`/trap/stats`、回归与文档回写。**11-06 更新**：状态词按**四个**分开显示（`applied` / `startup_saved` / `delivered` / `decoded`，§6 第 5 条） | 1–2 天 |

| ~~B1.5~~ | ~~写臂 A/B 两臂~~ **已于 11-05 执行，但其结论在 11-06 被作废**（跑在缺 `notify-view` 的配置代上 ⇒ 对照无效）。**由 B1.6 取代** | — |

顺序不可调换：**先接收侧回环自证，再碰设备**；下发骨架没写完不要开 B4。
**但 B1.5 要排在 B3 之前**——它的答案决定 §21.6.2 的路线（`inform` 还是 `trap`），
而路线决定接收端 usmUser 的注册形态与 `undo` 模板；**按错路线把骨架写完，返工的是整个 B3**。
**★ 11-06 把这句话改写成执行序**：`B1 → B2-0 + B1.6（同轮） → B2 → B3 → B4 → B5`。
其中 B2-0 与 B1.6 可以合并成**一次现场插拔窗口**（两个问题、一次拔线），
这是今天实测出来的省钱点：**插拔窗口是稀缺资源**（要人守在现场，一天只凑得出十几次）。

## 10. 重测臂（11-05 执行完毕；**其结论 11-06 已撤销**，判据见本节的框与 §9 的 B1.6）

起因是用户一句反问：「`.27` 会不会是**没配 trap 发送**才没数据？」查完一手留档，回答分两半。

**「没配发送」这一条 10-16 确实排除了**：target-host 读回逐字段（`Port 162 / Type inform / v3 / Privacy`）；`FMRuMngRuPortLinkDown/Up` 的 **Default 与 Current 两列都是 `on`**（本轮重读整表 99,079 字本地过滤，与 10-16 的 `step0c-*.json` 一致）；路由出接口是 `Vlanif241` 且 `step0-readonly-*.json` 记 `route_risk = false`（拔线口不在管理链路上）；161 抓 1240 包 / 162 抓 0 包；接收端写法由 10-14 回环三用例跑通。

**但有一个变量四轮实验从头到尾没变过：目的地址的类型。** `apply_target_host.py:64` 把命令写死成 `target-host inform`，`trap` 形态在 10-14 只打过 `?`（`step1_results.json:50`），**从未真配**。本轮用「撤销一个故意不存在的对象」（IP 用 TEST-NET-1 `192.0.2.1`）这种**零写入**方式问出语法裁决，8 条探针全程 `running config` sha256 前后一致：

- `target-host trap address udp-domain <IP>` 之后 **`params` 必填**（与 `inform` 同）；
- `undo … trap … params securityname u1` → **`The specified target host does not exist.`**（语法被接受）；带 `v3` 或 `v3 privacy` → **`Too many parameters`** → **`inform` 的 undo 截断规则对 `trap` 同样成立**；
- 反向对照 `boguskeyword` → `Unrecognized`，证明 `Incomplete` / `Too many` / `Unrecognized` / `does not exist` 四类读数彼此分得开（守卫另有反向用例：真实写入形态被白名单拦下，不发）。

**两条预期外的收获**：① **`.27` 的 engineID 变了**——`local-engineid` 与 `u1` 绑定值现在都是 `8000DDED033CC786DE2240`，V7 §15.10.1.3 记的是 `8000DDED033CC786D87450`，`backend/tests/test_trap_usm.py:31` 那句「这是真机值」的注释**已过期**（常量作夹具仍可用，判据是「两条本地化密钥不同」，与具体值无关）；② **10-16 的基线哈希 `3963c554…` 不再作数**，本轮新基线 `310fe78f…`（235 行）——**写臂的前后比对必须用新基线**。

**顺带查出一条计数口径问题**：§15.10.1.4 的四层证据里 `Trap-PDU accepted = 0` **那一格的方向无法从输出本身判定**（同段 `GetResponse-PDU accepted and processed = 221991` 明显是发出的也写作 `accepted`，说明这段按 PDU 类型混合计数而非严格分收发）。**承重的是另外三条**：`Inform-PDU sent = 0`（方向无歧义）、`current notification count 0`（设备自己的待发队列）、抓包 162/161 对照。今后那一格**不许单独当作「设备没生成」的证据**。

**已回写 V7 三处**：§15.10.1.3 订正框（engineID 现值与后果）、§15.10.1.4 限定框（没变过的变量是目的地类型 + 那一格口径 + 新基线）、§21.6.3 补记（`trap` 的 undo 截断规则）。`dedup_check.py` 退出码 0（3 个纯 insert 块、+49 行、0 删除）。留档在 `test/2026-11-05-trap-retest/`。

**（2026-11-05 18:07 更新：写臂已跑完，A/B 两臂都 0，该候选被排除——详见 `test/2026-11-05-trap-retest/NOTES.md` 与 V7 §15.10.1.4 的傍晚补记。下面这段留作当时的设计记录。）**

> **⚠ 11-06 撤销上面那句「该候选被排除」。** 撤销理由**不是新证据推翻了旧证据，而是旧实验的前提本身不成立**：
> 两臂跑在**缺 `snmp-agent group … notify-view HWview` 的配置代**
> （一手对比：`baseline-config-redacted.txt:195` 只有 `read-view HWview` ↔
> `baseline-config-20261106-usertrap-redacted.txt:194` 两样都有；两臂 undo 后哈希回到 `9df01350…` 同一代）。
> **设备当时对 `inform` 与 `trap` 两种类型都不发** ⇒ 两臂读数必然相同 ⇒ **这个对照没有任何判别力**。
> 11-06 补上 `notify-view` 后，**同一台、同一个口、同一种 NAT 路径**发出了 9 个包并到达虚拟机。
> ⇒ **候选重新打开，由 B1.6 用「一次插拔、只变一个词」重做**（见 §9）。
> **留这段记录是有意的**：它是本仓库「**实验在错误状态下做，结论再干净也是零**」这一类错的第 9 次样本，
> 与 AGENTS 里「先查探针」「实测赢文档要限定版本」同族，只是这次错在**没查被测系统处于什么状态**。

**写臂当时还差什么**：`trap` 型地址收不收得到链路事件，只能靠真配一次 + 真插拔判定。B 臂要发的正向命令形态是 `snmp-agent target-host trap address udp-domain <本机> params securityname u1 v3 privacy`（**版本与级别是否必需，本轮无法在不写入的前提下问出来**，第一次下发要按「先给全、读回为空再逐步减」的顺序试，且每条之后立即读回）。**这一步是写设备操作、需要人到现场配合拔线，未获授权前不发。**
