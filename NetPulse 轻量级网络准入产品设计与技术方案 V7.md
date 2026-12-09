# NetPulse 轻量级网络准入产品设计与技术方案 V7

> 本文档在冻结的 V6 上改采集与下发的实现来源。V6 已闭合的护栏、结算、容量公式和数据模型继续有效。V7 改两件事：一是交换机 CLI、标准 MIB、任务队列若已有可引用的成熟实现，就引用该实现，不自写协议栈；二是把交换机凭证从「登记时逐台填」改成「档案预设 + 按设备引用」（§7.6），实现来源与取舍见 §1.6。

编号说明：`P0-1~P0-4`/`P1-1~P1-7`（V3 审计）、`V4-P0-x`/`V4-P1-x`/`V4-P2-x`（V4 审计）含义不变且均已闭合。V5 审计使用 `V5-P0-x`/`V5-P1-x`/`V5-P2-x`。V6 使用 `V6-P0-x`/`V6-P1-x`/`V6-P2-x`。已分配到 `V6-P0-4`、`V6-P1-12`、`V6-P2-6`，不要复用，也不要另起一套。V7 不新开审计编号。

---

## 一、 V5 → V6 修订摘要

### 1.1 阻断级问题（V5-P0）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P0-1 | §7.5 对已存在的列 `ADD COLUMN`，DDL 直接执行失败 | 外键先 `DROP CONSTRAINT` 再重建。`is_active` 只在 §7.4 添加一次，§7.5 不得再 `ADD COLUMN`（V6-P0-3） |
| V5-P0-2 | §7.2 标题 20 张实际 21 张且漏 `role_permissions`（实为 22 张）；§1.2 称"补齐全部 DDL"但仅给了 10 张 | 现行 **25** 张，空库只执行 §7.4 的全量 `CREATE`。不再用「未给出 DDL 则沿用 V5」建库 |
| V5-P0-3 | 并发度表只预算 MAC 表轮询，漏掉 V5 自己新增的通道三（每台每轮一次 SSH/SNMP） | K 按 §2.2 分项相加。禁止未推导的常数 `1.2`，也禁止把 CLI 回退写成 `K=2.2`（V6-P0-1） |
| V5-P0-4 | `miss_rounds` 未规定"采集失败不递增"，熔断/超时/队列丢弃同样误判离线 | 仅成功采集后结算，且只动 `current_switch_id` 为本机的行；阈值大于 MAC 老化时间（V6-P0-2） |

### 1.2 高风险问题（V5-P1）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P1-1 | 通道三"天然覆盖所有纳管网段"过度声明 | §4.4 明确纯 L2 接入交换机无 SVI、ARP 表为空，IP 需从有 SVI 的 L3 设备反查 |
| V5-P1-2 | 幂等键按 token 维度唯一，Token 轮换会导致重复写入 | 改为 `(client_id, idem_key)`。`client_id` 取自 Token 所属 `api_clients`，不取自请求体（V6-P1-2） |
| V5-P1-3 | §15.2"按全网规模测"在 PoC 阶段不可执行 | 新增**负载仿真验证**独立项（模拟设备 + 延迟注入），与真机解析验证分离 |
| V5-P1-4 | `isolate_vlan_id` 一列三义 | 拆为 `isolate_vlan_id` + `precheck_status` + `precheck_time` |
| V5-P1-5 | `switches.is_active` 未进 ORM，模型与 DDL 再次漂移 | §7.3 补出完整 `SwitchModel`，并声明"§7.3 为权威模型，§7.4/7.5 DDL 与之一致" |
| V5-P1-6 | 达梦按字节计长，中文字段静默截断 | 现行方案是实例参数 `LENGTH_IN_CHAR=1`（按字符），不是把模型长度乘 3。超长不得假设为静默截断（V6-P1-6） |
| V5-P1-7 | `binding_violation` 事件类型未定义 | §7.3 补出 `detection_events.event_type` 完整枚举 |

### 1.3 中等问题（V5-P2）

| 编号 | V5 的问题 | V6 修订方案 |
|---|---|---|
| V5-P2-1 | 阈值覆盖示例无意义（话机/AP 口本就永不阻断） | 明确 `suspect_cascade` 作用域**仅 `role=user`**；示例改为办公区用户口 |
| V5-P2-2 | "阻断下发 5–15s"未计 per-host 锁 | 阻断等待锁释放。不取消正在运行的 SSH。对外不承诺固定 5–15s（V6-P1-1） |
| V5-P2-3 | 未定义并发写入同一幂等键的竞态 | 只有插入成功的一方执行。冲突且响应未回填时返回 `409`，不把空 body 当作首次结果（V6-P1-2） |
| V5-P2-4 | DM8 分页建议属未落地建议 | 改为 ORM 层限制 offset 深度，深翻页改 keyset 分页 |
| V5-P2-5 | P0 验证 1–2 周跑 6 项偏乐观 | 明确 go/no-go 门槛**仅 §15.1 与 §15.2**，其余可延后 |

### 1.4 初稿审计修订（V6-P0 / V6-P1 / V6-P2）

§1.1–§1.3 是相对 V5 的修订意图。按该初稿再审计后，下列条款改为正文中的写法。冲突时以正文为准。

| 编号 | 问题 | 现行条款 |
|---|---|---|
| V6-P0-1 | `K=1.2` 与分项加总不符；「合并为一次 SSH」与 `K=2.2` 并存；「退回 SNMP」仍沿用 `T=4s` | §2.2、§2.3、§10.2 |
| V6-P0-2 | 每台交换机成功采集都给「表里没有的 MAC」加 `miss_rounds`，多交换机一轮就会把在线终端判离线；该列没有 DDL | §4.5、§7.3、§7.4 |
| V6-P0-3 | §7.4 与 §7.5 各 `ADD COLUMN is_active` 一次，脚本不能整段执行；未给 DDL 的表被写成沿用 V4，从而丢掉 V5 的 `miss_rounds` | §7.2、§7.4、§7.5 |
| V6-P1-1 | 5–15s 建立在 Celery 抢占 Netmiko 之上，运行时做不到；锁没有租约 | §2.4、§10.1 |
| V6-P1-2 | `client_name` 可被同名系统串单，也未规定取自 Token；`in_progress` 会被当成空的首次响应 | §7.3、§8.1、§8.2 |
| V6-P1-3 | 预检拆列时丢掉了「VLAN 存在、上行 trunk 已放行」；过期阈值和策略优先级都没有 | §5.2、§5.5 |
| V6-P1-4 | trunk 改 access 后快照无法还原；解除阻断不要求存在未释放记录；`suspect_cascade` 只置位不清 | §5.4、§5.6、§8.6、§九 |
| V6-P1-5 | 多台 L3 命中同一 MAC、IP-MAC 冲突、SNMP VLAN context 都没有规则 | §4.4、§15.7 |
| V6-P1-6 | 3 倍放大没有进入权威模型；达梦是否按字节计长取决于 `LENGTH_IN_CHAR`；软删除没有进入调度 | §7.5、§10.1、§17.2 |
| V6-P1-7 | 固定 3 轮短于常见 300s MAC 老化，静默终端会抖动 | §4.5 |
| V6-P1-8 | 每小时 12 万次 upsert 被写成 12 万行 | §十四 |
| V6-P2-1 | 超过 200 台「另行评估」，容量表却给出 500 台建议值；20 台与 50 台同 P 同 S，延迟承诺却不同 | §2.3、§10.2 |
| V6-P2-2 | 发现延迟把 `P` 与 `S` 相加 | §2.1 |
| V6-P2-3 | 示例时间戳 `1789012345` 不是文中写的 `2026-09-10T13:12:25Z` | §8.5 |
| V6-P2-4 | `users.role` 与 RBAC 两套权限并存 | §8.1 |
| V6-P2-5 | 幂等记录 7 天后可重放；时间窗内没有 nonce | §8.1、§8.2 |
| V6-P2-6 | 时序图在策略判断前投递阻断，并把 ARP 同时画进 SSH 与 SNMP | §6.1 |

### 1.5 复审修订

§1.4 落盘后再审，下面几条仍会在开启阻断后误动作，或写了规则却没有可执行的数据。

| 编号 | 问题 | 现行条款 |
|---|---|---|
| V6-P0-4 | 单台采集一返回就投递阻断，本轮另一台交换机上的同一 MAC 来不及合并；时序图仍把 `miss_rounds` 画在单台成功分支里 | §4.5、§6.1、§6.2 |
| V6-P1-9 | 锁租约 30 秒，会话仍在跑时锁会过期，第二路 SSH 可以进来；按 IP 哈希到固定队列后，热分片使 `S = N×T×K/W` 不再成立 | §2.4、§3.1、§10.1 |
| V6-P1-10 | 「同一范围只一条启用策略」靠应用层检查，数据库里多个 NULL 互不冲突；把 global 策略「对该端口降级」没有落点 | §5.2、§5.7、§7.3 |
| V6-P1-11 | Trap 的 60 秒最小间隔会把周期轮询推迟，`P=60s` 的承诺不成立；Trap 成功若也对缺席 MAC 加一轮，离线会快于老化时间 | §3.3、§4.5 |
| V6-P1-12 | 「接入 VLAN 的网关」和「上联 trunk」没有可查询的定义；`ip_mac_conflict` 未声明不阻断；CLI 失败仍可能留下未释放的阻断记录 | §4.4、§5.5、§5.6、§6.2、§6.3 |

### 1.6 开源实现复用（V7）

功能点若在下列项目里已有可运行的模块，实现时引用该模块，或按其公开的 MIB 叶名与 CLI 序列改写成 Python。不从零写 SNMP 编解码、SSH 驱动或任务代理。

| 项目 | 许可与现状 | 直接依赖 | 只借用语义，不拷贝源码 |
|---|---|---|---|
| PySNMP（lextudio） | 库，锁定版本后依赖 | SNMP GET/WALK、Trap 接收 | — |
| Netmiko | 库，锁定版本后依赖 | `ConnectHandler`、`device_type`、分页与配置视图 | 不调用 `save_config()` |
| Celery + Redis | 库，锁定版本后依赖 | `collect` / `enforce` 队列、beat | 不用 `revoke` 去拆正在跑的 SSH。**锁这一层只借 redis-py 的两条语义**（读的是仓库锁定的 `redis==6.4.0`：`lock.py:287 extend()` / `:319 reacquire()` 都要求「本地记着自己拿到的那个 token」，比对失败抛 `exceptions.py:91 LockNotOwnedError`）：① 续租**必须**用「自己拿到锁时那一个 owner」比对、不现读 Redis；② 要能**区分「锁丢了」与「Redis 断了」**——前者停手，后者继续试（一次抖动就把续租线程停掉，等于亲手把长租约变成本轮余下时间没有互斥）。**不引入 `redis.lock.Lock` 作实现**：本仓库的锁是自研两层结构（进程内 + `RedisHostLock` + `RoundLock`，裸 `SET NX EX` + 三条 Lua），换成 redis-py 会丢掉 §2.4 第 4 条的 `renew_failed()`「续租失败就停止写设备」，还会出现两套 owner 真相；且 redis-py 的形状是**抛异常**，本仓库是**记状态由调用方查**——同一进程里两套锁对续租失败的反应必须一致。**Celery 本身不提供轮次互斥**（§2.5 的 autoscale / 预取量都不管这件事），这一层只能自写，已留痕。 |

> **Celery 的自动伸缩（2026-10-16 逐行核锁定版 5.6.3 源码，`worker/autoscale.py` 与 `bin/worker.py`）**：
> **它的信号是队列长度，不是任务耗时**——`Autoscaler.qty` 就是 `len(state.reserved_requests)`
> （已取走、未完成的任务数）。**所以 Celery 没有「按耗时分位数推算副本数」的机制**，
> §2.5 的 `S ≤ P` 约束与相应口径**是本方案自写**。可借两条：
>
> ① **缩容被抑制**（→ §2.5.2 第 5 条的下调门槛）：`scale_down()` 要
> `monotonic() - self._last_scale_up > self.keepalive` 才动手，
> `AUTOSCALE_KEEPALIVE` 默认 **30 秒**；构造时直接
> `assert self.keepalive, 'cannot scale down too fast.'`；
> `_shrink()` 抛 `ValueError: all processes busy` 时也不缩。
> **「不要刚扩就缩」是 Celery 自己的立场，不是本方案发明的。**
> ② **缩容时同步压 prefetch**：`update(max=…)` 里调 `_update_consumer_prefetch_count()`，
> 而 prefetch 上限是 `self.pool.num_processes * self.prefetch_multiplier`。
>
> **⚠ 不得照抄 `--autoscale` 的 help 文本**：`Autoscale.name` 写的是
> `"<min workers>, <max workers>"`，但 `convert()` 实际是
> `tuple(reversed(sorted(map(int, value))))`——**两个数会被排序归一化，输入顺序无关**，
> 返回的是 `(max, min)`。**help 里的顺序与实现相反**，照抄会理解错。
| Netdisco 与 `SNMP::Info` | Netdisco 为 BSD-3-Clause；`SNMP::Info` 为可商用的 BSD 风格许可 | 不把 Perl 进程嵌进运行时 | MAC、ARP、LLDP、ifIndex 的叶名与方法语义。**Trap：确认不存在于公开仓库（2026-10-14 核）**——`netdisco/netdisco` master 全树 1080 条路径无 trap 文件，`commits?path=bin/netdisco-trapd` 返回**空数组**（该路径从未存在），`netdisco-legacy` 的 `bin/` 下也无 trapd。**该组件只存在于已下线的 SourceForge / Google Code 时代，正式记为"不可考"，V7 不得引用它的做法。** Netdisco 1.3.3 的 README 原文可作反证：*"Netdisco gets all its data, including topology information, with SNMP polls and DNS queries. It does not use CLI access"*。**轮询口径（2026-10-22 核官方 wiki `Configuration` 页的 `schedule` 默认值）**：`discoverall: '5 7 * * *'`（设备发现/拓扑**每天一次**）、`arpwalk: min 20`（**每 20 分钟**）、`macwalk: min 50`（**每 50 分钟**）、`nbtwalk: '0 8,13,21 * * *'`、`expire: '30 23 * * *'`。**可借的是它的「同一台设备、不同数据类别、不同周期」这个结构**，不借它的绝对数值——Netdisco 是发现/资产工具（MAC 50 分钟一轮），本方案是准入产品（MAC 必须分钟级），**照抄 50 分钟会让准入失效**。另有一条同源的做法可借：`discover_min_age` / `macsuck_min_age` / `arpnip_min_age` 三个设置都是 *"Sets the minimum amount of time in seconds which must elapse between any two XXX jobs for a device"*——**「每台设备的最小采集间隔」**这个闸门形态，本方案 §4.3.9 的 `side_tiers_done` 与它是同一思路。**设备序列号（2026-10-22 核 `SNMP::Info::Entity` 一手源码）**：`entity_derived_serial()` 的判据是「**无父（`entPhysicalContainedIn` 为空/0）或 `entPhysicalClass` 为 chassis**」——并集，命中行的 `entPhysicalSerialNum` 非空即用；都取不到才回退到 `entPhysicalDescr` 正则抠 `serial#: xxx` 形态。本方案**取它的判据语义、不取 descr 正则回退**：现场华为三台的 descr 实测是 `HUAWEI S5720 Routing Switch` 形态，没有 `serial#:` 字样，这条回退在本现场永远不命中；判据还收紧为「`class=chassis(3)` **且** `contained_in=0`」的交集（比它的并集保守），见 §4.3.1。**descr 正则回退还有一条现场反证（2026-10-22）**：S2700 / V100R006 三台上 `entPhysicalDescr` 列 walk **三轮全超时**（同表另三列全通），正则连数据源都拿不到——「取判据语义、不取 descr 回退」从取舍变成了唯一可行。**另有一条供设备状态看板（§二十六）的形态（2026-10-29 补）**：它的设备页把**每一类作业最后一次成功的时间并列显示**（`Latest Discover` / `Latest Arpnip` / `Latest Macsuck`），而不是笼统给一个「这台设备状态正常」。**可借的正是这一点：新鲜度要按数据源各自算**。本方案因此把「采样过期」挂在 `observed_at`（这一轮探测）与 `last_collect_time`（完整采集成功）**两个**时间戳上，判据分别给出（§26.3），不合成一个「在线」布尔。**2026-11-02 为闲置端口巡检（§二十八）补核 Port Control 三条护栏（一手：官方 wiki `Configuration` / `Job Actions` / `Expiry`）**：它能 `portcontrol -e up\|down`、改 VLAN、改 PoE `power -e on\|off`，**但动作要权限、要理由，且有三条默认拒绝**——`portctl_uplinks`（**default false**，"Set to true to allow Netdisco to be able to disable Uplinks"，它的上联启发式包含 *"ports with multiple MAC addresses connected"*）、`portctl_nophones` / `portctl_nowaps`（话机与 AP 口**不许关、PoE 不许动**）、`portctl_by_role` / `portctl_no` / `portctl_only`（按人/按网络限制可操作面）。**另有一条正面反证，直接决定 §28.2 第 2 条**：`node_freshness` 原文是 *"how long a node is assumed to still be on a **vacant port** when it's no longer in the network device (switch) tables"*——**它明确把「MAC 从 FDB 消失」与「端口空了」当两件事**，并为此专门留宽限期。取：**MAC 数只作否决项**、**上联/话机/AP 三类默认拒绝**；不取：它的下发通道与 Perl 实现 **syslog 事件源核查（2026-11-04）：也无 syslog 接收**，trap 接收至今列在官方 wishlist 未实现（与本行 2026-10-14 那次 trap 核查同口径），见 §22.7.1 ⑧。 |
| netdisco-mibs | 仓库供 Netdisco 以外使用；厂商 MIB 正文仍归厂商 | 只带 PoC 证明需要的 MIB 文件，保留原文版权头 | 不把整库打进镜像。**`huawei/huawei-l2mam-mib.mib` 就是解华为 FDB 索引布局的依据，见 §4.3.1** |
| PacketFence | GPL-2.0。拷贝 `lib/pf/Switch/*.pm` 会使衍生代码承担 GPL 义务 | 不作为 Python 进程的依赖，不把 `.pm` 放进本仓库 | `_getMacAtIfIndex`、`normalizeTrap`、`_setVlan` 的行为，用 Python 重写。**Trap 相关两条必须记（2026-10-14 逐行核 `lib/pf/Switch.pm` devel，143,589 字符）**：① **它完全没有向交换机下发 Trap 发送侧配置的能力**——全文件只 `use Net::IP` 与 `Net::SNMP`，无 `Net::SSH`、无 Netmiko、无 `sendCommand`，grep `snmp-server host` 零命中；写操作只有 SNMP SET（`ifAdminStatus`、`ifLinkUpDownTrapEnable` = `1.3.6.1.2.1.31.1.1.14`）与 RADIUS。**交换机侧的 trap 目的地是管理员照 `docs/network/networkdevice/*.asciidoc` 手工粘的**。它也没有"per-switch trap 目的地址"这个概念：目的地是**全局单例**（`lib/pf/services/manager/snmptrapd.pm` 的 `getManagementIp()` 拼出 `<管理IP>:162`，端口写死），**只有凭据是 per-switch**——`generateConfig()` 逐台取值后聚合去重，v3 写成 `createUser -e <engineID> <user> <authProto> <authPwd> <privProto> <privPwd>`，v1/v2c 写成 `authCommunity`。② **它与本方案在「Trap 是不是判定依据」上完全相反**：`handleUpTrap` 收到 linkUp 后同步反复调 `_getMacAtIfIndex()` 抓 MAC（最多 `macSearchesMaxNb` 次、合计 120 秒）再判违规——Trap 就是它的采集入口本身。本方案"Trap 只唤醒、判定一律建立在表上"**明确不采用**它的这一条。它的限流做法（`trap.<switchId>.<ifIndex>` 60 秒窗口，配置项 `trap_limit`）可借，见 §3.3 **syslog / trap 事件源核查（2026-11-04）**：trap 链路仍在（`packetfence-snmptrapd` + `pf::task::pfsnmp`）——MAC trap → 更新 locationlog 与 VLAN 分配，linkUp trap → **当场对该口做一次 SNMP 读**，**「trap 只当信号、SNMP 读作校验」正是我们想要的形态**；但该链路按机型驱动，**Huawei 机型文档通篇零 trap**。syslog 侧只有 IDS/ISE 类 parser，用于用户识别与安全事件，**不驱动采集**。见 §22.7.1 ⑧。 |
| FreeNAC | 2009 年起维护模式，面向思科 VMPS | 不依赖、不拷贝 | 不采用。发现与 VLAN 改写已由 Netdisco / PacketFence 覆盖 |
| **FreeRADIUS** | **服务器 GPL-2.0-or-later，客户端库 BSD，`libradius` LGPL-2.1**（2026-10-26 核 freeradius.org 组件说明、OIN Linux System Definition、Wikipedia 三处一致） | **不作依赖、不拷源码**，与 PacketFence / ntopng / LibreNMS 同样处理（GPL 边界） | **本行 2026-10-26 补入**——它是「802.1X / MAB 引入可行性」评估时发现的表内缺口：表内原有项目里只有 PacketFence 涉及 RADIUS，而它是 GPL-2.0、不能作依赖。**只借语义**：RADIUS Accounting 的 `Start` / `Stop` / `Interim-Update` 状态机，以及 `Calling-Station-Id`(31，MAC) / `NAS-Port-Id`(87，端口名) / `Framed-IP-Address`(8) / `Acct-Terminate-Cause`(49) 四个属性的用法，依据 RFC 2866 与 RFC 3580。**不借它的服务器、策略语言与数据库 schema**：本方案 §22.3 定案不用 RADIUS 作判决器，只需要一个 UDP 1813 的 Accounting 接收端，报文格式简单、自写即可，不进依赖树。**注意它恰恰是判决型 NAC 的 RADIUS 实现**（认证结果决定能否接入），与本方案 L1 的「只当事件源、不当判决器」方向相反，见 §二十二 |
| ntc-templates（TextFSM） | Apache-2.0，锁定版本后依赖 | 只解析华为 VRP 的 CLI 回退文本 | 不用于华为以外的设备，也不用于海康摄像头 |
| Oxidized | Apache-2.0，Ruby 进程 | 不嵌进运行时。§2.5 已引用它的工时算法 | 凭证预设的**分层优先级**：全局 `vars:` → model/group `vars` → 每节点 `vars_map`，后者由 source 的一列映射而来；source 文件可用 GPG 加密（`gpg: true`）。见 §7.6。**注意该优先级是 5 级不是 3 级**（`docs/Configuration.md` 原文的 *least to most important* 列表含 "model specific options in groups"，同一个模型在不同组里可以有不同 vars）。**轮询口径（2026-10-22 核 `docs/Configuration.md` 原文）**：`interval: 3600`（**配置备份每小时一次**）、`timeout: 20`（单次操作上限）、`timelimit: 300`（整趟抓取 5 分钟上限）、`threads: 30`、`use_max_threads: false`（**线程数按 interval 自动选，不超过上限**）。另有一条与本方案 §4.3.9 同向的做法：`output_store_mode: on_significant` —— *"only to store the configuration when significant changes occurred"*，**内容没变就不落一份**。**可借的是「配置类数据低频 + 没变不存」这个结构**，不借它的绝对数值（本方案的配置备份是人工触发的 SSH 只读，本就不进 beat）。**Trap：上游没有，2026-10-14 四路核验**——`docs/Inputs.md` 只列 SSH/SCP/FTP/telnet/http/tftp/exec 且零处提 snmp；`git commits --path lib/oxidized/input/snmp.rb`（及 `snmp.rb`、`snmptrap.rb`）**均返回 0 条，这三个文件在 ytti/oxidized 历史上从未存在过**；`oxidized.gemspec` 的依赖里**连 SNMP 库都没有**。**所以"V7 借 Oxidized 接 trap"是错的，不得这样写。** 它只读不写（gemspec 自述 *"software to fetch configuration from network devices and store them"*），配置设备是它照顾不到的场景 **★「只读不写」不等于「没有事件源」（2026-11-04 逐字读到源码）**：仓库 `extra/syslog.rb` 监听 UDP 514，按 OS 匹配配置变更行（`%SYS-5-CONFIG_I` / `UI_COMMIT:` 等）后调 `RestClient.next` **把该节点提到下一次抓取**——**开源生态里「syslog → 单台即时抓取」的同型先例**（示例件、opt-in，语义是配置备份不是准入，Apache-2.0 只借语义）。该文件注释同时印证 **514 需要 `cap_net_bind_service`**，华为侧可用 `info-center loghost <ip> port <1-65535>` 绕开特权端口。见 §22.7.1 ⑤⑧。 |
| NetBox | Apache-2.0，Django 应用 | 不作依赖，本方案不用它的 ORM 或插件体系 | **反面参照**：核心不存设备凭证，`netbox.netbox.netbox_device` 模块没有任何用户名/口令参数，凭证要靠 `netbox-plugin-ansible` 之类的插件或外部 inventory。因此不能照它做成「设备上不带凭证」。**序列号判据是正面参照（2026-10-22 核官方文档 snmp_discovery 的 Device serial 章节）**：取序列号**只认 chassis 行**，部件（module / port）行上的 serial **一律不选**——部件的号（光模块、板卡）被选成整机号，等于把一个不存在的身份写进台账；chassis 行读不到就**留空不猜**。本方案照此实现（§4.3.1 的 `parse_entity_serial`），并把「留空」细化为「**保持原值不覆盖**」，与 model / firmware 并成同一条纪律。**现场反例（2026-10-22，S2700 / V100R006 三台）**：chassis 行 serial 恒空、整机 ESN 在唯一 module 行——按「留空」这三台会放弃真实 ESN，本方案增设**唯一非空 module 回退**（≥2 个 module 仍留空；`display elabel` 的 `[Main_Board] BarCode` 与 module 行逐字相同作证据）。**该回退 NetBox 没有，是自写扩展**，边界与风险见 §4.3.1。**2026-10-28 补**：① 机柜立面自 v2.7 起**由服务端渲染 SVG**（`/api/dcim/racks/{id}/elevation/?render=svg`），官方发布说明原文称被替换掉的 HTML+CSS 方式「cumbersome and had several shortcomings」，动机之一是让用户能拿去做自己的工具；② `FrontPortTemplate` / `RearPortTemplate` 是**设备类型上的端口模板**，实例化时展开成 Front/RearPort。端口面板（§二十五）只借「先有座位表、再叠实时状态」的语义，**首版仍用 DOM 网格**，但布局做成数据契约以便将来加 SVG 渲染器（理由见 §25.4）。**2026-11-02 为闲置端口巡检（§二十八）再补一条官方口径**：Introduction 原文写 NetBox 表示的是网络的 **desired state** 而非 operational state，因此 *"**automated import of live network state is strongly discouraged**"*，并说 NetBox 的用处是 *"populating monitoring and provisioning systems with the data they need"*；`Interface.enabled` 的定义是 *"If not selected, this interface will be treated as disabled/inoperative."*，是**人工勾选的意图标记**。**→ 取的是那条边界**：实时状态与「应该关哪些口」分属两个系统，NetBox 明确不接实时数据、也不做动作，所以**闲置判据不能指望任何 CMDB 提供**，必须由采集侧自己算（§28.4 前置 1） |
| ntopng | GPL-3.0。**不作依赖、不拷贝源码**，与 PacketFence 同样处理 | — | 每台设备各自保存一份 SNMP 读/写 community 与 v3 九字段，另有 Preferences 里的默认 community 用于预填；CSV/JSON 按固定列序批量导入。批量登记的列序可参照；「逐台各存一份」不采用，见 §7.6。**Trap：无采集能力**——`ntop/ntopng` 的 issue #2903「Add the ability to collect SNMP traps」至今**未实现**，官方文档只有 SNMP 轮询。**轮询口径（2026-10-22 核）**：**ntopng 本体没有可借的「按类别分频率的 SNMP 采集」口径**——它的 SNMP 设备采集由**外部 `snmp_collector` 进程**承担（ntopng 仓库 5673 个文件里 `poll` 只命中两个无关文件，没有 Poller 源码），ntopng 自己的 pollers 是 **host / flow 层面**的，与设备侧 SNMP 表无关。**所以本条不借**，§4.3.9 的分档结构借的是 Netdisco 与 SolarWinds（见那两行） **syslog 核查（2026-11-04）**：有 `syslog://` 接收接口与逐源 Lua「Syslog Checks」，但只产告警与富化流量数据，**不改端口状态**（端口状态仍来自 SNMP 轮询 / 流）；无 trap 接收。见 §22.7.1 ⑧。 |
| LibreNMS | GPL-3.0。**不作依赖、不拷贝源码**，与 PacketFence 同样处理 | — | `devices.features` 一列存设备已启用的软件特性，由 OS discovery **一次性写入**，不是每轮重算；discovery YAML 用 `sysObjectID` / `sysDescr` 匹配到 OS 模板后写入 `features`、`version`、`hardware`、`serial`。「能力探测结论落库、采集路径按该列分叉」这个做法**采用**，见 §4.3.1 的 `mac_source`（`unknown` / `snmp` / `snmp_l2mam` / `cli` 四级，探测一次写 `devices.features` 式的单列，K_i 只看派生位 `mac_via_snmp`）。不采用它的轮询框架与告警体系。**Trap 四条（2026-10-14 核 `LibreNMS/Snmptrap/` 与 `doc/Extensions/SNMP-Trap-Handler.md`）**：① **poll 与 trap 是两条独立链路，trap 不触发 poll**——`Dispatcher::handle()` 里只有 `Eventlog::log()` 与 `AlertRules`，无任何 poll/discover 调度；`lnms device:discover` 与 `lnms device:poll` 是两个独立 Job。**这条正面印证本方案 §3.3 第 2 条与 §4.5。** ② **它不管 SNMPv3 的 trap 凭据**——官方文档通篇只给 v2c 的 `authCommunity log,execute,net COMMUNITYSTRING`，`doc/Support/SNMP-Configuration-Examples.md` 的 v3 内容全是设备侧；架构上它读的是 snmptrapd 已解密完的**文本输出**（`Trap.php` 从 `"[UDP: [1.2.3.4]:162]"` 文本正则取源 IP），**engineID discovery 与 USM 解密全在 snmptrapd 进程里**。故**没有可借用的 v3 凭据管理实现**，§21.6 的 v3 接收端配置另按 net-snmp 官方写法，见 §15.10。③ **MIB 自检**（见 §3.2）。④ 告警聚合：一分钟内 N 条合并成 1 条并带计数，可借作 §3.3 的抑制。**⑤ 容量判据可借（2026-10-16 核官方 Dispatcher 文档 `Optimization / Worker Count`）**：**"Keep Consumed Worker Seconds below Maximum Worker Seconds. If the two values are close and Devices Pending is 0, the poller is well tuned."** ——**它是「已消耗工时 / 可用工时」的比值加上积压量，不是耗时的某个分位数**；而 workers 数本身是**固定值**（`LibreNMS/service.py` 的 `poller = PollerConfig(24, 300)`，`lnms config:set service_poller_workers 24`），官方文档明说"This value is not always optimal … Increase and decrease the number until you find the optimal value."** **这一条正面支持 §2.5 保留 P95、不换成均值**——业界同类的容量判据也不靠分位数，而靠工时比值与积压。**⑥ 设备列表的「状态 + 持续时长」两列（2026-10-29 补，供 §二十六）**：`/devices` 页有 **Status**（三态 Up / Down / Disabled）与 **Up/Down Time**——后者是**本段状态已经持续多久**，不是可用性百分比；判活由轮询结果给，ping（fping）与 SNMP 任一恢复即回 Up，SNMP 单独失败只进 polling 告警而不改 Status。**本方案取「状态 + 持续时长」这对列形（§26.7），但判活主信号与它相反**（SNMP 为主、ICMP 为辅）——理由同 SolarWinds 行：准入产品的采集失败必须可见，不能被 ping 通掩盖。**Disabled 这一态的形态可取**：停用的设备留在列表里但灰掉、不参与统计，本方案的「人工停采」（§26.4）照此做，而不是把它从列表里删掉（删掉等于「这台设备不存在」这个假结论）。**⑦ 告警外发传输的配置面（2026-10-30 核 `LibreNMS/Alert/Transport/Api.php` 源码，供 §二十七）**：通用 HTTP 传输的配置键是 `api-method`（`GET` / `POST` / `PUT`，另有 `api-as-form` 把载荷改成表单）、`api-url`、`api-body`（走它自己的 `SimpleTemplate::parse`，可插告警数据变量）、`api-headers` / `api-options`（逐行 `key=value`，同样支持变量）、`api-auth-username` / `api-auth-password`（落到 HTTP **Basic auth**）。传输层**不做重试**——非 2xx 直接抛 `AlertTransportDeliveryException`，重试与抑制在传输类之外。本方案**只取「method + url + headers + basic auth」这四个配置面**，不取 `api-body` 的模板变量（那是它自己的模板 DSL，见 §27.1）** **syslog 复核到源码级（2026-11-04，本行上述结构成立）**，关键补充：**它的 syslog 只入库展示 + 定时评估告警规则，不触发重轮询**；trap 侧 `Dispatcher` 收 linkDown 直写端口 `ifOperStatus` 并现跑 `AlertRules`，**也不调 poller**，Handlers 目录里没有 newMacAddress 一类。**「能收」与「拿去驱动采集」是两件事，本行借的是前者、后者业界没有现成参照。** 见 §22.7.1 ⑧。 |
| SolarWinds NPM / NCM | **商业产品**，按节点数许可。NPM 只读监控，**NCM 是独立付费产品**才有配置下发能力 | 不作依赖 | 2026-10-14 查 `documentation.solarwinds.com` 一手文档。**可借七条**：① **Trap 不进状态模型**——节点状态 = ICMP ping 失败后 **fast-poll 120 秒**，子对象状态 *"polled via SNMP"*，持续轮询错误 10 分钟转 Critical 且 *"When polling succeeds again, the node status resets"*；合法状态值 8 个里**没有一个来自 trap**。② **轮询默认值**：节点/接口/卷状态 **120 秒**、重发现 30 分钟、节点统计 10 分钟、接口统计 9 分钟（**状态层与本方案 60–90 秒同量级，NPM 反而更慢**；"NPM 重度依赖 trap"在状态判定上不成立）。③ **默认不保存启动配置**——NCM 的 `Write config to NVRAM after upload/execute` 是 per-operation 勾选项，默认不勾，且官方社区明确自动保存会毁掉 reboot 恢复路径（见 §21.6）。④ **防自激环**（见 §3.3 第 5 条）。⑤ 批量只提供"勾选节点 → Execute Script 敲 CLI"这一种形态，并发是**全局值** `Simultaneous Downloads/Uploads = 25` 而非 per-job。**⑥ 节点状态的主信号是 ICMP，不是 SNMP**（2026-10-29 按同一批文档口径复核，用于设备状态看板 §二十六）：NPM 判节点 Down 的入口是 ping 失败 → **fast-poll 120 秒**；接口/卷等子对象才是 *"polled via SNMP"*；SNMP 持续轮询错误 10 分钟才转 Critical。**本方案与它方向相反**：主判据是 SNMP（准入产品的每一轮本来就必须拿到表，SNMP 通不通直接决定这一轮有没有数据），ICMP 只作**第二通道**，用途是区分「设备关机/断网」与「SNMP 不可达/凭证错」——**ICMP 只允许把状态往「更保守」的方向修，不许单独判离线**（§26.3）。不采用它的「ping 失败即 Down」：现场有交换机禁 ICMP 但 SNMP 正常，照抄会把一整类健康设备画成红的。**⑦ 节点详情（Node Details）的四件套**：状态方块 + **可用性百分比** + Response Time / Packet Loss 曲线 + 最近事件。设备状态看板的列与曲线照这个形态裁剪（§26.7），**不搬它的 8 个状态枚举**——那是 NPM 自己的对象模型，搬过来只会多出没人能解释的状态名。**⑧ 告警动作的形态（2026-10-30 核官方 `core-using-get-or-post-url-functions-sw1058.htm`，供 §二十七）**：HTTP 动作是**挂在告警动作上的一种 Action**，分 **Trigger Actions**（告警触发时）与 **Reset Actions**（告警恢复时）两处分别配置，不是「一个通知模板配一次」；字段是 URL、`GET`/`POST`、Body、**ContentType**、**Authentication（None / Basic / NTLM，2020.2 起）**，配置页上有 **Simulate（测试）按钮**——**试发一次不改变已保存的动作配置**。本方案取两条：① 「进入异常」与「回到正常」是**两类事件、分别成条**（§27.3），不做成一条「当前状态」的推送，否则接收方还得自己算差分；② **测试端点不落库**（`POST /api/v1/alert-channels/{id}/test`，§27.6），测的是库里那一份配置，请求体只允许覆盖收件地址之外的展示字段。**不取** NTLM（现场 Webhook 接收端是内网自制服务，Basic + HMAC 足够，NTLM 只会多一条要维护的握手路径）**。**2026-11-02 为闲置端口巡检（§二十八）补核 Compliance 与批量下发（一手：官方 `orion-sdk-ug` / `swisstimelines` / `l-QL-305` / `logging-and-troubleshooting`）**：① **Compliance 是设备级、不是接口级**——`Node` / `Interface Count` / `Command Response` 三类检查，**没有「按接口逐条评估」的形态**；② **没有 unused-port 现成模板**（官方搜索命中的 "shutdown" 全是日志噪声）；③ **规则命中不自动整改**——官方原文 *"When a rule is violated, Orion NCM **marks** the non-compliance"*，修复要人点 *"Run Remediation Actions"* 或排一个 Job；④ **`Save Config` 是显式动作**（与 §21.6 已定口径同向）；⑤ 官方另有一个**一次性批量任务** *"Close Unused Ports on Switches"*（Quick Job，人工发起）。**取：批量、人工发起、不自动、不保存这个形态**——与本方案 §5.6 / §21.6 完全同向；**不取**它的「设备级 Compliance」当作接口级巡检的替代。**2026-11-02 第二轮补核（今日全量抓取 NCM 文档 174 页并全文检索，一手页面见 `test/2026-11-02-idle-port-patrol/`）**，三条改变了本节口径的事实：**① 合规引擎评估的是「设备配置文本」，不是接口对象**——*"Each rule defines a search string that either must or must not be present in a configuration."*，条件表达式只有字符串/正则（.NET RegEx）、AND/OR 多行、found/not found、限定 config block，**不能引用接口 oper/admin 状态与 MAC 数**（那些属 Inventory/SWIS 的 `NCM.Interfaces.AdminStatus` / `OperStatus` / `LastChange` / `MACAddress`、`NCM.MacForwarding`，**与合规引擎不通**）。它的文档举例的违规配置行恰恰是 `Gi1/0/1  admin down  down`——**即「按配置文本里写着的 admin down 判闲置」，不是按链路实时状态**。**② 「unused ports」/「shutdown unused interfaces」/「intended state」在 174 页官方文档中 0 命中**；合规结果是**缓存在库里**（默认每天 23:55 刷新），**不是实时判定**——这条直接支持 §28.3「巡检每日一次、只出报表」的频度。**③ 判定与下发是两个解耦的 job 类型，且干跑/预览/审批是三样独立东西**：`Generate a Policy Report` 只算违规并缓存，`Execute Command Script` / `Upload Changes` 才动设备；规则级有 **`Test Rule Against Selected Config`**（拿一份已下载配置干跑，不碰设备），模板执行前可 **`Show Commands in New Window`**（渲染命令预览）；审批是**一个独立、默认关闭、可开关的系统**（开启后 *"prevents the system from executing device uploads until an NCM administrator has approved the scheduled job"*，支持 one/two-level 并走 email）；规则的 remediation script **`Automatically execute this script` 是勾选才生效**，文档专门配一句警告 *"Be sure to test the script thoroughly before you choose to execute it automatically"*；保存措辞是 per-operation 的 **"Write config to NVRAM after execute"** 勾选（与 §21.6 同）。**取：①「配置文本 ≠ 实时状态」这条限制（说明接口级闲置判据必须自采，没有现成引擎可接）；②「先算清单、后走下发」的两段式与「规则级 Test 干跑」；③ 审批做成独立可开关、默认关。** 不取：它的正则式合规规则语言（我们判据是结构化的库里列 + 设备原文）。**另记一条它的自认缺口**：RTCD 文档写了 *"Disabling logging for NCM logins ensures that changes made by NCM don't trigger RTCD, which would result in a loop"*——**防自激环它只做设备侧那一半**，我们 §3.3 第 5 条要求双向做，这一点我们不比它松。**2026-11-03 补核「采集是怎么编排的」（用户提问；一手页面 20+，逐字引用与留痕见 `test/2026-11-03-solarwinds-npm-polling/NOTES.md`）**。⚠ **版本线**：现行页面口径是 **SolarWinds Observability Self-Hosted（原 Orion Platform 线，NPM 2026.x）**，不是老 NPM 12.x；引用时不要说成"NPM 一直是这样"。**引擎/调度层（一手）**：① 角色是 MPE / APE / AWS / HA，**发 SNMP 的是 `SolarWinds Job Engine v2/v3` 与 `SolarWinds Cortex`**（requirements 页 UDP 161 行发起方列原文如此），Job Engine v3 *"creates various Job Engine Worker processes for scalability and robustness"*，另有 `Collector Service` 负责引擎到库的数据同步。② **节点↔引擎是人工显式分配**（`Manage Nodes > More Actions > Change Polling Engine`，页上给每引擎 `Assigned Objects`），官方原话 *"If you use more than one polling engine, you must balance the load so each engine performs best."*，**没有自动再平衡**；`Adaptive Scale`（2025.4，Enterprise Scale 专属）是**给单台引擎加 CPU/内存**，不是迁移节点。③ **引擎里没有"全局轮次"这一层**：状态类 120 秒、统计类 9/10/15 分钟、拓扑 120 分钟、重发现 30 分钟**各自一条 interval**；SNMP 并发线程数/重试次数**无官方可配项**（只有"可延长 timeout"的定性建议）。④ **过载不判失败而是拉长间隔**：*"When the maximum polling throughput on a single polling engine is reached, the polling intervals are automatically increased to handle the higher load."*。⑤ **官方把采集侧容量做成常驻读数**：`Polling completion … should be around 100`、*"If polling rate reaches 85%, you will be notified."*、*"Add another polling engine before you reach 100%."* + 开箱告警 `Polling rate limit exceeded`；SAM 模板另给 `Jobs Queued … should be zero at all times`、`Average Execution Delay`、`Worker Processes ≥100 表示作业挂住`。⑥ **容量用"元素数"且分版本**（整表已抽查）：NPM *"~12k elements at standard polling frequencies"* / *"Up to 48,000 elements per server (stacked NPM)"* / *"Up to 1,000,000 elements monitored per instance"*；2024.4=72,000(v2)/60,000(v3)，2025.4=100,000(v2) 且 >16 核每核 +7,500 至 150,000；agents 1000/引擎、UnDP 10,000/引擎、trap+syslog 1000 events/秒。⑦ **引擎宕机只有同池 HA，且先让服务自恢复**：*"If the same service fails within the default self-recovery period, a failover occurs"*（例：job engine 1 小时内再挂才切，61 分钟则不切）——**与我们 §11.1 的 `Restart=always` + 8 秒自恢复同向**。⑧ **★ 全站没有「全局轮次锁 / 同设备互斥 / 租约续期」的公开机制**：以官方 `sitemap.xml` 的 4243 个去重页面名按 `lock|lease|mutex|overlap|dedup` 与 `poll|engine|schedul|queue|utilization|timeout|retry` 两轮过滤，**无 polling lock / round lock / lease 类页面**，**不推测它内部怎么实现**。**设备层（一手）**：⑨ 频率是**三级**——全局 / 节点级（`Node Status Polling, Collect Statistics, and Poll for Topology Data`）/ **接口级**（*"Interface Status Polling … every 120 seconds. Collect Statistics … every 9 minutes."*），**卷级只有阈值没有独立间隔**；⑩ 全局设置页有 **`Lock Custom Values` + `Reapply`（改存量）/ `Submit`（只改新对象默认值）**这一对显式动作；⑪ 分频的官方理由 *"Topology is an intensive polling job. Topology data does not change often on devices, so you don't need to poll this information very often."* 与关键对象单独加密 *"For critical nodes, you may need to poll status information or collect statistics more frequently…"*；⑫ 自定义指标 UnDP 调度**独立**、`1 and 600` 分钟、counter 需选 `Rate or Counter` 才换算速率、**UnDP 绑引擎**（*"If you move a monitored node … you must also move the UnDP poller."*）、一个 UnDP **只能一个 OID**；⑬ **留存是三档聚合、聚合后即丢原始值**：`Detailed 7 days → Hourly 30 → Daily 365`，**自定义指标另有一张更短的表** `3/14/180`，归档时刻 `2:15 am`，**消失的接口只留 `Stale Interface Retention 7 days`**，*"The data is discarded, and only the aggregated statistics are retained."*；⑭ **重发现与轮询正交**（默认 30 分钟、下限 5 分钟，只补 *"machine type, system name, or location"* 与 *"re-indexed interfaces"*，新对象走 Scan）；⑮ **agent 不是省 poller 力气的手段**——官方原话 *"Agents use the same methods for collecting data as agentless polling"*，它解决 NAT/低速链路。**本行落列（三选一）**：**取** ⑩「改存量 vs 只改新对象默认值」这对动作的语义（治我们"改 `P` 必须重启 beat、且看不出影响面"那个坑，B1）、⑤ 采集侧容量常驻读数（完成率/执行延迟/队列积压 + 85% 预警，B2）、⑬「不同数据类型两张保留曲线」与 ⑭「重发现与轮询正交」两条**思路**（B3，**不动 180 天硬上限**；「重发现与轮询正交」只记为语义参照，不新立待拍板项）。**只借语义** ⑥ 元素数当**沟通量纲**（判据仍是 `Load(P)=ΣT_p95/P` 工时比，**不许反客为主**）、②⑦ 容量不足先加资源、先自恢复再切换。**不采用** ④ 过载自动拉长间隔（**准入的轮次参与判定**：被跳过的轮不进可用性分母、漏一轮把在线终端推向离线阈值 `ceil(MAC_AGING_SEC/P)+1`，§10.1 撤销跨轮熔断的理由同样成立）、⑨⑪ 每类数据各自独立定时器（我们一轮内所有列**取样时刻同源**，跨列比对才成立）、⑫ UnDP 那种单 OID 自定义 poller（我们的旁路列是一轮内多列）、⑮ agent 化（现场全是交换机，无 agent 场景，且它否证"上 agent 能省 poller"这个误解）。**另记三条它的缺口，避免后人误当现成能力**：`Add Pollers` 屏的标准 poller 复选清单在现行文档里找不到一手页面；agents 每引擎上限官方两页自相矛盾（1000 vs 500）；**未发现任何「降频列 + 旧值保留」的现成对应物**——§4.3.9「整轮没采的列不许清掉已有值」仍是我们自写。**2026-11-03 第二轮补核（用户提供的一手逆向留档 `solarwinds-npm-doc/`，对象是 NPM v2020.2.6 / .NET 4.8，方法为 dnSpy 反编译 + 注册表 + SQL Server 与 SQLite 取证；★ 与本行上面的现行 Self-Hosted 文档口径分版本引，不混）**。它补到的正是官方文档一律没有的**机制层**，其中一条改变了我们对『为什么我们不照抄它』的说法：**① 它没有「轮次」这个单位**——作业是 `Pollers` 表里「实体 × PollerType × 周期」的行（本机四类接口作业各 **3707 行**、`N.Status.ICMP.Native` 83 行），排程靠逐实体 `Interfaces.NextPoll`，`ScheduledTask.GetNextRunTime() = LastRunTime + Interval`**锚在上一轮结束**而非固定节拍。**所以它不需要轮次锁**：不存在「同一轮数据被算两次」这个问题，而我们的 `miss_rounds`、离线阈值 `ceil(MAC_AGING_SEC/P)+1`、可用性分母全都建立在轮次上——**这条把 §2.5.2 的轮次锁讲到了根上（是我们的模型造出的问题，由我们自己解决），也顺带解释了 ⑦ 为什么它能为每类数据各设定时器而我们不行**（它各类数据各进各的表，不参与同一轮内的跨列比对）。**② 同 PollerType + 同凭据（SettingID）的多个实体合并成一次整表 GET**（`PollersExecutionPlan.ComposeUniqueID` / `SupportGroupedPoller`）——一台 3707 个接口**一次 ifTable 整表取回**，机制级印证 §4.3「一轮一列一次 walk，不按实体发请求」。**③ `GetSubTree` 三条健壮性设计逐条对得上我们的坑**：v2c+ 用 GetBulk（MaxReps 默认 **5**）、**首包失败自动降级 GetNext 重跑整棵子树**（**我们暂无对应物**——`snmp_walk.py` 的 `method` 按表选定后不切换，bulk 表首包失败即整列 `error`；§4.3.3 与它真正同构的只有 ③ 的截断判据。2026-11-03 审计更正：原稿此处误写为「= 我们 §4.3.3 的 bulk→next 兜底」，该机制在我们的设计与代码里都不存在）；**HashSet 记已见 OID、重复即停**（防设备绕圈）；**截断判据同时看首响应前缀与末 OID 是否跳出前缀**（= 我们「只挑落在目标列的 varbind、用其中最后一个当游标、整包都没有才判到头」那条 AGENTS 硬判据的同族）。**④ 两个哨兵把「没读到」与「值为 0」分开**：`RequestDuration.NO_RESPONSE=-1 / NOT_MEASURED=-2`——继 LibreNMS / Zabbix 之后**第三个**这么做的产品，我们 §26 的「未采到 / 这轮没读 / 未启用」三种形状不许混同向。**⑤ 它的超时形状与我们相反且不取**：全局 `SNMP_TIMEOUT=2500 / RETRIES=2`（栈内缺省 2000），**每轮重试 Timeout×1.5**（2000→3000→4500），耗尽报 31040；我们是 **8 秒 × 1 次**（A4′ 实测拍板：4/1 作废 7.0%、慢台整台拿不到样本，8/1 降到 1.6%）。它「单次快、多试」适合几千个作业要快turnover，我们「单次给足、少试」适合「响应慢但能答」的设备——**我们有现场数，它那份没有**。**⑥ 告警与失效侧的三处同值/同向**：动作断路器是滑动 `3600 秒 / 120 次 / 推迟 120 秒`（**推迟而不是丢弃**，并写 Events 留痕）；`remoteJobErrorSuppressionInterval=1h` 与我们 §27 去重键 TTL **3600 秒同一个数**；`missingJobResultsEvaluationInterval=30s` + `Tolerance=1min` 是「作业到期但结果缺失」的**独立评估**，与 §23.4「最危险的失效是陈旧」、§26.3 读时派生「采样过期」同向（我们是 2×P 一把尺，它把「缺失评估」与「容忍窗口」分成两个参数，这条比我们的形态更细）。**⑦ 写库与并发形态（我们量级用不上，只记形态）**：`BatchBuilder` **200 条或 5 秒**双条件刷盘 + 8 个刷盘线程、SmartThreadPool **每插件一个 WorkingGroup + `BagsInCache=40` 背压**（生产端 `Monitor.Wait`，默认不丢弃）、`NodesData` / `NodesStatistics` **两表拆分**（30 项热统计列清单，避免整行更新竞争）、每个轮询计划一个 SQLite 队列文件。**⑧ 取数与判据侧四条能直接用的**：状态轮询**同一批里就取 `ifLastChange`(2.2.1.9)**（与华为 `hwIfInterfaceUpDownTime` 同一条捷径，给 §1.6 那条「变化时刻取 `ifLastChange` 不靠两轮比较倒推」补了第二份独立证据）；计数器 `current<prev` 时**丢弃本样本并触发一次快速补采**（`Tag="NPM.ROLLOVER"`），只有 rollover 模式才按 `current+(MAX−prev)` 计，`LastBoot` 写入要过 **60 秒容差**防时钟漂移误报重启——**我们一个接口计数器都不采（`collect_columns.py` 里没有 `ifInOctets`），所以这三条是 §28.4 前置 2 的设计前置**：加列那天不照这两条写，「流量增量≈0」会把一次设备重启读成「这个口断了」；64 位能力探测先 GET `ifHCInOctets`、超时即回退 ifTable 并记 `Counter64=false`，且**精确 OID 无守卫覆盖 32 位回退值**（回退值可被精确值盖掉——与 §25.9「库里三列有值时以库为准」同方向）。**⑨ 本轮最硬的一条（安全侧）**：接口生命周期有**四类独立事件**——Added/Deleted(16/17)、**Remapped(18，ifIndex 变了)**、Disappeared/Reappeared(23/24)，另有 `I.Rediscovery.SNMP.IfTable` 独立做清单重扫。**我们的 `port_ifindex` 是绑定与阻断的定位键（AGENTS 明令），却没有「这一行的 ifIndex 变了」的任何记录**——ifIndex 漂移正是把 `shutdown` 错落到另一个口上的那条路径（B14）。**留痕两处这份材料自己内部对不上**：① Q3 摘要写「交换机、节点不会向 NPM 推送数据」，**与它自己的 Q6 冲突**——Q6 明确有 TrapService 在 UDP/162 监听并把 trap 落进 OLM / `dbo.Traps`；准确说法是**状态与事件模型不接受推送**（通道存在、入库、可展示，不参与判定），**本行原写法「Trap 不进状态模型」比它更准，不改**；② Q3「轮询作业按插件注册分配到两套引擎」是**推断**（材料只给了「两套都在线 + 各自挂了哪些 worker」的观察），**引用标未证实**。**本轮由它新增的借鉴项 B10~B16（防绕圈 / 计数器两种变小 / 读数按病型分桶 / 列级人工守卫 / ifIndex 重映射事件 / 单 socket 多路复用 / 排程形态 tick vs 锚在上轮结束）全部只待拍板、未动一行代码**；① 这条对 §2.5.2 的来历已在**那边**补了一句互指（含固定 tick 的实测代价与收益），不只在参照表里留痕，判据与逐条出处见 `test/2026-11-03-solarwinds-npm-polling/NOTES.md` §三B。 **syslog / trap 事件源核查（2026-11-04）**：官方 Platform 文档确认能收（Log Viewer），但**用途是展示与告警素材，没有任何官方页说 trap / syslog 触发重轮询**；现行官方文档里 "fast poll" 只剩**计数器 rollover 后 20 秒重采样**一条——**「失败后 120 秒内密集重试」必须标注为 Orion 2020.2.6 逆向材料**（第 4 类证据，不许写成官方口径）。见 §22.7.1 ⑧。 |
| 华为 eSight / iMaster NCE-Campus | 商业网管，**只读公开文档、不拷代码、不作依赖**（与 PacketFence / ntopng 同口径） | **不作为依赖** | **2026-11-02 核查结论：官方文档里未找到「闲置端口自动 shutdown」这类功能**（诚实留痕，不编）。eSight 有**手工**的 Bulk Port Shutdown（运维任务，管理员勾选端口执行）与「端口 UP/Down 状态报表（含时长）」；iMaster NCE-Campus 有 **Interface UpDown 监控 MIB**（`hwIfInterfaceUpDownTime`，读「该接口本次 up 状态已持续多久」）与状态/流量报表，**未见「闲置判定 → 自动关闭」的产品功能**。**→ 两条结论**：① **VRP 的 `shutdown` 是管理策略开关，不是闲置检测器**——没有可依赖的内建机制，判据必须自采自建；② `hwIfInterfaceUpDownTime` 是**一条可借的取数捷径**（设备自己记着「这个口 up 多久了」），但它只回答「现在这次 up 持续多久」，**回答不了「down 了多久」**，所以 §28.4 前置 1（端口链路历史）仍然必须做。**该 OID 的原文与真机取值本轮未核**（只读到摘要），落地前须按 §十五 补一次真机 GET。　**2026-11-02 第二轮补核（更贴近本节的四条，一手页面已解码核对）**：① **设备侧官方对「闲置」的定义只有物理层，没有任何时间或 MAC 阈值**：*"当接口闲置（即没有连接电缆或光纤）时，请使用 shutdown 命令关闭该接口"*（[配置开启或关闭接口](https://support.huawei.com/enterprise/zh/doc/EDOC1100460594/d058312a)）。**这是「关」的操作建议，不是「闲置多久该关」的检测器**——§28.2 第 2 条（判据不许建在 MAC 上）由此更硬：华为自己的文案都不给 MAC 判据。 ② **最接近本产品形态的是 NCE-Campus「终端防私接」**（[配置终端防私接](https://support.huawei.com/hedex/api/pages/EDOC1100568926/FZQ0507J/01/resources/zh-cn_topic_0000002312108642.html)），**但它查的是私接不是闲置**。三条可借：**① 动作里确有「端口阻断：将接入设备的端口 Shutdown」，而阻断与取消阻断都是管理员在「私接终端列表」里勾选执行的**（文档未写自动定时阻断，也**未写是否 `save`**——未核实）；**② 护栏是白名单式**：*"系统会自动将设备的上行口、堆叠口、mlag peer link口、三层口加入禁止检测接口，**若后续设备新增了以上接口，需要手动加入**"*，两级都开检测时还会自动加入汇聚设备的下行级联口，**而这份排除一旦丢失只发 `ALM-299979` 告警、不自动修**；**③ 有一条防脱管约束**：*"上报设备可能不是接入设备，因此无法通过上报设备进行端口阻断，防止端口阻断时导致下层设备脱管"*——**与 §5.1 的 `downlink` 按朝向判定、上联永不阻断是同一条工程结论**。**限制**：仅部分 V600 款型支持，且依赖接口上 `arp snooping` 在位——**现场 77 台里能用的很少，不能当现成能力**。 ③ **NCE-Campus「网络巡检」是只读的**：SSH 逐台（单台超时 16 分钟）、导出 PDF 报告，巡检项含「接口协商模式 / 接口配置 / 接口状态」，**文档里没有整改动作**（[通过 iMaster NCE-Campus 实现网络巡检](https://info.support.huawei.com/hedex/api/pages/EDOC1100413637/FZN1022J/01/resources/zh-cn_topic_0000001231386127.html)）。**→ 「巡检出报告」与「整改下发」在华为自家产品里也是两件事**，与 §28.3 的两段式同向。 ④ **eSight 未找到闲置端口检测/批量关闭的官方文档**（限定 `support.huawei.com` 检索无结果，属「未找到」不是「证明不存在」）。 |
| CIS Benchmark（Cisco 系列） | **非开源、需 Workbench 登录下载 PDF**（性质是配置基线标准，不是产品） | **不采用**：只作方向性佐证，**不作为判据出处** | **2026-11-02 为闲置端口巡检（§二十八）核查**。已核实：确有 Cisco 基准，官网页面版本号 IOS 17.x 2.0.0 / IOS XE 17.x 2.2.1 / NX-OS 1.2.0 / IOS XR 7.x / Firewall 4.1.0（<https://www.cisecurity.org/benchmark/cisco>）。**未核实：「未使用端口应 shutdown」的条目号、Level，以及有没有「闲置多久算未使用」的时间判据**——PDF 下载实际指向 `workbench.cisecurity.org/cis/api/v1/file/<id>/download`，**需登录**，本次返回 Not Found，取不到正文。**已核实的负向事实：CIS 全部基准目录页（1.8 MB 全文检索）对 "Huawei" 0 次命中，没有华为交换机基准**（<https://www.cisecurity.org/cis-benchmarks/>）。**→ 本方案 §28.3 的闲置判据（链路历史 + 流量 + 否决项）是自写的，出处落在 Netdisco `node_freshness` 与华为设备侧文案上，不落在 CIS 上。** 2026-10-20 那版评估里出现过的条目号（2.2.1 / 2.1.1 / 2.1.2）**本轮撤回为未核实** |
| **Zabbix**（server + 官方 HUAWEI VRP 模板） | **AGPL-3.0**。**2026-10-29 未逐字核 LICENSE 文件，按 AGPL 更严口径处理**：不作依赖、不拷源码、不读取其模板原文进仓库，与 PacketFence / LibreNMS / ntopng 同样按 GPL 边界执行 | — | **只借语义三条**：① 主机接口的**三态可用性** `Available` / `Not available` / `Unknown`——`Unknown` 是「**还没采过**」，与「采过但失败」严格分开；本方案的空值口径照此（§26.3 的「未采样」是独立状态，不是 0%）。② `nodata()` 触发器：**「这条数据多久没来了」独立于「值是多少」**，与 §23.4「最危险的失效是陈旧」同向；本方案把它落成**读时派生**的「采样过期」覆盖层，不写库（§26.3）。③ 官方华为 VRP 模板用 `hwEntityCpuUsage` / `hwEntityMemUsage` 两个**叶名**取负载——本方案**只取叶名作检索线索，数字 OID 一律按 `vendor/mibs` 原文核**（§15.11；仓库当前缺 `HUAWEI-ENTITY-EXTENT-MIB` 原文，核之前开关默认关）。**不取**它的轮询体系、触发器语言与数据库结构。**本行 2026-10-29 补入**——「设备状态看板」这一需求下 §1.6 原本的缺口（表内此前没有任何「主机可用性 + 无数据判定」的参照）。**④ 媒介类型（media type）的投递语义（2026-10-30 核官方媒介类型文档，供 §二十七）**：webhook 媒介 = 一段接收端脚本 + 一张参数键值表；**Attempts 默认 3、上限 100**，**Attempt interval 0–3600 秒**；并发会话 One / Unlimited / Custom，超出排队**不丢弃**；**测试对话框里改的参数不落库**。本方案取三条：① **次数有限、间隔固定**（本方案尝试 3 次、间隔 5 秒，见 §27.5），不做指数退避——接收端多半是内网自制服务，退避只会把「它挂了」的信号拖到下一个 10 分钟窗口；② **并发只做 1**（通道串行、通道之间也串行），10 分钟窗口的摘要事件量天然很小，排队不丢由「窗口内重算」保证；③ **测试不改已保存配置**。**不取**它的 JS 脚本媒介（本方案没有在库里执行用户脚本的沙箱，也不会为告警外发引入一个）** |
| **vis-network**（vis.js） | **Apache-2.0 OR MIT 双许可**（2026-10-28 核 `package.json` 表达式 `(Apache-2.0 OR MIT)` 与仓库双 LICENSE 文件；**二次复核 10.1.4 为 dist-tags.latest**，tgz 头注 `@version 10.1.4` `@date 2026-10-27`），锁定版本后依赖 | **前端拓扑渲染**（§二十四）。UMD standalone `standalone/umd/vis-network.min.js`（**653,617 B，二次复核实测存在，`.js` 直接可用，无需改名**）进 `frontend/static/vendor/`，免构建，与无构建前端（`index.html`+`app.js`）同构 | 坐标来自后端（§24.2 共用坐标，`nodes[].x/y` 格点）、`edges.label` 边文本（上下联接口）、`nodes.label` 多行（名称 + IP）、`DataSet` 增量更新。**落地时订正**：不用 `layout.hierarchical.sortMethod='directed'`——它会在初始化时按自己的算法重排 y 与层内 x，把后端下发的坐标覆盖掉，「页面与 Visio 共用坐标」就只剩字面意义（2026-10-28 实现，`check_topology_page.js` [5] 钉成回归项）。层深由 BFS 的 `hops_from_root` 给。**落地硬约束**：① 必须取 `exports["./standalone"]`，主入口 `./peer/umd/…` 有 **6 个 peerDependencies**（`@egjs/hammerjs`/`component-emitter`/`keycharm`/`uuid`/`vis-data`/`vis-util`），无构建前端引主入口会报 `hammerjs is not defined`；② 包内 `exports` 把 `.js` 名映射到 `.cjs` 文件，但 `.js` 实体一并提供，直接引 `.js`。**本行 2026-10-28 补入、同日二次复核订正**——§三 原本只在技术栈行点名、§1.6 没有它，按「表内没有但功能相关的成熟项目补进本表」的规矩归位。大规模（>200 节点）外接 dagre/elkjs 的既有口径不变 |
| **vsdx**（Python） | **BSD**（PyPI 0.6.1，2026-01-04，纯 Python；**2026-10-28 二次复核实装**：`requires_dist` 原文 `["Jinja2","deprecation"]`，加上传递依赖 `deprecation→packaging`、`Jinja2→MarkupSafe`，**离线需 5 个轮子**；Python 3.14.5 实装成功），锁定版本后依赖 | **Visio `.vsdx` 生成**（§二十四）：`Media().rectangle` / `Media().straight_connector` 自带形状（**不必自备模板**）、`Shape.copy()`、设 `text`/`x`/`y`、`Connect.create(page, from_shape, to_shape)` 连线、`save_vsdx()`。轮子进 `vendor/wheels`，`vsdx==0.6.1` 进 `requirements.txt`（只锁直接依赖）。**这 5 个轮子在 Linux 那份 `vendor/wheels-linux` 里要各有一份**——`MarkupSafe` 是平台轮子（Windows `cp314-win_amd64` / Linux `cp311-manylinux`），不能互相顶替；2026-10-28 15:02 补齐，补齐前 Linux 离线装会断在 `vsdx` | **连接线 API 官方 changelog 自述 *better (but still incomplete)***（0.5.4/0.5.17）——**2026-10-28 PoC 实测通过**（10 节点 9 边，9/9 Connect 胶点，见 §24.5 与 `test/2026-10-28-topology-eval/poc_topology_10n9e.vsdx`）；仍需人工 Visio 打开确认（门禁）。**已知库内问题**：活跃路径约 20 处裸 `print()` 需压制；`Media()` 在「包与 cwd 不同盘」时抛 `relpath` 异常。**本行 2026-10-28 补入、同日二次复核订正**：「网络拓扑 → 直接生成 .vsdx」在 §1.6 全表与开源生态里**没有现成实现可整段搬**（Netdisco 出图不出 vsdx、netbox-topology-views 止步 drawio XML/PNG），生成管线为自写、库只做形状与连线操作。**2026-10-28 实现完成**：`backend/netpulse/topology_export.py`，真机数据（`root=2894`，31 条边）导出 230,466 字节、回读 31/31 连接胶点。**2026-10-30 修订（§24.7）**：不再用 `Media()` 自带形状——模具取自**客户提供的 `工控网拓扑.vsdx`**（Visio 内置「基本网络图」模板，微软模具），一次生成自备模板 `backend/netpulse/templates/topology-template.vsdx` 后随仓库分发；`Media().rectangle` 那条路（矩形 + 直线）已废弃，`Connect.create()` 也不再使用（它写死自带模板的直线连接线，对已有模具的文件会走进带 `todo` 的坏分支，改为手工胶接）。**生成管线仍为自写**，库只做包读写与形状复制；模具的版权归属是 Visio 内置模板，**内部部署使用，对外分发前需另行评估** |
| netbox-topology-views（NetBox 插件） | 随 NetBox 生态（Apache-2.0 系，LICENSE 随仓库；2026-10-28 核 README），不拷源码 | 不依赖（它绑定 NetBox ORM 与 cable 数据） | **只借语义**：① 导出给**可编辑图格式**（它出 drawio XML + PNG，本方案目标格式换成 Visio，drawio XML 留兜底）；② **坐标可保存复用**（Coordinate Groups，重进不重排）——留二期；③ 设备图标按角色区分。**不取**：它的 cable 数据源（本方案用 LLDP 自动发现，见 §十二）。**本行 2026-10-28 补入** |
| Switchmap / PortGrid（端口格视图） | Switchmap 为 Perl、2016 年后停更、生成静态 HTML 页并自带 SNMP 轮询；PortGrid 为 **MIT**、Next.js 15 + React 19 + **TanStack Table**，从 LibreNMS API 取数（2026-10-28 核 README 与作者案例页）。两者均不拷源码 | 不作依赖（前者 Perl 且过时，后者 React 应用与本仓库无构建 Vue 栈不兼容） | **现代替代品的正面证据与反面参照**：① PortGrid 这个「SwitchMap 现代替代品」用的是 **DOM 表格**而非 canvas/SVG——端口面板（§二十五）因此选 DOM；② 状态色语义 green=up / amber=inactive / red=disabled / gray=unknown 可借，但它同时提醒「状态已占满颜色」→ 角色必须换编码（§25.6 D1）；③ **反面**：Switchmap 死于「静态 HTML + 自建轮询」，本方案端口状态一律复用采集结果、不新增任何设备轮询；④ 它 README 明示**无导出能力**，与 §二十四 同结论：图形生成管线属自写 |

> **2026-10-16 补一条一手实证（用户在生产内网现场观察，值得单列）**：
> 用户内网部署的 SolarWinds NPM **只配了 SNMP 账号密码、没有做任何 trap 相关配置**，
> 就能看到交换机的**接口插拔事件**。这与本行既有的结论**方向一致而不是相反**——
> 因为**那些「插拔事件」本来就是轮询出来的**：官方文档明写
> *"Interface status is **polled via SNMP**"*、
> *"Status of sub-elements, such as interfaces and volumes, is detected using SNMP"*，
> 默认状态轮询间隔 **2 分钟**；Orion SDK 的 `Orion.NPM.Interfaces` 更把机制写死为
> *"Status is calculated from the **AdminStatus and OperStatus** properties"*，
> 且其 8 个合法状态值里**没有一个来自 trap**。
> NPM 另有独立的 **SNMP Trap Receiver**（Log Viewer 里的 trap alerts），
> **那是另一个功能，需要设备侧另外配 trap 发送目标**，与「只配凭据就能看到插拔」是两回事。
> **这条实证的直接后果**：**`.27` 不发 Trap 这件事，对本方案的检测主链路没有任何影响**——
> 本方案的主路径本来就是轮询（§4.3 + §4.5），与 NPM 同源。
> **§21.6「Trap destination 下发」是三期功能，它的实测阻塞不阻塞一期与二期。**
>
> **★ 由此引出一条可以立刻用的采集列（2026-10-16 实测）**：既然接口上下线可由轮询发现，
> 那「**变化时刻**」就应该取 **`ifLastChange`** 而不是靠 `ifOperStatus` 的前后比较倒推——
> 详见 §4.3 已补的实测段。
>
> **⚠ 反过来也要说清：NPM 能工作不能证明 Trap 通道正常。**
> **「轮询通道正常 + trap 不发」是完全合法的组合**（很可能这台 NPM 监控的那批交换机也是如此），
> 所以 `.27` 不发 Trap **不能推广成「这批设备的 trap 通道都有问题」**——
> 这是本轮实测（§15.10.1.4）能下的、也是只能下的结论。

> **不借两条而本方案更严**：它**没有**"读回比对通过才算成功"的门禁（本方案 §21.4 第 3–4 条有），它的配置审批**默认关闭**（*"any NCM user with the WebUploader role or higher… with no approval necessary"*，本方案 §21.2 规则 1 强制 dry-run 先行）。**⚠ 不得引用的说法**：当前官方文档里**没有任何一页**说过 trap 不可靠、需轮询兜底或两者会不一致，"trap 不可靠"是 RFC 层面的事实，**不是 SolarWinds 的书面结论**。**⚠ 不得照抄**：**NPM 根本没有"trap 触发一次 poll"这条链路**（全站 8078 条 URL 无此描述，唯一的即时轮询是人工 `Poll Now`），本方案 §3.3 第 2 条的加速语义**是自写**，不是抄它 |

自写范围只留这些项目没有、或与本方案冲突的部分：`miss_rounds` 结算、端口角色护栏、`suspect_cascade`、`scope_key`、阻断前快照、误判抑制、对外幂等，**凭证档案的引用与解析语义**（§7.6），**MAC 采集路径的按型号分叉与能力探测**（§4.3），§二十一 的上联 trunk 追加与 **§21.6 的 Trap destination 批量下发**，以及 **§二十四 的拓扑推导与 Visio `.vsdx` 生成管线**（2026-10-28 补：全表与开源生态均无可整段搬的实现，vis-network / vsdx 只做渲染与形状操作，见新增三行）。Netdisco 只发现链路，不改配置；没有可整段搬进来的「沿上联给每个 trunk 追加一个 VLAN」模块。这些不从 PacketFence 的 RADIUS、802.1X 或 captive portal 搬过来。

> **RADIUS / 802.1X 这一族的三选一落点（2026-10-26 定案，理由见 §二十二）**：
> **PacketFence** = **不采用**（它是判决型 NAC，RADIUS 决定能否接入，与本方案方向相反；GPL-2.0）。
> **FreeRADIUS** = **只借用语义，不拷贝源码**（Accounting 状态机与四个属性用法，按 RFC 2866 / RFC 3580）。
> **Cisco ISE / FortiNAC / Aruba ClearPass** = **不采用**，只作「完整形态 NAC 长什么样」的对照——
> 它们能做到 EAP-TLS + 终端合规检查 + 设备画像，前提是终端可管，本现场不满足（§22.4 第 3 条）。

**§21.6 的 Trap destination 批量下发是自写，依据如下（本条按「查不到也要留痕」的规矩记录，2026-10-14）**：已逐项核过 §1.6 表内全部十二个项目，**没有任何一个有向交换机下发 Trap 发送侧配置的实现**——PacketFence 零 SSH 能力（逐行核 `lib/pf/Switch.pm`）、LibreNMS 无此功能、Netdisco 的 trap 组件不可考、Oxidized 只读且上游无 trap 输入、ntopng 连 trap 采集都没有（issue #2903 未实现）、NetBox 不碰设备配置、ntopng/PacketFence/LibreNMS 三家均只提供 snmptrapd 接收侧。商业侧 SolarWinds 把这件事划给 NCM（独立付费产品），且其 NPM 文档明确要求管理员 *"refer to the documentation supplied by the vendor"* 手工配。**故本节为自写**。自写时借的是三样东西，都不是代码：SolarWinds 的批量形态（勾选节点 + Execute Script）、它的默认不保存 + 显式勾选、以及 net-snmp 官方 wiki 的 v3 接收端凭据语法。

依赖按锁定版本落盘，不把第三方源码拆进仓库，也不放虚拟环境。直接依赖写在 `backend/requirements.txt`：`fastapi==0.143.0`、`uvicorn==0.54.0`、`sqlalchemy==2.1.4`、`pysnmp==7.1.30`、`netmiko==4.8.0`、**`paramiko==3.5.1`**、`ntc-templates==9.3.0`、`celery[redis]==5.6.3`、`redis==6.4.0`、`cryptography==50.0.2`、`dmPython==2.5.38`。

**`paramiko` 锁 3.5.1 而非最新版的理由（V7 实测后回写）**：现场 S5720-52P-LI-AC（VRP V200R010C00SPC600）的 SSH 服务端只提供 `diffie-hellman-group-exchange-sha1` 与 `diffie-hellman-group14-sha1`。paramiko 4.x / 5.x 的 KEX 表里没有这两个，与设备**交集为空**，调算法列表无效，CLI 回退、配置备份、`isolate_vlan`、§二十一 全部不可用。3.5.1 保留了这两项，且 netmiko 4.8.0 的依赖声明是 `paramiko>=3.5.1`（`>=4.0` 只挂在 `par4` extra 上），降级合法。已实测：`netmiko 4.8.0 + paramiko 3.5.1` 连上该真机，`display version` 正常返回，会话协商为 `aes128-ctr` / `hmac-sha2-256`。安全交代见 §十六。

`redis` 停在 6.4.0，是因为 Celery 5.6.3 带上的 kombu 5.6 要求 `redis>=4.5.2,<6.5`。PyPI 包名是 `pysnmp`，不是 `pysnmp-lextudio`，也不是 `pysnmplib`。传递依赖的 wheel 在 `vendor/wheels`，当前是 Windows 上的 CPython 3.14。离线安装：`python -m pip install --no-index --find-links=vendor/wheels -r backend/requirements.txt`。`ntc-templates==9.3.0` 里的模板文件是 `huawei_vrp_display_mac-address.textfsm`。PyPI 没有 `sqlalchemy-dm`，连接用 `dmPython`，建表用 `sql/dm8/001_schema.sql`，不靠 ORM 建表。前端只锁定 Vue 3，包是 `vendor/npm/vue-3.5.43.tgz`，不提交 `node_modules`。PacketFence 与 FreeNAC 的源码仍然不进仓库。

> **★ 华为命令参考原文不落盘（2026-11-04 评估定案，留档 `test/2026-11-04-cmdref-download-eval/`）**：
> 用户提出「把已登记交换机对应固件版本的华为命令文档从官网下载回来、分类落盘项目目录」。结论是
> **不做整本原文落盘**，三条理由：① **合规硬阻断**——HedEx 文档自带版权页逐字写着「非经本公司书面许可，
> 任何单位和个人不得擅自摘抄、复制本文档内容的部分或全部，并不得以任何形式传播」，站点法律声明另禁止
> 「使用任何自动或手动的流程、抓取设备、程序、算法或方法访问、获取、拷贝或监控」以及「以镜像法载入其他
> 服务器上、存储于信息检索系统」；② **没有可靠的整本通路**——匿名直连
> `support.huawei.com/enterprise/.../doc/...` 只拿到 386 字节的 `C3VK` cookie 挑战，`/download` 与 `/pdf`
> 同样被挡，官方「文档批量下载」需账号且**每批 ≤20 篇**，而 HedEx 静态页 `toc.xml` / `map.xml` 均返回 0 字节、
> 没有公开整本目录，逐页沿 `DC.Relation` 递归等于成千上万次自动请求（**明确否决写逐页爬虫**）；
> ③ **13 个精确固件串不是 13 本官网文档**——华为按「产品族 + 大版本（V200R0xxCxx）」发布，需先做映射，
> 且 §22.7.1 已核 `V200R008C00SPC500`（1 台）官网无该版本在线文档、`V100R006C05`（3 台）该版命令参考
> 无相关命令页，`V600R023C00SPC500`（1 台 YunShan OS）属另一体系，**取不到就留白、不拿相邻版本顶替**。
> **本表口径不变**：第三方公开文档只读、不拷原文进仓库；MIB 是唯一例外（保留原文版权头 + 来源表 +
> `MANIFEST.sha256` + CI 闸 + CHANGELOG 三问）。真正需要的是「**索引 + 命令×固件可用性矩阵**」而非整本手册
> （`SHUTDOWN_TESTED_FIRMWARES` / `CLI_GATE_FIRMWARES` 本就是这种判据，§5.6.1 的键还是精确固件串）。
> 若确需离线原文，须先取得华为书面授权 / 确认客户合同授权，用官方批量下载或客户侧 HedEx Lite 离线包，
> 按 `vendor/mibs/` 纪律落 `vendor/docs/huawei/`，目录按「产品族 / 大版本 / 文档类型」分类并登记
> URL、EDOC、版本、取得日期与 sha256。**离线副本只是时点快照，下发判据仍以真机实测为准。**
> 本轮只读评估：未连设备、未连数据库、未把任何华为文档正文写入项目目录、未改产品代码。

---

## 二、 产品定位与 SLA 口径

NetPulse 是面向中小企业及分支机构的**轻量级、无 Agent、交换机侧驱动的网络准入控制**系统。旁路可以做少量按需运维，第一项是沿上联 trunk 追加一个 VLAN（§二十一）。它不参与准入判定，也不把本产品变成第二套网管。

**第一版只适配华为 VRP。** 思科、H3C、锐捷、中兴只在 §九 留 TODO，不写驱动，不采集，不阻断，也不进入 trunk 路径。后期再单独立项。

### 2.1 延迟构成（V6-P0-1 / V6-P2-2）

工人按周期循环。某一台的再次访问间隔是 `max(P, S)`，不是 `P+S`。

```
S = Σ(T_round,i) / W
发现延迟（最坏）= max(P, S)
```

- `P`：轮询周期。`S`：一轮全网净空。`W`：采集 worker 数。
- `T_round,i`：设备 i 在一个周期里占用工人的秒数。周期采集只算一次墙钟时间：SNMP walk 用 `T_snmp`，这一轮改走 CLI 就改用该次合并会话的实测秒数。配置备份按 `T_backup × P/3600` 摊进同一个 `T_round`。`K_i` 不乘这几项。
- 判定耗时相对 `P` 可忽略，不单独进承诺。
- **SLA 成立的前提是 `S ≤ P`。** 此时最坏发现延迟就是 `P`。`S > P` 表示一轮收不完，该档承诺无效，必须加大 `W` 或加长 `P` 后重算。
- 设备之间 `T_round,i` 可以不同。全网同构、且每台每轮只有一份工时 `T` 时，退化为 `S = N × T / W`。全网 CLI 回退包络里，这份工时写成 `T × K(P)`，见 §2.3。禁止再写 `S = Σ(T_i × K_i) / W` 并把 `K_i` 取成 `K_ssh = P/3600`。
- 工人副本数按 §2.5。`K_i` 只数 SSH，用来对照交换机 VTY，不进入 `S`。

> V5 只算了 MAC 表一次会话。通道三若再占一次 SSH，并发会被低估。K 必须留下，用来管 VTY。留下 K 不等于把它乘进 SNMP 的工人时间。

### 2.2 采集会话数 K（V6-P0-1，V7 改基线）

`K_i` 只数 **SSH 会话**。PySNMP 的 walk 不占 VTY，计入 `+0`。这个 `K` 用来管 VTY，不用来乘 `T_snmp` 算副本。副本数见 §2.5。禁止未分项的常数。

V7 基线（标准 MIB 能读到 MAC 的设备）：

| 采集项 | 周期 | 计入 `K_i` | 实现 |
|---|---|---|---|
| MAC 表，SNMP | 等于 `P` | `+0` | PySNMP，叶名见 §4.3 |
| ARP，SNMP | 与 MAC 同轮 | `+0` | 同 V6 |
| LLDP，SNMP | 30 分钟 | `+0` | `LLDP-MIB`，见 §十二 |
| 配置备份，SSH | 1 小时 | `+ P/3600` | Netmiko，不保存 |
| MAC 表改走 CLI 的那一台 | 该轮 | `+1` | 只加这一台 |

因此 SNMP 主路径：

```
K_ssh(P) = P/3600
```

`P = 60/90/120` 时，`K_ssh` 分别是 `0.0167 / 0.025 / 0.033`。这个数很小，是因为默认不再为 MAC 或 LLDP 建 SSH。它不是新的魔法系数。

**撤销 V6「每台每轮 MAC SSH 记 +1、LLDP 记 P/1800」作为默认基线。** 理由：`SNMP::Info` 与 Netdisco 的 macsuck / discover 已经用标准 MIB 做完这两件事，再为它们占 VTY 是自写路径。CLI 回退只保留 MAC，以及合并不了的 ARP。MAC 的标准表为空或 walk 失败时，该台当轮 `K_i += 1`（只计 VTY）。`T_round` 用这次合并会话的实测秒数，不再乘 `K_i`。LLDP 第一版不走 CLI：walk 成功且是 0 行，记成功的空表；walk 失败记失败，不加 `K_i`。

**ARP 或 MAC 退回 CLI 时：**

1. 同一台需要 CLI 的命令合并进同一次 Netmiko 会话。已经因为 MAC 回退加过 `+1` 的，不再为 ARP 加第二次。`T_i` 改为合并会话的实测值 `T_merge`。
2. 只有必须第二条连接时，该设备再 `K_i += 1`。禁止把全网写成 `K=2.2`。

SNMP walk 的耗时记为 `T_snmp`，由 §15.1 真机实测、§15.2 模拟复算。**口径已定（2026-10-13）**：

```
一轮采集 = MAC + ARP + 接口名 + 接口状态 + 端口 PVID + LLDP + 端口→ifIndex 映射（7 列）
T_snmp   = 这一轮所有列 walk 的墙钟秒数之和
取数方式  = 默认 GETBULK；只有 GETBULK 走不完（report.completed 为假）或读到 0 行
           而 GETNEXT 能走到时，才退回 GETNEXT
```

**全网 21 台在册设备实测：1.01 – 17.42 秒，中位 2.79 秒**（每台 3 轮，0 轮作废）。
**样本 `n = 3`，这不是 §2.5 要求的 P95**（那条要每台 20 个成功样本）——
下面的容量表用它时必须标注「中位数，非 P95」。**不再引用 7.4 秒**：
那是 111 上 FDB 单表的链式 GETNEXT 值，既不是最小也不是最大，更不是一轮的合计。

**⚠ 口径边界（2026-10-16 新增）：上面这个 7 列口径与 §4.3 的采集口径已经差了一列。**

- §4.3 把 `ifLastChange` 定为必采列（归在「接口状态」那一项内，**项数仍是 7**），
  而 **A4 / A4′ 这两次测量（`Load = 19.020`）跑在那之前，口径里没有这一列**。
  **两个数字不是同一个东西的两种精度，是两个口径。**
- **★ 2026-10-16 16:37 已跑满 20 轮（8 列、20 轮、`8/1`、并发 3、45 分钟）。**
  77/77 台有有效样本、满轮 76/77 = 98.7%、作废 2 轮（`2873` `valid=18/20`，丢包成因，§15.1 已记）。
  `ΣT_p95 = 602.05s` → **`Load(P=60) = 10.034`**，单轮 P95 中位 **4.263**、max 47.98。
  新增列覆盖 **77/77**、0 台 0 行、逐台行数与 `ifOperStatus` **77/77 相同**、中位 **0.299 秒**
  （对照组 `ifOperStatus` 0.291，同量级）。

  **★ 但真正的结论不是这个 `10.034`，而是怎么读 `ΣT_p95`。**

  | 分组 | 台数 | A4′（7 列） | 本轮（8 列） | 变化 |
  |---|---|---|---|---|
  | **快台**（A4′ ≤ 10s） | 50 | 3.98 s | 4.39 s | **+10.4%** |
  | **慢台**（按 **A4′ > 10s** 这个**绝对**阈值分组） | 27 | 34.90 s | 14.17 s | **−59.4%** |
  | **中位数（全部 77 台）** | — | **4.27 s** | **4.26 s** | **+0.24%** |

- **`ΣT_p95` 的分解**：中位数部分 **328.1 秒 vs 328.3 秒（差 0.8 秒）**，
  尾部（> 2× 中位数的台）贡献 **942 秒 vs 351 秒**。
  两批 `ΣT_p95` 差 **539 秒，几乎全部来自尾部**。
- **慢台集合根本不稳定**：A4′ 慢台 **27 台**、本轮 **13 台**；
  `2880` 从 **55.67 s 变成 4.15 s（−93%）**、`2889` 46.66 → 3.98、`407` 41.42 → 5.59。
  这些不是口径差异能造成的，**是当天网络状况不同**。
- 墙钟印证：同参数同设备，A4′ **72.3 分钟** vs 本轮 **46.3 分钟**（差 36%）。

  **两条结论必须分开说：**

  1. **加列的代价 ≈ +7.5%**（0.3 秒 ÷ 快台均值 3.98 秒；逐台中位 +3.24%）。
     它与 3 轮那把波动尺子（中位 2.5% / 最大 9.4%）**同量级，不能算显著**，但方向一致。
  2. **`19.020` 与 `10.034` 谁也不比谁准** —— 差 47% 全部来自慢台数量，
     而慢台数量取决于跑的那天网络好不好。**A4′ 那天网络更差，所以 19.020 很可能偏保守。**
     ⚠ **也不能反过来取 10.034** —— 那 46 分钟里同样有 13 台慢台（按上面的
**`> 10 秒`** 绝对阈值；§2.5.2 第 4 条那个**自相对**定义给出的是 **16 台**），只是少一些。

**⚠ 这直接影响本节下面那张容量表的输入**：`W_rec = max(1, ceil(Load / 0.7))`（§2.5 公式行，占用率目标 70%）由 `19.020` 推出 **28**；
若真实 `Load` 接近 10，则 **28 个副本明显过度**。
**本节的诚实表述是：`Load` 的不确定度远大于它与建议档位之间的关系，**
**在拿到多次测量的中位数之前，`W_rec=28` 只能当上界看，不能当定值。**

#### 2.5.1 `Load` 建议口径的定案（2026-10-16）

**★ 为什么不能靠加样本量解决 —— 先答这个，否则下面的规则没有依据。**

把两份产物各切成前 10 轮 / 后 10 轮，比「批内差」（估计量噪声）与「批间差」（环境差异）：

| 统计量 | 批内差（A4′） | 批内差（10-16） | **批间差** |
|---|---|---|---|
| **P95（现行）** | 3.9% | 3.0% | **61.9%** |
| P50（中位） | 1.8% | 6.8% | 40.4% |
| P90 | 8.5% | 4.3% | 48.4% |
| 掐尾均值 | 0.7% | 0.2% | 42.4% |
| 均值 | 0.8% | 1.0% | 40.4% |

**批内差比批间差小一个数量级 → 差异是环境差异，不是估计量噪声。**
**所以「每台多跑几轮」这条路是走不通的**——批内已经很稳了。

**换统计量也不解决问题**：批间差最多从 61.9% 压到 40.4%，**没有消掉**。
而 `S ≤ P` 是**硬约束**（不是平均 SLA），P95 在安全侧；
为了少 20 个百分点的不确定度而丢掉安全侧不划算。**LibreNMS 的容量判据也是
「已消耗工时 / 可用工时 + 积压量」这个比值形态，不是耗时分位数**（§1.6），方向一致。

⚠ 另有一条独立佐证：**两批的逐轮全网中位几乎相同**
（A4′ 3.5–3.7 秒、10-16 3.6–3.8 秒）——
**「典型设备」的性能两批没变，差的全在少数设备贡献的额外时间上。**

#### 2.5.2 定案的五条

> **★ 2026-11-03 第二轮大改：整轮已取消，改为逐设备独立轮询。**
> 每台交换机在 Redis ZSET `netpulse:collect:due` 里有自己的 `NextPoll`；
> 派发器（beat 每 10 秒）把到期设备投成一个个 `poll_switch` 任务，
> **一台慢设备只占一个 worker 槽，不再拖慢其他台**。每台下一轮 = 本台起始 +
> `max(P, 本台耗时)`；`P` 仍是全局下限，v1 不做逐台周期。
> 因此本节以下的「一轮」「轮次锁」「barrier」叙述**只作为历史与既有判据的来历**，
> 运行期不再有整轮。逐设备后：`miss_rounds` 以"该台一次成功轮询"为单位；
> 跨设备移动/flap 改为 **2×P 时间窗口**（Redis `netpulse:collect:flap:{mac}`）；
> 可用性分母仍按窗口算，期望值改用该台自己的中位间隔；`task_runs` 一行/台/次
> （`collect_switch`），保留 180 天；`switches.poll_seq` 取代 `round_no` 驱动
> T1~T4 与负载降频。**没有全局快照了**：跨设备一致性只剩 2P 窗口。
> 落库幂等靠 `switches.last_poll_token`（同一 token 重试不重复推进 miss_rounds）。

> **★ 2026-11-04 写放大三项改造（灰度中，判据与实测见 `test/2026-11-03-per-device-write-amplification/`）。**
> 基线（2026-11-03 17:33 只读采样，77 台、`P=150`、W=19）：单次轮询 `settle.ledger_updated`
> 中位 **275 行 / p90 392**，`detection_events` **约 1140 行/分钟**、其中 **`mac_flap` 占 73.3%**
> （24 小时 289845 条，而 `unauthorized` 只有 51890 条）；`switch_ports.mac_count` 口径下
> **终端口 700 个 MAC / 非终端口 20160 个（非终端承载 96.6%）**。同期实际吞吐 **4.9 次/分钟**，
> 而 `P=150` 应有约 30.8 次/分钟（**完成率 16.1%**）、77 台里 **70 台到期未派**、峰值并发 16/19
> ——所以瓶颈是**单次轮询被写入拖长**，不是派发不公，这也否证了「加 `W` 能救心跳」。
> 三条判据：
> 1. **台账只写有终端位置的 MAC**（`settlement.is_terminal_place` 同一份判据）。**计数代替写入**：
>    `SettleOutcome.ignored_non_terminal` 进 `task_runs.message.settle`，「这台看到多少个不是终端的东西」
>    仍然可查。**`unauthorized` 事件一条不少**（AGENTS：`unauthorized` 只看白名单、与 `port.role` 无关，
>    告警照常产生），`switch_ports.mac_count` / `suspect_cascade` 也仍按**全部** sighting 数。
>    **硬判据（收错就出问题的那一条）**：位置**在本台**的行即使这一轮只在干道/上联被看到，
>    仍照旧复位 `miss_rounds=0` 并刷 `last_seen`——`P=150` 时离线阈值 `ceil(300/150)+1 = 3`，
>    「非终端一律不更新已有行」会让在线终端在三轮（约 7.5 分钟）内被写成 `offline` 并补一条假 `disappear`。
> 2. **2×P 抖动窗口只记终端位置**（`collect_worker.remember_sightings`）。**这一条不是性能项，是准入正确性**：
>    窗口按全量 sighting 记的时候，核心机 `Eth-Trunk1` 上看到的每一个 MAC 都会让接入机把它判成
>    `mac_flap`——**不改位置、不出 `unauthorized`、不投递阻断**，而汇聚机每 150 秒续一次窗口、
>    `2P=300` 秒内永不失效，等于把这些终端**永久**挡在准入之外。这是 W3-4（§4.5）在整轮里修掉的形状，
>    被 2026-11-03 的逐设备化重新引入；对照用例 `test_a_trunk_port_does_not_take_the_location`
>    只走整轮 `settle()`，所以当时没有红。
> 3. **`unauthorized` 与它的决策行按小时去重**（`netpulse/event_dedupe.py`，§27.4 补的那一条）。
>    每个未授权 MAC 每轮原本落**两行**（settle 侧一行 + 判定侧一行，`event_type` 是判定原因），
>    只去重一侧达不到目标。**去重只决定「要不要再写这行告警」，不决定判定**——
>    `plan_round` 吃的仍是全量事件，阻断投递时机、单台配额、护栏复核一概不受影响。
>
> **两条时序判据**（漏任何一条的后果是漏报，不是重复）：① 占键必须**晚于幂等栅栏**——栅栏不过的那一次
> 如果占了键，这一小时就再也没有这条告警；② 占键必须**与写库同生死**——`poll_switch_task` 整任务只有
> 一次 commit，`LedgerRace` 与任何异常都回滚整笔，所以 `event_dedupe.release()` 挂在两条回滚路径上。
>
> **灰度形态是名单不是布尔**：`COLLECT_TERMINAL_ONLY_LEDGER` / `COLLECT_EVENT_DEDUPE`
> （`netpulse/runtime_flags.py`），取值 `空=关 / all=全网 / 逗号分隔的 switches.id`，**代码默认关**；
> **改完要重启 worker**（环境变量只在进程启动时读一次，这一点与 `P` 不同——`P` 每台现读、不用重启 beat）。
> 开关状态与实际生效位随 `task_runs.message.write_amp` 下发，**「台账行少了」与「判定坏了」必须在读数上分得开**
> （§2.5 回落必须可见是同一条纪律）。

1. **统计量保留 P95，不换**（理由见上）。`W_rec = max(1, ceil(Load / 0.7))` 与
   `/0.7` 占用率目标**一并保持不变**。
2. **建议值取最近 `K = 3` 个独立测量批次的 `Load` 中位数**，单批次不再直接作为建议输入。
   **批次不足 3 个就只提示样本不足、不给出建议数**——与运行时
   `REPLICA_ADVICE_MIN_SAMPLES` 的处理一致。
   ⚠ **不拿 2 批凑一个中位数当定值**：现有两批的区间是 `10.034 … 19.020`（极差 **1.90×**），
   对应 `W_rec` 区间 **15 … 28**，取中位会落在 21 —— **离任何一个真实批次都有 6~7 个副本的差**。
3. **建议必须同时给出 `Load` 的 min / 中位 / max 三值**，不只给中位。
   **只给单值会把 7 个副本的不确定性藏起来**，而这条不确定性是环境造成的、不会自己消失。
4. **慢台数量升为一等现场指标**，定义
   **`慢台 = 该台 P95 > 2 × 该批全网 P95 中位数`**——**自相对**，
   不用绝对阈值（`> 30 秒` 换个网络规模就失效），随每批记录。
   实测：A4′ **27 台（35%）**，占 `ΣT_p95` 的 **83%**；10-16 **16 台（21%）**，占 **58%**。
   **它就是解释 `Load` 波动的那个变量**——慢台占比差 2 倍，而快台逐台只差 +10.4%。
5. **下调门槛**：`COLLECT_REPLICAS` 往下调，必须**最近连续 3 批**的 `Load` 中位数
   都低于当前值对应的那一档；**任一批偏高则维持不动**。
   ★ **这条借 Celery 的缩容抑制**：`worker/autoscale.py` 的 `scale_down()` 要
   `monotonic() - self._last_scale_up > self.keepalive`（`AUTOSCALE_KEEPALIVE` 默认 **30 秒**）
   才动手，且构造时直接 `assert self.keepalive, 'cannot scale down too fast.'`；
   `_shrink()` 遇 `ValueError: all processes busy` 也不缩。见 §1.6。

**⚠ 与本方案既定哲学的张力，要说清而不是绕开**：§一 直取「宁保守不冒进」，
按那条应该取**上界**（28）。取中位数是**效率侧**的选择。
选它的理由是三条同时成立：① `/0.7` 已经吃掉 30% 余量；
② **常态浪费与极端保护不该压进同一个数**——用上界会让绝大多数正常时段都多跑 13 个副本；
③ 坏时段已有专门处置手段（§2.5「积压当天可见」→ 人工加副本），
不必在**常态**配置里预先买保险。**第 5 条的下调门槛是这条选择的刹车。**

**★ 降频之后这五条的建议值要重算（2026-10-22，W2-1）**：上面五条是在
「**每轮全采 19 列**」的前提下测出来的（`Load(60)=19.020`、`W_rec=28`）。
§4.3.9 的旁路列降频把 `Σside` 压掉 78–81%（2537.6 → 470~590 秒），
**`ΣT` 变了，`Load` 与建议副本数就跟着变**——**19 这个已写入的 `COLLECT_REPLICAS`
是按旧口径定的，重新采一批逐台耗时之前不要把它当成新口径下的建议值**。
**降频不改变 §2.5 的算法**（P95、`/0.7`、三批中位数、慢台定义、下调门槛全部照旧），
**变的是输入**。重算要在**降频后的口径**下采 3 批 A4′ 样本（§15.2 第 2/3 项也还欠着），
**这是 W5-2 的内容，不在本轮。**

**★ 降频后的重算结果（2026-10-22 W5-2 落地，20 轮真机 + W 扫描）**：

**样本**：产品自己的手工轮，**77/77 成功、零失败、20 轮连续**（run 530–549），
锁用 `NETPULSE_HOST_LOCK=memory`（**排除 Redis 时钟跳变的干扰**，§2.4）。
**口径**：`T_round,i = mac + side`（§2.1：一个周期占用工人的秒数），
逐台 P95 取自 `task_runs.message.per_switch_sec`（§2.5.3 的运行时路径）。

| 项 | 值 |
|---|---|
| 整轮墙钟 | **中位 62.4 s**（min 59.7 / max 79.4） |
| `Σ(逐台 P95)`（n=20） | **1425.5 s** |
| 逐台 P95 中位 / max | 18.42 s / 36.63 s |
| **慢台**（P95 > 2 × 中位） | **0 台** |
| `Load(60)` / `Load(90)` / `Load(180)` | **23.76 / 15.84 / 7.92** |
| 按 `W_rec = ceil(Load/0.7)` | **34 / 23 / 12** |

**★ W 扫描实测（W=19 / 13 / 8，各 2 轮，`memory` 锁）——三条新事实**：

| W | 墙钟 | `ΣT` | 逐台中位 | `ΣT / W` | 墙钟 − `ΣT/W` |
|---|---|---|---|---|---|
| 19 | 67.2 / 67.3 | 920 / 951 | 11.3 / 11.5 s | 48.4 / 50.0 | **18.7 / 17.3 s** |
| 13 | 67.6 / 66.1 | 663 / 645 | 7.7 / 7.4 s | 51.0 / 49.6 | **16.6 / 16.4 s** |
| **8** | **65.5 / 69.4** | **407 / 432** | **4.6 / 4.8 s** | 50.9 / 54.0 | **14.6 / 15.4 s** |

1. **★ `W` 已经不是墙钟的瓶颈**——W 从 19 降到 8，**墙钟几乎不变（67 → 67 秒）**，
   而 `ΣT` **减了一半多**。**这与 10-16 / 10-20 两次实验同向（吞吐被打平），
   只是降频后更极端**（原来 W 8→19 还能快 1.21×，现在基本不快了）。
   **W 小的时候每台反而更快**（11.3 → 4.6 秒）——**并发是把自己和设备一起压慢**。
2. **★ `ΣT` 随 `W` 近似线性变化**（407 : 663 : 920 ≈ 8 : 13 : 19），
   所以 **`Load = ΣT / W` 是个不变量**（实测 48.4 ~ 54.0），
   **§2.5.2 第 1 条的 `W_rec = ceil(Load / 0.7)` 在「吞吐被打平」的前提下失去意义**——
   它隐含「`ΣT` 不随 `W` 变」，而实测证明它变。**算出来的 22–23 不是「墙钟需要几个工人」。**
   **要定 `W`，只能用实测墙钟。**
3. **★ 每轮有 14.6–18.8 秒的固定开销**（墙钟 − `ΣT/W`）：结算、落库、
   事务提交与 barrier 等待。**它不随 `W` 变化**——**采集部分可以被 `W` 吸收，
   这部分不能**。**它是 `P=60` 达不到的真正原因**：即使采集被完全吸收，
   墙钟下限仍是 **约 65–67 秒 > 60 秒**。
   **要压到 `P=60`，得先拆事务**（W2-3），而不是继续调 `W`。

   > ★ **第 3 条的归因已于 2026-10-28 更正（P0-2，`test/2026-10-28-p0-plan/lock_tail.py` E5）**。
   > 上面那句「固定开销 = 结算、落库、事务提交与 barrier 等待」**把大头记错了对象**：
   > 同一批轮次（`lock_mode='memory'` 的 29 轮）上做**纯计算**的派发模拟
   > （W 个工人「谁空取下一台」的 list scheduling，按随机顺序 200 次蒙特卡洛取中位），
   > `墙钟 − ΣT/W` 拆成两段：**负载不均中位 15.26 秒 + 真·固定开销中位 3.36 秒 = 18.62 秒**，
   > 与 W2-5 实测的 14.6–18.8 秒区间对得上。
   > **不均那 15 秒里没有任何 DB、没有任何 Redis**——它纯粹是「最后一台慢设备决定整轮墙钟」。
   > 模拟器可信度：MAC 段预测 31.50 秒 vs 真机数据重放实测 32.78 秒（+4%）。
   >
   > **后果（改的是杠杆排序，不改 `W` 的结论）**：
   > ① **拆事务最多值 3.36 秒，不是 16 秒**；
   > ② **把派发顺序从「按 `switches.id`」改成「按该台历史耗时降序」（LPT）值约 12.2 秒，
   > 而且几乎免费**——历史耗时就在 `task_runs.message.per_switch_sec` 里，不用新采；
   > （**这是离线仿真的预估，已被下方 2026-10-29 真机 A/B 削弱：折算到生产口径约 4 秒**）
   > ③ 按 ②，`P=60` 在 77 台 @W=19 上**重新变成候选**（62.4 − 12.2 ≈ **50.2 秒**），
   > 上面「`P=60` 达不到」这句**的前提已被削弱**，但**未经真机 A/B 复测，本版不据此改 `P`**；
   > （**2026-10-29 真机 A/B 后已定案：`P=60` 不再是候选，见下框**）
   > ④ **W2-5 事实 1「加 `W` 不救墙钟」仍然成立**——LPT 改的是**同一个 `W` 内部**的派发顺序，
   > 与加副本数是两个动作，**不要混**（把它当成「加并发」的翻案是误读）。
   > **真机 A/B 已做完（2026-10-29，D19）**：同一窗口、固定种子随机分配，各 8 轮（1 轮预热另计），
   > `W=19`、`ENFORCE_MODE=off`、每轮先拿全局轮次锁。基线臂把 `collect_worker.dispatch_order`
   > 打成返回空列表（= 原来的 `switch_id` 升序），**不新增产品开关**；LPT 臂走真实实现。
   > **LPT 墙钟中位 282.72 秒 vs 基线 301.38 秒，快 18.66 秒（6.2%）**；
   > 两臂成功台数中位 **76.5 / 76.0**，没有覆盖损失。探针与落盘见
   > `test/2026-10-28-p0-plan/lpt_ab_probe.py` / `lpt_ab_probe.json`。
   > **判定：LPT 保留（已落地，无开关），`P` 仍维持 90。**
   >
   > **为什么这个结果不能用来把 `P` 压到 60**：这一轮跑在**被 IDE 压到约 80% CPU 的 4 核开发机**上
   > （`W=19` 个工人 + GIL 争用），两臂墙钟落在 **280–337 秒**，是生产口径 62–69 秒的 **4–5 倍**。
   > **绝对值因此不可与生产口径混用，只有臂间相对差可用**；若收益按轮长等比例缩放，
   > 生产口径下大约只对应 **4 秒**（6.2% × 62.4），远小于上面估的 12.2 秒，
   > `62.4 − 4 ≈ 58 秒`，**贴 `P=60` 仍无余量**。
   > 要把 `P` 压到 60，得在**空载机器**上重跑同款 A/B，或先按第 ① 条拆事务把固定开销压下来。

**★ 结论与拍板建议（2026-10-22）**：

- **`P` 取 90**。实测墙钟 62–69 秒，余量 21–28 秒；**`P=60` 在现架构下达不到**
  （固定开销 16 秒 + 采集约 50 秒）。
  **2026-10-29 D19 复核后维持 90**：LPT 派发顺序在同一窗口 A/B 中快 18.66 秒（6.2%），
  但轮次跑在 CPU 饱和的开发机上（绝对值被放大 4–5 倍），**折算到生产口径只有约 4 秒**，
  不足以把 `P=60` 的余量补出来（见上方 A/B 框）。
- **`COLLECT_REPLICAS` 维持 19 不动**。**下调门槛按字面不满足**：
  窗口切 3 批的 `Load` 是 **14.17 / 14.97 / 19.04**（批内 6/6/8 轮，**逐台 P95 样本不足，
  只能当参考**），**都高于 `19 × 0.7 = 13.3`**。
  **但要说清这条门槛在本场景的适用性问题**：它的立意是「坏时段不许减副本」，
  而**现在的 `Load` 高恰恰是因为 `W=19` 把设备压慢了**（`ΣT` 从 W=8 的 407 涨到 920），
  **不是环境差**。**要下调 `W`，得先给 §2.5.2 第 5 条补一条适用条件**——
  「`Load` 高但实测墙钟没超 `P` 时，`Load` 的高来自并发压慢，不构成拒绝下调的理由」。
  **这是拍板项，本轮不擅自改规矩。**
- **给 `P=60` 留的杠杆已经量出来了**：`W=8` 的墙钟与 `W=19` 相同，
  而 `ΣT` 减半 → **设备侧压力小一半**。将来若拆完事务把固定开销压下去，
  **`W` 往下降是安全的方向**（与「加并发救 SLA」相反）。
- **要按 §2.5.2 出定案建议值，还差样本**：3 批各 ≥20 轮 = **60+ 轮**
  （本轮 20 轮只能给出**单批**参考值）。§15.2 第 2/3 项（4-1）也还欠着。

**★ 周期采集已接线（2026-10-22，W2-4）**：`P` 的存储与 beat 的注册都落地了，
**其中修掉了两个此前从未暴露的缺陷**——它们只有在真开 beat 时才会显形：

1. **`beat_schedule()` 函数存在但从来没有被调用过**。原来 `celery_app.py` 写的是
   `app.conf.beat_schedule = {}`，而那个返回任务的函数是**死代码**：
   **即使 `SNMP_COLLECT_ENABLED=1`，beat 也从不注册任何任务**，周期采集根本不会自动跑。
   **「函数存在」不等于「函数被用上」。**
2. **`collect_tick` 没有把主密钥传下去**。手工轮由 Web 进程带着 `keys` 启动，
   而 beat 轮是**另一个进程、另一套初始化**——`tick(session=session, enabled=True)`
   没传 `keys` → worker 解不出凭证 → **77 台全部失败**
   （`TypeError: 'NoneType' object is not iterable`，`wall=0.361` 秒）。
   **「手工轮跑得通」不等于「beat 轮跑得通」**——这条路径此前从没跑过。
   修法：`collect_tick` 自己 `load_master()` + `load_keys()`
   （**按 `__file__` 算绝对路径，不依赖进程工作目录**）。

**`P` 的存储**：与 `COLLECT_REPLICAS` **同一个文件**
（`backend/.runtime/collect_replicas.json`，形如 `{"value": 19, "period_sec": 150}`）——
两者都是运行参数，**都不进表**（§7.2 的表清单不因它们增加）。
**单机部署的真相来源就是这个文件（2026-10-30 拍板，P3）**；Redis 键
`netpulse:COLLECT_REPLICAS` / `netpulse:COLLECT_PERIOD_SEC` 只在多实例部署时才是真相，
**两种存储不要同时改**——`FileReplicaStore` 与 `RedisReplicaStore` 是同一接口的两个实现，
`configured_workers()` / `configured_period()` 只读调用方传进来的那个。
**默认 `W=8`、`P=90`**（本节实测口径），`P` 范围 `[30, 3600]` 秒，**与副本数同一条纪律**：
不确认不写、写前写审计（`collect_period.confirm`）。

**回落必须可见（2026-10-30，A6）**：`stores.workers_state()` / `period_state()` 除了值
还返回 `source`（`stored` / `default_fallback`）与 `default`，由
`GET /api/v1/wizard/replicas/current`、`GET /api/v1/wizard/period` 原样下发；
`GET /api/v1/collect/freshness` 带 `params_source`，页面在回落时显式提示
「采集周期 P 用的是默认值」。**为什么值得单列一条**：回落到 8 / 90 时，页面上
「没人配过」与「人工确认过 8」长得一模一样，而横幅上的「阈值 = 2 × P」会
被读成实测结论——2026-10-30 定 `P=150` 之前，界面上根本看不出 `P` 是 90 还是没人配。

**跨进程的一轮互斥（W2-4；2026-11-03 改为单入口后**降级为纯保险**）**：两轮同时跑的后果
**不是「多采一遍」**：**同一轮的 MAC 数据会被算两次**，`miss_rounds` 推进两次 →
**在线终端被误判离线**（§4.5）。所以轮次仍只有一把跨进程的全局锁（Redis 键
`netpulse:collect:round`，释放用 Lua 比对持有者）；拿不到就是 `round_busy`，
**不排队、不叠加**。Redis 不可用时回落进程内锁（**只在单副本部署下安全**）。
**2026-11-03 起采集只有一个入口**：beat 看门狗投 `collect_tick` → 锚定排程
（`collect_schedule.py` 的 `due` 键）。前端两个「跑一轮」按钮**不再并行跑轮**，
只置催采标志（`netpulse:collect:urge`），当前轮结算后立即投下一轮（gap=0 一次）。
**这把锁因此从"必需品"变成"保险"**——挡的是残锁、`kill -9` 后的宽限期、
以及未来任何第三入口；**接线仍由测试钉住**（见下）。

**★ 这把锁没有业界参照，是本方案结算模型的产物（2026-11-03 补，依据 §1.6 的 NPM 逆向留档）**：
NPM 的排程是**逐实体**的——`Pollers` 表里一行 = 实体 × PollerType × 周期，靠 `Interfaces.NextPoll`
与 `ScheduledTask.GetNextRunTime() = LastRunTime + Interval` **锚在上一次结束**，
**它没有"轮次"这个单位**，所以不存在"同一轮数据被算两次"这件事，也就不需要轮次互斥。
本方案的 `miss_rounds`、离线阈值 `ceil(MAC_AGING_SEC/P)+1`、可用性分母（= 实际尝试的轮次）**全部以"一轮"为结算单位**，
这把锁是随之而来的必需品——**不是业界都漏了，是我们选了轮次模型才有的这道题**。
**B16 已拍板并落地（2026-11-03）：锚定排程 + `P` 下限**。原固定 tick 的代价量过：
本机一轮 214~239 秒、间隔被钉在 `2×P=300` 秒、利用率约 75%（§5.6 ① 验收读数）。
现在下一轮 = 上一轮**起始** + `max(P, 轮长)`（结算后 `max(0, P−轮长)` 投出）：
轮长 ≥ `P` 时**跑完即投**（2×P 的量化空档消失），轮长 < `P` 时**保持 `P` 节奏**。
**关键取舍**：间隔恒 ≥ `P`，所以按轮计的 `offline_miss_rounds` 与租约公式**不需要重算**
——这一版刻意选成不改口径。**但「其余判据一律不改」当天就被线上读数推翻了（2026-11-03 补正）**：
`age > 2×P` 与覆盖率 `expected=window/P` 建立在「每 `P` 一轮」这个**近似**上，而实际间隔是
`max(P, 轮长)`。本机 `P=150` 而一轮实测 234~630 秒，于是**阈值比一轮本身还短**：
横幅 100% 常亮、77/77 行降成「采样过期」、`collect_stale` 每小时 77 条（24h 1848 条）、
Webhook 每小时推一条假停摆，而覆盖率恒 43.6% 低于 50% 门槛 → **三列可用性在正常运行时整块不显示**
（读数与判据推导见 §26.3、§26.5 与 `test/2026-11-03-schedule-stale-copy/`）。
现在的口径：**这两条判据的分母改成实测节奏**（阈值用「最长轮」保守上界、覆盖率用「中位轮」典型节奏，
同一个 `collect_health.interval_state()` 出两个数），`P` 仍是两者的下界。
实现落点：`backend/netpulse/collect_schedule.py`
（`due` / `urge` / `inflight` 三键 + `claim` / `finish` 两条 Lua），beat 降级为
**固定 10 秒看门狗**（`COLLECT_WATCHDOG_SEC`，不用自链式 `apply_async`——链在
「结算完成、还没入队」之间 worker 一崩就永久断掉）；`P` 每轮结算时重读，
**改 `P` 不再需要重启 beat**（`SNMP_COLLECT_ENABLED` 仍是 import 时读，开关切换仍需重启）。
`inflight` 的 TTL 与轮次租约同口径——**小于轮长上界会让 `finish` 的 token 比对失效**，
due 不更新，锁一放开就立刻重跑，`P` 下限被击穿。决策记录与重开条件见
`test/2026-11-03-solarwinds-npm-polling/NOTES.md` B16。

**★ 这把锁的租约与续租（2026-11-02 补，§5.6 ① 落地）**：原先两个入口各写一份
`max(180, 2 × P)` 且**没有任何续租**——`P=150` 给 300 秒，而本机实测轮长上界 517.9 秒，
于是同一批 40 个有效轮里 **19 次两轮并行、最大重叠 190.6 秒**（详见 §5.6 ①）。
现在租约由 `collect_health.round_lease_sec()` **现算**（`max(180, 2×P, 近 40 个有效轮最长轮长)`，
夹在 1800 秒以下；**上界不写死**，写死等于把一次实测当永久结论），
有效轮要过三条判据——`settled` 且有 `duration_sec`、**覆盖在册目标一半以上**
（与 `dispatch_order` 同一口径，**专防单台探针轮把 `max` 顶到上限**）、非全失败；
**读不到就退回 `max(180, 2×P)`，绝不因为算不出上界而挡住这一轮**。
续租由 `RoundRenewer` 每 10 秒一次，**只有真的拿到 Redis 那把 key 才启动**（降级的那一把不是真锁）。
**副作用要认**：租约变长意味着进程被 SIGKILL 后**残锁最长 30 分钟**（`cap_sec` 决定），
期间 beat 每 150 秒拿一次全是 `round_busy`——**不许为此在启动时清理锁 key**，
那会删掉别人正在跑的轮次的锁（§2.4 第 1 条）。见 §11.1。

**★ 这套接线必须显式传（2026-10-30 修掉 beat 侧漏传；2026-11-03 单入口后只剩一条）**：
`celery_app.collect_tick()` 要把 `RoundLock(redis_client())` **与** `CollectScheduler` 一起传给 `tick()`。
`tick()` 的 `round_lock` 缺省值是 `process_round_lock()`，**它的 `client` 是 `None`，
只在同一个进程里互斥**；而 worker 是 `concurrency=2`，两个 tick 落在两个子进程里就
**各自拿到自己的进程内锁 → 两轮真的重叠**。
**2026-10-30 停摆演练补跑时实测到一次**：06:22:41 与 06:23:48 两轮并行，
前一轮 15 台、后一轮 37 台记 `drop: not_ready / per-host lock busy`
（per-host 锁挡住了数据串写，所以没有真的把 `miss_rounds` 推两次，但那一轮是残轮）。
**这条缺陷的单测曾经全绿**——`TickMutexTests` 都自己构 `RoundLock(fake_redis)` 传进去，
测的是「锁给对了会挡住」，**测不到「`collect_tick` 到底传没传」**（与 §4.3「`load_inputs`
漏搬 trunk 列」同一类静默失效）。现在由 `tests/test_collect_beat.py::CollectTickWiringTests`
钉住，**撤掉那行传参即红**。
**同一形状在 2026-11-02 又出现了两次，所以每条接线各钉一遍**（`RoundLockWiringTests`）：
① 租约必须走 `round_lease_sec()`（**旧写法在 `collect_shell.tick()` 与已删除的
`manual_collect._run()` 里是两份复制粘贴**——这也是单入口的直接收益）；
② 锁本身要交给本轮（`run_collect_round(round_lock=...)`），否则续租失败时没人挡住 `enforce`；
③ `schedule` 必须传（2026-11-03）——**漏传会绕开 `due` 闸门**，看门狗每 10 秒开一轮，
`P` 下限直接击穿，而现象只是「轮子变密」，不看不出来。

**真机验证（2026-10-22 17:46）**：Celery worker + beat 实跑，
`P=90` 准时触发（`Scheduler: Sending due task collect-huawei`），
一轮 **61.35 秒、77/77 成功、零失败**（`task_runs` 一行 `ok`），
第二次触发同样准时。**开发机上的 worker 必须用 `--pool=solo`**——
Windows 下 Celery 的 spawn 池会报 `PermissionError: [WinError 5]`（平台问题，与本方案无关）。

**顺带记一条**：`ENFORCE_MODE` 仍是默认 `off`，**开着周期采集时不会下发任何命令**——
判定照做、事件照记，但**一条 SSH 都不开**（§5.6.1）。
**但采集轮一直跑的时候不要在同一库上跑批量写**（含单测）：
§4.3.8 记过「7.2 秒拖到 435.9 秒」的副作用，**周期采集把这个副作用变成常态**。

#### 2.5.3 运行时的建议（`task_runs` 24h 窗口）同样要给区间

运行时那条路径与离线实测**不是同一个不确定度来源**：
24h 窗口天然跨很多个环境，**本身就起到了「多次测量取中位数」的作用**，
而单台样本数远多于 20，所以逐台 P95 的估计也稳得多。
**因此离线实测那条「加样本量没用」的结论不能照搬到这里。**

仍要加两条：① 建议里**同时展示窗口内逐轮的全网中位与慢台数**（可从 `task_runs` 现算，**不新增表**）；
② 下调门槛（第 5 条）对运行时建议**同样适用**。
  n=3 的那个复算值（`Load` 5.350 → 5.746）**不可用**：
  n=3 时「P95」取到的是样本最大值，与 n=20 的第 95 百分位**不是同一个统计量**
  （§15.1 已批过一次「n=3 不是 P95」）。

**`task_runs` 的实际写法（2026-10-20，计划 2-3）**：一轮一行，`switch_id` 为空，`status` 取三种：

- `ok`：barrier 收齐且没有失败、超时、丢弃、不可达；
- `partial`：已结算，但有非成功终态，**逐台原因在 `message.failed` 里**（`switch_id` / `terminal` / `reason` / **`detail`**）；
- `incomplete`：barrier 没收齐、本轮**没有结算**。**不能记 `ok`**，否则「轮次成功率」失真。

`round_busy` / `no_switches` 这类没投递的请求**不写行**——那不是一轮。`message` 另记 `counts`（按终态计数）、`duration_sec`、`settled`。

**`message.failed[].detail` 是归因的唯一线索（2026-10-22 补，W1-4）。** `collect_round._one` 早就把异常原文截到 300 字符收进 `skipped[...]["detail"]`，但 `record_round` 组装 `failed[]` 时**只留了 `reason` 就丢掉了它**。后果是同一个 `partial_walk` 在库里长得一模一样——它可能是「哪一列、`stop_reason` 是超时还是设备报错、`error` 原文是什么」的任意一种（§4.3.3 的三种失败本来就同形）。2026-10-21 连续 5 轮 `3172` 都是 `partial_walk`，`per_switch_sec` 只有 `{"mac": 16.3, "side": null}`，**事后完全查不出是哪一列残的，只能再开一支探针去猜**——而 AGENTS 要求的顺序恰恰是先看已有证据。`detail` 现在原样带出，**不新增列、不新增表**。

**3172 那 5 轮的结论（2026-10-22 复跑，**不复现**）**：走产品自己的手工轮路径跑了一轮，`ok`、**77/77 成功**、176.677 秒，3172 的 `per_switch_sec` 是 `{"mac": 2.318, "side": 12.205}`——正常。失败实际集中在 10-21 03:33 与 07:35–07:54 这个**约 20 分钟的窗口**内（02:23 那轮它是正常的 `{"mac": 2.354, "side": 9.909}`），窗口内 `mac` 约 16.3 秒、`side: null`，即 **MAC 分支慢并残表、旁路列根本没跑到**。三条都不许外推：**没修任何东西，不能说「已修」**；**也不能反过来说「这台稳定」**（一个 20 分钟窗口本身说明它会降级，只是原因未定）；复现不了的差异默认先怀疑探针与本机路径（本次连探针都没换，只换了时间）。这与 §4.3.1 对同一台 ENTITY 超时的定性同向：**一次抓取只反映那几秒的设备状态**。

**逐台耗时已落库（2026-10-20，3-1）。** 每台的 `mac` / `side` 秒数写进 `message.per_switch_sec`（键是 `switch_id` 的字符串），`side_skipped` 记本轮旁路列被整台超时截断的台数。**不新增表、不新增列**；77 台约 4 KB。§2.5 的按台 P95 用这一份，**整轮 `duration_sec` 除以台数是均摊值，不是单台 P95**（§15.1 批过同一类统计量混用）。

> **⚠ `duration_sec` 曾经恒为 0.0（2026-10-20 真机复测发现，已修）**：HTTP 入口的 `clock()` 是 **naive UTC**（`utcnow()` 去掉了 tzinfo），而轮次收尾用的是 **aware UTC**；两者相减抛 `TypeError`，被 `_duration` 的兜底吞成 `0.0`。**`started_at` / `finished_at` 两列一直是对的**，所以只看两列看不出问题——那台 19 分 26 秒的轮次记的是 `0.0`。修法是先把两端归一化成同一时区再相减；单测直接钉住那个真实轮次（1166 秒）。**「时间戳对、时长是 0」要当成缺陷，不是「没有时长」。**

**⚠ 采集并发不可加（2026-10-16 实测，回答「能不能加大并发缩短采集」）**：

| | 并发 3 | 并发 12 |
|---|---|---|
| 墙钟 | 303.1 s | 191.5 s |
| 加速比 | — | **1.58×**（而并发是 4×） |
| 逐台 P95 | 基准 | **中位 +167%**，最差 **+822%** |
| 未改动列 | 基准 | **全部 +99% … +263%** |
| 作废轮次 | 0 | 0 |

**加速比远小于并发比 = 吞吐被打平**，这是链路或共享资源饱和的特征，
**不是设备被打爆**（作废轮次 0、77/77 都有有效样本）。
**结论：不能加并发。** 加并发省不下多少时间，却会把**每一台**的耗时都拖慢——
而 `Load = Σ(T_round,i) / P` 用的是**每台**耗时，
**拿被并发挤慢的数去替换 `19.020` 会悄悄低估真实负载。**
所以任何缩短采集时间的想法都不能走「加并发」这条路。

> **2026-10-20 第二次确认（旁路列）**：`W` 8 → 19 时整轮只快 **1.21×**（232.1 → 192.5 秒），而逐台秒数之和反而上涨——MAC `Σ` **307.1 → 404.5（+32%）**、旁路列 `Σ` **1215.4 → 2245.3（+85%）**。**两份独立样本方向一致**：`W` 能带来一点墙钟收益，但**上限在设备侧**，继续加只会把 `Load` 推高。**`COLLECT_REPLICAS` 是按「一台设备一轮要在 `P` 内跑完」配的，不是「越大越快」的旋钮**；本次写入的 19 见 §2.5 的实测说明。
**FDB 行数解释不了 `T_snmp`，不得按表大小外推。** 实测 821（S5700S，MAC 393 行）一轮
17.42 秒，852（S5720S，MAC 410 行）一轮 2.79 秒——**行数更少反而慢 6.2 倍**；
406 与 819 同为 S6730，MAC 470 行与 39 行，耗时只差 1.5 倍。
耗时由 agent 的每包响应决定，不由表的大小决定。**§15.1 要求测的「>5000 条 FDB 的设备」，
其耗时不能从现有样本按比例外推**，只能等真的遇到那台设备再测。

**`T_onboard = 15` 秒的位置要说清**：它是向导占位，不是 `T_snmp`。
实测中位数 2.79 秒，15 秒约为其 5.4 倍，属「多数设备的宽上界」；
但**实测最慢的那台（821，17.42 秒）已经超过它**，所以 15 秒不是全网的上界。
按实测最慢一台算，200 台 / `P` = 60 需要 **88** 份，比向导初值的 72 还多——
**「初值偏宽」只对中位数成立，对尾部不成立。** 向导用 15 秒预填初值，
按 §2.3 各档默认 `P` 下是 8 / 18 / 48。这三个数不是建议值，见 §2.5。
worker 仍要跑完这些 walk，只是它们不占 SSH 的 `K`。

### 2.3 分档 SLA

发现延迟的定义仍是 §2.1：`S ≤ P` 时最坏就是 `P`。SNMP 主路径在 §2.5 的样本够用之前，没有建议 `W`，也没有可对外的发现延迟承诺。向导按 15 秒占位预填，20 / 50 / 200 台在本表默认 `P` 下是 8 / 18 / 48。这三档是初值，不计入这里。

下面这张表保留 V6 已经核算过的数字，名称改为 **CLI 回退包络**：每台每轮仍要一次 MAC SSH、`T = 4s`、`K(P) = 1 + P/1800 + P/3600`。它只在「全网都退回 CLI」时使用。此时每台 `T_round = T × K(P)`，与 §2.1 是同一式。建议 `W` 取 `ceil(N × T × K(P) / P / 0.7)`。

| 纳管规模 | 端口数 | `P` | `K` | 理论 `W` | **建议 `W`** | `S` | **发现延迟（最坏）** |
|---|---|---|---|---|---|---|---|
| ≤ 20 台 | ≤ 500 | 60s | 1.050 | 1.40 | **2** | 42s | **≤ 2 分钟**（上界 = `P`） |
| ≤ 50 台 | ≤ 1500 | 60s | 1.050 | 3.50 | **5** | 42s | **≤ 2 分钟**（上界 = `P`） |
| ≤ 200 台 | ≤ 5000 | 90s | 1.075 | 9.56 | **14** | 61s | **≤ 2 分钟**（上界 = `P` = 90s） |
| > 200 台 | — | — | — | — | 不给建议值 | — | 先按公式核算，再做 §15.2，通过前没有承诺 |

20 台与 50 台的 `P` 相同且 `S < P`，发现延迟上界相同。超过 200 台不在本表给出 `W`，避免两套数字里有一套被当成已经承诺的配置。

阻断下发不放进这张表。口径只在 §2.4，不写固定的 5–15 秒。

**并发度是 SLA 的前提，不是运维可选项。** 全网 CLI 回退时，worker 数不得低于本表建议值。SNMP 主路径不适用这张表。`T` 或 `K` 实测变大后必须重算，重算前原承诺失效。

### 2.4 阻断下发与锁等待（V6-P1-1）

- 阻断任务走独立的 `enforce` 队列，不跟采集任务排同一条队列。
- 采集队列有容量上限。超限时丢弃低优先级设备的本轮采集，并计数告警。丢弃的设备不更新 `miss_rounds`（§4.5）。「低优先级」定义为：`last_collect_time` 更新的设备先被丢弃，从未采集成功的设备最后丢弃。
- **不抢占正在运行的采集会话。** Celery 取消不了已经阻塞在 Netmiko 里的 SSH；强行断开会把 VTY 留在配置视图。抢占不进入本方案。
- 同一交换机同时只有一个会话，靠 Redis per-host 锁。锁的值是持有者标识，释放时核对标识，避免误删别人的锁。
- 锁租约 `LOCK_TTL = COLLECT_TIMEOUT_SEC + 15`。`COLLECT_TIMEOUT_SEC` 默认 **60**（单次采集超时，**2026-10-16 拍板由 30 上调**，依据见下方警示框：A4/A4′ 两轮实测 >60 秒的轮次全网为 0，60 盖住全部实测轮次；`LOCK_TTL` 随之 75）。续租放在独立定时任务上，每 10 秒一次，直到会话结束。执行 Netmiko 或 SNMP 的线程不负责续租。只有进程不再续租（崩溃）时，锁才在一个 `LOCK_TTL` 后过期。续租失败就停止写设备。超时必须先关掉 SSH 套接字，再由同一持有者释放锁。不允许会话还活着、锁已经过期（V6-P1-9）。per-host 锁和 §二十一 的票据锁都按这一条续租。

  > ⚠ **默认值 30 在本批次固件上偏低，两轮实测都证实（2026-10-14 A4 / 2026-10-15 A4′）。**
  > A4′（`snmp_timeout=8` / `retries=1`，72.3 分钟、77/77 台有样本）：77 台的单轮 P95
  > 中位 4.27 秒，但**20 台的 P95 已超过 30 秒**（最慢 2880 达 **55.67 秒**），
  > 集中在 `S5735S-L24P4S-A2` 一批慢设备（287x–289x）与 407（YunShan V600）上；
  > A4（4 秒口径）当时是 15 台 / 51.1 秒——**放宽超时后慢轮只会更长，方向证实**。
  > **超 30 秒的轮次全网占 2.8%（43/1515），不是「每轮都超」**（原写「这些台每轮都会
  > 被判超时」不成立，已按实测更正），但它们集中砸在慢台上：按本节规则，超时轮
  > 不更新 `last_collect_time`，这些台的常驻终端就拿不到 MAC 结算、`miss_rounds`
  > 也不推进（§4.5），表现出来是「这一片区域的准入判定整体失效」，
  > 而不是「几台设备采集失败」。
  > **两个口径下都没有一轮超过 60 秒**（A4 与 A4′ 的 >60 秒轮数均为 0，全局最大 55.67），
  > 所以 `COLLECT_TIMEOUT_SEC=60` 能盖住全部实测轮次。
  > **2026-10-16 已拍板：定 60，`LOCK_TTL` 随之 75**（用户确认；「先重测再定」这道
  > 前置条件由 A4′ 满足，留更大余量的方案落选——90 只在将来出现 >60 秒实测轮后才重议）。
  > 本条是规格默认值；一期不启用周期采集（`SNMP_COLLECT_ENABLED` 默认关），
  > 实现采集时按此默认值落地。
- **阻断到达时若锁被占用：立即记 `host_lock_busy`、本轮不判、下一轮重判**。不等待、不排队，也不等「租约刚好到期」来抢同一台还在采集的设备。**未授权终端最坏被推迟一个周期 `P`（默认 90 秒），不是一次 `COLLECT_TIMEOUT_SEC`（60 秒）。** 这句是 **2026-10-29 拍板（D17）**按实现改写的结果：原正文写「等待到持有者释放」，而产品里从来没有这条路径。

  > ★★ **口径分歧已拍板：承认现状、改文档（2026-10-29，D17）。**（`test/2026-10-28-p0-plan/lock_tail.py`）
  > 实现里**没有任何等待**：`RedisHostLock.try_acquire()` 就是一次 `SET NX`，拿不到**立即** False；
  > 读侧 `raise FetchNotReady("per-host lock busy")` 让这台**本轮直接放弃**（`collect_worker.py:388`），
  > 写侧记 `result='skipped'` + `reason='host_lock_busy'`、**本轮不下发**（`:924-936`），
  > `host_lock.py` 全文**没有等待辅助**（对照 `stores.py` 有带超时的 `wait_for_acquire` 语义）。
  > **所以对外的承诺必须二选一**：
  > ① **承认现状**——把本节与 §15.2 第 3 项的「等待」改成「立即 busy、本轮跳过、下轮重判」，
  > 后果是**未授权终端最坏被推迟一个周期 `P`（90 秒）而不是 60 秒**，这句要一并改写；
  > ② **照规格补实现**——加 `wait_for_acquire(timeout_sec)`，超时后仍按 busy 处理。
  > **两条都对运维语义有影响。2026-10-29 用户拍板取 ①：不改代码，改本节与 §15.2 的措辞。**
  > 理由：补 `wait_for_acquire(timeout)` 会把「采集进行中」变成「下发挂起」，
  > enforce 线程被一台慢设备占住，风险大于收益；而「这台本轮不判、下轮重判」
  > 对运维是可解释的，代价只是最坏晚一个周期。
  > **实现侧因此不需要任何改动**——`try_acquire` 的非阻塞语义就是产品语义。
  >
  > **顺带量到的三个数**（同一次实验，Redis 7.4.11 原生 Linux、77 台真实 `per_switch_sec` 重放）：
  > 锁的**固有开销**：每台一次内联往返（`acquire + release`）**均值 1.3 毫秒**，
  > **一轮 77 台合计 0.10 秒**（期望口径；p95 0.25 秒、max 上界 0.30 秒；
  > 把平均 0.44 次续租也算进去是 0.12 秒），占实测每轮固定开销 14.6–18.8 秒的 **0.6%–1.8%**
  > → **锁不是墙钟的瓶颈**；
  > ★ **口径提醒**（本轮自己踩到的）：`n = 77` 时 nearest-rank 的 **p99 就是第 77 位 = max**，
  > 同一个量在同一天几次重放里 max 口径跳到 **0.3–1.2 秒**（其中一次还叠加了并发运行的探针）。
  > **所以这条只报「均值口径 + max 上界」两个数，不报 p99**——
  > 结论对量级不敏感：**无论取哪个口径都远不足以解释那 42 秒**。
  > **因此「memory 锁轮次中位 62.65 秒 vs redis 锁 104.85 秒」那 42 秒不能归因给锁**
  > ——最坏上界 1.2 秒也装不下 42 秒，且 10-26 08:31 的 redis 轮只要 63–64 秒，与 memory 批同量级。
  > **争抢漏采率**：单副本重放 busy=0（对照组干净）；两副本整轮重叠时 busy **29%**、
  > 每副本各漏采 22–23 台（**这一形态本应由 §2.5.2 的全局轮次锁挡住**，per-host 锁是第二道）；
  > 采集轮进行中、下发去抢 20 台 → **下发侧 busy 10%**（采集侧 0，因为下发只短暂持锁）。
  > **续租单遍**：`Renewer._loop` 是**串行**扫自己持有的锁，单遍最大 0.05 秒 ≪ 10 秒节拍。
  > ★ **扫描对象是「在飞的台数 = `W`」，不是台数 `N`**（一轮里同时被自己持有的锁 ≤ 工人副本数），
  > 所以**这条节拍与网络规模无关**，200 台也不会把它顶到 10 秒以上。

  > ★ **per-host 锁的覆盖范围原来只到 MAC 段（2026-10-28 读代码确认）——2026-10-29 已补齐（D18）**：
  > `fetch_switch` 在 `_walk_mac` 之前 acquire、`finally` 里 release（`collect_worker.py:388/:422`），
  > 而旁路列整段 `collect_side_blobs(...)`（`:1148`）**签名里没有 `lock` 参数，完全不拿锁**。
  > 影响有两处，都要认账：
  > ① **跨进程重叠时旁路列会被双采**——§2.4 的立论是「两副本各采一遍会把设备侧打慢」，
  > 而 §4.3.9 降频之后旁路列正是 `T_round` 的大头（实测 `mac` 3.9s vs `side` 6.1s 的口径下，
  > 全库 redis 轮次 `mac` 中位 4.4s、`T_round` 中位 10.2s）。**保护没盖住大头。**
  > ② **`COLLECT_TIMEOUT_SEC` 与持锁时长不是一个段**：它分段各包一次（`:374` MAC 段、`:463` 旁路列段），
  > 所以 `T_round` 可以合法地超过 60 秒（实测最大 63.03 秒），**这不是「超时被击穿」**；
  > 而锁真实覆盖的 MAC 段最大 29.47 秒 < 60 秒。**引用 §2.4 那个判据时要按 MAC 段读。**
  > **①已拍板补锁并已落地（2026-10-29，D18）**：`collect_side_blobs` 新增**必填关键字** `lock`
  > （显式传 `None` 才是「不要锁」，离线调度夹具这样用），段内按台
  > `try_acquire` → 续租登记 → 取数 → **查 `renew_failed`** → `finally` 释放，
  > 与 MAC 段完全同一套语义；拿不到锁按 `side_walk` 跳过（不重试、不等待），
  > **不影响 MAC 结算**（旁路列本来就不是结算输入）。
  > **量化（`test/2026-10-28-p0-plan/lock_coverage.py`，只读 14 个 redis 整轮）**：
  > 逐台中位 `mac` **4.74 秒**、`side` **5.31 秒**，锁覆盖占比中位 **46.5% → 100%**
  > （增量 53.5%）；`Σmac = 349.2 秒`、`Σside = 435.5 秒`。
  > **口径仍是分段**：`COLLECT_TIMEOUT_SEC` 对两段各包一次，持锁总时长（mac+side）
  > 可以超过 60 秒，这不是超时被击穿；`LOCK_TTL_SEC=300` 继续盖得住。

  > ★ **`LOCK_TTL_SEC=300` 的前提已在 Linux 上消失（2026-10-28 重测）**：
  > 300 秒的唯一理由是 2026-10-26 实测到的 Docker/WSL2 Redis 时钟跳变 116.7 秒。
  > 迁移后在原生 Linux + Redis 7.4.11 上重测：应用与 Redis 的时钟差 **≤ 0.001 秒**、
  > 6 次采样极差 0.0006 秒、`evicted_keys=0`。**按判据 `TTL > 采集超时 + 跳变窗口`，
  > 今天只需 > 60 + 0.001 + 15 ≈ 75 秒。**
  > **300 属过度保守但无害**，唯一代价是**持锁进程崩溃后该台最长 5 分钟采不到**。
  > **2026-10-29 拍板（D16）：维持 300，不改值。** 依据：前提确实消失了，但下调只换来
  > 「崩溃后少占一会儿锁」，代价是把一个**环境事实**写死进常量，后人容易当硬要求；
  > 而「116.7 秒跳变」已在下面标注为 Windows 时代。**按判据仍要求 `TTL > 60 + 跳变 + 15`，
  > 300 满足且无副作用。**

**★ 跨进程 per-host 锁的落地形态（2026-10-22，W2-2）**：

| 项 | 定案 |
|---|---|
| **两层锁都要拿** | **进程内锁 + Redis 锁**。进程内那层挡住**同一个进程**里的两条路径（采集轮与阻断下发）同时动一台设备；Redis 那层挡住跨进程。**只拿 Redis 是不够的**——见下面「锁键存在 ≠ 锁有效」 |
| **键** | `netpulse:hostlock:{switch_id}`，值是**持有者标识**（进程号 + 随机后缀） |
| **拿锁** | `SET key owner NX EX 300`（`LOCK_TTL_SEC = 300`；2026-10-26 由 75 上调，理由见下方「时钟跳变」） |
| **释放** | **Lua 脚本**比对 owner 再 `DEL`。**owner 必须用「自己拿到锁时那一个」，不能现读 Redis**——现读会拿到**别人的 owner**（续租失败之后锁已被别人拿走），拿它去 `DEL` 就是**删掉别人的锁**，于是两台设备同时被采集 |
| **续租** | **Lua 脚本**比对 owner 再 `EXPIRE`。**独立定时任务**每 10 秒一次（执行 SNMP / Netmiko 的线程正卡在 socket 上，醒不过来） |
| **续租失败** | **停止写设备**（§2.4 第 4 条）。**判据是「失败过就一直算失败」**，不能只看当前这一次 |
| **Redis 不可用** | **读可降级、写不可**：采集（只读）回落进程内锁；**阻断下发直接拒绝**——没有跨进程锁就不能下发，否则两个副本会同时对同一台设备下发两条 `shutdown` |
| **退路开关** | `NETPULSE_HOST_LOCK=memory` 只用进程内锁（**只在单副本部署下安全**）。**没有 `off`**——没有锁就是「两台设备同时被写」的可能。轮次结果记 `lock_mode` 与 `lock_degraded` |
| **轮次号** | 走 Redis `INCR netpulse:round_seq`，**多副本下每个进程拿到同一个序列**，降频的错开不会被两套序列打乱（§4.3.9） |

**★ 「锁键存在」不等于「锁有效」——这是本轮实测最重要的一条**：

2026-10-22 在开发机上实测到 **Redis 的键会凭空消失**：`SET key val EX 75 NX` 之后 0.3～1.0 秒不等，键自行不见了，而 **TTL 是 75 秒**。排除过程逐步做完：

1. **Redis 端没有收到任何删除命令**——MONITOR 记录里只有 `SET` 与 `GET`；
2. **不是重启**（`uptime_in_days=5`）、**不是淘汰**（`evicted_keys=0`、
   `maxmemory_policy=noeviction` 且 `maxmemory=0`）、**不是内存压力**
   （`used_memory_human=1.26M`）；
3. **绕开本实现的锁代码**，直接用 redis-py 的 `set(nx=True, ex=75)` **照样消失**；
4. **★ 决定性证据**：连续读 `PTTL` 看到**周期性跳变**——`298996ms → 182314ms → 298024ms`，
   幅度约 **116.7 秒**，每几秒一次。**这是 Redis 端时钟在两个值之间来回跳**
   （Docker Desktop on Windows / WSL2 环境）。Redis 的过期按**绝对时间**算，
   **时钟前跳超过 75 秒时，TTL=75 秒的键立刻变成已过期**并被 `activeExpireCycle` 删除。

**由此得出的三条设计要求**（都已落地）：

1. **锁必须有两层**。Redis 键消失那一刻，**进程内那层是唯一的兜底**。
   —— 本轮据此改了一处设计：原先走 Redis 时**绕过了进程内锁**，同一进程里的采集轮与
   阻断下发**可以同时动一台设备**。
2. **每次写设备前必须确认自己仍持有**（比对 owner）。续租失败就停。
3. **运维上真正要做的是修 Redis 的时钟**（宿主机 NTP），**不是放松锁的保护**。

**「续租失败 → 放弃这一台」的代价**：2026-10-22 端到端那一轮 `821` 被记成
`not_ready` / `per-host lock renew failed` 丢弃。**这是正确行为**——
锁可能已失效，拿它的数据去推进 `miss_rounds` 会把在线终端打成离线（§4.5）。
**代价是一轮丢一台；误判不可接受。**

**★ 时钟跳变会让锁成片失效（2026-10-22 后续实测）**：接着跑 12 轮时出现
**一轮丢 19/77 台**（全部 `per-host lock renew failed`，且是**连续的设备号**）。
原因就是上面那条时钟跳变——**一次跳变（116.7 秒 > 75 秒 TTL）把当时所有带 TTL 的
锁键同时变成已过期**并被 `activeExpireCycle` 批量删除，于是**那一刻正在采集的设备
成片续租失败**。

> **★ 2026-10-26 定案：`LOCK_TTL_SEC` 由 75 上调为 300。** 复测这台开发机，Redis（Docker Desktop / WSL2）时钟比宿主慢 **116.7 秒**、周期性回跳：`TTL=75` 的键 **3 秒后就变成 `-2`**（已过期），而 `TTL=300` 的键 8 秒内正常递减（`PTTL 299999 → 291981`）。**75 < 116.7 会被整片打穿，300 > 116.7 + 60（采集超时）**，一次前跳后仍余 183 秒；续租每 10 秒，正常不会被误释放。
> 代价：**持锁进程崩溃后锁最多占 5 分钟才自动释放**（单副本无感，多副本故障恢复变慢）——换来的是「不再每轮成片丢设备」。
> **⚠ 若将来调大 `COLLECT_TIMEOUT_SEC`，必须复核 `LOCK_TTL_SEC > 超时 + 跳变窗口`**，单测 `test_ttl_covers_the_observed_clock_jump` 会拦住。
> **★ 轮次锁 `RoundLock` 从 2026-11-02 起与 per-host 锁同构（本节第 3·4 条补齐的那一半）**：租约不再是写死的 180/300 秒，而是 `collect_health.round_lease_sec()` 现算的 `max(180, 2×P, 近 40 个有效轮最长轮长)`（本机当前实测 512~518 秒），并且**拿到锁后由 `RoundRenewer` 每 10 秒续一次**（`_RENEW_LUA` 比对**自己拿到锁时那一个** owner，绝不现读 Redis）。**续租失败 → 本轮不投递 `enforce`**（「停止写设备」在轮次层面的落点），由 `run_collect_round(round_lock=...)` 查粘性位，`task_runs.message` 里落 `round_lock_renew_failed` / `enforce_held_round_lock`。**顺带把时钟跳变的伤害从「整轮无锁」压到 10 秒内**：旧写法一次 116.7 秒前跳就把 300 秒租约打穿、整轮裸奔，现在下一跳续租就把 TTL 拉回租约值。**只有拿到 Redis 那把 key 才启动续租**——`set()` 抛异常时 `try_acquire` 仍返回 `True`（读可降级）但 `degraded` 为真且**不起续租线程**，否则会拿着空 owner 去比对，把本轮 `enforce` 静默取消。

**这仍然是对的**，而且**代价是数据缺口不是误判**：
被丢的那些设备这一轮**没有数据** → `miss_rounds` **不推进**（§4.5 的纪律）→
它们的终端**不会被判成离线**，只是这一轮看不到。
**反过来若不停**：另一进程可能已拿到同一台并在采，**同一轮数据被算两次** →
`miss_rounds` 推进两次 → **在线终端被误判离线**。**取保守的一边。**

**运维上必须做的三件事**：

1. **修 Redis 的时钟**（宿主机 NTP / chrony）。**这是根因**，不是绕路。
2. **生产部署不要把 Redis 放在 Docker Desktop / WSL2 里**（那正是本机的时钟问题来源），
   用带 NTP 的 Linux 主机或云托管 Redis。
3. **留一条退路**：`NETPULSE_HOST_LOCK=memory` 只用进程内锁
   （**只在单副本部署下安全**）。**没有 `off`**——没有锁就是「两台设备同时被写」的可能。
   轮次结果里记 `lock_mode` 与 `lock_degraded`，运维看到「这轮丢了一半设备」时
   能一眼看出是锁的问题还是设备的问题。

**「没下发」必须留痕**：拿不到锁或续租失败的设备，这轮**不下发**，
记 `result='skipped'` + `reason='host_lock_busy'` / `'host_lock_renew_failed'`，
并写成一条 **`enforce_skipped`** 事件行（§5.6.1 的事件类型表里补了这一行）。
**否则运维看到「这轮没拦」时没有地方能查。**

对外口径：**空闲设备上，下发时间就是 CLI 往返；设备正在采集时，还要加上剩余的采集时间，最坏是一次 `COLLECT_TIMEOUT_SEC`。** 不承诺「一律 5–15 秒」。

### 2.5 采集副本数：初值、建议、人工确认

`worker-collect` 的份数可以人工配置，配置项是 `COLLECT_REPLICAS`。它是常驻副本数：进程随部署启动后一直在，队列空着就等待，单次任务结束不注销容器。`beat` 仍然只能是 1 个。`worker-enforce` 不使用这个数。

应用保存目标值，并写 `audit_logs`。不挂载 Docker socket，不自己创建或停止容器。界面用 Celery 心跳看到的在跑份数对照目标值；不一致就显示尚未生效。增减常驻副本是部署动作，按已经确认的目标值执行。

**实现口径：一轮之内是工人池（2026-10-20，计划 3-1）。** 采集轮（单入口，2026-11-03 起无并行的手工轮）由同一个编排在**一次调用内**同时取 `W` 台，`W` 直接读 `COLLECT_REPLICAS`；键为空（首次部署、还没人工确认）时回落 **8**——那是向导 20 台档的初值（见下），**不是建议 `W`**，也不是第二张容量表。回落只决定这一轮跑多快，不影响结算口径：副本数读不到（`StoreDown`）或值 ≤ 0 都回落，**不把「没配好」升级成「整轮采集失败」**。

**★ 2026-11-04 修订：`W` 就是采集 worker 的 prefork 进程数，两者必须相等。**

worker 已从 `--pool=threads --concurrency=19` 改成 `--pool=prefork --concurrency=10`，
原因是 SNMP 走表是纯 Python CPU（ASN.1 编解码 + `SnmpEngine()` 构造 635 ms/个），
`threads` 下全被 GIL 锁在单核——实测 6 台并发走 T0 三列的加速比只有 **1.28×**，
外推 19 并发单台约 62 秒、正好撞 `COLLECT_TIMEOUT_SEC=60`，旁路列整块被丢。
换 prefork 后 10 台并发实测 **7.16×**。判据与探针见
`test/2026-11-04-capacity-plan/NOTES.md` §8。

**已上线（2026-11-04 14:54:36，`scripts/deploy-worker-prefork.sh`）。** 生产实测与
离线基准同向：单台中位 `poll_length_sec` **66.4s → 9.4s**（`fetch+side` 8.2s），
`observed_at` 年龄中位 **632s → 87.6s**，8 分钟 199 条轮询 `timeout` 归零，
`lldp_neighbors.collected_at` 最新一条距取样 46 秒（旁路列在写）。
**读数一律 `datetime.now(timezone.utc)`**——库里存 UTC，DM 的 `sysdate` 是本地时间，
拿 `sysdate` 减会凭空多出 8 小时（2026-11-04 一次实测里就据此误判成「采样已停 8 小时」）。

**换 prefork 带出一个新的 DM 死锁**（`[CODE:-6403] 死锁` on
`UPDATE device_ledger SET ip_observed_at=?`）：threads 模式共用一个进程、Session 串行
时看不到，10 个真进程并发才出现，约 1%。后果是整轮回滚、`task_runs` 一条不留，
界面上与「这台没采到」长得一样。**归到 §4.3 的写放大一并处理**（按 `switch_id`
排序加锁，或对 `-6403` 重试一次），不要留成偶发。

> **★ 2026-11-04 已处理（P1 止血），实现与原句有一处不同**：加锁的键是
> **`mac_address`** 不是 `switch_id`——判据是「两个入口必须同一顺序」，而
> `collect_store.ledger_rows_locked()` 本来就按 `mac_address` 排序 `FOR UPDATE`，
> `_fill_arp_ips()` 原来按 **ARP 表行序逐条无锁 SELECT 再 UPDATE**，这两条顺序不同才构成死锁；
> 把它改成按 `id` 或 `switch_id` 排序等于**把死锁换个方向**。现在 `_fill_arp_ips`
> 也改成「一次按 `mac_address` 排序 `FOR UPDATE` 取（每块 ≤ 500 个 MAC）+ 内存批改」，
> 加上 `poll_switch_task` 对 `-6403` **最多 2 次尝试**（只认错误码，不认文案）、
> 每次回滚都放掉去重键、每次尝试各自停自己的续租线程，
> **两次都失败写一行 `task_runs(status='deadlock')`** 让它不再静默。
> 判据与反向用例见 `backend/tests/test_deadlock_retry.py`。

**为什么必须相等**：派发器按 `room = W − inflight` 认领（`collect_shell.dispatch_due`）。
`W` **大于**实际进程数时，多出来的任务在 broker 里排队，而 `claim` 已经在
`inflight` 里记了租约——到期被 `reap` 之后**同一台会被重复派发**；
`W` **小于**进程数则是进程空转、容量白买。
**另一条同样容易看漏**：`room` 的减数**只有 `poll_switch` 的 claim**，`collect` 队列上跑的
**别的任务在这个算式里是隐形的**。这就是 `status_maintenance`（实测整班 55.8~150.6 秒、
每 600 秒一班）留在 `collect` 队列时的实际代价——不是「慢一点」，而是
**按容量派发时凭空少算 1~2 个槽**。2026-11-04 已把它移到 `maintenance` 队列与独立单槽
worker（§26.6 / §11.1）。**今后再往 `collect` 队列加任务，必须先回答「它要不要进 `room` 的账」。**

当前值 **10**（本机 12 核，留 2 核给达梦 / uvicorn / enforce）。**这不是容量建议值**，
它随核数变，换机器要跟着改。**`--concurrency` 在 unit 文件里、`W` 在
`.runtime/collect_replicas.json` 里，只改一处等于没改。**

- **结算只做一次，且在全部终态之后。** 工人池 `join` 完才 `settle`；半轮不落库（§4.3.4 的既有约束不变）。
- **`sightings` 的归并顺序只由 `switch_id` 决定**，不由完成先后决定。`settle` 对「同一 MAC 同时出现在两台」判 `mac_flap`，输入顺序变了结果就会漂。**不要为了让日志好看改成按完成顺序追加。**
- **不可达设备照常占一个工人位约 9 秒**：门控在任务内、不 walk，所以不会像「一台关机设备吃掉 60 秒超时」那样拖住整轮。**不要再做成「投递前预置终态、不进池子」**——那需要跨轮失败计数，而跨轮计数正是 2026-10-29 撤销的自动熔断（§10.1）。
- **`fetch` 必须线程安全**：池子里只允许读已加载的设备列与解密后的凭证，**禁止 `session.xxx`**。`load_inputs` 与 `persist_round` 仍留在主线程的同一个 Session 里。
- **进度按完成计数**：`done/total` 在取数**结束时**加一（`run_collect_round` 的 `on_progress`；原手工轮的轮询展示 2026-11-03 已删除）。按「开始」计会在并发下早早报满 `77/77`，看起来跑完了其实还早。
- **旁路列（IF-MIB / ARP / LLDP / PVID / 桥端口 / ENTITY-MIB 序列号三列）也进同一只池子。** 它们不是结算输入：**某一段读不回只跳过这一台的旁路列**（`side_walk` 记进 `side`，轮次仍 `success`），MAC 结算与 `miss_rounds` 不受影响。序列号三列（`ent_class` / `ent_serial` / `ent_contained_in`，§4.3.1）同此纪律：任一列残只跳过序列号这一段、记 `skipped`，不把 MAC 轮打成失败。每台的旁路取数有一段**整台超时**（`COLLECT_TIMEOUT_SEC`，默认 60 秒），超时后那一台本轮不更新端口 / ARP / LLDP，下一轮重试。
- **逐台墙钟要留下来。** 每台的 `mac` / `side` 秒数写进该轮 `task_runs.message.per_switch_sec`（**不新增表**，也不新增列）；`side_skipped` / `side_skipped_ids` 记本轮被截断的旁路台数与是哪几台。§2.5「运行后的建议」的按台 P95 就吃这份数据，**整轮均摊值不能替代**。
- **跨进程的 per-host 锁仍未做。** §2.4 的 Redis 锁与 10 秒续租不在本版：当前互斥只覆盖同一进程，且 beat 默认不注册（§4.3.8）。**多副本部署前必须先补这一层**，否则同一台设备会同时被两个 worker 会话采集。

> **真机复测（2026-10-20 10:55:45–10:59:41，`W=8`，77 台）**：整轮 **232.1 秒**（`duration_sec`），75 成功 / 2 失败（`2797`、`2892`，均 `partial_walk`）。
> 分段：**MAC 环 `Σ=307.1s`、最长 19.76s、墙钟约 51 秒**；**旁路列 `Σ=1215.4s`、最长 60.0s（触到整台超时）、墙钟约 185 秒**。
> **结论：MAC 段并发已经够了，整轮由旁路列主导。** 旁路列的 `ΣT` 是 MAC 的近 4 倍，且尾部有 40–60 秒的台——**降 `P` 不能只加 `W`，还要处理这条尾巴**（截断会丢那台的端口 / ARP / LLDP，不丢 MAC）。
>
> **真机复测 B（2026-10-20 11:10:23–11:13:40，`W=19`，同一批 77 台）**：整轮 **192.5 秒**，76 成功 / 1 失败（`2797`），`side_skipped=3`（三台撞到 60 秒整台超时）。分段：MAC `Σ=404.5s`、旁路 `Σ=2245.3s`。
> **`W` 提高 2.4 倍，整轮只快 1.21 倍**（232.1 → 192.5 秒）。
>
> **真机复测 C（2026-10-20 11:47:51–11:51:23，`W=19`，同一批 77 台）**：整轮 **208.0 秒**，76 成功 / 1 失败（`2797`），`side_skipped=4`。
> **同一个 `W` 的两轮相差 8%**（192.5 → 208.0），慢台数也在 3 / 4 之间跳——**这正说明单样本不能当 P95**，也说明「多加一台慢设备就多 20 秒」比「`W` 调一档」影响更大。
>
> **★ 结论（2026-10-20 定案）：再加 `W` 到不了 `P=90` 秒，瓶颈在设备侧不是应用侧。** 证据是**单台耗时随并发上升**：设备不变、台数不变，`Σ` 却从 307.1 → 404.5（**+32%**）、旁路 1215.4 → 2245.3（**+85%**）。同样的现象 2026-10-16 已量到一次（并发 3→12 只快 1.58 倍，§2.5.3），这次旁路列给出第二份独立证据。
> **所以：① `W` 不是越大越好，超过约 8 只会把 `ΣT` 推高；② 要进 `P=60~90` 秒，唯一的路是减少每轮的工作量（例如旁路列降频），不是继续加副本数；③ 在改工作量之前，本产品的真实轮次量级是 3 分钟左右，不要对外承诺 90 秒。**
>
> **当前配置（2026-10-20 11:10 由人确认写入）**：`COLLECT_REPLICAS = 19`（`n=77`、`period_sec=90` 的初步取值）。**19 不是「已达到 90 秒」的标志**，只是因为实测 B 比 A 略快而保留；下一轮若 `Σ` 继续上升、墙钟不再改善，应回落到 8–12，而不是继续加。
> **⚠ 单样本不能当 §2.5 的建议值**：`Load` 要 24 小时窗口里每台至少 20 个成功样本的 P95；且**建议值必须与生产同一个 `W`**——`W` 变了 `ΣT` 就变（A/B 两组就是例子），拿 `W=8` 的窗口去建议 `W=19` 会系统性偏小。

⚠ **不要把工人池当成 §2.3 的包络。** 包络只在「全网退回 CLI」时用，`T_round = T × K(P)`；SNMP 主路径一轮算一次，**禁止把 `T_snmp` 或 `T_round` 再乘 `K_ssh` / `K_cli`**（AGENTS.md 原文）。

**向导初值。** 初始配置时填写计划纳管台数 `N` 和周期 `P`。页面预填，提交前可以改：

```
T_onboard = 15
W_init = max(1, ceil(N × T_onboard / P / 0.7))
```

`T_onboard` 只表示向导先按单次采集 15 秒占位。15 秒约为单次超时 30 秒的一半，用来让第一天的副本偏宽。它不是 `T_snmp`，不能写入 §2.3 的建议配置，也不能当成发现延迟承诺。按 §2.3 各档的默认 `P` 预填时，20 台为 **8**，50 台为 **18**，200 台为 **48**。`N` 或 `P` 不同就重算，不把这三个数当成第二张容量表。提交后写入 `COLLECT_REPLICAS`。操作者取自登录身份，不取自表单里的名字。

**积压当天可见。** 不等 24 小时样本。某一轮自投递起超过 `P` 仍有设备没有进入终态（成功、失败、丢弃、超时、不可达），或者 `collect` 队列长度持续大于 0，界面就显示本轮赶不上。这只提示，不改 `COLLECT_REPLICAS`。

**运行后的建议。** 建议值每次按日志现算，不新增表。耗时用已有的 `task_runs.started_at` 与 `finished_at`。`task_name` 区分 `collect_snmp`、`collect_cli` 和 `config_backup`。

默认观察窗口 `REPLICA_ADVICE_WINDOW = 24h`，每台 `is_active = true` 的交换机至少 `REPLICA_ADVICE_MIN_SAMPLES = 20` 次成功的周期采集。两个数可以改。样本不够就只提示不足，不给出建议数。失败记录不用来把耗时算短。单台耗时取成功样本的 P95。窗口内没有备份样本时，备份项先不加，并在建议里说明。
**⚠ 这条路径与离线实测的不确定度来源不同**，
24h 窗口天然跨很多个环境，**本身就起到了「多次测量取中位数」的作用**，
单台样本数也远多于 20 —— **所以 §2.5.1「加样本量没用」的结论不能照搬到这里**。
仍要加两条：**建议里同时展示窗口内逐轮的全网中位与慢台数**
（可从 `task_runs` 现算，**不新增表**），
且 **§2.5.2 第 5 条的下调门槛对运行时建议同样适用**。

工人负载按工时相加。每台只取一个周期采集 P95：`collect_snmp` 与 `collect_cli` 的成功样本放在一起，实际跑了哪条路径就用那次的秒数，不再乘 `K_cli` 或 `K_ssh`。**`collect_snmp` 含 `snmp` 与 `snmp_l2mam` 两级**——两者都不占 VTY，工时口径相同，只是读哪张 MIB 不同。

**K_i 只看派生位 `mac_via_snmp`**，不看 `mac_source` 的具体取值：`snmp` 与 `snmp_l2mam` 都是 `+0`，`cli` 才是 `+1`。现场实测三台里两台走 `snmp_l2mam`（S5720 / V200R010、S2700 / V100R006），一台走 `cli`（S5735S / V200R021）——**按设备数加权，不能按「SNMP 主路径为主」的乐观假设算 SSH 占用**（§4.3.2、§15.1）。

**在册 77 台的实测 `Load`（A4 首测 2026-10-14；A4′ 放宽超时重测 2026-10-15，均为全网每台 20 轮 / 并发 3 / 阶梯四级真实推进）**：

```
A4′（2026-10-15，snmp_timeout=8 / retries=1，72.3 分钟，77/77 台有样本）
ΣT_p95 = 1141.2s

P=60    Load=19.020  W_rec=28  S=40.8s   占用率=68%
P=90    Load=12.680  W_rec=19  S=60.1s   占用率=67%
P=180   Load= 6.340  W_rec=10  S=114.1s  占用率=63%

10-16（2026-10-16，8 列口径含 ifLastChange，同 8/1、并发 3，45 分钟，77/77 有样本）
ΣT_p95 = 602.05s

P=60    Load=10.034  W_rec=15  S= 40.1s   占用率=67%
P=90    Load= 6.689  W_rec=10  S= 60.2s   占用率=67%
P=180   Load= 3.345  W_rec= 5  S=120.4s   占用率=67%

E1（2026-10-17 16:06–16:54，第三批；同 8/1、并发 3、8 列含 ifLastChange，48.4 分钟，77/77 有样本）
ΣT_p95 = 768.60s

P=60    Load=12.810  W_rec=19  S= 40.5s   占用率=67%
P=90    Load= 8.540  W_rec=13  S= 59.1s   占用率=66%
P=180   Load= 4.270  W_rec= 7  S=109.8s   占用率=61%
```

> **★ 三批齐了，`Load` 的建议口径定案（2026-10-17）。** K=3 批 `Load(60)`：
> **min 10.034 / 中位 12.810 / max 19.020，极差仍 1.90×**。
>
> | 口径 | `Load(60)` | `W_rec(60)` | `W_rec(90)` | `W_rec(180)` | 该读法的问题 |
> |---|---|---|---|---|---|
> | **中位（定案）** | **12.810** | **19** | **13** | **7** | 效率侧选择，理由见下 |
> | min | 10.034 | 15 | 10 | 5 | 最好看，但**只在网络最好的那一天成立** |
> | max（上界） | 19.020 | 28 | 19 | 10 | 保守过头：会让绝大多数正常时段多跑 13 个副本 |
>
> **`Load` 的不确定度（1.90×）远大于它与档位的关系**——所以只给单值会把 7~13 个副本的不确定性藏起来，
> **必须同时给 min / 中位 / max**，这也是 §2.5.2 第 5 条下调门槛存在的理由。
>
> **这一批再次印证「尾部主导」，且三批凑齐后可以量化了**：
> 慢台（P95 > 2 × 本批 P95 中位）**27 / 16 / 19 台**（A4′ / 10-16 / E1），
> 慢台占 `ΣT_p95` 的 **83% / 58% / 68%**，单台 max **55.67 / 47.98 / 74.58 秒**。
> 而**逐台 P95 的中位只从 4.27s 动到 4.64s（+8.7%）**。
> **`Load` 几乎就是「慢台台数 × 慢台均耗时」的函数，快台那部分三批几乎没变**
> （10-16 已分解过：中位数部分 328.1 vs 328.3 秒，差 0.8%；尾部 942 vs 351 秒）。
> 所以「把 `Load` 换成对尾部不敏感的均值」这条路走不通：
> **要估的正是尾部，把尾部削掉等于把要估的东西删掉。**
>
> ⚠ **订正本节此前的一处填错的数**：这里曾写「A4′ 13 台」。
> **正确的是 27 台** —— 判据 `P95 > 2 × 本批中位`，原始输出见
> `test/2026-10-17-p0-plan/design_numbers.py` 的运行结果（2026-10-17 直接重跑核对：
> A4′ 27 台 / 10-16 16 台，与本节现值一致）。
> **错因是把另一条记录里的「15 台已超 `COLLECT_TIMEOUT_SEC=30`」与本判据混了**——
> 那是绝对阈值 30 秒，量纲都不同。**填表不核一手输出，已是本轮第 9 次。**
>
> **取中位而不是上界的理由三条同时成立**（与 2026-10-16 拍板一致，本批未推翻）：
> ① `/0.7` 已吃掉约 30% 余量，**常态浪费与极端保护不该压进同一个数**；
> ② 坏时段已有专门手段（§2.5.2「积压当天可见」→ 人工加副本），不必在常态配置里预买保险；
> ③ §2.5.2 第 5 条的下调门槛就是这条选择的刹车。
>
> ⚠ **本批的两条附带事实**：
> **① 作废轮 6 次**（`2874` 3、`2886` 2、`2875` 1），**整台作废 0**，**未满 20 轮的台 3 台**——比 A4′ 的 25 轮作废好一个量级。
> **② `2873` 这台在 10-16 那批丢包作废 2 轮，本批 20/20 全有效**，只是很慢（P95 39.2s）。
> **「采不到」与「采得慢」在慢台统计里会混成同一个现象，但成因不同**，处置也不同。
>
> ⚠ **测量当天不改 `COLLECT_REPLICAS`**（§2.5.2 第 5 条：建议值未经人工确认不得改运行值）。
> 本次只更新文档与**向导预览的建议值**。

A4（2026-10-14，4 秒硬编码口径，77.6 分钟，76/77 台有样本——作下界对照保留）
ΣT_p95 = 1077.7s

P=60    Load=17.962  W_rec=26  S=41.5s   占用率=69%
P=90    Load=11.975  W_rec=18  S=59.9s   占用率=67%
P=180   Load= 5.987  W_rec= 9  S=119.7s  占用率=67%
```

> **A4′ 消除了 A4 的两条向下偏差，`Load=19.020` 不再是下界**（2026-10-15）：
>
> **① 「满 20 轮」的选择偏差已消除**：A4′ 77/77 台有样本——A4 里唯一零有效的 2797
> 在 A4′ 是 20/20 轮、P95 4.08 秒（**4 秒超时曾把一台其实不慢的设备整台抹掉**；
> 它的库内 `mac_source` 在两次运行之间被重探刷新，`mac_source_checked_at = 2026-10-15 03:04`，
> A4 记录的 `unknown` 是当时的库内值）。满 20 轮从 53 台增至 64 台，
> 满轮口径 `ΣT_p95` 占全量的比例从 **23.7% 回到 54.2%**。
> **凡是按「样本数达标」筛过再汇总耗时的地方，都要先问一句被筛掉的是什么**——
> 这条教训现在有了正反两面的实测：筛掉的是四分之三的工时（A4 的 53 台口径只占 23.7%），
> 补回之后同一批设备的舰队级求和只差 5.9%。
>
> **② 4 秒作废慢轮的偏差已量化为 1.6% 的小残差**：作废轮从 108/1540（7.0%）
> 降到 **25/1540（1.6%）**，且全在慢设备上（`ARP:error` 11、`ifName:error` 9、
> `PVID:error` 3、`ifOperStatus:error` 2）——16 秒/包（8×2）仍救不回这些轮，
> 说明这批 agent 对个别列的响应就在 16 秒之上。`ΣT_p95` 从 1077.7 → **1141.2（+5.9%）**，
> `Load(P=60)` 从下界 17.962 修正为 **19.020**。残差方向仍朝下、幅度已知且小；
> 再放宽（16/1）的边际收益要与单轮 90 秒预算一起权衡，**不建议继续加**。
>
> **③ 慢轮的微观成因已逐列拆开：是丢包，不是设备处理慢。** 取 A4′ 最慢几轮的逐列耗时：
> 2888 最慢轮 46.6 秒 = 5 个列各丢一跳（每列 9.0–9.5 秒）；2882 最慢轮 37.75 秒 =
> 4 列各丢一跳；2880 最慢轮 55.67 秒 = ②2011 一列丢两跳（17.84 秒）+ 四列各丢一跳
> （各 9.0–9.2 秒）。**每丢一个 SNMP 报文（单跳丢失、重试救回）多付约 9 秒
> （8 秒超时 + 重试应答）**：慢设备群 12 台的 P95 收敛在 37.5–38.6 秒的窄带，
> 正是「一轮丢 4 跳」的形态，而它们的列均值全部 ≤6.6 秒——**慢在轮间偶发，
> 不是每列的固定成本**。同一丢失形态在 A4（4/1）下要么只付 5 秒、要么一包两跳
> 全丢直接作废整轮——**A4 作废的 108 轮正是「两跳全丢」的慢轮，
> 这就是「作废的恰是慢轮」的微观证据**。
>
> **逐台 P95 的迁移方向是混合的（升 24 / 降 10 / 持平 42，阈值 ±0.5 秒，17 台有效轮增加）**：
> 2882 有效轮 9→17、P95 46.5→37.7；2885 有效轮 14→20、P95 37.8→20.5——
> A4 的逐台 P95 在慢设备上是 n=9–19 小样本的幸存者噪声，A4′ 样本变大后双向收敛。
> **慢设备上的逐台数字不可信，舰队级求和才是稳定量**，这是两次运行对照的直接结论。
>
> **本节的建议输入成立，两步拍板已于 2026-10-16 完成**：`walk_column` 默认值
> **已改为 `8/1`**（代码同步改，§4.3.3 第九条处置），生产行为与 A4′ 口径一致，
> 于是 **`Load(P=60)=19.020`、`W_rec=28` 即为建议副本数的正式实测依据**；
> **⚠ 2026-10-16 补一条限定**：同参数同设备重跑一轮（8 列口径）得 `Load=10.034`，而**两批差 47% 几乎全部来自慢台数量**（慢台 27 台 vs 13 台，`2880` 由 55.67 s 变 4.15 s）。
> **所以 28 应按上界读，不是定值** —— 理由与数据见上方「口径边界」一节。
> `COLLECT_TIMEOUT_SEC` 默认同步定为 **60**（§2.4）。
> `COLLECT_REPLICAS` 的实际写入仍须人工确认，不在本节自动生效。
> 与 2026-10-13 那版的关系一并记清：那版只有 21 台、每台 3 轮，两台 CLI 设备用
> 「SSH 会话实测**中位** 18.4 秒」顶替 P95——同样是偏低方向；
> A4 换到 77 台 × 20 轮量化了偏低，A4′ 才把偏低基本消除。
>
> **A4 的 53 台满轮分布**（口径干净但只覆盖快设备，作历史对照）：
> `P50=3.75s` `P75=4.07s` `P90=7.17s` `P95=12.59s` `max=28.28s`（407）。
> **两轮口径与 10-13 独立实测的交叉复核成立**：821 = 18.03s（A4 18.07s）对 10-13 的 17.42s、
> 319 = 12.46s（12.59s）对 11.02s、111 = 7.14s（7.17s）对约 7s——
> **再次印证「耗时由 agent 每包响应决定，不由 FDB 行数决定」**（407 行数不是最多却最慢）。

**取数阶梯的实测命中分布（A4′，最后一轮口径）**：77 台里
**② 私有 2011 命中 23 台、② 私有 56813 命中 53 台、③ 标准 BRIDGE 兜底 1 台**（2875）。
**★「末轮判③」必须与「走到过③列的台数」一起引用**：A4′ 有 **12 台**在某些轮里走到过③列
（407、2874、2875、2877、2878、2883、2884、2890、2891、2892、2894、2895），
慢设备在②/③之间**轮间摆动**——同一台 2875 在 A4 末轮判②、A4′ 末轮判③，
末轮口径对摆动设备不稳。**A4（4 秒口径）的对照：末轮③ 4 台（407、2882、2885、2893）、
走到过③列 21 台**——其中 407/2882/2885/2893 在 8 秒口径下②级直接读到数据，
**A4 的「③命中」是 4 秒超时把②级误判成「读不到」的假象，
「私有子树读不到」应更正为「私有子树 4 秒内读不到」**。
第③级仍然必要（2875 就是活例）：按 §4.3.4 的口径走到③的设备 `mac_via_snmp` 仍为 `+0`，
不占 VTY；若没有这一级，它们会退到 CLI 而各占一个 SSH 会话（`K_i +1`）——
**这是「标准表兜底」这条设计在全网量上体现出的价值**。
第①级 Q-BRIDGE 依旧 0 台命中（子树实装但表空，见 §4.3.1）。
库内 `mac_source` 与实测阶梯判定不符的：**A4 与 A4′ 各 5 台，交集只有 2877、2891**
——A4 为 407、822、2877、2891、2893，A4′ 为 2875、2877、2882、2885、2891；
成员随超时参数变化（407、2893 在 8 秒下已与库内一致），说明**重探刷新必须用与产品
一致的超时参数**（`walk_column` 默认已拍板为 8/1，2026-10-16 起生效）。两次都**未写库**，留作后续重探测的输入。

**`T_snmp` 不含 VLAN 表的耗时**，因为 §4.3 的采集路径不读 `dot1qVlanTable`，§5.5 的预检是按 VLAN 定点 GET（< 1 秒，现场整表 walk 要 65–79 秒）。哪台走了 CLI，就用 `collect_cli` 那次的实测秒数；`switches.mac_source` 决定 `task_name` 归到哪一类，但**它本身不进入 `Load`**，只是一条路由说明。`mac_source = 'unknown'` 的设备不产出样本，采集按失败记，不进 `Load`。

```
Load = Σ(T_p95,i / P) + Σ(T_backup,i / 3600)
W_rec = max(1, ceil(Load / 0.7))
S = Load × P / W
```

`K_ssh = P/3600` 继续只说明备份占多少 VTY，不进入 `Load`。备份样本按上式第二项摊进每秒工时；窗口内没有备份样本时，这一项先不加，并在建议里说明。

建议同时展示 `N`、`P`、各台 P95、`Load`，以及用 `W_rec` 算出的 `S`。目标是 `S ≤ P` 且占用率不超过 70%。这是该目标下的最小整数。发现延迟的上界仍然是 `P`，不是比 `P` 更小的数。某一台的 P95 已经大于 `P` 时，建议里标出这一台；继续加副本覆盖不了这一台。

**确认。** 采用建议值要再确认一次。确认前不改 `COLLECT_REPLICAS`。确认后写审计：旧值、新值、当时的 `Load`。操作者取自登录身份。也可以不采用建议，直接改成别的正整数。全网都退回 CLI 时，已经在用的副本数不得低于 §2.3 的包络；向导初值可以低于该包络，因为初值还不是承诺。

---

## 三、 核心架构与技术栈

* **后端**：Python 3.10+ / FastAPI
* **协议交互**：PySNMP（锁定版本）做全部 SNMP；Netmiko（锁定版本）做全部 SSH。不自写 SNMP 编解码，不自写 Paramiko 会话层。
* **异步与调度**：Celery + Redis。队列为 `collect`（采集）、`enforce`（阻断）、`ops`（§二十一）。同一 `worker-enforce` 镜像里起两个进程，一个只消费 `enforce`，一个只消费 `ops`。不另起镜像，不另写代理。
* **数据库**：SQLAlchemy + 达梦 DM8。模型只用标准类型。建表语句见 §7.4。以后换库只改 SQL，不改模型。
* **前端**：Vue 3 + Element Plus + Vis-network（大规模拓扑外接 dagre/elkjs。**2026-10-28 核实维持**，拓扑页选型与 Visio 导出见 §二十四）。**端口面板不加任何依赖**（§二十五）：Vue 模板 + CSS Grid 渲染 DOM 格子、图标用内联 SVG；vis-network **不用于**面板（它是点+边的图，面板是网格）
* **部署**：Docker Compose（api / worker-collect / worker-enforce / beat / trap-listener / nginx）

### 3.1 采集调度
所有 `worker-collect` 消费**同一个** `collect` 队列，不按 `switch_ip` 哈希到固定队列。哈希分片会把热设备压在一个 worker 上，§2.1 的 `S = Σ(T_round,i)/W` 就不再是上界（V6-P1-9）。阻断走 `enforce` 队列。同一台设备的串行只靠 §2.4 的 per-host 锁。全局速率限制保留；**超时仍按 `COLLECT_TIMEOUT_SEC` 截断单台，但跨轮的熔断与指数退避已撤销**（2026-10-29，改为每轮可达性门控，见 §10.1）。

**会话内合并**只用于 CLI 回退（§2.2）：该设备需要的 MAC 与 ARP 命令在同一次 Netmiko 会话里连续下发，发完退出到用户视图。基线路径的 MAC、ARP、LLDP 都走 PySNMP，不进这次 SSH。采集与阻断都禁止调用 `save_config()`，也禁止下发 `write memory` / `save`。唯一可以保存启动配置的路径是 §二十一，而且仍然禁止 `save_config()`。

**并发度是架构参数**：目标副本数是 `COLLECT_REPLICAS`，算法在 §2.5。向导初值不是建议 `W`。建议值未经确认不得改目标。全网都退回 CLI 时，已经在用的副本数不得低于 §2.3 的包络。调度只拉取 `is_active = true` 且 `vendor = huawei` 的设备。其他品牌不入库为可调度交换机。

每台设备的收口在它自己的 `poll_switch` 调用里完成（2026-11-03 起；派发器每 10 秒投到期设备，见 §2.5.2）。**没有跨设备的 barrier 了**：一台失败不影响其他台的结算。分母是本轮 `is_active = true`、`vendor = huawei`、**`collect_paused = 0`**、**且有可用 SNMP 凭证**（档案存在、启用、版本字段齐全）的设备——**没有凭证不是设备故障，不进分母**，看板另按「未配置采集凭证」显示（§26.3）。终态有五种：成功、失败、丢弃、超时、**不可达**；「不可达」按门控结果细分为 `unreachable`（ICMP 与 SNMP 都不通）与 `unreachable_snmp`（ICMP 通、SNMP 不通）。超时就是 `COLLECT_TIMEOUT_SEC`。**不可达是这一轮的结果，不是设备身上的状态**——它不跨轮记忆，也不阻止下一轮重新试探（§10.1 已撤销跨轮熔断）。barrier 等到这些设备都进入终态，再读缓冲并做 §4.5。还在跑的不结算。超时、失败、丢弃、不可达一样：`miss_rounds` 不增不减，也不刷新 `last_collect_time`。上一轮 barrier 还没结束时，不投递下一轮采集，也不投递下一轮 barrier。不用 Celery `chord` 当结算器：默认 `chord` 在子任务失败时不调用回调，一台交换机失败会让整轮停在那里，缺席 MAC 无法结算。

### 3.2 Trap Listener
UDP 162，由锁定版本的 PySNMP 接收并解码。不自写 BER 解析。容器需 `NET_BIND_SERVICE` 或 host network。部分交换机 Trap 目的端口不可改，需在设计期确认（已列入 §十五 PoC）。

**用哪一层 API 是定死的（2026-10-14 查 `pysnmp==7.1.30` 的 `backend/.venv` 源码确认）**：`hlapi/v3arch/asyncio/` 下只有 `auth.py` / `cmdgen.py` / `context.py` / `lcd.py` / `ntforg.py` / `transport.py`，其中 `ntforg` 是**发** Trap 的，**hlapi 层没有接收接口**。Trap 接收只有底层 `pysnmp/entity/rfc3413/ntfrcv.py` 的 `NotificationReceiver(snmpEngine, cbFun, cbCtx=None)`，配合 `pysnmp/carrier/asyncio/dgram/udp.py` 的 `open_server_mode` 监听端口。§3.2 原先只写"由锁定版本的 PySNMP 接收"，没写层级，是个实现缺口。

**接收端凭据与「Trap 发到哪里」归 §21.6。** §3.2 只管接收，§4.2 只管判定语义，设备侧配置与批量下发是第三件事，三处不要混。

**TrapOID 未被翻译即接收端坏了。** 借 LibreNMS 的自检做法：它的 `Dispatcher` 检测到 trap 文本里出现 `iso.3.6.1.6.3.1.1.4.1.0`（即 `snmpTrapOID.0` 未被解析成符号名），直接报 *"Misconfigured MIBS or MIBDIRS for snmptrapd"* 并放弃处理。NetPulse 照此办——**收到未翻译的原始 OID 是接收端的锅，不是设备没发**，排查先查自己。

**★ 2026-11-06 复核（同日 12:20 的定因已被推翻，但这一节的结论不变）：`usmStats` 六项分不开的，是「报文在进 secmod 之前就被丢掉」这一类。**
真机 9 包重放实测：**双注册、未预热 ⇒ 9/9 收下、六项全 0**；**只注册本地 engineID ⇒ 0 条、`usmStatsUnknownUserNames=9`**（§21.6.2）。
⇒ 凭据类拒绝**有**计数器；**不留痕的是 socket 到 secmod 之间**（解码失败、非 v3 被 mpmod 丢、端口根本没收到）。
所以可观测面仍必须两层，并与解码结果对账：

| 计数 | 取在哪一层 | 为什么非有不可 |
|---|---|---|
| `packets_seen` | UDP socket 收到就加（**解码之前**） | 「链路通没通」的唯一直接证据 |
| `decoded_ok` | `NotificationReceiver` 回调真正触发 | 「我们解开了」 |
| `rejected` | **差值**：`packets_seen - decoded_ok` | 「收到了、但没解开」——这一条**不需要捕获异常** |
| `usm.*` | 六个 `usmStats*` 的当前值（累计） | 只用来分辨**哪一类** USM 拒绝，**不参与对账** |

**★ 2026-11-06 实现时更正两处（`trap_stats.py` 已按此落地）。**

① **`rejected.protocol_error` 抓不到，改成差值。** 原表写「自己捕获 `ProtocolError`」，在 `pysnmp==7.1.30` 上不成立：
接收路径在 `proto/mpmod/rfc3412.py` 内部 `except error.StatusInformation` / `except error.ProtocolError` 就地吞掉，
而传输层回调是 `loop.call_soon(cb, …)` 调的，外部没有可挂的钩子。
⇒ 用 `rejected = packets_seen - decoded_ok`，**语义相同（收到但没解开）且精确**。

② **对账是两条，不是一条。** 单条公式漏掉「被抑制的包」，第一次去抖命中就会不平，
而那**不是故障、是正常抑制**——按单条公式判，会把「系统正常工作」报成「观测漏计」：

1. `packets_seen == decoded_ok + rejected` —— 查传输层到解码层；
2. `decoded_ok == accepted + ignored_type + Σsuppressed_* + self_loop_dropped
   + undecoded + ifindex_mismatch + misconfigured_mibs` —— 查解码后有没有包没人认领。
   第 2 条**必须相等**：解开了却没人认领，说明有一条路径既没记 `accepted` 也没记 `suppressed_*`，
   它丢的包在界面上完全不可见。

不平即接收端存在**未计数的丢弃路径**，按自身故障报，不按设备故障报。
**实测佐证**（2026-11-06 两进程）：发 2 条 INFORM ⇒ `packets_seen=2 / decoded_ok=1 / accepted=1 / rejected=1`，两条都平；
只看 `accepted` 会读成「设备只发了 1 条」。
**界面口径**：服务端下发**原始计数**、前端不做算术（同 D15），并排写「收到 N 包 / 解开 M 条」——
`packets_seen > 0 且 decoded_ok = 0` 必须写成「**链路已通、接收端未解开**」，
**不许写成「设备没发」**（与 §二十六「未采到 / 这轮没读 / 未启用」不许混同是同一条纪律）。

**★ 2026-11-06 补：事件必须落库，界面才能回答「最近收到了什么」（第 30 张表 `trap_events`）。**
在此之前 trap 只写两个地方——Redis 的 `netpulse:trap:recent`（LPUSH + LTRIM 500 条，**是环形缓冲不是账本**）
与每分钟一行 `task_runs(task_name='trap_ingest')`（**只有计数没有事件**）。
于是「昨天 14:32 那个口 up 过没有」没有任何地方能回答：Redis 清一次就没了，`task_runs` 里只有数字。
界面的判据必须是**持久事实**，不是缓存内容。

- **表**：`sql/dm8/021_trap_events.sql`，字段按「一条 trap 能回答什么」取：
  `received_at`（UTC，**到达本机**的时刻，不是设备发出时刻）/ `source_ip` / `switch_id`（可空）/
  `trap_oid` / `event_type`（`link_up` / `link_down` / `other` / NULL=未解开）/ `port_ifindex` /
  `port_name`（ifDescr）/ `admin_status` / `oper_status` / `outcome` / `reason` /
  `security_name` / `engine_id` / `msg_id` / `sys_uptime_ticks`。
  索引 `received_at` 与 `(source_ip, port_ifindex, received_at)`。
- **`switch_id` 故意不加外键**（与其余表不同，三条理由）：① 事件是审计证据，级联删会丢掉
  「当时它发过什么」；② `SET NULL` 更糟——抹掉 id 后连是哪台都对不上，而 IP 可能已被复用给别的设备；
  ③ 外键会在每条 trap 插入时多做一次检查，而这条路径是按秒批量写的。
  允许指向已删除设备；列表查询按 `switch_id` 只读取 `switches.name` / `switches.ip_address`
  拼成 `switch_name` / `switch_ip`，join 不到两者都是 `null`、界面退回显示 `source_ip`
  （**不许因此把这一行藏掉**）。**`switch_ip` 是台账管理 IP，`source_ip` 是这条报文的
  UDP 源地址**：两者不一致时界面并列显示（多为台账 IP 在事件之后改过）。**关联只认源 IP**——
  设备若从非台账地址发，`switch_id` 为空、页面按「不在册」只显示 `source_ip`；
  `engine_id` 虽已落库，**当前不参与关联**。
- **落库判据**（`trap_events.should_persist()`）：**只排除 `ignored_type`**（依 §3.3 第 0 条，
  否则一次 VTY 登录就把列表刷满）；`accepted` / `suppressed_*` / `undecoded` / `ifindex_mismatch` /
  `misconfigured_mibs` **全落**。后三类是**故障证据**，比事件本身更值得留——少了它们，
  「收到了没解开」在界面上就与「设备没发」同形。
- **写入是批量，不是一包一 INSERT**：内存缓冲 + **1 秒或 50 条** flush（`asyncio.to_thread`），
  库慢不阻塞收包（§4.3.8 记过「7.2 秒被写库拖到 435.9 秒」）。缓冲上限 2000，
  **满了丢新的并计数**（`dropped` 可见）。`session_factory()` **必须在 try 里**——
  连接池耗尽时工厂自己就抛，写在外面会让「库慢」升级成「接收端停了」。
- **两个端点**：`GET /api/v1/trap/events`（分页 + 按设备/端口/类型/时间过滤 + `include_suppressed`；
  **`total` 是过滤后全集，不是这一页**）、`GET /api/v1/trap/stats`（Redis 快照 + 库内结局分布 +
  最近一行 `trap_ingest`）。两者都挂在 `httpapi_protected.protected` 上（B2-5：新端点不许手写鉴权）。
- **`published_at` 是必需的，不是锦上添花**：计数快照原先**没有时刻**，于是「进程停了」与
  「进程在跑但一包没收到」读出来是同一份旧数字——而两者处置相反。读不到该键（旧进程）返回
  `None`，**不许折成 0 或「刚刚」**。这是 §26.3「陈旧与正常不许同形」的同一条纪律。
- **界面的五种形状**（`trap` 页顶部健康条，一条都不许省）：从未上报 / 对账不平 / 快照陈旧（>60 秒，
  = 10 秒上报 × 6 次漏报）/ 一个包没收到 / 收到了没解开。**列表为空时必须按读数分别成句**，
  不许只说「没有事件」。
- **保留 90 天**：`purge_before()` 已实现，**尚未接进维护任务**——现在它只是一个可调用的函数，
  没有定时任务在删。接的时候与 §26.6 的 `status_cleanup` 放一起，不要另起 beat 条目。

### 3.3 Trap 洪峰抑制
linkUp/linkDown 在 STP 收敛、核心上联口震荡时会成片产生，若每个 Trap 都触发一次全表采集将形成任务风暴。抑制策略：

**0. 先过滤、再抑制（2026-11-06 新增，顺序不能反）。** 白名单按 **OID**，**不按「标准 / 厂商私有」判**。
本期只认 `{1.3.6.1.6.3.1.1.5.3 linkDown, 1.3.6.1.6.3.1.1.5.4 linkUp}`（判据取 `snmpTrapOID.0`），
其余记 `ignored_type` **计数**、**不进近期列表**——否则 500 条环形列表会被登录事件刷满，
「近期事件」那个界面就成了「谁登过交换机」。
依据是 2026-11-06 实测的 9 条真机 trap 分布：`linkDown` 2 / `linkUp` 2 / MSTP Forwarding 2 /
**VTY 登录 2 / VTY 登出 1**。**噪声的第一来源是管理面登录**（`hwUserLogin` / `hwUserLogout`，
`.56813.5.25.207.2.2` / `.2.4`，只要有人登设备就产生，且 VTY 通道轮换会稳定复现，与业务无关）。
**不能靠「看起来像不像端口事件」猜**：那 5 条非端口事件里 2 条是私有 OID、3 条是标准 OID，
且 `hwMstpiPortStateForwarding` 是**真正的信号但不是本期的信号**——按厂商私有/标准二分，两边都会切错。

1. **按事件类型去抖（2026-11-30 更正）**：同来源、同端口、同事件类型在 10s 窗口内的重复 Trap 合并为一次采集。
   **键是 `(source_ip, port_ifindex, trap_type)`**；`link_down` 与 `link_up` 分槽，快速 `down → up` / `up → down` 必须分别保留。
   旧键 `(source_ip, port_ifindex)` 会把相反状态变化一并合并：`.27` 两次约 2 秒快速拔插中，接收端 `linkDown → linkUp`
   实际相隔 8.1s / 9.8s，`link_up` 均落 `suppressed_debounce`（事件 734 / 736），页面默认折叠后看起来只收到 down。
   **用 `source_ip` 而不是 `switch_id`**：trap 到达时手上只有源地址，查 `switch_id` 要多一次库访问，
   而把库访问放进解析链路，会让「解析失败」与「查不到设备」混成同一个形状。
   MSTP `hwMstpiPortStateForwarding` 仍由白名单在第 0 条过滤，不因本键含类型而进入列表。
   > **顺带定一条语义，别让人以后猜**：`linkUp` **≠ 业务可用**——STP 收敛要到 `hwMstpiPortStateForwarding`。
   > 将来若要用 trap 做「这个口现在能用了」的信号，选哪个事件是**单独一次拍板**；本期不选，只用 `linkUp`。
2. **Trap 不再叠一次采集**：同一设备距最近一次 MAC 表采集不足 60 秒时，Trap 触发直接丢掉，**不推迟**已经排好的周期轮询。周期点到了就按 `P` 采集（V6-P1-11）。
   **例外只有未释放隔离口（2026-11-19 P4）**：隔离口的全部意义就是「链路还在、插拔还要看得见」，刚隔离完紧接着的插拔不能被 60 秒吞掉；判据只读 Redis `netpulse:isolate:ports`，读不到不豁免。
3. **上行口丢弃**：`role` 为 `uplink` 的端口产生的 Trap 不写探测请求（隔离口也不豁免这条）；
4. **队列有界**：探测请求 ZSET 的未过期条数 ≥ `W` 时丢弃新请求并计数，**不占周期轮的额度**；
5. **防自激环（2026-10-14 新增）**：**NetPulse 自己下发配置所产生的 Trap，不得反过来触发自己的采集。** §21.6 的 trap destination 下发会在被管设备上产生 Trap（配置模式下设备的 Trap 上报行为因固件而异，§15.10 实测），若这些 Trap 走 §3.2 回到采集侧，等于"我改你 → 你通知我 → 我再去读你"，批量下发 77 台时会自激成任务风暴。**做法**：trap-listener 侧按源地址与时间窗判定，**凡来自 NetPulse 自身 per-host 锁正在持有的那批设备的 Trap，一律丢弃并计数**；设备侧另按 §21.6 的做法屏蔽 NetPulse 账号自身的上报。**双向都要做**——只做设备侧不够（设备侧可能没配屏蔽），只做接收侧也不够（省掉设备侧配置，设备重启后屏蔽就失效）。
   > **为什么不能只靠 §3.3 的第 1–4 条**：那四条管的是 linkUp/linkDown 的**端口级洪峰**。自激环发生在**设备级**——一台设备一批配置动作可能只产生零到两条 Trap，总量完全在阈值之下，但每一台被下发的设备都会触发一次自己的采集。**量小不代表不成立**，所以必须单列。参照 SolarWinds NCM 配置 RTCD 时的官方建议 *"Disabling logging for NCM logins ensures that changes made by NCM don't trigger RTCD, which would result in a loop."*

   > **★ 2026-11-06 补两条同族自激——原设计只写了「配置下发」这一种，实测下来有三种。**
   > ① **阻断动作自激**：本产品 `shutdown` 端口**自己就会产生 `linkDown`**。本次抓到的 linkDown 带的是
   > `ifAdminStatus=1(up) + ifOperStatus=2(down)`（物理断链），而**我们下发阻断时是 `ifAdminStatus=2`**——
   > 两者在 `snmpTrapOID` 上完全一样。一旦接采集，`apply` 一批阻断就会产生一批 linkDown 回灌，
   > 形状与「有人拔线」无法区分。**判据只能用消息自带的 `ifAdminStatus`**（§4.2 已把它列为必修字段），
   > **不能靠 `held_by_us()`**：那个只在锁持有期间有效，锁一放这条就归不了因。
   > ② **全局 `trap enable` 把面放大了**：11-06 现场为了拿到链路事件起了全局开关，
   > 于是 ARP / STP / 登录等 feature 也往接收端发（9 条里 5 条与端口无关，见第 0 条）。
   > ⇒ **在解除「只记录」之前，白名单（第 0 条）与去抖（第 1 条）必须先在真机上验过**，
   > 否则一次批量下发 = 每台几十条通知 × 触发轮询 = 任务风暴。

**★ 2026-11-19 P4：六条抑制接上了真实作用对象（开关 `TRAP_TRIGGERED_PROBE`）。**
**★ 2026-11-20 改为跟随准入**：不再要求运维另开一个开关——不配 `TRAP_TRIGGERED_PROBE`
时，`ENFORCE_MODE=dry_run/apply` 即视为开，`off` 即视为关；显式 `=0` 仍可单独关掉，
显式 `=1` 在 `off` 下也强制开。理由：隔离动作的下发延迟 = 等下一轮 `P`，而 Trap
到达时已经知道是哪个口，补一轮采集是最直接的加速；「开了准入却忘了开加速」是
配置漂移，不该由人记。
accepted 的 `link_up` / `link_down` 会写一条**按台探测请求**：

| 键 | 语义 |
|---|---|
| `netpulse:collect:trap_probe` | ZSET，member=`switch_id`，score=**请求过期时刻**（30 秒） |
| `netpulse:collect:trap_probe:seen:<sid>` | `SET NX EX 10`，同台高频插拔只留一条 |
| `netpulse:isolate:ports` | SET，`switch_id|ifindex`，未释放隔离口（只豁免第 2 条 60 秒抑制） |

派发器在周期轮之前处理探测：`claim_probe` **只避让 `inflight`、不读不写 `due`**，
`room = W − inflight` 与周期轮共用；拿到后投 `netpulse.trap_probe`，任务结束时
**`abort()` 还 inflight、绝不 `finish()`**（`finish` 会改写下一轮 due）。
探测走 `poll_switch(probe=True)`：取数、结算、台账、事件、阻断照常，
但**不写状态/可用性样本、不跑旁路与负载列、不推进 `poll_seq`、不刷新
`last_collect_time`**；失败不结算，因此不推进 `miss_rounds`。`task_runs` 的
`message` 带 `probe=True / probe_reason='trap'`，供 P5 的扫描计数排除。

**Redis 写路径 fail-close**：不可用时 listener 不写请求（事件照记）；
读隔离集合失败时**不豁免** 60 秒抑制（宁可不探，不误探）。
开关关着（`ENFORCE_MODE=off` 且未显式开）时行为与 2026-11-06 的「只记录 + 计数」完全一致。
**解除/回滚**：`TRAP_TRIGGERED_PROBE=0` 并重启 trap-listener 与 worker；
已在队列里的请求 30 秒后自然过期，不改 due。
**2026-11-20 真机验证**（`.27`，`ENFORCE_MODE=apply`）：trap_events 380/381
（`link_down` 18:14:18 / `link_up` 18:14:24）落库；手工投一条探测请求后，
派发器在 10 秒内投出 `poll_switch(probe=True)`，`task_runs.message` 为
`probe=true / probe_reason=trap`，且 `poll_seq` 与 `last_collect_time` 均未变。
这条链改变的是「插拔后多久看到」，**不改变判定依据仍是轮询读到的表**。

### 3.4 移植边界

| 能力 | 做法 |
|---|---|
| SNMP walk / set | PySNMP。叶名用标准 MIB 的文字名 |
| SSH 显示与配置 | Netmiko `ConnectHandler`。`device_type` 见 §九 |
| 队列 | Celery。`collect` 与 `enforce` 分开。`enforce` 与 `ops` 分属同一镜像里的两个进程。采集 worker 仍共用一个 `collect` |
| MAC / ARP / LLDP / ifIndex | MAC 主路径对照 `SNMP::Info::Bridge` 的 `qb_fw_port()`（`dot1qTpFdbPort`）。**标准兜底对照同一模块的 `fw_port()`（`dot1dTpFdbPort`）→ `bp_index()`（`dot1dBasePortTable`）→ `i_vlan()`（`dot1dPvid`），用法与 manpage 的三步取值逐字同构**：`$bp_id = $fw_port->{$fw_index}; $iid = $bp_index->{$bp_id}`——即「标准表给桥端口号、必须再经 `dot1dBasePortIfIndex` 换 ifIndex」这条语义是 `SNMP::Info` 本来就明写的做法，不是本方案发明的（§1.6 列为「只借用语义，不拷贝源码」，查证记录见 §4.3.1）。ARP 对照 `at_paddr`、`at_netaddr`。LLDP 对照 `LLDP-MIB` |
| 厂商私有叶 | 端口映射用 `hwL2IfPortIfIndex`（`1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2`），Q-BRIDGE 有行时也用。没有该叶才用 `dot1dBasePortIfIndex`（`1.3.6.1.2.1.17.1.4.1.2`）。**`mac_source = 'snmp_l2mam'` 的设备每轮不读映射列**——那条路径的 MAC 表已给出 ifIndex，选择规则见 §4.3.4。MIB 文件从 netdisco-mibs 取用，保留版权头 |
| 改 VLAN、关端口的命令顺序 | 阅读 PacketFence 的 `pf::Switch` 后用 Python 重写。不提交其 Perl 源码 |
| 策略、结算、快照、幂等 | 本方案自写，见 §1.6 |

---

## 四、 检测模型：三通道冗余

### 4.1 为什么不能只靠 SNMP Trap
1. 标准 MIB-II **无"新 MAC 出现"事件**；要拿到需先开 port-security，而其违约动作是 err-disable（等于交换机自己 `shutdown`），与本产品策略引擎竞争。
   > **更正（2026-11-04，依据本地 MIB 原文 + 华为官网逐版本核对，见 §22.7 增量复核）：port-security 不是唯一路径。**
   > 标准 BRIDGE-MIB 确实只有 `newRoot` / `topologyChange` 两条 notification（`vendor/mibs/huawei/BRIDGE-MIB:137`，
   > RFC 1493 / 4188 一手文本一致；华为 MIB 参考把它们重导为 `MSTP/1/NEWRT`、`MSTP/1/TOPOC`），
   > **但华为私有 `HUAWEI-SWITCH-L2MAM-EXT-MIB:280` 的 `hwMacTrapAlarm`（`1.3.6.1.4.1.2011.5.25.315.3.1`）
   > 就是"MAC 被学到或老化"的 notification，OBJECTS 只有一列 `hwMacTrapMacInfo`（`:266`，`OCTET STRING`，
   > 描述 "The information of mac-trap."），**不需要 port-security、也就不与本产品策略引擎抢 err-disable**。**
   > **这条更正不改变产品结论**：B 信号仍不采用，理由换成三条实测成本——该命令是**接口视图**、缺省未使能、
   > 覆盖式（现场 2041 个 `user` 口逐口下发），现场 77 台**当前零启用**，且 `hwMacTrapMacInfo` 的字节布局**无公开定义**。
   > **结论的口径从"设备给不出"改成"设备给得出但不划算"——后者才是可以拿去拍板的说法。**
2. Trap 走 UDP，**不可靠、会丢包**；Listener 重启窗口内事件永久丢失。

### 4.2 通道一：linkUp/linkDown Trap（近实时弱信号）
- **Trap 是 IF-MIB 的 `linkUp` / `linkDown`**（`1.3.6.1.6.3.1.1.5.4` / `.5.3`）——2026-11-06 真机抓到的正是这两个 OID，变量绑定里取 `ifIndex`。
- **★ 本节原先两条命令的归属都错过，2026-11-06 一并定清（这是「别把厂商语法混用」的第 2、3 个实例）**：
  ① `snmp-server enable traps linkupdown` 是 **Cisco IOS**，VRP 上不成立（2026-10-14 已更正）；
  ② 后来改写的 `snmp-agent trap enable feature-name ifnet …` **在 VRP 上开不出链路事件**——2026-10-16 实测 `IFNET` 列表里**没有** linkUp/linkDown，
  接口链路事件在 **`RUMNG`**（`display snmp-agent trap all` 里 `FMRuMngRuPortLinkUp` / `Down` 的 Default 与 Current 都是 `on`，§15.10.1.2）。
  ⇒ **「设备发不发链路事件」不靠单条 `trap enable` 决定**：11-06 那次是「全局 `snmp-agent trap enable` + v3 group 补 `notify-view HWview`」之后才发出来的，
  而**缺 `notify-view` 时通知在出站前就被视图过滤器整块丢掉，设备侧四个计数器一个都不动**（§15.10.1.4 定因）。
  **这条对 §21.6 的直接后果**：下发的判据不能是「有没有 `trap enable`」，必须是**前置两样都查实**（group 有 `notify-view`、feature 的 `Current` 为 `on`）；
  而且**全局 `trap enable` 是副作用很大的动作**（ARP/STP/登录一起开），能不下就不下——本产品不下发它。
- **Trap 的目的地址由 `snmp-agent target-host` 配置，不在本节，也不在 §3.2**。`snmp-server host`（IOS）与 `snmp-agent trap destination`（**H3C Comware**）都不是华为 VRP 语法。三者互不相同，不要混用。
- 解码后的语义与 PacketFence `normalizeTrap` 同形：取 `snmpTrapOID.0`（`1.3.6.1.6.3.1.1.4.1.0`）判类型，
  从**接口列**取 ifIndex，归一化成 `{trap_type, trap_ifindex, source_ip, received_at, admin, oper, ifname}`。这个语义在 Python 里实现。
  - **⚠ 2026-11-06 更正：「从 `ifIndex.1` 取 ifIndex」是错的。** 真机 `linkDown` 的 varbind 是
    `1.3.6.1.2.1.2.2.1.1.8 = 8`——`ifIndex` 是**列**（`.2.2.1.1`），**实例后缀是端口自己的 ifIndex**（`8`）。
    正确取法是「取该列下的**实例后缀**，并断言 `后缀 == 值`」。`ifIndex.1` 只对 1 号口存在，
    照原句实现，8 号口要么取不到、要么永远读成 1，**而且不报错**。
  - **一次插拔的完整 varbind（实测，`Gi0/0/2`，ifIndex 8）**：`ifIndex.<8>=8`、
    `ifDescr.<8>="GigabitEthernet0/0/2"`、`ifAdminStatus.<8>`、`ifOperStatus.<8>`；
    MSTP 那条另带 `ifName`（`1.3.6.1.2.1.31.1.1.1.1.8`）。**`ifDescr` / `ifName` 可以拿来跟库里的 `port_ifindex` 做一次自校验**——
    对不上就记 `ifindex_mismatch` 而不是硬绑，这是同 §二十五「库里三列有值时以库为准」同族的处置。
  - **`admin` / `oper` 必须进归一结构，不是可选字段**：`admin=1(up) + oper=2(down)` = **物理断链**；
    `admin=2(down) + oper=2(down)` = **有人把它关了，包括我们自己**（§3.3 第 5 条①）。
    不存这两列，接采集那天必然把自身阻断读成外部事件，而两者的 `snmpTrapOID` 完全一样。
- 端口 up ⇒ "可能有设备接入"，触发一次该设备的 MAC 表采集，**而非直接判定违规**。
  **⚠ 2026-11-06 本期收窄（拍板 4）**：trap 落地先「只记录 + 计数」，**不驱动采集**；
  这条设计保留、实现延后，解除条件见 §3.3 末。
- **★ 2026-11-06 实测：trap 会丢，而且丢得不均匀，所以它只能是「加速器」。**
  9 个到达包的 `msgID` 是 `81, 84, 86, 87, 88, 89, 90, 92, 93`——**缺 82/83/85/91**，
  同一台设备、同一条链路上至少 4 个序号没到。两个推论直接进设计：
  ① **不能假设「一次插拔的两个事件都收得到」**：这次 `linkDown` 与 `linkUp` 相隔 24~44 秒，
  丢了 linkUp 就会读成「这个口一直 down」；② 兜底仍是 `ifLastChange` 与周期轮询（§4.3），
  **trap 只提供「事件时刻」，不提供「当前状态」**。这与 §4.1 第 2 条「Trap 走 UDP，不可靠、会丢包」是同一件事的两个证据面，
  一条来自协议特性、一条来自这次的序号缺号。
- 受 §3.3 洪峰抑制约束，另受 §21.6 的防自激环约束。
- **Trap 接收端配置与下发归 §21.6**，本节只讲判定语义。

### 4.3 通道二：MAC 地址表轮询对账（确定性主通道）
- 周期仍按规模选择 `P`（20/50 台 60 秒，200 台 90 秒）。这是轮询间隔，不是 CLI 包络里的 worker 数。
- **主路径是 PySNMP**，只走华为 VRP 的 `Q-BRIDGE-MIB`：
  - 在基础 community 上 walk `dot1qTpFdbPort`。索引是 `dot1qFdbId` 与 MAC，VLAN 取 FDB 索引，对照 `SNMP::Info::Bridge` 的 `qb_fw_port()`。
  - 桥端口号优先用 `SNMP::Info::Layer3::Huawei` 写明的 `hwL2IfPortIfIndex`（`1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2`）。Q-BRIDGE 有行时也用这一叶。没有该叶时才用 `dot1dBasePortIfIndex`（`1.3.6.1.2.1.17.1.4.1.2`）做端口号映射。**`dot1dTpFdbPort` 是标准兜底表（2026-10-13 修正，原写「不用来采 MAC」）**，取数阶梯与实测见 §4.3.1。**注意：`hwdbDynFdbTable` 的 `hwDynFdbPort` 返回的就是 ifIndex，L2MAM 路径不需要任何映射**，见 §4.3.4。
  - `community@vlan` 在华为上为空，不能单独当作这张表为空。基础 community 的 `dot1qTpFdbPort` 有行，就停在 SNMP。
  - 接口名用 `IF-MIB` 的 `ifName`。
   - **★ 接口变化时刻用 `ifLastChange` 采集（2026-10-16 新增并已在 `.27` 实测）** ——
     OID **`1.3.6.1.2.1.2.2.1.9`**（`ifEntry` 的**第 9 个子列**，**不是 `.32`**——
     `.32` 是 `ifHCOutUcastPkts`），类型 `TimeTicks`。IF-MIB 原文：
     *"The value of sysUpTime at the time the interface entered its current operational state."*
     **换算**：`变化时刻 = 采集时刻 − (当前 sysUpTime − ifLastChange − K)`。
     采集时要一并读 `sysUpTime`（`1.3.6.1.2.1.1.3.0`）。
     ⚠ **`K` 这一项是 2026-11-06 实测新加的，见本节末「★ 换算式的逐台偏差 `K`」**——
     没有它，`.27` 上算出的时刻系统性早 ~286 秒。
     **这里的 `K` 是「时间基偏差的秒数」，与 §2.2 的并发度 `K_i` / 包络 `K(P)` 无关，不是同一个东西。**
     - **★ 全网实测（2026-10-16 15:14，3 轮探针，`8/1`、并发 3）**：
       **77 / 77 台全部采到，0 台 0 行**；行数中位 **33**、区间 **13 … 116**，
       **与 `ifOperStatus` 逐台完全相同（77 / 77）**——两列在 `ifEntry` 第 8、9 列，
       同表同索引空间，行数本就该一致，**这是一次独立验证**。
       该列逐轮秒数 `n=231`：**中位 0.296 秒 / P95 0.719 / 最大 2.123**，
       同轮对照组 `ifOperStatus` 为 **0.284 / 0.762 / 1.587**——**两者同量级**，
       说明这一列的代价与「读一次接口表」相当，不是额外的大开销。
       **加列没有增加任何作废**：两口径都是 **77/77 有有效样本、0 轮作废、无新增零有效**。
       ⚠ **`Load(P=60)` 未更新**，理由见 §2.5 的口径说明。
     **`.27` 实测**（S5735S-S48T4X-A / V200R022C00SPC500）：整列 **57 行**、
     `completed=true` / `end_of_column` / `crossed_mid_walk=0`，其中 **55 行为 0、2 行非 0**，
     而那 2 行正是当天被物理插拔过的 `ifIndex 7`（GE0/0/1）与 `ifIndex 8`（GE0/0/2），
     ~~**换算出的变化时刻与人工操作时刻吻合**~~
     **⚠ 这句已被 2026-11-06 的对照实验否证**：当时没有独立仪器记住插拔时刻，
     「吻合」是拿分钟级的印象判的；真机带仪器复测到的固定偏差见下面 `K` 那框。
     **它比轮询 `ifOperStatus` 强在哪**：轮询只能说「现在是 down」，
     变化时刻只能定位到**两次轮询之间**；
     ~~`ifLastChange` 给的是**精确到 0.01 秒**的时刻~~
     **准确的说法（2026-11-06 收窄）**：**分辨率**到 0.01 秒（tick 粒度实测没问题，
     `age` 随 `sysUpTime` 1:1 增长、两次 stamp 之差 36.67 秒与真实断开时长吻合），
     但**准确度差一个逐台常数 `K`**——未标定 `K` 时这一列只给**相对量**，不给绝对时刻。
     **而且它完全不依赖 Trap。** 参照 §1.6 的 SolarWinds NPM *Downtime History*
     （官方原文称其 *"useful, for example, for SLA providers who want to prove specific
     times of interface or port unavailability"*）——**这类需求轮询 `ifOperStatus` 本就满足不了**。
     ⚠ **值 0 是有效值，不是「没实现」**：IF-MIB 原文说明
     *"If the current state was entered prior to the last re-initialization of the local
     network management subsystem, then this object contains a zero value."*
     **`.27` 上 55/57 行为 0 正是这个原因**（那些口的状态早于 NMS 子系统上次初始化）。
     **判读规则：`0` ⇒ 该口自 NMS 子系统上次重启以来没变过，不是不存在。**
     把 0 当成「没采到」，会把一次「55 个口没变化」误报成「55 个口缺数据」——
     **与「残表当整表」同族**：两者在返回值上都长得一模一样。
     - **★ 换算式的逐台偏差 `K`（2026-11-06 判别实验，`.27` / V200R022C00SPC500，`ifIndex 8`）**
       留档 `test/2026-11-05-trap-retest/`（`iflc_watch.py` + `iflc_hold.py`，
       2026-11-06 08:05–08:23 用户现场配合拔插，**纯 GET 不写设备**，三对象同一次请求取样）。
       **实验形状**：把线**拔下保持 36 秒**（不是插一下就回），期间每 2 秒读一次
       `sysUpTime` + `ifOperStatus.8` + `ifLastChange.8`。判据只有一条——
       **持续 down 期间 `age = sysUpTime − ifLastChange` 要么归零（列正常），要么仍 ~285 秒不动（时间基不同源）**。
       结果：**`ifOperStatus.8` 确实连续 18 个读数 `down(2)`，而 `age` 从 286.2 涨到 320.4，没有一个样本接近 0**；
       插回后 stamp 前进 **3667 ticks = 36.67 秒**（= 真实断开时长），`age` 立刻回到 **285.7**。
       16 次事件（两次实验合计）的 `age` 复位值全部落在 **285.3 ~ 288.1 秒**（极差 2.8 秒）。
       **所以本固件写的是 `ifLastChange = sysUpTime_at_event − K`，`K ≈ 285.5` 秒**，
       IF-MIB 那句 *"The value of sysUpTime at the time…"* 在本台**不成立**。
       `K` 在小时级不漂：用 14 小时前那次真实插拔（昨天 10:05:21 UTC 插回，`phy-B-*.jsonl:21`）独立反推得 `K = 290.0` 秒，
       与 285.3~288.1 相差在昨天的采样粒度（≤17 秒）之内。**⚠ 这条是推算不是直测，只支撑「不漂」，不支撑「精确」。**
       **落地要求三条**：
       ① **不许把 285.5 写进代码**——单台单固件的一手观测，与其他「实测只限这一台这一版」的同款纪律一致；
       ② 要绝对时刻就得**逐台标定 `K`**：对一个刚变化的口采一次样，`age` 即 `K + 检测延迟`，
       标定动作本身需要一次可观测的事件（物理插拔或一次 `shutdown`/`undo shutdown`）；
       ③ **未标定时只允许用差值**：`ifLastChange` 变了 ⇒ 自上次采样以来这个口变过（不受「变完又回来了」影响），
       以及「进入当前状态持续了多久 = `age − K`」。
       ⚠ **另有一条这一列的本质上限**：它只有一个格，**存的是最后一次进入当前状态的时刻**——
       本轮 down 的 stamp 在 36 秒内就被 up 的 stamp 覆盖，**中间那次断开只能知道「发生过」，拿不到时刻**。
     - **★ 2026-11-07 更正／细化（只读评估，`backend/netpulse/if_change_readiness.py`）**：
       上面 ② 写的「逐台标定 `K`」**比原估的更贵，且不能离线算**，三条必须一起记住：
       ① **`K` 的观测值是上界，不是 `K` 本身**：`age = K + 检测延迟`，延迟 ≥ 0 ⇒
       每次事件复位后的 `age` 都 **≥** `K`，最紧上界是 `min(观测)`。
       `.27` 16 次事件落在 **285.3 ~ 288.1 秒**（中位 286.5），所以严格能写的只有
       **`K ≤ 285.3` 秒**；本节那句 `K ≈ 285.5` 是取整近似、**不是这 16 个观测的统计量**，
       更不许写进代码。`observed_k_upper_bound()` 已把这个方向固化成函数。
       ② **单份离线快照标不出 `K`**：`age = K + 距上次真实变化的时长`，
       一个方程两个未知数。静止 14 小时的口读出 `age≈50900s` 与「K 很大但刚变过」
       逐字同形 ⇒ 分离必须靠**已知时刻的可控事件**，77 台各要一次现场动作。
       ③ **全网 77 台的列值从未落盘**：`switch_ports` 无列、`sql/dm8/` 无 `last_change`、
       `collect_columns.py` 未引 `IF_LAST_CHANGE`；10-16 / 10-17 两批「8 列含 ifLastChange」
       波次留档存的是**耗时与行数**（只有 `with_if_last_change: true` 这个布尔），
       **没有一格列值** ⇒ 「用已有样本算逐台 K 分布」这个提法不成立，可标定台数是 **0/77**。
       **换算是纸面能力的判断不变**；但换算器本身 2026-11-07 已修：
       旧 `decode_if_last_change()` 签名里**没有 `K`**，默认按 `K=0` 直接给绝对时刻，
       等于把本节警告的 bug 实现了一遍。现在「不传 `k_seconds`」只给相对量
       （三态 `never_changed` / `uncalibrated` / `calibrated`），确认无偏差要显式传 `0.0`。
     - **★ 收益面量化（同一轮只读取证，截至留档）**：`.27` 相邻 `collect_switch`
       实测间隔 **150.2 / 中位 160.0 / 169.6 秒**（`task_runs` 30 轮）；
       `trap_events` 22 行里同 ifIndex 的 `link_down → link_up` 配出 **8 对**，
       时长 8.5 ~ 65.8 秒，**8 对全部短于 160 秒轮询间隔**（其中 4 对期间夹了别的口事件，
       疑似「拔 A 插 B」交替实验，其时长不是单变量实测，已单独标 `cross_port_pairs`）。
       ⇒ 轮询对这些短断开**整段不可见**，`ifLastChange` 的**差值**能把「发生过」救回来；
       但按上面那条本质上限，它**给不了时刻与断开时长**，
       **trap 的增量价值仍应表述为「带时刻的瞬时事件」**（PLAN §8 第 11 条），两件事不许混着卖。
     - **★ 轮询延迟的实测数（同轮，`task_runs` 只读查询 `switch_id=3172`）**：
       `.27` 今天 12 次轮询的**实测间隔 160.0 ± 0.1 秒**（`P=150` + 本台 2.3~3.9 秒）。
       拔线与插回在 **00:22:29 / 00:23:05 UTC**，生产轮询落在 **00:21:43 与 00:24:23 UTC**，
       **36 秒的 down 整段夹在两次采样之间，一次都没看到**，库里与界面与「从没断过」逐字相同。
       **结论口径**：轮询侧「状态被看到的延迟」是 **0 ~ 一个实测间隔（本机 160 秒）的均匀分布**，
       中位 ~80 秒，不是可承诺的常数；**短于该间隔的断开有 ≈`1 − 时长/间隔` 的概率整段不可见**。
       库里**没有端口状态历史表**，所以「哪一轮第一次看到 down」这类问题现在**无法回答**。
       **这是 §22.7「要不要引入事件源」的量化前提**，也是上面那条「接线 `ifLastChange`」
       作为**更便宜的替代**的理由（不改设备配置、不加监听端口，只加一列 + 一个常数标定）。
     - **⚠ 本节写的是「必采列」，但代码目前没接线（2026-11-06 核对；11-07 复核后结论不变）**：
       `checks.py:214` 有 `IF_LAST_CHANGE` 常量、`if_change.py` 有换算器与「只认变大」的规则和单测，
       但**没有任何一处 walk 用到该常量**，`sql/dm8/` 全目录 grep `last_change` 为空、
       `switch_ports` 没有存它的列。⇒ 上面两条今天**都是纸面能力**，
       要么接线（列 + 换算 + 逐台 `K`），要么在 §21.6/§22.7 的收益论证里**不要引用它**。
       **11-07 只修了换算器的 `K` 缺口、并交付只读评估 `python -m netpulse.if_change_readiness`，
       没有接线、没有加列、没有改采集**——`if_change.py` 在生产代码里仍是零引用。
       接线的前置比 11-06 写的更明确：77 台各一次已知时刻的可控事件（见上一条 ②），
       不是一次批量计算。
  - **取数阶梯（2026-10-14 新增，四级）**：`①` 标准 Q-BRIDGE `dot1qTpFdbPort`（记 `snmp`）→ `②` 华为私有 `hwdbDynFdbPort`，**2011 与 56813 两棵子树都试**（记 `snmp_l2mam`）→ `③` 标准 BRIDGE-MIB `dot1dTpFdbPort`（记 `snmp`）→ `④` CLI `display mac-address`（记 `cli`）。**② 排在③ 前面不是因为②更标准，而是因为它更富**：私有表的 `hwDynFdbPort` 直接给 ifIndex、索引里还带 VLAN；标准表给的是**桥端口号**，要再经 `dot1dBasePortIfIndex` 映射，且**索引里没有 VLAN**。③ 是**企业号不认识时的兜底**——两棵私有子树都不认，只说明我们没有那台的 MIB，不说明它读不到 FDB，此时不该直接退去占一个 SSH 会话（§2.2 的 `K_i`）。**③④ 之间只差一个判断，不要把③ 省掉**：非华为固件的 ntc-templates 本来也解析不了，④对真正的异厂商设备是死路。
  - **★ 两棵私有子树的 FDB 表在 72 台设备上逐行对拍通过（2026-10-15），合计 17,822 行、值不符 0；但两组用的对齐方法不同，第③级的换算目前只在 2011 组实测成立。** 采样与判据见 `test/2026-10-15-56813-sampling/`，**56813 组 50 台 + 2011 组 22 台**：
    - **2011 组 22 台的 5,379 行是真·两条独立路径对撞**：标准 `dot1dTpFdbPort` 给的桥端口号 → **`dot1dBasePortIfIndex`（`1.3.6.1.2.1.17.1.4.1.2`）** → ifIndex，与私有列 `hwDynFdbPort` 的值逐行相等。**「③ 要经 `dot1dBasePortIfIndex` 换 ifIndex」这条原设计在 2011 侧实测成立**；
    - **56813 组 50 台的 12,443 行用的是私有映射列反查**（`ifindex_to_l2if[私有值] == 标准 dot1dTpFdbPort 值`，0 处解不出、0 处不符），已证的是**标准桥端口号 == 私有 l2if 号**与**私有 FDB 值 ∈ `hwL2IfPortIfIndex` 的 ifIndex 值域**；**`hwDynFdbPort` 的值就是 ifIndex、② 路径不需要任何映射**这条不变；
    - **★ 更正（2026-10-15 14:48）：56813 组从没读过 `dot1dBasePortIfIndex`，「两条独立路径对撞」目前只在 2011 组成立。** 那 55 份样本里的 `base_port_ifindex_std` 读的是 `1.3.6.1.2.1.17.4.4.1.1`（真身 `dot1dTpPort`，值恒等于索引，**据此写出的「参照物恒等」是平凡成立**），落盘 verdict 的 `alignment` 字段也明写「用私有映射列反查」。**本节原写「56813 组 12,443/12,443 落在 `dot1dBasePortIfIndex` 给出的 ifIndex 集合内」——那是把 2011 组的结论外推到了 56813 组，现撤销。** 错因不是 OID 再标错（OID 这次核过），而是**改完 2011 组的判据后，没有回头核对 56813 那批样本里到底有没有这一列**。**补采 2 列（`…17.1.4.1.1` + `…17.1.4.1.2`，每台约 0.4 秒、纯只读）即可闭合**，已列入 `test/2026-10-14-gap-list/NOTES.md` 的必采项 N1；补采前「私有值 == ifIndex」在 56813 侧仍只有单一来源；**★ N1 已于 2026-10-15 15:09 执行并闭合**：56813 组 **54 台**补读真列 `dot1dBasePortIfIndex`（每台 2 列中位 0.193 秒、区间 0.114–0.28 秒、纯只读），与主轮私有 `hwDynFdbPort` **按 MAC 两条独立路径对撞**——**13,976 个公共 MAC 全部对齐，值不符 0、桥端口缺映射 0**；2011 组 22 台同判据 5,370 个全对齐，**全网 76 台 / 19,346 个公共 MAC 两路一致**。**被撤销的那半句这次是实测出来的，不再是外推**——差别不在于结论相同，而在于证据换成了真列。对拍脚本 `test/2026-10-15-56813-sampling/compare_n1_bridge_map.py`，汇总 `compare_n1_summary.json`、逐台 `compare_n1/*.json`；
    - ★ **但 `dot1dBasePortIfIndex` 的 OID 在 `dot1Base` 子树（`.17.1.4`）下，不在 `dot1dBridge`（`.17.4`）下** —— `.17.4.4.1.1` 是 **`dot1dTpPort`**（值本来就是 ifIndex），`.17.4.1.2` 一带是 **`dot1dTpPortMaxInfo`**（1500 是上限值）。**这两个都别拿来做映射**。
    **同一轮里我因为把这两个 OID 标错，得出了「③ 的映射在智选设备上不可用、会把 ifIndex 稳定算错 5」的错误结论，并已写进本节；现撤销。** 错因与经过：见 `test/2026-10-15-56813-sampling/NOTES.md` §十三。**教训不是「OID 要小心」，而是「写进规格的每个 OID 都要能当场用解析器指出它叫什么」** —— `resolve_oids.py` 一条命令就能查，而我当时是凭印象写的。
  - **索引形态与子树/固件族相关（2026-10-15 实测 72 台）**：**56813 组 50 台全部 9 段**，8 段形态**一台都没出现**；**2011 组 22 台里 21 台 9 段、1 台 8 段**，而那 1 台正是 YunShan V600R023C00SPC500（`407`）—— 与本节形态表里的旧记录一致。**所以「8 段」目前只在 2011 侧的 V600 上见过，不能跨组假设**；同样，**「56813 恒为 9 段」也不是恒等式**，那只是这 50 台的实测结果。**这 50 台覆盖 4 种固件（V200R021C10SPC600 23、V200R021C01SPC200 23、V200R022C00SPC500 5、V200R021C00SPC100 4，合计 55 份样本），全是 V200R021/R022、没有一台 V600** —— 而 8 段只在 V600 上出现过，**所以本批样本在 56813 侧对 8 段既不能证实、也不能证伪**，要有 56813 的 V600 设备才能判（离线脚本 `test/2026-10-15-56813-sampling/offline_gap_check.py` 第 1 节即这份固件分布）。
  - **采样比对出现「差一条」时先重读，别下结论**：全量轮里 3 台各出现 1 个「仅标准表有、私有表没有」的 MAC（`2612` / `2804` / `340`），**私有列先读、标准列后读，中间新学到的 MAC 只会出现在后者**；三次重读全部转为 PASS。**方向性是关键判据**：设备漏报会稳定复现，重读即消失的差异属于采样时刻。
  - **推进判据写死：某一级只有在「`completed` 为真 且 `rows > 0`」时才被采纳，否则下推。** 2026-10-14 全网复测给出了不能按 `completed` 推进的硬证据：**可达 75 台的 Q-BRIDGE 全部「子树实装、表存在但空」**（`completed=True` 而 `rows=0`），若按 `completed` 采纳第①级，**全网都会拿到空表、把所有在线终端判成离线**——§4.3「成功的空表」陷阱在本批固件上是**必然发生**，不是小概率。**同一轮实测给出③的实际形态**：`dot1dTpFdbPort` 在 75 台里 **73 台有行**（中位 323 行、最大 434、合计 19765），**覆盖面远广于①**；即本批设备的阶梯实际执行路径是 **② → ③**，①恒空、④只在 SNMP 整体不通时用。

#### 4.3.1 采集路径按型号分叉（V7 实测后新增）

**实测反例（本段 2026-10-14 已更正，见段末更正框）**：现场 S5720-52P-LI-AC / VRP V200R010C00SPC600 的 `dot1qTpFdbPort` **恒为 0 行，但设备 FDB 明确非空**（`dot1qTpFdbPort` 在 21 台上全 0 行；~~与 `dot1dTpFdbPort` 恒为 0 行~~——**这一半是错的，`dot1dTpFdbPort` 有行，见更正框**）**——`display mac-address` 有 **416 条**（全部 dynamic，跨 9 个 VLAN：`190` 227 条、`191` 66、`300` 47、`193` 22、`192` 19、`241` 16、`195` 12、`189` 4、`321` 3；端口 `GE0/0/52` 409 条、`GE0/0/48` 5、`GE0/0/6` 与 `GE0/0/12` 各 1）。用真实条目定点 GET 两张表，抽样 8 条全部取不到值；对整棵 `1.3.6.1.2.1.17` 枚举可见 `GETNEXT(1.3.6.1.2.1.17.5.1.4)` 直接跳到 `1.3.6.1.2.1.17.6.1.1.2.0`，即该子树在 agent 的树里**根本不存在**（同子树的 `dot1dBasePortTable` 45 行、`dot1qVlanTable` 4094 行均正常）。**⚠ 这条枚举证据测的也是错 OID：按 BRIDGE-MIB 原文 `dot1dStatic ::= { dot1dBridge 5 }`，`.17.5` 是 `dot1dStatic` 子树、qBridgeMIB 实为 `.17.7`。「该子树不存在」这句话对 `.17.5` 成立，对 Q-BRIDGE 没有证明力——见下方更正框。**

> **更正框（2026-10-14）：本段的三个 OID 有两处是错的，其中一个错进了生产代码。**
>
> **① `mac_probe.QBRIDGE_FDB` 指错了子树。** 代码里写的是 `1.3.6.1.2.1.17.5.1.4.1.2`，
> 而按 `vendor/mibs/huawei` 原文 `dot1dStatic OBJECT IDENTIFIER ::= { dot1dBridge 5 }`
> ——**`.17.5` 是 `dot1dStatic`，qBridgeMIB 是 `.17.7`**（`resolve_oids.py` 已核）。
> 这个 OID **根本不存在**，GETNEXT 一跳就出前缀，于是**判据第 1 级恒判 0 行、形同虚设**。
> **它没有改变现网任何一台的结论**——用原文真身 `.17.7.1.2.2.1.2` 复核，抽检 12 台同样 0 行。
> 修它不是为了立刻改行为，是为了不留一个「标着 `dot1qTpFdbPort`、指着 `dot1dStatic`」的常量。
>
> **② §4.3.1 表里的 `dot1dTpFdbPort` 写成 `.4.3.1.1.2`，不存在。** 原文是
> `dot1dTpFdbPort ::= { dot1dTpFdbEntry 2 }` = **`.4.3.1.2`**；`.4.3.1.1` 是
> `dot1dTpFdbAddress`（`MAX-ACCESS not-accessible`，没有子标识符）。
> 按真身实测：**四代四款（华为 2011 S5720 / S2700、智选 56813 S5735S、YunShan V600）
> 112~452 行，全部走到列尾**；再扫全网 **59 台可读设备全部有行、0 台空列**。
> **所以「`dot1dTpFdbPort` 全 N 台 0 行」这个结论是错的，本方案据此把它升级为标准兜底表。**
>
> **③ 表里的 `dot1dStpPortTable` 写成 `.4.1.1`，也是错的。** 原文
> `dot1dStpPortTable ::= { dot1dStp 15 }`，`dot1dStp = { dot1dBridge 2 }`，真身是
> `.2.15`（列 `.2.15.1.1`）；`.4.1.1` 是 `dot1dTpPortEntry`。按真身实测四台
> 18~52 行，按 `.4.1.1` 测当然 0 行。
>
> **④ 唯一复核后维持的，是 Q-BRIDGE 那一条。** 抽检 12 台，设备**全部响应**
> 且 `dot1qTpFdbPort` 确为 0 行——**这一条 V7 原记正确，没有被上面的更正误伤**。
> 这也是为什么阶梯里② 排在③ 前面：Q-BRIDGE 不是被更正掉的，是本来就空。
>
> **⑤ 错误的来源与扩散路径，值得记下来。** `test/2026-10-12-device-verify/` 那批脚本
> （`collect_snmp.py` / `probe_all_switches.py` / `probe_fdb_recheck.py` 等）
> **整批用的就是 `.17.5.1.4.1.2`**，由此得出「这两张表在 agent 树里不存在」，
> 再扩散到 `vendor/mibs/README.md`、`sql/dm8/005_mac_source_l2mam.sql`、本节表格与
> AGENTS.md，最后进了 `mac_probe.py`。`2026-10-13-measure-plan` 把 Q-BRIDGE 改对了
> （`1.3.6.1.2.1.17.7.1.2.2.1.2`，注释还标了 `Q-BRIDGE-MIB:411`），
> **却仍用 `1.3.6.1.2.1.17.4.3.1.1.2` 去「确认 `dot1dTpFdbPort` 查不到」**——
> 8 台全 0 行把这个错结论「印证」了一遍。**同一个文件里改对了一个、漏了另一个**，
> 说明当时核的是「这一条对不对」，而不是「这组 OID 都对不对」。
>
> **⑥ 这是本仓库第 5 次同款错误**（前四次见 AGENTS.md「OID 必须对着 `vendor/mibs`
> 的原文核」那条）。**共同形状是：拿一个没核实过的 OID 去测，把「探针测不到」
> 写成「设备没有」，再拿这个结论去支持一个预设判断。**
> 新增两道防线：`tests/test_rules.py::test_standard_fdb_oids_derive_from_mib`
> **从两份 MIB 按 `::= { parent n }` 逐级推导**再跟常量比对（抄两份数字必然走散）；
> 所有 FDB OID 收进 `checks.py` 一处，不再在代码与文档里各写一份。
>
> **⑦ 这一级启用前按 §1.6 查过开源参照，结论记在这里。** 查的是 §1.6 表里的
> `SNMP::Info` / netdisco-mibs / Netdisco：
> - **`SNMP::Info::Bridge`（§1.6 列为「只借用语义，不拷贝源码」）本来就用这三张表**：
>   `fw_mac()` = `dot1dTpFdbAddress`、`fw_port()` = `dot1dTpFdbPort`、
>   `bp_index()` = `dot1dBasePortTable`，manpage 的取值写法是
>   `$bp_id = $fw_port->{$fw_index}; $iid = $bp_index->{$bp_id};`
>   ——**「标准表给桥端口号、必须再经 `dot1dBasePortIfIndex` 换 ifIndex」这条语义是它明写的**，
>   本方案只是照同一口径实现，不是自造。**列仍取「只借用语义」，不引入 Perl 运行时。**
> - 同一模块的 `i_vlan()` = `dot1dPvid`（端口默认 VLAN）、`fw_status()` = `dot1dTpFdbStatus`。
>   **注意 `dot1dPvid` 只是 PVID，不是某个 MAC 实际所在 VLAN**——所以标准兜底这条路
>   **拿不到逐 MAC 的 VLAN**，这条限制的展开见
>   `test/2026-10-13-mac-source-check/NOTES.md`「仍未做的」。这也是它排在私有表后面的硬理由之一。
> - **OID 号另有三处独立佐证，不是只有一家说法**：RFC 1493 原文
>   `dot1dTpFdbPort ... ::= { dot1dTpFdbEntry 2 }`、RFC 4188（1493 的现行替代）同样写明
>   `1.3.6.1.2.1.17.4.3.1.2`、H3C 与 IBM 的 BRIDGE-MIB Companion 页面均列 `.4.3.1.2`。
> - **现成的三步操作手册**：HPE 官方文档正是「walk `dot1dTpFdbAddress` →
>   按值 walk `dot1dTpFdbPort` → 拿返回值查 `dot1dBasePortIfIndex` → 对 `ifDescr`」。
> - **已查过 §1.6 其余项目**（PacketFence / FreeNAC / Oxidized / NetBox / ntopng / ntc-templates /
>   Celery+Redis / PySNMP / Netmiko）：没有针对「探测取数阶梯」的现成做法，本节阶梯为自写。
>   自写理由：那些项目要么不做厂商无关的取数兜底（直接按厂商模板分派），
>   要么只取一张表（不处理「同一固件 Q-BRIDGE 空、BRIDGE-MIB 有行」这种半实现情况）。
>
> **⑧ 全网验证（2026-10-14）**：在册 77 台，一次 GETNEXT 判有无行——
> **可读的 59 台全部有行，0 台空列**；抽 6 台走到列尾 201 / 197 / 226 / 112 / 8 / 192 行，
> **全部 `end`**；Q-BRIDGE 抽检 12 台**全部响应且 0 行**（④的结论维持，未被误伤）。
> **另 18 台报超时，先查了探针再查设备**：用 `_read_identity` 复测 `sysDescr`，
> **同一个 18 台也读不到**，说明是**设备当前 SNMP 整体不通**，与这张表无关。
> 若直接采信扫描结果，就会写出「18 台没有标准表」——又一次把探针的账算到设备头上。
> **`net`（设备没响应）与 `end`（设备响应了但列空）必须分开记**，
> 两者在「0 行」这个数字上长得一模一样。

**~~私有 MIB 也不是出路。~~（本条已作废，见下方说明与 §4.3.2）** ~~`HUAWEI-L2MAM-MIB`（根对象 `1.3.6.1.4.1.2011.5.25.42.2`；官方文档 EDOC1100129255 用其中的 `hwDynMacAddrQueryTable` 按条件查动态 MAC）**在这台设备上存在且可以走**——实测整棵子树 11,338 个 varbind、14 张表。但拿 CLI 已知的 MAC 去搜索引，**一条都没命中**。所以这张 MIB 存在，但里面没有这些条目：**不是开不开的问题，是这个固件没把动态 MAC 表放进 SNMP**。~~

> **本条为什么作废**：结论对、方法错。「一条都没命中」是**比对方法的产物，不是设备的事实**——① 拿的是两次相隔 40 多分钟的抓取，而 MAC 老化只有 300 秒；② 两侧 MAC 归一化规则不一致（CLI 输出 `000d:810d:19b4` 省略前导零）；③ 探针自己把索引当「长度+字节」切分，MAC 整体错位。**同一时刻**重抓并统一归一化后，`hwdbDynFdbTable` 与 CLI 的一致率是 **99.5%**（§4.3.2）。**留着这条不是为了记错，是为了防止后人拿「探针报 0」当定论——那个探针已经知道是坏的。**

> 教训：此前一度报「私有子树 0 个节点」，那是探针脚本的 bug——它只统计深度 ≤2 的节点，而该子树实际深度到 12，于是全被筛掉。**设备明明有 11,338 个 varbind，却被我筛成 0。** 探针的「0 行」在归因到设备之前，先查探针本身。

**这不是 VACM 限制，不要往视图上排查。** 设备侧 `snmp-agent group v3 nms01 privacy read-view HWview` 配的是 `snmp-agent mib-view included HWview internet`，`display snmp-agent mib-view` 显示掩码 `F0`。

**决定性证据不是掩码怎么解释，而是同一子树里有的表能读、有的不能：**

| `1.3.6.1.2.1.17` 下的表 | 视图放行 | 实测（2026-10-14 复核） |
|---|---|---|
| `dot1dBasePortTable`（`.1.4`，含 `dot1dBasePortIfIndex` `.1.4.1.2`） | 是 | **52 行** |
| `dot1qVlanStaticName`（`.7.1.4.3.1.1`） | 是 | **4094 行** |
| `dot1dStpPortTable`（真身 `.2.15`，原误记 `.4.1.1`） | 是 | 按 `dot1dStpPort`（`.2.15.1.1`）四台 **18~52 行**。`.4.1.1` 是 `dot1dTpPortEntry`，**按它测当然 0 行** |
| `dot1dTpFdbTable`（`.4.3`，列真身 `.4.3.1.2`，原误记 `.4.3.1.1.2`） | 是 | **四代四款 112~452 行且走到列尾**；全网 **59 台可读设备全部有行、0 台空列**。原记「全 6 台 0 行」是拿不存在的 OID 测的 |
| `dot1qTpFdbTable`（`.7.1.2.2`） | 是 | 按 `dot1qTpFdbPort`（`.7.1.2.2.1.2`）抽检 **12 台全部响应且 0 行** —— **原记正确，复核后维持** |

**视图的结论仍然成立，但论据换了一半**：Q-BRIDGE 的 `dot1qTpFdbPort` 确为 0 行，
而同一视图同一子树下的 `dot1dBasePortTable` / `dot1qVlanStaticName` / `dot1dTpFdbPort` 都有行。
**视图挡的话该整棵 `.17` 都读不到，不会「挑着挡」。** 所以那套 `snmp-agent` 配置是正确的，
放行视图不会让 Q-BRIDGE 的 FDB 出现——**是这个固件没实现 `dot1qTpFdbPort` 这一列**，
而 BRIDGE-MIB 的 `dot1dTpFdbPort` **是实现了的**（这也正是取数阶梯里私有表排在它前面、
它做兜底的原因：不是因为它不行，是因为私有表更富）。
**原表把 `dot1dTpFdbPort` 也算进「不能读」的一类，是拿错 OID 测出来的，现已更正。**

> **本段的三处 OID 与一处结论已更正（2026-10-13）**：
> ① `dot1dBasePortTable` 原写 `.1.4.1.1`，原文是 `dot1dBasePortTable ::= {dot1dBase 4}`
>    = `.1.4`；`.1.4.1.1` 是 `dot1dBasePort`（索引列）。**「52 行」这个数是对的，对象名写错了。**
> ② `dot1dTpFdbTable` 原写 `.2.5.1.4`，原文是 `dot1dTpFdbTable ::= {dot1dTp 3}`
>    = `.4.3`。**并且「整棵子树被跳过」也不对——子树可走，只是 `dot1dTpFdbPort` 这一列 0 行。**
> ③ 原先说「`.17` 下五张表里两张能读三张不能」是在**混用表级与列级 OID** 的情况下得出的，
>    三张「不能读」的表其实子树都在，只是要的那一列没有行。
> ④ 「`dot1dBasePortTable` 全 0 行、所以端口映射的兜底接不住」这个结论**已作废**：
>    按列 `dot1dBasePortIfIndex`（`.1.4.1.2`）实测**六台全有行**，
>    且**对同时缺私有列 `hwL2IfPortIfIndex` 的 320 / 362 正好有效**（28 / 52 行）。
>    端口映射的选择规则见 §4.3.4。
>
> **⑤⑥（2026-10-14 追加）同一处还有两个 OID 错、一个结论错：**
> ⑤ `dot1dStpPortTable` 原写 `.4.1.1`，原文是 `dot1dStpPortTable ::= {dot1dStp 15}`、
>    `dot1dStp = { dot1dBridge 2 }`，真身 **`.2.15`**（列 `.2.15.1.1`）；`.4.1.1` 是
>    `dot1dTpPortEntry`。按真身实测四台 **18~52 行**，原记「0 行」不成立。
> ⑥ **②的后半句「只是 `dot1dTpFdbPort` 这一列 0 行」已作废**：原测用的
>    `.4.3.1.1.2` **不存在**（`.4.3.1.1` 是 `not-accessible` 的 `dot1dTpFdbAddress`，
>    没有子标识符），真身是 **`.4.3.1.2`**。按真身实测**四代四款 112~452 行、
>    全部走到列尾**，全网 **59 台可读设备全部有行、0 台空列**。
>    ②因此只剩「表级 OID 是 `.4.3`」这一半成立。详见上方更正框。

**关于掩码 `F0` 的位语义，本方案不下结论。** 按 RFC 3415，`F0` = `1111 0000` 对应 `internet(1.3.6.1)` 之下的第 1..4 号子标识符（`directory` / `mgmt` / `experimental` / `private`）。实测 `1.3.6.1.2`（mgmt）与 `1.3.6.1.4`（private）**可达**，`1.3.6.1.2.1` 之下 6 个子树（`system` / `interfaces` / `ip` / `bridge` / `ifXTable` / `snmpV2`）**全部可达**；而 `1.3.6.1.1`（directory）与 `1.3.6.1.3`（experimental）取不到。但这两个在 MIB-II 里本来就是空的 MIB 组，agent 树里根本没有节点，**「取不到」是没内容还是被视图挡住，仅凭 GETNEXT 分不开**。

所以本方案的原则是：**只采信「可达 / 不可达」的实测结果，不用掩码语义去倒推结论。** 前一版就是倒推出来的，而且推错了（写成覆盖 `mib-2` / `transmission`，与实测的「mgmt 与 private 可达、其余不可达」对不上）。

#### 4.3.2 华为私有 MIB 的动态 MAC 地址表（V7 实测后新增）

**Q-BRIDGE 的标准表没有，不是「只能退回 CLI」。** 华为把动态 MAC 地址表放在私有 MIB `HUAWEI-L2MAM-MIB` 里，实测可用：

```
hwL2MAM         ::= { huaweiMgmt hwDatacomm hwL2Mgmt 3 }   -- 1.3.6.1.4.1.2011.5.25.42
hwdbDynFdbTable ::= { hwL2MAMObjects 3 }                      -- …42.2.1.3
hwdbDynFdbEntry ::= { hwdbDynFdbTable 1 }                    -- …42.2.1.3.1

HwdbDynFdbEntry ::= SEQUENCE {
    hwDynFdbMac     MacAddress,            -- 索引 1，MAX-ACCESS not-accessible
    hwDynFdbVlanId  VlanIndex,             -- 索引 2
    hwDynFdbVsiName OCTET STRING,          -- 索引 3
    hwDynFdbPort    InterfaceIndexOrZero,  -- 列 4，可读
    … }
```

**索引布局（段数随 VSI 名长度变，**不是**固定 9 段）：**

```
[MAC 第 1 字节] … [MAC 第 6 字节] [VLAN] [VSI 名长度] [VSI 名各字节]
   idx[0] ..      idx[5]        idx[6]   idx[7]        idx[8..]
```

通用式是 `8 + VSI 名长度`。两种现场实测：

| 设备 | VSI 名 | 段数 | 实例 |
|---|---|---|---|
| 111 S5720 / V200R010 | `'0'`（长度 1） | **9** | `0.13.129.13.25.180.192.1.48` = `00:0d:81:0d:19:b4` / VLAN 192 / ifIndex 56 |
| 407 YunShan / V600R023 | 空（长度 0） | **8** | `36.50.174.228.106.120.179.0` = `24:32:ae:e4:6a:78` / VLAN 179 / ifIndex 25 |

> **2026-10-15 补一次横向实测（`test/2026-10-15-56813-sampling/`）**：**56813 组 50 台全量采下来，
> 索引形态无一例外全是 9 段**（`MAC6 + VLAN + 1 + 48`），覆盖固件
> `V200R021C01SPC200`(22) / `V200R021C10SPC600`(20) / `V200R022C00SPC500`(5) / `V200R021C00SPC100`(3)，
> 型号 6 种、含 `.27` 与新纳管的 `10.51.6.62`。**8 段形态一台都没出现**。
> **所以「8 段」目前只在 2011 侧见过（YunShan V600）**——
> **形态与子树/固件族相关，不能跨组假设**：56813 设备上把段数写死 9 恰好是对的，
> 但那是**这 50 台的实测结果，不是恒等式**，与下面那条警告并不冲突。

**把段数写死成 9 的后果很隐蔽**：表明明有 192 行，解码后却一条不剩，
于是「有数据」被误判成「空表」——而 §4.3 的空表语义会把空表当成「这台交换机没有 MAC」，
按 §4.5 把在线终端打成离线。**采集实现必须按 `8 + 长度` 判，并在长度段之后
确认字节数够，不够就当索引被截断拒绝。**

> 本条原先写的是「实测恒为 9 段」，那是从一台设备推出来的过度概括。
> **一台设备的实测不等于恒等式**——写死段数的 bug 就是这么来的（2026-10-13 修正）。

**同一时刻两侧抓取对账（S5720-52P-LI-AC / V200R010C00SPC600）：**

| | SNMP（`hwdbDynFdbTable`） | CLI（`display mac-address`） |
|---|---|---|
| 条数 | 416 | 418（相隔 8.9 秒，MAC 老化 300 秒） |
| 交集 | **416** | 一致率 **99.5%** |
| VLAN 一致 | | **400/400** |
| 端口 ifIndex 一致 | | **400/400** |

**三个必须知道的坑**（都是踩出来的，写死在这里）：

1. **第 1 列 `hwDynFdbMac` 是 `not-accessible` 的索引对象，agent 不供。** 对 `…1.3.1.1` 做 walk 得到 0 行是**正常**的，不能据此认为表不存在。索引要从可访问的列（列 4 `hwDynFdbPort`）反推。
2. **MAC 不带长度前缀。** SMIv2 里变长 OCTET STRING 要写成「长度 + 各字节」，这台设备的 agent 直接把 6 个字节当 6 个子标识符。按长度前缀去解会整体错一位。
3. **`hwDynFdbVsiName` 的长度随设备而变**：V200 上恒为 `1.48`（长度 1、内容 ASCII 48，即字符 `'0'`，默认 VSI 名）；**V600 上是 `0`（长度 0，VSI 名为空）**，CLI 侧对应的显示是 `179/-/-`。**所以不能假定它总有一个 `'0'`。**

**编号随 MIB 版本变。** 本仓库 `vendor/mibs/huawei/HUAWEI-L2MAM-MIB` 是 V2.52，`hwdbDynFdbTable` 为 `.3`；Observium MIB 浏览器上的另一版把它编成 `.29`。**照本仓库这份原文写，不要照网上的编号。** 原文与依赖闭包的说明见 `vendor/mibs/README.md`，闭包完整性用 `python vendor/mibs/check_closure.py` 核对。

**私有 FDB 表要查两棵企业号子树，不是只有一棵（2026-10-13 实测后修订）。**

| 企业号根 | 是谁 |
|---|---|
| `1.3.6.1.4.1.2011` | 华为自有（`vendor/mibs/huawei/HUAWEI-MIB` 的 `huawei ::= { enterprises 2011 }`） |
| `1.3.6.1.4.1.56813` | **华为智选 FutureMatrix**，如 S5735S-L24P4S-A2 |

两棵树之后的相对路径完全相同（`5.25.42.2.1.3.1.4`），**按企业号根拼 OID**，不要各写一条全串。
实测两棵树在设备上**互斥**：`.51`（56813）只有 56813 那棵有行，`.26`（华为 S5720）只有 2011 那棵有行。

**为什么「华为智选」用的是 FutureMatrix 的厂商号**：该系列是面向企业网络的精简型千兆交换机，
**经华为数通智选认证**、由华为渠道销售，官方文档挂在 `support.huawei.com` 的
「S5700 系列交换机硬件描述（V200 版本）」下——**产品线属于华为**；但设备由 FutureMatrix 生产，
`sysDescr` 版权是 `FutureMatrix Co., Ltd.`，**上报自有企业号 56813**。
「华为智选」= 华为认证 + OEM 生产，两件事不矛盾。**设备身份要从官方文档核实，
不要只看 `sysDescr` 的一行版权就下结论**（我犯过这个错，见 §十八）。

**判据要两棵都试，而不是按 `sysObjectID` 选一棵。** `sysObjectID` 是设备**自报**的，
OEM 固件未必与它实现 MIB 的企业号一致——**本例正是如此**（产品线华为、`sysObjectID` FutureMatrix）。
按 `.51` / `.26` 两点按 `sysObjectID` 选也成立，**但那是两点拟合，不是规律**。
多试一棵的代价是不通时约 1 个 GETNEXT 包，换来的是不依赖那个假设。

**索引里的 VLAN 段是 12 位字段（0..4094），不是 0..255。** 解码器原先按 `0..255` 卡，
于是 VLAN 300 的行被**静默丢弃**：现场 `.26` 实测 **424 行里丢了 46 行（10.8%）**。
**丢弃是静默的**——不报错、不计数、结果里也看不出来，**与「设备真的少报」在现象上无法区分**，
而 §4.3 的空表/少表语义会把「少读」当成「设备上就这些 MAC」，指向它们的台账行按 §4.5 推进
`miss_rounds`，**把在线终端打成离线**。MAC 那六段仍按 `0..255` 判。

**同一张 MIB 里还有几张名字相近的表，都不提供动态 MAC 地址**：`hwdbCfgFdbTable`（静态 / blackhole）、`hwDynMacAddrQueryTable`（条件查询，**需要先 SET 查询条件**才会返回行）、`hwCfgMacAddrQueryTable`、`hwMacInfoQueryTable`。**条件查询表一律不用**——它要先 SET 才出数据，与「只读」冲突。

**这不是「所有设备都有私有表」。** 逐台实测下来 `cli` 只出现在 S5735S / S5735-L48T4S-A1 这两个
型号上（V200R021 代际），`snmp_l2mam` 覆盖 V200R010、V200R023 与 S2700/S5720/S5735/S6730 多个代际。
**固件差异只能实测，不能按版本号推断**——同属 S5735 系列的 851/853/881 走 `snmp_l2mam`，
320 走 `cli`，说明**分界线不在产品线名称上**。一期不做按型号预置规则表，全部靠探测结论落库。

> 教训：这一节一度被写成「私有 MIB 也不是出路，28 个已知 MAC 一条都没命中」。**那是探针的错**——① 拿两次相隔 40 多分钟的抓取做比对，而 MAC 老化只有 300 秒；② 两侧 MAC 归一化不一致，CLI 输出省略前导零（`000d:810d:19b4` vs `00:0d:81:0d:19:b4`）。两条叠在一起，把一张可用的表判成了不可用。**比对两个来源之前，先确认它们是同一时刻取的、且归一化规则一致。**

因此 MAC 采集路径**按型号分叉**，结论一次性探测后落库，不在每轮重判：

| 列 | 含义 |
|---|---|
| `switches.mac_source` | `unknown`（默认，未探测）/ `snmp` / `snmp_l2mam` / `cli` |
| `switches.mac_source_checked_at` | 探测完成时间 |

`mac_via_snmp` 是**派生位，不存列**：`mac_source ∈ {snmp, snmp_l2mam}` 时为真。§2.2 的 `K_i` 只看这个位，不看具体用哪张 MIB——两个 SNMP 路径都不占 SSH 会话。

**为什么落库而不是每轮判断**（AGENTS.md 的口径）：采集 worker 是多副本常驻的，内存缓存会让每个副本各探一次；进程重启后又回到未探测。落库则所有副本读同一行、跨重启存活、结论可追溯。参照 LibreNMS 的 `devices.features`（§1.6）。

**默认必须是 `unknown`，不能默认 `snmp`。** 一台没探测过的设备若按 SNMP 采 FDB，在 V200R010 这类固件上会拿到一次「成功但 0 行」的结果，按 §4.3 既有的空表语义会被当成「这台交换机确实没有 MAC」，从而把台账里所有指向它的行按 §4.5 推进 `miss_rounds`，静默把在线终端打成离线。默认 `unknown` 就是为了不让这种情况发生。

**探测时机**：三种入口，共用同一个 `probe()` 实现。

1. **人工触发**（一期实际使用的入口）：台账页每行的「重新探测」按钮，走 `POST /switches/{id}/probe-mac-source`。人在界面上点一下，跑完就结束，**不结算、不驱动任何自动流程**。
2. **登记时**：`POST /switches` 与 `POST /switches/batch` 都在入库之前先探一遍，见 §4.3.6。
3. 周期任务：在下一轮采集投递之前跑完；**不在采集回调里做**。同一轮内前半段走 SNMP、后半段切 CLI 是禁止的——那样采集结果不是同一来源的对账物，结算无意义。

**两个开关必须分开**（2026-10-13 实测后修订）：

| 开关 | 默认 | 管什么 |
|---|---|---|
| `SNMP_COLLECT_ENABLED` | **关** | 周期采集。一期保持关闭，`MacSource.walk` 仍拒绝 |
| `SNMP_PROBE_ENABLED` | **开** | 人工触发的主动探测 |

**为什么不能共用一个**：共用的话，打开探测会连带让 celery beat 注册 60 秒一次的 `collect_tick`（`beat_schedule()` 判的是 `snmp_enabled()`），一期那纯属空转。探测是「人点一下、跑一次只读查询、结束」，周期采集是「按 P 自动跑、驱动台账结算」，触发方式与失败后果都不一样。

**探测是真连设备的，这一点与「一期不采集」不矛盾**：§15.1 的对账已达成（`hwdbDynFdbTable` 与 CLI 一致率 99.5%），探测只读不改、不结算、不碰 `miss_rounds`，最坏结果是「没结论」。

**探测必须放线程池。** CLI 那一级要开一次 SSH 会话且 VRP 会分页翻页，整趟实测 0.3–19 秒（见下）。跑在 uvicorn 事件循环上会把整个服务卡住；且探测内部用 `asyncio.run` 驱动 PySNMP，在事件循环里调用直接抛 `RuntimeError`。接口里用 `run_in_threadpool` 包住整个 `probe_mac_source`。

**探测顺带补全型号与名称。** 同一趟 SNMP 里一次 GET 取回系统组三个标量，**型号由采集回写、名称也由采集回写，都不由人工填**（§7.3）。三个叶同属 `mib-2 1`（`vendor/mibs/huawei/RFC1213-MIB`），走标准 MIB，不占 SSH：

| 叶 | OID | 用途 |
|---|---|---|
| `sysDescr` | `1.3.6.1.2.1.1.1.0` | 型号（第一行）与固件版本 |
| `sysObjectID` | `1.3.6.1.2.1.1.2.0` | 判厂商，见 §4.3.6 |
| `sysName` | `1.3.6.1.2.1.1.5.0` | 设备自报的管理名，登记时回填 `switches.name` |

- **型号取 `sysDescr` 的第一行**，不是靠正则去全文搜型号串。现场三台实测第一行就是完整型号：`S5720-52P-LI-AC` / `S2700-18TP-EI-AC` / `S5735S-S24T4X-XA`。型号串在不同产品线上形态差异大（带连字符、长度不一），正则很容易在某一款上漏掉或多吃；第一行是设备自报的身份，当前证据里最稳。
- 固件版本按 `V<三位>R<三位>` 的形状在全文里找（如 `V200R010C00SPC600`），**认不出就是 `None`，不猜**。正则要求数字开头，所以 `Version 5.170` 里的 `Version` 不会被误当成版本号。
- **认不出型号时保持 `switches.model` 原值不动**，不用 `None` 覆盖——覆盖之后，界面上再也分不清是「这次没读到」还是「设备真没型号」，人工填的型号也会被一次空探测悄悄抹掉。
- **FDB 三条路都不通时型号照样有效**。「这台是什么型号」和「MAC 走哪条路」是两件独立的事，不能因为 FDB 一条都读不到就把型号一起丢掉。
- **`sysDescr` 原文不回传、不落列**，只回抽出来的型号与版本号。原文可能带内部版本标识、补丁号甚至工单号，回传给前端等于把设备管理信息挂在一个可读的口上。固件版本记在审计 `detail` 里备查。
- 型号列不记「探测来的还是人工填的」。要区分就得加一列，一期不值得；真要加的触发场景是「固件升级后自动重探」，见 §十八。
- **整机序列号同纪律：读不到保持 `switches.serial_number` 原值不动**（2026-10-22 新增列，`sql/dm8/012_switch_serial.sql`）。它不来自系统组，而是 walk ENTITY-MIB 三列按 chassis 行判据取，判据、实测与接入点见下段。

**整机序列号：主判据只认 chassis 行，chassis 缺号时回退唯一非空 module 行（2026-10-22 新增，回退同日补）。** 值来自 ENTITY-MIB（RFC 4133）`entPhysicalSerialNum`，**主判据是 `entPhysicalClass == chassis(3)` 且 `entPhysicalContainedIn == 0` 且 serial 非空**，三者缺一不可：

- **只认 chassis**：模块 / 端口 / 风扇行上的 serial 是部件自己的号。407（eKitEngine S310，V600R023）实测光模块行带部件号 `A4FBLBM`；111 / 2815 的 MPU module 行还**复制了整机号**——「这行有号」不代表「这行是整机」。取第一行或任意非空行，迟早会在某一台上把光模块的号安到整机头上。
- **再认无父**：chassis 行本该是树根。参照实现见 §1.6（NetBox 只认 chassis；`SNMP::Info::entity_derived_serial` 是「无父或 chassis」的并集）。真机 111 / 2815 / 407 三台上 `class == 3` 与 `contained_in == 0` 完全重叠，取交集在当前证据下不损失覆盖，还多一层对「chassis 行还有父」怪形态的保护。
- **serial 非空**：RFC 4133 规定认不出时回零长度串，空串不是序列号。主判据在 chassis 行为空时**不选其他部件的号**（NetBox 同款策略）——port / fan 等部件的号永远进不了候选。

- **回退（2026-10-22 补，仅在主判据整表不中时启用）**：chassis 缺号时，取 **`class == module(9)` 且 serial 非空的行，且恰好 1 行才选**——0 行或 ≥2 行返回 `None`。**证据链**：S2700-18TP/9TP（V100R006C05）.21 / .22 / .25 三台实测，chassis 行（`class=3`、`contained_in=0`）的 serial 恒为空串，19 位华为 ESN 在唯一 module 行（父链 module→container→container→chassis）；SSH `display elabel` 的 `[Main_Board] BarCode` 与该 module 行 serial **逐字相同**（.21 = `210235233210J9000367`），设备自报的同一口径——这就是「module 行 = 整机号」的硬证据。同一张表的 port 行是光模块条码（`EC142100250030`，elabel `[Port_2]` 佐证是 1G SFP；.22 的 `S9185078956` 同类），**port 永不进回退**——「非空不等于该选」的第二个现场反例。**保守边界三条**：① 恰好 1 个非空 module 行——框式 / 堆叠的多个 module 各是板卡号，≥2 行留空不猜；② 其他 class（port / fan / container…）永不进回退；③ 主判据优先——chassis 有号的设备（111 / 2815 / 407 / 3172）走主判据，回退不改变它们的任何行为。**剩余风险（未实测的组合）**：「chassis 空 + 唯一非空 module 恰是子卡」——若存在会把子卡号当整机号；当前证据下（老固件号在主板 module、新固件号在 chassis）该组合不成立，记风险、不加猜测性过滤。

**四种「取不到」都不写库、不覆盖原值**：① 任一列没走完——**这是瞬时态，不是能力缺失，下一轮会自愈**：3172（S5735S，V200R022）2026-10-21 抓取时 ENTITY 子树四列全 `timeout`（单包 15 秒无响应），但 2026-10-22 逐层复测该台**完全正常**（分层探针 GETNEXT / GETBULK rep=1..64 全部毫秒级返回；`GETBULK entPhysicalClass rep=64` 0.06s 回 64 行），随后走服务层探测当场读到 `3G2490033536` 并落库。**定性必须是「这一轮设备没答话」而不是「这台取不到序列号」**——固定的一次抓取只反映那几秒的设备状态；归因到「固件不支持 / 视图裁剪 / 不实现 ENTITY」之前，必须先复测再定论（AGENTS「先查探针、再归因设备」的第 9 次同款教训，这次是「一次超时被当成了稳定缺陷」）；② 走完了但 0 行（设备不实现 `entPhysicalTable`）；③ chassis 缺号**且没有唯一非空 module 行**（如只有 port 行有号——回退挡不住的形态，仍按 NetBox 策略留空）；④ blob 里根本没有这三列（离线夹具、`LLDP_LINK_COLUMNS` 子集——静默跳过，**不记 `skipped`**，「夹具不带这几列」与「这几列残了」在报告里要能区分）。前三者返回 `None`，与 model / firmware「不用 None 覆盖」是同一条纪律。

**参照核查（AGENTS §1.6 前置步骤，2026-10-22）**：§1.6 全部项目查过一遍——有设备序列号取值参照的只有 NetBox 与 `SNMP::Info` 两家（判据见 §1.6 对应行）；LibreNMS 的 `serial` 由 OS discovery 模板**一次性写入**，取值不走 ENTITY-MIB，其「探测落库」语义已在 `mac_source` 行借用，无新参照；Oxidized / PacketFence / ntopng / SolarWinds 只管配置与监控，无序列号取值做法。**两家参照在 S2700 的 chassis 缺号形态上都取不到**：NetBox 留空不猜；`SNMP::Info` 的并集命中 chassis 行但 serial 空，descr 正则的数据源 `entPhysicalDescr` 在 V100R006 上 walk **三轮全超时**（同目录另两列全通，产品路径不读 descr），连正则的源都拿不到。**主判据与「四种取不到」为两家参照交集语义内的自写；module 回退为两家都没有的自写扩展**，理由即 elabel 证据。OID 逐级对着 RFC 4133 原文核过并**落盘 `vendor/mibs/huawei/ENTITY-MIB`**（与 IF-MIB 同一条抽取路径），`test_oid_sources` 钉住四个列号；`entPhysicalClass` 枚举（`chassis(3)` / `module(9)`）同日对原文 L1387-1399 核过——**RFC 4133 的枚举与 RFC 2737 旧版不同**（4/5/9/10 是 `backplane/container/powerSupply/fan` 而非 `module/port/slot/powerSupply`），凭印象抄旧枚举会把行标签全标错。

**接入点两条**：探测路径 `_read_identity` 顺带 walk 三列（每列 `snmp_timeout = max(1, timeout/3)` 切剩余预算，正常设备每列一两个包、几十毫秒级；读不到返回 `None`，不影响 MAC 来源判定）；周期采集旁路列 `SIDE_COLUMNS` 追加 `ent_class` / `ent_serial` / `ent_contained_in` 三列，`apply_side_columns` 解析后写 `switches.serial_number`（同值不重写，报告里带 `serial` 字段）。**`_read_serial` 的外层单包兜底必须严格大于传输层最坏预算**（取 `snmp_timeout×(retries+1) + 1.0`，2026-10-22 修）——原先外层与传输层同值（1.34==1.34），S2700 .21 实测首包一丢就被外层掐掉、`requests` 的 `retries=1` 一次都发不出去，本该是传输层 `error` 的瞬时丢包还被错记成 `timeout`（与 §4.3.3「两个超时层级」一节的语义冲突）。**加列不回填**——存量行靠批量重探（§4.3.7）逐台回填，界面汇总单独计「补上序列号 N 台」；`switch_public` 返回 `serial_number`，台账列表「序列号」列空值显示「未回填」。

**必须剔掉三种无效值再取值。** RFC 3416 §4.2.1：agent 无法提供某个 varbind 时原样回一个同 OID 加 `noSuchObject` / `noSuchInstance` / `endOfMibView` 的项。直接 `str(value)` 会拿到字面量 `"NoSuchObject"`，而它会被当成一台设备的型号或名称存进库——**设备不提供 `sysName` 是常见的**（它是可写项，默认可以为空），存进去之后台账上就出现一台叫 `NoSuchObject` 的交换机，而且再也分不清它是设备报的还是我们自己造的。取值**按请求顺序对齐，不按回包 OID 反查**：回包与请求等长且下标一一对应，反查 OID 会踩前导点大小写在 agent 之间不统一、以及 `ObjectIdentity` 格式化结果未必等于请求字面量这两个坑。

**在册设备实测（2026-10-13，21 台全探过一遍）**：

| `mac_source` | 台数 | 占比 | 用时 | 型号来源 |
|---|---|---|---|---|
| `snmp_l2mam` | **19** | 90.5% | 0.3–0.6 秒 | sysDescr |
| `cli` | **2** | 9.5% | 17.8–18.9 秒 | sysDescr（SSH 那一步只用来判 CLI 表） |
| `snmp`（Q-BRIDGE 标准表） | **0** | — | — | **不是「没有一台实现」，见下方更正** |

> ⚠ **上表的 `cli` 两台已被证伪（2026-10-14 复测）；表本身保留为历史记录，比例不要再引用。**
> 对全网 77 台逐台按**两棵子树分别 walk**：可达 75 台里 **53 台私有 MAC 列在 56813 子树、
> 22 台在 2011 子树，0 台两棵都有行**；320、362 的私有 MAC 列分别有 **427 / 8 行**
> （`hwL2IfPortIfIndex` 为 28 / 52 行，见 §4.3.4）。**当时判成 `cli` 是只 walk 了 2011 那棵
> 的结果**，与 §4.3.4 那张映射列表里的两个 `0` 同源。复测后全网可达设备
> **没有一台非走 CLI 不可**，`cli` 占比 9.5% 是探针口径造成的，不是设备事实。
>
> **Q-BRIDGE 那一行同理要改**：75 台可复核样本里**没有一台「子树不存在」**，
> 全部是子树实装、`dot1qTpFdbPort` 表存在但空，详见 §15.1。

**`cli` 那一级仍然必须保留**，但**理由不再是 9.5% 这个比例**：`mac_source = 'unknown'`
的设备、SNMP 两轮 GET 均超时的设备（2026-10-14 实测 822、2797）、以及私有与标准表
都读不到的设备，只能靠它纳管。**容量估算按 `K_i` 加权的结论不变**——`cli` 一级每次占
一个 SSH 会话，压力场景按「最坏代际全部走 CLI」做，**不拿当前比例当期望值**。

**一条 `sysDescr` 首行规则覆盖不到的形态**：818 是 `S12700E-4 assembly chassis`——
**框式设备的 sysDescr 首行报的是整机框信息，不是单块板卡的型号**。首行规则在单框设备上取到的是
型号号，在框式设备上取到的是机箱串。这不是解析错误，`switches.model` 存这个值也不影响
`mac_source` 判定（两件事独立，见上面的「FDB 三条路都不通时型号照样有效」）。
**但它意味着 `switches.model` 对框式设备不能当「板卡型号」用**，后续若按型号做驱动分派
（§十八 的固件升级后自动重探、多厂商扩展）必须先能区分这两者。**一期不为此加列**——
真要加的触发场景是「按型号选 CLI 模板」，届时框式设备的模板也不一样，
正好一起处理。

> 本条原先写的是「三台在册设备：两台走 `snmp_l2mam`，一台只能走 `cli`」，
> 随后又写「八台：5 台 / 3 台」。两者都已被 21 台的实测覆盖（2026-10-13 修正）。
> **留在文档里的比例数字必须与当前在册台数一起看**——只写比例不写分母，
> 下一个人无从判断这个比例还能不能用。

**一个必须留意的边界**：407 号设备 `sysDescr` 首行是 `Huawei YunShan OS`，固件 `V600R023C00SPC500`——**这是 AGENTS.md 一直记着的 V600 设备**，云化产品线，报的不是 `S####` 型号串。首行规则在它身上取到的是平台名而不是型号号。**这不是解析错误，是这类设备本来就不按 S 系列报身份**。V600 的 CLI 模板样本仍未取，§15.1 的 CLI 侧只覆盖了 V200。

**探测判据（顺序固定，先标准后私有、最后才占 SSH）**：
1. 先试读基础 community 上的 `dot1qTpFdbPort`（**要求有行**，0 行不算通过；`community@vlan` 为空不参与判据）。有行 → `mac_source = 'snmp'`。
2. 无行或 walk 失败 → 试华为私有的 `hwdbDynFdbTable`（**同样要求有行**，索引解码见 §4.3.2）。有行 → `mac_source = 'snmp_l2mam'`，**仍然不占 SSH**。
3. 两条 SNMP 路径都不通 → 试一次 `display mac-address`，能连通并取到输出 → `mac_source = 'cli'`。
4. 三条都不通 → 保持 `unknown`，本轮采集按失败记，不更新 `last_collect_time`，也不刷 `mac_source_checked_at`。

**重探触发**（三者任一）：`mac_source = 'unknown'`；人工触发（登记页/台账页的「重新探测」按钮，走 `POST /switches/{id}/probe-mac-source`，要求 `credential:read`）；SSH 档案重新 resolve 后（`credential_resolved_at` 变化）——换过口令的设备可能原本因认证失败被误判成 `unknown`。**固件升级后自动重探暂不做**，缺一个持久化的 `sysDescr` 快照；先靠人工按钮，列入 §十八。

- `mac_source = 'cli'` 时，该设备当轮 `K_i += 1`，且 `T_round,i` 用这次合并会话的实测秒数，不用 SNMP 的值。`mac_source` 为 `snmp` 或 `snmp_l2mam` 时**不占 SSH，不计入 `K_i`**——判据是派生位 `mac_via_snmp`，不是具体哪个取值。
- 与 §4.4 的 ARP 回退**合并进同一次 SSH**（§2.2），合并不了才再 `K_i += 1`。`switches.arp_via_cli` 保持原义（仅 ARP 走 CLI），不因为 MAC 走 CLI 就置真。
- **CLI 文本只用 ntc-templates。** 模板是 `huawei_vrp_display_mac-address`。同一回退会话里若还要读 ARP，用实机输出能匹配的 `huawei_vrp_display_arp_brief` 或 `huawei_vrp_display_arp_all`。库版本锁定。VRP V200 与 V600 分开取现场样本，样本未通过前该型号不得进入 CLI 回退。解析失败，或条目没有端口，本轮记失败，不用残表结算。这套模板不用于华为以外的设备。海康摄像头不采集。
- **V200 样本与模板均已通过。** 现场 S5720-52P-LI-AC / V200R010C00SPC600 的 `display mac-address` 原始输出已落盘 `test/2026-10-12-device-verify/fdb_raw_display.txt`（33,630 字符 / 422 行），用**锁定版 ntc-templates** 的 `huawei_vrp_display_mac-address` 解析出 **416 条**，`destination_address` / `destination_port` / `vlan_id` / `type` 四列齐全，**缺端口 0 条、缺 VLAN 0 条**，与人工核对一致。**V600 样本已取（2026-10-13 `test/2026-10-13-measure-plan/fdb_raw_display_v600_407.txt`，S6730 / V600R023C00SPC500）但锁定版模板吃不下**（原写「V600 样本仍未取」自 10-13 起已过期，见 §15.1 的 CLI 模板行）。
- **★ 按固件的样本覆盖（2026-10-15 N3，必采项已执行）：12 种固件有原始输出，11 种过 §4.3 门槛。** 10-15 下午对**无样本的 10 种固件**各抓 1 份（SSH 只读 `display mac-address`，netmiko + `screen-length 0 temporary`，产物 `test/2026-10-15-cli-per-firmware/raw/` 十份夹具 + `timing_and_template.json` 的 `reparse.gate_pass`）：**V100R006C05 / V200R008C00SPC500 / V200R011C10SPC600 / V200R019C00SPC500 / V200R019C10SPC500 / V200R020C10SPC500 / V200R021C00SPC100 / V200R021C01SPC200 / V200R021C10SPC600 / V200R022C00SPC500** 十种，锁定版模板解析 8–456 条，**四列齐全、缺端口 0、缺 VLAN 0，10/10 全过**。加上 10-12 的 V200R010C00SPC600（416 条），**门槛只剩 V600R023C00SPC500 一种不过**——「样本未通过前该型号不得进入 CLI 回退」这条约束的适用面因此**收敛为 V600 一族**，C1 的模板决策题（自写解析 vs vendor 一份）也只剩这一族要回答。⚠ 过门槛 ≠ 已放行：第④级上线仍按 §4.3 逐台走夹具验收，本条只解掉「样本没采」这道门。
- **E4 顺带拿到（同 10 次抓取）：含 SSH 建链的 `T` 中位 15.402 秒**（5.33–18.662 秒、均值 12.143 秒，n=10）。分项：**建链中位 13.383 秒（3.381–16.794）是大头，命令中位 1.868 秒（0.601–5.05）**。这组数只用于 CLI 回退侧的 `T_round,i`（§10.2 的 4 秒包络是另一口径），**不得回填 SNMP 主路径**；§15.9 那个「`.27` 上 0.51 秒」不含建链，与本组数不是同一种量。样本 n=10 且同批次，**分位数未稳，取值时连同 n 一起引**。
- **抓夹具必须走 netmiko，不能用裸 paramiko。** 裸 `exec_command` 不发 `screen-length 0 temporary`，VRP 按终端宽度分页，28 行就打出 `---- More ----`，模板直接抛 `TextFSMError`。这正是 §九 写「分页用该驱动的 `screen-length 0 temporary`，不自写分页状态机」的实测依据。**生产代码回退路径同样必须走 netmiko。**
- **喂模板前要去掉 VTY 提示头。** VRP 每次登录都会先打三行：`Info: The max number of VTY users is 10, and the number` / `of current VTY users on line is N.` / `The current login time is ...`。第一行**行首没有空格**，不去掉模板会抛 `TextFSMError: State Error raised`。这三条属于登录横幅，不是命令回显，**不能依赖驱动自动剥离**。
- **★ 回退入口已接线（2026-10-20，计划 2-1）。** `mac_probe.read_mac_text` 是唯一的 Netmiko 读取实现（探测的 `_cli_has_rows` 也走它），只发 `display mac-address`，**不发任何配置命令、不调 `save_config()`**，读完即断开。采集侧 `collect_worker.cli_text_for` **只对 `mac_source='cli'` 的设备取原文**——对 SNMP 设备也调一下，就等于全网点亮 VTY、`K_ssh` 立刻失控。**固件门槛在连 SSH 之前判**（`CLI_GATE_FIRMWARES`；`V600R023C00SPC500` 与空固件一律不在内），不在清单内直接按 `FetchNotReady`（终态 `drop`）处理，**不先连再拒**——先连等于白占一个 VTY、白等一次超时。连不上或读不回记 `cli_connect`（`failure`），读回空串记 `cli_parse`；两者分开是为了区分「通道问题」与「设备/模板问题」。单测注入 `cli_text_fn` 或 `walk_fn` 时默认读取器不启用，**离线回放绝不真连设备**。
- **★ 端口名必须长短名互认，且「一条都对不上」按失败处理（2026-10-29 真机实测修复）。** CLI 的 `destination_port` 是**短名**（`GE0/0/25`），而 `switch_ports.port_name` 是 SNMP `ifName` 的**全名**（`GigabitEthernet0/0/25`，全库 2469/2469 逐字相等）。`collect_worker._sightings_from_names` 原先只做精确匹配，在 2825 上实测 **62 行一条都匹配不上，而本轮仍记 `success`、留下 0 条 sightings**——等于把 62 条在线终端凭空判成离线，**失败得无声无息**（这一轮和「设备上真的没有 MAC」在返回值上完全一样）。现在按 `running_config.name_keys` 的别名规则（`GigabitEthernet`/`GE`、`XGigabitEthernet`/`XGE`、`TenGigabitEthernet`/`10GE`；`GE` 不配 `XGE`）在**唯一命中**时才认（多条命中说明别名有歧义，不猜）；**整份解析有行、却一条都对不上本台 `switch_ports` 时抛 `CollectionFailed('cli_port_names')`**，不用残表结算。**「全落空」不等于「设备上没有 MAC」**，那是两种必须分开的现象。
- CLI 文本解析只服务这条回退。SNMP 与 CLI 同时成功时以 SNMP 为准。`vendor` 不是 `huawei` 的设备不进入本通道，见 §九。
- 产出新增 / 迁移 / 消失三类变更。**仅在变更时写 `device_location_history`**。语义对齐 Netdisco 的位置变化（出现、迁移、消失），不搬它的表结构。每轮只 update 台账。

#### 4.3.3 按列 walk：GETBULK 的最后一个包会越过表尾（2026-10-13 实测后新增）

**先更正本节自身的一版错误诊断。** 本节最初写的是「**407 这台设备的 GETBULK 会把下一个列的
条目混进同一个响应，更像是实现不完整**」。**那个诊断是错的**：把统计口径改成
「只算**中途**跨列」之后，全网 21 台 × 7 列 × 两种取数方式共 100 余次 walk，
**中途跨列一律为 0**。

真实情况是：**GETBULK 的最后一个包越过表尾，是 RFC 3416 §4.2.3 规定的正常行为**
（它返回游标的 N 个后继，表尾之外的也照给）。所以**每一次成功 walk 都必然**
「有一个包混进了别的列」。把这个必然当成异常，才顺着「异常 = 设备缺陷」
一路走到了错误结论。**§4.3.3 要防的不是设备有毛病，是客户端撞上了规范行为。**

**天真的写法会在表尾误判到头**——这是实测踩出来的：

```python
# 错误：拿整包最后一个 varbind 当游标，末个不在目标前缀就整个 break
last = str(varbinds[-1][0])
if not last.startswith(base + "."):
    break
```

由于越界的 varbind **总排在响应的最后**，这个判断**每次 walk 都会触发**。
而同一包里那些**仍在目标列上的行是好的**，被一起丢掉了。
407 上 `hwdbDynFdbTable` 因此被读成 192 行而实际 205 行，少掉的行集中在同一格，
**看起来与「设备在一个上联口上少报了 MAC」无法区分**。

**正确算法（唯一实现见 `backend/netpulse/snmp_walk.py`）：**

1. 从响应里挑出**落在目标列**的 varbind（用 `目标列 + "."` 做前缀，**不是**只判 `startswith(base)`，
   否则 `…1.4.5.1.1` 会把 `…1.4.5.1.10` 一起收进来）；
2. 用其中**最后一个**的 OID 作下一包游标；
3. **只有整包一个目标列的 varbind 都没有**时，才判定到头。

**为什么这条要写进规格而不是留在 NOTES**：产品现有的取数走 GETNEXT，一次一个 varbind，
**结构上不可能跳行**，所以现有代码是对的——这也是这个 bug 一直存在而没被发现的原因。
但周期采集将来要切 GETBULK（`T_snmp` 的实测结论见 §15.1），天真的写法会在**每台设备上**
静默少读数据。**危险之处在于它不报错、不超时、不跨列告警，返回的又是一张「看起来正常的表」。**

**跨列指标只算「中途」。** `walk_column()` 的 `report["crossed_mid_walk"]`
只统计「某个包越了列、而后面的包里又出现了本列的行」这种情况，**正常应当是 0**。
**计数口径（2026-11-11 §30.28 订正）**：这是**事件数**，一次「越列 → 回列」记 1 并复位，
不是包数。旧实现的 `pending_cross` 不复位，一次跨列会被记成后面每个正常包各一次，
合成夹具曾把这种形状钉成 5，与本节「次数」口径相反。
如果把表尾那次也算进去（上一版就是这么写的），**这个指标恒 ≥1，携带不了任何信息**——
现场 21 台的实测值正是如此。**「所有样本都出现了 X」不等于「X 是异常」，
要先问 X 是不是必然出现。** 非 0 时应当在采集结果里带着这个信号上报，而不是静默吞掉。

**走完没有，必须说出来。** 第 3 步只回答「设备说没有了」，但 walk 还有别的死法：
中途超时、设备报错、触到防御上限。这三种情况下 `rows` 都是**残表**，
而残表和「表就这么小」在返回值上长得一模一样。现场抓到过：407 上一次 GETNEXT
只取到 **47** 行而整表约 **205** 行，单包超时被静默 `break` 掉了。
**把残表当整表等于凭空造出一次「设备少报了 158 条 MAC」**，而且这次连跨列指标都不会非零。

所以 `report["completed"]` **只在 `stop_reason == "end_of_column"` 时为真**，
**下游必须先看它再用 `rows`**：`completed` 为假时本轮按**采集失败**记，
不更新 `last_collect_time`，不拿残表推进 `miss_rounds`（§4.5）。
这不是新规则，是 §4.5 既有纪律在取数层的落实。

**由此得到两条普适约束**：

1. **SNMP walk 的实现只有一份**（`netpulse/snmp_walk.py`），逐表逐设备的差异用
   `method` 参数表达（`"bulk"` / `"next"`），不靠复制粘贴改。历史上已被各写一份坑过三次：
   同一 `asyncio.run` 里连走多张表后续几张全 0、CLI 侧 MAC 未归一化
   （`2432-aee4-6a78` = `24:32:ae:e4:6a:78`，每组 4 位 = 2 字节）、以及这次的表尾误判。
2. **判设备缺陷之前先答三个问题**：同样的行为在别的设备上出现吗？
   这是规范允许的吗？计数口径本身对吗？**这三条各漏一条，就会把客户端的 bug
   写成设备的缺陷，并被后人当成事实继承下去。**

> 留一条教训，因为比结论更值得记：诊断出「跨列」之后，我没有问「所有样本是不是都这样」，
> 而是直接去找「是谁跨的列」。**本仓库已经四次把探针的错当成设备的事**
> （§4.3.1 的「私有 MIB 也不行」、「私有子树 0 个节点」、
> §1.6.8 的「少报 17 条是稳定的覆盖缺口」、以及本节的「设备 GETBULK 实现不完整」）。
> 四次的共同点是**都先查了设备、没先查探针**——因为查设备比查自己容易。
> 见 AGENTS.md 的 must「探针报的数字在归因到设备之前，先查探针」。

**`completed` 只回答「walk 走完没有」，不回答「表在不在」（2026-10-14 实测新增）。**

`completed=True` 且 `rows=0` 有**两种成因**，返回值上完全相同，但处置含义相反：

| 成因 | 判据 | 该怎么办 |
|---|---|---|
| **表在、但确实 0 行** | GETNEXT 的落点**仍在该子树内** | 按 §4.3 空表语义记**成功的空表**——这台此刻没有 MAC |
| **表根本不在 agent 里** | GETNEXT 跳到**别的子树** | 该走阶梯下一级，**不能**当成「这台没有 MAC」 |

成因是 GETBULK 从不存在的子树出发会直接**越过去**，落在别的树上；
`split_by_column` 挑不出任何目标列的 varbind，于是判 `end_of_column`、
`completed=True`、`rows=0`。**「越过去」和「走到头」在返回值上没有区别。**

一台测试机同时给出了两种状态的对照样本（`test/2026-10-14-dot27-collection`）：

- Q-BRIDGE `dot1qTpFdbPort` 走完 0 行，但 GETNEXT 一步落到 `1.3.6.1.2.1.17.7.1.4.1.0`
  ——**仍在 `…17.7` 内**，子树实装，是**表空**；
- 华为私有 `…2011.5.25.42.2.1.3.1.4` 走完 0 行，GETNEXT 落到
  `1.3.6.1.4.1.56813.5.2.…`——**跳出 2011**，是**子树不存在**（真身在 56813 那棵，见 §4.3.4）。

**现有分工是安全的，但前提要写明**：`mac_probe._has_rows` 判「表在不在」用的是
**前缀匹配**（返回的 OID 不以目标列开头即为假），不是「walk 完有没有行」，
所以子树不存在时不会被误判成空表；而**采集只读探测已命中的那张表**，
不会在采集期撞上「子树不存在」。**要判表的有无，用 GETNEXT 走一步看落点**，
不要拿 `walk_column` 的 0 行去反推——那正是把 §4.3「成功的空表」误用到不存在的表上。

> 这一节的教训也从四次涨到六次。**第五、六次是同一个脚本里连着犯的两回**：
> 只测了私有 MIB 的 2011 那棵就断言「私有表不可用、库里判定错误」（实为 OID 选错，
> 真身在 56813），以及在分页判据里写死「首行应当是 `sysname`」、实测首行是
> `!Software Version` 于是判 False（**是判据错、不是设备错**）。
> 两次都是「三张私有表同时 0 行、三张标准表同时有行」这个整齐得可疑的模式
> 触发了自检。**判据本身也要能被证伪**——把「我以为应该是什么」写成判据，
> 等于给自己埋一个假阳性。
>
> **第七次是并发造成的（2026-10-14）。** 全网 77 台的探测按并发 4 跑，其中 2612 超时，
> 被记成「两棵私有子树都无行、Q-BRIDGE 落点出错」，并计入「两棵都无行 3 台」的统计。
> 随后单独复验发现它**窄参数（`timeout=3, retries=1`）0.1 秒就通**——那一行是
> **探针在并发下被挤掉**的结果，不是设备事实。**若不复验，这行错误就进了全网统计、
> 也进了规格。** 更麻烦的是**被挤掉的可能不止一台**，只是另外两台（822、2797）在宽参数
> （`timeout=8, retries=2`，26.3 秒）下仍然不通，才把 2612 这一处暴露出来——
> **排除法要真正排除每一个候选**，这里「只有 2612 被复验到」本身就是运气。
> 处置：**并发探测的超时必须逐台复验再定性；不可达样本单列排除、不进分母；
> 「不可达」永远不等于「不支持」。** 复验脚本 `test/2026-10-14-a-class-test-plan/`
> 下的 `retry_unreachable.py` 与 `recheck_2612.py`。
>
> **第八次是判据漏了一条失败路径（2026-10-14，A4 全网 20 轮实测中发现）。**
> 该脚本为「一台每列都超时的设备会占满预算」设了弃台：`连续 2 轮超时即放弃`。
> 但累加计数的前提是 `one_round` 返回的 `timed_out` 为真，而那一轮有**两条**失败路径——
> ① **整轮超过 90 秒预算**（置 `timed_out=True`）；② **必读列 `walk` 超时**，
> 走的是提前 `return`，**沿用当时仍为 `False` 的局部变量**。已知不可达的 2797
> 每一轮都走第 ② 条（四级阶梯各超时一次约 48 秒，尚在 90 秒预算内），
> 于是**计数永远是 0、弃台永远不触发**，白跑满 20 轮、耗时 16 分钟，
> 最后记成 `DONE valid=0` 而不是 `ABANDON`。
> **数据没有受影响**（`valid=0` 进了 `zero_valid` 单列、不进分母），但那是判据之外的
> 另一道兜底救的，不是弃台生效了。
> **产品代码不受这一条影响**：采集侧只看 `walk_column` 的 `completed`，
> 而它是**单一且完备**的判据——`timeout` / `error` / `row_cap` 三种中途退出
> 全都让它为假。**出问题的是测试脚本为了区分「整轮超时」与「单列失败」而多加的那个
> 标志**：一旦判据从「是否失败」退化成「是否以我预想的那种方式失败」，
> 每一条没被枚举到的路径都会绕过它。
> **教训：写快速失败 / 弃台这类判据时，先问「一共有几种方式会让它失败」，
> 并让判据由最上游那个完备的状态位驱动，而不是由某个中途的局部标志驱动。**
> 同日复核 A6 / A8 / A9 三个脚本：A6 用 `completed` 分 `read_fail` 与 `no_neighbors` 两类，
> A8 / A9 是单台单动作、无弃台逻辑，均不在此列。
>
> **第九次不是探针的错，是产品代码的缺陷（2026-10-14，A4 全网实测发现）。**
> A4 全网 77 台 × 20 轮共 **1540 轮，有 108 轮（7.0%）被作废**，原因分布
> `ARP:error 52` / `PVID:error 31` / `ifName:error 21` / `ifOperStatus:error 4`，
> **`timeout` 零次**。零条 `timeout` 本身就不正常——顺着它查下去发现：
>
> **`walk_column(timeout=…)` 这个参数从来没有生效过。** 真正决定单包超时的是
> `UdpTransportTarget.create(..., timeout=4, retries=1)`，**硬编码在函数体内**；
> 而 `asyncio.wait_for(..., timeout=timeout)` 只是外层上限。PySNMP 在约 8 秒
> （4 秒 × 2 次）内没等到响应就返回 `errorIndication`，于是 `walk_column`
> 走 `if ei:` 分支记成 `stop_reason="error"`——**不是 `timeout`**。
> 专项复测（A4-B，3 台 × 6 列 × 20 轮 = 360 次 walk）拿到的 error 原文
> **全部**是 `No SNMP response received before timeout`，
> 零条权限错误、零条 `noSuchName`、零条报文过大，与该判断一致。
>
> **两个后果叠在一起，方向都是朝下的**：
> ① **慢轮更容易被作废**——慢设备每轮读的列多、耗时长，任一列撞 4 秒无响应就整轮作废，
> 所以**有效轮是「快轮」的样本**，`T_round` 的 P95 系统性偏低；
> ② **「每台 20 个成功样本」这个门槛本身是选择偏差**——慢台天然更难凑满 20 轮，
> 于是「满轮样本」里**只有快设备**。实测：53 台满轮样本的 `ΣT_p95 = 255.5s`，
> 而计入全部 76 台是 **1077.7s**，**前者只有后者的 23.7%**，
> 差的 822.2s 全部来自那 23 台「有效轮不足 20」的慢设备。
> §2.5 的 `Load = Σ(T_p95,i)/P` 是**全网求和**，
> **按「样本数达标」筛过再求和，会漏掉四分之三的工时**。
>
> **处置**：`walk_column` 把 `UdpTransportTarget` 的 `timeout` / `retries` 暴露为参数
> （2026-10-14 改：`snmp_timeout` / `snmp_retries`；**默认值 2026-10-16 拍板由 `4/1` 改为 `8/1`**，
> 代码已同步改）；放宽后重测才能拿到无偏差的长尾，据此再定 `COLLECT_TIMEOUT_SEC`（§2.4）与
> 建议副本数（§2.5）。**2026-10-15 A4′ 已完成这次重测**（`8/1`，72.3 分钟、77/77 台有样本）：
> 作废轮 **108→25**（7.0%→1.6%）、零有效台 **1→0**（2797 复活：20/20 轮、P95 4.08 秒）、
> `ΣT_p95` **+5.9%**（1077.7→1141.2）、末轮③兜底 **4→1 台**（A4 判③的 4 台里
> 407/2882/2885/2893 是 4 秒超时假象，详见 §2.5 更正）。**拍板结论（2026-10-16）：
> 默认值改为 `8/1`**——产品行为与 A4′ 口径一致，`Load(P=60)=19.020` 即 §2.5 的建议依据；
> 不改的代价是本条记的 7% 作废与「慢台整台拿不到样本」（2797 在 A4 的形态）在生产复现。
>
> **两条普适教训**：① **一个参数名与它的实际作用脱节时，比没有这个参数更糟**——
> 调它的人以为调了，其实什么都没变，而文档还在说它管用；
> ② **凡是按「样本数达标」筛过再汇总的地方，先问一句被筛掉的是什么。**
> 这两个偏差叠起来时，数字看起来仍然完全正常（有均值、有分位、有样本量），
> 只是**整体偏低**——所以它们不会自己暴露出来，只能靠「拿 53 台和 76 台各算一遍」
> 这种显式的对照才发现差 4 倍。
>
> **第十次是「静默覆盖」（2026-10-14，A6 全网 LLDP 拓扑）。**
> 第一次跑完的输出是**三个零**：链路还原率 `0.0%`、邻居 sysName 可解析 `0/170`、
> 本机 sysName 归到本批设备 `0 台`。**根因不是设备，是探针自己**：
> 标量结果与 walk 结果**写进同一个 dict、用了同一个键名**（都叫 `sysname`），
> 后写的 walk 结果**把先写的标量结果覆盖掉了**。
> 于是下游 `x["sysname"].get("value")` 取不到键 → `to_id` 全 `None` → 双向判定必然全 False。
> **整个过程不报任何错**：dict 赋值覆盖是 Python 的正常语义。
>
> **两个层面的教训**：
> ① **多个来源写进同一个容器时，键名必须错开。** `dev_sysname` 与 `sysname`
> 只差一个词，但这一个词就是「本机名」与「邻居名」的区别——
> **混用不会立刻暴露，它会让后面所有基于它的统计归零。**
> ② **多个指标同时为零，本身就是最强的信号。** 单看「还原率 0%」完全能自圆其说
> （「这批设备 LLDP 本来就是单向的」）；单看「可解析 0/170」也一样。
> 但**三个零同时出现，不可能用任何一种现场原因解释**——真拓扑不会这么整齐。
> **这是「先查探针」最省时间的一种用法：先问「这个 0 是不是必然的」，
> 而不是先给 0 找一个说得通的解释。** 找到之后实测还原率是 74.1%，
> 相差的不是几个百分点而是全部。
>
> **附带一条编码问题（接收端的锅，不是设备的锅）**：
> 邻居 sysName 出现 `å\x9dæ\x84\x9fè¾¹ç\x95\x8cNSG` 这样的乱码——
> PySNMP 返回的是**字节串**，必须按设备实际编码（多为 UTF-8）解码；
> 沿用默认编码会把中文 sysName 解成乱码，于是**它永远匹配不上库里存的值**，
> 表现为「拓扑里有一台查不到来源的设备」。设备也可能用 GBK，解码策略要一并定。

##### 4.3.3.1 一次采集轮里只建一个 `SnmpEngine`（2026-11-04 新增）

**`SnmpEngine()` 实测 635 ms/个**，而旁路 19 列 + MAC 阶梯原先**每列各建一个**——
一台设备光建引擎就 12 秒以上，且这 12 秒是纯 Python 构造，在 GIL 下与走表抢同一个核。

现在 `walk_column(engine=…)` 可以不自己建、只用不关；`snmp_walk.open_engine()`
提供一个共享引擎，`collect_columns._walk_side` 与 `snmp_source.MacSource._walk`
各自在**自己的那个 `asyncio.run`** 里持有它。

**复用范围只能是「一台设备一轮」，不能更大**：引擎的 dispatcher 绑在创建它时的
事件循环上，跨 `asyncio.run` 复用是未定义行为。这一点不是推测，是 PySNMP 的
实现约束——所以**不要把引擎提成进程级单例**。

真机实测（848）：19 列 **24.84 秒 → 7.11 秒（3.49×）**，T0 三列 3.18 → 1.36 秒，
**逐列行数与 `completed` 全部一致**。

三条不能破的口子：

- **默认 `engine=None` 时必须与从前完全一致**（自建自关）。注入点 `walk_fn` 是单测
  在用的东西，行为漂了就等于把测试的意义一起改掉。
- **复用进来的引擎不许被 `walk_column` 关掉**。关了，同一轮后面几列全部失效，
  而症状只是「后面几列 0 行」——会被当成设备问题查很久。
  `tests/test_engine_reuse.py::test_shared_engine_is_not_closed` 钉这一条。
- **「要不要传 `engine`」按签名判断**（`supports_engine()`），不要假定所有
  `walk_fn` 都接受它：注入式假 walk 只认 `(credentials, userdata, base, *, method)`，
  硬塞一个 `engine` 会把它们全打成 `TypeError`。

**没做 transport 复用**：只多 12% 收益（7.11 → 6.26 秒 / 19 列），却要引入
「transport 必须与 credentials 的 IP 匹配」这条隐含约束。留到写放大那一步一起做。

**顺带修掉一个从没被踩到的 bug**：`snmp_source._bridge_map` 用**完整 OID** 当 key，
而 `_decode_rows` 拿 `dot1dTpFdbPort` 的**值**（桥端口号）来查——两边永远对不上，
每一行都落 `bridge_port_unmapped`、整台按采集失败记。库里 77 台全是 `snmp_l2mam`、
不走 ③BRIDGE 阶梯，所以一直没暴露；而单测夹具对映射列给的是裸尾段，
**假 walk 与真 walk 的契约不一致，正好把它遮住了**。详见 `CHANGELOG.md` 同日条目。

#### 4.3.4 端口映射：`mac_source` 决定要不要读，以及读哪一列（2026-10-13 实测后新增）

**这一节回答两件以前混在一起的事**：端口→ifIndex 映射表**要不要每轮读**，以及**读哪一列**。
以前只写了「优先 `hwL2IfPortIfIndex`，没有该叶才用 `dot1dBasePortIfIndex`」，
既没说清什么时候需要映射，也没给选择规则。

**第一件事：L2MAM 路径每轮不读映射表。**

`hwdbDynFdbTable` 的 `hwDynFdbPort` 这一列**返回的就是 ifIndex**，不是桥端口号——
407 上用它对过账：把 `ifName` 按 ifIndex 查出来，与 CLI 的端口名 **205/205 吻合**
（`test/2026-10-13-measure-plan/NOTES.md` §1.8.4）。所以这条路径**不需要任何映射**。

规格里三处用到映射表，只有一处真的在周期采集里需要它：

| 消费方 | L2MAM 路径需要吗 |
|---|---|
| Q-BRIDGE 的桥端口号→ifIndex 映射 | **不需要**（返回的已经是 ifIndex） |
| §5.5 trunk 预检的端口号 | 不在本轮里，且是**按路径上那几个端口定点 GET**，不是 walk |
| `mac_source = 'snmp'`（Q-BRIDGE）路径 | **需要**。但现场 21 台**没有一台走这条路径** |

**定论：`mac_source = 'snmp_l2mam'` 的设备，周期采集不读端口映射列；
`mac_source = 'snmp'` 的读。**

**理由要写成「这条路径的 MAC 表已经给出 ifIndex」，不是「为了省时间」。**
实测那张映射表只要 0.10–0.35 秒、占一轮的 7%–15%——**省它不值得做缓存决策**。
把理由写成性能，后人就会当成性能优化又加回来；写成模型事实，就改不动。
（上一轮记的「这张表在 111 上占 4.90 秒、是单表最贵的一张」是 **OID 用错**，
量的不是这张表——`hwL2IfPortIfIndex` 的真身是 `1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2`，
不是 `…5.25.41.1.1.1.1`。）

**第二件事：读哪一列——私有列优先，兜底列接得住。**

两列的 OID 以 `vendor/mibs` 原文为准：

```
hwL2IfPortIfIndex      ::= { hwL2IfEntry  2 }   ->  1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2
dot1dBasePortIfIndex   ::= { dot1dBasePortEntry 2 } -> 1.3.6.1.2.1.17.1.4.1.2
```

**私有那一列有两棵子树，不是一棵（2026-10-14 实测补）。** 与 `checks.L2MAM_FDB_PORTS`
同构——同一后缀 `5.25.42.1.1.1.3.1.2` 挂在两个企业号下：

| 企业号 | 私有映射列 | 私有 FDB 列 |
|---|---|---|
| `1.3.6.1.4.1.2011`（华为） | `…2011.5.25.42.1.1.1.3.1.2` | `…2011.5.25.42.2.1.3.1.4` |
| `1.3.6.1.4.1.56813`（华为智选 FutureMatrix） | `…56813.5.25.42.1.1.1.3.1.2` | `…56813.5.25.42.2.1.3.1.4` |

**本节此前只写了 2011 那棵，是漏的。** 测试机（S5735S-S48T4X-A / V200R022C00SPC500）
实测：2011 三列全 0 行、56813 三列 8 / 52 / 52 行——**2011 那棵在它的 agent 里根本不存在**。
只测 2011 就会得出「私有表不可用」的结论，**而那台的 `mac_source = snmp_l2mam` 是对的**。
要判子树在不在，按 §4.3.3 用 GETNEXT 走一步看落点，别拿 0 行反推。

**编号必须对着原文核，不靠记忆也不照网上的编号。**
`test/2026-10-13-measure-plan/resolve_oids.py` 直接解析 `vendor/mibs/huawei` 的原文得出编号，
跑一次即可复核。同一张 MIB 在 Observium 浏览器上就把 `hwdbDynFdbTable` 编成 `.29`。

六台实测（有行数，**2026-10-14 按两棵子树分别复测**）：

| | 111 | 319 | 320 | 362 | 406 | 407 |
|---|---|---|---|---|---|---|
| `hwL2IfPortIfIndex`（私有） | 52（2011） | 18（2011） | **28（56813）** | **52（56813）** | 58（2011） | 28（2011） |
| `dot1dBasePortIfIndex`（兜底） | 52 | 18 | 28 | 52 | 51 | 28 |

**「两台同时缺私有列」是错的（2026-10-14 复测更正）。** 320、362 的 `hwL2IfPortIfIndex`
**就在 56813 那棵子树下**（28 行 / 52 行），与同机的 MAC 列 `hwDynFdbPort` 落在同一棵树上
（六台 **6/6 一致**）。2026-10-13 记成 `0` 是**只 walk 了 2011 那棵**造成的——
「私有列 0 行」的两种含义（表不存在 / 表在另一棵子树）里，这两台属于后者。

**这条修正不改变取数规则，只改变归因。** 320、362 的兜底列行数（28、52）与私有列**完全相同**，
与 §4.3.4 末的逐值等价性是同一现象的再次出现；而 `mac_source = 'snmp_l2mam'` 本就不读
映射列（MAC 表自带 ifIndex，见下面的选择规则），所以它们落在哪棵树都不影响采集。
**但归因必须写对**：写成「设备没有私有列」会让后人把该型号排除出私有路径的排查范围，
而它们恰恰是私有路径可用的设备。

> ✅ **「待复核」已关闭（2026-10-14）。** 复测脚本与数据：
> `test/2026-10-14-a-class-test-plan/probe_mapping_column.py`、`mapping_column_two_trees.json`。
> 两个 OID 由 `test/2026-10-13-measure-plan/resolve_oids.py` **从 `vendor/mibs` 原文解析**
> （`hwL2IfPortIfIndex ::= { hwL2IfEntry 2 }`，`hwL2IfEntry = …5.25.42.1.1.1.3.1`），
> 不靠记忆；六台全部 `completed`，且**串行执行（并发 1）**——上一轮并发 4 曾把一台设备
> 挤成超时并误记为「两棵都无行」，见 §4.3.3 探针教训。

**选择规则（写死，不看别的）**：

1. `mac_source = 'snmp_l2mam'`：**不读**任何映射列——MAC 表已给 ifIndex。
2. `mac_source = 'snmp'`（Q-BRIDGE）：先读私有列，**有行**就用它；
   0 行或走不完才读兜底列。**两列都没有行时，本设备的端口映射记为缺失**，
   按 §4.5 该轮按失败记，**不拿 `ifIndex = 0` 的 MAC 条目去结算**——
   定位不到端口的条目进了台账也无法处置。
3. `mac_source = 'cli'`：MAC 从 SSH 的 `display mac-address` 文本解析，输出里**自带端口名**，
   同样不需要映射列。

**两列给出的 ifIndex 值是否一致——2026-10-14 已在测试机上逐值比对通过。**

| | 私有列（56813） | 兜底列 `dot1dBasePortIfIndex` |
|---|---|---|
| 行数 | 52 | 52 |
| 逐索引条目中**值不同**的 | **0** | — |
| **只在其中一列**的索引 | **0** | **0** |
| 两列**值集合**交集大小 | **52 / 52** | — |

**适用范围写死在这一台、这一个固件**（S5735S-S48T4X-A / V200R022C00SPC500）。

- ✅ 「逐值比对通过前只承认『兜底有行』」这条限制**在本机上解除**，本机两列等价。
- ❌ **全网 21 台仍未验。** 上表的 406 是私有 58 行 / 兜底 51 行——**行数都不同**，
  等价性在那里很可能不成立；111、319 行数相同但同样没逐值比。
  **不要把单台的等价性当成通则**，这是 §15.1 剩下的缺口，不是可以先写代码后补的细节。

##### 4.3.4.1 `dot1dTpFdbPort` 的索引布局：**纯 MAC6（6 段），与 RFC 1493 说的 7 段不同**【2026-10-16 实测，实现第③级的前提】

上面三条讲的是**映射列**。这一条讲**FDB 列自己的索引怎么解**——
**它是 `mac_source = 'snmp'` 的实现前提，原文一直没写**。

**RFC 1493（及其现行替代 RFC 4188）说 `dot1dTpFdbEntry` 的索引是
`dot1dFdbPort`（1 字节）+ `dot1dFdbAddress`（6 字节 MAC），共 7 段。
设备不是这么实现的。**

2026-10-16 在 **406 / 820 / 405 三台上逐值对拍**（`test/2026-10-15-56813-sampling/raw/`）：

| 判据 | 406 | 820 | 405 |
|---|---|---|---|
| `dot1dTpFdbPort` 的索引段数分布 | **`{6: 342}`** | **`{6: 266}`** | **`{6: 332}`** |
| 索引按 6 段 MAC 解出，且与**私有表**解出的 MAC 一致 | **342 / 342** | **266 / 266** | **332 / 332** |
| 假设 7 段（`port+MAC6` 或 `MAC6+port`） | 0 | 0 | 0 |

即：**索引就是 MAC6，端口号在值里。**

- **按 RFC 写的后果**：把 6 段索引当 7 段解，**每一条都解不出来且不报错**——
  表看着「读到了 N 行」，内容全空。这与 §4.3.1 那四次「先查设备不先查探针」同型，
  **而且更难发现**：行数对得上、OID 对得上，只有内容是空的。
- **值侧不变**：值是**桥端口号**，须经 `dot1dBasePortIfIndex` 换 ifIndex；
  私有表的 `hwDynFdbPort` **值本来就是 ifIndex、不需要映射**——
  这就是 `mac_source` 要分 `snmp` 与 `snmp_l2mam` 的原因（§4.3.4 开头三条）。

**★ 第①级 Q-BRIDGE 的索引布局**仍然**无法验证**：该批固件上 `dot1qTpFdbPort` 恒 0 行
（§4.3.1 已定性为「子树实装、表存在但空」）。RFC 2863 说它的索引是
`dot1qFdbId` + `dot1qFdbAddress`（VLAN + MAC6），**但没有任何一台设备供这一列的行**，
所以那个布局是**未经实测的**。据此定两条实现约束：

1. 第①级**只判有没有行**（0 行即退到下一级，那与 §4.3.1 的实测一致）；
2. **真命中而解不出索引时必须显式报错，不得静默跳过**——
   静默跳过会让人以为「表是空的」，而真机一旦这一列有行，
   结果就是「明明有 MAC 却一条都读不出来」。

代码：`backend/netpulse/snmp_source.py::decode_bridge_index`（按 6 段写死）、
`decode_qbridge_index`（7 段，命中解不出即抛 `CollectionFailed`）；
判据 `backend/tests/test_mac_source.py`（12 条真机样本对**从 raw 现场生成，不是手抄**）。

#### 4.3.6 登记即探测：探不通的不进台账，名称由 sysName 回填（2026-10-13 新增）

**登记之前必须先探测，探测结论就是纳管的前提条件。** `POST /api/v1/switches`（单台）与
`POST /api/v1/switches/batch`（按 IP 范围批量）都在入库之前跑一次 §4.3.1 的三级判据：

| `probe()` 结论 | 含义 | 登记行为 |
|---|---|---|
| `snmp` / `snmp_l2mam` / `cli` | 至少有一条路进得去 | **登记**，并把 `mac_source` 一并落库 |
| `unknown` | SNMP 与 SSH 都进不去 | **拒绝登记**，`502 device_unreachable` |
| 探测开关关闭 | 没探测 | 登记（见下），逐台标 `probed: false` |

**为什么判定直接复用 `probe()` 的结论，不另写一套判活。** `snmp` / `snmp_l2mam` / `cli`
三者的并集就是「至少有一个凭证能成功登录目标交换机」，这正是纳管的前提。再叠一层 ping
或端口判活只会得到一个**不同的、更弱的**结论——ping 通不代表 SNMP 视图放行，§4.3.1 记的
那台就是配置正确、视图放行、固件不实现 FDB 列；而且要另发一批包。

**为什么必须是前置而不是「先登记再探」。** 台账里多一台注定采不到 MAC 的设备，
§4.3 的空表语义随后会把指向它的台账行**静默推进 `miss_rounds`**，把在线终端打成离线。
这与把 `mac_source` 默认定成 `unknown` 是同一类事故，只是发生得更晚、更难归因。
唯一例外是 `SNMP_PROBE_ENABLED=0`：此时退回一期最早的行为（登记即成功），逐台标
`probed: false` 并在结果里说明原因，**不假装跑过**。开关管的是探测，不是登记——
把它扩大成「不许登记」会让这个开关一关就完全没法纳管设备。

**名称与型号都由设备回填，不由人工填**（与 §4.3.1 的型号同一口径）。名称的回填规则
只有一条：**当前值不是人填的就改，是人填的就不动**。判据是「当前 `switches.name`
等于 `ip_address`」——那是登记时探不到 sysName 的兜底值，等于说这一格从来没有人替它
做过决定，可以放心交给设备名接管。反过来，只要操作者在界面上填过别的字，一律保持原样。

- **不跟着设备改名。** 设备侧把 `sysName` 改掉之后，重探不会把台账里的名字一起改掉。
  台账的名字是运维之间的称呼，「三楼那台」这类记法必须能活过设备改名。`sysName`
  原样返回给界面用于告知，但**不落列**——落了就等于把设备名变成台账名的主键。
- **`sysName` 的清洗只去控制字符，不动中文。** `sysName` 是 `DisplayString(0..255)`，
  MIB 只对 `sysDescr` 限定了可打印 ASCII（`vendor/mibs/huawei/RFC1213-MIB`），`sysName`
  没有这条要求。控制字符会落进表格、审计日志与导出里到处显示成乱码；但**现场设备的
  sysName 带汉字是真实存在的**，当成垃圾过滤掉等于把运维自己的命名规则扔了。
- **超长截断，不拒绝。** 应用层按字符数卡（`CHAR_CAP['name']` 为 100，§17.2），
  而 sysName 上限是 255，截断必然发生。名字太长是设备的命名风格问题，拦住它等于让一台
  好设备进不了台账。**截断必须在响应里报出来**，否则看的人无从判断台账上那条名字是设备
  就这么叫的、还是我们自己砍了一半。
- 认不出 sysName 时**用 IP 地址兜底**（`name` 是 `NOT NULL`），且 `name_from` 回 `ip_address`
  让界面能区分「设备报的名字」和「我们拿 IP 顶上」。

**批量登记的并发定为 4，且它不是 §2.2 的 `K_i`。** `services.BATCH_PROBE_WORKERS = 4`。
`K_i` 算的是稳态周期采集要同时占多少条会话（常驻、每轮都要准点跑完）；这里算的是
一次性扫一段网段的最优并发（人在界面上点一下、跑完就结束）。**两者生命周期不同，
把 `K_i` 搬过来会让维护窗口里的登记极慢，或者反过来把稳态采集撑爆。**

- 取 4 的理由：**丢包在结果里长得和「设备不可达」一模一样。** 每台的探测开一次 SNMP
  会话，CLI 那一级还会开一次 SSH；并发更高时目标网段的 agent 容易丢包，失败率上升，
  而归因时会先怀疑设备而不是探针——正是 AGENTS.md 那条 must 要防的事。
- 更低只是白等：探测之间彼此独立，没有共享状态要保护，串行没有任何正确性好处。
- **并发只用在网络探测上，落库全部回到调用线程。** SQLAlchemy 的 Session 不是线程安全的，
  写库这一步一次都没有离开当前线程。按 IP 哈希到固定队列那套同样不适用（AGENTS.md 的 must）。
- 整段操作是一个长请求，耗时 ≈ 「地址数 × 单台探测耗时 ÷ 4」，因此 IP 展开上限卡在 128。

**IP 范围展开（`netpulse/iprange.py`，只用标准库 `ipaddress`）**：接受 `a.b.c.d-e.f.g.h`、
`a.b.c.d/n` 与逗号分隔的单点，可混写。反写（`.60-.1`）当笔误**纠正**而不是报错；中文顿号
也收。**上限 128 个地址，超限整单拒绝、不截断**——截断出去的是哪一段没人知道，运维看
结果会以为整个段都扫过了；报错要带真实数量与上限，写一句「范围太大」的话他不知道要拆
成几次。**计数先算再展开**：`10.0.0.0/8` 有 16777216 个地址，先展开再数会先把内存吃光
才报错。去重但保序：结果表里每一行对应一次请求，顺序对了才查得动问题。CIDR 含网络号与
广播号——真实网段里 `.255` 可能确实挂着设备，探不通就不登记，本来就没有漏掉它的风险。

**前端按时间预算切段时，不得改写用户写的地址集合（2026-10-14 用户实测后加）。**
分段是**为了让每次请求挂不久**，不是为了让请求变短——把一段写成闭区间只是让字符串短一点，
代价是**地址集合可能变**。2026-10-14 实测：用户填 `10.51.6.62,192.127.8.2`（2 个地址），
前端把它改写成 `10.51.6.62-192.127.8.2`，后端按区间一算就是 **3058434501 个地址**并整单
拒绝。**两个方向都要堵**：

- 跨子网时**报错**，而报错里的数字大到离谱，用户只写了两个地址却看到三十亿，
  **错误信息指向的地方和真正的原因差了十万八千里**。
- **同一子网时不报错，那更坏**：用户填 `10.1.1.5,10.1.1.9`，前端发出
  `10.1.1.5-10.1.1.9`，后端照单探了 5 个地址。多出来那 3 个若真有设备，
  **会被登记进台账**——一次用户没要求的写操作，且结果表里看不出哪些是用户点名的。
  **「静默多做的写操作」比「报一个错的错」严重**，所以这条不能只靠后端兜底。
- 混写最隐蔽：`10.1.1.0/29,10.1.1.20` 展开后末点与前点不相邻，一样会被合成大区间。

因此切段只允许两种写法：**本来就连续**的点段压成闭区间，不连续的点**用逗号原样列出**
（逗号列表本来就是上面三种写法之一，后端 `_split` 直接支持，不需要后端改任何东西）。
判据写成不变式更牢靠：**前端提交出去的地址集合 == 用户写的地址集合**（不多不少），
而不是「每段不超过 N 个」——后者这次也是满足的，照样出事。

**三类结果必须分得开**（界面上是三种颜色，混在一起的话「这台没登记上」就分不清是地址
填错了、凭证不对、还是它本来就在台账里）：**已登记**（含已停用的——`ip_address` 上有唯一
约束，停用的行仍然挡着，**不浪费一次探测**）、**探不通**（不进台账）、**登记成功**。
**一台失败不带走整段**，失败原因按台记进结果。整段留一条 `switch.batch_register` 汇总审计
（四个计数 + 档案 id），每台再留一条 `switch.create` 明细。

**「不带走整段」靠 SAVEPOINT 兜，不靠裸 `session.rollback()`。** 整段是一个事务（路由层最后
commit 一次），裸回滚会丢掉那些**尚未被 savepoint 固化的行**。达梦实测口径要说准，别说过头：
逐台 flush、第 N 台撞唯一约束时，裸回滚确实会丢掉前面的行；但**前一台的 savepoint 一旦
commit 过，那一行就留得住**。所以这不是「SAVEPOINT 一定比 rollback 强」，差别来自 savepoint
的提交状态——两层（`create_switch` 与 `_batch_result` 各一层）都在才稳。两条实现约束，都踩过：

- **savepoint 必须开在 `session.add(row)` 之前。** `add` 只是把对象挂进 session，真正的 INSERT
  发生在下一次 flush；而 `begin_nested()` 自己就会 autoflush。savepoint 开在 add 之后的话，
  那个 INSERT 落在**任何 savepoint 之外**，撞唯一约束时 IntegrityError 直接冲出去，整段作废。
- **`savepoint.commit()` 不能写在 `finally` 里。** rollback 之后再 commit 会把 savepoint 拉回
  「已提交」状态，后续 INSERT 就在一个已经结束的 savepoint 里执行——达梦报 `-6607` 外键冲突，
  而错误栈指向 `resolve_profile`，**与真正的病因隔着两层**。用 `else` 分支，只在成功时 commit。
- **rollback 之后不要再 `expunge(row)`**，对象已被摘出 session，会抛
  `Instance ... is not present in this Session`，把一个本该翻译成「这台已存在」的冲突
  换成一条谁也看不懂的内部错误。

**厂商判定只用 `sysObjectID`，且不是纳管判据。** 华为的企业号根 `1.3.6.1.4.1.2011` 已对着
`vendor/mibs/huawei/HUAWEI-MIB` 的 `huawei ::= { enterprises 2011 }` 核过原文。
**认到这个根只能说明是华为的设备，而同一根下还有路由器、防火墙与光模块**，所以它只用来
把非华为设备标出来提醒运维，真正决定纳管的是 FDB 三级判据的结果。

**`sysObjectID` 判华为的参照来源（§1.6）**：NetBox 的 `snmp_discovery` backend **直接用
SNMP 扫子网、不用 nmap**，配 `snmp_probe_timeout: 1` 秒先判活、`snmp_timeout: 5` 秒做正式
读取、`retries: 0`；`sysDescr` 必读、`sysObjectID` 用来匹配厂商模板、**`sysName` 映射成设备名**
（`emit_device_name` 默认 `true`，设 `false` 才是不提议改名）。本节取「`sysName` 作为设备名」
与「按 `sysObjectID` 判厂商」两条。**不采用**它的 nmap 网络发现（那是二层存活扫描，与我们
只认华为三层纳管的口径不合），也不采用 Diode 的实体摄入模型（我们是关系库 + 自己审计）。
ntopng 那边（§1.6）有 CSV/JSON 按固定列序导入，**本节的批量登记不走文件导入**——
档案是一份，逐台登记即可，不需要导入凭证。

#### 4.3.7 批量重探已登记设备（2026-10-14 新增）

`POST /api/v1/switches/batch-probe`，body 为 `{"switch_ids": [id, ...]}`。界面上是台账表格的
多选列加一个「批量探测」按钮。**它与 §4.3.6 的批量登记是两件事，不合并**：

| | 批量登记 `/switches/batch` | 批量重探 `/switches/batch-probe` |
|---|---|---|
| 对象 | 网段里**还没进台账**的地址 | **已经在册**的设备 |
| 探不通 | 不登记（`502`） | **照旧留在台账里**，结论保持原样 |
| 落库 | 新增一行 | 刷新 `mac_source` / `mac_source_checked_at` / `model` / `firmware_version` / `serial_number` |
| 主要用途 | 纳管 | 回填存量台账、固件升级后人工刷新采集路径 |

**为什么必须有它，而不是让运维一台一台点。** `switches.firmware_version` 是 2026-10-14
才加的列，加列时不回填历史行（见 §7.3 的说明），于是存量台账这一列全是 NULL——
而它是 §5.2 第 6 条 `isolate_vlan` 固件白名单的**键**。逐台点 77 次在操作上不成立，
而把回填写进 `.sql` 会让「执行这条脚本」静默变成「对全网发一轮 SNMP」。这是第三条路：
**由人在界面上发起、逐台留审计、结果逐台可见**。同时它也是 §十八「固件升级后不会自动
重探」那条遗留的**人工兜底**——自动重探仍未实现（待补项不变）。

**重探是写操作，所以单台预算必须大于批量登记。** 这是两条路径最容易出事的分歧：

- 批量登记里探不通就「不登记」，判错只影响这一台能不能进台账；
- 批量重探是**刷新已在册的结论**，判错会把库里已有的正确结论**覆盖成 unknown**。

**2026-10-14 更正：320、362 现在走 SNMP，不再是「只有走 CLI 才读得到 FDB」。**
它们的私有 MAC 列在 56813 子树下（427 / 8 行），当时判成 `cli` 是**只 walk 了 2011 那棵**
造成的，见 §4.3.1 与 §4.3.4。

**但 `BATCH_REPROBE_BUDGET = 75.0` 的结论不变。** 重探必须给「SNMP 读不到、只能走 CLI」
的设备留够时间：`cli` 那一级实测 17.8–18.9 秒、不通的设备 40 秒，三级加起来几十秒；
而重探是**刷新已在册的结论**，判错会把库里已有的正确结论**覆盖成 `unknown`**。
用批量登记的 `mac_probe.BATCH_PROBE_BUDGET`（60 秒）勉强够，但一旦被「顺手统一」到更小的
值，重探一次就等于把这几台刷坏。所以 `services.BATCH_REPROBE_BUDGET = 75.0`
**必须不小于 `mac_probe.BATCH_PROBE_BUDGET`**，这一条由 `test_rules` 守着。

**同一台绝不探两遍。** 批量阶段并发探出的结论交给 `probe_mac_source(probed=...)` 落库，
该参数与 `create_switch` 的同名参数同一口径：两次探测的结论可能不同，于是
「结果表里显示的」与「真正落库的那份」不是同一份，排查时一直盯着的是前者。

**停用与不存在的 id 不占网络往返。** 逐台校验放在探测之前，原因码 `"switch"`
（与单台接口的 404 同义）。已停用的设备不再参与任何判断，刷它的 `mac_source` 没有意义。

**「未探测」不算「失败」。** `probe_disabled` 与 §15.1 未通过都让 `failed` 保持 0——
前者是运维自己关的开关，后者是还没具备能力，报成「失败」会让人以为设备出了问题。
返回体是 `total` / `probed` / `unchanged` / `failed` / `firmware_filled` 五个数加逐台
`results`，界面上的「未探测」由 `total - probed - failed` 反推。`firmware_filled`
单独计数是因为「补上了几台固件」比「探测成功几台」有用得多。

**沿用批量登记的三条实现纪律**（并发只在网络探测上、落库回调用线程、一台失败靠 SAVEPOINT
不带走整段，见 §4.3.6），不重新论证。分段依据同样是**时间预算不是台数**：
`services.BATCH_REPROBE_LIMIT = 64` 是后端权威上限，界面按
`(PROBE_BATCH_SECONDS × PROBE_BATCH_WORKERS) ÷ PROBE_BATCH_PER_SWITCH` 算每批台数，
两边常量由 `test_rules` 对齐。

#### 4.3.8 请求立即采集（原「手工跑一轮」，2026-10-20 新增；2026-11-03 改为催采）

**2026-11-03 起没有「手工跑一轮」了**：采集是逐设备排程（§2.5.2）。
`POST /api/v1/collect/round` 与 `POST /api/v1/status/refresh` 都只做**催采**——置
`netpulse:collect:urge` 写成一个 epoch（TTL = max(300, 2P)），派发器用
`min(该台 due, urge)` 让所有设备立即到期**一次**；**不重写每台的 due**（那会毁掉锚点
并在 77 台上同时制造尖峰）。点几次只算一次（`coalesced`）。响应 **202**；采集开关关着 → **409 `collect_disabled`**
（没有循环消费标志，不能说「已请求」）；Redis 不可用 → **503**。审计 `collect.urge`
（旧的 `collect.manual` 行保留，是历史）。`GET /api/v1/collect/round` 改为**排程快照**
（`due_at` / `due_in_sec` / `inflight` / `urge` / `heartbeat_age_sec`），不再是某一轮的进度。
**不写 `COLLECT_REPLICAS`、不下发阻断。**

> **★ 2026-11-05 补（审计整改 B1-2）：「一次」靠按台消费，不靠删全局键。**
> 原实现只写全局 `urge`、从不消费，`finish` 后看到 URGE 仍在就把本台 due 又写成
> now，TTL 内按设备耗时反复重采（受 `W` 并发闸门约束、300 秒自愈，但与 B1-1 耦合
> 会把误离线窗口压缩）。修复后：**全局键不动**（第一台就 `GETDEL` 会让其余 76 台
> 收不到催采），另设 `netpulse:collect:urge:seen`（SET，与 urge 同寿命）：
> `request_urge` 只有 `SET NX` 真的创建了新一轮才清 seen；`_CLAIM_LUA` 对
> seen 里的台不再用 urge 提前；`_FINISH_LUA` `SADD` 本台后才把 due 设成 now。
> 重复点击仍是 `nx=True` 合并（不叠加轮次），与 2026-11-03 的定案一致。
> **同一批还改了心跳语义（B3-5）**：`_FINISH_LUA` 不再代写派发器心跳键，
> `HEARTBEAT_TTL_SEC` 30 → 300——原来 worker 的 `finish` 会把心跳 age 重置为 0，
> 派发器死了也能「看起来活着」，只能靠 `overdue_not_dispatched` 兑底。

- **单入口的直接收益**：旧实现有两条并行路径（Web 进程手工轮 + worker beat 轮），
  2026-10-30 就因为 beat 侧漏传锁真重叠过一次。现在 API 侧不跑轮、不拿轮次锁，
  轮次锁降级为保险（§2.5.2）。**「点一下立即采」的语义没丢**：催采会在当前轮结束后就开。
- **收尾仍写 `task_runs`**（`task_name='collect_snmp'`，`switch_id` 为空），见 §2.5.3；
  失败台不写行，按台列在 `message.failed`。**催采本身不写 task_runs**（它不是一个轮次）。

（以下三条是历史记录，对象是当时的手工轮；现在它们描述的是采集轮本身）
- **首次真机结果（2026-10-20）**：77 台一轮 **76 success / 1 failure**（`2797`，`partial_walk`），墙钟 **9 分 51 秒**。**这再次说明 §2.1 的 P=60~90 秒在串行实现下不成立**，缩短到 SLA 唯一的路是 3-1 的并发改造，不是调超时参数。
- **3-1 已落地并真机复测（2026-10-20）**：串行循环换成工人池（`W` 读 `COLLECT_REPLICAS`，见 §2.5），结算与落库仍是「收齐一次」。**旁路列也进了同一只池子**，每台有整台超时。
  - **两次真机对比（77 台，`W=8`）**：串行一轮 **9 分 51 秒**（只有 MAC，旁路列当时未进编排）→ 并发后 **19 分 26 秒**（MAC 36 秒 + 旁路列 18 分 50 秒，**串行旁路列 + 尾部 40–60 秒的台**）→ 旁路列也并发后 **3 分 52 秒**（MAC 墙钟约 51 秒、旁路墙钟约 185 秒）。
  - **量级判据**：MAC 段 `Σ=307.1s`、最长 19.76s；旁路列 `Σ=1215.4s`、最长 60.0s（触到整台超时）。**旁路列的 `ΣT` 是 MAC 的近 4 倍**，所以整轮墙钟由它主导，不是由 MAC 主导。**这一条与 §2.1 的「发现延迟由 MAC 决定」不冲突**：MAC 结算仍然是 `P` 的函数，旁路列只影响端口 / ARP / LLDP 的刷新速度。
  - **不要把 3 分 52 秒当成 SLA 达成。** 当时 `W` 是回落值 8；随后人工确认写入 `COLLECT_REPLICAS=19` 并复测：**192.5 秒**（比 `W=8` 只快 1.21 倍），且 `ΣT` 反而上涨（MAC 307.1→404.5、旁路 1215.4→2245.3）——**加 `W` 已经到设备侧天花板，不是到 `P=90` 的路**（定案见 §2.5）。离线判据在 `backend/tests/test_collect_concurrency.py`（15 项），它只证明「不是串行」与「不变量没被破坏」，不证明 SLA。
- **⚠ 整轮持有一个 Session，中途不提交**（读目标、结算、回写端口侧列、写轮次全在同一个事务里）。2026-10-20 实测：轮次运行的 9 分 51 秒里并发跑完整单测，444 项从 **7.2 秒拖到 435.9 秒**，轮次一结束立刻恢复；**只观察到相关性，锁等待与版本链两种解释都未做对照实验**。因此：① **手工轮运行期间不要在同一库上跑批量写操作**（含单测）；② 拆「读 → 取数 → 落库」三段的改法归入 3-1，不要只把 `commit()` 插到中间——`settle` 用的是同一批 `ledger` / `port_views`，提交会让它们过期，逐属性重载比长事务更糟。**3-1 的并发只缩短墙钟，没有拆事务**；事务拆分仍待办，长事务的副作用也仍未定位。
- **★ ③ 批量写套件现在会被闸门拦住（2026-11-04 19:15，事故之后加的）**：上一条①原来只是**纪律**，没有代码兜底，结果当天就违反了一次——`unittest discover -s tests -t tests` 会把 `tests/test_dm.py` 一起卷进去，而它每个用例 `tearDown` 那句 `TaskRun.id > 水位线 → DELETE` 的水位线是「`setUp` 时的 `MAX(id)`，之后新增的行都算本用例写的」。**这个假设只在静止的库里成立**：采集每 10 秒就在写 `task_runs`，于是那三分钟里真机的行被当成测试的行删掉了。实测损失 **约 55 行**（正常 24~35 行/分钟，事故窗口 UTC 10:56 / 10:57 / 10:58 = CST 18:56 / 18:57 / 18:58 只有 20 / 5 / 4；`journalctl` 里 `poll_switch` 同期照常 `succeeded in 4~8s`，所以**丢的只是历史行、采集没停**——这正是它危险的地方：界面与可用性数字看不出任何异常，因为那两个读的是桶，不是 `task_runs`）。现在 `DmFixture.setUpClass` 先读 `MAX(task_runs.started_at)`，**最近 300 秒内有写入就整批 `SkipTest`**（判据与原因文案在 `tests/dm_batch_guard.py`，`tests/test_dm_batch_guard.py` 钉住「真的调了闸门」而不是「源码里有那个词」），出路两条且都印在原因里：按安全顺序停 beat 与 worker，或显式 `NETPULSE_ALLOW_DM_BATCH=1`。`scripts/run-regression.sh` 同步改成**认 `OK (skipped=N)` 这个数字并报 SKIP**——以前非 `-v` 时 unittest 的跳过只在汇总行出现，整批没跑会被印成 OK。

#### 4.3.9 旁路列按档位降频（2026-10-22 新增，W2-1）

**问题**：§4.3.8 记的 3-1 并发改造把整轮从 9 分 51 秒压到 **176.7 秒**（77 台，`W=19`），但那**仍然进不了 §2.1 的 P=60~90 秒**。分解那一轮：`Σmac=330.7s` / **`Σside=2537.6s`**——**旁路列是 MAC 的 7.7 倍**，整轮墙钟由它主导。

**为什么不是「加 W」**：§4.3.8 已记，10-20 复测 `W=8` 232.1 秒 → `W=19` 192.5 秒，只快 1.21 倍而 `ΣT` 反而上涨——**加副本数到不了设备侧的天花板**。10-16 的并发实验也指向同一处（加速比远小于并发比 = 吞吐被打平）。**要进 SLA 只能减少每轮的工作量。**

**逐列实测（2026-10-22，`test/2026-10-22-w2-1-side-timing/`，8 台）**：单列 **0.12–3.3 秒**，19 列累加就是 **2–30 秒**——**列数直接线性决定旁路段的耗时**。两个关键样本：

- **822（S2700 / V100R006C05）**：`if_alias` **恒定超时 15.06 秒**（`completed=False`），其余 18 列正常（总计 32.44 秒）。**它就是每轮撞满 60 秒整台上限、19 列全白采的元凶**（`side_max=60.0`、`side_skipped=1`）。
- **821（S5700S / V200R008C00SPC500）**：每列 1.0–2.0 秒，19 列 = 26.22 秒——**agent 本身慢**，不是某列坏。

**分档（按「用途 + 变化速度」，不按耗时分；耗时只用来验证档位划得对不对）**：

| 档 | 每 N 轮 | 列 | 依据 |
|---|---|---|---|
| **T0** | **1（每轮）** | `if_name` / `if_admin` / `if_oper` | **判定链路的地基**：`admin_status` 是 `block_effect` 的判据（端口是否还关着），`oper_status` 是端口健康与 `suspect_cascade` 的输入，`if_name` 是 `port_name` 的真相来源 |
| **T1** | 5 | `if_descr` / `if_alias` | 端口描述与别名（员工姓名不脱敏，§十六）。**只用于展示，不参与任何判定**——`if_alias` 在 822 上恒超时，降频它直接省掉那 15 秒 |
| **T2** | 10 | `arp_phys` / `arp_net` / `arp_type` | ARP → IP 归属（§4.4 通道二）。IP 与 MAC 的绑定以天计 |
| **T3** | 20 | `lldp_rem_4/5/7/8/9` + `lldp_loc_3` | 拓扑。**既有 LLDP 新鲜度口径是 60 分钟**（§5.5 的 `PRECHECK_TTL`），20 轮与之相容 |
| **T4** | 60 | `pvid_qbridge` / `bridge_ifindex` / `ent_class` / `ent_serial` / `ent_contained_in` | PVID、桥端口映射、整机序列号，都是慢变量。**序列号「一次写入、不每轮重算」**（NetBox 的 chassis 判据、LibreNMS 的 `devices.features` 同款做法，见 §1.6） |

**间隔是「轮」不是「秒」。** 换算成时间要乘上实际周期 `P`，而 `P` 现在还没定（周期采集未启用，§2.5 的 60/90/180 三个候选）——**在 `P` 定下来之前不要把它当秒数承诺**。

**错开靠 `switch_id` 取模**：同一档里每台设备的采集轮次相差 `switch_id % N`，于是每轮只有约 `总台数 / N` 台要采那一档，**不会出现「所有设备同时到点」的一轮**（那一轮的墙钟和降频前一样，降频就白做了）。实测每轮到点台数：T1 14–16（理论 15）、T2 7–9（理论 7）、T3 4–6（理论 3.85）、T4 0–1（理论 1）。

**「从没试过的档位」这轮必采**：新登记的设备必须有一份完整数据（接口表、ARP、LLDP、序列号），否则台账是空的。**这一条不能靠现有数据判断**（2026-10-22 实测 77 台）：`switch_ports` 有行 = 采过接口表 ✓、`switches.serial_number` 非空 = 采过序列号 ✓，但 **ARP 那档只有 6 台有回填**（回填要求「该 MAC 在台账里且当前就在这台上」）、**LLDP 那档有 3 台本来就没有邻居**（851 / 853 / 2876）。所以用 `switches.side_tiers_done` 显式记「试过哪些档」——**只增不减，记的是「试过」不是「成功」**，试过但没走完的档位仍按自己的 N 轮重试，不会每轮都试。迁移见 `sql/dm8/013_side_tiers.sql`。

**降频的硬承诺是「这轮没问 ≠ 设备上没有」**。落地两处：

1. **`parse_if_table` 的 `if_descr` 改成可选**（与 `if_alias` 同款）。描述列缺席时接口表**不能整张丢掉**——`if_admin` / `if_oper` 是判定链路的地基，丢掉它们等于 `admin_status` / `oper_status` 变旧值，而 `block_effect` 正是读 `admin_status` 判「端口是否还关着」。
2. **两个描述列都没采到时，`switch_ports.description` 原样保留**。原来的逻辑是「别名没走完就清掉已有注释」，降频后**每一轮都会清**，运维会每隔几轮就丢一次端口注释。

**真机结果（2026-10-22 15:40–15:53，连跑 8 轮）**：

| 轮次 | 墙钟 | `Σside` | `side_max` | `side_skipped` |
|---|---|---|---|---|
| 降频前（run 458） | 176.7 s | 2537.6 | 60.0 | 1 |
| 第 1 轮（**首轮，全部档位试采**） | 176.3 s | 2507.7 | 60.0 | 1 |
| 第 2 轮 | **64.1 s** | 469.8 | 17.0 | **0** |
| 第 3 轮 | **60.7 s** | 476.8 | 17.2 | **0** |
| 第 4 轮 | 69.3 s | 547.8 | 19.2 | **0** |
| 第 5–8 轮 | **63.1 / 67.6 / 64.1 / 69.7 s** | 487–590 | 17–37 | **0** |

- **`Σside` 降 78–81%**，墙钟 **176.7 → 60.7–69.7 秒**，**进 P=60–90 秒区间**；`Σmac` 不变（330–406）——**MAC 段没被影响**。
- **`side_skipped` 从 1 变成 0**：822 不再每轮撞满 60 秒、整台 19 列全白采。
- **首轮仍然 176 秒**（一档都没试过 → 全采）。**这是冷启动的一轮，不是常态**；周期采集场景下每台设备的第一轮会慢一次。
- **数据完整性（逐口对比，不只看总数）**：跑一轮前后比 `switch_ports` 全部 2469 口——**描述 0 丢失 / 0 变化 / 0 新增**，`admin_status` / `oper_status` **全部 2469 口非空**，唯一变化的是 2820 的 `GE0/0/40`（`up → down`，**设备真的 down 了**）。`lldp_neighbors` 171（降频前 168）、`switch_svis` 166（不变）、`serial_number` 77/77（不变）。

**留痕**：`task_runs.message` 新增 `side_round_no` 与 `side_tiers`（每台本轮采了哪几档）。**只看墙钟看不出「是没采」还是「采得快」**，档位分配才是降频按设计发生的凭据。

**★ 角色复核报表（W3-1，2026-10-22）**：`test/2026-10-22-w3-1-role-review/` 导出了
**全部 2469 口**的复核底稿（`role_review_all.csv` + 按台切分的 77 个文件，**纯导出，不改库、不连设备**）。
**21 列**里三列是人工判断的关键依据，**库里拿不到、必须现算**：
① `mac_count_now`（从 `device_ledger` 现算，比 `switch_ports.mac_count` 新鲜）；
② `lldp_peer`（**user 口上有 LLDP 邻居的 17 个很可能是互联口被误标**）；
③ `voice_vlan_in_config`（**只能从 `config_backups` 原文解析**——库列恒空）。
**复核工作量排序**（口数最多的台）：818（97 口）、406（55）、819（55）、3172（53）、111（52）。
**一条要记住的缺口**：**1851 个 `user` 口没有端口描述**——人工判断缺依据，只能靠「接的是什么设备」推断。

**★ 那 161 个误标已定案为「无法定位」（2026-10-22 复核，W3-2 第一步）**。五条取证路径全部走完：
① 逐口 `port.role` 审计 530 条**全在 10-19 03:01~08:10、事故后零条**；
② 事故那条汇总审计（`updated=163`）**不存在**——现存唯一一条汇总审计是 `updated=1957`、时间 10-19 07:25:01，属**正常的全网标记**，不是事故（搜 `detail` 含 `163` 零命中）；
③ `switch_ports` **没有** `created_at` / `updated_at`，无法给端口行定时间锚点；
④ 07:25 之后**没有新增端口**（无新交换机；仅有的两次 `batch_register` 都是 `registered: 0, failed: 4`）；
⑤ 「`link_type` 从 trunk 变 access」**被否定**——用 10-19 02:02~03:41 采的配置原文（早于 07:25）解析，2054 个 `user` 口配置侧全为 access(1283)/NULL(771)，**trunk 0 个**；
**外加一条时间窗证据**：07:25 ~ 事故之间审计里只有 `port.role`(260 条，即 08:10 的 trusted 批次) 与 `admission_exempt`(4 条)，**没有任何采集轮、没有任何 `link_type` 写入**。
**10-20「不做猜测性回滚」的判断经复核确认正确**——猜错会把 1893 个已确认口一起降级，而没有任何证据能划出那 161 个的边界。

**真正的待办全集是另一个数**：**2054 个 `user` 口里 1888 个从未被人工逐口确认**（只有 166 个有逐口审计）。
161 只是这 1888 里的一小部分，且**与其余在数据上无法彼此区分**（都是机器批量设置的产物）。
复核底稿已换成 **`test/2026-10-22-w3-2-role-confirm/`**（新增 `human_confirmed` / `last_role_audit_at` / `review_priority` 三列）：
**P1 = 634 个「机器设置且口上有终端」的 `user` 口**，最该先看。详见该目录 `NOTES.md`。

**已知边界三条**：

1. ~~**轮次号是进程内计数**（基线从 `task_runs` 的 `collect_snmp` 行数取，重启不重排）。**多副本部署时两个进程各数各的**：同一台可能被两个进程各采一次（多采无害），但**「每 N 轮恰好一次」不再精确**。要精确保证必须改成跨进程的——**这件事要和 §2.4 的 Redis per-host 锁一起做，本轮明确不做**。~~ → **2026-10-22 已解除**：轮次号改走 Redis `INCR netpulse:round_seq`（W2-2），**多副本下每个进程拿到同一个序列**，错开不会被两套序列打乱。**注意 Redis 序列与进程内的 `task_runs` 基线不是同一个数**（前者从 1 起、后者从已跑轮数起），**切换那一刻错开会重排一次**（多采几台，不漏）。
2. **T3（LLDP，20 轮）与 §二十一 的 trunk 追加**有耦合：那条链要求「本轮 LLDP 尚未终态」时返回 `409`，而现在 LLDP 可能 20 轮才刷一次。**§二十一 尚未实现**，届时要一并复核。
3. ~~**`pvid_qbridge` 与 `bridge_ifindex` 采了但不落库**~~ **2026-11-19 P3 已接线**：
   `parse_bridge_ifindex` 把桥端口映射到 ifIndex，`parse_pvid` 的结果按端口写
   `switch_ports.pvid/pvid_observed_at`（只更新已有端口行；**没采到不写 NULL**）。
   **带未释放隔离记录的台强制每轮走 T4**（`tiers_for_switch(force_t4=True)`），
   因为 `block_effect` 三态依赖实时 PVID，不能等 60 轮。

### 4.4 通道三：跨网段 IP 采集与对账（V5-P1-1 修订）


**数据源的真实约束（V6 修正过度声明）**：

**纯 L2 接入交换机通常没有 VLAN SVI，其 ARP 表为空**。V5 表述的"从各纳管交换机采集 ARP 表，天然覆盖所有纳管网段"是过度声明——接入交换机上根本没有可采集的 ARP 条目。

**V6 修正后的采集层次**：

| 交换机类型 | ARP 表内容 | 采集方式 |
|---|---|---|
| 纯 L2 接入（无 SVI） | **空** | 不采集；该设备下终端的 IP 从**其上联 L3 设备**的 ARP 表反查（按 MAC 匹配） |
| 接入层但**兼做本 VLAN 网关**（有 SVI） | 该 VLAN 全部活跃终端 | 同下一行。**现场实测存在此类，不能按「接入层必然无 SVI」筛掉** |
| 汇聚 / 核心 / 网关（有 SVI） | 该 VLAN 全部活跃终端 | **优先 SNMP** `ipNetToMediaPhysAddress`；CLI `display arp` 作回退 |

**「纯 L2 接入通常没有 SVI」是对多数情形的概括，不是判据。** 现场这台 S5720-52P-LI-AC 装在「4#厂房3楼配线间」，接口上是 52 个 GE 接入口，**但同时有 `Vlanif241` 与 `Vlanif300` 两个 SVI 做本 VLAN 网关**，`ipNetToMediaPhysAddress` 实测 42 条，其中 VLAN 241 有 31 条、VLAN 300 有 11 条。判据只能用**实际读到的 SVI**（`switch_svis`），不能用设备在拓扑里的角色或命名。

同一台设备提供了第二个反例：FDB 里有 9 个 VLAN 的 416 条 MAC，其中 `189`、`190`、`191`、`192`、`193`、`195`、`321` 在本机**没有 SVI**（本机只有 `Vlanif241` 与 `Vlanif300`）。即「FDB 里有、ARP 里没有」是正常状态，`l3_reverse` 匹配失败是允许的，不能当成采集异常。

**采集优先级**（同一 MAC 只留一条当前 IP）：

1. **SNMP 优先**：有 SVI 的华为设备用 PySNMP 读 `IP-MIB` 的 `ipNetToMediaPhysAddress`（`SNMP::Info` 的 `at_paddr` / `at_netaddr`）。新设备若只实现 `ipNetToPhysicalPhysAddress`，用同一张表的新叶，不另写扫描器。不占 SSH，不计入 K。
2. **CLI 回退**：仅当该设备 SNMP 不可用。命令 `display arp`，经 Netmiko 下发。与 MAC 的 CLI 回退合并为一次 SSH（§2.2）；合并不了才给该设备再 `K_i += 1`。
3. **本地 ARP 扫描**：只填 NetPulse 主机所在网段、且上面两级都没有的条目。

**网关是哪一台**（V6-P1-12）：采集 L3 设备时把 SVI 写入 `switch_svis(switch_id, vlan_id)`。按交换机在同一个事务里替换，提交前其他会话仍看见旧行。接入端口 `access_vlan = V` 时，网关是 `switch_svis.vlan_id = V` 的那些 L3。先只保留这些设备上的 ARP；仍有多条时，取本轮内存观察里时间最新的一条。没有匹配 SVI 时，退化为本轮全部观察里时间最新的一条。比较不依赖一张不存在的 ARP 历史表。写入台账时同时写 `ip_observed_at`。`switch_svis` 只表示三层网关，不证明二层 VLAN 已经建好。

**`ip_mac_conflict` 的定义**：同一次采集窗口、同一 VLAN 内，同一个 IP 对应两个不同 MAC。同一 MAC 换成新 IP 只更新台账，不算冲突。这个事件**只告警，不投递 `enforce`**。端口阻断只看未授权 MAC 和 §5 的策略。

**来源标记**：结果写入 `device_ledger.ip_address`、`ip_source`（`snmp` / `cli` / `scan` / `l3_reverse`）和 `ip_observed_at`。L2 端口上的终端用 `l3_reverse`。事件表上的 `ip_source` 只是当次事件的副本。

### 4.5 在线/离线判定（V6-P0-2 / V6-P1-7）

`miss_rounds` 在 `device_ledger` 上，一行 MAC 一个计数。结算必须等本轮成功结果收齐，**禁止**每台交换机返回时就把「本表没有的 MAC」加一。那样做，其他交换机的成功采集会把仍在线的终端打成离线。

一次全网调度使用一个 `round_id`。本轮结束后，只根据**本轮采集成功的交换机**结算：

> **★ 2026-11-05 补（审计整改 B1-1）：逐设备路径同样不许结算。** 2026-11-03 改逐设备
> 独立轮询后，`poll_switch` 的逐台路径曾在**取数失败时仍走结算**——空表喂给结算器，
> 对本台全部台账行 `miss_rounds+1`，几轮后把在线终端判成 `offline`；与 V5-P0-4 治的
> 整轮版本同型。现在的接线判据：**取数失败只写 `switch_status` / `task_runs`，
> 不调 `assemble_round`、不结算、不写事件、不写 flap 窗口**；幂等栅栏的
> `last_poll_token` 比较从「不等于」改为**单调小于**（B3-2：跨 token 双结算也拦）。
> **★ 但格式不一致的旧值不能参与字典序比较（2026-11-20，§30.33）**：11-05 前 token 是
> `uuid4().hex`（32 位十六进制，以 `6/f/9` 开头），恒大于新的 `1` 开头毫秒前缀 ⇒
> 全网 73/77 台从 11-05 起每轮 `applied=False`，台账与 `poll_seq` 静默停了 15 天。
> 栅栏现按长度识别：旧格式视为「无 token」放行一次，写入新 token 后恢复单调比较。
> 回归钉在 `test_poll_switch_failure.py`：连续 5 次失败，`miss_rounds` 不变、无 `disappear`。

1. MAC 只出现在一台交换机的**终端口**：`miss_rounds = 0`，`status = online`，更新 `current_switch_id` 与端口。位置变化时写 `device_location_history`（`appear` / `move`）。
2. 同一轮出现在两台及以上交换机的**终端口**：记 `mac_flap`，`miss_rounds = 0`，**不改** `current_port_*`，**不投递** `enforce`。

> **「终端口」的判据是 `settlement.is_terminal_place(role, port_name)`：角色不是 `uplink`/`downlink`/`management`，且接口名不是聚合/干道口。** 三者都不是终端位置，**但都不看 `link_type`**（VRP 上 access 是默认值，靠 `link_type` 会把 917 个 `NULL` 口全误伤）。未标角色的上联口（`link_type=trunk` 且 `mac_count` 远高于普通接入口）仍会被当成终端口参与合并——这一条只能靠人标 `role`，判据本身不能替人做结论。
>
> 实测（2026-10-26）：**59 个 `role=unknown` 的 trunk 口**（32 台，`mac_count` 193–338）造成 **366 个 MAC 长期停在 `mac_flap`、`current_switch_id` 恒空**（`device_location_history` 全是 `appear`、无 `switch_id`）。人工标注为 `uplink`/`downlink` 后，同一批 MAC 在 **76/77 成功的那一轮里 241/366（66%）定位成功**；另一轮因 15 台 Redis 锁续租失败被丢（`per-host lock renew failed`）只有 187/366。**所以端口角色标注的完整率直接决定定位率**，`role=unknown` 的 trunk 口应优先复核（清单 `test/2026-10-26-w3-3-whitelist-seed/unknown_trunk_ports.csv`）。
>
> **★ 聚合/干道口（`Eth-Trunk<N>` 等）不是终端口，这一条不能靠标角色解决（2026-10-26，W3-4）。** `port_kind()` 原先把非物理口一律判 `skip`，**`Eth-Trunk1` 这样的口在 `switch_ports` 里根本没有行**——`role` 只能读成 `unknown`，人也无处可标。后果是汇聚交换机干道上的 MAC 被当成「这个终端就在汇聚机上」：现场 2895（`241.254|XH-HX|KeBao`，`is_top=1`）的一条 `Eth-Trunk1` 上压着 **218 个 MAC**，白名单 **102 条**的「所在交换机 IP」写成了这台汇聚机；同一批 MAC 又因为「接入口 + 干道两处都看到」被判 `mac_flap`（都不准阻断）。全网点同一次只读 walk 里，**6 台交换机、290 个 MAC** 落在未登记的聚合口上（406 / 818 / 819 / 2894 / 2895 / 3173）。
> 现在的做法三件事，缺一不可：
> 1. **聚合口进端口表**（`port_kind` 返回 `aggregate`，`_update_ports` 建行），**`role` 仍是 `unknown`**——「采集可以给出建议，但不能写 `role`」（§5.2）没有松动，建行只为让**名字**存在；
> 2. **判定层按名字排除**（`is_terminal_place` / `netpulse/portname.py` 的 `is_aggregate_port`），不新增 `role` 取值；
> 3. **错值自愈**：台账当前位置若指向一个已被证明是「非终端口」的口，结算把它**清空**并写一行 `device_location_history(change_type='unlocated')`。**这一步必需**——`mac_flap` 分支刻意「不改 `current_port_*`」，所以写过一次的错值不会被任何后续轮次覆盖，2895 那 98 条就是这样停了整整一周。
>
> **★ 2026-11-04 补：台账只写终端位置之后，上面三条一条都没松（§2.5.2 写放大改造的第 1 条）。**
> 「只出现在非终端口」的 MAC 不再新建台账行、不再刷 `miss_rounds` / `last_seen`、不写 `appear` 历史，
> 改为累加 `ignored_non_terminal` 计数（进 `task_runs.message.settle`）。**三件事必须同时成立**，
> 少一件就是把性能改动做成了检测改动：
> ① **`unauthorized` 事件照出**（含 `reason=uplink_only` / `multi_port_same_switch`，
> 现在 `reason` 也落进 `detection_events.detail`，不必再用 `switch_id IS NULL` 反推）——
> AGENTS 那条「`unauthorized` 只看白名单，与 `port.role` 无关，告警照常产生」没有因为省写入而松动；
> ② **`switch_ports.mac_count` 与 `suspect_cascade` 仍按全部 sighting 数**，级联判定要看上联口的数量；
> ③ **位置在本台的行照旧复位 `miss_rounds`**——那一类是「终端搬到了一个非终端口被学到」，
> 不是「消失了」，写成离线等于凭空造出一台不存在的下线设备。
> **已有的 `current_switch_id IS NULL` 历史行不删、不清零**（实测存量 171 行，台账共 986 行），
> 位置历史要留着回答「这台下面有哪些终端」。
> 另记一条**逐设备路径专属的回归**：2×P 抖动窗口原先记的是全部 sighting，
> 于是核心机干道上的 MAC 会让接入机把同一 MAC 判成 `mac_flap`——**不定位、不告警、不阻断**，
> 且汇聚机每轮续窗口、窗口内永不失效。现在窗口与第 ① 条用**同一份** `terminal_places` 判据
> （不在窗口那一层另写角色白名单——两份判据走散正是本节第 2 条的成因），
> 副作用是「搬到全网都只在干道可见」的终端会照常推进 `miss_rounds`，**这是有意的**：
> 它已经不是任何接入口上的终端了。
>
> 实测（2026-10-26 16:31/16:33 连跑两轮，77/77 成功）：白名单落在汇聚机的 **102 → 5 条**（剩下的 5 条是 2895 自己 `GE0/0/1~16` 上真实接入的终端，`trusted`/`user` 口，本就该在那），`mac_flap` **574 → 329** 条/轮；位置历史里 `move` 105 条（被搬到真正的接入口）、`unlocated` 86 条（没有接入口证据，空白）。抽样复核：`bc:5e:33:c3:be:78` 由 2895 改为 **407 `GE1/0/8`**、`24:97:ed:1b:d8:02` 改为 **2890 `GE0/0/11`**、`24:32:ae:e4:6a:7b` 改为 **2889 `GE0/0/2`**。
>
> 剩余 **329 条仍 `mac_flap`**（`role=unknown` 的 trunk 口那一类），成因指向真环路 / 非网管交换机一拖多 / 无线漫游，待按原始 `sightings` 进一步查。**「access 口优先于上联口」这条排序不需要改**——`settle` 本就用终端口合并，缺的是上联口的 `role` 标注。

3. 本轮所有成功表里都没有，且 `current_switch_id` 属于本轮成功采集的交换机：`miss_rounds += 1`（同一 `round_id` 只加一次）。
4. `current_switch_id` 指向的交换机本轮没有成功结果（失败、丢弃、超时或不可达）：该 MAC 的 `miss_rounds` **不增不减**。这些交换机不更新 `last_collect_time`。终态的定义在 §3.1。

Trap 或其它非周期触发的成功采集可以更新 `last_collect_time`，MAC 出现时也可以归零并更新位置，但**不得**因为这次采集给缺席 MAC 加 `miss_rounds`。加一只属于周期结算。本轮周期采集成功时，结算只用这份周期表。周期点之前 60 秒内的另一份成功表，只在本轮周期没有成功时顶上，并且不把这台交换机当成失败。

**投递 `enforce` 必须在本轮结算完成之后**（V6-P0-4）。单台交换机的采集回调只把 MAC 表放进本轮缓冲。先合并、判 `mac_flap`、重算 `suspect_cascade`，再决定告警或阻断。白名单放行先于级联口判断：已授权 MAC 即使在 `suspect_cascade` 口上也不告警、不阻断。

离线阈值对齐交换机 MAC 老化，不用固定的 3 轮。`MAC_AGING_SEC` 默认 **300**，按型号在 PoC 回填。

```
offline_miss_rounds = ceil(MAC_AGING_SEC / P) + 1
miss_rounds >= offline_miss_rounds  →  status = offline，history 记 disappear
```

`P = 60/90/120` 时，阈值分别是 **6 / 5 / 4**。静默终端要先度过老化时间，才允许被标离线。

离线不产生 `unauthorized` 告警。台账行还在时，再次出现按上线或迁移处理，不当成新设备。

**采集健康度是另一路信号（2026-10-29 修订：不写 `switches.status`）：**

```
now - last_collect_time > 2 × P  →  「采样过期」（读时派生，不落库）
```

- **`switches.status` 这一列从来没有写入方**：全仓只有建表默认值 `'online'` 与 `switch_public()` 的读出，所以它恒为 `'online'`——**一个永真的假值**。**不再给它赋 `stale`**，**也不再通过 API 暴露**（`switch_public()` 的 `status` 字段移除）。需要状态的一方在**读的时候**按时间戳算（§26.3），这样「进程没跑」「这一台没采到」「设备真关机」三件事不会被同一个字段糊在一起。
- `collect_stale` 事件仍写，但**同一台每小时最多一条**（去重键 `(switch_id, hour)`）：旧写法每轮每台一条，一夜 20 台可造出上万行，把 `detection_events` 灌满后真正的检测事件被埋掉（§26.4）。

**★ `collect_failed`：失败的「原因」必须有出口（2026-11-25）。** `collect_stale` 只说得出
「很久没成功」，说不出「**为什么**」。而失败现场在 `poll_switch` 里本来是有的——`terminal`
（`drop` / `unreachable` / `timeout`）、`reason`、异常原文都被塞进 `skipped`，然后**一路没有出口**：
`except Exception` 不打日志、`_public()` 剥掉 `terminal`、`task_runs.message` 不存 reason。
后果是 2026-11-25 那 17 台设备连续十几小时零成功采集时，**日志、`task_runs`、告警页三处都只能
说明「失败了」，说不出一句话的原因**，排查被迫停在「猜 SNMP 超时还是凭证错」。四条出口一次补齐：

- `_public()` 回 `terminal`——`reason` 是**派发语义**（这一跳有没有被派下去），不是采集结果，
  不带 `terminal` 时 Celery 日志里成败长得一模一样；
- 失败打一行 WARNING，**同台同 terminal 限频 600 秒**（`SET NX EX`，Redis 不可用时退回进程内
  计数而不是关掉日志——这一层存在的意义就是可观测性，不能在它自己失效时退回静默）；
- `report_summary` / `task_runs.message` 带 `skipped`（`{switch_id: {terminal, reason, detail}}`，
  `detail` 源头已截 300 字符；成功轮写 `None` 而不是空 dict，否则「没有」与「空」在库里一样）；
- 新事件 `collect_failed`：**每台每小时一条**（与 `collect_stale` 同款 `(switch_id, hour)` 去重，
  查本小时已写下的行、不另存状态），`detail` 印 `terminal` + `reason` + **此前连续失败轮数**
  + 异常原文；带 `switch_id`，是有位置的告警。

**`collect_failed` 与 `collect_stale` 互补不替代**：stale 要等停摆阈值（`2 × 间隔`），
这条**第一次失败就可见**。**`unconfigured` 不写 `collect_failed`**——凭证缺失是配置问题不是
采集失败（它在取数之前就早返回、有独立的 `unconfigured` 状态口径），混进来会让「补凭证」与
「查网络」两件事分不开。**不进 `alert_digest.ADMISSION_EVENT_TYPES`**：它不是准入事件。

**★ 线上实证（2026-11-25 14:28，达梦恢复后首轮）。** 四条出口各自取到实证：Celery 返回
`{'dispatched': True, 'terminal': 'unreachable'}`；`task_runs.message` 的 `skipped` 为
`{2804: {terminal, reason, detail}}`；journal 一行「取数失败：terminal=unreachable
reason=unreachable detail=…」，3 台 / 5 分钟（同台同 terminal 600s 限频成立）；
`collect_failed` 3 条（2797 / 2803 / 2804），`detail` 带「此前连续失败 50 轮」。
77 台中 74 台在 30 分钟内成功取数，余 3 台**真不可达**——241.51 / .58 / .59:22 全 fail，
同网段 241.60:22 open 作对照，排除了宿主机侧原因。

终端 `offline` 与「采样过期」不得互相推导。

> ★ **长时间全量采集故障下的实测留痕（2026-11-02，进度评估顺带查到）。** 本地时间 2026-10-30 21:51 至 11-02 08:39，一次 fd 泄漏（`redis_client()` 每次新建客户端且从不关闭，见 §11.1）让 **1405 / 1528 轮**里 77 台**全部**以 `OSError: [Errno 24] Too many open files` 失败，连续 **约 58.8 小时没有任何一次成功结算**（这个时长由轮数反查得出：1405 轮 × 150 秒 = 58.5 小时，与 59 个整点 `collect_stale` 桶相互印证——**第一次估算时把日期减法算错成 34.75 小时，是轮数把它纠正过来的**）。这一条不是缺陷报告，是**本节判据第一次在真实长故障下被验到**：期间**没有出现 offline 风暴**——`detection_events` 里 `offline` 在整段故障内只有 **1 条**，且落在故障起点（10-30 21:54 本地，属起量阶段的正常结算），恢复之后另有 16 条（那是真的没再出现的终端）；台账停在 `online` 897 / `offline` 81，与故障前同量级；`miss_rounds` 最高的那几行（146–211）都是在**成功轮次里真的没再出现**的终端，不是被故障推上去的；健康度按 §26.4 每小时每台一条 `collect_stale`（**实测单台单小时最多 1 条，去重成立**），共 5005 条。**所以「采集失败期间不增不减 `miss_rounds`、不刷 `last_collect_time`」与「`offline` 与『采样过期』不得互相推导」这两条成立**——此前它们只在分钟级的停摆演练里验过。

---

## 五、 阻断模型

### 5.1 端口角色与白名单式护栏

`switch_ports.role` 取值：`uplink / downlink / trusted / user / phone / ap / unknown / management`。

**白名单式（deny-by-default）**：

| role | 可否执行 `shutdown` / `isolate_vlan` |
|---|---|
| `user` | ✅ 可（且需策略显式放开） |
| `uplink` | ❌ 永不。只指朝上游、朝核心的那一端 |
| `downlink` | ❌ 永不。朝下游交换机的口（**不看 `link_type`**，access 下联也算）。不是终端位置，也不是 trunk 追加的起点 |
| `trusted` | ❌ 永不 |
| `phone` / `ap` | ❌ 永不（承载 PoE 与话机，关断影响面大） |
| `management` | ❌ 永不。管理以太网，不做准入，也不当上联 |
| `unknown` | ❌ 永不，**降级为 `alert`** |

**`downlink` 不看 `link_type`（2026-10-26 人工拍板）。** 判据是「这口朝向下游交换机」，
**trunk 与 access 下联都算**。现场定案的是 2894 `GE0/0/30`：`link_type=access` / `access_vlan=179`，
LLDP 对端是**未登记的非网管 PoE 交换机** `DS-3E0510P-110W-E`，口上挂 6 个 PoE 摄像头，描述 `to_202#JK`。

标它要的是**「端口级 `shutdown` 永不发生」**（关掉 = 非网管交换机与 6 个摄像头一起掉电），
而这**不损失任何准入能力**：`unauthorized` 在结算层只看白名单（`settlement.settle` 的 `mac not in allowed`），
**与 `port.role`、与 `switches.admission_exempt` 都无关**——告警与台账位置照常产生。
**不要把它读成「标了 downlink 就不告警了」**：`role` 只决定 `enforce_plan._decide` 走
`KIND_SKIP`（不投递阻断），告警那条线不受影响。

- **为什么不能留 `user` 靠 `suspect_cascade` 兜底**：它每轮按当前 MAC 数重算（该口 6 > 阈值 5 才触发），
  摄像头掉到 5 个就自动解除，**是边缘保护不是护栏**；而 2894 的固件 `V200R021C00SPC100`
  **已在 `checks.SHUTDOWN_TESTED_FIRMWARES` 内**（2026-10-21 实测 2873 那台入册时清单为 8 条，现 9 条），
  **这台具备真关断能力**——护栏只剩角色 / 豁免 / cascade / 策略 / `ENFORCE_MODE` 四五道。
- **为什么此前 47 个 `downlink` 全是 trunk**：`orient-links`（`services.mark_clear_link_roles`）
  **只收 `link_type in ('trunk','hybrid')`**，机器推导产不出 access 下联口；
  access 下联只能人工点名改。这也意味着**脚本给 A 档写的「或跑 orient-links」对
  2797 `GE0/0/23`（`link_type` 为 NULL）无效**，那口必须单独人工改——见
  `test/2026-10-22-w3-2-role-confirm/NOTES.md`。

**整台不做准入是交换机标记，不是端口角色。** `switches.admission_exempt` 默认否，只由人在登记页勾选，不根据名称、描述或「服务器」字样推断。用途是服务器区这类整台排除。开发时注意这四条，缺一条就会把服务器区重新卷进准入：

1. 任何阻断路径都不能只看 `port.role`。这台标记为真时，端口即使已是 `user` 也不下发 `shutdown` / `isolate_vlan`。`plan_round` 在角色检查之前就跳过，`reason=skipped_protected`，`detail=admission_exempt=1`。不要绕过 `plan_round` 直接调用执行器。
2. 「一键设置用户角色」跳过这些交换机。以后新增的批量改角色也要跳过，否则 access 口会被改成 `user`，看起来又能阻断。
3. 采集、配置备份、LLDP 仍然包括这些交换机。别的交换机靠它们的 LLDP 判断上联和下联，不要因为不做准入就把邻居从图里拿掉。
4. 和 `management` 端口不是一回事。`management` 只排除 `MEth` 这一口；`admission_exempt` 排除整台。

**只有显式标注为 `user` 的端口才可能被阻断**。不确定时不阻断。新纳管端口在人工确认前一律 `unknown`，这是安全默认。没有 `admission_exempt` 的交换机，仍然只有 `user` 口可以进阻断。

**端口类型护栏（2026-10-21 新增，`isolate_vlan` 退场后补齐）**：`shutdown` 路径原先只认 `role='user'`，而 `link_type` 与 voice VLAN 的检查**只存在于隔离 VLAN 的预检里**。隔离动作退场后这两道闸会跟着消失，所以补到 `shutdown` 路径上：

1. **`trunk` / `hybrid` 不自动阻断**（`reason=skipped_not_access`）。有 `port trunk allow-pass vlan` 的口同样排除。
   判据是「**没有 trunk 特征**」而不是「`link_type == 'access'`」：**VRP 上 access 是默认值，`display current-configuration` 常常不打印 `port link-type access`**，全库 917 个 `link_type IS NULL` 的口绝大多数就是这种默认 access 口；要求显式 `access` 会把它们全误伤。端口行缺失（没纳管）同样不给阻断资格。
   **为什么这道闸必须有**：10-20 有一次测试事故把 161 个 `unknown` 端口标成了 `user`；一条 `global` 的 `shutdown` 策略遇上被误标成 `user` 的下联 trunk，关掉就是整段下游断网。
   **★ 2026-10-22 复核（W3-2 第一步）的两条结论**：
   - 那 161 个**无法定位**（五条取证路径全部走完，见 §4.3.9 与 `test/2026-10-22-w3-2-role-confirm/NOTES.md`）；10-20「不做猜测性回滚」的判断经复核确认正确。
   - **但结构性验证表明最坏场景的载体在当前数据里不存在**：`user` 口里 `link_type` 为 trunk/hybrid 的 **0 个**、带 trunk 特征（`allowed_vlans` 非空）的 **0 个**，而 47 个 `uplink` + 47 个 `downlink` **全是 trunk 且一个都没混进 `user`**。**所以那 161 个即使全是误标也不可能是下联 trunk**。
   - **真正的风险面是另一件事**：**634 个「机器批量设置、口上还挂着真实终端」的 `user` 口从没被人工确认过**（§5.2.1）。
   **闸不能因此删掉**：判据靠的是「当前恰好没有 trunk 混进 user」，那是**数据现状不是结构保证**；设备换了、角色重标了，它就是唯一的拦阻。
   **★ 2026-10-29 真机复核：这道闸从 10-21 落地起，在真实轮次里一直是失效的（已修复）。**
   `collect_store.load_inputs` 从 `PortView` 搬 `PortState` 时**漏搬了 `link_type` 与 `allowed_vlans`**，
   到了 `enforce_plan.is_access_port` 那里两列都是 `None`，**真 trunk 口被判成 access**。
   单测一直绿，是因为用例直接构造 `PortState`，没走 `load_inputs` 这条搬运链——
   **测的是判定，不是数据到判定之间的那段路**。修复后补了回归用例
   （`test_dm.py::test_load_inputs_carries_trunk_columns_into_port_state`：默认 access / `trunk` / 只有 `allowed_vlans` 三种口分别判 True/False/False）。
   **真机 `dry_run` 留档（P0-4，111 `GE0/0/8` if=12，本机在库里是 `downlink` + `trunk`，只注入 `role='user'`）**：
   该口 3 条非白名单 MAC 全部 `reason=skipped_not_access`（`detail="link_type='trunk'"`），
   `_dispatch_enforce` 未被调用、通道工厂 0 次、`block_records` 6→6、本轮 `task_runs` id=796 `ok`。
   **离线对照**（同样数据但抹掉那两列，再加一条内存 ghost `shutdown` 策略）：同一轮出现 **5 条 enqueue**
   （该口 2 条 queued + 1 条 `skipped_quota`）——**修复前后果有实证，不是「理论上会出错」**。
   证据：`test/2026-10-28-p0-plan/p0_4_trunk_guard_probe.py` / `p0_4_trunk_guard.json`。
2. **带 voice VLAN 的口不自动阻断**。**库里的 `switch_ports.voice_vlan` 目前恒为空**（没有任何解析器写它），所以判据只能读**设备原文**——`display current-configuration interface <port>` 里出现 `voice-vlan`（`undo voice-vlan` 这类撤销行不算）。PC + 话机共口关断会把话机一起踢下线。
   **★ 这批设备一台都没有 voice VLAN（2026-10-22 独立核实）**：78 份配置原文里
   **含 `voice-vlan` 的行 0 条、含 `voice` 任意子串的行也是 0 条**（不是解析漏了——
   是设备真没有）。**所以这道闸在当前设备上不会触发**，「PC + 话机共口」的风险
   **在当前设备上不存在**（前提是配置没变）。
   **但闸不能因此删掉**：设备换了、话机后加、或换到有话机的批次，它就是唯一的拦阻。
   **判据仍要读设备原文**，不因为「这批没有」就改成读那一列恒为空的库列。
3. **护栏在策略选择之前执行**：现场事实优先于策略配置。与角色护栏同一条纪律。

**端口名自检（2026-10-21 新增）**：下发用的 `port_name` **必须进得了这台设备的接口视图**，
否则 `interface <name>` 报 `Error: Wrong parameter found at '^' position.`——**快照、下发、解除草稿整条链一条命令都发不出去**。
判据是**该台 `config_backups` 最新一份里的块名**（`display current-configuration` 下那行 `interface X` 的写法），
**不是「全名」**：2815（`V200R021`）要全名、407（`V600R023`）要短名，**两台方向正好相反**（实测与全库体检见 §5.6 第 2 条「端口名自检」）。
判定层用 `running_config.name_keys` 长短互认后再比块名，**都不互认**才拦：`reason=skipped_port_name_mismatch`，
只写 `detection_events`，**不投递、不连设备**，下一轮重新判定。
**没有该台备份就不校验**（`services.latest_config_block_names` 不返回没有备份的台）——
名字真错时执行器会响亮失败（回显解析记 `result=failed`），而误拒是**本该阻断的口没被阻断**，方向上更糟。
判定层不碰库，块名由有 session 的那一层算好传进来（`collect_worker` → `assemble_round` → `plan_round(config_names=…)`）。

**单台单轮上限（2026-10-21 新增）**：同一台交换机**单轮**最多投递 5 个阻断决策（`checks.MAX_BLOCKS_PER_SWITCH_PER_ROUND`）。超出的记 `skipped_quota`，**只写 `detection_events`，不写 `block_records`、不下发命令**，下一轮重新判定。
**为什么需要**：`isolate_vlan` 时代靠预检天然限流，`shutdown` 没有这道闸；一次误判、或一条作用域配错的策略，就可能把整台打满。**不设上限等于没有最后一道保险。**

`management` 是管理端口。华为 `MEth` 接口名（如 `MEth0/0/1`）只产生建议，确认后才写入。描述里的「管理」不参与。它永不 `shutdown`、永不 `isolate_vlan`，也不当 §二十一 的上联起点。结算仍保留这个口上的 MAC。下一轮采集不覆盖已经标过的角色。PacketFence 把不想管的口写进 `uplink` 排除名单，Netdisco 按接口名忽略或禁止端口控制；这里不把管理口并进 `uplink`，因为上联还参与终端位置剔除和 trunk 追加。**管理口和上联/下联一样不是终端位置**（2026-10-26 补：`MEth` 上的 MAC 原先会被写成「终端就在这台交换机上」）。

**聚合/干道口（`Eth-Trunk<N>` / `Bridge-Aggregation<N>` / `Ip-Trunk<N>`）单独一类：进端口表，但不作为终端位置，也不参与任何阻断**（2026-10-26，W3-4，根因与实测见 §4.5）。它原先被 `port_kind` 判 `skip`、连行都没有，所以**它的 `role` 只能是 `unknown`，人也无处去标**——这正是「白名单里很多设备的所在交换机 IP 是汇聚/网关」的成因。现在的口径：`port_kind` 返回 `aggregate`（`collect_columns`）→ `_update_ports` 建行、**`role` 保持 `unknown`**（上面那句「采集可以给出建议，但不能写 `role`」对它同样成立）→ 判定层按**接口名**排除（`settlement.is_terminal_place` / `enforce_plan.is_access_port`，实现只有一份：`netpulse/portname.py` 的 `is_aggregate_port`）→ 前端「标为用户」候选里也不出现它。「一键设置用户角色」按 `port_kind=='port'` 过滤，天然跳过它们。**不要**改成「给聚合口写一个 `uplink` 角色」：干道也可能朝服务器区，那是替人做结论；也不要因为它进了端口表就以为它可以被阻断——`Eth-Trunk` 的 `link_type` 我们从来没采过，`trunk` 那两道判据对它完全失效。

采集可以给出建议，但不能写 `role`。trunk 或 hybrid 且 LLDP 的 `sysName` 精确对上唯一一台在册交换机时，只提示「连着这台交换机」。人在交换机页把一台或多台标成顶层（`switches.is_top`）。这些顶层靠路由互联，LLDP 图里不必有它们之间的边，距离都是 0。点「按 LLDP 梳理上联和下联」时，从全部顶层做多源最短路：离最近的顶层更远的一端是 `uplink`，更近的一端是 `downlink`。本机 `lldpLocPortId` 为空、端口号末段又同时落在 GE 和 XGE 上时，用对端 `lldpRemPortId` 报出的端口名补这条边，名字恰好对上一个口才补。距离相同（顶层互连或同一层横联）不改，从任何顶层都走不到的不改。没有顶层时拒绝，不退回叶子规则。已是 `user` / `phone` / `ap` / `trusted` / `management` 的口也不改。另有「一键设置用户角色」：在册华为的物理口里，`link_type` 为 `access` 或空的标成 `user`。`trunk` / `hybrid` 和 `MEth` 不动。`switches.admission_exempt` 的交换机整台跳过，端口角色即使已是 `user` 也不投递阻断。这是人在登记页标记的，不按名称推断。采集、备份和 LLDP 仍包括这些交换机。一键设置是人点按钮才写入，采集仍不把 access 自动标成用户。`downlink` 与 `uplink` 一样不作为终端位置，但 §二十一 的追加起点仍然必须是 `uplink`。trunk 上 MAC 数超过 5 或已标 `suspect_cascade`、又没有对上在册邻居时，只标「待确认级联」。access 和没写 `port link-type` 的口不建议 `user`。**没写 `port link-type` 却学到超过阈值的 MAC 时，提示「没配链路却学到 N 个 MAC：这根线该不该在」，仍然不选上联还是下联**（2026-10-26 加）。这一类原先在建议列上完全隐形——角色列只写「未确认」、链路列只写「未写明」，两条都不刺眼，而它恰恰是最该被人看一眼的：成因通常是老 trunk 口的配置被删掉了（口回到出厂 hybrid、网线没人拔），或者线换到了别的口而配置留在了原口。典型案例 `2797 GE0/0/23`：`link_type` 空、345 个 MAC、`admin=up/oper=up`，而同机的 `GE0/0/24` 有完整 trunk 配置（`allowed_vlans` 与 LLDP 对端逐字相同）却 `oper=down`——线挪了、配置没跟过去（见 `test/2026-10-26-port-shutdown/NOTES.md`）。这类口同样不进「标为用户」候选：不是怕被阻断（`suspect_cascade` 会挡），是别把级联疑点刷成噪音。端口角色页的端口表把 `admin_status` 与 `oper_status` **合成一列**显示（`shutdown` / `up` / `无链路` / `未采集`，2026-10-26 加）：只显示 `admin_status` 会漏掉「线还插着、口也没关、只是没人配过」这一类，而它正是上一句那种口的样子——`2797 GE0/0/23` 显示的就是 `up`。`last_poll_time` 为空时显示「未采集」：`set_port_role` 能在采集之前建行，那种行的 `admin_status` 是模型默认值 `up`，不区分就会把「没采过」画成「up」，运维照着假结论去关口。PacketFence 的 `uplink` 名单是「这些口不做准入」，Netdisco 把发现到对端设备的口标成 uplink 以免终端 MAC 记错端口；两边都不是「链路两端都朝上游」。这里人确认之后才写入。

### 5.2 动作分级与策略选择（V6-P1-3）

1. `alert`：仅告警（**上线默认，也是无策略命中时的动作**）
2. `shutdown`：关闭端口
3. `isolate_vlan`：划入隔离 VLAN（目标写在该策略的 `isolate_vlan_id`，缺省 3500）
   **★ 2026-11-19 恢复（P3）**：`checks.BLOCK_ACTIONS` 现为三值；策略接口重新接受
   `action='isolate_vlan'` 与目标 VLAN；**执行仍受 `ENFORCE_MODE` 约束**（`off` 只判定并记
   `enforce_held`，一条 SSH 都不开）。恢复依据：8 条固件证据重建并通过
   `test/2026-11-19-plan/check_isolate_evidence.py`（2026-11-20 在 `.27` 补齐第 9 条，§30.34）；`.26`（`V200R010C00SPC600`）
   2026-11-19 用**产品执行器**跑通「建 VLAN 3500 → 改 PVID → SNMP 读回 3500 → 链路 up →
   恢复 321 → 删 VLAN → running-config 哈希回基线」，证据在
   `test/2026-11-19-p3-isolate-26/`。下面「已退场」段落保留为历史记录，不再描述当前行为。

**`isolate_vlan` 曾于 2026-10-21 退场（历史记录；2026-11-19 已按本节恢复条件重新启用）**。
**理由有两条，都不是「它不好」**：

1. **它一台都执行不了**。`switch_ports.precheck_status` 全库 2469 行**全是 `unknown`**；唯一一次真机预检（111 / `GE0/0/1` / VLAN 321）判 `unknown / edge_unread`——远端反向边读不到，而 §5.5 第 2 条要求「每一跳查两端」，读不到就不许判 `pass`。**入册了 8 条固件白名单（71 台）也不等于会执行**，白名单只过「固件能力」这一关。
2. **它的可执行面与 `shutdown` 一样窄，只是不一样地窄**。退场前 `shutdown` 实测只覆盖 2 种固件（10 台），`isolate_vlan` 覆盖 8 种（71 台）——**但 `isolate_vlan` 的执行器在 `enforce_draft` 里被无条件降级成 `shutdown` 草稿**，所以它在 6 种新入册固件上**连降级下发都做不到**。

**执行顺序（已走完）**：**先扩 `shutdown` 实测（2 条 → 8 条，覆盖 71/77 台）→ 再删 `isolate_vlan`**。（**2026-10-27 .27 换机后再 +1 → 现 9 条，覆盖台数不变**，见 §5.6 第 2 条与 §15.9.2。）
**为什么不能先删**：删掉 `isolate_vlan` 本身**不扩大可阻断面**（删的那天它仍然是 0 台，而 `shutdown` 仍只有 10 台）；
先扩 `shutdown` 才是把覆盖面从 10 台变成 71 台的那一步。

**退场后的具体表现（历史记录；2026-11-19 已恢复，当前表现见本节开头）**：

- `checks.BLOCK_ACTIONS` = `("alert", "shutdown")`；策略接口收到 `action='isolate_vlan'` 或 `isolate_vlan_id` 一律 **`400 isolate_vlan_disabled`**，**不静默忽略**——静默忽略会让调用方以为隔离策略建成了。
- 界面动作下拉只剩「告警」与「关闭端口」。
- **引擎不认它**：库里手工插进来的历史 `isolate_vlan` 策略，判定层按 **`action_disabled` 跳过**（只写 `detection_events`，**一条命令都不发**），执行器收到 `action != 'shutdown'` 一律 `action_disabled` 拒绝。
  **为什么不是降级成 `shutdown`**：降级等于「温和的动作被悄悄换成断链路的动作」；而它是**停用**不是「不可用」——停用的动作连 `shutdown` 都不该顶替。
- 预检服务、预检端点、出口位图模块（`precheck_service` / `vlan_egress`）**代码已删**；`switch_ports` 的三列与 `block_policies.isolate_vlan_id` **保留但不再写入**（不做带数据的 `DROP`）。

**恢复条件**（写在这里，将来要恢复时照着做）：① `shutdown` 白名单覆盖 8 种固件并留档（**2026-10-21 已达成**；**2026-10-28 现 9 条 / 71 台**）；② 有人重新拍板「需要保留二层可达的温和阻断」；
③ 恢复的落点：固件白名单的串从 `test/2026-10-21-firmware-whitelist/results.json` 取
（2026-11-19 恢复时是 8 条；2026-11-20 追加 `.27` 后为 9 条）。
**⚠ 原表述「与 `SHUTDOWN_TESTED_FIRMWARES` 固件串完全相同」已失效（2026-10-27 起）**：
`shutdown` 侧当天多了 `V200R024C00SPC500`（.27 换机后的固件），而**隔离侧的实测证据只有当时那 8 条**——
**入册只能按 `results.json` 里跑过 C3 的那几条，不要按另一份清单抄**：
`V200R024C00SPC500` 直到 2026-11-20 在 `.27` 上补齐 `port default vlan` 证据后才进隔离清单（§30.34）。
预检设计与实测证据在 §5.5 与 §15.9.2。**§5.5、§5.6 第 2 条、§15.9.2 的留档不删**——删掉的是代码，不是证据。

**★ 恢复执行记录（2026-11-19，P3）**：三条前置已满足——① `shutdown` 9 条 / 71 台未变；
② 用户 2026-11-19 拍板恢复；③ 白名单按 `results.json` 入册（当时 **8 条**；**2026-11-20 追加 `.27` 后为 9 条**，`checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES`）。
2026-10-21 那份 `results.json` 只有 3 条有完整证据，本次先从 8 份 `c3_*.txt` 重建再校验；
**8 份证据与 8 条结果一一对应、无重复固件**，校验脚本退出码 0。
**2026-11-20 第 9 条（`V200R024C00SPC500`，3172 `.27`）是按本轮自己的 C3 证据入册的，不是抄
`SHUTDOWN_TESTED_FIRMWARES`**；该口现场 `mac_count=1`，是因为用户明确 `.27` 为纯测试机、
口上终端可断网才允许的例外，生产仍守 `mac_count=0`（§30.34 ①）。

`shutdown` **不下发保存命令**（不 `write memory` / 不 `save`）。设备重启后端口回到重启前的启动配置。会保存启动配置的只有 §二十一 里读回成功的那一跳，阻断任务不能复用。

**选择规则**（只看 `enabled = true`）：

1. 候选范围：`port`（`switch_id` + `port_ifindex` 都命中）优先于 `switch`（只命中交换机），再优先于 `global`。
2. 同一范围只允许一条启用中的策略。启用时写入 `scope_key`：`global`、`switch:{switch_id}` 或 `port:{switch_id}:{port_ifindex}`。禁用时把 `scope_key` 置为 NULL。该列唯一。达梦的 UNIQUE 必须允许多个 NULL，多条禁用策略才能共存；这一点由 §15.6 确认。两条启用中的同一范围在数据库层冲突并返回 `409`。不能只靠先 SELECT 再 INSERT（V6-P1-10）。
3. 没有候选：动作就是 `alert`，不投递 `enforce` 任务。
4. 只有动作不是 `alert`、且端口没有 `suspect_cascade` / `enforce_suppressed`、且本轮没有 `mac_flap` 时才入阻断队列。告警只写 `detection_events`。`skipped_protected`、`skipped_cascade`、`binding_violation` 也只写 `detection_events`，不写 `block_records`。
   **2026-10-21 新增三种跳过**（护栏细节见 §5.1）：`skipped_not_access`（trunk / hybrid / 带 trunk 放行集合的口）、`skipped_port_name_mismatch`（端口名与该台配置块名都不互认，`interface` 必报 `Wrong parameter`）、`skipped_quota`（超过单台单轮上限）。三者都只写 `detection_events`，**不写 `block_records`、不下发命令**；`skipped_quota` 与 `skipped_port_name_mismatch` 都下一轮重新判定，不是永久放弃。
   **护栏与上限都在策略选择之前判**：现场事实优先于策略配置；配额也是——同一条 `global` 策略在配额用完后对别的台仍然有效。
5. 同一 `switch_id` 与 `port_ifindex` 已有 `block_records.result = success` 且 `released = false`，并且采集仍看到阻断效果时，不再投递 `enforce`。`shutdown` 看 `admin_status` 仍是 down。解除成功并把 `released` 写成 true 之后，下一轮才允许再次下发。采集看到端口已经回到启动配置时，记录保持 `released = false`。从一致变成不一致的那一轮写 `detection_events`，`event_type = block_drift`。之后的轮次在再次下发成功前不重复写。下一轮允许再入队。下发前另写一份 `port_config_snapshots`。设备确认成功后，把这条记录的 `snapshot_id` 改到新快照，旧快照行保留。同一端口不另插第二条未释放成功记录。再下发仍然不保存。要停掉自动阻断，走解除接口或 `enforce_suppressed`。
   ★ **历史 `isolate_vlan` 记录**（`action_taken='isolate_vlan'`，退场前留下的）按「仍在阻断」处理——看不懂阻断效果时宁可多等一轮，也不要重复下发。
   **「只写一次漂移」与「下一轮再入队」的实现口径（2026-10-20 补）**：漂移事件的 `detail` 以 `snapshot_id=<id> ` 开头，同一快照只公告一次；判定层把「已公告」的端口集合当作输入，**下一轮对这些端口重新入队**，而不是继续报漂移。两条必须成对实现——只做去重会让端口永远不重投，只做重投会让同一漂移每轮刷一条告警。见 §5.6.1 第 4 条。
6. ★ **本条（隔离动作的固件白名单与降级规则）随 `isolate_vlan` 一起退场（2026-10-21）。** 退场前的规则是「固件未实测 → 降级为 `shutdown` 并显式留痕（`requested=isolate_vlan executed=shutdown reason=firmware_not_confirmed`）」。
   **现在的规则是「动作不在 `checks.BLOCK_ACTIONS` 里 → 跳过 + 留痕（`action_disabled`），一条命令都不发」**。
   **为什么改口径**：降级规则是为「这个动作**可用**但这台设备**不支持**」设计的；
   而退场后它是「这个动作**停用**」。停用的动作顶替成断链路的动作，正是 §5.2 第 6 条当年禁止的「静默替换」——
   只是方向反过来了。**留档见 §5.2 与 §15.9.2（设计依据与实测证据不删）。**

#### 5.2.1 逐台开启准入（2026-10-20 补写）

**准入没有全局开关。逐台开启，就是给那一台建一条 `scope_type='switch'` 的策略。** 本节第 1、2 条只说了"能选到哪一条策略"，没说"上线时应该怎么选"，这一小节补后者。

- **未建策略的交换机天然只告警。** 判定层找不到候选策略时直接给 `alert`（第 3 条）。所以"逐台开启"不是"把某台从关改成开"，而是"给某台加一条策略"；已开启与未开启的台可以长期共存，各自的动作、`max_consecutive_false`、隔离 VLAN 互不影响。
- **不要用 `switches.admission_exempt` 代替"还没开启"。** 它是整台排除（服务器区那类），语义是"这台即使端口是 `user` 也不下发"（§5.1）。拿它当准入开关会把"明确不做"与"正在观察"混成同一个状态，而两者的运维含义相反。
- **不允许为了"先跑起来"建一条非 `alert` 的 `global` 策略。** 它的作用范围是"所有没有自己 `switch` 策略的交换机"，一条就等于全网放开，逐台节奏立刻失效。需要全网统一口径时（例如一律 `alert`）才建 `global`。
- **升级动作应是"改这一条策略的 `action`"，不是"停用再新建"。** 停用会把 `scope_key` 置空（第 2 条），再建一条新的，审计上是两条互不相关的记录，"这台什么时候从告警转成阻断"就查不出来。更新动作时**不得同时改 `scope_type` / `switch_id` / `port_ifindex`**——那等于换了作用域，应当走停用 + 新建，并让 `scope_key` 的唯一约束继续挡住重复。**对应接口 `PUT /api/v1/policies/{id}`（2026-10-20 落地）只接受 `action` / `isolate_vlan_id` / `max_consecutive_false`；请求体里出现任何作用域字段或 `enabled` 一律 `400`**；没有任何变化时不写审计——审计回答"什么时候变的"，不是记每一次点击。
- **建策略与改动作都只写库**，不连设备、不下发命令。是否真的阻断，由执行端在下一轮判定时决定（§5.6）。
- **一台一台放开的顺序与判据**（每台各自统计，不看全网合计数）：
  1. 先确认这台采得到：`switches.is_active=1`、`mac_source` 不是 `unknown`、`last_collect_time` 在 `2 × P` 内（§4.5）；
  2. 再确认这台的口标全了：`role='user'` 是**人工确认过的**（新纳管端口默认 `unknown`，§5.1）；`suspect_cascade` 的口要么调 `mac_count_threshold`、要么改 `trusted`；**一键标记接口虽已支持按 `switch_id` 限定（2026-10-20），但它只按链路类型判断，不能代替逐口确认**——`access` 口上挂着小交换机、哑终端、打印机时，标成 `user` 就等于允许阻断它；
     **★「人工确认过」的可机检凭据（2026-10-22 定）**：该口**有逐口 `port.role` 审计**。机器批量标记（`mark_access_ports_user`，含 10-19 全网那次 1957 个与 10-20 事故那 161 个）**只写一条汇总审计、不写逐口审计**，所以「有没有逐口审计」恰好把「人工逐口确认」与「机器批量设置」分开。当前 2469 口的交叉表：
     | role | 人工确认 | 机器设置 | 合计 |
     |---|---|---|---|
     | **user** | **166** | **1888** | 2054 |
     | trusted | 254 | 0 | 254 |
     | uplink | 47 | 0 | 47 |
     | downlink | 47 | 0 | 47 |
     | management | 4 | 0 | 4 |
     | unknown | 0 | 63 | 63 |
     三条结论：① **除 `user` 与 `unknown` 外所有角色都已被人工逐口确认过**；② 那 63 个机器设置的 `unknown` 是**正确的**（59 trunk + 4 管理口，本就该被 `is_access_user_port` 排除）；③ **W3-2 要逐台确认的全集是那 1888 个 `user` 口，其中 634 个口上有终端（P1，最该先看）**。复核底稿 `test/2026-10-22-w3-2-role-confirm/` 的 `human_confirmed` 列就是这条要求的落地——逐台用 `POST /switches/{id}/port-roles` 确认后，该口下次导出即变 P3；
  3. 用 `action='alert'` 的策略跑够观察轮次，看 `detection_events` 里这台的 `unauthorized` / `mac_flap` / `skipped_protected` / `skipped_cascade` 各多少条；
  4. 观察期内 `skipped_protected` 仍占 `unauthorized` 的多数，说明角色没梳理完，**不升级**；`mac_flap` 频繁的台先不升级（抖动那一轮本来就禁止阻断，第 4 条）；
  5. 升级到 `isolate_vlan` 前另查固件（第 6 条）：不在已实测清单里就是 `shutdown`，**这一点必须写进变更单**，否则运维会以为做的是"保留二层可达的隔离"。
- **退回**：停用该策略（`enabled=false`、`scope_key=NULL`）→ 下一轮起这台回到 `alert`。**已经下发过的阻断不会因此自动撤销**，仍按 §5.6 从快照逐条回滚——两者是两件事，不要指望"停策略 = 端口复原"。
- **`max_consecutive_false` 是端口级刹车，不是逐台放开的替代品。** 它只在人工把 `block_records.is_false_positive` 标真之后才计数（§5.7），兜不住放开后的第一波误判。

白名单 `valid_to` 已过或 `status != active` 时，该 MAC 视为未授权，再走上面的策略。判定以当时联查白名单为准，不以 `device_ledger.is_authorized` 缓存为准。

#### 5.2.2 隔离口看护：白名单恢复与连续扫描升级（2026-11-19 P5）

隔离记录下发成功后，该端口进入**阶段 2**：每台成功的周期采集对本台全部未释放的
`isolate_vlan` 记录求值一次。**按端口聚合，不按 MAC 判**——同一个隔离口可能同时插着
白名单设备与未授权设备，按单条 MAC 会得出「恢复」与「关闭」同时成立。

判定顺序（`isolate_watch.evaluate`，纯函数）：

| 本轮该口看到的 MAC | 条件 | 动作 |
|---|---|---|
| 没有 | — | `keep`（`no_mac`，计数清零） |
| 有未授权 | `mac_count > 1` 或 `suspect_cascade` | `manual_wait`（**永不自动 shutdown**） |
| 有未授权 | 连续成功扫描 ≥ `escalate_after` | `escalate`（先过 `SHUTDOWN_TESTED_FIRMWARES`） |
| 有未授权 | 其余 | `keep`（保持隔离，告警照常） |
| 只有白名单 | `auto_restore=1` 且授权 VLAN 有效 | `restore`（`port default vlan <authorized_vlan>`） |
| 只有白名单 | 自动恢复未开 / 授权 VLAN 缺失或等于隔离目标 | `keep` |

**两个开关默认都关**：策略上的 `auto_restore` 与 `escalate_after`（最小 1）只能人工显式开启。
都没开时系统只告警/保持隔离，一条写命令都不发。`ENFORCE_MODE != apply` 时 `restore` /
`escalate` 只写 `isolate_restore_held` / `isolate_escalate_held`，**不连设备**。

**计数只认成功的周期轮**：`consecutive_scans` 由本轮 `persist_switch` 幂等栅栏通过之后才推进
（`commit_scans`）；取数失败/不可达/被跳过不调用本模块；同一 `last_poll_token` 重试不重复推进；
trap 探测（`probe=True`）不算一次扫描。没有 MAC 时计数清零。

**求值必须在结算之后**：`assemble_round` 的 `isolate_fn` 回调在 `run_round` 结算完成后调用，
这样 `suspect_cascade` 用的是本轮 `settled.cascade`、`mac_flap` 用的是本轮事件；
取数前那份端口快照只用来构造普通判定。

**四条额外的禁止条件**（与普通阻断同一批闸）：
- **护栏复用**：恢复与升级都要先过「只有 `role='user'` 的 access 口才可能被写」
  （§5.1）。端口行缺失、角色被改成 uplink/downlink、或已变成 trunk/hybrid →
  `manual_wait`（`skipped_protected` / `skipped_not_access`），不自动写。
- **本轮 `mac_flap` 涉及的 MAC 不恢复也不升级**（`reason=mac_flap`）——抖动那一轮禁止动作
  是 §5.2 第 4 条；计数照常 +1，因为设备确实还在口上。
- **单台单轮升级配额** = `MAX_BLOCKS_PER_SWITCH_PER_ROUND`（默认 5），超出记 `skipped_quota`、保持隔离、下一轮重判。
- **策略停用即关闭自动动作**：`auto_restore` / `escalate_after` 只在 `enabled=1` 的策略上生效。

**看护行按端口复用**：`isolate_watch` 的唯一键是 `(switch_id, port_ifindex)`。同口旧记录释放后
又来新记录时，**重新绑定旧行并清零**，不能按 `block_record_id` 去 INSERT——那会撞唯一约束、
让整个 poll 事务回滚。

**`manual_wait` 的判定顺序**：先看看护状态、再看记录动作。升级成功后记录已是 `shutdown`，
若先按动作过滤就会漏掉「人工 undo shutdown 后下一轮不许再自动动作」这条（§5.2.2 的抑制承诺）。

**恢复的目标是白名单授权 VLAN**（`whitelists.authorized_vlan`），不拿快照的 `original_vlan` 猜，
**也不接受界面手填 VLAN 立即恢复**（那是人工输入直接写设备，越过了判定链）；缺/错就补齐白名单字段，
下一轮自动恢复，或按 §5.6.2 的草稿人工改回。
**只判该 VLAN 在设备上存在**——业务 VLAN 有 SVI 网关、被上游 trunk 承载都是常态，
隔离预检那两条（`vlan_has_gateway` / `vlan_carried`）用在恢复上会把正常业务 VLAN 全部拒掉。
设备侧仍复用执行器的 `live_refusal_reason`（trunk/hybrid、voice VLAN 不下发）。
恢复成功后 `block_records.released=true`、看护态 `restored`；读回不一致或链路 down 记失败、
保持隔离，下一轮重试。

**升级 shutdown 保留隔离时的证据**：合并且**不覆盖 `original_vlan`**、`cmd_sent` **追加**，
`isolate_vlan_id` 保留；固件不在清单里转 `manual_wait`（`firmware_not_tested`），
**一条 SSH 都不开**。**升级也不许换 `snapshot_id`**：它必须继续指向隔离前那份原配置，
否则解除时拿「隔离态快照」（PVID 已是 3500）与恢复后的业务 VLAN 比，永远 `config_differs`
（2026-11-20 `.26` 真机抓到，见 §30.33）。升级成功后看护态 `manual_wait`，等人工处理；人工可调
`POST /api/v1/block-records/{id}/watch/reset` 复位成 `isolated`（只改看护状态，不解阻断）。

**两条路径不许同时动作**：被阶段 2 占用的端口在本轮 `plan_round` 里记
`held_by_isolate_watch` 跳过，普通策略不再投递；不在占用里的端口照常走 §5.2 第 5 条。

### 5.3 白名单绑定语义

| 白名单类型 | MAC 出现在绑定端口 | MAC 出现在其他端口 |
|---|---|---|
| `bind_type=global` | 放行 | 放行 |
| `bind_type=port` | 放行 | **放行但记 `binding_violation` 事件并告警，不阻断** |

设计取舍：绑定外**不阻断**。理由是便携设备跨工位接入是常态，绑定更多是资产管理诉求而非安全诉求；若绑定外即阻断，误伤率会高到无法运营。若后续确需强制绑定，应作为独立策略项并默认关闭。

#### 5.3.1 资产属性与「最近位置」的来源（2026-10-26）

白名单页补了四项资产属性，**它们只描述设备，不参与任何判定**——判定只看 `mac_address` + `status` + `valid_to`（§4.5、§5.1），所以填错型号不会导致误阻断，不填也不会导致漏阻断：

| 字段 | 与既有字段的区别 | 为什么必须分开 |
|---|---|---|
| `device_model`（型号） | 与 `device_type`（类型）不同 | 类型是 PC / 打印机这类**分类**，型号是 `S5735S-S48T4X-A` 这类**规格**。合成一列后，按类型统计必然被型号值污染 |
| `location`（位置） | 与 `department`（部门）不同 | 「属于研发部」和「放在 3F 东区 305」是两个独立事实，可以只知道一个 |
| `asset_code`（资产编码） | 无对应项 | 资产台账主键。**唯一性不在本库保证**：换机沿用编码是常态，加 `UNIQUE` 会在换机时先撞约束 |
| `remark`（备注） | 无对应项 | 「临时借用」「待报废」这类没有列能表达的事 |

**「所在交换机 IP / 端口」不在 `whitelists` 上存列。** 它是采集观测事实，真相是 `device_ledger.current_switch_id` / `current_port_name`，每轮采集刷新。在白名单上存一份副本会立刻与台账分叉——同 §5.1「端口下发的变更不回写 `switch_ports`」的单一真相思路。所以列表接口现查现拼 `LEFT JOIN`，并且**这两个字段不接受写入**。**终端 IP（`device_ledger.ip_address`，2026-10-26 加进列表）是同一类东西，同一处理**：现查不落列、只读、空值就是没采到。它额外带 `ip_source`（`snmp` = ARP 采自终端所在交换机；`l3_reverse` = 从别的三层交换机 ARP 反查，地址可能已漂走）与 `ip_observed_at` 两个凭据字段，**因为 IP 的可信度不是均质的**，看到对不上的地址时要能判断该不该信。

三个由此确定的规则：

1. **空白一律记 `NULL`，不记空串。** 空串是「人确认了这里没有」，`NULL` 是「没录」；手工入口只能表达「填了 / 没填」，所以请求里的空白串在服务层归一成 `NULL`（见 014 迁移脚本注释）。
2. **位置为空不补「未知」。** 台账没有行、或从没定位成功（`current_switch_id` 为空，即 §4.5 的 `mac_flap` 那类）时就是空——**空白是答案**。补一个「未知」会让运维以为系统知道但没显示。
3. **改这些字段不触发重新判定。** 它们不参与判定，保存后下一轮采集的行为完全不变；**唯一会改变判定结果的写口仍然只有 `/status`**。

编辑入口是 `PATCH /api/v1/whitelists/{mac}`（§8.7），**只改请求里出现的键**，且对 `mac_address` / `bind_type` / `bindings` / `status` / `source` / `approval_ticket_id` 和两个位置字段一律 `400`——**不静默忽略**（静默忽略会让调用方以为改成功了）。改 MAC 等于换一台设备，不是「编辑」；状态有专门入口，两处都能改会让审计里出现 `whitelist.update` 与 `whitelist.status` 两种动作，追溯时说不清「这次停用是谁改的」。**值没变不写审计**：反复保存同一个表单不该堆出一串空改动。

#### 5.3.2 授权 VLAN（2026-11-19，隔离 VLAN 改造 P1）

`whitelists.authorized_vlan` 是**静态授权属性**：它回答「这台设备被允许使用哪个 VLAN」，供隔离 VLAN 恢复时作为目标（§5.2 恢复后）。**它不是当前位置**，也不参与本期准入判定——`effective_authorized_macs()` 仍只看 MAC，P1 不改变任何现有判定结果。

| 列 | 语义 | 谁写 |
|---|---|---|
| `authorized_vlan` | 1–4094 的整数；`NULL` = 未授权，**不猜 1、不回退端口原 VLAN** | 人工 / 外部 API / 初始化 |
| `vlan_source` | `manual` / `observed` / `observed_stale` | 系统写，请求体出现即 `400` |
| `vlan_initialized_at` | 这条授权值**何时被写入** | 系统写；改备注/位置不刷新 |
| `vlan_observed_at` | 这个值来自**哪一刻的配置证据** | 系统写；取该台 `switches.last_backup_time` |

**当前位置 VLAN 不落白名单表。** 列表现查 `switch_ports.access_vlan`，并带 `current_vlan_known` / `current_vlan_stale` / `current_vlan_observed_at` 三个判据字段。`access_vlan` 只在配置备份刷新时由 `apply_link_fields()` 回写，没有列级时间戳，所以「这份值何时被设备证实」只能取该台 `last_backup_time`；超过 `WHITELIST_VLAN_FRESH_DAYS`（默认 7 天）标 `current_vlan_stale`，界面写「证据超龄」。**不把 `current_vlan` 当授权值**：当前值可能是一条漂移出来的脏数据，授权值必须是人确认过的。

> **2026-12-02：允许「按当前位置落库」，但它是一个显式动作，不是自动回填。** 白名单页的「授权 VLAN 初始化」弹窗里点「按当前位置落库」才写，写的是下面判据筛过的 `access_vlan`，并按证据新鲜度标 `observed` / `observed_stale`（保留 `vlan_observed_at` = 该台 `last_backup_time`，**不冒充实时**）。采集永远不会自己改授权值；`vlan_source='manual'` 的行任何入口都不覆盖。

初始化有两条入口，**判据与审计完全一致**（共用 `whitelist_vlan.apply_position()`）：

- **页面**（2026-12-02 加）：「准入 → 白名单」工具条「授权 VLAN 初始化」→ 预演弹窗 → 「按当前位置落库」。请求 `POST /api/v1/whitelists/vlan-init/apply`，body 必须 `confirm: true`（缺了 `400 vlan_init_confirm`），前端另有一次 `window.confirm`；`refresh_observed` 勾选框与预演**同参数**，勾选即重算计划（不重算会出现「弹窗写 3 条、落库写 12 条」）。落库后刷新列表并重拉预演。
- **CLI**：`python -m netpulse.whitelist_vlan`（**默认 dry-run**，`--confirm YES` 才写，`--refresh-observed` 才刷新非 `manual` 行）。

两侧都只记一条汇总 `whitelist.vlan_init`（detail 含七类计数、写入数、`refresh_observed`）；页面落库带当前用户名与 `ip_source`。同进程并发由一把非阻塞锁挡，第二次请求回 `409 authorized_vlan_init_running`——**不跨进程**：CLI 与页面同时跑最坏是重复写同值 + 多一条汇总审计，不会写出互相矛盾的授权值。

判据固定：

- **端口**：`role in ('user','unknown')` 且 `settlement.is_terminal_place` 为真，再显式排除 `trusted/phone/ap/management`、trunk/hybrid 与带 `allowed_vlans` 的口；聚合口按名字排除。**不要用「只排除 trunk/uplink/downlink」的窄谓词**——那会把管理口、话机口和聚合口放进授权集合。
- **证据**：以 `switches.last_backup_time` 为准。在线且 7 天内 → `observed`；离线或超龄 → `observed_stale`（保留已知值但不冒充实时）；从未有备份 → 不写。
- **NULL 不填充**：`access_vlan` 为空进「VLAN 未知」报告；没有台账/位置进「无台账」；非终端口与无证据分别计数。七类计数 + `already_set` 一起输出，**「没动」与「没数据」分开**。
- **人工值永不覆盖**：任何模式都跳过 `vlan_source='manual'`；无 `--refresh-observed` 时已有观测值也不重写。

API 契约：`authorized_vlan` 只接受 JSON 整数 1–4094 或 `null`（清空）；`0` / `4095` / 字符串 `"321"` / 布尔一律 `400 authorized_vlan`。人工设置时 `vlan_source='manual'`、`vlan_initialized_at=now`、`vlan_observed_at=NULL`；**只有数值真的变化才刷新 `vlan_initialized_at`**。外部 `POST /api/v1/external/whitelists` 的幂等指纹包含 `authorized_vlan`——同一票据换 VLAN 必须 `409 fingerprint`，不得重放旧响应。审计：人工记 `whitelist.update`（带 before/after 与 `vlan_source`），初始化记一条汇总 `whitelist.vlan_init`（带七类计数与写入数），不逐行刷审计页。

### 5.4 单端口多 MAC 保护（V5-P2-1 修订）

**作用域仅限 `role='user'` 的端口**。`uplink`/`downlink`/`trusted`/`phone`/`ap`/`unknown`/`management` 端口本就永不阻断，对其计算 `suspect_cascade` 无意义——V5 的示例（"话机端口设为 3"）是错的，因为话机端口早已不可阻断。

**V6 规则**：
1. 每轮结算时重算 `role='user'` 端口的 MAC 数。大于阈值（端口 `mac_count_threshold` 优先于全局 `PORT_MAC_THRESHOLD`，默认 5）则 `suspect_cascade = true`；**小于或等于阈值则清除为 false**。标记不是粘住的。
2. `suspect_cascade` 端口上的未授权 MAC **只告警、禁止自动阻断**，需人工确认；
3. 阈值覆盖示例：**办公区用户口设为 3**（允许话机+PC 共口），**服务器区用户口设为 1**。

### 5.5 隔离 VLAN 预检（V5-P1-4 修订）

> **2026-11-19 已随 `isolate_vlan` 恢复（P3）；本节设计重新生效。**
> **执行时以设备实时回显为准**：P3 不再依赖库里的 `precheck_status` 做闸门，
> 而是在下发前当场读 `display vlan <vid>` 与 `display ip interface brief`，
> 成功后才把该口 `precheck_status/precheck_time` 写成 `pass/now`。
> 下面 2026-10-21 的退场说明保留为历史。
>
> **2026-10-21 曾退场（代码已删，本节全文保留）。** `isolate_vlan` 退场（§5.2）：
> 预检服务 `precheck_service`、出口位图模块 `vlan_egress` 与预检端点**均已删除**；
> 三列 `switch_ports.precheck_status` / `precheck_time` / `isolate_vlan_id`
> **保留但不再写入**（库内现值 2469 行全是 `unknown`）。
> **本节保留全文的理由**：它是这条路线的**设计依据**，也是将来恢复时要用的东西；
> **删掉的是代码，不是证据**（实测留档在 §15.9.2 与 `test/2026-10-21-firmware-whitelist/`）。

**V5 的缺陷**：把"预检结论"塞进 `switch_ports.isolate_vlan_id`，一列三义——既可能是"预检通过且 VLAN=X"，也可能是"预检失败"，还可能是"从未预检"。无法区分状态，也无法判断结果是否过期。

**V6 拆为三列**：

| 列 | 含义 |
|---|---|
| `isolate_vlan_id` | **预检通过的 VLAN 号**（仅在 status='pass' 时有效） |
| `precheck_status` | `pass` / `fail` / `unknown`（默认） |
| `precheck_time` | 预检完成时间 |

**怎样才是 `pass`**（两条都要满足。第 2 条读不到、端口不是配好的 trunk、或固件位序没实测时，保持 `unknown`，不记 `fail`）：

1. 当场只读能在这台华为上看到策略指定的 VLAN。用 Q-BRIDGE-MIB 的 `dot1qVlanStaticName`，**但只对本次要判的那一个 VLAN 做定点 GET**（`dot1qVlanStaticName.<vid>`），**禁止 walk 整张 VLAN 表**。理由见下方「为什么不能 walk」。看不到就 `fail`，并说明要先在设备上建好该 VLAN。第一版不下发创建 VLAN 的命令。`switch_svis` 不能代替这次读取。

   > **为什么不能 walk 整张 VLAN 表（现场实测）**：S5720-52P-LI-AC 预建了 VLAN 1–4094，`dot1qVlanStaticName` 走一遍 **78.71 秒**，`dot1qVlanStaticEgressPort` **65–67 秒**，且 4094 行的 `dot1qVlanStaticName` **全部为空**。按 `PRECHECK_TTL = 1 小时` × 200 台算，per-host 锁的占用是 **200 × 70s ≈ 3.9 小时/小时**，不可接受。定点 GET 只读 1 个实例，**成本 < 1 秒**。
   >
   > 附带一个结论：**不能靠 `dot1qVlanStaticName` 是否为空来判断 VLAN 是否存在**——这台设备上「名字为空」和「VLAN 不存在」是同一种表现。判断依据只能是定点 GET 是否报 `noSuchInstance`。

   > **★ 2026-11-19 更正：这条判据在 `V200R010C00SPC600` 上不成立。** `test/2026-11-19-isolate-vlan-26/`
   > 的只读探针（`probe_vlan_oid.py`，`evidence/vlan_oid_probe.json`）实测：VLAN 3500 / 3999 在 CLI 上回
   > `Error: The VLAN does not exist.`，而 `dot1qVlanStaticName.<vid>` / `rowStatus.<vid>` / `egressPorts.<vid>`
   > 全部 `present`（`rowStatus=1`、egress 与 VLAN 1 逐字节相同）；`dot1qVlanCurrentEgressPorts` 同样按
   > `0.1 … 0.N` 连续列索引。只有越界索引（`0` / `5000`）才回 `noSuchInstance`。⇒ **这个固件的 Q-BRIDGE
   > 静态/current 表不能作为「VLAN 存在」的证据**（不存在的索引返回 VLAN 1 的那份数据，疑似 agent 默认行）。
   > **不要据此重定位序表**：300 / 321 这些真实 VLAN 的读数仍然正确，问题只在「不存在」这一侧。
   > 能力页的「当场核对」因此改走 SSH 只读 `display vlan <vid>`（§30.29）；本节的 4094 行 walk 耗时
   > 与位序结论不受影响。
2. 需要跨交换机到达时，最短上联都放行了这个 VLAN。远端终点是其他已纳管华为上、本次预检已经读到 `dot1qVlanStaticName` 且含该 VLAN 的交换机，不用 `switch_svis`。还有华为这次还没读完时，本条保持 `unknown`，不把未读当成没有。全部读完且没有任何远端含该 VLAN：上联集合为空，本条记 `pass`，只在本机隔离。空集合禁止猜一条 trunk，也禁止改 trunk（V6-P1-12）。存在远端终点时，只检查通往它的最短上联；等长的两条都要放行，更长的旁路不查。回到已经离开的交换机的边不延伸。没有简单路径，或跳数大于 `TRUNK_VLAN_MAX_HOPS = 8`，则 `fail`。这些边上的 `collected_at` 须在 60 分钟内，否则该边不能用。本机隔离不看邻居时间。
   「是否放行」与第 1 条同一次 SNMP 只读，不读 `switch_ports.allowed_vlans`，也不调用 §二十一。候选叶是 Q-BRIDGE-MIB 的 `dot1qVlanStaticEgressPorts`，同样**只对路径上那一个 VLAN 做定点 GET**（`dot1qVlanStaticEgressPorts.<vid>`），不 walk 整表。**2026-10-20 已落地并真机验收**：`backend/netpulse/vlan_egress.py` 的 `check_uplink_egress()` 给三态，每种 `unknown` 各带自己的 `reason`——`firmware_unmeasured` / `port_not_trunk` / `bridge_table_incomplete` / `port_not_bridge` / `port_ambiguous` / `egress_timeout` / `egress_error` / `egress_absent` / `egress_not_octets` / `name_timeout` / `name_error`。**不要把它们合并成一句「读不到」**：前几种要补实测，后面几种要查网络，处置完全不同。

   **★ 位序不是「按 RFC 解」就完事，而且同一个 entry 的两个叶不一样（2026-10-20 实测 12 种固件、每种逐口比过）。** 判据是三条来源交叉：`display vlan <vid>` 的 `UT:` / `TG:` 清单（设备自己的运行态答案）、两条位图、`dot1dBasePortIfIndex`（桥端口 ↔ ifIndex）。`PortList` 按 RFC 是「位 k = 桥端口 k+1」，下称偏移 **1**；偏移 **0** 是「位 k = 桥端口 k」。

   | 固件 | `dot1qVlanStaticEgressPorts` | `dot1qVlanStaticUntaggedPorts` |
   |---|---|---|
   | `V100R006C05`（319 / 820 / 822 三台都测） | **0** | 0 |
   | `V200R008C00SPC500` | **1** | 0 |
   | `V200R010C00SPC600` | **1** | 0 |
   | `V200R011C10SPC600` | **1** | 0 |
   | `V200R019C00SPC500` | 1 | 1 |
   | `V200R019C10SPC500` | 1 | 1 |
   | `V200R020C10SPC500` | 1 | 1 |
   | `V200R021C00SPC100` | 1 | 1 |
   | `V200R021C01SPC200` | 1 | 1 |
   | `V200R021C10SPC600` | 1 | 1 |
   | `V200R022C00SPC500` | 1 | 1 |
   | `V600R023C00SPC500` | 1 | 1 |

   **两个叶的偏移可以不同，不能互相推断。** 这一点已经踩过：先用 untagged 定位序（R006–R011 上是 0），再把同一个偏移套给 egress，于是上联口整体错一位——`111 / VLAN 195` 因此被判成 `fail`，而它实际放行。**「都是 `PortList` 就假设两者一致」是这次唯一真正危险的地方**：egress 错一位，等于把邻口的答案当成上联口的答案。

   **不要写成「按版本号大小判断」。** `V600R023` 是 VRP8、`V100R006` 是 VRP5，版本号大小不构成同一序列；**只认精确固件串**，未实测的固件一律 `unknown`（表在 `vlan_egress.EGRESS_OFFSET_BY_FIRMWARE`）。入册办法：跑 `test/2026-10-20-vlan-egress/verify_egress_offsets.py`，把 `display vlan` 与两种解码逐口对，`exact` 的那一列才是结论；**照抄别的固件不算入册**（`V200R011` 与 `V200R019` 就差这一位）。

   **不用换成 `dot1qVlanCurrentEgressPorts`。** 看到 egress 与 `display vlan` 不一致时，第一个怀疑会是「静态表 = 已保存配置，不是运行态」（MIB 原文确实写着 *"will be restored after the device is reset"*）。**这条怀疑已经排掉**：111 与 362 上把 Static 与 Current 两张表逐位比过，**完全相同**；差异只来自下面那条「未配端口」。换成 Current 反而要多读一个 `dot1qVlanTimeMark`、索引变成两维，收益为零。

   **★ 没配过 VLAN 的口会出现在每一个 VLAN 的 egress 里，所以只查配好的 trunk。** `display vlan 93` 在 111 上给 `UT:{13..16} TG:{8,52}`，egress 位图解出来还多 `17..47,49..51`；362 多 `49..52`、340 多 `21,22,24..27`——**逐台都恰好是 `link_type` 为空（出厂默认）的那些口**。后果只有一个：拿 egress 去问一个「没配过 VLAN 的口」放不放行某 VLAN，答案会是放行（假 `pass`）。所以本条要求该口的 `switch_ports.link_type = 'trunk'`，否则 `unknown / port_not_trunk`。预检路径上的边本来就该是配好的 trunk 上联，这条护栏不误伤正常路径。

   **★ `noSuchInstance` 要分两种，靠第 1 条那个叶区分。** egress 报 `absent` 时再定点 GET 一次 `dot1qVlanStaticName.<vid>`：name 也 `absent` = 这台没有这个 VLAN → `fail / vlan_absent`（与第 1 条结论一致，实测 2825 上 `allowed_vlans` 里写着 178 但设备根本没建）；name 有值（哪怕空串）= VLAN 在、是 egress 这一叶没实现 → `unknown / egress_absent`。**位图全 0 是确定的 `fail`**：设备明确说这个 VLAN 没有任何出口端口。

   **端口映射只用 `dot1dBasePortIfIndex`（本节 2026-10-20 订正，原写「优先用 `hwL2IfPortIfIndex`」）。** 理由有两条，都是实测：① 位图的索引就是 `dot1dBasePort`，语义上对得上的只有这张表；② `hwL2IfPortIfIndex` 在 2820 / 2825 / 3173 / 362 四台（4 种固件）上**返回 0 行**，把它当首选会让这四种固件全部走不到；而在有行的 7 台上，两张表的「端口号 → ifIndex」**逐条相同**，取它并不带来新信息。`dot1dBasePortIfIndex` walk 没走完（`completed=false`）时**不能用残表反查**——漏行会让「这个 ifIndex 找不到桥端口」与「它本就不是二层口」长得一样，直接 `unknown / bridge_table_incomplete`。

   **真机验收（2026-10-20）**：`check_live.py` 用产品函数问 3 台 3 种固件的上联口，7/7 与 CLI 的 `allowed_vlans` 一致（111 / `V200R010C00SPC600` 的 195 与 321 放行、4000 不放行；362 / `V200R021C00SPC100` 的 7 放行、3000 不存在；2825 / `V200R022C00SPC500` 的 192 放行、178 不存在）。样本与判据见 `test/2026-10-20-vlan-egress/`。

   本机隔离不读这一叶。

   **采集路径不碰 VLAN 表，写成硬约束。** §4.3 的周期采集**不读** `dot1qVlanTable` 的任何叶——VLAN 信息由接口侧（`dot1qPvid`、`dot1dBasePortIfIndex`）与 `switch_svis` 得出。这条不是为了省时间，是为了防止以后有人为了「补 VLAN 名称」把 4094 行的 walk 加回采集路径，从而把 `T_round` 拉高几十倍。§2.5 的 `T_p95` 与 §2.1 的 `T_round` 都**不含** VLAN 表耗时；`T_snmp` 因此也不含。

`PRECHECK_TTL = 1 小时`。`now - precheck_time > PRECHECK_TTL`，或 VLAN / 上联 allowed VLAN 刚被改过，都视为过期，必须重跑。过期期间 `precheck_status` 可以留着旧值，执行端认时间，不认过期的 `pass`。

**执行规则（2026-11-19 P3 起；取代 2026-10-21 的「任一不满足降级 `shutdown`」）**：

1. **判定层**：策略没有 1–4094 的目标 VLAN → `isolate_vlan_missing` 跳过，不投递；**不降级 `shutdown`**。
2. **执行器先判固件**：不在 `checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES` 的 9 条里 →
   `failed / firmware_not_tested`，**一条命令都不发**（不做 `shutdown` 顶替）。
3. **下发前三项实时只读预检**（全部当场读设备，不信库里的旧 `precheck_status`）：
   ① `display vlan <vid>` 不能是 `does not exist` → 否则 `vlan_absent`；
   ② `display ip interface brief` 不能有 `Vlanif<vid>` → 否则 `vlan_has_gateway`；
   ③ `display vlan <vid>` 的 **Ports 列**不能有 `TG:` → 否则 `vlan_carried`（只看该 VID 行，见 §15.9.2）。
   任一失败 → `failed`，**不下发、不写快照**。
4. **端口护栏再判一次**（`live_refusal_reason`，读设备原文）：只允许 `role='user'`、access、
   无 voice VLAN、非 trunk/hybrid/聚合口；`suspect_cascade` 在判定层已排除，配额同 §5.6。
5. **下发与判据**：快照先写 → `port default vlan <vid>` → 回显无 `Error` →
   读回 `access_vlan == vid` → `display interface brief` 该口 PHY/Protocol 不是 down。
   四条全过才算 `success`；成功记录写 `original_vlan`（下发前的 access VLAN）与 `isolate_vlan_id`。
6. **不 `save`**：重启后端口回到启动配置，这是最后一道兜底。
7. **历史教训保留**：**任何失败都不静默替换成 `shutdown`**——动作是策略给的，
   把「温和动作」悄悄换成「断链路动作」正是 §5.2 禁止的静默替换；
   失败就记 `failed` 并告警，由人决定下一步。

不把 trunk / hybrid 口改成 access 来凑隔离；预检只读，不得顺手改 trunk；
要追加 VLAN 只能走 §二十一，阻断路径不能调用它。

#### 5.5.1 预检服务的实现（2026-10-20 接线，**2026-10-21 随动作退场，代码已删**）

> ★ **代码已删**：`backend/netpulse/precheck_service.py`、`backend/netpulse/vlan_egress.py`
> 与预检端点都已移除（退场计划第 5 步）。下面这段保留的是**当时的设计与踩过的坑**，
> 将来要恢复这条路线时照着它写，**不要凭印象重写**。

代码在 `backend/netpulse/precheck_service.py`，端点 `POST /api/v1/switches/{id}/ports/{ifindex}/precheck`（body `{"vlan_id": N}`）。**只读设备，只写端口三列**（`precheck_status` / `precheck_time` / `isolate_vlan_id`），不下任何写命令、不改 trunk、不调 §二十一。分三层，是因为**异步层不能碰 ORM**：

| 层 | 同步 / 异步 | 干什么 |
|---|---|---|
| `load_context()` | 同步 | 装载库内事实：交换机、端口、候选远端、LLDP 邻接 |
| `evaluate()` | 异步 | 设备读取 + 路径 + 三态合成 |
| `persist()` | 同步 | 写三列 + 审计行（`audit_logs.action='port.precheck'`） |

**为什么异步层不碰 Session**：`Session.commit()` 会把实例 expire 掉，之后读列会发同步 SELECT，在事件循环里就是阻塞。凭证在 `load_context()` 阶段解好放内存，**不进返回值**。

**入口护栏（`400`，不写库）**：端口必须是 `role='user'`、`link_type='access'`、`voice_vlan` 为空；交换机必须在用且是华为；VLAN 号在 1–4094。给 trunk 口做隔离预检没有意义，写进去只会让后来人误读成「这个口可以隔离」。

**远端终点的范围是「全部在用华为」**，不是「拓扑上连通的那些」：远端终点是「其他已纳管华为上含该 VLAN 的交换机」，所以要对每台各做一次 `dot1qVlanStaticName.<vid>` 定点 GET（并发 8）。**不缩小范围的理由**：LLDP 缺失的交换机本来就不在连通集合里，把它算进「没有远端终点」就会得出假的 `pass`。宁可多读几台。

**「含该 VLAN」按 VLAN 号判定，不按名字。** 802.1Q 的 VLAN 号是全局的：两台设备上的同号 VLAN 就是同一个广播域。**现场绝大多数 VLAN 根本没有名字**（实测 111 的 93 / 195 / 321 三个 VLAN 的 `dot1qVlanStaticName` 全是空串），按名字匹配等于把预检永远卡在 `unknown`。`dot1qVlanStaticName` 在这里的用处是**存在性**（报 `noSuchInstance` 就是没有这个 VLAN），不是身份标识。

**单次 GET 的外层预算必须大于 `snmp_timeout × (1 + retries)`**：`get_instance` 的外层 `wait_for` 一旦先到，传输层的重试机会就没了。实测 2887 / 2888 报「单包超过 15.0s 未返回」——外层 15 秒比传输层的 8 秒 × 2 次还短，**第二次尝试根本没发生**。预检因此显式给 `timeout=30`（传输层仍是产品默认的 8 秒 / 1 次重试）。

**「读不到」一律 `unknown`**：远端有任何一台没读到（超时 / 报错 / 凭证不全），本条就是 `unknown / remote_unread`——§5.5 明写「还有华为这次还没读完时，本条保持 `unknown`，不把未读当成没有」：漏读一台就可能漏掉一个持有该 VLAN 的远端终点，于是「只在本机隔离」这个 `pass` 是假的。凭证不全（v3 却没填 auth/priv）的设备按「没读到」算，不带崩整轮。

**每一跳查两端**：路径 `A → B → C` 要过 A 朝 B 的口、B 朝 A 的口、B 朝 C 的口。**只查路径方向的本端口会漏掉「对端口不放行」这一半，而漏掉的后果是假通过**——终端被挪进一个上联其实不通的 VLAN，既没有三层也没有二层。任一端读不到就是 `unknown`，不是 `pass`。egress 位图按 VLAN 索引、与端口无关，所以**同一台设备只读一次**（桥端口表 walk 一次 + egress GET 一次）。

**LLDP 邻接按无向处理**（每条记录补一条反向边）：LLDP 是双向可见的，但我们只在**采集到的**那台设备上留了记录；不对称化就会系统性缺边（没采到 LLDP 的那台把整条边弄没了），于是最短路算不出来、把「其实有路」判成 `fail`。补出来的反向边没有本端口（那一侧没采集到），判定时给 `unknown`——**宁可 `unknown`，不假通过**。边的 `collected_at` 超过 60 分钟就不能用（沿用 §5.5 的新鲜度）。

**执行端不认库里那三列做闸门（2026-11-19 P3）**：`precheck_status` 可能是几天前的
`pass`，而设备上的 VLAN 已经被删掉。执行器在下发前**当场**读设备做三项检查
（VLAN 存在、无 Vlanif、Ports 列无 `TG:`，见本节上方执行规则）；成功后才把
`precheck_status/precheck_time/isolate_vlan_id` 写成 `pass/now/目标`。
**任何一项失败都记 `failed`，不降级 `shutdown`，也不留快照。**
`PRECHECK_TTL` 仍保留给能力页的**展示**（过期标出来），不参与执行闸门。

**仍未做**：跨进程 per-host 锁（§2.4）没有，预检与采集轮可能同时访问同一台设备。

**真机验收（2026-10-20，111 / `V200R010C00SPC600` / `GE0/0/1` / VLAN 321）**：`live_precheck.py` 走产品服务跑一遍（只读设备，写三列 + 审计行）。

| 步骤 | 结果 | 说明 |
|---|---|---|
| 扫 77 台在用华为的 `dot1qVlanStaticName.321` | 6.0–19.8 秒 | 并发 8；慢台拖尾 |
| LLDP 过期时（库里最后一次采集 03:47） | `fail / no_path_or_too_long` | **规则在起作用**：边超过 60 分钟就不能用（§5.5） |
| 刷新 111 / 3172 / 406 的 LLDP 后 | 路径 `[[111,3172],[111,406]]` | 两条等长最短路 |
| 逐跳判据 | `111→406` pass、`111→3172` pass、`3172→111` pass、`406→111` **unknown** | 前三条与 CLI 一致；最后一条是**对端没记录这条 LLDP 邻居**，反向边没有本端口 → `unknown`（**宁可 unknown 不假通过**） |

**两条被真机否掉的实现**：① 「远端终点按 VLAN 名字匹配」——现场 VLAN 大多没名字，这条会把预检永远卡在 `unknown`；② 沿用 `get_instance` 的默认外层 15 秒——比传输层两次尝试还短，重试根本没发生（见上面「单次 GET 的外层预算」）。**两条都是先写代码、后被现场数据否掉**，所以进 V7 的都是改过之后的版本。

**降级去向一览（2026-10-21 补）**——「准入到底 shutdown 优先还是 isolate_vlan 优先」的最短答案：

| 层级 | 动作分级 | `isolate_vlan` 不成立时降到哪 | 依据 |
|---|---|---|---|
| 动作分级 | `alert` → `isolate_vlan` → `shutdown` | —— | §5.2 第 1~3 条（`shutdown` 标注**最激进**） |
| 固件能力 | 策略动作是 `isolate_vlan`，但固件不在实测清单 | **`shutdown`** | §5.2 第 6 条、§5.6 第 2 条 |
| 库内预检（三列） | `precheck_status` 非 `pass` / 过期 / VLAN 与策略不一致 | **`shutdown`**（2026-10-21 人工拍板，原写 `alert`） | §5.5 执行规则 |
| 设备侧预检（两条） | 目标 VLAN 有三层网关 / 被 trunk 承载 | **`shutdown`** | §5.6 第 2 条 |
| 端口类型 | 不是 access / 带 voice VLAN / role 不是 `user` | **`shutdown`** | §5.1、§5.5 执行规则 |

**三处「不成立」都降到 `shutdown`、没有一处降到 `alert`**，理由见上面「执行规则」的第 ①~③ 条。
**但 `alert` 仍然是「没有策略」与「上不了阻断队列」时的默认动作**（§5.2 第 3、4 条）——
降级链是 `alert` → `isolate_vlan` → `shutdown`，**不是**「`alert` 与 `shutdown` 二选一」。

**§6.2 时序图里那句「shutdown 优先 SNMP set。isolate_vlan 走 CLI」**说的是**传输通道**的优先
（`shutdown` 能走 SNMP SET，`isolate_vlan` 只能走 Netmiko CLI），**不是动作优先级**。


### 5.6 配置快照与回滚（V6-P1-4）

1. `shutdown` 或 `isolate_vlan` 下发**前**，把该端口写入 `port_config_snapshots`：`link_type`、`access_vlan`、`native_vlan`、`allowed_vlans`（文本，不用数组）、`voice_vlan`、`admin_status`、`port_role`。
   **各字段的来源（2026-10-14 在 V200R022C00SPC500 上实测，见 §十五）**：
   - `link_type` / `access_vlan` / `native_vlan` / `allowed_vlans` / `voice_vlan` 取自 `display current-configuration interface <port>`。**未配置的字段在输出里根本不出现**，一律落 `NULL`，**不得填默认值**——快照的唯一用途是事后恢复，一个编造的值会把端口配到错误的 VLAN 上。
     - ★ **`admin_status` 必须取自同一份输出里有没有独立的 ` shutdown` 行**，**不得用 `display interface brief` 的 PHY 列代替**（2026-10-16 实测更正）。两者**不是同一个来源**：PHY 列是**运行态**，且 `down`（物理 down）与 `*down`（**管理性关闭**，带星号）是两回事。现场实例：`GE0/0/3` 的 PHY 是 `down`、配置里**没有** ` shutdown` 行，而 10-14 的快照脚本把 `admin_status` 记成了 `"down"`——**记的是物理状态，管理状态其实是 up**。误判方向恰好是安全的（恢复时多发一条 `undo shutdown`，不会把该关的口开着），但**照那个实现会把「物理 down」当成「管理 down」**。判定代码见 `backend/netpulse/cli_feedback.py::parse_port_config`，该正则要求 ` shutdown` **独立成行**（写成 `shutdown <port>` 是 `Unrecognized`，§15.9 第 5 条）。夹具 `backend/tests/fixtures/write_ops_cli.json` 里 `NULL0` 的接口视图**一条配置行都没有**，是最强样本：所有字段都必须是 `NULL`。
   - **`native_vlan` 在 trunk 未配置 PVID 时读不到**（VRP 默认 PVID 是 1，但不写进配置）。
   - `allowed_vlans` 存**原始文本**（如 `'177 241 321'`），实测就是这样读到的。
   - `admin_status` 取自 `display interface brief` 的 PHY 列，`*down` 表示管理性关闭，映射为 `down`。
   - **`port_role` 不是设备字段**，CLI 里不存在。它来自本产品台账 `switch_ports.role`，**由应用层从库里取**，与设备配置一起写进快照；否则恢复时不知道该把端口设回什么角色。
   - **`link_type` 要区分「显式 access」与「默认 access」**：默认 access 时配置里没有 `port link-type` 这一行。改过 link-type 再改回来，设备会留下一行**显式**配置，与原始状态不逐字节相同。见第 5 条的恢复规则。
2. 下发通道按动作分开，两条都不写启动配置：
   - `shutdown`：写凭证是 `snmp_write_community_encrypted`，或 SNMPv3 的 `snmp_v3_user` 加上已加密的 auth/priv。这些列有值时，用 PySNMP 把 `IF-MIB` 的 `ifAdminStatus` 设为 `down(2)`。这只改运行态。写凭证为空，或 SET 被拒绝，再经 Netmiko 下发 `shutdown`。禁止用 `snmp_community_encrypted` 做 SET。
     **Netmiko 侧的实测行为（2026-10-14，见 §十五）**：`send_config_set([f"interface {port}", "shutdown"])` **会自动 `system-view`**，不需要手工切视图；结束时 driver 自发 `return` 回到用户视图，**不要假设调用之后还停在某个视图里**。
     **判成败必须解析回显文本，不能只看有没有抛异常**——对不存在的端口，Netmiko **不抛异常**，而是 `interface GigabitEthernet0/0/99` 报 `Error: Wrong parameter found at '^' position.`，driver 仍停在 `system-view`，下一条 `shutdown` 再报 `Error: Unrecognized command found at '^' position.`。判据：回显含 `Error:` 或 `Wrong parameter` 即失败。
     **幂等有明确信号**：重复下发返回 `Info: Interface <port> has already been shutdown.`，且配置行数仍是 1、不产生冗余行。**首次与重复的回显不同**，可以用来区分「本次是重复投递」，但不能用它判定首次是否成功。
     **生效判据**：`display current-configuration interface <port>` 出现独立一行 ` shutdown`；`display interface brief` 的 PHY 列变 `*down`（星号 = administratively down）。
      **2026-10-17 已在第二个固件（V200R010C00SPC600 / S5720）上逐条复测，上述形态全部一致**，含幂等的 `Info: ... has already been shutdown.` 也是 `Info:` 级而非 `Error:`；本轮 `shutdown` 行落在 `description` 之后、`port link-type` 之前。证据与逐条对照见 §15.9.1。
      **★ 本轮新增：采集侧不必解析配置原文就能读到阻断效果**——实测 `ifAdminStatus`（`1.3.6.1.2.1.2.2.1.7`）在阻断期间为 `down(2)`、`undo shutdown` 后回到 `up(1)`，所以第 5 条 `block_effect` 可以直接由该列喂，不必为此多开一次 SSH。
      **⚠ 但它的判别力有限**：`ifAdminStatus=2` **只说明「这个口被管理性关闭了」，不说明是我们关闭的**。区分「我们造成的阻断」与「管理员手工 down 的」必须靠 `block_records` 里有没有该端口未释放的成功记录，**两者都要查，缺一个就会误判**。
      **★ `shutdown` 的固件白名单（2026-10-21 扩到 8 条，2026-10-27 再 +1 → 现 9 条）**：`checks.SHUTDOWN_TESTED_FIRMWARES` 现为 **9 条**，覆盖 **71/77 台**（2026-10-28 查库实测：入册 9 条 / 在册 `is_active` 77 台 / 13 种固件 / 已覆盖 71 台 / 入册但库里没有 0 条）。**原表述「与 `isolate_vlan` 的清单固件串完全相同」自 2026-10-27 起不再成立**——两份清单条数在 2026-11-20 又回到巧合相同的 9 条，但**入册理由仍不同**：`shutdown` 侧第 9 条是 10-27 换机后的断链路实测，隔离侧第 9 条是 2026-11-20 在 `.27` 上补齐的 `port default vlan` 实测（§30.34）。**两份清单不许互相抄**——判据是「这个动作在该固件上实测过」，不是「另一份清单有它」。**键仍是 `switches.firmware_version` 精确串**，每条都有「下发 → 读回 `*down` → `undo shutdown` → 读回 up → **哈希逐字节回基线**」的留档（§15.9.2 ⑤）。不在清单里的 4 种固件**一律 `firmware_not_tested`、一条命令都不发**。
      **★ 端口名必须能进接口视图，而「能进」的标准是配置原文里的块名（2026-10-21 实测定案，原表述已更正）**：
      `switch_ports.port_name` **必须是这台设备 `display current-configuration` 下那行 `interface X` 的写法**，
      **不是「全名」**——两台真机实测方向**正好相反**，取任一侧当标准都会把另一侧改坏：
      2815（`V200R021C10SPC600`）`interface GE0/0/18` 报 `Error: Wrong parameter found at '^' position.`，**它要全名**；
      407（`V600R023C00SPC500`）`interface GigabitEthernet1/0/1` 报**同样的错**，**它要短名**
      （实测 `GE1/0/1` 读回 9 行配置、全名报错，`display interface brief` 里那口就叫 `GE1/0/1`，库里也是这个）。
      **原表述「设备接口视图只认全名」是拿 2815 的经验外推的，2026-10-21 已更正**——
      按它把 407 的 24 个 `GE*` 口归一化成全名，会**把本来能用的名字改坏**。
      **名字一错的后果覆盖整条链**：快照（`display current-configuration interface`）、下发（`interface X`）、
      解除草稿，**一条命令都发不出去**。
      **★ 端口名自检（2026-10-21 落地，两道闸）**——防的是**窗口期**（人工登记、设备改名、备份过期），
      **不是正在发生的缺陷**：
      ① **判定层拦**（`enforce_plan._decide`）：拿该台 `config_backups` 最新一份的**块名集合**校验，
      `port_name` 与**所有块名都不互认**（`running_config.name_keys` 长短互认）才拦，
      `reason=skipped_port_name_mismatch`，**不投递、不连设备**。**缺备份 = 不校验**
      （`services.latest_config_block_names` 对没有备份的台直接不进返回值）——**漏拦截比多一次失败更糟**：
      名字真错时执行器会响亮失败（回显解析记 `result=failed`），而误拒是**本该阻断的口没被阻断**。
      判定层不碰库，块名由有 session 的这一层算好传进去（`collect_worker` → `assemble_round` → `plan_round(config_names=…)`）。
      ② **登记端口不改名**（`services.set_port_role` 只改 `role`）：`port_name` 的真相来源是 SNMP `ifName`、
      由采集轮询回写，与「端口下发的变更不回写 `switch_ports`」是同一条单一真相原则；
      **人工填的名字覆盖它，正是 2815 那次报错的成因**。该 ifIndex 还没采到时才用登记值建行，
      下一轮即被 `ifName` 覆盖；响应返回**库里的名字**与 `port_name_changed`，不让调用方以为自己填的值生效了。
      **全库体检（2026-10-21，零设备开销）**：拿 77 份 `config_backups` 的块名逐字比对全库
      **2469/2469 相等、0 个不一致**——`port_name` 当前没有问题，这两道闸是**防复发**。
      **为什么不做「下发前统一换成全名」**：`ifName` 与块名本就一致，**没有一个通用的「正确名字」可换**，
      硬换只会把 407 改坏（§1.6 已查：Netdisco 不用 CLI、PacketFence 的写操作只有 SNMP SET 与 RADIUS，
      **两者都不碰 CLI 接口名，没有可抄的做法**，本节自写）。
   - ★ `isolate_vlan`：**已随该动作退场（2026-10-21，退场计划第 5 步）**。
     下面这一段（命令形态、两条设备侧预检、固件白名单的入册条件、清单怎么维护）
     **全部是当时的实测结论，保留作为这条路线唯一的依据**；**代码已删**
     （`precheck_service` / `vlan_egress` / 预检端点 / 执行器的 isolate 分支）。
     经 Netmiko 下发 **`port default vlan <隔离VLAN-ID>`**（§九 已订正，原写的 `port access vlan` 是思科语法），
      效果对照 PacketFence 的 `_setVlan`（把 access VLAN 改成策略 VLAN），**借语义不拷源码（GPL-2.0）**。不使用它的 RADIUS CoA。
      只对 `link_type = access` 且没有 voice VLAN 的端口下发；trunk / hybrid 口拒绝，不先改成 access。**目标 VLAN 必须已存在**（第一版不创建 VLAN）。
     **✅ 2026-10-14 定案：走方向②——`isolate_vlan` 只在已实测固件上执行，其余固件一律降级为 `shutdown`（执行规则见 §5.2 第 6 条，预检顺序见 §5.5）。** 本固件（V200R022C00SPC500）上 `isolate-port vlan <id>` / `port isolate vlan <id>` / `isolate-port enable` **三条全部报 `Error: Wrong parameter`**，唯一被接受的是 **`port-isolate enable`**，落配置为 **`port-isolate enable group 1`**——那是**二层隔离组**，组内端口互相隔离，**不涉及 VLAN**，`port default vlan` 保持不变（已验证）。**也就是说本固件上没有与 `isolate_vlan` 对应的命令。**
      **→ 2026-10-17 第二个固件（V200R010C00SPC600 / S5720）独立确认同一结论**：
      用户视图 `display port-isolate ?` 只有 `group  Port isolate group`，`display isolate ?` 直接 `Unrecognized`。
      **但同时查清了一件事：这个动作其实不需要专用命令。**
      `isolate_vlan` 的语义就是 PacketFence `_setVlan` 那样「把端口的 access VLAN 改成策略 VLAN」，
      落到 VRP 上就是 **`port default vlan <id>`**（⚠ §九 原先写的 `port access vlan N` 是思科语法，实测 `Unrecognized`，已订正）。
      **该命令在 V200R010C00SPC600 上下发与恢复均已实测通过**，且**实测证明它保持链路 up**
      （`ifOper=1`、PHY `up`、配置里无 `shutdown`），**这正是它区别于 `shutdown` 的全部价值**——
      终端被挪进没有三层网关的 VLAN，失去三层连通性而二层仍在同一广播域。证据见 §15.9.2。
      > **2026-11-19 最小验证（`test/2026-11-19-isolate-vlan-26/`，`.26` / `V200R010C00SPC600` / `GE0/0/9`）**：
      > 新建本机 VLAN 3500（无 SVI、不在任何 trunk/hybrid 放行集合里）→ `port default vlan 3500` 后
      > **`ifAdmin=1 / ifOper=1` 保持 up**，私有 FDB 在 **VLAN 3500** 仍看到原 MAC；
      > 物理拔插产生 `trap_events` 215 `link_down` / 216 `link_up` 两条 **`accepted`**（ifIndex 13）；
      > `port default vlan 321` + `undo vlan 3500` 后 running-config 哈希**逐字节回基线**（全程未 `save`）。
      > **结论：隔离口的链路事件不会消失，可作为阶段 2「被阻断端口仍能看见接入设备」的形态。**
      > **2026-11-19 P3 已按 §5.2 恢复条件重新启用**：策略接口接受 `isolate_vlan` 与目标 VLAN，
      > 执行器按 8 条隔离白名单下发 `port default vlan`。同日真机又用**产品执行器**复跑一遍
      > （`test/2026-11-19-p3-isolate-26/`）：`execute` 返回 `success / tested_isolate`，
      > 回显命令两条，SNMP `dot1qPvid` 读回 3500，PHY `up`，恢复后哈希回基线。
      > **执行默认仍是 `ENFORCE_MODE=off`**——本动作「可用」不等于「自动下发」。
      **所以「本固件上没有对应命令」这句话要改读成「本固件上没有专用的隔离命令，但改 PVID 这条路径可用且已验证」**。
      **★ 因此清单的入册条件也必须跟着改**（见下面的「清单怎么维护」）：
      过去写成「找到隔离专用命令才入册」，而**华为 VRP 本来就没有这个命令**，
      按那个条件清单一永远填不满，`isolate_vlan` 就永远只能降级——**条件本身把路堵死了**。
      - **新的入册条件：该固件上 `port default vlan <id>` 的「下发 → 读回 → 恢复」三段都实测通过**，
        且实测中确认**链路保持 up**。这是可以逐条验收的行为，不是「文档说支持」。
      - 键仍是 `switches.firmware_version` 精确串，**不做前缀/通配**（理由见下）。
      - **只解 1 台，不是解一个族**：全网 12 种固件 77 台，一族一台就是 12 次实测。
      **★ 新增两条预检（缺了会做出比 `shutdown` 更糟的结果）**：
      1. **目标 VLAN 必须没有三层网关。** 有网关的话终端换过去照样能出网，**「隔离」是假的**。
         本轮实测的 177 已查实本机无 `Vlanif177`（SVI 只有 241 / 300）。检测手段：`display ip interface brief`，
         **只匹配 `^Vlanif<vlan-id>` 开头的行**——⚠ 子串匹配 IP 会误判（`192.127.177.251` 里就含 "177"）。
      2. **目标 VLAN 不能是被 trunk 承载的业务 VLAN。** ⚠ **反例就在本轮**：VLAN 177 的 FDB 是 0 条，
         看起来是「空 VLAN」，实际被 GE0/0/8（`.27` 接入口）与 GE0/0/52（上联）**两个 trunk 口 tagged 承载**，
         它当时为空只是因为 `.27` 自己没在下挂终端。**「当前没有 MAC」与「没有业务」是两回事**，
         所以判据不能只看成表 MAC 数，要看 `display vlan <id>` 的 **Ports 列有没有 TG: 口**。
         **⚠ 2026-11-19 `.26` 实测补一条实现陷阱：`TG:` 在表头图例里固定出现一次**
         （`U: Up; D: Down; TG: Tagged; UT: Untagged;`）。`vlan_carried_by_trunk` 若扫全文，
         **每一个 VLAN 都会被判成「被 trunk 承载」**——P3 首次真机执行就是这样，隔离命令
         一条都没发出去，`reason=vlan_carried`。正确口径：只取**首列精确等于 VID 的那一行**
         （加其缩进续行）的 Ports 列，第二张表的同号行没有 `TG:`、无影响。回归用例
         `test_enforce_exec.py::ParseTests::test_vlan_carried_ignores_header_legend`。
      **两条预检都不满足时，`isolate_vlan` 应降级为 `shutdown`**（并在 `action_taken` 里写明降级理由，禁止静默替换）。
     **为什么不选方向①（改用 `port-isolate enable group <n>`）**：① 那要把 `switch_ports.isolate_vlan_id` 的语义从「隔离 VLAN 号」改成「隔离组号」，一列两义，还与 `block_policies.action = 'isolate_vlan'` 的字面含义对不上，第 5 条的恢复算法也得按两种语义分叉；② **隔离组的隔离效果本身一条都没验过**——同组端口是否真的互相隔离、会不会连带隔离到上联、与 VLAN 表是否彻底无关。拿一个未验证的语义去替换一个已定义的语义，只会把一处未知换成两处未知。方向② 不动任何已有列的语义，而且与「只有 `role='user'` 才可阻断」的白名单护栏、§二十一「未确认固件不得 apply」是同一条保守口径。
     **清单怎么维护**（实现时落在 `checks.py` 的常量，与 `MAC_SOURCES` / `SSH_KEX_ALGORITHMS` 同处，**不建表**；一期无 `enforce`，不提前写成空转代码）：
     - **键是 `switches.firmware_version`，不是型号。** §4.3.1 已经证明同型号不同固件行为不同（S5735S-L 两台，一台走私有表一台走 CLI），按型号套结论会把一台的结果安到另一台上。
     - **清单初始为空。** 空清单的语义就是「全网都降级 `shutdown`」，这是有意的保守默认，不是待补的缺陷。
       **→ 2026-10-17 已入册一个（`V200R010C00SPC600`），见上面的新条件与 §15.9.2。**
        **→ 2026-11-20 第 9 条**：`V200R024C00SPC500`（3172 `.27`）在 `GE0/0/2` 上补齐
       `port default vlan 3500` 的 C3 证据（§30.34 ①），现共 **9 条**：
        `V100R006C05` / `V200R010C00SPC600` / `V200R019C10SPC500` / `V200R020C10SPC500` /
        `V200R021C00SPC100` / `V200R021C01SPC200` / `V200R021C10SPC600` / `V200R022C00SPC500` /
        `V200R024C00SPC500`。
        每条都有命令原文与回显留档（`test/2026-10-21-firmware-whitelist/`），逐台见 §15.9.2。
        **⚠ 两份清单不要互相抄**：`SHUTDOWN_TESTED_FIRMWARES` 也是 9 条，但**入册理由不同**
        （`shutdown` 那侧的 `V200R024C00SPC500` 是 10-27 换机后补的断链路实测）。隔离清单的每一条
        都必须有 `port default vlan` 的实测；`R024` 在第 9 条补齐之前不在隔离清单里。
        第 9 条现场 `mac_count=1` 是**用户授权的测试机例外**，不构成放宽生产条件。
     - **★ 入册 ≠ 隔离会被启用。** 白名单只过「固件能力」这一关；真正下发 `isolate_vlan`
       还要同时满足：§5.5 的预检三列 `pass` 且未过期且 VLAN 一致、本节第 2 条的两条设备侧预检、
       端口 `link_type = access`、无 voice VLAN、**目标 VLAN 无三层网关且不被 trunk 承载**。
       **2026-10-21 的实测里，预检几乎拿不到 `pass`**（远端有设备读不到、或 LLDP 路径缺失，
       见 §5.5.1 的真机验收），所以**当时这 8 条固件仍不会真的走隔离**——
       清单扩充解除的是「固件能力」这道闸，不是把隔离打开。
       2026-11-20 `.27` 是**唯一一台真的走通了隔离下发**的（§30.34），
       靠的是 policy 454 + `ENFORCE_MODE=apply` 刻意打开，不是默认行为。
     - **入册条件是实测**：要像 §十五 那样留下命令原文、回显与恢复路径，再把该固件串写进清单，并记 `CHANGELOG.md`。**官方文档说支持不算数**——V200R010 的 `ssh server key-exchange` 就是查不到实测才不敢写成结论的先例（§九）。
       **⚠ 2026-10-17 订正这个条件的措辞**：它一度写成「找到隔离专用命令才入册」。
       **华为 VRP 本来就没有这个命令**（两个固件上都没有），按那个条件清单一永远填不满、
       `isolate_vlan` 就永远只能降级——**条件本身把路堵死了**。
       现在是：**该固件上 `port default vlan <id>` 的「下发 → 读回 → 恢复」三段都实测通过，
       且实测确认链路保持 up。**（§15.9.2）
     - **仍然不在清单里的四种固件（2026-10-21 实测受阻，原因逐条见 §15.9.2）**：
       `V200R008C00SPC500`（全网只有 821 一台，它 7 个 up 的 access 口**全都挂着真实终端**）、
       `V200R011C10SPC600`（全网只有 2876 一台，2 个 up 的口各挂 1 个终端）、
       `V200R019C00SPC500`（851 / 853 / 881 三台，up 的口**全都挂着真实终端**）、
       `V600R023C00SPC500`（**YunShan OS / CE 系列，不是 VRP**，且设备上一个 access 口都没有——
       超出「第一版只适配华为 VRP」的范围，要单独立项）。
       **这四种的每个 up 口都动不得**（动了就是真的踢人），而 down 的口**测不出「链路保持 up」**——
       §5.6 第 2 条要求三段全过，缺一段就**不入册**。**「同型号 / 同族」不构成入册理由。**
       `port default vlan` 的下发与恢复**一次都没验过**。**「同型号 / 同族」不构成入册理由。**
     - **不做自动探测。** 判定能力要发**写**命令，不像读 MIB 那样无副作用；一旦发错，端口会留在半个状态。清单只由人工实测驱动。
     - 与 §二十一 apply 的固件确认共用同一份清单：**未确认的固件不得下发该动作**。
     同一实验还确认：**`undo port-isolate enable` 可干净恢复**。
   - 解除阻断走原通道：SNMP 把 `ifAdminStatus` 设回 `up(1)`，或按快照把 access VLAN 设回 `original_vlan`。
3. 设备确认成功后才插入 `block_records`，`result = success`，`released = false`，并带上 `snapshot_id` 与 `original_vlan`。该端口已有未释放成功记录时，不另插一行，按 §5.2 第 5 条把 `snapshot_id` 改到新快照。设备返回失败时也留一行审计，但 `result = failed` 且 `released = true`，不能被解除接口当成未释放阻断。纯告警、`skipped_*` 和 `block_drift` 不写 `block_records`。
   **★ 执行器已实现（2026-10-17，`backend/netpulse/enforce_exec.py`），顺序与三处判据如下**——
   **实现期又暴露了三条设计上没写明的约束**，都补在这里：

   1. **判据是两道，不是一道：回显 + 读回。** §15.9 第 2 条只要求「判回显」，
      而 §九 的订正证明了**回显完全不足以判成败**——命令不存在时设备回 `Unrecognized`，
      Netmiko 不抛异常，可那仍然是个错误。所以下发后再读一次 `display current-configuration interface`，
      **配置没变就判失败**（`readback_unchanged`）。只判回显会把「什么都没发生」记成成功。
   2. **固件清单判定必须在执行器里再判一遍。** `enforce_plan` 按 `ISOLATE_VLAN_CONFIRMED_FIRMWARES`
      判一次，执行器若不判，两个模块就可能对同一条决策给出不同结论，而执行器是最后一层。
      **第一版就是漏了这一层**，由单测逼出来。判定函数与 `enforce_plan` 同源，**不另抄一份集合**。
   3. **`isolate_vlan` 成功后还要判链路仍然 up**（`ifOper=1`、PHY `up`）。
      若改 PVID 的同时把链路弄 down 了，这个动作**退化成 `shutdown`**，必须判失败而不是记成功——
      否则数据库里会留下一条声称「做了隔离」而实际是「断了链路」的记录。

   **设备交互是可注入的**：`Channel` 协议 + `NetmikoChannel` 实现，
   所以整条链（含降级、预检不通过、回显失败、读回不一致）能在离线单测里跑完而不碰设备。
   `NetmikoChannel` 记着两条坑：**视图内必须用 `send_command_timing`**（`send_command` 等的是用户视图提示符，
   `system-view` 一发出去就变 `[sysname]`，等不到抛 `ReadTimeout`），
   **且不能用 `dev.enable()` 进 `system-view`**（账号已是 privilege level 15 时 Netmiko 认为已在特权态、直接返回而**并不发命令**）。
   **`dry_run` 是默认值**：不传落库回调就只算不写、只返回将要下发的内容与将要写的字段。
4. **单一真相原则**：下发给设备的变更**不回写** `switch_ports` 的配置列，一律由采集轮询回写。
5. 解除阻断必须指向一条 `result = success` 且 `released = false` 的 `block_records`。按它当前的 `snapshot_id` 恢复。没有这条记录就拒绝，返回 `409`。运行态已经等于该快照时，把记录标 `released = true`，不再下发恢复命令。运行态不同则按快照恢复，设备确认成功后才标 `released`。恢复失败则保持 `released = false`，在 `audit_logs.detail` 记下失败原因。这条记录仍可再次解除。
   **落地状态见 §5.6.2（2026-10-20，计划 3-3）**：读设备、比对、标记已接；**「按快照恢复」这一半还没做**，不一致时只给补偿草稿。
   **恢复必须逐字段比对后补偿，不能靠反向命令（2026-10-14 实测，见 §十五）**。三条已验证的坑：
   - **`link-type` 的切换不是可逆的文本操作。** 端口原本是默认 access（配置里没有 `port link-type` 这一行），改成 trunk 再改回 `port link-type access`，设备会留下一行**显式**配置，**与原始状态不逐字节相同**。要完全还原必须再发 **`undo port link-type`**。所以快照要记原始行、恢复时比对后决定是否补这一条，见第 1 条。
   - **`undo port trunk allow-pass vlan 177 241 321` 一次撤多个会 `ReadTimeout`**，必须**逐个 undo**，每条之间读回确认。
   - `port link-type trunk` 与 `port trunk allow-pass vlan` 都返回 `Info: This operation may take a few seconds. Please wait for a moment...done.`，**是耗时命令**，写入路径的 `read_timeout` 要留余量。

### 5.6.1 投递链路：从判定到设备（2026-10-20 落地，计划 3-2）

本节描述 §5.6 的执行侧**怎么被接起来**。顺序不可调换：

```
结算（MAC 一次） → 判定（护栏/策略/固件降级/漂移） → 旁路列回写 → 投递 → 快照 → 下发 → 回显+读回 → block_records
```

1. **三个模式，默认 `off`。** `ENFORCE_MODE` 取 `off` / `dry_run` / `apply`，认不出的值按 `off`。
   - `off`：判定照做，`enqueue` 记成 `enforce_held`（已判定、未投递），**一条 SSH 都不开**。
   - `dry_run`：读端口配置、返回「将下发什么」，**不写库、不发命令**。
   - `apply`：真正走 §5.6 的快照 → 下发 → 两道判据 → 写记录。
   **为什么模式和策略要分开**：建一条 `shutdown` 策略只是改了判定，默认不该顺带连设备。
   把「有策略」和「会写设备」绑在一起，运维改配置时就会失去一层确认。
2. **投递发生在 MAC 结算之后、旁路列回写之后。** 前者是硬约束（AGENTS.md），
   后者是因为 `block_effect` 要读本轮刚回写的 `ifAdminStatus`。
   **投递失败不影响本轮结算**：一台 SSH 连不上只记该台 `failed`，不把整轮 MAC 结果抹掉。
3. **`block_effect` 的数据来源**（§5.2 第 5 条）：
   - `shutdown` 看 `switch_ports.admin_status`（旁路列 `ifAdminStatus` 回写）。
   - `isolate_vlan` 看 `switch_ports.access_vlan` 是否仍是记录里的隔离 VLAN
     （目标 VLAN 从 `block_records.cmd_sent` 的 `port default vlan N` 取，**不用 `original_vlan` 反推**）。
   - **端口行缺失或列为空一律按「仍在阻断」**：缺省当没阻断会每轮重复下发。
   - 读的是**本轮取数之前**的端口快照，所以最多差一轮。`shutdown` 差一轮无害；
     **`isolate_vlan` 的 `access_vlan` 只在人工配置备份时刷新**，漂移发现会比 `shutdown` 慢——
     这是当前数据模型的限制，不是实现选择。
4. **漂移只公告一次，下一轮允许重投。** `block_drift` 事件的 `detail` 以
   `snapshot_id=<id> ` 开头，同一份快照只公告一次；判定层拿到「已公告」集合后，
   下一轮把同一端口重新入队（§5.2 第 5 条「下一轮允许再入队」）。
   **不做这个去重的后果是每轮都报漂移、永不重投**——端口被人手工带回启动配置后，
   系统只会一直告警，不会恢复阻断。
5. **同一端口只有一条未释放成功记录。** `persist("block_record")` 先查
   `result='success' AND released=false`，有就**原地更新**（`snapshot_id` 指向新快照、
   `created_at` 不动），没有才插入。旧快照行保留，解除时按最新快照恢复。
   `snapshot_id` 有外键，所以**快照必须先落库**——执行器的调用顺序保证了这一点。
6. **失败也留痕。** 连接失败、回显报错、读回不一致、隔离把链路弄 down 都写
   `result='failed'` 且 `released=true`（不进「待解除」列表）。
7. **队列。** `ENFORCE_DISPATCH=inline`（默认）在采集轮里直接执行；
   `celery` 把决策序列化后投 `enforce` 队列，由 `netpulse.enforce_round` 执行。
   **决策里不含凭证**，任务按 `switch_id` 从 `credential_profiles` 解密。
   `dry_run` 永远 inline：只读配置，没有再排一次队的理由。
   **默认 inline 是因为开发环境没有 Redis**；真正大批量阻断前应切 `celery`，
   否则 SSH 的几十秒会挂在采集轮里（§2.5 的 `ΣT` 不含这一项）。
8. **不下发保存命令。** 与本条相邻的 §5.6 第 2 条一致：`shutdown` / `isolate_vlan`
   都不 `save`，设备重启后端口必须自动恢复。
9. **设备侧复核（2026-10-21 新增）**。判定层的护栏读的是库里的 `link_type`（配置备份刷新，可能过期或为空），**执行器读的是当前设备原文**——`display current-configuration interface <port>` 已经在下发前读过一次，直接复用。两条判据：
   1. 配置里是 `port link-type trunk` / `hybrid`，或出现 `port trunk allow-pass vlan` → **拒绝下发**，`reason=port_not_access:*`；
   2. 配置里出现 `voice-vlan`（`undo voice-vlan` 这类撤销行不算）→ **拒绝下发**，`reason=voice_vlan_present`。
   **顺序在写快照之前**：拒绝了就不该留下「已经准备阻断」的快照痕迹。**库里的 `voice_vlan` 列恒为空，所以只能读原文**。
   **为什么两层都要判**：执行器是最后一层，它不判就等于没有闸门；而库里的 `link_type` 是**人工配置备份**刷的，可能几周没更新过。两者不一致时**以设备为准**。

**当前缺口（不要当成已解决）**：

- **跨进程 per-host 锁没有**。两个进程同时给同一端口下发时，「查一次再写」挡不住
  （`block_records` 无唯一约束）。多副本部署前必须先补 §2.4 的 Redis 锁。
- **只走 Netmiko，没有 SNMP SET。** §5.6 第 2 条写的「有写 community 时用 SNMP 设
  `ifAdminStatus`」在当前凭证模型下没有落点——`credential_profiles` 只存一份 community，
  没有「写 community」列。**不为了走 SNMP 而新增明文写凭证**；需要时另立设计。
- **`isolate_vlan` 的漂移发现依赖配置刷新**，见第 3 条。
- **★ 第一次整链没有任何人工触发（2026-11-02 13:55，试点台 3172 / `GigabitEthernet0/0/3`）。** 前面那两次闭环都靠脚本或界面「起一轮」点火；这次是 **beat 投的周期轮 → 判定 → 执行器下发 → 回显 + 读回 → 落库 → 解除**，全程没人点过 `POST /collect/round`。留档 `test/2026-11-02-admission-pilot-3172/NOTES.md`。
  - 证据链：`05:55:51Z` 同一时刻一对 `unauthorized` + `enforce_sent`（`action=shutdown snapshot_id=530 block_record_id=476`），`cmd_sent` 为 `interface GigabitEthernet0/0/3` + `shutdown`；**下一轮**（`06:15:48Z` 那轮的回写）读回 `admin_status=down / oper_status=down / mac_count=0`——**`admin=down` 才是「我们关的」，只有 `oper=down` 可能是链路自己掉的**，这一列区分了两种因果。对照口 `GE0/0/1`（白名单）全程 `up/up` 带着它那台机器，交换机自身 `online` 未失联；**全网当日新增阻断记录只有这一条**（策略 454 是 `scope=switch` 唯一启用项，其余 76 台落 `no_policy` → 只告警不下发）。
  - 解除走 §5.6.2 的两步：第一次点只拿到草稿（`interface GigabitEthernet0/0/3` + `undo shutdown`，`released=false`、`mark_released=false`），照草稿下发后**整份 running config 哈希 `a3cbaf2641c4f2a3 → 310fe78faa05a876`**，而 `310fe78f…` 正是 2026-10-27 那轮实测的**基线哈希**（两条独立通道互证）；第二次判定 `reason=config_match`、`released=true`。**全程未下发 `save`**。
  - **本次顺带抓到两条与准入直接相关的实测事实（都未修，待拍板）**：
    ① **轮次锁租约短于一轮**：`collect_shell.tick()` 用 `max(180, 2 × P)`（`P=150` → **300 秒**），而这台开发机实测轮长 **377~517.9 秒**（上界两次更正：本节初记 511 秒，19:1x 全量扫描到 id 4519 的 **517.9 秒**与 id 4632 的 **511.8 秒**），轮次锁又**没有续租**（per-host 锁有 `Renewer`，轮次锁没有）。采集连续跑之后，~~**最近 40 轮里 5 轮与上一轮重叠（13%，最大 111 秒）**~~ —— 这两个数是**只配对连续 id** 的严格下界；按统一口径（相邻**有效**轮配对）重算同一个 40 轮窗口是 **8 轮 / 最大 115.1 秒**。全量扫描的更正见下一条。后果就是 §2.5.2 要防的那件事：**两轮并行 → 同一轮数据被算两次 → `miss_rounds` 推进两次 → 在线终端被误判离线**；在 `apply` 下还多出「同一端口两轮都读到 `open_blocks` 为空」的重复投递窗口（`already_blocked` 只在库里已有未释放记录时才挡）。
      - **★ 2026-11-02 17:02 观测到锁易手（161 秒那一幕：真实，但既不是唯一一次，也不是上界）**：`16:57:56` 起的轮次跑了 **460.9 秒**（至 `17:05:37`），而 `17:02:56` 起的下一轮已开跑（**320.8 秒**，至 `17:08:17`），**重叠 `17:02:56 → 17:05:37`**。同刻在 Redis 上看到轮次锁 `netpulse:collect:round` 的 TTL **从 23 秒跳成 293 秒且 owner 变更**——**旧锁到期、新持有者抢到，而旧轮次还要 2 分钟才结束**。所以「租约短于轮长」不是理论风险，是**已经发生过的事**；三条候选修法见下（**①② 已于 2026-11-02 20:5x 落地，见本节末；③ 横幅文案仍待拍板**）。
      - **★★ 2026-11-02 19:1x 全量扫描的更正（覆盖上一条「上界 161 秒」与本节初记的「111 秒」）**：上一子条目当时是**人工挑对看**，只核对了 `16:50` 之后的几轮，因此把范围严重低估。按统一口径重跑（有效轮 = `settled=true` 且 `counts.failure!=77` 且 `duration_sec` 存在；重叠 = `next.started_at < prev.started_at + prev.duration_sec`；脚本 `test/2026-11-02-collect-stall-diagnosis/overlap_scan.py`）：
        **CST 12:24:59~16:42:56 的 40 个有效轮里重叠 19 次，最大 190.6 秒**（id 4604 起 16:37:56、跑 490.6 秒，与 id 4605 起 16:42:56 重叠）。三种配对口径都算了一遍——相邻有效轮 19 次 / 任一对 19 次 / 只在 id 连续时 10 次，**最大值都是 190.6 秒**，所以「一次 161 秒」在任何口径下都不成立；161 秒那对在**同一批数据里只排第 4**（前三是 182.6 / 170.5 / 161.9 秒）。峰值**同时在跑 = 2 轮**（三轮并行发生在 2026-10-30 14:22 那次停摆演练，id 1284/1285/1290，本节另有留档）。
        **而且重叠当场就吃掉设备，不是等到误判才发生**：与 4604 并行的 4605 记 `counts={'drop':27,'success':45,...}`，`reason=not_ready`（per-host 锁被上一轮占着）；最严重的一轮（id 4553）丢了 **39 台**、另有 14 台 `timeout`。
        **重叠随轮长单调变严重，是系统性现象**：40 轮窗口在 CST `11:29` 截点 0 次、`12:30` 3 次、`13:55` 8 次（115.1 秒）、`16:42` 19 次（190.6 秒）；到 `18:57` 截点回落到 15 次——同期轮长已从 400~517 秒降到 265~286 秒，**间隔全部落在 300 秒**，即被租约 TTL 量化。**所以 §11.1 那句「实际节奏由轮长决定」要补半句：也由 300 秒租约量化，与这条是同一个缺陷。**
        **上界取数口径**：租约若按「实测轮长上界」来定，本机当前应取 **518 秒**（517.9 上取整），不是 511，也不是 300。
      - **★★ 2026-11-03 01:04 验收结果（A/B/D 全过，C2 反向用例按推荐未做）**：维护窗口 UTC 15:16:06 停 beat → 等在跑的那轮（#4834）15:16:45 正常结算并自释锁 → 15:17:05 停 worker → 跑 161 条连达梦用例（全过，36.5 秒）→ 15:19:07/09 起 worker+beat。之后 **20 个有效轮（id #4861..#4916）重叠 0 次**（相邻 / 任一对 / 连续 id 三种配对口径都是 0），**峰值同时在跑 = 1**（改前对照是同一脚本对 CST 18:30 之后 27 轮报 **2 次 / 最大 16.8 秒**）。**B 也过**：75 次采样 TTL 最小/最大 **375 / 385 秒**，当时现算租约 385 秒、判据下界 365 秒；重启后头 4 分钟连采 21 次 TTL 稳在 **398→399**（租约 403 秒）——**旧写法这里会一路跌到 0**。**D**：`round_lock_degraded` / `round_lock_renew_failed` / `enforce_held_round_lock` 三个信号在 20 轮里全为 0（缺省不写，形状与 `lock_degraded` 一致）。
    ② **`collect_stale` 用的是默认 60 秒而不是配置的 `P`**：`collect_worker.py` 调 `stale_collect_events(session, switch_ids, moment)` **没传 `period_sec`**，于是落到 `collect_health.DEFAULT_PERIOD_SEC = 60`，判据变成 `2×60=120` 秒，事件文案也印成「超过 2×P（**P=60s**）」。`stale_collect_events` 全仓**只有这一个调用点**——其余消费 `2×P` 判据的地方走的是 `freshness()` / `is_collect_stale()`（`status_service` 两处、`alert_digest`、`httpapi /collect/freshness`、`port_panel_service`），**它们本来就都显式传了 `P`**，所以只有事件这一条吃默认值。**轮长 400 秒时这等于每小时给几乎每台记一条「采集过期」**（实测 6 小时 385 条 ≈ 64 条/小时，对 77 台），§26.4 的「每台每小时最多一条」把量压住了，但**把正常的长轮次报成了故障**——试点期间这会把「我的端口为什么被关」和「采集是不是坏了」两件事搅在一起。
      ~~**修法都是一行级**（①租约取 `max(180, 2×P, 实测轮长上界)`——本机当前那个上界是 **518 秒**（517.9 上取整，见上），即 `max(180, 300, 518)`；或给轮次锁上续租；②那个调用点补 `period_sec=configured_period()`），**拍板前不动代码**。~~
      **★ 2026-11-02 20:5x 已按 ①+② 落地（用户指示「按推荐的方法改」，两项一起做了）**：方案与自审记录在 `test/2026-11-02-roundlock-fix/PLAN.md`；
      ① 租约**现算**而不是写死 518（`collect_health.round_lease_sec()`，判据见 §2.5.2），**并且续租也一起做了**——两者不是二选一：现算只盖住「历史最长轮」，而「未来的轮比历史最长轮还长」必须有续租兜；
      ② 那处补的是 `period_sec=period_sec`（**复用同函数里已有的局部变量**，不再调一次 `configured_period()`——一轮四百多秒，中途有人改 `P` 会让本轮的滚动与事件各用一个数）。
      **线上生效证据（2026-11-03 01:04 查到，判据是事件文案而不是条数）**：`collect_stale` 的 `detail` 在 UTC 10~15 时印的是「超过 2×P（**P=60s**）」，UTC 16 时那一批开始印「**P=150s**」——**这是新代码真的在跑的唯一硬判据**。**条数没降**（仍是 77 条/小时），原因不是「两把尺子」还在，而是**轮间隔实测就是 300 秒 = `2×P`**，每台设备在任何检查时刻的 `age` 都压在线上（见 §11.1 那条实测）。⚠ **两个差点读错的坑记在这里**：① 我原预测「生效后只剩 17 台不可达设备各一条/小时」，那是假设间隔 ≈ 250 秒——**错的是我的预测不是数据**；② UTC 17:00 那个小时桶当时是 **0 条**，看着像「降下来了」，其实那一桶**只覆盖到 17:02，是个不完整桶**——**按小时计数当证据前必须先确认桶是完整的**，否则会把「刚开始」读成「已归零」。**验收状态要分清**：单测 699 条全绿（含正反用例，`tests/test_round_lease.py` + `RoundLeaseTests` / `RoundLockWiringTests`）、真 Redis 上核过续租脚本四条语义（自己的 owner 能把 TTL 从 20 拉回 300、**错 owner 返回 0 且不改 TTL**、易手后 release 删不掉别人的 key）；**但「重叠归零」这条要在服务重启后跑 ≥20 个有效轮才算验完**，脚本 `test/2026-11-02-roundlock-fix/verify_live.py`（只读，A/B/C/D 四条判据自带说明）。重启前的改前基线：CST 18:30 之后 27 轮里仍有 **2 次重叠、最大 16.8 秒**。
- ~~**真机 `dry_run` 还没跑**~~ **→ 2026-10-21 已跑通两次真机闭环**（见下面「真机闭环演练」）。
  **第一次差一步**（用的是合成事件，演练口是空的）；**第二次用真机上真实存在的未授权 MAC 补上了这一步**——
  `unauthorized` 事件由采集自己算出，`enforce_sent` 由采集轮触发，**「采集驱动的闭环」已验证**。

#### 真机闭环演练（2026-10-21，退场计划 `test/2026-10-21-shutdown-first/`）

在 **319 / `Ethernet0/0/1`（ifIndex 5，空的 up access 口）**上走完产品自己的阻断链，
脚本 `test/2026-10-21-shutdown-first/trial_block_chain.py`，留档 `trial_results.json`。
**11 步全过**：

| 步 | 动作 | 结果 |
|---|---|---|
| 1 | `POST /api/v1/policies` 建 `port` 级 `shutdown` 策略 | `scope_key=port:319:5` |
| 2 | 判定层（真实策略 + 真实端口状态 + **合成** `unauthorized` 事件） | `kind=enqueue requested=shutdown` |
| 3 | `dry_run` 投递 | **将下发** `('interface Ethernet0/0/1', 'shutdown')`；**`block_records` 行数不变**（2 → 2） |
| 4 | `apply` 投递 | `result=success reason=tested_shutdown`（**设备已确认**） |
| 5 | 落库校验 | `block_records` 1 行（`result=success`、`action_taken=shutdown`、`released=false`）+ `port_config_snapshots` 1 行（`link_type=access`、`admin_status=up`） |
| 6 | 设备侧复核 | 配置里出现独立一行 ` shutdown`；**running-config 哈希已变** |
| 7 | `POST /api/v1/block-records/{id}/release`（第一次） | `mark_released=false`、`released=false`、**`sendable=true`**、`reason=config_differs`，**给出草稿** `interface Ethernet0/0/1` + `undo shutdown` |
| 8 | 照草稿下发 | 端口复原 |
| 9 | 解除接口（第二次） | **`mark_released=true`、`released=true`**、`reason=config_match` |
| 10 | 设备侧复核 | 配置里没有 ` shutdown` 行；**哈希逐字节回基线**；SNMP `ifAdmin=1`、`ifOper=1` |
| 11 | `POST /api/v1/policies/{id}/disable` | 策略停用（`scope_key` 置 NULL）——**留着 enabled 的 `shutdown` 策略，下一轮就可能再关这个口** |

**这次演练确认的三件事**：

1. **`dry_run` 真的只读**：读设备配置、返回「将下发什么」，**不写库、不发命令**。
2. **解除接口不会替人下发恢复命令**（§5.6.2 的设计）：第一次点它给出**草稿**（`sendable=true`
   说明这条命令在已实测固件上可以照抄下发），人执行之后再点一次，配置一致才 `released=true`。
   **「`released=true`」的前提是「设备上的配置已经与快照一致」**——不是「点一下就复原了」。
3. **端口名必须能进接口视图，但「能进」的标准是该台配置原文里的块名，不是「全名」**：319 上全名 `Ethernet0/0/1` 一次通过、短名会报 `Wrong parameter`（§15.9.2 ⑤）——**那是 319 这一台的事实**。407（`V600R023C00SPC500`）正好相反：短名 `GE1/0/1` 读回 9 行配置，全名报同样的错。判据与两道闸见 §5.6 第 2 条「端口名自检」。

**演练的边界（不要夸大）**：判定层之前那一步——「采集发现了一个未授权 MAC」——是合成的。
**采集驱动的闭环仍未验证**，差的就是发现那一步；而且现在的采集轮在 `ENFORCE_MODE=off`
下只判定不投递，**真要靠采集触发阻断，必须先有一台口上真的有未授权 MAC 的设备**。

##### 第二次：采集驱动的闭环（2026-10-21，用真机上真实存在的未授权 MAC）

上一次的缺口就是「发现那一步」。2026-10-21 用**真机上真实存在、白名单里没有**的 MAC 补上了：

| 项 | 值 |
|---|---|
| 设备 | 111（`192.127.241.26` / S5720-52P-LI-AC / V200R010C00SPC600） |
| 端口 | `GigabitEthernet0/0/9`（ifIndex 13，`role='user'`、`link_type='access'`、无 voice VLAN、`mac_count=1`） |
| MAC | `24:97:ed:1b:d3:29`（台账 `is_authorized=False`，**不在白名单**） |
| 策略 | `port` 级 `shutdown`（`scope_key=port:111:13`） |

**同一轮采集在四种模式下各走一遍，事件类型一级一级变**（这是判定层与执行器的分界线）：

| 模式 | 事件 | 含义 |
|---|---|---|
| 无策略 | `no_policy` | 没有规则，只告警 |
| `off` | `enforce_held` | 判定完成、**未投递**（**一条 SSH 都没开**） |
| `dry_run` | `enforce_dry_run` | 读设备配置、返回「将下发什么」，**不写库、不发命令** |
| `apply` | **`enforce_sent`** | 真下发、设备确认、落库（`detail` 写 `action=shutdown snapshot_id=119 block_record_id=81`） |
| `dry_run` / `apply` | **`enforce_skipped`** | **因为 per-host 锁被占着、或续租失败而没下发**（2026-10-22，W2-2）。`reason` 取 `host_lock_busy` / `host_lock_renew_failed`。**这是正常结果，但必须留痕**——否则运维看到「这轮没拦」时没有地方能查。**不写 `block_records`**（没有下发就没有记录） |

**`apply` 这一轮的完整证据**：

- 设备侧：配置里出现独立一行 ` shutdown`、**running-config 哈希已变**、SNMP `ifAdmin=2` / `ifOper=2`（**那台设备真的断了约 3 分 40 秒**）；
- 库内：`block_records` 一行（`result=success`、`action=shutdown`、`cmd='interface GigabitEthernet0/0/9\nshutdown'`、`released=false`）+ `port_config_snapshots` 一行（`link_type=access`、`access_vlan=321`、`admin_status=up`）；
- 解除：第一次点解除接口 → `mark_released=false`、`sendable=true`、给出草稿 `interface GigabitEthernet0/0/9` + `undo shutdown`；照草稿下发后再点一次 → **`mark_released=true`、`released=true`**（`reason=config_match`）；
- 复原：配置里没有 ` shutdown` 行、**哈希逐字节回基线**、SNMP 回到 `ifAdmin=1` / `ifOper=1`、台账仍 `online` 且 `miss_rounds=0`（**没被误判成离线**）；
- 审计链：`policy.create` → `collect.manual` → `block.release`（`config_differs`）→ `block.release`（`config_match`、`applied=true`）→ `policy.disable`。

**结论：采集 → 结算 → 判定 → 投递 → 下发 → 读回 → 落库 → 解除 → 复原，整条链在真机上闭环了。**
脚本 `test/2026-10-21-shutdown-first/trial_collect_driven.py`，留档 `trial_collect_results.json`。

### 5.6.2 解除阻断：原文只来自设备（2026-10-20 落地，计划 3-3）

§5.6 第 5 条的目标形态分两半：**读现状并判定**、**按快照恢复**。本版只做完前半。

**为什么调用方给的配置原文不能要**（缺口 B2）。2026-10-20 之前
`POST /api/v1/block-records/{id}/release` 收请求体里的 `current_config`，拿它跟快照比。
调用方传什么就比对什么——等于让调用方自己宣布「端口已经恢复了」。走通的结果是
`released=true` 进了库、设备上的 `shutdown` 还在，运维看库里那一行以为人已经放回来了。
现在原文只有一个来源：`display current-configuration interface <port>`，
与阻断前拍快照读的是同一条命令。请求体里再带 `current_config` 直接 `400`。

| `ENFORCE_MODE` | 解除阻断时的行为 |
|---|---|
| `off`（默认） | `409 enforce_off`，**不连设备**。与「`off` 一条 SSH 都不开」一致 |
| `dry_run` | 读设备、给出判定与补偿草稿，**不改记录**（`released=false`） |
| `apply` | 读设备，**配置与快照一致**才标 `released=true`，并写 `released_by` / `released_at` |

三个布尔不许混用：`mark_released` 是「配置已一致」（`dry_run` 下就是「会释放」），
`released` 是「这次真改了库」，`sendable` 是「不一致时给的补偿命令能否照抄下发」。
**把 `mark_released` 读成「已释放」是这条链上最容易犯的错**——`dry_run` 里它就是 `true`，
而库一行都没动。

判据上的两处订正，都是实现里真出过的偏差：

- **`admin_status` 按布尔比，不按字符串比。** 写快照的两个地方对「未 shutdown」给的值不同：
  `snapshots.snapshot_from_cli` 给 `None`、`enforce_exec.build_snapshot` 给 `'up'`。
  原判据拿 `'up'` 去比 `None`，于是**阻断路径写出的快照永远判不相等**——一致也释放不了，
  而 `block_records` 只可能来自阻断路径（快照也只会由它写）。
- **`native_vlan` 相同不拦释放。** 原实现只要快照里有 PVID 就一律 `untested('native_vlan')`，
  于是全网配了 PVID 的端口永远解除不了。两边都拿得到这一列（1-2 已解析），比得上；
  不相同时仍 `untested`——`port trunk pvid vlan` 的**下发**没有实测。

**空原文按读失败处理**，不按「配置全是默认值」。读回空串可能是分页、超时或权限问题，
拿它比对会把「没读到」当成「已经很干净」而直接释放，正好是最坏的方向。

**设备读不到不抛 5xx**：返回 `released=false` + `reason`，并写一条
`audit_logs.action='block.release'`，`detail` 带失败原因（§5.6 第 5 条要求「失败保持未释放并记原因」）。
抛异常会让整个事务回滚，审计行跟着没了——丢掉的正好是该留的证据。
**不是华为 / 已停用的交换机仍然 `409`**，不折成 `device_unreachable`：那会让运维去查网络，
而问题是这台设备不该被写。

**隔离记录的解除（2026-11-19 P3）**：补偿命令是 `port default vlan <authorized_vlan>`，
目标取**白名单该 MAC 的授权 VLAN**（§5.3.2），**不拿快照的 `original_vlan` 反推**——
它只说明阻断前在哪个 VLAN，不代表当前允许的 VLAN。没有授权 VLAN、
或授权 VLAN 恰好等于隔离目标时，草稿 `sendable=false`（照抄等于没恢复）。
`port default vlan` 目前只有隔离白名单 9 条固件有「下发 → 读回 → 恢复」实测
（2026-11-19 为 8 条，2026-11-20 补 `.27` 的 R024，§30.34），
所以**仍不自动下发**；第一次解除返回「不一致」与草稿，人照草稿下发后再点一次，
配置与快照一致才 `released=true`。

**仍未做**：

- **不一致时自动下发恢复命令。** 要把补偿命令的实测扩到全部固件、并过与阻断同款
  「回显 + 读回 + 链路」判据之后再做。
- 外部 `POST /external/ports/unblock`（§8.3）仍未开。
- 跨进程锁与 §5.6.1 同款：两个进程同时解除同一端口挡不住。

### 5.7 误判保护

人工把 `block_records.is_false_positive` 标为真之后，按 `(policy_id, switch_id, port_ifindex)` 统计**连续**误判次数。中间若有一条 `result = success` 且未被标误判的记录，计数清零。达到 `max_consecutive_false`（默认 3）时，把该端口的 `enforce_suppressed` 置为 true 并告警，**不修改**策略行的 `action`。global 策略没有「只对一个端口改动作」的列，改原策略会波及所有端口（V6-P1-10）。该口此后只告警，直到人工清除 `enforce_suppressed`。已经下发的阻断仍按 §5.6 从对应快照回滚。

---

## 六、 核心时序图

### 6.1 检测链路（三通道 + 采集健康度分离）

```mermaid
sequenceDiagram
    autonumber
    participant SW as 交换机
    participant TL as Trap Listener
    participant MQ as Redis 队列
    participant SCH as SSH 调度器
    participant ENG as 检测引擎
    participant DB as 数据库

    Note over SW,TL: 通道一：Trap 不结算 miss_rounds，也不推迟周期轮询
    SW->>TL: UDP linkUp(ifIndex)
    TL->>TL: 同事件类型 10s 去抖。距上次 MAC 采集不足 60s 则丢弃。uplink 丢弃
    TL->>MQ: 仅在需要时投递 collect_task

    Note over MQ,ENG: 通道二：所有采集 worker 共用一个队列
    MQ->>SCH: 周期采集（per-host 锁，持有者续租）
    SCH->>SW: 仅华为。基础 community 上走 Q-BRIDGE。标准表为空或 walk 失败才 Netmiko
    alt 采集成功
        SW-->>SCH: MAC 列表
        SCH-->>ENG: 放入本轮缓冲。此处不加 miss_rounds
        ENG->>DB: update switch.last_collect_time
    else 失败、丢弃、超时或不可达
        SCH-->>DB: 不改 miss_rounds，不更新 last_collect_time
    end

    Note over ENG,DB: 本轮收口之后才结算，才允许阻断
    ENG->>ENG: 合并成功 MAC 表。多口冲突记 mac_flap
    ENG->>DB: 按 4.5 结算 miss_rounds，重算 suspect_cascade
    ENG->>ENG: 白名单放行优先，再匹配策略
    alt 需要阻断
        ENG->>DB: insert detection_events
        ENG->>MQ: 投递 enforce_task
    else 仅告警或放行
        ENG->>DB: 需要时 insert detection_events
    end

    Note over SCH,DB: 通道三：有 SVI 的 L3。冲突只告警
    SCH->>SW: SNMP ARP，带 VLAN context，并写 switch_svis
    SW-->>ENG: mac 到 ip
    ENG->>DB: 回填 ip_address、ip_source、ip_observed_at
```

### 6.2 阻断链路（白名单式护栏 + 预检）

```mermaid
sequenceDiagram
    autonumber
    participant ENG as 检测引擎
    participant POL as 策略引擎
    participant SNAP as 配置快照
    participant SCH as SSH 调度器
    participant DEV as 交换机
    participant DB as 数据库

    ENG->>POL: 本轮结算后的 MAC@switch@port
    POL->>DB: 读 role、白名单、suspect_cascade、enforce_suppressed、策略

    alt role 非 user
        POL->>DB: detection_events skipped_protected
    else 白名单有效且绑定允许
        POL-->>ENG: allow
    else bind_type=port 且端口不在绑定内
        POL->>DB: detection_events binding_violation
        POL-->>ENG: allow
    else suspect_cascade 或 enforce_suppressed
        POL->>DB: detection_events，只告警
    else 本轮 mac_flap
        POL->>DB: detection_events mac_flap，不阻断
    else 该端口已有未释放的成功阻断
        POL-->>ENG: 不投递 enforce
    else 动作是 alert 或无策略
        POL->>DB: detection_events
    else 动作不是 alert
        alt isolate_vlan 但预检或端口类型不通过
            POL->>DB: 降级 shutdown 并显式留痕（2026-10-21 拍板，见 §5.5 执行规则）
        else shutdown，或 isolate_vlan 且预检通过
            POL->>SNAP: 下发前快照
            POL->>SCH: enforce，等待锁，持有者续租
            SCH->>DEV: shutdown 优先 SNMP set。isolate_vlan 走 CLI。都不保存
            alt 设备返回成功
                POL->>DB: block_records result=success，released=false
            else 设备返回失败
                POL->>DB: block_records result=failed，released=true
            end
            Note over POL,DB: 不回写 switch_ports
        end
    end
```

### 6.3 手动解除阻断 / 外部接口联动

```mermaid
sequenceDiagram
    autonumber
    participant ITSM as ITSM/OA
    participant API as FastAPI /external
    participant AUTH as 鉴权(幂等+签名)
    participant SNAP as 配置快照
    participant SCH as SSH 调度器
    participant DEV as 交换机
    participant DB as 数据库

    ITSM->>API: POST /external/ports/unblock（Bearer + HMAC + Nonce）
    API->>AUTH: 验签、nonce、身份与 client_id 均取自 Token
    API->>DB: insert api_idempotency(client_id, idem_key, 响应为空)
    alt 唯一约束冲突
        API->>DB: 回查既有行
        alt 响应已回填
            API-->>ITSM: 返回首次响应，不再执行
        else 仍在执行
            API-->>ITSM: 409，请稍后重试
        end
    else 插入成功，只有这一方继续
        API->>DB: 查找 result=success 且 released=false 的记录
        alt 没有可解除的记录
            API->>DB: 回填 409
            API-->>ITSM: 409
        else 有记录
            API->>SNAP: 按 snapshot_id 读取
            API->>SCH: enqueue enforce（等待锁，不抢占）
            SCH->>DEV: 按快照恢复端口
            alt 设备确认恢复成功
                API->>DB: 标记 released，写 audit_logs，回填幂等响应
                API-->>ITSM: 回执
            else 恢复失败
                API->>DB: 保持 released=false，在 audit_logs.detail 记下原因，回填失败
                API-->>ITSM: 失败。该记录仍可再次解除
            end
        end
    end
```

---

## 七、 数据模型

### 7.1 设计约束

- **MAC 归一化**：所有入口统一转为小写冒号分隔 `aa:bb:cc:dd:ee:ff`，入库前正则校验。连字符 `AA-BB-CC-DD-EE-FF` 和思科点分 `aabb.ccdd.eeff` 都要先转成这一格式。
- **端口标识**：`port_ifindex`（定位用）+ `port_name`（展示用），阻断与绑定以 ifIndex 为准。
- **时间**：达梦列类型是 `TIMESTAMP`。应用层写入 UTC。`updated_at` 由 SQLAlchemy `onupdate` 维护，不建数据库触发器。
  - **默认值必须来自 Python**（2026-11-05 定案）：`default=utcnow, onupdate=utcnow`——
    **传函数对象，不带括号**（带括号是类定义期常量，全表时间会冻结在进程启动时刻）。
    **禁止 `server_default` 与 `func.now()`**：那是数据库会话时间，达梦会话是 `+08:00`，
    与代码写的 UTC 混在同一张表里（实测同一条 `switches` 记录两列差 8 小时）。
    模型示例见 §7.3 的 `default=utcnow`，判据由 `tests/test_utc_timestamps.py` 钉住。
  - **DDL 兜底**：建表与增量脚本里的默认值一律写
    `DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')`，不许写 `DEFAULT CURRENT_TIMESTAMP`。
    ORM 的 `default=` 只对 ORM / Core `INSERT` 生效，手写 SQL 与导入脚本拿不到。
  - **跨线时间串只有一个出口**：`netpulse.db.iso()`（naive 按 UTC、aware 先转 UTC、秒精度带 `Z`）。
    **不许再抄 `strftime` / `isoformat()`**：不带 `Z` 的串会被浏览器按本地时区解析，界面早 8 小时。
  - **日志与库同一口径**：journald 正文 / celery / uvicorn 一律 UTC 带 `Z`（见 §7.1 下方「日志」条）。
- **日志**：正文时间一律 **UTC 且带 `Z`**（`2026-11-05T01:58:01.123Z`），与库同口径；
  实现是 `netpulse/logsetup.py` 改 `logging.Formatter` 的 3 个类属性（不换 formatter——
  celery 的 `ColorFormatter`、uvicorn 的 `DefaultFormatter`/`AccessFormatter` 各自填
  `%(levelprefix)s` / `%(request_line)s`，换掉就丢字段）。**不许连 celery 的
  `setup_logging` 信号**：有接收者它就会跳过整碗日志配置。
  **看日志用 `scripts/netpulse.sh logs`**——它带 `--utc`；直接 `journalctl` 的行首是
  journald 打的**本地时间**，与正文差 8 小时，别当成两个事件。
  `uvicorn` 的 `dictConfig` 不碰 root，所以 api 进程还显式 `configure_root()`，
  否则业务代码的 `INFO` 一条都不出（`root.handlers=[]` + `lastResort` 只接 WARNING+）。
- **数据库**：开发库就是达梦 DM8。ORM 只用标准 SQLAlchemy 类型，见 §17.1。空库只执行 §7.4 的 31 个 `CREATE`（第 30 张 `status_rollup_state` 仍未建，第 31 张 `trap_events` 已建）。§7.5 只处理已经建过、外键仍是 `ON DELETE CASCADE` 的旧库。以后换库只改这两处 SQL，不改 §7.3 的模型。
- **审计留存**：审计与历史类表**禁止** `ON DELETE CASCADE`，设备删除走软删除。
- **写入时机**：`device_location_history` **仅在新增/迁移/消失时写入**。
- **模型与 DDL 一致**：`backend/netpulse/models.py` 已按 §7.3 补上 `CredentialProfile` 与 `switches` 的 5 个新列，两个外键均带 `ondelete="RESTRICT"`，两条 `CHECK` 与 §7.4 一致。`switch_ports` 顺带补齐了 `Index('ix_port_role')` 与 `ondelete='CASCADE'`。空库与 `dm8-NetPulse` 上的实际表结构已核对相符。
- **凭证只有一个真相**：`credential_profiles` 是 SNMP / SSH 凭证的真相来源，`switches` 只存引用。`switches` 上原有的 `*_encrypted` 列降级为**解析快照**，由服务端在登记、改绑或显式 resolve 时写入，不接受请求体直填。优先级语义见 §7.6。
- **软删除**：不提供 `DELETE FROM switches`。`is_active = false` 后，采集、Trap 触发、阻断都跳过该设备。凭证档案同理，只停用不删除。

### 7.2 表清单

> **编号口径（2026-11-10 订正）**：历史上「第 N 张」是**设计登记顺序**、不是建成顺序，
> 且 `status_rollup_state`（至今未建）、`trap_events`、`config_templates` 各自被不同章节
> 标成过第 30 / 31 张。**本规格一律按表名引用，不再用编号作锚点**；历史条目与
> CHANGELOG 里的旧编号是留档，不回改。

**凭证与核心资产**：`credential_profiles`、`switches`、`switch_ports`、`switch_svis`、`port_config_snapshots`
**白名单与台账**：`whitelists`、`whitelist_bindings`、`device_ledger`、`device_location_history`
**检测与阻断**：`detection_events`、`block_policies`、`block_records`
**拓扑**：`lldp_neighbors`
**权限与鉴权**：`users`、`roles`、`permissions`、`user_roles`、`role_permissions`、`api_clients`、`api_tokens`、`api_idempotency`
**运维与审计**：`audit_logs`、`config_backups`、`alert_channels`、`task_runs`、`switches_deleted_log`
**状态看板**：`switch_status`、`switch_status_history`、`status_rollup_state`
**拓扑版面**：`topology_node_layout`
**Trap 接收**：`trap_events`（2026-11-06 增补，判据见 §3.2 末段）
**配置模板**：`config_templates`（2026-11-08 增补，DDL 见 `sql/dm8/022_config_templates.sql`）

> 初稿写 23 张，并把未给 DDL 的表退回 V4，会丢掉 V5 才有的 `miss_rounds`。该做法已撤销。空库建表以 `sql/dm8/001_schema.sql` 头部清单为准：§7.4 有 31 个 `CREATE`，但 001 只落了 28 张、后续增量未全部并入，`config_templates` 的 DDL 只在 022。`status_rollup_state` **随容量第 2 步才建（至今未建）**，`trap_events` **已建成**（`sql/dm8/021_trap_events.sql`，2026-11-06）。`api_clients` 用来给幂等键一个稳定主体。`switch_svis` 用来定义「这个 VLAN 的网关是哪台 L3」（V6-P1-12）。`credential_profiles` 是 SNMP / SSH 凭证预设的真相来源（§7.6），`switches` 只引用它。
>
> **2026-11-06 起「第 N 张」是设计登记顺序，不是建成顺序。** 所以 `user_tables` 现在是 **30** 张，不是 31——
> 31 号建了、30 号没建。**引用表时看表名，不要拿号去对库里的表数。**
> 编号不重排是有意的：重排会让 019 之后所有「第 N 张」的引用同时失效，
> 而那些引用散布在 §26 / §28 与三份计划里。
>
> **第 29 张是拓扑版面校准基线（2026-10-30，§24.7）。** `topology_node_layout` 一行一台，存人工在 Visio 里整理过导出文件后回写的**英寸坐标**（`x_in` / `y_in`，Visio 原生单位）。**为什么进表而不是 `.runtime` / Redis**：仓库口径是「运行参数不进表、业务事实进表」（`COLLECT_REPLICAS` 走 Redis、`FileReplicaStore` 走 JSON），而校准是人工确认过的业务事实（同 `switches.is_top`），要跨副本一致、要审计追溯（`updated_by` + `audit_logs.action='topology.layout'`）。**为什么不按 (root, hops) 存**：坐标是每台交换机在画布上的位置，与从哪台推、推几跳无关；按图存会把同一台的坐标存 N 份，换根后互相矛盾。增量脚本 `sql/dm8/017_topology_node_layout.sql`。
>
> **第 30 张是状态滚动回填标记（2026-11-04 拍板，容量第 2 步）。** `status_rollup_state` 一行 = 一台 × 一个粒度（`1h` / `1d`），存 `backfilled_at` / `last_success_at`。**为什么独立成表**：桶存不存在**分不开「没数据」与「没回填」**——与 §26.5「覆盖率按请求窗口算、不存列」同一条纪律，**不能从结果反推过程是否发生过**；靠「有没有 1h 桶」推断，会让「完全没采到」的设备每次全量回填 7 天。放 `switches` 会把每 10 分钟的维护写压到最热的表上，且语义不搭。**它只决定「下一窗从哪起算」**，桶本身仍是可用性的唯一真相，`last_success_at` 不参与任何百分比计算。增量脚本**随容量第 2 步落地**（先埋点量真实耗时，再建表，最后改滚动窗口）；**脚本名未定**——原文写的 `019_status_rollup_state.sql` 是错的，019 已被时区统一占用（`utc_defaults`）。§28.3 原计划的 `port_remediation` 因此顺延为第 31 张，**2026-11-06 再顺延到第 32 张**（第 31 张由 `trap_events` 占用并已建成），仍未建。
>
> **第 27、28 张是设备状态看板（2026-10-29，§二十六）。** `switch_status` 存每台的**最近一次采样**（一行一台，看板直接读，不聚合）；`switch_status_history` 存**桶聚合历史**（5m / 1h / 1d 同结构，`granularity` 区分），半年为限（§26.6）。**为什么不复用 `task_runs`**：它一轮一行、`switch_id` 留空，按台拆开等于把每轮 JSON 重新展开；**为什么不复用 `switches.status`**：那一列没有写入方（§2.5）；**为什么不存「每轮每台一行」的原始表**：`P=90` 秒时一天 960 轮 × 77 台 ≈ 7.4 万行/天、半年 1350 万行，而看板只用到桶——原始样本进 5 分钟桶后即丢。
>
> **本节的「不再增加第 26 张表」已随凭证档案撤销。** 该约束原本只针对 `COLLECT_REPLICAS`（写在 Redis 键，不建表）与 §二十一 的 `op_state`（挂在 `api_idempotency` 的列上），两者仍然成立、仍然不建表。撤销的是「表总数止于 25」这个整体封顶，理由见 §7.6：`switches` 上逐台填 community 与 SSH 口令，导致一次全网改密要改 N 行，且任何一次导出都可能把 N 份口令一起带走。

### 7.3 关键模型定义

```python
# ---------- 凭证档案：SNMP / SSH 预设。真相来源（V7 §7.6） ----------
class CredentialProfileModel(Base):
    __tablename__ = 'credential_profiles'
    __table_args__ = (
        UniqueConstraint('name', name='uq_credential_profile_name'),
        CheckConstraint("kind IN ('snmp', 'ssh')", name='ck_credential_profile_kind'),
        # USM 规定 priv 必须与 auth 同时存在。安全级别由这两列推导，不另存列，见 §7.6.9.2
        CheckConstraint(
            "snmp_priv_protocol IS NULL OR snmp_auth_protocol IS NOT NULL",
            name='ck_credential_profile_snmp'),
        Index('ix_credential_profile_kind', 'kind', 'enabled'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(300), nullable=False)
    kind = Column(String(10), nullable=False)   # snmp / ssh
    vendor = Column(String(50), nullable=False)  # 一期只接受 huawei
    description = Column(String(765))
    # SNMP 字段，仅 kind='snmp' 使用。枚举与必填规则见 §7.6.9
    snmp_version = Column(String(10), default='v2c')   # v1 / v2c / v3
    snmp_community_encrypted = Column(String(255))      # v3 下必须为空
    snmp_write_community_encrypted = Column(String(255))  # v3 下必须为空。空则 shutdown 走 Netmiko
    snmp_v3_user = Column(String(64))
    snmp_auth_protocol = Column(String(20))             # MD5 / SHA。PySNMP 的 SHA-2 不开放，华为不支持
    snmp_auth_key_encrypted = Column(String(255))       # 至少 8 字符
    snmp_priv_protocol = Column(String(20))             # DES / 3DES / AES-128 / AES-192 / AES-256
    snmp_priv_key_encrypted = Column(String(255))       # 至少 8 字符
    # SSH 字段，仅 kind='ssh' 使用
    ssh_port = Column(Integer, default=22)
    ssh_username = Column(String(150))
    ssh_password_encrypted = Column(String(255))
    enabled = Column(Boolean, default=True)   # 软删除。仍被引用时不允许停用
    revision = Column(Integer, default=1)     # 每次内容变更 +1，不因停用而变
    created_by = Column(String(150))          # 取自会话用户，不取自请求体
    updated_by = Column(String(150))
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ---------- 交换机：补 is_active（V5-P1-5） + 凭证档案引用（V7 §7.6） ----------
class SwitchModel(Base):
    __tablename__ = 'switches'
    id = Column(Integer, primary_key=True, autoincrement=True)
    # 名称与型号一样由设备回写，但**只在还没被人填过时**（V7 §4.3.6）：
    #   登记时 name 留空 -> 取 sysName；认不出就用 ip_address 兜底（NOT NULL）
    #   重探时只有当前值 == ip_address 才被 sysName 接管，人工填的一律不动
    # **不跟着设备改名**——台账里的名字是运维之间的称呼，必须能活过设备改名。
    # 不另存 sys_name 列：落了就等于让设备名成为台账名的真相来源。
    name = Column(String(300), nullable=False)
    ip_address = Column(String(50), nullable=False, unique=True)
    vendor = Column(String(50))          # 第一版只接受 huawei。其他品牌见 §九 TODO
    # 型号由 sysDescr 采集回写，**不由人工填**。人工填的值会被一次探测覆盖——
    # 这是有意的：设备自报的身份比人抄的准。认不出型号时保持原值不动，见 §4.3.1。
    model = Column("model", String(100), quote=True)  # 达梦 MODEL 是保留字，必须加引号
    # 引用的是档案，不是真相。以下 *_encrypted 是解析快照，不接受请求体直填。
    snmp_profile_id = Column(Integer, ForeignKey('credential_profiles.id', ondelete='RESTRICT'))
    ssh_profile_id = Column(Integer, ForeignKey('credential_profiles.id', ondelete='RESTRICT'))
    snmp_version = Column(String(10), default='v2c')
    snmp_community_encrypted = Column(String(255))       # 解析快照。禁止用于 SET
    snmp_write_community_encrypted = Column(String(255)) # 解析快照。空则 shutdown 走 Netmiko
    snmp_v3_user = Column(String(64))
    snmp_auth_protocol = Column(String(20))              # 如 SHA
    snmp_auth_key_encrypted = Column(String(255))
    snmp_priv_protocol = Column(String(20))              # 如 AES
    snmp_priv_key_encrypted = Column(String(255))
    ssh_port = Column(Integer, default=22)
    ssh_username = Column(String(150))
    ssh_password_encrypted = Column(String(255))
    # 解析时记下的档案版本。低于档案当前 revision 即「待生效」，见 §7.6
    snmp_profile_revision = Column(Integer)
    ssh_profile_revision = Column(Integer)
    credential_resolved_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(20), default='online')
    is_active = Column(Boolean, default=True)    # 软删除。false 时不再采集、不再阻断
    is_top = Column(Boolean, default=False)      # 人工标记的顶层。多台并列，靠路由互联，不从 LLDP 推断
    admission_exempt = Column(Boolean, default=False)  # 整台不做准入。人标记，不按名称推断。采集和 LLDP 仍包括
    arp_via_cli = Column(Boolean, default=False) # 仅 ARP 走 CLI 时 K_i += 1。已因 MAC 回退加过 1 的，合并进同一次 SSH，不再加第二次。K 不乘 T_round
    # MAC 采集路径，一次探测后落库，不由请求体直填。见 §4.3.1
    # 默认 unknown 而不是 snmp：未探测就按 SNMP 采，在不提供 FDB 的固件上会拿到「成功的空表」，
    # 按 §4.3 的空表语义被当成「这台交换机没有 MAC」，进而按 §4.5 把在线终端打成离线。
    # snmp / snmp_l2mam 都不占 SSH，§2.2 的 K_i 只看派生位 mac_via_snmp，不看具体哪张 MIB
    mac_source = Column(String(10), default='unknown')  # unknown / snmp / snmp_l2mam / cli
    mac_source_checked_at = Column(DateTime(timezone=True), nullable=True)
    # 固件版本，探测顺带从 sysDescr 里按 V<三位>R<三位> 抽出后落库（§4.3.1）。
    # 两个用途：§5.2 第 6 条判 isolate_vlan 的固件白名单（键是它，不是型号）；
    # §十八「固件升级后不会自动重探」的比对基线。
    # 认不出时保持原值不动，不用 None 覆盖——与 model 同一条纪律。
    #
    # **加列时不做历史回填。** 2026-10-14 实测确认：这一列是在 006_firmware_version.sql
    # 执行的那一刻才存在的，此前登记的设备一律是 NULL，且此后只要没被重探就一直 NULL。
    # 迁移脚本不回填是有意的——它要逐台真连设备读 sysDescr，属于写代码之外的现场动作，
    # 塞进 .sql 里会让「执行这条脚本」变成「静默地对全网发一轮 SNMP」。
    # 存量行的回填路径只有一条：对每台跑一次「重新探测」
    # （POST /switches/{id}/probe-mac-source），_apply_identity 会把它填上。
    # **在这批行填上之前，它们在 §5.2 第 6 条里一律按「不在白名单」处理，降级 shutdown。**
    firmware_version = Column(String(32), nullable=True)
    # 整机序列号。ENTITY-MIB（RFC 4133）的 entPhysicalSerialNum：
    # 主判据 `class=3 且 contained_in=0 且 serial 非空`（部件行的号一律不选）；
    # chassis 缺号时回退「唯一非空 module 行」（V100R006 实测 + display elabel
    # 佐证，≥2 个 module 仍不选）——回退的证据、边界与剩余风险见 §4.3.1。
    # 探测与旁路列采集回写；读不到 / 空表 / 列残保持 NULL 不覆盖——与 model /
    # firmware 同一条纪律。实测（111 / 2815 / 407 / 3172 / S2700 三台）见 §4.3.1，
    # 建表迁移 sql/dm8/012_switch_serial.sql（加列不回填，靠批量重探逐台补）。
    serial_number = Column(String(64), nullable=True)
# 旁路列**已尝试过**的档位，逗号分隔（如 `T0,T1,T2,T3,T4`）。见 §4.3.9。
# 记的是「试过」不是「成功」：试过但没走完的档位仍按自己的 N 轮重试，
# 不会每轮都试。只增不减。
# 为什么必须有这一列：降频要判「哪些档位从没采过」，而现有数据判断不了——
# ARP 那档只有 6 台有回填（回填要求该 MAC 在台账里且当前就在这台上），
# LLDP 那档有 3 台本来就没有邻居。迁移 sql/dm8/013_side_tiers.sql。
    side_tiers_done = Column(String(64), nullable=True)
# SNMPv3 engineID。**明文，不加密**——它只是 agent 的身份标识，公开可读、公开可猜。
# ⚠ 2026-10-16 更正：原文写的 `1.3.6.1.2.1.1.5.0` **是 sysName、不是 engineID**；
#   `snmpEngineID.0` 真身是 `1.3.6.1.6.3.10.2.1.1.1.0`，而**华为 VRP 不实现它**
#   （真机 GET 回 `No Such Instance`）。取值只能走 SSH `display snmp-agent local-engineid`。
#   详见 §7.6.9.7 的更正框与 `sql/dm8/007_snmp_engine_id.sql`。
    # 读到，加密只会凭空造出一个新的读取障碍。轮询侧不需要它（PySNMP 现场 discovery），
    # **只有 §21.6 的 trap 接收端需要**：v3 TRAP 的 USM 密钥本地化用 engineID
    # (`localize_key(masterKey, securityEngineId)`)，engineID 传错则口令全对也验签失败。
    # 见 §7.6.9.7、§15.10 第 6 条，迁移脚本 sql/dm8/007。
    snmp_engine_id = Column(String(128), nullable=True)
# 人工停采（§26.4）。**唯一的跨轮开关，只能人操作**：自动熔断 2026-10-29 已撤销
# （按班次开关机的设备被自动熔断后，恢复时第一轮采不到，§10.1）。
# = 1 时：不进轮次分母、不投递任务、miss_rounds 不增不减、看板显示「人工停采」。
# **不走 is_active**：那会写 switches_deleted_log 且没有恢复入口，语义是「设备已退役」。
    collect_paused = Column(Boolean, default=False)
    collect_paused_at = Column(DateTime(timezone=True), nullable=True)
    collect_paused_note = Column(String(765), nullable=True)
    last_collect_time = Column(DateTime(timezone=True), nullable=True)
    last_backup_time = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ---------- 端口：预检三列拆分（V5-P1-4）+ 级联标记 ----------
class SwitchPortModel(Base):
    __tablename__ = 'switch_ports'
    __table_args__ = (
        UniqueConstraint('switch_id', 'port_ifindex', name='uq_port_ifindex'),
        Index('ix_port_role', 'role'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    port_name = Column(String(192), nullable=False)
    description = Column(String(765))
    role = Column(String(20), default='unknown')   # 仅 'user' 可被阻断
    admin_status = Column(String(10), default='up')
    oper_status = Column(String(10), default='down')
    link_type = Column(String(20))                 # access/trunk/hybrid。没读到 port link-type 之前是 NULL，禁止默认 access
    access_vlan = Column(Integer)                  # 由采集回写，下发不回写
    native_vlan = Column(Integer)                  # 由采集回写，下发不回写
    allowed_vlans = Column(Text)                   # 文本，不用数组。由采集回写，下发不回写
    voice_vlan = Column(Integer)                   # 非空则禁止 isolate_vlan
    poe_enabled = Column(Boolean, default=False)
    mac_count = Column(Integer, default=0)
    suspect_cascade = Column(Boolean, default=False)   # 每轮重算。大于阈值置位，小于或等于阈值清除
    enforce_suppressed = Column(Boolean, default=False)  # 误判达阈值后只告警，不改策略 action
    mac_count_threshold = Column(Integer, default=5)
    isolate_vlan_id = Column(Integer)              # 2026-11-19：成功隔离后写该 VLAN
    precheck_status = Column(String(10), default='unknown')   # pass/fail/unknown（成功下发写 pass）
    precheck_time = Column(DateTime(timezone=True), nullable=True)   # 成功下发写 now
    pvid = Column(Integer)                         # 2026-11-19（024）：实时 dot1qPvid
    pvid_observed_at = Column(DateTime(timezone=True), nullable=True)
    last_poll_time = Column(DateTime(timezone=True), nullable=True)


class SwitchSviModel(Base):
    """L3 设备上的 SVI。按交换机在同一事务里替换，用来判断接入 VLAN 的网关。"""
    __tablename__ = 'switch_svis'
    __table_args__ = (UniqueConstraint('switch_id', 'vlan_id', name='uq_switch_svi'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    vlan_id = Column(Integer, nullable=False)
    collected_at = Column(DateTime(timezone=True), default=utcnow)


class PortConfigSnapshotModel(Base):
    __tablename__ = 'port_config_snapshots'
    __table_args__ = (Index('ix_snapshot_port_time', 'switch_id', 'port_ifindex', 'created_at'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='RESTRICT'), nullable=False)
    port_ifindex = Column(Integer, nullable=False)
    port_name = Column(String(192))
    link_type = Column(String(20))
    access_vlan = Column(Integer)
    native_vlan = Column(Integer)
    allowed_vlans = Column(Text)           # 不用 ARRAY
    voice_vlan = Column(Integer)
    admin_status = Column(String(10))
    port_role = Column(String(20))
    reason = Column(String(64))
    consumed = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ---------- 检测事件：补完整枚举（V5-P1-7） ----------
class DetectionEventModel(Base):
    __tablename__ = 'detection_events'
    __table_args__ = (
        Index('ix_event_time_type', 'created_at', 'event_type'),
        Index('ix_event_mac', 'mac_address'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    event_type = Column(String(30), nullable=False)
    # 枚举：unknown_device / unauthorized / binding_violation / ip_mac_conflict /
    #       mac_flap / mac_move / port_down / collect_stale /
    #       skipped_protected / skipped_cascade / block_drift
    mac_address = Column(String(17))
    ip_address = Column(String(50))
    ip_source = Column(String(20))     # V6 新增：snmp/cli/scan/l3_reverse
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    port_ifindex = Column(Integer)
    port_name = Column(String(192))
    port_role = Column(String(20))
    source_channel = Column(String(20))     # trap/poll/scan
    severity = Column(String(10), default='info')
    handled = Column(Boolean, default=False)
    detail = Column(Text)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ---------- 台账：补齐 V5 已有列与 V6 新列（V6-P0-2） ----------
# 其余列沿用 V5 DeviceLedgerModel，不要退回 V4。
class DeviceLedgerModel(Base):
    __tablename__ = 'device_ledger'
    __table_args__ = (Index('ix_device_last_seen', 'last_seen'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    mac_address = Column(String(17), nullable=False, unique=True)
    ip_address = Column(String(50), index=True)
    ip_source = Column(String(20))          # snmp/cli/scan/l3_reverse
    ip_observed_at = Column(DateTime(timezone=True))  # 本轮选中的那条 ARP 的时间
    hostname = Column(String(300))
    vendor_oui = Column(String(300))
    device_type = Column(String(150))
    fingerprint = Column(String(100))
    department = Column(String(150))
    owner = Column(String(150))
    current_switch_id = Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'))
    current_port_ifindex = Column(Integer)
    current_port_name = Column(String(192))
    status = Column(String(20), default='online')   # online/offline
    miss_rounds = Column(Integer, default=0)        # 见 §4.5，禁止每台交换机各自加一
    is_authorized = Column(Boolean, default=False)  # 缓存。判定以联查白名单为准
    first_seen = Column(DateTime(timezone=True), default=utcnow)
    last_seen = Column(DateTime(timezone=True), default=utcnow)


# ---------- 策略：补 CHECK 约束（V4-P2-22） ----------
class BlockPolicyModel(Base):
    __tablename__ = 'block_policies'
    __table_args__ = (
        CheckConstraint(
            "(scope_type = 'global' AND switch_id IS NULL AND port_ifindex IS NULL) OR "
            "(scope_type = 'switch' AND switch_id IS NOT NULL AND port_ifindex IS NULL) OR "
            "(scope_type = 'port' AND switch_id IS NOT NULL AND port_ifindex IS NOT NULL)",
            name='ck_policy_scope'),
        UniqueConstraint('scope_key', name='uq_policy_scope_key'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(300), nullable=False)
    scope_type = Column(String(20), default='global')
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'))
    port_ifindex = Column(Integer)
    action = Column(String(20), default='alert')
    isolate_vlan_id = Column(Integer)      # 2026-11-19：仅 action='isolate_vlan' 时有值（缺省 3500）
    enabled = Column(Boolean, default=True)
    scope_key = Column(String(80))         # 仅 enabled 时非空，UNIQUE；禁用置 NULL
    max_consecutive_false = Column(Integer, default=3)
    created_at = Column(DateTime(timezone=True), default=utcnow)
```

```python
# ---------- 调用方主体：幂等键挂在这里，不挂在 Token 上（V6-P1-2） ----------
class ApiClientModel(Base):
    __tablename__ = 'api_clients'
    id = Column(Integer, primary_key=True, autoincrement=True)
    client_name = Column(String(64), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# 本类取代 V4 的 ApiTokenModel。V4 的 client_name 列不再作为身份。
class ApiTokenModel(Base):
    __tablename__ = 'api_tokens'
    id = Column(Integer, primary_key=True, autoincrement=True)
    token_hash = Column(String(128), nullable=False, unique=True)
    client_id = Column(Integer, ForeignKey('api_clients.id'), nullable=False)
    scopes = Column(String(255))
    hmac_secret_encrypted = Column(String(255))
    expires_at = Column(DateTime(timezone=True))
    last_used_at = Column(DateTime(timezone=True))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ---------- 幂等：按 client_id 唯一。响应为空表示仍在执行 ----------
class ApiIdempotencyModel(Base):
    __tablename__ = 'api_idempotency'
    __table_args__ = (UniqueConstraint('client_id', 'idem_key', name='uq_idem'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    client_id = Column(Integer, ForeignKey('api_clients.id'), nullable=False)
    idem_key = Column(String(64), nullable=False)      # approval_ticket_id / ticket_id
    request_fingerprint = Column(String(64))           # SHA-256 十六进制。不一致则 409
    op_state = Column(String(20))                      # 仅 §二十一：planned/applying/applied/failed/refused
    response_status = Column(Integer)                  # 空 = in_progress
    response_body = Column(Text)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    expires_at = Column(DateTime(timezone=True))


# ---------- 设备状态：一行一台，最新快照。看板读它不聚合（V7 §26.3） ----------
class SwitchStatusModel(Base):
    __tablename__ = 'switch_status'
    __table_args__ = (
        CheckConstraint("state IN ('online', 'snmp_down', 'unreachable', 'unconfigured')",
                        name='ck_switch_status_state'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False, unique=True)
    # 本轮门控的时间，**不是写入时间**。采样是否过期只按它算（§26.3）
    observed_at = Column(DateTime(timezone=True), nullable=False)
    state = Column(String(20), nullable=False)
    # 当前这段状态从什么时候开始。状态不变就不动它——「持续时长」列读这一列，
    # 不去翻历史表（LibreNMS 的 Up/Down Time 列是同一形态，§1.6）
    state_since = Column(DateTime(timezone=True), nullable=False)
    # ICMP 三列：icmp_ok 为 NULL 表示**这条通道不可用**（自检失败），与「探测失败」不同
    icmp_ok = Column(Boolean, nullable=True)
    icmp_rtt_ms = Column(Integer, nullable=True)
    snmp_ok = Column(Boolean, nullable=True)
    uptime_seconds = Column(BigInteger, nullable=True)   # sysUpTime.0 ÷ 100
    # 负载两列：NULL = 未启用或没采到。**不许写 0**（0% 是「闲着」，不是「不知道」）
    cpu_percent = Column(Integer, nullable=True)
    mem_percent = Column(Integer, nullable=True)
    # 负载最后**尝试**读取的时刻（NULL = 从未读过）。`load=None`（本轮没轮到 /
    # 设备不可达）时不动，否则会把旧读数伪装成新读数（2026-12-09，§26.6）
    load_observed_at = Column(DateTime(timezone=True), nullable=True)
    # 门控通过之后，本轮完整采集是否成功。门控通而 walk 失败时 state 仍是 online，
    # 靠这一列区分「设备在线」与「这台的数据是新的」（§26.3）
    collect_ok = Column(Boolean, nullable=True)
    last_error = Column(String(255), nullable=True)
    round_no = Column(BigInteger, nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ---------- 设备状态历史：桶聚合，5m / 1h / 1d 同表（V7 §26.6） ----------
class SwitchStatusHistoryModel(Base):
    __tablename__ = 'switch_status_history'
    __table_args__ = (
        UniqueConstraint('switch_id', 'granularity', 'bucket_at', name='uq_ssh_bucket'),
        CheckConstraint("granularity IN ('5m', '1h', '1d')", name='ck_ssh_granularity'),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    switch_id = Column(Integer, ForeignKey('switches.id', ondelete='CASCADE'), nullable=False)
    bucket_at = Column(DateTime(timezone=True), nullable=False)   # 桶起点，UTC
    granularity = Column(String(4), nullable=False)
    # samples 是可用性的分母（**实际尝试的轮次**）。覆盖率不存，读时按
    # 「窗口秒数 / 当时的 P」算——存进表里就会在「应用整段没跑」时丢掉缺口（§26.5）
    samples = Column(Integer, nullable=False, default=0)
    period_sec = Column(Integer, nullable=False)
    up_samples = Column(Integer, nullable=False, default=0)
    snmp_down_samples = Column(Integer, nullable=False, default=0)
    unreachable_samples = Column(Integer, nullable=False, default=0)
    state_changes = Column(Integer, nullable=False, default=0)
    rtt_sum_ms = Column(BigInteger, nullable=True)
    rtt_samples = Column(Integer, nullable=True)
    cpu_sum = Column(BigInteger, nullable=True)
    cpu_samples = Column(Integer, nullable=True)
    mem_sum = Column(BigInteger, nullable=True)
    mem_samples = Column(Integer, nullable=True)
```

> Token 轮换时多个 Token 指向同一个 `api_clients` 行，幂等键不变。`client_name` 在 `api_clients` 上唯一，两个系统不能共用一个名字。请求体里的名字一律忽略。
>
> 并发时只有插入成功的请求可以执行副作用。冲突后若 `response_body` 仍为空，返回 `409`，调用方稍后用同一键重试。用 `INSERT` 捕获达梦的唯一约束错误，再按同一规则回查。不写 `ON CONFLICT`。`op_state` 只给 §二十一 使用。白名单和解除阻断保持 NULL，仍按响应体是否为空判断进行中。

> §7.3 的 `CheckConstraint` 需补充导入：`from sqlalchemy import CheckConstraint`；`SwitchStatusModel.uptime_seconds` 用到 `BigInteger`，同样要补进 `from sqlalchemy import ...` 那一行。

### 7.4 达梦建表语句

可执行脚本是 `sql/dm8/001_schema.sql`，在业务用户 `NETPULSE` 下执行。`sql/dm8/002_legacy_fk.sql` 只给旧库，空库不执行。脚本文件保存为 UTF-8。这台镜像里的 disql 读脚本时按 GBK 预扫描，UTF-8 的 `。` `，` `（）` `「」` 会把换行吃进注释，随后把 `BIGINT` 报成 `-2007`。交给 disql 之前先转成 GBK。转码只为通过预扫描，实例 `GLOBAL_CHARSET` 仍是 UTF-8。达梦把 `MODEL` 当作保留字，不加引号就建不了表，查询也写不成。交换机型号列因此写成 `"model"`，ORM 使用 `quote=True`。

```sql
-- 达梦 DM8。空库只执行本段。不要再执行 §7.5，也不要再 ADD COLUMN。
-- 自增 BIGINT IDENTITY，布尔 TINYINT，大字段 CLOB，时间 TIMESTAMP。主键和外键都是 BIGINT。
-- 水平分区表的主键必须包含分区键。五张分区表因此使用 (id, 时间列)。能出现汉字的 VARCHAR 已按 UTF-8 乘 3，见 §17.2。
-- api_idempotency 的业务唯一索引不含时间列，写成 GLOBAL。
-- §15.6 若达梦拒绝这个 GLOBAL 唯一索引，则这张表不分区，按 expires_at 删除过期行。
-- 初始分区上界是 2026-11-01。早于该时刻的行进第一分区，之后由 INTERVAL 按月自动增加。

-- 1. 凭证档案。SNMP / SSH 预设的真相来源，见 §7.6。
-- switches 有外键引用本表，所以它必须排在 switches 之前。
-- 加密列与 switches 上同名列口径一致；凭证明文与密文都不进列表与详情响应。
-- 版本、auth/priv 算法枚举与必填规则见 §7.6.9。算法名不建 CHECK，只建下面两条跨列与开关约束。
CREATE TABLE credential_profiles (
    id                              BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                            VARCHAR(300) NOT NULL,
    kind                            VARCHAR(10)  NOT NULL,   -- snmp / ssh。决定另外半张表哪些列会被读
    vendor                          VARCHAR(50)  NOT NULL,   -- 一期只接受 huawei
    description                     VARCHAR(765),
    snmp_version                    VARCHAR(10) DEFAULT 'v2c',   -- v1 / v2c / v3
    snmp_community_encrypted        VARCHAR(255),               -- v3 下必须为空
    snmp_write_community_encrypted  VARCHAR(255),               -- v3 下必须为空。空则 shutdown 走 Netmiko
    snmp_v3_user                    VARCHAR(64),
    snmp_auth_protocol              VARCHAR(20),                -- MD5 / SHA。不开放 PySNMP 的 SHA-2，华为不支持
    snmp_auth_key_encrypted         VARCHAR(255),               -- 至少 8 字符
    snmp_priv_protocol              VARCHAR(20),                -- DES / 3DES / AES-128 / AES-192 / AES-256
    snmp_priv_key_encrypted         VARCHAR(255),               -- 至少 8 字符
    ssh_port                        INTEGER DEFAULT 22,
    ssh_username                    VARCHAR(150),
    ssh_password_encrypted          VARCHAR(255),
    enabled                         TINYINT DEFAULT 1,       -- 软删除。仍被引用时拒绝停用
    revision                        INTEGER DEFAULT 1,       -- 内容变更 +1
    created_by                      VARCHAR(150),
    updated_by                      VARCHAR(150),
    created_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_credential_profile_name UNIQUE (name),
    CONSTRAINT ck_credential_profile_kind CHECK (kind IN ('snmp', 'ssh')),
    -- 安全级别由 auth / priv 两列推导，不另存列。USM 规定 priv 必须与 auth 同时存在，见 §7.6.9.2
    CONSTRAINT ck_credential_profile_snmp CHECK (
        snmp_priv_protocol IS NULL OR snmp_auth_protocol IS NOT NULL
    )
);
CREATE INDEX ix_credential_profile_kind ON credential_profiles(kind, enabled);

-- 2. 交换机。snmp_profile_id / ssh_profile_id 引用凭证档案。
-- 档案不可物理删除，故用 RESTRICT；即使有人绕过应用层 DROP 档案，也不会留下悬空引用。
CREATE TABLE switches (
    id                              BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                            VARCHAR(300) NOT NULL,
    ip_address                      VARCHAR(50)  NOT NULL UNIQUE,
    vendor                          VARCHAR(50),
    "model"                         VARCHAR(100),
    snmp_profile_id                 BIGINT REFERENCES credential_profiles(id) ON DELETE RESTRICT,
    ssh_profile_id                  BIGINT REFERENCES credential_profiles(id) ON DELETE RESTRICT,
    snmp_version                    VARCHAR(10) DEFAULT 'v2c',
    snmp_community_encrypted        VARCHAR(255),     -- 解析快照，不是真相，见 §7.6
    snmp_write_community_encrypted  VARCHAR(255),
    snmp_v3_user                    VARCHAR(64),
    snmp_auth_protocol              VARCHAR(20),
    snmp_auth_key_encrypted         VARCHAR(255),
    snmp_priv_protocol              VARCHAR(20),
    snmp_priv_key_encrypted         VARCHAR(255),
    ssh_port                        INTEGER DEFAULT 22,
    ssh_username                    VARCHAR(150),
    ssh_password_encrypted          VARCHAR(255),
    snmp_profile_revision           INTEGER,          -- 低于档案 revision 即待生效
    ssh_profile_revision            INTEGER,
    credential_resolved_at          TIMESTAMP,
    status                          VARCHAR(20) DEFAULT 'online',
    is_active                       TINYINT DEFAULT 1,
    -- 人工停采（§26.4）：=1 时不进轮次分母、不投递任务，看板显示「人工停采」。
    -- 与 is_active 是两件事：is_active=0 是「设备退役」，写 switches_deleted_log 且无恢复入口
    collect_paused                  TINYINT DEFAULT 0,
    collect_paused_at               TIMESTAMP,
    collect_paused_note             VARCHAR(765),
    is_top                          TINYINT DEFAULT 0, -- 人工标记的顶层，默认否
    admission_exempt                TINYINT DEFAULT 0, -- 整台不做准入，默认否。采集和 LLDP 仍包括
    arp_via_cli                     TINYINT DEFAULT 0,
    -- MAC 采集路径，一次探测后落库，不由请求体直填。见 §4.3.1
    -- 默认 unknown 而非 snmp：未探测就按 SNMP 采，在不提供 FDB 的固件上会拿到「成功的空表」
    -- snmp / snmp_l2mam 都不占 SSH，K_i 只看派生位 mac_via_snmp
    mac_source                      VARCHAR(10) DEFAULT 'unknown',
    mac_source_checked_at           TIMESTAMP,
    -- 固件版本，探测回写（V<三位>R<三位>，实测最长 18 字符）。isolate_vlan 固件白名单的键
    firmware_version                VARCHAR(32),
    -- 整机序列号，探测与旁路列采集回写（ENTITY-MIB chassis 行主判据 + 唯一
    -- 非空 module 回退，判据与实测见 §4.3.1）
    serial_number                   VARCHAR(64),
    -- 旁路列已尝试过的档位，逗号分隔（§4.3.9 的降频）。迁移 013_side_tiers.sql
    side_tiers_done                 VARCHAR(64),
    last_collect_time               TIMESTAMP,
    last_backup_time                TIMESTAMP,
    created_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_switches_mac_source CHECK (mac_source IN ('unknown', 'snmp', 'snmp_l2mam', 'cli'))
);

-- 3. 用户。role 列保留，但不再参与鉴权。
CREATE TABLE users (
    id             BIGINT IDENTITY(1,1) PRIMARY KEY,
    username       VARCHAR(150) NOT NULL UNIQUE,
    password_hash  VARCHAR(255) NOT NULL,
    role           VARCHAR(20) DEFAULT 'viewer',
    is_active      TINYINT DEFAULT 1,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 4. 端口。native_vlan 与 allowed_vlans 只由采集回写。
CREATE TABLE switch_ports (
    id                    BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id             BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex          INTEGER NOT NULL,
    port_name             VARCHAR(192) NOT NULL,
    description           VARCHAR(765),
    role                  VARCHAR(20) DEFAULT 'unknown',   -- 仅 'user' 可被阻断
    admin_status          VARCHAR(10) DEFAULT 'up',
    oper_status           VARCHAR(10) DEFAULT 'down',
    link_type             VARCHAR(20),                     -- access/trunk/hybrid。未读到 port link-type 时为 NULL，禁止默认 access
    access_vlan           INTEGER,                        -- 由采集回写
    native_vlan           INTEGER,                        -- 由采集回写
    allowed_vlans         CLOB,                           -- 文本，禁止用数组。由采集回写
    voice_vlan            INTEGER,                        -- 非空则禁止 isolate_vlan
    poe_enabled           TINYINT DEFAULT 0,
    mac_count             INTEGER DEFAULT 0,
    suspect_cascade       TINYINT DEFAULT 0,
    enforce_suppressed    TINYINT DEFAULT 0,
    mac_count_threshold   INTEGER DEFAULT 5,
    isolate_vlan_id       INTEGER,          -- 2026-11-19：成功隔离后写该 VLAN
    precheck_status       VARCHAR(10) DEFAULT 'unknown',   -- pass/fail/unknown
    precheck_time         TIMESTAMP,        -- 成功下发写 now
    pvid                  INTEGER,          -- 2026-11-19（024）：实时 dot1qPvid
    pvid_observed_at      TIMESTAMP,
    last_poll_time        TIMESTAMP,
    CONSTRAINT uq_port_ifindex UNIQUE (switch_id, port_ifindex)
);
CREATE INDEX ix_port_role ON switch_ports(role);

-- 5. 某台 L3 上有哪些 SVI。网关判断和 §二十一 的终点只用这张表。
CREATE TABLE switch_svis (
    id           BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id    BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    vlan_id      INTEGER NOT NULL,
    collected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_switch_svi UNIQUE (switch_id, vlan_id)
);

-- 6. 端口配置快照。RESTRICT：误执行 DELETE 时不能把回滚数据级联掉。
CREATE TABLE port_config_snapshots (
    id             BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id      BIGINT NOT NULL REFERENCES switches(id) ON DELETE RESTRICT,
    port_ifindex   INTEGER NOT NULL,
    port_name      VARCHAR(192),
    link_type      VARCHAR(20),
    access_vlan    INTEGER,
    native_vlan    INTEGER,
    allowed_vlans  CLOB,             -- 文本，禁止用数组类型
    voice_vlan     INTEGER,
    admin_status   VARCHAR(10),
    port_role      VARCHAR(20),
    reason         VARCHAR(64),
    consumed       TINYINT DEFAULT 0,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_snapshot_port_time
    ON port_config_snapshots(switch_id, port_ifindex, created_at);

-- 7. 白名单
CREATE TABLE whitelists (
    id                 BIGINT IDENTITY(1,1) PRIMARY KEY,
    mac_address        VARCHAR(17) NOT NULL UNIQUE,
    device_name        VARCHAR(300),
    device_type        VARCHAR(150),
    department         VARCHAR(150),
    owner              VARCHAR(150),
    -- 资产属性（2026-10-26 加，迁移脚本 sql/dm8/014_whitelist_attrs.sql）。
    -- `device_model` 是型号（S5735S-S48T4X-A），与 `device_type`（PC / 打印机
    -- 这类分类）不是一回事，混成一列会让分类字段被型号值污染。
    -- `location` 是物理位置（楼栋 / 楼层 / 工位），与 `department` 正交。
    -- `asset_code` 的**唯一性不在本库保证**：换机沿用编码是常态，
    -- 本地加 UNIQUE 会在换机时先撞约束，把正常运维挡在门外。
    device_model       VARCHAR(300),
    location           VARCHAR(300),
    asset_code         VARCHAR(150),
    remark             VARCHAR(600),
    -- 主机名（2026-10-26 加，迁移脚本 sql/dm8/015_whitelist_hostname.sql）。
    -- **与 `device_name` 不是一回事**：主机名是机器自报的名字（FIN-PC-003），
    -- 设备名是运维起的名字（「三楼财务打印机」）。**只能人工登记**：终端主机名
    -- 从交换机 ARP 读不到，DHCP / DNS / NetBIOS 三条通道都还没接，台账
    -- `device_ledger.hostname` 建库至今全空且采集不写它。**因此不做台账回落**，
    -- 理由见 §8.3（回落会让编辑弹窗是空框、列表却有值）。
    hostname           VARCHAR(300),
    -- 授权 VLAN（2026-11-19 加，迁移脚本 sql/dm8/023_whitelist_vlan.sql）。
    -- **静态授权属性，不是采集观测值**：初始化一次后人工维护，不随每轮采集刷新；
    -- 判定路径本期不读它。当前位置 VLAN 仍只在 switch_ports.access_vlan。
    -- observed = 初始化时终端在线且配置证据新鲜；observed_stale = 离线或证据超龄；
    -- manual = 人工 / 外部 API 显式设置。两个时间戳不许混用：
    -- vlan_initialized_at 是「这条授权值何时被写入」，vlan_observed_at 是
    -- 「这个值来自哪一刻的配置证据」。四列可空，NULL 不猜 1。
    authorized_vlan    INTEGER,
    vlan_source        VARCHAR(20),
    vlan_initialized_at TIMESTAMP,
    vlan_observed_at   TIMESTAMP,
    bind_type          VARCHAR(20) DEFAULT 'global',
    status             VARCHAR(20) DEFAULT 'active',
    valid_from         TIMESTAMP,
    valid_to           TIMESTAMP,
    approval_ticket_id VARCHAR(64),
    source             VARCHAR(20) DEFAULT 'manual',
    created_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_wl_ticket ON whitelists(approval_ticket_id);

-- 8. 白名单端口绑定
CREATE TABLE whitelist_bindings (
    id            BIGINT IDENTITY(1,1) PRIMARY KEY,
    whitelist_id  BIGINT NOT NULL REFERENCES whitelists(id) ON DELETE CASCADE,
    switch_id     BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex  INTEGER NOT NULL,
    port_name     VARCHAR(192),
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_wl_binding UNIQUE (whitelist_id, switch_id, port_ifindex)
);

-- 9. 终端台账
CREATE TABLE device_ledger (
    id                    BIGINT IDENTITY(1,1) PRIMARY KEY,
    mac_address           VARCHAR(17) NOT NULL UNIQUE,
    ip_address            VARCHAR(50),
    ip_source             VARCHAR(20),
    ip_observed_at        TIMESTAMP,
    hostname              VARCHAR(300),
    vendor_oui            VARCHAR(300),
    device_type           VARCHAR(150),
    fingerprint           VARCHAR(100),
    department            VARCHAR(150),
    owner                 VARCHAR(150),
    current_switch_id     BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    current_port_ifindex  INTEGER,
    current_port_name     VARCHAR(192),
    status                VARCHAR(20) DEFAULT 'online',
    miss_rounds           INTEGER DEFAULT 0,
    is_authorized         TINYINT DEFAULT 0,
    first_seen            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_seen             TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_device_ip   ON device_ledger(ip_address);
CREATE INDEX ix_device_seen ON device_ledger(last_seen);

-- 10. 位置历史。主键含 changed_at，满足分区键必须进入主键。
CREATE TABLE device_location_history (
    id            BIGINT IDENTITY(1,1) NOT NULL,
    mac_address   VARCHAR(17) NOT NULL,
    switch_id     BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex  INTEGER,
    port_name     VARCHAR(192),
    ip_address    VARCHAR(50),
    change_type   VARCHAR(20),
    changed_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (id, changed_at)
)
PARTITION BY RANGE (changed_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_dlh_mac_time ON device_location_history(mac_address, changed_at);

-- 11. 检测事件。主键含 created_at。
CREATE TABLE detection_events (
    id              BIGINT IDENTITY(1,1) NOT NULL,
    event_type      VARCHAR(30) NOT NULL,
    mac_address     VARCHAR(17),
    ip_address      VARCHAR(50),
    ip_source       VARCHAR(20),
    switch_id       BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex    INTEGER,
    port_name       VARCHAR(192),
    port_role       VARCHAR(20),
    source_channel  VARCHAR(20),
    severity        VARCHAR(10) DEFAULT 'info',
    handled         TINYINT DEFAULT 0,
    detail          CLOB,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_event_time_type ON detection_events(created_at, event_type);
CREATE INDEX ix_event_mac ON detection_events(mac_address) GLOBAL;

-- 12. 策略。禁用时 scope_key 必须为 NULL。达梦 UNIQUE 要允许多个 NULL。
CREATE TABLE block_policies (
    id                      BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                    VARCHAR(300) NOT NULL,
    scope_type              VARCHAR(20) DEFAULT 'global',
    switch_id               BIGINT REFERENCES switches(id) ON DELETE CASCADE,
    port_ifindex            INTEGER,
    action                  VARCHAR(20) DEFAULT 'alert',
    isolate_vlan_id         INTEGER,
    enabled                 TINYINT DEFAULT 1,
    scope_key               VARCHAR(80),
    max_consecutive_false   INTEGER DEFAULT 3,
    created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_policy_scope_key UNIQUE (scope_key),
    CONSTRAINT ck_policy_scope CHECK (
        (scope_type = 'global' AND switch_id IS NULL AND port_ifindex IS NULL) OR
        (scope_type = 'switch' AND switch_id IS NOT NULL AND port_ifindex IS NULL) OR
        (scope_type = 'port'   AND switch_id IS NOT NULL AND port_ifindex IS NOT NULL)
    )
);

-- 13. 阻断记录
CREATE TABLE block_records (
    id                BIGINT IDENTITY(1,1) PRIMARY KEY,
    policy_id         BIGINT REFERENCES block_policies(id) ON DELETE SET NULL,
    mac_address       VARCHAR(17),
    switch_id         BIGINT REFERENCES switches(id) ON DELETE SET NULL,
    port_ifindex      INTEGER,
    port_name         VARCHAR(192),
    action_taken      VARCHAR(20),
    cmd_sent          CLOB,
    original_vlan     INTEGER,
    isolate_vlan_id   INTEGER,          -- 2026-11-19（025）：本次划入的隔离 VLAN
    snapshot_id       BIGINT REFERENCES port_config_snapshots(id) ON DELETE SET NULL,
    result            VARCHAR(20),
    is_false_positive TINYINT DEFAULT 0,
    operator          VARCHAR(150),
    ticket_id         VARCHAR(64),
    released          TINYINT DEFAULT 0,
    released_by       VARCHAR(150),
    released_at       TIMESTAMP,
    created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_block_time ON block_records(created_at);
CREATE INDEX ix_block_port ON block_records(switch_id, port_ifindex);

-- 14. LLDP 邻居。按 switch_id 在同一事务里替换。
CREATE TABLE lldp_neighbors (
    id                  BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id           BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    local_port_ifindex  INTEGER,
    remote_sys_name     VARCHAR(300),
    remote_chassis_id   VARCHAR(100),
    remote_port_desc    VARCHAR(300),
    remote_port_id      VARCHAR(100), -- 对端 lldpRemPortId。本机端口号分不清 GE/XGE 时用它补边，恰好对上一个口才用
    matched_switch_id   BIGINT,
    collected_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_lldp_neighbor UNIQUE (switch_id, local_port_ifindex, remote_chassis_id)
);
CREATE INDEX ix_lldp_switch_time ON lldp_neighbors(switch_id, collected_at);

-- 15–18. RBAC
CREATE TABLE roles (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    code        VARCHAR(32) NOT NULL UNIQUE,
    name        VARCHAR(192) NOT NULL,
    description VARCHAR(765)
);
CREATE TABLE permissions (
    id    BIGINT IDENTITY(1,1) PRIMARY KEY,
    code  VARCHAR(64) NOT NULL UNIQUE,
    name  VARCHAR(192) NOT NULL
);
CREATE TABLE user_roles (
    id       BIGINT IDENTITY(1,1) PRIMARY KEY,
    user_id  BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_id  BIGINT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    CONSTRAINT uq_user_role UNIQUE (user_id, role_id)
);
CREATE TABLE role_permissions (
    id            BIGINT IDENTITY(1,1) PRIMARY KEY,
    role_id       BIGINT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_id BIGINT NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
    CONSTRAINT uq_role_perm UNIQUE (role_id, permission_id)
);

-- 19. 调用方主体。client_name 唯一，Token 只引用它。
CREATE TABLE api_clients (
    id           BIGINT IDENTITY(1,1) PRIMARY KEY,
    client_name  VARCHAR(64) NOT NULL UNIQUE,
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 20. Token。身份是 client_id，没有 client_name 列。
CREATE TABLE api_tokens (
    id                      BIGINT IDENTITY(1,1) PRIMARY KEY,
    token_hash              VARCHAR(128) NOT NULL UNIQUE,
    client_id               BIGINT NOT NULL REFERENCES api_clients(id),
    scopes                  VARCHAR(255),
    hmac_secret_encrypted   VARCHAR(255),
    expires_at              TIMESTAMP,
    last_used_at            TIMESTAMP,
    is_active               TINYINT DEFAULT 1,
    created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 21. 幂等。op_state 只给 §二十一。
-- 主键含 created_at。业务唯一仍是 (client_id, idem_key)，不把 created_at 加进该索引。
CREATE TABLE api_idempotency (
    id                    BIGINT IDENTITY(1,1) NOT NULL,
    client_id             BIGINT NOT NULL REFERENCES api_clients(id),
    idem_key              VARCHAR(64) NOT NULL,
    request_fingerprint   VARCHAR(64),
    op_state              VARCHAR(20),
    response_status       INTEGER,
    response_body         CLOB,
    created_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    expires_at            TIMESTAMP,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE UNIQUE INDEX uq_idem ON api_idempotency(client_id, idem_key) GLOBAL;

-- 22. 审计。主键含 created_at。
CREATE TABLE audit_logs (
    id           BIGINT IDENTITY(1,1) NOT NULL,
    username     VARCHAR(150),
    action       VARCHAR(64) NOT NULL,
    target_type  VARCHAR(32),
    target_id    VARCHAR(64),
    detail       CLOB,
    ip_source    VARCHAR(64),
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (id, created_at)
)
PARTITION BY RANGE (created_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_audit_time ON audit_logs(created_at);
CREATE INDEX ix_audit_user ON audit_logs(username) GLOBAL;

-- 23. 配置备份。RESTRICT，避免误删交换机时级联掉备份。
CREATE TABLE config_backups (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id   BIGINT NOT NULL REFERENCES switches(id) ON DELETE RESTRICT,
    content     CLOB NOT NULL,
    size_bytes  INTEGER,
    checksum    VARCHAR(64),
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_backup_time ON config_backups(created_at);

-- 24. 告警通道
CREATE TABLE alert_channels (
    id            BIGINT IDENTITY(1,1) PRIMARY KEY,
    name          VARCHAR(192) NOT NULL,
    channel_type  VARCHAR(20) NOT NULL,
    config_json   CLOB,
    enabled       TINYINT DEFAULT 1,
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 25. 任务运行。RESTRICT。
CREATE TABLE task_runs (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    task_name   VARCHAR(100) NOT NULL,
    switch_id   BIGINT REFERENCES switches(id) ON DELETE RESTRICT,
    status      VARCHAR(20) DEFAULT 'running',
    message     CLOB,
    started_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP
);
CREATE INDEX ix_task_name_time ON task_runs(task_name, started_at);

-- 26. 软删除留痕。不引用 switches，避免和「禁止 DELETE」互相卡住。
CREATE TABLE switches_deleted_log (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id   BIGINT,
    switch_name VARCHAR(300),
    operator    VARCHAR(150),
    reason      VARCHAR(765),
    deleted_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 27. 设备状态：一行一台，保存**最近一次采样**。看板直接读，不聚合。
-- 只存观测到的事实；「采样过期 / 轮询停摆 / 人工停采」全在读时派生（§26.3）。
CREATE TABLE switch_status (
    id              BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id       BIGINT NOT NULL UNIQUE REFERENCES switches(id) ON DELETE CASCADE,
    observed_at     TIMESTAMP NOT NULL,              -- 本轮门控的时间，不是写入时间
    state           VARCHAR(20) NOT NULL,            -- online / snmp_down / unreachable / unconfigured
    state_since     TIMESTAMP NOT NULL,              -- 当前这段状态从何时开始（「持续时长」列）
    icmp_ok         TINYINT,                         -- NULL = ICMP 通道不可用（自检失败），与「探测失败」不同
    icmp_rtt_ms     INTEGER,
    snmp_ok         TINYINT,
    uptime_seconds  BIGINT,                          -- sysUpTime.0 ÷ 100；读不到为 NULL
    cpu_percent     INTEGER,                         -- NULL = 未启用或未采到，禁止写 0
    mem_percent     INTEGER,                         -- 同上
    load_observed_at TIMESTAMP,                      -- 负载最后尝试读取时刻；NULL = 从未读过（2026-12-09）
    collect_ok      TINYINT,                         -- 门控通过后，完整采集是否成功
    last_error      VARCHAR(255),
    round_no        BIGINT,
    updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_switch_status_state CHECK (state IN ('online', 'snmp_down', 'unreachable', 'unconfigured')),
    CONSTRAINT ck_switch_status_pct CHECK (
        (cpu_percent IS NULL OR (cpu_percent >= 0 AND cpu_percent <= 100))
        AND (mem_percent IS NULL OR (mem_percent >= 0 AND mem_percent <= 100))
    )
);

-- 28. 状态历史：桶聚合。三级粒度同表同结构，靠 granularity 区分。
-- samples 是可用性分母（实际尝试轮次）。覆盖率**不存列**：它必须按请求窗口和当时的 P
-- 读时算，存成列会在「应用整段没跑」时把缺口抹掉（§26.5）。
-- ⚠ up_samples 只计 state='online'；「可达」= up_samples + snmp_down_samples，
--   读时相加。三列互斥、求和等于 samples（ck_ssh_samples），别按列名把
--   up_samples 当成 availability 的分子。
CREATE TABLE switch_status_history (
    id                   BIGINT IDENTITY(1,1) NOT NULL,
    switch_id            BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    bucket_at            TIMESTAMP NOT NULL,          -- 桶起点（UTC），5m 对齐到 :00/:05/:10…
    granularity          VARCHAR(4) NOT NULL,         -- 5m / 1h / 1d
    samples              INTEGER NOT NULL,
    period_sec           INTEGER NOT NULL,            -- 写桶时生效的 P，用来解释「为什么这个桶只有 3 个样本」
    up_samples           INTEGER NOT NULL,
    snmp_down_samples    INTEGER NOT NULL,
    unreachable_samples  INTEGER NOT NULL,
    state_changes        INTEGER NOT NULL,            -- 桶内状态翻转次数（与上一桶末态比也算一次）
    rtt_sum_ms           BIGINT,
    rtt_samples          INTEGER,
    cpu_sum              BIGINT,
    cpu_samples          INTEGER,
    mem_sum              BIGINT,
    mem_samples          INTEGER,
    PRIMARY KEY (id, bucket_at),
    CONSTRAINT uq_ssh_bucket UNIQUE (switch_id, granularity, bucket_at),
    CONSTRAINT ck_ssh_granularity CHECK (granularity IN ('5m', '1h', '1d')),
    -- 三种态的次数必须恰好等于 samples：分母一旦对不上，可用性就开始说谎
    CONSTRAINT ck_ssh_samples CHECK (
        samples >= 0 AND period_sec > 0
        AND up_samples >= 0 AND snmp_down_samples >= 0 AND unreachable_samples >= 0
        AND up_samples + snmp_down_samples + unreachable_samples = samples
    )
)
PARTITION BY RANGE (bucket_at)
INTERVAL (NUMTOYMINTERVAL(1, 'MONTH'))
(
    PARTITION p_init VALUES LESS THAN (TO_TIMESTAMP('2026-11-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX ix_ssh_switch_gran_time ON switch_status_history(switch_id, granularity, bucket_at);

-- 29. 拓扑版面校准基线（2026-10-30，§24.7）。一行一台，英寸坐标。
-- 人工在 Visio 里整理过导出文件后上传回写；导出与前端页面都按它出图。
-- 坐标是 Visio 原生英寸（PinX/PinY 原样），不存像素、不存格点。
CREATE TABLE topology_node_layout (
    id          BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id   BIGINT NOT NULL UNIQUE REFERENCES switches(id) ON DELETE CASCADE,
    x_in        DOUBLE NOT NULL,
    y_in        DOUBLE NOT NULL,
    updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_by  VARCHAR(450) NOT NULL     -- 150 字符 × 3（§17.2 加宽）
);

-- 30. 状态滚动回填标记（2026-11-04 拍板，§7.2 / 容量第 2 步）。一行 = 一台 × 一个粒度。
-- 只回答「这台这个粒度回填到哪了」，不参与可用性计算；桶本身才是真相。
-- backfilled_at 非空 = 首次回填做过；last_success_at 决定下一窗从哪起算。
CREATE TABLE status_rollup_state (
    id              BIGINT IDENTITY(1,1) PRIMARY KEY,
    switch_id       BIGINT NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    granularity     VARCHAR(4) NOT NULL,          -- 1h / 1d
    backfilled_at   TIMESTAMP,                    -- NULL = 还没做过首次回填
    last_success_at TIMESTAMP,                    -- 上一次滚动成功覆盖到的时间点
    CONSTRAINT uq_srs_switch_gran UNIQUE (switch_id, granularity),
    CONSTRAINT ck_srs_granularity CHECK (granularity IN ('1h', '1d'))
);

-- 31. trap 事件（2026-11-06 增补，判据见 §3.2 末段）。收到过的每一条通知的落库形态。
-- **编号是「设计登记顺序」，不是「建成顺序」**：第 30 张（status_rollup_state）至今未建，
-- 而本表已在开发库执行（sql/dm8/021_trap_events.sql，0.41 秒）——**看表名，不要拿号对库**。
-- 编号不重排是有意的：重排会让 019 之后所有「第 N 张」的引用同时失效，
-- 而那些引用散布在 §26 / §28 与三份计划里。
-- switch_id 故意不加外键：事件是审计证据，级联删会丢掉「当时它发过什么」；
-- SET NULL 更糟（抹掉 id 后连是哪台都对不上，而 IP 可能已被复用给别的设备）。
-- ignored_type 不落行（§3.3 第 0 条），但仍计数；其余结局全落。
CREATE TABLE trap_events (
    id                BIGINT IDENTITY(1,1) PRIMARY KEY,
    received_at       TIMESTAMP NOT NULL,            -- UTC，**到达本机**的时刻（不是设备发出）
    source_ip         VARCHAR(50) NOT NULL,          -- 报文源地址；接收时只有这个
    switch_id         BIGINT,                        -- 可空、无外键（见上）
    trap_oid          VARCHAR(128),                  -- snmpTrapOID.0；未解开为空
    event_type        VARCHAR(20),                   -- link_up / link_down / other / NULL=未解开
    port_ifindex      INTEGER,                       -- 取自列实例后缀，并断言后缀==值
    port_name         VARCHAR(192),                  -- ifDescr（设备上的口名）
    admin_status      TINYINT,                       -- 1 up / 2 down；NULL = 报文里没有
    oper_status       TINYINT,                       -- 同上
    outcome           VARCHAR(30) NOT NULL,          -- accepted / suppressed_* / undecoded …
    reason            VARCHAR(255),
    security_name     VARCHAR(64),                   -- USM 用户名；v1/v2c 为空
    engine_id         VARCHAR(128),                  -- msgAuthoritativeEngineID
    msg_id            BIGINT,                        -- 判「有没有丢包」用（§3.2 的 msgID 空洞）
    sys_uptime_ticks  BIGINT,                        -- sysUpTime.0（10ms）；设备重启会变小
    created_at        TIMESTAMP DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE INDEX idx_trap_events_received ON trap_events (received_at);
CREATE INDEX idx_trap_events_port ON trap_events (source_ip, port_ifindex, received_at);

-- 界面默认账号。登录用户名 admin，口令原文 admin。库存 pbkdf2，不存明文。
-- users.role 仍不参与鉴权，这里保持列默认 viewer。已有同名用户时不覆盖口令。
INSERT INTO users (username, password_hash, is_active)
SELECT 'admin', 'pbkdf2_sha256$200000$674d03171415ece0$cbcdafcbc720c417ed9b9e881f880282beb391a8e53e86e09eeea2ea1220ec78', 1
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM users WHERE username = 'admin');
```

配置备份是一次 SSH 只读：用户视图 `display current-configuration`，分页交给 Netmiko 的 `screen-length 0 temporary`，不进 `system-view`，不调用 `save_config()`。原文的 SHA-256 写入 `checksum`。与该交换机上一份相同就不再插入。这个「变了才留新版本」来自 Oxidized 的 git 输出（配置变了才提交），不嵌它的进程，也不把原文写进仓库。同一份读成功的原文按 `interface` 分段，用已有的 `parse_port_config` 回写已有端口的 `link_type`、`access_vlan`、`allowed_vlans`。配置里没有的行写成空，不把默认 access 填进去。对不上端口名的行不改。`role` 不在这次写入里。提示符或正文里的 `sysname` 与 `switches.name` 不一致时整台放弃。周期任务仍不调度这一小时一次的备份；由人触发。

#### 7.4.1 增量脚本：阶段 2 隔离看护与摘要订阅（2026-11-19 P5）

三个增量脚本，均已在开发库执行（`sql/dm8/001_schema.sql` 头部的顺序是 026 → 027 → 028）：

- `026_isolate_watch.sql`：新表 `isolate_watch`，**一个隔离口一行**，唯一键
  `(switch_id, port_ifindex)` 与 `block_record_id`。列：`state`（`isolated` / `restored` /
  `manual_wait`）、`consecutive_scans`、`last_scan_token`、`last_unauthorized_mac`、
  `hold_enforce`、`first_seen` / `last_seen`、`created_at` / `updated_at`。
  **不按 MAC 建行**：同口同时有白名单与未授权设备时，按 MAC 会得出相反结论（§5.2.2）。
- `027_block_policy_auto.sql`：`block_policies` 加 `auto_restore TINYINT DEFAULT 0`、
  `escalate_after INTEGER`。**两者默认都不开**；非 `isolate_vlan` 策略上出现非空值一律 `400`。
- `028_alert_channel_kinds.sql`：`alert_channels` 加 `kinds VARCHAR(64) DEFAULT 'device_status'`，
  取值 `device_status` / `admission`（逗号分隔可多选）。**缺省只订设备状态**，
  准入摘要要显式订阅（§27.10）。

时间列一律由 Python 写 UTC（DDL 默认写 `DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')`，
不写 `DEFAULT CURRENT_TIMESTAMP`），见 §30.16 与 `test_utc_timestamps.py` 的列名单。

### 7.5 旧库外键修正（V5-P0-1 修订）

空库不要执行本节。建表语句以 §7.4 为准，**实际执行顺序以 `sql/dm8/001_schema.sql`
头部清单为准**（§7.4 与 001 并未完全同步，见 §30.27）；表数不再写死。

**状态看板的增量脚本是 `sql/dm8/016_switch_status.sql`**：给已建过 26 张表的库补两张新表，并给 `switches` 加 `collect_paused` / `collect_paused_at` / `collect_paused_note` 三列。**加列不回填**——存量设备一律按「未停采」处理（列默认 0，`NULL` 与 0 同义）。**脚本里不建索引以外的任何东西、不发任何网络请求**：跑完只是能建表，第一份状态数据要等下一轮采集（§26.2）。

**凭证档案的增量脚本另走一个文件。** 已按旧版建过 25 张表的库，执行 `sql/dm8/003_credentials.sql`：它建 `credential_profiles`，并给 `switches` 加 5 个新列（`snmp_profile_id`、`ssh_profile_id`、`snmp_profile_revision`、`ssh_profile_revision`、`credential_resolved_at`）。空库不执行它——空库的 §7.4 已经带这些列。已建过的库里 `switches` 上的 `*_encrypted` 列**不删、不清空**，留作未绑定档案时的直填凭证（§7.6），因此不需要数据迁移，`switches` 也不会因为加列而失去可用凭证。

本节只用于已经按旧脚本建过、`config_backups.switch_id` 或 `task_runs.switch_id` 仍是 `ON DELETE CASCADE` 的库。要改的是级联行为，不是再加一列。列不全的旧库按空库重建，不在这里逐列 `ADD`。

旧库若 `api_tokens` 仍有 `client_name`、没有 `client_id`：按 `client_name` 去重插入 `api_clients`，回填 `client_id`。之后鉴权只读 `client_id`。新库的 `api_tokens` 在 §7.4 里直接带 `client_id`。

```sql
-- 先查出外键名再删除，然后按下面的名字重建。不写 DROP CONSTRAINT IF EXISTS。
-- SELECT constraint_name FROM user_constraints
--  WHERE table_name = 'CONFIG_BACKUPS' AND constraint_type = 'R';
-- ALTER TABLE config_backups DROP CONSTRAINT <constraint_name>;
ALTER TABLE config_backups ADD CONSTRAINT config_backups_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;

-- task_runs 同样先查后删，再执行：
ALTER TABLE task_runs ADD CONSTRAINT task_runs_switch_id_fkey
    FOREIGN KEY (switch_id) REFERENCES switches(id) ON DELETE RESTRICT;
```

> 删除一台交换机的唯一路径：`UPDATE switches SET is_active = false`，并插入 `switches_deleted_log`。不执行 `DELETE FROM switches`。`port_config_snapshots`、`config_backups`、`task_runs` 使用 `ON DELETE RESTRICT`，避免有人误删时把回滚数据和审计级联掉。`switches` 的两个档案外键同样是 `RESTRICT`，理由见 §7.6。

### 7.6 凭证档案：预设、引用与解析

**要解决的问题。** 原设计把 SNMP community 和 SSH 口令直接放在 `switches` 上，登记一台填一次。200 台就是 200 份 community、200 份口令散在 200 行里。后果有三个：一次全网改密要改 200 行；任何人导出交换机清单就会带走 200 份口令；新同事登记设备时不知道该填哪个口令，只能去问人或翻文档。

**做法（V7）。** 引入 `credential_profiles` 作为凭证的**唯一真相**，交换机只存引用。登记交换机时用户填名称、IP，再从下拉里各选一个 SNMP 档案与 SSH 档案即可。

#### 7.6.1 为什么是"档案 + 引用"而不是别的

| 备选 | 问题 |
|---|---|
| 保持逐台直填 | 就是上面三个后果。一期已经这样了，靠约束改不掉 |
| 只在 `users` 上存账号，靠人 | 设备账号与登录账号是两回事；换人接手后不知道原来用的是哪个设备账号 |
| 存进外部密钥库（Vault） | 一期没有引入新中间件的预算，且达梦单库部署下多一个故障点。预留 `description` 与 `vendor` 字段，将来加 `external_ref` 列即可对接，不改引用模型 |

分层优先级的思路来自 Oxidized：它的 `vars:` 是全局预设，model / group 可以覆盖，每节点由 source 的一列映射进来，解析顺序是 node → group/model → 全局。我们取这个思路，但**只保留两级**（档案、设备），不引入 group 和 model——一期没有分组，也没有第二种设备形态，加了没人用。

`ntopng` 是本条的反面教材：它每台设备各存一份 SNMP 读/写 community 与 v3 九字段，另有一个 Preferences 默认值用于预填，新建设备时填一遍模板即可。默认值预填值得学，"逐台各存一份"不学。

#### 7.6.2 档案的种类

**用一张表，不拆两张表。** 表里用 `kind` 区分 SNMP 与 SSH，交换机侧对应 `snmp_profile_id` 和 `ssh_profile_id` 两个外键：

- `kind = 'snmp'`：只使用 SNMP 列。版本、安全级别与 auth/priv 算法的完整规则见 **§7.6.9**，不要在这里简化描述。
- `kind = 'ssh'`：只使用 SSH 列。`ssh_username` 与 `ssh_password_encrypted` 必填，`ssh_port` 默认 22。

拆成两张表会让同一个概念分居两处，列表、审计、停用逻辑全都要写两遍；合成一张则只需一个 `kind`，两类档案的增删改查与审计完全共用。

**写两个 `CHECK`，但不为算法名建 `CHECK`。** `ck_credential_profile_kind` 兜住 `kind` 本身——它是决定另外半张表哪些列会被读的开关，值错了读路径会静默返回空。`ck_credential_profile_snmp` 兜住「USM 规定 priv 必须与 auth 同时存在」这一条跨列不变式，与 §7.3 的 `ck_policy_scope` 同类。算法名**不**建 `CHECK`，理由是与 §七 的 `event_type` 同一口径：值写错不会静默，PySNMP 在建 USM 用户时会直接抛异常，而 `kind` 写错不会。

**一台交换机绑两份档案（各一个），不是一份档案同时管 SNMP 和 SSH。** 两者的认证方式、轮换周期和责任人通常都不同（community 由网络组管，SSH 账号由设备管理员管），合成一份会导致改 community 时被迫连带改 SSH 口令，或者反过来。组合爆炸也是理由：3 份 SNMP × 3 份 SSH 若合成就是 9 份档案，分开只有 6 份。

#### 7.6.3 引用与解析

`switches` 有两个外键。`switches` 上原有的 `*_encrypted` 列**不删**，但降级为**解析快照**：

> **resolve 语义**：服务端把档案里的值解密后重新加密，写进 `switches` 对应列，同时写 `snmp_profile_revision` / `ssh_profile_revision` = 档案当前的 `revision`，以及 `credential_resolved_at`。登记时自动 resolve 一次。改绑档案时 resolve 一次。改档案本身**不**触发 resolve。

之所以保留快照而不是让采集路径每次去 JOIN 档案：§4.3、§4.4、§5.6、§九、§10.1、§二十一 全都在读 `switches` 上那几列。改成 JOIN 会让六处已闭合的读路径同时改动，而它们各自都已经通过审计。保留快照，读路径一行都不用动。

代价是两处可能不一致：`revision` 就是那个对账用的版本戳。

- `switches.snmp_profile_revision == 档案.revision` → **已生效**
- `snmp_profile_revision < 档案.revision` → **待生效**。交换机仍用快照里的旧凭证继续采集（旧口令没被设备改掉前这是对的），列表页显示「待生效」
- `snmp_profile_id IS NULL` → **未绑定**，用的是本行直填的凭证（§7.6.6）。这类行没有 `revision` 可对账
- `snmp_profile_id IS NOT NULL` 但快照列全空 → **档案已绑定却无凭证**，这是档案本身建得不全（见 §7.6.6 第 2 条），调度时应跳过而不是记成采集失败
- 档案 `enabled = false` 的交换机一律不进调度（§10.1）

**对账只看 `kind` 对应的那一半列。** SNMP 档案不参与 `ssh_port` 的比对：该列在 §7.4 带 `DEFAULT 22`，达梦会把默认值填进去，于是 SNMP 档案读回来也是 22，拿它判断「这个字段被改过吗」必然误判。SSH 档案同理不参与 SNMP 列。

#### 7.6.4 改档案不会自动改设备

这是刻意的，不是遗漏。

**一次编辑档案，不可能在同一瞬间让 200 台交换机换掉密码。** 设备侧的口令要人一台台改，NetPulse 这一侧只能把"待生效"这件事显式暴露出来，等人改完设备再点 resolve 收口。若做成"改档案即全网生效"，结果是 NetPulse 认为凭证已换、设备却还在用旧口令，表现为全部采集失败，而根因在设备侧——这类故障极难定位。

因此：

1. `PUT /api/v1/credential-profiles/{id}` 只改档案，**不触碰任何 `switches` 行**。
   - **只有凭证字段变了才 `revision + 1`。** 只改名称或说明文字不算内容变更。原因：否则一次「补个备注」会把所有引用该档案的交换机标成「待生效」，界面上冒出一片假的红色，而实际凭证一个字节都没动。
   - 判断「变没变」必须**比明文，不能比密文**。Fernet 每次加密都换随机 IV，同一段口令重加密后密文必然不同；按密文比对会把任何一次保存都判成轮换。
   - 请求体是**部分更新**：只传要改的键。没传的键保持原值，不传等同于「清空」。HTTP 层必须只把 body 里真实存在的键交给服务层——若把缺失的键一律传成 `None`，服务层会读成「把这个字段清空」，一次「只改说明」就能把已有的 community 抹掉。
2. `POST /api/v1/credential-profiles/{id}/resolve` 显式把档案解析到所有引用它的交换机，返回受影响的 `switch_id` 清单与受影响的列数。重复执行是幂等的（结果就是当前档案值）。
3. **resolve 不连接设备**，只改本地加密快照列，不写设备配置，不涉及 §2.4 的 per-host 锁与 §二十一 的 `ops` 队列。它不计入 `K_ssh`。
4. 一期不做凭证连通性校验（设备还没到，且 §15.1 尚未通过）。真机阶段的连通性验证挂在 §15.1。

**轮换顺序固定为：先在设备上换口令 → 再改档案 → 再 resolve。** 反过来做会让 NetPulse 在设备改完的瞬间失联。

#### 7.6.5 停用与删除

档案**只停用不删除**，与 `switches` 同一口径。

- **仍被 `switches` 引用的档案拒绝停用**，返回 `409` 并附引用该档案的 `switch_id` 清单。理由：停用会让这些交换机立刻失去凭证，表现为一批设备同时采集失败，而操作者只想"归档一个不再用的档案"。
- 已停用的档案不出现在登记页的下拉里；已绑定的交换机仍按快照继续工作，直到有人改绑到启用中的档案。
- 外键是 `RESTRICT`：`credential_profiles` 没有 `switches_deleted_log` 那样的留痕表，因为它不存在物理删除路径。

#### 7.6.6 未绑定档案的老设备

`snmp_profile_id` 与 `ssh_profile_id` 都允许为 NULL，用于两种情况：

1. **存量设备**（本条之前登记的）。它们 `*_encrypted` 列里有值，但引用列为 NULL。不做数据迁移，不要求管理员先建档案。列表页显示「直填凭证」。
2. **设备先建台账、后接档案**。允许先绑一个 community 为空的 SNMP 档案（"待接入"档案），设备到场后再改档案并 resolve。

**新增交换机必须绑定 SNMP 档案**，为空返回 `400`。SNMP 是一期唯一的采集主路径（§4.3），不绑定就等于登记了一台注定采集失败的设备。**SSH 档案可以留空**：CLI 回退、配置备份、`isolate_vlan` 和 §二十一 都需要 SSH，留空只意味着这台设备不参与这几条路径，仍正常参与 SNMP 采集。

#### 7.6.7 凭证的可见性

| 位置 | 能看到什么 |
|---|---|
| 档案列表 | `name` / `kind` / `vendor` / 启用状态 / `revision` / 更新时间 / 引用交换机数 / `has_read_community` / `has_write_community` / `has_auth_key` / `has_priv_key` / `has_password` 布尔 |
| 档案详情 | 同上。**不返回任何明文或密文**，与 `users.password_hash`、§8.7 交换机列表同一口径 |
| 交换机列表 | 档案名 + 「已生效 / 待生效 / 未绑定（直填凭证）」标签。**不返回凭证内容** |
| `audit_logs` | `credential_profile.create` / `update` / `deactivate` / `resolve`，`detail` 只记改了哪些**字段名**，不记值 |
| 界面输入框 | 口令、community、auth key、priv key 一律 `type=password` 且可切换显示，写入后不可回填 |

`created_by` / `updated_by` 取自会话用户，不取自请求体（与 §8.1 一致）。

#### 7.6.8 与高危操作的关系

§8.1 已列出 `credential:write` 这个 scope，本次给它具体含义：**凭证档案的建、改、停用、resolve，以及交换机的绑定与改绑。** 一期这些接口只在界面暴露（§8.7），不进入 §8.3 的对外清单，因此一期不校验 scope——界面走会话 Token，`users.role` 又不参与鉴权。这是已知限制，记在 §十八。二期把档案管理放进对外接口时，必须同时接上 scope 与二次确认。

#### 7.6.9 SNMP 版本与算法选择

本节只对 `kind = 'snmp'` 的档案生效。参照对象是 Netdisco 的 `SNMP::Info`（V7 §1.6 已列入）、LibreNMS 的设备表单、ntopng 的 SNMP 设备配置，以及华为 VRP 自己的 `snmp-agent usm-user` 命令参考。

##### 7.6.9.1 版本

`snmp_version` 取三个值：`v1` / `v2c` / `v3`，默认 `v2c`。三者在 PySNMP 里都是同一套 API，只换 `CommunityData` 的 `mpModel`，因此不需要额外的分支代码。

一期现场以华为 VRP 为主，`v1` 保留是因为命令里本来就有、不给就是人为设障，但它不作为默认值也不进向导初值。

##### 7.6.9.2 安全级别由字段推导，不单独存列

LibreNMS 存 `authlevel` 列，ntopng 的 CSV 导入模板里也有 `LEVEL` 字段，`SNMP::Info` 的参数是 `SecLevel => 'authPriv' | 'authNoPriv' | 'noAuthNoPriv'`。**本方案不跟，改为从已填字段推导**，且不新增列：

| `snmp_auth_protocol` | `snmp_priv_protocol` | 推导出的安全级别 |
|---|---|---|
| 空 | 空 | `noAuthNoPriv` |
| 非空 | 空 | `authNoPriv` |
| 非空 | 非空 | `authPriv` |
| 空 | 非空 | **非法**，`400`。USM 规定 priv 必须与 auth 同时存在 |

理由：这三个值完全由另外两列决定，单独存一列就多出一个可能自相矛盾的状态（「`authPriv` 但没填 priv key」），而这个状态在设备侧根本不存在。华为的 CLI 也是这个形状——`authentication-mode` 与 `privacy-mode` 是两个独立的可选关键字，用户填了哪个就是哪一级。`ck_credential_profile_snmp` 把第四行钉在数据库层。

##### 7.6.9.3 auth 算法

华为 VRP 的 `snmp-agent usm-user v3 ... authentication-mode` 官方命令参考只给 **两个值：`md5` 和 `sha`**（SHA-1）。PySNMP 7.1.30 另外实现了 RFC 7630/7860 的 SHA-2 系列，但**华为不支持，本方案不开放**——界面上给了也只会连不上。

`snmp_auth_protocol` 取值：`MD5` / `SHA`。

> **PySNMP 支持的算法集合是华为支持集合的超集，这里取交集。** 不能因为库里能选就把选项摆给用户——SNMPv3 连不上时 PySNMP 抛的是认证失败，排查时很容易先怀疑口令而不怀疑算法。

##### 7.6.9.4 priv 算法

华为 VRP 的 `privacy-mode` 取值为 **`des56` / `3des168` / `aes128` / `aes192` / `aes256`**。注意 `des56` 与 `3des168` 这两个关键字是华为写法，不是 RFC 里的 `DES` 与 `3DES`。档案里存通用名，映射关系在 §7.6.9.5。

`snmp_priv_protocol` 取值：`DES` / `3DES` / `AES-128` / `AES-192` / `AES-256`。

`DES` 保留但不推荐：56 位密钥早已不满足任何合规要求（§十六 的等保 2.0 访问控制项）。之所以还留着，是因为相当一批老华为只支持 `des56`，不给这个选项那批设备就纳管不了。界面在选项后标注「不推荐」。

##### 7.6.9.5 名称到 PySNMP 常量的映射

**库里存人类可读名，OID 与 PySNMP 常量的映射写在代码里，不入库。** OID 是实现细节不是业务事实：PySNMP 升级、厂商各自采用不同草案时，改代码里的映射表即可，入库就成了第二真相，也没法在不查文档的情况下看出某个档案到底连的是什么。

下面三列对应 PySNMP **7.1.30**（`vendor/wheels` 锁定版本）的实际取值，已在该版本的 `pysnmp.hlapi.v3arch.asyncio` 上核对过：

| 档案取值 | 华为 VRP 关键字 | PySNMP 常量 | OID |
|---|---|---|---|
| auth `MD5` | `md5` | `usmHMACMD5AuthProtocol` | `1.3.6.1.6.3.10.1.1.2` |
| auth `SHA` | `sha` | `usmHMACSHAAuthProtocol` | `1.3.6.1.6.3.10.1.1.3` |
| priv `DES` | `des56` | `usmDESPrivProtocol` | `1.3.6.1.6.3.10.1.2.2` |
| priv `3DES` | `3des168` | `usm3DESEDEPrivProtocol` | `1.3.6.1.6.3.10.1.2.3` |
| priv `AES-128` | `aes128` | `usmAesCfb128Protocol` | `1.3.6.1.6.3.10.1.2.4` |
| priv `AES-192` | `aes192` | `usmAesCfb192Protocol` **或** `usmAesBlumenthalCfb192Protocol` | 见下方说明 |
| priv `AES-256` | `aes256` | `usmAesCfb256Protocol` **或** `usmAesBlumenthalCfb256Protocol` | 见下方说明 |

**AES-192 / AES-256 没有标准 OID 归属，这里不拍板，也不能拍板。** 这一格**不要写任何标准 OID**，理由如下（V7 更正前一版把 RFC 7860 写成定义了 `.2.5` / `.2.6`，那是错的）：

- `snmpPrivProtocols`（`1.3.6.1.6.3.10.1.2`）在 IANA 注册下**只有 4 个子节点**：`.1` `usmNoPrivProtocol`、`.2` `usmDESPrivProtocol`、`.3` `usm3DESEDEPrivProtocol`、`.4` `usmAesCfb128Protocol`。**没有 `.5`，也没有 `.6`。**
- **RFC 7860 与 priv 无关。** 它的标题是 *HMAC-SHA-2 Authentication Protocols in USM for SNMPv3*，定义的是 **auth** 一侧（挂在 `snmpAuthProtocols` `1.3.6.1.6.3.10.1.1` 下，该注册点有 7 个子节点）。它是 auth 的扩展，不是 AES-192/256 priv 的定义处。
- AES-128 有标准 OID（`.2.4`，RFC 3826），是因为 RFC 3826 专门为它申请了注册点。**AES-192 / AES-256 从未进过标准注册点。**
- 因此这两档只能落在**企业号**那一族：早期 Cisco/Blumenthal 草案，PySNMP 里分别是 `1.3.6.1.4.1.9.12.6.1.101` / `.102` 与 `1.3.6.1.4.1.9.12.6.1.1` / `.2`。

华为 VRP 实际用哪一族**要现场实测**，挂到 §15.1 的 `T_snmp` 同一轮里做。该结论出来前，这两个取值不得写成确定值，界面上也不得标「推荐」。

处理办法不是先猜一个，而是：**映射表对这两个取值都留着候选**，实现时先试 RFC 7860 那族、失败再试另一族，把实测结论回写到本表。PySNMP 7.1.30 四个常量都在，切换不需要改依赖。在 §15.1 实测出结论前，`AES-192` / `AES-256` 不得写成某一个确定值。

##### 7.6.9.6 各版本下的字段必填

| 版本 | 必填 | 必须为空 |
|---|---|---|
| `v1` | `snmp_community_encrypted` | v3 六个字段全空 |
| `v2c` | `snmp_community_encrypted` | v3 六个字段全空 |
| `v3` | `snmp_v3_user`，以及按 §7.6.9.2 推出的 auth / priv 组合 | `snmp_community_encrypted`、`snmp_write_community_encrypted` |

**`v3` 下 `snmp_write_community_encrypted` 必须为空。** SNMPv3 没有写 community 这回事，读写由 VACM 视图控制。§5.6 的 `shutdown` 优先写 `ifAdminStatus` 时，v3 走的是 `snmp_v3_user` 加 auth/priv 三元组，不是写 community；两处必须一致，否则 v3 设备会因「写凭证为空」而每次都回退到 Netmiko，白占一次 SSH。

> **2026-10-14 实测补充：「有 v3 凭证」与「能 SET」是两件事，别把它们当成一件。**
> `.27` 的 `snmp-agent group v3 nms01 privacy read-view HWview`（`running_config` L237）
> **只声明了 `read-view`、没有 `write-view`**，实测下发 SET `ifAdminStatus` 返回
> **`errorStatus = 16 authorizationError`**（A9，`test/2026-10-14-a-class-test-plan/`）。
> **同一套凭证读所有表都正常**——认证没问题，被拒的是「写」这一步。
>
> **对代码与文档的三点要求**：
> ① **`write_community` 为空不能被当成「SET 不可用」的判据**，反过来也一样——
>    **凭证正确只保证身份认得出来，能不能写由设备侧的 VACM 授权决定**，
>    那是现场配置，**产品侧改任何字段都改不动**；
> ② **判「SET 通道可用」必须看返回值，不能看「凭证齐不齐」**。
>    可用性判据是：SET 成功 **且** `ifAdminStatus` 读回确实变了 **且** 能恢复回基线；
>    返回 `authorizationError` / `notWritable` / `noAccess` 都要**分开记**，
>    它们指向的原因不同（授权 / 对象类型 / 视图范围）；
> ③ **§5.6 的 `shutdown` 优先写 `ifAdminStatus` 这条设计要保留但不能当作前提**——
>    实测该通道在只配了 `read-view` 的设备上不通，**必须有 Netmiko 兜底**，
>    而且兜底不是「异常分支」，是**常态路径**。
>    把「优先 SNMP」当成默认路径、把 CLI 当降级分支，会在只配 `read-view` 的现场
>    每一次阻断都白占一次 SSH——**这正是 §5.6 要避免的**。

##### 7.6.9.7 密钥与 engineID

- **auth key 与 priv key 至少 8 个字符。** USM 要求口令型密钥不短于 8 字符（Net-SNMP 也以 `-a` 创建用户时报同样的下限）。这是应用层校验，超长与过短都返回 `400`，并遵守 §17.2 的按字符计长。
- **轮询侧不存 engineID。** SNMPv3 的密钥本地化由 PySNMP 在发现 `snmpEngineID` 后自动完成，NetPulse 侧不参与，也不该把 engineID 当成档案的一部分——它属于设备，设备重建后就是新值。
- **Trap 接收侧必须存，范围限定到这一处（2026-10-14 修订，撤销上一条的适用范围而非其结论）。** 上一条讲的是**轮询**：PySNMP 做客户端时，每次查询都可以现场做 engineID discovery，所以没有存的理由。**Trap 接收侧不一样**——按 net-snmp 官方 wiki *"Since the application sending the TRAP is authoritative, that means the user created within the snmptrapd **must** be tied to the EngineID sending the trap"*，v3 **TRAP**（区别于 INFORM）的权威引擎是**发送方**，接收端必须为**每台设备**各配一条绑定其 engineID 的 usmUser。

  **落到 PySNMP 上，走的是 `securityEngineId` 参数，而且作用比"索引对得上"更深。** 查 `pysnmp/entity/config.py` 的 `add_v3_user`：`usmUserEntry` 的索引是 `(securityEngineId, securityName)`，其中 `securityName` 就是用户名（`if securityName is None: securityName = userName`）；而密钥本地化那两行用的是 **`securityEngineId`**：

  ```python
  localAuthKey = AUTH_SERVICES[authProtocol].localize_key(masterAuthKey, securityEngineId)
  localPrivKey = PRIV_SERVICES[privProtocol].localize_key(authProtocol, masterPrivKey, securityEngineId)
  ```

  **USM 的密钥本地化（RFC 3414 A.2）依赖引擎 ID——同一个口令在不同 engineID 下派生出不同的本地化密钥。**所以 engineID 传错，**即使 authKey/privKey 口令完全正确也验签失败**。这也解释了 net-snmp 的 `createUser -e <engineID>` 真正解决的是什么：**不是让索引对上，是让本地化用对引擎。** 该结论已本地回环实测通过，见 §15.10 第 6 条。

  - **trap-listener 是常驻进程，配置必须先于收包存在**，跑起来之后没有"每次现场 discovery"这一说。故新增 `switches.snmp_engine_id VARCHAR(128)`。
  - **明文存，不加密。** engineID 不是密钥，它只是 agent 的身份标识，**公开可读、公开可猜**，加密反而会凭空造出一个新的读取障碍。它不进 `credential_profiles`，也不进任何 `*_encrypted` 列。
  > **⚠ 2026-10-16 更正（原文的 OID 与取数方式都错，照做会污染数据）。**
  > 原文把 engineID 写成 `snmpEngineID.0`（`1.3.6.1.2.1.1.5.0`）。实测：
  >
  > | OID | 实测（`.27` / V200R022C00SPC500） |
  > |---|---|
  > | `1.3.6.1.2.1.1.5.0` | 返回 **`test`** ——**这是 `sysName`，不是 engineID** |
  > | `1.3.6.1.6.3.10.2.1.1.1.0`（`snmpEngineID.0` 真身） | **`No Such Instance currently exists at this OID`** ——**华为 VRP 不实现这个对象** |
  >
  > 第一条由 `resolve_oids.py` 解析 `vendor/mibs` 原文核出（`sysName` = `1.3.6.1.2.1.1.5`），
  > 第二条由锁定版 PySNMP 的 `__SNMP-FRAMEWORK-MIB` 核出并真机 GET 复验。
  >
  > **所以「采集时顺带 SNMP GET 一次」做不到**：engineID **只能走 SSH 读
  > `display snmp-agent local-engineid`**（或 `display snmp-agent usm-user` 的 `Engine ID` 行，
  > 见 §15.10.1.3 的真实输出形态）。照原注释实现会把 **sysName 写进本列**，且不报错。
  >
  > ⚠ 另注：`1.3.6.1.2.1.1.5.0` 是 `sysName`，它在本方案里另有正当用途
  > （登记时回填 `switches.name`）——**别把这两件事混在一起**。
  - **取值走 SSH 读 `display snmp-agent local-engineid`**（不是 SNMP GET，见上方更正框）。沿用 LibreNMS `devices.features` 那种"探测一次、落库复用"的思路（§1.6），**载体是 SSH 读而不是 SNMP GET**；不并入周期采集。
    > **★ 2026-11-07 补：`display current-configuration` 里就有这一行，所以「一台一次 SSH」不是必需的。**
    > 那一行是 ` snmp-agent local-engineid 8000DDED…`（**行首有空格**，按 `^` 顶格锚会漏，
    > 77 台里会漏掉 3 台老 VRP `V100R006C05`——它们的形态是 12 字节 `0000…`，
    > 正好会被「反正是少数」这句话解释掉）。而 77 台的配置备份早已在 `config_backups` 里。
    > 实测：77/77 命中、**77 个值互不重复**（无克隆痕迹）、长度全部合法。
    > ⇒ **回填与刷新的默认路径改为「读最新一份 `config_backups`」**，SSH 只作为备份缺失/不合法时的退路。
    > 入口 `python -m netpulse.engine_id`（默认预演，`--confirm YES` 才写，幂等，可反复跑）。
    > 校验**复用 `trap_usm.normalize_engine_id`**（十六进制、偶数、5~32 字节、不是 PySNMP 自己的 `80004FB8…`），
    > 「最新」按 `max(id)` 取、与 `store_config_backup()` 口径一致；不合法**留空记原因，绝不写占位值**。
  - **设备重建后 engineID 会变**（`.27` 已实测从 `8000DDED033CC786D87450` 变成 `8000DDED033CC786DE2240`，§15.10.1.3），与上一条的理由相同。所以它有一个刷新路径：§21.6 的 trap 接收端配置读到**与设备实际值不符**时该台 `refused`（错误码 `engine_id_mismatch`）并报错，**不静默配错**。**列本身为空时的门禁按 §21.6.5 步骤 3 分路线判定，本节不另立一套**——那里已经写死了「INFORM 不构成 `refused`、TRAP 才 `refused`」。
    > **★ 2026-11-07 把「会变」的时刻夹出来了**：`.27` 的四份备份依次是
    > `…D87450`(10-19 02:28) / `…D87450`(10-27 06:04) / `…DE2240`(10-27 07:26) / `…DE2240`(10-28)，
    > 而 11-06 设备实测是 `…DE2240` ⇒ **变化发生在 10-27 06:04~07:26 之间，且「最新备份 = 设备现值」**。
    > 这条同时解释了 §15.10.1.3 订正框里记的 `…D87450` 为什么与实测不符：**那是旧值，不是记错**。
    > 也因为它真的会变，`engine_id` 回填**默认不覆盖**库里已有的不同值（只报 `conflict`），
    > 覆盖要显式 `--overwrite`。
- 密钥可以是口令，也可以是十六进制串，两种都由 PySNMP 处理，档案不区分。界面输入框不校验字符集，避免把合法的十六进制串拒掉。
  - **⚠「不区分」的确切含义，2026-10-14 实测补上（§15.10 第 9 条）**：PySNMP 的处理方式是**一律按 `USM_KEY_TYPE_PASSPHRASE` 把你填的那个字符串做哈希**，它**不会**判断"这是个十六进制 key"。所以准确说法是——**能不能连通取决于两端填的是不是同一个字符串，与那个串长什么样无关**（实测：两端都填口令 → 通；两端都填 hex → 通；一端 hex 一端口令 → 不通）。
  - **因此档案里填的字符串必须与交换机上配置的字符串逐字符相同**，包括大小写与前导零。**若某固件把 40 字符十六进制串当作「已本地化的 key」直接使用（而不是当口令再做一次哈希），两端就对不上——而且失败是静默的：连不上、不报错，只表现为"配了但读不到"。** 这种固件要改设备侧，不要改档案来迁就。
  - `PASSPHRASE` 与 `LOCALIZED` 两种 `keyType` 实测等价，且**不传时默认就是 `PASSPHRASE`**（实测值 `PASSPHRASE=0 / MASTER=1 / LOCALIZED=2`）。实现侧一律用默认，不必按档案内容猜。
- §十六 的密码复杂度由设备侧的 SNMP 配置负责；NetPulse 只校验长度下限，不自创复杂度规则。

---

## 八、 对外集成接口规范

### 8.1 鉴权

- `Authorization: Bearer <token>`，token 存哈希，支持过期与 scope 限制。外部接口只认 `api_tokens.scopes`。人机界面只认 `roles` / `permissions` / `user_roles` / `role_permissions`。`users.role` 不再参与鉴权（V6-P2-4）。
- **身份不可自报**：`operator` 取自 Token 主体。`client_id` 取自该 Token 的 `api_tokens.client_id`。请求体里的操作者、`client_name` 一律忽略。
- **防重放**：`X-Timestamp`（Unix 秒，UTC）+ `X-Nonce` + `X-Signature`（HMAC-SHA256，覆盖 method、path、body、timestamp、nonce），时间窗 ±5 分钟。同一 `client_id` 的 nonce 在 Redis 里保留 10 分钟，重复 nonce 直接拒绝。
- **HMAC 字节**：方法大写、路径、十进制时间戳、nonce 这四段用换行 `\n` 连成一段，编码为 UTF-8，然后再接上原始 body 的字节。body 为空时，第四段后面仍保留那个换行，后面是零字节。签名是这些字节的 HMAC-SHA256，十六进制小写。无时区的时间按 UTC 解释。
- **高危操作**：`policy:write`、`credential:write`、`ops:trunk-vlan` 需 scope 授权并二次确认。`credential:write` 具体指凭证档案的建、改、停用、resolve，以及交换机对档案的绑定与改绑，见 §7.6.8。`ops:trunk-vlan` 的 dry-run 只读设备，apply 才改配置，见 §二十一。
- **Token 的签发路径（2026-10-20 落地，计划 2-4）**：`POST /api/v1/api-clients` 建调用方（`client_name` 唯一，重名 `409`）；`POST /api/v1/api-clients/{id}/tokens` 签发（`scopes` **必填**、只能取清单内的值，空值与清单外都 `400`；`expires_days` 默认 30、范围 1–365）。**明文 `token` 与 `hmac_secret` 只在签发响应里出现一次**：库里分别存 SHA-256 与 Fernet 密文，`GET /api/v1/api-clients` 只回 `token_count`，审计只记 `client_id` / `scopes` / `expires_at`。scope 清单：`whitelist:write`（开通/停用白名单）、`device:read`（按 MAC 查台账）、`block:write`（解除阻断，接口未实现）、`ops:trunk-vlan`（§二十一）、`policy:write` / `credential:write`（高风险写）。**缺 scope 返回 `403 scope`**，在**验签之后、业务之前**判：先确认「你是谁」，再说「你能干什么」。
- **未做（明确缺口，不要当成已实现）**：Token 的轮换与撤销还没有接口（只能改库），界面也不提供签发入口——2-4 只做「录入路径」；会话用户的 `roles` / `permissions` 仍未灌，所以 `credential:write` 对**会话用户**不生效（§7.6.8、缺口 C6）。
  - **2026-11-05 更正：本条「nonce 在 Redis 里保留 10 分钟」已实现**（审计整改 B2-1）：`main.py` 注入的 `RedisNonce`（`SET NX EX 600`）替换了原来的 `MemoryNonce`——后者只在进程内去重，api 重启后 5 分钟窗口内的旧请求可重放。Redis 不可用时按 §2.4 处理（转 503，**不回退 MemoryNonce**，那会重新打开重放窗口）。「会话撤销」也已落地（§8.7，`DELETE /api/v1/session` + jti 黑名单）；仍属未做的只剩 Token 轮换与 RBAC。

### 8.2 幂等

1. **幂等键只取 body 字段**（`approval_ticket_id` / `ticket_id`）。请求头 `Idempotency-Key` 仅作兼容，与 body 不一致时返回 `400`。
2. 归属是 `client_id`，不是 `token_id`，也不是请求里的名字。Token 轮换不影响幂等；两个系统不能共用一个 `client_name`。
3. 插入成功的一方才执行。`response_body` 为空表示还在执行。
4. 冲突后：指纹不同返回 `409`；响应已回填则原样返回首次的 status 与 body，不重复执行；响应仍为空也返回 `409`，不得把空 body 当成成功。白名单和解除阻断的 `request_fingerprint` 存规范化字符串的 SHA-256，十六进制小写，64 字符。原文不入库。顺序固定：方法大写、请求路径、MAC 先归一化为小写冒号、PUT 的 `status` 小写。各段之间用一个换行 `\n` 连接后再哈希。开通没有 `status`，只有三段。同一 `approval_ticket_id` 先开通再停用，哈希不同，返回 `409`。停用使用新的票据号。开通的重放仍返回第一次的响应。解除阻断按本条。§二十一 不把已经回填的 dry-run 响应当成 apply 已经完成，见第 7 条。
5. 用 `INSERT` 捕获达梦的唯一约束错误，然后按同一规则回查。不写 `ON CONFLICT`。
6. `expires_at` 默认 7 天。清理前若 `whitelists.approval_ticket_id` 或 `block_records.ticket_id` 已经有对应业务行，幂等行可以删；之后同一键重放时先查业务表，查到就返回既有结果，不再插入。查不到则拒绝，要求新的票据号，避免静默再执行一次。
7. 例外仅 §二十一，而且只靠 `op_state` 的条件更新，不靠第二条 `INSERT`。指纹仍只含起点 `switch_id`、`port_ifindex` 和 `vlan_id`，不含 `confirm` 与 `dry_run_digest`。同一 `ticket_id` 只有一行。dry-run 把该行写成 `planned` 并填上 `response_body`。apply 执行 `UPDATE ... SET op_state = 'applying' WHERE op_state = 'planned'`，并且指纹与 `dry_run_digest` 都匹配；影响行数是 1 的一方才写设备。写入方同时持有 Redis 锁，键是 `client_id` 与 `ticket_id`。续租按 §2.4，放在独立定时任务上，每 10 秒一次，TTL 用 `LOCK_TTL`。续租失败就停止写设备。锁还在时，另一支 apply 返回 `409`，响应里带当前 `op_state`，不写设备，也不把 dry-run 正文当成成功。「已经写入」指 `response_body` 里已经有该跳的提交结果。只拿到锁，或只把 `op_state` 改成 `applying`，都不算写入。锁过期且还没有任何跳写入：条件更新回 `planned`。已经有跳写入：条件更新为 `failed`，返回已记录的部分结果，不自动撤回。`applied`、`failed`、`refused` 的重放只返回已记录的结果。抢到 `applying` 之后要重走路径；现场摘要不一致且尚未写入任何跳时，把 `op_state` 改回 `planned`。白名单和解除阻断不使用这条例外。

### 8.3 接口清单

| 方法 | 路径 | 幂等键 | 端口定位方式 |
|---|---|---|---|
| POST | `/api/v1/external/whitelists` | `approval_ticket_id` | — |
| PUT | `/api/v1/external/whitelists/{mac}/status` | `approval_ticket_id` | — |
| GET | `/api/v1/external/devices/{mac}` | — | — |
| POST | `/api/v1/external/ports/unblock` | `ticket_id` | **`port_ifindex`** |
| POST | `/api/v1/external/ops/trunk-vlan:dry-run` | `ticket_id` | 起点 **`port_ifindex`** |
| POST | `/api/v1/external/ops/trunk-vlan:apply` | `ticket_id` | 起点 **`port_ifindex`**，body 另带 `dry_run_digest` |

**外部白名单创建（2026-11-19）**：`POST /api/v1/external/whitelists` 可选带 `authorized_vlan`（整数 1–4094 或 `null`），其值进入幂等指纹；同一 `approval_ticket_id` 换 VLAN 返回 `409 fingerprint`，不重放旧响应。`vlan_source` / `vlan_initialized_at` / `vlan_observed_at` 是系统字段，出现即 `400`。

**内部接口：阻断记录与解除（会话 Token，不走外部 HMAC，2026-10-22 补 W1-1）**

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/block-records` | 阻断记录列表，新的在前。过滤参数 `released` / `switch_id` / `operator_kind` / `limit` / `offset`，`limit` 越界夹到 `[1, 1000]` 而不报 400；`operator_kind` 取值非法给 400 |
| POST | `/api/v1/block-records/{id}/release` | 解除阻断。**原文只来自设备**，接了 `current_config` 就 `400`。`ENFORCE_MODE=off` 一律 `409 enforce_off` 且不连设备 |
| POST | `/api/v1/block-records/{id}/false-positive` | 标误判。只改标记与降级，**不改策略动作、不碰设备** |

**`GET /block-records` 的五条约定**：① `released` 是**库里的释放标记**，不是「端口此刻还关着」——端口当前态由执行端按 `admin_status` 判（`block_effect`），列表层不猜；② `switch_name` 走 `outerjoin`，交换机停用后记录仍要读得出来（名称为空即 `None`）；③ `cmd_sent` 原样回显，它是事后核对「设备上应该是什么样」的唯一依据，不能只在写入时存在；④ `operator_kind` 按 `operator` 前缀分 `manual` / `system` / `cli` / `client`，**没有前缀的才是人**（`NULL` 也算人）；⑤ `operator_source` / `trigger` / `related.audit_id` 从该记录**最新一条**审计里取，批量按 `target_type='block_record' AND target_id IN (...)` 关联（不做 N+1）。审计只留 180 天而记录长期保留，所以 `system:enforce` 行在审计被清后 `operator_source` 是 `null`——那是「不知道」，**不是「没有触发者」**；历史行没有审计，`operator` 本身就是触发者。

**为什么这一条要单独记**：在这个接口之前，`block-records` 只有 `release` 与 `false-positive` 两个 POST——`apply` 之后运维**既核对不了「当时发了什么命令」，也拿不到记录号去解除**，只能查库。二期实测闭环那 4 条记录就是这么看的。

### 8.4 端口定位：ifIndex 为准

- 接口主参数为 `port_ifindex`（整数）。
- 保留 `port_name` 作兼容，但**服务端必须解析为 ifIndex 并校验存在性**，解析不到返回 `404`，**严禁猜测或模糊匹配**。
- 响应回显 `port_ifindex` + `port_name`，便于调用方核对。

### 8.5 示例：OA 审批通过同步白名单

```http
POST /api/v1/external/whitelists HTTP/1.1
Authorization: Bearer <token>
X-Timestamp: 1789045945
X-Nonce: 7f3c1a0e
X-Signature: <hmac-sha256>
Content-Type: application/json

{
  "mac_address": "AA-BB-CC-DD-EE-FF",
  "device_name": "研发部-张三的笔记本",
  "device_type": "Windows Laptop",
  "department": "研发部",
  "owner": "张三",
  "bind_type": "global",
  "approval_ticket_id": "OA-2026-100801",
  "bindings": []
}
```

> `X-Timestamp: 1789045945` 对应 `2026-09-10T13:12:25Z`，响应 `created_at` 是 1 秒后的 `2026-09-10T13:12:26Z`。MAC 入库前归一化为 `aa:bb:cc:dd:ee:ff`。思科点分格式 `aabb.ccdd.eeff` 同样要在入库前转成这一格式。一期只接受 `bind_type = global` 且 `bindings` 为空。`status` 只接受 `active` 和 `disabled`，停用写 `disabled`。

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "id": 1024,
    "mac_address": "aa:bb:cc:dd:ee:ff",
    "status": "active",
    "effective": true,
    "created_at": "2026-09-10T13:12:26Z"
  }
}
```

### 8.6 示例：解除端口阻断

```json
POST /api/v1/external/ports/unblock
{
  "switch_ip": "192.168.1.254",
  "port_ifindex": 5,
  "port_name": "GigabitEthernet0/5",
  "ticket_id": "IT-2026-8831"
}
```

没有 `result = success` 且 `released = false` 的 `block_records` 时返回 `409`，不改端口。`result = failed` 的行不能用来恢复。运行态已经等于该记录当前快照时，把记录标 `released = true`，不再下发恢复命令。`operator` 由 Token 主体回填。`restored` 回显该记录 `snapshot_id` 指向的快照，不回显端口当前值。

### 8.7 人机界面（一期）

一期页面用会话 Token，不用外部 HMAC。任一启用用户可以登录。登录后从右上角用户名打开「修改密码」或「退出登录」。修改密码要填写当前口令、新口令和确认口令，审计不记录口令原文。

**桌面端外壳锁在视口高度（2026-11-23）**：左侧菜单在矮屏上可能比视口高，若外壳按内容撑开，右侧台账会跟着变高，页面级出现一条与表格内部滚动条并存的竖向滚动条。现在 `min-width: 961px` 下 `.shell` 取 `height: 100vh; overflow: hidden`，菜单与主区**各自内部滚动**；窄屏（≤960px）仍走自然页面滚动。**台账的 `ledgerTableHeight` 以 `window.innerHeight` 为下界计算，这个前提与外壳锁定是配套的**——只改其中一边会让「表格正好占满一屏」重新变成「多出/少掉一截」。

**全站视觉纪律（2026-11-28，按 `gemini-frontend-design` 评审）**：只保留两套字族（无衬线界面 + 等宽机器值），`.mono` 从原先只在两处 scoped 定义改为全局生效，IP / 端口名 / OID / 命令不再落进无衬线。正文三档为 `--np-text-body` 13px、`--np-text-title` 14px、`--np-text-metric` 20px；密集端口网格另留 `--np-text-compact` 12px（Dashboard 例外），聚合角标 11px 是格子内标签、不是正文；登录页 22/28/36/40px 与指标卡 40px 不计入正文档位。导语和所有正文一样是 13px，限 `65ch`、行高 1.7，长导语（能力自检约 500 字）靠行宽读，不做成大号 lead；`el-alert` 长标题同档，不许靠加粗和紧行距制造警告感。文字色必须过 WCAG AA：`--np-mute` 由 `#86909c`（白底 3.24:1）改 `#5f6b7a`（5.43:1），amber / green / red / blue-grey 的文字版分别收敛到 `--np-warn-text` `#8a5a00`、`--np-ok` `#1f7a45`、`--np-danger` `#d93026`、`--np-unknown-text` `#4a6883`；**浅色填充与浅色描边（如 `.tl-snmpdown`、端口角色色条）保持原值**，五态语义、§26.7 颜色预算与「灰=不知道 / 红=真不可达」判据都不变。登录页栅格 1.25fr / 0.75fr，避开营销页常见的对半 hero；`prefers-reduced-motion` 覆盖整站动画而不只停菜单和按钮。拓扑画布节点字号 12→13、边标签 10→11、孤儿节点灰 `#86909c`→`#5f6b7a`；**`app.js` 只动这三个视觉参数，没有改坐标、布局或任何判定**。未改 `index.html` 结构：各页导语、告警与操作提示都是现场判据原文，保留原样。

**模板层收敛（2026-11-28 22:59）**：`index.html` 里数百字的 `el-alert title` 改为短标题 + 同字号短句段落，原文逐句保留（IFNET「离线证据覆盖不到，不是缺件」、旧 API 过渡态「别按列表去下发」等判据一字不改）；一键备份、采集副本、端口梳理的提示同样拆成短段。端口工具条的四个筛选条件由四枚按钮改成 `el-select`，并用一条竖线把「筛哪一部分」与「确认 / 标角色」动作分开——四个条件是同一维选择，不该和动作混成按钮墙。**字段绑定、事件、状态标签与所有判定口径不变**；`app.css` 只补 `.role-filter`、`.role-bar-divider` 与短段落间距。

> **★ 2026-11-05 改（审计整改 B0-2 / B0-6 / B2-2）：建表脚本不再内置默认口令。**
> 原方案「空库执行 001_schema.sql 时写入默认界面用户 `admin`，口令是 `admin`」已废除
> （实测哈希可离线验证，且无失败锁定，能碰到 Web 端口即全部权限）。新建库改走
> `scripts/netpulse.sh init-admin`：随机口令只在终端打印一次，不落盘；已初始化的库
> 必须改密或由 DBA 直接更新 `users.password_hash`。同批落地：登录失败限速
>（同 IP+用户名 5 次 / 5 分钟，写 Redis，读失败不阻断但记 warning）、登录成功 / 失败
> 审计（不含口令与 token）、用户不存在时也跑同轮数 PBKDF2（防用户名枚举）、
> 会话 token 升为 `s1.<user>.<exp>.<jti>.<sig>`（jti 纳入 HMAC，`DELETE /api/v1/session`
> 把 jti 拉黑到过期为止，**旧 4 段 token 一律失效**——部署须在维护窗口重启 api）。
> 撤销查询 fail-closed：Redis 不可用时拒绝会话而不是放行。

`users.role` 仍不参与鉴权，角色表还没有灌入。

**「页面不提供阻断」这句话 2026-10-22 起只在「触发」这一层成立**：界面**不提供**手动阻断某个 MAC / 某个端口（阻断只由采集轮的判定产生），也**不提供**隔离 VLAN、trunk 追加或拓扑；但**解除阻断与阻断记录是有的**（W1-1）——那两条是投产后的运维动作，没有它们 `apply` 之后就只能查库。

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/v1/session` | 登录，返回会话 Token。连续 5 次失败后限速 5 分钟（429 `login_throttled`），成功/失败均写审计 |
| DELETE | `/api/v1/session` | 退出登录：把当前会话的 `jti` 拉黑到它本来的过期时刻，前端清本地存储前先调它（2026-11-05 B2-2 新增） |
| PUT | `/api/v1/session/password` | 已登录用户修改自己的口令。必须提交当前口令。当前口令错误返回 `400`，不使会话失效 |
| GET、POST | `/api/v1/credential-profiles` | 凭证档案列表与新建。`kind` 必填，只接受 `huawei`。响应不含任何凭证明文或密文 |
| GET、PUT | `/api/v1/credential-profiles/{id}` | 档案详情与修改。修改不自动改已绑定的交换机（§7.6.4）。**PUT 是部分更新**：只传要改的键；`credential_resolved_at` 不接受请求体写入 |
| POST | `/api/v1/credential-profiles/{id}/deactivate` | 停用。仍被交换机引用时返回 `409` 与引用清单。不删除行。body 可省略 |
| POST | `/api/v1/credential-profiles/{id}/resolve` | 把档案解析到所有引用它的交换机。不连设备，只改本地快照，返回受影响清单 |
| GET、POST | `/api/v1/switches` | 列表与登记。登记只接受 `vendor=huawei`，且 `snmp_profile_id` 必填。响应不含 community 或 SSH 口令 |
| PUT | `/api/v1/switches/{id}/credentials` | 改绑档案。body 带 `snmp_profile_id` / `ssh_profile_id`，写入后立即 resolve。`name`、`ip_address`、`vendor` 不受影响 |
| POST | `/api/v1/switches/{id}/deactivate` | 停用并写 `switches_deleted_log`，不删除行 |
| GET、POST | `/api/v1/switches/{id}/ports` | 列端口、手工写角色 |
| ~~POST~~ | ~~`/api/v1/switches/{id}/ports/{ifindex}/precheck`~~ | **2026-10-21 随 `isolate_vlan` 退场，端点已删除**（§5.2）。原语义：隔离 VLAN 预检（§5.5.1），body `{"vlan_id": N}`，只读设备、只写该端口的三列。**设计与留档见 §5.5 / §5.5.1 / §15.9.2** |
| GET、POST | `/api/v1/whitelists` | 界面上的全局白名单。`source=manual`，不走外部幂等键。POST 可带 `authorized_vlan`（整数 1–4094 或 `null`）；`vlan_source` / 两个时间戳出现即 `400`。GET 的每行含台账派生字段（不落白名单表、join 一次取回）：位置 `last_switch_ip` / `last_switch_port`、终端 `ip_address` + `ip_source` + `ip_observed_at`、**`last_seen`（2026-12-02，最后看到，语义见 §5.3.1）** 与 VLAN 四项 |
| GET | `/api/v1/whitelists/vlan-init/preview` | **只读预演**授权 VLAN 初始化，返回七类计数 + `already_set` + 逐行分类；不写库、不连设备。`refresh_observed`（2026-12-02）与落库口同参数，勾选它 `already_set` 才变成可写 |
| POST | `/api/v1/whitelists/vlan-init/apply` | **按当前位置落库**授权 VLAN（2026-12-02）。body `{confirm: true, refresh_observed?: bool}`；缺 `confirm` → `400 vlan_init_confirm`，同进程已有落库在跑 → `409 authorized_vlan_init_running`。判据与 CLI 共用 `whitelist_vlan.apply_position()`，人工值永不覆盖，默认不重写已有 `observed` 值；返回 `{written,total,refresh_observed,counts}`，`written=0` 不是错误。记一条汇总 `whitelist.vlan_init` |
| PATCH | `/api/v1/whitelists/{mac}` | 补资产属性（`hostname` / `device_model` / `location` / `asset_code` / `remark` 等 9 个字段）与 `authorized_vlan`。**PATCH 语义：只改请求里出现的键**，不传的字段保持原值。`mac_address` / `bind_type` / `bindings` / `status` / `source` / `approval_ticket_id` / `last_switch_ip` / `last_switch_port` / `vlan_source` / `vlan_initialized_at` / `vlan_observed_at` 出现即 `400`——改 MAC 等于换设备，状态有自己的入口，位置与 VLAN 元数据是系统写。**值没变不写审计** |
| PUT | `/api/v1/whitelists/{mac}/status` | 界面上启用或停用 |
| GET | `/api/v1/devices` | 终端台账分页（2026-11-23）。`limit`（默认 200，夹到 `[1, 500]`）/ `offset` / `sort` + `order`（白名单列，非法值 400）/ `query`（MAC / IP / 端口 / 主机名）/ `status` / `switch_id`；返回 `{items,total,limit,offset}`，`total` 是过滤后的全集条数。没有采集时为空 |
| GET | `/api/v1/events` | 告警分页（2026-11-23）。参数同台账，另有 `event_type` / `severity` / `since` / `until`（UTC）；返回 `{items,total,limit,offset}`。**界面必须带时间窗**（默认最近 24 小时）：这张表现场 847 万行且无保留期，全表 `COUNT` 实测 9.7~10.2 秒，「全部时间」是显式的慢查询、界面标注「较慢」。只读 |
| GET | `/api/v1/audit-logs` | 审计列表。服务端筛选 `actor_kind`（`manual` / `system` / `cli` / `client`，非法值 400）/ `action` / `target_type` / `since` / `until`（UTC，格式错 400），分页 `limit`（默认 50，夹到 `[1, 500]`，2026-11-23 从 200 放宽）/ `offset`，表头排序 `sort` + `order`（`created_at` / `username` / `action` / `target_type` / `target_id` 白名单，非法值 400）；返回 `{items, total, limit, offset}`，**`total` 是过滤后的全集条数** |
| GET | `/api/v1/wizard/replicas` | 预览 `W_init`，不写 `COLLECT_REPLICAS` |
| GET | `/api/v1/wizard/replicas/current` | 读当前已保存的副本数 |
| POST | `/api/v1/wizard/replicas` | `confirm=true` 才写入 |
| GET | `/api/v1/block-records` | 「准入 → 阻断记录」页。只读列表，按 `released` / `switch_id` / `operator_kind` 过滤，`limit` / `offset` 分页 + `sort` / `order` 表头排序（白名单列，非法值 400）；**2026-11-23 起响应是 `{items,total}`**（原来裸数组，只能靠「取回条数撞上限」猜截断），返回操作者类别、触发来源与关联的审计/快照号 |
| GET | `/api/v1/timeline` | 「台账 → 操作时间线」抽屉。`switch_id` 必填、`port_ifindex` 可选，倒序聚合 `block` / `audit` / `event` 三类来源（§8.8）。只读，挂 `protected` router |
| GET | `/api/v1/system/switches` | 「系统 → 能力开关」页。只读清单：19 项系统开关的当前配置、生效值、默认值、联动关系与「改动后重启哪些 unit」（§8.9）。凭据类环境变量不在清单内 |
| POST | `/api/v1/block-records/{id}/release` | 页面上的「解除」。服务端读设备后比对快照（§5.6.2） |
| POST | `/api/v1/block-records/{id}/false-positive` | 页面上的「标误判」。不改策略动作、不碰设备 |

**列表分页口径（2026-11-23 统一）**：`/api/v1/devices`、`/api/v1/events`、`/api/v1/audit-logs`、`/api/v1/config-backups` 的 `limit` 夹到 `[1, 500]` 并返回 `{items,total}`；`/api/v1/block-records` 上限 1000（界面按 500 给）、`/api/v1/trap/events` 上限 500，两者同样返回 `{items,total}`。`total` 一律是**过滤后的全集条数**，界面拿它算页数，不许用本页条数代替（`len(items)` 只是这一页）。**告警页的时间窗不是可选优化，是计数可用的前提**：`detection_events` 现场 847 万行、无保留期，全表 `COUNT` 实测 9.7~10.2 秒（直接对表计数与 `select_from(subquery)` 两种写法都测过，一样慢）；带 24 小时 `since` 后 **0.63 秒**。界面默认最近 24 小时，选项 1 小时 / 24 小时 / 7 天 / 30 天 / 全部时间（「全部时间」显式标注较慢）。**别把「加个 total」当成纯前端改动**——大表上的计数代价必须先量。**数据无上界的页（终端台账 / 告警 / 审计 / trap / 阻断记录 / 配置备份）一律服务端分页**，一次全量再前端切页只适用于有界数据（交换机台账 / 凭证 / 白名单 / 端口 / 策略）；以前 `devices` / `events` 写死 200、`config-backups` 默认 50，都是**静默截断**，已撤销。**白名单例外：默认 1000 行，`limit` 可调到 5000**（2026-10-26：白名单涨到 293 条后，200 行的上限把后 93 条静默截掉，页面只显示 200 条且没有任何提示）。`GET /api/v1/whitelists?limit=N` 的 `N` 会被夹到 `1..5000`；非整数返回 `422`（不静默当默认值——那样调用方会以为自己的参数生效了）。前端固定按 5000 取，取回条数撞到上限时页面显式告警（见 §8.7 白名单列表条）。静态页面在 `frontend/static`，Vue 3.5.43 与 Element Plus 2.14.7 用各自锁定包里的浏览器构建。**Vis-network 不在这一期**——它只用于 §二十四 三期拓扑页；二期页面仍然只用 Vue + Element Plus，不要因为 §二十四 的选型提前把它引进来。

**白名单页上的「所在交换机 IP / 端口」不落在 `whitelists` 表里。** 它是采集观测事实，真相是 `device_ledger.current_switch_id` / `current_port_name`，每轮采集刷新；在白名单上存一份副本会立刻与台账分叉（同 §5.1「端口下发的变更不回写 `switch_ports`」的单一真相思路）。列表接口现查现拼 `whitelists LEFT JOIN device_ledger LEFT JOIN switches`，台账没有行、或从没定位成功（`current_switch_id` 为空，即 `mac_flap` 那类）时这两个字段是 `null`——**空白是答案，不是缺陷**，不要补「未知」之类的猜测。同理，这两个字段不接受 `PATCH` 写入。**终端 IP 同理，同样取自台账的 `device_ledger.ip_address`，也同样是 `null` 表示这一轮没采到**（2026-10-26 加）。它是**同一行的第三样观测事实**，不是资产属性：人不能填、不能改，`PATCH` 一并 `400`。

**「资产 → 凭证档案」页**新增在「交换机」之前，分 SNMP 与 SSH 两个分组。SNMP 分组的表单是名称、说明、版本、读 community、写 community；选 `v3` 时读 community 与写 community 两项禁用并置空（§7.6.9.6），改为展开 v3 用户、auth 协议、auth 密钥、priv 协议、priv 密钥。auth 协议只给 `MD5` / `SHA`，priv 协议给 `DES`（标注不推荐）/ `3DES` / `AES-128` / `AES-192` / `AES-256`。**安全级别不单独做输入框**，由已填的 auth/priv 组合推导后在表单下方显示当前级别（`noAuthNoPriv` / `authNoPriv` / `authPriv`），让操作者看见结论而不给出一个能填错的输入项（§7.6.9.2）。SSH 分组的表单是名称、说明、端口、用户名、口令。列表显示引用交换机数与 `revision`，并提供「停用」和「解析到设备」两个动作。「解析到设备」要二次确认，确认框里写明受影响的交换机数量。

**交换机登记表单随之收缩**：名称、IP、型号、SNMP 档案下拉、SSH 档案下拉，共五项。community、SSH 用户、SSH 口令三个输入框移除。SNMP 档案为必选；SSH 档案下拉带一个「暂不绑定」选项，并在选项说明里写清留空的后果是这台设备不参与 CLI 回退、配置备份、隔离 VLAN 与 §二十一。交换机列表新增两列，显示档案名与状态标签。

**「准入 → 阻断记录」页（2026-10-22 新增，W1-1）** 分三块：筛选（全部 / 未释放 / 已释放 + 按交换机）、列表、解除结果对话框。约定五条：

1. **「未释放」不等于「端口还关着」**，页面上必须写这句话。列表读的是库里的 `released` 标记；端口当前态由执行端按 `admin_status` 判（`block_effect`），列表层不猜。
2. **解除的三个布尔分开显示**：`mark_released`（配置已与快照一致）/ `released`（库里真改了）/ `sendable`（补偿草稿能不能照抄）。**合成一句「已解除」是这页最容易犯的错**——`dry_run` 下 `mark_released=true` 而库一行没动，运维会以为端口恢复了。
3. **补偿草稿只显示、不提供发送按钮**。`shutdown` 的补偿 `undo shutdown` 在实测清单内可照抄，PVID / trunk 放行的补偿没有实测，草稿不可发送。点一次解除给草稿、人照着改完再点一次，配置一致才 `released=true`——这条要写在对话框里。
4. **`reason` 与 `untested` 都要翻成人话**。`config_differs` / `device_unreachable` / `device_read_empty` 是判定结论不是网络故障，直接透英文会把运维引去查交换机。解除链路上会抛的七个错误码（`enforce_off` / `block_record` / `block_record_result` / `block_released` / `snapshot` / `switch_not_writable` / `port_name`）**必须逐条有中文文案**，漏一条界面上就露出一句英文。
5. **策略表单里的交换机与端口必须从台账里选**（W1-3）。手打 `switch_id` / `ifIndex` 会把策略挂到另一台设备的另一个口上，而那种错建完之后从界面上完全看不出来。换交换机要清空已选端口，否则上一个台的 `ifIndex` 会静默指向新台的同号端口。策略表的「范围」列也显示成「全局 / 交换机 <名称> / 端口 <名称> / <ifIndex>」，不显示 `global` / `switch` / `port` 这类枚举值。

**白名单页的列与编辑（2026-10-26 新增，同日加终端 IP 列与主机名列）。** 表格按「先认设备、再看位置、最后看状态」排列：`MAC → IP 地址 → 主机名 → 设备名 → 类型 → 型号 → 位置 → 部门 → 使用人 → 资产编码 → 所在交换机 IP → 所在端口 → 最后看到 → 当前位置 VLAN → 授权 VLAN → 备注 → 状态 → 来源 → 操作`，MAC 列与操作列固定在两端，中间横向滚动。**`IP 地址` 与 `所在交换机 IP` 是两件事**：前者是终端自己的地址，后者是它挂在哪台交换机上；同一行并排最容易看错，所以列名分开写、终端 IP 紧贴 MAC（「这台是谁」与「它叫什么地址」是同一个问题的一半）。IP 取自 `device_ledger.ip_address`，按每段数值排序，空值显示 `—`。**`主机名` 与 `设备名` 也是两件事**：主机名是机器自报的名字（`FIN-PC-003`），设备名是运维给这台设备起的名字（「三楼财务打印机」）——前者能对上系统里的账号与设备登记，后者能对上人。两列都留，谁有就显示谁，**谁也不许覆盖谁**。**定位两列用「所在」不用「最近」**（2026-10-26 改）：它们取的是 `device_ledger.current_switch_id` / `current_port_name`，即**当前**定位结果、每轮采集覆盖；写「最近」会让人以为系统里还存着一条历史轨迹——历史表并不存在，只有最新一次。空值是「从没定位成功」，不是「最后一次没采到」。

**「最后看到」列（2026-12-02 加）取 `device_ledger.last_seen`，不是「本次上线时刻」。** 语义是「采集最后一次真的在某台交换机上读到这个 MAC 的时刻」——`collect_store.persist_switch()` 只在当轮 `seen` 集合含它时才刷新，所以在线设备每轮（默认 90 秒）跳一次、离线后停住，正好回答「最后一次发现它工作是什么时候」。**掉线重连不会重新计时**，系统里也没存过那个点（要做得新增字段并在 offline→online 跳变时结算，成本另算），所以列名写「最后看到」而不写「上线时间」：在线行的值一直在变，叫「上线时间」会被读成固定时刻。**不允许回落到 `created_at` 或配置备份时刻**——那会把「登记时间」「读配置的时间」画成「刚看到它」，看着像有数据其实是错的。空值（无台账行 / 台账行从没被看到）显示 `—`，与位置同口径；排序按时刻比而非显示文本比（`fmtTime` 只到秒且不带年份，字符串序跨年就乱），空值当最旧、正序聚最前。现网 915 条中 719 条有值（618 条在 10 分钟内），196 条从未被采集看到。列紧贴「所在端口」，因为「在哪台哪个口」与「几点看到的」是同一批采集结果。

约定三条：
1. **新建与编辑共用同一组 9 个资产字段**（`hostname` / `device_name` / `device_type` / `device_model` / `location` / `department` / `owner` / `asset_code` / `remark`），但只有一个「编辑」入口改它——创建成功后不需要再跑一次编辑。新增表单里的「交换机 IP / 端口」是**只读提示文字，不是输入框**：手填一个位置进去会立刻与台账分叉，而且填错的地方从界面上看不出来。
2. **编辑弹窗只装那 9 个字段**，MAC 以标题形式展示、不给输入框。**前端也不要把整行 `spread` 进请求体**——行里带着 `status` / `last_switch_ip`，后端对这两个键一律 `400`，整行发过去会让「保存」永远失败。
3. **位置为空显示 `—`，不显示「未知」**。理由同 §5.3.1 第 2 条：空白本身就是答案。

**主机名只能人工登记，不做「台账回落」（2026-10-26）。** `whitelists.hostname` 是新增的人可维护字段（`sql/dm8/015_whitelist_hostname.sql`），**不像 `ip_address` / `last_switch_ip` 那样从 `device_ledger` 现查**。三条理由：① `device_ledger.hostname` 虽然存在，但建库至今 **930 行全为空**，`collect_store.py` 明确声明不写它，回落等于永远拿不到值；② 终端主机名从交换机 ARP 表里读不到（ARP 只给 MAC↔IP），要自动获取必须接 DHCP lease、DNS PTR 或 NetBIOS 其中一条，**当前三条都没接**；③ 更关键的是**一致性问题**——一旦回落，编辑弹窗里是空框、列表上却有值，用户会以为「保存没生效」，这比空着更难解释。等终端主机名采集真正落地时，按 IP 那套做法重构（`hostname` + `hostname_source` 两个字段一起返回，并给来源悬浮提示），而不是现在先埋一个半截的回落。**空值不加 `—`**：`—` 是给采集观测列用的（IP / 交换机 IP / 端口），那里空白会被误读成「没采到」；人工字段和设备名 / 型号 / 位置一样留白。

**白名单列表改成常规查询列表（2026-10-26 新增）**：表格上方一条查询条件（关键词 / 状态 / 来源 / 定位 + 重置），首列序号，表头可点正/反排序，底部带总数、页长、页码跳转。约定五条：

1. **一次全量取回、本地筛选 / 排序 / 分页**，不新增查询接口。做成服务端分页的话，每敲一个字就要回后端一次，几百条规模下反而更慢；做法与台账页（`filteredSwitches`）一致。代价是「筛选只作用于已载入的部分」，所以**撞到 5000 上限必须显式告警**（`whiteTruncated`），否则筛选和排序看上去是在全集上做的，其实是残缺的。
2. **三步顺序不能换：先筛 → 再对全集排序 → 最后切页。** 先把数据切成 50 行再排，排出来的只是「这 50 行内部的顺序」，翻一页又重新排一次——那正是「点表头排序没反应」的经典成因。所以列上写 `sortable="custom"`，**不能交给 el-table 自己排**。
3. **`sort-orders` 只给正 / 反两态，不提供「第三次点击取消排序」**（与台账页同一条约定）。第三态取消后回到的是入库顺序，与页面其它地方的「取消 = 重置」语义冲突。取消排序的唯一入口是「重置」。
4. **序号跨页连续**（第 2 页从 21 开始），不按页重排；页长选项 20 / 50 / 100 / 200 / 500，**默认 20**（2026-11-23 全站统一）。判据是「一屏一页」：50 行 × 约 40px ≈ 2000px 必然要滚，那样分页就白分了——分页的前提是这一页能整体看完。
5. **条件一变就回第 1 页**；页码做成可写 `computed` 并用夹子拉回最后一页——停用一条、或把页长改大会让 `page` 越过总页数，越界那页渲染成空表，看上去像「数据没了」。重置要同时清空四个条件、清表头箭头（`clearSort()`，只改 `whiteSort` 不够，箭头是 el-table 自己的状态）并回到第 1 页。
6. **一个数字只说一次。** 标题栏原先的「白名单 293 / 293」已删——分页条已经给「共 293 条」，两处并存时一旦两个数不一样（比如截断或筛选），运维会以为是两个不同的总数。同理，工具条里的「筛选出 47 / 293 条」**只在有筛选时出现**：没筛选时它就是分页条那句的复制品。出现时给的是**比例**而不是两个并列数字，一眼能读成「293 里剩下的 47」，不会被读成「47 加 293」。
7. **页面内不再重复标题；「加入白名单」按钮放查询工具条右端。**（2026-11-28 再次修订；此前是 2026-10-26「卡头 → 页头右侧」）标题这件事由顶栏面包屑「准入 / 白名单」承担：`pageCopy.whitelists.heading = false` 让整块 `<header>` 不渲染——**只藏 `<h2>` 不行**，空 header 自带 margin-bottom 仍留一条缝；`title` 字段必须保留，面包屑要用。卡头早已删除（它没有计数，唯一作用是给按钮找位置）；其余页面的统一处理见第 9 条。按钮从页头挪进 `.table-tools`（`.white-add` 用 `margin-left: auto` 顶到本行最右，合「主操作靠右」口径），与搜索框同一行、不再多占一条页头的高度，页面更紧凑。**工具条必须放在空状态外面**：按钮是本页唯一写入口，空表时也要能登记第一条；这与 §24 全站列表「工具条在 el-empty 外」一致。`title` 仍保留给面包屑；窄屏工具条本来就 flex-wrap，按钮换行后仍靠右，不必再写窄屏专属规则。
8. **「全局生效」这条提示从页头挪进「加入白名单」对话框顶部。** 页头那句「一期只做全局绑定」是对**浏览**的人说的，而浏览没有风险；真正有风险的是按下「加入」的那一刻。措辞落到具体后果（「在任意一台交换机的任意端口都放行，不只是这一台」），不用「全局绑定」这种术语。页头不再有导语，`pageMeta.lead` 为空时模板要 `v-if` 掉那个 `<p>`，否则留一条看不见的空缝。
9. **全局口径：卡头与页头 h2 同名的页面一律收掉 h2（2026-11-28 全页排查）。** 判定口径是**卡头标题去掉计数后与 `pageCopy.title` 同名**，命中 9 页：`topology` / `status` / `events` / `trap` / `policies` / `blocks` / `capabilities` / `audits` / `system-switches`。统一 `heading: false`：顶栏面包屑已经说了页名，页内 `<h2>` 是纯重复；但**只收 h2，导语与带计数的卡头都保留**——导语是操作提示，卡头计数是筛选后的命中数，两者仍在提供信息，和白名单「卡头无信息可留、整条删掉」不同。名字只是相近的不动：`credentials`（卡头「新建凭证档案」）、`backups`（「备份」）、`devices`（「终端」）、`ports`（「端口」）——与 title 不同名，删了 h2 反而让导语悬空。模板上 `heading === false` 且有 lead 时 `<header>` 仍在（只放 `<p>`），lead 也为空时才整块不渲染；`title` 永远保留给面包屑。设备状态页的导语与带计数卡头于同日随后分别整段删除 / 整条删除（见 §26.7），是「导语与卡头保留」的两个个例——页名由面包屑说一次、总数由分页条说一次；其余 8 页仍按本条保留导语与带计数卡头。

**所有列表页统一形态（2026-11-23，用户要求）**：主列表页一律对齐交换机台账页的四个要素——① 表格上方一条工具条（搜索框 + 筛选下拉 + 功能按钮，主操作靠右），工具条放在空状态**外面**，筛选到 0 行时仍能改条件；② 表头点击正/反排序（两态 `sort-orders`、`default-sort` 绑模块级常量、**排序对过滤后的全集生效再切页**；IP 按每段数值比）；③ 分页默认 **20** 行、页长可选 **20 / 50 / 100 / 200 / 500**，跨页勾选靠 `row-key` + `reserve-selection`；④ 有行内操作的列 `fixed="right"`。**服务端分页的页**（终端台账 / 告警 / 审计 / trap / 阻断记录 / 配置备份）排序与筛选一并送后端，字段走服务端白名单（非法列 400，不悄悄回落）；响应缺 `items` / `total` 时**整块不画并显式报错**（D11 同口径：新前端 + 旧后端是真实状态，不能把「没有 total」画成「只有这些」）。**弹窗 / 明细里的小表不纳入**（批量登记明细、副本向导预览、恢复卡等）——它们是单次操作的即时结果，行数有界且需要整表扫读。

**前端静态资源引用带文件时间戳（2026-10-26 新增，`httpapi` 的 `_ui_index`）。** `GET /` 与 `/index.html` 读盘后把 `"/app.css"` `"/app.js"` 改写成 `?v=<文件 mtime>` 再返回，其余文件仍走 `StaticFiles`。起因是一个「改了但看不到」的现场报告：白名单加「IP 地址」列之后，服务端完全正确（`curl` 拿到的 `index.html` 里有这一列、`app.js` 导出了 `ipHint`、接口每条都带 `ip_address`），用户在浏览器里却看不到。`Cache-Control: no-cache` 只保证「请求了就必须回源校验」，**管不了「根本不发请求」**——已打开的标签页、前进 / 后退、恢复会话都不会重发请求，页面上跑的仍是旧的 `app.js`。而没有构建步骤的项目里 `index.html` 与 `app.js` 是两个独立请求，靠全局属性名约定耦合，**新旧两代文件配在一起的表现是「整块列表空白」而不是一句刺眼的报错**，很容易被误判成后端挂了。带上时间戳后，文件一改 URL 就变，浏览器手里没有新 URL 的副本，绕不过去。**`/vendor/` 下的引用一律不动**：那是锁定版本的第三方库，跟着时间戳走等于每次全量重下，把长缓存的意义抹掉——单测 `test_index_links_carry_a_file_stamp` 同时守这两面。

**台账列表默认按 IP 正序，表头可点正/反排序（2026-10-22 新增）。** 约定三条：① 初始排序是 **IP 正序**，而不是 `id` 正序——`id` 是入库顺序，运维在台账里找一台设备的第一句话通常是「这台 IP 在哪一行」；② 表头点击只在**升序 / 降序两态**之间切换，**不提供「第三次点击取消排序」**：取消后回到的是 `GET /switches` 的返回顺序（`id` 序），与「默认 IP 正序」互相矛盾，多一个状态只会让表看起来乱；③ **IP 必须按每段数值比较**，不能按字符串——字符串序里 `192.127.241.11` 排在 `192.127.241.5` 前面，那样「按 IP 找邻居」就不成立。其余列的空值排序键统一取最小值（字符串空串、时间戳 0），未探测 / 未采集的行正序时聚在最前，比散落在中间好认；「顶层」这类合成列按 `顶层 > 不做准入 > 普通` 定序。排序是**纯前端**行为：不新增接口，不改 `GET /api/v1/switches` 的返回顺序，也不影响批量选择的集合（选择按 `row-key` 而不是按行号）。

**告警列表的字段契约（2026-11-24）。** `/api/v1/events` 的 items 必须带齐 `detection_events`
的展示列：服务层直取 `ip_address` / `ip_source` / `source_channel` / `handled`，端点层用
`switch_brief_map` 补 `switch_name` / `switch_ip`（与 trap 事件端点同构，**不把 join 塞进
`page_events`**）。三条约束：① 派生列不进排序白名单（`sort=switch_name` 给 400，按
`switch_id` 排已够）；② 查不到设备（已物理删除 / `switch_id` 为 `NULL`）时派生键为 `None`，
**行照常返回**，前端退回 `#id` 或「—」；③ 新增键只加不删，旧前端不受影响。`ip_source`
至今无写入点、`ip_address` 目前只有 `ip_mac_conflict` 会写——**如实透传，不在序列化层补默认值**。
类型列中文映射覆盖全部 20 种（判定 7 / 投递 5 / 隔离看护 8）：新增 `event_type` 必须同步
前端 `eventLabels` 与筛选项，否则页面上直接露出英文原串；`enforce_skipped` 的原因码有多种，
中文不写死归因，统一「原因见详情」。

**列表空态必须回答「为什么空」（2026-11-24，告警页先落地）。** 空列表有两种完全不同的成因：
真的没有符合条件的数据，或者采集停摆导致根本没有数据来源。三条规则：① 采集停摆时**不在页内
重复画横幅**——框架层 `.stale-banner` 每页都显示，页内只把空态文案换成「采集已停摆（见顶部
提示）——空列表不等于没有事件」；② `never_collected`（从未采集过）是顶部横幅没覆盖的态，
页内给一条 info；③ 判据复用 `/api/v1/collect/freshness`，**不新增接口、不加常驻轮询**
（`refresh()` 每次切页已刷）。

**告警列表默认只看「可定位」的行（2026-11-24，信噪比）。** `page_events(located=…)` /
`GET /api/v1/events?located=1|0`：`1` 只留 `switch_id` 非空，`0` 只留空，不带则不过滤。
理由是现场的分布——近 24 小时 131527 行里只有 **4857 行（3.7%）带交换机**，
其余 96% 是 `uplink_only` / `multi_port_same_switch`：**MAC 只在本机非终端口
（上联/下联/管理口/聚合干道）上被看到，物理上不存在接入端口**（`settlement` 的
`place is None` 分支，只写 `reason` 不写位置）。按时间倒序时它们与有效告警是 26:1，
一页 20 行里连一条能处置的都翻不到。四条口径：

1. **界面默认带 `located=1`**，筛选栏给「含未能定位」开关，勾上才不带该参数。
   `located=0` 是「所有 `switch_id` 为空的行」，**不止** `uplink_only`——没有位置的
   `offline` 也在这一档，不要把它当成「uplink_only 专属」的过滤。
2. **「—」和「未定位」必须印成两种东西**：位置列对这两类成因码印「仅上联可见」/
   「同台多端口」，其余空值仍是「—」。混成一个符号，运维会以为采集漏了字段。
   判据只看 `detail`（= 写入侧的 `reason`），**不从 `switch_id` 反推**。
3. 类型与详情列对这两个纯枚举值翻中文；`detail` 的翻译**只做等值映射**，
   不猜其它原因码的语义（`enforce_skipped` 的 reason 有多种，翻译它等于替归因）。
4. 空态在未勾选时必须指出路口：「只在上联/干道可见的那批不在默认视图里」——
   否则默认视图为空会被读成「系统没告警」，与上一条空态规则同源。

真库实测（2026-11-24）：默认档 4870 条、每条都带交换机名与端口；未定位档 127070 条。

---

### 8.8 自动动作审计语义（2026-11-23）

`audit_logs` 是「谁在什么时候做了什么」的唯一账本。人工动作一直有审计；**自动阻断下发
（`apply`）2026-11-23 起也写**，让审计页能回答「这个口是谁让它断的」，而不是只靠
`block_records` 猜。

**actor 命名（`audit_logs.username`）**

| 类别 | 取值 | `ip_source` |
|---|---|---|
| 人工 | 真实用户名 | 必填 |
| 系统自动 | `system:<组件>`：`enforce`（阻断下发）、`isolate_watch`（自动恢复/升级）、`maintenance`、`config_push` | `NULL` |
| CLI 脚本 | `cli:<工具名>` | `NULL` |
| 外部客户端 | `client:<client_id>` | 请求源 |

`ui-console` 是界面内部 client_id，**不是 actor，不许写进 `username`**。

**什么进审计**：真正尝试过改设备/系统配置的动作。自动阻断成功写 `block.apply`、
失败写 `block.apply_failed`；自动恢复/升级沿用 `isolate.auto_restore` /
`isolate.auto_shutdown`（失败补 `_failed` 后缀）。**判定与拒绝不进**——
`unauthorized`、`enforce_held`、`skipped_*`、`firmware_not_tested`、`409/400`
留在 `detection_events`（它们一天可能几十万条，进审计会把账本冲掉）。

**detail 统一形状**（`audit_logs.detail`，不加列）：

```
request_id    本轮 poll 的 token / 票据号 / uuid
trigger       periodic | trap_probe | manual
operator_source  动作主体之外的真实触发者（如 system:collect）
block_record_id / policy_id / switch_id / port_ifindex / port_name
mac_address / action_taken / commands / snapshot_id / result / reason
```

**`block_records.operator` 与触发者分开**：新行一律 `system:enforce`（动作主体），
触发链（`system:collect` / `system:isolate_watch`）只进审计 detail 的
`operator_source`；历史行的 `system:collect` **不回改**。

**两条硬约束**：
① 审计写入包在 **SAVEPOINT** 里（`begin_nested` 必须在 `add` 之前开）——
审计失败只回滚审计，**绝不许把同事务里的 `block_records` 一起回滚**
（设备已经被改，库里不能没有记录）；失败通过 `task_runs.message.audit_errors` 可见。
② 同一 `request_id` + 同一 `block_record_id` 只写一条；跨轮重下发（端口漂移后再隔离）
是新动作，必须有新审计行。

**保留期 180 天**（2026-11-23 用户拍板）：`audit_logs` 由 `status_maintenance`
班车新增的 `audit_purge` 步骤清理，形态与 `trap_events_purge` 相同——自己写一行
`task_runs`、0 行删除也记、失败不抛给父任务。**不 DROP PARTITION**：
分区是自然月、保留期是 180 天滚动，二者不对齐。删除前不做归档导出。

**查询侧（2026-11-23 批次 2）**

- `GET /api/v1/audit-logs` 的 `actor_kind` 与写入口径同一个前缀判定
  （`audit_actions.actor_kind_of` / `actor_condition`），**没有前缀的才是人**，
  `username IS NULL` 也归人工。`total` 必须先计数再切页——前端拿它算页数，
  不能用 `len(items)` 代替（那只是这一页）。时间窗把入站 aware UTC 归一到
  naive UTC 再比，与库里的时间列同口径。
- 「台账 → 操作时间线」（`GET /api/v1/timeline`）**不合并三态**：`source` 原样
  下发 `block` / `audit` / `event`。`audit_logs` **没有 `switch_id` 列**，审计只能
  经阻断记录关联进来（`target_type='block_record' AND target_id IN (...)`，批量
  一次查完）；policy 级审计首版不进时间线（归不到某一台）。`detection_events`
  只取 `isolate_applied` / `enforce_sent` / `enforce_failed` / `block_drift` 四类，
  且必须带 `created_at` 下界（本页记录最早时刻；无记录时最近 30 天）。
- 迁移 **`029_event_switch_index.sql`** 给 `detection_events` 加
  `(switch_id, created_at)` 本地索引（**唯一一处 DDL，不动列、不动表**）：
  840 万行按台过滤不能扫整个时间分区。
- **「记录在、审计缺」是正常状态**（审计 180 天、记录长期），界面与接口都必须
  把它显示成「不知道 / —」，**不许写成「没有触发者」**，也不许把空态写成
  「什么都没发生」。

### 8.9 系统能力开关清单（2026-11-23）

开关散在 `/etc/netpulse.env`、`.runtime/collect_replicas.json` 与代码默认值三处，
默认口径又分「默认开、`=0` 才关」「默认关、只认 `=1`」「不配时跟随另一个开关」。
运维要回答「为什么插拔不加速了」「为什么告警变少了」得翻三个文件再拼——本页把
**当前生效值**一次说清。

**入口与接口**：「系统 → 能力开关」（`GET /api/v1/system/switches`，挂 `protected`）。
**只读**：不改环境、不写运行参数、不连设备。清单是 `system_switches.overview()`
里的**显式白名单**，`APP_MASTER_KEY`、数据库口令等凭据变量永远不会被读进来
（单测 `test_system_switches.py` 钉住「哨兵值不出现在响应里」）。

**三个层次，缺一不可**：

| 字段 | 含义 |
|---|---|
| `raw` / `raw_text` | 环境或运行参数里的原文；没配就是 `null` / 「未配置」 |
| `effective` / `effective_text` | 真正生效的结果（跟随关系已算完） |
| `default_text` | 没配置时代码会怎么走 |

**「未配置」不等于「关」**：`TRAP_TRIGGERED_PROBE` 未配置时跟随 `ENFORCE_MODE`
（`dry_run`/`apply` 为开、`off` 为关），所以页面必须同时显示
`raw=未配置` 与 `生效=开（跟随 ENFORCE_MODE=apply）`。`P` / `W` 的 `raw` 只在
`source=stored` 时有值——回落值不当「配置原文」，否则「没人确认过」会被读成
「确认过这个数」。

**当前 19 项，分 6 组**：采集与容量（`SNMP_COLLECT_ENABLED`、`COLLECT_PERIOD_SEC`、
`COLLECT_REPLICAS`、`SNMP_PROBE_ENABLED`、`LOAD_POLL_ENABLED`、`LOAD_POLL_EVERY`）、
准入与阻断（`ENFORCE_MODE`、`ENFORCE_DISPATCH`、`TRAP_TRIGGERED_PROBE`、
`CONFIG_PUSH_ENABLED`）、Trap 接收（`TRAP_LISTENER_ENABLED`、`TRAP_LISTEN_PORT`）、
设备状态与通道（`STATUS_DASHBOARD_ENABLED`、`ICMP_PROBE_ENABLED`）、
写入与并发安全（`NETPULSE_HOST_LOCK`、`COLLECT_TERMINAL_ONLY_LEDGER`、
`COLLECT_EVENT_DEDUPE`）、接口边界（`NETPULSE_MANAGED_CIDRS`、
`NETPULSE_WEBHOOK_ALLOW_CIDRS`）。**加新开关时三处一起改**：读取点、
`system_switches.py` 的清单、本节的分组说明——只加环境变量不加清单，
就是下一个「页面上找不到的开关」。

**联动必须由服务端给出，前端不推导**（`coupling` 数组）。几条容易踩的：

- `TRAP_TRIGGERED_PROBE` ↔ `ENFORCE_MODE`：前者未配置时跟随后者；显式 `0`/`1`
  覆盖联动（`=1` 在 `off` 下也强制开）。
- `SNMP_COLLECT_ENABLED=0`：beat 不注册派发器 ⇒ 没有周期轮 ⇒ 无判定、无可用性
  样本；trap 探测请求 30 秒后过期，插拔加速**实际失效**（即使它显示「开」）。
- `CONFIG_PUSH_ENABLED` **故意与 `ENFORCE_MODE` 解耦**（§21.6.7）：配置下发是人工
  发起的另一条路径，不要绑定。
- `STATUS_DASHBOARD_ENABLED=0` 只让接口 404/页面不可用；`status_rollup`、清理与
  摘要仍按 600 秒班车跑（§26.2）。
- `NETPULSE_HOST_LOCK=memory` 只在单副本部署下安全；没有 `off`。

**重启语义**：环境变量只在进程启动时读一次，清单逐项给出「改它要重启哪些 unit」；
**`P` 例外**（每轮结算现读，改它不用重启 beat），`W` 还要单位里的
`--concurrency` 跟着改。页面只显示，不提供修改入口——写运行参数仍走
「采集副本」向导或改环境文件。

**按策略生效的自动动作不在本页**：白名单自动恢复、连续 N 次升级 shutdown 是
每条策略自己的开关，见「准入 → 策略」；本页在备注里显式指向那里，不复制一份。

## 九、 厂商适配

第一版只实现华为 VRP。纳管只接受 `vendor = huawei`。其他品牌的请求返回 `400`，不入库。Netmiko 的 `device_type = huawei_vrp` 由代码按 `vendor` 选定，不作为请求字段，也不另加列。**（2026-10-14 更正：原文写的是 `device_type = huawei`，实测应当是 `huawei_vrp`——见 §十五 写入类操作实测。`huawei` 是 Netmiko 的另一个 platform，两者模板不同，写入路径的 driver 行为也不同。）**凭证档案的 `vendor` 同样只接受 `huawei`，且只能被 `vendor=huawei` 的交换机引用——不为其他品牌预留档案行，以免档案列表里出现当前用不上的凭证。

| 厂商 | Netmiko `device_type` | MAC 主路径 | MAC 的 CLI 回退 | 验证 |
|---|---|---|---|---|
| 华为 VRP | `huawei_vrp` | **两级 SNMP**：① 基础 community 上的 `dot1qTpFdbPort`（索引 `dot1qFdbId` + MAC）；② 华为私有 `hwdbDynFdbTable`（`1.3.6.1.4.1.2011.5.25.42.2.1.3`，列 4，索引 = MAC6+VLAN+VSI 名，见 §4.3.2）。端口映射优先 `hwL2IfPortIfIndex`，否则 `dot1dBasePortIfIndex`。`community@vlan` 为空不单独触发 CLI。**按 `switches.mac_source` 在这两级与 CLI 之间分叉，见 §4.3.1**。⚠ 现场 S5720 / V200R010 与 S2700 / V100R006 走的都是第 ② 级，第 ① 级的标准表在 agent 树里不存在 | `display mac-address`，由 ntc-templates 的 `huawei_vrp_display_mac-address` 解析 | V200 / V100：**样本已取 + 模板已复核**（416 条，四列齐全，缺端口 0 / 缺 VLAN 0），2026-10-15 N3 再补 10 种固件同样全过 → **共 11 种固件过门槛**；V600R023C00SPC500：**样本已取（10-13）但模板吃不下**，该族不得进 CLI 回退 |

**SSH 算法前置条件（V7 实测后新增，必须写进纳管检查）。** CLI 回退、配置备份、`isolate_vlan`、§二十一 全部依赖 SSH，而 SSH 的第一步是 KEX 协商——**协商不上，下面全部不可用，而且报错发生在登录之前，不会提示「口令错了」**。设备侧只提供的算法必须与 paramiko 3.5.1 的 KEX 表（§1.6）有交集，交集为空就要在纳管前发现，而不是等到采集时才发现。

| 设备实测 | 提供的 KEX | 能否用 |
|---|---|---|
| S5720-52P-LI-AC / V200R010C00SPC600 | 仅 `diffie-hellman-group-exchange-sha1`、`diffie-hellman-group14-sha1` | **paramiko 5.x 交集为空，不可用**；paramiko 3.5.1 可用（实测连接成功） |

**纳管时就要做 SSH KEX 预检**（只建连、不断连，不执行任何命令），并把它作为该设备 `mac_source` 探测的前置：SSH 连不上时 `mac_source` 不可能探测成 `cli`，此时按 `unknown` 处理并直接报「SSH 不通」，不要再浪费一轮去试 SNMP 回退。预检结果与 §4.3.1 的 `mac_source` 一起呈现，不另建一张表。

**`ssh server key-exchange` 不作为解法。** 华为确实有这条命令可以配置服务端 KEX 算法列表，但公开的命令参考覆盖的是 **V200R024 及以后**的机型（S7700 V200R024C00 等）。**V200R010 是否支持未经验证**，且现场禁止改动设备配置，因此本方案不依赖它。

> CLI 列是回退，不是主路径。分页用该驱动的 `screen-length 0 temporary`，不自写分页状态机。验证责任在 §15.1。`pf::Switch::Huawei` 的 RADIUS / CoA 不采用。

**隔离 VLAN**：**`port default vlan N`。**

> **⚠ 2026-10-17 订正：原文写的是 `port access vlan N`，该命令在华为 VRP 上不存在。**
> 真机实测（`.26` / S5720-52P-LI-AC / **V200R010C00SPC600**，接口视图打 `port access ?`）：
> **`Error: Unrecognized command found at '^' position.`**
> 同一视图 `port ?` 列出的关键字族是
> `bridge` / **`default`** / `description` / `discard` / `link-flap` / `link-type` /
> `mux-vlan` / `negotiation` / `priority` / `vlan-mapping` / `vlan-stacking`——**没有 `access`**。
> `port default vlan ?` 则给出 `INTEGER<1-4094>  VLAN ID`。
>
> **错因：`port access vlan` 是思科 IOS `switchport access vlan` 那一族的语法，被写进了华为 VRP 一节。**
> 而本文档 §七 的快照解析、§5.6 的字段名、以及设备上真实存在的配置行**全都是 `port default vlan`**——
> 所以这一行**与全文其他各处本来就自相矛盾**，只是一直没人拿它上真机验过。
>
> **为什么这不是笔误级别**：§15.9 第 2 条已实测「Netmiko 对不存在的命令**不抛异常**」。
> 照原句实现，执行器会拿到一个**没有 `Error:` 的回显**、把失败判成成功，
> 而设备上什么都没变——正是本文档反复警告的那个失败模式。证据见 §15.9.2。

只对 `link_type = access` 且没有 voice VLAN 的端口下发。trunk / hybrid 口拒绝，不先改成 access。`shutdown` 优先是 `ifAdminStatus = down(2)`，不是 CLI。

**ARP 的 CLI 回退**：`display arp`。

**TODO（后期，本版不实现）**：思科 IOS/IOS-XE、思科 NX-OS、H3C Comware、锐捷 RGOS、中兴交换机。这里不写它们的 `device_type`、MIB 上下文或命令。海康摄像头不是交换机，不登录，后期也不作为交换机适配。

**共识要点**：阻断下发**不保存配置**，设备重启后端口自动恢复。任何会话都不得调用 `save_config()`。唯一会保存启动配置的是 §二十一，而且只保存读回已经成功的那一跳。

---

## 十、 SSH 调度器与容量规划

### 10.1 调度规则

- 所有采集 worker 共用一个 `collect` 队列。不按 IP 哈希分队列。
- **per-host 锁**（Redis，带持有者标识、续租和 `LOCK_TTL`）：同一交换机同时只有一个会话。续租在独立定时任务上，不在被 Netmiko 或 SNMP 堵住的线程上。续租失败则停止写设备。阻断和 §二十一 都等待锁，不取消正在运行的采集。超时先关 SSH 再解锁。运维任务一次只锁当前这一跳，写完或失败后释放，再处理下一台。
- **队列**：采集走 `collect`，阻断走 `enforce`，上联 VLAN 追加走 `ops`。同一 `worker-enforce` 镜像里两个进程，一个只消费 `enforce`，一个只消费 `ops`。不新增镜像，不自动改副本数。不把 `ops` 算进 `K_ssh`，也不因此改 §2.2、§2.3。
- 只调度 `is_active = true` 且 `vendor = huawei` 的交换机。
- **超时与「可达性门控」（2026-10-29 修订：撤销自动熔断）**：`CIRCUIT_FAILS`、`circuit_open()`、`backoff_seconds()` 全部删除。每台的采集任务在拿到 per-host 锁之后、走任何一列之前，先做**一次**门控：`/usr/bin/ping` 一个包（1 秒）→ SNMP GET `sysUpTime.0`（`1.3.6.1.2.1.1.3.0`，超时 4 秒、重试 1 次）。
  - 两者都通过：继续本轮完整采集，按原样结算。
  - ICMP 通、SNMP 不通：终态 `unreachable_snmp`，**不 walk**。
  - 两者都不通：终态 `unreachable`，**不 walk**。
  **`last_error` 必须同时写两条通道的结论**（2026-10-30，A6）：形如
  `icmp_failed: exit=1; snmp_get_failed: sysUpTime.0 无响应`。只留 `icmp_failed`
  会让事后归因以为「只是 ICMP 被禁/丢包」，把「设备真的关机」读成误报——
  2026-10-30 分诊 13 台 `unreachable` 时只能靠事后补查 `sysUpTime` 才分辨出来。
  **状态本身仍按 SNMP 为准**：这条只影响错误文案，不影响 `state` / `reason`。
  门控最坏约 9 秒，取代了「一台关机设备每轮吃掉最长 60 秒超时」——**这才是这项机制的全部收益：不是少采，是别把工人位花在注定读不回来的设备上**。
  **不许做成跨轮状态**：没有闩锁、没有退避、没有「熔断后不再试探」。两条硬理由：① 现场有一批交换机按班次每天只开 8 小时，跨轮闩锁会让它在关机 16 小时后仍被跳过，**恢复后第一轮采不到**（2026-10-29 用户拍板：采集只能因设备更替而人工停采，不许自动停）；② 被跳过的轮次不进可用性分母，8 小时在线的设备会显示成 90% 以上甚至接近 100%，而事实是 33.3%（§26.3 的算例）。门控只在**这一轮**内生效，下一轮从零开始，所以**恢复上界是一轮 `P`（默认 90 秒），不是 `min(P × 2^k, 15 分钟)`**。
  `CollectRuntime.fail_counts` 保留为**只读指标**（连续失败次数，只用于日志与看板排序），不参与任何调度决策。
  停采是唯一的跨轮开关，且只能人工操作（§26.4）：`switches.collect_paused = 1` 的设备不进本轮分母、不投递任务，`miss_rounds` 不增不减。它走独立接口，**不走 `deactivate`**——后者写 `switches_deleted_log` 且没有恢复入口。
- **Netmiko 为同步阻塞库**：只在 Celery worker 里用，且只用于 CLI 回退、配置备份、`isolate_vlan` 和 §二十一 的逐跳追加。正因为阻塞，所以不做会话抢占。SNMP walk 超时只结束这一次请求；有 SSH 套接字时才先关套接字再解锁。

### 10.2 并发度容量表（V6-P0-1）

```
W ≥ Σ(T_round,i) / P
```

`T_round,i` 的定义在 §2.1。下表是 **CLI 回退包络**，不是 SNMP 主路径的建议配置。数字沿用 V6 已核算的结果：每台每轮一次 MAC SSH，`T = 4s`，`K(P) = 1 + P/1800 + P/3600`，包络内 `T_round = T × K(P)`，占用率不超过 70%。SNMP 主路径的副本数按 §2.5 的工时相加，不把 `T_snmp` 乘上 `K_ssh`。样本不够前，向导初值 8 / 18 / 48 不是这张表的替代，也不是建议 `W`。

| 规模 N | P | K | 理论下限 W | **建议配置** | S | 占用率 |
|---|---|---|---|---|---|---|
| 20 | 60s | 1.050 | 1.40 | **2** | 42s | 70% |
| 50 | 60s | 1.050 | 3.50 | **5** | 42s | 70% |
| 200 | 90s | 1.075 | 9.56 | **14** | 61s | 68% |

超过 200 台不给建议配置。全网 CLI 回退时，把 N、实测会话秒数和实际 `K(P)` 代入包络，确认 `S ≤ P` 之后再做 §15.2。通过之前没有可对外的 W。SNMP 主路径超过 200 台同样不给建议值，按 §2.5 的 `T_p95` 核算。

ARP 改走 CLI 时，先按 §2.2 合并进同一次 SSH，用实测 `T_merge` 重算，不要把全网 K 写成 2.2。只有合并不了的设备才 `K_i += 1`。SNMP 仍然是控制 SSH 会话数的主要手段。

LLDP（30 分钟）与配置备份（1 小时）已经在 `P/1800` 与 `P/3600` 里。周期一改，K 跟着改，上表作废。

**VLAN 表不在任何一张容量表里。** `dot1qVlanTable` 走一遍在这台现场设备上要 65–79 秒（4094 行，见 §5.5），放进任何一张表都会把结论彻底带偏。§5.5 已改为按 VLAN 定点 GET（< 1 秒），且 §4.3 的采集路径**不读**这张表。`T_round`、`T_snmp`、`Load`、`W_rec` 都不含它。`mac_source = 'cli'` 的设备额外计入的只是那一次 SSH 会话，**不含** VLAN 表的读表时间。

---

## 十一、 部署形态

| 容器 | 职责 | 备注 |
|---|---|---|
| nginx | 静态资源 + 反向代理 | |
| api | FastAPI | 多副本 |
| worker-collect | 采集/对账 | 常驻。份数是 `COLLECT_REPLICAS`（§2.5）。任务结束不注销。全网 CLI 回退时，已生效的份数不得低于 §10.2 包络 |
| worker-enforce | 同一镜像两个进程：一个只消费 `enforce`，一个只消费 `ops` | 不新增镜像。trunk 的 SSH 不占住阻断进程。两者都等待 per-host 锁，不抢占正在运行的会话 |
| beat | 定时调度 | **单实例**（否则任务重复） |
| trap-listener | UDP 162 | 需 `NET_BIND_SERVICE` 或 host network |

**主密钥管理**：`APP_MASTER_KEY` 经环境变量/Docker Secret 注入，用于 Fernet 加密 SNMP community、SSH 口令与 HMAC 签名密钥；支持双密钥并存轮换。

### 11.1 单机部署（systemd，开发/验收形态，2026-10-30）

上表是**目标生产形态**（容器、api 多副本、worker-collect 按 `COLLECT_REPLICAS` 分份）。**开发机与验收环境是单机 systemd**，unit 落在 `scripts/systemd/`，装到 `/etc/systemd/system/`：

**数量已经不再是「三个」**（2026-11-27 复核为七个）：`netpulse-enforce-worker` 早就建了但一直漏记在本表之外，`netpulse-maintenance-worker` 是 2026-11-04 容量第 2 步新增的，`netpulse-ops-worker` 是 2026-11-07 新增的，`netpulse-trap-listener` 自 2026-11-27 起纳入脚本统一管理。**下表就是当前装机该有的全集**，`scripts/netpulse.sh` 的 `SERVICES` 数组必须与它一致——少列一个 unit 的装机步骤等于「那个队列没人消费」或「接收端不工作」，而现象只是「某类任务从不出现」或「trap 一条不收」，与「服务没装」一样难查。

| unit | 命令 | 关键参数 |
|---|---|---|
| `netpulse-api` | `.venv/bin/python -m netpulse.main` | `NETPULSE_PORT=8080`；`TimeoutStopSec=180`（请求处理余量；原「手工轮在工作线程里」的用法 2026-11-03 已删除） |
| `netpulse-worker` | `celery -A netpulse.celery_app worker -Q collect --pool=prefork --concurrency=10 --prefetch-multiplier=1 --max-tasks-per-child=100` | **`--pool` 必须是 `prefork`（2026-11-04，容量第 1 步）**：SNMP 走表是纯 Python CPU（ASN.1 编解码 + `SnmpEngine()` 构造），`threads` 下全被 GIL 锁在单核——实测 6 台并发加速比只有 **1.28×**，19 并发单台约 62 秒、撞 `COLLECT_TIMEOUT_SEC=60`，旁路列整块被丢。换 prefork 后 10 台并发 **7.16×**（串行 45.3s → 墙钟 6.32s）。**`--concurrency` 是进程数、必须与 `W`（§2.5）相等**：派发器按 `room = W − inflight` 认领，`W` 大于实际进程数会让多出的任务在 broker 里排队、`inflight` 租约到点被 `reap` → 重复派发。**`--prefetch-multiplier=1`（2026-11-03）**：beat 每 10 秒投一次看门狗，默认预取会让跑长任务的子进程囤住后续消息、另一个空转，投递延迟被拉到任务时长。**`--max-tasks-per-child=100`**：prefork 子进程长跑会攒内存与句柄，每 100 个任务回收一次（发生在任务之间，不影响在跑的那台）。**换 prefork 必须同时有 `worker_process_init` 清 Redis 客户端**（`host_lock.reset_clients()`）——否则 10 个子进程共用 fork 前那一批 socket，协议错乱只在并发起来后才出现。**★ `netpulse.status_maintenance` 已从本队列移出（2026-11-04，容量第 2 步）**，见下面 `netpulse-maintenance-worker` 那行 |
| `netpulse-enforce-worker` | `celery -A netpulse.celery_app worker -Q enforce --concurrency=2 --hostname netpulse-enforce@localhost` | SSH 任务不能被采集进程挤占，所以**阻断单独一个 unit**（§5.6.1）。`ENFORCE_DISPATCH=inline` 时它仍然空转，是否启用由部署决定；本机 2026-11-27 为 `active` + `enabled`。**别把「装了但没起」自动当成缺陷，也别擅自 enable/stop** |
| `netpulse-maintenance-worker` | `celery -A netpulse.celery_app worker -Q maintenance --pool=prefork --concurrency=1 --prefetch-multiplier=1 --max-tasks-per-child=20` | **2026-11-04 新增（容量第 2 步）**。原来 `status_maintenance` 挂在 `collect` 队列，unit 注释写的是「低频轻任务，不值得为它单开一个 worker」——**那句被实测推翻**：按 celery 自报的 `succeeded in`，prefork 落地后（14:54 起）16 次整班全在 **55.8~150.6 秒**，每 600 秒一班，于是每 10 分钟有一个采集槽被它占住 1~2 分钟；而派发器的 `room = W − inflight` **只数 `poll_switch` 的 claim**，看不见这个占用者。**`--concurrency=1` 是有意的**：滚动幂等、不在关键路径上，多开槽只会同时把达梦连接池与 `switch_status_history` 的行锁压上去。`--max-tasks-per-child=20` 是因为 `rollup_hours` 一次把 7 天内全部 `5m` 行读进内存（**实测 38,970 行**，2026-11-04；§26.6 那个 15.5 万是「全天在线」的上界口径，两者别互填），长跑不回收 RSS 就停在那个峰值。**`TimeoutStopSec=300`**（单班上界 150.6 秒的 2 倍；**不要照抄采集的 420**——这一班被 KILL 只是「这次没滚完」，下一班重算整桶会补上）。**任务开头有 `netpulse:maintenance:busy` 短锁**（TTL 1800 秒 > 单班上界）：拿不到就跳过并写一行 `task_runs`，**不排队**；Redis 读不到时**照跑**并在 `message.guard` 里写 `degraded`。上线用 `scripts/deploy-maintenance-worker.sh`：**必须先自检 `task_routes` 与 beat 的 `options.queue` 同值、再重启 beat**（`beat_schedule()` 在 import 时求值一次，只装 unit 不重启 beat 就是「新 worker 在听 maintenance、beat 仍投 collect」，两边都不报错） |
| `netpulse-beat` | `celery -A netpulse.celery_app beat` | 单实例；`--schedule` / `--pidfile` 落 `backend/.runtime/`。**2026-11-03 起只当看门狗**（固定 10 秒投 `collect_tick`，节奏由 Redis `due` 键定） |
| `netpulse-ops-worker` | `celery -A netpulse.celery_app worker -Q ops --pool=prefork --concurrency=1` | **2026-11-07 起在 `SERVICES` 里**（RUNBOOK §5.8）。下发票据 `trap_target_apply` 由它消费；没装它时 `POST …/trap-target:apply` 会一直停在 `applying`，API 不报错 |
| `netpulse-trap-listener` | `.venv/bin/python -m netpulse.trap_listener` | **2026-11-27 起在 `SERVICES` 里**，`start/stop/restart/status/enable` 统一管理。功能仍由 `TRAP_LISTENER_ENABLED=1` 控制；未开启时脚本在 `prereqs()` 提前拒绝，避免其他 unit 已启动、接收端却干净退出的半启动状态。UDP 端口必须与宿主机转发及 firewalld 放行三处一致（RUNBOOK §5.1） |

三条纪律：

- **环境变量只在 `/etc/netpulse.env` 一份**（各 unit 共用 `EnvironmentFile`），**不散在 unit 文件里**：改运行参数不该需要改 unit、也不该被 `git checkout` 覆盖。`ENFORCE_MODE=off`、`SNMP_COLLECT_ENABLED` 与 `TRAP_LISTENER_ENABLED` 都写在那里面。
- **日志走 journald，不再写 `.runtime/server.*.log`**：那份文件没有轮转，一个 24h 观察窗口能到几百 MB；journald 自带轮转与限容（本机 `Storage=persistent`）。查日志用 `journalctl -u netpulse-api -f`。
- **★ 改 `P` **不再**需要重启 beat（2026-11-03，锚定排程）**：`beat_schedule()` 里
  `collect-huawei` 的间隔是**固定常量** `COLLECT_WATCHDOG_SEC=10`，`P` 由
  `collect_schedule.finish()` 在**每轮结算时现读** `configured_period()`。改
  `backend/.runtime/collect_replicas.json` 的 `period_sec` 从**下一轮**起生效。
  **但 `SNMP_COLLECT_ENABLED` 仍是 import 时读**（`beat_schedule()` 决定要不要登记
  watchdog），**开关切换仍要 `systemctl restart netpulse-beat`**——两件事不要混成
  「什么都不用重启」。
- `Restart=always` + `RestartSec=3~5`：`kill -9` 之后 8 秒内自恢复（2026-10-30 实测，`NRestarts=1`）。
- **★ fd 上限与 Redis 客户端复用（2026-11-02 实测）**：三个 unit 都设 `LimitNOFILE=65535`。systemd 缺省软上限是 **1024**，而 `redis_client()` 曾经每次调用新建客户端且从不关闭；上一个 worker 跑 **1616 轮**后握了 **1022 个 ESTAB → 6379**，撞上限后**每一轮 77 台全记 `OSError: [Errno 24] Too many open files`**——症状是「设备全都不可达」，不是「Redis 挂了」。现在客户端已按 URL 复用（**真正的修复**，见 `host_lock.redis_client`），上限只是兜底。排障时先看 `task_runs` 的失败原因与 `/proc/<pid>/fd` 里 socket 的对端，**不要先查设备**。
- **★ 「开机后采集会不会自己跑起来」——当时不会，断点在 Redis（2026-11-02 11:12 重启实测；**同日 12:00 前后已修**，见下面「启动入口已收归 systemd」与上一条第 2 点的就绪门）。** 三个 unit 是 `enabled` 的（11:12:13 全部 `active`），`/etc/netpulse.env` 里 `SNMP_COLLECT_ENABLED=1`，beat 一起来就按 `P` 投轮——**应用侧这一半成立**。但 Redis 是 compose 起的容器（该文件当时叫 `docker-compose.redis.yml`），**默认 `restart: no`**，开机不会自己回来：broker 一断，beat 与 worker 只会每 32 秒重试并打 `Connection refused`，**进程状态仍是 `active`、界面仍能打开（达梦那两个容器是 `restart=always`，所以库是通的），而采集零轮次**。本次空档 **09:44:09 → 11:21:26，共 97 分 16 秒零轮次**（按末轮结束 09:46:01 起算是 95 分 24 秒；两个数都对，差在基准，正文必须写明用哪个），`alert_digest` 把这算成了 1 条事件、依旧 `no_channel` 丢弃（§27.8 第一行的第 2 次实证）。
  - **★★ 本节标题「断点在 Redis」经 2026-11-02 19:1x 用 `journalctl --list-boots` 复核后更正：那只解释了这段空档的一小半。** 97 分钟里**整机停机 73 分 58 秒**（boot -3 止于 09:52:34，boot -2 于 10:58:35 起、11:03:52 止，boot -1 于 11:11:49 起），机器实际只开着约 23 分钟；**Redis 真连不上是开机那两段的约 14 分钟**（5 分 17 秒 + 9 分 02 秒），`Connection refused` 那 42 条也只覆盖这两段。当天更不是「11:12 重启」一次，而是 **09:52 关机 / 10:58 开机 / 11:03 关机 / 11:11 开机**四个事件（`CHANGELOG.md` 11:29:51 的原文按纪律不回改，更正记在 18:38:39 那条）。**准确说法：「零轮次 97 分钟，主因是机器没开着；开机的 23 分钟里 Redis 有约 14 分钟连不上」——`restart: unless-stopped` 那一半确实已修，但「已修」不等于「这段空档已解释」。** 脚本与时间线见 `test/2026-11-02-collect-stall-diagnosis/redis_gap_windows.py`。另注：`redis 容器 StartedAt=07:40:22Z`（= CST 15:40:22）是 boot 0 之后容器重启的时间，**只能证明当前状态，不能当上午那次处置的证据**。
  - 三条纪律：
  1. **Redis 的重启策略要写在 compose 文件里**（`restart: unless-stopped`），不能只靠 `docker update`——重建容器会把它丢掉。**2026-11-02 已写进 `docker-compose.redis.yml`**；选 `unless-stopped` 而非 `always`，是为了人工 `docker stop` 之后不要在下次开机被自愈推翻（**停采是决定，不是故障**，与 §27「`SNMP_COLLECT_ENABLED=0` 时不发采集停摆」同一条口径）。
     - **★★ 本条对「开机自启」的要求已于 2026-11-26 由人工撤销**：两份 compose（`docker-compose.redis.yml` + `dm8/docker-compose.yml`）合并为根目录一份 `docker-compose.yml`，**Redis 与达梦都改成 `restart: "no"`——两个依赖容器一律人工起**。因此下面第 3 条「开机自启必须有显式保障」的口径同日废止，**整机重启后的固定动作**是 `docker compose -f /opt/test/NetPulse/docker-compose.yml up -d` → 等约 2 分钟 → RUNBOOK §2.1 `status` + §3 四条判据；**只看 `systemctl is-active` 会得出「七个服务全好」的假结论**，那正是本节记录的 97 分钟空档形态。**本条仍然保留的部分**：运行参数必须写在文件里而不是 `docker update`（重建容器会丢掉运行时改动）——`restart: "no"` 同样要落在文件上才算配置生效。撤销的理由是运维口径（人工掌握启停），不是发现 `unless-stopped` 有问题。
  2. **三个 unit 原先只有 `After=network-online.target`，没有任何一条把 Redis / 达梦列进依赖**（`Requires=` / `After=` 都没有），所以「unit 起来了」不等于「能干活」。**2026-11-02 已补**：三个 unit 都加 `Wants=` / `After=docker.service`，并各带一道 **TCP 就绪门** `ExecStartPre=/bin/bash scripts/netpulse-wait-tcp.sh 90 …`（api 等 5236，worker 与 beat 等 6379；等不到就退 1，交给 `RestartSec` 重来）。**为什么 api 只等达梦、不等 Redis**：Redis 不可用时读可降级、写必须拒绝（§2.4），这种时候**界面更要开着**才能让人看见「采样过期 / 停摆」；把可降级的依赖做成启动前置条件，等于自己把它升级成致命的。**为什么 worker/beat 反而要等**：broker 断了它们无事可做，而 Celery 的自带重连让 `systemctl status` 始终显示 `active`、日志里只有退避重试——「进程活着但零轮次」正是上面那段空档读不出来的原因，就绪门退 1 反而是可见的。
  3. **Redis 不可用时 per-host 锁会静默降级成进程内锁**（§2.4 的「读可降级、写必须拒绝」），单副本部署下安全，**多副本就是「两台同时采一台」**。所以开机自启这件事在 Redis 这一环**必须有显式保障**，不能靠「上次是我手动拉起来的」。
     - **2026-11-26 更新**：本机改成了「就是靠人工拉」——两个依赖容器都是 `restart: "no"`（见上面第 1 条的撤销框）。**这条在本机仍然成立**，因为保障换了落点：从「Docker 重启策略」改成 **RUNBOOK §6 的开机固定动作 + §3 四条判据**，而本机是**单副本**部署（锁降级成进程内不产生双采）。**多副本部署不适用本次撤销**——那种形态下 Redis 必须自己有保障，否则就是「两台同时采一台」。另注：`docker compose down` 会把 Redis 的匿名卷留成孤儿卷而 `up` 不会挂回来（2026-11-26 实测，RUNBOOK §5.7），所以**暂停用 `stop`，不要用 `down`**。
- **★ 启动入口已收归 systemd（2026-11-02 改，人工拍板）。** `scripts/netpulse.sh` 与 `scripts/netpulse_manager.sh` 原先只 `nohup` 一个 `python -m netpulse.main`，**这就是「启动项目之后采集不会自动开始」的真正原因**：worker 与 beat 从来不在它的管辖里，`restart` 也只换掉 Web 进程——改了采集代码或改了 `P`，界面是新的、beat 仍按旧 schedule 投。现在 `start/stop/restart/status/enable/logs` 一律是 `systemctl` 对 SERVICES 7 个 unit 的包装（脚本内用 `sudo`），并且：
  1. **不再有半启动这条路**——SERVICES 里的服务要么一起起，`status` 里少一个就红；`--port` 与 `foreground` 保留为**临时实例**（只 Web、明确打印「不启 worker/beat，周期采集不会跑」），用于调试而不用于部署；
  2. **运行参数只读 `/etc/netpulse.env`**，脚本不再自带一份 8080/开关的默认值（避免「脚本里看到的」和「服务实际跑出来的」分叉）；`status` 直接把「`SNMP_COLLECT_ENABLED` 开没开、`P` 多少、beat 最近投了什么、worker 最近一轮结果」四件事一起打出来；
  3. **仓库模板 `scripts/systemd/netpulse.env` 的 `SNMP_COLLECT_ENABLED` 从 0 改成 1**——装机即「启动服务 = 采集自动开始」。代码默认值仍是关（`collect_shell.snmp_enabled()` 只认显式 `=1`，离线夹具与单测不受影响），`ENFORCE_MODE=off` 不动，所以「开采集」仍然只是只读 SNMP，不连 SSH、不下发命令。
- **★ 「一轮多久」要以实测为准，不能拿 `P` 当轮长（2026-11-02 本机实测）。** 开发机一轮墙钟 **406 / 510 秒**（生产口径的 4~5 倍，§2.5 记过），而 `P=150`，于是~~每三轮里只有第一轮真跑~~（**此说法 2026-11-02 19:1x 更正**：实测轮间隔不是整齐的 450 秒，而是**双峰 300 秒与 450 秒混合**——同一个 40 轮窗口（CST 12:24:56~16:42:56）里 ≈300 秒 **19 个**、≈450 秒 **9 个**，**中位 344.5 秒，众数才是 300 秒**（诊断初稿把众数写成了中位数）。300 秒档是「隔一次 tick 真跑」，450 秒档才是「隔两次」。定量点也不只是轮长，还有 **`collect_shell.py:82` 的轮次锁租约 `max(180, 2×P)=300` 秒**：tick 每 150 秒投一次，锁在 300 秒到期的那一次抢到就 300 秒起跑，差一点没抢到就顺延到 450 秒——**所以「实际节奏由轮长决定」要补半句「也由 300 秒租约量化」，这与 §5.6 的轮次锁重叠是同一个缺陷的两面**）（**★ 2026-11-02 20:5x：量化节奏的那把 300 秒尺子已经没了**——租约改由 `collect_health.round_lease_sec()` 现算（**重启那一刻算出 403 秒，窗口末随 40 轮窗口回落到 300 秒 = `2×P`**）**并且每 10 秒续一次**（实测 TTL 全程稳在 375~399 秒，一次没往下掉）。但**别据此推断「间隔收敛成 `P`」**：锁不再中途失效之后，下一轮只能在**本轮结束后的第一个 tick** 起跑，所以间隔应当变成「**轮长向上取整到 `P` 的整数倍**」——双峰 300/450 会散成一串台阶，而**平均间隔比修复前更长**。这不是回归：**旧写法那部分「跑得勤」是靠锁过期放行重叠换来的**，正是 §5.6 ① 要修的东西（并行轮当场丢 39 台）。**★ 2026-11-03 01:04 已实测，推断成立但形态比推断更紧**：重启后 20 个有效轮（UTC 15:19:09 起，id #4861..#4916）的**间隔 min/中位/max = 299 / 300 / 300 秒**，轮长 `214 / 224 / 239` 秒——不是散成一串台阶，而是**被 tick 钉死在 300 秒 = `2 × P`**（每轮跑完约空等 60~86 秒才赶上下一个 tick）。**三条连带结论**：① **重叠归零实测成立**（三种配对口径均 0 次，峰值同时在跑 = 1；改前对照是同一脚本对 CST 18:30 之后 27 轮报 2 次 / 最大 16.8 秒）；② **代价是吞吐不是正确性**——本机利用率 ≈ 224/300 ≈ 75%，但这是开发机墙钟 4~5 倍的产物，**生产上轮长 < `P` 时间隔就等于 `P`，没有这个空档**；③ **间隔恰好压在新鲜度判据 `age > 2 × P` 的线上**（7/19 个间隔 > 300 秒），所以本机横幅与 `collect_stale` 仍会满——**但语义已经对了**（用的是 300 秒而不是 120 秒），这一条把 §5.6 P2 里「把『轮长已超 2×P』与『真停摆』分开显示」的价值**上调**：修完互斥之后，「间隔 = 2×P」这种压线状态在慢机器上是常态，横幅分不清这两种红就没有信息量。），另外两次 beat 拿到 `round_busy` 后 0.005 秒返回——这是全局轮次锁的正确行为（不叠加、不重复推进 `miss_rounds`，W2-4 那条修对了），**但意味着实际节奏由轮长与轮次锁租约**共同**决定，而不是 `P`**。两个连带影响：① **新鲜度判据是 `age > 2 × P`（`collect_health.py`，本例 300 秒）**，轮长 406 秒时这台机器会~~周期性显示「采样过期 / 停摆」~~（**19:1x 更正：不是「周期性亮一下」，是基本常红**——`last_collect_time` 写的是轮次的**开始**时刻，链路 `collect_worker.py:1251 moment` → `:1438 persist_round(now=moment)` → `collect_store.py:372` / `collect_shell.py:103-108`。所以 `age` 是锯齿形：**谷底 = 上一轮间隔（300/450 秒）不是 0，峰值 = 间隔 + 轮长（实测约 569~617 秒）**；按最新 7 轮（轮长 269~317 秒、间隔全 300 秒，19:37 复核）算，`age > 300` 占一个周期 **89.7%~100%**——**但也不是永远红：结算那一瞬 `age` 掉回轮长，单次采样恰好落在那一两秒会短暂显示不红（19:37:46 实测仅 4/77 台超阈值），所以拿横幅截图当证据必须带采样时刻**，复现见 `test/2026-11-02-collect-stall-diagnosis/freshness_probe.py`），那不是故障，是开发机口径——**别为此调大 `P`，也别拿这台的覆盖率当基线；同时要清楚这块横幅在开发机上几乎没有信息量**（改善选项见 `test/2026-11-02-collect-stall-diagnosis/NOTES.md` 的 P2，其中「把『轮长已超 2×P』与『真停摆』分开显示」这一项的价值比初估的高）；② `netpulse-worker` 的 `TimeoutStopSec` 从 180 提到 **420**：Celery 收到 SIGTERM 是温关机，180 秒到点就 SIGKILL，而 2026-11-02 实测一次重启正好撞上在跑的轮次（那轮 510.8 秒跑完才退，`round_id=20261102T034352975678` 正常结算），**按 180 就会被砍在写库中途**。**★ 2026-11-02 20:5x 追加（轮次锁租约变长带来的连带项）**：租约从 300 秒变成「现算，本机 512~518 秒、上限 `cap_sec=1800`」之后，**SIGKILL 留下的残锁最长要 30 分钟才自动过期**，期间 beat 每 150 秒投一次全是 `round_busy`（界面看得到：`/collect/freshness` 的 `age` 一路涨）。**不许为此在启动时清理锁 key**——那是「不比对 owner 就 DEL」，会把**别人正在跑的轮次**的锁删掉（§2.4 第 1 条）。**安全的停法已实测一遍（2026-11-03 窗口）**：`stop netpulse-beat` 先止住投新轮 → 轮询 `task_runs` 等到在跑的那轮出现新行、且轮次锁 TTL 变 `-2`（自己 `release()` 掉了）→ 再 `stop netpulse-worker`。这样**不留残锁**（停完实测 TTL 就是 `-2`），全程约 2 分钟；反过来先停 worker 会把在跑的轮次砍在半途，既留残锁又可能撞写库中途。正常路径由续租负责不留残锁：`release()` 一定跑 Lua 比对 owner，进程干净退出即释放；**只有被 SIGKILL / 断电才会留**。`TimeoutStopSec=420` 本身不用改（它管的是「温关机给多久」，与锁 TTL 是两件事），但**要知道这两把时间现在不再相等**：420 秒盖不住 518 秒的轮，被 KILL 时那轮正写到哪一步由 `persist_round` 的事务边界决定。
- **★ 「每一轮都更慢」不成立——轮长是波动，不是单调递增（2026-11-02 只读诊断，`test/2026-11-02-collect-stall-diagnosis/`）。** 同一批有效轮的线性斜率**随窗口翻转**（19:1x 补：这四个数只在 CST `16:42:56` 往前数的 40 个有效轮里成立，`task_runs.id 4474..4605`；初稿没写截点，而同一节引用的「最新一段 16:50~17:20」在截点之后，两者不是同一批次。按最新数据（截至 `18:52:56`，id 4553..4680）重算是 40 轮 `−2.879` / 20 轮 `−7.442` / 15 轮 `−7.717` / 8 轮 `+0.638`，仍然正负翻转——**结论不依赖截点，精确值依赖**）：全 40 轮 `−0.453`、最近 20 轮 `−2.222`、最近 15 轮 `+2.078`、最近 8 轮 `+24.018` 秒/轮；最新一段 CST `16:50 → 17:20` 实测 **511.4 → 460.9 → 320.8 → 264.0 → 290.1 → 428.4 秒**（`message.duration_sec` 口径；初稿写的是 `511.5/320.9/428.5`，混用过 `finished_at - started_at` 的另一种算法，19:1x 统一取 `duration_sec`）来回摆。**正负都有即不是单调增长**（本诊断中途报过 `−3.752`，是窗口选错的结果，已自查更正——AGENTS「统计量与判据不可互串」的现成实例）。三条硬证据：① 最新轮直接回落；② 每台中位在 46.86~100.66 秒间摆动（19:1x 更正：这是**筛过的**区间，原始值是 `0.998~100.663` 秒，规则没写出来读者就分不清是观测还是筛选；46.86 那一端来自 id 4581，它带 14 个 `drop` 却没被剔，而 4553/4535 被剔了）；③ 有效并发稳定 14.1~15.8（**同样更正：原始值是 `12.944~15.840`，`14.1` 这个下限用任何一条自然规则都复现不出来；更要紧的是这条证据本身证明不了它想证明的事——并发 = 每台合计 ÷ 轮长，合计与轮长同涨同落，比值结构上就≈`W`，区分不了「每台本身慢」与「重叠把它拖慢」**）。**初稿「已排除三个成因」里有一个量错了，且漏了第四个候选（19:1x 更正）**：
  - **锁降级：仍然排除。** 43 轮全 `lock=redis`、零降级。`task_runs.py:116` **只在为真时才写** `lock_degraded`，所以「缺省」就是 false，这条推断成立（与下面探针教训里「字段不存在」不是一回事）。
  - **并发退化：这条证据本身证明不了结论。** 并发 = 每台合计 ÷ 轮长，合计与轮长同涨同落，比值结构上就≈`W`，区分不了「每台本身慢」与「重叠把它拖慢」。
  - **旁路列档位在初稿里是按「本轮有没有 `T4`」分组的（26 轮 390.6 秒 vs 17 轮 417.3 秒，方向还反）——那是时间点代理，不是负载**：77 台错峰之下几乎每轮都含 `T4`。按**本轮旁路列总工时**四分位重分箱是**单调**的：低 10 轮 320.2 秒 / 中 20 轮 394.0 秒 / 高 10 轮 468.3 秒（`r=0.712`；只看全成功的 9 轮 `r=0.923`；MAC 段 `r=0.724`、全成功 `0.882`）。所以档位**不但没被排除，它是最强的可测解释**——但这几乎是个恒等式（并发稳定时 轮长 ≈ 总工时 ÷ 并发），它把问题从「轮长为什么摆」改成「**每台的工作量为什么摆**」，并没有解释后者。`T4` 台数本身与轮长是弱负相关（`r=−0.278`），说明档位标签不是驱动量。
  - **初稿漏列的第四个候选：重叠/锁竞争。** 同窗口 19/40 轮与下一轮重叠，重叠轮轮长中位 418.7 秒 vs 未重叠 377.4 秒；`drop` 与轮长负相关（`r=−0.494`，丢得多的轮提前收工）。⚠ **不能反过来当因果用**：「是否与下一轮重叠」本身是轮长的函数（轮长 > 300 秒租约才会重叠），分箱是内生的，只能证「不能排除重叠」，不能证「重叠导致变慢」；要定因果得把租约加到大于实测轮长上界做对照实验。
  - ⚠️ 修正后的口径：**轮长波动大体可由「本轮逐台工作量（mac 段与 side 段同时涨）」解释，未查实的是「工作量本身为什么摆」**——剩余候选是设备侧响应与本机负载，按 AGENTS 属 **§十五 实测项，实测前不得写成确定值**。复现脚本 `test/2026-11-02-collect-stall-diagnosis/lock_signal.py`（含内生性警告）。
  诊断同时复核了横幅根因，并按 `freshness_probe.py` 更正一处机制：`age > 2×P = 300 秒` 而轮长 216~517 秒，**阈值比一轮本身还短**；且 `last_collect_time` 写的是轮次**开始**时刻（`collect_worker.py:1251` → `:1438` → `collect_store.py:372`），所以 `age` 谷底 = 上一轮间隔（300/450 秒）**不是 0**、峰值 = 间隔 + 轮长（实测约 565~586 秒）——**横幅在一个周期里约 88%~92% 是红的，不是「每轮后段必然越线」**。这是开发机口径，**别为此调大 `P`**（与上一条同源，非新缺陷）。

---

## 十二、 拓扑采集说明

LLDP 用 PySNMP 读 `LLDP-MIB` 的 `lldpRemTable`（`lldpRemChassisId`、`lldpRemPortId`、`lldpRemSysName`），方法语义对照 `SNMP::Info::LLDP`。不为此再开一次 SSH。拓扑为**尽力而为**，不保证 100% 还原：
- 需对端开启 LLDP 并回应；下行终端不回邻居，拓扑只覆盖设备间链路。第一版只有 SNMP。walk 成功且是 0 行，记成功的空表。walk 失败记失败，不占 SSH，不加 `K_i`，不编造命令。以后要做 CLI，先在 §15.5 锁定 ntc 模板，样本通过前不启用。
- **设备侧必须把 `lldpRemEntry` 单独纳入 SNMP 读视图，否则整条拓扑通道读不到（2026-10-14 实测）。** 测试机的 running-config 里有两条并列：

  ```
  snmp-agent mib-view included HWview internet
  snmp-agent mib-view included HWview lldpRemEntry
  ```

  **LLDP 的根 `1.0.8802` 不在 `internet`（`1.3.6.1`）之下**，所以只含 `internet` 的视图读不到 LLDP——walk 会失败或读到 0 行，**而这两个表现与「对端没开 LLDP」完全一样**，排查时必然归因错。这是**配置前置条件，代码绕不过去**：须进部署文档与 §15.5 的验收前提，不能等到现场读不到再查。同一份配置也反证了 §4.3.3 的一个疑问：`HWview` 含整个 `internet`（含 `1.3.6.1.4.1.2011`），所以测试机上私有子树读到 0 行**不是视图限制**，是 agent 没实装。
- ~~**列的编号（`vendor/mibs` 里没有 LLDP-MIB，按外部 MIB 手工拼，写出推导）**：`lldpMIB` 根 `1.0.8802.1.1.2`（IEEE 802.1AB）→ `lldpRemTable` = `…2.1.4.1` → `lldpRemEntry` = `…2.1.4.1.1`，列序 TimeMark=1 / LocalPortNum=2 / Index=3 / **PortId=4**，所以读邻居取 `1.0.8802.1.1.2.1.4.1.1.4`，**行数即邻居数**。~~ **2026-10-14 实测证伪：PortId 不是列 4，是列 7。** **2026-10-15 与标准对齐并落盘原文**：`vendor/mibs/huawei/LLDP-MIB` 已取自 IEEE 802.1 MIB 模块页发布的 `LLDP-MIB-200505060000Z.mib`（= IEEE Std 802.1AB-2005 §12.1，2005-05-06 版，该页明写 *"Users may freely reproduce the MIB modules"*）。九列逐条**从原文解出 OID** 核对，全部一致——`lldpRemTimeMark=1` / `lldpRemLocalPortNum=2` / `lldpRemIndex=3`（这三列原文标 `not-accessible`，**是索引不是数据列**，与真机 `rows=0` 吻合）/ `lldpRemChassisIdSubtype=4` / `lldpRemChassisId=5` / `lldpRemPortIdSubtype=6` / **`lldpRemPortId=7`** / `lldpRemPortDesc=8` / **`lldpRemSysName=9`**。**两处保留意见必须一起记**：① **根 `1.0.8802.1.1.2` 来自 `resolve_oids.py` 的 `ROOTS` 常量表，不是从这份原文解出来的**——本仓库解析器认不出 `名字(数字)` 写法（文件里是 `::= { iso std(0) iso8802(8802) … }`），两边由单测钉在一起；② **「PySNMP 能加载 `vendor/mibs`」是错的，而且不修也不影响实现**：`pysnmp==7.1.30` 的 `SOURCE_SUFFIXES` 只有 `.py`/`.pyw`，**只认 Python 写的 MIB 模块**，本目录是无后缀的纯文本原文，`MibBuilder.load_modules()` 只加载它自带的 34 个模块、`load_module('LLDP-MIB')` 报 `MibNotFoundError`；**§1.6 规定 MIB 只用于「解索引布局」，实际解析由 `test/2026-10-13-measure-plan/resolve_oids.py` 做，采集代码走数字 OID、从不加载 MIB**。依赖侧 `RMON2-MIB` 早就在 `vendor/mibs` 里（`IANA-ADDRESS-FAMILY-NUMBERS-MIB` 已于 2026-10-15 补上），所以 **IMPORTS 层面是齐的**——齐不齐与能不能加载是两件事。原文取得通路与核对方式见 `vendor/mibs/README.md`，比对表与交叉来源见 `test/2026-10-15-oid-closure/lldp_columns_crosscheck.md`，由 `backend/tests/test_lldp_columns.py`（10 项）钉住。

- ★ **`lldpRemPortId`（列 7）的值必须做形态校验**（2026-10-15 查 `a6_lldp_verify.json` 的真机取样发现）。16 行取样里 **13 行是正常接口名，3 行不是**：`.27` 的 `\x00+g\xcf$R`、`111` 的 `` `\xcf\x84\x83\x08j ``、`362` 的 `4syj)g`——同一台设备上另一行却是正常接口名，所以不是「这台整体用了某种编码」。
  **这不是编码问题**：对 `utf-8` / `gbk` / `gb18030` / `big5` / `shift_jis` / `cp1252` 六种逐条试，**0/3 能解出中文**（`probe_lldp_encoding.py`），**靠重解码救不回来**。
  **所以**：只接受形如 `GE0/0/8` 的值，其余标「未识别」并计入「读得到但认不出」那一类。**否则台账里会出现 `邻居端口 = "\x00+g\xcf$R"` 这种记录，而它既不报错也没法排查。**
  **判据只能是「形态不像」，不能是「含非 ASCII」**——`4syj)g` 是纯可打印 ASCII，一样是坏值。
  **与本节另一条不要混**：未纳管设备 sysName 的乱码（`å\xad\x9dæ\x84\x9f…`）是**另一码事**，那批确实像编码往返问题。

  > ⚠ **正确口径（2026-10-14 全网实测，`a6_lldp_topo.py`）。** `vendor/mibs` 确实没有 LLDP-MIB，
  > 所以这次不靠记忆、靠**可证伪的判据**定列号：先读每台设备的 `sysName` 标量
  > （`1.3.6.1.2.1.1.5.0`，MIB-II 标量、与争议无关）取**全批设备的 sysName 集合**，
  > 再看 `lldpRemEntry` 九列里**哪一列的值与该集合有交集**。实测**列 9 命中 3 个、其余八列全部 0**。
  >
  > | 列 | 实测名称 | 行数 | 样例值 |
  > |---|---|---|---|
  > | 1 / 2 / 3 | `lldpRemTimeMark` / `lldpRemLocalPortNum` / `lldpRemIndex` | **0** | **没有实例** |
  > | 4 | `lldpRemChassisIdSubtype` | 28 | `3` `4` `5` `7`（整数枚举） |
  > | 5 | `lldpRemChassisId` | 28 | `LAPTOP-TP`、6 字节 MAC |
  > | 6 | `lldpRemPortIdSubtype` | 28 | `3` `5` |
  > | **7** | **`lldpRemPortId`** | 28 | **`GigabitEthernet0/0/24`** |
  > | 8 | `lldpRemPortDesc` | 28 | `to_241.254_XGE01` |
  > | **9** | **`lldpRemSysName`** | 28 | **`241.254\|10-1#HJ`** |
  >
  > **原推导把第 4 列当成了 PortId，实际它是 `ChassisIdSubtype`——一个 1–7 的整数枚举。**
  > 按原口径读会拿到「7」「5」这种数字当端口名，**而且不报任何错**：
  > 邻居会被挂到错误的端口上，拓扑照样画得出来。
  >
  > **两个必须一起记的坑**：
  > ① **判据不能拿「像不像整数」当特征**——列 4 和列 6 是 subtype，值域就是 1–7 的整数。
  > 第一版判据正是因此把列 4 判成了 PortId，**与 V7 原来的错误推导撞对了**，
  > 两个错误叠在一起看起来像「验证通过」。这比单纯判错更危险。
  > ② **判据的参照物要对**——第一版拿**本机一台**的 sysName 去比列 9，
  > 而列 9 装的是**邻居**的 sysName，两台互为邻居时必然 0 命中。
  > 必须用**全批设备的 sysName 集合**。第一版 0 命中时按预案停下来查，
  > 才发现是判据自己的问题——**若判据写成「找最像的」，这个错误会被直接掩盖**。
  >
  > **`lldpRemLocalPortNum`（列 2）没有实例，所以不读它。**
  > `localPortNum` 从 `lldpRemSysName` 的 **OID 索引第 2 段**解析：
  > `…lldpRemSysName.<timeMark>.<localPortNum>.<remIndex>`，
  > 实测样例 `…1.1.9.8413.8.1` → timeMark=8413、**localPortNum=8**、remIndex=1。
  > 这样既避开不可访问的列，也少一次往返；**列 7 与列 9 的行数严格一致**（3/3、1/1、5/5），
  > 说明索引对齐正确。**「行数即邻居数」这句仍然成立**（列 4–9 行数相同）。
  **别用 entry 基址 `…2.1.4.1.1` 去 walk**——那会把整行 6+ 列全拉回来，行数是 varbind 数不是邻居数，与本节其他地方的「行数」不可比。测试机实测该列 2 行。
- 多级匹配：`sysName` → SNMP 反查 → IP，未匹配的标记**孤儿链路**（虚线 + 低置信度）。
- 节点标注"采集时间"，避免展示过期数据。
- Vis-network 自带布局在大规模下不足，建议外接 `dagre`/`elkjs` 预计算坐标。
- 采集策略：按 `switch_id` 在同一个事务里替换，配合唯一约束防止重复膨胀。提交前其他会话仍看见旧行。
- 这条拓扑也是 §二十一 的路径来源。链路不完整、是孤儿或置信度低时，只把已知跳写进预览，拒绝下发。读到 0 行时的处理见 §21.3。

---

## 十三、 分期路线与工作量

| 阶段 | 周期(2–3人) | 交付内容 |
|---|---|---|
| **P0 验证** | 1–2 周 | §十五 **go/no-go 门槛项**（15.1 / 15.2），其余项可延后 |
| **一期 MVP** | 6–8 周 | 按 §7.4 在达梦建库、**建凭证档案并按档案登记交换机（§7.6）**、只纳管华为、用 IF-MIB 发现端口并标注角色、PySNMP 轮询 MAC、台账、白名单、告警（**仅 alert**）、日志审计、对外只读接口、向导填写 `COLLECT_REPLICAS` 初值（§2.5）。不写 SNMP/SSH 协议栈。其他品牌不在本期 |
| **二期阻断** | 5–7 周 | 策略引擎、配置快照与回滚、`ifAdminStatus` / 隔离 VLAN、解除阻断、Netmiko 回退、Celery 的 `collect` 与 `enforce`、预检、误判保护。按 §2.2 用 SNMP 采 LLDP，只入库，供 §5.5 使用，不出拓扑图。**2026-10-21 更新**：`isolate_vlan` 暂停启用（§5.2），二期阻断先只做 `alert` / `shutdown` 两条动作，并补上端口类型与 voice VLAN 两道护栏（§5.1）。**2026-10-28 增**：交换机端口面板可视化（§二十五，2.25–3 人日，只读、不新增设备轮询） |
| **三期增强** | 4–6 周 | 终端指纹（先用公开 OUI，不捆绑 Fingerbank）、MAC 轨迹、IP-MAC 对账、LLDP 拓扑展示、上联 trunk 追加一个 VLAN（先 dry-run，§二十一）、SPAN 探针 |

> **P0 验证的 go/no-go 门槛（V5-P2-5 修订）**：仅 §15.1（MAC 表解析）与 §15.2（并发实测）是立项门槛。§15.3~15.5 可与一期并行推进，不阻塞立项——原计划要求 1–2 周内跑完全部 PoC，在真实环境下不现实。数据库不再单列阶段：一期就用达梦。§15.6 是建库前提，不通过就不能执行 §7.4。以后换数据库，只改 §7.4 与 §7.5 的建表语句。

> **P0 完成度（2026-10-29 收口，逐项状态见 §十五 各小节的状态框）**
>
> | 门槛/项 | 状态 | 定案内容 / 缺口 |
> |---|---|---|
> | **§15.1 MAC 表解析**【门槛】 | ✅ **达成** | SNMP 主路径 → 私有表 → 标准 BRIDGE-MIB 的四级取数阶梯已定，与 CLI 对账一致率 99.5%（§15.1）。**CLI 回退的「产品路径」已于 2026-10-29 在 2825 真机走通一次**（`mac_source='cli'` 脚本层注入，单台一轮 success，同刻对账 61/61）——原先唯一的显式未验证分支已关闭；模板 11 种固件通过的口径不变。 |
> | **§15.2 检测延迟与并发度**【门槛】 | ✅ **达成**（三个子项口径不同，见下） | **第 1 项 `T_snmp`**：口径定为 GETBULK `8/1` 下的列级实测，K=3 批 `Load(P=60)` = 10.034 / **12.810** / 19.020，**极差 1.90×，按上界读**。第 2 项 **当前规模调度**：W2-5 真机 77 台 × 20 轮 + `W` 扫描 19/13/8 已做完；**2026-10-29 D19 补做派发顺序 A/B**（LPT vs `switch_id` 升序，各 8 轮随机分配）：墙钟中位 **301.38 → 282.72 秒（−18.66 秒，6.2%）**，两臂成功数中位 76.5 / 76.0，**判定 PASS**；该轮跑在 CPU 饱和的开发机上、绝对值放大 4–5 倍，**不足以据此改 `P`**（仍 90，见 §2.5.3）。第 3 项 **per-host 锁**：2026-10-28 离线重放做完，**锁不是瓶颈**（一轮 77 台 0.10 秒，占固定开销 0.6%–1.8%）。 |
> | **§15.2 第 2 项的 200 台外推** | ⛔ **判不了**（不是没做） | 复现闸已过（run 530–549 标定 60.45s vs 实测 62.36s，误差 **3.1%**）才允许外推；乐观界 **43.7–77.7 秒** / 保守界 **130.7–144.4 秒**，**差全在 `C ∝ N` 这条只有单一规模样本、无法验证的假设上**。要定案需一次 200 台规模的真实观测，**现在把 77 台的结论当 200 台的答案就是「按 FDB 行数外推」的同一种错**。 |
> | **§15.3 CLI 下发** | ✅ 两条通道闭合 | Netmiko 通道通过；`ifAdminStatus` 的 SNMP SET **判为不可用**（VACM 无 `write-view`）→ `enforce` 只能走 CLI。**2026-10-29 已用 2825 跑通产品回退分支**（P0-3：`cli_fallback` 1 次 / SNMP walk 0 次 / sightings 61 条入库 / `task_runs` ok）。 |
> | **§15.4 阻断回滚** | ✅ 重启回基线达成 + trunk 护栏真机留档 | **2026-10-29 用 111 `GE0/0/8` 补上 trunk 拒绝护栏的真机 `dry_run` 证据**（P0-4：3 条 MAC 全部 `skipped_not_access`、通道工厂 0 次、`block_records` 6→6）；同时修复了护栏自 10-21 起在真实轮次失效的 `load_inputs` 丢列 bug。`isolate_vlan` 半项按 2026-10-21 退场**关闭**，不是待测。 |
> | **§15.5 / 15.6 / 15.7 / 15.8 / 15.9 / 15.10** | 各有状态框 | 15.6 达梦无遗留；15.7 永久接受（A7）；15.8 三期，**★ 本轮新发现 `vlan_egress` 已随隔离退场删除，`trunk_path` 目前无生产调用方**；15.9 两个固件已覆盖、T4/T8/T9 未跨固件；15.10 属三期，**代码未写、且「先收一条真机 trap」在现有设备上不可验证**。 |
>
> **门槛结论：两项都达成 → P0 不阻塞一期/二期的投产判定。**
> **P0-3 / P0-4 已于 2026-10-29 各完成一次真机留档**（2825 的 CLI 回退产品路径、111 的 trunk 护栏 `dry_run`），
> 两次都未改库档案、未下发配置命令；**P0 阶段不再有「需人工授权才能闭合」的真机项**。
> **D16–D19 四条拍板项已于 2026-10-29 全部闭合**（`LOCK_TTL_SEC` / 锁等待语义 / 旁路列是否补锁 / `P` 是否回 60）：
> D16 维持 `LOCK_TTL_SEC=300`；D17 承认实现、改文档口径（`host_lock_busy` → 本轮跳过、下轮重判，最坏晚一个 `P`）；
> D18 旁路列段补 per-host 锁（覆盖率 46.5% → 100%）；D19 LPT 派发顺序落地，真机 A/B 快 18.66 秒（6.2%），
> **`P` 维持 90 不动**。见 §2.4、§2.5.3、§十五 15.2 与 `CHANGELOG.md`。
> **另记一条运营事实（不是 P0 缺口）**：2026-10-28 17:37 复查，API 服务在跑（`netpulse.main` 监听 `127.0.0.1:8080`），
> 但 **`ps` 里没有任何 celery worker / beat 进程**，Redis `connected_clients=1`（就是本次探针自己）。
> 所以**周期采集未常驻**。db0 只有 `netpulse:round_seq`（值仍为 `2`，说明 beat 自从上次停跑后没再投过轮）。
> **门槛测的是调度行为，不需要 beat 在场，但投产前必须把它拉起来。**
> **注意口径**：`connected_clients=1` 单独**不能**证明 worker 没跑（应用按操作建连，不保证常驻连接），
> **进程表才是直接证据**——这条推理链要写清，别让人以为是在数连接。

---

## 十四、 容量与归档

以 200 交换机 / 5000 端口 / 3000 终端估算：
- 采集并发：SNMP 主路径不把 14 个 worker 当建议值。14 只属于全网 CLI 回退、200 台、`P=90s` 的包络（§10.2，`K=1.075`）。
- MAC 表轮询 90s 一轮：`device_ledger` 每轮约 3000 次 upsert，每小时约 12 万**次写**。表仍约 3000 行，upsert 不新增行。
- **`device_location_history` 仅在变更时写入**：稳态下每小时约数百至数千行，不随轮次线性增长。
- `detection_events`、`audit_logs`、`device_location_history`、`api_idempotency` 按月做达梦范围分区，再定期归档。分区写在 §7.4 的 `CREATE` 里。四张表的主键都包含时间列。`api_idempotency` 的业务唯一索引仍是 `(client_id, idem_key)`，写成 `GLOBAL`，不含 `created_at`。
- `switches_deleted_log` 为审计留存，**永不归档**（体积小）。
- 阻断下发为事件驱动低频操作，非瓶颈。

---

## 十五、 开工前 PoC 清单

**断连前后的缺口分类（2026-10-14 重新判定，取代缺口清单里的原分类）。**
除测试机（.27）外的设备连接将断开。按「窗口内能不能做」把剩余项分层，
逐项的测试方法与判据见 `test/2026-10-14-a-class-test-plan/NOTES.md`：

| 类 | 项 | 判定依据 |
|---|---|---|
| ~~**窗口内可做（纯读）**~~ **→ 已做完** | **A4** 全网每台 20 轮的 P95 + **A4′** 放宽超时重测（2026-10-15 补跑，§2.5、§15.2）、**A6** 全网 LLDP 拓扑还原率（§15.5） | 77 台在册设备实测 **75 台可达**，窗口没关 |
| ~~**窗口内可做（写，仅 .27）**~~ **→ 已做完** | **A9** `ifAdminStatus` 的 SNMP SET（§15.3）、**A8** 的 v2c 对照（判据已换列） | .27 是唯一可写设备；v3 的读写由 VACM 视图控制，**与 `write_community` 为空无关**（§7.6.9.6） |
| **移入离线，断连不影响** | **A3** §15.2 第 2/3 项（模拟 N 台 + 延迟注入、per-host 锁尾延迟） | 考的是调度行为，mock 设备 + 延迟注入即可。**已查 §1.6 全表，无现成负载仿真模块**（Netdisco 的轮询框架 §1.6 明确不采用），自写。**→ 2026-10-28 已做完**：第 3 项见 §15.2 第 3 项的实测框（`test/2026-10-28-p0-plan/lock_tail.py`），第 2 项的 200 台外推见 §2.5.3 更正框与 `test/2026-10-28-p0-plan/scale_extrapolate.py`（复现闸误差 3.1%）。**自写的仿真没引入新依赖，持锁时长一律重放达梦真实值。** |
| **永久接受**（写成显式未验证分支） | **A1**「有行」的 Q-BRIDGE 样本、**A5** >5000 条 FDB、**A7** §15.7 ARP VLAN | A1：**75/75 全网表空**，本批固件上不存在；A5 / A7 需要那台设备自己出现或更多可写设备 |
| ~~**永久接受**~~ **→ 已补上第二固件** | **A2** 其他固件的写入行为 | **2026-10-17 在 `.26`（S5720 / V200R010C00SPC600）上完成 shutdown + undo 的完整复测**，7/9 条逐条复现，另新增 2 条事实（`ifAdminStatus` 可读阻断态、`ifLastChange` 可量阻断时长 30.78 秒）。**仍未跨固件验证：trunk 追加语义、reboot 交互**——见 §15.9.1。~~`isolate_vlan` 命令是否存在~~ **已随动作退场取消**（2026-10-21），见下方分类更正后的补充框 |

**四项执行结果（2026-10-14 17:07–18:10，全部完成；A4 于 2026-10-15 以 A4′ 补跑放宽超时重测）**：

| 项 | 结果 | 回写位置 |
|---|---|---|
| **A4** | 77 台 × 20 轮 / 77.6 分钟。P95 中位 **3.75s**、范围 1.84–51.05s、`Load(P=60)=17.962`。**结论是下界、不给建议副本数**（4 秒 PySNMP 超时 + 「满 20 轮」的选择偏差，两者叠加低估 4.2 倍）；**15 台已超 `COLLECT_TIMEOUT_SEC=30`** | §2.4、§2.5、§4.3.3 第九条、§15.2、§18 |
| **A4′**（2026-10-15 16:41–17:53 补跑） | 77 台 × 20 轮 / 72.3 分钟，`snmp_timeout=8` / `retries=1`。P95 中位 **4.27s**、范围 1.40–**55.67s**、`Load(P=60)=19.020`。**两条偏差消除/量化**：77/77 台有样本（2797 复活）、作废 108→25 轮（余 1.6% 残差）；**20 台已超 30 秒**。慢轮成因逐列拆开为**丢包**（每跳约 9 秒）。**差两步拍板即闭合** | §2.4、§2.5、§4.3.3 第九条、§15.2 |
| **10-16**（2026-10-16 15:51–16:37 8 列口径补跑） | 77 台 × 20 轮 / 45.8 分钟，同 `8/1`、并发 3、**8 列含 `ifLastChange`**。P95 中位 **4.26s**、max **47.98s**、`Load(P=60)=10.034`、满轮 76/77、作废 2 轮（`2873`）。**新增列覆盖 77/77、逐台行数与 `ifOperStatus` 77/77 相同**、中位 0.299 秒。**★ 但 `Load` 比 A4′ 低 47%，且该差异几乎全部来自慢台数量**（慢台 27 台 vs 13 台，`2880` 由 55.67s 变 4.15s）—— **`Load` 是尾部主导的，`19.020` / `W_rec=28` 按上界读** | §2.5「口径边界」、§4.3 |
| **E1**（2026-10-17 16:06–16:54 第三批，8 列口径） | 77 台 × 20 轮 / **48.4 分钟**，同 `8/1`、并发 3、含 `ifLastChange`。`ΣT_p95` = **768.60s**、逐台 P95 中位 **4.64s**、max **74.58s**、`Load(P=60)` = **12.810**、**整台作废 0**、作废轮 6、未满 20 轮的台 3。**慢台 19 台 / 占 ΣT_p95 68%**。**★ K=3 批齐了**：min 10.034 / **中位 12.810** / max 19.020，极差仍 **1.90×**；`W_rec` 定案 19 / 13 / 7 | §2.5、§2.5.2 |
| **A9** | SET `ifAdminStatus` → **`authorizationError`（16）**。根因是**只配了 `read-view`、没有 `write-view`**，认证是通的。**`enforce` 只能走 CLI**，且 Netmiko 是常态路径而非异常分支 | §15.3、§7.6.9.6 |
| **A8** | **通过**：v3 13 MAC / v2c 13 MAC 集合相等（0.206s vs 0.131s，v3 慢约 1.6 倍）。**设备哈希 `3963c5541a304e6a` 与实验前逐字节一致** | §15.1、§7.6.9 |

**A 类 9 项至此：~~4 项做完、4 项永久接受、1 项（A3）留作离线~~**
**→ 2026-10-28 收口：5 项做完（A4 / A6 / A8 / A9 + **A3**）、4 项永久接受（A1 / A2 / A5 / A7）。**
**为什么改这句**：这张表按「断连窗口内能不能做」分层，A3 的「留作离线」是当时的**待办状态**；
A3 已于 2026-10-28 用离线仿真做完（第 3 项 → §15.2 第 3 项实测框，第 2 项的 200 台外推 → §2.5.3 更正框
+ `test/2026-10-28-p0-plan/scale_extrapolate.py`），继续写「留作离线」会让后人以为还有活儿。
**不删原句、只划掉**：那一行的分层依据（窗口内 / 移入离线 / 永久接受）本身仍是对的。
唯一因偏差未能定案的是 A4 的**绝对值**——样本量够了（每台 20 轮），
但样本是偏的（§2.5 的更正框），**待放宽 PySNMP 超时后重测**。
**→ 2026-10-16 10-16 补跑（8 列口径）之后要加一条限定**：同参数同设备重跑得 `Load(P=60)=10.034`，
两批差 **47% 几乎全部来自慢台数量**（慢台 27 台 vs 13 台，`2880` 由 55.67s 变 4.15s，墙钟 72.3 vs 45.8 分钟），
**而中位数几乎没动（4.27 → 4.26s）**。**所以「`T_snmp` 口径已定为 8/1 下的实测值」这句仍成立，**
**但 `19.020` 这个具体数字应按上界读，不是定值** —— 完整数据见 §2.5「口径边界」。

**→ 2026-10-15 A4′ 已补跑，这一项定案**：`Load(P=60)=19.020`，
**2026-10-16 两步拍板已完成并落地**（`walk_column` 默认已改 `8/1`、`COLLECT_TIMEOUT_SEC` 已定 60）。
设备侧状态已逐字节复原，未执行任何 save / `save_config()`。

**两处分类更正**：原缺口清单把 **A6 / A8 / A9** 放进「永久接受」是误判——A6 要的是
**多台视角**而不是可写设备，A8 已有 **77 台 v3 生产样本**（两组算法已走通），A9 要的是
**可写**而 .27 正好满足。**A3 则根本不需要真机**，与 A 类定义（必须真机）自相矛盾，移入离线。
**A4 是其中优先级最高的一项**：真 P95 直接供 §2.5 与 §15.2，且断连后永久无法补。

### 15.1 MAC 表输出解析 【go/no-go 门槛】

> **状态（2026-10-29 收口）：门槛达成，无显式未验证分支。**
> - **达成**：SNMP↔CLI 对账（416/416 一致率 99.5%，10-12；V600 205/205，10-13）、
>   四级取数阶梯与 `walk_column` 单一实现、`T_snmp` 的 8/1 口径（§15.2 第 1 项闭合）、
>   CLI 模板解析 **11 种固件通过**（`test/2026-10-15-cli-per-firmware/`），
>   V600R023 不通过已定案（407 不进 CLI 回退）。
> - **永久接受**：**A1**「Q-BRIDGE 有行」的样本——**75/75 全网该表为空**，本批固件上不存在这一形态。
> - **✅ 已闭合（2026-10-29，P0-3）：CLI 回退的「产品路径」在 2825 上真机走通一次**
>   （`V200R022C00SPC500`，`test/2026-10-28-p0-plan/cli_fallback_probe.py`，verdict PASS）：
>   ① **同刻对账**——CLI `display mac-address` 61 行（`Total items displayed = 61`）vs SNMP 私有 L2MAM 61 行，
>   MAC 集合 **Jaccard 1.0（61/61）**、端口名长短名互认后**逐条一致 61/61**，两次读取相隔 0.36 秒；
>   CLI 侧 16.66 秒（含建链）、SNMP 1.60 秒。
>   ② **产品路径**——**只在脚本层把该台副本的 `mac_source` 注入成 `'cli'`（库里的 `switches.mac_source` 自始至终是 `snmp_l2mam`）**，
>   走产品自己的 `cli_text_for` → `read_cli_mac_text` → `cli_fallback`：`cli_fallback` 恰好调 1 次、
>   `MacSource.walk` 对本台 0 次；本轮 `terminals={2825:'success'}`、`task_runs` id=798 `status=ok`、
>   sightings 61 条与这一轮自己的解析 61 行**逐 MAC 相等**、台账 `last_collect_time` 推进到 `2026-10-29 01:19:27`。
>   ③ **探针还抓到两个真 bug**：`load_inputs` 漏搬 `link_type`/`allowed_vlans`（trunk 护栏在真实轮次里从未生效，见 §5.1）；
>   `_sightings_from_names` 只做精确匹配（CLI 62 行全丢仍记 success，见 §4.3）。两个都已修复并补了回归用例。
>   **「唯一开口」由此关闭**——模板门槛（11 种固件）与产品路径现在都有真机证据。
>   **原先的判断没有错**：3172 换机后的 `V200R024C00SPC500` 确实不在 11 种通过列表里，本次没有用它。

**检测链路的地基，优先级高于 CLI 下发。** 主路径是 MIB，不是文本解析。

**V7 实测后的状态（2026-10-12，S5720-52P-LI-AC / V200R010C00SPC600）：CLI 侧全部通过；SNMP 侧主路径标准表不通过，但私有表通过，对账已达成。**

| 子项 | 结论 | 依据 |
|---|---|---|
| **SNMP 主路径 Q-BRIDGE `dot1qTpFdbPort`** | **不通过（本批固件上恒为空表）** | 2026-10-14 全网 77 台复测：**可达 75 台全部「子树实装、表存在但空」，0 台子树不存在、0 台有行**（2 台超时排除出分母）。判据是 **GETNEXT 落点仍在 `…17.7` 内**，不是「walk 到 0 行」。同一子树里 `dot1dBasePortIfIndex` 52 行、`dot1qVlanStaticName` 4094 行正常（OID 见 §4.3.4） |
| 是不是要开 SNMP 开关 | **不是** | 视图掩码 `F0` 已放行 `mgmt` 与 `private`；`1.3.6.1.2.1` 下 6 个子树全部可达。**配置正确。**（2026-10-14 更正：原写「固件没实现这两张表」**不准确**——Q-BRIDGE 是**子树实装、表空**，私有表是**整棵在 56813 那个企业号下**，两者都不是「没实现」，分别见 §4.3.1、§4.3.4） |
| **SNMP 私有表 `hwdbDynFdbTable`** | **通过** | 同一次抓取：SNMP 416 条 vs CLI 418 条（相隔 8.9 秒），交集 **416**、一致率 **99.5%**，VLAN **400/400**、端口 ifIndex **400/400** 吻合。索引布局见 §4.3.2 |
| **SNMP ↔ CLI 对账** | **通过** | 就是上面那一行。这是 §15.1 要的那个对账，已达成 |
| `T_snmp`（一轮采集的 SNMP 部分） | **口径已定，值已取得** | 全网 21 台实测 **1.01–17.42 秒、中位 2.79 秒**（§2.5）。默认 GETBULK。**`n = 3`，不是 P95**；§2.5 要的是每台 20 个成功样本 |
| CLI 样本（V200） | **已取得** | `fdb_raw_display.txt`，33,630 字符 / 422 行，416 条 dynamic，跨 9 个 VLAN |
| CLI 模板（ntc-templates）解析 | **11 种固件通过 / 1 种不通过**（2026-10-15 N3 后） | **通过 11 种**：V200R010C00SPC600（416 条，10-12 首验）+ **N3 新采 10 种**（2026-10-15，`test/2026-10-15-cli-per-firmware/`）：V100R006C05 276 条 / V200R008C00SPC500 385 / V200R011C10SPC600 215 / V200R019C00SPC500 403 / V200R019C10SPC500 386 / V200R020C10SPC500 267 / V200R021C00SPC100 8 / V200R021C01SPC200 456 / V200R021C10SPC600 353 / V200R022C00SPC500 440，**10/10 四列齐全、缺端口 0、缺 VLAN 0**（`timing_and_template.json` 的 `reparse.gate_pass`）。**不通过 1 种：V600R023C00SPC500**——锁定版模板吃不下：表头多 4 行（`Flags:` / 转发规则 / `BD` 声明）、列名与数据行多 `Age`（模板正则尾部是 `\s*$`）、结尾是 `Total items: 206` 而模板只认 `Total items displayed = 416`。**按 §4.3「样本未通过前该型号不得进入 CLI 回退」，407 现阶段不得走 CLI**（它走 `snmp_l2mam`，不受影响）→ **C1 的模板决策题只剩 V600 一族要回答** |
| **CLI 回退产品路径**（P0-3，2026-10-29） | **通过** | 2825 / `V200R022C00SPC500`，`mac_source='cli'` **只在脚本层注入**（库里档案未改）：单台一轮 `success`、`cli_fallback` 1 次 / `MacSource.walk` 本台 0 次、sightings 61 条与这一轮解析**逐 MAC 相等**、`last_collect_time` 推进、`task_runs` id=798 `ok`；同刻对账 **61/61 全等**（端口 61/61）。**探针在跑通前抓到两个真 bug**（§4.3 长短名匹配、§5.1 `load_inputs` 丢列），均已修复并补回归用例。见 `test/2026-10-28-p0-plan/cli_fallback_probe.json` |
| 抓夹具的连接方式 | **必须 netmiko** | 裸 paramiko 会分页打 `---- More ----`，模板抛 `TextFSMError` |
| `dot1qVlanStaticName` / `dot1qVlanStaticEgressPorts` | 叶存在，但**整表 walk 不可用** | 分别 78.71 秒 / 65–67 秒，4094 行且名称全空。已改为定点 GET（§5.5） |
| CLI 样本（V600） | **已取得（2026-10-13）** | `test/2026-10-13-measure-plan/fdb_raw_display_v600_407.txt`，15,560 字符 / 215 行 / **206 条** dynamic，跨 VLAN 179（183）/ 180（13）/ 241（10），出接口 16 个（含 1 个 10GE 上联）。**同刻对账 205/205 全部吻合**（`v600_reconcile_fixed.json`，两侧最大时间差 2.4 秒、占老化窗口 0.8%）——**这条才是 §15.1 要的门槛**。**为什么对账是 205 而文件是 206**：对账那次的 CLI 侧是**另一次实时抓取**，不是读这份文件，差的一条是两次抓取之间 MAC 进出（该机 Age 上限 942733 秒，条目本身在缓慢变动）。**不要把它读成覆盖缺口** |
| SNMPv3 凭证连通 | **通过** | `SHA` + `AES-128` 与 `SHA` + `DES` 两种组合在真机上均连通 |
| `AES-192` / `AES-256` | **未测** | 见 §7.6.9.5，这两档无标准 OID；不得写成确定值 |

**V600 这条要连着读两格**：样本**已取得且对账通过**（SNMP↔CLI 一致率 100%），
但**模板解析不通过**，所以 407 不进 CLI 回退。**这两格不能合成一句「V600 已验证」**——
只读「样本已取得」会以为可以放行，只读「解析不通过」会以为没抓到过样本。
分两行写就是为了防这个合并解读。

**`T_snmp` 的口径已定，但样本量还不够（2026-10-03）。** 口径见 §2.5：一轮 7 列求和、
默认 GETBULK；21 台实测中位 2.79 秒、范围 1.01–17.42 秒。**剩下的缺口是样本量**：
本轮每台只跑了 3 轮，而 §2.5 的运行后建议要每台 20 个成功样本才给建议数。
**这 3 轮是中位数，不是 P95**，容量表引用时必须标注。

**测试机上有一台已经补齐到 20 个成功样本（2026-10-14）。** `test/2026-10-14-dot27-collection`
在 S5735S-S48T4X-A / V200R022C00SPC500 上按 §4.3.4 的 6 列口径跑 20 轮，**20/20 有效、0 轮作废、
每轮行数完全一致**：最小 0.98s、中位 1.02s、**P95 1.56s**、最大 1.79s、标准差 0.216s。

- 这是**唯一一台**达到 §2.5 样本量要求的设备，也是唯一一个能谈 P95 的设备。
- 它单独给不了全网 P95，但给了**轮间波动**这一半的数据：同一台、同口径，
  最大值是中位数的 **1.75 倍**，标准差占中位数 **21%**——**n=3 的样本会把这层波动整个漏掉**。
- **口径不同，不得与 21 台直接比**：21 台是 7 列（含端口映射列），本机是 6 列。
  差异来自 §4.3.4 的选择规则第 1 条（`snmp_l2mam` 不读映射列）**定于 10-13 测量之后**，
  而 `measure_fleet_t_snmp.py` 的 `pick()` 至今仍对 `snmp_l2mam` 读私有映射列。
  那列只要 0.10–0.35 秒，**影响不大但方向是偏保守**，容量表里注明即可，两份样本不要混用。
- **21 台仍是 n=3，按台的样本量缺口没有补。** 断连后无法再测。

**另有三条不得外推的硬约束**（2026-10-13、2026-10-14 实测）：

- **不得按 FDB 行数外推耗时。** 821（393 行）17.42 秒 vs 852（410 行）2.79 秒，
  行数更少反而慢 6.2 倍；406 与 819 同型号，470 行与 39 行只差 1.5 倍。
  耗时由 agent 的每包响应决定。**§15.1 明写要测的「>5000 条 FDB 的设备」，
  其耗时不能从现有样本按比例推出来**，只能等真的遇到那台设备再测。
- **Q-BRIDGE 标准表仍没有「有行」的样本，而且 2026-10-14 全网复测表明这不是「没遇到」。**
  对在册 77 台逐台用 GETNEXT 判落点：**可达 75 台 100% 落在 `…17.7` 内**
  （`dot1qTpFdbPort` 走完 0 行，落点形如 `1.3.6.1.2.1.17.7.1.4.1.0`），
  即**子树实装、表存在但空**；**0 台「子树不存在」，0 台「有行」**
  （另 2 台 822、2797 两轮 GET 均超时，记「当前不可达」，**排除出分母**）。
  所以取数阶梯第①级在这批固件上**恒返回「成功的空表」**——
  这是 §4.3 那个陷阱**必然发生**的场景，不是小概率事件：**阶梯必须按「行数 > 0」推进，
  绝不能按 `completed` 推进**，否则全网在线终端都会被判成离线。
  「第①级命中」的代码分支标为**未测**（本批次固件上不可能命中）。
  仍保留两个对照样本：**「子树不存在」（某台设备上私有 2011）与「表存在但空」（Q-BRIDGE
  全网）**，两者在 `walk_column` 返回值上完全相同，判别方法见 §4.3.3。
  **仍然不要拿私有表的耗时冒充标准表的耗时**——空表的耗时更不能当有行的耗时。
- **端口映射两列的 ifIndex 值是否一致**（§4.3.4）：**2026-10-14 在测试机上逐值比对通过**
  （私有 52 / 兜底 52，逐索引 0 处不同、值集合交集 52/52），**但只限那一个固件**。
  全网 21 台仍未验，且 406 行数都不同（58 / 51）。**单台等价不等于通则。**

**在册三台设备的实际分布**（2026-10-12 实测，**2026-10-14 更正**）：`snmp_l2mam` 两台（S5720 / V200R010、S2700 / V100R006），`cli` 一台（S5735S / V200R021）。

> ⚠ **「V200R021 那台两条 SNMP 路径都没有」已证伪（2026-10-14）。**
> 该台（320，S5735S-S24T4X-XA）的私有表**在 56813 子树下**：MAC 列 **427 行**、
> `hwL2IfPortIfIndex` **28 行**。当时只 walk 了 2011 那棵，于是「两棵都没命中」被读成了
> 「两条路径都没有」。**全网复测的结论是 75 台可达设备全部走私有表**
> （53 台在 56813、22 台在 2011），**没有一台非走 CLI 不可**。
> 因此**不要再从本段推出「固件越老反而越可能走私有表」**——该归纳建立在错误归因上，
> 样本（三台）也远不足以支撑它。

**§2.3 容量估算的结论仍然成立，但依据换掉**：`cli` 一级每次占一个 SSH 会话，
压力场景按「最坏代际全部走 CLI」算，**不拿任何观测比例当期望值**——观测比例已被探针
口径污染过两次（10-13 只测一棵子树、10-14 并发挤掉一台）。

**因此 §15.1 的对账门槛已达成，`T_snmp` 的口径已定（§2.5）。** 剩下的缺口按性质分三类，
不要混在一起。**2026-10-14 断连前在可写测试机上补了一轮，三类各有进展但都没有全清**：

| 缺口（2026-10-03 版） | 2026-10-14 现状 | 还差什么 |
|---|---|---|
| **样本量不够**（每台 3 轮，§2.5 要 20 个成功样本的 P95） | 测试机**已补到 20 轮**，20/20 有效，中位 1.02s / **P95 1.56s** / 标准差 0.216s | **已由 A4（2026-10-14）/ A4′（2026-10-15 放宽超时重测）补齐全网每台 20 轮**：77/77 台有样本（64 台满 20 轮），逐台 P95 见 `a4_fleet_p95_t8r1.json`，§2.5 已据此出 `Load`。**20 轮必须一次连续跑完**：六台两轮之间 FDB 行数全部变化（111: 356→384、320: 305→427），跨时段拼样本等于混了两个总体 |
| **零样本的路径**（Q-BRIDGE 标准表） | **全网 75 台已定性**：100% 子树实装、表存在但空；0 台子树不存在、0 台有行 | 「有行」样本**在本批次固件上不存在**，归入永久接受。代之以硬约束落进 §4.3.1：**阶梯按「行数 > 0」推进，绝不按 `completed`** |
| **还没验证的等价性**（端口映射两列的 ifIndex 值，§4.3.4） | 测试机逐值比对通过（52/52、0 处不同）；**2026-10-15 15:09 全网闭合（必采 N1 执行完毕）**：56813 组 54 台补读真列 `dot1dBasePortIfIndex` 后，**全网 76 台按同一索引逐值比对，公共索引 2,423 个 0 处值不一致**（56813 组 1,707 / 2011 组 716）；索引空间不同者 **6 台、只在私有侧多 36 个索引**（2011 组 4 台 27 个、56813 组 2 台 9 个），属覆盖差异不是值冲突 | ~~56813 组 55 台仍缺~~ **已补采**（`…17.1.4.1.2` 从没读过 → 已读）。⚠ 10-15 早前写的「**23 台 / 744 个公共索引**」是**按文件计数**：340 有 11:31 与 11:33 两份样本被算了两次（744 − 716 = 28 正是该台的索引数），**按设备取最新是 22 台 / 716**。**行数一致 ≠ 值一致**，本行已由逐值比对取代；对拍 `compare_n1_bridge_map.py` |

容量表里必须注明这三条，**不要拿私有表的耗时冒充标准表的耗时，也不要拿中位数冒充 P95**——
前一句现在要再加半句：**空表的耗时也不能冒充有行的耗时。**

以下为原始验收项，逐条继续：

- 取华为 VRP，用 PySNMP 走 §4.3 的 `dot1qTpFdbPort`，与同一时刻的 `display mac-address` 对账。MAC 集合和 `ifIndex` 一致，主路径才算通过。
- 基础 community 上的标准表为空，或 walk 失败，才记录退回 CLI，并确认该设备的 `K_i` 按 §2.2 加 1。`community@vlan` 为空不作为回退条件。没有确认过的私有 OID 不要写进基线。
- CLI 回退用锁定版本的 ntc-templates，模板 `huawei_vrp_display_mac-address`。用现场 V200、V600 各一份原始输出做夹具：MAC 与端口都齐，才允许回退。缺端口或解析失败则本轮失败。
- 通用项：空表、超过 5000 条时的 walk 时长、非法 MAC 跳过。CLI 侧还要看分页是否被 Netmiko 驱动处理完。
  **「分页是否处理完」这一条 2026-10-14 已在测试机通过**：`display current-configuration`
  （275 行 / 5782 字符，远超 VRP 默认 22 行一页的分页阈值）连跑 3 次，三次**行数与字符数完全相同**、
  `-- More --` 残留 **0 处**、末尾是独立一行 `return`，且与 10-14 写入实验留档的基线**等长**。
  **只在这一台、这一个固件上验过。** 判据里**不要写「首行应当是 `sysname`」**——
  实测首行是 `!Software Version V200R022C00SPC500`，按那个假设判 False，**是判据错不是设备错**
  （§4.3.3 记的第六次）。**仍缺**：>5000 条的 walk 时长（A5 归永久接受）、非法 MAC 跳过（E1，随 C2 实现一起写）两项。
  **空表的 walk 时长 2026-10-15 已从 A4 产物离线闭合，不需要连设备**：`a4_fleet_p95.json` 的
  `column_seconds["① Q-BRIDGE"]` 全网**行数恒为 0**，逐轮 **n=1432：中位 0.175s / P95 4.658s / 最大 13.326s**。
  **P95 与最大值是 A4「4 秒超时从未生效」的伪影，不是空表本身慢，引用时只引中位数**；
  空表样本是天然的（A4 阶梯第①级在全网恒空），这一项的原判「从没按这个口径记过」错在
  **按想象中的文件结构去找、找不到就当成没记** —— A4 的结构是 `{列名: [20 轮秒数]}`。
- **四通道在测试机上全部可读（2026-10-14，全部 `completed=True` / `end_of_column`）**：
  ARP `ipNetToMediaPhysAddress` 7 行、`ifName` 与 `ifOperStatus` 各 57 行、
  端口 PVID（Q-BRIDGE）52 行、LLDP `lldpRemPortId` 2 行。
  **LLDP 能读是有配置前置条件的**，见 §十二——不是所有设备都读得到。
- **（2026-10-20 已达成）** 预检第 1 条：`dot1qVlanStaticName` 定点 GET 能区分「VLAN 在」与「VLAN 不在」——
  12 种固件上全部有返回值（预建 1–4094 的设备返回空串也算存在），
  而 2825（`V200R022C00SPC500`）VLAN 178、362（`V200R021C00SPC100`）VLAN 3000
  在设备上确实没建，两次 GET 都报 `noSuchInstance`。**空串 ≠ 不存在**这一条据此成立。
- **（2026-10-20 已达成）** 预检第 2 条：`dot1qVlanStaticEgressPorts` 对得上华为 trunk 的放行集合。
  **位序逐固件实测**（表与判据见 §5.5），端口号用 `dot1dBasePortIfIndex` 映射
  （`hwL2IfPortIfIndex` 在其中 4 种固件上返回 0 行，且与前者逐条相同，已改为不作首选）。
  真机验收 3 种固件 7/7 与 CLI `allowed_vlans` 一致；样本与探针见 `test/2026-10-20-vlan-egress/`。
  本机以外都没有该 VLAN 时不依赖这一叶。
- 其他品牌不在本项。不拿它们做通过门槛。
- **SNMPv3 凭证要用真机过一遍。** 建一份 `v3` 档案，至少覆盖 `SHA` + `AES-128` 这一组默认组合，与 `v2c` 档案各取一次 **`dot1dTpFdbPort`（取数阶梯第③级）**，MAC 集合一致才算 §7.6.9 的算法路径可用。

  > ⚠ **对照列已换（2026-10-14）：原写 `dot1qTpFdbPort`，在本批次固件上不可执行。** 全网 77 台复测表明该列**可达 75 台全部「子树实装、表存在但空」**（0 台有行），拿它做对照得到的是「空集 = 空集」，**零信息量**——判据本身要能被证伪，一个必然相等的比较验不了任何东西。换成 `dot1dTpFdbPort` 的理由有二：75 台里 **73 台有行**（中位 323 行），以及它正是 `mac_source = 'snmp'` 时读的那一列。**判据其余部分不变**：仍要求两侧 MAC 集合一致，仍以通过与否决定 §7.6.9 算法路径是否可用。

  **现状（2026-10-14）：v2c 对照已完成，通过。** 在 `.27` 上实测：临时给
  `snmp-agent sys-info version` 追加 `v2c`（**追加语义，`v3` 未被覆盖**）、
  临时建一个只读 community（名字必须 **8–32 字符**），然后**不改库、不改绑**——
  `switches.snmp_profile_id` 全程不动，直接用该 community 走 `_userdata()` 的
  `CommunityData(mpModel=1)` 分支。读同一列 `dot1dTpFdbPort`：
  **v3（SHA+AES-128）13 行 / 13 个唯一 MAC / 0.206 秒，v2c 13 行 / 13 个唯一 MAC / 0.131 秒，集合完全相等**。
  **§7.6.9 的 v2c 路径可用，`snmp_version` 三个取值至此全部有真机样本。**
  附带一个可用的量化：**v3 比 v2c 慢约 1.6 倍**（0.206s vs 0.131s），
  即 USM 的认证 + 加密开销，§2.5 估算 `T_round` 时可参考。
  **实验已完整撤销**：设备配置哈希 `3963c5541a304e6a`、276 行，与实验前逐字节一致，
  全程未执行 save / `save_config()`。
  过程记录与三条命令语法的实测更正见 `test/2026-10-14-a-class-test-plan/a8_v2c_read.py`。

  `AES-192` / `AES-256` **改为放弃实测（2026-10-14 定）**：这两档没有标准 OID（`snmpPrivProtocols` 只分配到 `.2.4`，RFC 7860 定义的只是 auth 一侧，见 §7.6.9.5），只能试企业号那一族（PySNMP 的 `1.3.6.1.4.1.9.12.6.1.101` / `.102` 与 `1.3.6.1.4.1.9.12.6.1.1` / `.2`）。**但实测必须改设备侧 `usm-user` 的 privacy mode，改坏即断采集**，而 .27 既是唯一可写设备、又是当前唯一在测设备——**代价大于收益**。故按 §7.6.9.5 **保持双候选、不写死 OID 族**，此项标为未测；`MD5` 与 `DES` 只确认能被设备接受即可，不作为推荐组合。

### 15.2 检测延迟与并发度实测 【go/no-go 门槛】

> **状态（2026-10-28 收口，P0-1 / P0-2）：三个子项全部有实测数字与判据结论，其中第 2 项的规模化外推判为「现有数据无法判定」。**
>
> | 子项 | 状态 | 一手数字 |
> |---|---|---|
> | 1 `T_snmp` 口径 | **闭合**（2026-10-16 两步拍板落地） | A4′ 逐台 P95 中位 4.27 秒、max 55.67 秒、`Load(P=60)=19.020`；后续 10-16 / E1 两批把 `Load` 定为**上界读**（10.034 / 12.810 / 19.020，极差 1.90×） |
> | 2 模拟 N 台 + `S ≤ P` | **当前规模达成；规划规模判不了** | 当前 77 台：W2-5 真机 20 轮 + W 扫描 19/13/8，墙钟中位 62.36 秒、`P=90`、`W=19`。200 台：复现闸误差 **3.1% ≤ 10%** 才放行外推，乐观界 **43.7–77.7 秒**、保守界 **130.7–144.4 秒**，差在 `C ∝ N` 这条**只有单一规模样本**的标度假设上 |
> | 3 per-host 锁尾延迟 | **达成（原判据已更正）** | 原判据 `p99(锁等待)+max(持锁) ≤ 60` 的**第一项恒为 0**（实现不等待）；改测四组量：锁固有开销一轮 77 台 **0.10 秒**、争抢 busy **0 / 29% / 10%**、续租单遍 **0.028 秒**、安全性质 **8 条全过**。`COLLECT_TIMEOUT_SEC` **不改**（MAC 段最长持锁 29.47 秒 < 60） |
>
> **随附四条待拍板见 D16–D19**（`test/2026-10-28-p0-plan/NetPulse P0 收尾实施计划 2026-10-28.md` §10.5）：
> `LOCK_TTL_SEC` 是否下调、§2.4「等待」与实现「立即 busy」取哪一边、
> 旁路列段是否补锁、派发顺序改 LPT 是否立项。


**必须用负载仿真，不能只测单台，也不能只靠几台真机**（V5-P1-3）：

1. ~~**用 GETBULK 重测 `T_snmp`**~~ **已完成（2026-10-13 首测，2026-10-14 补样本量，2026-10-15 A4′ 放宽超时重测）**：口径见 §2.5。**A4′ 放宽超时重测已完成（2026-10-15，`snmp_timeout=8` / `retries=1`，72.3 分钟 / 并发 3 / 77/77 台有样本）**：单轮 P95 中位 **4.27 秒**、范围 **1.40–55.67 秒**，`Load(P=60) = 19.020`（A4 的 4 秒口径为下界 17.962，修正 +5.9%）。**A4 的两条向下偏差已消除/量化**（§2.5 更正框）：「满 20 轮」选择偏差消除（零有效 1→0、满轮占比 23.7%→54.2%），4 秒作废慢轮量化为 1.6% 残差（108→25 轮）；慢轮微观成因已逐列拆开为**丢包**（每丢一跳约 9 秒）。**本项状态：`T_snmp` 口径已定为 8/1 下的实测值；两步拍板已于 2026-10-16 完成、本项闭合**——① `walk_column` 默认值 `4/1`→`8/1` **已改**（§4.3.3 第九条处置）；② `COLLECT_TIMEOUT_SEC` 默认 30→**60** 已定（两个口径下 >60 秒轮均为 0、全局最大 55.67，`LOCK_TTL` 随之 75，§2.4）。**20 台单轮 P95 已超 30 秒**（A4 时 15 台）。CLI 回退设备另测 `T`，不得用 4 秒回填 SNMP；**→ 2026-10-15 N3 已补 CLI 侧的 `T`（必采 E4 落地）**：10 台真机、SSH 只读抓取，**含建链的 `T` 中位 15.402 秒**（5.33–18.662、均值 12.143，n=10；**建链中位 13.383 秒是大头、命令中位 1.868 秒**）。**这组数是 CLI 回退侧的 `T_round,i` 实测，不是 SNMP 主路径的 `T_snmp`，也不进入上面的 `Load`**；样本 n=10、同一批次，分位数未稳，引用时连 n 一起给。§15.9 那个「`.27` 上 0.51 秒」不含建链，与本组数不是同一种量；
2. **模拟 N 台设备**并注入延迟。SNMP 主路径按 §2.5 的 `Load` 核算 `S = Load × P / W`，再看 `S ≤ P`。walk 每轮算一次工时，不乘 `K_ssh`。向导的 15 秒不能回填成 `T_snmp`。只有模拟「全网 CLI 回退」时才比对 §10.2 的 2 / 5 / 14；
   >
   > **状态（2026-10-28，P0-1，`test/2026-10-28-p0-plan/scale_extrapolate.py`）：已做到现有数据的极限，结论是「判不了」，不是「过」也不是「不过」。**
   > 做法：**复现闸先行**——先用 W2-5 的 20 轮窗口（run 530–549，W=19）标定
   > `墙钟 = ΣT/W + 固定开销`，模型给出 60.45 秒 vs 实测 62.36 秒（**误差 3.1% ≤ 10% 才允许外推**），
   > 再把 200 台分两个模型外推：**乐观界**（拿 W=8 的逐台值当净耗时、假设加 `W` 有效）
   > 给 43.7–77.7 秒，**保守界**（`C = ΣT/W` 正比台数、与 `W` 无关）给 130.7–144.4 秒。
   > **两个界差出一倍，而差全在一条无法验证的假设上**：**`C ∝ N` 的标度只有 77 台一个规模样本，验不了。**
   > 所以本项**不签达成**，签「现有数据判不了 + 收窄路径」：
   > ① 放量到 120–150 台时同一窗口跑 20 轮直接测标度（最便宜，随放量自然发生）；
   > ② 改派发顺序 LPT 约值 12 秒（见 §2.5.3 更正框）；③ 拆事务只值 3.4 秒；
   > ④ 继续降频是唯一能动采集段的杠杆；⑤ 把 `P` 提到 150–180 秒换确定性。
   > **口径纪律**：memory 锁轮次与 redis 锁轮次**从不互算**；`T_round,i = mac + side`
   > （`per_switch_sec` 的值是 dict 不是标量）；P95 一律 nearest-rank，不与中位数互填。
3. ~~测量 per-host 锁等待的尾延迟，回填 `COLLECT_TIMEOUT_SEC`。不验证「取消正在运行的 SSH」——该手段不在方案内。~~ **已做（2026-10-28，P0-2，`test/2026-10-28-p0-plan/lock_tail.py`），但测的不是这一句**：

   **原判据测的是不存在的行为。** 「锁等待」在实现里没有对应路径——`try_acquire` 非阻塞、
   拿不到立即 busy、读侧放弃这台、写侧本轮不下发（详见 §2.4 的更正框）。
   **照字面重造一个阻塞路径再测它，测到的是我自己的脚本，不是产品**，
   所以把本项改成四个真实存在的量，全部用达梦里的**真实逐台 `per_switch_sec`** 重放、
   只用 `RedisHostLock`（`MemoryHostLock` 无网络往返，测它得不到投产信息）：

   | 子项 | 结果 | 判定 |
   |---|---|---|
   | 锁固有开销 | 每台一次内联往返均值 **1.3ms**，一轮 77 台 **0.10 秒**（p95 0.25 / max 0.30 秒） | **不是瓶颈**。占每轮固定开销（14.6–18.8 秒）0.6%–1.8%。★ `n=77` 时 nearest-rank 的 **p99 = max**，故本项**不报 p99**，只报均值与上界 |
   | 争抢漏采率 | 单副本 busy **0**（对照干净）/ 两副本整轮重叠 **29%**（每副本漏采 22–23 台）/ 采集轮进行中下发抢 20 台 → **下发侧 10%、采集侧 0** | 双副本重叠**本应由全局轮次锁挡住**，per-host 是第二道；下发侧 10% 是投产后会真实看到的 `host_lock_busy` |
   | 续租单遍耗时 | 最大 **0.05 秒** ≪ 10 秒节拍，**失败 0 次**。扫描对象是在飞台数 `W` 而非 `N` → **与规模无关** | §2.4 第 3 条成立，且 200 台也安全 |
   | 安全性质 | **8 条全过**：未持有者 release 是空操作、**错 owner 的 release/renew 被 Lua 挡下且不延长租约**、`renew_failed` 信号位置位、持有者消失后 TTL 到期自动让位、全局轮次锁非阻塞 | §2.4 第 1 条（比对标识）与第 2 条（租约）实现正确 |

   **回填 `COLLECT_TIMEOUT_SEC` 的结论：不改。** 判据按锁真实覆盖的 MAC 段读，
   实测最长持锁 29.47 秒 < 60 秒；`T_round`（`mac+side`）最大 63.03 秒是**两段各自计时**的叠加，
   不构成超时被击穿。**本项状态：达成（口径已更正）。**
   **随附两条已于 2026-10-29 拍板并落地**：
   ① §2.4「等待」与实现「立即 busy」的分歧——**取实现、改文档**（D17），代码零改动；
   ② 旁路列段**已补 per-host 锁**（D18），锁覆盖占比 46.5% → 100%（`lock_coverage.py`），
   回归用例 `test_side_walk_takes_the_host_lock` / `test_side_walk_fails_when_the_lease_was_lost`。
   另：`LOCK_TTL_SEC` 从 75 上调到 300 的那条环境前提（Redis 时钟跳变 116.7 秒）
   已在 Linux 上重测为 **0.001 秒**，**D16 拍板维持 300**，见 §2.4 的更正框。

> V4/V5 的 SLA 错误都源于"用单台测时延推算全网"。本项的核心是**验证规模化后的调度行为**，不是验证单台时延。

### 15.3 CLI 下发验证

> **状态（2026-10-28 收口，P0-5）：两条通道都已判定，本项闭合；留一条永久接受。**
> - **达成**：Netmiko 的 `shutdown` / `undo shutdown` 在 **两种固件**（`.27` V200R022C00SPC500、
>   `.26` V200R010C00SPC600）上实测通过，**全程无 `save`、无 `save_config()`**；
>   成败判定必须解析回显（Netmiko 对不存在的命令**不抛异常**）；生效读数已核
>   （`display current-configuration interface` 出现 ` shutdown`、`brief` 里 PHY 变 `*down`）。
> - **已定案（不是「未测」）**：`ifAdminStatus` 的 SNMP SET **不可用**，根因是 VACM **只给了 read-view**，
>   与凭证是否为空无关 → **`enforce` 只能走 CLI**（A9）。
> - **永久接受 / 已移出产品路径**：本节原先那条「`port access vlan` 的实际下发未单独验证」
>   **随 `isolate_vlan` 退场而失效**——2026-10-21 拍板后产品只发
>   `interface X` + `shutdown` / `undo shutdown`（`enforce_draft.py:86-89`、`block_records.py:63-67`），
>   **没有任何路径下发 `port access vlan`**。
>   顺带记一句因果：`port access vlan` 本来就是**思科语法**，华为 VRP 上是 `port default vlan`
>   （§九 已于 2026-10-17 更正），所以「未验证」的那条命令**本来也不该下发**。
> - **仍未做（属 §15.9 / N2，不阻塞本项）**：单台**多口批量**下发的真机记录只有 2026-10-27 那一次。


在华为 VRP 上验证两条通道：`ifAdminStatus` 的 down/up，以及 Netmiko 的 `shutdown`、恢复管理状态、`port access vlan`。确认会话里没有 `save`，也没有 `save_config()`。其他品牌不在本项。

**2026-10-14 部分完成（V200R022C00SPC500，见 §十五）**：

- ✅ Netmiko 通道的 `shutdown` / `undo shutdown` / `port default vlan` 已验证，会话中**全程无 `save`、无 `save_config()`**。
- ✅ `send_config_set` **自动 `system-view`**，不需要手工切视图。
- ✅ 成败判定：**必须解析回显**。对不存在的端口 Netmiko **不抛异常**，回显含 `Error: Wrong parameter found at '^' position.`。
- ✅ 生效读数：`display current-configuration interface` 出现 ` shutdown`，`display interface brief` 的 PHY 变 `*down`。
- ❌ ~~**`ifAdminStatus` 的 SNMP SET 通道未测**（本轮只测了 CLI 侧）。该项仍为未完成，需要写凭证（`snmp_write_community_encrypted` 或 v3 auth/priv）实测 SET 与回读。~~
  **2026-10-14 已测（`.27`，A9）：结论是「不可用」，原因是 VACM 授权限制，不是凭证问题。**
  实测：`GigabitEthernet0/0/5`（ifIndex 11，基线 `admin=1 oper=2`）下发 SET `ifAdminStatus=down`，
  设备返回 **`errorStatus = 16 authorizationError`**，端口状态未变（`admin` 全程 1，回到基线）。
  **认证是通的**——同一套 v3 `u1` / SHA / AES-128 读所有表都正常，
  **被拒的是「写」这一步**：SNMPv3 的读视图与写视图是两套 VACM 授权，
  `.27` 的 `snmp-agent group v3 nms01 privacy read-view HWview`（`running_config` L237）
  **只给了 `read-view`、没有给 `write-view`**。

  **因此要更正一条容易推错的因果**：**`write_community` 为空、auth/priv 全对，
  都推不出 SET 可用。** 凭证正确只保证「身份认得出来」，能不能写由设备的视图授权决定，
  这是设备侧配置，**产品侧改任何字段都改不动它**。

  **对本方案的影响**：**`enforce` 只能走 CLI**（Netmiko），不能走 SNMP SET。
  连带的后果链要写明：CLI 占 SSH 会话 → 同一台设备的会话串行靠 §2.4 的 per-host 锁 →
  **阻断到达时若该设备正在采集，要等到锁释放，最坏一次 `COLLECT_TIMEOUT_SEC`**——
  这正是 §2.4「对外口径」那句话的由来。**若将来要把 SET 用起来（省掉一个 SSH 会话），
  前提是现场给 SNMP 组补 `write-view` 并把 `ifAdminStatus` 纳入**，
  这属于**现场配置变更，不在本产品的职责范围内**。

  脚本与证据：`test/2026-10-14-a-class-test-plan/a9_ifadmin_set.py`
  （默认 dry-run，`apply` 过「实验端口白名单 + 禁碰清单」两道闸，`ifIndex` 必须由 `ifName`
  解析、不接受直传数字，全程不 save，SET up 失败时提示人工 SSH `undo shutdown` 兜底）、
  `a9_plan.json`、`a9_set_result.json`。
- ~~❌ `port access vlan` 的实际下发未单独验证（只验证了已配置的 `port default vlan 13` 能被读回）。~~
  **【2026-10-28 收口：整条作废，作废原因不是「测过了」**（上面状态框第 4 条**已把语法层面定死**：VRP 上是
  `port default vlan`，`port access vlan` 是思科那一族、在这批设备上**根本不存在**）；
  而且 2026-10-20 接线后的 enforce 产品路径**只发 `interface X` + `shutdown` / `undo shutdown`**
  （`enforce_draft.py` / `block_records.py` 当时只发 `shutdown` / `undo shutdown`）。
  **2026-11-19 P3 恢复了改 VLAN 的产品路径**：执行器下发 `port default vlan <vid>`，
  真机证据见 `test/2026-11-19-p3-isolate-26/`（`success / tested_isolate`，读回 PVID=3500）。
  语法层面的结论不变——VRP 上是 `port default vlan`，不是 `port access vlan`。

### 15.4 阻断回滚验证

> **状态（2026-10-29 收口，P0-4）：四项全部闭合——两项达成、一项随动作退场关闭、一项真机 `dry_run` 已留档。**
> - **达成**：「不保存则重启回到启动配置」**动态验证过**（下发 `shutdown` 不 save → `reboot` → 端口精确回基线），
>   这是 V7 那条硬约束唯一的实测证明；`undo shutdown` 后逐字节回基线。
> - **关闭（不再验证）**：`isolate_vlan` 那一半——**动作已于 2026-10-21 人工拍板退场**，
>   验证对象不存在了。**注意本项下面那条 ❌ 原先写的是「降级分支待测」，那个方向已经作废**，
>   详见下面就地更正。设计与证据仍保留在 §5.5 / §5.6 / §15.9.2，**删掉的是待测项，不是证据**。
> - **✅ 已留档（2026-10-29，P0-4）：「trunk 口被产品主动拒绝」拿到真机 `dry_run` 证据。**
>   设备 111（`V200R022C00SPC500`），注入前该口在库里是 `role='downlink'` + `link_type='trunk'`，
>   **只在脚本层把 `role` 改成 `'user'`**（不改库），跑一轮 `ENFORCE_MODE=dry_run`：
>   该口 3 条非白名单 MAC 全部 `reason=skipped_not_access`（`detail="link_type='trunk'"`），
>   `_dispatch_enforce` **未被调用**、通道工厂 **0 次**、`block_records` **6→6**、本轮 `task_runs` id=796 `ok`。
>   **没有下发任何命令，所以配置哈希不变是构造性成立**——这里真正要证的「零命令下发」由通道工厂计数承担。
>   同一份数据的**离线对照**（抹掉 `link_type`/`allowed_vlans` + 一条内存 ghost `shutdown` 策略）出现 **5 条 enqueue**，
>   证明修复前的失效不是纸面推论。见 `test/2026-10-28-p0-plan/p0_4_trunk_guard_probe.json`。

对 access 口下发 `isolate_vlan` 后，按 `snapshot_id` 恢复 `access_vlan`。另取一个 trunk 口，确认动作被拒绝且模式未被改成 access。验证不保存配置时，设备重启后端口回到启动配置。

**2026-10-14 部分完成（V200R022C00SPC500，见 §十五）**：

- ✅ **「不保存配置时，设备重启后端口回到启动配置」已动态验证**（此前只是静态推论）。下发 `shutdown` 且不保存 → `reboot`（第一次提问答 `N`）→ 约 120 秒后 SSH 恢复 → 端口**精确回到基线**（`shutdown` 消失、`port default vlan 13` 保留）。这是 V7 那条硬约束的完整实测证明。
- ✅ 回滚的可恢复性：`undo shutdown` 后逐字节回到基线。
- ❌ ~~**`isolate_vlan` 那一半无法执行**——该固件上没有对应命令（`isolate-port vlan` / `port isolate vlan` / `isolate-port enable` 全报 `Error: Wrong parameter`，唯一可用的是 `port-isolate enable group 1`，是隔离组不是隔离 VLAN）。**2026-10-14 已定案（方向②，见 §5.6 第 2 条）**：本固件属「未确认」，该动作在这台上一律降级为 `shutdown`（§5.2 第 6 条）。所以这一项已经不是「待定案」，而是**降级分支待测**——要等 enforce 写出来才能在本机验：请求 `isolate_vlan` → 实际下发 `shutdown` → `block_records.action_taken` 与 `detection_events.detail` 都写明降级。~~
  **→ 2026-10-28 收口：这一条整体作废，原因不是「测过了」而是「没有对象了」。**
  `isolate_vlan` 已于 **2026-10-21 人工拍板退场**（退场计划第 5 步落地），**降级成 `shutdown` 这条路已经不存在**：
  接口收到 `isolate_vlan` 直接 `400 isolate_vlan_disabled`，引擎遇到库里的历史行按 `action_disabled` **跳过、一条命令都不发**。
  **本项状态改为「关闭，不再验证」**；上面这段「命令不存在」的设备事实**仍然是证据**（§15.9.2 留档不删）。
- ✅ **已闭合（2026-10-29，P0-4）**：「trunk 口上动作被拒绝且模式未被改成 access」这一项拿到了真机 `dry_run` 证据。
  2026-10-28 那轮做的是反向实验：确实把 access 口改成了 trunk 并追加 VLAN，验证了改动与回滚。
  **原判据里那句「尚无 enforce 代码可测」在 2026-10-20 就已过时**——enforce 路径当天接线，
  拒绝分支在 `enforce_plan.py:288`（`skipped_not_access`，判据是「配置原文里没有 trunk 特征」而非 `link_type=='access'`，见 §5.1），
  并有单测钉住；执行器还会用 `enforce_exec.live_refusal_reason` 对着**设备原文**再判一遍。
  **2026-10-29 用 111 的 `GE0/0/8` 补齐了真机那一半**：`dry_run` 下该口 3 条 MAC 全部 `skipped_not_access`、
  通道工厂 0 次、`block_records` 无新增（6→6）。**同时发现这道闸当时其实没生效**（`load_inputs` 丢列，已在 §5.1 记明并修复），
  所以这次留档的价值不只是「补一条证据」，而是**先修好再证**。

### 15.5 拓扑还原度

> **状态（2026-10-28 收口，P0-5）：达成——已有全网量化数据，且拓扑页与 Visio 导出已落地（§二十四）。**
> 三个口径**都要一起报**（少一个就误导）：端到端 **74.1%**、可判定部分 **126/137 = 92.0%**、
> 结构性不可判定 **30 条**（对端 `lldpRemSysName` 为空，LLDP 的 system name TLV 是可选的）。
> **本项没有遗留待测**；剩下的「还原率能不能再提」取决于对端是否上报 sysName，**不是本产品能改的**。

开启 LLDP 统计链路还原率，覆盖 sysName 不匹配场景。第一版只验证 SNMP 的 `lldpRemTable`。walk 成功且 0 行记成功空表。walk 失败记失败，不因此做 CLI，也不增加 `K_i`。以后的 CLI 要先在这里锁定 ntc 模板。

**2026-10-14 全网实测（A6，77 台 / 76 台有效，第一份量化数据）**：

```
单侧声称的有向链路        170
双向确认的链路            126
端到端链路还原率          74.1%
可判定部分（对端 sysName 非空且在库）   137
可判定部分的还原率         126/137 = 92.0%
```

**三个口径都要报，少一个就会误导。** 只报 74.1% 会低估 LLDP 通道的能力；
只报 92.0% 又会掩盖「有 33 条永远判不了双向」这个结构性事实。**差别来自分解**：

| 类别 | 条数 | 占比 | 性质 |
|---|---|---|---|
| 双向确认 | 126 | 74.1% | — |
| **对端 `lldpRemSysName` 为空** | **30** | 17.6% | **结构性不可判定**：LLDP 的 system name TLV 是可选的，对端不上报就永远匹配不上 |
| 对端 sysName 存在但不在本批 | 3 | 1.8% | 未纳管设备 |
| 对端在库但没反向看到 | 11 | 6.5% | **本机没配 LLDP**（见下） |

**所以「还原率不足 100%」的主因是「邻居不上报 sysName」，不是本机配置问题。**
若把 3 台未配的补上（新增 11 条大概率双向），还原率只从 74.1% 升到 **75.7%（+1.6 个点）**——
**因果搞反就会去改错的东西**，所以这一条要写死。

**「0 邻居」与「读不到邻居」必须用 GETNEXT 区分，`walk_column` 的 0 行区分不了**
（`completed=True` / `rows=0` / `stop_reason=end_of_column` 三者在两种情况下完全相同，见 §4.3.1）。
实测有 3 台（851、853、2876）`completed=True` 且 0 行，但**被 11 台指向**——
它们不可能真的没有邻居。用 GETNEXT 判落点：三台的落点都是 `1.3.6.1.2.1.1.1.0`（**跳出 LLDP 子树**），
即 **`lldpRemEntry` 未纳入 SNMP 读视图**（就是本节开头那条配置前置），
而对照组 111 的落点是 `1.0.8802.1.1.2.1.4.1.1.4.8413.8.1`（留在子树内）。
**这 11 条单向全部来自这 3 台，是现场配置问题，不是协议能力上限。**

**未纳管设备的 sysName 长相（3 个，供 §7 的 `switch_ports` 与拓扑展示参考）**：
一个纯数字串（疑似 IMEI）、一个华为型号名（`DS-3E0510P-110W-E`）、一个**中文乱码**
（`å\xad\x9dæ\x84\x9fè¾¹ç\x95\x8cNSG`）。**乱码这一条是接收端的编码问题**——
PySNMP 返回的是字节串，按 UTF-8 解才对；若沿用默认编码，中文 sysName 永远匹配不上库里存的值。
**~~待定~~ 已定案（2026-10-28 收口，P0-5）**：解码**已在采集侧统一处理**，且**已同时考虑 GBK 上报**——
`collect_columns.py:76-92` 的 `_text()` 与 `:379-393` 的取值端按 **`utf-8` → `gbk` → `latin-1` 兜底**依次尝试，
并把命中的编码写进 `text_encoding` 一起入库（**没有把它当「反正是 UTF-8」硬解**）。
**本条那个乱码样本本身也验过了**：`å\xad\x9dæ\x84\x9fè¾¹ç\x95\x8cNSG` 按 UTF-8 重解 = **`孝感边界NSG`**，
即它是「UTF-8 字节被按 latin-1 读出来」，走 `_text()` 的 `hex` 分支就能正确还原。
**与 §十二 那条别混**：`lldpRemPortId`（列 7）的三条坏值**不是编码问题**（六种候选编码 0/3 解得出，见 §十二 ★ 那条），
只能靠形态校验标「未识别」——**同一节里两种乱码成因不同，处理方式也不同**。

**还原率的判据（本轮确立）**：
① **只做「对方也看到我」这一层，不做端口互指**——`lldpRemPortId` 的格式（接口名 vs 数字）
与对端本地端口名不保证同构，强行互指会把格式差异误报成链路缺失；
② `completed=False` 记采集失败、**不进分母**（残表与整表比出来的差异不是拓扑差异）；
③ `completed=True` 且 0 行**单列为「0 邻居」**，不并进「这台没连任何设备」；
④ **sysName 匹配不上的照样进分母**（就是本节开头要求覆盖的场景），只单列统计。

### 15.6 达梦建库 【一期前提，非立项门槛】

> **状态（2026-10-28 收口，P0-5）：达成，本项无遗留。**
> 空库 26 张表、约束、分区与 `IDENTITY`、`LENGTH_IN_CHAR=0` 的中文往返、UNIQUE 列多 NULL 共存、
> 凭证档案四条 CHECK/外键 `RESTRICT`、**旧库升级路径 002 / 003 / 004 / 005 / 006 / 007 六条脚本全部验过**，
> 并有 `backend/tests/test_dm.py::MigrationScriptTests` 的静态断言钉住写法。
> **两条达梦写法坑已进 §不可回退约束**（`model` 是保留字；布尔列不许写 `.is_(True)`）。
> **后一条的成因已于 2026-10-28 真库只读实测更正**：编译出的是 `IS 1` 而不是「`= true`」，
> 根因是 `supports_native_boolean = False`——**详见 §17.1.1，改 AGENTS.md 或写修复前先读那节**。
空库只用达梦方言执行 §7.4，跑通 CRUD、外键级联和分页。§7.5 只在旧库仍有 `ON DELETE CASCADE` 时执行，并确认先从 `user_constraints` 查出约束名再删除。`TIMESTAMP` 读写的是 UTC。本开发实例 `LENGTH_IN_CHAR` 改不成 1，中文往返按 §17.2 的加宽列验证：100 个汉字写入 `VARCHAR(300)` 必须成功，101 个必须失败而不是被截短。确认 UNIQUE 列上多个 NULL 可以共存（`block_policies.scope_key` 依赖这一点）。确认五张分区表（`device_location_history` / `detection_events` / `api_idempotency` / `audit_logs` / `switch_status_history`）的主键都包含时间列，并且 `INTERVAL` 按月自动建分区。确认 `IDENTITY` 在分区表上全表唯一。若达梦按分区各发一套 `IDENTITY`，或根本不允许 `IDENTITY` 出现在复合主键里，改为序列生成 `id`，主键仍是 `(id, 时间列)`。确认 `api_idempotency` 的 `GLOBAL` 唯一索引 `(client_id, idem_key)` 能拒绝同一票据在另一个月再插一行。达梦若拒绝这个不含分区列的唯一索引，则这张表不分区，改为按 `expires_at` 删除；不要把 `created_at` 加进该唯一索引。方言执行不了这些语句时，先改方言或只改 DDL，不把 §7.3 改成达梦专用类型。**凭证档案另需确认四条**：`credential_profiles` 的 `ck_credential_profile_kind CHECK (kind IN ('snmp','ssh'))` 能拒绝第三种取值；`uq_credential_profile_name` 能拒绝同名档案（停用后同名仍算重名，因为不物理删除）；`switches` 的两个档案外键 `RESTRICT` 能挡住对仍在被引用档案的 `DELETE`；resolve 前后 `switches` 上的密文确实变了，而 `snmp_profile_revision` 与档案 `revision` 相等。旧库还要确认 `003_credentials.sql` 的 5 个 `ADD COLUMN` 在已有 25 张表的库上能一次跑完，且加列后存量 `switches` 行的凭证列未被清空。2026-10-11 在 `dm8-NetPulse` 上已通过：25 张表建齐；`switches.name` 写入 100 个「测」后 `LENGTH` 为 100、`LENGTHB` 为 300，101 个报 `-6169` 而不是截短；两条 `scope_key` 为 NULL 的策略可以共存；`audit_logs` 跨月两行的 `id` 是 1 和 2，并自动出现新分区；同一 `(client_id, idem_key)` 跨月第二行报 `-6602`。这台库因此不改用序列，也不取消 `api_idempotency` 的分区。删除交换机后，`ON DELETE CASCADE` 的端口行一并消失。`ORDER BY id LIMIT 1 OFFSET 1` 返回了第二行。**2026-10-12 凭证档案的四条在同一实例上通过**：`credential_profiles` 与 `switches` 用 `DROP ... CASCADE` 清空后重跑 `001_schema.sql` 的 44 条语句，建齐 26 张且顺序正确（档案必须排在 `switches` 前）；`kind='snmpv4'` 被 `ck_credential_profile_kind` 拒绝；档案停用后同名仍被 `uq_credential_profile_name` 拒绝；`snmp_priv_protocol` 非空而 `snmp_auth_protocol` 为空被 `ck_credential_profile_snmp` 拒绝，`SHA` + `AES-128` 可写入；对被 `switches` 引用的档案执行 `DELETE` 被两个 `RESTRICT` 外键挡住，把 `switches.snmp_profile_id` 置空后可删；改档案时 `switches.snmp_profile_revision` 不自动联动。**`003_credentials.sql` 已在旧库形态上执行通过，并查出一处硬语法错误（原写法根本跑不起来）**：在「25 张表的旧库」上原样执行，`ALTER TABLE switches ADD COLUMN snmp_profile_id BIGINT REFERENCES credential_profiles(id) ON DELETE RESTRICT` 被达梦直接拒绝，报 `[CODE:-2751] 增加列时不允许同时建立引用约束`。**拆成两句即可**：先 `ADD COLUMN <列>`，再 `ADD CONSTRAINT <名> FOREIGN KEY (…) ON DELETE RESTRICT`；两个外键仍是 `RESTRICT`，语义不变。脚本已按此改写，并加了 `backend/tests/test_dm.py::MigrationScriptTests` 四条静态断言（`ADD COLUMN` 里不许带 `REFERENCES`、两个外键各自一句、顺序是先列后约束、「空库不要执行」的注释不许被删）。**断言全过**：25 表 → 003 跑完 10 句 → 26 张表、`switches` 23 + 5 列、**存量行的原值未动且新列为 NULL**、被 `switches` 引用时 `DELETE credential_profiles` 被 `RESTRICT` 挡住；临时用户已删除。**与空库脚本的写法差异不是笔误**：`001_schema.sql` 把这两个外键写在 `CREATE TABLE` 内部是合法的，受限的只是 `ALTER TABLE … ADD COLUMN`。此前那句「本次走的是重建空库，所以语法尚未验证」正是它一直没被验的原因——**没有受害者**。

**002 与 007 也在 2026-10-15 验过（同一套旧库复刻，`test/2026-10-15-offline-fixtures/run_legacy_002_007.py`）**，结论三条：

1. **002 原样执行就生效，脚本注释里的「先手工 DROP」并不必要。** 实测：`config_backups` 的外键从 `CASCADE`（删父记录成功、子记录跟着没）变成脚本指定的 `NO ACTION`（删父记录被 `[CODE:-6607] 违反参考约束` 挡住），**条数 1 → 1** —— 达梦的 `ADD CONSTRAINT` 是**替换**同列旧外键，不是并存。注释已按实测补写（保留那条手工 DROP 是为兼容「库里有多条外键」的情况）。
2. **002 描述的那个库状态在 git 里根本不存在** —— `001_schema.sql` 的第一个提交（`117f003`）里 `config_backups` / `task_runs` 就已经是 `RESTRICT`。所以它一直没有可复现的目标库，也就一直没有执行记录。验证用的 CASCADE 形态是合成的（`legacy_001_fk_cascade.sql`，只改这三处 RESTRICT）。**判据必须是行为**：本次先取错快照（用了 `117f003` 那版），按 `DELETE_RULE` 一度得出「达梦不认 CASCADE」的假结论——**差一步就把一个假的达梦缺陷写进文档**。
3. **007 通过，且它的纪律被静态断言钉住**：列 `VARCHAR(128)` 建出、存量行 NULL、脚本自带的核查 `SELECT` 可跑；**不许加回填 `UPDATE`**（那会让「执行这条脚本」静默变成对全网发一轮 SNMP）。004 → 005 → 006 → 007 四条串跑也通过：26 张表、`mac_source` 等五个列都在、`snmp_l2mam` 能写进 005 放宽后的 `CHECK`。静态断言见 `backend/tests/test_dm.py::MigrationScriptTests`。

**旧库升级路径至此四条脚本全部验过**（002 / 003 / 004 / 005 / 006 / 007）。验证脚本在 `test/2026-10-15-offline-fixtures/run_d1_legacy_alter.py`（003）与 `run_legacy_002_007.py`（002 / 007 / 串跑），两者都用 `--cleanup` 清遗留临时用户。在「25 张表的旧库」上原样执行，`ALTER TABLE switches ADD COLUMN snmp_profile_id BIGINT REFERENCES credential_profiles(id) ON DELETE RESTRICT` 被达梦直接拒绝，报 `[CODE:-2751] 增加列时不允许同时建立引用约束`。**拆成两句即可**：先 `ADD COLUMN <列>`，再 `ADD CONSTRAINT <名> FOREIGN KEY (…) ON DELETE RESTRICT`；两个外键仍是 `RESTRICT`，语义不变。脚本已按此改写，并加了 `backend/tests/test_dm.py::MigrationScriptTests` 四条静态断言（`ADD COLUMN` 里不许带 `REFERENCES`、两个外键各自一句、顺序是先列后约束、「空库不要执行」的注释不许被删）。**断言全过**：25 表 → 003 跑完 10 句 → 26 张表、`switches` 23 + 5 列、**存量行的原值未动且新列为 NULL**、被 `switches` 引用时 `DELETE credential_profiles` 被 `RESTRICT` 挡住；临时用户已删除。**与空库脚本的写法差异不是笔误**：`001_schema.sql` 把这两个外键写在 `CREATE TABLE` 内部是合法的，受限的只是 `ALTER TABLE … ADD COLUMN`。验证脚本 `test/2026-10-15-offline-fixtures/run_d1_legacy_alter.py`（用 `git 117f003` 的 25 表版快照复刻旧库，`--cleanup` 可清遗留临时用户）。此前那句「本次走的是重建空库，所以语法尚未验证」正是它一直没被验的原因——**没有受害者**。验证脚本在 `test/2026-10-12-credential-rebuild/`，它绕开 disql，直接用 dmPython 逐句执行脚本，因此不受本节记的 GBK 预扫描问题影响。

### 15.7 ARP 的 VLAN context 与 IP 归属 【非门槛】

> **状态（2026-10-28 收口，P0-5）：永久接受（显式未验证）。**
> 这一项要的是**「两台 L3 同时拥有同一 MAC」的样本**，本批网络里没有这个形态，
> 且验证它需要**可写设备**做拓扑改造——不是读一遍就能定的。
> **所以 §4.4 的「按接入 VLAN 选网关、而不是后写覆盖」这条选择逻辑目前只有代码与单测证据，没有真机证据。**
> 出现那台设备时再测，**在此之前不要把它写成已验证**（属 §十五 分类表里的 A7「永久接受」）。
> **影响面有限**：ARP 是旁路列（T2 档、10 轮一次），**不是准入判定输入**。

在华为设备上读取 ARP，并造两台 L3 同时拥有同一 MAC 的样本，确认按 §4.4 选中接入 VLAN 的网关，而不是后写覆盖。第一版不实现其他品牌的 VLAN context。

测试床是华为 VRP 真机。其他品牌不作为本项门槛。

### 15.8 上联 trunk 追加一个 VLAN 【非门槛，三期】

> **状态（2026-10-28 收口，P0-5）：样本只有一半（V200 有、V600 无），且落地前提已经破了一处——属三期，本项标「显式未验证」。**
> - **已确认**：**V200R022C00SPC500**（`.27`，S5735S-S48T4X-A）一份样本通过
>   （追加语义、读回、保存命令与确认提示均有记录，见 §15.9）。
> - **未取**：本项判据原文要求「**至少 V200 与 V600 各一份**」，**V600 那一份没有**
>   ——407（`V600R023C00SPC500`）不是 VRP 且无 access 口（§不可回退约束 ④），
>   本批网络上拿不到可用的 V600 trunk 样本。**所以「样本未通过的固件不得 apply」这条
>   对 V600 族是**当前唯一正确的处置**，不要当成待办清掉。**
> - **★ 落地前提破了（本轮读代码新发现，必须记在这里）**：
>   放行判据模块 `vlan_egress` **已随 `isolate_vlan` 退场被删**，
>   而 `trunk_path.py` 原先**唯一的生产调用方就是隔离 VLAN 的预检服务**。
>   所以 `uplink_plan` 现在**没有生产调用方**，`edge_verdicts` **只能由外部注入**，
>   不给时一律返回 `unknown / egress_unsampled`（**这个默认值不要改成 `pass`**）。
>   **三期实现 §二十一 时必须先把放行判据的来源补回来**，否则路径判据会静默停在 `unknown`。

在华为 VRP 上按固件分开取样本（至少 V200 与 V600 各一份）。对同一 trunk 先读出现行放行集合，再确认厂商命令是「追加一个 VLAN」还是「用本次提交的列表替换整表」。替换语义下，写入集合必须等于当前集合并上这一个 VLAN。样本未通过的固件不得 apply。同时记录该固件的保存命令和确认提示；记录完成前不得发送 `save`。

**2026-10-14 实测：V200R022C00SPC500（S5735S-S48T4X-A）已通过，本项在该固件上转为已确认。** 见 §十五 末的写入类操作实测记录。逐条：

| 操作 | 实测结果 |
|---|---|
| `port trunk allow-pass vlan add 13` | **`Error: Wrong parameter found at '^' position.`** —— 该固件**没有 `add` 关键字** |
| `port trunk allow-pass vlan 13`（不带 add） | 初始 {177,241,321} → **{13,177,241,321}**，**是追加语义，不覆盖整表** |
| `undo port trunk allow-pass vlan 241` | [13,177,241,321] → **[13,177,321]**，**只移除指定 VLAN** |

结论：**与本节原先担心的「覆盖整表」相反，该固件是追加语义。** 所以 apply 可以只提交这一个 VLAN，不需要读改写整个集合，也就不需要 §21.1 的「集合 ∪ {新 VLAN}」兜底算法——但**那个兜底算法必须保留**，因为它服务于尚未测过的固件。V600 仍为未测，**V600 上不得 apply**。

另记三条操作层约束，均已踩过：

1. **`add` 关键字不要写进命令**。这台设备直接报 `Wrong parameter`，而这正是 §21.4「禁止发出效果等于『放行集合 = {新 VLAN}』的命令」的反面陷阱——写 `add` 会整条失败，失败回显如果不解析，就会被当成已下发。
2. **`link-type` 的切换不可逆。** 端口原是默认 access（配置里没有 `port link-type` 这一行），改成 trunk 再改回 `port link-type access` 会留下一行**显式**配置，与原始状态不逐字节相同。要还原必须再发 **`undo port link-type`**。这条直接决定 §5.6 第 5 条的恢复算法：**逐字段比对补偿，不是反向命令。**
3. **`undo port trunk allow-pass vlan 177 241 321`（一次多个）会 `ReadTimeout`**，必须逐个 undo、每条之间读回确认。

**保存命令与确认提示（本固件，供 §21.4 使用）**：`reboot` 会问两次——

```
Warning: The configuration has been modified, and it will be saved to the next
startup saved-configuration file flash:/vrpcfg.zip. Continue? [Y/N]:
System will reboot! Continue?[Y/N]:
```

**第一次答 `Y` 就等于 `save_config()`**（把配置写进 `flash:/vrpcfg.zip`）。§二十一 只在读回成功后才允许保存这一跳，届时按**本节记录的**交互执行，不调 `save_config()`。另外这两次提示都不返回用户视图 prompt，**Netmiko `send_command` 会因此 `ReadTimeout`**，须用 `write_channel` + `read_channel`。

路径上出现非华为交换机时 apply 拒绝。不为这些品牌编写命令。海康摄像头不进入本项。

本项不阻塞立项，但阻塞 §二十一 的 apply。dry-run 可以先按 LLDP 出路径。

### 15.9 写入类操作实测记录 【2026-10-14，已执行】

> **状态（2026-10-28 收口，P0-5）：已执行（两个固件），三项仍未跨固件——本项不是「待办」，是「已知边界」。**
> - **已覆盖两个固件**：`.27` V200R022C00SPC500（10-14）+ `.26` V200R010C00SPC600（10-17 复测，
>   9 条里 **7 条逐条复现**，另新增 2 条事实：`ifAdminStatus` 可读阻断态、`ifLastChange` 可量阻断时长 30.78 秒）。
>   全程无 `save`，实验端口**逐字节回到基线**（靠 running config 哈希比对确认）。
> - **仍未跨固件**：**T4 trunk 追加语义**、**T8 超时基准**、**T9 reboot 交互**（见下面 15.9.1 的清单）。
>   这三条**要等能连到对应设备/窗口再测**，在此之前 §二十一 与 §十五 的相关条目**不得写成已确认**。
> - **`isolate_vlan` 命令是否存在于 `.26`**：2026-10-21 退场时曾「不再阻塞任何路径」，
>   **2026-11-19 P3 恢复后重新成为产品路径**——`.26` 的 `V200R010C00SPC600` 已在 8 条隔离白名单内，
>   当天用产品执行器复跑通过（§15.9.2，证据 `test/2026-11-19-p3-isolate-26/`）。
> - **本节数据的用途要说清楚**：它是「设备行为基线」，**不是产品功能已验证的证据**——
>   10-14 那轮做的时候 `guard.phase1_enforce_jobs()` 还恒返回空。

**为什么单独记一节**：§15.3 与 §15.4 验证的是「功能做出来之后对不对」，而这一节验的是**在功能还没写之前，设备的真实行为是什么**。本仓库当前是一期骨架，没有 enforce、没有解除阻断、没有 trunk（`guard.phase1_enforce_jobs()` 恒返回空），而这台是库里唯一可做写入实验的交换机。**等这些功能要写的时候如果已经没有设备可连，就只能照文档拍脑袋**——所以先把行为测出来、写进文档。数据是产物，功能不是。

| 项 | 值 |
|---|---|
| 设备 | FutureMatrix **S5735S-S48T4X-A**，库内 `id=3172` |
| 固件 | **VRP 5.170 (S5735 V200R022C00SPC500)**，sysname `test` |
| Netmiko `device_type` | **`huawei_vrp`** |
| 实验端口 | GE0/0/2~6（shutdown / isolate）、GE0/0/10~12（VLAN / trunk） |
| **禁碰端口** | **GE0/0/1（up/up 下挂设备）、GE0/0/48（`description uplink-trunk-to-26`，到 .26 的真实上联）、Vlanif241、NULL0、MEth0/0/1** |
| 端口基线 | GE0/0/2~6 = `port link-type access` + `port default vlan 13`（管理 up / 物理 down）；GE0/0/10~12 = 仅 `shutdown` |
| 落档 | `test/2026-10-14-write-ops-baseline/`（`PLAN.md` / `NOTES.md` / 逐步脚本 / 读回存档） |

**选端口的原则**：GE0/0/2~6 是**管理 up / 物理 down**，admin 状态变化看得见（`down` → `*down`）而物理上本就没链路，不会误伤下挂设备。GE0/0/7~46 已是 `*down`，在它们身上做 shutdown 看不出任何变化，等于白测。全部实验跑完后逐端口复查，**8 个实验端口全部逐字节回到基线，设备无残留**。

#### 已确认的设备行为（后续开发直接取用）

1. **下发**：`send_config_set([f"interface {port}", cmd])` **自动 `system-view`**，结束时 driver 自发 `return` 回用户视图。回显结构：`system-view` → `[test]interface X` → `[test-X]cmd` → `return` → `<test>`。
2. **判成败必须解析回显，不看异常**（本轮最重要的一条）。对不存在的 `GigabitEthernet0/0/99`，**Netmiko 不抛异常**，而是：`interface GigabitEthernet0/0/99` 报 `Error: Wrong parameter found at '^' position.`，driver 仍停在 `system-view`，下一条 `shutdown` 再报 `Error: Unrecognized command found at '^' position.`。**只判异常会把失败当成功。**
3. **幂等有明确信号**：重复下发返回 `Info: Interface <port> has already been shutdown.`，配置行数仍是 1、不产生冗余行。首次与重复的回显不同，可用来识别「本次是重复投递」，但**不能用它判定首次成功**。
4. **生效读数**：`display current-configuration interface <port>` 出现独立一行 ` shutdown`；`display interface brief` 的 PHY 列变 `*down`。
5. **不保存 → 重启自动恢复：已动态验证。** 详见 §15.4。这是那条硬约束第一次拿到非纸面的证据。
6. **快照 7 字段的可得性**：`link_type`/`access_vlan`/`allowed_vlans`/`admin_status` 可得；**未配置的字段在输出里根本不出现**，落 `NULL` 不填默认值；**`native_vlan` 在 trunk 未配 PVID 时读不到**；`allowed_vlans` 存原始文本（`'177 241 321'`）；**`port_role` 不是设备字段**，取自台账 `switch_ports.role`。详见 §5.6 第 1 条。
7. **trunk 追加语义**：见 §15.8 的表。
8. **超时基准**（定 `read_timeout` 用）：`display current-configuration` **2.09s**（5782 字符 / 275 行）、`display interface brief` **4.27s**（最慢，要汇总全部 69 个接口）、`display mac-address` 0.51s。`port link-type trunk` 与 `port trunk allow-pass` 返回 `Info: This operation may take a few seconds...done.`，是耗时命令。
9. **reboot 交互**：见 §15.8 末。两次提问、第一次答 `N`、约 **120 秒**恢复。

#### 尚未解决 / 不得据此下结论

- ~~**`isolate_vlan` 的语义错配已定案（2026-10-14，方向②，见 §5.6 第 2 条）**：本固件无对应命令，属「未确认固件」，该动作降级为 `shutdown`。**待补的是降级分支的实测**（要有 enforce 代码才能在本机验），不再是设计空白。~~
  **【2026-10-28 收口：整条作废，且作废原因不是「测过了」】**`isolate_vlan` 已于 **2026-10-21 人工拍板退场**（见 §5.2 与本文件开头的 `isolate_vlan` 退场条目）：接口收到它回 `400`，引擎把手工插入的历史行按 `action_disabled` 跳过、**一条命令都不发**，**不降级成 `shutdown`**。
  **所以「降级分支的实测」这个待办对象已经不存在了**——留着这一条会让后人以为还有个未验证分支要补。**本节 15.9.2 的隔离命令实测留档不删**（那是设备行为证据，不是产品验证证据）。
- ~~**`ifAdminStatus` 的 SNMP SET 通道未测**（§15.3）。~~
  **【2026-10-28 收口：已测，结论是「不可用」】**2026-10-14 在 `.27` 以 A9 实测得 `errorStatus=16 authorizationError`，
  根因是该 group **只配 `read-view`、没有 `write-view`**（VACM 授权，不是凭证问题）→ **`enforce` 只能走 CLI**。见 §15.3。
- ~~**「trunk 口上主动拒绝阻断」这条护栏未测**——它属产品逻辑，没有 enforce 代码可测（§15.4）。~~
  **【2026-10-29 收口：真机 `dry_run` 已完成】**enforce 路径 2026-10-20 已接线，
  `enforce_plan.py` 的 `skipped_not_access` 分支 + 单测都在（§15.4 状态框）。
  2026-10-29 在 111 `GE0/0/8` 上跑 `dry_run`：该口 3 条 MAC 全部 `skipped_not_access`、通道工厂 0 次、`block_records` 6→6；
  **同一轮还查出这道闸此前实际没生效**（`load_inputs` 丢列，已在 §5.1 记明并修复）。证据 `p0_4_trunk_guard.json`。
- **未测「阻断已生效后再下发」**，而 `block_records` 未释放成功记录的判据正依赖这个场景。
- **未在有真实邻居的上联链路上测过**（GE0/0/48 全程禁碰）。
- **本轮全部结论限 V200R022C00SPC500。换固件必须重测**，特别是 T4 的追加语义与 T3 的命令名——**不同 VRP 版本可能不同**，V600 仍为未测。
  **→ 2026-10-17 已在第二个固件（V200R010C00SPC600 / S5720）上复测，见 §15.9.1：上轮 9 条里 7 条逐条复现（① 下发形态、② 必须解析回显、③ 幂等的 `Info:` 提示、④ 独立 ` shutdown` 行与 `*down`、⑥ 快照 7 字段可得性），另新增 2 条事实。**
  **仍未跨固件验证的：T4（trunk 追加语义）、T8（超时基准）、T9（reboot 交互）**。
  ~~`isolate_vlan` 命令是否存在于该固件~~ **这一项已随动作退场取消（2026-10-21），不再是待验证对象。**
  所以这条限制**从「全部限一个固件」收窄为「写入路径的 5 条已跨 2 个固件，trunk / reboot 仍限原固件」**
  （~~隔离命令~~ 已从待验清单里移除）。

#### 本轮 3 次「先查探针」

按 AGENTS.md 的纪律，探针报的数字在归因到设备之前先查探针。本轮三次，**共同点都是把「探针的说法」直接当成了「设备的事实」**：

1. **SSH 报 `No authentication methods available`** —— 看着像设备不支持这种认证，实际是 `_switch_probe_credentials()` 的第 4 个参数 `ssh_profile` 传了 `None`，`ssh_username` 为 `None`，**探针根本没提供认证**。
2. **「shutdown 也进了 saved-configuration」** —— `segment()` 拿 `return` 当段落边界，而整份配置**只在最末尾有一个 `return`**，于是从目标端口一路抓到文件末尾，把 `XGigabitEthernet0/0/1~4` 的 shutdown 算到目标端口头上。**设备是无辜的**；而这个错误结论一旦写下来，会直接推翻 V7 的一条硬约束。
3. **`expect_string="save or not"` 抓不到** —— 不是设备的问题，是**提示文本与预期不同**（见 §15.8）。用 `write_channel` + `read_channel` 把真实文本读出来才定下来。

**另有一条流程教训**：`shutdown` 的写入动作与 `note()` 记录动作写在同一个 `try` 里，记录一崩，**写已经发出去而恢复没跑到**，端口停在半个状态。写入类实验必须**写动作与记录动作分离**，且验证脚本要能独立反复跑。

#### 15.9.1 换固件复测 【2026-10-17 已执行，V200R010C00SPC600】

**为什么必须做**：上面每一条结论都写着「限 V200R022C00SPC500，换固件必须重测」。
`.27` 当时是库里**唯一**可写设备，所以这条限制一直没机会消。本轮 `.26` 可写，于是先把它消掉。

| 项 | 值 |
|---|---|
| 设备 | HUAWEI **S5720-52P-LI-AC**，库内 `id=111`（sysname `241.26\|4#3F_ICN`） |
| 固件 | **VRP 5.170 (S5720 V200R010C00SPC600)**，**与上轮不是同一固件** |
| 实验端口 | `GigabitEthernet0/0/9`（**ifIndex 13**），access + `port default vlan 321` |
| 端口的特别之处 | **下面挂着 1 个真实终端** `002b-67cf-2452` / VLAN 321 dynamic，LLDP 邻居 `LAPTOP-TP` 在线，有流量。**与上轮「管理 up / 物理 down 的空口」不同** |
| 基线 sha256 | `5ee91374…f8c5ab`（258 行），阻断中 `eaf3c3dd…`，解除后逐字节回到基线 |
| 禁碰 | **GE0/0/8（`.27` 的接入口，描述写着 `use-for-test`，与 GE0/0/9 只差一位数字）**、GE0/0/52（到 241.254 的唯一 trunk 上联且 STP ROOT）、GE0/0/1/4/6/7/10/12、Vlanif241、NULL0、MEth0/0/1 |
| 落档 | `test/2026-10-17-port-ge09/`（`NOTES.md` / `PLAN.md` / `b_write_ops.py` / `b_evidence.txt`） |

**复测结论：上轮 9 条里有 7 条逐条复现，2 条是本轮新增的。**

| 上轮结论 | 本轮（V200R010C00SPC600） |
|---|---|
| ① Netmiko 自动 `system-view`、末尾 `return`，回显结构 `system-view → [x]interface X → [x-X]cmd → return` | **完全相同**（提示符 `[241.26\|4#3F_ICN-GigabitEthernet0/0/9]` 证实进了接口视图） |
| ② 判成败必须解析回显 | **完全相同**。首次 `shutdown` **无任何提示行** |
| ③ 幂等信号 `Info: Interface <port> has already been shutdown.` | **完全相同，且是 `Info:` 级不是 `Error:`** |
| ④ 配置出现独立一行 ` shutdown`；PHY 变 `*down` | **完全相同**。本轮实测 `shutdown` 落在 `description` 之后、`port link-type` 之前 |
| ⑤ 不保存 → 重启自动恢复 | 沿用上轮结论（本轮未做重启实验） |
| ⑥ 快照 7 字段可得性 | `parse_port_config` 在本固件输出上直接解出 `link_type=access` / `access_vlan=321` / `admin_shutdown=True`，**未配置字段仍不出现** |
| ⑦ trunk 追加语义 | **未测**（本固件无实验 trunk 口） |
| ⑧ 超时基准 | 未重测 |
| ⑨ reboot 交互 | 未测（本轮未触发 reboot 提问） |

**本轮新增的两条事实：**

1. **`ifAdminStatus` 在阻断期间变 `down(2)`、解除后变 `up(1)`** —— 已在 `.26` 上用 SNMP v3 实测确认。
   **所以采集侧不必解析配置原文就知道端口是否处于我们造成的阻断态**，`enforce_plan` 的
   `block_effect` 可以直接由 `1.3.6.1.2.1.2.2.1.7` 喂，**这是本条唯一的新用途**。
   ⚠ 判别力有限：`ifAdminStatus=2` **只说明「被别人 down 了」**，不说明是我们 down 的
   —— 区分要靠 `block_records` 里有无该端口未释放的成功记录。
2. **`ifLastChange` 能把「阻断持续了多久」量出来**：本轮 `shutdown` 落在 `2555373` ticks、
   `undo shutdown` 落在 `2558451` ticks，**差 3078 ticks = 30.78 秒**。
   **TimeTicks 是 1/100 秒不是毫秒**，错算只差 100 倍、看起来仍像模像样。

**恢复验证比上轮强一档**：上轮只比配置哈希（**「配置回到基线」不等于「链路真的通了」**）。
本轮加了三项独立于 CLI 的判据，四项**全部通过**且**首轮轮询（10 秒）即全恢复**：

| 判据 | 恢复后实测 |
|---|---|
| PHY | `GigabitEthernet0/0/9  up  up` |
| SNMP | `ifOper=1`、`ifAdmin=1`、`ifLastChange=2558451` |
| FDB（**必须用短名** `GE0/0/9` 匹配） | `002b-67cf-2452 321/-  GE0/0/9  dynamic` **重新学到** |
| LLDP 邻居 | 该口行重新出现 |
| 流量 | in 4496 bps / out 7352 bps，2 pkt/s |

**⚠ 本轮暴露的三处探针错与一处纪律失误（都是「先查探针」的实例）**：

1. **`walk_column` 的 `rows` 里第一项是完整 OID，不是裸索引。** 拿 `1.3.6.1.2.1.2.2.1.2.13`
   当索引再拼一次 OID，得到 `…1.2.1.2.1.2.2.1.2.13.1.3.6.1.2.1.2.2.1.2.13`，
   设备回 `No Such Instance` —— **看着像设备没这列，其实是我拼错了**。
2. **PySNMP 的 varbind 是 `VarBind(oid, value)`：`vb[0]` 是 OID，`vb[1]` 才是值。**
   试 `vb[0]` 后 `int()` 抛 `TypeError`，若被 `except` 吞掉，**四个值会一起变成 `null`，
   而设备那边回的是正常的 `= 1` / `= 645589`**——静默吞异常把「取值错」伪装成「没采到」。
3. **同一台设备两张表两种端口名格式**：`display interface brief` 的表头列是**全名**
   `GigabitEthernet0/0/9`，`display mac-address` 的 `Learned-From` 列是**短名** `GE0/0/9`。
   拿错格式得到的 **0 行与「表就是空的」在返回值上完全一样**。
4. **纪律失误（自查发现）**：追查配置哈希变化时把 `display current-configuration` 全文原样落盘，
   **里面带着 4 行设备侧密文**（`radius-server shared-key cipher` 与
   `local-user password irreversible-cipher`）。VRP 的 `cipher` 形态**是可解密的**。
   已补脱敏后重落盘并复验（`%^%#` / `$1a$` 出现 0 次）。
   **教训：读回类证据落盘前一律过脱敏，别等写完再想起来。**

**进入实验前哈希就变了，先归因再动手**：档 A 取到的基线与 20 分钟前的初测不同（`0b634be8…` →
`5ee91374…`，257 → 258 行）。按「哈希清不掉就停止所有写动作」的纪律**没有立刻下发**，
逐段比对后定位到 **`GE0/0/8` 从 `access vlan 321` 改成了 trunk**（放通 93/177/179/189-193/195/241/300-301/321），
是**用户为调通 `.27` 所做**，uptime 7h3m 证明**期间没有重启**。
**护栏在这里是有用的**：不查就直接下发，后面「哈希没回到基线」会被归因成实验失败，
而真正的原因在旁边。

### 15.9.2 `isolate_vlan` 的命令形态与 PVID 变更实测 【2026-10-17 已执行，V200R010C00SPC600】

**为什么单独一节**：§5.6 第 2 条的 `isolate_vlan` 一直卡在一个未验证的前提上——
「本固件上没有与 `isolate_vlan` 对应的命令」。而 §九 给出��命令**本身是错的**（见该节订正框）。
本节把两件事分开测清：**① 有没有专用隔离命令；② 没有的话，唯一可落地的形态是什么、它通不通。**

| 项 | 值 |
|---|---|
| 设备 / 固件 | 同 §15.9.1（`.26` / S5720-52P-LI-AC / V200R010C00SPC600） |
| 端口 | `GigabitEthernet0/0/9`（ifIndex 13），access + `port default vlan 321` |
| 测试 VLAN | **177**（`vlan batch` 内、**FDB 0 条**、`display ip interface brief` **无 `Vlanif177`**） |
| 落档 | `test/2026-10-17-port-ge09/`（`c_isolate_probe.py` / `c12_display_probe.py` / `c2_command_form.py` / `c3_pvid_change.py` / `c31_vlan_gateway.py` 及各自原文） |

#### ① 有没有专用隔离命令：没有，但有隔离组

| 探针 | 回显 | 判读 |
|---|---|---|
| 接口视图 `port ?` | 列出 11 个 `port ` 关键字（见 §九 订正框），**末尾 `Error:Incomplete command found at '^' position.`** | 证明 `port` 单独不完整、**帮助没有执行任何东西**；前后哈希 unchanged |
| **用户视图 `display port-isolate ?`** | **`group  Port isolate group`** | **存在端口隔离组** |
| 用户视图 `display isolate ?` | `Error: Unrecognized command found at '^' position.` | 没有 `isolate` 这个命令族 |
| 用户视图 `display qos ?` | 正常列出 6 个子命令 | **对照组**：证明上面两条不是「`?` 探针本身不工作」 |

**⚠ 这里有一处探针设计漏洞，必须记下来**：第一版只看 `port ?` 的输出就打算下结论「本设备没有隔离命令」。
**错的——`port ?` 只列 `port ` 带空格的关键字族，连字符形式的 `port-isolate` 根本不在这一层里**，
而 `.27` 上恰恰存在 `port-isolate enable`（落配置 `port-isolate enable group 1`）。
**探针问错了问题，答案看起来干净，结论却是错的。** 必须另用 `display` 侧查询才问得对。
**`display` 是唯一可以放心打 `?` 的命令族**（没有配置副作用），所以隔离类能力一律从 display 侧反推。

**结论**：本固件只有**端口隔离组**（二层隔离，组内端口互相隔离、**不涉及 VLAN**，
`.27` 上已验证其落配置不改 `port default vlan`），**没有与 `isolate_vlan` 对应的命令**。
**这与 `.27` 的结论方向一致，且现在是第二个固件上的独立确认。**

#### ② 唯一可落地的形态：改 PVID —— 已实测通

`isolate_vlan` 的语义就是 PacketFence `_setVlan` 那样「把端口的 access VLAN 改成策略 VLAN」，
**不需要任何专用命令**，只需要 `port default vlan N`（§九 已订正）。

| 步 | 判据 | 实测 |
|---|---|---|
| C3-1 | `port default vlan 177` 回显无 `Error:` | ✓ |
| C3-2 | 读回 `access_vlan = 177` | ✓ |
| **C3-3 ★** | **`ifOper` 仍为 `up(1)`、`ifAdmin` 仍为 1、PHY 仍 `up`、配置里没有 `shutdown`** | **✓ 四项全过** |
| C3-4 | 目标 MAC `002b-67cf-2452` 的 FDB 条目换到 VLAN 177 | ✓ |
| C3-5 | running-config 哈希已变 | ✓ `f45970ae…` |
| C3-6~8 | 改回 321 无 `Error:`、`access_vlan` 回 321、**哈希逐字节回基线** | ✓ |
| C3-9~10 | 目标 MAC 回到 VLAN 321、`ifOper=up`、流量恢复 | ✓ |

**★ C3-3 就是 `isolate_vlan` 存在的全部理由，现已非纸面证据**：
`shutdown` 是**链路断**（`ifOper=2`、PHY `*down`、终端彻底失联）；
改 PVID 是**链路保持 up**（`ifOper=1`、PHY `up`）而终端被挪进**没有三层网关的 VLAN**
（本机 SVI 只有 `Vlanif241` / `Vlanif300`，**无 `Vlanif177`**，已查实），
于是**失去三层连通性、二层仍在同一广播域**。
**如果改完 PVID 端口也 down 了，它就等价于 `shutdown`，`isolate_vlan` 这个动作没有独立价值**——所以这条判据必须进产品测试。

**⚠ 附带一条反例样本：FDB 为 0 的 VLAN 不一定是「空业务 VLAN」。**
`display vlan 177` 显示它是 **common** 类型，且被 **GE0/0/8（`.27` 接入口）与 GE0/0/52（上联）两个 trunk 口 tagged 承载**。
它当时 FDB 为 0 只是因为 `.27` 自己没在下挂终端（`.27` 的 `GE0/0/1` 是空的）——
**「当前没有 MAC」与「没有业务」是两回事**。见 §5.6 第 2 条新增的预检。

#### ③ 本节的两处探针错与一处脚本错

1. **`dev.enable()` 没能让设备留在 system-view**（本机 SSH 登录用的 `admin` 已是 privilege level 15，
   Netmiko 认为已在特权态，`enable()` 直接返回而**并没有发 `system-view`**），
   紧随其后的 `interface` 在用户视图被判 `Unrecognized`。改用 `send_command_timing("system-view")`
   并按 §15.9 记的回显文本校验「真的进了系统视图」才解决。
   **顺带一条通用结论：视图内一律用 `send_command_timing`，不要用 `send_command`**——
   后者会等用户视图提示符 `<sysname>`，而 `system-view` 一发出去提示符就变成 `[sysname]`，等不到就抛 `ReadTimeout`。
2. **`"177" in display ip interface brief 的输出` 判成「VLAN 177 有网关」**——
   **因为 `192.127.177.251/24` 这个 IP 里含 "177"**。
   **子串匹配 IP 地址就会拿到一个看起来合理的错误结论。** 必须只匹配 `^Vlanif177` 开头的行。
3. 脚本错：`parse_port_config` 的 `access_vlan` 是 **int 不是 str**，拿 `"321"` 比恒为假；
   且本机控制台是 GBK，打 `⚠` 抛 `UnicodeEncodeError` 把 `finally` 里的汇总输出整个打掉
   （**设备已被正确回退，输出却只剩半截**——回退逻辑与汇总输出必须互不依赖）。

#### ④ 3-5 逐固件扩充（2026-10-21，已执行）

**目标**：把 §5.6 第 2 条的白名单从 1 条扩到 8 条。**每种固件只解一台**（不按型号、不按族），
每台在一个**没有终端的 access 口**上走完 §15.9.2 ② 的 C3-1 ~ C3-10。
脚本 `test/2026-10-21-firmware-whitelist/probe_pvid_change.py`，留档 `evidence/`。

**选口口径**（`role='user'`、`link_type='access'`、无 voice VLAN、**`oper_status='up'`**、
**`mac_count=0`**）：最后一条是硬条件——**口上有终端就等于真的踢人**。
`mac_count` 用的是执行前**当场重跑的一轮采集**（125 秒），不是库里 13 小时前的旧值。

| 固件 | 设备 | 口（ifIndex） | 原 PVID → 测试 VLAN | 结论 |
|---|---|---|---|---|
| `V100R006C05` | 319 `241.21` | `Ethernet0/0/1` (5) | 300 → 195 | **通过** |
| `V200R010C00SPC600` | 111 `241.26` | `GigabitEthernet0/0/1` (5) | 321 → 195 | **通过**（回归） |
| `V200R019C10SPC500` | 848 `241.32` | `GigabitEthernet0/0/9` (14) | 300 → 189 | **通过** |
| `V200R020C10SPC500` | 882 `241.40` | `GigabitEthernet0/0/8` (13) | 195 → 190 | **通过** |
| `V200R021C00SPC100` | 2873 `241.173` | `GigabitEthernet0/0/38` (43) | 180 → 178 | **通过** |
| `V200R021C01SPC200` | 2820 `241.68` | `GigabitEthernet0/0/22` (27) | 195 → 191 | **通过** |
| `V200R021C10SPC600` | 2815 `241.63` | `GigabitEthernet0/0/18` (23) | 300 → 190 | **通过** |
| `V200R022C00SPC500` | 2892 `241.194` | `GigabitEthernet0/0/10` (15) | 180 → 179 | **通过** |

**8/8 全过**：回显无 `Error:`、读回 `access_vlan` = 目标、**`ifOper` 仍为 1 / PHY 仍 up /
配置里无 `shutdown`**、running-config 哈希已变、改回后**哈希逐字节回基线**、`ifOper` 回到 1。
**全程不下发 `save`**（没保存的配置重启后自动失效，这是最后一道兜底）。

**目标 VLAN 的两个前提**（逐台只读确认，缺一就不测）：**存在**（`display vlan <id>` 不报
`does not exist`）且**无三层网关**（`display ip interface brief` 里无 `^Vlanif<id>` 行）——
有网关的话终端换过去照样能出网，「隔离」是假的。

**四种固件仍然入不了册，原因逐条如下**（**不是「没测」，是「测不了」**）：

| 固件 | 原因 |
|---|---|
| `V200R008C00SPC500` | **全网只有 821 一台**，它 7 个 up 的 access 口**全都挂着真实终端**（台账里有 MAC、在线）；down 的口测不出「链路保持 up」 |
| `V200R011C10SPC600` | **全网只有 2876 一台**，2 个 up 的口各挂 1 个终端；异地，无法物理插线 |
| `V200R019C00SPC500` | 851 / 853 / 881 三台，up 的口**全都挂着真实终端** |
| `V600R023C00SPC500` | 407 是 **YunShan OS（CE 系列）不是 VRP**，且**一个 access 口都没有**（28 口全是 trunk/hybrid）——超出「第一版只适配华为 VRP」的范围 |

**要补这三种，需要的是「一个 up 的、没有终端的 access 口」**——插根线即可，
不需要动任何有终端的口。**测不出来就不入册**（§5.6 第 2 条要求三段全过）。

**本轮踩到的三处探针/环境问题**（都是先查探针、查环境，再改结论）：

1. **`display interface brief | include <端口名>` 是子串匹配，判到了别的口。**
   `Ethernet0/0/1` 会把 `Ethernet0/0/10`~`Ethernet0/0/18` 一起捞出来，而下游取
   「最后一行」判链路状态 → 在 319 上把 `Ethernet0/0/1` 判成 `*down`，
   而**同一时刻 SNMP 的 `ifOper` 明确是 1**。**这是产品代码的缺陷**
   （`NetmikoChannel.read_port_oper_line` 原来就写 `| include`），已改成
   **读全量再按整列相等挑行**。**教训：端口名是另一个端口名的前缀时，
   设备端过滤与本地 `include` 一样会错。**
2. **`get_instance` 的外层 `timeout` 15 秒比传输层的 8 秒 × 2 次还短**（见 §5.5.1），
   重试根本没发生 —— 同类问题在**读**路径上也存在。
3. **环境**：`2798` / `2802` 的 **SSH 22 端口连不上**（SNMP 通、22 不通），
   同固件换 `2815`；`848` 上 **VLAN 190 根本不存在**（库里 `access_vlan` 只反映
   「哪些 VLAN 有 access 口在用」，不是全部 VLAN），目标改为 189。

**★ 白名单扩充 ≠ 隔离会被启用。** 这 8 条固件（2026-11-20 起为 9 条，§30.34）只过了「固件能力」这一关；真正下发
`isolate_vlan` 还要 §5.5 的预检三列 `pass`（**目前实测几乎拿不到 `pass`**，
见 §5.5.1）、端口是 access、目标 VLAN 无网关且不被 trunk 承载。

#### ⑤ `shutdown` 清单扩充（2026-10-21，已执行；退场计划 `test/2026-10-21-shutdown-first/` 第 1 步）

**目标**：`checks.SHUTDOWN_TESTED_FIRMWARES` 从 2 条扩到 8 条。**为什么必须先扩它**：
`shutdown` 原来只有 2 种固件实测过（**10 台**），而 `isolate_vlan` 的清单有 8 条（71 台）——
**删掉 `isolate_vlan` 不会扩大可阻断面**，得先把 `shutdown` 扩到同样 8 种固件，减法才成立。

**选口口径与 3-5 完全相同**：`role='user'`、`link_type='access'`、无 voice VLAN、
**`oper_status='up'`**、**`mac_count=0`**。最后一条是硬条件——**口上有终端就等于真的踢人**。
`mac_count` 用的是**执行前当场重跑的一轮采集**（2026-10-21 02:23 UTC，**77/77 成功**），
不是库里 2 小时前的旧值；`probe_shutdown.py` 另有一条硬前置：`switches.last_collect_time`
超过 30 分钟就**直接中止**，不拿旧值当「口上没有终端」的依据。

| 固件 | 设备 | 口（ifIndex） | 结论 |
|---|---|---|---|
| `V100R006C05` | 319 | `Ethernet0/0/1` (5) | **通过** |
| `V200R010C00SPC600` | 111 | `GigabitEthernet0/0/1` (5) | **跳过**：候选口 `mac_count=1`（口上有终端）。该固件 2026-10-17 已实测入册，**不影响覆盖** |
| `V200R019C10SPC500` | 848 | `GigabitEthernet0/0/9` (14) | **通过** |
| `V200R020C10SPC500` | 882 | `GigabitEthernet0/0/8` (13) | **通过** |
| `V200R021C00SPC100` | 2873 | `GigabitEthernet0/0/38` (43) | **通过** |
| `V200R021C01SPC200` | 2820 | `GigabitEthernet0/0/22` (27) | **通过** |
| `V200R021C10SPC600` | 2815 | `GigabitEthernet0/0/18` (23) | **通过** |
| `V200R022C00SPC500` | 2892 | `GigabitEthernet0/0/10` (15) | **通过**（回归） |

**7/8 通过**（跳过的 1 台是硬条件挡下的，不是失败）。每台四段全过：

1. **下发 `shutdown`** → 回显无 `Error:`；
2. **读回**：配置里出现**独立一行 ` shutdown`**；SNMP `ifAdminStatus=2`、**`ifOperStatus=2`**；
   CLI PHY 列是 `*down`（星号 = 管理性关闭）；
3. **`undo shutdown`** → 回显无 `Error:`；读回配置里**没有** `shutdown` 行；`ifOperStatus` 回到 1；PHY 回到 up；
4. **running-config 哈希逐字节回基线**（下发后已变、恢复后与基线完全相同）。

**全程不下发 `save`**。脚本 `test/2026-10-21-shutdown-whitelist/probe_shutdown.py`，
留档 `evidence/sd_*.txt` + `results.json`。

**本轮踩到的一处端口名陷阱（产品相关，2026-10-21 已定案并落地两道闸）**：`switch_ports.port_name`
**当时是 MAC 表 `Learned-From` 列的短名**（2815 是 `GE0/0/18`），而**那台设备**接口视图**只认全名**
（`GigabitEthernet0/0/18`）——`interface GE0/0/18` 报
`Error: Wrong parameter found at '^' position.`，**进接口视图就失败，命令一条都没发出去**。
本轮那台是在采集刷新后拿到全名才通过的。**阻断下发用的端口名必须能进接口视图**。

**⚠ 当时由此泛化出的「设备接口视图只认全名」是错的，2026-10-21 已更正**：407（`V600R023C00SPC500`）
**正好相反**——`interface GigabitEthernet1/0/1` 报同样的 `Wrong parameter`，`GE1/0/1` 才读回 9 行配置，
且 `display interface brief` 里那口就叫 `GE1/0/1`（实测脚本 `test/2026-10-21-shutdown-first/probe_407_portname.py`，
留档 `probe_407_names.json`，只发 `display` 命令、无配置副作用）。**判据是该台配置原文里的块名，不是「全名」**；
拿 2815 的经验去「修」407 那 24 个 `GE*` 口，会把**本来能用的名字改坏**、一条命令都发不出去。
**已落地两道闸**（见 §5.6 第 2 条「端口名自检」）：判定层 `skipped_port_name_mismatch`、登记端口只改 `role` 不改 `port_name`。
**全库体检（零设备开销）**：77 份 `config_backups` 的块名逐字比对全库 **2469/2469 相等、0 个不一致**——
所以这不是正在发生的缺陷，两道闸防的是**窗口期**（人工登记、设备改名、备份过期）。

**四种固件仍然入不了册，原因与 3-5 相同**（**测不了，不是没测**）：
`V200R008C00SPC500`（821，up 的口全挂终端）、`V200R011C10SPC600`（2876，同上）、
`V200R019C00SPC500`（851 / 853 / 881，同上）、`V600R023C00SPC500`（407 不是 VRP，且一个 access 口都没有）。

**扩完之后**（2026-10-21 当时）：`shutdown` 与 `isolate_vlan` 两份清单的固件串**完全相同**（8 条，覆盖 **71/77 台**），
**真实可阻断面从 10 台变成 71 台**。
**⚠ 这句只在那一天成立**：两份清单后来各自演进——`shutdown` 清单 2026-10-27 起是 9 条
（多 `V200R024C00SPC500`，覆盖台数不变）；隔离清单 2026-11-20 在 `.27` 补齐 `port default vlan`
证据后也到 9 条（§30.34）。**同一串在两份清单里出现过，不代表两个动作都验过**；
复活或扩清单时按各自命令形态的实测取，见 §5.2 恢复条件 ③。

#### 15.9.3 `trap-target` 三段闭环与 R010 入册 【2026-11-29 已执行，V200R010C00SPC600】

**为什么补测**：`.26`（id=111）此前已入 `snmp-link-trap` 白名单，但 11-07 的单变量实验把
`target-host` 当作固定前置，未验证它的正向与撤销；`trap-target` 是另一条命令形态，
不能借用 pack-2 的证据。本轮按 §15.9 纪律补齐，不把「已在别的包里可写」当成入册理由。

| 步骤 | 真机结果 |
|---|---|
| 写前基线 | 唯一目标 `192.127.32.11 / u1 / v3 / privacy`；running config SHA-256 `d9543045106b3c98e5f80b3e93579fde164304084a16d75a7f88d3f25660a09c` |
| 下发 | 产品模板 `snmp-agent target-host trap address udp-domain 192.127.32.20 params securityname u1 v3 privacy` 被接受 |
| 独立读回 | 新 SSH 会话读到 `.20` 与 `.11` 两个目标；新增目标 `Type=trap / Version=v3 / Level=Privacy` 三项一致 |
| 撤销/恢复 | `undo snmp-agent target-host trap address udp-domain 192.127.32.20 params securityname u1` 生效；`.20` 消失、`.11` 保留，SHA-256 **逐字节回基线** |

全程持 per-host 锁并独立续租，**未 `save`、未重启、未碰端口**；正向与撤销成功时回显均为空，
判定只认新会话读回与哈希，不把空回显当成功或失败。`V200R010C00SPC600` 据此加入
`config_pack.TRAP_TESTED_FIRMWARES`（现 3 条 / 覆盖 5 台），证据见
`test/2026-11-29-trap-target-26/`。这只证明 **target-host 配置闭环**，不证明 `.26` 会发出
链路 trap，也不改变 `snmp-link-trap` 的独立门禁。

### 15.10 Trap destination 下发 【非门槛，三期】

本节所有条目的来源是 2026-10-14 的文档调研（见 §1.6）。**调研里凡是"查不到"的，一律挂到这里，不许在 §21.6 写成确定值。**

> **状态（2026-10-28 收口，P0-5）：本节维持「显式未验证 + 设计已出」，不属于 P0 门槛，本轮未新增任何实测。**
> - **为什么 P0-5 不动它**：P0 的 go/no-go 门槛只有 §15.1 与 §15.2（§十三）。本节是三期功能（§21.6）的前置，
>   而 **§21.6 的下发路径没有代码**——2026-10-28 复查 `backend/netpulse/`：`NotificationReceiver` 接收端、
>   `snmp-agent target-host` 命令序列、apply 流程**全都没有**。只有两处边角：`inform_engine.inform_engine_ok()`
>   （把 15.10.2 第 8 条的回环结论编码成纯函数，**只被 `backend/tests/test_offline_rest.py` 调用**）
>   和 `cli_feedback.py:38` 对撤销形态的一条注释。**在没有产品路径的前提下再上真机，
>   只能造出一批「以后未必按这个形态实现」的样本。**
> - **15.10.1 第 1/2/3/5 条已验完毕**（命令语法、版本必填、`sys-info version` 联动、配置变更不发 trap）。
>   **第 4 条「端口 162 能否改」仍未验**，这是本节唯一一条「能验但没验」的项，需要再一次可撤销的真机写操作。
>   第 10/11 条（读回解析、保存交互）同样未验，它们只在 apply 落地时才需要。
> - **15.10.1.2 的结论是本节的承重墙**：`.27` 在**物理拔线也不发 trap**（§15.10.1.4 实测 6 次插拔、
>   `Inform-PDU sent = 0`、抓 162 零包）。所以 §21.6 前置「先收一条真机 trap 验证链路」**在现有设备上不可验证**，
>   替代方案（换一台能造事件的设备 / 找别的造事件手段）**至今没有定下来**。
>   **投产 §21.6 之前必须先解决这条，否则 apply 流程会卡在一个测不了的门槛上。**
> - **15.10.1.3（`u1` 绑定 engineID）与 §21.6.2 的张力仍未闭合**，属「待验」而不是「已定案」。
> - **15.10.2 v3 接收端凭据**：第 6 条（`securityEngineId` 路线，用例 A/B/C）、第 8 条 ②（INFORM 回环）、
>   第 9 条（`authKeyType` / `privKeyType`，用例 A–E）**三条本地回环已过（均 2026-10-14）**，
>   第 7 条（engineID 重启/升级后是否变）**未验**。**真机链路仍未过**，且受上面那条不可验证结论的直接牵连——
>   **只证明 PySNMP 这一侧成立，不证明华为发过来的包收得到。**

#### 15.10.1 命令语法与固件行为【阻塞 §21.6 apply】

> **2026-10-14 已在 `.27`（V200R022C00SPC500）做过一轮 `display` + `?` 检查**，结论如下。**这一轮出过事故，见 `test/2026-10-14-trap-readonly/NOTES.md`。**

1. **`snmp-agent target-host` 的完整参数**【**2026-10-14 已验完毕**】。逐层 `?` 只探到 `udp-domain`，
   再往下 `?` 只能给出值格式 `X.X.X.X  IP address of target host`，
   **答不了「IP 之后还有什么」——只能真配一次看报错**。实测结论：
   - **不带 `params` → `Incomplete command found`（`^` 正好落在 IP 之后），所以 `params` 必填。**
   - **带 `params securityname <user> v3 privacy` → 下发成功**，读回完整字段（IP / securityname /
     Port 162 / Type inform / Version v3 / Level Privacy / NMS type / With ext-vb）。
   - **`agent-engine` 之类的参数不存在**——设备接受了不带它们的完整命令。
   - **撤销的参数形态不同**，见 §21.6.5 的三写法对照表。

2. ~~**"不写版本默认 v1" 的实测复现**~~ 【**2026-10-14 已实测：在这台固件上不成立**】。
   故意只写 `params securityname u1`、漏掉 `v3 privacy`，设备回
   `Error:Incomplete command found at '^' position.`，`^` 落在用户名之后——
   **版本是必填项，不写直接被拒，不会静默降级成 v1**。配置未建成功，
   随后的撤销回 `Error: The specified target host does not exist.`
   **这与官方文档 EDOC1100208827 的 *"If no SNMP version is specified… SNMPv1 is used by default"*
   不一致**——**实测赢文档，但只在 V200R022C00SPC500 这一台这一版上**，
   其他固件（尤其 V600）**仍按「可能静默降级」对待**，因为文档明写过、不能排除。
   §21.6.3 硬约束第 1 条已据此改写。
3. **`snmp-agent sys-info version` 与 target-host 版本的一致性**【**已验，原结论两次更正**】。
   实测：**Trap 行随 target-host 联动，不需要也不存在单独的开关命令**——配 inform v3 时
   Trap 行自动变 `SNMPv3:enable`，undo 掉 target-host 后自动恢复 `disable`；而 running config 里
   `sys-info version` 始终只有一行。**所以"必须先单独开 Trap 侧 v3"这条是错的**，已从 §21.6.3 删除。
   读这一行仍有价值：**Trap 行全 disable 就说明这台还没有 target-host，直接判 `refused`。**
4. **目的端口 162**【**默认值已由 `display` 确认**】。`Port : 162`。**能否改未验。**
5. **配置模式下设备是否发 Trap、发什么**【**2026-10-16 实测：在 `.27` 上「配置变更本身不发 trap」**】。
   **原本的未验项已部分收敛，但结论对 §21.6 不利**：见下方 15.10.1.2。

##### 15.10.1.2 2026-10-16 实测：`.27` 在非物理拔线前提下**一个包都不发**【对 §21.6 apply 不利】

在 `.27`（V200R022C00SPC500）上做了一轮**完全可撤销**的验证
（`test/2026-10-16-p0-raw-varbinds/`，配置前后 running config sha256 一致、
与 2026-10-14 记录的基线也相同）。**结论：收不到真机 trap varbind，根因在设备侧。**

**① 设备侧配置全部正确（再次印证本节第 1、3 条）**：
`snmp-agent target-host inform …` 下发成功、读回 `Port 162 / Type inform / v3 / Privacy`；
**Trap 行随其联动 `disable → enable → disable`**；撤销用 15.10.1 第 1 条的截断形态成功。

**② 六个候选逐个排除（每条都有证据，不是推断）**：

| # | 候选 | 排除依据 |
|---|---|---|
| 1 | 接收端 API 写法 | 2026-10-14 回环用**同一套** `add_v3_user` + `NotificationReceiver` 跑通 F/G/H 三用例 |
| 2 | 反向可达 / 路由 | `ping <本机>` **5/5 通、1ms**；设备路由表走默认路由 `0.0.0.0/0 → 192.127.241.254` |
| 3 | target-host 配置 | `display snmp-agent target-host` 读回逐字段正确 |
| 4 | Trap 版本联动 | Trap 行 `disable → enable → disable` 全程正确 |
| 5 | **抓包工具本身坏了** | **对照实验**：同法抓 161 得 **107 KB** pcap（自己的 SNMP GET 全被捕获）→ 工具有效 |
| 6 | **设备到底有没有发包** | 同法抓 162 得 **172 字节**（≈ 只有 pcap 文件头）→ **一个包都没到** |

**③ 两条设备侧事实（这两条纠正了想当然的前提）**：

- **`IFNET` 里没有 linkUp/linkDown。** `display snmp-agent trap all` 显示 `IFNET` 的 15 个 trap
  **全是 CRC 错误 / 流量阈值 / 端口名变更**一类；**接口链路事件在 `RUMNG`**
  （`FMRuMngRuPortLinkDown` / `FMRuMngRuPortLinkUp`，**默认 on**）。
  **所以「`snmp-agent trap enable feature-name IFNET` 能开接口上下线告警」在这台设备上不成立**，
  别再拿 IFNET 当接口链路告警的开关。
- **admin 层的 `shutdown` 不产生链路事件。** 先用空口（物理链路本就 down）试 → 0 包；
  再用**物理 up 的** `GigabitEthernet0/0/1`（ifIndex=7，挂终端、已获用户授权短暂断网）
  做 `shutdown` → 等 6 秒 → `undo shutdown` → **仍是 0 包**。
  ~~**要产生真实链路事件只能物理拔线**——超出可自动化范围，也不该做。~~
  `reset trap`（非配置命令）与配置变更（配/撤 target-host）同样**不发**，
  即 `DATASYNC` 的 `FMCfgChgNotify` / `ENTITYMIB` 的 `entConfigChange` 虽是 on，未被 CLI 变更触发。

> ⚠ **2026-10-16 14:00 撤销上面那条判断，并给出实测结果**（见 §15.10.1.4）：
> **物理拔线已经做了，而且它也不发 trap。** 撤销的理由不是「做了才知道不该做」，
> 而是当时那条判断**留了一个没说出口的假设**——
> 「admin `shutdown` 不发」可能有两种解释：① admin 层不算链路变化 ② 这台设备这类事件根本不发，
> 而当时**只验了 ①**。**留着没验的那一半当结论，正是本仓库反复出问题的地方**
> （探针报的数字先归因到设备那一侧）。
> **实测把 ② 证实了**：6 次真实插拔，设备侧 `Inform-PDU sent = 0`、待发队列为 0、抓包 162 端口零个包。

**④ 对 §21.6 的直接影响（必须写明，否则 §21.6 的 apply 会卡在一个测不了的门槛上）**：
§21.6 的前置「**先收一条真机 trap 验证链路**」**在这台设备上无法验证**——
**不是接收端不行，而是这台设备在非物理拔线的前提下不产生任何 trap**。
该前置的**可验证性**需要替代方案（换一台能制造事件的设备；或用会触发 `warmStart` 的手段——
**两者本轮都没做，且前者需要新设备**）。**在替代方案定下来之前，
§21.6 的 apply 流程里这一条只能标成「不可验证」，不得当作已通过的门槛。**

> **2026-10-16 14:00 更新**：上面那句「非物理拔线」这个限定**已被实测去掉**——
> **物理拔线也不发**（§15.10.1.4）。所以「换一台设备」不再是「可能需要」而是**确定需要**，
> 除非找到别的造事件手段。**判据不变：这一条继续标「不可验证」。**
>
> ⚠ **2026-11-06 撤销「换设备确定需要」**：设备**会发**，当时的阻塞是 v3 group 缺 `notify-view`
> （人补上该行与全局 `snmp-agent trap enable` 后，同一台、同一个口、同一条 NAT 路径发出 **9 个 SNMPv3 包**，
> 包内 `msgAuthoritativeEngineID` 与 `local-engineid` 逐字相等）。
> 依据见 `CHANGELOG.md` 2026-11-06 11:33:10 与 `test/2026-11-05-trap-retest/`；
> **接收端「解出 0 条」是另一个尚未定因的阻塞**（计划 B2-0）。
> **判据不变**：端到端确认仍不可验证、仍不得写成 apply 的通过条件。

**⑤ 本轮自己踩的三个坑（记在这里因为它们会重复发生）**：

- **`snmp-agent target-host` 只在 system-view 下被识别**，而 `shutdown` 只在**接口视图**下被识别
  （写成 `shutdown <port>` 同样是 Unrecognized）。
  **两种错误形态可以分辨**：`Error:` 后**有**冒号（`Error:Incomplete…`）= 缺参数；
  **无**冒号（`Error: Unrecognized…`）= 关键字在当前视图不被识别。
  下发配置用 `send_config_set`，别用 `send_command` 拼多行。
- **`?` 探针再次把命令执行了**：`reset trap ?` 返回 `<cr>` 而**没有**打印帮助，命令真的执行了。
  这是本节 15.10.1.1 第 7 条的又一次印证。**任何 `?` 探针列表都不能包含能 `<cr>` 执行的命令。**
- **ifIndex ≠ 端口序号**：`GigabitEthernet0/0/1` 的 ifIndex 是 **7**、`GigabitEthernet0/0/48` 是 **54**。
  **这正是 §九 用 `port_ifindex` + `port_name` 双字段的原因，脚本里也必须照做。**

##### 15.10.1.3 2026-10-16 新发现：`.27` 的 `u1` **绑定了 engineID**【与 §21.6.2 的结论存在张力，待验】

`.27` 的 `display snmp-agent usm-user`：

```
   User name: u1
       Engine ID: 8000DDED033CC786D87450 active
       Authentication Protocol: sha
       Privacy Protocol: aes128
```

而 `display snmp-agent local-engineid` 也是 `8000DDED033CC786D87450`——
**这台设备的 `u1` 绑定了 engineID，且正好等于它自己**。

> **⚠ 2026-11-05 订正：上面那串 `…D87450` 已经过期，但它记录的是当时的真实状态，不要删。**
> 本轮只读复测（`test/2026-11-05-trap-retest/`）实得
> **`display snmp-agent local-engineid` = `8000DDED033CC786DE2240`**，
> 且 `display snmp-agent usm-user` 里 `u1` 绑定的**也是这一个**（二者仍相等，本节的关系成立，**变的只是值**）。
> **两条后果**：① running config 里存在一条**显式的** `snmp-agent local-engineid …` 行
> ——它是**被配置固定的，不是只读派生值**，所以「设备重建/改配后 engineID 会变」
> 在本仓库**已有现成实例**，§21.6.2 保留 `switches.snmp_engine_id` 与刷新路径因此不是理论需求；
> ② `backend/tests/test_trap_usm.py:31` 把这个旧值注释成「这是真机值」，
> **该注释现已失效**——常量本身作为夹具可用（判据是「两条本地化密钥不同」，与具体值无关），
> 但**不许再拿它当真机现值引用**。

**这与 §21.6.2「INFORM 不需要逐台 engineID」的依据存在张力，但本轮无法判定，两边都不要当成结论**：

- §21.6.2 的依据是 **2026-10-14 的本地回环**（15.10.2 第 8 条）。**回环里发送端与接收端由同一个
  PySNMP 栈建**，engineID 怎么配都对得上；而**真机上「发送端是华为自己的栈」才是那个从未被验证的变量**。
  **回环能证明 API 怎么调，不能证明真机行为。**
- 本轮两种收端设置都试了（**不传** / **显式传 `8000DDED033CC786D87450`**），
  **但设备一包都没发**（15.10.1.2 ④），所以**既不能证实也不能证伪**。
- **2026-10-16 14:00 下午追加一轮（§15.10.1.4）：仍是判不了。**
  6 次物理插拔，**设备侧 `Inform-PDU sent = 0`、待发队列为 0、抓包 162 零个包**——
  **设备连包都没生成，两个 engineID 传法连被验证的机会都没有。**
  ⚠ **本条至今既未证实也未证伪，不得写成任何一方成立。**
  （唯一推进的是：把接收端默认改为「不传」，因为那才是 INFORM 的正确形态——
  见 §21.6.2；而这属于**按标准语义对齐**，不属于「本条被验证」。）

> ⚠ **本条的实测事实本身仍未判定，不得写成已推翻，也不得写成已验证。**
> **但它已经不再阻塞设计——2026-10-16 拍板：接收端按「两种都能收」双注册**
> （本地 engineID 一条 + 每台设备自己的 engineID 一条，见 §21.6.2），
> **无论设备 INFORM 里 `msgAuthoritativeEngineID` 是哪一个都解得开**，
> 于是这条不确定性**由兼容性吸收，不再是设计前提**。
>
> 随之而来的三处定案：
> ① `switches.snmp_engine_id` 与 `sql/dm8/007_snmp_engine_id.sql`
>    **从「只服务 TRAP」改为「两条路线都要用」**；
> ② 回填路径**只能走 SSH 读 `display snmp-agent usm-user`**
>    （engineID **不在 SNMP 里**，不是读 `sysDescr`——与 `007` 注释里那句不是一回事，
>    但「只加列、不许加回填 `UPDATE`」那条纪律不变）；
> ③ **省掉那 77 条 usmUser 不再是设计目标**——真机验证剩下的价值只有「能不能省」，
>    **那是优化，不是正确性**，不值得为它把正确性押在未验证的设备行为上。
>
> **留一句提醒**：如果将来真机验证证明「一条 usmUser 收全网」成立，
> **双注册仍然不要退回去**——它只在多算了几条本地化密钥，**不会引入新的失败模式**；
> 反过来，从双注册退回单注册则是**赌设备行为**，输了是全网静默收不到。

##### 15.10.1.4 2026-10-16 14:00 实测：**物理插拔也不发** —— 归因从「不排除接收侧」收敛为「确定在设备的事件生成侧」

**这一节把 §15.10.1.2 的结论升级了一层。** 上一轮用 admin `shutdown` 造事件，
留下「也许是 admin 层不算链路变化」的空间；本轮**用真实物理插拔**把那个空间排除了。
全程可撤销，收尾 `running config` sha256 回到基线 `3963c5541a304e6a`（含用户临时改过的端口一并还原）。

**① 四层证据，全部一致，且方向一致（每一层都是设备侧的自证）**

| 层 | 数据 | 说明 |
|---|---|---|
| 设备**全局**统计 | `Inform-PDU sent = 0`、`Trap-PDU accepted = 0` | `display snmp-agent statistics` |
| 设备**per-target-host** 统计 | `retries 0, pending 0, sent 0, dropped 0, failed 0` | `display snmp-agent inform` |
| 设备**待发队列** | `current notification count 0` | **连「待发」都不存在 → 不是发不出去，是没生成** |
| 网线抓包 | 162 端口 **0 个包**（对照 161 有 **1240** 个） | `pktmon` 同一过滤器 |

**事件量**：`GE0/0/1` 拔下 1 次 + `GE0/0/2` 插上/拔下 3 轮共 6 次，**每一次都逐次读回 `display interface brief` 确认 PHY 确实变了**。

> **⚠ 2026-11-05 复核后给本节加一条限定：六向排除里漏了一个没变过的变量——目的地址的类型。**
> 10-14 至 10-16 的四轮真机实验**全部只配过 `inform` 型 target-host**
> （`test/2026-10-17-p0-plan/apply_target_host.py:64` 把命令写死成 `target-host inform`），
> **`target-host trap` 形态从未真配过**（10-14 只对它的**子关键字**打过 `?`，见
> `test/2026-10-14-trap-readonly/step1_results.json:50`）。
> 若这台固件的链路事件只往 `trap` 型地址发，那本轮全部读数照样成立，
> **但归因要从「不生成事件」改成「生成了，但没往这个类型的地址发」**——
> 而 §21.6.2 选 INFORM 的核心理由正是「有应答、丢包可发现」，它不收链路事件时这个优点归零。
>
> **因此本节的两处表述要按此收窄**：
> ① 「**换一台能制造事件的设备**从『可能需要』变成**确定需要**」→
> 准确说法是「**先跑一次 `trap` 型的对照臂**（其余条件逐字不变），它仍为 0 才谈换设备」；
> **这不改变「§21.6 端到端确认不可验证、不得写成 apply 通过条件」这条判据**，
> 只改变「下一步该动什么」。
> ② 上面四层证据表里 **`Trap-PDU accepted = 0`** 那一格**方向无法从输出本身判定**——
> 同段里 `GetResponse-PDU accepted and processed = 221991` 明显是**发出**的计数也写作 `accepted`，
> 可见这段是按 PDU 类型混合计数，不是严格分收发（本轮取到整段原文，见
> `test/2026-11-05-trap-retest/readonly-probe-20261105-072848.json`）。
> **真正承重的是另外三条**：`Inform-PDU sent = 0`（方向无歧义）、
> `current notification count 0`（设备自己的待发队列）、162 抓 0 包 / 161 抓 1240 包的抓包对照。
> 按「计数口径本身对吗」那条纪律，这一格今后**不得单独当作「设备没生成」的证据**。
>
> **另附一条现场变化**：本轮 `display current-configuration`（235 行）sha256 前缀是
> **`310fe78f…`，不再是本节上文记录的基线 `3963c5541a304e6a`**——设备在 10-16 之后被动过
> （§15.10.1.3 订正框里那条显式 `snmp-agent local-engineid` 就是可见差异之一）。
> **后续任何写实验的前后比对必须用新取的基线，不许沿用 10 月那份。**
>
> **★★ 2026-11-05 18:07 补记：上面那个「先跑 trap 型对照臂」已经跑完，答案是两臂都 0。**
>
> ⚠ **2026-11-06 撤销本块归因（下面这张表保留，结论作废）**：两臂跑在**缺 `notify-view` 的配置代**上，
> 当时设备对两种目的地类型都不发 ⇒ **对照没有判别力**，「目的地类型候选已被排除」不成立；
> `inform` 型在修复后**从未重测（是「未测」不是「不通」）**。详见 `CHANGELOG.md` 2026-11-06 11:33:10。
> 本块里 **`Trap-PDU accepted = 0` 读作接收侧计数**这一条也一并收窄：11-06 实测它随真实翻转 29→37、
> 静止段 Δ=0，在本台上读作「实体发出并处理了一条 Trap-PDU」。
>
> 同一台 `.27`、同一个口 `GE0/0/2`、同一套接收端，只把目的地类型换掉，
> 每臂都做了 6~8 轮真实拔插（2 秒粒度记录到 **16 次 PHY 翻转、10 个 down 样本**，逐次时刻留档）：
>
> | 臂 | 下发与读回 | 接收端 | `udp/4162` 抓包 | 设备侧计数 |
> |---|---|---|---|---|
> | A `inform` | 读回 `Port 162 / Type inform / v3 / Privacy`，`Trap` 行联动 `enable` | **0 条** | **0 包** | `Inform-PDU sent 0`；per-target `retries/pending/sent/dropped/failed/confirmed` **全 0**；`current notification count 0` |
> | B `trap` | **`Type trap` 同样下发成功并读回五项一致** | **0 条** | **0 包** | `current notification count 0`；**其余见下面那条判据退化** |
>
> **三条必须一起读走的新结论**：
> ① **B 臂把「`target-host trap` 形态从未真配过」这个空白填上了**——它在这台固件上
> **能被接受、能读回**，所以「不发是因为语法不认」不成立；
> **TRAP 路线在这台设备上并没有比 INFORM 多收到任何东西**，§21.6.2 选 INFORM 的决定**不变**，
> 但它的理由要补一句：「不是 trap 型收不到（两者都收不到），而是 INFORM 至少带应答」。
> ② **B 臂的判据比 A 臂弱，这一点不许糊过去**：`display snmp-agent statistics` 整段里
> **根本没有任何「trap 已发送」的计数行**——`Trap-PDU accepted and processed` 与
> `GetRequest/GetNext/Set` 同组，是**接收侧**计数（这格上午被我标成「方向不可判定」，
> 本轮证实它是接收侧，**在 trap 型实验里完全没有解释力**）；
> 且 `display snmp-agent inform` 的 per-target `Status:` 行**在 trap 型目的地时不出现**（inform 型才有）。
> 所以 B 臂的负证据只剩 **`current notification count 0` + 抓包 0 包 + 接收端 0 条**三条，
> 「设备试过发但发不出去」这一类**在 B 臂里无法被计数器证伪**——归因仍指向事件生成侧，
> 但**强度低于 A 臂**，换设备验证时应当把这一点补回来。
> ③ 两臂都做干净撤销：**撤销后配置哈希逐字回到最初基线 `9df01350d3085ac3…`**，
> 没有 `undo …` 残留行（`trap` 型的撤销截断形态与 `inform` 相同，15:35 的只读探针预判成立）。
>
> **因此本节 ④ 与「换设备」的判断恢复原强度并保持**：卡点在设备的事件生成侧，
> **换一台能制造事件的设备仍是「确定需要」**；上午那条「先跑 trap 对照臂」的收窄
> 到此闭环，不再改变 §21.6.5 步骤 6 的判据（端到端确认仍**不可验证**、仍**不得**写成 apply 通过条件）。
> 留档：`test/2026-11-05-trap-retest/`（`apply-*.json`、`phy-B-*.jsonl`、`capture-*.pcap`、
> `counters-*.json`、`trap-A/B.ndjson`、`NOTES.md`）。
>
> ⚠ **2026-11-06 撤销上面「④ 与换设备的判断恢复原强度」这段的结论**：设备**会发**——
> 阻塞是 v3 group 缺 `notify-view`（补上后同一台、同一个口、同一条 NAT 路径发出 9 个包并到达虚拟机）。
> 「卡点在设备的事件生成侧」与「换设备是确定需要」**同时作废**；本节 ④ 保留的是**当时的方法与留档**，
> 不是它的结论。**判据那一句不变**：端到端确认仍不得写成 apply 的通过条件。
>
> ⚠ **2026-11-07 补记「未分离」**：11-06 让设备真正发出来的那次操作，是
> **`notify-view` 与全局 `snmp-agent trap enable` 同时加**，两行属于同一个动作，
> **因此不能判定哪一个才是真阻塞**，此后也没有做过单变量分离。
> 一条旁证偏向 `notify-view`：11-05 尚未加全局 enable 时，`display snmp-agent trap all`
> 里 `FMRuMngRuPortLinkDown/Up` 的 `Default/Current` 已经是 `on/on`（本节 ② 第 8 项）。
> 在 `.27` 上分离要么撤不动（会留不可再撤的 `undo` 行，§21.6.3），要么要撤掉别人人工补的行
> ⇒ **本期不分离**，落点是「不分离也能开工」：`config_pack.prerequisites()` 两样都查实
> （`notify-view` + feature `Current`），把归因问题降级成不影响正确性。
> **不许把本节读成「已判定 `notify-view` 是唯一阻塞」**，更不许据此写成
> 「只补 group 一行即可」——§21.6.5 的 11-07 更正框另查出 3 台连 view 都要先建。
>
> ✅ **2026-11-07 16:22 已分离，上段「本期不分离」作废**（证据与边界见
> `test/2026-11-07-trap-single-var/NOTES.md`）：改在独立设备 `.26`（`id=111` /
> `192.127.241.26` / V200R010C00SPC600）上做 **C/A/B/D 四阶段单变量对照**——
> `target-host`（产品模板）与全局 `snmp-agent trap enable` 固定为满足，
> **唯一变量**是 group 行末尾的 ` notify-view HWview`：
>
> | 阶段 | notify-view | 动作 | `packets_seen` 增量 |
> |---|---|---|---|
> | C | 无 | 空等（背景） | 0 |
> | A | 无 | 一次 SSH 登录/登出 | 0 |
> | B | **有** | 一次 SSH 登录/登出 | **+2** |
> | D | 无（已回退） | 一次 SSH 登录/登出 | 0 |
>
> 设备侧 `display trapbuffer` 证明 **A/B/D 三阶段都产生了** `VTYUSERLOGIN` +
> `VTYUSERLOGOUT` 各一条（16:19:37/41、16:20:33/37、16:21:29/33），
> ⇒ 排除「A/D 设备没产生事件」与「恰好是 `.27` 的包」两个替代解释。
> **`notify-view` 是「出站」这一关的硬阻塞**，11-06 那条旁证由推测升为独立设备实测。
> 五次实跑 running config sha256 每次精确回到 `ae6e9018…`，不碰端口、不 save、零残留。
>
> **但「不许写成只补一行即可」的禁令继续有效，理由比分离前更硬**：
> ① 探针是 VTY 类通知（`ignored_type`），**不是链路事件**；全局 `trap enable`
> 在本实验中被固定为满足，**「全局开关是否也必要」仍未分离**，不许写成
> 「只有 `notify-view` 必要」；
> ② `.26` 这类老固件的 `IFNET` feature 下 `linkDown`/`linkUp` 是
> **Default=off / Current=off**，且 `display snmp-agent trap all` 里**根本没有**
> `FMRuMngRuPortLinkUp/Down`；而 `config_pack.LINK_FEATURES` 硬编码的正是后两个名字
> ⇒ 补了 `notify-view` 也不会发链路 trap，`prerequisites()` 还永远判
> `missing_feature_trap_switch`；
> ③ 全网 13 种固件，`TRAP_TESTED_FIRMWARES` 仍只有 **1/77**；
> ④ V200R010 的全局 `trap enable/disable` 是**交互式**（`Continue? [Y/N]`），
> 产品 `NetmikoChannel.send_config_line()` 答不了 `Y` 会**静默取消且哈希不变**
> （本轮第一次实跑就中招）。
> ⇒ **第二个指令包仍不注册**，但要做的是「按固件代际的多行指令包」，不是补一行。
> 另记一个可观测性缺口：`ignored_type` 只有全局计数、没有按源 IP 读数
> （`recent_push` 仅 `accepted` 才调），所以「某台设备到底发没发」界面上答不了，
> 本轮靠设备侧 trapbuffer 绕过，不是通用判据。

**② 上一轮排除的六项之外，本轮又排掉四项**

| # | 候选 | 排除依据 |
|---|---|---|
| 7 | **Trap 版本联动没生效** | `display snmp-agent sys-info` → `Trap: SNMPv1:disable, SNMPv2c:disable, SNMPv3:enable`。**联动确实生效**，所以「联动没开导致不发」不成立 |
| 8 | **trap 特征与 target-host 未关联** | `display snmp-agent trap all` 里 `RUMNG` 的 `FMRuMngRuPortLinkUp` / `Down` 是 `on/on`（当前状态，不是出厂默认） |
| 9 | **USM engineID 传法错** | **包根本没到网卡**，与接收端任何配置无关。顺带修正一处推断错误：10-16 的脚本注释说「不传 engineID 会静默丢弃」，那是**把收发两端搞混了**——INFORM 的权威引擎在**接收方**，PySNMP 应用自己的本地 engineID 回应 discovery（见 §21.6.2） |
| 10 | **插拔没生效** | 每一轮插拔都读回 PHY 的 `up`/`down` 才继续。**线没插紧的失败现象与「设备不发」完全一样**，所以这道验证不能省（§15.10.1.2 ⑤ 的第 3 条） |

**③ 一处订正：P0-1a 没有被判死，是我探错了层级**

上一轮试 `display snmp-agent trap log` / `buffer` / `history` 三条全 `Unrecognized`，
而 `display snmp-agent trap ?` 的帮助只有 `all` / `feature-name`——
据此判「这台设备没有 trap 历史缓冲」。**错的。**
`display snmp-agent ?` 显示 **`notification-log`** 与 **`inform`** 两个子命令**在上一级**：

- **`display snmp-agent inform`** 才是 per-target-host 的发送计数器，**本节①的核心证据就来自它**；
- `display snmp-agent notification-log` 命令存在，本轮输出为空。

> **教训**：「试了几个名字都 `Unrecognized`」**不能推出「没有这个功能」**——
> 要把 `?` 打到**正确的层级**。我探的是 `snmp-agent trap ?`，
> 而命令在 `snmp-agent ?` 下一级。**这是「先查探针」的第 10 次，探针的错被写成了设备的能力边界。**
> 这条也说明 V7 §15.10.1.2 ⑥ 的判断方法本身是对的（用 `?` 而不是靠猜），
> **错的是我打 `?` 的位置。**

**④ 对 §21.6 的影响：从「不可验证」变成「已排除接收侧」**

§21.6 的前置「先收一条真机 trap 验证链路」**仍然无法满足**，但**卡点变了**：

- 上一轮写的是「**不是接收端不行**，而是这台设备在非物理拔线的前提下不产生任何 trap」，
  而「非物理拔线」这个限定**当时没被验过**；
- 本轮把限定去掉了：**这台设备在真实物理链路事件下同样不产生 trap**，
  且四层设备侧证据一致，**接收侧、路由、USM、联动、关联、事件有效性六个方向全部排除**。

**所以「换一台能制造事件的设备」从「可能需要」变成了「确定需要」**——
除非找到能让这台产生 trap 的**其它**手段（§15.10.1.2 ④ 提到的 `warmStart` 一类，本轮未试）。
**在替代方案落地之前，§21.6 的 apply 流程里这一条继续标「不可验证」，不得当作已通过的门槛。**

> ⚠ **2026-11-06 撤销本段的归因**：设备**会发**——阻塞是 v3 group 缺 `notify-view`，
> 补上该行与全局 `snmp-agent trap enable` 后**同一台设备发出 9 个 SNMPv3 包**（详见本小节上面的撤销框）。
> 「事件生成侧」不再是卡点，**「换设备」不再是确定需要**；剩下的是**接收端解不出**（计划 B2-0）。
> **上面最后那句判据不变**：这一条继续标「不可验证」，不得当作 apply 的通过条件。

**⑤ 连带发现的一条设备侧既有状态**

基线里 `GigabitEthernet0/0/2` 是 `port default vlan 13`，而 **`display vlan 13` 报
`Error: The VLAN does not exist.`** —— 这个 VLAN 在这台设备上本来就不存在。
**不是任何一轮实验造成的**（10-14 记「8 个实验端口全部逐字节回到基线」）。
**恢复时照原样写回 13**，不要「顺手改成存在的 VLAN」：把修复混进收尾，
真出问题时没人分得清是本来就错还是刚改的。

**⑥ ★ 这条线正式定为「不阻塞主链路」（2026-10-16，与 §1.6 的 NPM 实证一起读）**

用户在生产内网现场观察到：**Solidwinds NPM 只配 SNMP 账号密码就能看到接口插拔事件。**
查官方文档与 Orion SDK 后确认，**那些事件是轮询出来的，不是 Trap**
（*"Interface status is polled via SNMP"*；`Orion.NPM.Interfaces` 的
*"Status is calculated from the AdminStatus and OperStatus properties"*；
8 个合法状态值无一个来自 Trap）。NPM 的 Trap Receiver 是**另一个功能**，
需要设备侧另配发送目标，与「只配凭据」不是一回事。

**所以：Trap 通道坏 / 不发，与轮询通道正常，是完全合法的组合。**
本方案的主路径本来就是轮询（§4.3 + §4.5），与 NPM 同源，
因此 **`.27` 不发 Trap 对一期与二期的检测能力没有任何影响**。

**§21.6「Trap destination 下发」的实测阻塞因此明确为三期问题，不在关键路径上。**
§21.6.5 步骤 6 的门禁判据不变（仍标「不可验证」）。

**并且这条调查直接产出了一条可用的替代**（已回写 §4.3；~~实测通过~~
**2026-11-06 更正：通过的是「77/77 台能采到这一列」，不通过的是「换算出的时刻可用」**）：
**接口变化时刻取 `ifLastChange`（`1.3.6.1.2.1.2.2.1.9`）**，
~~精确到 0.01 秒~~ **分辨率 0.01 秒，绝对时刻需逐台标定常数 `K`**、**完全不依赖 Trap**，
~~`.27` 上当天插拔过的两个口的 `ifLastChange` 非零且换算时刻与人工操作吻合。~~
**`.27` 带仪器复测（2026-11-06）：这一列确实随真实插拔前进、差值可信，
但 stamp 比真实时刻早 `K ≈ 285.5` 秒**——判据、标定要求与「代码尚未接线」见 §4.3 同一节。

> ⚠ **不得据此写成「Trap 通道已验证正常」**：本轮只证明了轮询通道正常。
> **也不得写成「这批设备的 Trap 通道都有问题」**——`.27` 是单台单固件的实测。

**⑦ 证据位置**

`test/2026-10-17-p0-plan/`：`run-20261016-140508/ports.pcapng`（1240 个 161 包、0 个 162 包）
与 `received.ndjson`、`restore-baseline-20261016-141216.json`（sha256 回到基线）、
`read_pcapng.py`（自带 pcapng 解析器，本机无 tshark/dumpcap）。

##### 15.10.1.1 本轮新增的两条设备侧硬事实【已确认，直接影响实现与脚本】

6. **裸 `snmp-agent trap enable` = 全局打开所有 trap**，且弹 `[Y/N]` 确认：
   ```
   Warning: All switches of SNMP trap/notification will be open. Continue? [Y/N]:
   ```
   **绝不能发裸形态。**而这条提示本身是陷阱：一旦弹出，**后续命令的首字母会被当作 Y/N 的答案，整个命令序列错乱**——本轮就是这样把 `?` 探针毁掉的。
7. **`?` 在参数已完整时不触发帮助，而是直接执行命令。**本轮 `snmp-agent trap enable feature-name ifnet ?` 就是这么把一条**真实配置**下发到设备上的（`trap-name` 可选、帮助给了 `<cr>`）。**任何用 `?` 做探针的脚本，都不能包含一条本身就能 `<cr>` 执行的命令。**这条同时说明 §21.6.3 写的命令本身没错——方括号里的 `trap-name` 确实可选，**错的是拿 `?` 去探它**。

> **连带查清的事故**：本轮 `?` 探针导致 `.27` 的 running config 多出一行
> `snmp-agent trap enable feature-name IFNET`，随后 `undo` 又变成一行 `undo …`（`undo` 无法撤销 `undo`，
> VRP 全局视图也没有"删除某行配置"的操作）。**已定性为运行时等价、无功能影响，且启动配置干净
> （全程从未执行 `save`），设备重启即消失。**完整经过与前后 config 哈希比对见
> `test/2026-10-14-trap-readonly/NOTES.md`。

#### 15.10.2 v3 接收端凭据【最高风险项】

6. ~~**PySNMP `securityName` 路线能否走通**~~ **【2026-10-14 本地回环已测通，但真机未测，见下】**

   > **本条初稿把参数名写错了，2026-10-14 已更正**：是 `securityEngineId`，不是 `securityName`。`securityName` 是**用户名**（源码里 `if securityName is None: securityName = userName`），拿 engineID 去填它会让 `usmUserEntry` 索引对不上。**这条错误的成因与 AGENTS.md 记的 OID 同款——凭印象写参数名，没打开源码看。** 这次是查源码时才发现的，见 §21.6.2 的更正框。
   >
   > **实测方法**：`test/2026-10-14-trap-v3-loopback/loopback_v3_trap.py`。同一进程起两个 `SnmpEngine`，一个冒充设备（`snmpEngineID` 固定为 `0x80007db034c0ffee0001`，u1/SHA/AES-128），一个当接收端（监听 `127.0.0.1:16200`，非特权端口以避开 162 的权限问题）。**纯本机回环，不发任何真机流量**，所以不占 `.27` 这个唯一可写设备的名额。
   >
   > | 用例 | 接收端 `securityEngineId` | 期望 | 实测 |
   > |---|---|---|---|
   > | A 正例 | 设备 engineID | 收到并解密成功 | **收到**，3 个 varbind |
   > | B 对照 | 不传（用本地默认 engineID） | 验签失败 | 未收到 |
   > | C 反例 | 另一个 engineID | 验签失败 | 未收到 |
   >
   > **A 收到的 varbind 正是 §4.2 判定所需的两项**：`1.3.6.1.6.3.1.1.4.1.0 = 1.3.6.1.6.3.1.1.5.3`（`snmpTrapOID.0` = linkDown）与 `1.3.6.1.2.1.2.2.1.1 = 7`（**实例后缀 `.1`，因为这条回环报文是我把 ifIndex 填成 1 造的**）。
   > **⚠ 别被这一行带偏**：真机的后缀就是端口自己的 ifIndex（`.27` 的 `Gi0/0/2` 是 `1.3.6.1.2.1.2.2.1.1.8 = 8`），不是 `.1`；取法见 §4.2 的 2026-11-06 更正。
   >
   > **顺带测出三条取值坑**（都在 §21.6.2 列了）：`hexValue` **不带 `0x`** 前缀（带了 pyasn1 直接 `ValueError`）、值必须是 `OctetString`（传裸字符串则密钥本地化算错，**口令全对也收不到**）、varbind 的值必须是 pyasn1 的 `Integer` 而非 Python `int`（否则报 `'int' object has no attribute 'getTagSet'`）。
   >
   > **顺带实证了 §3.2 的 MIB 自检不是纸上谈兵**：脚本没加载 MIB，收到的 `snmpTrapOID.0` 打印出来是**数字 OID 而非符号名**。也就是说**MIB 没装载就分不出 linkUp 和 linkDown**，§4.2 的判定无从谈起。
   >
   > **本条仍未覆盖的部分（不许当成通过）**：以上只证明 **PySNMP 这一侧的链路成立**。**真机华为交换机发过来的 trap 能否被这条链路收下，尚未测**——取决于 §15.10.1 的 1–5 条（设备侧命令语法、`sys-info version` 一致性），以及第 7 条（真机 engineID 是否与取到的一致）。**所以 §21.6 的 apply 仍被 §15.10.1 阻塞。**
   > **⚠ 2026-11-06 解除**：阻塞已清——真机串通（`notify-view` 补齐后设备发出 9 包并到达虚拟机），
   > 语法双向实测，`agent-engine` 非必需，见 §21.6.2 末的收窄框。**但「收得到包」不等于「接收端解得开」**：
   > 同一批包在台架接收端仍是 **0 条**，**定因未明**：已排除 USM 凭据与 timeline
   > （同一批原字节在全新 listener 上 9/9 收下，§21.6.2 的 11-06 复核），候选是**进程 / 端口 / 窗口**。
7. **engineID 是否稳定**。同一台设备重启、升级、回退出厂后 engineID 是否变，决定 `switches.snmp_engine_id` 的刷新策略要不要做成硬门禁。
8. **INFORM 路线**【**2026-10-14 两条证据都已到手，正式定为主方案，见 §21.6.2**】。
   - **① 真机确认华为 VRP 支持**（`.27` / V200R022C00SPC500，`?` 实测）：
     ```
     [test] snmp-agent target-host ?
       inform  Specify the target to be inform host
       trap    Set the parameters of SNMP trap/notification
     [test] snmp-agent target-host inform ?
       address  Specify the transport addresses to be used in the generation of SNMP messages
     ```
   - **② 本地回环确认机制成立**（`test/2026-10-14-trap-inform/`）：INFORM 场景下接收端
     **不传** `securityEngineId` 就能收到，**传错则收不到**——
     即「一条 usmUser 收全网、固定用接收端自己那个 engineID」，**不是「engineID 可随便填」**。
     发送端同时拿到了应答，证明 PySNMP 已自动应答，NetPulse 侧不必写应答代码。
   - **原计划的「查华为官方文档找 INFORM 完整语法」已作废**：该 subagent 因网络不可达失败
     （`getaddrinfo ENOTFOUND`），但**不影响结论**——真机 `?` 的证据比文档更权威，
     剩下的语法细节归 §15.10.1 第 1 条。**查不到却已有更硬的证据，是可以接受的结论形态；
     查不到又没别的证据，才是缺口。**
   - **仍阻塞 apply**：inform 的完整关键字与 `agent-engine` 需求（§15.10.1 第 1 条）、
     Trap 侧 v3 的打开方式（第 3 条）、读回形态（第 10 条）。
9. ~~**`authKeyType` / `privKeyType`**~~ **【2026-10-14 本地回环已测，见下】**

   > **实测脚本**：`test/2026-10-14-trap-keytype/loopback_keytype.py`（纯回环，不碰真机）。五个用例：A 两端口令串+PASSPHRASE → 收到；B 两端十六进制串+PASSPHRASE → 收到；C 接收端传 **LOCALIZED**（预先本地化的 key）→ 收到；D 接收端**不传** keyType → 收到；E 接收端填 hex、发送端填口令 → **收不到**。
   >
   > **结论一**：`PASSPHRASE` 与 `LOCALIZED` 等价，不传 `keyType` 时默认就是 `PASSPHRASE`（实测值 `PASSPHRASE=0 / MASTER=1 / LOCALIZED=2`）。实现侧不需要按档案内容猜 keyType，一律用默认即可。
   >
   > **结论二（要紧）**：§7.6.9.7 那句「密钥可以是口令，也可以是十六进制串，两种都由 PySNMP 处理，档案不区分」**字面没错，但含义容易被读反**。实测表明 PySNMP 的处理方式是**一律按 PASSPHRASE 把你填的那个字符串做哈希**，它**不会**识别出「这是个十六进制 key」。所以 **B 能通、E 不通**：能不能通取决于**两端填的是不是同一个串**，而不是取决于那个串长什么样。**据此 §7.6.9.7 已补警告。**
   >
   > **仍未覆盖**：以上只证明 PySNMP 侧的行为。**某固件若把 40 字符十六进制串当作「已本地化的 key」直接用（而不是当口令再哈希一次），档案与设备就对不上——且失败是静默的：收不到 trap，不报错。** 这一侧只能在真机上验，仍归 §15.10.1。

#### 15.10.3 读回与保存

10. **读回解析**。`display current-configuration | include snmp-agent target-host` 的实际输出形态、分页行为（§15.8 已记 `reboot` 提示不返回 prompt 会 `ReadTimeout`，target-host 读回要一并测）、以及**如何判"读回是残表"**（对应 §21.6.5 第 6 条的行数护栏，具体阈值待定）。
11. **保存命令**。§15.8 已记 S5735S / V200R022C00SPC500 的保存交互（两次 `[Y/N]`、`flash:/vrpcfg.zip`），**`.27` 是哪台、固件是否相同须确认**；保存命令不进本节最小序列，只在勾选保存时才发。

#### 15.10.4 明确查不到、不许编的两处

12. **SolarWinds NCM 的华为 device template 现状与支持的 VRP 版本**。官方 Success Center 无此清单，社区证据互相矛盾（2016 称无官方模板 / 7.4.0 HF3 称有 / 2019 称只有社区分享）。**与本方案无直接依赖**（我们自写命令序列，不抄它的模板），但**记录在此以防后人去抄**。
13. **SolarWinds 的 v3 trap engineID 处理方式**。全站无相关页面。它既然要求"polling 与 trap 同一 auth 类型"，却没有按 engineID 配置的入口，要么内部自行处理（未公开），要么该路径本身有未文档化的限制。**不得推测它是怎么做的。**

### 15.11 设备状态看板的两个外部依赖：负载 OID 与 ICMP 通道 【非门槛，2026-10-29 新增】

设备状态看板（§二十六）只有两项东西**不能靠现有代码给出来**，都必须先测再写死。**未通过之前按「未启用」显示，不许先上后补。**

#### 15.11.1 交换机 CPU / 内存：先补 MIB 原文，再核 OID，最后真机 GET 【2026-10-29 三项全过】

**原先的处境**：仓库 `vendor/mibs` 里没有 `HUAWEI-ENTITY-EXTENT-MIB` 的原文，所以 `hwEntityCpuUsage` / `hwEntityMemUsage` 两个叶名**在本仓库里没有可核的来源**。Zabbix 官方华为 VRP 模板用它们取负载（§1.6），但**那是别人的模板，不是本仓库的 MIB 原文**——按 §1.6「OID 必须对着原文核，不靠记忆、不照网上的编号」，**补原文之前一个字都不许写进代码**。本仓库已经因为跳过这一步踩过三次（`hwL2IfPortIfIndex`、`dot1dTpPort`、`dot1dBasePortTable`，见 AGENTS.md）。

**三步结果**：

1. **补原文（已完成）**：`vendor/mibs/huawei/HUAWEI-ENTITY-EXTENT-MIB`（华为原文 V3.84，2022-11-24，291,707 字节 / 8069 行，sha256 `ebadc333…9ef270e`，来源与许可见 `vendor/mibs/README.md`）。落盘时**原样保存，未加任何头部注释**；`MANIFEST.sha256` 已重算到 25 条并通过核对。
2. **核 OID（已完成）**：`resolve_oids.py` 从原文解出——`hwEntityCpuUsage` = **`1.3.6.1.4.1.2011.5.25.31.1.1.1.1.5`**、`hwEntityMemUsage` = **`…1.1.7`**，均 `Integer32 (0..100)`、`read-only`、单位百分比；`hwEntityStateEntry` 的 INDEX 是 `entPhysicalIndex`（**单段**，所以值 OID 是「列 + 实体号」）。**解析器在这里暴露了一个自己的缺陷并已修**：`HUAWEI-ENTITY-EXTENT-MIB` 的 `MODULE-IDENTITY` 在第 35 行、`::= { hwDatacomm 31 }` 在第 522 行，中间 487 行全是 REVISION/DESCRIPTION，**超过了原先 400 行的回溯窗口**，于是 `hwEntity*` 一个都解析不出。修法是 `LOOKBACK_LINES = 4000`（实测只多解出 2 个定义、`WANT` 里既有结果一条都没变），**不是绕过**——没有为此往 `ROOTS` 常量里塞一个无法复核的根。
3. **真机取一次（已完成）**：三台、三种固件，SNMP 与 CLI 对拍：

   | `switches.id` | 固件 | 树 | SNMP CPU/内存 | `display cpu-usage` / `memory-usage` |
   |---|---|---|---|---|
   | 3172 | V200R024C00SPC500（FutureMatrix） | 56813 | 7 / 13 | 7% / 13% |
   | 2612 | V200R021C10SPC600（FutureMatrix） | 56813 | 6 / 49 | 6% / 50% |
   | 111 | V200R010C00SPC600（华为） | 2011 | 14 / 21 | 14% / 21% |

   三条判据：值都在 `0 < x ≤ 100`；**两台以上不同固件**都读到；与 CLI **同量级且多数逐字相同**（2612 的内存 49 vs 50 是采样窗口差）。SSH 侧按 §15.9：只对 `switches.id` 精确指定的设备、连上先比 `base_prompt` 与 `sysname`、跑两条 `display`、断开，**全程不 save**。复现脚本 `test/2026-10-29-status-board/{p0_verify,cli_load_check}.py`。

**★ 真机推翻了本节的三个预设，逐条记下来**（这三条都直接改了代码）：

- **★ 负载不在 chassis 行上。** `entPhysicalClass=3` 的 chassis 行回的是 `0/0`；真正有读数的是 `entPhysicalClass=9` 的板卡行（S5735S 上是 `MPU Board 0`、实体号 `67108873`）。**照 chassis 取会得到「满负载的交换机显示 0%」**，正是本节要防的那个假结论。所以取数规则改成：候选 = CPU 与内存都有值**且不全是 0** 的行；命中恰好一行才用，否则「未采到」。
- **★ 「0」的含义是「这一行不适用」。** MIB 原文只说「该实体的 CPU 使用率」，电源/风扇/端口这些实体没有 CPU，于是回 0——**这就是判据里「返回 0 要能解释」的答案**。所以 0 不能当候选（写进 `pick_entity_row`，有单测钉住）。
- **★ 框式机没有「整机」这一行。** S12700E-4（`id=818`）上 LPU 1/2、MPU 5/6、SFU 7/8 **六块板各回各的负载**。挑一块当整机，数字看起来完全合理但它是错的，所以这种情况返回 `None`、界面显示「未采到」。
- **★ 54/77 台的负载不在 2011 树下。** 全网 77 台逐台按两棵树各探一次：**23 台在 2011、54 台在 56813、0 台两棵都没有**。FutureMatrix（华为智选）**上报自有企业号 56813**（`sysDescr` 版权行是 `FutureMatrix Co., Ltd.`），表结构与 2011 逐段同构（同 83 行、同 `entPhysicalIndex` 值域、负载同样落在 `entPhysicalClass=9` 的行）。取数因此写成**两棵树依次试**：先走有原文的 2011，读到 0 行才退到 56813；两棵在设备上互斥，所以不会混读。
- **56813 那两条叶子登记为「无原文」例外**（`test/2026-10-15-oid-closure/check_oid_sources.py` 的 `KNOWN_UNDOCUMENTED`），理由与 FDB 那两列同款：**没有公开 MIB，依据是真机实测**（上面的三台对拍 + 全网归属扫描）。`backend/tests/test_oid_sources.py` 反向钉住：它们**必须留在例外表里**，不许哪天被当成「可核」。

**开关**：`LOAD_POLL_ENABLED` **默认已从 0 改成 1**（2026-10-29 人工拍板，§26.8），依据就是本节三关全过；P4 的接线同日完成（采集轮与单台手动刷新两条路径都会读，见 §26.6 的节奏与两种 NULL 语义）。**开着不等于每轮读**：节奏由 `LOAD_POLL_EVERY` 决定（默认 10 轮）。**离线夹具与批量写库必须显式设 0**，否则单测会对着 10.255.8.x 真发两趟 bulk walk。看板的 CPU / 内存列在开关被显式关掉时显示「**未启用**」、读了没读到时显示「**未采到**」而不是 `0%` —— **「不知道」与「0」是两件事**，写成 0% 会让一台满负载的交换机看起来闲着。

#### 15.11.2 ICMP 通道：只用 `/usr/bin/ping` 子进程，不碰 sysctl

**本机实测（2026-10-29）**：`net.ipv4.ping_group_range = 1 0` → 非特权 ICMP socket 被禁：Python DGRAM 方式报 `EACCES`、RAW 方式报 `EPERM`。`/usr/bin/ping` 带 `cap_net_raw` 且**普通用户可用**。服务本身以普通用户 `nohup` 启动（`scripts/netpulse.sh`），所以**唯一可行且安全的通道是子进程调 `/usr/bin/ping`**。

**明确禁止的三件事**（每一条都会把「功能需要」扩成「整机权限变更」）：

- **不改 `net.core.ping_group_range`**（`sysctl -w` 对整机所有进程生效，且重启即丢，运维不会记得）；
- **不给 Python 解释器 `setcap cap_net_raw`**（等于把原始包能力授予整个应用进程，超出功能所需）；
- **不自写 ICMP / 不用第三方库的 raw socket 模式**（协议栈不自写，与 AGENTS.md 同一条）。

**启动自检四项**，任一失败则 `ICMP_PROBE_ENABLED` 自动置 0、写一条审计、看板文案改为「ICMP 未启用」：

1. `shutil.which("/usr/bin/ping")` 非空；
2. `getcap` 能看到 `cap_net_raw`（或被 setuid，二者其一）；
3. 对 `127.0.0.1` ping 一次成功——**这条只证明二进制能跑**（回环不需要 cap，所以它过了不代表能出网）；
4. **对一台在册交换机 ping 一次成功**——**这条才是真判据**。前三条全过而这条失败，说明是网络策略/防火墙拦 ICMP，不是本机能力问题。

**为什么第 3 条不能替代第 4 条**：这正是本仓库反复吃过的「验证了一个方向就下结论」。回环成功只排除了「二进制坏了」这一个候选。

**调用形态**（写进 `backend/netpulse/icmp_probe.py`，P0 落地）：

```
/usr/bin/ping -n -c 1 -W 1 -w 2 <ip>
```

- `-n` 不做反向解析（DNS 慢会拖住超时口径）；`-W 1` 单包等待 1 秒、`-w 2` 整条命令 2 秒上限；
- **argv 传参，永不拼 shell 字符串**（IP 来自库，但纪律不能靠「来源可信」）；
- 判据是**退出码 0**，`rtt` 从输出正则取（`time=1.23 ms`），**取不到就不写 rtt，不写 0**；
- 每个子进程有 `subprocess.run(timeout=2.5)` 兜底，超时抛异常按「未通过」处理，**不 kill 全局**；
- **★ 子进程环境固定 `LC_ALL=C` / `LANG=C`**（2026-10-29 实测踩到）。本机 `LANG=zh_CN.utf8`，iputils 的 ping 把回显本地化成 `时间=1.47 毫秒`，`time=…ms` 一条也匹配不上——**退出码照样是 0**，于是「ping 通但 rtt 永远为空」，与「设备不回 rtt」在结果上分不开。**不把正则改成兼容多语言**：那样每换一种 locale 就多一种漏匹配。

**自检四项实际结果（2026-10-29，本机，服务以普通用户跑）**：① `/usr/bin/ping` 存在，`ok`；② `getcap` 显示 `cap_net_raw`；③ 回环 `ok`；④ **对在册交换机 `192.127.241.50` ping 通** → 通道 `enabled=True`。第 4 项用的是**在册设备**而不是随手一个公网地址：回环只排除「二进制坏了」，能不能出网只有真设备能回答。

**结论回写**：本节三条（MIB 原文、两个 OID、负载实测值）与 ICMP 自检四项结果已逐条写回本节，并记 `CHANGELOG.md`。**没写回就是没做**——这条纪律保留。

### 15.12 syslog 事件源前置必测项 【非门槛，2026-10-30 新增】

**背景**：「接收交换机 syslog 以更快感知端口设备接入/离开」的可行性评估见 §22.7（留档 `test/2026-10-30-syslog-eval/`）。现网 77 台分 13 种固件，**下列事实一条都没在真机核实**；实测前不得写成确定值。

> **★ 2026-11-04 增量复核后的状态（判据见 §22.7.1，留档 `test/2026-11-04-syslog-admission-eval/`）**：
> 这九条里有**五条已被"库内设备原文 + 官网逐版本核对"关闭或改写**，剩下的都挂在"是否仍要做 syslog"这个前提下。
>
> | 原条目 | 状态 | 依据 |
> |---|---|---|
> | 1 逐台三读 `info-center` | **已由库里原文回答**（不连设备） | 51/77 已配 loghost、**只有 3 个目的地**、51 台 `info-center source default channel 2 log level warning`、0 台 `undo info-center enable`；**通道 2 = 日志主机**由 EDOC1100407960 / EDOC1100409148 / EDOC1100559988 三份表格互证 |
> | 3 日志里接口名短/全名 | **配置原文一侧已有形态，日志侧仍未证** | `config_backups` 里 `interface` 块名：V100R006 是 `Ethernet0/0/1`、VRP 主力 `GigabitEthernet0/0/1`、YunShan `GE1/0/1`；**日志文本用哪种必须抓包**（这条也正是 Trap 路线没有的问题——varbind 给 ifIndex） |
> | 4 MAC 通知命令形态 | **已闭合到"一支"** | EDOC1100407954 款型表把 S5735S-L/S-X、S5735-L、S5720S-LI、S500 归入共用族（盖住 66/77 台），该族命令参考只有 `mac-address trap notification { aging \| learn \| all }`、**无 `mac-address notification` 页**；后者属 CE 新平台族（EDOC1100411508）。`V200R008`（1 台）官网无该版本文档、`V100R006`（3 台）该版无此命令页——**这两类仍需真机 `?` 核** |
> | 5 发 syslog 还是只发 Trap | **按官方口径是 Trap**，但**"能不能到 loghost"仍要抓包** | 告警开关原文"通过 SNMP 将生成的告警上送给网管"（EDOC1100064951）；`hwMacTrapAlarm` 是 `NOTIFICATION-TYPE`（`vendor/mibs/huawei/HUAWEI-SWITCH-L2MAM-EXT-MIB:280`）；`MACCHANGE_TRAPINFO` 不在任何《日志参考》的 L2IFPPI 清单里 |
> | 8 日志量 | **改写为"先问对端"** | 目的地已有 3 个且通道 2 限 warning；**抬级别会同时放大别人的日志流**，所以这条不再是我们单机能测的事（§22.7.1 ④） |
> | 2 端口 up/down 是否真外发 | **仍开放** | 推论"warning 级能过现有过滤"未在对端验证；仍要一台实验机 + 插拔 + 抓包 |
> | 6 `[OCTET]` 字段布局 | **仍开放**（且归属改到 Trap 侧） | `hwMacTrapMacInfo` 是 `OCTET STRING`，无公开布局 |
> | 7 三类高风险固件 | **部分改写** | `V600R023`（407）按 CE 族另一支命令处理且**它没有 access 口**；`V100R006`、`V200R008` 见上 |
> | 9 写类动作纪律 | **不变**（本轮**一条命令都没发**，只读库） | §15.9 |
>
> **本轮收敛出的四条真必测（其余全部挂在"是否仍要做 syslog"之下）**：① 那 3 个 loghost 目的地是谁的、
> 通道 2 限 warning 是否刻意为之（**问运维，不改配置**）；② 一台实验机 `info-center loghost` + 插拔 + 抓包
> （确认 IFNET 是否外发、级别、端口名写法）；③ 若走 Trap：`linkUp/linkDown` 与 `hwMacTrapAlarm` 的实际发出与载荷；
> ④ `P=90 / 60` 的容量实测（单台耗时中位 4.65 秒之后，"降 `P`"是比事件源便宜得多的那一半收益）。


1. **逐台三读**（只读）：`display info-center` / `display info-center loghost` / `display info-center source`。确认现场**是否已有日志服务器**、loghost 数量与端口、缺省输出级别。这是第一道闸——已有采集平台时，NetPulse 只能作为"额外一个 loghost"，不许抢占别人的日志流（可配多个 loghost，上限按该版本 `?` 核实）。
2. **端口 up/down 日志是否真的外发**：`ENFORCE_MODE=off` 下挑一台实验机（**按 `switches.id` 精确定位，不用 `ssh_profile_id`**，连上先比 sysname）临时 `info-center loghost <netpulse-ip>`，插拔一个空口，抓报文确认模块名（文档里三种写法：`IFNET/4/IF_STATE`、`IFNET/4/PHY_UPDOWN`、`IFNET/5/LINK_UPDOWN`，**实际哪一种按固件**）、时间戳形态、是否带中文。
3. **日志里的接口名是短名还是全名**：与 §5.6 第 ⑥ 条同一个陷阱（2815 要全名、407 要短名）。名字对不上**不报错**，只表现为"这条事件定位不到口"。
4. **MAC 学习/老化通知的存在性与命令形态**：文档分两支——`mac-address trap notification { aging | learn | all }`（S12700 V200R023C00、CloudEngine S5700/S6700 V600R022C00 配置指南，系统视图另有 `mac-address trap notification interval`）与 `mac-address notification { aging | learning | all }`（较新平台文档，`mac-address notification interval`，缺省 10 秒）。**两支的文档适用系列都不覆盖本现场主力 S5735S / S5720S**，必须用 `display current-configuration | include mac-address` 与接口视图 `?` 逐固件核实，**不许照文档选一支**。
5. **它发的是 syslog 还是只发 SNMP Trap**：功能叫「MAC 地址告警」，日志名 `L2IFPPI/5/MACCHANGE_TRAPINFO` 带 `TRAPINFO`。**"本地 logbuffer 有日志"与"发到 loghost"是两件事**，必须抓包区分；若只发 Trap，那就并入 §3.2 / §21.6，不做第二套。
6. **报文格式**：`L2IFPPI/5/MACCHANGE_TRAPINFO: OID [oid] MAC address information: [OCTET].` 的 `[OCTET]` 布局（MAC / VLAN / 接口如何拼）**无公开定义**，必须拿真机样本确认，不得按猜测写解析器。
7. **三类高风险固件**：`V100R006C05`（3 台 S2700，另有 `entPhysicalDescr` walk 三轮全超时的记录）、`V200R008C00SPC500`（821）、`V600R023C00SPC500`（407，YunShan OS 不是 VRP，且无 access 口）——**默认按"不支持"对待**，实测通过才改。
8. **日志量**：实验机上取 1 小时计数差，估单台每小时条数，乘 77 台判断是否需要逐模块收敛（`info-center source <module> loghost level`，各版本语法不一）。
9. **写类动作纪律**：`info-center loghost` 是配置下发，属 §15.9 一类——下发前抓 `display current-configuration` 哈希，抓完 `undo` 回退再比一次；全程 `ENFORCE_MODE=off`。

---

## 十六、 安全与合规

- **凭证**：SSH 口令、SNMP 读 community、SNMP 写 community、SNMPv3 的 auth/priv、HMAC 签名密钥一律加密存储；严禁明文落库。读 community 不得用于 SET。
- **日志脱敏**：口令与密钥字段强制脱敏。
- **个人信息合规**：终端台账含员工姓名、IP、MAC、轨迹，属个人信息，需最小化采集、访问控制与保留期限说明（《个人信息保护法》）。等保 2.0 访问控制项可作卖点。
- **端口描述原样落盘，不脱敏**（V7 现场实测后明确）。现场 S5720-52P-LI-AC 的 `ifAlias` 有 **10 条非空描述，内容是员工姓名拼音**（大小写混写，部分带箭头与部门前缀），其中 7 条在 up 口上。`switch_ports.description` 只收 `ifAlias` 里真正的注释，**按原值保留**：该字段的用途就是让运维查到「这个口是谁的」，姓名本身就是有效信息，脱敏会让这份数据失去意义。`ifDescr` 在华为物理口上经常就是接口名。它和 `ifName` 相同，或只是 `GE` / `XGigabitEthernet` 这种写法差别时，**不是注释**，列和界面都留空。不要为了「描述列不空」把端口名填回去。
- **但端口描述不能作为端口归属的判据。** 描述是**人工填的**，既有姓名也有「use-for-test」这类备注，还有 `---->` 这样的对齐字符。判断端口接的是什么、归不归本机房，只认人工标注的 `role`（§5.1）；`description` 只用于展示与检索，不参与护栏、预检与阻断判定。
- 需要单独提示运维的一点：`description` 不受控于 NetPulse，写错、过期、照抄都可能出现，**不要把它当台账依据**。台账身份以 §5.3 的白名单绑定为准。
- **越权防护**：高危权限需 RBAC 授权 + 二次确认 + 全量审计。
- **审计不可删**：设备删除走软删除并留痕（§7.5）。
- **代码许可**：运行时只依赖 PySNMP、Netmiko、Celery。PacketFence 与 FreeNAC 的源码不进入仓库。从 netdisco-mibs 取用的文件保留上游版权头。`SNMP::Info` 只提供叶名和方法语义，不把 Perl 模块嵌进进程。
- **SSH 库版本的安全交代（V7 实测后回写）**：`paramiko` 锁 **3.5.1** 而非最新版，理由是现场 VRP V200R010 只提供 SHA-1 系列的 KEX，paramiko 4.x / 5.x 与其交集为空（§1.6、§九）。已知项两条，都已核实：
  - **CVE-2023-48795（Terrapin）影响 3.4.0 之前的版本**，3.5.1 已含修复，**不受影响**。
  - **CVE-2026-44405**（`rsakey.py` 允许 SHA-1）影响 5.0.0 之前的版本，**CVSS 3.1 评分 2.3（Low）**，5.0.0 修复。该项针对 RSA 主机密钥的签名运算，**本方案用口令认证，不走这条路径**；且需要攻击者已在同一网段、具备较强条件。接受这一项，换取 CLI 回退、配置备份、`isolate_vlan` 与 §二十一 可用。
- **连接时收紧算法面**：锁 3.5.1 不等于把它的旧算法全放开。SSH 档案上的 KEX 白名单按**强算法在前**排列（`diffie-hellman-group14-sha256` → `diffie-hellman-group-exchange-sha256` → `ecdh-sha2-nistp256` → 才轮到 `group14-sha1` / `group-exchange-sha1`），新设备自然落到强算法，老设备才退到 SHA-1 那两个。同时**显式禁用 `ssh-dss` 与 `diffie-hellman-group1-sha1`**——paramiko 3.5.1 仍然实现 `ssh-dss`（1024 位 DSA 主机密钥）与 `group1-sha1`（1024 位），这两项不因设备需要而放开。

---

## 十七、 达梦 DM8 类型约定（V5-P1-6 修订）

开发库是达梦。ORM 与 DDL 的对应关系如下。模型保持标准 SQLAlchemy 类型；只有建表语句使用达梦类型。

### 17.1 ORM 与建表语句

| ORM（§7.3） | 达梦 DDL（§7.4） | 说明 |
|---|---|---|
| `Integer` 主键，`autoincrement` | `BIGINT IDENTITY(1,1)` | 自增列。分区表的 ORM 仍以 `id` 为逻辑主键；DDL 主键是 `(id, 时间列)` |
| `Integer` 外键 | `BIGINT` | 与主键同宽。空库不再写 `INTEGER` 外键 |
| `Boolean` | `TINYINT` | 0 与 1。建表不用布尔字面量；**查询侧的布尔写法见下方 17.1.1** |
| `Text` | `CLOB` | 大字段 |
| `DateTime(timezone=True)` | `TIMESTAMP` | 达梦无带时区类型。应用层写 UTC，不建触发器 |
| `String(n)` | `VARCHAR(n)` | 长度语义见 §17.2 |
| `ForeignKey(..., ondelete=...)` | `ON DELETE RESTRICT` / `CASCADE` / `SET NULL` | 级联行为由 §15.6 实测 |

#### 17.1.1 查询侧布尔写法（2026-10-28 真库只读实测，更正一条既有成因描述）

**布尔列的过滤条件必须写 `== True` / `== False`，不能写 `.is_(True)` / `.is_(False)`。**

- **实测**（`test/2026-10-28-p0-plan/dm_boolean_literal.py`，对开发库发只读 `SELECT … LIMIT 1`，五种写法）：
  `.is_(True)` 编译为 `switches.is_active IS 1`、`.is_(False)` 编译为 `admission_exempt IS 0`，
  两者达梦都回 **`[CODE:-2007] …附近出现错误: 语法分析出错`**；
  同一条件写成 `== True` / `== False` 编译为 `= 1` / `= 0`，**执行通过**。
- **★ 成因与旧记录写的不是一条**：此前记的是「`DMBoolean` 没重写 `literal_processor`，所以生成 `= true`」。
  真源在方言的 **`DMDialect.supports_native_boolean = False`**（探针第一行就把这个属性打出来了）——
  SQLAlchemy 先把布尔字面量渲染成 `1` / `0`，再套上 `.is_()` 的 `IS`。
  **所以按旧成因去补 `literal_processor` 是没用的**：那只会把 `IS 1` 变成 `IS true`，
  而 **`IS` 后面接值这件事本身就不合法**。
- **`.is_(None)` 不受影响**，编译为 `IS NULL`（实测通过）。`collect_store.py:171/185/197` 那三处用的就是它，**是安全的**。
- **全仓核查结论（2026-10-28）**：产品代码里布尔 `is_()` **零调用点**，唯一命中是
  `port_panel_service.py:224` 的 docstring 警示语本身。**这条是「已防住的写法约定」，不是潜伏缺陷**；
  AGENTS.md 里那条「待确认生产代码有没有 `is_(True)`」已据此关闭。

### 17.2 中文字段长度（V6-P1-6）

DM8 的 `VARCHAR(n)` 按字节还是按字符，由实例参数 `LENGTH_IN_CHAR` 决定：`0` 为字节（UTF-8 下一个汉字占 3 字节，GB18030 下是 2 字节），`1` 为字符。超长是报错还是截断也取决于实例，不能写成「必然静默截断」。

**现行方案：**

开发实例 `dm8-NetPulse` 上，`LENGTH_IN_CHAR` 是只读参数，值为 0，`SP_SET_PARA_VALUE` 返回 `-836`，写入 `dm.ini` 后 `FILE_VALUE` 仍是 0。`GLOBAL_CHARSET = 1`（UTF-8）。因此不能按字符计长。能出现汉字的 `VARCHAR` 按原字符容量乘 3，写在 §7.3、§7.4 和 `sql/dm8/001_schema.sql`。MAC、IP、哈希、枚举、票据号仍是原宽度。`device_name` 的字符容量仍是 100，列宽是 300。

1. 若实例能把 `LENGTH_IN_CHAR` 设为 1，`VARCHAR(n)` 按字符计长，列宽改回字符容量，不乘 3。当前这台实例做不到。
2. 应用层按字符数校验。超长直接拒绝，不依赖数据库截断。
3. 模型里的 `Text`（`detail`、`cmd_sent`、`content`、`response_body`、`message`）在 §7.4 写成 `CLOB`。
4. §15.6 用中文姓名、部门名做往返：写进去的字符数必须原样读出；再写一条超过列长的值，确认请求失败而不是被截短。
5. 实例若不能打开 `LENGTH_IN_CHAR`，同时改 §7.3 与 §7.4 的列宽并记入变更日志。只在 DAO 里乘 3、模型仍写 `String(100)`，不算修复。当前开发实例已经按这一条加宽。没有单独的换库阶段。以后换数据库，只替换建表语句。

---

## 十八、 已知限制与遗留问题

- **★ 端口角色数据未复核（2026-10-22，W3-2 第一步）：那 161 个误标定案为「无法定位」，真正的待办是 1888 个 `user` 口从未被人工逐口确认。**
  - **161 个误标无法定位（五条取证路径全部走完）**：① 逐口 `port.role` 审计 530 条**全在 10-19 03:01~08:10、事故后零条**；② 事故那条汇总审计（`updated=163`）**不存在**——现存唯一汇总审计是 `updated=1957`、10-19 07:25:01 的**正常全网标记**（搜 `detail` 含 `163` 零命中）；③ `switch_ports` **没有** `created_at` / `updated_at`，无法定时间锚点；④ 07:25 后**无新增端口**（无新交换机，仅有的两次 `batch_register` 都是 `registered: 0, failed: 4`）；⑤ 「`link_type` 从 trunk 变 access」**被否定**（用 10-19 02:02~03:41 采的配置原文解析，2054 个 `user` 口全为 access(1283)/NULL(771)、**trunk 0 个**）；**外加时间窗证据**：07:25~事故之间只有 `port.role`(260 条 trusted 批次) 与 `admission_exempt`(4 条)，**无任何采集轮、无任何 `link_type` 写入**。**10-20「不做猜测性回滚」的判断经复核确认正确**——猜错会把 1893 个已确认口一起降级，而没有任何证据能划出那 161 个的边界。取证详见 `test/2026-10-22-w3-2-role-confirm/NOTES.md`。
  - **结构性验证：事故最坏场景的载体在当前数据里不存在。** `user` 口里 `link_type` 为 trunk/hybrid 的 **0 个**、带 trunk 特征（`allowed_vlans` 非空）的 **0 个**；47 个 `uplink` + 47 个 `downlink` **全是 trunk 且一个都没混进 `user`**。**所以那 161 个即使全是误标也不可能是下联 trunk**——§5.1 那道 `skipped_not_access` 闸拦的是「将来可能混进 trunk」，不是「现在已有 trunk」，**闸不能因此删掉**（判据靠的是数据现状，不是结构保证）。
  - **真正的待办全集是 1888 个 `user` 口**：2054 个 `user` 口里只有 **166 个有逐口 `port.role` 审计**（「人工确认过」的唯一可机检凭据），**1888 个是机器批量设置的**（10-19 全网标记 1957 个 + 10-20 事故 161 个 + 注册默认值，**三者在数据上无法彼此区分**）。交叉表：`trusted` 254 / `uplink` 47 / `downlink` 47 / `management` 4 **全部已人工确认**；63 个机器设置的 `unknown` 是**正确的**（59 trunk + 4 管理口，本就该被 `is_access_user_port` 排除）。**除 `user` 与 `unknown` 外所有角色都已确认过。**
  - **复核底稿与优先级**：`test/2026-10-22-w3-2-role-confirm/`（`confirm_all.csv` **2469 行** + 77 个按台文件，相对 W3-1 新增 `human_confirmed` / `last_role_audit_at` / `review_priority` 三列）。**P1 = 634 个「机器设置且口上有终端」的 `user` 口**（`oper_status=up` 的 733 个大部分在其中）——**阻断一旦误发就是真实断网**，最该先看；P1 口数最多的台：2820(29)、2822(28)、2819(24)、2874(23)、2821(22)。
  - **第二步：P1 已按证据分四档（`p1_decision.csv`），人工要盯的行从 634 压到 2**（2026-10-23）。**证据面**：`lldp_neighbors.matched_switch_id` 是唯一强证据，`device_ledger.device_type` / `vendor_oui` **321 条全 null 不可用**，描述仅 59/634。**四档**：`A_role_wrong` **1 个** / `B_interconnect_unregistered` **1 个** / `C_terminal_evidence` **9 个** / `D_no_evidence` **623 个**（分布 63 台，只能按现场知识逐台看）。**A 档 = 全库唯一「LLDP 对上已登记交换机却标 user」的口**：2797 `GE0/0/23` → 853（口上 335 MAC）；**B 档 = 通往下挂未登记交换机**：2894 `GE0/0/30` → 对端 `DS-3E0510P-110W-E`、描述 `to_202#JK`、6 MAC。**两口当前都有 `suspect_cascade=1`，但那是边缘保护**（每轮按当前 MAC 数重算，掉到阈值即解除）——**角色必须改，不能靠护栏兜底**；对端侧 853 的 `Gi0/0/1` 是 unknown+trunk 本来就不可阻断。**C 档 9 个对端是西门子 S7 PLC / WMS 网关 / MiniPC，`user` 标对了**。**分档是脚本给的，最终角色仍由人工判断，不代签。**
  - **当前不构成上线阻塞，但 `apply` 打开前必须过完这一关**：`ENFORCE_MODE` 默认 `off`、5 条策略全 `enabled=0`，所以这 1888 个口**暂时不可能被阻断**；§5.2.1 要求「角色要人工确认过的」，`human_confirmed` 列就是这条要求的落地——逐台用 `POST /switches/{id}/port-roles` 确认后，该口下次导出即变 P3。**另有 1851 个 `user` 口没有端口描述**（§4.3.9），人工判断缺依据，只能靠「接的是什么设备」推断。
- **★ Trap destination 下发（§21.6）：十项实测已验、三项待验，方案本身不再有未知项。** 2026-10-14 在 `.27`（S5735S-S48T4X-A / **V200R022C00SPC500**）真机下发验证，**完整语法、`undo` 形态、Trap 侧联动、版本必填、读回字段全部锁定**，逐条见 §15.10.1、§21.6.2、§21.6.3、§21.6.5。
  - **已验（10 项）**：① `inform` 形态存在且 `params securityname <user> v3 privacy` 为完整必填形态；② `agent-engine` 类参数不存在；③ 端口默认 **162**；④ `undo` 必须**截断到用户名**（照抄正向完整形式报 `Too many parameters`）；⑤ 配 target-host **自动把 Trap 侧对应版本置 `enable`**，撤销后自动恢复——**不存在「单独开 Trap 侧 v3」这条命令**；⑥ 读回字段表完整；⑦ 漏写版本**被拒而非静默降级**；⑧ PySNMP 的 INFORM 侧「一条 usmUser 收全网」本地闭环通过；⑨ 密钥类型三种 mode 等价；⑩ 全网 77 台扫描**零台**配过 target-host。
  - **待验（3 项，均不阻塞方案）**：
    - **第 5 条 配置模式下设备是否发 trap、发什么** —— 需打开 trap feature 且对端可达。本轮刻意没做，**所以 §3.3 第 5 条防自激环的设备侧那一半仍未确定**。
    - **第 7 条 engineID 稳定性** —— ~~**价值已大幅降级**：走 INFORM 后接收端只用自己那一个 engineID（§21.6.2），设备重建不再是问题；本条现在只影响「诊断时要不要刷新 `snmp_engine_id`」。~~
      **⚠ 2026-11-06 19:45 恢复原强度**：本期路线已改回 **TRAP**（§21.6.2 决定框），
      **按设备 engineID 注册是承重的那一条**；当时全库 `snmp_engine_id` 仅 **1/77**
      ⇒ 批量下发前必须回填，设备重建后必须刷新（`engine_id_mismatch` → `refused`）。
      **★ 2026-11-07 11:05 前半条已闭合**：`python -m netpulse.engine_id` 从
      `config_backups` 回填至 **77/77**（77 个互不重复值、76 条审计），重启接收端后启动行
      **`USM 注册：{'local': 2, 'device': 77}；跳过：{}；失败：0`**（此前 `device: 1` +
      `missing_engine_id: 76`）。取值路径与校验口径见上文 `snmp_engine_id` 的 2026-11-07 更正框。
      **仍待办的是后半条**：设备重建后自动刷新该列 + 接收端读到不一致时的 `engine_id_mismatch`
      处置，目前只能人工重跑入口并重启 listener。**注册数另已接进
      `GET /api/v1/trap/stats` 的 `published.registration`**（Redis 键
      `netpulse:trap:registration`），不必再翻 journald；此前它只存在于 `TrapListener.stats()`
      这个**没有外部调用方**的方法里，于是「注册上 77 台」与「注册上 0 台」在界面上同形——
      这正是 `missing_engine_id=76` 能潜伏一整天的原因。
    - **第 11 条 保存命令** —— §15.8 已记 S5735S / V200R022C00SPC500 的保存交互，**但 `.27` 正是那台，本条对 TRAP 路线属于「勾选保存」时才需要的可选项**，不勾即不发送。
  - **⚠ `.27` 目前带着一条不可再撤的残留行**：
    ```
    undo snmp-agent trap enable feature-name IFNET
    ```
    成因是 `?` 探针在参数完整时执行了命令（§21.6.3 硬事实 6），随后 `undo` 变成一条 `undo …` 记录、**`undo` 无法撤销 `undo`**、VRP 全局视图也没有「删除配置行」这个操作。**已定性：运行时等价**（该行语义即「不启用 IFNET trap」，与原始状态一致）、**启动配置干净**（全程从未 `save`）、**设备重启即消失**。
    **因此 `.27` 已不适合继续做写入实验**——每做一次就多留一行不可撤销的记录。后续写入类实验应另找干净设备，或先把该行清掉。
  - **本轮（step3 / step4）零残留**：running config sha256 两次都回到基线 `3963c5541a304e6a…`，`saved-configuration` 无任何 target-host / trap enable 行。
  - **有一条设计约束因此被推翻并已更正**：§21.6.3 原写「必须先单独下发打开 Trap 侧 v3 的命令」——**那条命令不存在**，是「Trap 侧显示 disable」这一表象被当成了独立开关。同理，§21.6.3 原写「漏写版本会**静默降级**成 v1」——**本固件实测是直接拒绝**，要求不变但理由已改为「不同固件行为可能不同」。
- **★ `isolate_vlan` 曾于 2026-10-21 退场，2026-11-19 已恢复（P3）；阻断动作现为 `alert` / `shutdown` / `isolate_vlan`。** 退场计划与判据见 `test/2026-10-21-shutdown-first/`，恢复依据见 §5.2 与 `test/2026-11-19-p3-isolate-26/`。
  - **为什么**：`isolate_vlan` **一台都执行不了**（预检三列全库 2469 行全 `unknown`，唯一一次真机预检判 `edge_unread`），而它的执行器在 `enforce_draft` 里被无条件降级成 `shutdown` 草稿，**在 6 种新入册固件上连降级下发都做不到**。删掉它本身**不扩大可阻断面**（删的那天它仍是 0 台）——所以顺序是**先扩 `shutdown` 实测、再删 `isolate_vlan`**。
  - **现在真实可阻断面**：`shutdown` 的固件白名单 **2026-10-21 已扩到 8 条（71/77 台）**——每条都有「下发 → 读回 `*down` → `undo shutdown` → 读回 up → **哈希逐字节回基线**」的留档（§15.9.2 ⑤）。**此前只有 2 种固件 / 10 台**。剩下 6 台（821 / 2876 / 851 / 853 / 881 / 407）**无论删不删 isolate 都不可阻断**：口上全挂着真实终端，或不是 VRP。
  - **新增两道护栏（§5.1 / §5.6.1 第 9 条）**：① `trunk` / `hybrid` / 带 trunk 放行集合的口不自动阻断（`skipped_not_access`）；② 设备配置里出现 `voice-vlan` 的口不自动阻断（`reason=voice_vlan_present`）——**库里的 `voice_vlan` 列恒为空，只能读设备原文**。另加**单台单轮 5 个**的投递上限（`skipped_quota`）。
  - **端口名自检（§5.1 / §5.6 第 2 条「端口名自检」）**：`port_name` 与该台 `config_backups` 的块名**都不互认**时 `reason=skipped_port_name_mismatch`，不投递、不连设备；**缺备份就不校验**。登记端口改为**只改 `role` 不改 `port_name`**（真相是 SNMP `ifName`，采集回写）。起因是 2815 的短名报错，但 407 反过来要短名——**「全名」不是标准，块名才是**（全库体检 2469/2469 逐字相等、0 个不一致）。
  - **当前表现（2026-11-19 恢复后）**：策略接口接受 `isolate_vlan` 与目标 VLAN（默认 3500）；
    判定层缺目标跳过 `isolate_vlan_missing`；执行器只对 8 条隔离白名单下发
    `port default vlan`，**任何失败都不降级 `shutdown`**；`block_effect` 用实时 PVID 三态，
    `None` 记一次 `block_effect_unknown`；解除草稿按白名单 `authorized_vlan`。
    历史 `isolate_vlan` 记录若没有 `isolate_vlan_id`，从 `cmd_sent` 解析，**不猜 3500**。
  - **恢复条件（均已达成，保留备查）**：`shutdown` 白名单覆盖 8 种固件并留档；有人重新拍板；
    按 `results.json` 的 8 条入册。**§5.5 / §5.6 第 2 条 / §15.9.2 的设计与留档不删**。
  - **真机闭环已跑通两次（2026-10-21，§5.6.1 末）**：第一次 11 步全过（用的是**合成**的未授权 MAC，差「发现那一步」）；**第二次用真机上真实存在的未授权 MAC（111 / `GE0/0/9` / `24:97:ed:1b:d3:29`）把这一步补上了**——`unauthorized` 由采集算出、`enforce_sent` 由采集轮触发，**采集驱动的闭环已验证**。四种模式的事件类型一级一级变（`no_policy` → `enforce_held` → `enforce_dry_run` → `enforce_sent`），设备断网约 3 分 40 秒后复原、哈希逐字节回基线。
- **已连过真机，但范围有限。** 凭证档案的建库约束、服务层与界面在 `dm8-NetPulse` 上用无头浏览器与真实接口验证过（§15.6、`test/2026-10-12-credential-rebuild/`）。2026-10-12 又对一台真实华为交换机（S5720-52P-LI-AC / V200R010C00SPC600）做了只读验证，报告在 `test/2026-10-12-device-verify/NOTES.md`：SNMPv3 `SHA`+`AES-128` 连通、SSH 打通（paramiko 3.5.1）、MAC / ARP / 接口 / VLAN / LLDP 各表取数成功。**仍未验证的是写入类动作**——`shutdown`、`isolate_vlan`、trunk 追加、配置备份。§15.1 的 SNMP↔CLI 对账**已达成**（`hwdbDynFdbTable` 416 条 vs CLI 418 条，交集 416，VLAN 与端口 ifIndex 各 400/400 吻合），但走的是华为私有表而非 Q-BRIDGE 标准表——**标准表在这批设备上没有可用样本**。`T_snmp` 只有链式 GETNEXT 的 7.4 秒，不是可承诺值（见 §15.1）。结论逐条见 §十五与 §4.3.1。
- ~~§10.2 的 `T = 4s` 只属于 CLI 回退包络，仍是估算。**SNMP 主路径的建议副本数要等 §2.5 的样本量补到每台 20 个成功样本**——口径已定但只测了 3 轮，**现阶段的 2.79 秒是中位数不是 P95**。~~ **这一条已于 2026-10-14 兑现**：A4 把样本量补到全网 77 台 × 20 轮，2.79 秒那个中位数已由逐台 P95 取代（中位 3.75 秒 / 范围 1.84–51.05 秒）。
- **但换来一个更麻烦的问题，替代了原来那个待补项**：不是「样本量不够」，而是**样本量达标这件事本身带着方向明确的偏差**——`walk_column` 的 PySNMP 超时是硬编码 4 秒 / 1 次重试（现已暴露为参数），**慢轮更容易整轮作废，于是有效轮只剩快轮**；慢台又更难凑满 20 轮，于是「满轮样本」筛出来的只有快设备（53 台口径 `ΣT_p95` 只有全量 76 台的 **23.7%**）。所以 §2.5 **暂不产出建议副本数**，详见该节更正框与 §4.3.3 第九条。**→ 2026-10-15 A4′ 已把这条偏差消除并量化**：放宽到 `8/1` 重测后 77/77 台有样本、满轮占比回到 54.2%、作废 108→25 轮，`Load(P=60)` 由下界 17.962 修正为 **19.020**；§2.5 的建议输入已成立，**差的两步是拍板**——**2026-10-16 已拍板并落地**（`walk_column` 默认已改 `8/1`、`COLLECT_TIMEOUT_SEC` 已定 60），不再差实测。
- 原来那句「821 的 17.42 秒**是多数设备的宽上界，不是全网上界**」**这次被实测证实**：20 轮口径下 821 的 P95 是 18.07 秒（与 10-13 的 17.42 秒逐秒吻合），而**全网上界是 2889 的 51.05 秒**（A4；**A4′ 放宽超时后全网上界移到 2880 的 55.67 秒**）。当时按「宁保守不冒进」拒绝把 821 当上界，是对的。向导里的 `T_onboard = 15s` 只用于预填初值（默认档为 8 / 18 / 48），不是 `T_snmp`；**现在实测也说明 15 秒这个预填值对相当一部分设备偏小**（77 台里 **20 台**的 P95 已超过它，A4 时为 76 台里 15 台），预填初值的合理性要连同 `COLLECT_TIMEOUT_SEC` 一起重估。某一台改走 CLI 后，`T_round` 改为该次实测秒数，`K_i` 只加 VTY，重算前 SLA 无效。
- **`S5735S` / `S5735-L48T4S-A1` 走 `cli` 这个结论已作废（2026-10-13）**。§4.3.2 曾记「`cli` 只出现在这两个型号上」，那是因为判据只查 `1.3.6.1.4.1.2011` 一棵子树。**这批是华为智选 FutureMatrix 产品，FDB 表挂在自有企业号 `1.3.6.1.4.1.56813` 下**，加上第二棵后实测走 `snmp_l2mam`（0.4 秒）。**教训：「某型号只能走 CLI」这类结论，先确认判据覆盖了它实现 MIB 的那个企业号**——sysObjectID 与产品线不是一回事。
- **VLAN > 255 的 MAC 条目此前一直被静默丢弃**（2026-10-13 修正）。解码器按 `0..255` 判 VLAN 段，而 VLAN 是 12 位字段（0..4094）。现场 `.26` 实测 424 行里丢 46 行（10.8%），且**丢弃无声无息、与设备真的少报无法区分**。这条与厂商无关，**所有走私有表的设备都受影响**。已修。
- **56813 子树只验证了 FDB 一张表。** ARP、接口、VLAN、LLDP 各通道**仍按 2011 取数**——不能假定它们也在 56813 下。若这批设备的其它通道同样受影响，要**按 §4.3.2 的方法逐个查证**（在对照设备上先跑通脚本），不能顺手改。
- **`switches.snmp_profile_id` 只能绑一档档案，而现场的 v3 账号是互斥的（2026-10-13 实测）。** 现场有两档 SNMP v3 档案（u1/SHA+AES-128、u2/SHA+DES），逐台实测：**每台只认其中一档**——`.26` 只通 u1、`.21` 只通 u2、`.12` 只通 u1，另一档稳定超时 4.5 秒。**所以「一台设备只能绑一档档案」在当前现场是硬约束**，批量登记前要先确认所选档案对这批设备都有效。**这不是 bug，是 v3 账号按设备建立的必然结果**；若要支持「一档不通就换下一档」，需要引入档案回退列表并明确其审计与容量影响，属未做项。
- **`sysDescr` 读不到不等于设备不通。** 排查时曾因**探测脚本统一用了档案 152**而误判三台 S2700「失联」；换用它们真正绑定的档案 349 后 0.2 秒就通，SSH 档案 151 也能登进去读到 MAC。**先用设备自己绑定的档案复测，再谈设备的问题**——这与「先查探针」是同一条纪律。
- **SNMPv3 的两组算法已在生产走通，v2c 与 AES-192/256 仍未验证（2026-10-14）。** 77 台在册设备**全部使用 v3**，绑定上一条那两档档案：u1 / SHA / **AES-128**（74 台）与 u2 / SHA / **DES**（3 台）。**两组都已实际 walk 成功**——即 §7.6.9 的交集里这两格**有实测支撑**，不再是「完全未测」。**⚠ 2026-10-16 订正：本条的「仍未验证的两格」已过期。**
   ① **v2c 对照 2026-10-14 就已完成并通过**，产品代码路径也验过——`test/2026-10-14-a-class-test-plan/a8_compare.json` 的 `verdict` 是「通过」，v3 与 v2c 各 13 MAC、`only_in_v3: []`、`only_in_v2c: []`、`equal: true`、`crossed_mid_walk` 两侧都是 0；且 `a8_v2c_read.py` 的 `_read_one()` 里**v2c 与 v3 走的就是同一套 `_userdata()` + `walk_column()`**，也就是产品自己的路径。耗时 **v3 0.206s / v2c 0.131s**，即 **USM 开销约 1.6 倍**（单表、单轮、`.27` 一台，引用时连 n 一起给）。**所以 `snmp_version` 三个取值全部有真机样本，A8 已闭合。**
   ② **AES-192 / AES-256** 仍未验证，2026-10-14 已定**放弃实测**——要改设备侧 `usm-user` 的 privacy mode，改坏即断采集，而 `.27` 是唯一可写设备。按 §7.6.9.5 保持双候选、不写死 OID 族。
   **为什么会过期**：做 P0 盘点时直接采信了 `test/2026-10-14-gap-list/` 的条目，**没有核对同一次 A8 里「主体已完成」的标注**。**已完成的项被当成待做项**——与同日「`.27` 不发 trap」那条对照，那次的错是**探针的错被当成设备的能力边界**，这次的错是**没回查一手证据**；共同点是结论没落到证据上。② **AES-192 / AES-256**——需改设备侧 `usm-user` 的 privacy mode，改坏即断采集，而 .27 是唯一可写设备，**放弃实测**，按 §7.6.9.5 保持双候选、不写死 OID 族。
- **~~四项 PoC 验收永久接受为「未验证分支」~~ → 现为**三项**（2026-10-14 分类，2026-10-28 收口更正，见 §十五 开头）。**
  **A1** Q-BRIDGE「有行」样本：**75/75 全网表空**，本批固件上不存在，代之以硬约束「阶梯按行数 > 0 推进」（§4.3.1）；
  **~~A2~~** 其他固件的写入行为：原句写「唯一可写设备是 .27，而它的 `isolate-port vlan` 三条命令全报 `Error: Wrong parameter`，
  **固件白名单保持空**（§5.2 方向② 的既定代价，见 D3）」——**这句已被两条后续事实取代，留原文只为记当时的判断**：
  ① **A2 已于 2026-10-17 在第二个固件（`.26` / V200R010C00SPC600）复测 `shutdown` + `undo` 完毕**（§15.9.1，7/9 条逐条复现）；
  ② **白名单不是「保持空」**，2026-10-21 扩到 8 条、2026-10-27 再入册 1 条（`V200R024C00SPC500`，`.27` 换机后实测），
  **2026-10-28 查库实测：`SHUTDOWN_TESTED_FIRMWARES` 现 9 条、覆盖 71/77 台，13 种在册固件里 4 种未入册**
  （`V200R008C00SPC500` 1 台 / `V200R011C10SPC600` 1 台 / `V200R019C00SPC500` 3 台 / `V600R023C00SPC500` 1 台，
  前三种是「up 口全挂真实终端、测不了」、第四种不是 VRP，见 AGENTS.md 那条 ④）。
  **且 `isolate_vlan` 已于 2026-10-21 退场，「隔离命令在这台不存在」不再是任何待办的依据。**
  **⚠ 且 .27 在 2026-10-14 做 Trap 实验时已留下一条不可再撤的 `undo …` 残留行（见本节第一条），继续用它做写入实验会累积残留——后续写入类实验应另找干净设备**；
  **A5** >5000 条 FDB：实测最大 434 行，且已证耗时不由行数决定；**A7** §15.7 ARP VLAN context：需两台 L3 同持一个 MAC，造样本要写配置，非门槛。
  **三项都不阻塞一期，但代码里对应分支要显式标注未测**，不要写得像验过。
- **不得按 FDB 行数外推采集耗时**（2026-10-13 实测）。821（393 行）一轮 17.42 秒，852（410 行）2.79 秒——行数更少反而慢 6.2 倍；406 与 819 同为 S6730，470 行与 39 行只差 1.5 倍。耗时由 agent 的每包响应决定，不由表的大小决定。§15.1 明写要测的「>5000 条 FDB 的设备」，其耗时**不能从现有样本按比例推出来**。
- 阻断没有固定的 5–15 秒承诺。**设备正在采集时本轮跳过、下一轮重新判定，最坏晚一个周期 `P`（默认 90 秒）**（D17，2026-10-29 拍板；原句「等锁，最坏一次 `COLLECT_TIMEOUT_SEC`（60 秒）」与实现不符，已作废——实现不等待，拿不到锁立即 `host_lock_busy`）。依据 §2.4。
- 端口 `role` 需人工标注。首次纳管全部为 `unknown`，即**全部不可阻断**。这是有意的安全默认，意味着"上线即具备自动阻断"不成立，二期已含人工梳理成本。
- **没读到的端口配置不许填默认值（2026-10-19）。** 界面「链路」是 `switch_ports.link_type`，对应华为 `port link-type`。`access_vlan` / `allowed_vlans` 只来自 `display current-configuration` 里实际出现的行。PVID 不是链路类型。2026-10-19 旁路采集曾把 2301 个端口写成默认 access。同日用一次全网只读配置修正：`access` 1273、`trunk` 171、未写明 857。`id=111` 的 `GigabitEthernet0/0/8` 与 `GigabitEthernet0/0/52` 现为 trunk，`access_vlan` 为空。V100R006 的配置正文缩进一格，解析要认前导空格。77 台都有一份 `config_backups`。`native_vlan` **2026-10-20 起可解析**（`port trunk|hybrid pvid vlan N`），见下一条。`role` 仍全部要人工确认。
- **端口链路列 2026-10-20 复核，`native_vlan` 解析已补。** 用最新 `config_backups` 对 77 台重跑 `apply_link_fields`：`access` 1273 → **1374**、`trunk` 171 → **178**、未写明 1025 → **917**；`access_vlan` 1369、`allowed_vlans` 178（与 trunk 同数）。**108 个此前为空的口补成了实值**（101 access + 7 trunk），成因是这批口在 10-19 那次修正之后才入库、之后没再跑过 `apply_link_fields`，**不是解析漏**——`block_for` 对不上任何端口（`ports_unmatched` 全 0）。**剩下的 917 个全部能对上配置段、段里确实没有 `port link-type` 行**（多数段为空，少数只有 `description` 或 `ip address`）：VRP 对默认 access 不打印这一行，所以按「不填默认值」保持 `NULL`，不写回 `access`。`native_vlan` 已能解析 `port trunk|hybrid pvid vlan N`，但**全网 78 份备份里一条都没有**（77 台的 trunk 都用默认 PVID，默认值 VRP 不写进配置），因此该列仍全为 `NULL`，**0% 有值率是可解释的**；这一行文**尚无真机留档**，认不出时仍落 `NULL`、不填 1。`port_config_snapshots.native_vlan` 同步改为取**同一份原文**（原先恒 `NULL`），未配置时仍是 `NULL`。
- `bind_type=port` 绑定外行为为"放行 + 告警"；若客户要求强制绑定，需另立策略项且默认关闭（§5.3）。
- DHCP 指纹仍需三期引入 SPAN 探针，届时架构不再是纯交换机侧（§十三）。
- **L2 接入交换机的 IP 归属依赖 L3 设备反查**（§4.4），若汇聚层未纳管，该部分终端将无 IP 记录。纳管范围应至少覆盖所有有 SVI 的三层设备。
- **上联 trunk 追加 VLAN 尚未经真机验证。** 只覆盖华为，命令语义以 §15.8 为准。未锁定前不能 apply。路径上有非华为交换机则拒绝。本功能不开启 GVRP / MVRP。
- **凭证档案一期只走界面接口，不对外暴露**，因此 §8.1 的 `credential:write` scope 实际未被校验——界面走会话 Token，而 `users.role` 不参与鉴权、`roles` 表尚未灌入。任何一个能登录的人都能建改档案。二期把档案管理放进 §8.3 时必须补上 scope 与二次确认，见 §7.6.8。
- **凭证的连通性未验证。** resolve 只改本地加密快照，不连设备。一期 `SNMP_COLLECT_ENABLED` 关闭，档案填错口令不会有任何报错提示，只会在 §15.1 的真机阶段暴露。轮换顺序必须先改设备再改档案，见 §7.6.4。
- **档案不支持批量导出或导入**。ntopng 有 CSV/JSON 按固定列序导入，本方案一期没有——批量登记几十台时应先建一份档案，再用同一档案逐台登记，本身就不需要导入凭证。**登记这一侧已支持按 IP 范围批量**（§4.3.6，`POST /switches/batch`），但它给的是地址与档案，**不接受文件、也不接受凭证列**：批量登记的口径是「一份档案 + 一段地址」，不是「导一张设备表进来」。
- **批量登记一次最多 128 个地址，且探测不做重试。** IP 展开超限整单拒绝（§4.3.6）。**这个上限是按「每个不通的地址都要等满 SNMP 超时」算的，不是按设备数**——一个 /24 就是 256 个地址，且其中绝大多数本来就没有设备。探测阶段的 `retries=0`：批量场景下一个地址多等几秒换来的是整段的等待时间翻倍，**而重试掩盖掉的东西（瞬时丢包 vs 设备不通）在结果里长得一模一样**，宁可让运维看到「不通」再去单独重试。**★ 2026-10-15 N4 已在真机上量过（E3 落地）**：现场管理网段 `/24` 254 个地址、带 SSH 档案（最坏情形）、`retries=0` 原样——不通地址单台中位 **43.532 秒**（P95 43.772、最大 44.413，≤ `BATCH_PROBE_BUDGET` 60 秒）、真设备中位 0.402 秒、只能走 CLI 的 3 台 16.5–24.3 秒，**205 不通 / 49 可达 / 0 报错**，两批实测墙钟合计 **2310.84 秒（38.5 分钟）**。**上限与重试策略从推算变成实测**，产物与逐台明细 `test/2026-10-15-onboard-batch-timing/`（只读不落库，路径照抄 `batch_register_switches`）。
- **超过 128 个地址由界面自动分段提交，不抬上限。** 前端把范围展开成地址点、切成若干段**串行提交**并累计结果：每段短到不会被掐断，且**中途失败时已完成那几段的结果保留**，不随一次超时全丢。**`SCAN_LIMIT`（后端）与 `BATCH_LIMIT`（前端）必须同值**，由 `test_frontend_batch_limit_matches_the_backend` 绑定，改一处必须改另一处。
- **私有 FDB 表有两棵企业号子树，`mac_source` 的比例分布变了（2026-10-13；2026-10-14 全网确认）。** 现场 `192.127.241.50-.60` 整段是华为智选 FutureMatrix S5735S-L24P4S-A2，原先被误判为「只能走 CLI」，加上 56813 那棵子树后实测 `snmp_l2mam` **0.4–0.7 秒**（原 `cli` 18.4–59 秒）。**2026-10-14 对全网 77 台逐台复测**：可达 75 台里 **53 台私有 MAC 列在 56813、22 台在 2011，0 台两棵都有行**——**互斥性从「两点拟合」升级为 75 台实测通则**，`_any_l2mam_fdb`「两棵都试」的前提得到全网支撑；同时 **56813 那棵占 71%**，说明「华为私有 MIB = 2011」这个直觉在本批设备上是**多数情况的反面**，只写 2011 会漏掉 53/75。**§2.2 的 `K_i` 与 §2.5 的工时必须按新比例重算**——这批设备每台省下一个 SSH 会话。详见 §4.3.2、§4.3.4。
- **分段判据是「时间预算」，不是地址数。** 单个 HTTP 请求挂太久必然被浏览器、代理或 uvicorn 掐断，而那种超时在界面上只是一句同样含糊的「请求失败」。**按地址数分段会漏掉最危险的那一档**——地址数没超限、不分段，却要挂很久。实际取值：`BATCH_SECONDS(45) × BATCH_WORKERS(4) ÷ BATCH_PER_ADDRESS(60) = 3` 个/段，`BATCH_LIMIT` 只作兜底，**无论是否超限都分段**。**一个 11 地址的范围会切成 4 次请求，实测总耗时由「段里有没有不通地址」主导**（2026-10-15 N4，同一批记录推算）：11 个全是真设备 → 4 段合计 **1.053 秒**；11 个都不通 → 4 段合计 **176.276 秒（约 2.9 分钟）**——原写「总耗时约 1 分钟」两头都不对、没有样本支撑，已撤。段墙钟 = 段内最慢那台：全 `/24` **85 段实测中位 43.568 秒、最大 44.413 秒，85 段全部 ≤ 45 秒，最紧余量只有 0.587 秒**。这是「宁可慢也不漏」的直接代价，必须在界面上写清楚。**2026-10-16 拍板选 B：`BATCH_SECONDS` 45 → 60**（`BATCH_CHUNK` 随之 3→4 = 工人数，段墙钟上界 = 单台预算 60 = 段预算，保证在任意网络形态下成立；弃选 A/C/D 的理由见下框）；批量重探路径的同型张力一并按 B 修（`PROBE_BATCH_SECONDS` 45 → 75 = `PROBE_BATCH_PER_SWITCH`）。上面 85 段实测是 45 口径下的样本，引用时注明口径。
- **批量登记的单台探测有总时限（`BATCH_PROBE_BUDGET = 60` 秒），逐级递减传递。** 这个数**从真机实测反推，不拍脑袋**：2026-10-13 现场 8 台实测，`snmp_l2mam` 设备 **0.3–0.6 秒**、`cli` 设备（`192.127.241.50-.60` **整段**都是）**18.4 秒**、不通的设备 **40 秒**。**曾经写成 8 秒是个错误**：当时理由是「snmp_l2mam 占 90% 够快，CLI 那 9.5% 漏掉以后单独补」——那是把**未验证的取舍当成既成事实**，后果是现场那整段 CLI 设备在批量登记时**一台都进不去**，而**同一台单独登记完全正常**。**漏判比慢糟得多**：慢只是等一会儿，漏判会让运维以为那台设备不存在。
- **`probe_fast` 的 `budget` 是相对秒数，必须换算成绝对 deadline。** 本节最隐蔽的一个 bug：把 `60.0` 直接当绝对时间戳传进 `_probe_async_fast`，而 `left()` 是 `deadline - loop.time()`（该机 `loop.time()` 约 1923302），于是 `left()` 恒为约 **-1923242**，**每一级都被 `remaining <= 0` 短路**，CLI 那一级一次都没被调用，函数 0.1 秒返回 `unknown`。**症状是「批量说进不去、单独登记正常」——同一个地址两条路径给出相反的结论。量纲不一致的量不要互相传**，而这类错误能跑、能通、只是结论错，靠读代码看不出来。
- **估算耗时前先确认基准样本像不像真机。** 同一节里栽过两次：`192.0.2.x` 是无路由地址、**秒回 ICMP**，用它量出「单台 1.3 秒」，而真实网段里不通的设备要 **13.5 秒**（三级 SNMP，`retries=0`）；「单台 4 秒」那个直觉数字**只对通的设备成立**。**两次都是基准样本选错，整条估算跟着错。**
- **批量探测不重试（`retries=0`），单台保持 `retries=1`。** PySNMP 的实际等待是 `timeout × (retries+1)`——这是本节最容易被低估的一个放大系数。真机实测不通设备的三级 SNMP 判据：`retries=1` 要 **25.0 秒**，`retries=0` 只要 **13.5 秒**。批量里绝大多数地址本来就没有设备，第二个包换不来任何结论，只是让等待翻倍。**代价**：瞬时丢包会被判成「不可达」，而那台本来也进不了台账。**单台要保留重试**：那里「不可达」是要明确报给运维的结论，重试能挡掉假阴性。
- **★ N4 实测：批量探测的耗时结构（2026-10-15，E3 落地；`test/2026-10-15-onboard-batch-timing/`）。** 口径：现场管理网段 `/24` 共 254 个地址、`BATCH_PROBE_WORKERS=4`、**带 SSH 档案**（最坏情形）、`retries=0` 原样，脚本照抄 `batch_register_switches` 的真路径（`expand_ip_range` → `_switch_probe_credentials` → `probe_fast` → `ThreadPoolExecutor`），**唯一差异是不调 `_batch_result`、不落库**。
  - **不通地址单台中位 43.532 秒**（P95 43.772、最大 44.413，n=205）。构成拆开是两段：**`probe_fast` 四级 SNMP（每级 4 秒上限）≈ 23.6 秒**——与上文「三级 SNMP 13.5 秒」**不是同一条阶梯**（那条是 `probe()` 的三级 4.5 秒口径，本条多一级标准 BRIDGE 兜底，引用时必须带函数名）（对照试跑：同批地址不挂 SSH 档案时中位 **23.586 秒**，n=5）+ **SSH 那一级 ≈ 21 秒**——同网段的空地址不回 ICMP 端口不可达，TCP 连接由操作系统超时收尾。**最大 44.413 ≤ `BATCH_PROBE_BUDGET` 60 秒，预算盖得住。**
  - **真设备快**：SNMP 级可达 46 台中位 **0.402 秒**（0.213–0.754）；**只能走 CLI 的 3 台为 16.53 / 21.324 / 24.343 秒**。CLI 级要十几到二十几秒这一档此前只有被证伪的误标样本（§15.1 记的 18.4 秒是 56813 子树 SNMP 误标成 CLI），**本次是第一批干净的 CLI 级实测**，E4 那组含建链 5.33–18.662 秒（§4.3）与它互相印证。
  - **整段墙钟**：两批实测合计 **2310.84 秒（38.5 分钟）**；按前端口径（3 个/段 × 85 段串行提交）**3207.127 秒（53.5 分钟）**。早先按 8 秒单台预算推的「128 地址约 4.3 分钟」是**旧推算**（`BATCH_PROBE_BUDGET` 现为 60），作废；分段的作用是把**单次请求**压进 45 秒，不是把整批压进几分钟。
  - **★ 快路径的收益在「不通 + 带 SSH 档案」这一档没有兑现。** `_probe_async_fast` 的设计意图是把不通地址从完整判据的 25.7 / 40.3 秒压下来，`services.batch_register_switches` 的注释原写「实测降到 2.5 秒」——**实测是 43.5 秒（带档案）/ 23.6 秒（不带）**：四级 SNMP 每级等满 4 秒，阶梯省不掉多少；带档案时最后落在 SSH 连接超时上，**完整判据的 40.3 秒同样落在这里**，两条路径在这一档几乎同价。**「2.5 秒」在仓库里查不到可复现的样本口径**，最接近本节已两次判为「基准样本选错」的无路由地址形态（秒回 ICMP）。注释已按实测改，并注明样本。
  - **★ 结构性张力（实测暴露）——2026-10-16 已拍板选 B**：`BATCH_PER_ADDRESS(60) > BATCH_SECONDS(45，原值)`。分段公式 `floor(45×4÷60)=3` 隐含「地址在 4 个工人上排队消化」，而 `chunk(3) < workers(4)` 时**三个地址全并行，段墙钟上界 = 单台预算 60 秒 > 45 秒**，公式给的 45 秒保证恰好在算出 `chunk ≤ workers` 时失效。本样本没炸是因为操作系统约 21 秒就收掉 TCP、单台实测最高 44.413（余量 0.587 秒）；换一台客户机/网络形态（ARP/TCP 重传更久）单台可能爬向 60，段就超 45。**候选：A) `BATCH_PER_ADDRESS` 降到 45 与 `BATCH_SECONDS` 对齐；B) `BATCH_SECONDS` 提到 60；C) 段内并发压到让公式重新成立；D) 给批量路径的 SSH 连接超时封顶（完整判据固定 15 秒先收掉、快路径却把剩余预算约 36 秒下传，两组实测差值分解为 21 秒 vs 14.6 秒——**由差值反推、非直接测量**，封顶到 15 秒可把不通地址压到约 38.6 秒，但要补一次分段计时确认不伤那 3 台 CLI 级设备的连接）。三个或四个都只是记账方式与等待策略不同、不改探测判据本身。**
    - **拍板选 B，理由**：B 是唯一让「段墙钟 ≤ `BATCH_SECONDS`」在**任意**网络形态下都成立的单常数改法——`chunk = floor(60×4÷60) = 4 = workers`，段墙钟上界 = 单台预算 60 = 段预算，不再依赖「操作系统 21 秒收 TCP」这个样本性事实。
    - **弃选记录**：**A** 会让前端假设（45）低于后端实际预算（60），保证照样破，且实测最坏 44.413 距 45 只剩 0.587 秒——任何抖动即超；**C** 在单台预算 60 > 45 的前提下，无论怎么排并发都给不出 45 保证（单台一台就超）；**D** 的 38.6 秒是差值反推非直接测量，且要真机复测确认不伤 3 台 CLI 级设备的连接——**窗口已关闭，无法补测**，留作将来重开连接后的可选项。
    - **同型张力一并修**：批量重探路径 `PROBE_BATCH_PER_SWITCH(75) > PROBE_BATCH_SECONDS(45，原值)`（`chunk=2 < workers=4`，同款失效），按 B 同原则把 `PROBE_BATCH_SECONDS` 提到 **75**，`chunk = 4 = workers`。
    - **落地**：`app.js` 两个常数已改，界面「预计每段 X 秒内返回」由常量驱动、随之变为 60/75；85 段实测样本是 45 口径采的，引用时注明。
- **批量探测保留 CLI 那一级，不许「顺手优化」掉。** **（2026-10-14 更正事实，结论不变）** 原理由「`192.127.241.50-.60` 整段、320、362 都是只有走 `display mac-address` 才读得到 FDB 的设备」**已证伪**——那批设备是**私有表在 56813 子树而当时只测了 2011**，见 §4.3.1 的更正框。**仍然成立的理由**是：`mac_source = 'unknown'` 的设备、SNMP 多轮超时的设备（2026-10-14 实测 822、2797 两轮 GET 均超时）、以及私有与标准表都读不到的设备，**只有 CLI 能让它们纳管**；而实测去掉这一级**并不更快**——**只有损失没有收益**。「批量里反正多数设备走不到第 3 级，省掉还能更快」仍是错误理由，`test_batch_keeps_the_cli_tier` 盯着这件事。
- **CLI 那一级的两个等待都要有界。** `conn_timeout` 曾写成 `max(2, int(remaining))`，那个下限 2 会让它在预算只剩 1 秒时**突破总时限**（批量 128 台时每台都被偷走 2 秒）；`send_command(read_timeout=40)` 曾是写死的，一台**连接得上但命令迟迟不回**的设备能靠它吃掉大半预算。现在两者都按剩余预算收。
- **后端的 400 响应要带足定位信息，前端必须把 `data` 用上。** 已知踩过：`explain(code)` 只收错误码，超限时后端回的 `{count, limit}` 被丢弃，界面上只剩「请求失败」——**用户不知道自己填的 256 个地址卡在哪**。凡是后端在 `data` 里带了定位信息的错误码，文案层都要念出来。
- **登记会连设备，因此登记不是「纯写入」。** §4.3.6 定了登记的前提是凭证进得去，代价是 `POST /switches` 从「瞬间返回」变成「几秒到几十秒」（CLI 那 9.5% 的设备要开 SSH，见 §4.3.1 实测）。**这一条改的是一期最早那个接口的行为**，前端与任何直接调它的脚本都要能接受长请求。`SNMP_PROBE_ENABLED=0` 可以退回写入式登记。
- **AES-192 / AES-256 没有标准 OID**（§7.6.9.5）。`snmpPrivProtocols` 在 IANA 注册下只到 `.2.4`（AES-128），RFC 7860 定义的是 **auth** 一侧的 SHA-2、不是 priv。这两档只能试企业号（Blumenthal）那一族，华为 VRP 实际用哪一族要 §15.1 实测。PySNMP 7.1.30 四个常量都在，切换不改依赖，但在实测前这两档不能算已验证，界面上也不标「推荐」。
- **固件升级后不会自动重探 `mac_source`**（§4.3.1）。现有重探触发只有「值为 `unknown`」「人工点按钮」「SSH 档案重新 resolve」三条。一台 V200R010 升级到支持 SNMP FDB 的固件后，结论不会自己翻转，仍会走 CLI，直到人工重探。**比对基线已经具备**——`switches.firmware_version` 自 2026-10-14 起随探测落库（§7.3、§5.2 第 6 条），版本串就在库里；**但「版本一变就自动重探」这个动作本身仍未实现**，属待补项。
- **`display mac-address statistics` 在 V200R010 上不存在**（返回 `Wrong parameter found`）。需要 MAC 总数时只能解析 `display mac-address` 的完整输出，不能依赖这条统计命令。
- **真实设备的端口描述带员工姓名**（§十六）。`ifAlias` 实测 10 条非空、7 条在 up 口上，内容按原样落盘不脱敏（用途就是运维查归属）。另：`ifIndex 52` 对应 `GigabitEthernet0/0/48`——**ifIndex 与端口号不是一回事**，不要用 ifIndex 去推端口号。
- **别拿一次截断的读取给设备定性。** 曾据一次被截断的 `display mac-address` 读取，把这台设备判成「纯二层过路、所有 MAC 都在 GE0/0/52」。实际是 **416 条**，跨 9 个 VLAN、4 个端口（`GE0/0/52` 409、`GE0/0/48` 5、`GE0/0/6` 与 `GE0/0/12` 各 1），其中 VLAN 241 就有 16 条——它是个正常的带 SVI 网关的接入交换机。**截断的读取会造出「设备很简单」的错误印象，进而推出「这台不受影响」的错误结论。** 取数脚本必须报告读到的行数，夹具必须与人工核对过。
- **PySNMP 支持的算法多于华为支持的**（§7.6.9.3）。PySNMP 有 RFC 7630/7860 的 SHA-2 系列，华为 VRP 的 `authentication-mode` 只有 `md5` 与 `sha`，因此界面上不提供 SHA-2。将来接其他厂商时要重新评估这个交集，不能直接把华为的枚举复制过去。
- **`003_credentials.sql` 已在旧库形态上验证通过（2026-10-15），但前提是先改掉一处硬语法错误。** 达梦拒绝在 `ADD COLUMN` 里同时建立引用约束（`[CODE:-2751] 增加列时不允许同时建立引用约束`），必须拆成 `ADD COLUMN` + `ADD CONSTRAINT … FOREIGN KEY … ON DELETE RESTRICT` 两句；脚本与 `backend/tests/test_dm.py::MigrationScriptTests` 已按此固定。**这一项之所以拖到现在，是因为开发库走重建空库、不需要这个脚本——没有受害者就不会有人踩到**；真要升级的第一个旧库用户才是受害者。开发库 `dm8-NetPulse` 走的是**重建空库**（`DROP ... CASCADE` 后重跑 `001_schema.sql`），因此不需要这个脚本。`004_mac_source.sql` 已在开发库上执行并核查通过（加 2 列 + CHECK 约束），`005_mac_source_l2mam.sql` 同样已执行（放宽 CHECK 到四个取值，含 `snmp_l2mam`），但这两者都只在**已含 `credential_profiles` 的库**上有效——先跑 003 还是先重建 001，取决于旧库处于哪一版，两条路不要混着走。旧库用户要自己确认这一步（§15.6）。
- **改完后端要确认监听进程是新起的那个。** 本次界面实测曾打在一个上一轮会话遗留的旧进程上，`POST /credential-profiles` 返回 405，排查方向一度指向前端。改完后端后若发现行为没变，先看 8080 端口的持有进程和启动时间。

---

## 十九、 V6 相对 V5 的关键取舍

下列取舍在 V7 中仍然有效。第 1 条的默认分项已由 §2.2 改成 SNMP 主路径；全网 CLI 回退时仍用这里的公式。

1. **会话数 K 按分项相加**：CLI 回退包络是 `K(P) = 1 + P/1800 + P/3600`。CLI 命令合并进同一次 SSH，用实测 `T` 重算，不把 K 翻倍。
2. **通道三按设备类型分层**：L2 没有 ARP。多台 L3 命中时先选接入 VLAN 的网关。`ip_source` 写在 `device_ledger`。
3. **离线只在本轮成功结果上结算**，并且只处理 `current_switch_id` 落在本轮成功交换机上的行。阈值是 `ceil(MAC 老化 / P) + 1`，不是固定 3 轮。采集失败由 `last_collect_time` 超过 `2 × P` 单独告警。
4. **预检仍是两条**：本机 VLAN 表里要有该 VLAN。需要跨交换机时，最短上联要已放行；本机以外都没有该 VLAN 时，第 2 条为 `pass`。1 小时过期。trunk 与 voice VLAN 口不做 `isolate_vlan`。远端终点是 VLAN 表，不是 `switch_svis`。细则在 §5.5。
5. **幂等键是 `(client_id, idem_key)`**。`client_id` 来自 Token。插入成功者执行；进行中的冲突返回 `409`。
6. **这台开发库改不了 `LENGTH_IN_CHAR`**。能出现汉字的 `VARCHAR` 按 UTF-8 乘 3，见 §17.2。以后若实例能按字符计长，再把列宽改回字符容量。
7. **审计留存 DDL**：外键先删后建；`is_active` 只添加一次；不提供交换机的物理删除。
8. **阻断晚于本轮结算**：先合并 MAC、判漂移和级联，再投递 `enforce`。Trap 不推迟周期轮询，也不给缺席 MAC 加轮次。

---

## 二十、 V7 相对 V6 的关键取舍

1. **MAC、ARP、LLDP 的默认采集改为 PySNMP**，叶名对照 `SNMP::Info`。MAC 与 ARP 的 CLI 只在标准表为空或 walk 失败时使用。LLDP 第一版不走 CLI。
2. **SSH 的默认 K 改为 `P/3600`**（只剩配置备份）。撤销「每台每轮为 MAC 记一次 SSH、为 LLDP 记 `P/1800`」。工人净空是 `S = Σ(T_round,i) / W`，`T_round` 是该设备这一轮的墙钟秒数。撤销把 `W ≥ Σ(T_i×K_i)/P` 用于 SNMP 主路径。§2.3 的 2 / 5 / 14 只属于 CLI 回退包络，包络内 `T_round = T × K(P)`。
3. **`shutdown` 优先写 `ifAdminStatus`**。`isolate_vlan` 仍走 Netmiko，命令对照 PacketFence `_setVlan` 的效果后自行重写。
4. **不引入第二套协议栈或代理**。不把 PacketFence、FreeNAC 的源码放进仓库。FreeNAC 不作为参考实现。
5. **一轮收口用 beat 的 barrier 任务**，不用会在子任务失败时跳过回调的 Celery `chord`。它等到本轮华为设备进入成功、失败、丢弃、超时或不可达。上一轮未结束时不投下一轮。
6. **华为 VRP 的 CLI 回退解析器定为 ntc-templates**，模板 `huawei_vrp_display_mac-address`。SNMP 仍是主路径。第一版没有第二种交换机。海康不使用该库。
7. **轻量运维的第一项是上联 trunk 追加一个 VLAN**（§二十一）。与阻断分开，先 dry-run。只改通向「已有该 VLAN 的 SVI」的最短上联。回到已经离开的交换机的边不延伸；没有简单路径，或跳数大于 8，才整单拒绝。隔离预检不复用这条 SVI 终点，见 §5.5。apply 用 `op_state` 从 `planned` 到 `applying` 的条件更新互斥。不把它写成 GVRP/MVRP，也不调用 `save_config()`。
8. **开发库改为达梦 DM8。** 撤销「先用 PostgreSQL、四期再适配达梦」。ORM 仍用标准类型。建表语句直接按 §十七 写成达梦语法。以后换库只改 SQL。
9. **采集副本数可人工配置。** 向导按台数和 `T_onboard = 15s` 预填初值；§2.3 默认周期下 20 / 50 / 200 台为 8 / 18 / 48。运行满样本后按各台 P95 工时给建议值，确认后才写入 `COLLECT_REPLICAS`。样本未到之前，轮次超过 `P` 或采集队列积压就提示。应用不自己启停容器。周期采集的工时不再乘 `K_ssh` 或 `K_cli`。
10. **第一版只适配华为 VRP。** 思科、H3C、锐捷、中兴只保留 TODO，不写命令，也不纳管。原因：先把一条厂商路径做成可核对的样本，避免多套未验证命令同时进入实现。

---

## 二十一、 轻量运维：上联 trunk 追加一个 VLAN

操作者在接入交换机的一条 trunk 上要放行一个新 VLAN 时，沿 LLDP 上联，把**同一个 VLAN** 追加到路径上每一跳对应的 trunk。这是按需的 SSH，不是周期采集，不进入 `K_ssh`，也不改变 §2.2 和 §2.3。

它不判断终端该不该进网，不写 `block_records`，也不由 `enforce` 任务触发。预检发现上联没放行时仍然只降级为 `alert`（§5.5），不能调用本节。

### 21.1 不做的事

- 不开启 GVRP、MVRP 或 VTP。这些协议会在基础链路上扩散 VLAN；隔离 VLAN 一旦登记过宽，二层范围会变大。产品不下发打开它们的命令。
- 不创建 VLAN，不删除 VLAN，不改 native VLAN、access VLAN、`link_type` 或 `role`。一次只追加一个 VLAN。
- 不把放行列表替换成「只剩这一个 VLAN」。华为部分 VRP 上，`port trunk allow-pass vlan <id>` 会覆盖整表。本节不把这串文字当成追加命令。§15.8 确认是追加语义时，才允许只提交这一个 VLAN；确认是替换语义时，提交的集合必须等于「本次读到的集合 ∪ {新 VLAN}」。确认不了的固件不得 apply。
- 第一版每一跳都必须是已纳管的华为。路径上出现其他品牌或未纳管设备，dry-run 标出该跳，apply 整单拒绝。不为这些品牌编写命令。
- 海康摄像头不是交换机，不登录，不解析。
- 不调用 Netmiko `save_config()`。准入路径仍然禁止 `write memory` / `save`。

### 21.2 谁来调用

人机界面和外部接口走同一套服务。外部路径：

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/v1/external/ops/trunk-vlan:dry-run` | 只读走查，写出计划 |
| POST | `/api/v1/external/ops/trunk-vlan:apply` | 按同一票据执行计划 |

两支都要求 scope `ops:trunk-vlan`。`operator` 与 `client_id` 取自 Token，不取自请求体。幂等键是 body 里的 `ticket_id`。指纹是起点 `switch_id`、起点 `port_ifindex`、`vlan_id`。换 VLAN 或换起点视为另一张票据，返回 `409`。

`vlan_id` 只接受 1–4094。起点必须是已纳管、`is_active = true` 的交换机上的端口，并用 `port_ifindex` 定位。

票据状态写在 `api_idempotency.op_state`：`planned` → `applying` → `applied` 或 `failed`。也可以停在 `refused`（路径不完整或命令未锁定）。同一 `(client_id, ticket_id)` 只有一行。不靠第二条 `INSERT` 区分 dry-run 和 apply。规则：

1. 第一次必须是 dry-run。没有这一行时直接 apply 返回 `409`，不为 apply 再插一行。
2. dry-run 插入一行。`response_body` 仍为空时再次调用返回 `409`。
3. 走查结束把 `op_state` 写成 `planned`，并把计划与 `dry_run_digest` 写入 `response_body`。`op_state = planned` 且还没有任何跳被写入时，同一指纹可以再跑 dry-run，覆盖计划和摘要。
4. apply 的 body 必须带 `confirm: true` 和上一次 dry-run 的 `dry_run_digest`。缺 `confirm` 返回 `400`。指纹或摘要与该行不一致时返回 `409`，`op_state` 保持 `planned`，不写设备。
5. apply 的互斥是一条条件更新：`op_state` 从 `planned` 改为 `applying`，并且指纹与 `dry_run_digest` 都匹配。影响行数是 1 的一方才写设备，并持有 §8.2 第 7 条的 Redis 锁。锁还在时，另一支 apply 返回 `409`，响应带 `op_state`，不得再写。
6. 抢到 `applying` 的一方按 §21.3 重走一遍。现场摘要与票据不一致、且尚未写入任何跳：把 `op_state` 改回 `planned`，返回 `409`。锁过期且还没有任何跳写入，同样改回 `planned`。已经有跳写入时改为 `failed`，返回已记录的部分结果，不自动撤回。「已经写入」指 `response_body` 里已经有该跳的提交结果，见 §21.4。`applied`、`failed`、`refused` 的重放只返回记录下来的结果。

计划和结果放在已有的 `api_idempotency.response_body` 与 `audit_logs.detail`（`action` 取 `trunk_vlan_dry_run` 或 `trunk_vlan_apply`）。不新增表（§7.2 的第 26 张是凭证档案，与本功能无关）。`op_state` 必须是列，不能只放在 JSON 里，否则条件更新无法作为互斥。

### 21.3 路径怎么走

任务名 `trunk_vlan_append`，进 `ops` 队列，由只消费 `ops` 的那个进程执行。不新增容器。

终点是 `switch_svis` 里已经有目标 `vlan_id` 的交换机。路径只保留落在「从起点交换机到这样一台交换机的最短路径」上的 LLDP 上联。两条上联都在某条最短路径上时，两条都保留。不在这些路径上的旁路上联不改。已经拥有该 VLAN 的交换机是终点，不再向更远处扩散。

LLDP 的周期是 §2.2 的 30 分钟。新鲜度只看这条路径要用的边。起点交换机自己的 `switch_svis` 已有该 VLAN 时，计划只有点名的那一跳，不因为其他邻居过期而拒绝。这一跳的放行集合按 §21.4 当场读取。

0 行是空结果。同一事务提交前，其他会话仍看见上一份完整结果。SVI 为 0 只说明这台没有三层网关，接入交换机可以留在路径上。

本轮 LLDP 任务尚未进入成功、失败、丢弃、超时、不可达：60 分钟内有上一轮成功结果就用上一轮，否则返回 `409`，不把票据写成 `refused`。本轮已经成功：用本轮，包括 0 行邻居。本轮是失败、丢弃、超时或不可达：60 分钟内有上一轮就用上一轮，否则 `refused`。

1. 起点端口必须 `role = uplink`、`link_type = trunk`、`oper_status = up`。否则整单 `refused`。`user` / `unknown` / `phone` / `ap` / `trusted` / `management` / `downlink` 以及 access、hybrid 都不改。起点交换机自己的 `switch_svis` 已有该 VLAN 时，不再向更远处扩散。点名的端口尚未放行，计划里只保留这一跳；已经放行则这一跳为 `noop`。起点还没有该 VLAN 时，点名的端口还必须落在一条最短路径上，否则整单拒绝。
2. 用 §十二 的 LLDP 建图。对端不在资产里、对端端口对不上 `port_ifindex`、链路是孤儿或低置信度、或者 `collected_at` 早于 60 分钟，这条边不能用。采用哪一轮邻居，按本节上面的新鲜度规则。本轮尚未终态且没有 60 分钟内的上一轮时返回 `409`，不写 `refused`。因此找不到任何到达终点的简单路径时，apply 才 `refused`。起点自己已有该 VLAN 时，不要求再找到更远的终点。
3. 起点还没有该 VLAN 时，在可用边上做最短路径。会把已经离开的交换机再连回去的边不拿来延伸。没有任何简单路径到达终点时，整单拒绝。
4. 这条最短路径的跳数大于 `TRUNK_VLAN_MAX_HOPS = 8` 时，整单拒绝。跳数从起点端口算起。起点自己已有该 VLAN 时，计划只有点名的那一跳，不按 8 跳去找更远的终点。
5. 同一端口落在多条最短路径上时只处理一次。

路径不完整、命令未锁定，或出现不允许改的端口时，dry-run 仍返回已经认出的跳和原因，apply 整单拒绝。不把「已知的前半段」先推上去。不开启 GVRP 或 MVRP。

`dry_run_digest` 是规范化 JSON 的 SHA-256，十六进制小写。每一跳包含 `switch_id`、`port_ifindex`、排序后的现行 VLAN 集合、动作（`append` 或 `noop`）、对端 `switch_id` 与 `port_ifindex`（结束则为空），以及不完整的原因。VLAN 集合来自这一次会话读到的运行配置，不来自 `switch_ports.allowed_vlans`。

### 21.4 怎么改设备

执行顺序是从接入侧到远端，一跳一跳来。每一跳单独占用该交换机的 per-host 锁。续租按 §2.4，放在独立定时任务上，间隔 10 秒，`LOCK_TTL` 仍是 `COLLECT_TIMEOUT_SEC + 15`。续租失败则停止写设备。超时先关 SSH 再解锁。不把多台的锁一起握住。每一跳读回结束后，马上把该跳结果写入 `response_body`，再处理下一跳。正文里还没有该跳的提交结果时，恢复先读设备：集合里已经有目标 VLAN，则这一跳记 `noop`，不再写，也不保存；集合对不上计划里的旧集合，也对不上「计划里的旧集合并上这个 VLAN」，则记 `failed`，不自动撤回。

这一跳的会话里：

1. 先读现行放行集合。已经包含目标 VLAN 则记 `noop`，不写、不保存。
2. 按 §15.8 锁定的语义提交「只增加这一个 VLAN」的变更。禁止发出效果等于「放行集合 = {新 VLAN}」的命令。
3. 再读一次。成功的判据是新集合等于旧集合并上这个 VLAN，不能多，也不能少。
4. 读回不一致：这一跳记失败，不保存，后面的跳不再碰。
5. 读回一致并且集合确实变了：才允许保存这一跳的启动配置，使重启后还在。保存命令和确认提示只用 §15.8 记下来的交互，不用 `save_config()`。华为样本未通过前不发送 `save`。
6. 保存失败：停止后续跳。审计写明这一跳的运行配置已改、启动配置未保存。不自动撤回已经成功的跳。撤回同样是在改 trunk。

**会话用的 SSH 口令来自 `switches.ssh_password_encrypted` 的解析快照**，即绑定在该交换机上的 SSH 档案（§7.6.3），不是每次现读档案表。路径上某一跳没有绑定 SSH 档案（或快照为空）时，该跳记失败并停止，不回退到"随便试一个档案"。

成功写入的交换机，把该交换机全部端口的 `precheck_status` 置为 `unknown` 并清空 `precheck_time`。上联放行刚被改过，旧的 `pass` 不能继续用于 `isolate_vlan`（§5.5）。不在这里回写 `native_vlan` 或 `allowed_vlans`。下一轮采集才更新这两列。

锁被运维占用时，该交换机的周期采集会等到锁释放。若因此错过本轮，按 §4.5 视作这台采集失败：`miss_rounds` 不增不减。

```mermaid
sequenceDiagram
    participant OP as 操作者
    participant API
    participant Q as ops队列
    participant SW as 交换机
    OP->>API: dry-run，ticket_id 与起点、VLAN
    API->>Q: 只读走查
    Q->>SW: 持 per-host 锁，读放行集合
    Q-->>API: 路径与 dry_run_digest
    API-->>OP: planned
    OP->>API: apply，同一 ticket_id 与 digest
    API->>Q: 从接入侧逐跳追加
    Q->>SW: 写入并读回，一致后才保存这一跳
    Q-->>API: applied 或停在失败跳
```

### 21.5 与准入的边界

`shutdown` 和 `isolate_vlan` 仍不保存配置。本节的保存不能被阻断任务复用。`ops` 任务不得调用阻断，阻断任务不得调用本节。

交付放在三期，因为路径依赖 LLDP。二期阻断不包含这项功能。apply 还要等 §15.8 通过。

### 21.6 Trap destination 批量下发

设备侧要让交换机把 linkUp/linkDown 发到 NetPulse，就得配三样东西：**启用通知**、**指定目的地址**、**接收端有对应凭据**。前两样在交换机上，第三样在 NetPulse 自己身上——**三样缺一不可，而 §3.2 只讲接收、§4.2 只讲判定语义，本节是唯一的落点。**

**这一节是自写的**，§1.6 末尾已记录查证依据：§1.6 表内十二个项目没有一个有下发实现。

#### 21.6.1 为什么第一期不做，现在做

第一期是只读骨架（`AGENTS.md` 开头的边界含"不做 Trap"），本节落在 `ops` 路径上，随 §二十一 一起进三期。**它始终是加速器，不是判定依据**——与 §4.5 的关系不变：Trap 不给缺席 MAC 加 `miss_rounds`，不推迟周期轮询，§3.3 第 2 条那 60 秒下限照旧（2026-11-19 P4 只对**未释放隔离口**豁免，见 §3.3）。

#### 21.6.2 本期定 TRAP，INFORM 推迟（2026-11-06 用户拍板；下方 10-14/10-16 选型记录保留为历史）

> **★ 2026-11-06 19:45 用户拍板：本期指令包用 `trap`，`inform` 推迟到后续阶段再看。**
>
> **依据不是「trap 更好」，而是「trap 已被端到端证明、`inform` 在正确状态下从未测过」**：
> - trap 臂已于 2026-11-06 16:55 在 `.27` 上完成真实插拔验收：`trap_events` id=4
>   `link_down`（16:55:46）、id=5 `link_up`（16:56:00），`ifIndex=8`、`engine_id` 与设备
>   `local-engineid` 一致、`sys_uptime_ticks` 递增（`test/2026-11-06-trap-arms/NOTES.md` §9.6）。
> - `inform` 在 11-05 的 A/B **没有判别力**：两臂都跑在缺 `notify-view` 的配置代上
>   （§15.10.1.4 撤销框）。修好 `notify-view` 之后**从未重测** ⇒ 它是「未测」，**不是「不通」**。
>   **不许用「trap 通」推出「inform 差」**，也不许引用 §21.6.8 的 0 包当反证——那轮的 0 包
>   后来定因为 firewalld 未放行 `4162/udp`（§21.6.9），与 PDU 类型无关。
>
> **已知并接受的代价**：
> 1. **`switches.snmp_engine_id` 成为 trap 路线的硬前置**（§21.6.5 步骤 3），而全库只有
>    **1/77** 有值 ⇒ 批量下发前必须回填 76 台；设备重建后 EID 会变，还要一条刷新路径。
> 2. **trap 无重传**：11-06 那 9 条的 `msgID` 为 `81,84,86,87,88,89,90,92,93`，
>    **缺 82/83/85/91**（原因未分离）⇒ 不能假设每次端口翻转都收到一条；
>    **判定仍以轮询为准，trap 只是加速器**（§4.5）。
>
> **推迟 inform 不等于它没有独立价值**：它的重传（`resend-times 3, timeout 15s`）仍是 trap 没有的。
> 但下面的 10-16 更正已写明 **inform 也不一定省得掉 engineID**（设备 `u1` 绑了自己的 EID），
> 所以推迟它**不会额外增加** engineID 负担。将来重测时只需回答两件事：它能否收到链路事件、重传是否值得。
>
> **代码约束**：`backend/netpulse/trap_usm.py` 的**双注册保留**（按「两种都能收」实现，删掉会让
> 将来的 inform 路线退回单注册静默失败）；本期 `config_pack` **只注册 `trap` 一个形态**，
> 但接口保留 `form` 参数，加回 inform 时只加一个包、不改骨架。

**协议版本仍定 `v3`、`securityLevel = privacy`**（全网 77 台在册设备全是 `v3`，且现场两台实测 `SNMPv2c:disable`，**v2c 根本没有可选**）。

**以下 10-14/10-16 的选型记录保留为历史；路线已由上面的 11-06 拍板改回 TRAP。**
按 2026-10-14 在 `.27`（V200R022C00SPC500）上的实测，当时的定案是从 TRAP 改为 INFORM。实测原话：

```
[test] snmp-agent target-host ?
  inform  Specify the target to be inform host
  trap    Set the parameters of SNMP trap/notification

[test] snmp-agent target-host inform ?
  address  Specify the transport addresses to be used in the generation of SNMP messages
```

#### 为什么当年选 INFORM 而不是 TRAP（历史记录，路线已被 2026-11-06 拍板推翻）

**⚠ 本节初版（2026-10-14）的三条理由里，前两条已作废**，原因见下面的更正框与 §15.10.1.3。
**保留至今、且不依赖任何未验证行为的那一条是「INFORM 有应答」**——
它才是本节选型的**真正核心理由**。

| 维度 | TRAP 路线（2026-11-06 起为现行路线） | INFORM 路线（2026-10-16 定案；已被 11-06 拍板推翻） |
|---|---|---|
| **丢包可发现**（**选型的主要理由**） | fire-and-forget，**发出去就没了**，对端收没收到**不可知** | 属 `rfc3411.CONFIRMED_CLASS_PDUs`，**要求应答**；对端没应答会重传，**丢包可发现** |
| 接收端凭据 | 每台一条 usmUser | **每台两条**（本地 engineID + 该台自己的 engineID，见下） |
| `switches.snmp_engine_id` | 必需 | **同样必需**（初版写"不需要"，**已作废**） |
| 设备重建后 | engineID 变 → 接收端要跟着重配 | **同样要重配**（初版写"无此问题"，**已作废**） |

> **⚠⚠ 2026-10-16 更正：初版「换成 INFORM 之后三个包袱同时消失」整段作废。**
>
> 初版的依据是 net-snmp 官方 wiki 那条「INFORM 的权威引擎是接收方、`createUser` 不需要 `-e`」，
> 以及 2026-10-14 的**本地回环**实测（F 用例「接收端不传 `securityEngineId` 也能收到」）。
> **但 2026-10-16 在 `.27`（V200R022C00SPC500）上实测到：它的 `u1` 绑定了 engineID
> `8000DDED033CC786D87450`，且正好等于该设备自己的 `local-engineid`**（§15.10.1.3）。
>
> **回环里收发两端由同一个 PySNMP 栈建**，engineID 怎么配都对得上；
> **真机上「发送端是华为自己的栈」才是那个从未被验证的变量。**
> 因此「一条 usmUser 收全网」这个前提**在真机上可能不成立**，
> **而「设备重建不用重配」是它的推论，一并作废。**
>
> **⚠ 按纪律写成待验：不得写成已推翻，也不得写成已验证。**

**★ 但本节不再等这个验证，改为按「两种都能收」实现（2026-10-16 拍板）**

理由是**正确性与优化要分开**：

- **正确性**（能不能收下这条通知）**不应该靠赌设备行为**，而应该靠兼容实现保证；
- 真机验证剩下的价值只有「**能不能省掉那 77 条 usmUser**」——**那是优化，不是正确性**。

所以接收端**为每个 `securityName` 注册两条 usmUser**：
**① 本地 engineID 一条**（设备若真按 RFC 3414 用接收方 engineID，收这条）+
**② 该台设备自己的 engineID 一条**（设备若用 usm-user 里绑定的那个，收这条）。
**无论设备 INFORM 里 `msgAuthoritativeEngineID` 是哪一个，都解得开。**

**技术上已证实可行**（读锁定版 `pysnmp==7.1.30` 源码 + 实测，不是推断）：

| 事实 | 出处 |
|---|---|
| `usmUserEntry` 的索引是 `usmUserEntry.getInstIdFromIndices(securityEngineId, securityName)`——**含 engineID** | `pysnmp/entity/config.py::__cook_v3_user_info` |
| 同名用户 + 不同 engineID = **不同索引**，实测 `(15,128,0,79,…)` vs `(11,128,0,221,…)` | 同上，实测 |
| `add_v3_user` 的 `destroy` **只针对本条 `tblIdx1`**，不会删掉另一 engineID 的行 | 同上，源码 |
| 两份本地化密钥**必然不同**（`localize_key(masterKey, securityEngineId)` 依赖 engineID） | RFC 3414 A.2，**算术必然** |

> **别把这条"简化"回去**：`backend/tests/test_trap_usm.py` 守着两件事——
> ① 同名 + 不同 engineID 在 `usmUserEntry` 里**落在两行**（索引含 engineID）；
> ② **两个 engineID 算出的本地化密钥确实不同**。
> **只注册一条是最容易犯、且不报错的写法**：少一条不会抛异常，
> 只是那台设备**静默收不到**（§7.6.9 的同一条纪律）。

**★ 2026-11-06 复核：接收端不需要任何 timeline 预热或保活——同日 12:20 那条结论已被真机原包推翻。**
证据在 `test/2026-11-05-trap-retest/NOTES.md` §6.4.2：把 `.27` 的 **9 个真机 trap 原字节**
重放给一个**全新启动、未做任何预热**的 listener（双注册 + 库里真机凭据）：

| 条件 | 结果 |
|---|---|
| 双注册、**不预热** | **9/9 收下**，六个 `usmStats*` 全 0，varbind 与离线解密逐字一致 |
| **只**注册本地 engineID | **0 条**，`usmStatsUnknownUserNames` **逐个递增到 9** |

- **12:20 那版读漏了一层**：`processIncomingMsg` 的 **3.2.6「synchronize time with authed peer」在 3.2.7 之前**，
  只要 `securityLevel in (1, 2, 3)`（对任何合法 v3 报文恒真）就**无条件**用报文自带的 `boots/time`
  写入 `__timeline`。⇒ 3.2.7 那个 `raise ProtocolError("Peer SNMP engine info missing")` 对合法报文
  **不可达**；`__expire_timeline_info` 的 300 秒过期也**无害**（下一条报文会重新写入）。
- ⇒ **不做预热、不做保活**。省掉一个常驻定时任务与 0.32 请求/秒；**也不许以后再加回来**——
  `backend/tests/test_trap_receive_path.py` 钉住「没有任何前置状态也能收下第一条」。
- **承重的是「按设备 engineID 注册的那一条」**，而它的失败形状**可诊断**（有计数器），
  不再是「静默收不到」那种不可观测的形状：同一批 9 包在单注册下 0 条 + `UnknownUserNames=9`。
- **engineID 变更后的刷新路径仍必须有**（`.27` 实测从 `…D87450` 变成 `…DE2240`）：
  `usmUser` 按库里 `snmp_engine_id` 建，**时间窗能自愈、密钥本地化不能**——列一过期那条就废。
  刷新路径见 §7.6.9.7 与 §21.6.5 步骤 3。
- **INFORM / TRAP 的差别与本条无关**：权威引擎是谁只决定 `msgAuthoritativeEngineId` 的取值，
  两种取值都走同一条「非权威 ⇒ 查 timeline ⇒ 3.2.6 已写入」的路径。
  B1.6 仍要打一条日志确认 INFORM 臂的 `msgAuthoritativeEngineID`——**那是为了解释现场，不是为了预热**。

**台架 11-06 的「0 条」至此仍无定因**，但已排除两类（USM 凭据、timeline）；
候选缩到**进程 / 端口 / 窗口**（监听没在跑、NAT 落点、`--seconds` 已退出）。
B2-0 的判据因此改为「**同窗口 pcap + socket 层 `packets_seen` + 六项计数器**三者并列」——
**离线重放已经做过且结果是能收**，不再作为定因手段（§3.2）。

**代价要认**：接收端凭据从「一条收全网」变成「77 台各两条」，与 TRAP 路线的成本**同一量级**。
**认这笔账的理由是 INFORM 的「有应答」——它与 engineID 无关，是本节唯一确定的好处。**

**`switches.snmp_engine_id` 与 `sql/dm8/007_snmp_engine_id.sql` 从「只服务 TRAP」改为「两条路线都要用」。**

**★ 取数路径有一条必须讲清的坑（2026-10-16 实测，且原 `007` 注释把 OID 写错了）**

engineID **在 SNMP 侧确实有一个对象**——`snmpEngineID.0`，真 OID
`1.3.6.1.6.3.10.2.1.1.1.0`（RFC 3411 的 SNMP-FRAMEWORK-MIB，由锁定版 PySNMP 的
`__SNMP-FRAMEWORK-MIB` 解出）。**但华为 VRP 不实现它**：
`.27` 真机 GET 回 **`No Such Instance currently exists at this OID`**。

原 `007_snmp_engine_id.sql` 注释写的是 `1.3.6.1.2.1.1.5.0`——**那个 OID 是 `sysName`**
（`resolve_oids.py` 解析 `vendor/mibs` 原文核出；真机 GET 返回 `test`，正是该设备的 sysname）。
**照原注释「采集时顺带 GET 一次」实现，会把 sysName 写进 `snmp_engine_id` 列，而且不报错。**
已修正 `007` 注释、V7 §7.6.9.7 与 §七 的那张注释表（§七 里 `sysName` 行的用法本身是对的，未动）。

**所以取值只能走 SSH 读 `display snmp-agent local-engineid`**
（或 `display snmp-agent usm-user` 的 `Engine ID` 行，见 §15.10.1.3 的真实输出形态）——
**不做成周期采集的一部分**。`007` 「只加列、不许加回填 `UPDATE`」那条纪律不变：
回填要逐台开 SSH，本来就塞不进 `.sql`。

> **⚠⚠ 2026-10-16 附记：「一条 usmUser 收全网」这个前提在 `.27` 上存疑，且本轮无法判定。**
>
> `.27` 的 `display snmp-agent usm-user` 显示 **`u1` 绑定了 engineID `8000DDED033CC786D87450`**，
> 而它**正好等于该设备自己的 `local-engineid`**（详见 §15.10.1.3）。
> 「一条收全网」的依据是 **2026-10-14 的本地回环**，而
> **回环里收发两端由同一个 PySNMP 栈建，engineID 怎么配都对得上**——
> **真机上「发送端是华为自己的栈」才是那个从未被验证的变量。**
>
> 本轮两种收端设置都试了（不传 / 显式传 `8000DDED033CC786D87450`），
> **但设备一包都没发**（§15.10.1.2），**所以既不能证实也不能证伪。**
>
> **处理方式（2026-10-16 拍板）**：不继续等这个验证，**按「两种都能收」的双注册实现**（见上文），
> 把不确定性交给兼容性吸收。`switches.snmp_engine_id` 与 `007_snmp_engine_id.sql`
> **保留并转为两条路线都要用**。

> **⚠ 上面「一条收全网」的确切含义，2026-10-14 本地回环实测校正过一次，不许简化成「engineID 随便填」。**
> INFORM 的权威引擎是**接收端自己**，所以接收端做密钥本地化时用的是**它自己那一个** engineID。
> 实测三个用例（`test/2026-10-14-trap-inform/`）：
>
> | 场景 | 结果 |
> |---|---|
> | 接收端**不传** `securityEngineId`（用本地默认） | **收得到**——默认即接收端自己的，正解 |
> | 接收端**传错** `securityEngineId` | **收不到**——本地化密钥是按那个错值算的 |
> | （对照）TRAP + 传错 | 收不到 |
>
> **所以「一条 usmUser 收全网」= `securityEngineId` 只配一次（或干脆不传），而不是可以逐台乱填。**
> **传错的后果与 §15.10 第 6 条同理：`add_v3_user` 当场把本地化结果算好存表，错值算出的密钥必然验不过，
> 且失败是静默的——一台都收不到、不报错。** 若照「不需要 engineID」实现成「每台填一个」，
> 结果就是全网收不到且无任何报错。这条与 §7.6.9 的「同一条纪律」是同一件事。

**INFORM 的代价是接收端要能应答，这一点不用额外写代码（已实测，不只是读源码）。** INFORM 属 `rfc3411.CONFIRMED_CLASS_PDUS`，要求接收端应答；实测发送端在 INFORM 场景下**确实拿到了应答**，说明 `pysnmp/entity/rfc3413/ntfrcv.py` 的 `process_pdu` 对该类 PDU 已内置应答（构造 response PDU、`set_error_status`/`set_varbinds`、再 `message_dispatcher.return_response_pdu(...)`）。所以 trap-listener 不必改造成"收发"，`NotificationReceiver` 照旧装即可。

**设备侧复用采集用的 u1/u2，不新建用户、不改 auth/priv。**理由：改 u1/u2 的 auth/priv 会直接断采集（§十五："改坏即断采集"，且 `.27` 是唯一可写设备）。

**TRAP 路线（本期）**的参数是 `securityEngineId` 而不是 `securityName`（后者是用户名，填 engineID 会让 `usmUserEntry` 索引对不上、静默收不到；密钥本地化也用 `securityEngineId`，传错则口令全对也验签失败）。已本地回环实测，见 §15.10 第 6 条；真机 9 个包的 `msgAuthoritativeEngineID` 与设备 `local-engineid` **逐字相等**（2026-11-06，§15.10.1.3）。**INFORM 作为备选仍按双注册处理**，不因为本期不用它就把那条注册删掉。

**⚠ 本节仍未验证的部分（2026-11-06 收窄后只剩两条）**：~~`inform address udp-domain <ip>` 之后还需哪些关键字（`params`/`securityname`/版本/级别）~~——**已验**，完整形态见 §21.6.3，10-14 在 `.27` 上下发并读回；
~~要不要配 `agent-engine`~~——**两条路线都有实例不配它也成功**：`inform` 是 10-14 的下发+读回八字段，`trap` 是 11-06 的下发+读回+真机发出 9 个包（`apply-trap-apply-20261106-005635.json`）。
**⇒ §21.6 原来那道「未验完不得 apply」的总闸随之解除**（它原本的依据是上面两句都没验，现在都被实测覆盖）；`refused` 只保留给 §21.6.5 的门禁（版本不含 `v3`、engineID 与设备实际值不符、读回三项不一致）。
**仍未验的是一条行为，不是语法**：~~① `inform` 形态**收不收链路事件**~~——11-05 那轮是在**缺 `notify-view`** 的配置代上跑的，两臂都不发、无判别力（§15.10.1.4 撤销框）；**2026-11-06 19:45 已拍板本期不重做、指令包用 trap**（§21.6.2 顶部决定框），这一条留待后续阶段用「一次插拔、只变一个词」重做；
② `notify-view` 缺失会让通知在**出站前**被视图过滤器整块丢掉，此时设备侧四个计数器一个都不动（11-06 定因，§15.10.1.4）——**它是 trap 能不能发出来的前置状态，不是本指令包下发的东西，所以不进 `trap_version` 指纹**。

**算法取值必须落在 §7.6.9 的交集里**（auth 只 `MD5`/`SHA`，priv 只 `DES`/`3DES`/`AES-128`/`AES-192`/`AES-256`）。实测 `.27` 现存 u1 正是 `sha` + `aes128`、group `nms01`，与交集吻合。`pysnmp` 的 `USM_PRIV_CFB192_AES` / `USM_PRIV_CFB256_AES` 在源码里带注释 `non-standard but used by many vendors`，**PySNMP 支持 ≠ 华为支持**，与 §7.6.9 同一条规矩。

**★ 2026-11-06 14:30 实查：这一列**当前全为空**（`007` 加列后未回填，77/77 为 NULL）。
接收端上线时的注册摘要是 `local=2 / device=0 / missing_engine_id=77` ⇒ **一台也收不到 TRAP**
（INFORM 备选路线不把空值判 `refused`，但 §21.6.5 步骤 3 已说明它**也不一定收得到**：空值时只有本地那条注册）。这不是缺陷，是「回填前必然如此」——
但**必须让这个读数先落地**：`trap_usm.describe()` 把它做成 `/trap/stats` 里的一行，
否则「listener 起来了、页面全绿、一条也收不到」这个形状与 §15.10.1.4 那四轮误判同源。
顺带一个实查细节：`local=2` 说明 77 台用了**两组**不同凭据（不是一组），
按「一份档案」假设写的循环会漏掉另一组。

**engineID 从 `switches.snmp_engine_id` 取**，列的定义与取值方式见 §7.6.9.7。**该列为空时的门禁按 §21.6.5 步骤 3 分路线判定**（INFORM 路线不构成 `refused`、TRAP 路线 `refused`），**本节不重复列条件**——同一件事在两个地方各写一遍，早晚会不一致。**但两条路线共有一条**：读到的 engineID 与该台 `display snmp-agent local-engineid` 不符时一律 `refused`（`engine_id_mismatch`），因为那意味着库里的值已经过期（`.27` 实测变更过）。

> ⚠ **本条留了一个未解的矛盾，不得当成定论**：net-snmp 官方 wiki 说 v3 TRAP 必须按 engineID 逐台建凭据，而 SolarWinds 全站 8078 条 URL **没有任何页面提到 engineID**、只说"polling 与 trap 同一 auth 类型"。两者对不上。`securityEngineId` 这条路走不通时（**注意它已在本地回环测通，见 §15.10 第 6 条；没测通的是"真机华为设备发过来的 trap 能否被这条链路收下"**），**候选是让设备发 INFORM**——net-snmp 明确 INFORM 的权威引擎是接收方，`createUser` **不需要 `-e`**，配置量与轮换成本大幅下降。**华为 VRP 的 `snmp-agent target-host` 能否发 INFORM 未经实测**，挂 §15.10 第 8 条，实测前不得写成确定值。

#### 21.6.3 设备侧命令序列

华为 VRP 的发送侧命令是 `snmp-agent target-host` 一族（**不是** `snmp-agent trap destination`，那是 H3C Comware；也**不是** `snmp-server host`，那是 Cisco IOS）。**两种形态的完整语法都已在 `.27` 上真机下发并读回验证**：INFORM 是 2026-10-14（当时的 `.27` / V200R022C00SPC500），TRAP 是 2026-11-06（现 `.27` / V200R024C00SPC500，且同日真实插拔发出了 9 个包）。**本期用 TRAP**（§21.6.2 决定框）：

```
# 本期（TRAP）——2026-11-06 下发 + 读回八字段 + 真实插拔发出
snmp-agent target-host trap address udp-domain <NAC_IP> params securityname <user> v3 privacy

# 备选（INFORM）——2026-10-14 读回成功；修好 notify-view 后未重测链路事件
snmp-agent target-host inform address udp-domain <NAC_IP> params securityname <user> v3 privacy
```

读回的完整字段（`display snmp-agent target-host`）：

```
Target-host NO. 1
  IP-address    : <NAC_IP>
  Security name : <user>
  Port          : 162          ← 印证硬约束第 4 条「默认 162」
  Type          : inform
  Version       : v3
  Level         : Privacy
  NMS type      : NMS
  With ext-vb   : No
```

前置链（**仅当这台设备还没有对应 view / group / user 时才需要**；`.27` 实测三条都已存在：`HWview` / `nms01` / `u1`），且**只在 §15.10 实测通过后才允许下发**，不得照抄就发：

```
snmp-agent mib-view included <view> iso
snmp-agent group v3 <group> privacy read-view <view> write-view <view> notify-view <view>
snmp-agent usm-user v3 <user> <group>
snmp-agent usm-user v3 <user> authentication-mode sha cipher <authKey>
snmp-agent usm-user v3 <user> privacy-mode aes128 cipher <privKey>
```

##### 必须写进实现的硬约束

1. **版本是必填项，漏写会被设备拒绝——本固件不静默降级（2026-10-14 实测，与官方文档不一致）。**
   华为官方文档 EDOC1100208827 明写 *"If no SNMP version is specified… SNMPv1 is used by default"*。
   **在 `.27`（V200R022C00SPC500）上实测不成立**：只写 `params securityname <user>`、
   不带 `v3 privacy`，设备回

   ```
   snmp-agent target-host inform address udp-domain <IP> params securityname u1
                                                                                 ^
   Error:Incomplete command found at '^' position.
   ```

   `^` 落在用户名之后 → **版本是必填的，不是可选后取默认值**。配置未建成功，
   随后的撤销回 `Error: The specified target host does not exist.`
   （**这条报错是有价值的**——说明撤销的正确性可验证：找不到对象 = 本来就没有）。

   **但「显式写全 `v3 privacy`」这条要求不变，理由要改**：
   - 原写法是「不写会**静默降级**成 v1」，**这在本固件上不成立**，照它写等于把一个不存在的行为当成设计依据。
   - 真实理由是：**不同固件行为可能不同**。官方文档既然明写「默认 v1」，就**不能排除别的固件仍会静默降级**——
     而静默降级是本方案最不能接受的后果（配了 v3 凭据、设备发 v1 通知、NetPulse 永远收不到且无报错）。
   - 所以：**显式写全在所有固件上都对，且必须做**；但**不要把「本固件会静默降级」写进代码注释或错误处理**——
     本固件的事实是**拒绝**，按拒绝处理即可，**按静默降级防御属于对不存在的行为做防御**。
2. **target-host 的安全级别必须 ≥ 它所属 group 的级别**。原文 *"the security level of an SNMP user or trap host must be higher than or equal to that of the user group to which the user or host belongs"*。本节 `privacy` 配 `privacy` 级 group 是安全的；反过来不成立。
3. **★ 本条已于 2026-10-14 实测更正两次，原结论作废。**
   - *第一次（原写）*："target-host 的版本必须与 `snmp-agent sys-info version` 一致，否则发不出 trap"，据此推断**必须先单独下发打开 Trap 侧 v3 的命令**。
   - *第二次（实测）*：**这条命令根本不存在，也不要找。** `sys-info version` 的配置里**始终只有一行**（Polling 侧），
     而 `display` 输出的 Trap 行**随 target-host 联动**：

     | 时刻 | `display snmp-agent sys-info version` 的 Trap 行 |
     |---|---|
     | 配 target-host 之前 | `SNMPv1:disable, SNMPv2c:disable, SNMPv3:disable` |
     | 配 inform v3 之后 | `SNMPv1:disable, SNMPv2c:disable, **`SNMPv3:enable`**` |
     | undo 掉 target-host 之后 | 回到 `SNMPv3:disable` |

     **配 target-host 会自动把 Trap 侧的对应版本置 enable，撤销后自动恢复。**
     那个 `disable` 只是「还没配 target-host」的外在表征，**不是独立开关**。
     **版本与级别写在 target-host 的 `params` 里就够了，不要另下 `sys-info version`。**
   - *仍然成立的部分*：**读 `display snmp-agent sys-info version` 是有意义的诊断**——
     Trap 行全 disable 就说明这台**还没有 target-host**，直接判 `refused`，别去改别的地方。
4. **目的端口默认 162**（本轮 `display` 实测确认），要改在 `address udp-domain <ip>` 后面加 `udp-port <port>`。别与 `snmp-agent source-port`（agent 侧）混淆。
5. **`params` 是必填的，且 `?` 答不了「IP 之后还有什么」。** 实测逐层 `?` 只到
   `X.X.X.X  IP address of target host` 就给出**值格式**而非关键字列表，说明 `udp-domain`
   是该层最后一个关键字。**要确认后面还需什么，只能真配一次看报错**——
   华为的 `Error: Incomplete command found at '^' position.` 里 `^` 指向的正是第一个不被接受的位置。
   **这比继续打 `?` 安全**，因为 `?` 一旦参数够全就会执行命令（见第 6 条）。
6. **★ 两条设备侧硬事实，2026-10-14 实测踩出来的，实现与运维脚本都要遵守：**
   - **裸 `snmp-agent trap enable` 等于「全局打开所有 trap」**，且带确认提示：
     ```
     Warning: All switches of SNMP trap/notification will be open. Continue? [Y/N]:
     ```
     **绝不能发裸形态。** 而这条提示本身是个陷阱：它一旦弹出来，后续命令的首字母会被当成 Y/N 的答案，
     **整个命令序列错乱**——本轮首跑就是这样把后面的 `?` 探针毁掉的。
   - **`?` 在参数已完整时不触发帮助，而是直接把命令执行掉。**
     `snmp-agent trap enable feature-name ifnet ?` 就是这么把一条**真实配置**下发到设备上的。
     **所以任何用 `?` 做探针的脚本，都不能包含一条本身就能 `<cr>` 执行的命令。**
     安全的判据只有一条：**只对「还有必填参数没给」的那一层打 `?`**——
     此时命令不完整，帮助必然打印，不可能执行。本轮三次安全探针全部符合该判据，配置哈希前后一致。

#### 21.6.4 谁来调用

外部路径与人机界面走同一套服务，形态对齐 §21.2：

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/v1/external/ops/trap-target:dry-run` | 只读走查，读回现状与凭据，写出计划 |
| POST | `/api/v1/external/ops/trap-target:apply` | 按同一票据分批下发 |

scope 是 `ops:trap-target`，`operator` / `client_id` 取自 Token（§8.1），幂等键是 body 的 `ticket_id`，指纹是**选中设备集合**（`switch_id` 升序拼接后取摘要）加 `trap_version`。设备集合或版本不同视为另一张票据，返回 `409`。

**人机界面那一侧（2026-11-07 P3 落地，形态见下）**。前端**不持有 `hmac_secret`**，所以不能打上面那两条外部端点——加一套会话鉴权的入口，**判据、幂等、状态机一行不复制**，全部复用 `config_push`：

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/v1/ops/trap-target:dry-run` | 同上，鉴权换成会话（挂 `httpapi_protected.protected`） |
| POST | `/api/v1/ops/trap-target:apply` | 同上，只做状态迁移与入队 |
| GET | `/api/v1/ops/trap-target/tickets/{ticket_id}` | 读一张票的当前状态与逐台结果（前端轮询用） |

三条要点，每条都是为了不再长出一条平行的真相：

- **票据的 `client_id` 是一个固定的内部 client（`ui-console`）**。`api_idempotency.client_id` 是 NOT NULL 外键，而人机界面没有 client 记录。**`username` 仍逐条写进 `audit_logs`**，所以「谁点的」不会因为共用 client_id 而丢；反过来，把 username 当 client 塞进 `api_clients` 会让那张表变成用户表，是概念错位。
- **一次能选几台不由这一层定**：直接用 `config_push.MAX_SWITCHES_PER_TICKET`（拍板 5 的落点，本期 = 1），超出时返回 `400 too_many_switches` 并带 `limit` 与 `next` 两句。**绝不在这里另立一个更大的数**——两处上限不同步，界面会先放行再被拒。
- **`GET tickets` 的 `result` 为 `null` 有两种含义**，界面必须分开说：票还没被 worker 接手（`op_state=applying`、`response_body` 仍是 dry-run 的计划），或者票不存在（`404`）。**不许把两者都画成「没有结果」**。

**界面形态（前端 `frontend/static/`，2026-11-07）**：台账勾选一台 → `Trap 下发`（多选时按钮置灰并说明原因，不让人点了才收 400）→ 填接收端地址与 `securityname`（记住上一次，只存这两项）→ **只读走查** → 预览逐台判定与**将要执行的那一条命令** → 勾选「知道会改运行配置且不保存」→ 下发 → 轮询到 `applied`/`failed`/`refused` 后展示结果。**没有「直接下发」入口**：§21.2 规则 1 要求第一次必须是 dry-run。

结果页**三件事分三处说，绝不合成一句「成功」**：① 设备接不接受这条配置（`state`）；② 启动配置有没有保存（`startup_saved`，本包默认不保存，设备重启后需重新下发）；③ 有没有包真的发过来（**配置下发 ≠ 链路已通**，去 trap 事件页看计数与最近条目）。**撤销命令只展示、不自动下发**——本节没有定义 undo 端点，界面给的是 `undo_commands` 原文加「不会自动下发」的说明，执行后按 `display snmp-agent target-host` 核对。

**与 `ENFORCE_MODE` 的关系（2026-11-06 补）**：配置下发另有独立开关 `CONFIG_PUSH_ENABLED`（代码缺省关、只认显式 `=1`，与 `SNMP_COLLECT_ENABLED` 同口径），**不 gate 也不绑 `ENFORCE_MODE`**——绑在一起的后果是「设了 trap 接收服务器」等于「阻断进入 dry_run/apply」。关着时 dry-run 与 apply 都返回 `409 config_push_disabled` 且**不连设备**。`ops` 任务不得调用阻断，阻断任务不得调用本节（§21.6.7）。

票据状态同样写在 `api_idempotency.op_state`：`planned` → `applying` → `applied` / `failed`，或停在 `refused`。**规则照 §21.2 那六条**，其中第 1 条"第一次必须是 dry-run"在本节尤其要紧——批量下发是本产品最大规模的一次写操作，没有走查就 apply 不可接受。**不新增表**。

#### 21.6.5 怎么改设备

任务名 `trap_target_apply`，进 `ops` 队列。

> **##### B 例外通道（2026-11-07 22:1x 用户拍板「选 B」，试点 `.26`）**
>
> 前提事实（§21.6.10 风险台账）：feature 开关写命令族**开启即时生效、无需 save/重启**；
> 但撤销留残留（两代固件实证），零残留恢复只剩重启。B = **接受该风险，把它变成显式的
> 逐台例外，而不是改掉 `executable` 语义**。机制（都已实现并有单测）：
> 1. **按包闸门**：`config_pack.PACKS` 新增 `snmp-link-trap`（`requires_risk_confirmation=True`）。
>    该包 dry-run **必须**带 `risk_confirmed: true`，否则 `400 risk_confirmation_required`；
>    确认位进**指纹**（同一台确认前/后是两张票）、进**票据**、进**审计**。
> 2. **apply 纵深防御**：`request_apply` 与 `_apply_one` 各自复核票据里的
>    `risk_confirmed`——不是经例外通道建的票不许 apply。
> 3. **白名单不互推**：`snmp-link-trap` 的固件白名单是**本包命令形态有写证据**的
>    {`V200R010C00SPC600`（`.26` 五次零残留实验）、`V200R021C01SPC200`（`.67` 受控实测）}；
>    pack 1（trap-target）白名单现为 {`V200R010C00SPC600`、`V200R024C00SPC500`、
>    `V100R006C05`}，其中 R010 于 2026-11-29 补齐 target-host 三段闭环（§15.9.3）。
>    一台在哪个包里可发，只看**那个包**的证据。
> 4. **撤销命令只收录实测过的正向形态**：`.26` 形态 = `snmp-agent trap disable`
>    （全局开关翻转 + 撤销均零残留）+ 正向重下发原 group 行；feature 级 enable
>    **没有已验证的撤销形态，不进 undo**——语义回滚靠全局 disable，零残留靠重启。
> 5. **交互应答是通道能力**：`send_config_line(confirm_prompt=…)` 只在回显里真出现
>    提示（如 `[Y/N]`）才补发应答；非交互固件走同一条代码路径、行为不变，不猜固件。
> 6. **readback 门禁兜底未验证形态**：V200R010 的 feature 级 enable 接受性未实测，
>    apply 后重读 `trap all`，Current 没变 on 就 `failed readback_mismatch`，不假成功。
> 7. 本通道**不放宽**其它门禁：sysname 比对、per-host 锁、Redis 写拒绝、
>    `MAX_SWITCHES_PER_TICKET`、`save` 默认不勾，全部照旧。

**批次形态照 SolarWinds NCM**——"勾选节点 → Execute Script 敲 CLI"，不做配置文件上传、不走 SNMP SET（目的地址在 VRP 上没有对应的可写 MIB 叶；`ifLinkUpDownTrapEnable` = `1.3.6.1.2.1.31.1.1.14` 只能启用通知，指定不了地址，且很多设备上是 `not-accessible`）。

**限速必须按 §2.2 算，不能写死常数。** 77 台串行 SSH 每台数秒，整批会把这些设备的 per-host 锁占满，进而让 `last_collect_time` 超过 `2 × P` 误报 `collect_stale`（§4.5）。做法：**每批台数取「让批内单台持锁时间之和不超过一个 P」的上限**，批间让出一个采集周期，确保任何一台连续错过采集的轮数不超过 1。并发上限另有一个全局值，参照 SolarWinds 的 `Simultaneous Downloads/Uploads = 25` 但**只作粗闸**，真正的闸是上面那个 P 预算。

每台设备独占 per-host 锁，续租按 §2.4，失败即停止写设备。单台的步骤：

1. 持 per-host 锁，读回现状：`snmp-agent target-host` 的目的地址列表、`snmp-agent sys-info version`、该 `securityname` 指向的 usm-user 是否存在、**所在组是否存在且该组带 `notify-view`**、**`display snmp-agent trap all` 里链路 feature 的 `Current` 列**。
   > **★ 2026-11-06 13:35 补全本步（原来只查「对象在不在」，正是四轮实验作废的那个形状）。**
   > 查「group 存在」等于没查：缺 `notify-view` 时通知**在出站前被视图过滤器整块丢掉**，
   > 设备侧四个计数器一个都不动，看起来和「设备不发」完全一样（§15.10.1.4）。
   > 三项判据与拒绝码（`refused`，**一条命令都不发**）：
   > - `snmp-agent group v3 <group>` 行必须含 `notify-view <view>`，且该 view **覆盖 trap OID**
   >   —— 缺即 `missing_notify_view`；
   > - `snmp-agent usm-user v3 <user>` 必须属于该 group（`group <group>` 那一段）
   >   —— 否则 `usm_user_not_in_group`；
   > - 链路 feature（`FMRuMngRuPortLinkUp` / `Down`）的 **`Current` 列**必须是 `on`
   >   —— **不是 `Default` 列**，否则 `missing_feature_trap_switch`。
   >
   > **本包不许补 `notify-view`、不许补全局 `trap enable`**（不可撤销残留 + 放大别人日志面 +
   > 下发范围窄于修复范围）：`refused` 的 `response_body` 只给**指路**与**标记为不可照抄**的草稿。
   > **普查事实（11-06 只读，读库不连设备）**：77/77 台缺 `notify-view` ⇒ 批量下发时
   > **`refused` 是主路径**，这不是故障，是正确拒绝。
   >
   > **★ 2026-11-07 复核：由此推出的「全网只缺这一个参数」不成立，撤销。**
   > 用 `python -m netpulse.trap_readiness` 对同 77 份最新备份逐台解析（纯只读、
   > 与 `config_pack` 复用同一套判据函数），分类是：
   > - **74 台 `one_line_candidate`**：group 行有 `read-view HWview` 且该 view 覆盖
   >   linkUp/linkDown（71 台靠 `internet`，3 台老 VRP 靠 `iso`）⇒ **视图这一关**补一行够；
   > - **3 台 `needs_view_setup`**（id `851` / `853` / `2876`）：group 行连 `read-view`
   >   都没有、整份配置也没有 `mib-view` 行 ⇒ 补 `notify-view` **无处可指**，要先建 view；
   > - `notify_view_present` **0 台**（与 11-06 的普查一致）。
   >
   > 74 台里还有 **3 台老 VRP**（`319` / `820` / `822`，`V100R006C05`）有两处形态差异：
   > `snmp-agent usm-user v3 u2 nms01 …` **省略 `group` 关键字、且用户名是 `u2` 不是 `u1`**；
   > `snmp-agent mib-view included HWview iso`（`iso` = `1`，全 MIB 树根，覆盖 trap OID）。
   > 产品代码原先两处都误判成 `usm_user_not_in_group` / `view_not_covering_trap`，
   > 2026-11-07 已修正并用单测钉住；**修判据没有扩大下发面**——缺 `notify-view` 仍
   > `refused`，老 VRP 仍被固件白名单挡在第一道闸。
   >
   > **结论仍是「第二个指令包不能开工」**，但「未分离」这条理由
   > **2026-11-07 16:22 已解除**：在 `.26` 上做完 C/A/B/D 单变量对照，
   > `notify-view` 已被证实是**出站这一关**的硬阻塞（§15.10.1.4 更正框，
   > `test/2026-11-07-trap-single-var/NOTES.md`）。**卡点换成三条更硬的**：
   > ① 老固件的链路事件叫 `IFNET` 下的 `linkDown`/`linkUp`（默认 off），
   > 没有 `FMRuMngRuPortLink*`，而 `config_pack.LINK_FEATURES` 硬编码的正是后者；
   > ② V200R010 的全局 `trap enable` 是交互式，产品 `send_config_line()` 答不了
   > `Y` 会静默取消；③ `TRAP_TESTED_FIRMWARES` 仍 1/77。
   > ⇒ 要做的是「**按固件代际的多行指令包**」，不是补一行。
   > 另外全局开关与 feature `Current` 列本来就不在配置备份里，只读预筛答不了它们。
   > 所以本轮交付是**只读预筛 + 两处解析误判的修复**，不是下发能力；
   > `config_pack.PACKS` 仍只有 `trap-target`，预筛产出的草稿恒带
   > `executable=False` / `verification_pending=True`。**时效口径不变**：以上都是
   > 「截至最后一份备份」（75 份 10-19、2 份 10-28），**不许写成「此刻」**。
2. **`snmp-agent sys-info version` 不含 `v3` → 该台 `refused`，不写。**
3. **engineID 的门禁按路线分支（2026-10-16 更正；2026-11-06 起本期走 TRAP）**。
   - **走 TRAP（本期路线）**：`snmp_engine_id` 为空 → **`refused`**；且读到的值与该台
     `display snmp-agent local-engineid` 不符 → `refused`（`engine_id_mismatch`，`engineID` 变更过，§15.10.1.3）。
   - **走 INFORM（备选路线，本期未启用）**：为空**不构成 `refused`**；但 §21.6.2 的 10-16 更正已说明
     **它也不一定省得掉 engineID**（设备 `u1` 可能绑定自己的 EID），空值时接收端只有本地那一条注册，
     能否收到取决于设备实际用哪个权威引擎，所以只记 warning、**不保证收得到**。
4. 目的地址已在且指向本机 → 该台 `noop`，不写。
5. **只下发 `target-host` 一条（2026-10-16 更正，删掉 `trap enable`）**。
   §15.10.1 第 3 条已实测 **`sys-info version` 的 Trap 行随 target-host 自动联动**
   （`disable → enable`，undo 掉 target-host 后回到 `disable`），
   **不存在「必须单独开 Trap 侧 v3」这条命令**。
   另两条理由让 `trap enable` 更不能发：
   ① 它在设备上**留不可撤销的 `undo …` 残留**（§15.10.1.1 第 6、7 条，`.27` 至今背着一条）；
   ② **2026-10-16 实测 `IFNET` 里根本没有 linkUp/linkDown**，接口链路事件在 `RUMNG`，
      而 `RUMNG` 本来就是 on（§15.10.1.2）。
   **因此本步骤不产生任何 `trap enable` 写入。**
6. **读回校验作为成功门禁**：重新读回，确认目的地址、版本 `v3`、级别 `privacy` 三项全部对上。**不一致即该台 `failed`。**
   - **读回结果的行数护栏**：行数异常少不能判成功。借 SolarWinds `Config Min Length`（默认拒绝少于 11 行的配置）这个做法——**残表和"本来就只有一行"在返回值上长得一样**（§4.3 同一族问题）。

   > **⚠ 2026-10-16 补一条：这个门禁只管「配置侧」，管不了「链路侧」，而这一点必须写明。**
   >
   > 读回三项对上只证明**设备接受了配置**，**不证明它会真的发通知、更不证明我们收得到**。
   > 2026-10-16 在 `.27` 上实测到的情况正是如此：**配置侧全对（读回 `Port 162 / Type inform /
   > v3 / Privacy`、Trap 行随联动 `disable → enable → disable`），
   > 但该设备一个包都没发**——抓包对照实验显示 162 端口上 **0 个包**
   > （同法抓 161 有 107 KB，证明抓包工具有效），根因是该固件在**非物理拔线**的前提下不产生任何 trap
   > （§15.10.1.2）。
   >
   > **2026-10-16 14:00 补强**：上面那个「非物理拔线」的限定**已被实测去掉**——
> **6 次真实物理插拔，同样 0 个包**，且**四层设备侧证据一致**
> （`display snmp-agent statistics` 的 `Inform-PDU sent = 0`、
> `display snmp-agent inform` 的 per-host `sent 0 / pending 0`、
> `current notification count 0`、抓包对照 161 有 **1240** 包而 162 有 **0** 包）。
> **接收端、路由、USM engineID、版本联动、特征关联、事件有效性六个方向已全部排除**，
> 卡点确定在**设备的事件生成侧**（§15.10.1.4）。
> **⚠ 2026-11-06 撤销「卡点在设备的事件生成侧」**：设备**会发**，阻塞是 v3 group 缺 `notify-view`
> （§15.10.1.4 的撤销框）；「六个方向已排除」这条方法与结论仍成立，**只是排除完之后指向的不是设备，
> 而是这条 group 行的参数不全**。**下面「换一台能制造事件的设备」也因此不再需要。**
>
> **所以本节的 `applied` 不得被解读成「链路已通」。** 若运营上需要一条端到端的确认，
   > 它必须单独做一个「**制造一个真实事件 → 等一条通知 → 核对 varbind**」的动作，
   > **而这个动作在 `.27` 上做不到**（**物理插拔也不行**，需换一台能制造事件的设备，
> 或找到别的造事件手段如 `warmStart`——本轮未试），
   > **在替代方案定下来之前不得把它写成 apply 的通过条件**——
   > 写成条件就等于把流程挂在一个当前测不了的门槛上。
7. **`save` 默认不勾选。** 不勾选时该台记 `applied` 但 `startup_saved = false`，并在 `response_body` 里显式写明"运行配置已改、启动配置未保存，设备重启后需重新下发"。
   - **这是本节比 §21.4 更保守的地方，一并说明理由**：§21.4 第 5 条是"读回一致且确实变了就允许保存"，条件满足即自动保存；本节改成 SolarWinds NCM 的形态（`Write config to NVRAM after upload` 是 per-operation 勾选项，默认不勾）。SolarWinds 对此有明确理由——社区讨论里其官方人员说 *"If a change happens to cause problems, you can relatively quickly recover from it with a reboot of the device **as long as the change is not written to memory**"*。**把保存做成显式动作，让操作者自己判断这次下发值不值得持久化，比系统替他决定更稳。**
   - 勾选时才下发保存命令，且**只用 §15.8 记下来的交互**，不调 Netmiko `save_config()`。保存失败记 `failed`，但**不撤回已写入的运行配置**。
8. 每一台的结果**立即写入 `response_body`**，再处理下一台。恢复时按 §21.4 的规则判"是否已写入"，已写入不回退。

**撤销走 `no` 前缀**，不为反向操作另写模板（本期用 TRAP；INFORM 仅作备选，规则相同）：

```
# 本期（TRAP）
undo snmp-agent target-host trap address udp-domain <NAC_IP> params securityname <user>

# 备选（INFORM）
undo snmp-agent target-host inform address udp-domain <NAC_IP> params securityname <user>
```

**★ 但 `undo` 的参数形态与正向命令不一样（2026-10-14 实测，三种写法实测过）：**

| 写法 | 结果 |
|---|---|
| `undo …udp-domain <IP>`（不带 `params`） | `Incomplete command found` |
| `undo …udp-domain <IP> params securityname <user> v3 privacy`（完整照抄正向） | **`Too many parameters found`** |
| `undo …udp-domain <IP> params securityname <user>` | **成功** |

**规则：`undo` 要写到 `params securityname <user>` 为止，版本与级别不能出现在 `undo` 里。**

> **2026-11-05 补：同一规则对 `trap` 形态同样成立，且这条路径已用无副作用的方式实测过。**
> 本轮只读臂在 `.27` 上撤销了一个**故意不存在**的对象（IP 用 TEST-NET-1 的 `192.0.2.1`，
> 「找不到对象 = 本来就没有」，撤销不动任何东西），**只靠报错文案反推语法裁决**：
> `undo … trap … params securityname u1 v3 privacy` → `Too many parameters`、
> `… params securityname u1 v3` → `Too many parameters`、
> **`… params securityname u1` → `The specified target host does not exist.`**（语法被接受）。
> 正向侧 `target-host trap address udp-domain <IP>` 之后 **`params` 必填**同样成立
> （缺 `params` 报 `Incomplete command`）。
> **仍未实测的是「`trap` 型地址收不收得到链路事件」**——那要真配一次并造真实事件，见 §15.10.1.4 的限定框。
> 留档：`test/2026-11-05-trap-retest/readonly-probe-20261105-072848.json`。
**照抄正向命令去撤销会直接失败**，这是 §21.6.5「不为反向操作另写模板」这条纪律的一个具体反例——
形态相同不代表参数集合相同。

**这条 undo 实测是干净移除、没有变成一条 `undo …` 残留记录。**但这**不能外推**到所有命令：
`snmp-agent trap enable` 那次撤销就变成了残留行（见 §21.6.3 硬事实 6 与
`test/2026-10-14-trap-readonly/NOTES.md`）。**target-host 带完整参数身份（IP + securityname 联合标识），
所以可正常撤销；别的命令形态未必。**撤销后一律要读回确认，不要假定清干净了。

撤销同样不保存。

#### 21.6.6 防自激环

**NetPulse 自己下发的配置所产生的 Trap 必须丢弃**，否则批量下发会自激成任务风暴。§3.3 第 5 条已写双向做法，本节补设备侧那一半：在 §21.6.3 的序列之后，**对 NetPulse 自己使用的 SNMP 账号屏蔽其上报**（SolarWinds 的对应做法是 *"Disabling logging for NCM logins ensures that changes made by NCM don't trigger RTCD, which would result in a loop"*）。

**但这一条与"默认不保存"有个后果必须讲清楚**：屏蔽配置若没有保存，设备重启后就失效，自激环的设备侧那一半随之失效——**这时接收侧的 §3.3 第 5 条仍然生效**，因为它不依赖设备侧任何配置。这正是那条要求"双向都要做"的原因。屏蔽命令本身不写进 §21.6.3 的最小序列，待 §15.10 实测确认影响范围后再定。

#### 21.6.7 与准入的边界

本节的保存**不能被 §5 的阻断任务复用**，`ops` 任务不得调用阻断，阻断任务不得调用本节。`shutdown` / `isolate_vlan` 仍然不保存配置（§5.2 的最后一道兜底不受本节影响）。

**本节不改任何端口配置、不改 VLAN、不改 trunk、不动 `role`。** 它只写 SNMP agent 相关配置，且只影响 Trap 的去向。

#### 21.6.8 B1.6 两臂判据（2026-11-06 15:44–16:15 实测，**判据按本节为准**）

原判据写「每臂一次真实插拔 + pcap + `Trap-PDU`/`Inform-PDU sent` 计数」，**这一句按对称写的，实测不成立**：

| 读数 | 真实方向 | 能不能当「我们发了几条」 |
|---|---|---|
| `Inform-PDU sent` | **出向** | 能。inform 臂唯一可用的设备侧出向计数 |
| `Trap-PDU accepted and processed` | **入向**（本机作为 NMS 收别人的 trap） | **不能**。15:44–16:10 我们一条没发，它自己从 **42 → 48 → 59 → 65**（约 1.5/分钟） |
| `Inform ACK PDUs successfully processed` / `… failed` | 入向（对我们自己的 inform 的应答） | 能，且是「对端收到了」的判据 |

**所以 trap 臂在设备侧没有出向计数**。要证「设备生成了」，用 `display trapbuffer`（一手、带时间与 `IfIndex`）：

```
#Nov  6 2026 07:58:26 test IFNET/1/IF_LINKUP:OID 1.3.6.1.6.3.1.1.5.4 Interface 8 turned into UP state
#Nov  6 2026 07:58:31 test MSTP/4/PFWD:OID 1.3.6.1.4.1.56813.5.25.42.4.2.1 ... IfIndex=8, PortName=GigabitEthernet0/0/2
```

修正后的两臂判据：

| 臂 | 生成（设备） | 发送（设备） | 到达（网络） |
|---|---|---|---|
| inform | `display trapbuffer` 有对应条目 | `Inform-PDU sent` Δ>0 | 对端收到并回 ACK（`Inform ACK ok` Δ>0） |
| trap | `display trapbuffer` 有对应条目 | **无计数**，只能负对照 `Inform-PDU sent` Δ=0 | 对端 socket 层收到原始字节 |

**还有一个不能省的判据**：抓包/接收端的**正向对照**（本机向 `127.0.0.1:<端口>` 发一个标记包，必须被记到）。11-05 与 11-06 都靠它把「真的没包」与「工具没在工作」分开过；少了这一步，探针自己坏了也会写成「设备没发」。

**本轮结果（未完成，阻塞在观测路径，不在设备也不在接收端）**：

- 两次真实插拔（`07:53:14→07:53:35`、`07:58:05→07:58:26`，各 21 秒）期间，**4162 上 0 个数据报**；
- 同一时段设备侧：`trapbuffer` 有 `IF_LINKUP`（`IfIndex=8`）、`ping 192.127.32.11` **0% 丢包**、路由 `0.0.0.0/0 → 192.127.241.254 Vlanif241` 正常；
- 换 inform 后 `Inform-PDU sent` **0 → 25**（每次 SSH 登录 +2）、`Inform ACK ok` **0**、到达仍 0 ⇒ **设备确实在发，报文没有进入本机 4162**；
- 接收端自身的正向对照通过（本机标记包被记录），所以「0」不是探针坏了。

**断点只可能在两处，都不在设备侧**：① 宿主机 `192.127.32.11` 的 `UDP/162 → 虚拟机:4162` 转发（用户侧配置，本轮读不到）；② 本机容器入站（本轮 `tcpdump -i any` 被拒 `You don't have permission to perform this capture`、`bind(162)` 报 `PermissionError`，说明能力面变了，**入站是否被过滤未证**）。**在②未排除之前，不许把「0 包」写成「设备/路径不通」**——这与 §3.2 那条纪律同源。

> **2026-11-06 16:50 已定因：是②，而且是 `firewalld` 的 `public` zone 没放行 `4162/udp`，见 §21.6.9。宿主机那跳转发一直是好的。**

> **★ 2026-11-06 19:45 决定：不再补 inform 臂，本期定 trap。**
> 理由与代价见 §21.6.2 顶部决定框。本节保留的是「两臂的判据怎么读」（尤其 `Trap-PDU accepted`
> 是入向、trap 臂没有出向计数这两条），**不是「必须把两臂都跑完」**。
> inform 的三条判据（`trapbuffer` 生成 / `Inform-PDU sent` / `ACK`）留给后续阶段；
> 不把「未完成的对照」写成「inform 不通」。

#### 21.6.9 接收端上线的第三个前置：防火墙必须放行（2026-11-06 定因）

**这一条是用两轮「0 条」换来的，必须写进部署清单**，否则任何一次装机都会重演。

**实测（一手，`busctl` 读 firewalld D-Bus）**：

| 读数 | 值 |
|---|---|
| `getZoneOfInterface s ens33` | `s "public"`（`br-*` 五个 docker 桥在 `docker` zone） |
| `getPorts s public` | `aas 1 2 "51820" "udp"` —— **只有 WireGuard 那一个** |
| `getServices s public` | `as 3 "ssh" "mdns" "dhcpv6-client"` |
| `getRichRules s public` | `as 0` |

`public` 的 `target: default` 对未放行的 INPUT **直接丢**。于是包在 netfilter 就被吃掉，
**永远到不了 USM 层**。放行 `4162/udp` 后，同一分钟、同一个发送方，**0 → 10 个真包**
（源 `192.127.241.27:58924`，258 字节，`msgFlags=0x03`），真 listener 起来后
`packets_seen=6 / decoded_ok=6 / ignored_type=6`、两条对账 `ok`。

**三种「看起来像别的问题」的形态，都由此产生**：

1. **`tcpdump` 有包、应用 socket 无包** —— `AF_PACKET` 钩子在 netfilter **之前**。
   11-05 上午那 9 个包就是这种，**它从来没到过应用层**；当时的 `trap_rx.py` 0 条不是 USM 问题。
2. **`usmStats*` 一个都不涨** —— 包没进 USM 层。**这是与「认证/时钟失败」的分界线**：
   认证问题会让 `usmStatsUnknownUserNames` / `NotInTimeWindows` 涨；netfilter 丢弃不会。
   **排查口诀：抓包有、应用无、`usmStats*` 全 0 ⇒ 先查 netfilter，别先查 USM。**
3. **从 docker 容器发能收到，就以为「入站没问题」** —— 错。容器流量从 `br-*` 进，那在
   `docker` zone（trusted，默认全放），**根本不经过 `public` 的规则**。
   对照必须**走 ens33**（只有宿主机能发起）。

**部署纪律（三处必须一致，缺一处就是静默 0 条）**：

```
宿主机转发目标端口  ==  TRAP_LISTEN_PORT  ==  firewalld 放行端口
```

本环境：宿主机 `192.127.32.11` 的 `UDP/162 → 192.168.168.168:4162`，故
`TRAP_LISTEN_PORT=4162`（`scripts/systemd/netpulse.env`）。**若改用标准 162，
宿主机那条转发要一起改**，否则 unit 里 `CAP_NET_BIND_SERVICE` 会用不上、也收不到。

**且必须 `--permanent`**：`firewall-cmd --add-port` 不带 `--permanent` 只写运行时，
**重启即失效**。`/etc/firewalld/zones/` 里从来没有 4162 —— 这就是「11-05 上午还能用、
17:20 重启之后再也没通过」的真实机理。脚本：`scripts/open-trap-firewall.sh <port>`
（自动识别承载物理网卡的 zone，不写死 `public`）。

---

#### 21.6.10 固件命令字典：按代际查表，停止把单固件事实写成全网判据（2026-11-07 只读普查）

**起因**：用户要求「把各种不同固件对应的命令都记录好，后期做设备能力自查、
命令下发都用得到」。回查发现 `config_pack.prerequisites()` 把**三样东西写死成了
单固件事实**：固件白名单 `TRAP_TESTED_FIRMWARES`（1/77）、链路 feature
`LINK_FEATURES = (FMRuMngRuPortLinkUp, FMRuMngRuPortLinkDown)`、以及
「读 `display snmp-agent trap all` 就能按这两个名字查 Current 列」。
本轮对 13 种固件各抽 1 台做**纯只读普查**（不进 `system-view`、不发一条写命令、
不写库），把后两条证伪并沉淀成机器可读字典。执行留档在
`test/2026-11-07-firmware-probe/NOTES.md`，权威口径以本节为准。

##### 普查事实（13 种 / 77 台，**13 种全部真机只读实测**）

| 项 | 实测结果 |
|---|---|
| `FMRuMngRuPortLinkUp/Down` | **只在 2 种固件**（`V200R021C10SPC600` 20 台、`V200R024C00SPC500` 1 台）读到，feature 名是 `RUMNG`；**11 种固件（56 台）实测没有这两个名字** |
| 链路通知的通用形态 | **13 种实测固件都有 `IFNET` 段的 `linkUp`/`linkDown`**，Default 一律 `off`；只有 `.27` 被人工开到 Current=`on` |
| 大小写 | `V600R023C00SPC500`（YunShan）是**全小写 `linkup`/`linkdown`**；`trap_feature_state()` 原按 `parts[0] == feature` 精确匹配会静默失配，本轮已改为**小写比对**（不改门禁，只修解析） |
| 版本回显 | VRP5 系 `VRP (R) software, Version 5.70/5.160/5.170 (…)`；YunShan 是 `Version 1.23.0.1 (S310 …)`，**没有 VRP 字样** |
| 配置语法 | securityname 在 `V100R006C05` 是 **`u2`** 且 `usm-user` 省略 `group` 关键字、单行带认证参数、cipher 用 `%@%@`、view 根是 `iso`、行首有缩进；`V600R023` 用 `%+%##` 且多两行 `proxy protocol source-status`；`protocol source-status` 从 R020 起出现 |
| 组内差异 | `V100R006C05` / `V200R019C00SPC500` / `V200R019C10SPC500` **同固件内部**的 `mib-view` 根、全局开关、缩进都不一致 |
| 连接超时 | `V200R019C10SPC500` / `V200R020C10SPC500` 的 paramiko SSH transport 建链要 **14.7~17.7 秒**：TCP 22 全通、banner 正常，但 `conn_timeout=10/12` 会把它们误判成「全网段不可达」。逐组归因确认**只有 `conn_timeout` 起作用**，`timeout` / `banner_timeout` / `auth_timeout` / `global_delay_factor` 全无效；改 30s 后两台都 `ok`（17.66s / 14.73s）⇒ **13/13 覆盖、`backup_only` 归零** |

##### 五条硬结论

1. **`LINK_FEATURES` 硬编码覆盖不足**：56 台实测设备上永远判
   `missing_feature_trap_switch`，即使现场把链路 feature 打开也查不到。
   第二个指令包接入时**必须按固件查字典的 `link_trap_names_for()`**，
   不许继续用这两个常量当全网判据。
2. **「按固件代际做多行指令包」还多一道闸**：同一固件内部语法都会变，
   字典只给代际默认值，**下发前必须逐台读 running config**；
   `trap_readiness.inspect_config()` 仍是逐台判据的出口。
3. **能力自查的解析必须按字典名字、且大小写宽容**：YunShan 的小写形态
   会让精确匹配静默失效（返回 `None` 而不是报错）；本轮已修
   `trap_feature_state()` 为小写比对，字典 `self_check()` 同时报 `case_mismatch`。
4. **只读命令已按代际验过形状**：6 条 `display` 在 13 种固件上被接受；
   `display snmp-agent sys-info version` 有三种回显代际、
   `trap all` 有 27–107 个 feature ⇒ 解析器不许按固定行数或固定表头取。
   **严禁用 `?` 探命令形态**（参数已完整时 `?` 会直接执行，§15.10.1.1 硬事实 7）。
5. **连接超时是命令下发的硬前置**：产品 `enforce_service.connect()` 默认
   `conn_timeout=15` 正好压在慢固件边缘；本轮**未改产品默认值**（会改变全网采集
   节奏，须单独评估），只在字典 `profile.connection` / `min_conn_timeout_for()`
   给出 ≥30s 的结论，后期能力自查与下发必须显式传值。
   **★ 2026-11-07 晚间评估已闭合（`test/2026-11-07-firmware-probe/assess_conn_timeout.py`）：
   不改默认 15s。** 13 种固件各 1 台只建连 + `display clock`：15s 下仅 1 种
   （`V100R006C05`）失败且 30s 下同样失败（TCP 层不通 / 设备离线，与超时无关）；
   5 种慢固件 15s 下「慢但通过」。⇒ 不存在「15s 不够、30s 能救」的实测场景，
   改默认值反而改变全网采集节奏；慢固件场景继续走 `min_conn_timeout_for()` 显式传 30。
6. **本轮没有验证任何写命令**。§21.6.5 步骤 5/6 的门禁判据**不变**，
   `config_pack.PACKS` 仍只有 `trap-target`，`TRAP_TESTED_FIRMWARES` 仍 1/77，
   **第二个指令包仍不注册**。

##### 字典契约（生产模块 `netpulse.firmware_profiles`）

数据文件 `backend/netpulse/firmware_profiles.json` 由
`test/2026-11-07-firmware-probe/build_profiles.py` 从四份普查留档生成、可重建；
不含任何管理 IP 与密钥（定位只用 `switch_id`）。

| API | 契约 |
|---|---|
| `profile_for(fw)` | **精确串**匹配，无前缀/通配；查不到返回 `None`（与固件白名单同一条纪律） |
| `link_trap_names_for(fw)` | 本固件实测的链路 trap 名；未建档返回**空元组**，调用方必须拒绝，不许回退 `LINK_FEATURES` |
| `self_check(fw, trap_all_text)` | 按字典名字、大小写宽容地解析 `Current` 列；`scope` 明写 `NOT an outbound-readiness verdict` |
| `min_conn_timeout_for(fw)` | 本固件实测所需最小 `conn_timeout`；慢固件给 30，**未测过返回 `None`**，不许悄悄回落产品默认 15 |
| `drafts()` | 返回写命令草案 + `hazards` / `blocking_hazards`，**恒** `executable=False` / `verification_pending=True`，不设开关 |
| `coverage()` | 13 种 / 77 台、**13 `live_probe` + 0 `backup_only`**、2 种慢登录、组内不一致的 3 种 |
| `firmware_capability.capability_report(fw, …)` | 只读能力报告：把 `inspect_config()`（配置前置）、`self_check()`（feature 开关）、`write_hazards`（撤销风险）摆在一起；`checks.feature_switch_reversibility` 恒 `fail`，`verdict` 恒 `inspection_only` |

**证据等级**：`live_probe`（本轮真机只读）/ `backup_only`（只有 10-19/10-28 的
配置备份；**本轮已归零，但降级分支仍保留**）/ `not_tested`。`verified_writes`
单独记**历史实跑**（`.26` 单变量、`.27` B4），不与本轮只读普查混为一谈。
所有结论带「截至该次读数」，不是「此刻」。

##### 命令清单（能力自查 / 后期下发）

**只读 6 条**（13 种固件实测被接受）：`display version`、
`display current-configuration | include snmp-agent`、
`display snmp-agent sys-info version`、`display snmp-agent local-engineid`、
`display snmp-agent target-host`、`display snmp-agent trap all`。
`trap all` 一律**整表读回后本地按 feature 分段**，不许用 `| include` 裁
（会连表头与无 feature 名的行一起切掉）。

**写命令 8 类草案**（全部未验证、`executable=False`，逐条代际差异见 NOTES §4.2）：
开/关链路 feature、补/撤 `notify-view`、开/撤全局 `trap enable`、
下发/撤销 `target-host`。四条不可退让的下发纪律：

- **补 `notify-view` 逐字追加到 group 行**，不重写整行（会悄悄改掉别人的
  `privacy` / `read-view`）；撤销用**正向重下发原 group 行**。
- **撤销全局开关不要预设某一形态跨固件可用**：`.27` 的 `undo … feature-name IFNET` 已留下不可再撤的残留行（§21.6.3）；`.26` 实测 `V200R010` 的开关**交互式** `Continue? [Y/N]:`，产品
  `NetmikoChannel.send_config_line()` 答不了 `Y`，命令会被静默取消而哈希不变；
  **11-07 晚间受控实测（`test/2026-11-07-trap-write-67/`，R021C01）进一步证明：正向下发原值
  `snmp-agent trap disable feature-name IFNET` 也未能恢复基线**（见下方风险台账）。
  ⇒ 撤销形态必须逐固件实测，要求零残留时这条命令族不可用。
- **`undo target-host` 的参数形态与正向不同**：只到 `securityname <USER>`，
  不带 `v3 privacy`（§21.6.5 三写法对照表）；照抄正向撤销会失败。
- **`<USER>` 不能写死 `u1`**：`V100R006C05` 是 `u2`；下发命令仍由产品模板
  `TRAP_TARGET.commands()` 生成，不手抄。

##### 写命令风险台账（历史事故实证，**不是待验证项**）

`profile.write_hazards` 随 `drafts()` 一起返回，`firmware_capability` 的
`checks.feature_switch_reversibility` 依此恒判 `fail`。四条都是**已发生过的**事实：

| id | 级别 | 事实与出处 |
|---|---|---|
| `undo_feature_switch_leaves_residue` | **blocking** | 两个固件代际均实证：① `test/2026-10-14-trap-readonly/NOTES.md`（V200R024 事故）：`undo` 使原行消失却**多出 `undo …` 这一行**，再 `undo` 无效；VRP 无「删除某行配置」操作；② 2026-11-07 受控单变量实测（`test/2026-11-07-trap-write-67/`，V200R021C01SPC200 / id=2819）：`undo` 后哈希停在 `1bb335d5…`、重发回显为空，正向下发原值 `trap disable` 也未恢复基线，精确配对形态被拒 `Too many parameters`。恢复路径只剩「不 save 重启」（该台授权重启后 319 秒哈希精确回基线，启动配置全程无 trap 行），生产设备不能为实验重启 |
| `help_probe_can_execute` | **blocking** | 同上：`trap-name` 可选、帮助给了 `<cr>`，于是 `?` 被当回车把命令**真实下发**。能力自查严禁用 `?` 探可 `<cr>` 执行的命令 |
| `global_trap_enable_is_interactive` | caution | `.26` 单变量实验：V200R010 弹 `[Y/N]`，产品 `send_config_line()` 答不了 Y，命令被静默取消而哈希不变（假成功）。撤销形态**没有跨固件通用的安全解**（R021C01 实测正向 `trap disable` 也无效，见上一条） |
| `undo_target_host_shape_differs` | caution | §21.6.5 三写法对照表：撤销只到 `securityname <USER>`，不带 `v3 privacy` |

⇒ **「`undo` 能否撤销 feature 开关」已被否证，且 2026-11-07 晚间受控实测把证据
从「单固件非受控事故」升级为「两个固件代际 + 受控单变量」**：R021C01 上 `undo`
与正向下发原值 `trap disable` 都无法零残留，恢复路径只剩「不 save 重启」（
该台授权重启 319 秒后哈希精确回基线）。要求零残留的第二个指令包**不能包含
这条写命令族**，撤销形态必须逐固件实测。`.26` 是目前唯一零残留的
干净实验台（本轮 `recheck_baseline.py` 复核 running config sha256 仍逐字节等于
`ae6e9018…`、11 行 SNMP、无 target-host / notify-view、`IFNET = off/off`），
在它身上重跑只会永久留下同一条残留且得不到新信息。**本轮 0 条写命令**
（write-67 实验在授权窗口内对第三台设备完成，已闭环并回写本节）。

##### 仍未验证（不许外推）

- 每种固件只抽 1 台；同一固件组内语法已证实会变。
- `snmp-agent trap enable feature-name IFNET` 的**受控**语法接受度、交互确认、
  以及「打开 feature 后链路事件是否真能出站」仍未分离；撤销形态已否证（上表），
  不再列为待验证项。
- 「`notify-view` 已由 `.26` 单变量实测为出站硬阻塞」只覆盖出站那一关，
  **不等于链路事件会发**（§15.10.1.4、§21.6.5 的 11-07 更正框不变）。
- 备份证据停在 10-19 / 10-28，真机证据是 11-07 只读快照，均带「截至该次读数」。

##### 可观测性补齐：`ignored_type` 按源 IP 分桶

`.26` 单变量实验暴露：`ignored_type`（VTY 登录类通知）按设计不落 `trap_events`、
不进 `recent`，于是「哪台设备发过、各发几条」在界面上完全不可见，只能按源 IP
数 `packets_seen` 而误判。本轮在 `trap_stats.TrapCounters` 加分桶计数，
经 `snapshot()` → `publish_counts()` → `read_published()` 落到
`/api/v1/trap/stats` 的 `published.ignored_by_source`；单独一个 Redis 键，
不碰 `mget` 的位置约定。`None` = 旧进程没上报、`{}` = 上报了但没有忽略事件，
两者不许折成同一个形状。分桶**不参与 `reconcile()` 对账**（它是总数的细分），
且不落库、进程重启归零。

---

## 二十二、 为什么不引入 802.1X / RADIUS 判决型改造（2026-10-26 评估定案）

**起因**：「现在全靠主动轮询，能不能引入 802.1X，让交换机主动把设备变动发给服务器？」
**定案**：**可以接，但不按"用主动上报替掉轮询"来做，更不按"让 RADIUS 判决能否接入"来做。**
评估全文与一手材料留档在 `test/2026-10-26-8021x-evaluation/`（该目录按 `test/` 约定可随时清理，判据以本节为准）。

### 22.1 先纠正一个概念：802.1X 不上报，RADIUS 才上报

802.1X（EAPOL）是**认证**协议：supplicant（终端）↔ authenticator（交换机）↔ authentication server（RADIUS）。
交换机只做中继与强制执行，**它不产生"上报"**。真正把终端变动送到服务器的是 **RADIUS**
（RFC 2865 认证 + RFC 2866 计费）：交换机作为 NAS 发 `Access-Request` 与 `Accounting-Request`
（`Acct-Status-Type` = `Start` / `Stop` / `Interim-Update`）。

**推论：要让"交换机主动上报"，NetPulse 必须自己变成 RADIUS 服务器。**
这不是加一个监听器，而是把产品从**旁路观测**改成**串联在接入路径上**——
§二十 第 4 条「不引入第二套协议栈或代理」就是为这类改动设的闸门，本条不予放行。

MAB（华为的 `dot1x mac-bypass` / `mac-authen`）是"客户端不支持 802.1X 时的退路"，
用 **MAC 当用户名与密码**——见 §22.3 的收益边界。

### 22.2 轮轮询不是技术欠债，它是判定模型的前提（最重要的一条）

**本方案的判定核心是"缺席证明"，不是"出现检测"。** §4.5 的 `miss_rounds` 回答的是
「这个 MAC 连续 N 轮没出现在**任何一台**交换机的 MAC 表里 ⇒ 它下线了」。
这证明的是**完备性**，不是新鲜度；完备性只能由一次覆盖全网的成功快照给出。

事件流在原理上给不了完备性：

- Trap 走 UDP，会丢包，Listener 重启窗口内事件永久丢失（§4.1 第 2 条）；
- RADIUS Accounting 同样走 UDP 1813，**Stop 报文丢了就永远不知道终端走了**；
  更麻烦的是**终端直接拔网线、接入交换机断电**这类场景，设备根本来不及发 Stop。

> **★ 故：引入任何主动上报机制之后，轮询都不能停。**
> 能拿到的增量只有「出现」这一半被加速，「消失」那一半仍然只能靠轮询兜底。
> 这与 §4.1「为什么不能只靠 SNMP Trap」是同一条判据，只是换了上游协议，结论不变。

顺带：**"想要精确的变化时刻"这个诉求，本方案已经有答案了**——§4.3 的 `ifLastChange`
（`1.3.6.1.2.1.2.2.1.9`，77/77 台采到）给的是**分辨率 0.01 秒**的时刻，且**完全不依赖 Trap 或 RADIUS**。
**⚠ 2026-11-06 三处限定，引用这句话时必须一并带上**：① 绝对时刻要减去逐台常数 `K`
（`.27` 实测 `K ≈ 285.5` 秒，未标定只能给相对量）；② 这一列只有一个格，
**「断一下又回来」只给最后一次进入当前状态的时刻**，中间那次拿不到；
③ **代码目前没接线**（`IF_LAST_CHANGE` 常量与 `if_change.py` 换算器都在，但采集不读这列、库里没列）。

### 22.3 分层与收益边界

| 层 | 做什么 | 接入结果 | 定案 |
|---|---|---|---|
| L0 | §21.6 的 Trap destination 下发 + §3.2 接收 | 不变 | 已在计划内，**保持三期**（Trap 只加速"出现"，且实测 `.27` 不发） |
| **L1** | **MAB-as-event-source**：NetPulse 做 RADIUS，MAB 请求**恒返回 Accept**、不改 VLAN，只消费 Accounting 事件 | **不变**（fail-open） | **唯一值得评估的一层**，三条闸门见 §22.5 |
| L2 | MAB + 动态 VLAN 授权（未登记者进隔离 VLAN） | **变** | **不做** |
| L3 | 完整 802.1X（EAP-TLS，终端装证书/客户端） | **变** | **不做** |

> **★ L1 的收益边界必须写死：MAB 不会让识别更可信。**
> MAB 的识别键是 MAC，本方案的识别键也是 MAC——**同一份不可信的证据**。
> L1 的唯一增量是「更快知道」，不是「更可信」。要"更可信"只有 L3 的证书（EAP-TLS），
> 而 L3 在本现场不可行（§22.4 第 3 条）。**不许把 L1 包装成"安全能力增强"。**

### 22.4 不做 L2 / L3 的六条判据

1. **直接违反不可回退约束第 ① 条**：默认动作是 `alert`，**永远不要引入默认阻断**。
   L2/L3 的未认证状态就是默认阻断，且比 `shutdown` 更彻底——`shutdown` 至少终端进过 MAC 表、
   有 `block_records`、有解除接口；802.1X 未认证则是**从一开始就进不来、学不到、也产生不了告警**。
   "先看得见、再决定阻断"被反转成"看不见就进不来"。
2. **会把现有采集链路自己废掉**：三通道、`miss_rounds`、白名单、端口角色、误判抑制全部建立在
   "看得见"之上。严格认证后未通过者不进 MAC 表，**§4.3 主通道直接失去输入**——一期 + 二期成果一并拆掉。
3. **本现场有实测反例**：2894 `GE0/0/30`（`link_type=access`，`access_vlan=179`）的 LLDP 对端是
   **非网管 PoE 交换机 `DS-3E0510P-110W-E`，口上挂 6 个 PoE 摄像头**（§5.1，2026-10-26 拍板为 `downlink`）。
   华为 S300/S500/S2700/S5700/S6700 V200R023C10 配置指南原文：
   *"802.1x认证场景中，如果使能802.1x认证的交换机和用户之间存在二层交换机，
   则需要在二层交换机上配置802.1x认证报文二层透明传输功能，否则用户无法认证成功。"*
   **非网管交换机配不了透传 ⇒ 那 6 个摄像头在 L2/L3 下直接掉线**；而这正是 §5.1 特意保护的对象。
   海康摄像头不采集、不支持 supplicant（§1.6、§九）；打印机、哑终端同理（§5.6）。
   **终端侧不可行是硬伤，L3 做不到全网覆盖。**
4. **可用性**：RADIUS 挂 ⇒ 全网新接入被拒。逃生机制存在
   （`authentication event authen-server-down action authorize`，及 `authen-fail` /
   `pre-authen` / `client-no-response` 的优先级链），但两点不成立：
   ① **逃生 = 放行 = NAC 失效**，故障时表现与今天一样；
   ② 华为 CloudEngine S5700/S6700 V600R022C00 文档原文：*"对于有线用户进行802.1X认证，
   当RADIUS服务器Down时，**某些客户端新上线时无法拥有逃生权限**"*。
   对照 §2.4：**Redis 不可用时本方案"读可降级、写必须拒绝"**——
   一个连 Redis 抖动都要停下发的产品，不适合放在"全网能否上网"的位置上。
5. **数据准备未就位，而失误代价高一个数量级**：白名单当天才从 293 条扩到 910 条、
   1888 个 `user` 口待人工确认。`apply` 误判的代价是"误关一个口"（有记录、有解除接口、有误判标记）；
   L2/L3 误判的代价是**"这栋楼的人上不了网"**，且没有对应恢复入口。
6. **切换 NAC 模式可能要重启设备**：同一份华为文档原文——*"V200R007C00及之后版本，
   传统模式与统一模式相互切换后，设备会自动保存配置文件并重启"*（缺省模式自 V200R005C00 起为统一模式）。
   本现场 12 种固件里 11 种是 V200R007C00 之后。另 **407（`V600R023C00SPC500`）是 YunShan OS、不是 VRP，
   且一个 access 口都没有**，不在适用面内。

### 22.5 若将来要做 L1，必须同时满足的三条闸门

1. **恒 Accept**：`Access-Request` 一律返回 Accept，**不返回任何 VLAN / ACL 授权属性**，
   接入结果与今天完全一致（fail-open 语义）。
2. **设备侧配逃生**：逐台 `authentication event authen-server-down action authorize`，
   逃生权限 = 现有 VLAN，即"故障即回到今天"。
3. **轮询不停**：Accounting 事件**只作加速输入**，**不进 §4.5 的 `miss_rounds` 结算**。
   `source_channel` 已有 `trap/poll/scan` 三值（§7.3）；若要落事件就扩这一列，
   **不得为事件流另建第二套真相源**。

### 22.6 前置必测项（挂 §十五，实测前不得写成确定值）

本现场 12 种固件的下列事实**均未在真机上实测**，任何设计都不得先假定：

- 逐台 `display authentication mode`（统一 / 传统）——确认有没有需要切换模式因而要重启的设备；
- 12 种固件各自的 NAC 能力是否可用（尤其 `V100R006C05` 与 `V200R008C00SPC500`）；
- 单个接入口的 MAB 实测：Accounting Start/Stop 是否带 `Framed-IP-Address`；
- `NAS-Port-Id` 报出的端口名格式，是否等于 §5.6 第 ⑥ 条要求的"设备接口视图里的那个名字"
  （**407 要短名 `GE1/0/1`、2815 要全名 `GigabitEthernet0/0/18`**，错一口整条链就废）；
- `authen-server-down` 逃生在这批固件上的实际生效范围。

**潜在收益（明确标注为"待实测"，不是承诺）**：Accounting 若带 `Framed-IP-Address`，
可补上 §5.3.1 里"终端 IP 286/293 靠 `l3_reverse` 反查、地址可能已漂走"这块短板；
终端主机名（`device_ledger.hostname` 至今 **0/930**）同样有可能从 DHCP snooping 绑定表补上。
**这两条在实测前不得写进任何设计。**

### 22.7 syslog 事件源评估（2026-10-30，**未拍板**；**2026-11-04 增量复核后判据见 §22.7.1**）

**起因**：「交换机自己的 syslog 里有没有『端口有设备接入 / 离开』的事件，能不能比轮询更快？」
评估全文与一手材料留档在 `test/2026-10-30-syslog-eval/`（可随时清理，判据以本节为准）。

**结论：能，但增量只在「接入」一侧，而且它不是"加一个监听器"——是给 77 台设备开第三条写路径。**
判据与 §22.2 完全一致：事件流给不了完备性，**轮询不能停**；syslog 只是又换了一个上游协议，结论不变。

**三个可用信号**

| 信号 | 日志 / 命令 | 缺省状态 | 语义 | 延迟 |
|---|---|---|---|---|
| A 端口链路翻转 | `IFNET/4/IF_STATE`、`IFNET/4/PHY_UPDOWN`、`IFNET/5/LINK_UPDOWN`（**实际哪一种按固件**）；外发需 `info-center loghost` | 日志本身默认产生 | 链路 up/down，**不是"终端在 / 不在"** | 秒级 |
| B MAC 学习 / 老化通知 | 接口视图 `mac-address notification { aging \| learning \| all }` **或** `mac-address trap notification { aging \| learn \| all }`（**两支，按固件**），检查周期缺省 10 秒 | **逐接口、缺省关闭** | 某个 MAC 被学到 / 老化掉 | 接入 ≤10 秒；离开 ≈300 秒 |
| C MAC 漂移 | `L2IFPPI/4/MAC_MOVE_WARN`、`L2IFPPI/4/MAC_FLAPPING_ALARM` | 需另开 flapping 检测 | 同一 MAC 换口 / 环路，**不是普通接入离开** | — |

**延迟对照**（现网 `P=150`、老化 300 秒、`offline_miss_rounds = ceil(300/150)+1 = 3` 轮）

| 场景 | 今天 | 接 A | 接 B |
|---|---|---|---|
| 未授权终端插入 | 最坏 **150 秒**（等下一轮），平均 75 秒 | 秒级唤醒 + 一次单台采集 ≈ **10–30 秒** | ≤10 秒 + 单台采集 |
| 终端断电 / 拔线 | `miss_rounds` 3 轮 ≈ **450 秒** | 秒级**唤醒**，但端口 down ≠ 终端离线（休眠 / 省电 / WoL 都保持链路） | ≈300–310 秒 |
| 终端静默老化 | ≈450 秒 | 无改善 | ≈**300–310 秒**（快约 140 秒） |

**成本差是决定性的**：A 是**每台一条全局命令**（77 条）；B 是**逐接口**开启（全库 2469 个口，还会给每台配置加一段、给日志加一份"每 MAC 一条"的洪峰），而离开只快 140 秒——**所以推荐 A，不推荐 B**。

**推荐形态（A）**：syslog 只做**唤醒器**，与 §3.2 的 Trap 同一角色——收到某台的端口 up 事件，把这台标记为"该采一次"，在空闲窗口跑**一次单台采集**，并**替代该台在下一轮的名额**（不是叠加）。判定仍然只建立在 SNMP 表上：`settle` 只在 `current_switch_id ∈ success_ids` 时推进 `miss_rounds`，所以单台轮天然不会给其它台的 MAC 加一（`settlement.py` 第二个循环）。

**三条硬约束（落地前必须满足）**

1. **轮询不停**（§22.2）。事件丢一条只是少一次加速，不影响正确性。
2. **唤醒采集必须拿跨进程轮次锁**（§2.5.2、§4.5）：与 beat 轮重叠会让同一轮数据被算两次；拿不到锁就**合并等待**，不并发。**并且"单台轮"是动判据地盘的改动**——目前没有任何入口构造单台轮（`manual_collect` 只跑整轮），改目标集合必须配反向用例，钉住"单台轮不给其它台的 MAC 加 `miss_rounds`"。
3. **防自激环**（§3.3 第 5 条）：我们自己下发 `shutdown` / `undo shutdown` 会产生 IFNET 日志，再唤醒自己的采集。必须按 per-host 锁名单丢弃。

**七条风险**：① `info-center loghost` 是配置下发，与 §21.6 同类，要有同样的显式动作与回退；现场很可能已有日志服务器，先读 `display info-center loghost`。② `info-center` 缺省把 informational 及以上**全模块**发往 loghost，不收敛就是"把全网日志倒进 NetPulse"，收敛则要逐模块写 `info-center source`。③ UDP 514 无确认、无序号、可伪造——接收端要按源 IP 白名单，且**用接收端时间排序**（设备时钟不同步）。④ 唤醒风暴：上下班端口翻转成片出现，需按台合并 + 最小间隔 + 全局预算。⑤ 接口名短名 / 全名陷阱（§5.6 第 ⑥ 条），对不上不报错、只表现为"事件无效"。⑥ `[OCTET]` 字段布局无公开定义，解析器必须等真机样本。⑦ 与 §27 告警通道**不是一回事**：那是外发，这是入站，不复用 `alert_channels`。

**待拍板（四项）**

1. **做不做**：推荐**先只做 §15.12 的只读核实 + 一台实验机采样**，不承诺功能。
2. **信号范围**：推荐只 A（端口 up/down），B 不做。
3. **77 台的 `info-center loghost` 谁来配**：产品下发（新增写路径，风险同 §21.6）还是运维手工（简单，但换 IP 要重配、状态不可知）。**这是最大的非技术问题。**
4. **接收形态**：复用宿主机 rsyslog 管道还是进程内 UDP 监听；514 是否与现有日志采集平台冲突。

**§1.6 参照核查**：本轮只核了表内**唯一有 syslog 能力**的 LibreNMS——它的 syslog 不是自己实现，由外部 `syslog-ng` / `rsyslog` 监听 514，再按固定分隔模板 `$HOST||$FACILITY||$PRIORITY||$LEVEL||$TAG||$TS||$MSG||$PROGRAM` 逐条管道给 `syslog.php`（GPL-3.0，只读文档）。**可借的只有"外部接收 + 固定分隔后交给应用"这个结构**，不借它的"全量入库"（那正是要避免的日志洪流）。表内其余项目在本仓库已有留档里都只有 Trap / 轮询，没有 syslog 事件源。**本轮没有逐项核这些上游现在有没有新增 syslog 能力**——若拍板落地，须补核并写进 §1.6 表。

#### 22.7.1 2026-11-04 增量复核（**结论：syslog 不做；先量"降 `P`"**）

留档 `test/2026-11-04-syslog-admission-eval/`（只读查库 + 官网逐版本核对，**未连设备、未下发任何命令**）。
上面那节的**三条主要前提今天已经反转**，判据以下述为准，上面那节保留是为了记"当时为什么那么判断"。

**① 「单台轮是动判据地盘的改动、目前没有任何入口构造单台轮」——已过时。**
2026-11-03 起采集是**逐设备排程**（§2.5.2）：每台在 `netpulse:collect:due` 有自己的 due，派发器每 10 秒投一次
`collect_dispatch`。"唤醒一台" = **把它的 `due` 分数改到过去**，走的就是天天在跑的正常路径，
不碰 barrier、不碰 `miss_rounds` 结算。上面要求的"唤醒要**替代**该台下一轮名额、不是叠加"**已免费成立**：
`Scheduler.finish()` 写的是 `next_at = claim.started_wall + max(P, 本轮耗时)`，一次唤醒把锚点前移、本轮名额就用掉。
**但连续唤醒仍会抬高该台总次数**（每台最小间隔 `m` ⇒ 每小时多 `3600/m` 次），所以 §3.3 第 2 条
"距最近一次 MAC 采集不足 60 秒直接丢掉"**必须真的接上，不能只写在文档里**。
现状缺口：`collect_urge` 只有**全局**催采一个键，**没有 per-switch 催采入口**——这是任何事件源唯一的代码增量。

**② 「现场很可能已有日志服务器」——已由库里 `config_backups` 原文证实，且比预想更硬。**
77/77 台都有人工触发的 `display current-configuration` 原文（备份时间 2026-10-19 02:02:30 ~ 10-28 01:53:49，
**是一次性批量备份、不是持续刷新**，读它只能当"当时的配置形态"，不能当"此刻"）：

| 命中 | 台数 | 原文（IP 脱敏） |
|---|---|---|
| 已配 `info-center loghost` | **51 / 77** | `info-center loghost <ip>`（共 54 行，**只有 3 个不同目的地**；49 台 1 条、818 有 2 条、111 有 3 条） |
| 已配源接口 | 51 | `info-center loghost source Vlanif<NNN>` |
| **日志主机通道被显式收到 warning** | **51** | `info-center source default channel 2 log level warning`（51 台一字不差） |
| 全局关信息中心 | 0 | 无 `undo info-center enable` |
| 已开 MAC 变化通知（两支任一） | **0** | 无 |
| 已配 `snmp-agent target-host` | **0** | 只有 1 台一条裸 `snmp-agent trap enable feature-name` |

⇒ **日志流已经属于别人**，NetPulse 只能是第 2~9 个 loghost（华为文档：一台最多 8 个日志主机，
V100R006 / V200R013 / V200R024C00 三套命令参考逐字一致）。**上面"待拍板"第 3 项（谁来配 loghost）
的性质随之改变：问题不再是"要不要给 77 台开一条新输出"，而是"要不要挤进一条已经在跑的流"。**

**③ 「两支命令的适用系列都不覆盖本现场主力」——不成立，且解开后的方向是坏的。**

- 现场用的是 **`mac-address trap notification { aging | learn | all }`**（关键字是 `learn`）。
  依据《案例适用的产品和版本说明》EDOC1100407954：**S5735S-L1/L2、S5735S-S-X、S5735-L1/L2、S5720S-LI、S500**
  归入「S300/S500/S2700/S5700/S6700/S7700 共用一套」这一族，版本含 V200R021C01、V200R021C10、V200R022C00、
  V200R024C00——**盖住现场 77 台里的 66 台**；该族命令参考（EDOC1100213108，V200R024C00 的 EDOC1100407960 逐字）
  里有 `mac-address trap notification`，**同目录没有 `mac-address notification` 那一页**。
  `mac-address notification { aging | learning | all }` 属 **CloudEngine 新平台族**（S6780-H / S6750-H /
  S6730-H-V2 / S5755-H / S5732-H-V2，EDOC1100411508），与本现场无关。
  逐口/缺省/周期三条成本照旧：**接口视图、缺省未使能、覆盖式命令、VSI 内表项不告警**，
  系统视图 `mac-address trap notification interval` **缺省 10 秒**（10~600）。
  仍取不到文档的：`V200R008C00SPC500`（1 台，官网无该版本在线文档）、`V100R006C05`（3 台 S2700，
  该版命令参考**无此命令页**——负向证据，仍需真机 `?` 核）。
- **该事件的官方口径是"告警/Trap"，不是日志**：`snmp-agent trap enable feature-name l2ifppi
  trap-name hwmactrapalarm` 原文"方可产生告警，并**通过 SNMP 将生成的告警上送给网管**"（EDOC1100064951 / V200R013）；
  `L2IFPPI/5/MACCHANGE_TRAPINFO` 在多版《日志参考》的 L2IFPPI 清单里**查不到**，只有论坛帖。
  本地 MIB 一手对得上：`hwMacTrapAlarm NOTIFICATION-TYPE`（见 §4.1 更正框）。
  > **不许引用错位**：SNMP 章那句"SNMP 协议仅支持向网管发送 Trap 告警信息，不支持发送 Log 日志信息"
  > （EDOC1100276706 V200R022C00 / V200R024C00 / V200R024C10 三版同句）**说的是通道 5 `snmpagent` 这个输出方向**，
  > **不能外推成"MAC 变化事件不会发 syslog"**。撑起后一句的是"它是 NOTIFICATION-TYPE"这一条。

**④ 现场那道级别闸足以单独否掉 B 走 syslog。** 通道号语义已由**三份**华为文档互证（本节此前没写）：
**通道 2 = `loghost` = 日志主机**（EDOC1100407960《info-center channel》表 1、EDOC1100409148
《info-center monitor channel》参数表"输出方向为 syslog 服务器"、EDOC1100559988 V600R025C10 配置指南表 6-4
"可以接收 Log 信息、Trap 信息，不可以接收 Debug 信息"；**通道 4 才是 logbuffer**）。
按"日志 ID 中间那位就是 severity"这一常规（`IFNET/4/IF_STATE` 的 4 = warning，`L2IFPPI/5/…` 的 5 = informational）推：
**端口 up/down 能过这道 warning 过滤（⇒ A 信号很可能已经在往那 3 台日志服务器流），
MAC 学习/老化事件则被挡住**——要收 B 就得把 `info-center source default channel 2` 的级别抬到 informational，
而那行是**全局缺省行**，抬它等于**把全网 51 台送往现有日志平台的日志量一起放大**。
**这是动别人的采集面，不是动自己的。**

**⑤ 顺带纠掉三条抄错的写法**（原样留在上面那节会误导后人）：
`IFNET/5/LINK_UPDOWN` 与 `IFNET/4/PHY_UPDOWN` **不是华为的日志名**（前者是 H3C 写法），
华为是 `IFNET/4/IF_STATE` + `IFNET/4/LINK_STATE`（V200R011C10 EDOC1000178147、V200R021C00/C01、
V200R023C00、V200R024C10 EDOC1100459413 四版逐字相同）；逐模块收敛的正确语法是
`info-center source { default | module-name } channel { channel-number | channel-name }
[ log { state { on | off } | level severity } | trap { … } | debug { … } ]`，
上面写的 `info-center source IFNET loghost level …` 是 **H3C 形态**。
另：`info-center loghost` 可指定 `port <1-65535>`——**这一条顺带解掉"514 是特权端口"那个部署包袱**
（Oxidized 那段 `setcap cap_net_bind_service` 注释就是为此而写）。

**⑥ 与 Trap 对照之后，syslog 没有独有收益。** 两个信号都能表达成"某台的 due 提前"，差别只在设备侧写什么、接收端信什么：
A 信号 Trap 的 varbind **直接给 `ifIndex`**，**不碰 §5.6 第 ⑥ 条那个短名/全名坑**（现场原文 `interface` 块名
V100R006 是 `Ethernet0/0/1`、VRP 主力是 `GigabitEthernet0/0/1`、YunShan 是 `GE1/0/1`——日志文本里到底哪种必须实测），
而 §21.6 走 **INFORM 有应答与重传**、UDP syslog 无确认可伪造；Trap 的命令形态**已在 `.27` 真机核过**，
`info-center loghost` 一条都没核过；现场 0 台配 target-host（SNMP 上报方向是空的），51 台已配 loghost（要挤）。
**⇒ A 用 Trap 严格优于 syslog；B 只有 Trap 形态、没有 syslog 形态。**

**⑦ 真正该先做的是"降 `P`"——这是 2026-11-04 之后才出现的选项。**
prefork + 引擎复用之后，库里近 400 条 `collect_switch` 实测**单台耗时中位 4.65 秒 / P90 10.89 / 最大 28.52**，
基线槽位需求 `ΣT/P = 77 × 4.65 / 150 ≈ 2.4`（**`W=10` 的约 24%**）。于是：

| 手段 | 最坏发现延迟 | 槽位（中位口径 / P90 口径） | 动设备配置 |
|---|---|---|---|
| 现状 `P=150` | 150 秒 | 2.4 / 5.6 | 否 |
| **`P=90`** | **90 秒** | **4.0 / 4.9** | **否** |
| `P=60` | 60 秒 | 6.0 / 7.3 | 否（但已贴容量上界，须实测） |
| Trap 唤醒（§4.2 + §21.6） | 事件 + ≤10 秒派发 + 4.65 秒采集 ≈ **15~30 秒** | 视洪峰，受 §3.3 第 2 条夹住 | 是（已设计、已真机核过命令） |
| syslog 唤醒 | 同上 15~30 秒 | 同上 | 是（未真机核过，且要挤别人的流） |

**降 `P` 不改判定、不碰设备、不新增组件，却把最坏延迟直接砍到 90 或 60 秒。**
代价要认：§4.3.9 的旁路列分档是按**轮数**定的（T1 描述 5 轮、T2 ARP 10 轮…），`P` 一变这些档的**绝对周期同步缩短**，
`interval_state` / 停摆阈值 / 覆盖率分母都按实测间隔现读，改完要一起复核。

**⑧ §1.6 补核（还上面留的那笔债，全部核完）**：

| 项目 | 收 syslog / trap | **收到之后用来做什么** |
|---|---|---|
| **LibreNMS** | 都有（外部守护管道） | syslog → **入库展示 + 定时评估告警规则，不触发轮询**；trap → 直写端口 `ifOperStatus` + 现跑规则，**也不触发轮询** |
| **Oxidized** | **有 syslog 示例件** | `extra/syslog.rb` 监听 514，匹配 `%SYS-5-CONFIG_I` / `UI_COMMIT:` 等配置变更行后调 `RestClient.next` **把该节点提到下一次抓取**——**"syslog → 单台即时抓取"的同型先例**（语义是配置备份，opt-in 示例件） |
| **PacketFence** | trap 有；syslog 有 parsers | MAC trap → 更新 locationlog + VLAN 分配；linkUp trap → **当场对该口 SNMP 读**（"trap 当信号、SNMP 读作校验"）；但**Huawei 机型文档通篇零 trap** |
| Netdisco | **都不能** | trap 接收至今在官方 wishlist 未实现（与 2026-10-14 那次核查一致） |
| **ntopng** | syslog 有、trap 无 | Lua Syslog Checks → 告警/富化，**不改端口状态** |
| FreeNAC | 无 trap；syslog 只解析自家日志 | 官网已成域名停放页 |
| NetBox / Celery+Redis / ntc-templates | 无设备侧事件源 | — |
| PySNMP 7.1.30 | 只有 `ntfrcv` 协议原语 | "收到之后做什么"全由调用方写（与 §3.2 已记录一致） |
| SolarWinds（商业参照） | 都收 | **Log Viewer 展示与告警素材**；**无任何官方页说 trap/syslog 触发重轮询**；现行官方 "fast poll" 只剩计数器 rollover 后 20 秒重采样（"失败后 120 秒密集重试"属 2020.2.6 **逆向材料**，引用须带版本与方法） |

**业界口径**：syslog「入库展示」是普遍形态；拿事件驱动采集侧只有三型——LibreNMS 的 trap→直写端口状态、
PacketFence 的 trap→逐口 SNMP 兜底、Oxidized 的 syslog→单节点即时抓取。**没有成熟项目用 syslog 触发一次完整周期采集。**

**修正后的推荐与待拍板（取代上面那四项）**

1. **判定侧不变**（§22.2）。**syslog 这条写路径不做。**
2. **先排期做 `P=90 / 60` 的容量实测**（纯读 + 改 `backend/.runtime/collect_replicas.json`，需人工确认；
   **建议 `W` 与 `P` 一起看**，别只改一个数）。
3. `P` 降到底仍不满足需求，再按 §4.2 + §21.6 做 **Trap/INFORM**（只 A 信号；B 仍不采用）。
   代码增量只有一处：**per-switch 催采**。
4. **唯一能让 syslog 重新有价值的条件**：现有日志平台所有者愿意把 IFNET 流**转发一份**给 NetPulse——
   那是"借数据"，不给设备新增 loghost、不动级别过滤。代价与合规另议。
5. 待拍板三项：② 的排期 / ③ 是否进三期 / 是否向运维询问那 **3 个 loghost 目的地是谁的、
   通道 2 限 warning 是否刻意为之**（**只问，不改配置**）。

---

## 二十三、 可靠性与失效影响面（2026-10-26 评估）

评估全文留档 `test/2026-10-26-reliability-evaluation/`（按 `test/` 约定可随时清理，判据以本节为准）。
本次**只做代码与文档核对，未连设备**。

### 23.1 失效方向是单向的：只朝"少做"倒

本节要留下来的是这条结论，而不是那张表：**本方案所有失败路径都收敛到"不动手"这一侧。**

- 采集失败 / 丢弃 / 超时 / 不可达 ⇒ `miss_rounds` **不增不减**，不刷新 `last_collect_time`（§3.1、§4.5）；
- Redis 不可用 ⇒ **读可降级、写必须拒绝**——没有跨进程锁就不能下发（§2.4）；
- per-host 锁续租失败 ⇒ **停止写设备**（§2.4）；
- 端口角色不是 `user`、`unknown`、`suspect_cascade`、`skipped_not_access`、
  `skipped_port_name_mismatch`、固件不在白名单 ⇒ 一律**不投递、不下发、只写 `detection_events`**（§5.2 第 4 条）。

**所以"NetPulse 挂了"不会误伤网络。** 副作用是它会**少做**——少做的那部分靠 §23.4 的哨兵发现。

### 23.2 爆炸半径有硬上限

`checks.MAX_BLOCKS_PER_SWITCH_PER_ROUND = 5`：**同一台交换机同一轮最多投递 5 个阻断决策**，
超出只写 `skipped_quota` 告警。叠加角色护栏（只有 `role = user`）与策略覆盖面之后，
单轮实际阻断口数远低于「65 台 × 5」。**这是按端口数封顶，不是按信心封顶。**

另有两道自动停火：

- **误判自动停火**：同一 `policy_id + switch_id + port_ifindex` 上连续 3 次被标误判
  （阈值可被策略的 `max_consecutive_false` 覆盖）⇒ 自动把该端口标 `enforce_suppressed`，
  **只改端口，不改策略动作**（`false_positive.py`）。
- **人工停火**：`enforce_suppressed` 可人工置位；`ENFORCE_MODE` 三档默认 `off`，**不设就不连设备**。

### 23.3 组件挂掉的影响矩阵

部署是 6 个独立组件：api / worker-collect / worker-enforce / beat / trap-listener / nginx。

| 挂掉的组件 | 对网络数据面 | 对管控能力 | 是否误伤 |
|---|---|---|---|
| nginx / api | **0** | 界面与 API 不可用；**worker 独立，采集与阻断照常** | 否 |
| worker-collect | **0** | 台账停止刷新、不再发现新终端；`miss_rounds` 不动 | **否**（不推进 = 不会把在线终端判成离线） |
| worker-enforce | **0** | 不再新增阻断；**已下发的阻断保持不变** | 否 |
| beat | **0** | **采集完全停止**：派发器由 beat 投递，`due` 不再被消费，催采也没人处理 | **否**（不推进 = 不会把在线终端判成离线） |
| enforce worker | **0** | 不再新增阻断；已下发的不变 | 否 |
| Redis | **0** | 采集降级为进程内锁仍可跑；**阻断下发被拒绝** | 否 |
| 达梦 DM8 | **0** | 无法落库与结算，阻断计划无法生成 | 否 |
| trap-listener | **0** | 丢掉"唤醒"这一路；判定本来就建立在轮询快照上（§4.1、§22.2） | 否 |
| **全部挂** | **0** | **唯一问题：挂之前已 `shutdown` 且未解除的端口，解除入口不可用** | 否 |

**唯一真实的网络面影响**：已下发且未解除的 `shutdown` 端口。恢复两条路，
其中第二条已在真机上动态验证过：

1. 运维 SSH 手工 `undo shutdown`（**必须用 §5.6 第 ⑥ 条的设备接口视图端口名**——
   407 要短名 `GE1/0/1`、2815 要全名 `GigabitEthernet0/0/18`，写错直接 `Wrong parameter`）；
2. **重启那台交换机**——§15.4 已动态验证：下发 `shutdown` 且**不保存配置** ⇒ `reboot` 约 120 秒后
   SSH 恢复 ⇒ 端口**精确回到基线**。这是本方案最强的一道兜底，也是阻断任务一律不许 `save` 的理由（§5.2）。

### 23.4 最危险的失效不是宕机，是"陈旧"

宕机看得见，陈旧看不见。超过 `2 × P` 会写 `collect_stale` 事件（`collect_health.py`），
前端也有「采集过期」文案——**但全代码库 grep `webhook` / `smtp` / `notify` / `notification`
零命中，没有任何主动通知出口**，只有人主动打开告警页才会发现。

这与 §4.3 那条「成功的空表会静默把在线终端打成离线」是同一族问题：**错在没人看见，不是没记录。**

### 23.5 三个缺口（按性价比排序）

1. **已阻断端口缺「离线解除卡片」**：`block_records` 的每一行应直接给出恢复命令原文 +
   交换机 IP + **设备视图端口名** + 「未保存配置，重启可复原」。只在展示层改动，
   把"NetPulse 挂了但端口还关着"从事故降级成手册操作。
2. **静默失效要有主动出口**：至少页头横幅（任一设备超过 `2 × P` 即显示），webhook 列为后续。
   判据与 SolarWinds NPM 同向（它把持续轮询错误 10 分钟转成 Critical 状态）。
3. **投产前用 `dry_run` 复核两道闸**：`enforce_suppressed`（含误判自动置位）与 9 条固件白名单
   在 `apply` 下真的生效。二期投产是从 `off` 切 `apply`，先按 §5.2.1 逐台开。

### 23.6 与 §二十二 的互相印证

§22.4 第 4 条「RADIUS 挂 ⇒ 全网新接入被拒」，本节给了它的正面实证：
**旁路架构下"NetPulse 挂了"对网络数据面的影响恒为 0（矩阵八行全是 0）；
一旦改成 RADIUS 判决型，同一个"挂了"就变成全网新接入被拒**，且逃生等于放行（NAC 失效），
华为文档还明写某些客户端拿不到逃生权限。

**这条必须留在文档里**：否则后人容易把"轮询慢、要等 `P` 秒"当成纯缺点，
进而换一个把故障面放大到全网的方案。**旁路 + 默认 `alert` 换来的不只是"不误伤"，
还有"这个系统自己不可靠时也不会连累网络"。**

---

## 二十四、 拓扑图生成与 Visio 导出（2026-10-28 评估定案）

> 评估全文与查证记录：`test/2026-10-28-topology-eval/`。本节是定案口径；实现开工时以本节为准，
> 冲突时回改本节并记 `CHANGELOG.md`。属**三期「LLDP 拓扑展示」的落地设计**，只读功能，不碰设备、不写库。

### 24.1 需求（四条硬要求）

1. **以选中交换机为根推导**：点哪台从哪台开始（BFS 子图），不是全网平面图。
2. **页面展示**：交互式图，点节点换根、悬停详情、层级布局。
3. **导出微软 Visio 格式**：目标 **`.vsdx`**（Visio 2013+ 的 OPC/XML 格式），不生成 `.vsd`（二进制）也不走 `.vdx`（新版支持度未核，不猜）。
4. **节点带交换机 IP；连线带上下联接口信息**：节点文本 = 名称 + `switches.ip_address`；边标签 = 两端接口名（`本端口 ↔ 对端口`）。

沿用 §十二 既定展示语义：节点标注采集时间、孤儿链路虚线 + 低置信度、`lldpRemPortId` 形态校验不过的不显示为端口名。

### 24.2 技术栈定案

| 层 | 选型 | 许可 | 定案理由 |
|---|---|---|---|
| 推导 | 后端 Python 新增 `topology_service`，复用 `trunk_path` 的 BFS/新鲜度语义 | — | `FRESH=60min`、`MAX_HOPS=8`、等长最短路的纪律与 §二十一 同源，不另起一套 |
| 页面 | Vue 3 + Element Plus（既有）+ **vis-network** | **Apache-2.0 OR MIT**（核 package.json `(Apache-2.0 OR MIT)`） | 与 §三 既有行一致，本次核实无硬伤、维持；`layout.hierarchical.sortMethod='directed'` 按边方向定层（有根树）；`edges.label` 原生边文本；`nodes.label` 多行（名称+IP）；**standalone UMD 免构建**，契合无构建前端；几千节点内流畅，本场景单点子图几十节点 |
| Visio 生成 | 后端 Python **`vsdx` 库（BSD，PyPI 0.6.1）+ 自备模具模板** | BSD | 纯 Python、模板驱动（`Shape.copy()` 复制 master → 设 `text`/`x`/`y` → `save_vsdx()`）。**2026-10-30 修订**：原定用库自带 `Media().rectangle` / `straight_connector`，导出物是「矩形 + 直线」，与客户参考文件（Visio 内置「基本网络图」模具）观感差距明显。现改为**自备模板** `backend/netpulse/templates/topology-template.vsdx`（从客户提供的 `工控网拓扑.vsdx` 一次性生成：保留 16 个微软模具、页面上只留 1 个交换机母本 + 1 根动态连接线母本），节点复制 Switch 组、连线**手工胶接**（库的 `Connect.create()` 写死用自带模板的直线连接线，对已有模具的文件会走进带 todo 的坏分支，见 §24.5） |
| 布局 | 后端算树坐标（y=层深、x=层内序），页面与 Visio **共用同一份坐标与文本函数**；**人工校准基线优先** | — | Visio 侧没有布局引擎；两套实现必然画出两张不一样的图。**实现补充（2026-10-28）**：坐标随契约下发（`nodes[].x/y`），页面乘像素系数、导出乘英寸系数；**页面上必须关掉 vis-network 的 `layout.hierarchical`**——它会在初始化时按自己的算法重排 y 与层内 x，把下发的坐标覆盖掉。**2026-10-30 修订**：`layout()` 的算法布局是**兜底**，不是唯一来源——人工在 Visio 里整理过版面并上传回写后，契约带 `layout` 块（英寸坐标），导出与页面都改用它；未被基线覆盖的节点按算法坐标整块排在校准区下方（§24.7）。算法布局本身仍是纯函数且确定性不变（`test_layout_is_deterministic_and_shared` 保留） |
| 兜底 | drawio XML 导出（借 netbox-topology-views 语义） | Apache-2.0 | PoC 不过时的降级路径；PNG 截图不算交付 |

**不采用**：AntV X6（图编辑引擎定位过重，且 npm 有供应链污点版本 3.2.73/3.2.74——引任何第三方包一律锁版本进 `vendor/`）；cytoscape.js（备选，节点定制不如 vis-network 直接，无硬伤不换）；手写 VDX（新版 Visio 支持度未核）；Aspose.Diagram（商业授权）。dagre/elkjs **暂不引入**，§十二「大规模外接」原语义保留，>200 节点再议。

依赖锁定口径照 §1.6：vis-network 的 UMD 进 `vendor/npm`（tgz），vsdx 的 wheel 进 `vendor/wheels`，锁版本不锁 CDN。

### 24.3 推导规则（R1 的落地）

- **边来源**：`lldp_neighbors` 中 `matched_switch_id` 非空的行 → 无向边 `(switch_id, matched_switch_id)`。本端口名经 `local_port_ifindex` join `switch_ports`；对端口名用 `remote_port_id`（形态校验见 §十二）。
- **从 root BFS**：`hops` 参数（借 Netdisco「Neighbor Hops」语义——2026-10-28 核官方 wiki `Network-Map`：地图默认只显示 parent device 及其一跳邻居，`Neighbor Hops` 控制往外推几跳，`Neighbor Cloud` 取全部可达），**默认 3**，上限 8。60 分钟新鲜度过滤沿用 `trunk_path.FRESH`；过期边降置信度不删。
- **环与双上联**：BFS 树保留首达父边；**非树边照画但标「冗余链路」**——真实网络有双上联，藏掉会误导（Netdisco 图同样保留多链路）。
- **孤儿**：`matched_switch_id` 为空的邻居画虚线叶子（§十二 既定），不展开。`matched_switch_id` 按 `remote_sys_name` 匹配（`collect_worker._match_neighbor`），匹配不上的不静默丢弃。
- **换根**：点任意节点以它为 root 重新请求推导，不做前端图算法。

### 24.4 数据契约与接口（页面与 Visio 同源）

```json
{
  "root": 3172, "hops": 3, "generated_at": "...",
  "nodes": [{"switch_id": 111, "name": "...", "ip_address": "...",
             "hops_from_root": 0, "collected_at": "...", "confidence": "high|low|orphan",
             "x": 0.0, "y": 0.0, "label": "名称\nIP"}],
  "edges": [{"a_switch": 111, "a_port": "GE0/0/24",
             "b_switch": 406, "b_port": "GE0/0/1",
             "collected_at": "...", "tree": true, "confidence": "high|low",
             "label": "GE0/0/24 ↔ GE0/0/1"}],
  "stats": {"nodes": 22, "edges": 21, "tree_edges": 21, "redundant_edges": 0,
            "orphans": 2, "max_hops_reached": 3, "truncated": false},
  "layout": {"source": "calibrated", "positions": {"111": [3.25, 7.5]}}
}
```

> **2026-10-28 实现时补齐的字段（都是加法，不改原有语义）**：`nodes[].x` / `nodes[].y`
> 是**共用坐标**（格点，`y` = 距根跳数），`nodes[].label` / `edges[].label` 是**共用文本**——
> 这两组字段是 24.2「布局」那行定案的落地方式：页面与 Visio 都只做「格点 × 系数」与
> 「原样使用文本」，没有第二套排版/拼装实现。`edges[].confidence` 承载「过期边降置信度不删」；
> `stats` 供页面做预期管理文案（单点 / 长链 / 截断），不新增接口去算。
> 孤儿节点的 `switch_id` 为**负数合成 id**，身份一律以 `confidence: "orphan"` 判断。
> 契约常量与自检在 `backend/netpulse/topology_schema.py`；`GET /api/v1/topology/schema` 返回字段表
> （前端无构建、无类型检查，字段名靠约定对齐，对不上只会静默少显示）。

| 接口 | 说明 |
|---|---|
| `GET /api/v1/topology?root={switch_id}&hops=N` | 只读推导，返回上列 JSON（有基线时带 `layout` 块） |
| `GET /api/v1/topology/export.vsdx?root=&hops=` | 出 `.vsdx` 文件流（有基线时按基线坐标画） |
| `GET /api/v1/topology/layout` | 当前校准基线概要（`count` / `positions` / `updated_at`）；空基线 `count=0`，不是 404 |
| `POST /api/v1/topology/layout` | 上传人工整理过的 `.vsdx`（原始字节，≤10 MB，`PK` 魔数校验）→ 解析 → **整份替换**基线 → 审计。解析不出节点回 `400` 且**不动既有基线** |
| `DELETE /api/v1/topology/layout` | 清除基线（回算法布局）+ 审计 |

> **`layout` 块是可选字段（2026-10-30，§24.7）**：没有校准基线时契约**不出现该键**，
> 消费方按 `nodes[].x/y` 走算法布局；出现时 `source="calibrated"`、`positions` 的键是
> `switch_id` 字符串、值是 `[x_in, y_in]` **英寸**（Visio 原生单位）。**两个坐标系不许混用**——
> 页面与导出各有一个换算系数（像素 / 英寸），把校准坐标当格点乘会画出两张不同的图且两边都不报错。
> 契约自检在 `topology_schema.problems()`；`schema_doc()` 的 `layout` 段给出字段表。

前两条只读，不碰设备、不写库；**后三条写库**（基线表 + 审计），五条都走会话鉴权，
**不进 §8.3 对外清单**（一期口径，与 §8.7 一致）。

### 24.5 Visio 导出管线与 PoC 结论

- **模板：不再需要人工做 .vsdx。** 二次复核实测（2026-10-28 09:20–09:35）vsdx 0.6.1 自带 `vsdx/media/media.vsdx`，并提供 `Media().rectangle`（矩形节点）与 `Media().straight_connector`（直线连接线）两个取用入口；`Connect.create()` 会**自动把 master 文件补进目标 vsdx** 并写好 rels/content-types。原定「人工做一次模板 / 手写 OPC zip」两条路都省掉。
- 导出：按 24.3 的树坐标 `Media().rectangle.copy(page)` 出节点、设 `text`/`x`/`y`；边用 `vsdx.Connect.create(page=page, from_shape=…, to_shape=…)`，再设文本 `a_port ↔ b_port`。
- **PoC 已跑（2026-10-28 09:30，产物 `test/2026-10-28-topology-eval/poc_topology_10n9e.vsdx`）**：10 节点 9 边导出 → 回读校验 **9/9 连接线带 Connect 胶点**（`<ns0:Connect FromSheet=… FromCell="EndX" ToSheet=… ToCell="PinX">`，两端点各一条），节点两行文本（名称/IP）与边文本（`GE0/0/x ↔ GE0/0/y`）全部保留，masters 自动补入。**程序侧通过。**
- **仍挂一档**：「Visio 真的打得开、形状可编辑」只有人工能确认，列为**门禁 G2**。不过则降级——连接线改走「复制连接线 master」，仍不过则先交 drawio XML 兜底并在页面明示。
- **已知库内问题（二次复核发现，实现时必须处理）**：
  1. **约 20 处裸 `print()`** 在活跃路径上（`geometry.py` 的 `set_move_to`/`set_line_to`/`x_cell`/`y_cell`、`connectors.py:124`、`shapes.py:339/362` 等），一次导出会向 stdout 刷调试行。**必须用 `contextlib.redirect_stdout` 或等价手段压制**，否则污染后端日志（门禁 G4）。
  2. **`vsdx.Media()` 在「包与进程 cwd 不同盘」时抛 `ValueError`**（`media.py:12` 用 `os.path.relpath(__file__)`）。生产里轮子装进项目 venv、服务从同盘起，不受影响；从别的盘起服务则导出直接崩。记为已知限制，导出入口注明同盘假设。

**实现结果（2026-10-28，`test/2026-10-28-topology-impl/`）**

- 管线落在 `backend/netpulse/topology_export.py`：`Media().rectangle.copy(page)` → `text`/`x`/`y` → `Connect.create(page, from, to)` → 设连接线文本 → `save_vsdx()`。页面尺寸按内容撑开（32 节点场景实测 53.9×11.0 英寸）。
- **stdout 压制已做**：整段渲染包 `contextlib.redirect_stdout`，单测 `test_render_does_not_leak_library_stdout` 钉成回归项。
- **导出回读校验**：真机数据（`root=2894`，31 边）导出 230,466 字节，回读 **31/31 连接线带 `<ns0:Connect>` 胶点**、节点两行文本与边文本与契约逐条相等。
- **接口**：`GET /api/v1/topology/export.vsdx?root=&hops=` 用 `Response` 直出字节（渲染本就在内存出 `bytes`，落临时盘再读回来只是多一个失败点），`application/vnd.ms-visio.drawing` + `Content-Disposition: attachment` + `Cache-Control: no-store`（换根/换跳数走同一 URL 形态，被缓存住就会拿到别人那张图）。渲染放线程池，与 `probe-mac-source` / `release` 同一理由。
- **仍挂账**：门禁 G2（人工 Visio 打开确认形状可编辑、连线跟着动）。程序侧已到「胶点齐全」这一步。

**G2 首次人工验收失败 → 根因定位与修复（2026-10-28 10:30）**

用户用 **Visio 2016 打开 `smoke-export.vsdx` 报「文件已损坏」**。拆包逐项核对，问题不在 Visio 版本，
而是**导出的包本身不是合法 OPC**：

| 项 | 旧导出 | Visio 原生 .vsdx（本机 4 份对照） |
|---|---|---|
| `[Content_Types].xml` 的 `<Override>` | 71 条 / 只有 **9** 个唯一 PartName | 24 条 / 24 个唯一，**0 重复** |
| 重复项 | `/visio/masters/masters.xml` **×32**、`/visio/masters/master1.xml` **×32** | 无 |
| `visio/_rels/document.xml.rels` | 34 条，其中 `masters → masters/masters.xml` **重复 ×32** | 3 条，无重复 |
| 页面形状 | 69 个 = 32 节点 + 31 边的**同时**还带着模板的 6 个演示形状 | — |

OPC（ISO/IEC 29500-2）要求 PartName 在 `<Override>` 里唯一，Office 的包读取器对此零容忍。
根因在 `vsdx/connectors.py::Connect.create()`：`_add_content_types_override()` 只按 ContentType 找插入位置、
**不判 PartName 是否已存在**；`_add_document_rel()` 同样不判已有关系。而
`os.path.exists(page.vis._masters_folder)` 恒为假（库把包留在内存，`save_vsdx` 才落盘），
于是**每画一根连线都重跑一次这条分支**，重复项随边数线性增长。

顺带查出两处内容质量问题（不致命但会跟着交付物一起交出去）：

- `vsdx/media/media.vsdx` 的模板页上画着 6 个演示形状（`RECTANGLE`/`CONNECTED_SHAPE`/`STRAIGHT_CONNECTOR`/
  `CURVED_CONNECTOR`/`CIRCLE`/`LINE`）与 2 对指向它们的 `Connect`，打开模板当底稿就会原样带进导出图。
- 矩形母版带两行示例形状数据（`my_property_label: property value`），复制出的每个节点都背着。

**修复（三处 + 一道自检，均在 `backend/netpulse/topology_export.py`）**

1. `_clear_template_page()`：进页面先清 `<Shapes>`/`<Connects>` 子元素（母版在 `masters/`，不受影响）。
2. `_strip_shape_data()`：删掉复制形状上的 `Section N="Property"`。
3. `_sanitize_package()`：落盘后过一遍字节——按 PartName 去重 `<Override>`、按 `(Type, Target)` 去重关系，
   并把命名空间前缀改成 Visio 自己的默认写法。
4. `package_problems()`：OPC 自检（重复 PartName / 重复关系 Id / 重复关系目标 / Override 指向不存在的部件 /
   部件无 ContentType / 关系目标不存在），**在 `render()` 末尾跑，不合规直接抛错不发文件**——
   发一个 Visio 打不开的文件，用户只能得到「文件已损坏」五个字，比 500 更难查。
5. 字号改成 Visio 的内部单位（`Char.Size` 写 `0.111…` 而不是 `8 pt`）：本机 4 份原生文件里 `V` 一律纯数值，
   带单位的写法库会原样塞进 `V`，不赌它认。

**验证**：旧包自检报 3 条（各 ×32），去重后 0 条。按真机数据（`root=320`，最大连通分量，hops=5）重新导出：
58 节点 / 57 边 / 115 个形状 / 114 条胶点 / 9 个 Override，自检 0 问题。单测由 25 增至 **28**
（新增「包是合法 OPC」「页面上只有我们画的形状」「自检能报出重复并修干净」三项）。全量后端 **635 全绿**。
G2 复测仍待人工；若修复后的文件仍打不开，用 `probe-dedup-only.vsdx`（只去重、其余与旧包一模一样）对分定位。

### 24.6 工作量与边界

粗估 **3.0–4.0 人日**（依赖落盘+契约 0.5 / 推导服务 1–1.25 / 前端页 1–1.25 / Visio 导出 0.75–1.0 / 留档回归 0.25–0.5）。
> 2026-10-28 二次复核后由原估 3.5–5.5 **下修上限 1 天**：不是工作变少，而是 vsdx 连接线 PoC 与 vis-network 包内文件已当场验掉，开发阶段不必再留试错缓冲。**前提**：服务常驻/代码刷新（D14）不在本工作量内，但在关键路径上。
**不做**：拓扑编辑（拖线改接）、LLDP 之外的链路推断（MAC 学习推链路属后续）、对外导出接口。
~~自动布局保存（Netdisco 的坐标持久化留二期）~~ **已于 2026-10-30 落地为「版面人工校准闭环」（§24.7）**：
不是「拖完自动存」，而是「导出 → 人工在 Visio 里整理 → 上传回写」——页面上拖节点**仍然不保存**
（vis-network 的 `dragNodes` 只影响当次观看，刷新即回基线），这一点是故意的：页面拖动的结果没有
经过任何人的确认，而导出文件是人工整理并主动上传的，后者才配当基线。

### 24.7 版面人工校准与模具化（2026-10-30 落地）

**动机**：24.2 原定 `Media().rectangle` + 直线连接线的导出物，与客户参考文件 `工控网拓扑.vsdx`
（Visio 内置「基本网络图」模具：交换机/服务器/防火墙等 16 个 master、92 根带直角路由的动态连接线）
观感差距明显；而算法布局也永远复刻不了人工排版。两件事必须分开解决——**观感靠模具，版面靠回写**。

**模具（一次性模板，产物入库）**

- `backend/netpulse/templates/topology-template.vsdx`（86.6 KB）：由
  `test/2026-10-30-topology-mold/build_template.py` 从参考文件生成——单页、页面上留
  **1 个交换机母本（master 2）+ 1 根动态连接线母本（master 4）**，两者文本已清空，16 个模具全保留在
  `visio/masters/`；`docProps/thumbnail.emf`（原始图样缩略图）与 `docProps/custom.xml` 整部件删除，
  `core.xml` 作者字段改写。**参考文件含现场真实 IP 与设备名，不提交、不外发**（`.gitignore`）；
  模板本身过逐部件泄漏扫描（扫**解压后的部件内容**——压缩包字节里搜不到明文，扫包体是假阴性）。
- 渲染流程：取两个母本引用 → `_clear_template_page()` 清页（母本与胶点不进成品）→ 逐节点
  `copy()` + `text`/`x`/`y` + 不可见 `User.switchId` → 逐边手工胶接。
- **连线不走 `Connect.create()`**：它写死从库自带模板复制直线连接线，对已有模具的文件会走进
  `connectors.py` 里带 `todo` 的 "not yet fully implemented" 分支。手工胶接四步：
  ① 改写 `BegTrigger`/`EndTrigger` 的 `_XFTRIGGER(Sheet.N!EventXFMod)` 指向目标形状；
  ② 写两条 `<Connect>`（`BeginX/FromPart=9`、`EndX/FromPart=12`）；
  ③ **XForm/XForm1D/LocPin 全套写自洽**——参考文件实测约定 `Width = EndX − BeginX`（**可为负**，
  92 条里 32 条为负）、`Pin = 中点`、`LocPin = Width/2`；只改 Begin/End 不改 Pin/LocPin 会带着母本
  旧边的偏移量错位；
  ④ 几何段替换为 `MoveTo(0,0) → LineTo(W,H)`（旧段是母本那条边的 NURBS 折线缓存，留着会把第一条边
  画到所有节点上）。打开后拖动节点由 `_WALKGLUE` + `ConLineRouteExt=2` 接管，走线自动变直角。
- **边文本保留**（`本端口 ↔ 对端口`）：参考文件的连接线本就带 `IP@端口--IP@端口` 文本，说明
  「边上写字」不破坏模具观感；§24.1 第 4 条是硬要求，不因模具化退让，字号 7pt 弱化。

**校准闭环（写库）**

1. 页面/接口导出 `.vsdx`（每个节点带不可见 `User.switchId`）；
2. 人工在 Visio 里整理版面、保存；
3. `POST /api/v1/topology/layout` 上传该文件 → 解析（扫描**所有** `visio/pages/page*.xml`，
   递归下钻形状；`User.switchId` 优先、文本里的 IP 兜底；缺 `PinX/PinY` 的形状记 `ignored`
   而**不用 0 补**——0,0 是合法坐标，混进去看不出源）→ 对着 `switches`（在册 + active）匹配
   → **整份替换** `topology_node_layout` + 审计；
4. 之后的 `GET /api/v1/topology` 与导出都带 `layout` 块，页面与 Visio 同用这份英寸坐标。

**三条判定纪律**

- **整份替换而非增量合并**：上传文件代表整张版面，半份基线会让没在文件里的台回到算法位置；
  想要「全部回自动」走 `DELETE`，不是传空文件。
- **解析不出节点回 `400` 且不动既有基线**：「读不出」与「用户想清空」必须分开，否则一次格式兼容
  问题就抹掉校准成果。**一台都对不上也不写库**（空基线等于清空）。
- **页面拖动不保存**：`dragNodes` 只影响当次观看。可见的图例区分「版面：人工校准 / 自动布局」。

**验证**：PoC（`poc_mold_export.py`）3 节点 2 边 → OPC 自检 0 问题、胶点 4/4、公式指向复制后的
新形状 ID、零泄漏；单测新增 24 项（导出侧 `User.switchId` 回读、校准坐标生效且相对间距不变、
公式指向本页形状、页面只留顶层形状；版面侧解析/匹配/存储/叠加/端到端闭环「导出→改坐标→
入库→再导出，间距原样保留」）。**G2 人工门禁**（Visio 2016 打开与参考文件并排比对、拖动节点
看连线跟随）仍需人工执行。

---

## 二十五、 交换机端口面板可视化（2026-10-28 评估定案）

需求：交换机登记页列表在 **id 列前**加一列图标按钮，点开该台的**端口面板**（一屏看全端口状态）。
评估正文与实测数据见 `test/2026-10-28-port-viz-eval/`（正文 + `NOTES.md`）。

### 25.1 边界

**做**：只读可视化。数据全部来自已有采集结果（`switch_ports` + `lldp_neighbors` + `block_records`），
**不新增任何设备轮询**、不改采集通道、不改库结构。
**不做**：端口配置下发（与 §二十一 上联 trunk、二期端口角色页的动作严格分开）、导出图片、流量/速率曲线。

### 25.2 数据基础与三条必须先接受的现实（2026-10-28 库内实测）

**2485 个端口 / 77 台**（全部在册、零端口台 0）；每台 28 口为主（**57 台**），最大 **818 台 101 口**。

1. **端口名不统一，不能按 `0..N` 循环画**：前缀 9 种——`GigabitEthernet` 2221 / `XGigabitEthernet` 136 /
   `Ethernet` 41 / `GE` 24（与全称**同义缩写并存**）/ `MultiGE` 24 / `40GE` 12 / `10GE` 4（**数字开头**）/
   `Eth-Trunk` 16 / `MEth` 7，九类相加 = **2485**（2026-10-28 11:11 全量复核；原记 `40GE` 6 行有误）。
   解析层必须容忍缩写与数字开头，否则那几台会画成空白。
2. **聚合口混在物理口里**：`Eth-Trunk` 16 行 / 6 台。**不能画成物理格**，
   否则会出现「Eth-Trunk1 在第 25 格」这种错位；单列一节。
   **`MEth` 7 行不算逻辑口**——它是带外管理口，`port_kind()` 判 `port`、`role` 全为 `management`、
   `oper` 全为 `down`，**按物理格画**（塞进逻辑口清单会把「管理口 down」藏起来）。
3. **有 1 台是 5 舱异形**：818 有 `0/0 1/0 1/1 2/0 2/1` 五个 `unit/slot`、四种物理前缀。布局必须支持多舱堆叠。
4. **类型判断复用 `port_kind()`，不自建前缀表**。`collect_columns.port_kind()` 返回
   `port` / `aggregate` / `svi` / `skip`，与采集建行是同一判据（实测 `port` 2469 / `aggregate` 16 / `skip` 0），
   背后正则还认当前库未出现、但采集支持的 `XGE` / `100GE` / `Bridge-Aggregation` / `Ip-Trunk` / `Vbdif`。
   面板自建表会与采集口径漂移，将来一台带 `Bridge-Aggregation` 的设备接进来就画错。
   新服务只做 `port_kind()` 没做的事：把物理口名拆成 `(unit, slot, 序号)` 并按舱分组。

**空列陷阱**（比缺字段更危险）：`native_vlan` / `voice_vlan` **非空率 0%**，`poe_enabled` **`=1` 记录 0 条**
且从未被采集写入。**一律不画**——把它们渲染成「无 VLAN / 无 PoE」是凭空结论，会让人排查错方向。
覆盖率可用的是 `admin_status`/`oper_status`/`last_poll_time`（当前快照 100%）、`link_type` 62.3%、
`access_vlan` 55.0%、`description` 14.8%、`allowed_vlans` 7.1%（只 trunk 有，177 行）。
**「未采集」的唯一判据是 `last_poll_time IS NULL`，不能看 `admin`/`oper`**——端口行可能由 `set_port_role`
在建行时先于采集创建，那时两列取模型默认值（`up` / `down`），不去判空就会把新登记设备画成「全 up」。
**库里没有 `speed` 列**，千兆/万兆只能由端口名**推断**，推断值必须弱化呈现、不得与读到的状态并列。

### 25.3 技术栈：三层，零新增依赖

| 层 | 选型 | 理由 |
|---|---|---|
| 解析与布局 | 后端 `port_panel_service.py`：**先调 `port_kind()` 定类型**，再把物理口名拆成 `(unit, slot, 序号)`、按 `(unit, slot)` 分舱，聚合口单列，出布局契约 | 9 种前缀 + 缩写并存 + 数字开头 + 聚合口 + 5 舱异形 = **领域逻辑**，必须在有单测的后端钉住；但**类型判断不能自建表**（§25.2 第 4 条），否则与采集口径漂移。与 §24.2「后端算结构、前端只线性渲染」同一原则 |
| 渲染 | **Vue 模板 + CSS Grid + DOM**，零新增依赖 | 均匀格子适用 CSS Grid；需要 hover 提示、文本可选中、键盘可达（canvas 全丢）；**PortGrid 这个 SwitchMap 的现代替代品本身就是 DOM 表格**；单台最多 101 格无性能压力 |
| 图标 | **内联 SVG 16×16** | vendored Element Plus **不含图标集**（实测 `Connection`/`Monitor`/`el-icon-connection` 各 0 命中，图标在独立包 `@element-plus/icons-vue`）；为一个图标多锁一个 vendor 包不值，内联 SVG 与既有 `⌕`/`＋` 字形惯例同源 |
| 容器 | `el-dialog`（`destroy-on-close`） | 与仓库既有 5 处弹层一致，**不引入 `el-drawer` 新范式** |

### 25.4 为什么首版不走 SVG / canvas（正面回应 NetBox 的反向证据）

NetBox 自 v2.7 起把机柜立面从 HTML+CSS 改为服务端 SVG，官方说明原文称旧法
「cumbersome and had several shortcomings」——这是**对本方案选型的反向证据**，必须正面回答而不是略过。
三条差异：① 机柜立面是**非均匀几何**（设备跨 U、含图片、绝对定位），端口面板是**均匀网格**；
② NetBox 的明确动机之一是「让用户拿去做自己的工具」，本方案**首版不需要导出**；③ 面板无图片元素。
因此首版 DOM 成立。

但把教训吸收进设计，代价近乎为零：

> **布局是一份数据契约，不是一段模板。** 前端拿 `bays[].groups[].cells[]` 线性渲染；将来要「导出图片进工单」，
> 用同一份数据加一个渲染器即可，**不重算几何、不产生两套布局漂移**。

这与 §二十四（页面与 Visio 共用坐标）是同一模式，提前做省掉一次返工。

### 25.5 接口与列表入口

- **接口**：新增 `GET /api/v1/switches/{switch_id}/port-panel`，返回
  `switch / collected_at / stale / config_backup_at / bays[]{unit,slot,label,groups[]{family,label,cells[]}} / logical[] / stats`
  （2026-10-28 14:01 由 `bays[].cells[]` 改成按家族分组，理由见 §25.8.1；
  2026-10-28 14:19 增顶层 `config_backup_at`，理由见 §25.9）。
  物理格字段：`port_ifindex, name, short, kind, media, admin, oper, role, vlan, vlan_known,
  allowed_vlans, aggregate, mac_count, blocked, neighbors[], flags`。
  逻辑口字段：`port_ifindex, name, short, kind, role, admin, oper, link_type, vlan, vlan_known,
  allowed_vlans, members, mac_count, blocked`。
  **不复用** `GET /switches/{id}/ports`——那是端口角色表格的契约（含 `suggestion` 等交互字段），
  两套形状混在一起会让两边都改不动。
  - **`kind` 直接取自 `port_kind()`**，不另算一套；`bays` 里只有 `port`，`aggregate` 进 `logical`，
    `svi`/`skip` 不进契约（本就不在 `switch_ports`）。
  - **`admin`/`oper` 未采集时为 `null`**（判据 `last_poll_time`），不是 `"up"`/`"down"`；
    `stats.not_polled` 统计这类格子。
  - **`short` 只用于展示，不参与下发、比对或快照**。短名/全名取决于设备配置原文（2815 要全名、
    407 要短名，方向相反，见 §5.6），归一化会改坏设备上的名字；已经是短名的（`GE`/`40GE`/`10GE`）
    与带 `-` 的（`Eth-Trunk1`）原样返回。
  - **`neighbors` 是数组**（一个口可有多个 LLDP 邻居，`list_ports` 返回的就是列表），压成单值会静默丢邻居。
  - **`blocked` 来自 `block_records` 未释放记录**，对应 D1 的红色描边；`allowed_vlans` 是 trunk 的放行列表
    （177 行有值），**不能与 `vlan`（`access_vlan`）压成一个字段**。
  - `vlan_known=false` 表示**没采到**，不是「无 VLAN」。
- **列表入口**：`frontend/static/index.html` 交换机表格中，插在 `type="selection"`(≈439) 之后、
  `prop="id"`(≈440) 之前；**宽度 56、`align="center"`、不加 `fixed`**（右侧已有 `fixed="right"` 操作列，
  左侧再固定会与 selection 抢定位）；点击必须 `@click.stop`（表格有 `@selection-change`）。
  端口数为 0 时按钮置灰并给空态——不要白屏。

### 25.6 设计决定与风险

| # | 决定 | 理由 |
|---|---|---|
| D1 | **颜色分两组语义**：填充=状态（up/down/未采集；**未采集判据 = `last_poll_time` 为空，不看 `admin`/`oper`**），角色用**顶部色条或角标**，`blocked=true` 用红色描边 | 状态已占满绿/灰（PortGrid 用 green/amber/red/gray），角色 6 类再抢填充色会导致看图即误读 |
| D2 | 验收顺序：**先 818（5 舱 101 口），再一台 28 口常规台** | 反了会漏掉异形，上线才发现一台画不出来 |
| D3 | 无速率/无流量 → 面板不显示这两项 | 库里没有；只留「按端口名推断」的弱化标记 |
| D4 | `native_vlan`/`voice_vlan`/`poe_enabled` 不画 | 见 §25.2 空列陷阱 |
| D5 | 顶部固定「采集于 X 前」，`stale` 时格子降透明度 + 横幅 | 复用 `collectStale()`。10-27/10-28 两次采集停 16 小时，不是假想风险 |
| D6 | **不逐格挂 `el-tooltip`**（101 格 = 101 个 popover 实例） | 格子用原生 `title`，点击在侧边显示详情；整体只一个 tooltip 用于说明按钮 |
| D7 | 面板组件要在端口角色页复用（同一份 `bays` 两种容器） | 否则「列表能看、专业页不能看」的倒挂 |
| D8 | **一个舱内再按端口家族分块**，组序「低速在前、高速在后、管理口最后」 | 见 §25.8.1：`GE0/0/1` 紧贴 `XGE0/0/1` 时两格都叫「1 号」，混排等于让人用前缀分辨二十几个口。**这不是审美，是可读性缺陷**（2026-10-28 现场反馈） |
| D9 | **一个组件、两个容器**：渲染体放 `#pp-body` x-template，台账弹层与端口角色页折叠区共用；选中态归组件 | 两份标记必然漂移；纯函数留在 `setup()` 闭包里就必然要为第二个容器抄一份（§25.8） |
| D10 | **聚合成员用第四个通道（右上角 `T1` 角标）**，不占填充/顶部色条/红描边；成员与 trunk VLAN **只读自最新一份配置备份**，并把备份时间显示出来 | 前三个通道已被状态/角色/阻断占满；成员关系库里没有列，唯一来源是设备配置原文，所以必须同时交代「这是哪天的配置」（§25.9） |
| D11 | **面板渲染前先做契约自检**：`bays[].groups`、有聚合口时的 `logical[].members` / `config_backup_at` 缺任一项就**整块不画并显式报错** | 静态文件即时生效、后端进程要重启才换代码，「新前端 + 旧后端」是一段时间内必然出现的状态；缺 `members` 时模板抛 TypeError，Vue 把组件渲染成 `<!---->`——现场读到的是「这台交换机没有端口」，**一个看起来合理的假结论**（§25.10，2026-10-28 六台空白） |

### 25.7 工作量与不做

粗估 **2.25–3 人日**（后端服务+契约+≥8 场景单测 1–1.25 / 前端列+弹层+网格+图例+空态陈旧态+结构测试 1–1.5 /
回归 0.25）。属二期新增项，**不改变 §二十四 拓扑工期**。
**不做**：面板图片导出、面板内改配置、按端口跑 LLDP 二次探测。
**待拍板**：P-1 形态=弹层（建议）；P-2 同批接端口角色页（建议，+0.25 人日）；P-3 导出本期不做。

> **2026-10-28 11:40:08 已实现，三条待拍板全部按建议执行**：P-1 弹层、P-2 同批接端口角色页、
> P-3 本期不做。落地记录见 §25.8。

### 25.8 实现落地（2026-10-28）

代码在 `backend/netpulse/port_panel_service.py`（布局契约）、`GET /api/v1/switches/{switch_id}/port-panel`（路由）、
`frontend/static/`（图标列 + 面板组件 + 两个容器），单测在 `backend/tests/test_port_panel.py`（31 项）。

**契约与 §25.5 的三处差异，都是「少说一句假话」**：

1. **`logical[]` 不发 `members`。** 聚合口成员列全库从未采集（`Eth-Trunk` 16 行没有一行有成员），
   发一个恒为 `[]` 的字段等于断言「这台没有成员」——与 `native_vlan`/`voice_vlan`/`poe_enabled`
   同属 §25.2 的空列陷阱。`bays[].cells[]` 15 个键、`logical[]` 9 个键，单测逐个比对**键集合**。
   > **2026-10-28 14:19 已被 §25.9 取代**：成员并非无从得知，它写在设备配置的 `eth-trunk N` 行里，
   > 从最新一份备份可只读推导。**这条只对「没有来源的空列」成立**，不对「有来源但没采集的列」成立——
   > `native_vlan` / `voice_vlan` / `poe_enabled` 仍然不发（至今没有任何解析器写它们）。
2. **`list_switches` 增加 `port_count`**（一条 `group_by` 聚合，不是 N+1）。列表按钮要按端口数为 0
   置灰给空态，没有这个字段就只能点开才知道是空的。
3. **`title` 里的 VLAN 行是 `"VLAN " + portPanelVlan(item)`**，而详情区的 `portPanelVlan()` 只返回值。
   直接返回 `"VLAN 未采到"` 会渲染成「VLANVLAN 未采到」——**这类重复单测盯契约盯不出来，只有真渲染看得见**。

**两个容器、一份标记（D9 的具体做法）**：渲染体放在 `<script type="text/x-template" id="pp-body">`，
**位置在 `#app` 外面**（不进根模板，也不做全局组件以外的事），用
`app.component("port-panel-body", { props: {panel, loading, error}, template: "#pp-body" })` 注册；
台账弹层与端口角色页折叠区各写一个 `<port-panel-body>`。**选中态归组件**，两个容器互不影响，
`watch panel` 在换台时清旧选中。为此把 `roleNames`/`roleText`/`ageText` 与 6 个面板纯函数提到
模块作用域（`setup` 仍照旧导出，模板继续可用）——**纯函数留在 `setup()` 闭包里就必然要为第二个容器抄一份**。

**端口角色页是「折叠区」不是「整页替换」**：那张表带勾选与角色写入，换成面板会把编辑能力藏起来。
面板放在表格上方，`loadPorts()` 在面板展开时顺带刷新——角色一改色条要跟着变，
否则会出现「表里已标上联、图上还是未知」这种自相矛盾。

**解析口径（写代码时定下的三条）**：

- **端口名尾段用通用正则**（`(\d+(?:/\d+)+)` 优先，退到 `(\d+)$`），**不写前缀白名单**。
  `10GE` / `40GE` 是数字开头，白名单一定会漏，而漏了就是一台画成空白。
- **短名替换有序**：`XGigabitEthernet` 必须排在 `GigabitEthernet` 前面，否则 `XGE1/0/1` 会变成 `GE1/0/1`。
  已是短名的（`GE`/`40GE`/`10GE`）与带 `-` 的（`Eth-Trunk1`）原样返回，**归一化只用于显示**（§5.6）。
- **解析不出来的物理口不丢**：落到 `(0,0)` 舱末尾。丢掉等于静默少一个端口，而「少一个口」在界面上
  与「这台只有这么多口」长得一模一样。

**验证（三层，都有留档）**：

| 层 | 手段 | 结果 |
|---|---|---|
| 契约 | `backend/tests/test_port_panel.py`（内存 SQLite，31 项） | 后端全量 **666 全绿**（635 基线 + 31） |
| 真库接口 | 临时实例 `:8090` + 主密钥签的 `admin` 会话（**只读**） | 818 → 5 舱 / 97+4 / **28 448 B**；不存在 id → `404 switch` |
| 真机渲染 | 同一临时实例 + 浏览器实点（弹层与端口角色页两处） | 97 格 / 4 胶囊 / 5 舱、`title` 多行带全名、up 绿 down 灰、角色色条、点格出详情、陈旧横幅与图例齐全 |

**性能口径**：单台最大 101 格，818 的响应 28.4 KB，**不需要虚拟滚动**；`el-tooltip` 只挂列表按钮，
格子用原生 `title`（D6）。**生产实例（8080，root，旧代码）重启后才生效**——验证用的是同一份代码的
临时实例，不能把「8090 通过」当成「8080 已上线」。

#### 25.8.1 舱内分组（2026-10-28 14:01，D8 落地）

**起因**：现场看 241.12（320）发现 `GE0/0/1` 后面紧跟 `XGE0/0/1`。根因不是排序错，是**排序的键错了**：
原先在一个舱内按「名字里的序号」线性排，而 `GigabitEthernet0/0/1..24` 与 `XGigabitEthernet0/0/1..4`
同属 `unit 0 / slot 0`、各自从 1 号开始，于是交错成 `GE1, XGE1, GE2, XGE2…`——**两格都叫「1 号」**。
全库 15 台有这种同舱多前缀的情况（§25.2 的九类前缀），不是孤例。

**契约**：`bays[]{unit, slot, label, groups[]{family, label, cells[]}}`。**舱不再带 `cells`**：
同一批格子只出现一次，不做「扁平数组 + 分组索引」的双份表示——当前只有一个消费方，留兼容字段就是留两套真相。

**家族键复用 `media_of()`**（`fe/ge/multige/10ge/xge/40ge/100ge/mgmt`），**不另建第二张前缀表**。
分组与介质推断若各写一套，将来接一台新前缀的设备就会出现「按 GE 画、按万兆分组」这种自相矛盾；
这与 §25.2 第 4 条「类型判断不自建表」是同一条纪律的第二个落点。

**组序**（`_FAMILY`）：`Eth` 10 → `GE` 20 → `MultiGE` 25 → `10GE` / `XGE` 40 → `40GE` 50 → `100GE` 60 →
`MEth 管理口` 90 → 认不出的 `其他` 999。取「低速在前、高速在后、管理口单列最后」，与交换机前面板及
`display interface brief` 的排列一致；`10GE` 与 `XGE` 同为 10G 给同一 rank，再用家族键定次序（`10ge` 在前）。
**认不出介质的不按名字猜速率**——猜错的标签会让人按错误带宽找口，比一块「其他」更糟。组内仍按「序号 + ifIndex」。

**真库核对**（2026-10-28 14:01，全 15 台多前缀设备逐台看）：

| 设备 | 分组结果 |
|---|---|
| 320（241.12） | `GE 24` / `XGE 4` |
| 407 | `GE 24` / `10GE 4` |
| 406、819 | `XGE 48` / `40GE 6` / `MEth 管理口 1` |
| 851、853、881 | `GE 28` / `MEth 1` |
| 3172 | `GE 48` / `XGE 4` / `MEth 1` |
| 818（5 舱） | 每舱一族：`Eth` / `XGE` / `GE` / `GE` / `MultiGE` |

**这次的 5 项新单测钉的是**：`GE` 与 `XGE` 不交错（逐格比对摊平后的名字序列）、管理口自成一组且在最后、
`GE` 与 `GigabitEthernet` 同属一组、认不出介质的走 `other` 且 `media` 仍是 `None`、
`bays[]` 与分组各自的键集合（`{unit,slot,label,groups}` / `{family,label,cells}`）。后端全量 **671 全绿**
（666 + 5）；模板编译 0 错误；临时实例 :8090 上弹层与端口角色页折叠区都实测过（`GE 24 口` 一整块 + `XGE 4 口` 一整块）。


#### 25.9 聚合口：成员与 trunk VLAN 读自配置备份（2026-10-28 14:19，D10 落地）

**起因**：现场看 241.253（switch 2894）发现面板对 `Eth-Trunk` 支持不足——逻辑口区只有一个
`Eth-Trunk1` 胶囊，**既没有成员组成，也没有 trunk VLAN**；而 `XGE0/0/3` / `XGE0/0/4` 两个物理口上
也看不出它们是这个聚合口的成员。三件事要一起补，否则「看见聚合口但不知道它由谁组成」等于没画。

**为什么原来是空的（两个不同原因，别混）**：

1. **成员关系从来没被采集过。** `switch_ports` **没有「成员属于哪个聚合口」这一列**。采集只写
   `ifIndex` 与 `ifName`；`apply_link_fields` 只回写 `link_type` / `access_vlan` / `allowed_vlans`。
   成员关系只存在于设备配置原文：**成员口的接口视图里有一行 `eth-trunk N`**。
2. **聚合口自己的链路列是时序造成的空值。** 全库 16 行 `Eth-Trunk` 的 `link_type` / `access_vlan` /
   `allowed_vlans` 全为 `NULL`，不是设备没配：现存 77 份配置备份是 **2026-10-19** 应用的那一批，
   那时聚合口还不是 `switch_ports` 的行（**2026-10-26 W3-4 才入表**），`apply_link_fields` 无处可写。
   2894 的备份里 `Eth-Trunk1` 明明有 `port link-type trunk` / `port trunk allow-pass vlan 10 177 to 180 182 241 251`。

**做法：只读推导，不加列、不迁移、不连设备。** 面板**不新增采集通道**（§25.1 边界不变），
只读该台**最新一份** `config_backups`（`order by id desc`）：

- `cli_feedback.parse_port_config` 新增 `aggregate: int | None`，识别 `^\s*eth-trunk\s+(\d+)\s*$`。
  `undo eth-trunk …` 与 `port trunk …` 一族都不会命中，所以它也不落进 `extras`（`extras` 是「不认识的行」）。
- `port_panel_service._config_facts()` 从**成员块**攒 `members`、从 `Eth-TrunkN` 块取三列链路字段，
  并把成员口映射成 `port_ifindex → 聚合口行名`，给物理格挂角标。
- 块名与端口行按 `running_config.name_keys()` 对齐（配置里可能写 `GigabitEthernet0/0/3`，端口表里是
  `GE0/0/3`）。**`port_name` 一个字都不改**——名字的真相是 SNMP `ifName`，§5.6 那两台方向相反的真机
  已经证明「归一化会改坏设备上的名字」。

**三条口径（都是「少说一句假话」）**：

1. **库里有值就整组用库里的三列，备份只在 `link_type IS NULL` 时整组补。** 不逐字段各取一边——
   `link_type` / `access_vlan` / `allowed_vlans` 是同一次解析写进来的，混着取会拼出设备上不存在的状态
   （「access」配着备份里的 trunk 放行列表）。库里的 `link_type` 还是判定层在用的口径
   （`skipped_not_access`），面板另显示一套会让人以为判定用错了数据。
2. **`members` 是三态，不是两态**：`null` = 读不到（没备份，或备份里没有这个聚合口的块）；
   `[]` = 配置里确实没有成员（406 的 `Eth-Trunk0` 就是）；数组 = 成员清单。
   成员里 `port_ifindex=null` 表示「配置里有、端口表里没有这个口」，**照列但状态不敢填**
   （`admin`/`oper` 都是 `null`），前端显示「不在端口表」。
3. **`config_backup_at` 随面板返回。** 一份九天前的备份和此刻的设备是两件事，界面写
   「聚合成员与 trunk VLAN 读自这台最新一份配置备份（9 天 3 小时前），不是此刻的设备配置」，
   精确 UTC 时间放 `title`。**不写来源等于把旧数据冒充成实时数据。**

**契约增量**（§25.5 已同步）：

| 位置 | 字段 | 说明 |
|---|---|---|
| 物理格 | `aggregate` | `{"name": "Eth-Trunk1", "badge": "T1"}` 或 `null` |
| 逻辑口 | `link_type` / `vlan` / `vlan_known` / `allowed_vlans` | 与物理格的同名字段同义，供聚合口显示 trunk 放行列表 |
| 逻辑口 | `members` | 三态，见上 |
| 顶层 | `config_backup_at` | 这份推导的来源时间；`null` = 没有可用的备份 |

**视觉：只加第四个通道。** 填充 = 状态、顶部色条 = 角色、红描边 = 阻断（D1 已占满三个），
聚合成员用**右上角 `T1` 小角标**——取聚合口名尾号，认不出编号给「聚合」二字，**不猜**。
66px 的格子放不下 `Eth-Trunk1`，全名在 `aggregate.name` 与详情区里。
逻辑口区把聚合口从胶囊里拆出来，**一个聚合口一块** `.pp-agg`：标题行是聚合口自己（可点开详情）
+ `trunk 放行 …`，下面是**只读**的成员小标签（`down` / `up` / `不在端口表` / `未采集`）——
成员不挂点击，因为详情区要的是格子那份完整字段。

**成员口的详情区不写 VLAN。** 换成「聚合 Eth-Trunk1 的成员（VLAN 由聚合口决定）」：
成员口本来就没有自己的 access VLAN，写「VLAN 未采到」会把人引到「去采这个口的 VLAN」这个错误方向。

**真库核对（2026-10-28 14:19，只读）**：

- **2894**：`Eth-Trunk1` → `trunk 放行 10 177 to 180 182 241 251`，成员 `XGE0/0/3`（oper down）/
  `XGE0/0/4`（oper up），`config_backup_at = 2026-10-19T02:28:27Z`。
- **全库 34 个成员口全部能在 `switch_ports` 里找到行**，16 个 `Eth-Trunk` 块也全部有对应端口行——
  也就是说当前没有一台会走到「不在端口表」的分支；那条分支仍然保留（换一批设备就会出现）。
- **818** 的聚合口是 access 模式（`vlan 102` / `101`），走同一段代码，显示成 `access 102`；
  **406 的 `Eth-Trunk0`** 配置里没有任何成员行 → `members=[]`，界面写「配置里没有成员口」，
  **不能写成「读不到」**（那是两件事）。

**验证**：后端全量 **681 全绿**（671 + 10：`test_port_panel.py` 新增 `AggregateTests` 9 项 +
契约键集合更新 1 项，`test_cli_feedback.py` 新增成员/聚合口解析 1 项）。模板 `Vue.compile` 0 错误；
临时实例 :8090 浏览器实点**弹层与端口角色页折叠区两处**，`T1` 角标、聚合块（含 trunk 放行）、
成员标签、备份来源提示、成员详情四件逐一确认。用完即停，**8080 生产实例未动**（仍需重启才生效）。

#### 25.10 面板空白不是数据缺口，是「新前端 + 旧后端」（2026-10-28 16:31，D11 落地）

**起因**：现场报「10.51.6.62、192.127.8.2、192.127.8.10、192.127.8.26 打开面板是空白的」。
这四台恰好是端口角色下拉框的头四项，看上去像「非接入交换机没数据」。

**先证否数据缺口**（只读）：四台全是 `vendor=huawei`、`is_active=1`、`last_collect_time` 都是
10-28 09:35:45，`switch_ports` 分别有 **55 / 52 / 101 / 58 行**；直接调 `build_port_panel` 也拿到
完整布局（52~97 格 + 3~4 个逻辑口）。**数据一份不缺**，所以问题一定在渲染侧。

**真因**：静态文件（`frontend/static/`）**改了立刻生效**，Python 进程**要重启才换代码**。
生产 :8080 的进程起于 **14:04:39**，而 §25.9 的聚合改动落在 **14:19** 之后——于是浏览器跑的是
**新模板**，接口回的是**旧契约**：`logical[]` 里没有 `members` 键、顶层没有 `config_backup_at`。
模板里 `v-else-if="!item.members.length"` 读 `undefined.length` 抛
`TypeError: Cannot read properties of undefined (reading 'length')`，Vue 把**整个组件**渲染成
`<!---->`——弹层标题正常、正文全空，且界面上**没有任何报错可见**。

**受影响的是六台，不是四台**：判据是「这台有没有 `Eth-Trunk` 逻辑口」。全库扫下来命中
**406 / 818 / 819 / 2894 / 2895 / 3173**；现场报的四台里 `192.127.8.10`（id 362）**不在其中**，
实测在 :8080 上正常画出 52 格（弹层与折叠区都是），属于误报。**没有聚合口的台不受影响**——
这条差异本身就是定位线索：空白与「是不是路由器/安全设备/服务器区」无关。

**真正的缺陷不是版本错位，是空白没有代价**：错位是一段时间内必然会出现的运维状态（本仓库已经
两次记录生产进程跑旧代码），而它的表现是「这台交换机没有端口」——一个**看起来合理的假结论**。
所以补一条渲染前的契约自检（D11）：

- `portPanelContractIssue(panel)`（`frontend/static/app.js`）只查**模板真会读、读不到会出错或给出
  假结论**的三项：`bays[].groups`（缺了整块网格画不出来）、有聚合口时的 `logical[].members`
  （缺了抛 TypeError）、有聚合口时的 `config_backup_at`（缺了会显示「这台没有可用的配置备份」，
  而真实情况是后端没告诉它）。**没有聚合口的台缺 `config_backup_at` 不报**——那样会把一张本来
  正常的面板藏掉，比空白更糟。
- 命中就渲染一条 `el-alert` 并**整块不画**，文案点名缺哪些字段并指向「重启服务后刷新」。

**验证**：`test/2026-10-28-port-viz-eval/pp_contract_check.js`（不启浏览器，跑沙箱里的
`Vue.compile` + 真接口对照）——模板编译通过；5 个合成用例（齐全 / 缺 `members` / 缺
`config_backup_at` / 无聚合口两个键都缺 / 舱没有 `groups`）判据逐一符合；对 **:8080 旧后端**
六台全部报出 `config_backup_at、logical[].members`，对 **:8090 新后端**六台全部返回空串，
362 / 3172 两边都不误报。浏览器实点：:8080 的 3173、818 现在是红色报错条（正文不再空白），
:8080 的 362 仍正常 52 格，:8090 的 3173 是 52 格 + 3 个聚合块 + 7 个成员标签 + 7 个 `T1` 角标。
后端全量 **681 全绿**（未改后端）。

**处置顺序**：先重启生产（`sudo scripts/netpulse_manager.sh` → 3 重启服务），再让现场硬刷新
（Ctrl+F5）；重启后这六台恢复正常显示，这条报错分支退回成「只在真错位时出现」的兜底。

---

## 二十六、 全网设备状态看板（2026-10-29 定案）

**要解决的问题**：运维现在答不出「这台交换机此刻怎么样、最近半年掉过几次」。能查到的三样东西都不可靠——
`switches.status` 恒为 `online`（没有写入方，§2.5）、`last_collect_time` 只在**成功**轮才更新（失败与超时都不写，
所以「很久没变」既可能是设备关机也可能是凭证错）、CPU / 内存与端口概览散在不同页面。
缺的不是更多数据，是**一处能看、且不会给出看起来合理的假结论**的视图。

**明确不做的事**（防止变成第二套网管，§1.6 各行的「不取」都是这个意思）：

- 不做告警升级与通知（§23.5 的主动出口另行评估，本页只显示，不发）；
- 不做任何设备写操作、不取任何配置、不建独立的设备轮询器（§26.2：搭车现有采集轮）；
- 不做性能 KPI 报表与容量预测（那不是状态，是另一件事）；
- 不引入时序数据库——只有 §7.2 的第 27、28 两张表。

### 26.0 决策表

编号沿用 §25 的 D 序列，不再起一套。

| # | 决策 | 理由（反例在哪） |
|---|---|---|
| D12 | **状态只按「可达性」给，不按「数据完整度」给**；`switches.status` 不复用、不再由 API 暴露 | 那一列恒为 `'online'`，是永真的假值（§2.5）。把「SNMP 通」「本轮表读全了」「端口数据是新的」揉进一个布尔，必然有一类故障被它掩盖 |
| D13 | **撤销跨轮自动熔断，改每轮可达性门控**（§10.1） | ① 现场有一批交换机按班次每天只开 8 小时：跨轮闩锁让它在关机 16 小时后仍被跳过，**恢复后第一轮采不到**（2026-10-29 用户拍板）；② 被跳过的轮次不进可用性分母，8 小时在线的设备会显示成 90% 以上甚至接近 100%，而事实是 **33.3%**（§26.5 的算例） |
| D14 | **ICMP 只作第二通道，只允许把状态往保守方向修，不许单独判离线**；通道只走 `/usr/bin/ping` 子进程 | 主判据必须是 SNMP：准入产品的每一轮本来就要拿表，SNMP 通不通直接决定这轮有没有数据。而现场有禁 ICMP 的交换机，把 ping 当主判据会把一整类健康设备画成红的（§1.6 SolarWinds 行方向相反）。主机能力与禁止事项见 §15.11.2 |
| D15 | **可用性百分比必须与覆盖率同时给出**；覆盖率 < 50% 或样本 < 5 **不显示百分比** | 3 个样本画成 100% 是一个看起来完全合理的结论，而它只说明「这三个样本都成功」。这比不显示更糟：不显示是空白，100% 是错误答案 |
| D16 | **采集轮停摆时全部行降为「采样过期」，横幅单独报停摆**，不许出现「77 台同时离线」 | 逐台判据分不开「轮子停了」与「设备真关机」——两者都表现为「时间戳不再前进」。停在全局层面报一次，是唯一能区分的形态（§23.4、§23.5 第 2 条） |
| D17 | **渲染前契约自检**：响应缺 `state` / `observed_at` / `availability.samples` / `coverage` 任一，整块不画并显式报错 | 与 D11（§25.10）同一条纪律：静态文件即时生效、后端要重启才换代码，「新前端 + 旧后端」是必然出现的状态。空白会被读成「全网没有交换机」，那是比报错更糟的假结论 |

### 26.1 与 §1.6 的关系：借了哪几条，不借哪几条

| 来源 | 借 | 不借 |
|---|---|---|
| SolarWinds NPM | 节点详情的四件套形态（状态 + 可用性 + 曲线 + 最近事件）；**状态不来自 trap** | 8 个状态枚举；「ping 失败即 Down」（D14 的理由） |
| Zabbix | 三态可用性里 **`Unknown` = 还没采过** 与「采过但失败」严格分开；`nodata()` 语义 | 轮询/触发器/数据库体系 |
| LibreNMS | 「状态 + **持续时长**」两列（`state_since`）；停用设备灰掉留在列表里 | 「ping 通就算 Up」——采集失败在准入产品里必须可见 |
| Netdisco | **新鲜度按数据源各自算**（它并列显示各类作业的最后时间） | 绝对周期（MAC 50 分钟一轮，准入不能用） |

> **2026-11-03 为「停摆阈值按什么算」补查同一批参照（AGENTS：动笔改设计前先查 §1.6）**，
> 落到本节的就是三条具体做法与一条「没有现成做法」的留痕：
> - **SolarWinds NPM**：`PollerErrorMonitoringPeriodInMinutes` 默认 **10 分钟固定值**，
>   **与轮询间隔解耦**（SNMP 持续轮询错误满 10 分钟才转 Critical）。→ 借的是「阈值可以是运维拍的固定数、
>   不必跟着 `P` 走」这一形态，作为候选 B 评估过，**未采用**：本产品一轮的实际时长由设备数与旁路列档位决定，
>   固定值要么钝要么灵，而实测轮长在库里现成（`task_runs.message.duration_sec`）。
> - **Zabbix**：`nodata()` 一般写成**该监控项间隔的若干倍**（时序判定跟着取数节奏走）。
>   → 借「按间隔倍数」这个形状（本次落地的 `2 × 间隔` 就是它），**不引入它的三态模型**。
> - **Netdisco**：设备页并列显示 `Latest Discover / Arpnip / Macsuck` 的时间戳，
>   **用「陈旧度」报表而不是 up/down**。→ 借「时间戳与判定分开呈现」——界面因此必须把
>   `P` / 实测间隔 / 阈值三个数一起摆出来；**不借「只呈现不判定」**，准入产品必须有停摆这一判。
> - **已查过 §1.6 全部项目，没有「整轮 barrier + 锚定排程」的现成做法**：它们都没有「轮次」这个单位
>   （NPM 是逐实体 × 逐 PollerType 的 `NextPoll`，见 §2.5.2），所以「阈值 = `2 × max(P, 实测间隔)`、
>   覆盖率分母 = `窗口 / 中位节奏`」这组口径为**自写**。自写理由：本方案的结算以轮为单位，
>   节奏一旦被轮长决定，所有「每 `P` 一轮」的近似都要换成实测值，而实测值只有本仓库自己有。

**已查过 §1.6 全表**：没有任何项目提供「设备状态看板」的现成实现可整段搬（NPM 是商业产品、LibreNMS / Zabbix 的页面绑在各自的 ORM 与模板体系上、Netdisco 是 Perl）。本节的**页面与接口为自写**，只借上表列出的语义与列形。

### 26.2 数据从哪来：搭车现有采集轮，不新增调度器

**每一轮、每一台，无论结果如何，都产出一个采样。** 这是整节最重要的一条，因为可用性的分母由它决定。

```
一轮里每台任务的执行顺序：
  取 per-host 锁
  → 门控：ICMP 探测（1 秒）→ SNMP GET sysUpTime.0（4 秒 × 2 次）
  → 写 switch_status（最新态，一行一台，upsert；**先读出旧 state 再覆盖**——
     state_since 与 state_changes 都要用它，覆盖后再读就只能拿到新值）
  → 5m 桶 switch_status_history += 1（samples / up / snmp_down / unreachable 各自加一）
  → 门控通过才继续走本轮完整采集（§10.1）
```

- **门控失败也写**。这是与「采集失败就不记录」的分水岭：设备关机恰恰是最需要被记下来的一件事。
- **`last_collect_time` 与 `observed_at` 是两个时间戳，含义不同，页面上都要显示**：前者是「最近一次**完整采集成功**」（§2.5 的健康度与 MAC 结算用它），后者是「最近一次**尝试**」（可达性用它）。合成一个数就会让「设备在线但表读不回来」与「设备关机」看起来一样。
- **不新增 beat 调度器**：采样跟着 `collect_tick` 走（§2.5.2）。历史滚动与清理是两个**独立的纯 SQL 任务**（§26.6），它们不联网，采集停摆时照样要跑。
- **人工停采的设备不产生采样**（§26.4）：它不进分母，也不会被记成不可达。

**手动刷新两种形态**，都不产生第二套轮次：

| 形态 | 接口 | 行为 | 约束 |
|---|---|---|---|
| 整网 | `POST /api/v1/status/refresh` | 投递一次与 beat 相同的 `collect_tick` | 走全局轮次锁 `netpulse:collect:round`；已有轮次在跑就返回 `202`「本轮进行中」，**不叠加第二轮**（§2.5.2：两轮同时跑会让同一轮数据被算两次） |
| 单台 | `POST /api/v1/status/switches/{id}/probe` | 只做门控（ICMP + GET），只更新 `switch_status` | **不写历史桶、不结算 MAC、不推进 `miss_rounds`**；等 per-host 锁，不抢占正在跑的那一轮；写 `audit_logs.action='switch.status_probe'` |

**ICMP 的用量**：每台每轮 1 个包。77 台 × 960 轮/天 ≈ 7.4 万包/天，对网络可忽略。**禁止把它做成扫描器**（不对网段探测、不对不在册地址探测、不做并发批量 ping）——那会把一个只读看板变成一个入侵检测系统会告警的东西。

**★ 读取侧的 30 秒自动刷新（2026-11-04）。** 上面两种是「让设备重新采」，这一条是「把库里的最新采样重新读一遍」——**纯读，不打设备、不产生轮次**，所以可以高频。

原先列表只在「进页面 / 点刷新列表 / 重登」时拉一次，而 `heartbeatText()` 用 `Date.now()` 在渲染那一刻算、`age_sec` / `freshness` 是服务端在请求时算好下发的快照——页面开着不动，那一行会一直写着「40 秒前 · 新鲜」，实际早已过期。**数字看着是活的、标签还断言「新鲜」，比单纯显示旧数据更容易误导**（2026-11-04 排查「大量设备显示采样过期」时就撞上这条）。

判据三条，缺一不可（`shouldAutoRefresh()`，判据抽成纯函数才测得到）：

| 条件 | 理由 |
|---|---|
| 当前在「设备状态」页 | 别的页面拉它没有意义 |
| 标签页在前台（`document.visibilityState !== "hidden"`） | 后台标签页每 30 秒拉一次是纯浪费；切回前台立刻补一次 |
| 上一次请求已返回 | 慢网下请求会越积越多；**跳过而不是排队** |

约束：

- **静默刷新不置 `statusLoading`**：置了整张表每 30 秒被 loading 遮罩盖一次，用户正看某一行、停在第 3 页时画面反复闪，比不刷新更烦。手动刷新仍走加载态。
- **失败必须可见**：连续失败计数 + 标题栏那句「自动刷新连续失败 N 次 · 数据停在 14:32:10」。静默吞掉的话，「数据停在 14:32」与「此刻就是这样」在界面上长得一模一样（与 §26.8 同一条纪律）。
- **抽屉开着时只搬实时字段**（状态、新鲜度、`age_sec`、可用性、负载等），**不覆盖**已加载的时间线 / 最近事件 / 不可达时段——那些各有自己的接口与粒度，冲掉就是白丢。
- 筛选、排序、页码、分页大小都是独立状态，刷新不重置。
- **与「请求立即采集」是两件事**：后者过全局轮次锁、会催设备，前者不会。

### 26.3 状态模型：库里存四个，页面派生四个

**库里只存观测到的事实**，不存任何「算出来的状态」。

| `state` | 判据（本轮） | 界面文案 | 说明 |
|---|---|---|---|
| `online` | SNMP GET `sysUpTime.0` 通 | **在线** | 注意：门控通不代表本轮表读全了，那由 `collect_ok` 单独记 |
| `snmp_down` | ICMP 通、SNMP 不通 | **SNMP 不可达** | **不写「离线」**。设备在转发流量，是监控这一路断了——文案必须说清是哪一路 |
| `unreachable` | 两者都不通 | **网络不可达** | ICMP 通道不可用时退化为此状态，文案加后缀「（ICMP 未启用，无法区分关机与断网）」 |
| `unconfigured` | 无可用 SNMP 凭证，门控无法进行 | **未配置采集凭证** | 这是配置错误，**不是设备故障**，不进轮次分母（§3.1），也不计入可用性。这一行由**轮次编排**写（`collect_tick` 枚举设备时发现「档案缺失/停用/版本字段不全」，写状态但不投递任务），不产生历史样本 |

> **列表范围**：默认只列 `is_active = 1` 的设备；`is_active = 0`（已退役）默认不显示，页面提供「显示已停用」开关。**退役设备不从列表里消失**：删掉等于「这台设备不存在」这个假结论，而它可能还有未解除的阻断（§23.3 第 1 条）。

**派生四个，全部在读时算，不落库**：

| 派生 | 判据 | 优先级 |
|---|---|---|
| **轮询停摆** | 全局：最近一轮 barrier 未在 `2 × P` 内收口，或 `2 × P` 内没有新轮（复用 `GET /api/v1/collect/freshness` 的判据） | 1（最高：它一出现，全部行都改成「采样过期」，**不允许任何一行显示红色**） |
| **人工停采** | `switches.collect_paused = 1` | 2 |
| **未配置采集凭证** | 行内 `state = unconfigured` | 3 |
| **采样过期** | `now - observed_at > 停摆阈值`（= `2 × max(P, 实测间隔)`，§26.5） | 4 |
| 状态本身 | `state` | 5 |

> **★ 2026-11-04 改：「设备状态」与「采样新鲜度」拆成两个正交维度，上面那条互斥链降级为兼容字段。**
>
> **起因是读数，不是口味。** 2026-11-04 10:38 实测：`due` 里 77 台有 74 台逾期、最老 611 秒，
> 设备页「最后心跳」普遍 5~10 分钟前。互斥链的优先级 4（采样过期）把优先级 5（`state`）整个盖掉，
> 于是整页只剩「采样过期」——**运维读不到「这台到底在不在线」**，而这两件事的成因与处置完全不同：
> 采样过期查采集侧（`P` / `W` / 写放大 / 派发积压），不在线查网络侧（关机 / 断网 / ACL / community）。
>
> **改法**：
> - 服务端下发两个正交字段：`reach_state`（`online` / `snmp_down` / `unreachable` /
>   `unconfigured` / `paused` / `never`，即**最后一次采样的结论，不因陈旧而改变**）与
>   `freshness`（`fresh` / `stale` / `never`，判据仍是 `now - observed_at > 停摆阈值`），
>   外加 `age_sec`（这一次采样距今多少秒，`null` = 从未采样）。
> - `display_state` 与 `state_label` **保留**（旧前端、既有筛选与 `counts` 还在用），
>   但**新界面不许再用它画状态列**。界面上状态列按 `reach_state`、采样列按 `freshness`。
> - 汇总条分两行计数：`reach_counts` 与 `fresh_counts`。停摆时「77 台在线、77 台采样过期」
>   才是真话，合成一行就只剩后者。
> - **拆维不等于拿旧数据当现在**：`freshness = stale` 时，状态列必须并排写「数据 N 分钟前」
>   （`age_sec`，**服务端下发，前端不算时间差**，同 D15）。
>
> **D16 那条判据不变，只换实现方式**：原来靠「把行改成采样过期」来阻止红色误导排障方向；
> 现在改为**停摆时状态列去饱和**（`st-muted`）——文字照实写「在线 / 网络不可达」，
> 颜色只表达「此刻要不要动手」。采样列用中性琥珀，**不借「网络不可达」的红**
> （与「抖动」用紫同一条颜色预算）。列表与详情抽屉都用 `summary.stalled` / `row.stalled` 判，
> 两处不许各判一套。
>
> **回归用例**：`backend/tests/test_status_split.py`（9 条）。其中
> `test_a_stale_but_online_switch_stays_online` 与 `test_a_stalled_whole_network_does_not_flip_reach`
> 是这次要钉住的两条——前者撤掉拆维即红，后者把停摆写回派生链即红。

- **优先级链只有一个目的**：让「红色」只表示「这台设备确实答不上来」，而不表示「我们的采集坏了」。停摆时红色会误导整个排障方向——人去查网络，而问题在本机的 worker 上。
- **★ 停摆阈值 = `2 × max(P, 实测间隔)`，实测那一路读 `task_runs`（2026-11-03 人工拍板落地）。**
  本条**撤销**同日 §2.5.2 里「`age > 2×P` 零改动」的说法，也**推翻**本节前一版写下的
  「不要因为它在长轮机器上常亮就调阈值」——那条是在只有理论推导时写的，手上没有读数。
  实际读数：本机 `P=150`、一轮 234~630 秒，而 `last_collect_time` 写的是**轮次起始**时刻
  （`persist_round(now=moment)`），`age` 的谷底是一个间隔而不是 0 → 阈值比一轮还短，
  **正常运行时横幅也常红**。常亮的告警等于没有告警，而判据 ③ 的「停摆时全部降为采样过期」
  被长期占用，运维就分不清「这次是真停了」。
  - **两个统计量不许互填**：`interval_sec = max(P, 最长有效轮)`（阈值用，保守上界，别因一轮偶发地长就误报）；
    `cadence_sec = max(P, 中位有效轮)`（覆盖率分母用，取上界会把应有轮次算少、把覆盖率抬成恒 100%，
    正是判据 ② 要防的那一侧）。有效轮的三条判据与轮次锁租约**共用同一段取数**，两处不许分叉。
  - **上界夹在 `STALL_INTERVAL_CAP_SEC = 1800` 秒**（与轮次租约同一个数，2026-11-03 拍板），
    夹的是实测那一段，**不夹 `P`**；代价要认：真停摆的检出延迟 ≈ 2 个间隔（本机 ~21 分钟），
    所以另有下一条兜住早的那一段。
  - **读不到实测（首轮、库里没有、DB 抖）一律退回 `2×P`，并把 `interval_source=fallback` 显式下发**——
    界面必须能看出这一句是「按实测间隔判」还是「按 `P` 判」，同「回落必须可见」（2026-10-30 A6）。
  - 文案里必须带上「距上次成功采集」相对的是**本轮起始**：不写这句，「8 分钟前」会被读成
    「这台设备 8 分钟没数据」，而那 8 分钟里有 6 分钟本轮正在跑。
- **★ 排程侧另有一条更早的判据（§26.8，2026-11-03，与上一条互补而不是替代）**：
  `due` 已过期超过 `SCHEDULE_STALL_GRACE_SEC=180` 秒**且 `inflight` 不在** → 「排程未投轮」。
  它与轮长无关，长轮机器上 ≤3 分钟就能发现「轮子没在转」，比等两个间隔的时间判据先知道；
  反过来**排程侧看不出「轮子在跑但一台都没采到」**（2026-10-30 那次 fd 泄漏），那一类仍由
  `last_round`（`attempted>0 && success==0`）负责。**三条判据在界面上分三行，不许合成一条「采集有问题」**。
  Redis 读不到时这条是 `None`（不知道），**不许画成停摆**，也不许画成正常。
- **抖动（`flapping`）是标记，不是状态**：最近 30 分钟的 `state_changes` 合计 ≥ 3 就在状态旁加一个角标，不改变主状态。判据来自 5m 桶（§26.6），不需要额外表。
- **「在线」不等于「数据是新的」**：`switch_status.collect_ok = 0` 时状态仍是 `online`，但「最后探测」列旁标「本轮采集失败」——设备答了 SNMP 而表没读回来，这是另一个故障面。

> **为什么不再写 `switches.status`**：它有建表默认值 `'online'`、全仓没有一处写入，却被 `switch_public()` 原样回给前端——**一个恒真的字段比没有字段更危险**，因为调用方会当它是实时状态。§2.5 已记这条修订；`switches.status` 仍在表里（不删列、不动默认值），但**不再读取、不再暴露**。

### 26.4 门控与停采（细则见 §10.1，这里只写看板侧口径）

- 门控是**每轮**的，没有跨轮记忆（D13）。恢复上界是一轮 `P`。
- **停采是唯一的跨轮开关，只能人工操作**。`switches.collect_paused = 1` 的效果：不进轮次分母、不投递任务、`miss_rounds` 不增不减、看板显示「人工停采（自 <时间>，<备注>）」且**不显示可用性百分比**（分母是 0，不是 0%）。
- 接口 `POST /api/v1/switches/{id}/collect-pause`，请求体 `{"paused": true, "note": "…"}`；写 `collect_paused` / `collect_paused_at` / `collect_paused_note`，审计 `switch.collect_pause`。**不走 `deactivate`**：那会写 `switches_deleted_log`、设置 `is_active=0` 且**没有恢复入口**，语义是「设备已退役」。
- **禁止任何自动停采**：不按连续失败次数停、不按「这台长期不在线」停、不按时间窗停。用户的判断是「采集只能因设备更替而手动停采」——自动停采在设备恢复后会让它永久采不到，而那种沉默比误报更难发现（2026-10-29 拍板）。
- `collect_stale` 事件**每台每小时最多一条**（去重键 `(switch_id, hour)`，§2.5）：旧的「每轮每台一条」在 20 台规模上一夜能造上万行，`detection_events` 被灌满后真正的检测事件被埋掉。

### 26.5 可用性口径：分母是「尝试过的轮次」

```
设备可用性 = (up_samples + snmp_down_samples) / samples
采集成功率 = up_samples / samples              # 只在两者不一致时显示
覆盖率     = samples / (窗口秒数 / cadence)    # cadence = max(P, 实测中位轮长)，截到 [0, 1]
```

- **★ `cadence` 不是 `P`（2026-11-03）。** 锚定排程之后一轮实际是 `max(P, 轮长)`，本机
  `P=150` 而 24 小时实跑 251 轮（平均 344 秒一轮）。仍按 `窗口/P` 算应有轮次会得到 576，
  覆盖率 **43.6% < 50% 门槛** → 三列百分比在**正常运行时整块不显示**（这就是用户报的
  「设备状态不对」的第二条成因，读数在 `test/2026-11-03-schedule-stale-copy/`）。
  取**中位**而不是最长轮：取上界会把应有轮次算少、把覆盖率抬成恒 100%，
  而下面那条「不许恒 100%」是判据 ② 的原文。**阈值用最长轮、分母用中位轮**，
  两个统计量出自同一个 `collect_health.interval_state()`，**不许互填**（AGENTS 记过
  「P95 与中位混用差一个数量级」，同一类错误）。

- **桶里三列互斥、求和等于 `samples`**（`ck_ssh_samples`）：`up_samples` 只计
  `state='online'`（SNMP 通）、`snmp_down_samples` 只计 `snmp_down`（ICMP 通、SNMP 不通）、
  `unreachable_samples` 只计 `unreachable`。**「可达」要在读时用前两列相加**——
  这正是「up = snmp_ok 或 icmp_ok」的口径：一台 ping 得通但 SNMP 挂了的交换机**仍在转发流量**，
  把它算成不可用是把「监控故障」谎报成「设备故障」。这种样本会同时拉低「采集成功率」，
  两个指标一起看才能分清是谁的问题。**`up_samples` 这个列名容易读成「可达样本数」，
  它不是**——这是 DDL 定稿与最早一版公式打架时按更硬的一方（约束「三列求和等于分母」）修口径的结果，
  代码按本节实现，不许按列名想当然。
- **分母是实际尝试的轮次，不是「成功的轮次」**，也不是「应发生的轮次」：前者会把关机时段整段排除（旧方案的错误），后者会把「应用没跑」算成设备不可用。
- **覆盖率按窗口算，不按已有的行算**：`samples` 只统计真的写下来的样本，`窗口秒数 / cadence` 是这段窗口本该有多少轮。**如果把「应有样本数」也存进桶里，应用整段没跑的那几个小时根本没有桶，缺口会被静默抹掉，覆盖率永远是 100%**——那是本仓库反复出现的那类「看起来合理的假结论」。**换成实测节奏当分母不破坏这条**：分母仍然来自请求的窗口，只是除以一个当前节奏；应用停着不动时 `samples=0`，覆盖率照样是 0%。
- **`P` 与节奏变更的影响**：读时用当前 `cadence` 算覆盖率，历史区间若在更短的节奏下采过，覆盖率会虚高，因此**上限截到 100%**；反之（节奏变慢或 `P` 改大）覆盖率会偏低，只会让百分比更保守地不显示，方向安全。这一条是近似，**必须在页面的 `?` 帮助里写出来**，不许假装精确。
- **显示门槛**：覆盖率 < 50% **或** `samples < 5` 时，该窗口显示「样本不足（覆盖率 xx%）」而不是百分比。

**8 小时班次设备的算例**（`P = 90`，**且一轮实际短于 `P`** 时 24 小时 = 960 轮；
锚定排程下若一轮实测 600 秒，则 24 小时只有 ~144 轮，下表所有「样本」列同比例缩小，
**判据不变**——分母是 `窗口 / cadence`，见上面 §26.5 的 `cadence` 条）：

| 情形 | 样本 | 在线样本 | 设备可用性 | 覆盖率 | 页面显示 |
|---|---|---|---|---|---|
| 每天开 8h、关 16h（不知道具体钟点） | 960（每轮都尝试） | 320 | **33.3%** | 100% | `33.3%`，夜间为「网络不可达」 |
| 同上，但旧方案（自动熔断 + 只统计成功样本） | 约 320 + 少量试探 | 约 320 | **90% 以上，接近 100%** | 显示不出来 | 一个**看起来一切正常**的错误结论 |
| 同上，但应用停机 2 小时 | 880 | 320 | 36.4% | 91.7% | `36.4%`，覆盖率一并显示 |
| 同上，但只跑了 3 轮就停了 | 3 | 1 | **不显示** | 0.3% | 「样本不足（覆盖率 0%）」 |

- **夜间 16 小时的「网络不可达」是事实，不是缺陷**。看板不许把这种设备标成异常（没有红色、不进「异常」计数）；要判断它是「规律性关机」还是「随机掉线」，看详情页的**不可达时段分布**（§26.7）——按一天的 24 个小时聚合，22:00–06:00 高、白天低就是排班，白天随机就是真故障。**窗口是 1 小时桶的实际保留期（30 天，§26.6），不是 180 天**：钟点只能从小时粒度读出来，1d 桶聚不出「几点」；起止由接口一并下发，标题跟着数据走。**钟点轴按运维本机时区归格**（详情接口收 `offset_min`）：桶存的是 UTC，直接取 `.hour` 会把「晚 8 点关机」画进「中午 12 点」那一格，而这张图唯一的用途就是看钟点规律——轴一错，整张图就是一个看起来合理的错结论。
- **不设「预期在线时段」**（2026-10-29 用户拍板）：现场是倒班制，开关机时刻不固定，任何「计划在线时间」都是编出来的假设；**只按采集到的事实判断**。

### 26.6 存储：两张表、三级桶、半年

**写路径**（`switch_status` 与 5m 桶都是 upsert）：

- 先用 `UPDATE … WHERE switch_id = ?`，`rowcount = 0` 再 `INSERT`。**不写 `ON CONFLICT`、不写 `MERGE`**（与 §7.3 的既有写法一致，跨库可移植）。
- `switch_status.state_since`：新状态与库里旧状态**不同**才改成当前时间，相同就不动——「持续时长」列读它，不去翻历史表。
- 5m 桶的 `bucket_at` = `floor(now / 300) * 300`（UTC）；`state_changes` 用**库里的旧状态**与新状态比，不同则 +1——这一步不需要额外列，因为旧状态就在 `switch_status` 里。跨桶的那次翻转记在新桶，不重复记。

**负载两列的写入节奏（P4，2026-10-29 接线，开关仍默认 0）**：

- **不是每轮读**。`read_load()` 要对两列各做一次 bulk walk，而实体表的行数按端口规模走（§15.11.1 实测 S5735S 83 行、S12700E 132 行）。W2-1 刚把旁路列按档位降频、整轮从 176.7 秒压到 60.7~69.7 秒（§4.3.9），再把两列**每轮**加回 77 台就是往回走。CPU / 内存是慢变量，15 分钟一次足够画日趋势。
- **节奏用与旁路列档位同一个错开式**：`round_no % LOAD_POLL_EVERY == switch_id % LOAD_POLL_EVERY`，默认 **10 轮**（`P=90` 时约 15 分钟）。逐台错开 ⇒ 不会出现「所有设备同时到点」的那一轮；每轮的读数量 ≈ 总台数 / N。**取不到轮次号（`round_no is None`）时一台都不读**——宁可不采，也不要因为取号失败退化成「每轮全读」。**N=10 是待拍板项**，改成 1 就是每轮都读、5 分钟曲线连续，代价是要重测一次 `T_round`；用 `LOAD_POLL_EVERY` 覆盖，不必改代码。
- **取数段复用旁路列那一段**（`collect_worker.collect_side_blobs`），因此自动带上工人池、per-host 锁、续租检查与单台超时（D18：读列的取数段必须在锁里）。只读**本轮门控通过且 MAC 采成功**的台：连基础列都答不上的台，再补两列只会把单包超时加进整轮，读回来的还是 0 行。
- **两种 NULL 是两件事，写入形状也必须不同**：
  - **这轮没试** = `load_by_switch` 里**没有这台**（`record_sample` 收到 `load=None`）→ `switch_status.cpu_percent` / `mem_percent` **保留上一次的真读数**，桶的 `cpu_samples` 不加一。「这轮没采的列，旧值保留」在 §4.3.9 是对描述列的承诺，这里同样成立——否则页面上的 CPU 每十分钟闪一次空白，而 `switch_status` 是界面唯一的当前值来源。
  - **试过而没读到** = 传一条 `{"enabled": True, "cpu": None, "mem": None, "reason": ...}` → 如实写 NULL，界面显示「**未采到**」。**读失败不许兜底成 0**（§26.8 文案纪律）。
- `fixture_mode`（离线批量写库的测试模式）与 `LOAD_POLL_ENABLED=0` 时**一个包都不发**，`switch_status` 的这两列不动。读侧由 `status_service.list_status()` 的 `summary.load_enabled` / `load_every_rounds` / `load_stale_after_sec` 告知界面：关着显示「未启用」，开着给 tooltip「每 N 轮 ≈ M 分钟读一次」。
- **★ 2026-12-09 撤销上句「不给最后一次读数时间」**：原句的理由是「库里没有那一列，编一个出来比空着更糟」，但实测发现设备不可达后负载**永不重读**，旧值会无上限保留（3172 的 CPU/内存 159 小时未更新，页面仍显示 4% / 14%）。改为 `switch_status.load_observed_at`（最近一次**尝试**读取负载的时刻，NULL = 从未读过），读侧下发 `load_age_sec` / `load_stale`，界面在超龄或设备不可达时标出「N 前读数」并沉底。**`load=None` 时该列也不动**——否则「这轮没轮到」会把旧值伪装成新值。回填只取 5m 桶最后一次 `cpu_samples>0 OR mem_samples>0` 的桶起点（±5 分钟近似），回填不到保持 NULL。

**三级桶与滚动**（都是纯 SQL，独立于采集）：

| 粒度 | 保留 | 由谁生成 | 频率 |
|---|---|---|---|
| `5m` | 7 天 | 采集轮直接在写路径上 +1 | 每轮 |
| `1h` | 30 天 | `status_rollup_1h`：把该小时的 6 个 5m 桶**重算求和** | 每 10 分钟 |
| `1d` | 180 天 | `status_rollup_1d`：把该日的 24 个 1h 桶**重算求和** | 每小时 |

- **重算整桶，不做增量加法**：任务重跑、补跑、并发都不会重复计数，这条比「写入时原子累加」简单得多，也更容易验证。
- **滚动任务不搭采集轮也不依赖它**：采集停摆时，已经采到的数据仍要滚上去；反之采集恢复后，空的 1h 桶会由下一次滚动补出来（`samples = 0`），覆盖率据此下降——**这正是我们想要看到的**。**零桶只对「有过至少一个 5m 样本」的设备补**：从未采样过的设备写 0 行等于把「从未启用」伪装成「采了 0 次」（2026-10-29 P2 实现时定案）。人工停采期间的 0 桶是事实（那段时间确实没采），不回填、不抹平。
- **滚动与清理合在一个 `netpulse.status_maintenance` 任务里，beat 每 10 分钟一班**（2026-10-29 P2 落地定案）：三个操作都是重算/删除整段、跑多遍无害，`1d` 滚动与清理搭同一班车，不单列 beat 条目；task_name 仍按 `status_rollup_1h` / `status_rollup_1d` / `status_cleanup` 分记 `task_runs`，便于排查「数据为什么没滚上去」。回填窗口：小时 7 天、天 31 天——更早的缺口没有数据，补 0 行没有信息量。
- **★ 三班改动（2026-11-04，容量第 2 步）**——都发生在这一班车自己身上，**判定与桶的内容一行没改**：
  1. **换队列**：`netpulse.status_maintenance` 从 `collect` 移到 `maintenance`，由 `netpulse-maintenance-worker`（`--concurrency=1`）消费。理由与实测数字见 §11.1 那行；关键点是派发器的 `room = W − inflight` **只数 `poll_switch` 的 claim**，同队列的长任务在容量算式里是**隐形的**，所以「按容量派发」会长期少算 1~2 个槽。`task_routes` 与 beat 的 `options.queue` **必须同时改**（beat 投消息时带的队列优先于路由表，只改一处两边都不报错）。
  2. **`rollup_hours` / `rollup_days` 各减一次 N+1**：原有的「每台 × 每个桶」逐桶 `SELECT` 已有行（77 台 × 169 小时 = **13,013 次**，按达梦单条往返 6.75 ms 算 ≈88 秒，**这是算术推断**）改成 `_existing_buckets()` **一次读回窗口内已有的桶**、在内存里比对。「内容没变的行不动」这条比较逻辑**一行没改**，判据是 `tests/test_maintenance_queue.py` 里那两条「问库次数不随桶数增长」与「`_bucket_row()` 零调用」。
  3. **耗时进库**：`run_maintenance` 与 `alert_digest._record()` 不再把 `now` 同时当 `started_at` / `finished_at`，`message` 里带 `duration_sec`，`rollup_*` 另带 `read_sec` / `sum_sec` / `rows_5m` / `buckets_checked` 四个数。**原注释那句「任务本身是纯 SQL，用真实时钟算出的耗时不反映任何有用的东西」被实测推翻并撤销**——耗时恰恰是这里唯一有用的东西：它反映这一班占了 worker 多久，而当时排查只能去翻 `journalctl`。同时新增一行父记录 `task_name='status_maintenance'`（整班时长、`guard` 状态、各步耗时），并给单槽加 **`netpulse:maintenance:busy` 短锁**（TTL 1800 秒 > 单班上界）：拿不到就跳过**并写一行 `task_runs`**（跳过不许静默），**Redis 读不到时照跑**并显式记 `guard=degraded`。
     > 增量滚动（用标记表把回填窗口收成「只有当前桶 + 有变动的桶」）**本步没做**，条件是 2B-1 之后整班仍 > 20 秒；届时才建第 30 张表 `status_rollup_state`（§7.2）。

**清理**（`status_cleanup`，随 `status_maintenance` 每班跑，删到期的就删）：

- `5m` 超过 7 天、`1h` 超过 30 天、`1d` 超过 180 天的一律删除；**180 天是硬上限**（用户口径：只保留最近半年），不允许配得更大。
- 批量删（每批 ≤ 5000 行，按 `bucket_at` 范围），避免一次长事务把库锁住。
- **`DROP PARTITION` 只在整月都超过 180 天时可用**（那时三种粒度都已过期）；7 天 / 30 天的过期数据只能用 `DELETE`——同一张表里还有 `1d` 行，整月 DROP 会把它们一起带走。
- **清理失败要可见**：连续两天清理失败（`task_runs.status != 'ok'`）就在看板横幅提示「历史清理失败，保留策略未生效」——否则数据会一直涨，直到库满。

**容量估算**（77 台）：`5m` 77 × 288 × 7 ≈ 15.5 万行；`1h` 77 × 24 × 30 ≈ 5.5 万；`1d` 77 × 180 ≈ 1.4 万。合计约 22 万行、两个索引，达梦无压力。**不建原始轮次表**：`P=90` 秒下一天 7.4 万行、半年 1350 万行，而页面只用到桶。

> **★ 这条估算在 2026-11-04 有了实测对照，两个数不能互填**：库里 `5m` 实际只有
> **38,970 行**（全表，最早 10-29 07:45 UTC），按台 **中位 ≈506 行 / 6 天**，
> 也就是**每 288 个 5 分钟桶里只有约 84 个有行**。原因是这张表只在**该桶里有样本落地时**才建行——
> 机器没开、beat/worker 没跑、整台停采的那几天一个桶都不会有（实测 10-31 与 11-01 **两天全 0 行**）。
> **15.5 万那个数因此是「全网全天在线」的上界**，用来判断「达梦压不压得住」没问题；
> **但用来估一次读回多少行就会高估 4 倍**——`rollup_hours` 实测 `read_sec` 1.9~2.8 秒，
> 它读的是**库里真实存在的那 3.9 万行**，不是名义上的 15.5 万。**引用这两个数时必须说明是哪一个口径**
> （设计上限 / 当前实测），别把实测值当上限填进保留期表，也别拿上限去解释实测耗时。

### 26.7 接口与界面

**接口**（全部只读，除停采与刷新）：

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/status/switches` | 列表：每台一行 + 顶部 `summary`（按状态计数、停摆标记）。**服务端算好派生状态与百分比再下发**，前端不做可用性算术 |
| `GET` | `/api/v1/status/switches/{id}` | 详情：`switch_status` 全字段 + 停采信息 + **最近 20 条 `detection_events`**。**不是「`last_error` 变化」**——错误史不落任何表，`switch_status.last_error` 只有当前值，「最近 20 条」没有存储来源（P3 落地时更正）。24 小时不可达分布由 `/histogram` 口径单独挂在 `unreachable_hours` 上 |
| `GET` | `/api/v1/status/switches/{id}/series` | 曲线：`?granularity=5m\|1h\|1d&from_at=&to=`（缺省最近 24 小时；`to <= from_at` 直接 `400`），返回桶数组与每桶的 `samples` / `up`（= 可达，读时相加）/ `online` / `snmp_down` / `unreachable` / `avg_rtt_ms` / `cpu` / `mem` |
| `POST` | `/api/v1/status/switches/{id}/probe` | 单台手动刷新（只更新最新态） |
| `POST` | `/api/v1/status/refresh` | 整网手动刷新（走轮次锁） |
| `POST` | `/api/v1/switches/{id}/collect-pause` | 停采 / 恢复（§26.4） |

**列表列**（照 NPM 节点详情 + LibreNMS 列形裁剪，只保留运维真会看的）：

`设备名` / `管理 IP` / `状态（含持续时长与抖动角标）` / `最后探测（探测发起时刻；相对时间 + 绝对时间 tooltip）` / `运行时长（uptime）` / `端口 up/总数` / `CPU` / `内存` / `24h` / `7d` / `180d` 可用性（各带覆盖率） / `操作（刷新、停采）`

- **`端口 up/总数` 读 `switch_ports` 现算，不落快照**：单一真相原则（§5.1），存一份就必然有一天和端口表不一致。
- **CPU / 内存**在 `LOAD_POLL_ENABLED = 0` 时显示「未启用」；采到但为 NULL 显示「未采到」。**两者都不写 0%**。这两列是**降频列**（§26.6）：库里存的是「最近一次读到的值」，年龄由 `load_observed_at` 给出；超龄阈值 = `2 × LOAD_POLL_EVERY × P` **按当前节奏现算**（`P=150` 时约 50 分钟，**不写死 15 分钟**——那是 `P=90` 的例子）。值非空且超过阈值、或设备不可达/本轮采集失败时，单元格显示 `6%（12.8 小时前读数）` 并置灰，排序沉底；表头 tooltip 必须说明「最后读数不是当前值」。
- **列名（2026-12-09）**：原「最后心跳」更名为「最后探测」，原「采样」列更名为「数据新鲜度」；`fresh` 用中性色，绿色只留给「在线」。§26.3 / §30 的历史段保留旧称，不回改。
- **可用性列**：覆盖率不足时显示「样本不足」，停采时显示「—」，从未采样显示「未采样」。

**列表的筛选 / 排序 / 分页（2026-10-30）**：

- **设备名与管理 IP 拆成两列**（原先把 sysname 与 IP 挤在一格里）。按 IP 找人时看不出哪一列可排，而「这台 IP 在哪一行」是翻这张表的第一句话。两列都用 `min-width`（180 / 150）、**不给固定宽度**：剩余水平空间按比例分给它们，窄屏各自可读、宽屏不浪费。
- **顺序固定为「过滤 → 对全集排序 → 切出当前页」**，与台账（2026-10-27）同一套。列上 `sortable="custom"` 只负责画箭头，比较在 app.js 做；若先切页再排序，排的只是当前这一页内部的顺序，翻页又重排一次——那正是「点表头排序没反应」。
- **默认 IP 正序、页长 20**（备选 20 / 50 / 100 / 200 / 500；2026-11-23 从 15 / 30 / 50 统一到全站口径，页长上限放到 500——旧口径「再大一页就要滚」已被用户明确要求覆盖）。IP 按每段数值比，不按字符串（`192.127.241.11` 不许排在 `192.127.241.5` 前面）。
- **两个方向都沉底的是「不知道」**：CPU / 内存的「未采到 / 未启用」、可用性的「样本不足」在正序与倒序里**都排在最后**。排序方向不参与它们的比较——乘了方向之后倒序会把它们翻到第一屏，等于按「最差」展示那几台；折成 0 更糟，那是把「没读到」画成 0%（文案纪律在排序上的同一条）。
- **状态列的正序 = 该看的在前**（2026-11-04 起按 `reach_state`，不再有 `stale` 这一档）：`snmp_down` → `unreachable` → `unconfigured` → `never` → `paused` → `online`。采样列另有一套方向：`stale` → `never` → `fresh`。**「只看异常」= 设备侧不在线（`snmp_down` / `unreachable` / `unconfigured` / `never`）** 或 **采样过期**——拆维之后「在线但采样过期」**必须留在异常集合里**（数据旧了也是「不知道」），所以异常集合里**允许出现 `online` 与 `paused`**，排除的只是「在线/停采 **且** 采样新鲜」这一类。
- **状态筛选项从数据里取**，只列出现过的 `reach_state`（2026-11-04 起；此前是 `display_state`），文案用服务端下发的 `reach_label`；不在前端另抄一份枚举——与汇总条「只列真正出现过的态」同一口径（多列一个 0 台的态会被读成「有这一栏要关注」）。**「采样过期」不是这里的选项**：它属于另一个维度，用独立的「只看采样过期」开关筛，混进状态下拉就等于允许用设备状态的口径去筛采样问题。
- **筛选条件一变就回第 1 页；页码越界夹回最后一页**（停采一台或改小页长后 `page` 可能超过总页数，越界那页渲染成空表，看上去像「数据没了」）。
- **两个点击入口都复用现成的东西（2026-10-30）**：`设备名` 点开详情抽屉；`端口` 那一格（`up / total` 两个数）点开的是**台账那一份**端口可视化弹层（`openPortPanel` + `port-panel-body`，§二十五）——**全页只有一处 `portPanelVisible` 弹层，不另造一套**，否则两套布局迟早漂移（D9 的同一条理由）。整行也绑了 `@row-click` 开详情，所以这两个格子上必须 `@click.stop`，否则点「端口」会先被行点击抢去开抽屉。这个接口只给 `ports_up` / `ports_total`、**没有台账的 `port_count`**；两边数的都是 `switch_ports` 行数，所以 0 口置灰照旧用 `!ports_total`，不为了一个判据去改接口。
- **断言脚本**：`test/2026-10-30-status-list/test_status_list.js` 加载真实的 `frontend/static/app.js`（最小 Vue 桩）跑 21 条，覆盖默认页长、跨页全序、IP 数值序、两类沉底、状态序、「只看异常」、筛选回首页与页码夹紧；另有 4 条钉点击入口（`openPortPanel` 用的就是状态行的 `id`、弹层全站只有一处、端口列不引用 `port_count`、设备名仍 `@click.stop`）。**做过反向验证**（把沉底比较乘上排序方向 → 2 条立刻变红）。
- **卡头整条删除，动作并入工具条右端（2026-11-28）**：「刷新列表 / 请求立即采集 / 30 秒自动刷新提示」先从卡片标题栏挪进 `.table-tools` 最右（同白名单页口径），与搜索框同一行——卡头既重复页面名又把操作分成两处，读起来像两块功能。同日再把标题与计数也一起删掉：**「设备状态」与顶栏面包屑重复，「77 台」与分页条「共 77 条」重复**（§30.21 第 6 条「一个数字只说一次」）；原先卡头唯一还说得上的用途是筛选时显示「命中 / 总数」，但筛选后分页条已给命中数、汇总条各状态 chip 相加就是总数，两处都另有落点。实现上**不给 `<template #header>` 槽**——只藏标题文字会留下带下边框与内边距的空 `.el-card__header`，仍占一条横栏。**工具条本身不带 `v-if="statusData"`**：请求失败时 `statusData` 为 null，筛选项没意义但「刷新列表」正是重试入口，只把筛选项包进 `<template v-if="statusData">`，按钮常驻。`.table-tools .st-actions { flex: none; }` 防止左侧长筛选压扁按钮组；抽屉里的 `.st-drawer-actions` 不在工具条内，不受影响。
- **页头导语整段删除（2026-11-28）**：原先那段「状态来自最后一次采样的门控 / 在线不代表表读全 / 不可达多为下班关机 / 采样是另一个维度」已删。`heading: false` 之后页头只剩这段没有标题的说明，读起来悬空；它说的几件事在页内已各有落点——状态与采样拆成两列并各带提示、工具条「只看异常 / 只看采样过期」说明两维关系、顶部停摆横幅与详情的不可达时段分布讲「数据旧」与「下班关机」。`lead: ""` 时模板连 `<header>` 都不渲染，与交换机 / 白名单页一致；`title` 留给面包屑。
- **视觉收敛（2026-11-28，按 `gemini-frontend-design` 评审）**：正文只用 13 / 14 / 20px 三档（原散在 10 / 12 / 12.5 / 13 / 15 / 20px 六档），绿色统一到 `--np-ok`；汇总 chip 只着色加粗，撤掉 tinted 底色与边框，颜色预算留给表里真要动手的行。状态格首行只放「状态 + 持续时长 + 数据龄期 + 抖动」，`note` / 停采备注 / `last_error` 另起同一字号的诊断行；页尾说明拆成短句段。窄屏（`max-width: 960px`）隐藏运行时长、CPU、内存、180d 可用性，**表上方明说隐藏了什么**，判定异常所需的设备名 / 管理 IP / 状态 / 采样 / 操作一列不藏。**只改呈现，不改 §26.3 / §26.7 的派生与颜色语义**，`app.js` 一行未动。

**详情抽屉**：

1. **状态时间线**：180 天按天、30 天按小时、7 天按 5 分钟。每格只有三种颜色（在线 / SNMP 不可达 / 网络不可达）+ 灰色（无样本），**灰色必须与三色视觉可区分**——它是「不知道」，不是第四种状态。
2. **可用性双条**：设备可用性 / 采集成功率，两条并排。两者差得多 = 监控这一路的问题，不是设备的问题。
3. **不可达时段分布**：按「一天的 24 个小时」聚合，直方图；窗口 = 1 小时桶的实际保留期（30 天），由 `unreachable_hours.days` 下发给标题，**界面不许写死 180 天**。归格用运维本机钟点（详情接口的 `offset_min`）。这是区分「排班关机」与「随机掉线」的唯一判据（§26.5）。
4. **负载曲线**：CPU / 内存（`LOAD_POLL_ENABLED = 1` 才有）。
5. **最近事件**：`last_error` 的取值变化 + 该台的 `collect_stale` / `block.*` 审计（复用现成接口，不新建）。

**曲线自绘 SVG**，不引新库（与 §25 的无构建前端一致；vis-network 只服务于拓扑，不给曲线用）。

**文案纪律**（每一条都对应一种被误读过的结论）：

| 不写 | 写 | 因为 |
|---|---|---|
| 离线 | **SNMP 不可达** / **网络不可达** | 「离线」无法区分是设备关着还是我们读不到 |
| 正常 | **在线** | 「正常」会被读成「这台不需要看」 |
| 0% / 0 次 | **未启用** / **未采样** / **未采到** | 0 是「闲着」，不是「不知道」 |
| 100% | 100%（**同时给出覆盖率**） | 没有覆盖率的 100% 就是「这三个样本都成功」 |

**契约自检（D17）**：`statusContractIssue(payload)` 只查模板真会读、读不到会抛错或给出假结论的键——`state`、`observed_at`、`availability.samples`、`availability.coverage`、`availability.collect_rate`、以及有 `paused` 时的 `paused_info.paused_at`。命中就渲染报错条并**整块不画**，文案点名缺哪些字段并指向「重启服务后刷新」。**`collect_rate` 在键名单里是因为抽屉里那第二条进度条**：可用性是「可达」（`up + snmp_down` 读时相加，§26.5），采集成功率是纯 `up_samples` 占比，前端不做算术，所以两个分子都得由服务端算好下发——只给一个百分比的话，「设备 100% 可用 / 采集 50% 成功」这种真实形态在界面上画不出来。

**颜色预算**：整页同一屏最多两处红色（停摆横幅 + 真不可达的行）。红成一片等于没有信号——这是 §25.6 D1「状态已占满颜色」的同一课。

### 26.8 开关与失效模式

| 开关 | 默认 | 作用 | 关掉时页面显示 |
|---|---|---|---|
| `STATUS_DASHBOARD_ENABLED` | `1` | 页面与接口 | 菜单项隐藏，接口 `404`（不是返回空数组——空数组会被读成「全网没有交换机」） |
| `ICMP_PROBE_ENABLED` | `1`（启动自检失败自动置 `0`，§15.11.2） | ICMP 第二通道 | 状态只剩 SNMP 判据，文案加「（ICMP 未启用，无法区分关机与断网）」 |
| `LOAD_POLL_ENABLED` | **`1`**（2026-10-29 人工拍板，从 0 改成 1） | CPU / 内存采集 | 「未启用」。**改默认的前提是 §15.11.1 三关全过**（补 MIB 原文 → `resolve_oids.py` 核叶 → 三台两种固件与 `display cpu-usage` 对拍）；离线夹具与批量写库必须显式设 0（`tests/test_dm.py::DmFixture`），否则单测会对 10.255.8.x 真发包 |
| `LOAD_POLL_EVERY` | **`10`** | 负载读的间隔（单位：**轮**），逐台错开 | 非法值回落 10、不抛（采集轮不能因为一个环境变量写错就崩）；`0` 与负数按 `1` 执行 = 每轮都读。**待拍板**，见 §26.6 |
| `STATUS_RETENTION_DAYS` | `180` | 历史保留上限 | **不允许超过 180**，配置更大时按 180 执行并记一条告警日志 |

**失效矩阵**：

| 失效 | 页面表现 | 不允许的表现 |
|---|---|---|
| 采集轮停摆 | 全部行「采样过期」，横幅「采集已停摆 <时长>」 | 77 台全部红色 |
| 运行参数回落（`W` / `P` 没配过） | 横幅「采集周期 P 用的是默认值」+ 阈值旁标「默认值未确认」 | 把 `2 × 90` 的阈值当成实测结论 |
| ICMP 自检失败 | 状态只有 SNMP 一路，文案注明 | 全部设备「网络不可达」 |

#### 26.8.1 告警提示框（2026-11-02 新增；本轮人工拍板：出口做在页面上，不接外部 webhook）

设备状态页顶部一个提示框，`summary` 驱动，**没有要说的就整框不画**（不发「一切正常」，§26.7 文案纪律）。四条判据，按严重度排：

| 条目 | 判据 | 级别 | 为什么要它 |
|---|---|---|---|
| **最近一轮一台都没采到** | `summary.last_round.attempted > 0 且 success == 0` | `error`，**排在第一条**，并把 `task_runs.message.failed[0].detail` 原文带出来 | 2026-10-30 那次 fd 泄漏：**轮子在跑、每轮 0.3 秒、77 台全失败、静默约 58.8 小时**。原来的停摆横幅只说「距上次成功采集 X」，分不清「beat 没投轮」与「投了但全失败」；后者库里有原因，界面没端上来。有这一行，当时就会直接读到 `[Errno 24] Too many open files` |
| 采集已停摆 | `summary.stalled` | `error` | **原文案原样保留**（D16：不许画成「77 台同时离线」）。与上一条同时成立时**合并成一条**（阈值与距上次成功时长并进 detail），同一条判据不画两遍。**2026-11-03 起阈值后面必须带上来源**：`2 × 间隔 X 秒（实测一轮最长 Y 秒，P = Z 秒）`，读不到实测时写「按 2×P 判」，字段缺失（新前端 + 旧后端）时明说「阈值口径来自旧后端」；detail 里还要写一句「距上次成功采集」相对的是**本轮起始** |
| **排程未投轮**（2026-11-03 新增，`summary.schedule.stalled === true`） | `due` 过期超过 `grace_sec=180 秒` 且 `inflight` 不在 | `error`；**未触发时间停摆时单列一条**，已触发时并进停摆那条的 detail | 时间判据要等 `2 × 间隔`（本机 ~21 分钟）才报，而「有没有人在投轮」排程自己当场就知道。这条**与轮长无关**，专治长轮机器上「报得太晚」；反向也成立——**它看不出「轮子在跑但一台都没采到」**（那一类是上面第一条），所以两条**分两行**，不许合成一条「采集有问题」 |
| **排程状态读不到**（`summary.schedule.available === false`） | Redis 不可用 / 三键从未写过 / 读抛异常 | `warning`，写明 `reason` | 这条是**判据降级**而不是采集故障：「不知道」既不许画成停摆也不许画成正常（与 §2.4「读可降级、写必须拒绝」、§27.9「人工停采不进异常事件」同一条口径） |
| 未释放的阻断记录 | `summary.open_block_records > 0` | `warning` | 「要人动一下」那一类：端口可能还在设备上关着（§5.6.2「点一次不等于复原」） |
| 不在线台数 | 非停摆时，`snmp_down` / `unreachable` / `unconfigured` / `never` 合计 > 0 | `warning`，文案指向「只看异常」 | **停摆时不列**——那时每一行都被降成「采样过期」，逐台计数没有信息量（判据 ③） |

三条不许回退的写法：

1. **计数全部由服务端算好下发**（`last_round` / `open_block_records` 都在 `status_service.list_status` 里），**前端不做计数、不做可用性算术**（D15 同一条）。
2. **`last_round` 缺失（新前端 + 旧后端，静态文件立刻生效而后端要重启）必须显式说「后端版本过旧」**，不许静默当成「没有故障」——这与 D11 / D17 的契约自检是同一条纪律。
3. **没有 `counts` 的轮次不算「0 台成功」**：`round_busy` / 开关关闭 这些形态 `last_round` 返回 `None`，报成故障就是一次假告警。

> **与 §27 的分工**：本节是**给人看的出口**（人在界面上）；§27 是**给系统的出口**（推给 webhook）。本轮拍板只做前者，`alert_channels` 保持 0 行、§27 仍是 API-only。
> **代价要记明白**：页面提示框**不会主动找人**——2026-10-30 那次故障期间横幅本来也是亮着的，只是没人打开这一页。所以「静默失效要有主动出口」（§23.5）这条**只算部分兑现**；真兑现需要 §27 那条通道（成本 5 分钟 + 一个接收端点），留作待拍板。
> 验证：`test/2026-11-02-alert-box/`（`test_alert_box.js` 12 条判据 + `verify_alert_box_api.py` 真发一次请求）。
| 5m 桶写入失败 | 最新态仍更新，可用性不动 | 用最新态倒推一个假的样本 |
| 历史被清空 / 新库 | 「样本不足」，曲线空白 | 显示 0% 或 100% |
| 时钟倒退（NTP 回拨） | 该样本丢弃并记 `last_error`，页面时间戳取 `min(now, observed_at)` | 写入一个负的 `state_since` 间隔 |
| 停采设备 | 「人工停采」+ 时间 + 备注 | 显示 0% 或红色 |
| 清理任务连续失败 | 横幅提示保留策略失效 | 静默（库会满） |
| 新前端 + 旧后端 | 报错条 + 整块不画（D17） | 空白 |

### 26.9 工时与验收

> **落地状态（2026-10-29）**：P0 / P1 / P2 / P3 / P4 **已落地**（P3 = 六个接口 + 前端页 + 详情抽屉 + D17 契约自检；P4 = 负载两列接进采集轮与单台刷新，见 §26.6）。
> **P6 进行中（2026-10-30）**：Redis / worker / beat 已部署并实跑，滚动时区缺陷已修（见下面第 4 条）；判据 1 与判据 6 的旧后端分支仍未做。
> **`LOAD_POLL_ENABLED` 默认已改成 1**（2026-10-29 人工拍板，§26.8），节奏仍 `LOAD_POLL_EVERY=10`。
> P4 的判据在真机跑之前先离线钉住：`test_status_probe.LoadCadenceTests`（错开式、默认 10、非法值回落、`round_no=None` 不读）、
> `test_collect_concurrency.LoadPollTests`（只把到点的台放进取数段、读失败写 `cpu=None` + `reason` 不写 0、没到点的台**不在返回值里**、在同一把 per-host 锁里、凭证解析不出来不连坐）、
> `test_dm.py::StatusStoreTests.test_load_absent_keeps_value_and_failed_read_writes_null`（两种 NULL 的落库形状）。
> 七条验收判据：判据 2 / 3 / 4 / 5 / 7 各有对应单测（`test_dm.py::StatusStoreTests` 的
> `test_shift_pattern_reads_33_percent_in_all_three_windows`、`test_icmp_reachable_switch_has_low_collect_rate`、
> `test_stall_overrides_every_row`、`test_list_status_derives_chain_and_availability_gate`、
> `test_switch_public_no_longer_exposes_status`、`test_collect_pause_takes_the_switch_out_of_the_denominator`）；
> 判据 3 另外用真实数据核过——采集停摆期间全站 77 台同时显示「采样过期」且**没有一行是红色**，横幅出现。
> **判据 1（真机断电 → 一轮内 `unreachable`、恢复供电 → 一轮内回 `online`）需要有人真的断一台设备的电，尚未做过。**
> **判据 6 的新后端分支已实点通过**（2026-10-29，浏览器登录 `#status` 打开详情抽屉）：抽屉五段全渲染、
> `unreachable_hours` 是 `{counts,from_at,to_at,days,buckets,offset_min}` 且 `offset_min=480` 原样回显、
> `summary.load_enabled` / `load_every_rounds` 到位、无 D17 报错条。**旧后端分支仍未做**（要另起一个旧版进程才演得出来）。
>
> **★ 实点抓到三处「单测全绿也带着走」的东西，都记在这里：**
>
> 1. **单台手动刷新在 P3 提交里就是 500**——`httpapi.py` 引用了 `probe_switch_status` 却**没有 import 它**，
>    每次点「刷新这台」都是 `NameError`。**本仓库没有 HTTP 层测试**（无 TestClient / httpx），
>    端点函数体里的全局名只有真发一次请求才会解析，`import netpulse.httpapi` 对此完全无感。
>    补了一次性扫描 `test/2026-10-29-p6-verify/scan_endpoint_names.py`（用 `dis` 取每个端点闭包里的
>    `LOAD_GLOBAL`，逐个查模块命名空间），**并配了反向用例**：对 HEAD 版跑它恰好报出 `probe_switch_status`，
>    对工作区版本报「无」——否则「扫出来是空」既可能是干净也可能是脚本坏了。
> 2. **看板要出数还差一个进程**：实点时 5m 桶有行、**1h / 1d 桶 0 行**，因为
>    `netpulse.status_maintenance`（beat 每 10 分钟）没有跑。于是 24h / 7d / 180d 三列永远是「未采样」、
>    时段分布永远是空图。**这不是判据 2 的算术错**——读侧算的是「窗口里有没有桶」，没有就是「不知道」。
>    部署上缺的是 worker/beat，不是代码。**2026-10-30 已补**：起了 `netpulse-redis-1` +
>    Celery worker（`collect` / `enforce` 两队列）+ beat，**`SNMP_COLLECT_ENABLED` 仍保持默认关**
>    （beat 只登记 `status-maintenance`，不会自动全网轮）。1h 写出 1386 行、1d 154 行（77 台 ×
>    18 小时 / 2 天，缺口按 `samples=0` 显式补齐）；beat 08:31:21 自动投递、worker 2.4 秒执行成功，
>    内容没变时 `written=0`（**幂等在生产路径上也验过**）。**注意：三列的百分比今天仍不会出现**——
>    24h 窗口要 960 个样本、门槛是 `samples≥5` 且覆盖率 ≥50%，必须让周期采集连续跑满窗口；
>    现在每台只有 2 个样本，接口如实回 `displayable=false` + `availability=null`。
> 3. **「读可降级」在手动刷新这条路上原先从不成立**（§2.4 的判据被代码写歪了）。
>    `services.probe_switch_status()` 用 `try: redis = redis_client() except: None` 判 Redis 是否可用，
>    而 **`redis_client()` 是惰性的**（它自己的 docstring：「连不上不抛」，只造客户端不连接）——
>    于是 `redis` 永远非 `None`，`RedisHostLock.try_acquire()` 在第一次真连接时抛 `StoreDown`，
>    **没起 Redis 的机器上「刷新这台 / 整网跑一轮 / 停采」一律 503**，且 `on_store` 把所有 `StoreDown`
>    都回成 `"nonce store"`（那个 handler 是为登录 nonce 写的），运维看了不会去查 Redis。
>    **修法是拿锁之前 `redis.ping()` 一次**（`socket_connect_timeout=2`，最多多等 2 秒），
>    连不上才回落 `MemoryHostLock`——探测只读设备，符合 §2.4「读可降级、写必须拒绝」。
>    教训的形状与 §1.6 那条同款：**注释里的判据与代码里的判据不是同一件事**，
>    「造客户端会不会抛」回答不了「Redis 现在连不连得上」。
> 4. **★ 滚动任务在 beat 真跑的第一分钟里就全挂了**（2026-10-30）：
>    `status_rollup_1h` 报 `TypeError: can't compare offset-naive and offset-aware datetimes`，
>    每 10 分钟一次、一天 144 次全失败。成因是**两端口径不一致**：celery 任务传
>    `datetime.now(timezone.utc)`（aware），而 `bucket_at` 从达梦读出来是 naive，
>    `max(first, hour_start(origin))` 直接抛。**单测全绿是因为它们一律传 naive 常量**
>    （`test_dm.py` 的 `NOW`）——和判据 3 那条「停摆形态」同一个形状：**测试用的形状与生产入口用的形状不是同一个**。
>    修法：`status_rollup._naive()` 在三个任务入口把 `now` 归一到 naive UTC（与
>    `status_service._naive` 同口径，后者早就记过「DM8 绑定 aware 参数做范围比较会被静默比丢」）；
>    回归用例 `test_rollup_accepts_aware_now_from_beat` **专门喂 aware `now`**。
>    顺带删掉 `rollup_hours` 里重复执行了两次的同一段 `data_rows` 查询。
>    **1d 之所以只报 `written=0` 而不报错**：它依赖 1h 的行，1h 失败后 1d 自然没有可滚的数据，
>    **静默 0 行和「真的没数据」在返回值上一模一样**——查这类问题要把三个任务的结果一起看。

| 阶段 | 内容 | 人日 |
|---|---|---|
| **P0** | 补 `HUAWEI-ENTITY-EXTENT-MIB` 原文 + `resolve_oids.py` 核两个叶（§15.11.1）；`icmp_probe.py` + 自检四项 + 单测 | 0.5 |
| **P1** | `016_switch_status.sql`；两个模型；门控接线（删 `circuit.py` 与 `open_ids`）；采样写两张表；`switch_public()` 去 `status` | 1.5 |
| **P2** | 5m 桶写路径、`status_rollup_1h` / `1d`、`status_cleanup`、beat 注册（**独立于 `SNMP_COLLECT_ENABLED`**） | 1.0 |
| **P3** | 六个接口 + 前端页 + 详情抽屉 + 契约自检 | 1.5 |
| **P4** | 负载两列（`LOAD_POLL_ENABLED` 默认关 → §15.11.1 通过后开） | 1.0 |
| **P5** | V7 / `CHANGELOG.md` / `AGENTS.md` 定稿 | 0.5 |
| **P6** | 验证：单测 + 前端实点 + 真实数据核对 + 重启生产 | 0.5 |
| 合计 | | **6.5** |

**验收判据（每条都可执行，不写「体验良好」这类话）**：

1. **关机与恢复**：断掉一台设备的电源 → 一轮后 `state = unreachable`；恢复供电 → **一轮内**回到 `online`（上界 `P`）。**不许出现「恢复后仍然不采」**——这条是 D13 的直接验收。
2. **可用性算术**：单测喂入「8h 有样本、16h 全不可达」的桶序列，24h / 7d / 180d 三个窗口都应为 `33.3% ± 0.5`，覆盖率 100%。
3. **停摆形态**：停掉 worker → `2 × P` 后全部行变「采样过期」，**没有任何一行是红色**，横幅出现。
4. **样本不足**：覆盖率 < 50% 或 `samples < 5` 时不出现百分比。
5. **契约**：`switch_public()` 的响应里**没有** `status` 字段（契约测试钉住）。
6. **前端**：对旧后端返回的缺字段 payload → 报错条且整块不画；对新后端 → 正常渲染。
7. **停采**：停采后该台不在轮次分母里（`task_runs.message.counts` 的总数减一），`miss_rounds` 不增不减，恢复后一轮内重新出现样本。

### 26.10 与其他章节的接口

- **§2.5**：`switches.status` 不再由任何路径写入，也不再由 API 暴露；`collect_stale` 事件按台按小时去重。
- **§10.1 / §3.1**：跨轮自动熔断撤销，改为每轮门控；轮次终态「熔断」改为「不可达」（`unreachable` / `unreachable_snmp`）；停采设备不进分母。
- **§7.2 / §7.4 / §7.5**：第 27、28 张表与 `switches` 三列的 DDL、迁移脚本 `016_switch_status.sql`。
- **§15.11**：负载 OID 与 ICMP 通道的实测项与禁止事项。
- **§23.5 第 2 条**：本节的停摆横幅是它「静默失效要有主动出口」的第一处落地；**仍然不发通知**（webhook 另议）。
- **§25.10 / D11**：D17 是同一条「空白没有代价」纪律在新页面上的复用。

## 二十七、 告警外发：10 分钟摘要 + 通用 Webhook（2026-10-30 定案，C 阶段 API-only）

> 本节服务的缺口只有一个：**设备状态看板能把问题画出来，但没人盯着屏幕时它不会主动说话**。§23.5 要求「静默失效必须有主动出口」，§26.8 的横幅是给人看的那一半，本节是给系统看的那一半。
>
> **C 阶段只做接口与投递，不做界面**：通道的增删改查走 API，前端留到下一阶段。理由是通道配置里含口令与签名密钥，先让接口与审计钉死，再谈谁在页面上点。**2026-11-04 拍板：这条边界保持**——**有生产端点之前不排前端页面（C4）**。当前 `alert_channels` 仍是 0 行，先解决「有判据没出口」；页面等「出口真的有人接」再谈，否则只是给一条没人收的通道加一个配置界面。

### 27.0 决策表

| 决策 | 结论 | 一句话理由 |
|---|---|---|
| 推送什么 | **状态事件摘要**（进入异常 / 恢复 / 采集停摆），不是「当前状态快照」 | 快照要接收方自己算差分，而差分恰恰是我们这边最清楚的（§27.3） |
| 多久一次 | **600 秒**，搭 `status_maintenance` 的班车，不新增调度器 | 与那三个滚动任务同一个量级、同一台 worker，多开一个 beat 条目只多一处能配错的地方（§27.2） |
| 没有事件时 | **不发**。没有心跳包 | 「一切正常」每 10 分钟一条会把真告警淹掉；「什么都没收到」本来就分不清是好是坏（§27.3） |
| 通道形态 | **通用 Webhook**（POST/PUT + JSON 信封 + 自定义头 + Basic + HMAC-SHA256） | §1.6 三家参照的公共子集，见 §27.1 |
| 载荷模板 | **不提供**。固定信封，接收方自己映射 | 模板变量＝自造一个模板 DSL，与「先查开源参照」的纪律冲突（§27.1） |
| 存储 | 复用第 24 张 `alert_channels`，`config_json` **整块 Fernet 加密** | 表早就在 §7.4 里，不需要迁移脚本；整块加密对「将来多一个敏感键」免疫（§27.5） |
| 失败处理 | 3 次尝试、间隔 5 秒、单次 3 秒；失败**不影响**采集与滚动 | 告警通道是旁路，它挂了不许把结论也带下水（§27.6） |
| 去重 | Redis 键带事件指纹与 3600 秒 TTL；Redis 不可用时**照发** | 宁可重复不可丢；去重只是降噪（§27.4） |
| 总开关 | **没有总开关**，通道为空 / 全部停用即不发 | 「总闸开着但忘了建通道」与「总闸关着但以为建了通道」是两种分不清的状态（§27.8） |

### 27.1 与 §1.6 的关系：借了哪几条，不借哪几条

三家的**传输配置面**高度收敛（method / url / body / headers / auth），差异在**自动化程度**：SolarWinds 把它挂在告警动作上并给一个 Simulate 按钮，LibreNMS 把通用 HTTP 做成约 50 个传输类里的一个，Zabbix 做成「脚本 + 参数表 + 重试参数」的媒介类型。

- **取自 SolarWinds**：① Trigger / Reset **两类事件分别成条**（§27.3 的 `entered_bad` / `recovered`）；② **测试按钮试发不落库**（§27.6 的 `POST /{id}/test`）。
- **取自 Zabbix**：① **尝试次数有限、间隔固定**（3 次 × 5 秒，不做指数退避）；② **并发 1**（通道串行，通道之间也串行）；③ **测试不修改已保存配置**。
- **取自 LibreNMS**：配置面取 **method + url + headers + basic auth** 四项，与它的 `api-method` / `api-url` / `api-headers` / `api-auth-*` 是同一组。
- **不取 LibreNMS 的 `api-body` 模板变量**：那是它自己的 `SimpleTemplate` DSL，取进来等于本仓库自造一个模板语言——模板要能访问告警数据就等于暴露一层可执行语义，还要为它写校验、转义与文档。**本方案发固定信封**（§27.5），接收方在自己的代码里映射字段。
- **不取 Zabbix 的 JS 脚本媒介**：本方案没有在库里执行用户脚本的沙箱，也不会为告警外发引入一个。
- **不取 SolarWinds 的 NTLM**：现场接收端是内网自制服务，Basic + HMAC 够用。
- **HMAC 签名是自写**（三家都没有）：LibreNMS 只到 Basic、SolarWinds 只到 Basic/NTLM。理由见 §27.5 第 3 条。
- **「只发事件、不发心跳」也是自写**：三家的告警都是「条件成立就发」，但它们都另有独立的「轮询器/代理存活」监控体系；本方案没有那套东西，只能把「采集停摆」本身当成一条事件（§27.3 第 3 条）。

### 27.2 数据从哪来：搭 `status_maintenance` 的班车

`celery_app.beat_schedule()` 里 `status-maintenance` 已经是 **600 秒**；本节在 `status_rollup.run_maintenance()` 之外**由 `celery_app.status_maintenance` 任务再调一次** `alert_digest.run()`，**不新增 beat 条目、不新增任务、不给摘要自己开队列或 worker**。

> **★ 2026-11-04 更正这句话后半段的适用范围**（容量第 2 步，§26.6）：原文写的是「不新增队列、不新增 worker」，指的是「不为**摘要**另起一路」。同日维护班车整体从 `collect` 队列搬到了新的 `maintenance` 队列与新 unit `netpulse-maintenance-worker`——**摘要仍然只是搭那班车**（同一个任务、同一个 beat 条目），但**它现在坐的车不在采集队列里了**。摘要的耗时也第一次落进 `task_runs`（`alert_digest` 行的 `started_at` / `finished_at` 改为真实起止 + `duration_sec`），因为它这一段是**有网络 I/O 的**（按常量算上界 3×3 + 2×5 ≈ 19 秒），原先库里恒等导致这一段多久谁也不知道。

- **为什么不是新条目**：多一条 beat 就多一处「改了没重启 beat」的失效点（§11.1：`SNMP_COLLECT_ENABLED` 仍是 import 时读，切换开关要重启 beat；`P` 自 2026-11-03 锚定排程起每轮现读，已不需要重启）。
- **窗口不跟着 beat 周期走**：窗口恒为 `DIGEST_WINDOW_SEC = 600`。若有人把 beat 改快，相邻两次窗口会重叠，重叠部分靠 §27.4 的事件指纹去重；改慢则窗口之间出现缺口，**缺口不会被摘要补上**——这一点写在这里，不假装它不存在。
- **失败隔离**：滚动的三个任务在 `run_maintenance` 的各自 `try` 里；摘要在它外面再包一层。滚动全红时摘要照发（那时「采集停摆」这条事件往往正该发），摘要全红时滚动不受影响。

### 27.3 摘要口径：三类事件，不发「正常」

一次摘要包含 `summary` 与 `events` 两块。**`events` 为空就不投递**，连 `task_runs` 也只记一条「无事件」。

1. **`entered_bad`**：`switch_status.state ∈ {snmp_down, unreachable, unconfigured}` **且 `state_since ∈ [window_start, window_end]`**。`state_since` 只在状态**变化**时更新，所以它就是「这台什么时候进的这个状态」，不需要翻历史表。带 `last_error`（门控两通道都失败时它同时含 `icmp_failed` 与 `snmp_get_failed`，§10.1）。
2. **`recovered`**：`state = online` 且 `state_since` 落在窗口内。它表示「本窗口内进入了 online」，**不等于「以前是坏的」**：新入册的设备也会命中这一条。载荷里因此不写「恢复」两个字以外的因果断言，接收方要因果请用 `switch_id` 去查事件。
3. **`collect_stalled`**：直接复用 `collect_health.freshness()` 的 `stale` 判据，**不另写一套阈值**。这一条是 §23.5 的落地：**采集停摆时上面的 1、2 两类事件会一起消失**（没有轮次就没有新状态），只靠它们会得到「今天什么都没发生」这个假结论。
   - **阈值口径 2026-11-03 起是 `age_sec > 2 × max(P, 实测间隔)`**（原来写 `2 × P`；`P=150` 而一轮实测 435~630 秒时那条会在正常运行时常真，于是每小时推一条假停摆给接收端）。载荷里除 `threshold_sec` 外**同时给 `interval_sec` / `interval_source` / `period_sec`**：接收方只看一个 1242 分不清「P=150 但一轮 620 秒」与「P 就是 620 秒」，而这两条的处理办法完全不同（查采集 vs 改 P）。
   - **摘要这一路不加 §26.8.1 那条「排程未投轮」新事件**：摘要的班车是 600 秒一班，检出延迟本来就 ≥10 分钟，把排程状态做成第五类事件要新造指纹与去重键，收益不足；**它只进界面**。
   **但要加一道门：`SNMP_COLLECT_ENABLED=0` 时不发这一条。** 周期采集关着是**关掉**，不是**坏了**——一期默认就关，不加这道门，试运行形态会每小时收到一条假故障。与「人工停采（`collect_paused`）不进异常事件」是同一条口径：**决定 ≠ 故障**。载荷里 `summary.collect_enabled` 如实带出这个开关，接收方因此分得清「没开」与「停了」。

**文案纪律沿用 §26 那一套**：`unreachable` 不写「离线」，写「网络不可达」；`snmp_down` 写「SNMP 不可达」；`unconfigured` 写「未配置凭证」。**不知道的写「未采样」，不写 0、不写正常**。

### 27.4 去重：事件指纹 + TTL

- 指纹 = `switch_id` + `state` + `state_since` 的 ISO 串（`collect_stalled` 用窗口起点），键 `netpulse:alert:<channel_id>:<blake2b_16>`。
- 写 Redis 用 `SET key 1 NX EX 3600`。**TTL 3600 大于窗口 600**，覆盖「beat 进程重启后同一窗口被再算一遍」。
- **Redis 不可用时照发**，`task_runs` 的 `message` 里记 `dedupe=degraded`。**重复推送的代价小于漏推**：漏推时接收端以为一切正常，重复时接收端只是多看一条。
- 指纹里带 `state_since` 而不是只带 `switch_id`：同一台在一天里进进出出多次 `unreachable`，每次都该发；只带 `switch_id` 会把第二、三次吞掉。

**★ 2026-11-04 补：采集侧落库前走同一条 TTL，但不共用一把键（`netpulse/event_dedupe.py`）。**
逐设备轮询之后，一个未授权 MAC 每轮落**两行** `detection_events`——settle 侧一行 `unauthorized`
（`collect_store.persist_switch`）+ 判定侧一行原因（`decision_events` → `persist_decision_events`，
`event_type` 是 `no_policy` / `uplink_only` / `skipped_protected` / `enforce_held` …）。
实测 24 小时这两族合计 105280 行，告警页当时只取最新 200 条（`services.list_events`；2026-11-23 已改服务端分页），
同一件事把列表刷满之后**真变化反而看不见**。现在的口径：

- 键 `netpulse:evt:unauth:{source}:{switch_id}:{mac}:{slot}`，`source` 取 `settle` / `decision`，
  **两侧各留一条**——合成一把会把判定侧整行吃掉，而那一行恰恰回答「为什么这条没发下去」。
  `slot` 有位置时用 `port_ifindex`，`switch_id` 用事件自带的那一台；
  **非终端那类事件的 `switch_id` / `port_ifindex` 都是 `NULL`**（`settle_switch` 只带 `reason`），
  这时 `slot` 用 `reason`、**`switch_id` 段固定写 `0`**——不是「本轮轮询的那一台」（口径 2026-11-24 翻转，见下）。
- TTL 双档：**有位置**键 **3600 秒，与本节上面那条同值**（两处不共享常量：一处是外发通道、一处是落库前，
  生命周期不同；**改这个值必须两处一起改**，不然会变成「界面每小时一条、Webhook 每轮一条」那种不一致）；
  **无位置**键 `TTL_UNLOCATED_SEC = 21600`（6 小时），外发通道没有这一档、不参与上面那条联动。
- **只去重 `unauthorized` 这一族**：`offline` / `disappear` / `appear` / `move` / `mac_flap`
  是状态变化，每次出现都要留痕，一律不去重。
- **只决定「要不要再写这行」，不决定判定**：投递给 `plan_round` 的事件仍是全量，
  所以阻断时机、单台配额（§5.2 第 6 条）、护栏复核都不受去重影响。
- 两条时序判据：**占键晚于幂等栅栏**（`switches.last_poll_token` 判过之后）；
  **占键与写库同生死**（整任务一次 commit，`LedgerRace` 与任何异常回滚时 `event_dedupe.release()` 把键退回去）。
  违背任意一条，代价都不是多一条重复，而是**这一档窗口内这条告警永久没有**。
- **Redis 不可用 / 读不到时照写**，与本节上面那条同口径：重复的代价小于漏报。
- `detection_events` 的语义因此从「每次轮询的快照」改为「**窗口内首次出现**」——
  **有位置**事件每小时内首次、**无位置**事件 6 小时内首次；
  §26.4 那条「`collect_stale` 每小时一条」是同一方向的既有先例。

**★ 2026-11-24 翻转：无位置键不再按轮询台号分键（`TTL_UNLOCATED_SEC` 同批引入）。**
上一版把无位置事件的 `switch_id` 段填成「本轮轮询的那一台」，理由是「否则所有台塌成同一把键、
跨台互相吞」。**那个理由被数据否证了**：同一个未授权 MAC 在 N 台上被逐设备轮询到，每台产出的行
**业务字段完全相同**（`switch_id` / `port_ifindex` / `port_name` 从未落库，`detail` 都是
`reason`），被聚合掉的那些行与留下的那一行在告警页上**不可区分**——不存在「吞掉信息」，
只存在「同一件事重复 N 遍」。实测口径（2026-11-24 14:30 快照，24 小时）：总 130115 行，
无位置 125321 行，其中 `uplink_only` 62475 + 无位置 `unauthorized` 62475；Redis 里 462 个
`(source, mac)` 摊在平均 15.8 台、最大 47 台上。改为固定 `0` 段后这一族按「每 6 小时一次」收敛，
目标量级 ~1.5 千行/24h。**代价明码记在这里**：「这个 MAC 在上联口被看到」这件事，
N 台里只在 6 小时内报一次，不再逐台报——它的定位信息本来就是空的，逐台报不增加可定位性。
反向回退必须**按形状精确删** `:0:` 键（`^netpulse:evt:unauth:(settle|decision):0:`），
不能全量 `DEL`（会让正在生效的去重失效一轮），也不能只 revert 代码（21600 的旧键会继续挡 6 小时）。

**★ `offline` 行带最后已知位置（2026-11-24）。** 这一行长期只写 `mac_address`，而「离线」
恰恰是最需要定位来源的一类；同一循环写 `device_location_history` 明明有位置。现在
`persist_round` 与 `persist_switch` 两处都补 `switch_id` / `port_ifindex` / `port_name`，
**取值与 `DeviceLocationHistory` 用同一组表达式**（`disappear` 的 history entry 本身不带位置，
实际走台账 `current_*`）——任何一侧改取值来源，都会让两张表对同一次掉线各说一套。语义是
「**最后已知位置**」，不是掉线时刻实测；台账被 `unlocated` 自愈清空后三列为 `NULL`，
**如实写空、不猜上一台**；历史行不回填（伪造审计证据，验收只认新行）。逐设备版
`persist_switch` 是唯一生产路径（`persist_round` 已无生产调用，仅单测引用），改完**必须重启
worker**（RUNBOOK §4「界面新、采集旧」）。

**★ 双写消除（P2，2026-11-24）：settle 侧不再写那两类无位置行。**
同一个未授权 MAC 的同一件事被写两遍——`persist_switch` 一行 `unauthorized`、判定侧
`persist_decision_events` 一行 `event_type=reason`（`uplink_only`），两行除 `event_type`
外逐字段相同。现在 settle 侧跳过「`event_type=unauthorized` + `switch_id is None` +
`reason ∈ UNPLACED_REASONS`」；`persist_round`（整轮版，已无生产调用）同步改，防复用回潮。
**只改落库、不改输入**：`settled.events` 仍全量交给 `plan_round`，阻断时机 / 单台配额 /
护栏复核一概不受影响；`event_filter` 的占键发生在写循环之前，被跳过的行「键占、行不落」，
`deduped_settle` 计数语义不变。判据里带 `event_type == "unauthorized"` 是刻意的：
`mac_flap` 现在不带 `reason`，但那是 `settlement` 的实现细节，少这一个条件将来会静默丢掉抖动告警。
**外发影响面**：准入摘要（`alert_digest` 的 `ADMISSION_EVENT_TYPES` 含 `unauthorized`）
从 ~434 行/600 秒窗口降到只剩可定位那批——是收益，但值班组会问「摘要怎么少了」，要提前交代。

**★ 台账已定位抑制（P3，2026-11-24）：`persist_decision_events(..., suppress_located_unplaced=)`。**
那两类无位置的语义是「只在非终端口被看到」；但如果台账里这台 MAC 的 `current_switch_id`
非空，它在别的台上联口被看到就是**二层正常传播**，不是未授权接入——位置早就知道，
这条无位置告警不提供任何可处置信息。**显式开关、默认关**，全仓只有
`collect_worker` 的周期采集主路径（`poll_switch` 里调 `persist_decision_events` 那一处）传 `True`。
为什么不做无条件过滤：该函数有 4 处生产调用（主路径 / `outcome_events` / `extra` /
`enforce_round_task`），输入类型各不相同，无条件过滤会隐式牵动全部且吞掉将来的新调用点。
判据三条缺一不可（开关 + `switch_id is None` + `event_type ∈ UNPLACED_REASONS`），
台账判断用 **`in located_macs` 集合**而不是 `.get()` 真值判断——`current_switch_id = 0`
是合法值，真值判断会漏判。**量级**：225 个 MAC 里 84 个台账有位置 = 17323 行 = 27.7%
（不是「一半」，MAC 数比例 37% 不等于行数比例）。**达梦阻塞已在开发测试库确认**
（2026-11-24 15:59，`probe_p3_lock.py`：`switch_id=2822` 40 行样本——同事务 `FOR UPDATE`
之后跑这条 `select` 21 ms 返回、另一会话持锁期间普通读 33 ms 返回，**均不阻塞**；
达梦默认读已提交，普通 SELECT 不加锁读）。

### 27.5 表、加密与载荷

**表**：复用 §7.4 第 24 张 `alert_channels`（`id / name / channel_type / config_json CLOB / enabled TINYINT / created_at`）。**不新建表**（§27.10 的 `028` 只给它加一列 `kinds`，不是新表）。`channel_type` 本阶段只接受 `webhook`。

**加密**：`config_json` 存 **Fernet 密文**（`crypto.encrypt(keys, json.dumps(payload))`，密钥同凭证那份 `master.key`）。理由：载荷里有三处敏感项——URL（可能带查询串 token）、Basic 口令、HMAC 密钥；逐字段加密的代价是「将来多一个敏感键就要改表」，整块加密的代价只是**列表接口不可能给出 config**（本来也不该给）。

- 解密失败（换了 `master.key`、密文被手工改过）→ **这条通道记失败并跳过**，不抛、不中断其他通道。**必须与「没有配置通道」在返回值上分开**：一个是配置坏了，一个是没配。
- `config_json` 的字段：`url`、`method`（`POST`/`PUT`）、`headers`（对象，逐项字符串）、`auth`（`{username, password}` 或空）、`secret`（HMAC 密钥，可空）。

**载荷（固定信封，`version` 必带）**：

```json
{
  "kind": "netpulse.digest",
  "version": 1,
  "generated_at": "2026-10-30T06:00:00Z",
  "window_sec": 600,
  "summary": {"total": 77, "online": 70, "snmp_down": 2, "unreachable": 5,
              "unconfigured": 0, "unobserved": 0, "paused": 0,
              "collect_enabled": true, "collect_stalled": false,
              "last_collect_at": "2026-10-30T05:58:12Z", "period_sec": 150},
  "events": [
    {"type": "entered_bad", "switch_id": 1234, "switch_name": "SW-1F-01", "ip": "10.0.0.1",
     "state": "unreachable", "since": "2026-10-30T05:55:03Z",
     "last_error": "icmp_failed: exit=1; snmp_get_failed: sysUpTime.0 无响应"}
  ]
}
```

- `version` 的作用是让接收方**能拒绝不认识的结构**，而不是把 v2 的字段缺失当成「今天没事件」。这是自写的一条，三家参照都没有版本字段。
- 请求头固定三项：`Content-Type: application/json`、`User-Agent: NetPulse/1`、`X-NetPulse-Signature: sha256=<hex>`（配置了 `secret` 才有）。
- **签名算法**：HMAC-SHA256 over **原始 body 字节**（不做 JSON 重序列化），hex 小写。为什么自写：Basic 只能证明「你拿着口令」，证明不了「这条 body 是 NetPulse 发的、中途没被改」；内网明文 HTTP 上这条是有意义的。**接收方必须按收到的字节验签**，不要先解析再序列化——重序列化会改空白与键序，签名必然对不上（这一条也写进接口文档）。
- **头名按大小写不敏感取**：`urllib` 会把 `X-NetPulse-Signature` 实际发成 `X-netpulse-signature`（`Request.add_header` 内部 `capitalize()`）。HTTP 头本来就大小写无关，接收方用任何标准头容器都没问题；**但硬比字符串的裸实现会读成 None**——2026-10-30 冒烟里正是这么踩到的（发送侧对、接收侧取错）。

### 27.6 投递语义

- **实现用标准库 `urllib.request`**，不引入 HTTP 客户端依赖（`requirements.txt` 已锁，加一个库要为两份 wheel 目录各补一份）。
- 单次 `timeout=3` 秒，**最多 3 次尝试、间隔 5 秒**（取自 Zabbix 的 Attempts 语义，数值按本场景收小）。2xx 为成功；**3xx 不跟随**，按失败记 `status`——跟随重定向会把带签名的 body 发到没配置过的主机。
- **通道串行，通道之间也串行**（并发 1）。10 分钟窗口的事件量天然很小，并发只会让「接收端挂了」表现为多个超时叠加。
- **每次摘要给每个通道写一条 `task_runs`**（`task_name = 'alert_digest'`，`status = ok / failed / skipped`，`message` 含 `events`、`attempts`、`status`、`dedupe`、`error`）。为什么不是只写日志：journald 会被轮转，而「这个通道上次成功是什么时候」是要查的事实。
- **不影响采集**：整段跑在 `status_maintenance` 里，单通道 `try` 包住；即使全通道超时（3 通道 × 3 次 × 3 秒 ≈ 27 秒）也只拖慢这一班维护任务——它不属于 `P` 的工时（§2.5 的 `ΣT` 里没有它）。

**真机验证（2026-10-30，本机 `ThreadingHTTPServer` 接收端，演练通道指向 `127.0.0.1:18080`）**：

| 时刻（UTC） | 事件 | 结果 |
|---|---|---|
| 06:24:14 | worker 停了 8.5 分钟后的补跑摘要 | `ok`，`http_status=200`、`attempts=1`、`dedupe=redis`，两条 `recovered`（2802 / 2809）；**`collect_stalled=false`** |
| 06:31:26 | 停 beat + 停 worker 后触发维护（`age_sec=383`） | `ok`，**`collect_stalled=true`**，`summary.online=77` 与停摆**同时**成立（没有出现「77 台同时离线」） |
| 06:32:05 | 恢复 beat 后那一班 | `skipped`，`reason=duplicate`——同一 `stalled:<last_collect_at>` 指纹在 TTL 内不重发 |
| 06:32:05 → 06:33:59 | 恢复后的第一轮 | 77/77 成功、114.5 秒、零丢弃，`freshness.stale` 回 `false` |

- **两条载荷的签名都对原始 body 字节验过**（`hmac.compare_digest` 全过），且头名在接收端是 `X-netpulse-signature`（§27.5 的 `capitalize()` 坑）。
- **★ 第一次演练没打到停摆**，原因值得记：worker 停 8.5 分钟期间 beat 把 4 个 `collect_tick` 排进了 `collect` 队列，
  重启后 worker 先跑轮次、维护任务在 `concurrency=2` 的另一个槽里读到的是**已被刷新的 `observed_at`** → `stale=false`。
  **要验停摆，必须先停 beat 再停 worker**（不投新轮次），或直接向 **`maintenance`** 队列投一次 `status_maintenance`（2026-11-04 起它不在 `collect` 队列了，见 §26.6 / §11.1）。
  这也顺带证明了「摘要读的是**当前**新鲜度，不是窗口内的历史」——它不会把已经恢复的停摆再报一遍。
- 演练收尾：通道行与接收端进程都删掉/停掉，**不留在共享开发库里**（`alert_channels` 没有 DELETE 端点，是按 `name` 直删的；审计行保留，它记的是「有人建过一条指向本机的通道」）。

### 27.7 接口（本阶段 API-only，无界面）

三个端点都要求**会话登录**（`user_from_session`），与其余管理接口同一套鉴权；写操作写 `audit_logs`（`action` = `alert_channel.create` / `alert_channel.update` / `alert_channel.test`，`target_type = 'alert_channel'`）。

| 方法与路径 | 作用 | 关键约束 |
|---|---|---|
| `GET /api/v1/alert-channels` | 列表 | **永不返回明文或密文**。键集合固定为 `id / name / channel_type / enabled / kinds / created_at / url_host / has_auth / has_secret / config_error`（`kinds` 2026-11-19 P5 新增，缺省 `["device_status"]`）（`config_error` 只在这条通道解不开时非空，**坏一条不炸整个列表**）。`url_host` 只到 `scheme://host:port`，**path 与查询串不回显**（可能带 token）。**列表不回 `last_delivery`**：「上次投递成没成」是 `task_runs` 的事实，不在这里复制一份会过期的副本 |
| `POST /api/v1/alert-channels` | 新建 | `channel_type` 只接受 `webhook`；`url` 只接受 `http` / `https`；`method` 只接受 `POST` / `PUT`；`headers` 逐项必须字符串；名称必填 |
| `PUT /api/v1/alert-channels/{id}` | 改 `name` / `enabled` | **不允许改 config**：换 URL 或换口令等于重新建一条，要重新走一次审计留痕（二期若要做，必须带 revision 语义，照 §7.6 的档案口径） |
| `POST /api/v1/alert-channels/{id}/test` | 用**库里的配置**试发一条 | 载荷 `kind = netpulse.test`、`sample = true`、`events` 里**不含任何真实设备名**；返回 `{ok, status, elapsed_ms, error}`；**不改任何配置、不写 `task_runs`**，只写审计 |

- **测试为什么用库里那份配置**（SolarWinds Simulate 的语义）：要验的是「这条通道现在能不能通」，不是「我刚敲的这份能不能通」。请求体只允许覆盖 `note` 一类的展示字段。
- **样例事件不带真实设备**：接收端拿到 `sample=true` 就应当只做连通性校验并丢弃，不能把它当真实告警（否则一次联调会在对方的工单系统里留下一条假故障）。

### 27.8 开关与失效模式

| 条件 | 表现 | 不许表现成 |
|---|---|---|
| 没有任何通道 / 全部 `enabled = 0` | 摘要照算、不投递，`task_runs` 记 `skipped` | 「今天没事件」——两者在返回值上必须分开 |
| 通道解密失败 | 该通道 `failed`，其余通道照发 | 整个任务失败（一个坏通道拖垮好通道） |
| Redis 不可用 | 照发，`dedupe=degraded` | 不发（那是拿降噪机制换来漏报） |
| 接收端 4xx/5xx | 3 次后 `failed`，`last_delivery` 不变 | 重试到下一个窗口（会把「它挂了」的信号推迟） |
| 采集停摆 | `collect_stalled` 事件**照发**（它不依赖轮次） | 什么都没有——这正是本节要堵的洞 |
| beat 没跑 | 摘要也不会跑；`task_runs` 里没有新的 `alert_digest` 行 | 把「没有新行」读成「没事件」 |

**★ 上表第一行是真发生过的（2026-11-02 对账）。** 本地时间 10-30 21:51 → 11-02 08:39 那 **约 58.8 小时全量采集停摆**期间，`alert_digest` 近 400 次调用里 **356 次记的是 `reason=no_channel` 且 `events=1`**——算出来的那一条正是 `collect_stalled`。**判据、去重、载荷、签名全对，缺的是通道本身**（`alert_channels` 在 10-30 演练后按 `name` 直删，此后一直是 0 行）。因此 §27 现阶段唯一有意义的验收动作是**建一条真实通道**，不是再补判据；而「算出来但没处发」与「没算出来」这两种写法**必须继续保持区分**，把它们混成一条「无事件」就等于把这次故障第二次抹掉。

### 27.9 与其他章节的接口

- **§23.5**：「静默失效要有主动出口」——§26.8 的横幅给人，本节给系统；本节不替代横幅。
- **§26.3 / §26.4**：事件口径直接读 `switch_status.state` / `state_since`，**不重新派生状态**；停采设备（`collect_paused`）不进摘要的异常事件，但**会进 `collect_stalled`**（停采是人工决定，停摆是故障）。
- **§10.1**：`last_error` 的双通道文案原样进 `entered_bad` 的载荷。
- **§7.4 第 24 张**：`alert_channels`，无新增表；`config_json` 的语义由「明文配置」收紧为「Fernet 密文」，见 §27.5。
- **§11.1**：摘要跑在维护班车上（`netpulse-maintenance-worker`，`maintenance` 队列）与 `netpulse-beat`（投递周期）上，**不为摘要新增 unit**。**2026-11-04 更正**：原文写的是「摘要跑在 `netpulse-worker`（`collect` 队列），不需要新 unit」——前半段随维护班车换队列而失效（见 §26.6 第 1 条），后半段仍成立：新增的那个 unit 是为**维护班车**开的，不是为摘要开的。
- ~~仍然不发通知（webhook 另议）~~ → 本节就是那个「另议」的结论；§26.10 的那条留作历史记录。

---

### 27.10 准入摘要与通道订阅（2026-11-19 P5）

状态摘要与准入摘要**分成两条链路、两行 `task_runs`**。合并成一条会让接收端无法按值班组分流，
也让「状态摘要没发出去」与「准入事件没发出去」在库上分不开。

- **通道订阅**：`alert_channels.kinds`（`028_alert_channel_kinds.sql`），取值
  `device_status` / `admission`，逗号分隔可多选，**缺省视为 `device_status`**。
  `create` / `update` 接受 `kinds`（字符串或数组），非法值 `400 kinds`；空值不静默补默认。
- **准入事件口径**：窗口 600 秒，读 `detection_events` 的
  `unauthorized` / `mac_flap` / `block_drift` / `isolate_restore` / `isolate_restore_failed` /
  `isolate_escalate_shutdown` / `escalate_failed` / `isolate_manual_wait` /
  `escalate_blocked_firmware`。**不含 `isolate_keep`**：它按 `once` 去重后仍会随轮次出现，
  收进来会把摘要变成流水账。
- **载荷**：`kind = netpulse.admission.digest`、`version = 1`，`summary.by_type` 给分类型计数。
- **投递纪律与状态摘要完全一致**：没有事件不发、没有订阅通道记 `skipped(no_channel)`、
  Redis 不可用照发（`dedupe=degraded`）、坏通道不拖垮别的通道、3 次 × 固定间隔、3xx 不跟随。
- **去重键按 `detection_events.id`**：每行只投一次；重跑同一窗口不会重复。
- **调度**：仍搭 `status_maintenance` 的 600 秒班车，**不新增 beat 条目、不新增 unit**；
  准入摘要在状态摘要之后独立提交，一边失败不影响另一边。

## 二十八、 日常巡检与闲置端口整改（2026-11-02 评估，**未拍板**）

> 触发问题：「方案里有没有日常巡检，比如把长期没有设备连接的端口下发 shutdown」。
> **核查结论：没有。** V7 全文 `巡检` / `闲置` / `未使用` / `unused` / `idle` / `compliance` **各 0 次**；
> 13 个页面没有巡检或报表页；beat 只有 `collect_tick` 与 600 秒的 `status_maintenance` 两条，
> **没有任何按天/按周的核对任务**；`switch_ports.admin_status` 全仓只有一个写入方
> （`collect_worker.py:777`，采集轮回写），**除准入判定链之外不存在任何下发 shutdown 的路径**。
> 留档 `test/2026-11-02-idle-port-patrol/`。

### 28.0 但现场已经在手工做这件事（2026-11-02 现查库，**数字全部由 `test/2026-11-02-idle-port-patrol/verify_idle_scale.py` 只读复现**）

> **这些是时点值**，随采集轮次与人工操作变动（同一脚本隔 20 分钟重跑，`oper=up 且 mac_count=0` 就从 128 变到 124）。**引用时带日期，不要当基线。**

| 事实 | 数 | 含义 |
|---|---|---|
| 在册端口总数 / `role` 分布 | **2485**（user 2041 / trusted 261 / downlink 83 / uplink 73 / unknown 19 / management 8） | 全部规模算式的分母都是这个 2485，**不是 §二十五 早期引用的 2469** |
| `admin_status='down'` 的口 | **78**（其中 `role=user` **73** / trusted 4 / unknown 1） | **有人在手工关闲置口**，只是没有判据、没有清单、没有回滚凭据 |
| `oper_status='down'` 且从未出现在台账与位置历史的口 | **1480**（user 1269 / trusted 176 / downlink 21 / management 8 / unknown 4 / uplink 2） | 候选全集；扣掉已关的 → **1402** |
| `oper_status='up'` 但 `mac_count=0` 的口 | **124** | **「MAC 数为 0」当闲置判据会误判的现场活证据** |
| 固件在 `SHUTDOWN_TESTED_FIRMWARES` 内 | **71 / 77 台**（白名单 9 条 / 13 种固件，逐条读 `checks.py` 实际 frozenset） | 其余 6 台**一条命令都不发**（`firmware_not_tested`） |
| `user` 口从未被 `port.role` 审计触达（**宽口径**） | **1874 / 2041** | 清单的判据建立在未复核的角色上 = 拿假角色断链路。审计共 607 行、去重 592 个口，**最近一次人工改角色停在 2026-10-28** |
| 同上但**且此刻 `mac_count>0`**（**窄口径 = 既有指标 `P1`**，定义「`user` + 有终端 + 未确认」，10-27 记 **627**、11-02 早记 **616**） | **594** | **两个口径都要写出来**：闲置整改要的是「空口能不能关」（宽口径 1874 全在射程内），A4 / P1 复核要的是「有终端的口该不该被阻断」（窄口径 594）。**统计量与判据不可互串**，混用会得出「复核完了」的假象 |
| `poe_enabled` 的分布 | **2485 行全是 `False`，一行 NULL 都没有** | **比「恒空」更糟**：`False` 是模型默认值（`default=False`），**没有任何解析器写过真实 PoE 状态**，所以它承载不了「这个口没供电」这条信息——**恒 `False` 与恒 `'online'` 的 `switches.status` 是同一类永假/永真值**（§2.5）。关 PoE 口 = 给 AP/话机断电，**库里判不出来** |

### 28.1 成熟产品的口径（核查细节与出处见 §1.6 与 `test/2026-11-02-idle-port-patrol/`）

| 项目 | 它怎么做 | 取什么 |
|---|---|---|
| **SolarWinds NCM** | Compliance 是**设备级**（`Node` / `Interface Count` / `Command Response` 三类检查，**没有「按接口逐条评估」的形态**）；**且合规引擎评估的是配置文本**——*"Each rule defines a search string that either must or must not be present in a configuration."*，条件表达式只有字符串/正则、AND/OR、found/not found、限定 config block，**引用不了接口 oper/admin 状态与 MAC 数**（那些在 Inventory/SWIS 的 `NCM.Interfaces.AdminStatus` / `OperStatus` / `MACAddress`，**与合规引擎不通**）；文档举例的违规配置行恰恰是 `Gi1/0/1  admin down  down`——**按配置文本判，不按实时链路判**。**「unused ports」/「shutdown unused interfaces」在 174 页官方文档 0 命中**，只有一个一次性人工批量任务 **"Close Unused Ports on Switches"（Quick Job）**；合规结果**缓存在库**（默认每天 23:55 刷新），不是实时判定。整改是**人工点「Run Remediation Actions」或排 Job**（规则的 remediation script 要勾 `Automatically execute this script` 才自动跑，文档配一句「自动执行前先充分测试」）；**判定与下发是两个解耦 job 类型**，另有规则级 `Test Rule Against Selected Config` 干跑、`Show Commands in New Window` 命令预览、以及**独立、默认关闭、可开关的 config change approval**（one/two-level + email）。`Write config to NVRAM after execute` 是**显式勾选** | ① 「批量、人工发起、不自动、不保存」这个形态，与 §5.6 / §21.6 已定口径完全同向；② **接口级闲置判据没有任何现成合规引擎可接**——必须自采自建（§28.4 前置 1）；③ 「先出清单、再走下发」两段式 + 干跑预览 + 审批独立可开关，是 §28.3 与 `dry_run` 档的产品化先例；④ 合规按天缓存 → 支持 §28.3「巡检每日一次、只出报表」 |
| **Netdisco** | Port Control 能 `up/down`、改 VLAN、改 PoE，但**要权限、要理由**，且有三条默认拒绝的护栏：`portctl_uplinks=false`（**上联口关不掉**，它的上联启发式包含「口上有多个 MAC」）、`portctl_nophones` / `portctl_nowaps`（**话机与 AP 口关不掉、PoE 不许动**）。另有一条正面反证：`node_freshness` 的原文是「终端从 FDB 消失后，**仍假设它睡在这个空端口上**多久」——**它明确把「MAC 没了」与「端口空了」当两件事** | **判据不许用 MAC 计数**（只作否决项）；上联/话机/AP 三类**默认拒绝** |
| **LibreNMS / Zabbix / ntopng** | LibreNMS 的告警判据是 `ports.ifOperStatus` 与利用率 `port_usage_perc`，**没有 MAC 计数判据**，且 **59 个 Alert Transport 里没有 Script/CLI 类**——不能自动下发；Zabbix 只有 External checks + Remote command，**默认禁用**；ntopng 无端口控制 | 「写动作一律要人、要权限」是通行做法，不是我们的保守 |
| **NetBox** | 不连设备、无自动化；官方 Introduction 明写它表示 **desired state** 而非 operational state，因此 *"automated import of live network state is strongly discouraged"*；`Interface.enabled` 是**人工勾选的意图标记**（"treated as disabled/inoperative"），它的用处是给别的系统提供数据 | **别把「标记」当「检测」**；**闲置判据不能指望任何 CMDB 供给**，必须采集侧自己算 |
| **华为 eSight / iMaster NCE-Campus** | **官方文档未找到「闲置端口自动 shutdown」**；eSight 只有**手工** Bulk Port Shutdown 与 UP/Down 时长报表；设备侧官方对「闲置」的定义只有物理层——*"当接口闲置（即没有连接电缆或光纤）时，请使用 shutdown 命令关闭该接口"*，**没有时间阈值也没有 MAC 阈值**。**最接近的形态是 NCE-Campus「终端防私接」**（查的是私接不是闲置）：动作含**「端口阻断：将接入设备的端口 Shutdown」，且阻断与取消阻断都是管理员在私接终端列表里勾选执行**；护栏是**白名单式**——系统自动把上行口/堆叠口/mlag peer-link/三层口加入禁止检测接口，**新增的这些口要手动加入**，排除丢失时**只发 `ALM-299979` 告警、不自动修**；另有「上报设备可能不是接入设备，无法通过上报设备端口阻断，防止下层设备脱管」。**NCE-Campus「网络巡检」是只读的**：SSH 逐台、导出 PDF，巡检项含接口配置与状态，**文档里没有整改动作**。限制：仅部分 V600 款型、依赖接口 `arp snooping` 在位；**是否 `save` 文档未写，未核实** | ① **VRP 的 `shutdown` 是管理开关，不是闲置检测器**；② **厂商文案自己都不给 MAC 判据**（§28.2 第 2 条更硬）；③ **排除项必须持久显示、且「排除丢失」只告警不自动修**——界面要把「哪些口被排除、为什么」画出来（§25 端口面板）；④ 华为自家也把「巡检出报告」与「整改下发」做成两件事，**与 §28.3 两段式同向** |
| **CIS Benchmark（Cisco 系列）** | **本轮未核实**：CIS 确有 Cisco 基准（IOS 17.x 2.0.0 / IOS XE 17.x 2.2.1 / NX-OS 1.2.0 等，官网页面），但「未使用端口应 shutdown」的**条目号、Level 以及有无「闲置多久」时间判据都取不到正文**——PDF 下载指向 Workbench，**需登录**，本次返回 Not Found。**已核实的负向事实：CIS 全部基准目录（1.8 MB 页面全文检索）对 "Huawei" 0 次命中，没有华为交换机基准** | **只能作为「配置基线里有这一类要求」的方向性佐证，不作为判据出处**；本方案的判据（§28.3）是自写的，不依赖 CIS 条目 |

**横向唯一结论：查到的产品里没有任何一个把「MAC 表为空」当闲置判据**，一致形态是「**链路状态 + 流量**」，而 MAC 数只出现在**否决**侧。

### 28.2 四条硬约束（本节不得回退）

1. **不做自动 shutdown。** 「长期空闲 → 自动关」本质是**把 `shutdown` 变成无策略命中的默认动作**，直接撞 AGENTS 第一条 must，也与 §2.5「禁止任何自动停采」（同类先例：自动动作在恢复后更难发现）同族。成熟产品也没有这么做的（NCM 要人点，Netdisco 要权限，其余不提供下发）。
2. **判据不许建立在 `mac_count` 上。** 现场 **124 个「up 但 `mac_count=0`」** 的口就是反证（2026-11-02 脚本现查，时点值）；Netdisco 的 `node_freshness` 是为这个误伤专门做的宽限期；**华为设备侧官方对「闲置」的唯一定义是物理层**（「没有连接电缆或光纤」），**连厂商文案都没给 MAC 阈值**。**MAC 只能作否决项**（口上有 MAC / 有 voice 特征 → 不判闲置）。
3. **产物停在「清单 + 人工批量提交」这一层**，下发时**完整复用 §5.6 的执行链**：快照 → 下发 → 回显 + 读回 → **不 save** → 失败写记录；固件不在实测白名单**一条命令都不发**；trunk / voice VLAN 两道闸按**设备原文**再判一遍（`enforce_exec.live_refusal_reason`），不看库里可能过期的列。
4. **判定与下发必须解耦，且「哪些口被排除、为什么排除」必须在界面显示。** 前者是 NCM 的现成分工（`Generate a Policy Report` 只算并缓存，`Execute Command Script` 才动设备）加规则级 `Test Rule Against Selected Config` 干跑——**对应本方案的 `dry_run` 档与「补偿草稿不可照抄即发」**。后者是华为 NCE-Campus 暴露出来的同类链缺口：白名单排除是**自动加 + 新增需手动加**，且**排除丢失只发 `ALM-299979` 告警、不自动修**。**这条链在成熟产品里也会漏**，所以清单必须把「因哪条护栏被排除」逐口写出来，不能只给一个「可整改口数」。

### 28.3 推荐形态（A：巡检报表 + 人工批量整改，两段式）

**判据三层，全部可机检**：

- **准入层**（能不能进清单）：`role='user'`、该台 `is_active` 且未 `admission_exempt`、固件在 `SHUTDOWN_TESTED_FIRMWARES`、该台 PoE 真相可判定。
- **闲置层**（是不是真闲置）：**端口链路历史连续 `N` 天 `oper_status='down'`**（§28.4 前置 1）为主判据；`ifInOctets` 增量≈0 作增强（前置 2）；**否决项**：期间该口出现过任何 `device_location_history` / 台账记录、`mac_count>0`、`suspect_cascade`。
- **排除层**（默认拒绝，照 Netdisco 的 `portctl_*` 语义 + 华为 NCE-Campus 的「禁止检测接口」白名单——上行口 / 堆叠口 / mlag peer-link / 三层口）：`uplink` / `downlink` / `management` / `phone` / `ap` / `trusted` / `unknown`、带 trunk 特征、设备原文含 voice VLAN、PoE 供电口、该台缺 PoE 真相。

**动作两段式**：`GET /api/v1/port-audit`（只读清单，带每条的判据依据与「是否已逐口确认角色」标记）→ 人工在界面勾选 → `POST /api/v1/port-audit/apply`（只接受 `port_ids[]` + 幂等票据，**不接受请求体里的端口状态**，同 §5.6.2 那条「不接受调用方自报」的纪律）。

**记录落点**：**新建第 32 张表 `port_remediation`**（第 30 张是 `status_rollup_state`、第 31 张是 `trap_events`，本表仍未建），**不复用 `block_records`**——闲置整改不是准入事件，混进去会污染「阻断记录」的语义与「同端口只保留一条未释放成功记录」那条约束。逆操作复用 `enforce_draft` 的补偿草稿（`undo shutdown`，固件在实测清单内才可照抄）。

**审计形态照 §5.2.1 的先例**：人工逐条勾选写**逐口审计**（这是「人工确认过」的唯一可机检凭据），批量提交只写一条汇总审计——**两者必须能在 `audit_logs` 里分开**。

**频度**：巡检任务**只读、只出报表**，每日一次（新增 beat 条目或搭 `status_maintenance` 班车，见 D7）；**不进判定链、不产生 `detection_events` 的准入类事件**。「闲置超期口数」可以作为 §27 摘要的**信息类**条目（不发「正常」）。

### 28.4 前置缺口（不补就没有可信判据，按依赖顺序）

1. **端口链路历史（硬前置）**：库里现在只有 `oper_status` 的**当前值**，「连续 N 天 down」**算不出来**。新增 `port_state_changes`（**变更日志式**：`switch_id / port_ifindex / oper_status / admin_status / changed_at`，**只在变化时写一行**）→ 闲置时长 = `now - 该行 changed_at`。**不做每轮快照**：2485 口 × 576 轮（`P=150`）= 每天约 **143 万行**，违反 §26.6「不建原始轮次表」的同一条纪律。
2. **接口流量计数（增强，可后置）**：现在**一个接口计数器都不采**（`SIDE_COLUMNS` 里没有 `ifInOctets` / `ifHCInOctets`）。成熟判据是「链路 + 流量」，我们只有链路。加一列按 **T4 档（60 轮一次）** 采样的 `ifInOctets` 即可，且必须守 §4.3.9「整轮不涨 + 旧值保留」两条。
3. **PoE 真相（硬前置）**：`poe_enabled` **2485 行全是模型默认值 `False`，没有一行写入过真实状态**——**恒 `False` 与恒 `'online'` 的 `switches.status` 是同一类永假值（§2.5）**，拿它当判据等于「所有口都判成不供电」，而**关 PoE 口 = 给 AP/话机断电**。要么从**设备配置原文**里的 PoE 行取（**具体命令本轮未核，落地前必须按 §十五 上真机核一次并留回显**，不凭印象写命令名），要么按型号/固件白名单；**取不到就整台不进清单**——这与 §5.1「voice VLAN 读设备原文而不是库里的列」是同一条处理。
4. **角色复核（与 A4 合并）**：**1874 个 `user` 口从未被 `port.role` 审计触达**（宽口径，2041 个 user 口里；最近一次人工改角色停在 2026-10-28）——这些口**默认不进可提交集**。副产品价值：闲置清单本身会暴露角色标错（**1269 个 down 且从未出现在台账/位置历史的 `user` 口 vs 176 个 `trusted`**），**这张清单同时是 A4 复核的靶子**；但两个口径不许互串——A4 的靶子是**窄口径 594 个 = 既有指标 `P1`**（未确认**且此刻口上有终端**），闲置整改的射程是**宽口径**，见 §28.0 最后两行。

### 28.5 备选与取舍

| 方案 | 内容 | 取舍 |
|---|---|---|
| **A（推荐）** | 报表 + 人工批量 + 两段式下发（复用 §5.6 链） | 满足「把已手工关的 73 个 + 候选 1402 个口做成有判据、有审批、有回滚的事」，不碰红线 |
| B | 自动 shutdown（无策略命中即关） | **否决**：撞 AGENTS 第一条 must；且 §28.1 的横向结论是**没有任何成熟产品这么做** |
| C | 只出报表，不做动作 | 成本最低，但现场那 73 个口将继续「关了没有凭据、没人知道为什么关」；**1402 个候选**的规模靠手工不可持续 |

### 28.6 待拍板（D7–D10）

| # | 决策 | 建议 |
|---|---|---|
| D7 | 做到哪一层 | **A**（报表 + 人工批量整改）。若暂不补 §28.4 前置 1，则**只能先做 C** |
| D8 | 整改记录落点 | **新表 `port_remediation`**，不复用 `block_records` |
| D9 | 闲置阈值 `N` | 建议 **30 天**（现场设备按班次开关机，30 天足够覆盖长假与项目周期；Netdisco 的 `expire_nodes` 是 90 天，可作上限参照） |
| D10 | 巡检任务形态与出口 | 每日一次只读任务；结果**先只进设备状态页/报表**，是否作为 §27 摘要的信息类条目**单独拍板** |

---

## 三十、 设备能力自检页面（2026-11-08 定案并实现 Phase 1）

### 30.0 定案表

| # | 决策 | 定案 |
|---|---|---|
| D1 | 判据来源 | **只读最新一份配置备份（`max(id)` 口径）离线解析**，页面加载**绝不连设备**。在线 = `last_collect_time` 在 10 分钟窗口内（`ONLINE_WINDOW_SEC=600` > 2×P；全局采集停摆时全体掉线是真实信号） |
| D2 | 四态语义（用户拍板） | **配置维度与动作维度分离**：`具备`=关键命令齐且使能完整；`残缺`=**有部分命令但有缺失、使能不完整**（纯配置维度，与固件无关）；`无`=一条相关命令都没有；`可下发`=**叠加在残缺/无上的动作角标**——缺的件恰好是产品指令包能推的（固件在实测白名单内）。主标签永远是配置真相；固件字典更新后角标自动跟、状态不动 |
| D3 | trap「具备」口径（用户拍板） | target-host **必须指向 NetPulse**（env `TRAP_RECEIVE_ADDRESS`，未配置时降级「配了即具备（指向未核）」并在响应/detail 如实标注）。指向别处 = trap 发给别人，按残缺 |
| D4 | syslog/时区/NTP 下发性（用户拍板） | **预留下发入口但禁用**——产品没有这三类指令包，`pushable` 恒假，不暗示能推 |
| D5 | 备份超龄（实现时改） | **照常判、红显时效，不隐藏读数**。全网备份可能普遍超龄（当前就停在 10-28），「整行降无备份」会让整个页面没用。`no_backup` 只留给真没有备份的行；超龄行红显备份时间、抽屉警告「读数带时效，不是设备此刻」 |
| D6 | 判据出口 | 判据函数进产品代码 `netpulse/switch_capability.py`（可单测钉死），**不落在 test/ 或前端**；trap 判据复用 `trap_readiness.inspect_config` / `config_pack` 的解析器，白名单并集直接读 `PACKS`——不许另抄一份口径 |

### 30.1 能力判据矩阵

| 能力 | 判据（备份原文行） | 具备 | 残缺 | 无 |
|---|---|---|---|---|
| trap 发送 | `snmp-agent target-host / group…notify-view / mib-view / trap enable(/disable) / trap enable feature-name IFNET` | 三件套齐 + target-host 指向 NetPulse（+视图覆盖链路 OID + 全局不在 disable） | 有部分 snmp-agent 配置但缺件（缺 notify-view / target-host / IFNET on，或指向别处）；detail 列缺件清单 | 无任何 snmp-agent trap 相关行 |
| syslog 中心 | `info-center loghost <ip>` | 有目的 IP（显示个数） | 仅有 `loghost source …` 通道行、未指 IP | 无 loghost 行 |
| 时区 | `clock timezone <名> add|minus HH:MM:SS` | offset = +08:00 | 有行但 offset ≠ +08:00:00（summary 印实际偏移） | 无时区行 |
| NTP 校时 | `ntp-service unicast-server <ip>` | 有服务器（显示个数） | 有 ntp-service 行（如只有 ipv6 disable）但未指服务器 | 无 ntp 行 |

IFNET 缺行 = off（13 种实测固件 Default 全 off，§21.6.10 硬结论 1）；全局开关缺行 = VRP 缺省开，detail 如实标 `default`。

### 30.2 实现落点（Phase 1，2026-11-08）

- 后端：`netpulse/switch_capability.py`（判据）+ `GET /api/v1/switch-capabilities`（挂 `httpapi_protected`，统一鉴权；一次查询取 77 台 + 最新备份，响应含 `receive_address` / 汇总 / 逐台 `capabilities{code:{state,pushable,summary,detail}}`）。
- 前端：`frontend/static/`「能力自检」页——列表（名称/IP/固件/在线/备份时间/四能力按钮）、汇总条、固件与 trap 状态筛选、按钮 → **证据抽屉**（备份原文读数 + 缺件清单 + 不可下发原因）；trap `可下发` 抽屉给提示（dry-run 预填入口 Phase 2 接入，Phase 1 走既有下发页手动发起）。**入口必须在桌面 `el-menu` 里挂一项**（菜单「运维 → 设备能力自检」，2026-11-09 补）：`<nav class="quick-nav">` 在桌面宽度是 `display:none`，只放那里等于没有入口——`tests/test_ui_nav.py` 已把「每个 section 都能从桌面菜单点到」钉成 ratchet。
- 测试：`tests/test_switch_capability.py` 21 条（判据边界 + 端点层）；`tests/test_ui_nav.py` 5 条（导航可达性）。
- 达梦注意：`Switch.is_active == True`（`IS 1` 语法错），与 `collect_health` 同口径。

### 30.3 Phase 2（2026-11-09 已做，见 §30.7）

原计划：「可下发」按钮直达下发流程——预选该台、按包拆步（**先 pack-2 后 pack-1** 的顺序约束在 UI 固化）、dry-run 预填 `risk_confirmed`，不新增下发通路，只是入口。

落地时发现白名单**互不相交**（`trap-target`={R024}、`snmp-link-trap`={R010,R021C01}），所以顺序约束在当时用不到，只作为 `push_route().order` 的固定口径保留。**2026-11-29 R010 补齐 `trap-target` 三段证据后已进入两个白名单**（§15.9.3），该顺序约束从「保留」转为真实生效；仍按缺件逐包判定，不因同进两包就跳过任何门禁。

### 30.4 上线注意

api 需重启才有该端点（前端静态文件即时生效，但页面依赖端点）。真库首轮判据分布（2026-11-08 冒烟）：trap 77 残缺 / 可下发 28；syslog 51 具备 26 无；时区 71 具备 6 无；NTP 73 具备 + 1 残缺 + 3 无；**在册 77 / 备份全部超龄（最新 10-28）**——在线与备份时效是该页面要如实暴露的第一层事实，不是页面故障。「在线」的口径见 §30.9（2026-11-09 已统一到状态探测，此前按采集节奏算）。

### 30.5 残缺归因与修复参考（2026-11-08 第二轮，用户拍板）

用户指出的缺口：**残缺有两种成因——配置丢失 vs 从未配置过**，只看最新一份备份分不开；
且修复不能「从备份整份还原」了事（备份停更、整份还原会覆盖无关变更），要按缺的件
**从已知固件版本的配置命令记录里找对应条目做定点下发**。落点：

| # | 决策 | 定案 |
|---|---|---|
| D7 | 残缺归因 | `partial` / `none` 附 `cause`：历史备份（排除最新份）用**同一套判据函数**判出过「具备」→ `lost`（疑似配置丢失）；有历史但从未具备 → `never`（未配置过）；无历史备份可比 → `unknown`（历史不可考）。**复用判据函数归因**（不另写关键词），保证归因口径与读数永远一致。归因是**线索不是定论**（历史备份自己也停更），前端必须带此限定展示 |
| D8 | trap 修复参考 | 按缺失件**逐字映射**固件字典 `command_drafts`（`notify-view`→`notify_view`、`IFNET 开关`→`enable_link_traps`、`全局开关在 disable`→`global_trap_enable`、`target-host*`→`target_host`），**原样透传** `executable=False / verification_pending=True / write_hazards / blocking_hazards` 与撤销残留警示（§21.6.10 否证：feature 开关族 undo 必留残留，恢复基线靠不 save 重启）。未建档固件 `profiled=False`，**不许按同系外推** |
| D9 | syslog/时区/NTP 修复参考 | 字典未收录这三类命令（不许编造标准语法）。参考行来源按序：① **本机更早备份**（配置丢失时，丢失前原值就是正确恢复值，`source=backup_history`）；② **同固件、该能力判出「具备」的其他设备最新备份**（同代固件的真实行，`source=peer_backup`，`evidence=backup_only`）。都查不到 → `remediation=null`，前端如实提示「待字典补录」。参考行内 IP/参数属于来源设备，照抄前必须核实 |
| D10 | 修复参考的边界 | 参考恒**只读、不可直接执行**，不新增下发通路：trap 下发仍走「交换机 → trap 下发」dry-run→apply 人工闸门（白名单外走例外流程逐台评估）；syslog/时区/NTP 无指令包，不做自动下发。`ok` / `no_backup` 不给归因与参考 |

实现：`switch_capability.cause_for() / trap_remediation() / peer_reference_for()`；端点一次取**全部**备份（当前 82 份 / 447KB，全内存无压力）——最新份判能力、历史份归因，最新备份集同时构成同固件具备样本池；响应每能力新增 `cause` 与 `remediation` 两键。抽屉加归因标签（lost=warning 色）与修复参考块（命令行 mono 展示 + 三层警示：代际默认/撤销残留/闸门入口）。测试 21→29 条。

真库冒烟（2026-11-08 第二轮）：归因 trap never 3 / unknown 74；**时区 lost 1**（历史备份判过 ok、现已无时区行——归因第一单即抓到真实丢失样本，修复参考给的就是丢失前原值 `clock timezone BJ add 08:00:00`）；trap 修复参考 77/77 全字典映射（含 blocking hazards）；syslog/时区/NTP 同固件参考 27 条、无参考 8 条。

### 30.6 配置模板库（2026-11-08 双层拍板）

用户指出：既然要做配置下发，模板要有**专用的表**，且后续要把 NTP/时区/syslog 都纳入。拍板**双层**：

| 层 | 载体 | 职责 | 维护方式 |
|---|---|---|---|
| 证据底账 | `firmware_profiles.json`（不变） | 记录实测证据、撤销残留否证、连接参数；恒 `executable=False` | 代码管理，普查脚本可重建 |
| 可下发模板 | **`config_templates` 表**（`sql/dm8/022`） | 按固件 × 能力 × 缺件键存正/撤销命令模板、占位符、证据标记；运营可维护，纳入 NTP/时区/syslog 不用发版 | 种子导入 + 界面编辑（Phase B 带审计） |

- **粒度与唯一键**：`(firmware_version, capability_code, item_key)` 唯一——同一把钥匙只有一把锁，人工修订走 UPDATE 不加行。`firmware_version` 精确匹配（同字典纪律，无前缀通配）。
- **证据纪律不豁免**：`write_verified=1` 才表示写形态真机验证过，种子导入行恒 0；`hazard_note`（撤销残留、语法分叉）随行展示；`source` 三值 `firmware_dictionary / peer_backup / manual` 可溯，`created_by` 记录入人。
- **种子导入**（`python -m netpulse.config_templates [--dry-run]`）：① 字典 13 固件 trap 家族 4 键 = 52 行（evidence=live_probe）；② 同固件具备设备最新备份的真实行参数化（IP→`<IP>`、时区名→`<NAME>`）= syslog/时区/NTP，每固件每能力一条（evidence=backup_only）。幂等规则：不存在 INSERT、同源内容变 UPDATE、**manual 行绝不覆盖**、异源冲突只计数不动行。首导 84 行（52+32），重导全 unchanged。
- **查询端点**：`GET /api/v1/config-templates?capability_code=&firmware_version=`（只读，证据字段随行）。
- **能力页接入**：修复参考**查表优先**——trap 全部缺件都有模板行才用表（partial-hit 会漏件，宁可回退字典）；非 trap 有 enabled 行即用；查不到回退 §30.5。抽屉按来源标注并逐行展示 `write_verified` 与 hazard。
- **边界**：表只存形态不存值（占位符下发时按台填）；下发闸门不放松（dry-run→apply、逐台读 running config）；Phase B 把「可下发按钮 → dry-run 预填」与模板编辑/审计一起做，通用参数化指令包届时按能力注册。

真库冒烟（2026-11-08 第三轮）：模板 84 行；修复参考来源分布 trap 77 台全 `config_templates`、ntp/syslog/时区 26 台 `config_templates`、时区 lost 1 台仍 `backup_history`（其固件无具备样本，用自己的历史原值）。

### 30.7 「可下发」接成动作入口（Phase B 第一段，2026-11-09）

用户上一轮拍板双层模板库后要求继续。Phase B 里风险最低、承诺最明确的一段先做：**能力页的「可下发」角标不只是标签，点了要能到这台设备的下发对话框**（§30.4 那句「下发入口随后续版本接入」在此兑现）。

**① 先修了一个虚报**：`pushable` 原口径是「固件出现在**任一**指令包白名单里」（并集）。真库一算就露馅——`trap-target` 白名单只有 `V200R024C00SPC500`，`snmp-link-trap` 只有 `V200R010C00SPC600` / `V200R021C01SPC200`，**没有固件同时在两个包里**。R024 只在 pack 1 白名单，缺 `notify-view` 时 pack 1 会 `refused`、pack 2 又不认这个固件，那台按并集口径却显示「可下发」。

新口径：**`pushable = 缺的件真被某个包覆盖`**（存在至少一个缺失项落在该固件白名单内的包里）。真库（2026-11-09）：77 台里 28 台可下发 = `snmp-link-trap` 27 台 + `trap-target` 1 台，其余 49 台一件都补不了（缺 `target-host` 的 76 台中绝大多数固件不在 pack 1 白名单）。计数与旧的 28 巧合相同，但**构成完全不同**——旧口径是「固件在某个白名单里」，新口径是「这个缺件有包能补」。

**② `push_route(missing, firmware)` 契约**（`switch_capability`）：

- 缺失件按前缀映射到包：`notify-view` / `全局开关` / `IFNET 开关` → `snmp-link-trap`；`target-host`（含「未指向 NetPulse（现为 …）」变体）→ `trap-target`；
- `firmware` 不在该包 `tested_firmwares` 内的项进 `uncovered`，**不许预选**（点下去只会拿 `firmware_not_tested`，这个拒绝应该在人点之前就说清）；
- 返回 `{packs:[{id, items, requires_risk_confirmation}], order, uncovered}`，`order` 恒按 `snmp-link-trap → trap-target` 排——`.26` 真机实证：缺 notify-view 时 pack 1 直接 `refused`；
- 挂进 `trap_send` 的 `detail.push`，与 `PACKS` 白名单同源，不另抄口径。

**③ 界面**：

- 列表角标：`uncovered` 非空时写「**部分可下发**」，不满成一句「可下发」；汇总条同注「（含部分）」；
- 抽屉新增「下发（缺的件 → 指令包）」块，逐包列出补哪些件、补不了的项单独红字列出，按钮「去下发（预填这台）」；
- 按钮切到「交换机」页并打开既有下发对话框（对话框是 `switches` section 的子节点，不切页会跟着隐藏）；包按 `order[0]` 预选，接收地址预填 `TRAP_RECEIVE_ADDRESS`；
- 对话框新增「指令包」选择：选 `snmp-link-trap` 时**必须勾风险确认**（feature 级 enable 的撤销在两代固件上都留残留，零残留只能靠不保存重启），未勾则前端直接拦下并说清原因——不靠后端 400 兜底；该包不显示接收地址（本包不碰 target-host），预览文案也改成「按缺件逐条生成」；
- 两个包都缺时提示先跑 `snmp-link-trap`、跑完回本页再点一次（一次只能跑一个包）。

**④ 未做（Phase B 剩余）**：模板编辑 UI + 审计（表已建好，编辑入口仍只有 CLI 种子）；通用参数化指令包（syslog/时区/NTP 仍无下发通路，`pushable` 恒假）。

### 30.8 页面级验收纪律：模板引用必须可渲染（2026-11-09 事故后定）

**事故**：能力页上线一天后才被真正打开，症状是「只有页头一段导语」。服务、端点、静态文件全部正常，真因是模板汇总条用了 6 处 `capSummary.*`，而 setup 里**从未定义 `capSummary`**——Vue 抛 `TypeError: Cannot read properties of undefined (reading 'total')` 后中断该次渲染。同一批还查出 `probeReasonText` 被模板引用但未从 setup 导出（只在展开批量探测结果那一刻才炸）。这两个都不是后端问题，Python 侧判据、端点冒烟、页面能否点到（§30.7 后续的导航 ratchet）**全部覆盖不到**。

**定下的三条**：

- **模板里出现的每个根标识符都必须「定义 + 导出」**。由 `backend/tests/test_ui_templates.py` 钉住：扫描 `{{ }}` 与全部指令表达式，剔除 `.属性`、对象字面量的键、箭头形参、`v-for`/插槽局部量，以及 `#pp-body` 独立子组件模板（它有自己的 `methods` 作用域）；剩下的必须能在 `app.js` 找到 `const/let/var/function` 定义**且**在 setup 的 `return {…}` 里。定义不导出同样拿不到，一样是白的。
- **新增/改动页面前必须真浏览器看一眼**，脚本 `test/2026-11-09-ui-smoke/smoke.mjs`：逐页收集 `console.error` / `pageerror` 与正文长度、表格行数。静态扫描只能查「名字存不存在」，**渲染有没有炸只有真浏览器知道**。
- **内部分析字段不许进证据表**：`detail.push` 这类嵌套对象在 `el-descriptions` 里会显示成一串 JSON，改为专门的结构化区块呈现；否则界面会把「实现细节」当成给运维看的证据。

**注意**（真浏览器验收时踩过）：设完 `sessionStorage` 必须 `reload()`——只改 `location.hash` 是同一文档导航，Vue 不会重新挂载，会一直停在登录页，看起来像「登录态无效」，其实是脚本动作错了。

### 30.9 「在线」只有一把尺子（2026-11-09，用户对出来的）

**现场症状**：「设备状态」页 76 台在线，「设备能力自检」页 4 台在线，同一时刻、同一批设备。

**成因**：两个页面各自定义了什么算「在线」。

| 页面 | 旧判据 | 实际含义 |
|---|---|---|
| 设备状态 | `switch_status.state == online` 且样本未过期 | 状态探测（ICMP + SNMP）最近一次答话：**这台设备现在通不通** |
| 能力自检 | `switches.last_collect_time` 在 600 秒内 | **配置采集**最近一次跑到它：现场 73/77 台超过一天才采一次（最久 135 小时），于是显示 4 台 |

`last_collect_time` 是采集节奏，不是可达性。拿它当在线，等于把「昨天备份过配置」说成「此刻设备在线」——而这张页面的用途恰恰是判断「现在能不能对这台下发」。

**定案**：在线只有一个定义，与设备状态页同源。

- `status_service.reach_of(status, now=, threshold_sec=, paused=)` 从 `_row()` 里抽出来，成为**两页共用**的判法：返回 `(reach, freshness, age_sec)`；`reach` 说「最后一次答话是什么状态」（不受陈旧影响），`freshness` 说「这份结论有多旧」。
- 能力页端点读 `switch_status`，`online = reach == online 且 freshness == fresh`；阈值取 `collect_health.freshness()` 算好的 `threshold_sec`（与状态页横幅同一个数，目前现场 `2×P=300s`）。
- **三分而不是两分**：`summary.online` / `summary.offline`（新鲜且非在线）/ `summary.status_unknown`（样本过期或从未采到）。行级给 `reach` / `status_fresh` / `status_at` / `status_age_sec`。界面把未知画成灰色「未知」+ tooltip（最后采样时间），**不许并进「失联」**——采样过期时说设备掉线是在编造结论，与 §26.3「两个正交维度」同一条纪律。
- 旧字段 `online_window_sec`（采集窗口）退役，改为 `status_window_sec`（状态样本过期阈值）。
- 真库（2026-11-09 09:33）：在册 77 / 在线 **76** / 失联 1 / 未知 0，与设备状态页一致；唯一非在线的是 `241.51|17-2#_BZJ3`（`unreachable`，样本新鲜）。
- 回归钉子：`test_online_definition_is_shared_with_status_page`（端点源码必须走 `st.reach_of`、不许再出现 `ONLINE_WINDOW_SEC`）+ 构造「`last_collect_time` 三天前但状态样本新鲜」的用例，防止有人再把采集节奏当在线。

### 30.10 配置备份页「一键备份」（2026-11-09 实现）

**需求**：配置备份页原来只有「选一台 → 读取并备份这一台」。要一个按钮把**所有在线交换机**各备份一次，并且必须管住并发台数、把过程状态显示出来。

**为什么不能照抄「催一轮」**：`collect/round` 与 `status/refresh` 置的是 `netpulse:collect:urge`，催的是 **SNMP 轮询**，那条链全程不写 `config_backups`（§2.4 的周期采集链）。配置备份是另一条链：`display current-configuration` → `ConfigBackup`。所以一键备份是**第三条独立入口**，不是催采的别名；它也不许改 `switches.last_collect_time` 的语义（§30.9 刚把「采集节奏 ≠ 可达性」钉死）。

#### 定案表

| 项 | 定案 | 理由 |
|---|---|---|
| 触发 | `POST /api/v1/config-backups:batch` → **202 + `batch_id`** | 77 台 × 若干秒 SSH 不能压在 Web 请求里；同步端点会把线程池占满 |
| 目标集合 | 发起这一刻 `reach == online` 且样本 `fresh` 的**在册华为**设备 | 与设备状态页 / 能力页同一把尺子（§30.9）；失联、状态未知、采集暂停、非华为、已停用一律跳过，并在 `scope.excluded` 里分四类报数 |
| 并发 | `ThreadPoolExecutor(max_workers=W)`，**默认 4、允许 1..8**，界面可调，后端 `clamp_concurrency()` 是权威 | `services.BATCH_PROBE_WORKERS` 同为 4（目标网段 agent 并发再高容易丢包）；SSH 读整份配置比一次 SNMP 探测更重。**不复用** `stores.configured_workers()`：那是 SNMP 采集的 W（现场可配到 19），共用等于让一键备份顺手把采集并发拉满 |
| 状态 | 进程内 `OrderedDict` + 锁，**每秒轮询** `GET /config-backups:batch/{id}` | API 是单进程 uvicorn；一次人工短任务不必新增第 32 张表、不必进 Celery。重启即任务终止，`/current` 返回 `task=null`，界面不会挂一个永远「进行中」的壳 |
| 恢复 | `GET /config-backups:batch/current` 返回最近批次 + 当前在线快照 | 进页面 / F5 / 切页回来把在跑的进度接回来 |
| 逐台 | 每个工人自己开 `Session`、自己 `commit`；一台失败只回滚自己 | 不连坐；`backup_switch_config` 原样复用，批量路径**不另造一套备份语义**（checksum 相同不新增、按原文修正链路字段、逐台写 `config.backup` 审计） |
| 超时 | 批量路径显式 `conn_timeout=30`，单台按钮保持 20 | 固件字典里 R019C10 / R020C10 建链实测 14.7~17.7 秒，20 秒压在边缘（§21.6.10）。放大的是超时**上限**，不拖快慢设备，也不改既有行为 |

#### 过程状态契约

`GET /{batch_id}` 的 `data` 是一帧**只读深拷贝**快照，界面不自己推算结论：

- `state`：`running` / `finished`；`done / total`、`stored`（新存）/ `unchanged`（配置未变，没有再存）/ `failed`；
- `active`（此刻正在 SSH 读的台数）/ `concurrency`（上限）/ `peak`（**实测**峰值，不是配置值）/ `elapsed_sec`；
- `items[]` 逐台：`pending / running / stored / unchanged / failed` + 原因码 + 耗时。设备类原因复用既有 `messages` 映射（设备不可达、sysname 不符、配置没读完…），非预期异常只带异常类名，**不把异常文本（可能含连接串）塞进界面**；
- `scope`：发起时在册 / 在线 / 跳过，以及四类跳过原因的台数。0 台在线时 POST 返回 `409 no_online_switch` 并带上 scope——「一台都没备份」必须说清为什么，不能静默成功。

界面按 `done/total` 画进度条、`failed` 决定终止是 `exception` 还是 `success`，「只看失败」筛逐台结果；跑完**不撤**进度（这里显示的是最近一次批次的结论，与「操作进行中」的临时进度条语义不同）。轮询定时器在卸载时成对注销，换批次要丢掉迟到的旧回包。

#### 判重与并发峰值

同一时刻只允许一个批次：`start()` 在 `_LOCK` 内检查 `_RUNNING_ID`，重复点击由 POST 前置判重挡成 `409 batch_running`（**先判重再写批次审计**，避免留一条什么都没做的「开始」）；界面收到后直接接上那个批次的进度，不让人对着错误再点一次。达梦 `-6403` 死锁只重试一次（判据抄 `celery_app._is_deadlock`，只认错误码，不认日志里的「死锁」两个字），其他数据库错误是真故障，重试只会把原因搅浑。

#### 顺带补上的 ratchet 洞

FastAPI **0.143** 起 `app.include_router(protected)` 不再把 APIRoute 直接塞进 `app.routes`，只放一个 `_IncludedRouter` 懒占位，到请求时才展开。此前 `test_asgi_smoke.py` 的两条判据遍历 `app.routes`，**`protected` 上的 10 条路由一条都看不到**：端点里缺 import、漏挂鉴权都能全绿上线。本次加 `_effective_routes()` 展开懒路由后再交给「新端点必须带鉴权依赖」与「每条路由冒烟不 500」两条判据，并把三个新端点用真 ASGI 请求（无 Bearer → 401）钉住。

#### 回归钉子（`backend/tests/test_backup_batch.py`）

在线三分与四类跳过原因、采样过期不许并进失联、实测峰值 ≤ W 且 > 1、一台失败不连坐、重复 `start` 被拒且结束后能再起、快照深拷贝、登记数受 `MAX_TASKS` 约束、超时参数真的传到 SSH、三个端点挂鉴权。全部离线：不连设备、不连达梦。

### 30.11 能力自检的「配置证据时刻」（2026-11-09 修正）

#### 现象与根因：把「版本时间」当成了「可信时间」

一键备份跑完后界面报「2 台更新、其余没变动」，但能力自检页把这批「没变动」的台标成
**「超龄，能力读数不可当真」**。真库核对（77 台在册、85 份备份行）：74 台的最新备份行
停在 21 天前，其中 **72 台在刚才那一批里成功读过设备、校验和一致**。

两条链各自都对，错在把它们接在一起：

- `store_config_backup()` 按 checksum 判重，**内容没变就不插新行**——备份是版本库，
  不是访问日志。于是 `config_backups.created_at` 是「这份文本第一次写进库」的
  **版本时间**，可以停在很久以前。
- `backup_switch_config()` 每次成功从设备读到配置都会写 `switches.last_backup_time`
  （**内容未变也写**，见该函数注释）。那一刻恰恰证明了「设备此刻的配置与这份旧文本
  逐字一致」——判据并没有变旧。

能力自检页此前只读 `backup_at`，把「版本行老」直接翻译成「读数不可信」，于是刚核对完
的设备被集体误判。**这不是阈值问题，是量错了对象。**

#### 判据：证据时刻 = max(版本时间, 核实时刻)

判据入口 `switch_capability.config_evidence(backup_at, verified_at, now)`，返回
`evidence_at / unchanged_verified / stale / age_days`。三条边界必须守住：

1. **核实时刻不早于版本时间才作数**。取 `max` 而不是无条件用 `verified_at`：更早的
   核实证明不了后来才插入的备份行（例如外部导入、补录）。此时证据仍是版本时间。
2. **没有备份行就没有证据**。判据文本不存在，`evidence_at = None`，整行照旧 `no_backup`；
   不许拿核实时刻冒充一份不存在的备份。
3. **没核对过的台不许被洗白**。读失败 / 一键备份跳过的台，`backup_switch_config`
   抛异常后整台事务回滚，`last_backup_time` 不动；证据随真实时间自然变旧，超过
   `BACKUP_STALE_DAYS`（7 天）照常红显。核实时刻若被时钟偏移顶到未来，参与判定前
   clamp 到 `now`，但返回给界面的仍是原值。

`judge()` 新增可选参数 `verified_at`；不传时退回「只看版本时间」的旧行为，保持调用方兼容。

#### 明确不做的两件事

- **不改 `backup_at`，也不给「未变」补一条新备份行**：前者是伪造版本，后者会把版本库
  灌成访问日志、把「配置丢失 vs 未配置过」的历史归因塞满重复文本。判据文本永远是
  那份备份原文。
- **不另建表、不加列**：`switches.last_backup_time` 本来就是「最近一次成功取得并核对
  设备配置原文」的时刻，两条写路径（`services.backup_switch_config`、
  `policies.store_config_text`）都维护它。缺的只是**读的时候把它用上**。

#### 接口与界面

`GET /api/v1/switch-capabilities` 把 `verified_at=sw.last_backup_time` 传给 `judge()`，
逐行新增 `verified_at / evidence_at / evidence_age_days / unchanged_verified`；
`backup_stale` 的语义由「备份行超龄」改为「**配置证据**超龄」，`summary.stale_backup`
= 证据超龄或缺备份（沿用 key 名，避免前端/测试面无谓扩散）。`backup_at` 原样返回。

界面把两个时间分开说，不许只看一个：

- 列头由「备份时间」改为「配置版本 / 核实」，第一行仍是版本时间（`fmtTime`，超龄才红）；
- 第二行在 `unchanged_verified` 时显示绿色「内容未变 · 〈核实时刻〉 已核对」；
- 证据真超龄时改为「距上次核对 N 天，读数带时效」——**「能力读数不可当真」这句
  绝对化措辞退役**（2026-11-08 已定为「红显时效、不隐藏读数」，行内小字没跟上）；
- 汇总标签「备份超龄/缺失」→「证据超龄/缺失（> N 天未核对）」；
- 抽屉首段说明「内容未变，〈核实时刻〉已与设备核对一致，版本时间因此不变」，
  超龄时才提示重新备份。

#### 真库只读验收（`test/2026-11-09-capability-evidence/`）

生产同款 app + 真达梦库 + 临时会话，GET 一次能力端点，**不连设备、不写库**：

| 口径 | 超龄/缺失台数 |
| --- | --- |
| 旧（只看版本时间） | 74 |
| 新（配置证据时刻） | **2** |

73 台属于「版本旧但刚核对过」，其中 72 台被纠正；剩下 2 台确实 12.1 天 / 21.1 天
没核对过（版本时间与核实时刻相同、都旧），**仍照常红显**——正是「没覆盖到不许洗白」
的证据。抽查行的 `backup_at` 仍是 10-19，`verified_at` / `evidence_at` 是 11-09，
版本时间没有被改写。

#### 回归钉子

`test_switch_capability.py` 的 `ConfigEvidenceTests`（未变已核对不超龄、两个时间都旧仍
超龄、核实早于版本不许倒退、无备份无证据、不传 verified_at 兼容、7 天严格大于、
未来时刻 clamp）+ 端点三条（真 SQLite 造 21 天版本行 + 10 分钟前核实时刻，断言
`backup_stale=False` 且 `backup_at` 未被覆盖；没核对过的台仍超龄；源码必须传
`verified_at=sw.last_backup_time`）。`test_backup_batch.py` 的
`VerificationClockTests` 用真 SQLite 跑一次单台备份，钉住「内容未变不插行、但核实
时钟必须刷新、版本时间不许改写」——这是整条判据的数据来源，纯函数测试发现不了它停更。
`test_ui_templates.py` / `test_frontend_b4.py` 钉住模板文案与 `fmtTime` 出口。

### §30.12 「缺 IFNET 开关」≠ 发不出 trap；下发入口就地化（2026-11-09）

#### 用户报的现象

`.27`（192.127.241.27 / `V200R024C00SPC500`）在能力自检页显示「缺 IFNET 开关」，
但 11-06 实测它发过 trap；点开缺项抽屉，页面还提示「下发入口：交换机 → trap 下发」，
要人跑到另一页去做。两处都不对。

#### 为什么缺这一项也能正常发 trap

**两套互相独立的判据，被一个列头「trap 发送」糊在一起了**：

| | 决定什么 | 代码入口 |
| --- | --- | --- |
| `target-host` / `notify-view`（视图覆盖）/ 全局 `snmp-agent trap enable` | trap **能不能送到 NetPulse** | `parse_target_hosts()` + `tr.inspect_config()` + `_GLOBAL_TRAP_*_RX` |
| `IFNET` feature 段开关 | 只决定 **IFNET 段的接口类通知**（linkUp/linkDown、CRC/流量阈值、端口名变更等）发不发 | `_FEATURE_TRAP_RX` |

`.27` 真库读数（2026-11-09 03:35:57 的版本，一键备份刚核对过、证据 0.1 天）：
`missing=['IFNET 开关']` **只有这一项**，`target_hosts=['192.127.32.11']`、
`view_covers_trap=True`、`global_switch=enable`。整机三件套全齐，差的只是配置
文本里一行显式 `snmp-agent trap enable feature-name IFNET`。

而设备真实开关状态**不在配置备份里**：13 种实测固件该 feature 的 Default 全 off，
但裸形态全局 `snmp-agent trap enable` 会把 `display snmp-agent trap all` 里各
feature 的 Current 列置 on；`.27` 11-07 普查回读就是 `IFNET/linkDown`、
`IFNET/linkUp` `default=off / current=on`，配置里没有、也不需要那一行。
`trap_readiness.py` 与 §21.6.10 早就写明「不判设备会不会发 / Current 列本来
就不在配置备份里，只读预筛答不了它们」。

历史实测反证（`test/2026-11-05-trap-retest/trap-decoded-C-20261106.ndjson`）：
`.27` 发出 9 条 = 4 条链路 up/down + 2 条 MSTP 端口状态 + 2 条 VTY 登录 +
1 条 VTY 登出；11-06 GE0/0/2 真实拔插的两条 `link_down` / `link_up` 进了
`trap_events`（id=4/5，accepted）。**连链路 trap 都照发**，不只是「非链路类型
不受影响」。

更说明问题的是量化结果：**真库 77/77 台配置的 `missing` 都含「IFNET 开关」，
77/77 台配置里都没有显式 IFNET 行**（只缺这一项的只有 2 台）。一项恒真的
判据不提供任何区分度，却把全网都标成「残缺」，还引导人去补一条**在 R024 上
有已实证不可撤销残留**的 feature 级命令。

**所以判据的读数没错、语义错了**：`ifnet_feature_on` 是「配置里有没有显式行」，
不是「设备开关 off」；`trap_send.state=partial` 是配置维度的残缺（§30.1 四态
口径，2026-11-08 拍板），不是「整机发不出 trap」。

#### 顺带修掉一个真 bug：全局开关恒读 default

`_GLOBAL_TRAP_ON_RX` / `_GLOBAL_TRAP_OFF_RX` 的正则带 `^…$` 却**没加
`re.MULTILINE`**，`.search(整份多行文本)` 永远匹配不到 ⇒ 真库 77/77 台全被
读成 `default`（其中 3 台明明有裸 `snmp-agent trap enable`）。加 MULTILINE 后
`3 enable / 74 default / 0 disable`，与备份逐行统计逐一吻合。只影响读数，
不改 `missing`（只有 `disable` 才算缺件，真库 0 台）。

#### 下发入口为什么能做得更近

`capGotoTrapPush` 原来要先 `location.hash = "switches"` 再开对话框，原因是
`el-dialog` 是 `<section v-show="page === 'switches'">` 的子节点：Element Plus
2.x 在 `appendToBody=false`（默认）时会把 Teleport 关掉（vendor 里
`disabled: appendTo === 'body' && !appendToBody`），弹层跟着隐藏 section 一起
`display:none`。**这是组件渲染位置的约束，不是产品要人跑一趟**。

改法：给下发对话框加 `append-to-body`，`capGotoTrapPush` 去掉切页、抽屉保持
打开，点击后在能力自检页就地弹出同一个对话框（form → preview → sending →
done 全流程复用，`openTrapPush` 按 `push_route().order[0]` 预选包、预填接收
地址）。后端三端点一行没改：`POST /api/v1/ops/trap-target:dry-run` / `:apply` /
`GET …/tickets/{id}`，会话鉴权、dry-run → apply 两处复核、`dry_run_digest` +
fingerprint、`MAX_SWITCHES_PER_TICKET=1`、`CONFIG_PUSH_ENABLED`、逐条
`client_name=username` 审计全部原样保留。

对固件不在实测白名单的台（`.27` 的 R024 不在 `snmp-link-trap` 白名单，
`push_route().order=[]`），抽屉不再给一句指路文字，也不放行下发：按钮变成
**「在此只读走查（不写设备）」**，`openTrapPush(..., readonly:true)`，对话框顶部
说明只连设备读 running config / `display snmp-agent trap all` / engineID
（正好能读到 IFNET 的 Current 列，回答「设备到底开没开」），`确认下发` 按钮
disabled、`trapPushApply()` 再拦一道。**dry-run 不是下发，闸门一道没放松。**

#### 表述修正（不改判定结果）

- 列头 `trap 发送` → `trap 配置（离线）`；列表标签 `缺 IFNET 开关` →
  `缺 IFNET 开关（未证实）`；证据表 `IFNET 链路开关` → `配置里有 IFNET 显式开启行`。
- 抽屉新增证据边界说明：这一项只影响链路 up/down 一类接口通知，不影响整机
  送达；配置缺行是证据不足，不是设备没开；要看真实报文去「trap 事件」页；
  这条命令撤销有已实证残留，别仅凭本页读数下发。修复参考行也加同样警示。
- 导语补「具备 = 四项全齐」与 IFNET 的作用范围。
- **后端 `missing` 中文串一个字没改**：它被 `_TRAP_DRAFT_MAP`（逐字）与
  `push_route()`（前缀）两处映射共用，改了会断掉修复参考与指令包路由。
- **四态判定结果保持不动**（`test_judgement_result_is_unchanged` 钉住）。若要把
  IFNET 从「必备缺件」里彻底拿掉，会连带改变全网 77 台的 state、`push_route`
  与 `trap_remediation`，须另走一次口径拍板；本轮只修读数、表述与引导。

#### 验收

- 真库只读（`test/2026-11-09-capability-ifnet/real_db_check.py`）：9 条全过。
- jsdom + 真 Vue/Element Plus 挂载（`render.mjs`）：22 条全过，含「点缺项 →
  不跳页 → 对话框出现在 body 层、不在隐藏 section 内 → 假 API 走到 preview
  → readonly 下确认下发 disabled」全过程，0 渲染期异常。
- `tests/test_capability_ifnet.py` 17 条：MULTILINE 不许丢、裸 enable/disable/
  feature 行三分、IFNET 语义不许写回「设备 off」、中文串不许改、四态结果不许变、
  `append-to-body` / 不切页 / readonly 双护栏 / 文案。
- 全程未连设备、未写库、未下发任何配置。

### 30.13 「在此下发」报 `target_address`：按包区分地址必填 + 错误码人话化（2026-11-09）

**现象**：能力自检页对 `.26`（`192.127.241.26`，V200R010C00SPC600）点
「缺项 → 抽屉 → 在此下发 → 走查」，红条里只出现一个英文词 `target_address`。

**根因是三层叠加，不是设备故障**：

1. `/etc/netpulse.env` 未配置 `TRAP_RECEIVE_ADDRESS`，能力端点
   `data.receive_address = None`；`capGotoTrapPush()` 的「预填接收地址」实际
   预填了空串。该 env 同时是 trap「具备」判据里 target-host 指向的权威值，
   缺配置时整机判据走「配了即具备（指向未核）」的降级分支——**这是另一件
   待运维补的配置**，不属本次代码修复范围。
2. 地址输入框的 `v-if` 只在 `trapPushPack === 'trap-target'` 时显示。`.26`
   只缺 IFNET，`push_route()` 预选的是 `snmp-link-trap`（补 notify-view /
   全局开关 / IFNET 开关，**命令里根本不写 target-host**），界面不给地址框。
3. 但 `config_push._normalize_inputs()` 对**所有包**无条件调
   `config_pack.validate_target(address, user)`；空串不是 IPv4 ⇒
   `ValueError("target_address")` ⇒ `ApiError(400, "target_address")`。
   前端 `explain()` 的文案表没这个码，`return messages[code] || code` 就把
   内部字段名原样印了出来。

**判据（本节定案）**：地址是否必填，取决于**这个包的命令里是否写
target-host**，不是「所有下发都填一套参数」。

- `config_pack.ConfigPack.needs_target_address = True`（trap-target）；
  `LinkTrapPack.needs_target_address = False`（snmp-link-trap）。未声明该属性的
  包按 `getattr(..., True)` 取最严，不许悄悄放行。
- `_normalize_inputs(..., pack=pack)`：需要地址的包维持原判据一字未松；不需要
  地址的包在地址为空/缺失时只校验 `security_name`（`usm_user_exists` 前置要用，
  新增 `validate_user()` 供两处复用）。**只要调用方传了非空地址，仍必须是合法
  IPv4**——票据指纹与审计会记它，脏值不许进。命令注入防护没有任何削弱。
- 前端 `explain()` 补齐 trap 下发链路上所有会露出的裸码（`target_address` /
  `security_name` / `ticket_id` / `pack` / `form` /
  `risk_confirmation_required`）；`trap-target` 在提交前先本地校验 IPv4
  （段数 4、无前导零、每段 ≤255，对齐 `ipaddress.ip_address`），不让人撞 400。
- `TRAP_RECEIVE_ADDRESS` 未配置且地址框为空时，在地址框旁明确写出「为什么空、
  该填什么、填错的后果」；抽屉那句「地址预填为 NetPulse 接收地址」改成如实
  描述。不擅自用设备现有 `target_hosts[0]` 兜底预填——那会把「设备现配的去向」
  冒充成「系统认可的接收地址」，在 trap-target 的 `target_present` 判据里
  直接变成 noop，掩盖错配。
- **重启窗口**（前端读磁盘即时、后端要重启）：`api()` 在异常上保留服务端原始
  `code`；`trapPushDryRun` 收到「不需要地址的包 + `target_address`」时，明确
  提示「旧版 API 仍在强制校验这个参数，请重启 `netpulse-api`」，而不是照通用
  文案叫人去填一个界面上根本不存在的地址框。新 API 不返回该码，重启后此分支
  自动失效。线上判别式：`snmp-link-trap` + 空地址 + 非法 securityname →
  旧进程回 `target_address`、新进程回 `security_name`（两步都在连设备/写库之前）。

**明确不改**：`trap-target` 包地址必填；`dry-run → apply` 人工闸门、digest /
fingerprint、`risk_confirmed` 例外通道、默认不保存启动配置；四态判定与
`missing` 中文串（被修复参考和指令包路由两处共用）。

**回归钉子**：`test_config_pack_link_trap.py::AddressRequirementTests` 6 条
（包声明、trap-target 仍拒绝空地址、link-trap 接受空/None、脏地址与脏 user
仍拦、未知包从严、离线 dry-run 空地址出计划且命令里无 target-host）；
`test_ui_templates.py` 3 条（错误码全覆盖、本地校验、env 文案诚实）。
`test/2026-11-09-trap-push-address/render.mjs` 两个独立场景 25 条：① `.26` +
link-trap + 空地址 → 真的发起走查并进 preview；② trap-target + 空地址 →
不发请求、红条给中文。全程不连设备、不连库。

### 30.14 trap 接收地址改为网页可设置（2026-11-09）

**用户诉求**：把接收地址补上，且「最好能做成在网页中设置的」。此前唯一入口是
`/etc/netpulse.env` 的 `TRAP_RECEIVE_ADDRESS`——改一次要碰 `/etc`、要重启 API；
受管环境里 `/etc` 属主 root、进程账号无写权限（§11.1 的部署事实），而
§30.13 事故正是「env 没配」引发的下游连锁。

**决策（本节定案）**：新增 `netpulse/app_settings.py`，真相来源是
`backend/.runtime/app_settings.json`，**不新增第 32 张表**。理由是 §7.2 的
表清单纪律与 `collect_replicas.json`（副本数 / 周期）已有先例：运行参数不进表；
该文件由 API 进程读写，目录属主就是服务账号，不碰 `/etc`。表数不变、
不需要执行 DDL、多 worker 不用改配置。

- **优先级**：网页设置 > 环境变量 `TRAP_RECEIVE_ADDRESS` > 未配置。env 保留为
  部署兜底/初始值，但**换地址不再需要改它、也不需要重启 API**：`state()` 按
  `(mtime_ns, size)` 缓存、每次判据现读，网页保存后下一次请求即生效。
- **来源必须可见**：能力端点 `data` 新增 `receive_address_source` /
  `receive_address_warning` / `receive_address_env_conflict` /
  `receive_address_updated_at`。两者都在且值不同时 `env_conflict=true`，页面
  明写「生效的是网页设置」——否则运维改了 env 却看不到变化，会去查一个根本
  没坏的地方。这与 `stores.py` 的 `stored` / `default_fallback` 是同一条纪律。
- **回落不静默**：文件读不到 / JSON 坏 / 值不是合法 IPv4 / env 值非法，一律
  忽略该来源并给 `warning`（`unreadable` / `corrupt` / `stored_invalid` /
  `env_invalid`），页面逐条翻译成中文。绝不拿设备现有 `target_hosts[0]`
  兜底（§30.13 已否证）。
- **判据只认一个入口**：`switch_capability.receive_address()` 改为转调
  `app_settings.receive_address()`，不再自己读 env。trap「具备」的
  「target-host 指向 NetPulse」、能力页导语、下发对话框的预填全部随之变化；
  `RECEIVE_ADDRESS_ENV` 只是 `app_settings.ENV_KEY` 的兼容别名。写设置**不碰
  任何设备配置**，dry-run → apply 闸门、digest / 指纹、白名单一律未动。

**端点**（都挂 `httpapi_protected.protected`）：

| 方法 | 路径 | 行为 |
|---|---|---|
| GET | `/api/v1/settings/trap-receive-address` | 只读，返回 `address / source / stored_address / env_address / env_conflict / updated_at / updated_by / warning / env_key` |
| POST | 同上 | `{address, confirm:true}` 保存；`address` 空串或 null = 清除网页设置（回落 env） |

POST 的三条硬约束：`confirm` 不为 `true` 不写（与副本数向导同纪律）；地址经
`normalize_address()` 校验（IPv4、无前导零、拒绝未指定 / 回环 / 多播 / 保留
地址）——**凡是这里收下的值一定也能过 `config_pack.validate_target()`**，
不会出现「网页存下了、下发却报 `target_address`」；写入是同目录临时文件 +
`os.replace` 原子替换，写成功才落 `audit_logs`
（`settings.trap_receive_address.set` / `.clear`，含 old/new/source），审计失败
返回 `settings_audit_failed` 且带上已生效的值，不把「已写入但没审计」显示成
「没改」。四个新错误码都在前端 `explain()` 登记中文文案。

**前端**：能力自检页导语之上加「trap 接收地址」设置卡（未新增导航页，双导航
ratchet 不动）：来源徽标 / 生效值 / 修改人与时刻 / 输入框 / 保存 / 清除 /
重新读取 / 未配置后果 / 冲突与回落警示。保存走 `window.confirm` 二次确认，
本地先校 IPv4，成功后重读设置并**重算能力列表**（指向判定会变）。
`api()` 异常保留 `status`；GET 404/405 = 新前端 + 旧 API 的重启窗口，明确
提示「请重启 netpulse-api」并隐藏编辑控件，不伪装成「地址没配」。

**环境兜底（可选，非必需）**：网页设置已让地址生效，`/etc/netpulse.env` 只用于
部署包一致性或多实例初始值的场景。若仍需补，由运维在宿主机执行
（受管会话写不了 `/etc`，见 §11.1）：

```bash
printf '\nTRAP_RECEIVE_ADDRESS=<本机 NAC 接收 trap 的 IPv4>\n' >> /etc/netpulse.env
systemctl restart netpulse-api
```

注意两边都配且值不同时**网页设置优先**，改 env 不会覆盖网页值；页面会显示
`env_conflict` 警示。现场管理 IP / 口令仍按纪律不落产品包与留档。

**边界与待办**：原子写 + 进程内锁只保证单 API 实例内的串行；多实例部署要另定
共享存储（当前部署是单实例，Redis 键只在多实例时才是真相，同 §2.5.2）。
设置文件本身不加密、不含凭证；清除操作留 `trap_receive_address_last_clear`
痕迹，使「从未设过」与「设过又清了」分得开。后续若要把 NTP / 时区 / syslog
等参数也做成网页可设，直接在同一文件加键，不要为每项新增一张表。

**回归钉子**：`test_app_settings.py` 18 条（优先级 / 清除回落 / 四种 warning /
原子写 / 保留其它键 / 端点 confirm、非法值、审计、401 / 判据同源）；
`test_ui_templates.py` 3 条（设置卡接线、四个错误码中文、旧 API 降级）；
`test_switch_capability.py` 用 `setUpModule` 把设置文件隔离到临时路径，避免
线上真写了地址之后把「未配置降级」用例带成假红；
`test/2026-11-09-trap-receive-address/render.mjs` 六个场景 35 条（真 Vue /
Element Plus 挂载、未配置 / 保存 / 非法 / env 冲突 / 清除 / 旧 API），
`backend_e2e.py` 20 条（生产同款 `main.build()` + 真达梦只读 + ASGI 真打，
确认设置端点、能力端点 77 行与文本判据同源）。全程未连设备、未下发命令。


### 30.15 IFNET 从「缺件」降为「离线未证实」，判据与指令包同源（2026-11-09）

**现象（用户实测）**：能力自检页 `.26`（192.127.241.26，R010C00SPC600）显示
「缺 IFNET 开关，未证实」并带「可下发」角标；点抽屉里的「在此下发（预填这台）」，
预选包是 `snmp-link-trap`；点「走查（只读）」后得到 `noop`——「链路 trap 的三块
前置在本设备上已全部就绪；本包没有可写的动作」。列表说缺、走查说够。

**根因：同一条事实，两套判据。**

| | 证据来源 | `.26` 读数 | 结论 |
|---|---|---|---|
| 能力页（离线） | 最新配置备份文本里有没有 `snmp-agent trap enable feature-name IFNET` | 没有这一行 | 判缺件 → 算 `push_route` → 「可下发」 |
| 指令包（在线） | 连设备读 `display snmp-agent trap all` 的 **Current 列** | linkDown/linkUp = on | 三块就绪 → `noop` |

两处都不是 bug，是**证据等级不同**：离线只能证明「配置里有没有显式行」，证明不了
设备开关状态。该 feature 出厂 `Default=off`，而裸 `snmp-agent trap enable` 会把
各 feature 的 Current 列置 on，**那份读数不进 running config**。真库 77/77 台配置
都没有这行 ⇒ 这一项零区分度；`.27` 无此行仍实测收到 4 条链路 trap（11-06 拔插），
`.26` 连设备读到 Current=on。

**拍板（2026-11-09，用户选定）**：IFNET 是「离线未证实」，**不是缺件**。

- `trap_capability()` 的 `missing` **不再包含** `IFNET 开关`；新增
  `detail.unverified`（离线证据覆盖不到、但不构成缺件的项）。
- `state` / `pushable` / `push_route` 只由 `missing` 决定 ⇒ `.26` 与 `.27`
  从「残缺」变为「具备」，全网 `pushable` 由 1 台归零（此前唯一那台正是 `.26`
  的假可通过）。
- `_TRAP_DRAFT_MAP` 与 `_PUSH_ROUTES` 里 `"IFNET 开关"` 的映射**保留**：将来把
  在线核对结果（Current=off）接进缺件时，这两处就是唯一能给出命令与归属的地方；
  这条中文串仍逐字不可改。
- 「具备」= target-host 指向 NetPulse + notify-view 覆盖 + 全局开关未显式 disable，
  与 §30.1 的三件套口径一致。

**顺带修的解析隐患**：`trap_feature_state()` 原先 `line.split()` 后直接取
`parts[1] / parts[2]`。真机回显是三列空格分隔、无冒号
（`test/2026-10-17-p0-plan/trap_all.txt`：`linkDown  off  off`），但文档与部分
夹具写作 `linkDown : off : on` —— 冒号会被当成一列，`parts[2]` 落在 **Default**
列。于是「出厂 off、此刻 on」被读成 off，进而多发一条 feature enable（真机上就是
一次多余的写）。现在先剔纯分隔符 token、再去名字尾部冒号，两种写法都读对。

**界面（`capabilities` 页）**

1. 列表状态回到「具备」；`IFNET` 改成一个独立的灰标 **「IFNET 待核」**，与
   「可下发」角标分列——前者是证据标注，后者是动作角标，不是同一件事。
2. 抽屉文案改口径：「离线证据覆盖不到，不是缺件」，并写清能证明什么、为什么
   证明不了、拿什么证明（`display snmp-agent trap all` 的 Current 列 / `trap 事件` 页）。
3. 两个入口语义分开：
   - **「在此下发（预填这台）」**——只在 `push_route.order` 非空时出现；
   - **「连设备核对（只读预演）」**——任何 trap 台都有。核对固定用
     `snmp-link-trap`：只有它的 `plan()` 会读 `trap all`。旧实现在不可下发时
     预选 `trap-target`，白名单外的固件先吃 `firmware_not_tested`，嘴上说核对、
     实际什么都没读到。
4. **术语**：dry-run 的中文名从「走查」改为 **「只读预演」**。用户明确问过
   「『走查』是什么意思」——「走查」在中文里既像巡检又像排查，看不出它是
   「读一遍、算计划、不写」。
5. `noop` 的原因文案补一句读数来源：「这三块是按设备 `display snmp-agent trap
   all` 与 running config 的 Current 列现场读的，权威性高于离线配置文本」——
   两处读数不一致时，以设备侧为准，去核对而不是重下发。
6. **旧 API 过渡态**（前端读磁盘即时生效、后端要重启）：旧进程仍把 IFNET 挂在
   `missing` 里，界面会同时出现「不是缺件」和「可下发」。抽屉里用
   `capLegacyIfnetJudge()` 检出这种形态并直言「判据来自旧版 API，重启
   netpulse-api 后提示消失」，同时要求以「连设备核对」的读数为准、别按列表
   下发——不装作没有矛盾，也不让矛盾冒充新结论。

**回归钉子**：`test_capability_ifnet.py` 20 条，其中
`OfflineOnlineAgreementTests` 是本次的核心——同一台设备必须「离线判 ok」⇔
「指令包无写动作」，并把「只有 Current=off 才需要写」钉成因果；
`TrapAllParsingTests` 4 条覆盖两种列写法与小写名。
`test_switch_capability.py` / `test_config_pack_link_trap.py` 的 IFNET 断言改为
「不在 missing、仍在 unverified 与两张映射表里」。
界面 `test/2026-11-09-ifnet-unverified/render.mjs` 三场景 26 条（真 Vue 挂载：
`.26` 形态 / 真缺 target-host / 核对走一遍），含「页面不再出现『走查』」
「点核对预选 snmp-link-trap」「noop 原因可读」。
全程未连设备、未下发命令、未写生产库。

**边界**：`unverified` 只表示「离线证据覆盖不到」，**不表示设备已开或已关**。
真要定性只能连设备读或看 `trap_events`；本页永远不拿配置文本冒充在线读数。

### 30.16 安全名按台账预填、确认下发不再假禁用、下发后核对与保存（2026-11-09）

**现象（用户在 `192.127.241.22` 上实测）**

1. 预检表单里 `securityname` 默认 `u1`，而这台设备的 usm-user 是 `u2`——
   明明台账里就记着，为什么要人凭记忆敲？
2. 只读预演通过、出现「待下发」，勾了「我知道这会改设备…」，「确认下发」
   按钮**还是灰的**，界面也不说为什么，点也点不动。
3. 下发完想知道「现在到底对不对」，没有入口；想让配置在重启后仍然生效，
   也没有入口——文案只说「不会保存到启动配置」。

**根因**

| 问题 | 根因 |
|---|---|
| ① `u1` | 前端 `trapPushUser = ref("u1")` 是文档示例，与设备无关；台账里的 `switches.snmp_v3_user` 从来没进过表单 |
| ② 灰按钮 | `:disabled="!trapPushAck \|\| trapPushReadonly"`：`readonly` 是从**离线**缺件推出来的，而预演的 `planned` 是**在线**读数。用户从「连设备核对」进来、预演真的算出待下发项（例外通道/白名单内）时，按钮灰着且无解释 |
| ③ 没有下文 | `apply` 的语义只是「设备接受了命令」；`save` 从来没有端点，`startup_saved` 恒 `false` |

**改法**

① **安全名预填**（行为 + 文案）

- 能力端点每行新增 `snmp_user`（`switches.snmp_v3_user`）与 `trap_users`
  （`config_pack.usm_users()` 从最新一份配置备份里解析出的候选，去重保序）。
- `openTrapPush()` 的取值顺序：调用方指定 → **台账 `snmp_v3_user`** →
  上次用过的值 → 空。`u1` 不再作为默认值出现。
- 表单改成 `el-select`（`filterable` + `allow-create`）：既能选设备上真实存在的
  用户，也能手填；旁边写清「来源是台账」「区分大小写」「预演会核对」。
- **候选不是判据**：真值仍由 dry-run 对设备 `snmp-agent usm-user v3` 逐行核对，
  不存在就 `usm_user_missing`（`GUIDANCE` 里已写明老 VRP 的用户名可能是 `u2`）。

② **确认下发只认「勾没勾」**（§30.16 核心）

- `:disabled="!trapPushAck"`；`trapPushApply()` 删掉 `trapPushReadonly` 判断。
- 前端不再替后端决定「这台能不能下发」：白名单、风险确认、票据指纹、
  `confirm:true` 四道闸门都在后端 `request_apply`；前端只把「勾了才发」做成硬要求。
- 从「连设备核对」进来且预演有 `planned` 时，补一句解释：「勾选后确认下发
  就会真的写设备；不勾、直接关闭则什么都没改」——灰按钮必须**说得出原因**。

③ **下发后的两件事**（两个独立端点，均 protected）

- `POST /api/v1/ops/trap-target:verify` —— **只读**重读设备：
  连一次 SSH 读 running config / `trap all` / `local-engineid`，按**包的目标**
  给逐项核对：`trap-target` 看 target-host 是否指向票据里的接收地址
  （上下文再给 notify-view / 全局开关）；`snmp-link-trap` 看 notify-view、
  全局开关、链路通知开关（后者取 `trap all` 的 **Current 列**，离线看不到）。
  读不到设备记 `unreachable`，**不当作通过**。审计一条 `trap_target_verify`。
- `POST /api/v1/ops/trap-target:save` —— 真正的写：执行 `save`。三条纪律：
  ① 先 `return` 回用户视图（刚下发完在 `[sysname]`，直接发 `save` 会
  `Unrecognized command`）；② `[Y/N]` **只在回显里真出现时才答 `Y`**；
  ③ 成功只认回显里的 `successfully` / `success`，并让 `failed` / `error:` /
  `wrong parameter` 优先判负。必须 `confirm:true`，审计一条
  `trap_target_save_startup`（**成败都落**），成功且带 `ticket_id` 时把票据里
  该台的 `startup_saved` 置真——界面上的「重启后会丢」读的就是这个字段。

**界面**

- 结果页新增「重读设备核对（只读）」（逐项 `通过/不符` + 「期望 …；设备现有 …」）
  与「保存启动配置（save）」（只在**真写成功**的那台上出现，保存后按钮变
  「启动配置已保存」、警示消失）。
- 确认项文案补一句「下发完成后可以在结果页点『保存启动配置』」，把
  「不保存」从**终点**改成**默认值**。

**回归钉子**：`test_trap_post_apply.py` 21 条——
`UsmUsersParsingTests`（两种 VRP 写法、去重、上限）、
`DeviceSaveCommandTests`（回显里没 `[Y/N]` 不补答、先退系统视图、报错不算成功）、
`SaveStartupGateTests`（confirm / 在册 / 厂商三道闸门；成功回写票据、失败不回写；
成败都审计）、`VerifyTicketTests`（target-host 命中/不一致、link 包读 Current 列、
读不到设备不算通过）、`FrontendPostApplyTests`（模板与接线 ratchet）。
界面 `test/2026-11-09-trap-post-apply/render.mjs` 三场景 **31 条**（真 Vue 挂载：
安全名预填 u2 / 只读入口下勾选后可点 / 核对+保存全链路）；
真库只读端到端 `backend_e2e.py` **12 条**（.22 的 `snmp_user == u2`、候选含 u2、
两个端点注册与闸门各一条）。
全程未连设备、未下发命令、未写生产库。

**边界**：`trap_users` 是**离线备份**里的候选，备份之后新建的 usm-user 不会出现；
人员以台账/现场为准手填，dry-run 仍会拒绝不存在的用户。
`save` 写的是**启动配置**，撤销仍需手工下发撤销命令；它不改变运行配置，
也不替代「不保存重启」这条回滚路径。

**过渡窗口**：前端读磁盘即时生效、后端要重启。旧进程上 `:verify` / `:save` 会回
`404/405`（FastAPI 的 `{"detail":"Not Found"}`）。界面把这两种状态码翻成
「服务端还没加载这个端点，请重启 netpulse-api」，不把英文丢给人；保存那一句还会
补「运行配置已下发，不受影响」，避免误以为下发失败。

### 30.17 读回门禁的假否定：固件白名单豁免必须贯穿读回，失败措辞必须与包一致（2026-11-10）

**事故**：`241.21`（S2700 / `V100R006C05`，**不在** `snmp-link-trap` 白名单）
走例外通道（`risk_confirmed`）下发，界面报「命令回显正常但读回三项不一致」。
取证（`test/2026-11-10-trap-readback-24121/`）表明**设备其实写成功了**：
running config 里 `notify-view HWview` 已追加、`display snmp-agent trap all` 的
IFNET 12 条 `Current` 全 `on`；票却是 `failed / readback_mismatch`，而
`detail.readback.reason` 装的是 `firmware_not_tested`——**一次三项比对都没发生过**。

**根因两个，互相独立**：

1. **写前豁免、读回不豁免。** `LinkTrapPack.readback_ok()` 重跑 `plan()` 时没带
   `skip_firmware_gate`，于是白名单外的固件「写得进、永远判不过」。
   例外通道的存在意义就是「白名单外也允许写」，豁免是**票据级**决定，
   必须贯穿「dry-run → 写前重算 → 读回」三处，不能只在某一步生效。
2. **所有读回失败折成同一个码。** `readback_mismatch` 的中文是 pack 1
   （target-host 地址/版本/级别）的说法；pack 2 的判据是「还有没有剩余动作」，
   而「读回为空/过短/前置不通过」属于**没判出结论**。三种情形共用一句话，
   人只会去查一个不存在的不一致。

**修法**：

- 两个包的 `readback_ok(..., skip_firmware_gate=False)` 同签名；`_apply_one`
  把写前那次豁免（`gate_override`）原样带进读回。pack 1 收同签名但**不参与**
  （它的读回只比对 target-host 三项，不重跑前置，白名单本来就不在判据里）。
- 新码 `readback_blocked`：只有**真的比对过**（pack 1 的 `fields_mismatch`、
  pack 2 的剩余动作）才叫 `readback_mismatch`。`readback_blocked` 的中文里
  带上**判定码**（`（读回判定码：firmware_not_tested）`），人不必翻 detail。
- 豁免**不是放行**：写后还有剩余动作照旧 `failed`（`test_pack2_still_fails_…`）。
- 前端 `noop` 也给「保存启动配置（save）」，且**入口放在预演页**：这台预演就是
  `noop`，`request_apply` 会以 `nothing_to_apply` 拒绝（没有 `planned` 项），
  结果页永远不会出现——只把按钮挂在结果页，等于没有入口。`noop` 只说明**这一次**
  没写，不代表运行配置已落 flash；`save` 不改运行配置，放在预演页不会「顺手改设备」。
- 该固件写路径首次实跑同时给了一条字典事实：这代固件 feature 级 enable
  **展开成 12 条 `trap-name` 行**，不是单行；读回只能看 `trap all` 的 `Current` 列
  （已回写 `firmware_profiles.json` 的 `V100R006C05.notes`）。

**时间线里还有一条独立的现场教训**：`00:05` 的 dry-run 说「已就绪」（noop），
`00:14` 又说缺件——因为设备在 `00:05`～`00:14` 之间**重启过**（探针读到 uptime
16 分钟），而下发默认不 `save`，重启即回启动配置。**「noop 之后又缺件」不一定是
读错，先看设备是否重启过**；也因此这台必须补一次显式 `save`（§30.16 的真实用例）。

**回归**：`test_trap_readback_gate.py` 10 条（豁免贯穿读回 / 读回码映射 /
白名单外固件端到端判 `applied`）；`test_config_push.py` 把原来那条
「读回为空 = mismatch」拆成「地址不同 = mismatch」+「读回为空 = blocked」；
`test/2026-11-09-trap-post-apply/render.mjs` 增场景 ④（noop → 预演页保存全链路），共 40 条。
全程未再下发、未写生产库。

### 30.18 「无需下发」不等于「trap 送得到」：送达判定独立成项，例外通道对 pack 1 开入口（2026-11-10）

**现场问题**：`241.21` 上上一轮修好读回门禁之后，trap 抽屉的「只读预演」显示
**无需下发**。用户登录交换机核对配置，**找不到 192.127.32.11 配在哪**。

**取证**（只读，`test/2026-11-10-trap-delivery-24121/`）：该机 running config 的
`snmp-agent` 段共 6 类行——`local-engineid` / `sys-info version v3` /
`group v3 nms01 privacy read-view HWview notify-view HWview` / `mib-view included
HWview iso` / `usm-user v3 u2 …` / 12 条 `trap enable feature-name IFNET trap-name`。
**一条 `snmp-agent target-host` 都没有**，`display snmp-agent target-host` 输出为空。
⇒ notify-view / 全局开关 / IFNET 三块齐了，但**没有接收端**，trap 一条也发不出去。

**两份读数都没错，错的是没人回答「送不送得到」**：

- `snmp-link-trap` 的判据里**本来就没有** target-host（那是 pack 1 的职责，
  §30.13 明确它不需要地址），所以「三块前置就绪 ⇒ `noop`」是正确的；
- `:verify` 的三项 blocking 也都不涉及 target-host，于是**「核对通过」**同样不假；
- 但人从这两处只能读到「已经没问题了」，而事实是「配置再对也不会送到」。

这与 §30.15 的教训同型：**同一件事两套判据、两个页面各说一半，就必然自相矛盾**。
这次不是判据打架，而是**判据沉默**——缺的那一句必须显式说出来。

**修法（判据不动，只补「送达」这一维）**：

- 新增 `config_pack.trap_delivery_state(config_text, receive_address=None)`，
  四态、**不猜**：`ok` / `no_target_host` / `points_elsewhere` /
  `receive_unknown`（产品侧没配接收地址 ⇒ 无从比对，不当成通）。
  接收地址沿用 §30.14 的网页设置（懒加载 `app_settings.receive_address()`）。
- `LinkTrapPack.plan()` 把 `delivery` 放进 `detail`，**不参与** `planned/noop`
  判定；`config_push.dry_run()` / `verify_ticket()` 在每台上带 `warnings`（列表，
  可为空）。**警告不是阻断**：本包补不了 target-host，把送达变成阻断，只会让人
  连前置都补不上（顺序仍是「先 pack 2 后 pack 1」）。pack 1 自己就有 blocking
  的 `target_host` 核对项，不重复说。
- 前端：预演页与结果页各一条 warning 条（「本包不管 target-host」+ 点名下一条路），
  复核里逐台加一个「送达」tag。`noop` 那句改成「本包负责的项都已就绪（只代表
  本包，不代表 trap 已经能送到本机）」，且**只在真有 `noop` 时**出现——全被拒时
  `planned` 也是 0，但那时说「都已就绪」是谎话。
- **例外通道对 pack 1 开入口**：此前 `risk_confirmed` 只发给 `snmp-link-trap`，
  于是「缺 target-host + 固件不在白名单」在界面上**无路可走**（这台就是）。
  现在：预演被判 `firmware_not_tested` 后，页面出现「确认风险，按例外通道重跑预演」，
  重跑时带 `risk_confirmed:true`。**后端闸门一道没动**——票据级确认、指纹、
  写前重算、读回、审计都还在；这个拒绝仍被明写为「正确拒绝，不是故障」。
  不给默认勾选、不做一键直发，只在**真的被拒之后**才出现。

**结论口径**（写在这里防止再退回去）：
`snmp-link-trap` 的 `noop` = 「本包没有可写的命令」；
`trap 具备` = `target-host` 指向 NetPulse + notify-view 覆盖 + 全局开关未 disable
（§30.15，能力页口径）。**两者永远不会是同一件事**，界面上必须并排出现。

**回归**：`test_trap_delivery.py` 13 条（四态 / 警告不改状态 / pack 1 不重复 /
白名单外 pack 1 的例外通道）；`test_trap_post_apply.py` +3 条模板 ratchet；
`test/2026-11-09-trap-post-apply/render.mjs` 增场景 ⑤（无需下发但送不到）与
⑥（例外通道入口），共 53 条。全程只读探测，未下发、未写生产库。

**首次现场闭环（同日 09:26，用户拍板走例外通道）**：dry-run 带 `risk_confirmed:true`
→ `planned`，命令 `snmp-agent target-host trap address udp-domain 192.127.32.11
params securityname u2 v3 privacy` → apply 后票 `applied`，
`display snmp-agent target-host` 读回 blocks 三项一致
（`ip-address 192.127.32.11` / `security name u2` / `version v3` / `level Privacy` /
`port 162` / `type trap`），`before_sha 0db3bb0b → after_sha 79df24cd`。
复跑探针：`delivery.state = ok`、`target-host 条目 = ['192.127.32.11']`。
⇒ `V100R006C05` 的 **pack-1 正向形态可用**（已回写字典 `notes`）；
**撤销形态仍未实测**，白名单不放行。启动配置的 `save` 由用户在页面上执行——
这台已因未 save 丢过一次配置，`startup_saved` 只看设备回显。

### 30.19 `save` 的成功形态不止 `successfully`：答完 `Y` 必须继续读通道（2026-11-10）

**事故**：`241.21` 在页面上点「保存启动配置（save）」，界面报失败，回显只到
`Are you sure to continue?[Y/N]`——看起来像「卡在等 Y」。**设备其实存进去了**：
`display saved-configuration | include snmp-agent` 里 target-host 已在位。

**真实回显序列**（`verify_save.py` 实测，审计 #94365 `elapsed_sec=14.964`）：

```
save
The current configuration will be written to the device.
Are you sure to continue?[Y/N]     ← 旧代码的 text 到此为止
Y                                  ← 答 Y，`send_command_timing` 只回一个 "Y"
Now saving the current configuration to the slot 0 .   ← 在**下一段**输出里
```

**两个根因**：

1. **成功字样在答 `Y` 之后的下一段输出里**。旧实现一次 `send_command_timing("Y")`
   就判定，拿到的只有一个 `Y` ⇒ 永远读不到成功。
2. **这代固件保存成功不说 `successfully`**，只说 `Now saving the current
   configuration to the slot 0 .`（`0` 与 `.` 之间还有一个空格）。判定表里只有
   `successfully`/`success`，形态不在表里。

这与 §30.17 的读回假否定同型：**判据只认了一种措辞，另一种措辞就被当成失败**。

**修法**（`DeviceSession.save_startup`）：

- 答完 `Y` 进 `_drain_save_output()` 继续读通道：最多 5 秒 / 连续 10 次空读才停，
  出现成功或失败字样立即停。窗口不能太短——实测保存本身要 2 秒左右（0.9 秒不够）。
- 成功形态表加 `now saving the current configuration`、`saved the configuration`、
  `configuration is saved`。
- **回显既无成功也无失败**时，用「`display saved-configuration` 与 running config
  的 `snmp-agent` 段是否一致」复核（`_saved_matches_running`）。结论带 `basis`：
  `echo` = 回显确认；`saved_config` = 配置复核。界面按 `basis` 分开说——
  **两种证据强度不许被拉平**。
- **明确失败不许被复核翻案**：回显里有 `Error:` / `failed` 就直接 `cli_error`，
  不再去读配置。否则「本来就是一致的」会把真失败说成成功。
- 新原因码 `save_unconfirmed`：两边都不成立才用它，中文里写清「再点一次 / 人工核对」。

**教训（写在这里防止再犯）**：`save` 这类交互式命令的判据必须建立在
**「设备最终态」**上，而不是「一次读到的回显」。回显会被截断、会分多段、
措辞会按代际变；而「启动配置与运行配置是否一致」是设备态的事实。

### 30.20 固件白名单的粒度是「固件串」，不是「台」；入册要正反都干净（2026-11-10）

**问题**：用户问「对 241.21 做完两个实验后，相同固件的交换机都算白名单了吗」。

**粒度**：`preconditions()` 只做 `facts.firmware not in self.tested_firmwares`，
键是 `switches.firmware_version` 的**精确串**。所以一条串入册 =
**该串下所有在册设备一起放行**：`V100R006C05` 是 3 台
（319 `241.21`、820 `241.22`、822 `241.25`，含两种型号 `S2700-18TP-EI-AC` /
`S2700-9TP-SI-AC`）。这是机制的一部分（`SHUTDOWN_TESTED_FIRMWARES` 9 条覆盖 71 台，
靠的就是它），不是漏洞；代价是**一次实测结论会扩到同串的其它台**。

项目里有**三套互不通用的白名单**，键同为固件串：

| 常量 | 管什么 | 条目 | 覆盖 |
|---|---|---|---|
| `checks.SHUTDOWN_TESTED_FIRMWARES` | 准入 `shutdown` | 9 | 71/77 |
| `config_pack.TRAP_TESTED_FIRMWARES` | pack-1 `trap-target` | 1 → **3** | 1/77 → **5/77**（§30.21、§15.9.3 入册） |
| `config_pack.LINK_TRAP_TESTED_FIRMWARES` | pack-2 `snmp-link-trap` | 3 | 27/77 |

同一固件在三套清单里的结论可以不同，因为三套测的是不同命令族的「下发 → 读回 → 撤销」。
`V100R006C05` 现已进入三套清单；`V200R010C00SPC600` 也同时具备 pack-1 与 pack-2 证据
（2026-11-29 补测，§15.9.3），但这**不代表两个包可以合并**，各自的前置、撤销与读回门禁照旧。
`firmware_profiles` 的 `evidence_level` / `verified_writes` 是**档案不是闸门**
（13 种全是 `live_probe`，未完成目标命令闭环的固件照样进不了 trap 白名单）。

**本次入册实验（241.21 / `V100R006C05`）**：

- **实验② 通过**：`Ethernet0/0/1`（ifIndex 5、oper=up、无 MAC）上
  `shutdown` → 读回 `*down` → `undo shutdown` → 读回 `up`，
  `trap_events` 收到 #59 `link_down` / #60 `link_up`，均 `accepted`、`security_name=u2`。
  「真机发出 + 本机收到」这一段成立。
- **实验① 失败**：六种 undo 形态全被拒——整条反向 / 去 `v3 privacy` / 去 `v3` /
  只到 `udp-domain <IP>` / 去 `trap` 都回 `Error: Wrong parameter`；
  `undo snmp-agent target-host`（不带参数）回 `Error: Incomplete command`。
  六次前后 running config 哈希不变（`79df24cd…`）：**拒绝是干净的，但撤销没做成**。
  `Incomplete command` 说明设备**有**这个命令节点，只是还需要别的东西。

**结论**：`V100R006C05` **不进** `TRAP_TESTED_FIRMWARES`，3 台继续走
`risk_confirmed` 例外通道。这不是「等补证据就能进」——**撤销做不到就永远进不了**，
与 pack-2 的 feature 撤销（§21.6.10 两代否证）同一条纪律。

还要记一笔：本档案 `command_drafts.undo_target_host` 写的正是被判否证的形态之一
（只到 `params securityname <USER>`）。**草案不是实测**，`drafts()` 恒
`executable=False` 就是为了这个；已在该固件 `notes` 里标明「别再照它下发」。

**若要继续**（两条，都需人工）：① 现场工程师在 console 上敲
`undo snmp-agent target-host ?`（**人**用 `?` 允许，程序禁用），把提示贴回来；
② 查该固件版本的官方命令参考后再实测一次。**不许再靠猜第七种形态**。

**顺带发现的缺陷（记为待办）**：这两条 trap 的 `port_name` 是 null（`port_ifindex=5`
有值）。`port_name` 取自 varbind 的 `ifDescr`，这代固件不发。产品已有
`switch_ports(switch_id, port_ifindex)`，可按 ifIndex 反查补名——那是读采集入库的
事实，不是猜。改 `Snapshot` 需重启 `netpulse-trap-listener`。

> **§30.20 末段「`V100R006C05` 不进白名单」的结论已被 §30.21 推翻**（同日 10:2x 找到撤销语法）。
> 上面保留原文作为过程记录：错的不是纪律（「撤销做不到就永远进不了」），而是我们当时
> 不知道那个语法长什么样。

### 30.21 撤销骨架 ≠ 正向骨架：`undo snmp-agent target-host <IP> securityname <USER>`（2026-11-10）

**问题**：用户在现场 console 上人工敲了 `undo snmp-agent target-host ?`，回显是

```
  x.x.x.x  IP address or target host
```

一句话就把 §30.20 的死结解开了：**这个命令节点直接吃 IP**，IP 前面不该有任何关键字。

**为什么六试全错**：我们一直在照正向命令的骨架拼撤销——

```
正向：snmp-agent target-host trap address udp-domain <IP> params securityname <U> v3 privacy
误拼：undo snmp-agent target-host trap address udp-domain <IP> params securityname <U> …
                              ^^^^ 错在这里：`trap` 该消失，位置该换成 IP
```

`^` 一直钉在**同一列**，那一列换算下来正是 `trap` 所在的 token——所以「六种写法都
`Wrong parameter`」不是六个参数写错，而是**位置错**：把一个关键字放进了本该放 IP 的槽位。
教训：**同一条命令的 `undo` 形态可以完全不长成正向的形状**，正向写对了不代表
撤销能照抄；一旦 `^` 固定在同一个 token，就该怀疑槽位而不是参数。

**怎么在零写入的前提下问出语法**（两条，都要求「不留任何改动」）：

1. **语法探针：故意写错的尾巴**。`undo … <IP> zzz` / `<IP> params zzz` / `<IP> trap zzz`
   全部回 `Unrecognized command`，`^` 都在 IP 之后那个位置 ⇒ IP 是合法的，后面那些关键字
   都不合法。依据是 VRP 对**解析失败**的命令整条不生效（§30.20 六次实测：拒绝前后
   running 哈希一字不差）。
2. **`?` 只在「不写回车」时用**。`help_probe_can_execute`（`snmp-agent trap enable
   feature-name ifnet ?` 被当成回车真下发）的危险点是**回车**，不是 `?` 本身。
   做法：`write_channel("… ?")` 不写 `\r` → 读帮助 → `Ctrl-U` 清行 → 再回车；
   且前缀本身是**不完整命令**（`undo … <IP>` 回 `Incomplete command`），
   即便误回车也只是再报一次 Incomplete。前后各一条新登录比哈希：
   `probe_undo_help.py` 实测 `unchanged: true`。
   ⇒ 对**可 `<cr>` 的命令**仍然绝对禁止，这条纪律不放宽。

**结论（真机实测，`test/2026-11-10-trap-whitelist-24121/`）**：

```
undo snmp-agent target-host 192.127.32.11 securityname u2
```

| 步骤 | 事实 |
|---|---|
| 撤销 | 回显**空**（这代固件 undo 成功不打印任何字样） |
| 新登录取证 | target-host 段消失、`display snmp-agent target-host` 为空、`79df24cd…` → `0db3bb0b…` |
| 加回 | 正向命令（§30.20 实验）仍被接受 |
| 基线 | `79df24cd…`，**逐字节回基线** |

两个必须写进产品的推论：

1. **撤销成功没有任何回显** ⇒ 「回显为空」既可能是成功也可能是没发出去，**只能按读回判**；
   任何「看回显判撤销成功」的写法都是错的（与 §30.16 `save` 的「不把命令发出去当成功」
   是同一条纪律的两面）。
2. **撤销粒度是「IP + security name」**，不带版本 ⇒ 本包只下发 `v3 privacy`，按用户名撤销
   是精确的；将来若允许 v2c，撤销仍能命中，但「只删这一条」这件事要靠 IP + 用户名共同定位。

**入册（2026-11-10 10:3x 拍板）**：`V100R006C05` 加入 `TRAP_TESTED_FIRMWARES`。
三段证据齐：下发（09:26 票 `applied`）→ 读回（三项一致 + `trap all` 12 条 Current=on）
→ 撤销/恢复（本节，逐字节回基线），外加真机 trap 收条 #59/#60 `accepted`。
覆盖从 1/77 变 **4/77**（`.27` 加 319/820/822）。同串另两台（820/822）一起放行，
这是粒度机制（§30.20）在起作用，不是漏；下发仍逐台读 running config 现算，
方言不一致就当场失败，不会写坏。

**另一条要记住的操作教训**：`probe_undo_ip.py --apply` 本轮读数**自相矛盾**——
undo 回 `Incomplete command`（被拒）却读成「已删除」，加回去与救援都回空串，
最后重读又是基线。独立复核（`verify_state.py`）：设备 uptime 2h25m 没重启、
running 哈希仍是基线、target-host 在位 ⇒ 中间读数不可信。
**判「改动生效没有」必须一步一条命令、每步换一条新登录读回**，别在同一条会话上
边下发边判（长输出 + 连续下发会让缓冲区错位）。差点因此得出「撤销不生效」或
「撤销生效但读错」两个相反的错误结论。

### 30.22 trap 事件的端口名：设备优先，缺了按台账补空（2026-11-10）

**现象**：241.21（`V100R006C05`）的链路 trap **确实收到了**——
`trap_events` #59 `link_down` / #60 `link_up`，均 `accepted`、`security_name=u2`、
`port_ifindex=5`——但 `port_name` 是 `null`，界面上只能显示「端口 —（5）」。
用户问的就是这一条。

**根因**：`port_name` 取自 varbind 的 `ifDescr`，**这代固件不发这个 varbind**。
不是解析漏了，是设备没给。设备给出来的只有 ifIndex。

**修法**：按 `(switch_id, port_ifindex)` 到 `switch_ports` 反查补空。
`switch_ports` 是每轮采集刷新的真实端口名（`Ethernet0/0/1` 这种全库同一口径），
所以这是**读已入库的事实**，不是猜，也不需要为它再连一次设备。

落到三处：

| 位置 | 改动 |
|---|---|
| `trap_listener.Snapshot` | 新增 `name_by_port` + `port_name(switch_id, ifindex)` |
| `trap_listener.load_snapshot` | 与 `role_by_port` **同一趟**读出来（分两趟会多一次全表扫，还有「读到角色没读到名字」的空窗） |
| `trap_events.build_row` | 新增 `port_name_fallback`，`if_descr` 为空时用它；仍**不碰库**，所以这条路径照旧能用假对象全测 |

**三条纪律（都写在代码注释里，别改写）**：

1. **设备优先**：设备给了 `ifDescr` 就不许被台账覆盖。设备说的是事实，台账是采集快照。
2. **补名不参与任何判定**：去抖、抑制、准入只看 `ifIndex`。台账里 ifIndex 被设备重编号时
   会短暂过期，拿它当判据等于把过期数据变成结论。
3. **历史 `null` 不回填**：`UPDATE trap_events SET port_name=…` 是伪造审计证据。
   修的是「以后写进去的行」，不是「以前的行看起来好看」。判验收只认新 id。

**为什么不做成 `port_name_source` 列**：那要给达梦加列（迁移 + 部署顺序），
而代码一旦写这一列，**迁移没跑就会让整批事件写失败**——为一个「显示用」的字段
去冒「接收链路写不进去」的风险，不值。真需要溯源时用 `ifIndex` 对台账即可。

**验收**：`test/2026-11-10-trap-port-name/verify_port_name.py` 只读库，
打印台账映射 + 最近事件的「有没有名字 / 与台账一致不一致」，`--since-id` 只看新行。
代码侧的库内核实已过：真库快照 2485 个端口全部带名字，`(319, 5) → Ethernet0/0/1`。
**`Snapshot` 在 listener 进程内存里 ⇒ 必须重启 `netpulse-trap-listener` 才生效**，
重启后再产生一条真实链路事件即可看到 `port_name` 有值。

**真机端到端验收（2026-11-10 11:31，listener 重启后）**：对 319 的 `Ethernet0/0/1`
（ifIndex=5，`up/up`，管理 IP 在 `Vlanif241` 不在该口）做一次
`shutdown → undo shutdown`，中断窗口约 15 秒，全程不 `save`。结果：

| 事件 | ifIndex | `port_name` | 与台账一致 |
|---|---|---|---|
| #62 `link_down` | 5 | `Ethernet0/0/1` | ✅ |
| #63 `link_up` | 5 | `Ethernet0/0/1` | ✅ |

`verify_port_name.py 319 --since-id 61` 独立复核：`filled=2 / matches_ledger=2`；
对照修复前 #59/#60 是 `filled=0`。running 哈希 `79df24cd9c974dc7` → `53842d8860934f18`
（down 时）→ **`79df24cd9c974dc7`（逐字节回基线）**，口回 `up/up`，未 `save`
⇒ 启动配置从未被写过。脚本 `trig_link_event.py`（每步换新登录读回 + `finally` 无条件
`ensure_up`，异常路径也不会把口留在 down）。

### 30.23 `ignored_type` 的第二个维度：按 OID 记明细（2026-11-10）

**老待办**：`ignored_type` 只有总数（外加 §3.3 补的「按源 IP 分桶」），
答不出**是哪一类事件**被挡的。2026-11-10 在 241.21 上做链路实验，
每次都稳定产生 **2 条 `ignored_type` 伴生**——只知道「319 发了 2 条」，
不知道是 MSTP 转发通知还是别的。而这两者处置完全相反：前者该考虑进白名单，
后者该继续忽略。**OID 是唯一能定位到「那一类」的键。**

**为什么不能靠 `trap_events` 反查**：`ignored_type` 按设计**不落库、不进 recent**
（否则一次 VTY 登录就能把现场事件刷掉）。所以这条信息一旦不在这里记，就永久丢了。

**实现**（`trap_stats.py`）：

| 项 | 内容 |
|---|---|
| 内存 | `_ignored_by_oid: {oid: {"count": n, "sources": {ip: n}}}` |
| Redis | `netpulse:trap:ignored_by_oid`，**单独一个键**（不动 `mget` 的位置约定） |
| 入口 | `TrapCounters.record(..., trap_oid=…)`，**只对 `ignored_type` 生效** |
| 出口 | `snapshot()["ignored_by_oid"]` → `read_published()["ignored_by_oid"]` |
| 界面 | trap 页「非链路已忽略 N」变成悬停可看明细 |

**四条判据（每条都有单测钉住）**：

1. **一个键同时回答三件事**：哪一类（OID）、共几条、分别由谁发。
   与「按源 IP」并存**不互替**——排查时常要先知道一边才问得对另一边。
2. **必须有上限**（`IGNORED_OID_LIMIT = 64`）。OID 空间是开放的（也就可以被刷），
   无上限分桶会让内存与 Redis 值随畸形流量无限长。超限并入 `__other__`，
   **一条计数都不丢**，且溢出桶自己也可见、也记来源——「悄悄丢掉超限的 OID」
   会让「只有这几类」变成一句不知道漏了什么的话（同 `queue_limit` 那条纪律）。
3. **缺 `snmpTrapOID.0` 是独立一类**，不并进溢出桶：它意味着「设备发了非标准通知」，
   与「发了某个已知但被忽略的 OID」处置不同（同 §3.2 的三桶拆分）。
4. **三态不许同形**：`null` = 旧进程没上报、`{}` = 上报了但一条都没忽略、
   有内容 = 明细。界面上三句话分开写，旧进程那句还要点明「需重启
   `netpulse-trap-listener`」，否则「没数据」会被读成「没有事件」。

**不做的事**：不写死「OID → 中文名」的映射。项目里没有权威的华为通知 OID 表，
编一个名字比显示 OID 更糟——界面上直接给 OID，并说明「要查名字去该台设备
`display snmp-agent trap all` 对照 Trap-Name 列」。**不猜**。

**验收**：后端全量 1543 OK / 14 skip（新增 13 条）；jsdom 16 项
（有明细 / 旧进程未上报 / 上报了但为空 三种形态各一组断言）。

### 30.24 被忽略的那条不是噪音：把「设备实体故障」收进事件表（2026-11-10）

**怎么发现的**：§30.23 给 `ignored_type` 加了「按 OID 记明细」之后，241.21 上立刻
显出两个 OID。按项目纪律**不猜名字**，改用设备自己的 `display trapbuffer`
（只读 `display` 命令，读前后 running 哈希一字不差）对照，一次拿到权威答案：

| OID | 设备侧原文 | 频率 | 性质 |
|---|---|---|---|
| `1.3.6.1.4.1.2011.5.25.191.3.1` | `DS/4/DATASYNC_CFGCHANGE:OID … configurations have been changed` | 每次下发/撤销各 1 条 | **我们自己改配置的回声**，忽略正确 |
| `1.3.6.1.4.1.2011.5.25.129.2.1.9` | `SRM/3/RXPOWER_EXCEEDMINOR:OID … Optical module exception, RX power too low`，`EntPhysicalName=GigabitEthernet0/0/2`，当前 **-25.04dBm**（阈值 -19.01dBm） | **每 10 分钟一条**，08:08 起连续 15 条 | **真实硬件告警**，被整条丢掉 |

产品侧当时 `grep -i "光功率\|optical\|rx_power"` 零命中：这个口劣化了一整天，
系统里没有任何痕迹。**不是漏解析，是压根没这一类**——`should_persist()` 只认白名单，
白名单只有 linkUp/linkDown。

**两个认知必须写下来**：

1. **同一个 OID 承载多种告警**。`129.2.1.9` 在 MIB 里是通用的 `hwEntityInvalid`
   （`HUAWEI-BASE-TRAP-MIB` 的 `hwEntityTrap 9`），是光功率、温度、电源还是别的，
   由 varbind 的 `hwBaseTrapProbableCause` / `hwBaseTrapReasonDescr` 决定。
   ⇒ **「OID → 中文名」的表本身是错的**，界面上必须显示设备原文原因，
   否则「129.2.1.9 被忽略 15 次」永远说不出是什么坏了。这条同时印证 §30.23
   「不写死 OID→中文名」不是保守，是正确。
2. **设备自己的 trap 缓冲是最省事的取证口**。`display trapbuffer` 按时间顺序记下
   它发出的每一条通知，带 OID 与全部 varbind。想知道「我们丢的是什么」，比抓包、
   比翻 MIB 都快，而且零写入。

**改动（四层，都按「不新增列、不新增结局」的约束做）**：

| 层 | 改动 |
|---|---|
| `trap_throttle` | 白名单加 `HW_ENTITY_INVALID` → `entity_fault`、`HW_ENTITY_RESUME` → `entity_resume`；`FAULT_DEDUPE_SEC = 1800` |
| `trap_throttle.decide` | 故障类**排在自激之前**，走自己的去重窗口，**不套用** uplink / 刚采过 / 10 秒去抖 |
| `trap_listener.normalize` | 新增 `entPhysicalName` / `hwBaseTrapReasonDescr` / `hwBaseTrapProbableCause` 三列（链路报文里没有 ⇒ 保持 `None`，**不猜**） |
| `trap_events` | `event_type` 认这两个类型；`port_name` 优先 `ifDescr` → `entPhysicalName` → 台账；`reason` 用设备原文 + `probable_cause` |

**为什么不新增列、也不新增结局**：`trap_events` 的列够用（`event_type` 是字符串，
`port_name` 就是实体名，`reason` 存原文）；`suppressed_debounce` 这个结局拿来表达
「同类告警被合并」语义正好。**加一列就要跑达梦迁移**，而这个功能的价值远小于
「迁移没跑 ⇒ 整批事件写不进去」的风险（与 §30.22 不做 `port_name_source` 同一个理由）。

**故障为什么排在自激之前**：自激防护的初衷是「别让自己下的命令触发重新采集」，
而故障事件**不驱动采集**；反过来，把「我们操作期间设备真发的硬件告警」当自激丢掉，
是拿规则盖住事实。这条顺序有专门的反向用例（`test_fault_is_not_suppressed_by_self_loop_lock`）。

**去重窗口 30 分钟的依据**：设备对同一条告警每 10 分钟重发一次（实测 08:08→10:27
共 15 条同因）。按「抑制也落行」的规矩写，一天就是一个实体 **144 行内容完全相同**
的记录。所以：**计数留、行不留**——
`should_persist()` 对「`suppressed_debounce` 且故障类」返回 False，这是除
`ignored_type` 之外**唯一**一处不落行的例外，有反向用例守着（链路事件的抑制照旧落行）。
「它还在报」由 30 分钟后的下一行 `accepted` 表达。

**`entity_resume` 的证据等级**：只有 MIB 定义（`hwEntityTrap 10` = `hwEntityResume`），
**现场尚未观测到**（15 次 RX 告警没有一次 resume 回声）。仍然收下——不收的话
「故障永不恢复」，界面上会一直挂着一条其实已经好了的告警。首次真机观测到即升级为「已实测」。

**验收**：

- 后端全量 **1565 OK / 14 skip**（新增 22 条：判定层 9、事件层 6、监听器 7）；
- jsdom **13/13**：`设备告警` 有独立标签与 danger 配色、不落进「其他」、
  原因列是设备原文（含 `probable_cause`）、页面写明「30 分钟内只记一行」；
- 只读验收脚本 `test/2026-11-10-trap-entity-fault/verify_entity_fault.py`：
  改前能看到 `129.2.1.9` 仍在「按 OID 忽略」里（即新代码未生效），
  重启后应变成事件表里的 `entity_fault` 行。

**重启后的真机验收（14:29:09 重启，14:48 收口，全部通过）**：

重启日志 `USM 注册：{'local': 2, 'device': 77}；失败：0`、`监听 UDP/4162`——
多读三列 varbind 没有影响解码。验收分三步，**顺序不能换**：

1. **先证告警源还在**（`check_rx.py`，只发一条 `display transceiver … verbose`，
   前后 running 哈希 `79df24cd9c974dc7` 不变）：`RX Power = -25.16 dBm` <
   阈值 `-19.01 dBm`。**这一步不能省**：若收光已恢复，设备就不再发，
   「事件表没有新行」是**正常**现象，会被误读成功能失效。
2. **等设备自己发的第一条**（14:37:56，`#67`）：`event_type=entity_fault`、
   `port_name=GigabitEthernet0/0/2`、`outcome=accepted`、`switch_id=319`，
   `reason` 是设备原文并带 `probable_cause=67697`。
3. **等第二条重发**（约 14:47）：`packets_seen 1→2`、`suppressed_debounce 0→1`、
   **事件行 +0** ⇒ 30 分钟去重按设计工作。

最终快照：`packets_seen=2 / decoded_ok=2 / accepted=1 / ignored_type=0 /
suppressed_debounce=1`，`ignored_by_oid = {}`。

**改前改后是同一条报文，去处不同**——改前 `ignored_type +1`、`ignored_by_oid`
里挂着 `129.2.1.9`、事件表零痕迹；改后 `accepted +1`、忽略为零、事件表有一行
带设备原文的告警。这是本次改动唯一有力的证据形式。

**`entity_resume` 仍未实测**：这台设备光功率一直没恢复，没有 resume 回声，
证据等级维持「只有 MIB 定义」，首次真机观测到再升级。

**取证踩坑（值得记住）**：`display trapbuffer` 这次只回 81 行、最新记录停在
12:57，而库里 13:49 / 14:28 明确有事件进来 ⇒ **它的输出会分页截断**，
不能拿「最新时间戳」判断「设备还发不发」。判断告警源是否还在只能直接读光功率；
trapbuffer 的用途是事后拿「OID → 设备原文名」，不是心跳。

### 30.25 「固件一样」不是充分条件：pack-1 还要看 group 行（2026-11-10）

**现场问题**：241.22 与 241.21 固件串完全相同（`V100R006C05`），在能力自检页点
trap 下发预演，241.21 能过、241.22 被拒。

**答案**：pack-1（`trap-target`）的前置里有一条**与固件无关**的硬要求——
设备上的 group 行必须**已经**有 `notify-view`。两台实时读数：

| | 241.21（#319） | 241.22（#820） |
|---|---|---|
| 固件 | `V100R006C05` | `V100R006C05`（一样） |
| group 行 | `…read-view HWview **notify-view HWview**` | `…read-view HWview`（缺） |
| target-host | `192.127.32.11` | 无 |
| pack-1 判定 | `ok`，`noop=target_present` | **`refused/missing_notify_view`** |
| pack-2 判定（入册前） | `refused/firmware_not_tested` | 同 |

缺 `notify-view` 时 pack-1 直接拒，措辞已经写在 `guidance()` 里：
「补它是改 group，不是本包的动作」。而**能补 group 的只有 pack-2**，pack-2 当时
不认这代固件 ⇒ 两个包都把门关着，就是用户看到的那一下拒绝。

**根因不是固件，是「前置分属两个包」**。所以判断「这台能不能下发」必须回答两个问题：
① 缺的件归哪个包；② **那个包认不认这条固件串**。只回答①（`push_route` 现有的算法）
会在「该包不认固件」时给出可为空的结论。

**顺带暴露的口径缺陷（未修，待决）**：能力自检页对 #820 显示 `pushable=true`
（摘要「缺 target-host」），点进去却被 `missing_notify_view` 拒——**页面承诺了做不到的动作**。
根因是同一个事实两把尺子：

- 离线 `trap_capability()` 的 `view_covers_trap` 只看 `snmp-agent mib-view` 覆盖不覆盖
  trap OID（`iso` 一挂就过），**不看 group 行有没有 `notify-view`**；
- pack-1 的前置则硬性要求 group 行已有 `notify-view`。

影响面（`survey_notify_view.py`，按最新备份离线算）：77 台里 `pushable` 只有 3 台
（319/820/822，全是 `V100R006C05`），这 3 台全部落在「group 行缺 notify-view」里。
其中 319 已补过（实时 `ok`），**真正会踩的是 820/822**。
修法方向：① 把「group 行有 read-view 但无 notify-view」纳入离线 `missing`；
② 让 `push_route()` 在「必先补的前三项里有落在 `uncovered` 的」时**不预选 pack-1**
（pack-1 要求前三项就绪，否则必然 refused）。两条都改判据，需同步 ratchet 与本节，未动。

**实测与入册（2026-11-10 15:4x，#820）**：pack-2 在这台上会发两条——
group 行加 `notify-view`，以及 `snmp-agent trap enable feature-name IFNET`。
只做前一条（可零残留）：

```
正向  snmp-agent group v3 nms01 privacy  read-view HWview notify-view HWview
      running 哈希 de27ac28… → cd5dafb8…，读回 group 行含 notify-view
撤销  snmp-agent group v3 nms01 privacy  read-view HWview      ← 原样重下发原行，不是 undo
      哈希逐字节回 de27ac28…，未 save、未重启
```

两轮独立跑都成立（`test/2026-11-10-trap-24122-why-refused/run_group_820.json`）⇒
`V100R006C05` 入册 `LINK_TRAP_TESTED_FIRMWARES`。

**IFNET 那条为什么不在 820 上重跑**：它的撤销形态已在两代固件上否证
（`write_hazards.undo_feature_switch_leaves_residue`），按纪律「撤销形态已被否证就别重跑，
只污染干净台」。正向有效性由**同固件串**的 241.21 佐证：它 IFNET 已 on
（`feature_names_off: []`）且真机收到过 link_down/link_up（#62–#65）。
⇒ 本串的 feature 级 enable 仍是「正向已证、撤销不可得」，下发必须带 `risk_confirmed`；
入册**只**免除 `firmware_not_tested`，不免除风险确认（该包 `requires_risk_confirmation`
恒 True，有用例 `test_v100r006c05_is_not_exempt_from_risk_confirmation` 钉着）。

**操作顺序**：820 这条路是 **先 pack-2（补 notify-view）→ 再 pack-1（补 target-host）**。
入册后实测确认：`pack-2 = ok（2 条命令）`、`pack-1 = 仍 missing_notify_view`，
即顺序依赖在判据里本来就成立，页面上别反着点。

**方法论**：判定「为什么被拒」要跑**该包自己的 `plan()`**，不要看 `dry_run()` 的票据——
票据会先写一张 `planned/refused` 记录，而诊断只需要三份原文。`probe_prereq.py`
一次登录读原文、对两个包、对设备上每个 `usm-user` 各跑一遍（拒因经常是「名字不选对」，
只试一个名字会把用户选错读成设备不支持）。

**入册会翻掉「反面样本」（第二次踩到）**：测试里那些用 `V100R006C05` 当
「未测试固件」的用例，在入册当天就会翻——pack-1 入册翻过 `test_trap_readiness`，
pack-2 入册这次翻的是 `test_trap_readback_gate`（`True is not false` +
`KeyError: firmware_gate_override`）。**判据**：反面样本必须选「两个 trap 包都不认、
但确实在册」的串（现用 `V200R008C00SPC500`），并在常量上写死这条规则；
入册后第一件事是跑全量而不是只跑受影响的几个文件。

### 30.26 阶段性体检：把「页面承诺」与「设备判据」重新对齐（2026-11-10）

这一节记的是 2026-11-10 全项目体检中**改变了产品判据**的修复。判据变了就必须写进
规格，不能只留在 `test/` 或 `CHANGELOG.md`。本期全部离线验证：**不连设备、不写真库、
不碰 Redis**，真机侧证据等级一条都没动。

#### ① 「可下发」必须是「点下去不会立刻被拒」

§30.25 末尾留了一个待决口径：能力自检页对 820/822 显示「可下发」，点预演却被
`missing_notify_view` 拒。根因是**两套判据不在同一层**：

| | 读的是什么 | 缺件判据 |
|---|---|---|
| 离线能力页（旧） | `mib-view included <read-view> iso` 覆盖整棵树 | `not view_covers_trap` ⇒ 不缺 |
| pack-1 `prerequisites`（真下发） | **group 行的 `notify-view` 实参数** | 没有 ⇒ `missing_notify_view` refused |

`iso` 覆盖的是「某个 view 能不能装下 trap OID」，答不了「group 行有没有把 notify-view
指过去」。改法：**两个条件都查** —— `notify_view is None or not view_covers_trap`
才算缺件；`view_covers_trap` 仍留在 `detail` 里作展示，**不再单独冒充就绪**。
同一份错误读数还被 `_trap_verify_checks()` 拿去算 pack-2 的 blocking `notify_view`，
判据对齐后它一起修好（原来会「复核通过」但 group 行根本没有 notify-view）。

第二半缺陷在 `push_route()`：**映射是逐项独立的，漏了包之间的顺序依赖**。pack-1 的
前置三件（notify-view / 全局开关 / IFNET 开关）只能由 pack-2 补；当固件只认 pack-1、
这些前置项落进 `uncovered` 时，`order` 里却仍留着 `trap-target`，页面照样给「可下发」。
新判据：**pack-2 不在顺序里、且仍有它负责的前置缺件时，把 `trap-target` 从 `order`
摘到 `uncovered`**——与「先 pack-2 后 pack-1」的操作纪律一致。两包都认的固件
（如 `V100R006C05`）不受影响，仍给出 `["snmp-link-trap", "trap-target"]`。

**测试 fixture 的口径也跟着订正**：`test_r024_pushable_when_target_host_is_the_gap`
原来只给 group 行补了 `notify-view`、却没有任何 `mib-view` 行，按 pack-1 自己的前置
是 `view_not_covering_trap` refused——它钉的其实是虚报，不是就绪。补上
`snmp-agent mib-view included HWview 1.3.6.1` 才是真的「只缺 target-host」。

#### ② 故障去重的「同类」由原因码定义，不由 OID 定义

§30.24 认知 1 已经写下「同一个 OID 承载多种告警，由 `hwBaseTrapProbableCause` /
`hwBaseTrapReasonDescr` 决定」，但 `_fault_key()` 仍只用「来源 + 实体名 + OID」。
于是同一实体先报光功率、再报温度时，第二条被 30 分钟窗口合并成
`suppressed_debounce`；而故障类抑制**不落行**（§30.24 的例外）⇒ 一条真实硬件告警
在系统里毫无痕迹，与 §30.24 要消灭的形状同构。**原因码入键**：优先取设备给的
`probable_cause`（稳定数值码，同码 = 同类故障），取不到才退回设备原文，两者都无
时仍是原来的 OID 级退化。同因每 10 分钟的重发照旧合并，**一天 144 行的结论不变**。

#### ③ OID 与忽略分桶：同一条值只准有一种读法

- `classify_trap()` 会 strip、`trap_stats._bucket_oid()` 会 strip，唯独
  `event_type_of()` 不 strip ⇒ 带空白的 OID 让 `decide()` 判成故障类、落库却是
  `other`，`should_persist()` 于是按 other 分支照旧落行，抑制期刷屏。改在
  `normalize()` **源头** strip 一次，并在 `event_type_of()` 留一层防御，四处同源。
- §30.23 判据 3 要求「缺 `snmpTrapOID.0` 是独立一类，不并进溢出桶」，但
  `_bucket_oid()` 先赋特殊值、再判 64 个桶的上限，OID 刷满之后特殊类被改写成了
  `__other__`。把它定为**保留桶**，溢出判断绕开它；计数仍然一条不丢。

#### ④ 其余修复（不改判据，只补与规格/契约的偏差）

配置模板库的 `enable_link_traps` 对应字典键是 `undo_link_traps`，代码按
`undo_` + item_key 拼接 ⇒ 13 个固件的撤销参考恒为 `None`（`hazard_note` 的
「撤销残留」警示照旧保留）；`_normalize_inputs()` 引用了不存在的 `cp.PACK`；
台账接口不回 `snmp_user`，导致「Trap 下发」抽屉给出「没有登记用户名」的假提示
（能力页入口却带得出来）；一键备份的批次审计写在 `start()` 之前，并发 POST 会
留一条什么都没做的 `config.backup.batch/start`；`_ui_client_id()` 并发首建用
`.one()` 会 500；`TrapListener.run()` 取形参而非实例的 `session_factory`，构造时
注入的启动形态整段不落 `task_runs`；前端三处：空态文案拿进程累计计数冒充筛选
窗口、下发轮询单次失败永久停摆、能力页 `capabilities.*` 裸访问打断整段渲染。

#### ⑤ 本期明确不做（留档，别被当成「已修」）

`:save` 写 flash 仍不走 per-host 锁 / ops 队列，票据 `response_body` 与 apply 之间有
丢更新竞态；会话端点只有「已登录」鉴权、没有按 `User.role` 区分写设备动作；
`parse_target_hosts()` 与 `target_host_entries()` 对不带 `securityname` 的异常行
结论相反。**`_apply_one()` 的 `after_sha` 展示偏差已在 §30.27 ④ 修正**（本版的
「明确不做」只剩写设备路径的并发保护）。下面这几条要么
动写设备路径（要真机验证，且 `CONFIG_PUSH_ENABLED` 当前默认关、端点 409），
要么属产品权限模型拍板项，**不在「离线体检修复」的范围内**。`policies.store_config_text`
是无调用点的死代码，也一并留档：接上时须复用 `store_config_backup` 的语义。
`test/2026-11-09-capability-ifnet/render.mjs` 与
`test/2026-11-09-trap-push-address/render.mjs` 在**改动前的 HEAD 上就已经红**
（各 3 条，用 `git show HEAD:frontend/static/app.js` 对照实跑确认），属过期验收
脚本，不是本次回归，需单独整理。**§30.27 ⑥ 已在回归入口把这四个历史资产显式标
为 SKIP 并写明原因，不再让它们被漏跑或被误读成 FAIL。**

**2026-11-29 收口（其中两个）**：上面两个 `render.mjs` 已按现行口径重写断言并转绿，
从 `HISTORICAL_SKIPS` 与发现集合的排除正则里移除，回到正常验收；回归从
`OK 20 / SKIP 8` 变成 `OK 22 / SKIP 6`。断言改的是文案与按钮名，不是产品行为：

- §30.15 术语统一——dry-run 中文名「走查」→「只读预演」，抽屉入口
  「在此只读走查（不写设备）」→「连设备核对（只读预演）」；接收地址警示拆成
  「本次没有自动预填」短句。
- §30.16 确认闸门——旧断言「readonly 下确认下发被禁用」已被判据推翻：
  readonly 只是「先读一遍」的承诺，不是闸门。改成两点钉子：没勾确认时禁用，
  且界面说清「勾了就会写设备」；勾上确认后按钮解锁。
- 一个 jsdom 陷阱：footer 的「只读预演」按钮必须用全等文本取，`includes` 会先
  命中抽屉里的「连设备核对（只读预演）」，点了等于重开对话框、把风险勾选重置，
  表现为「预演没发请求」而没有任何红条。

**遗留的 6 项 SKIP**：两个 `render.mjs` 已收，剩下四个是环境/样本问题——
`ui-smoke`（要 puppeteer-core + CDP :9222）、`batch-backup-smoke`（要外部会话
token）、`check_stale_probe`/`check_switches_page`/`pp_contract_check`（要联机
会话 token）、`check-docs 当前仓库`（`archive/` 为空，归档判据无样本）。SKIP
仍不算通过。


---

### 30.27 全仓体检：把确定性偏差一次收敛（2026-11-10/11）

**范围与口径**：`backend/netpulse` 全部模块、`frontend/static`、全部 `sql/dm8`、
`scripts/`、V7 / CHANGELOG / RUNBOOK / AGENTS 与测试套件，分六个区只读审查后逐条
复核证据。**只修「有确定证据、不需要真机、不需要写 /etc、能离线回归」的**；
凡改判据、改下发命令形态、改权限模型、删整块历史代码的，一律不动，列进
《NetPulse 全仓体检与待审核清单 2026-11-10.md》交人工审核。

#### ① 判定与数据正确性

- `run_enforce()` 命中「已有未释放成功记录」时原来保留 `result="failed"`，于是发
  `enforce_failed` 告警并计入失败数。改为 `skipped`，与 `_enforce_with_host_lock`
  同口径，留 `enforce_skipped` 一条痕；`test_enforce_service` 那条「测试名说无事件、
  断言却写 enforce_failed」的用例一并订正。
- `collect_health.DEFAULT_PERIOD_SEC` 原另写 60，而 `stores.configured_period()`
  的回落值是 90。改为直接引用同一常量；`port_panel_service` 等漏传 `period_sec`
  的新调用方不会再按错的周期算停摆阈值。
- `status_rollup.run_maintenance()` 的一个步骤抛 `SQLAlchemyError` 后不回滚，会让
  后续两步、三行 `task_runs` 与父任务的 `commit()` 一起失效。现在只在该类异常时
  回滚，并按原值重放本班前面已成功的记录（不丢审计）；普通 `RuntimeError` 不触发。
- `backup_batch.select_online()` 把 `reach == "paused"` 提到样本年龄之前：人工停采后
  样本必然变旧，先判 `freshness` 会让「paused」这一格恒为 0。
- **`snmp_walk.crossed_mid_walk` 本轮特意没改（此决定已于 §30.28 拍板后撤销）**：
  实现里 `pending_cross` 累加后不复位，
  docstring 说「只记一次」，而 `getbulk_boundary_synthetic.json` 的 `why` 明确写
  「期望 5 而不是 1，这不是 bug，是指标语义的直接后果」。两套口径相反，属产品定义
  问题，先回退了本轮的代码改动，交人工拍板。

#### ② 输入边界与信息泄漏

- `_check_webhook_target()` 原来把 `ipaddress` 解析失败的 host 一律当域名放行；
  `127.1` / `2130706433` / `0x7f000001` / `0177.0.0.1` 会被 libc 解析成回环，
  等于绕过整条内网拒绝规则。现在用 `socket.inet_aton()` 复解析后再判。
  **域名 DNS rebinding 仍是残余风险**，需靠出网防火墙/代理白名单，列待审核。
- `alert_channels.public_view()` / `test_channel()` 不再把异常原文（可能含解密后
  配置片段或密文字节）回显给登录用户，只给错误类型名。
- `auth.idem_key()` 非字符串票据键、`wizard_confirm*` 的 `int("abc")`、
  `topology_layout_io._walk()` 的 `float("abc")`，原来都是 500，现在按契约给 400。
- `app_settings.state()` 文件损坏且 env 也非法时不再吞掉后一个 warning；
  `_timestamp()` 改走 `db.iso()` 这个跨线时间串唯一出口。

#### ③ 下发链路（只动纯逻辑与展示，不碰真机）

- `_apply_one()` 读回整份配置失败时 `after_sha` 不再保留 `before_sha`（那会把
  「不知道」显示成「指纹 A → A」）：给 `None` + `readback_config_failed`，
  前端显示「未知（读回配置失败）」。
- `save_startup_config()` 标 `startup_saved` 前先校验票据 `op_state == "applied"`；
  与 apply 的并发丢更新仍需真机窗口加同一把锁，列待审核。
- `read_device()` 与 `_apply_one()` 的 `DeviceSession` 统一透传
  `fp_timeout(firmware)`，慢固件不再出现「dry-run/apply 判不可达、verify/save 却连得上」。
- `config_templates.harvest_from_db()` 不再把全库 `config_backups` 正文读进内存，
  复用 `engine_id.latest_backups()` 的「每台最新」口径。

#### ④ 前后不一致与已退役内容

- `trap_readiness` / `firmware_profiles` / `firmware_capability` / 字典 JSON 里
  「`PACKS` 仍只有 trap-target」全部订正为两个包；`drafts()` 恒不可执行的理由是
  **写命令未逐固件验证**，与注册了几个包无关。`test_trap_readiness` 那条名字与
  断言相反的用例改名。
- `TrapListener.Snapshot` 的 docstring 写明「只在进程启动时读一次、没有 `refresh()`」，
  与内存快照的实际行为一致；`release_service` 引用已删除的
  `ISOLATE_VLAN_CONFIRMED_FIRMWARES`、`enforce_draft` 的「9 条固件」（2026-11-20 起）
  `enforce_plan.resolve_policy` 的「后者胜」、`barrier` 的并发描述、
  `status_store` 的不可达注释一并订正。
- 删除两处零调用死代码：`iprange.count_ip_range()`、`enforce_service._ISOLATE_CMD`
  （连带无用的 `import re`）；`enforce_plan._decide` 里一次立即被覆盖的 `role` 赋值。
  `guard.py` 一期骨架、`degraded` 死枚举、`isolate_vlan` 恢复分支等**整块残留没有删**，
  列待审核（有测试引用，删除范围要拍板）。

#### ⑤ 空库部署与表号口径

- `sql/dm8/001_schema.sql` 头部原来写「空库只执行本文件」，但它只有 28 张表，
  V7 §7.4 有 31 个 `CREATE`，`config_templates` 还只在 022。按脚本逐个核对
  `CREATE TABLE` / `ADD COLUMN` 是否重复后，给出**空库执行顺序清单**，并订正
  017（原写「001 已带这张表」是错的，跳过会让 019 的 ALTER 断链）、018、021、022
  的头部说明。**只改注释与执行顺序，不改任何 DDL、不动现有库。**
- V7 §7.2 标题去掉「30 张」，写明「第 N 张」是设计登记顺序、已被不同章节重复
  使用，**一律按表名引用**；§7.5、§30.6 标题、`models.py` 两处、021/022 头部同步。
  CHANGELOG 与历史段落里的旧编号是留档，不回改。
- §11.1 的「当前装机全集」表补 `netpulse-ops-worker` 一行（漏装它时 apply 会永久
  `applying` 且 API 不报错）；RUNBOOK / AGENTS / netpulse.env / netpulse_manager.sh /
  deploy-ops-worker.sh / beat.service / docker-compose 里「5 个 / 三件套」统一为
  SERVICES 6 个 + 可选 trap-listener；`AGENTS.md` 与 beat.service 里「改 P 必须重启
  beat」那句与同段/V7 §11.1 直接冲突，改为「改 P 不用重启，只有
  `SNMP_COLLECT_ENABLED` 这类 import 时读的开关才要」。

#### ⑥ 回归入口不再漏跑、不再删真库

- 新增 `scripts/regression_runner.py`：`unittest discover` 会把 `test_dm.py` 的
  批量写套件和两组没有闸门的连库类卷进来，库静止时真会按水位线删真机轮次的
  `task_runs`。runner 显式排除这三组，其余与 discover 完全一致。
- `run-regression.sh` 前端把 11-09/11-10 新增的 `*.mjs`（jsdom 真 Vue 验收）纳入；
  四个无法自动验收的历史资产显式标 SKIP 并写明原因（两个旧 UI 文案断言、一个要
  puppeteer/CDP、一个要外部会话 token）。旧的「整批 skipped>0 就把整个后端判 SKIP
  并归因给采集窗口」也撤了——常态零散 skip 不是「176 条没跑」。

#### ⑦ 前端

- `go()` 与 `hashchange` 原来各调一次 `refresh()`，点一次菜单发两轮请求且回包互相
  覆盖；改为由 hashchange 统一驱动，点当前页才显式刷一次。
- 能力自检页两个筛选下拉去掉 `@change="loadCapabilities"`（筛选是纯前端 computed，
  原来每次变更都重拉全库配置备份解析）。
- 下发弹层重开复位三个 busy ref（在 `sending` 阶段关闭会永久 loading）；
  `preview()` 接住异常并登记 `wizard` 中文文案；保存接收地址少发一次重复 GET；
  终端/告警/审计 200 条静默截断给显式提示；登录页与副本数页的过期文案改掉；
  `after_sha` 为空时显示「未知」。

#### ⑧ 本期明确不做（交人工审核，详见报告）

改判据或改设备命令形态的：pack-1 撤销骨架未按固件分派、`parse_target_hosts()` 与
`target_host_entries()` 两套 target-host 解析、`snapshot_firmware_ok()` 恒真、
`pushable` 漏 pack-2 逐台前置、engineID 两套归一化。改调度/并发的：`finish()` 未传
`interval_sec`、not_eligible 不 abort、`save` 的 per-host 锁。权限模型：`User.role`
未参与鉴权、四个无端点的 scope、chunked 请求体无限长、DNS rebinding。清理类：
整轮残留代码与 `guard.py` 一期骨架、能力页全库备份读入、多处 N+1、测试文本
ratchet、两份 wheels 版本漂移、V7 章节编号结构、两个过期 jsdom 脚本。
**本轮没有新增或提升任何真机证据等级，也没有改任何设备的配置。**

#### ⑨ 回归

见 CHANGELOG 2026-11-11 条目与《NetPulse 全仓体检与待审核清单 2026-11-10.md》；
后端离线全量、前端 jsdom 验收与四个历史资产 SKIP 均由 `scripts/run-regression.sh`
一条命令收口。


---

### 30.28 两处口径拍板后的落地：跨列事件数与按固件撤销（2026-11-11）

**前提**：§30.27 把这两条列为「交人工拍板」。2026-11-11 用户按推荐方案拍板并实施。
两条都**不需要真机窗口**：A1 的真机证据在 2026-11-10 已入册，E5① 只动纯逻辑与
合成夹具。**本轮未连真机、未重跑任何写实验、未提升任何证据等级。**

#### ① `crossed_mid_walk` 定为事件数

- **定义**：一次「某包越了列 → 后面的包里又出现本列的行」记 1，越列状态随即复位；
  **不是「跨列之后又收到多少个包」**。表尾整包无目标列仍不计入（RFC 3416 §4.2.3
  的正常表尾探测，算进去指标恒 ≥1）。
- **为什么定事件数**：`snmp_walk.py` 的 docstring、AGENTS、§4.3.3、测试名
  `test_mid_crossing_is_reported_once` 全是事件口径，只有合成夹具 `why` 是包数口径，
  且它自己也写着「这个数字不能当事件数用」。包数依赖 `max-repetitions` 与表大小，
  跨设备跨列不可比，会把「正常应当是 0」的异常信号废掉。
- **复核新发现：该指标生产侧零消费**。`collect_columns.py` / `mac_probe.py` 落 blob
  只取 `completed` / `stop_reason` / `values`，`snmp_source.py` 只判 `completed`；
  §4.3.3 承诺的「非 0 时随采集结果上报」一直没实现。⇒ 改判据不动任何线上判定或
  告警，真机 A4 / A4′ 1540 次 walk 全 0 的历史结论不变。
- **改动**：`pending_cross` 复位；夹具 `cross_mid_then_back` 期望 **5 → 1** 并重写
  `why`；新增 `cross_mid_twice`（两次独立越列→回列期望 2，防实现退化成全局布尔）；
  `test_mid_crossing_is_reported_once` 补显式断言；两处 blob 带 `crossed_mid_walk`
  并配两条假 walk 契约测试。
- `test_rules.py` 那条断言仍是 1：它的场景只有一个后续包，**两种口径都过、钉不住
  差异**——这正是矛盾能长期存在的原因；新增的 `cross_mid_twice` 才钉得住。

#### ② pack-1 撤销骨架按固件分派

- **事实**：`TRAP_TESTED_FIRMWARES` 当时已有两条——R024（长形态）与 `V100R006C05`
  （短形态 `undo snmp-agent target-host <IP> securityname <USER>`，11-10 三段闭环）。
  2026-11-29 R010 补齐同形态三段闭环后加入（§15.9.3），现为三条。
  当时 `config_pack.undo_commands()` 恒返回长形态、`plan()` 不带固件 ⇒ 老 VRP 的票据
  给的是**已被六试否证**的命令。同时字典 `command_drafts.undo_target_host`
  **已经按固件分派**，`config_templates` / 能力页展示的是对的 ⇒ 同一份撤销参考在
  产品里两套且互相矛盾。`config_push` 里 undo 只写进票 / 审计、**不自动下发**，
  所以风险是运维照票手工撤销被拒，不是系统写坏设备；但它是下发链路最后一道安全网。
- **复核新发现：`build_profiles.py` 与 JSON 已漂移**。生成脚本只有 `COMMON_DRAFTS`
  的长形态，JSON 里的短形态是后补的，按脚本重建会把 A1 原样带回来。
- **设计：形态以字典为单一真相源，命令仍以 `config_pack` 为唯一出口**。
  ① `firmware_profiles.py` 登记 `UNDO_TARGET_HOST_DRAFTS` 两张严格模板 →
  `UNDO_SHAPE_SHORT` / `UNDO_SHAPE_LONG`；`undo_target_host_shape()` 用**整串精确
  匹配**，不解析占位符、不做前缀推断；`all_profiles()` 加载时遇到未登记形态直接报错。
  ② `undo_commands(..., firmware=)` 按 shape 生成并照旧跑 `validate_target()`；
  未建档返回 `[]`，`plan()` 在 detail 标 `undo_shape_unknown`，票里加一句可见警示
  ——宁缺勿滥，不给可能被设备拒绝的参考。③ `plan()` 传 `DeviceFacts.firmware`
  （该字段已存在、`prerequisites()` 已在用），**不需新读设备、不改 SSH**。
  ④ 生成脚本补 `UNDO_TARGET_HOST_BY_FIRMWARE` 覆盖，重建不丢短形态。
- **不新增 JSON 字段**：再写一份 `undo_shape` 只会造出第二份可漂移数据。
  `drafts()` 恒 `executable=False` 与「形态可被引用」不冲突——引用的是枚举，
  不是可执行命令文本。
- **ratchet 四处**：`test_config_pack_registry`（R024 长 / 老 VRP 短 / 未知给空 /
  plan 标记）、`test_config_push`（老 VRP 票据短形态）、`test_firmware_profiles`
  （13 个固件的形态都登记）、`test_config_templates`（模板库与票据**逐固件对拍**，
  占位符替换后全等，专防两套再漂移）。

#### ③ 边界与回归

- 未连真机、未重跑 `probe_undo_*`（项目纪律：已证实的形态也不在干净台重跑）、
  未改 `/etc`、未改 DDL、未重启服务 ⇒ **后端 Python 改动需重启对应 unit 才生效**。
- 下发顺序仍是先 pack-2 后 pack-1；`V100R006C05` 现在走常规通道，不需要
  `risk_confirmed`。撤销成功**回显为空**，判成功只按读回，不许看回显。
- 回归见 CHANGELOG 2026-11-11 09:06:44 条目。

### 30.29 隔离 VLAN 能力与下发包（2026-11-19，隔离 VLAN 改造 P2）

**目的**：把「这台能不能承载隔离 VLAN 3500」做成能力自检的一项，并让建 VLAN 这一条能走既有的
dry-run → apply 闸门。**动作能力仍退场**：策略接口不收 `isolate_vlan`、执行器没有 isolate 分支
（§5.2）；本节只做「判断 + 建 VLAN 表项」，把端口划进去仍是 P3。

**① 五态离线判据**（`netpulse/isolate_vlan.py`，读最新一份配置备份的原文）：

| 状态 | 判据 |
|---|---|
| `ok` | `vlan batch` 含该 VLAN，且**无** `Vlanif<vid>`、**不被**任何 trunk/hybrid 的 allow-pass 承载 |
| `partial` | VLAN 存在，但有 SVI（终端换过去照样能出网）或被 trunk/hybrid 承载（不是本机隔离） |
| `none` | 配置里没有该 VLAN |
| `no_backup` | 没有配置备份 |
| `unknown` | 当场核对没给出结论（见 ②） |

`partial` 不是「少一条命令」，是**这条 VLAN 不能用来隔离**，所以 `pushable` 只在 `none` 时为真。
解析纪律沿 §5.5：`vlan batch 35000` / `undo vlan batch 3500` 不算命中；SVI 只看块名 `^Vlanif<vid>$`；
hybrid 的 `untagged vlan all` 也算承载。

**② 当场核对走 SSH，不走 SNMP**：`POST /api/v1/switches/{id}/isolate-vlan:check`（挂 `protected` 统一鉴权）
取 per-host 锁后只发一条 `display vlan <vid>`；回显含 `does not exist` → `absent`，VID 表首列等于该 VLAN
→ `present`，其余（连不上 / 缺凭证 / 锁忙 / 格式变了）一律 `unknown`。判 `none` **只认 `absent`**。
改口径的直接原因是 §5.5 的 2026-11-19 更正：`.26` 上 SNMP 对不存在的 VLAN 也回 `present`。
全流程只读、不 save、不写库、不覆盖备份；离线读数在 `unknown` 时保留作证据，但结论不再标成可用。

**③ 指令包 `isolate-vlan`**（`config_pack.IsolateVlanPack`）：只发 `vlan batch <id>`（撤销
`undo vlan batch <id>`），**不碰端口、不改 trunk、不 save**。`needs_target_address=False`、
`needs_user=False`、`needs_trap_facts=False`——`config_push` 因此不读 `display snmp-agent trap all`
与 engineID，也不要求 SNMPv3 用户；`read_facts(read_trap=False)` 是新加的开关，pack 自己声明需不需要。
固件白名单 `ISOLATE_VLAN_TESTED_FIRMWARES = {"V200R010C00SPC600", "V200R024C00SPC500"}`：
`.26` 与 `.27` 各自跑通过本包的「创建 → 读回 → 撤除 → 哈希回基线」（2026-11-20 补 `.27`），
其余固件 `firmware_not_tested`、一条命令都不发。预检若读到 `partial` 记 `vlan_in_use` 拒绝，
读到 `ok` 记 `noop_reason=vlan_present` 不下发；读回用同一个 `evaluate_config`，只有 `ok` 才通过。

**④ 界面**：能力页第五列「隔离 VLAN（3500）」+ 五态筛选 + 「隔离可下发 N」汇总；抽屉给证据、当场核对、
「在此下发（预填这台）」。下发对话框选 `isolate-vlan` 时隐藏接收地址 / securityname / 风险确认，
文案写明「只建表项、默认不保存、端口划入属于 P3」。能力行用 `switch_id`、下发对话框用 `id`，
两个字段必须归一——2026-11-19 实测漏掉这步时后端只回 `400 switch_ids`，看起来像没选设备。

**⑤ 真库读数与边界（2026-11-19）**：77 台离线全部 `none`（配置里没有 3500），`isolate_pushable=1`（`.26`）。
`isolate-vlan` 的 dry-run 在 `.26` 上真跑过（计划：`vlan batch 3500`，未发任何配置命令）；
P3 才处理「把端口划进隔离 VLAN」与运行时 PVID 列。

**⑥ 2026-11-20：`.27` 入册，`isolate_pushable` 变 2。** 在 `.27`（`V200R024C00SPC500`，sysname `test`）
按本包命令形态跑通：基线 `a8550edc…` → `vlan batch 3500` → `display vlan 3500` 存在且 Ports 列为空
→ `undo vlan batch 3500` → 最终哈希逐字节回 `a8550edc…`，启动配置无 3500，**未 save、未碰任何端口**；
证据 `test/2026-11-20-isolate-vlan-27/`。能力页 `.27` 行由「不可下发」变「无 VLAN 3500 / 可下发」，
产品 dry-run 返回 `planned: vlan batch 3500`（未执行）。
**2026-11-20 动作清单也补了 R024**：`ISOLATE_VLAN_CONFIRMED_FIRMWARES` 由 8 条增至 9 条，
依据 `.27` 的 `port default vlan` 真机证据（见 §30.34）；它与「创建 VLAN」包的清单现在是两份都含 R024 的不同清单。

### 30.30 隔离动作恢复（2026-11-19，隔离 VLAN 改造 P3）

**目的**：把 `isolate_vlan` 从「退场」恢复成可判定、可下发、可核对、可解除的动作，
并用 `.26` 真机走一遍**产品代码**（不是另写实验脚本）。**默认仍不自动下发**：
`/etc/netpulse.env` 的 `ENFORCE_MODE=off` 未改。

**① 证据与白名单**：2026-10-21 的 `results.json` 只有 3 条带完整证据，本次从 8 份 `c3_*.txt`
重建 8 条（111 / 319 / 848 / 882 / 2815 / 2820 / 2873 / 2892），
`test/2026-11-19-plan/check_isolate_evidence.py` 校验「8 文件 ⇔ 8 结果、固件/ID 不重复、
基线字段与文件一致、`checks` 常量与证据集合一致」退出码 0。白名单仍 8 条，
**不是** `SHUTDOWN_TESTED_FIRMWARES` 的 9 条（`.27` 的 R024 不在隔离册）。

**② 数据与采集**：`024_switch_port_pvid.sql` 加 `switch_ports.pvid/pvid_observed_at`
（只由采集写，**采不到不写 NULL**）；`025_block_record_isolate.sql` 加
`block_records.isolate_vlan_id`。PVID 走 T4 档，**带未释放隔离记录的台强制每轮走 T4**
（否则 60 轮才更新一次，`block_effect` 永远在「不知道」里）。解析链：
`dot1qPvid` → `parse_bridge_ifindex(dot1dBasePortIfIndex)` → ifIndex。

**③ 判定与阻断效果三态**：`block_effect` = True（实时 PVID == 目标）/ False（不等且新鲜）/
None（PVID 缺失、超龄、目标未知）；新鲜度 `max(120, 2P, 2×实测间隔)`。`None` 只写一次
`block_effect_unknown`，**不重投**——在「不知道」上重复下发就是把不确定当冲突。

**④ 执行器的预检坑（真机抓到）**：`display vlan <vid>` 的**表头图例固定含 `TG: Tagged;`**，
扫全文会把每个 VLAN 判成「被 trunk 承载」，P3 首次真机执行 `reason=vlan_carried`、一条命令没发。
改为只取首列等于 VID 的行（加缩进续行）后跑通：`execute` 返回 `success / tested_isolate`，
下发 `interface GigabitEthernet0/0/9` + `port default vlan 3500`，SNMP 读回 PVID=3500、
PHY `up`，恢复 321 + 删 3500 后 running-config 哈希 `d7d03621…` 回基线。全程未 `save`。

**⑤ 解除**：隔离记录的补偿是 `port default vlan <authorized_vlan>`（白名单授权 VLAN）；
没有授权 VLAN 或它等于隔离目标时 `sendable=false`。仍只给草稿、不自动下发：
第一次解除必然「不一致」（PVID 还在隔离 VLAN），照草稿下发后再点一次才 `released=true`。

**⑥ 边界**：`.27`（`V200R024C00SPC500`）**不在隔离白名单**，P3 没有在 `.27` 做任何写入；
`ENFORCE_MODE=off` 下策略只判定并记 `enforce_held`。接口与界面已恢复，
但「自动隔离」要等有人把 `ENFORCE_MODE` 调到 `dry_run` / `apply` 才发生。

### 30.31 trap → 按台即时探测（2026-11-19，P4）

**目的**：插拔后不等下一个 `P`，尽快看到 FDB 并触发准入判定；**仍然不改 due、
不把 trap 当判定依据**。开关 `TRAP_TRIGGERED_PROBE` **默认跟随 `ENFORCE_MODE`**
（`dry_run`/`apply` 时开，2026-11-20 用户要求联动），显式 `=0` 可单独关。

**① 请求队列**（`netpulse/trap_probe.py`）：listener 在 accepted 的 `link_up/link_down`
上写 `netpulse:collect:trap_probe`（ZSET，member=`switch_id`，score=过期时刻 30 秒），
同台 10 秒合并（`trap_probe:seen:<sid>` SET NX EX 10）。**写路径 fail-close**：
Redis 不可用不写请求，事件与计数照常。第 4 条抑制按 `ZCARD ≥ W` 判满。

**② 派发**：`dispatch_probes` 在周期 `dispatch_due` 之前跑，先 `claim_probe` 再算
`room = W − inflight`，所以探测与周期轮共用并发；同台周期轮在跑时请求留在队列，
下一跳再试。命中后投 `netpulse.trap_probe` 并从 ZSET 移除。

**③ 任务**：`trap_probe_task` 复用 `poll_switch(probe=True)`。与周期轮的差异是
**判据而非优化**：不推进 `poll_seq`、不刷新 `last_collect_time`、不写状态/可用性样本、
不跑旁路与负载列；成功仍写台账、事件与阻断结果。任务结束只 `abort()` 还 inflight，
**绝不 `finish()`**——`finish` 会把下一轮 due 改到 `started + P`，那是周期轮才有的语义。
`task_runs.message` 带 `probe=True / probe_reason='trap'`。

**④ 隔离口豁免**：`switch_ports` 上没有「隔离中」的实时标志，P4 用 Redis
`netpulse:isolate:ports`（`switch_id|ifindex`）：隔离成功后写入、PVID 回落到非目标
或人工释放后移除。**只豁免 §3.3 第 2 条 60 秒**，自激/上联/去抖/队列满不变；
集合读不到时不豁免。Redis 失败不影响隔离成功。

**⑤ 验证边界**：单测覆盖请求合并/TTL/开关、派发先占槽、inflight 保留请求、
暂停设备丢弃、隔离口豁免与「探测不写状态/不推进 poll_seq」；真实 Redis 上验过
`claim_probe → abort` 前后 `due` 分数不变，以及 listener 产物落进 ZSET。
**物理拔插未做**：`.26` 当前只有 `GE0/0/9`（测试箱）与 48/52（上联）是 up，
没有可以安全断开的空闲口；需要现场拔插一次才算完成验收（见计划 P4）。

### 30.32 隔离口看护与准入摘要（2026-11-19，P5）

**目的**：隔离后的第二步——白名单设备回到授权 VLAN、连续未授权的端口升级 shutdown、
多设备端口与没实测过 shutdown 的固件转人工。**两个自动动作默认都关**，`ENFORCE_MODE` 仍 `off`。

**① 数据与开关**：`isolate_watch`（`026`）、`block_policies.auto_restore / escalate_after`（`027`）、
`alert_channels.kinds`（`028`），字段与约束见 §7.4.1 与 §5.2.2。三个脚本已在开发库执行。

**② 接线判据（本轮最容易漏的）**：
- **求值与计数分开**：`collect_decisions` 只读求值（供 `plan_round` 的 `held_ports`），
  `commit_scans` 只在 `persist_switch` 的幂等栅栏通过后推进计数——旧 token 的那一次
  既不算一次扫描，也不执行设备动作。
- **动作先于普通阻断**：阶段 2 在 `_dispatch_enforce` 之前执行；被占用的端口在本次
  `plan_round` 里记 `held_by_isolate_watch`，**同一轮不会既恢复又重投隔离**。
- **通道所有权**：`execute_decisions` 用调用方的 `ChannelPool` 时不关闭它——
  自己关会让后面的普通阻断拿到一条已关闭的连接（单测覆盖）。
- **`trap_probe.clear_isolated`**：恢复成功与升级成功后移除 Redis 豁免；
  Redis 失败只记日志，不影响设备侧结果。

**③ 真机验证（`.26`，`GigabitEthernet0/0/9`，基线 PVID 321）**：
`test/2026-11-19-p5-watch-26/probe_p5_restore.py` 先造隔离现场（VLAN 3500 + PVID 3500），
再调用**产品恢复路径** `isolate_watch._restore`：`_restore` 返回 `success/restored`、
`released=True`、看护态 `restored`、设备 PVID 回 321、链路 `up up`，
收尾删 VLAN 后 running-config sha256 `d7d03621…` 与基线逐字节相同，全程未 `save`。
**自动升级 shutdown 已于 2026-11-20 在 `.26` 真机走通**（三次成功扫描后 `shutdown`、
`cmd_sent` 追加、`original_vlan=321` 保留、恢复与解除闭环），见 §30.33；
当时抓到的两个缺陷（旧 token 栅栏、升级换快照）已修。

**④ 恢复目标的口径更正（真机前发现）**：恢复只判目标 VLAN **存在**。
`vlan_has_gateway` / `vlan_carried_by_trunk` 是**隔离**预检的判据，用在恢复上会把
「有网关、被上游 trunk 承载」的正常业务 VLAN 全部拒掉——这两条已在 `_restore` 中移除，
回归用例 `test_business_vlan_with_gateway_and_trunk_is_restorable` 钉住。

**⑤ 接口与界面**：`GET /block-records` 的每条记录多一个 `watch` 块（`state` / `consecutive_scans` /
`escalate_after` / `next_step`），界面「看护」列三态分开展示；`manual_wait` 提供
「复位看护」按钮（`POST /api/v1/block-records/{id}/watch/reset`，挂 `protected` router，
只改看护状态）。策略表单与列表补 `auto_restore` / `escalate_after`，
非隔离动作带非空值一律 `400`；动作改成 alert/shutdown 时两项一并清空。

**⑥ 准入摘要**：`alert_digest.run_admission` 与状态摘要并行、各写一行
`task_runs`（`admission_digest`）；通道按 `kinds` 订阅，**默认不订准入**。
详见 §27.10。

**⑦ 验证边界**：后端全量离线单测 1751 条全过（含新增 `test_isolate_watch` 42 条、
准入摘要与通道 types 用例）；ASGI 路径基线、UTC 默认值名单已同步。
**⑦ 的边界已被 2026-11-20 的 `.26` 真机推进**：周期轮触发的自动恢复与自动升级 shutdown
都已走通；`ENFORCE_MODE` 测试期间临时切过 `apply`，测完已恢复 `off`。
仍未覆盖的是「升级失败保持隔离」与「多 MAC 端口转人工」的真机现场（离线用例覆盖）。

**⑧ 计划复核修订（2026-11-19 18:48，六处 + 附带）**：
- 求值从「取数前」改到**结算后**（`assemble_round(isolate_fn=…)`），否则 `suspect_cascade`
  与 `mac_flap` 用的是上一轮/取数前的数据（计划接线顺序第 1–2 步）。
- 补 `mac_flap` 守卫：抖动 MAC 本轮不升级（`reason=mac_flap`，计数照 +1）。
- 补**单台单轮升级配额**：超出记 `skipped_quota`，与普通阻断同一条闸。
- **策略停用即关闭自动动作**（`auto_restore` / `escalate_after` 只在 `enabled=1` 时生效）。
- **看护行按端口复用**：同口新隔离记录重绑旧 `isolate_watch` 行并清零。
  初版按 `block_record_id` 查会 INSERT 同端口 → 撞唯一约束 → 整个 poll 事务回滚。
- **`manual_wait` 先于动作过滤**：升级后记录 `action_taken` 已是 `shutdown`，先按动作过滤会
  漏掉抑制承诺；人工 `undo shutdown` 后必须仍 held。
- 附带：`reset` 看护对已升级 shutdown 的记录返回 `409 port_shutdown_manual`（让运维走解除，
  而不是复位一个永远不会自动恢复的看护）；阻断记录 `watch` 块补 `mac_count`（上一轮采集值）；
  审计 `detail` 改为 JSON；准入摘要补 `isolate_applied`；`alert_channels.public_view` 键集合与
  §27.7 同步。

**⑨ 二次复核（2026-11-19 19:51:28，五处）**：
- **拿不到 per-host 锁时不许继续下发**：初版先把结果记 `skipped`、清空 `actionable`，
  但循环仍会逐条执行——等于没有跨进程锁也在写设备。现在 `allowed` 集合把锁住的那批挡在
  执行段之外（用例 `test_host_lock_busy_never_touches_the_device`）。
- **护栏复用**：恢复/升级先过 `role='user'` + access 口；端口行缺失或角色被改
  → `manual_wait`（`skipped_protected` / `skipped_not_access`）。
- **抖动也挡恢复**：`mac_flap` 不只挡升级，白名单 MAC 在抖动窗口内同样不恢复
  （设备可能只是短暂漂到这个口）。
- **trap 探测轮仍要 held**：探测不求值，但按 `isolate_watch.manual_wait` 读出端口交给
  `plan_round`——否则人工 `undo shutdown` 后一次探测就会把口再关回去。
- **人工解除清看护不再只限 isolate 分支**：升级后的记录 `action_taken` 是 `shutdown`，
  原来清不到，已释放记录会留着「人工处理中」；`reset` 对 shutdown 记录返回 409。
  另收紧策略开关类型（`"false"` 不能被 `bool()` 当成开）、VLAN 读取空原文判失败
  （`vlan_unreadable`，不下发）。

### 30.33 P2/P3/P5 端到端真机与两处静默缺陷（2026-11-20，`.26`）

**目的**：把 `ENFORCE_MODE=apply` 下「周期轮 → 隔离 → 白名单自动恢复 → 连续 3 轮升级
shutdown → 人工恢复」整条链在 `.26` 走一遍，并首次真正 apply `isolate-vlan` 下发包。

**① 真机结果**（`GigabitEthernet0/0/9`，终端 MAC `24:97:ed:1b:d3:29`，全程未 `save`）：
- `isolate-vlan` 包：dry-run `planned` → apply `applied`，VLAN 3500 读回 `ok`，
  `startup_saved=false`；独立核对 `display vlan 3500` 无成员口、启动配置无 3500。
- 未授权 → 隔离：记录 553 `isolate_vlan`，`port default vlan 3500`，`original_vlan=321`。
- 白名单 `authorized_vlan=321` → 下一轮自动恢复：记录 `released=true`
  （`system:isolate_restore`）、看护 `restored`、设备 PVID 321、链路 `up up`。
- 重新未授权 → 新记录 554 隔离；三次成功扫描后**自动升级 shutdown**：
  `cmd_sent` 追加 `shutdown`、`original_vlan=321` / `isolate_vlan_id=3500` 保留、
  看护 `manual_wait`、`isolate_escalate_shutdown`；设备 `*down down`。
- 人工 `undo shutdown` + `port default vlan 321` 后解除记录：`released=true`、
  `config_match`；删 VLAN 3500 后 running-config sha256 回 11-19 基线 `d7d03621…`。

**② 静默缺陷一：幂等栅栏旧 token（11-05 起，影响 73/77 台）。** B3-2 把 token 改成
13 位毫秒前缀并用字典序 `<` 比较，但**没有处理存量旧值**：`uuid4().hex` 的 32 位十六进制
以 `6/f/9` 开头，恒大于 `1` 开头的新 token，于是这些设备从 11-05 起每轮 `applied=False`。
检测与阻断仍靠内存事件工作（所以外部看不出），但台账、端口计数、`miss_rounds`、
`last_collect_time`、`poll_seq` 全部冻结（`.26` 停在 11-05 / 462）。
修复：`persist_switch` 的栅栏把「长度与当前 token 不同」的旧值视为无 token，放行一次；
写入新 token 后恢复单调比较。用例 `test_legacy_token_format_does_not_block_forever`。
上线后 15 分钟内 76/77 台 `last_collect_time` 追平，0 死锁、0 异常。

**③ 静默缺陷二：升级换掉了原配置快照。** `persist_for` 每次先拍新快照并把 id 写进记录；
升级时那张拍的是**隔离态**（`access_vlan=3500`），于是端口恢复成 321 后解除仍报
`config_differs`、永远释放不了。修复：`_escalate` 成功后把 `snapshot_id` 指回升级前那一份
（快照语义是「原配置」，升级只改动作与 `cmd_sent`）。用例
`test_escalate_apply_shutdown_succeeds` 新增断言；真机上把记录 554 指回快照 608 后解除成功。

**④ 部署事实（2026-11-20 记录；2026-11-27 起共七个 unit）：改代码后全部 unit 都要重启。** 首次 apply 时 `netpulse-ops-worker` 仍是
P5 前的进程，`models` 模块缓存里没有 `IsolateWatch`；任务经 `main → httpapi → block_records`
导入时 `ImportError`，票据永久停在 `applying`（`trap_target_apply` 没有任务级异常 → 票据
`failed` 的兜底）。重启 ops worker、按同一 `ticket_id + digest` 重投后成功。
**别再只重启 api/worker**；票据卡在 `applying` 时先看 ops worker 日志再重投。

**⑤ 边界**：`ENFORCE_MODE` 测试期间临时为 `apply`，测完已恢复 `off`；`.27` 的 454 策略
临时停用后已恢复。未验证「升级失败保持隔离」与「多 MAC 口转人工」的真机现场。

### 30.34 `.27` 隔离动作入册与准入开启（2026-11-20）

**目的**：让 `.27`（`V200R024C00SPC500`）从「只能 shutdown 准入」变成「隔离 VLAN 准入」——
未授权设备划入 3500、链路保持 up，授权设备留原 VLAN。

**① 动作证据**：在 `.27` 的 `GigabitEthernet0/0/2`（ifIndex 8，access，原 PVID 321）
按 §15.9.2 的 C3-1～C3-10 跑完：`port default vlan 3500` → 读回 `access_vlan=3500`、
`ifOper=1`、配置无 `shutdown` → 改回 321 → 整机哈希逐字节回测试前基线
（`bf9f1e72…`，此时 3500 已由用户下发）→ **未 save**。
证据 `test/2026-10-21-firmware-whitelist/evidence/c3_3172_GigabitEthernet0_0_2.txt`，
`results.json` 由 8 条增至 9 条，校验脚本同步为 9 份。
**显式例外**：该口上插着测试笔记本（`mac_count=1`）。`.27` 是纯测试机、用户明确授权
「口上测试终端可断网」，才允许这次例外；生产设备仍必须 `mac_count=0`（§5.6 ③）。
`ISOLATE_VLAN_CONFIRMED_FIRMWARES` 由 8 条增至 9 条。

**② 准入开启**：454 策略由 `shutdown` 改为 `isolate_vlan(3500)`（仍为交换机级 `switch:3172`），
`ENFORCE_MODE=apply` 并重启 api/worker。实测下一轮：
- `GE0/0/2` 上未授权 MAC `24:97:ed:1b:d3:29` → 记录 555 `isolate_vlan`，
  设备 `port default vlan 3500`、链路 `up up`，`original_vlan=321`；
- `GE0/0/1` 上白名单设备保持 `port default vlan 321`，无阻断记录。

**③ 当前状态与恢复语义**：`.27` 现在是隔离 VLAN 准入，`ENFORCE_MODE=apply` 只影响 454 这一条启用策略。
**2026-11-20 11:47 已按用户要求打开 454 的 `auto_restore`**（`escalate_after` 仍不开）：
11:44 把 `a8:4a:63:0f:d5:1a` 加入白名单并设 `authorized_vlan=321` 后，11:45:36 的轮次先记
`isolate_keep / auto_restore_off`；打开开关后的下一轮（11:50:56）按 `whitelist_only` 下发
`port default vlan 321`、读回一致，记录 555 由 `system:isolate_restore` 标 `released=true`，
看护行转 `restored`，设备侧该口 MAC 已在 VLAN 321、链路 up。**先插白名单设备、后开开关
不会自动补做**——恢复只在轮次求值时发生，插拔网线本身不触发。
`switch_ports.pvid` 是旁路列、按档位采样，DB 里的 3500 要到下一次 PVID 采样才变成 321；
判当前设备状态以 SSH 读回为准。`.26` 的 R024 仍未跑过 `port default vlan`，不受本条影响。
