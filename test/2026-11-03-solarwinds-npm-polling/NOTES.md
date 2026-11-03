# 2026-11-03 SolarWinds NPM 采集编排调研（对照 NetPulse 可借鉴项）

## 验证目的

用户问：「SolarWinds NPM 的采集是如何编排的，我们的产品可从他那借鉴什么」。
V7 §1.6 的 SolarWinds 行此前只记了**轮询默认值**（状态 120 秒、节点统计 10 分钟、接口统计 9 分钟）
与「trap 不进状态模型」，**没有记引擎/调度层的编排形状**。本轮补这一半。

## 方法与一手口径

- 调研范围限定官方站点：`documentation.solarwinds.com/en/success_center/{orionplatform,npm}`
  与 `www.solarwinds.com/documentation/.../flarehelp/...`；博客、CSDN、百家号一律不采信。
- **版本线要说清**：现行页面页首统一写 "applies … SolarWinds Observability Self-Hosted … NPM"，
  即口径已是 **SolarWinds Observability Self-Hosted（原 Orion Platform 线，NPM 2026.x 组件）**，
  不是老的 NPM 12.x / Orion 2019 独立版；旧版「Local Polling Agent」那一节已被替换。
  ⚠ 引用时不要把它当成「NPM 一直是这样」。
- 两个后台 agent 分头查「引擎/调度层」与「单台设备层」；我对**会改变结论的两页做了抽查复核**
  （`core-database-settings-sw1817`、`orion_platform_scalability_engine_guidelines`），
  数字与原文逐字对上，agent 转述无误。

## 一、已核实的事实（设备层：采什么、多久、怎么开关）

| # | NPM 的做法（一手原文） | 出处 |
|---|---|---|
| 1 | 状态与统计是**两个独立定时器**：`Default Node Poll Interval 120 seconds`（状态与响应时间）；`Default Node Statistics Poll Interval 10 minutes` / `Interface 9 minutes` / `Volume 15 minutes` / `Node Topology 120 minutes` | sw1826 / sw1829 |
| 2 | 频率有**三级**：全局（Polling Settings）→ 节点级（`Node Status Polling, Collect Statistics, and Poll for Topology Data` 三个字段）→ **接口级**（`Interface Status Polling … every 120 seconds. Collect Statistics … every 9 minutes.`）；**卷级只有阈值、没有独立间隔** | sw1487 / npm-sw1471 / core-monitor-volumes |
| 3 | 官方给分开设的理由：*"You can improve your … server performance by entering longer polling intervals."*（sw1829）与 *"Topology is an intensive polling job. Topology data does not change often on devices, so you don't need to poll this information very often."*（core-optimization-polling-engines）；关键节点单独加密：*"For critical nodes, you may need to poll status information or collect statistics more frequently than the default polling intervals."*（sw851） | sw1829 / core-optimization-polling-engines / sw851 |
| 4 | 全局设置页有 **`Lock Custom Values` + `Reapply` / `Submit` 两个动作**：Reapply 改**存量对象**、Submit 只改**新对象的默认值** | sw1826 |
| 5 | 「poller」是**按实体指定采集项**的单位：*"Data polled for individual entities is specified by so called "pollers". Default pollers are provided by SolarWinds."*；硬件健康可在向导里开关、也能逐传感器关：*"If you want to … disable sensors."* | core-optimization-orion-elements / core-enable-hardware-health-monitoring / core-enable-disable-adjust-hwh-monitors-single-nodes-sw3596 |
| 6 | 自定义指标（UnDP）调度**独立**、可配 `1 and 600` 分钟、counter 要 `Rate or Counter` + Unit/Time Frame 才换算速率；**UnDP 绑引擎**：*"If you move a monitored node from one polling engine to another, you must also move the UnDP poller."*；一个 UnDP **只能一个 OID**（Device Studio 可多 OID） | sw551 / sw548 / core-custom-monitoring |
| 7 | **Agent 不是"卸载 poller 负载"的手段**：*"This is the same as when the data is polled agentlessly, because in most cases, Agents use the same methods for collecting data as agentless polling."*；官方定位是穿透 NAT/防火墙与低速高延迟链路；上限两页冲突（1000 vs 500） | core-agent-requirements-sw476 / core-solarwinds-orion-agents-sw467 |
| 8 | **Rediscovery 与轮询正交**：默认 30 分钟、下限 5 分钟，用途是 *"update node data that do not change often, such as machine type, system name, or location"* 与检测 *"re-indexed interfaces"*、IOS 升级；新对象靠 **Scan**（List Resources），不靠轮询 | sw1826 / sw2246 / core-scanning-monitored-objects-sw2528 |
| 9 | 留存是**三档聚合、聚合后即丢原始值**：`Detailed 7 days` → `Hourly 30 days` → `Daily 365 days`（**已抽查逐字复核**）；自定义指标另有一张更短的表 `Detailed UnDP 3 days` → `Hourly 14 days` → `Daily 180 days`；归档时刻 `Archive Time 2:15 am`；**消失的接口行只留 7 天**（`Stale Interface Retention 7 days`）；*"the data collected for a certain period are aggregated … The data is discarded, and only the aggregated statistics are retained."* | core-database-settings-sw1817（抽查）/ core-running-database-maintenance-sw1925 |
| 10 | 容量与过载：**元素数**当容量单位，*"With default polling intervals, each polling engine can monitor up to 12,000 elements"*；过载时 *"When the maximum polling throughput on a single polling engine is reached, the polling intervals are automatically increased to handle the higher load."*（**已抽查复核**）；trap+syslog 另有 1000 events/秒 的上限 | core-optimization-intro_checklist / scalability guidelines（抽查） |

## 一B、已核实的事实（引擎 / 调度层）

版本线同上（`success_center/orionplatform` + `success_center/sam` 模板页，属 Self-Hosted 线，不是 SaaS）。

| # | NPM 的做法（一手原文） | 出处 |
|---|---|---|
| 11 | 角色集合：*"\"Scalability engine\" is a general term … such as Additional polling engines (APEs), Additional web server (AWS), or High Availability (HA) backups."* | scalability guidelines |
| 12 | **发 SNMP 的不是 Module Engine 而是 Job Engine / Cortex**：端口表 UDP 161 的发起方列写 `SolarWinds Job Engine v2 / v3 / SolarWinds Cortex`，说明列 *"The port used by the polling engine (main polling engine or additional polling engine) to send SNMP requests to the device…"*；服务清单里 *"SolarWinds Job Engine v3 service that performs recurring work. This service creates various Job Engine Worker processes for scalability and robustness."*、*"SolarWinds Collector Service that handles data synchronization between polling engines and the … database."* | core-orion-requirements-sw1916 / sam-observability-main-polling-engine |
| 13 | 节点↔引擎是**显式人工分配**：`Manage Nodes > More Actions > Change Polling Engine`，页上给每台引擎的 `Assigned Objects` 计数；官方明确要求人工分载：*"If you use more than one polling engine, you must balance the load so each engine performs best."*；删引擎前要手工改分配 | sw236 / sw1718 / sw1454 |
| 14 | **没有自动再平衡**；**Adaptive Scale 是"给单台引擎加 CPU/内存"，不是迁移节点**：*"Users can scale additional polling engines by increasing the resources (mainly CPU and memory) for the polling engine."*（2025.4 发布说明，Enterprise Scale 许可专属） | hco_2025-4_release_notes |
| 15 | **一个 poller 内部不是"一个全局轮次循环"**：状态类 120 秒、统计类 9/10/15 分钟、拓扑 120 分钟、重发现 30 分钟，**各自一条 interval**；超时语义 *"If polling starts and does not receive a response within the timeout interval, an unknown response enters and displays … you may need to extend the timeout."*；**SNMP 并发线程数/重试次数没有官方可配项**（能配的只有 `TopologyCalculationFrequency` 这类 Advanced Configuration） | sw1826 / sw1829 / core-optimization-polling-engines |
| 16 | **官方有"采集侧容量利用率"读数**（我已逐字抽查）：`Settings > All Settings > Polling Engines` 上 *"Polling completion … should be around 100."*、*"If polling rate reaches 85%, you will be notified."*、*"Add another polling engine before you reach 100%."*，并配开箱告警 `Polling rate limit exceeded` | core-optimization-polling-engines（抽查）/ scalability guidelines |
| 17 | **积压与执行延迟是官方判据**（SAM 模板开箱指标）：*"Job Engine v3: Jobs Queued … jobs waiting for execution due to insufficient resources. This value should be zero at all times."*、*"Average Execution Delay … between the time when the job is supposed to be executed and the time that it actually is executed."*、*"Worker Processes … A value of 10 or lower is acceptable. If … 100 or greater, there may be problems with jobs hanging."* | sam-observability-main-polling-engine |
| 18 | **容量数字（我已整表抽查）**：NPM 口径 *"~12k elements at standard polling frequencies"*、*"Up to 48,000 elements per server (stacked NPM)"*、*"Up to 1,000,000 elements monitored per instance"*；按版本：2024.4 = 72,000 (v2) / 60,000 (v3)，2025.1–2.1 = 100,000 / 72,000，2025.4 = 100,000 → 每加一核（>16 核）+7,500，上限 150,000。另有 agents 1000/引擎、UnDP 10,000/引擎 | scalability guidelines（抽查）/ core-optimization-intro_checklist |
| 19 | **fast-poll 逐字核实**：*"The SolarWinds Platform sends a ping request and if the response is not returned, it places the node into the Warning state and fast-polls the device for 120 seconds. If the node still does not respond, … notifies you that the node is Down."* → 与 §1.6 既有结论一致，这次拿到原文 | core-troubleshooting-down-and-unknown-nodes.htm |
| 20 | **引擎宕机只有"同池 HA 接管"，且先让服务自恢复**：*"When a monitored service is down, the … server tries to allow the service to recover before failing over to the secondary server. If the same service fails within the default self-recovery period, a failover occurs."* 例子里 job engine 挂 1 小时内再挂才切换（61 分钟则不切）。**没有**"节点自动漂移到别的 APE"的记载 | ha_failover_conditions / ha_set_up_ha_pools |
| 21 | **过载时它不判失败，而是拉长间隔**：*"When the maximum polling throughput on a single polling engine is reached, the polling intervals are automatically increased to handle the higher load."*（已逐字抽查） | scalability guidelines（抽查） |
| 22 | **★ 全站没有「全局轮次锁 / 同设备互斥 / 租约续期」的公开机制**：以 `sitemap.xml` 的 4243 个去重页面名用 `lock|lease|mutex|overlap|dedup` 过滤，命中全是无关项（`core-unlock-user-accounts`、`ncm-blocking-a-mac-address…`、`sam-server-clock-drift` 等）；再用 `fast|poll|engine|scale|adaptive|schedul|queue|utilization|timeout|retry` 过滤，无 polling lock / round lock / lease 类页面。**不推测它内部怎么实现。** | 检索方法留档，无对应页面 |

## 二、对照 NetPulse 现状

我们的编排形状（V7 §2.5 / §4.3.9 / §2.5.3 / §26）：beat 每 `P=150` 秒投**一轮** →
worker 池 `W=19` 并发 → 全局轮次锁保证两轮不重叠 → 一轮之内 MAC（判定列）每轮必读、
旁路列按档位降频（T1 描述 5 轮 / T2 ARP 10 轮 / T3 LLDP 20 轮 / T4 序列号 60 轮）、
CPU/内存按 `round_no % LOAD_POLL_EVERY == switch_id % LOAD_POLL_EVERY`（默认 10，可调，status_probe.py）逐台错开 → 派发用 LPT（慢的先派）、
结算按 `switch_id` 排序 → 历史 5m/7 天、1h/30 天、1d/180 天，**不建原始轮次表**。

逐条对照（结论按 §1.6 三选一口径）：

1. **同构，而且我们更严**：NPM「状态 120 秒 / 统计 9–15 分钟」= 我们「T0 每轮 + T1~T4 按档位降频」。
   差别在承载方式——NPM 是**每类数据各自一条定时器**，我们是**一条轮次定时器 + 轮内按取模选列**。
   我们的做法多一个好处：**一轮之内所有列的取样时刻同源**，跨列比对（MAC↔ARP↔LLDP）不会错位；
   NPM 那套会让「接口统计」与「状态」相差最多几分钟。→ **不取它的分定时器**，
   但**取它「按数据类型分频 + 给关键对象单独加密」这个论证**（§4.3.9 的理由现在有了外部同向证据）。
2. **可借（本轮最实用的一条）**：NPM 把改全局参数分成 `Reapply`（改存量）与 `Submit`（只改新对象默认值），
   并有 `Lock Custom Values` 防止批量重算覆盖人工值。我们现在的形态是
   `P` / `COLLECT_REPLICAS` 存在一个 json 文件里、**改完必须重启 beat 才生效**（V7 §11.1 明写过这个坑），
   而「改 `P`」对运维意味着"所有存量对象一起变"——**它缺的正是 NPM 这对显式动作的语义**：
   区分「改默认值」与「应用到已有配置」，并让人知道改完之后谁受影响。
   → 建议列成待拍板项（**只是接口语义，不改判定路径**）。
3. **不取，而且要写明为什么不取**：NPM 过载时**自动拉长轮询间隔**（第 21 条逐字原文）。
   我们 AGENTS 已撤销跨轮自动退避/熔断，理由是**准入产品的轮次参与判定**——
   被跳过的轮不进可用性分母、漏一轮会把在线终端推向离线阈值 `ceil(MAC_AGING_SEC/P)+1`。
   NPM 慢一点只丢统计精度，我们慢一点会**改变判定结果**。**这条恰好是我们保守设计的反面对照，不是可抄项。**
4. **可借（留存表）**：NPM 对**标准统计**与**自定义指标**用**两张不同的保留曲线**（7/30/365 与 3/14/180）。
   我们现在 5m/7、1h/30、1d/180 只有一条曲线，而 §二十六 的可用性桶与 §二十五 的端口台账性质不同。
   另外 `Stale Interface Retention 7 days`（**消失的接口只保留 7 天**）对我们有直接参考价值：
   我们 `switch_ports` 行目前没有"接口消失后何时清理"的生命周期。→ 列成待拍板，**不动现有 180 天硬上限**。
5. **可借（观测面，本轮第二条实用项）**：NPM 把**采集侧容量**做成两个常驻读数 + 一条开箱告警：
   `Polling completion ≈ 100`（完成的轮次率）、`Polling rate`（相对引擎上限的百分比，**85% 预警、100% 前加引擎**）、
   以及 `Jobs Queued` **应当始终为 0** / `Average Execution Delay`（应执行时刻与实际执行时刻之差）/
   `Worker Processes ≥100 表示作业挂住`。我们目前只有**静态工时比** `Load(P)=ΣT_p95/P` 与
   `age > 2×P` 的新鲜度判据，**没有"这一轮是不是被排队/延迟了"的读数**——
   而这正是今晚修的那类问题的早期信号（重叠之前先是执行延迟）。
   → 建议把「轮次完成率 / 投递延迟 / 队列积压」做成只读指标（**不改判定、不下发**），列待拍板。
6. **只借语义（容量量纲）**：NPM 用 `~12k elements @ 默认频率 / 48k per server / 1M per instance`
   这种**元素数**对外沟通容量，且明确"按 CPU 核数换算上限"（2025.4：>16 核每核 +7,500）。
   我们的 `Load(P)` 工时比 + 积压比它细，**不能反向替换判据**（AGENTS 禁止口径混用）；
   但向导页可以**补一行约当元素数读数**给运维一个熟悉的量纲。
7. **同向印证（Adaptive Scale）**：NPM 容量不足时的官方第一动作是**给引擎加核加内存**，
   而不是把节点自动搬走（第 13、14 条：分配是人工的、无自动再平衡）。
   这与 §2.5「建议值未经人工确认不得改 `COLLECT_REPLICAS`」同向 → **只借语义，不引入自动扩缩**。
8. **同向印证（宕机次序）**：NPM 的 HA 是"**先让本地服务自恢复，1 小时内同一服务再挂才切换**"（第 20 条）。
   我们 §11.1 已实测 `Restart=always` + `RestartSec=3~5`、`kill -9` 后 8 秒自恢复（`NRestarts=1`）——
   **同一个"先自恢复再切换"的次序**，可引用为外部同向证据；但我们**不做双机**，此条只作论证。
9. **结构性差异要说清（不推测）**：第 22 条——NPM 没有公开的轮次锁/租约/续租机制。
   合理解释**只能写成推断**：它把每类数据的调度交给**单引擎内的独立 interval**，
   不存在"两个进程共享一条轮次"的形态，所以不需要我们这种跨进程全局锁；
   而我们有手工轮（Web 进程）与 beat 轮（Celery worker 子进程）两个入口，重叠是真实发生过的（§5.6 ①）。
   **结论：我们刚做的租约现算 + 续租不是照抄 NPM，而是我们形态的必需品。**
10. **不取（agent 化）**：官方自己说 agent *"use the same methods … as agentless polling"*（第 7 条），
    它解决的是 NAT/低速链路，不是省 poller 的力气。**我们全部是交换机、无 agent 场景**，
    这一条同时纠正一个常见误解（"上 agent 就能降低采集负载"）。
11. **可借（重发现与轮询正交）**：NPM 把 rediscovery（默认 30 分钟、只补不常变的字段与 re-index 接口）
    与 poll 分成两件事，新对象走 scan。我们目前"拓扑/邻居/端口行"的更新随采集轮的 T2/T3 档位走，方向一致；
    §二十四 拓扑重扫**不该每轮做**这条，NPM 给了明确同向做法 → 记为语义参照，不新增机制。
12. **Trap 侧再获一条佐证**：trap+syslog 官方上限 1000 events/秒，且 trap 不进状态模型（§1.6 已记）。
    我们 §3.3 自激环防护与 §21.6 的 inform 路线不受影响，**轮次触发信号必须继续只当"催一次轮询"**。
13. **比它更显式的一处**：NPM 没有公开的 SNMP 并发线程/重试次数配置（第 15 条），只有"可延长 timeout"的建议；
    我们把 `runtime.timeout_sec`、逐档超时跳过（`side_walk`，collect_worker.py「拿不到锁按 side_walk 跳过」）、单台持锁与续租失败都做成代码里的显式判据与库内字段。
    → **这一项我们不需要向它借。**

## 三、未核实 / 官方无记载（留痕，不推测）

设备层：

1. 现行向导 `Add Pollers` 那一屏的**标准 poller 复选清单原文**——现文档只在 UnDP/Device Studio 语境用这个词。
2. **agent 侧默认采样间隔**（网传"10 秒"无官方出处）。
3. agent 用于**网络设备/交换机**采集的场景（agent 面向主机；Linux agent 代跑 SNMP 也只列 Location/Hardware health/Asset Inventory）。
4. **逐卷**独立轮询间隔（只有逐卷阈值）。
5. UnDP 与标准 poller 是否共用同一条调度线——两处口径不一致（*"1–600 分钟"* vs *"UnDPs use the default Node polling intervals"*）。
6. agents 每引擎上限 **1000 vs 500**，官方两页自相矛盾。
7. 未发现任何**「降频列 + 旧值保留」**这类我们 §4.3.9 的现成对应物——最接近的只是"按数据类型分频 + 分档留存"。
   **所以「整轮没采的列不许清掉已有值」这条仍是我们自写，不是抄来的。**

引擎层：

8. **SNMP 并发线程数、单请求超时毫秒、重试次数**的官方可配项与默认值（只有 timeout 的定性建议与 Job Engine worker/队列指标）。
9. 是否存在统一的"poller cycle / 全局轮次"概念——文档只逐项给 interval，**没有轮次这一层**。
10. Adaptive Scale 是否会自动迁移节点：发布说明只说扩资源；那句 *"a node is moved from the main polling engine to an additional polling engine"* 实际属于缺陷修复条目 01928912（Palo Alto API polling），**与 Adaptive Scale 无关**——我原本差点把它当成 Adaptive Scale 的行为。
11. 无 HA 池时引擎宕机后节点轮询的官方恢复流程/时限：**无记载**。
12. `Polling completion` / `Polling rate` 的**计算公式与采样窗口**：官方只给阈值与解读。
13. 连续失败多少个轮次才改变节点状态：只有「Warning → fast-poll 120 秒 → Down」，**未写跨轮计数**
    （对比我们的 `ceil(MAC_AGING_SEC/P)+1`——这条我们比它明确，不需要向它借）。
14. Success Center 站内 KB（注册表调 SNMP 超时那类文章）在当前环境不可达，**未采信任何二手转述**。
15. 官方 PDF（`solarwinds_platform_product_guide.pdf` / Optimization Guide）是加密 PDF（`/Filter/Standard`），
    未能本地抽取；其网页版 "Optimize polling engines" 已引用。

## 三B、第二轮：用户提供的**现场逆向留档**（`solarwinds-npm-doc/`，证据等级与官方文档不同）

**材料**：`/opt/test/NetPulse/solarwinds-npm-doc/` 六份（Q1 接口事件来源 10.6 KB / Q2 告警来源 11.8 KB /
**Q3 轮询器 31.4 KB** / Q4 Summary Home 与采集管线 67.4 KB / **Q5 自研 SNMP 栈 49.7 KB** / Q6 Alerts&Activity 53.6 KB）。
**对象是 SolarWinds Orion NPM v2020.2.6（build 45194，.NET Framework 4.8）**，方法为
dnSpy/ilspy 反编译 + 注册表与配置文件读取 + SQL Server / SQLite 取证 + 运行时日志比对，逐条带反编译文件与行号。

> ★ **证据等级要先说清**（这是本仓库 §1.6 的规矩）：这是**逆向留档**，不是官方文档。
> 它比官方文档有用的地方是**给了机制**（官方只给参数与形态）；风险是它描述的是**六年前的 2020.2.6 Orion 线**，
> 而本节上面两轮核的是现行 **Observability Self-Hosted（NPM 2026.x）** 页面——**两套口径不能混着引，
> 引用时必须标版本**。尤其 **Job Engine v2.19** 与官方现行的 "Job Engine v2/v3 + Cortex" 是同一条线的不同版本。
> 另：这批文件里含**客户网络真实 IP 与主机名**（具体值不在此复制；`solarwinds-npm-doc/` 已按这条理由加入 `.gitignore`），
> 与 AGENTS「真机 IP 一律占位符」的约定冲突，**入库前需脱敏或明确不入库**。
>
> ★ **我核验到了哪一层，要说清**：本机没有那台 NPM，也没有那些 DLL，**所以我没有逐条回读反编译源码去复现它的行号**——
> 这一轮我做的是两件事：**(a) 材料内部一致性**（抓到三处对不上，见本节末「三处不能照原样引」），
> **(b) 与我们自己的代码与既有结论逐条对照**（`snmp_walk.py` / `collect_columns.py` / `status_probe.py` 的现状是我读仓库读出来的，不是从材料推的）。
> 因此下面这些机制事实的等级是**「用户提供的留档，内部自洽、与我们既有判据不冲突」**，
> 不是「我亲手核到一手」。凡要用它来改代码（B10~B15），**改之前要按 §十五 挂一次自己的实测或读一遍我们自己的实现**，
> 不许把它的行号当我们的判据出处。

**机制层的新事实（官方文档一律没有，这一类才是这份材料的价值）**：

1. **没有"轮次"这个单位**——作业定义是 SQL Server `Pollers` 表里「实体 × PollerType × 周期」的行
   （本机 `I.Status.SNMP.IfTable` 等四类各 **3707 行**、`N.Status.ICMP.Native` 83 行），
   排程靠 `Interfaces.NextPoll` **逐实体时间戳**，`ScheduledTask.GetNextRunTime() = LastRunTime + Interval`
   **锚在上一轮结束**，而不是固定节拍。→ **这解释了上一轮那条负向事实**：NPM 没有轮次锁不是"它用别的方式做了互斥"，
   **而是它根本没有跨实体结算的轮次**，所以不存在"同一轮数据被算两次"这个问题。
   我们的 `miss_rounds` / 离线阈值 / 可用性分母都建立在轮次上，**代价与收益已在 11-03 验收里量化**
   （间隔被 tick 钉在 `2×P`、本机利用率 75%）。**这一条把"为什么我们不照抄它"说到了根上。**它的工程落点是 B16（排程形态：固定 tick vs 锚在上轮结束）**——事实本身不改代码，它改的是"要不要继续用固定节拍"这个决定；同时在 V7 §2.5.2 的轮次锁段落补了一句互指。**
2. **同 PollerType + 同凭据（SettingID）的多个实体合并成一次 `DoPoll`**（`PollersExecutionPlan.ComposeUniqueID`，
   不支持分组的轮询器各自独立）。一台设备 3707 个接口作业**合并成一次 ifTable 整表 GET**——
   与我们 §4.3「一轮一列一次 walk、不按实体发请求」同构（机制级印证）。
3. **`InitialWait` 随机抖动 = 1~max(Frequency 秒, 1)**，专门打散"同一周期到期的几千个作业的瞬时尖峰"。
   我们的同族机制是 `LOAD_POLL_EVERY` 按 `switch_id % 10` **确定性错开**；随机抖动这一手我们没有。
   注意**摊平跨设备并发不破坏我们的"一轮同源"**（同台的各列仍在同一次 fetch 里）。
4. **SNMP 栈的默认参数与重试形状**：`RequestDefaults` Retries=2 / Timeout=**2000ms** / Port=161，
   重试**每轮 Timeout×1.5**（2000→3000→4500ms），耗尽报 31040；而 NPM 全局设置（DB `Settings` 反序列化）是
   `SNMP_TIMEOUT=2500 / SNMP_RETRIES=2 / SNMP_MAX_REPLIES=5`。**对照我们的 8 秒 × 1 次**（§4.3.3 第九条 A4′ 拍板）：
   两种取向相反——它"单次快、多试"，我们"单次给足、少试"。**不取它的形状**，理由是我们有现场数据：
   4 秒 × 1 时作废 7.0%、慢台整台拿不到样本，8 秒 × 1 降到 1.6%；改成 2.5/3.75/5.6 会把"响应慢但能答"的设备判死。
5. **`GetSubTree` 的三条健壮性设计**（逐条对得上我们的坑）：① v2c+ 用 **GetBulk(MaxReps=5)**、
   **首包失败自动降级 GetNext 重跑整棵子树**（**我们暂无对应物**：`snmp_walk.py` 的 `method`
   按表选定后不切换，bulk 表首包失败即整列 `error`；§4.3.3 真正与它同构的只有下面 ③ 的截断判据。
   **2026-11-03 审计更正：原稿此处误写为「= 我们 §4.3.3 的 bulk→next 兜底」，该机制在我们的设计与代码里都不存在**）；
   ② **HashSet 记已见 OID，重复即停**（防绕圈）；③ **截断判据同时看首响应前缀与末 OID 是否跳出前缀**
   ——这正是我们 AGENTS 里那条"先挑落在目标列的 varbind、用**其中最后一个**当游标、整包都没有才判到头"的同族判据。
6. **`TryGetOids` 分版本**：v1 逐 OID 串行；v2/v3 **批量 GET + 按 errorIndex 剔除坏 OID 重发**，直到全通过或 OID 耗尽。
   我们现在单列 GET 的三种返回是 `value / absent / error`（`NoSuchInstance` 记 absent，**已经不误判成 0**），
   但**多列一次 GET 时一个坏 OID 会让整包失败**——这一条是 B12 的技术底座。
7. **两个哨兵值把"没读到"与"值为 0"分开**：`RequestDuration.NO_RESPONSE=-1` / `NOT_MEASURED=-2`。
   这是**第三个**（NPM / LibreNMS / Zabbix 之后）把这条纪律写进数据类型的产品——
   我们 §26 的「未采到 / 这轮没读 / 未启用」三种形状不许混，方向一致。
8. **单 socket + 16-bit requestID 多路复用**（`_colRequests[65536]`，**端点不参与匹配**）；
   **socket 只在发生过超时或 Force=True 时更换，旧 socket 进孤儿队列保留 keepAlive(10s) 再关**——
   给迟到响应留回传窗口。对照我们：每列建拆一个 PySNMP `SnmpEngine`（`finally` 里 `close_dispatcher()`，
   **不泄漏 fd**），没有"迟到包"窗口。→ 见 **B15**（不取，理由是没有证据说建拆是瓶颈）。
9. **写库侧**：`BatchBuilder` **200 条或 5 秒**双条件刷盘 + 8 个刷盘线程；处理池 SmartThreadPool
   **每插件一个 WorkingGroup、`BagsInCache=40` 背压**（在途超限生产端 `Monitor.Wait` 1 秒重查，默认不丢弃）；
   **`NodesData` / `NodesStatistics` 两表拆分**（30 项"热统计列"清单，避免整行更新竞争）。
10. **可靠性读数与失效检测**：`missingJobResultsEvaluationInterval=30s` +
    `defaultMissingJobResultsNotificationTolerance=1min`（"作业到期但结果缺失"单独评估）、
    `erroredQueueWaitTime=10min`、`remoteJobErrorSuppressionInterval=1h`；
    **每个轮询计划一个 SQLite 队列文件**（`Queues\<plan>.db`）做持久化缓冲。
    → 与我们 §23.4「最危险的失效是陈旧」+ §26.3 读时派生「采样过期」同向；**`1h` 抑制窗口**
    与我们 §27 去重键 TTL **3600 秒是同一个数**（不是巧合，是"每小时最多报一次同一件事"的通用选择）。
11. **告警动作侧的断路器**（Q6 §7.3）：滑动 `TimeWindowSeconds=3600` 内动作执行次数 > `Threshold=120`
    就把这一轮 `NextRunTime += Delay(120s)`——**推迟而不是丢弃**，并写一条 Events 留痕。
    我们 §27 的量被"10 分钟摘要 + 每通道串行"天然框住，**暂不需要**；若将来做逐事件推送，这条形状照它做。
12. **事件写入的三条形态**（Q1 §4 / Q4 §6.3 / Q6 §6）：① `EventTypes.Record=0` 的类型**在 INSERT 层直接不入库**
    （可配置的噪声闸门）；② 事件写库是**尽力而为**——连接失败只记 Warn、不外抛（= 我们 §27「失败不影响采集与滚动」）；
    ③ 服务自身状态**双写** Windows EventLog 与 `dbo.Events`（本地排障与集中展示两条腿）。
13. **计数器与"状态持续多久"的取数**：状态轮询同一批里就取 **`ifLastChange`(2.2.1.9) → `InterfaceLastChange`**
    ——与华为 `hwIfInterfaceUpDownTime` 同一条捷径（我们 §1.6 那条"变化时刻取 `ifLastChange` 而不是靠两轮比较倒推"
    由此拿到第二份独立证据）；`current<prev` → **丢弃本样本 + 触发快速补采（`Tag="NPM.ROLLOVER"`）**，
    rollover 模式才按 `current+(MAX−prev)`；`LastBoot` 写入要过 **60 秒容差**（防时钟漂移误报重启）；
    64 位能力探测：先 GET `ifHCInOctets`，超时(31040) 回退 ifTable 并记 `Counter64=false`，
    且**精确 OID（ifXTable `.4/.2`）无守卫覆盖 32 位回退值**（回退值可被精确值盖掉——与我们 §25.9
    "库里三列有值时以库为准"是同一个方向的写法）。
14. **接口生命周期有四种独立事件**：Added/Deleted(16/17)、**Remapped(18，ifIndex 变了)**、
    Disappeared/Reappeared(23/24)，另有 `I.Rediscovery.SNMP.IfTable` 这条**独立再发现作业**负责清单重扫。
    → **B14（本轮价值最高的一条）**：我们以 `port_ifindex` 做绑定与阻断定位，却没有任何"这行的 ifIndex 变了"的记录。

**我自己复核这份材料时发现的三处"不能照原样引"**（按「探针报的数字先查探针」的规矩，先讲材料内部对不上的地方）：

1. **超时数字有两个来源、两个值**（§4 里 2000ms vs §9.2 里 2500ms）。**不是矛盾，是层级不同**：
   2000 是协议栈 `RequestDefaults` 的兜底，2500 是 NPM 全局设置实际下发的；**引用时要说"生效值 2500×2，
   栈内缺省 2000"**，否则会被读成两个互相打脸的数。
2. **Q3 摘要第 1 条写"交换机、节点不会向 NPM 推送数据"，这句与 Q6 §4 冲突**——Q6 明确有 TrapService 在
   UDP/162 监听并把 trap 落到 OLM / `dbo.Traps`。**准确的表述是"状态与事件模型不接受推送"**：
   推送通道存在、入库、可展示，但不参与节点/接口状态判定（Q1 用「本机 trap 关键字命中 0 行」证明事件全来自轮询，
   这是**部署层面的证据**，不是架构层面的）。我们 §1.6 的写法（"Trap 不进状态模型"）比这份材料更准，**不改**。
3. **Q3 §5.3 末句"轮询作业按插件注册分配到两套引擎"是推断**，材料里给的是"两套引擎都在线 + 各自挂了哪些 worker"
   的观察，没有给分配算法。**引用时标"未证实"**。

**这份材料没有推翻任何一条既有结论**（官方文档两轮 + 现场观察 + 逆向一轮互相同向），
但它把 §1.6 SolarWinds 行里"我们自写"的两件事从「官方文档查不到」升级成了**机制层面的解释**：
① **为什么它不需要轮次锁**（没有轮次这个单位）；② **为什么它的分频可以每类一个定时器而我们不行**
（它的每类数据各自独立进各自的表，不参与"同一轮内跨列比对"的判定）。

## 四、借鉴清单落成待拍板项（**本轮不动代码**）

| # | 待拍板 | 出处（NPM） | 我们的落点 | 推荐 |
|---|---|---|---|---|
| **B1** | 参数改动分成「应用到存量」与「只改新对象默认值」两个显式动作，并给"有多少对象受影响"的读数 | sw1826 `Reapply` / `Submit` / `Lock Custom Values` | §2.5 的 `P` 与 `COLLECT_REPLICAS`（现在改完必须重启 beat，且运维看不出影响面，V7 §11.1 记过这个坑） | **值得做**：只改接口语义与文案，**不碰判定路径**；`beat_schedule` 需重载这一事实不变，仍要 restart，界面必须把这一步说出来 |
| **B2** | 采集侧容量做成常驻读数：轮次完成率、投递延迟、队列积压（阈值 85% 预警） | core-optimization-polling-engines（抽查）/ SAM 模板指标（`Jobs Queued` 应为 0、`Average Execution Delay`、`Worker Processes ≥100 即作业挂住`） | 新增只读指标进 `/collect/freshness` 或设备状态看板，**不改任何判据** | **值得做**：今晚修的重叠之前先兆就是"执行被推迟"，这类读数是我们缺的早期信号 |
| **B3** | 不同数据类型两张保留曲线（标准统计 7/30/365 vs 自定义指标 3/14/180） | core-database-settings-sw1817（抽查） | §26 的 5m/1h/1d 三档 + 180 天硬上限 | **只借"分表"这个思路**，**不动 180 天硬上限**（AGENTS 明令） |
| **B4** | 消失对象的生命周期（`Stale Interface Retention 7 days`） | core-database-settings-sw1817 | `switch_ports` 行在端口从设备消失后何时清 | **可讨论**：当前我们没有这条规则，端口行会一直留着；改属数据模型，须先出方案 |
| **B5** | 容量对外量纲用"约当元素数"（~12k/默认频率、48k/服务器、1M/实例） | scalability guidelines（抽查整表） | 向导页补一行读数 | **可借作沟通量纲**；**判据仍是 `Load(P)` 工时比**，不许反客为主（AGENTS 禁口径混用） |
| **B6** | 过载时自动拉长轮询间隔 | scalability guidelines（抽查） | — | **不取**：我们的轮次参与判定（`miss_rounds`、离线阈值、可用性分母），自动退避会改变判定结果；§10.1 撤销跨轮熔断的理由在此同样成立 |
| **B7** | 每类数据各自独立定时器（状态/统计/拓扑/重发现） | sw1826 / sw1829 | §4.3.9 的轮内档位 | **不取**（我们的"一轮同源"是跨列比对的前提）；**取它的分频论证** |
| **B8** | 引擎与节点的人工分配 + 每引擎 Assigned Objects 计数；Adaptive Scale=加资源 | sw236 / sw1718 / hco_2025-4 | §2.5 副本数人工确认 | **只借语义**：容量不足先加资源，不自动搬、不自动扩缩 |
| **B9** | agent-based 采集卸载负载 | core-agent-requirements（原文说**方法相同**） | — | **不取**，且它否证了"上 agent 能省 poller"这个常见误解 |
| **B10** | **walk 防"游标不前进"**：见到重复 OID 立即停手并单独报原因 | Q5 §9.3 `GetSubTree` 用 `HashSet` 记已见 OID，重复即停并记 "stopped reading to prevent cycles"（逆向留档） | `snmp_walk.py:walk_column()` 现在只靠 `row_cap=20000` 兜（文档注释里"设备在绕圈"就是这么写的） | **推荐做**（两行 + 一条离线夹具用例）：绕圈的设备要发满 ~312 包（每包上限 15 秒）才被 `stop_reason="row_cap"` 判掉，实际先被 `COLLECT_TIMEOUT_SEC=60` 杀掉（该值 2026-10-16 由 30 上调，A4′ 拍板），**症状是"这台超时"而不是"这台在绕圈"**——把可诊断性白送掉了。不碰判定路径 |
| **B11** | **接口计数器的两种"变小"要分开处置**：回绕 vs 重启 | Q4 §6.2 `current<prev` → **丢弃本样本并触发一次快速补采**（`JobNow`，`Tag="NPM.ROLLOVER"`），只有 `CounterRollover==Compute` 才按 `current+(MAX−prev)` 计；Q4 §6.3 `LastBoot` 写入守卫 `ABS(DATEDIFF(s, LastBoot, @)) > 60` 防时钟漂移误报重启（逆向留档） | §28.4 前置 2（`ifInOctets` 增量作闲置增强判据）——**我们现在一个接口计数器都不采** | **今天不落代码**，但是**那条列的设计前置**：加列那天不照这两条写，「流量增量≈0」会把一次设备重启读成"这个口断了"，而闲置层的主判据（链路历史）也会跟着错 |
| **B12** | **采集侧读数按"病型"分桶**，尤其把 **Missing OID 与超时分开计** | Q5 §3.9 PerfCounters 七个计数器：`QueryCount / PerSecond / RetriedCount / ErrorCount / MissingOidCount / TimeoutCount / AvgQueryExecutionTime`；错误用字段携带不外抛（逆向留档） | `task_runs.message` 现在只有 `per_switch_sec` 与 success/failure 计数 | **推荐做**（B2 的具体化，成本约一天）：`walk_column` 的 `report` 里 `requests` / `stop_reason` / `error` 原文**都已经有了**，缺的只是**按原因分桶落库**。这一条直接治我们反复踩的「慢台整轮作废 vs 设备不支持这根 OID」分不清——§4.3.3 第九条那次就是靠人工读 error 原文定性的 |
| **B13** | **人工置定的值用列级守卫保住，不被轮询覆盖** | Q4 §6.3 `Status → CASE WHEN CustomStatus=0 THEN @ ELSE 原值 END`（逆向留档） | §26.4 人工停采 `switches.collect_paused` | **只作形态参照，暂不做**：我们现在是**整台停采**（更保守、更好解释）；将来若出现"只锁某一列、其余照采"的需求，照这个写法，而不是再开一个整台开关 |
| **B14** | **接口重映射（ifIndex 变了）是一类独立事件**，与"新增/删除/消失/重现"并列 | Q1 EventTypes 16/17 Added/Deleted、**18 Remapped**、23/24 Disappeared/Reappeared（逆向留档） | 我们只有 `switch_ports` 行的增删；`port_ifindex` 是绑定与阻断的定位键（AGENTS 明令），**却没有"这一行的 ifIndex 变了"的任何记录** | **本轮价值最高的一条，属安全侧**：ifIndex 漂移 + 我们按 ifIndex 定位 = **把 `shutdown` 错落到另一个口上**。建议进 §5.6 / §28 的前置讨论（读时比对 `ifName↔ifIndex` 是否变了，变了就不下发并显式报错）——**先出方案再动代码** |
| **B15** | 单 socket + requestID 多路复用的协议栈（全进程一个 SNMPManager、一张 65536 在途表） | Q5 §3.1/§3.4/§9.1（逆向留档） | 我们每列建拆一个 PySNMP `SnmpEngine`（`finally` 里有 `close_dispatcher()`，**不泄漏 fd**）；一轮约 77 台 × 4~6 列 ≈ 300+ 次 socket 建拆 | **不取**：轮长由设备 agent 的每包响应决定（AGENTS 已记"不许按表大小外推耗时"），建拆开销**不是已证实的瓶颈**；要改先要有实测证据，否则是拿架构去赌 |
| **B16** | **排程形态二选一**：固定节拍 tick（每 `P` 投一轮）vs **锚在上一次结束**（`LastRunTime + Interval`，逐实体 `NextPoll`） | Q3 §5.1 `ScheduledTask.GetNextRunTime()` / Q1 `Interfaces.NextPoll`（逆向留档） | `celery_app.beat_schedule()` 的 `P` 节奏；11-03 验收实测到「间隔被钉在 `2×P`、本机利用率 75%」 | **已拍板并落地（2026-11-03，用户触发重开）**：取 anchored 的**跑完即投**、但加 **`P` 下限**——下一轮 = 上轮**起始** + `max(P, 轮长)`；**间隔恒 ≥ P**，所以 `miss_rounds`、`ceil(MAC_AGING_SEC/P)+1`、`window/P` **全不用重算**（原来担心的「应有轮次漂移」被下限消掉）。实现：`collect_schedule.py`（`due`/`urge`/`inflight` 三键 + `claim`/`finish` 两条 Lua）、beat 改**固定 10 秒看门狗**、前端两个手工轮降级为**催采**（单入口，轮次锁降级为保险）、`P` 每轮现读（**改 P 不再重启 beat**）、worker 加 `--prefetch-multiplier=1`。**踩过的坑记在这里**：`inflight` 的 TTL 必须等于轮次租约——60 秒会让长轮的 `finish` token 比对失效、`due` 不更新，锁一放开就立刻重跑，`P` 下限被击穿 |

## 五、是否已回写 V7

**已回写两处**：

1. `V7 §1.6` 的 **SolarWinds NPM / NCM 行**末尾新增 **「2026-11-03 补核『采集是怎么编排的』」** 一块，
   按三选一落列（取 ⑩⑤⑬⑭ 思路 / 只借语义 ⑥②⑦ / 不采用 ④⑨⑪⑫⑮）并逐条带一手原文；
2. 同一张表的 **Celery + Redis 行**补上轮次锁这条线（`redis.lock.Lock` 不引入，只借 redis-py 的
   「Lua 比对 owner + 续租独立定时任务」两条语义，**Celery 本身不提供轮次互斥**）。

`CHANGELOG.md` 记两条登记条目（07:42:45 调研回写、07:57:55 事故与修复）。
本目录留一手页面清单与原文摘录。**B1~B9 全部只是待拍板，未改任何代码。**

**第三轮（同日，逆向留档）也已回写**：本节 §三B 是新增的机制层事实与三处口径复核意见，
B 表补 **B10~B16**；`V7 §1.6` 的 SolarWinds 行末尾追加 **「2026-11-03 第二轮补核（用户提供的一手逆向留档）」** 一块
（含「它没有轮次这个单位」这条改变说法的事实、四条可借、三处不取及其理由、两处它自己内部对不上的地方）。
**同样未动一行代码**；`solarwinds-npm-doc/` 六个原文件由用户提供，**本目录只引用其结论，不复制原文**。

**两处回写过程中踩到的事故单独留档**：写 SolarWinds 行时把整份 V7 拼成了两遍半（工作区 15905 行 vs
HEAD 7915 行），已无损修回并把判据固化成脚本——见 `test/2026-11-03-v7-dedup/`。
同时把 V7 行里草稿残留的悬空编号 **`（B3/B9'，` 改成 `（B3，`**：本表 **B9 已是「agent-based 采集卸载（不取）」**，
「重发现与轮询正交」按正文那句「只记为语义参照」**不新立编号**。

## 附一：调研方法（可复核）

两个后台 agent 分头查「引擎/调度层」与「设备层」，我对**会改变结论的四页做了逐字抽查**：
`core-database-settings-sw1817`（留存三档与 UnDP 曲线、Archive Time、Stale Interface）、
`orion_platform_scalability_engine_guidelines`（自动拉长间隔、整表容量数字、agents 1000、1000 events/秒）、
`core-optimization-polling-engines`（`Polling completion≈100` / `85%` / `Add another polling engine before you reach 100%` / `TopologyCalculationFrequency`）。
agent 转述与原文一致；**唯一被我校正的是容量归属**：`48,000` 是 "per server (stacked NPM)"，
`~12k` 才是"默认频率下每引擎"，不能混写成"单引擎上限 48k"。

## 附：一手页面清单（全部为官方）

sw851 `core-adding-devices-for-monitoring-in-the-web-console-sw851.htm`、
sw1826 `core-polling-intervals-sw1826.htm`、sw1829 `core-polling-statistics-intervals-sw1829.htm`、
sw1487 `core-editing-node-and-interface-properties-sw1487.htm`、
sw1471 `npm-editing-interface-properties-sw1471.htm`、
sw467 `core-solarwinds-orion-agents-sw467.htm`、sw476 `core-agent-requirements-sw476.htm`、
sw551 `core-creating-universal-device-pollers-sw551.htm`、sw548 `core-monitoring-mibs-with-universal-device-pollers-sw548.htm`、
sw1817 `core-database-settings-sw1817.htm`、sw1925 `core-running-database-maintenance-sw1925.htm`、
sw2246 `core-unscheduled-device-polling-and-rediscovery-sw2246.htm`、sw2528 `core-scanning-monitored-objects-sw2528.htm`、
sw2549 `core-snmp-get-type-sw2549.htm`、sw3596 `core-enable-disable-adjust-hwh-monitors-single-nodes-sw3596.htm`、
`core-optimization-intro_checklist.htm`、`core-optimization-orion-elements.htm`、
`core-optimization-polling-engines.htm`、`core-enable-hardware-health-monitoring.htm`、
`core-custom-monitoring.htm`、`core-monitor-volumes.htm`、
`orion_platform_scalability_engine_guidelines.htm`（以上均在 `documentation.solarwinds.com/en/success_center/orionplatform/content/`，
除 npm-editing-interface-properties 在 `…/npm/content/`）。
