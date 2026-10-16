# 离线开发前的数据补采：P0（真机原始 varbind）与 P1（离线夹具化）

- 日期：**2026-10-16**。起因是 `test/2026-10-14-gap-list/NOTES.md` 里那条**唯一未执行的必采项 N5**，
  以及一次对「已落盘数据到底够不够离线开发」的盘点。
- 结论回写情况：**已回写** `gap-list/NOTES.md`（新增第十节）、`CHANGELOG.md`、
  `backend/tests/fixtures/README.md`；**V7 已改**（用户确认「按推荐的执行」）：
  **§15.10** 新增 15.10.1.2 / 15.10.1.3 并改写第 5 条、**§21.6.2** 加更正框（`snmp_engine_id`
  改成「两条路线都要留着」）、**§21.6.5** 步骤 3 / 5 / 6 三处。
- 产品代码只新增**三个默认不生效的出口**（见 §五），周期采集与主动探测行为不变。
- **本目录同时产出了一条要回写 V7 的实测事实**（见 `CHANGELOG.md` 「C2 第一步」）：
  `dot1dTpFdbPort` 的索引是**纯 MAC6（6 段）**，**与 RFC 1493 说的 7 段不同**，
  三台真机逐值对拍零例外。**V7 尚未回写这条**——它是 §4.3.4「标准表路径」的实现前提，
  下次整理 §4.3 时应一并补上。

---

## 一、为什么现在还能采

盘点时先探了连通性（只发一次 GET/台）：**77 台在库，抽测 6 台里 5 台在线**，
所以 P0 那几项「断连后永久拿不到」的采集赶在窗口关掉之前做掉了。

| IP | id | 结果 |
|---|---|---|
| 192.127.241.27 | 3172 | ok（56813） |
| 192.127.241.26 | 111 | ok（2011） |
| 192.127.241.12 | 320 | ok（56813） |
| 192.127.8.10 | 362 | ok（56813） |
| 192.127.241.53 | 2799 | ok（56813） |
| 192.128.241.177 | 2877 | **no_response**（离线，不是不采） |

---

## 二、P0-1 ~ P0-4：原始 varbind 无损落盘（纯只读）

`collect_raw_varbinds.py`，15 台 + 1 台试采，**16 份 / 2.9 MB**，落 `raw/`。
目标选取按 A6 的拓扑出度排名（邻居多的优先），覆盖 **10 种固件**与两棵私有子树。

| 通道 | 结果 |
|---|---|
| 接口表 6 列 | 13 ~ 83 行/台，**全台有数据**（此前全网只有 id=111 一台） |
| ARP 4 列 | 2 ~ **513** 行/台，四列**行数逐台相同**（同一索引空间） |
| LLDP rem 七列 | 12 台有邻居，**87 行**；`.27` 只有 2 行，故另选了 819/2894（各 13 行） |
| LLDP loc 两列 | **15 台里 14 台 0 行**（`.27` 的原因见 §三.3）——⚠ **2026-10-17 订正：822（V100R006C05）实际有 9 行**，见 §十 |
| VLAN 名 | **193 行有内容**（此前只有 111 一台、4094 行全空） |
| PVID | 逐台 7 ~ 74 行 |
| Q-BRIDGE FDB | 全 0 行，与 A1 的「表在但空」一致 |

### 三条落盘时才暴露的结论

**2.1 历史 ARP 标签是错的（OID 值当时是对的）**
`RFC1213-MIB` 原文里 `ipNetToMediaEntry` 的子列是
`IfIndex(1) / PhysAddress(2) / NetAddress(3) / Type(4)`。
`snmp_raw_trimmed.json` 与 `collect_snmp.py` 把 `…4.22.1.3` 标成 `ipNetToMediaIfIndex`，
**按原文那是 NetAddress（4 字节 IP）**，真正的 IfIndex 是 `…4.22.1.1`（整数）。
实测印证：`…1.2` 的值是 6 字节 MAC（`3cc786d87450`）、`…1.3` 是 `IpAddress`（`c0a801fd`）、
`…1.1` 是整数 4/114。
**这是本仓库第四次同款「标签错」**（前三次见 gap-list 第八节）。

**2.2 之前 raw 里的乱码是客户端造成的，不是设备**
`walk_column` 返回的是 `str(value)`，对 `OctetString` 有损。
所以历史文件里那些 `<Çª` / `Ä¸´Tgp` **不是设备乱码**。
为此给 `walk_column` 加了可选 `row_sink`，每行同时落
`hex`（权威）、`text` + `text_encoding`（**猜的**）、`int`、`pretty`。
例如 `lldpRemChassisId` 第二行 `hex=c4b8b4546770` 是 GBK 编码的设备名，
`text` 解成可读中文——**离线解码应以 `hex` 为准**。

**2.3 Q-BRIDGE 两列的名字在原文里不是那两个名字**
`Q-BRIDGE-MIB` 原文：PVID 列叫 **`dot1qPvid`**（**没有 `dot1qTpPvid`**），
出端口列叫 **`dot1qVlanCurrentEgressPorts`（复数）**。
**两处 OID 值都是对的，错的是名字**——与 ARP 那三条正好相反。
所以本轮有两类错，方向不同，值得分开记：
「**OID 值错**」（自己算错子列号）与「**标签错**」（值对、名字不对）。

---

## 三、P0 采集中途自己踩的五个坑（都在「先查探针」这一侧）

**3.1 ARP 三列 OID 整体错位一格** —— `verify_oids.py` 拿项目自己的解析器
（`resolve_oids.py`，直接解析 `vendor/mibs` 原文）逐条对，拍出 3 处 DIFF。
**没有这一步就会把这三条带进夹具**，而它们看起来完全合理。

**3.2 `resolve_oids.py` 对 `dot1qTpPvid` 返回 `None`** —— 第一反应是「OID 写错了」，
去 grep 原文才发现是**名字不存在**。**返回 `None` 有两种含义（不存在 / 没解析出来），
必须分开**，否则会把「标签错」误判成「OID 错」。

**3.3 `lldpLocPort*` 0 行 ≠ 设备没这张表** —— `.27` 的读视图里只单独加了
`lldpRemEntry`（running-config 第 239 行，掩码 FFC0），
而 LLDP 的根 `1.0.8802` 不在 `internet`(1.3.6.1) 之下，`lldpLocPortTable` 不在视图内。
**这与 2011 子树那次正好相反**——那次是「不是视图限制，是 agent 没实装」。
判「表在不在」要用 GETNEXT 看落点，**不能拿 0 行反推**。
（顺带查出我写的 `lldp_loc_4` 标签错：`.3` 才是 `lldpLocPortId`。）

> ⚠ **2026-10-17 订正：上一条只对 `.27` 成立，不能推广成通用形态。**
> **822（V100R006C05 / S3050 类）`lldp_loc_3` / `lldp_loc_4` 各有 9 行**
> （`completed=true` / `stop_reason=end_of_column` / `crossed_mid_walk=0`），
> 即老固件上没有这个读视图限制。详见 §十。

**3.4 生成器解出 0 行却不报错** —— `rounds_sequence_observed` 第一版报 `rows=0`，
而自检照样通过。原因是我把 `values` 元素当字符串切（它其实是 `[oid, value]` 列表），
且按键名而非 `oid_base` 取列（111 的 `fdb_port_private` 装的其实是 BRIDGE 兜底列，
索引 7 段、`_decode_l2mam_index` 解不了）。
**已加护栏：列报 `rows>0` 而解出 0 行即报错退出。**
这与 `build_fixtures.py` 里记的 V600 列序那次是**同一个形状**：
「0 行 / 空改动 / 看起来有实际上没有」都不会报错。

**3.5 `sibling_base` 我自己编了一列，OID 比目标列小** ——
GETBULK 按 OID 序返回，混进来的东西必须排在目标列**之后**。
核 `HUAWEI-L2MAM-MIB` 原文：`HwdbDynFdbEntry` 九个子列，
**第 4 列是 `hwDynFdbPort`（目标列）**，相邻且更大的是**第 5 列 `hwDynFdbAtmPort`**。
我第一版取了第 3 列 `hwDynFdbVsiName`（更小），被新增的断言当场判出。

---

## 四、P1：离线补齐（不需要设备）

| # | 做了什么 | 关键结果 |
|---|---|---|
| **6** | `perf_per_device.json` 改成**两套口径并列** | 定案口径是 **A4′**（`8/1`）：`Load(P=60)=19.020`；旧 A4（`4/1`）17.962 保留作偏差对照。**夹具原来只有旧口径，等于「夹具在、内容过期」** |
| **7** | 新增 `rounds_sequence_observed.json` | 5 台真机多轮：**2612 三轮 `+29/-4`、`+4/-0`；340 `+13/-22`；2804 `+3/-5`** —— 进出是真的 |
| **8** | 新增 `port_map_columns.json` | 两棵私有映射列 + BRIDGE 兜底两列 + **一份错标样本** |
| **9** | 新增 `getbulk_boundary_synthetic.json` + `test_getbulk_boundary.py` | 把 AGENTS.md 里最高频的「GETBULK 混列」变成回归测试（8 个用例） |

### 4.1 P1-6 为什么是这批里最要紧的一条

2026-10-16 已拍板 `walk_column` 默认改 `8/1`，**定案依据是 A4′ 的 19.020 / `W_rec=28`**。
而夹具里只有 A4 的 17.962，且自带 `bias_warning` 说自己是「下界」。
**离线跑 A3 若直接读夹具，会用一份被自己标注为不可信的过期数据**——
这比「没有夹具」更难发现，因为夹具看起来是齐的。已加断言
`collect.primary == "A4_prime"` 钉住「默认口径是 A4′」。

### 4.2 P1-9 顺带查清的三件事

1. **`crossed_mid_walk` 不是事件数。** `pending_cross` 一旦置位**不复位**，
   一次跨列之后**后面每个本列包各记一次** → 夹具里期望值是 5 不是 1。
   AGENTS.md 那句定义（某包越了列、而后面的包里又出现本列的行）就是这个行为，
   不是 bug，但**这个数字不能当「发生了几次」用**。
2. **游标取不到。** 想在测试里断言「游标落在目标列内」，试了三条路都失败：
   `ot[0].name` / `prettyPrint()` 抛 `SmiError: not fully initialized`；
   `_ObjectIdentity__oid` 连 `__getitem__` 都进不去；`_ObjectType__args[0]` 拿到空元组。
   → 改成让 `walk_column` 自己把 `report["cursors"]` 带出来。
3. **包级原始响应在盘上不存在。** 10-15 那批 raw 存的是 walk 之后的聚合结果，
   包边界已丢。所以那四格**只能合成**：它验代码走没走对分支，
   **不证明设备真会那样回包**。真机侧的事实是另一条且**那一条才是实测**：
   A4 与 A4′ 两轮全网 1540 次 walk 里 `crossed_mid_walk` **恒为 0**。
   **两者不可互相引用为「已验证」。**

---

## 五、改到的产品代码（两个默认不生效的参数）

| 位置 | 改动 | 为什么 |
|---|---|---|
| `walk_column(..., row_sink=None)` | 每命中一行调 `fn(oid, pyasn1_value)`，给出**未 `str()`** 的原对象 | 现有 `rows` 的 `str()` 对 `OctetString` 有损，证据落盘就永久丢字节 |
| `walk_column(..., transport=None, cmd_fns=None)` | 注入点；`None` 时照旧自建 UDP 与真实 import | 「包级边界」离线无从验；`bulk_cmd` 是**函数体内 import**，替换模块属性无效（实测） |
| `report["cursors"]` | 每次发包用的游标 | 「读少了行」的唯一现场证据；正常每个游标都该落在目标列内 |

三项都**默认不生效**，产品路径（周期采集 / 主动探测）行为不变。
**`backend/tests` 由 193 项增至 208 项，全绿。**

---

## 六、P0-5（真机 Trap / INFORM）：**执行了，但没采到 varbind；根因定位到设备侧**

`trap_negative.json` 的 `caveat` 写着：「真机华为交换机发来的 trap 能否被收下
**仍未测（阻塞 §21.6 apply 的 1~5 条）**」。本节按批准方案做了**完全可撤销**的一轮，
**结论是没收到**——但**排掉了六个候选并把根因钉在设备侧**。

### 6.1 做成了什么（都是再次印证 10-14）

| 步骤 | 结果 |
|---|---|
| 配 `snmp-agent target-host inform address udp-domain <本机> params securityname u1 v3 privacy` | 成功，读回 `Port 162 / Type inform / Version v3 / Level Privacy` |
| **`sys-info version` 的 Trap 行联动** | `disable → enable → disable`，**再次印证** |
| 撤销（10-14 实测的截断形态 `… params securityname u1`） | 成功，读回为空 |
| 前后 running config sha256 | `3963c554…` → `3963c554…` **一致**（与 10-14 记录的基线也相同） |

### 6.2 排掉的六个候选（每条都有证据，不是推断）

| # | 候选 | 怎么排除的 |
|---|---|---|
| 1 | 接收端 API 写法 | 10-14 的回环实验用**同一套** `config.add_v3_user` + `ntfrcv.NotificationReceiver` 跑通 F/G/H 三用例 |
| 2 | 反向可达 / 路由 | `ping 192.127.32.20` **5/5 通、1ms**；设备路由表到本机走默认路由 `0.0.0.0/0 → 192.127.241.254` |
| 3 | target-host 配置本身 | `display snmp-agent target-host` 读回逐字段正确 |
| 4 | Trap 版本联动 | Trap 行 `disable → enable → disable` 全程正确 |
| 5 | **抓包工具本身坏了** | **对照实验**：同法抓 **161** 端口得 **107 KB** pcap（我们自己的 SNMP GET 全被捕获）→ 工具有效 |
| 6 | **设备到底有没有发包** | 同法抓 **162** 得 **172 字节**（≈ 只有 pcap 文件头）→ **一个包都没到** |

### 6.3 为什么设备不发（两条真实结论）

**① `IFNET` 里没有 linkUp/linkDown。** `display snmp-agent trap all` 显示：
`IFNET` 的 15 个 trap **全是 CRC 错误 / 流量阈值 / 端口名变更**一类；
接口链路事件实际在 **`RUMNG`**（`FMRuMngRuPortLinkDown` / `FMRuMngRuPortLinkUp`，**默认 on**）。
这纠正了一个容易想当然的前提——「`snmp-agent trap enable feature-name IFNET` 能开接口上下线告警」在这台设备上不成立。

**② admin 层的 `shutdown` 不产生链路事件。**
先用空口 `GigabitEthernet0/0/7`（物理链路本就 down）试：0 包。
再用**物理 up 的** `GigabitEthernet0/0/1`（ifIndex=7，挂终端 `00:2b:67:cf:24:52` / VLAN 321）
做 `shutdown` → 等 6 秒 → `undo shutdown`：**仍是 0 包**。
**合理解释**：admin shutdown 并不切断物理链路，设备侧认为链路没断，因此不上报。
**要产生真实链路事件只能物理拔线**——那超出可自动化的范围，也不该做。

另外 `reset trap`（非配置命令，不写 running config）也**不发 trap**；
配置变更本身（配/撤 target-host）也**不发**（`FMCfgChgNotify` / `entConfigChange` 虽是 on，未被 CLI 变更触发）。

### 6.4 途中自己踩的三个坑

1. **命令视图**（本仓库第 7 次同款「凭印象写命令形态」）：
   第一版在 **user view** 里发 `snmp-agent target-host …`，整条报
   `Error: Unrecognized command found at '^' position.`；
   而 10-14 的脚本有一句 `_send(conn, "system-view")` **才发那条命令**——**它只在 system-view 下被识别**。
   同理 `shutdown` 必须在**接口视图**下，写成 `shutdown <port>` 同样 Unrecognized。
   **两种错误形态可以分辨**：`Error:` 后**有**冒号（`Error:Incomplete…`）= 缺参数；
   **无**冒号（`Error: Unrecognized…`）= 关键字在当前视图不被识别。改用 `send_config_set` 后全通过。
2. **`?` 探针把命令执行了**：`reset trap ?` 返回 `<cr>` 而**没有**打印帮助，命令被真的执行。
   这是 AGENTS.md 早就记过的坑（「`?` 在参数已完整时不触发帮助，而是直接把命令执行掉」），
   **任何 `?` 探针列表都不能包含一条本身就能 `<cr>` 执行的命令**。
   幸而 `reset trap` 不是配置命令，running config 哈希未变。
3. **ifIndex ≠ 端口序号**：我一度按 `ifName` 的 OID 末段当 ifIndex，
   于是以为 `GE0/0/1` 上没有 MAC。实际 `GE0/0/1` 的 **ifIndex 是 7**、`GE0/0/48` 是 **54**。
   **这正是产品用 `port_ifindex` 与 `port_name` 双字段的原因**，脚本里也必须照做。

### 6.5 一条**与现有结论冲突**的发现（必须留给下一轮验）

`.27` 的 `display snmp-agent usm-user` 显示：

```
User name: u1
    Engine ID: 8000DDED033CC786D87450 active
```

而 `display snmp-agent local-engineid` 也是 `8000DDED033CC786D87450`——
**这台设备的 `u1` 绑定了 engineID，且正好等于它自己**。

AGENTS.md 现有结论是「INFORM 的权威引擎在接收方、`createUser` 不需要 `-e`」，
其依据是 10-14 的**回环**实验 F/G/H。**回环里发送端与接收端由同一个 PySNMP 建**，
engineID 怎么配都对得上；**真机上「发送端是华为自己的栈」才是那个没被验证过的变量**。
本轮两种收端设置都试了（不传 / 显式传 `8000DDED033CC786D87450`），
**但因为设备一包都没发，这一条无法判定**——**既不能证实也不能证伪 AGENTS.md 的结论**。
⚠ 照 AGENTS.md 的要求：**这条必须写成待验，不得写成已推翻，也不得写成已验证。**

### 6.6 对 §21.6 的影响（**已回写 V7**，2026-10-16 用户确认「按推荐的执行」）

§21.6 apply 的前置「先收一条真机 trap 验证链路」**在这台设备上无法验证**——
不是因为接收端不行，而是**这台设备在非物理拔线的前提下不产生任何 trap**。

**V7 改了三处**：

| 位置 | 改动 |
|---|---|
| **§21.6.5 步骤 6** | 加门禁说明：**读回三项对上只证明配置侧**，`applied` **不得被解读成「链路已通」**；端到端确认必须单独做一个「制造真实事件 → 等一条通知 → 核对 varbind」的动作，**在替代方案定下来之前不得写成 apply 的通过条件** |
| **§21.6.5 步骤 3** | 原来「`snmp_engine_id` 为空 → `refused`」**与 §21.6.2 直接冲突**——按原写法会让**全网在册设备因为这一列为空而 refused**。改成按路线分支（INFORM 下不构成 refused；TRAP 路线不变） |
| **§21.6.5 步骤 5** | 原来「下发 `target-host` 与 `trap enable` 两条」**与 §15.10.1 第 3 条已实测结论冲突**（Trap 行随 target-host 自动联动），且 `trap enable` 会留**不可撤销的 `undo` 残留**，而 `IFNET` 里根本没有 linkUp/linkDown。**改为只下发 `target-host` 一条** |

**另两处**：§15.10 新增 15.10.1.2（不发包的根因）与 15.10.1.3（`u1` 绑定 engineID，**标为待验**）；
§21.6.2 加更正框，把 `snmp_engine_id` 的状态从「只服务 TRAP、INFORM 走通即可撤」
改成 **「两条路线都要留着」**——**这是本轮唯一改变了「撤列时机」的设计决定，撤销它就要重做 15.10.1.3。**

**替代方案仍未定**：换一台能制造事件的设备，或用会触发 `warmStart` 的手段
（`save` / 重启 SNMP agent）——**两者本轮都没做**，前者需要新设备。

> ⚠ **2026-10-16 14:00 补强（`test/2026-10-17-p0-plan/`）**：
> **物理拔线已经做了，它也不发 trap**，所以上面「前者需要新设备」从「可能」变成 **确定**。
> 四层设备侧证据一致（`Inform-PDU sent = 0`、per-host `sent 0`、待发队列 0、
> 抓包 162 零个包而对照 161 有 1240 个），
> **接收端 / 路由 / USM / 版本联动 / 特征关联 / 事件有效性六个方向全部排除**。
>
> ⚠ **同时纠正本节的一条方法错误**：本节把
> 「`display snmp-agent trap log` / `buffer` / `history` 三条全 `Unrecognized`」
> 读成「这台设备没有 trap 历史缓冲」——**那是探错了层级**。
> 真正的命令 **`display snmp-agent inform`** 与 **`notification-log`** 在
> `display snmp-agent ?` 这一级（不是 `trap` 那一级），
> 而 **`Inform-PDU sent` 这个核心计数器就出自 `display snmp-agent statistics`**。
> **「试了几个名字都 Unrecognized」推不出「没有这个功能」。**
> V7 已记为 §15.10.1.4。

---

## 七、P2：永久接受，不采

| 项 | 为什么不再花窗口 |
|---|---|
| A1 余项（Q-BRIDGE「有行」样本） | 全网 75 台判定为「表在但空」，本批固件上不存在 |
| A2（其他固件写入行为） | 唯一可写设备 `.27` 的三条 `isolate-port vlan` 全 `Wrong parameter`；白名单按 §5.2 方向② 保持空 |
| A5（>5000 条 FDB） | 实测最大 513 行（本轮 406 台），且已证耗时不由行数决定，不可外推 |
| A7（ARP VLAN context） | 需两台 L3 同持一个 MAC，造样本要写配置 |
| E5 / E6 / E7 | 写入实验已被 `.27` 残留污染；阻断后重投与真实上联链路均未验 |
| AES-192 / AES-256 | 改 `usm-user` privacy mode，改坏即断采集，而 `.27` 是唯一可写设备 |
| 56813 侧的 V600 8 段索引 | 本批 56813 组只有 V200R021/R022，8 段只在 2011 侧 V600 上出现过 |
| **E8 第 5 条（配置模式下设备是否发 trap）** | **本轮间接证伪了一半**：配置变更（配/撤 target-host）**不发 trap**。但「设备在配置模式下不发 trap」与「本台不发 trap」是两件事，仍需专机验 |

**本轮新增一条**：P2 里「全网最大 FDB 行数」由 **434** 更新为 **513**（本轮 406 台），
但结论不变——**仍然没有 >5000 的设备，且耗时不由行数决定**。

---

## 八、离线开发现在够不够

| 要写的东西 | 数据够不够 |
|---|---|
| MAC / FDB 取数与解码 | ✅ 9 段 + 8 段 + 真机多轮演进 |
| 端口映射（桥端口号 ↔ ifIndex） | ✅ 两棵私有 + BRIDGE 兜底，且有错标样本防呆 |
| LLDP 解析 | ✅ 87 行九列 + 二进制 PortId（`002b67cf2452`，需按 subtype 解） |
| ARP ↔ 网关选择 | ✅ 逐台四列齐备，index = `ifIndex.IP` |
| 接口表 / 端口双字段 / `suspect_cascade` | ✅ 13 台 × 13~83 行，含 `NULL0` / `MEth0/0/1` / `Vlanif241` |
| §5.5 隔离预检的 VLAN 判定 | ✅ **193 行有 VLAN 名**（此前 0 行有内容） |
| GETBULK 包边界 | 🟡 **合成**（真机 `crossed_mid_walk` 恒为 0，无包级原始响应） |
| 周期采集 worker / 结算 / A3 仿真 | ✅ `perf_per_device.json` 已换成定案口径 |
| Trap 接收侧与防自激环 | ❌ 仍只有回环，**见 §六** |
| 阻断闭环 / trunk / 重启回退 | ❌ E5 / E6 / E7 未验（永久接受，需新设备） |

---

## 九、复查依据

- 真机证据：`raw/*.json`（16 份）与 `raw/index-*.json`；试采那份在 `trial/`（列名已旧，勿混用）。
- OID 出处：`vendor/mibs/huawei/{RFC1213-MIB, Q-BRIDGE-MIB, HUAWEI-L2MAM-MIB, LLDP-MIB}`，
  逐条用 `verify_oids.py`（复用 `resolve_oids.py`）核过；LLDP 九列由
  `backend/tests/test_lldp_columns.py` 对 IEEE 802.1AB-2005 原文守。
- 夹具：`backend/tests/fixtures/`（12 份），生成器 `build_fixtures.py`，
  重新生成只跑那一个脚本。
- 回归测试：`backend/tests/test_getbulk_boundary.py`（8 项）、
  `test_fixtures.py` 的 `PerfDistributionTests` 与 `NewFixtureTests`。

---

## 十、2026-10-17 订正：LLDP loc 不是全网 0 行

**谁改的**：离线开发数据盘点时对盘上原始产物做核查（计划见 `test/2026-10-17-p0-plan/`）。

### 10.1 事实

`raw/index-20261016-090617.json` 里 **822（V100R006C05，S3050 类）
`lldp_loc_3` 与 `lldp_loc_4` 各 9 行**，其余 15 台为 0。
`raw/20261016-090617-822.json` 原文：

| 列 | 判据 | 值 |
|---|---|---|
| `lldpLocPortId`（`…3.7.1.3`） | `completed` / `stop_reason` / `crossed_mid_walk` | `true` / `end_of_column` / `0` |
| 同上 | 值 | `Ethernet0/0/1`~`Ethernet0/0/8` + `GigabitEthernet0/0/1` |
| `lldpLocPortDesc`（`…3.7.1.4`） | 值 | 同上 8 条 + **`to_241.73\|10-1#2F_SBJ@GE11`** |

`completed=true` 且 `crossed_mid_walk=0` → **是真的读到了 9 行，不是残表、不是混列。**

### 10.2 错在哪

§二 表格与 §3.3 把 0 行当成本批固件的普遍形态。**§3.3 的解释（`.27` 读视图只纳入
`lldpRemEntry`，LLDP 根 `1.0.8802` 不在 `internet` 之下）只对 `.27` 那台成立**——
V200R022C00SPC500 有 SNMP 读视图机制，V100R006C05 上没有这个限制。

**把单台设备的配置形态推广成全网形态，就是本仓库第 8 次同款「先查探针」的变种**：
探针读的是 15 台，结论写成了「这张表 0 行」，而第 16 台没被算进去。

### 10.3 影响

- 离线写**本地端口解码不是「缺数据」**，1 台 9 行够写解码与测试。
- **不够**写「本机 loc ↔ 远端 `lldpRemPortId` 对齐」（需更多台），列入 P1-6。
- 连带订正 `test/2026-10-15-oid-closure/lldp_columns_crosscheck.md`：
  「`lldpLocPortTable` 读不到 → `localPortNum` 只能从列 9 的 OID 索引解析」
  需限定为**本批多数设备**。

### 10.4 ⚠ 顺带撤销一条同源错误判断

盘点时还说过「`lldpRemTimeMark`（`…4.1.1.1`）16 台全 0 行，是数据缺口，
若代码用第 1 列判表存在会全判错」。**这句话错，已撤销。**

V7 §12 早已写明：`lldpRemTimeMark` / `lldpRemLocalPortNum` / `lldpRemIndex`
在 IEEE 802.1AB-2005 原文里标 **`not-accessible`，是索引不是数据列**，
且明写「**与真机 `rows=0` 吻合**」。→ 真机 0 行是**符合预期的正确行为**，
不是缺口，也不可能被用来判「表在不在」。

**教训**：`not-accessible`（索引列）、「设备不实装」、「读视图挡掉」
**三者现象都是 `rows=0`，必须分开记**。
而 `lldpLocPortId`（`…3.7.1.3`）是**有行的数据列**——
**不能拿 rem 表的 `rows=0` 去推 loc 表的 `rows=0`**，§3.3 那个推广正是这么错的。