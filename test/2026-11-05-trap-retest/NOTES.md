# NOTES — 2026-11-05 `.27` trap 重测（只读臂 + 命令形态探针）

- **目的**：回答用户的反问——「10-16 那轮 `.27` 收不到 trap，会不会是**没配 trap 发送**导致的零数据？」
- **本轮性质**：**只读**。8 条探针全部是「还缺必填值」或「撤销一个不存在的对象」，
  收尾校验 `running config` sha256 与本轮起点**逐字节一致**（`310fe78faa05a876…`），
  未下发任何配置、未发 `save`、未发 `snmp-agent trap enable`、未做物理插拔。
- **设备**：`.27` = `switches.id=3172`，S5735S-S48T4X-A / `V200R022C00SPC500` / sysname `test`（已先比 sysname）。
- **脚本**：`readonly_probe.py`（守卫自检 + 读数 + 8 条形态探针）、`readonly_usm.py`（usm-user 绑定 + 新基线）。
  留档 `readonly-probe-20261105-072848.json`、`readonly-usm-20261105-073050.json`、`baseline-config-redacted.txt`（cipher 段已替换为 `[cipher]`）。

## 一、对那个反问的直接回答：**「没配发送」这一条 10-16 确实排除了**

| 候选 | 一手证据 |
|---|---|
| target-host 没配 | `display snmp-agent target-host` 读回逐字段 `Port 162 / Type inform / v3 / Privacy`（V7 §15.10.1.2 ①） |
| 特征开关没开 | 本轮再读：`FMRuMngRuPortLinkDown/Up` 的 **Default 与 Current 两列都是 `on`**（`display snmp-agent trap all`，99,079 字整表本地过滤）；10-16 的 `step0c-*.json` 同样记 `default=on / current=on` |
| 拔线口切断了接收链路 | 路由出接口是 `Vlanif241`（`routing_table.txt`），`step0-readonly-20261016-135205.json` 记 **`route_risk = false`**；本轮 `display current-configuration \| include snmp-agent` 仍是 `snmp-agent sys-info version v3` 一行（Polling 侧） |
| 抓包工具坏了 | 161 抓到 1240 包 / 162 抓到 0 包（同法同机） |
| 接收端写法错 | 10-14 回环三用例跑通；本轮 `received.ndjson` 里每 5 秒一条 `sysName="test"` 的对照 GET 全通 |

## 二、但有一个变量四轮实验**从头到尾没变过**——这才是重测的真理由

**所有真机实验只配过 `inform` 型目的地址**：`test/2026-10-17-p0-plan/apply_target_host.py:64` 把命令写死成
`snmp-agent target-host inform …`；`target-host trap` 形态在 10-14 **只打过 `?` 看帮助**
（`test/2026-10-14-trap-readonly/step1_results.json:50`），**一次都没真配过**。

如果这台固件的链路事件只往 `trap` 型地址发、不往 `inform` 型发，那 10-16 的「0 个包」全部成立，
但归因要从「设备不生成事件」改成「事件生成了，但没往这个类型的地址发」——
**而 §21.6.2 选 INFORM 的核心理由正是「有应答、丢包可发现」，一旦它不收链路事件，这个优点归零。**

### 本轮探针问出来的语法裁决（不发一条完整命令，用报错文案反推）

| 探针（system-view） | 回显 | 裁决 |
|---|---|---|
| `snmp-agent target-host trap address` | `Error:Incomplete command` | 关键字族 `trap` 存在，且 `address` 后必填 |
| `… trap address udp-domain 192.0.2.1` | `Error:Incomplete command` | **trap 形态 `params` 必填**（与 inform 同） |
| `… trap address udp-domain 192.0.2.1 params` | `Error:Incomplete command` | `params` 后还需要的确是 `securityname` |
| `… params securityname` | `Error:Incomplete command` | 用户名必填 |
| `… udp-domain 192.0.2.1 boguskeyword` | `Error: Unrecognized command` | **反向对照**：`Unrecognized` 与 `Incomplete` 分得开 → 上面四条读数有效 |
| `undo … trap … params securityname u1 v3 privacy` | `Error:Too many parameters` | undo 里**不许**出现版本与级别 |
| `undo … trap … params securityname u1 v3` | `Error:Too many parameters` | 同上，多一个 `v3` 也不行 |
| **`undo … trap … params securityname u1`** | **`Error: The specified target host does not exist.`** | **语法被接受**，只是对象本来就没有 |

**结论：`trap` 形态在本固件被解析，且它的 `undo` 截断规则与 10-14 实测的 `inform` 完全一致**
（只写到 `params securityname <user>`）。这给「万一 TRAP 路线复活」提前备好了撤销形态。

**本轮答不了的**：`trap` 型地址收不收得到链路事件——那要真配一次 + 真插拔，属写臂，需另行授权与现场配合。

## 三、两条预期外的发现（都要回写 V7）

1. **`.27` 的 engineID 变了。** 现在 `display snmp-agent local-engineid` 与 `display snmp-agent usm-user`
   里 `u1` 绑定的都是 **`8000DDED033CC786DE2240`**，而 V7 §15.10.1.3（2026-10-16）记的是
   `8000DDED033CC786D87450`；`backend/tests/test_trap_usm.py:31` 还把这个旧值注释成「**这是真机值**」。
   且 running config 里有一条**显式的** `snmp-agent local-engineid …` —— 它是被配置固定的，
   **不是只读派生值**。
   **意义**：§21.6.2「设备重建后 engineID 会变」从推测变成现成实例，
   `switches.snmp_engine_id` 的**刷新路径**不是理论需求；而任何把 engineID 当常量写死的地方都会静默失效。
2. **10-16 的基线哈希已经不作数了。** 本轮 `display current-configuration`（235 行）sha256 前缀
   `310fe78f…`，而 V7 §15.10.1.4 与 `step0_readonly_checkup.py:14` 记的基线是 `3963c554…`。
   设备在 10-16 之后被动过（engineID 那行就是可见差异之一）。
   **写臂必须在「本轮新基线」上做前后比对，不能拿 10 月那份。**

## 四、顺带查出一条计数口径问题（不推翻结论，但要说清哪一层在承重）

V7 §15.10.1.4 的「四层证据」表把 **`Trap-PDU accepted = 0`** 当作「设备没生成 trap」的证据。
本轮取到整段 `display snmp-agent statistics` 原文后，**这一行的方向无法从输出本身判定**
（同段里 `GetResponse-PDU accepted and processed = 221991` 这种明显是**发出**的计数也写作 `accepted`，
所以这段像是按 PDU 类型混合计数，而非严格区分收发）。
**因此承重的不是这一行，而是另外三条**：`Inform-PDU sent = 0`（方向无歧义）、
`current notification count 0`（设备自己的待发队列）、以及 162 抓 0 包 / 161 抓 1240 包的抓包对照。
按 AGENTS「计数口径本身对吗」那条，V7 里这一格的表述要收窄。

## 二·补 A/B 两臂真机结果（2026-11-05 18:07，用户现场配合拔插）

**环境变化**：VM 重启过（17:20），本机管理 IP 已是 `192.168.168.168`（不再是历次留档的
`192.127.32.20`），用户改为在宿主机 `192.127.32.11` 上做 **UDP/162 → 虚拟机:4162** 的 NAT 转发，
所以两臂的目的地都填 `192.127.32.11`、端口保持 VRP 缺省 162、接收端绑 `0.0.0.0:4162`
（避开给解释器 capability 的那条路）。**VM→宿主机→回本 VM 的发夹探测无应答**（4.2 秒超时），
这是 vmnat 的常见行为，**不能反推设备路径不通**——所以本轮把 `tcpdump udp port 4162` 当主判据之一。

**预检（只读）**：`GE0/0/2` 与 `GE0/0/3` 都是 access / vlan 321 / `up/up`，
`display mac-address` 在这两个口上**学到 0 条 MAC**（口上无终端，拔了不伤别人）；
两口都**不在 Vlanif241 成员里**（按 token 整列相等判，不做子串匹配），拔线不切断设备到接收端的链路；
设备 `ping 192.127.32.11` 3/3 通、1ms。**GE0/0/3 在 15:30→17:38 之间被别人删掉了
`authentication-profile hlnaca`**（逐行 diff 抓到），故用户选定**只用 GE0/0/2**。

| 臂 | 下发读回 | PHY 证据 | 接收端 | `udp/4162` 抓包 | 设备侧计数 |
|---|---|---|---|---|---|
| A `inform` | `Port 162 / Type inform / v3 / Privacy`，`Trap` 行联动 `enable` | 采样粒度 16 秒，只记到 1 次翻转、4 个 down 样本（**这份留档不足以逐次核对，是我的缺陷**） | 0 条 | 0 包 | `Inform-PDU sent 0`、per-target 六项全 0、`notification count 0` |
| B `trap` | **`Type trap` 下发成功、五项读回一致** | **16 次翻转 / 10 个 down 样本**（2 秒粒度，逐次时刻在 `phy-B-*.jsonl`） | 0 条 | **0 包** | `notification count 0`；**无 trap 发送计数可用，见下** |

**两臂都 0 → 「目的地类型」这个候选被排除**，V7 §15.10.1.4 的归因（卡点在设备事件生成侧）
在补上这个候选之后依然成立，「换设备」恢复为**确定需要**。
**但 B 臂的判据比 A 臂弱，必须写清**：`display snmp-agent statistics` 整段里
**没有任何「trap 已发送」的计数行**（`Trap-PDU accepted and processed` 与 Get/Set 同组 = 接收侧，
上午被我标成「方向不可判定」的那一格，本轮证实是接收侧，**在 trap 实验里毫无解释力**）；
`display snmp-agent inform` 的 per-target `Status:` 行**在 trap 型目的地时不出现**。
所以 B 臂「设备试过发但发不出去」这一类**无法用计数器证伪**，负证据只有三条。

**抓包工具的正向对照（18:12）**：同一命令再跑一次，本机向 `127.0.0.1:4162` 发 5 个 UDP 包，
对照 pcap 里 **5 条全在** → `capture-A/B.pcap` 各 24 字节（只有文件头、0 个包）
因此是**真的没有包到达 4162**，不是工具失效。`tcpdump -i any` 覆盖所有接口，
NAT 转发的外部包（走 `ens33`）同样会出现在这个过滤器下。

**收尾**：两臂各自撤销后**配置哈希逐字回到最初基线 `9df01350d3085ac3…`**，无 `undo …` 残留行；
`target-host` 读回为空；GE0/0/2 恢复 `up/up`。设备上没有留下我们造成的任何一行配置。

## 五、轮询侧延迟实测 + `ifLastChange` 判别实验（2026-11-06 08:05–08:23，用户现场配合拔插）

用户的问题：**「轮询拿到端口变化，距离真正的变化晚了多少秒」**。这个问题有两个答案，
分开量才有意义，混在一起必然得到一个错的数（`poll_latency.py` 模块说明里写的就是这条纪律）。

### 5.1 生产采集到底几点看的这台（`task_runs` 只读查询，`switch_id=3172`）

今天 00:00 UTC 起 `.27` 的 12 次轮询，逐次间隔 **160.0 ± 0.1 秒**（`P=150` + 本台耗时 2.3~3.9 秒），
其中关键两次：**00:21:43.484 → 00:24:23.488**，中间那一次正好跨过了用户拔插的整段。

| 时刻（UTC） | 来源 | 看到什么 |
|---|---|---|
| 00:22:28 | 2 秒粒度 SNMP 采样（`iflc-hold`） | `ifOperStatus.8 = up(1)` |
| **≈00:22:29** | **人工拔线** | — |
| 00:22:30 ~ 00:23:04 | 同上（18 个连续读数） | **`down(2)`** |
| **≈00:23:05** | **人工插回** | — |
| 00:23:06 | 同上 | `up(1)`，且 `ifLastChange` 前进 |
| 00:24:23.488 | **生产轮询** | `up` —— 与上一轮**逐字相同** |

**结论（第 1 种延迟）**：断开 36 秒**整段落在两次轮询之间**，生产采集**一次都没看到过 down**。
所以「晚了多久」的正确说法不是「晚了 N 秒」，而是两条：
- 状态延迟是 **0 ~ 160 秒**的均匀分布（中位 80 秒），不是一个可以承诺的常数；
- **短于一个间隔的断开有 ≈`(1 − 36/160) = 77.5%` 的概率整段不可见**，而**界面与库里看起来完全正常**
  （端口一直是 `up`，没有一行历史说它断过）。00:09–00:13 那 13 次 5~10 秒的插拔同理全漏。
- 库里**没有端口状态历史表**，所以「哪一轮第一次看到 down」这句话今天**无法从留档回答**——
  这次连「看到」都没发生。

### 5.2 判别实验：`ifLastChange` 刷新，但**与 `sysUpTime` 差一个逐台常数**

为什么要专门做这一轮：V7 §4.3 把「变化时刻 = 采集时刻 −（`sysUpTime` − `ifLastChange`）」
写成可用换算，并声称 `.27` 上「换算时刻与人工操作吻合」。上一轮（`iflc-watch`）看到
`age = sysUpTime − ifLastChange` **始终卡在 285~288 秒、从没掉到个位数**，两种解释都能写出这个形状：

- **解释 A**：两列时间基不同源，换算式系统性偏一个固定秒数；
- **解释 B**：285 秒就是「距上次真实变化」的实际值（口一直在变 / 变完就没再变）。

判据只有一条：**让链路持续 down 20 秒以上**（`iflc_hold.py`，一次 GET 同取三对象，纯读）。
期间 `ifOperStatus` 必须读到 `down`，此时看 age 是归零还是仍 ~285。

| 事件 | `sysUpTime` | `ifLastChange` | age（=差） | 该 stamp 反推的时刻 |
|---|---|---|---|---|
| 拔线前最后一个读数 00:22:28 | 84169972 | 84087407 | 825.6 s | （上一次变化 = 00:13:28 那次，`iflc-watch` 末条） |
| **拔线后第一个读数 00:22:30** | 84170173 | **84141552**（前进 541.45 s） | **286.2 s** | 00:17:44 —— 比真实拔线**早 286 秒** |
| down 期间 00:22:32→00:23:04 | 逐 +2.0 s | **冻结不动** | 288.2→320.4（**1:1 线性增长**） | — |
| **插回后 00:23:06** | 84173792 | **84145219**（前进 **36.67 s**） | **285.7 s** | 00:18:20 —— 比真实插回**早 286 秒** |

**判读：解释 A 成立，但要把「哪一半坏了」说准。**

1. **这一列确实随真实插拔前进**——不是「不刷新」。16 次前进（`iflc-watch` 13 次 + `iflc-hold` 3 次，
   含从陈旧值跳到实值那一次），每次都在真实操作的下一个读数上发生。
2. **两次 stamp 之差 = 3667 ticks = 36.67 秒，与真实断开时长（≈36~38 秒，受 2 秒采样粒度限制）吻合**
   ⇒ **「相对量」可信**：`ifLastChange` 的**差值**、以及「这一列动了 ⇒ 这个口自上次采样以来变过」这个判据，
   都不受偏差影响。
3. **但 stamp 本身系统性早 ~286 秒**：16 次事件里 `age` 立刻落到 **285.3 ~ 288.1 秒**（极差 2.8 秒），
   然后随 `sysUpTime` 1:1 增长。**没有一个样本接近 0。**
   IF-MIB 原文 *"The value of sysUpTime at the time the interface entered its current operational state"*
   在本固件上**不成立**，实际形态是 `ifLastChange = sysUpTime_at_event − K`，`K ≈ 285.5` 秒。
4. **`K` 是这台设备的常数，不是漂移量**（用 14 小时前那次事件独立复核）：昨天 arm B 最后一次
   插回在 10:05:21 UTC（`phy-B-*.jsonl:21`），今天 00:08:51 读到陈旧 stamp `78998216`；
   按 `stamp = sysUpTime − K − 真实间隔` 反推 `K = 290.0` 秒，与 285.3~288.1 相差 **4 秒以内**
   （而昨天那次「插回」本身有 ≤17 秒的采样粒度不确定）。
   ⚠ 这条是**推算不是直接测到**，它只支撑「K 在小时级不漂」，不支撑「K 精确到秒」。

**因此 §4.3 的换算式必须加一项**：`变化时刻 = 采集时刻 − (sysUpTime − ifLastChange − K)`，
而 **`K` 不许写成 285.5 这个数**——那是单台单固件的一手观测（本仓库对「把这一台的实测当全局结论」
已有现成教训，见 AGENTS「实测赢文档只能限定在这一台这一版上」）。
`K` 的可标定形态：对**刚发生变化**的口做一次采样即得（`age` 的取值就是 `K + 检测延迟`）；
不做标定就只能用**差值**，不能报绝对时刻。

**顺带答掉 V7 §4.3 那句「精确到 0.01 秒」**：精度（分辨率）确实到 0.01 秒——1:1 增长与 36.67 秒
差值都证明了 tick 粒度没问题；**但准确度差一个逐台常数**，所以这句话要收窄成
「**分辨率 0.01 秒、绝对时刻需逐台标定 `K`，未标定只能给相对量**」。

### 5.3 一条与 trap 计划直接相关的事实：这一列**代码里没接线**

V7 §4.3 写它是「必采列」，查下来现状是：

- `backend/netpulse/checks.py:214` 有 OID 常量 `IF_LAST_CHANGE`，**全仓没有任何一处 walk 用它**；
- `backend/netpulse/if_change.py`（换算器 + 「只认变大」的规则）只被 `tests/test_if_change.py` 引用；
- `sql/dm8/` 全目录 grep `last_change` **为空**，`switch_ports` **没有存它的列**。

⇒ 今天的产品**只有第 1 种延迟可用**；第 2 种（下一轮采样就能发现「这个口刚才变过」，
并且不受「这次变完又回来了」影响）是**设计在纸面上、实现未接线**。
这恰好是 5.1 那 36 秒漏检的补救手段——**它比 Trap 便宜得多（不改设备、不加监听端口）**，
但它给的是「变过 + 最后一次进入当前状态的时刻」，仍**不给**中间那次 down 的时刻（列只有一个格，
down 的 stamp 在 36 秒内就被 up 的 stamp 覆盖了，本轮实测到这一点）。

## 六、trap 端到端：设备真的在发，四轮实验的真缺项是 `notify-view`（2026-11-06 08:32–11:07）

- **起因**：用户说「我想自己去宿主机抓包检查 `.27` 有无发 trap」，要我**把 trap 发送配置指到 32.11**。
  这一步之后所有结论都由**他在宿主机上的抓包**与**我这边的三点观测**合起来给。
- **性质**：一次写（`target-host trap`，我发）+ **人工补两行**（用户）+ 之后全部只读。撤销已验证回基线。

### 6.1 配置侧：我发的与用户补的，逐行分得清

| 行 | 谁 | 证据 |
|---|---|---|
| `snmp-agent target-host trap address udp-domain 192.127.32.11 params securityname u1 v3 privacy` | **我**，08:56 UTC（`apply-trap-apply-20261106-005635.json`） | 读回五项一致；`sys-info version` 的 Trap 行随之 `disable → enable`（第 N 次确认它不是独立开关） |
| `snmp-agent group v3 nms01 privacy read-view HWview` **→ 追加 `notify-view HWview`** | **用户** | 11-05 15:30 基线第 195 行只有 `read-view`；今天第 194 行两样都有 |
| `snmp-agent trap enable`（全局） | **用户** | 同上，新基线第 202 行 |

基线三代串起来：`9df01350…`（08:31 预检，= 昨天 A/B 两臂撤销后的原始基线）→ `7190760f…`（08:56 我加一行）→
`a28db48d…`（现在，`baseline-config-20261106-usertrap-redacted.txt`，cipher 段已替换）。

### 6.2 ★ 四轮实验的真阻塞定到了具体一行

补上 `notify-view` 之后，**同一台、同一个 `GE0/0/2`、同一种 NAT 路径**立刻开始发：
**`tcpdump udp port 4162` 抓到 9 个 SNMPv3 包**，源 `192.127.241.27:64670`，
`msgSecurityName=u1`、`msgAuthoritativeEngineID=8000DDED033CC786DE2240`（**逐字等于** `display snmp-agent local-engineid`
⇒ §21.6.2「trap 型发端用自己那个 EID」从推测升为实测）、`engineBoots=2`、`engineTime` 848060→848497 递增。
**机理**：v3 group 没有 `notify-view` 时，通知在**出站前**被视图过滤器整块丢弃，
所以 `Inform-PDU sent`、per-target 六项、`current notification count` **全部为 0 且不动**——
这正是 10-16 / 11-05 那四轮「四层证据互相自洽却全错」的形状。

### 6.3 撤销两条昨天的结论（包括我自己昨天写的）

1. **「A/B 两臂都 0 包 ⇒ 目的地类型（inform vs trap）这个候选已被排除」**——**作废**。
   两臂跑在**缺 `notify-view` 的配置代**（undo 后哈希回到 `9df01350…` 即那一代），
   当时设备对两种类型都不发 ⇒ **对照没有任何判别力**。`inform` 型在修复后**从未重测 ⇒ 是「未测」不是「不通」**。
   **「换设备确定需要」同样作废。**
2. **「`Trap-PDU accepted and processed` 是接收侧、在 trap 实验里毫无解释力」**——**收窄**。
   今天它从 29 涨到 37，且**每次涨都对应一次真实翻转、静止段 Δ=0**（`phy-C-20261106-021147.jsonl` 15 个采样点）；
   同段 `GetResponse-PDU accepted` 显然是发出方向 ⇒ 这段是**混合计数**，
   **本台上这一行只能读作「SNMP 实体发出并处理了一条 Trap-PDU」**。

### 6.4 新阻塞：包到了，我们自己的接收端解出 0 条（**未定因，不许先改代码**）

| 观测点 | 结果 |
|---|---|
| VM `tcpdump udp/4162`（10:10–10:21） | **9 包**（正向对照：同法在 10:11 那次里 0 包是**真没到**，这次有包就是到了） |
| 台架接收端 `trap_rx.py`（双注册 `u1`/SHA/AES-128，回环自证 2/2 通过、错口令那条被拒） | **0 条** |
| PHY 2 秒取样器 + 设备计数器 | 两次真实插拔（00:22:29 前 / 02:15:32 down、02:16:17 up、02:16:46 down、02:17:07 up）；`Trap-PDU` Δ 与之对齐 |

**已排除的两个候选（都差点被我当成结论）**：
① ~~「`msgFlags=0x03` 说明设备少置了 Authentication 位」~~ —— **错的，是我的位表错**。
PySNMP 7.1.30 `proto/mpmod/rfc3412.py` 解码表：`msgFlags & 0x03 == 0x03 ⇒ securityLevel 3 = authPriv`，`0x04` 才是 reportable。
**设备的 `0x03` 完全合规**（v3 trap 不需应答 ⇒ reportable=0 也对）。
② ~~「口令不对」~~ —— 用开发库 profile 的 SHA 口令按 RFC 3414 A.2.1 本地化后离线重算，
**HMAC-SHA-96 与包里的 12 字节 9/9 逐字相等** ⇒ **认证是真的**，
所以「乙 要不要放弃来源认证」这个问题**本身不成立**（不需要放弃）。

**剩下三个候选，必须逐个点名再动手**（`usmStats*` 名字以 `SNMP-USER-BASED-SM-MIB.py` 原文为准）：
`usmStatsUnknownEngineIDs`、`usmStatsNotInTimeWindows`（v3 trap `reportable=0` ⇒ 接收端无法靠 Report 协商 boots/time，
正规解法是**接收端先对这台做一次 v3 GET 发现**，认证强度不掉）、`usmStatsDecryptionErrors`
（AES-128 的本地化要扩展到 32 字节，我离线只做到 20 字节 —— **这一路尚未验证，不许说"解密也没问题"**）。
⚠ **第二个窗口（11:02–11:07）pcap 是 0 包**，所以那轮的「0 条」**不能当结论**：
**判据 = 同一条报文同时被 pcap 抓到 + 日志/计数器打出拒绝原因，缺一不判。**

### 6.5 顺带查到的三条（不进结论，但别丢）

- **全局 `snmp-agent trap enable` 有背景噪声**：10:18:58 与 10:19:03 两个包**不对应任何插拔**
  ⇒ 别把「收到包」直接读成「链路事件」。这关系到 §3.3 防自激与将来接采集时的任务风暴量级。
- **`notify-view` 与全局 `trap enable` 是同时加的 ⇒ 真阻塞归谁还没分离**。
  一条旁证偏向 `notify-view`：11-05 还没有全局 enable 时 `FMRuMngRuPortLinkDown/Up` 的 Default/Current 已是 `on/on`。
  **建议不去 `.27` 上做单变量分离**（撤全局 enable 留不可再撤的 `undo` 行、撤 `notify-view` 要动人工补的行），
  落点改成「前置检查两样都查实」——见 `trap-plan/PLAN.md` §4.2。
- **全网普查是廉价前置**：`config_backups` 原文里数一下有多少台的 group 行缺 `notify-view`，
  就知道 §21.6「下发 trap destination」单独做值不值（缺了就配了也不发）。只读，不连设备。

## 本轮我自己踩的十个探针错（都会重复发生，按仓库惯例逐条记）

1. **正则按「标签 数字」匹配，VRP 是「数字 标签」** → `phy_monitor` 第一版把 PDU 计数整块漏读，
   差点把「没匹配到」读成「没发生」。已修（两种顺序都收 + `counters.py --full` 打整段原文）。
2. **采样粒度太稀**：A 臂每 16 秒才落一行，6 次插拔只记到 1 次翻转——
   **留档不足以支撑「事件确实发生了」这句话**。B 臂改成每 2 秒判翻转，才拿到 16 次。
3. **撤销判据基准取错**：`apply_target.py` 拿「撤销那一刻的运行前值」当基准，
   而那一版正带着要撤掉的行，**于是永远报「有残留」**。已加 `--baseline-sha`，
   B 臂据此判 `back_to_original_baseline = True`。A 臂那次报的是假警报。
4. **`pkill -f trap_rx.py` 把自己那条命令也匹配上、连带打死自己的 shell（exit 143）**
   → 停进程一律先 `ps` 取显式 PID 再 `kill`。
5. **`iflc_watch.py` 只取 `sysUpTime` + `ifLastChange`，没取 `ifOperStatus`** →
   那一轮 13 次 stamp 前进**没有任何一条独立证据说明口真的动了**，
   只剩「差值像拔插节奏」这一条间接推理。`iflc_hold.py` 补了第三个对象才成立，
   **判别实验的判据必须包含「事件本身可观测」，不能只观测被考察的那个量**。
6. **把「age 一直 ~285 秒」读成「这一列不刷新」**：昨天 18:0x 之后它显示 50547.8 秒，
   第一反应是「十几轮插拔它都没动」——其实 `age = 真实间隔 + K`，
   14 小时静止本来就该是 5 万秒。**恒定 285 这个形状有两种成因时，只能用「制造一次已知事件」分开**，
   靠更多观测时间去平均是平均不出来的（这一条决定了 5.2 那一轮的写法）。
7. **★ 拿 net-snmp 的 `msgFlags` 位表当通用事实**：据此判定设备「少置了 Authentication 位」、
   还写进回复说「这是厂商实现缺陷」——**PySNMP 7.1.30 `proto/mpmod/rfc3412.py` 的解码表是
   `msgFlags & 0x03 == 0x03 ⇒ securityLevel 3 = authPriv`、`0x04` 才是 reportable**，
   设备的 `0x03` 完全合规。**错的不是设备，是我没读锁定版本源码就引枚举**
   （本仓库同族错的第 7 类：OID、参数名、命令语法，这次是**位表**）。
8. **HMAC 验签的置零偏移差一个字节**（写成 `spv + (aj-1)`，应为 `spv + aj`），得到「0/9 失败」并差点上报「口令不对」。
   修正是 **9/9 通过**。**而且我第一次同时漏掉了 tcpdump 行尾那个 2 位十六进制组——两处错叠在一起恰好自洽**，
   这种「错得很合理」只有靠**独立长度校验（载荷 = IP 总长 − IHL − UDP 头）**才抓得住。
9. **连续四次按印象写库 API**：`config.add_transport()` 的参数、`eng.getMibBuilder()`（真名 `get_mib_builder`）、
   `debug.setLogger`（真名 `set_logger`）、`dispatcher.setEventLoop`（7.x 没有这方法），
   外加凭印象造了一个不存在的 `usmStatsReplays`（真名 `usmStatsNotInTimeWindows`）。
   ⇒ **三次调试监听白等三个 300 秒窗口**，最后一次改用仓库里那份跑通过的 `trap_rx.listen()` 才成。
   **先读签名再调；仓库里往往已经有一份对的写法。**
10. **「0 条」与「0 包」差点混用**：第二个窗口 pcap 只有 24 字节文件头（**0 包**），
    那轮接收端的「0 条」**根本不能当结论**。同一条判据昨天靠 161/162 对照救过一次，
    今天差点第三次栽进去。**规矩：窗口内先确认有包进来，再谈拒绝原因。**

## 是否已回写 V7

**是。** 本轮共回写 V7 §15.10.1.3（engineID 现值订正框）、
§15.10.1.4（目的地类型限定框 + 傍晚的 A/B 两臂补记，含 B 臂判据退化那条）、
§21.6.3（`trap` 的 undo 截断规则只读探针预判，本轮真机证实）。
`dedup_check.py` 退出码 0。`test_trap_usm.py:31` 的注释过期项列入 B1 批次。

**11-06 追加一（5.1 / 5.2 / 5.3，`ifLastChange` 与轮询延迟）**：回写 V7 §4.3 三处——
① 换算式加逐台常数 `K`（并声明它与 §2.2 的 `K_i` / `K(P)` 无关）；② ~~「换算时刻与人工操作吻合」~~ 与
~~「精确到 0.01 秒」~~ 划掉，收窄成「**分辨率 0.01 秒、绝对时刻需逐台标定 `K`，未标定只给相对量**」，
新增「★ 换算式的逐台偏差 `K`」与「★ 轮询延迟的实测数（V7:1273）」两个框；③ 显式记下**该列代码未接线**
（`IF_LAST_CHANGE` 常量没人 walk、`if_change.py` 只被自己的单测引用、`switch_ports` 无列）。
同一句「精确到 0.01 秒、完全不依赖 Trap」在 **§15.10.1** 与 **§22.2** 也各出现一次，三处一起改（V7 行号会漂，按锚文本定位）。
`dedup_check.py` 退出码 **0**（按 `--max-diff-blocks 11` 跑：本次 7 块 + 11-05 那轮未提交的 3 块，被替换的 8 行逐条都是旧版原文）。
**另改 `backend/netpulse/if_change.py` 的模块说明**（「两个坑」→「三个坑」，补 `K` 那条）——**换算器逻辑一行未改**。

**11-06 追加二（§六，trap 端到端）**：**未回写 V7**，因为归因还差一次 B2-0 定因，
现在写进去会留下一版半对半错的结论。**待写清单已列在 `test/2026-11-05-trap-plan/NOTES.md`
「是否已回写 V7」的 11-06 追加 1–6 项**（§15.10.1.4 归因更正 + 撤销「目的地类型候选已排除」+
`Trap-PDU` 那一格收窄 + §21.6.5 前置判据补两项 + 接收端未定因立档 + `test_trap_usm.py:31` 过期注释）。
**本轮产品代码零改动**；设备侧留下三行 trap 配置——`target-host` 那行是我发的、可干净撤销（已验过一次），
另两行是人工补的，**不在本期撤销范围内**。
