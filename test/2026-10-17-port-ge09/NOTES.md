# 2026-10-17 `.26` 的 GE0/0/9 交作测试口 —— 只读实测与后续计划

- 日期：2026-10-17。初稿只做**只读**探查；15:50 追加**档 A / 档 B**（写入类实测）；15:56~16:03 追加**档 C**（`isolate_vlan` 命令形态与 PVID 变更实测）。
- **回写状态**：档 A/B/C 的结论**已回写 V7 §15.9.1、§15.9.2（两节新增）、§十五 的 A2 分类、§5.6 第 2 条、§九（订正命令语法）**。
  档 D（执行器）、档 E、档 F **尚未执行、未回写**。
- 本机 → `.26` / `.27` 的 22 均通；达梦 127.0.0.1:5236 通（容器 `dm8-NetPulse` 与 `netpulse-redis-1` 本轮才起）。

## 一、盘查到的硬事实

### 1.1 `.26` 是什么

| 项 | 值 | 来源 |
|---|---|---|
| `switches.id` | **111** | 库。按 `ip_address = '192.127.241.26'` 精确定位 |
| 库里登记名 / 设备 `sysname` | `241.26\|4#3F_ICN`（两者一致） | 库 + `display current-configuration \| include sysname` |
| 型号 | **S5720-52P-LI-AC** | 库 + `display version`（`ES5D2T52S006`，MAC `c4b8-b454-6770`） |
| 固件 | **V200R010C00SPC600**（VRP 5.170） | 库 + 设备 |
| `mac_source` | `snmp_l2mam` | 库 |
| `snmp_profile_id` / `ssh_profile_id` | 152 / **151** | 库 |
| engineID | `800007DB03C4B8B4546770` | `display snmp-agent local-engineid` |
| 上联 | **GE0/0/52** → `241.254\|10-1#HJ` XGE0/0/3，STP ROOT，默认路由 `0.0.0.0/0 → 192.127.241.254`（Vlanif241） | `display lldp neighbor brief` / `display stp brief` / `display ip routing-table` |
| **running-config 基线 sha256** | **`0b634be863bf754673c5df90990292abad7247e1f8b18ad32d03a6dd6f58c5ab`**（257 行） | 三轮只读各取一次，**三次逐字节相同**。⚠ **15:46 已作废**，见 §五.1 |

### 1.2 `GigabitEthernet0/0/9` 交作测试口前的现状

| 项 | 值 |
|---|---|
| PHY / Protocol | **up / up** |
| 描述 | `----------------------> xumai-SXF-box` |
| 配置 | `port link-type access` + `port default vlan 321` |
| **FDB** | **1 条**：`002b-67cf-2452 321/-  GE0/0/9  dynamic` |
| **LLDP 邻居** | **1 个**，`Neighbor Dev = -`、`Neighbor Intf = 002b-67cf-2452`、`Exptime(s)=3021`，即**在线** |
| 流量 | 最近 300 秒 in 1288 bps / out 2768 bps，**各 1 pkt/s**；累计 in 13,219,724 包 |
| 最后物理 up | **2026-10-17 10:32:47**（最后 down 10:32:42） |
| 速率 | 1000M FULL，自协商 ENABLE |
| `port-isolate` | **配置里一条都没有**（`display current-configuration \| include isolate` 空） |

> **所以这个口不是空口**：它下面挂着一台正在使用的笔记本，**2026-10-17 上午刚从别处挪过来**。
> 2026-10-17 15:26 用户确认「可以断，就在这个口上做写实验」。

### 1.3 `.26` 上其它 UP 口（**一律禁碰**）

| 口 | PHY | 描述 | 备注 |
|---|---|---|---|
| GE0/0/1 | up | `ChenNian` | VLAN 321 |
| GE0/0/4 | up | `chennian` | VLAN 321 |
| GE0/0/6 | up | `songchaoyang` | VLAN 321 |
| GE0/0/7 | up | `scy_SXF-BOX` | VLAN 321，FDB 有 `2497-ed1c-3fcc` |
| **GE0/0/8** | up | **`-------------------->xumai-use-for-test`** | **LLDP 邻居 `test` / GE0/0/48 —— 就是测试机 `.27` 的接入口**。描述写着 `use-for-test`，**极易与 GE0/0/9 混为一谈** |
| GE0/0/10 | up | `----------------------> liusheng` | VLAN 195，**inErrors 17245** |
| GE0/0/12 | up | `--------------------> xumai` | VLAN 321，FDB 有 `60cf-8483-086a` |
| **GE0/0/52** | up | — | **到 241.254 的唯一 trunk 上联，STP ROOT，VLAN 321 的 tagged 口。断它＝断全网** |

`display mac-address vlan 321` 只有 4 条：GE0/0/9、GE0/0/7、GE0/0/12、GE0/0/52 各一。
全设备 FDB 371 条。**VLAN 321 是本机的管理 VLAN**，承载 `.27` 的接入口和到 241.254 的上联。

### 1.4 顺带查到的库现状

- 26 张表（对上 V7 §7.2 的 26 张清单）。在册交换机 77 台，固件 **12 种**。
- **`BLOCK_RECORDS` / `PORT_CONFIG_SNAPSHOTS` / `DETECTION_EVENTS` / `BLOCK_POLICIES` / `SWITCH_PORTS` / `SWITCH_SVIS` 全 0 行** —— 采集与阻断尚未在开发库跑过一轮。
- `DEVICE_LOCATION_HISTORY` 17 行（离线回放留下的）。
- **⚠ `switches` 表里没有 `SNMP_ENGINE_ID` 列**。`sql/dm8/007_snmp_engine_id.sql` 写了建表脚本，
  但**开发库没执行**，所以 `models.py` 的 `Switch` 没有这列是「与表一致」，不是漏写。
  顺带纠正 CHANGELOG 2026-10-15 那条「真机 engineID 样本入库」—— **值确实取到了（`800007DB03C4B8B4546770`），但没进这张表**。

### 1.5 本轮踩的探针错（第 6 次同款，先查探针）

第一轮跑 `display mac-address | include GigabitEthernet0/0/9` 返回 **0 行**，
而同一次会话里该口明明有 LLDP 邻居、有流量。**错在那张表的 `Learned-From` 列用短格式 `GE0/0/9`**，
拿全名去 include 一个字都匹配不上。第三轮换成短格式立刻拿到 1 条。

> **0 行是探针错，不是「这个口没有 MAC」。** 下次不要先怀疑设备。
> 反过来也提醒：`display interface brief \| include description`（第二轮）返回 0 行，
> 因为 `display interface brief` 的输出里**没有 description 列**——要查描述得用
> `display interface description`。两条同款：**先用对命令，再读结果。**

### 1.6 `.27` 当前状态

`.26` 的 LLDP 看到 `test`（GE0/0/8 ↔ `test` GE0/0/48，Exptime 119s），
但 2026-10-17 15:26 从本机测 `.27` 的 **22 端口不通**。
**2026-10-17 15:33 用户答复：`.27` 已调通，可继续作为测试交换机。**
→ 本轮没验它，计划里留成第一档的确认项。

## 二、这个测试口能带来什么（为什么值得做）

1. **它是第二个固件的写入实测机会。** `.27` 是 `V200R022C00SPC500`，`.26` 是 `V200R010C00SPC600`。
   V7 §十五 的 **A2「其他固件的写入行为」** 此前因为「只有一台可写设备」被归进**永久接受**——
   本轮就是把它从永久接受里捞出来的机会。
2. **它能把 `ISOLATE_VLAN_CONFIRMED_FIRMWARES` 从空集变成非空。**
   现在这个集合**是空的**（`checks.py:47`），意味着全网 77 台的 `isolate_vlan`
   **一律降级成 `shutdown`（断链路）**。测出一条实测支持的固件就是解开一个锁。
3. **它是一次真实场景的阻断演练。** GE0/0/9 上有 1 个真实终端、单口 MAC 数远低于
   `suspect_cascade` 阈值，按 §5.2 它就是合法的 `role='user'` 阻断候选。

### ★ 但要先认清一件事：一次实验解不开一个「族」

`enforce_plan.firmware_supports_isolate` **按固件串精确匹配，明确不做前缀/通配**
（`enforce_plan.py` 的注释写了理由：通配会把一份实测结论扩到没测过的固件上）。
所以即使在 `.26` 上测出隔离命令、入册 `V200R010C00SPC600`，**也只解 1 台**——
全网分布是 12 种固件 77 台（`V200R021C01SPC200` 26 台、`V200R021C10SPC600` 20 台、
`V200R022C00SPC500` 9 台……）。

**入册是「12 族 × 每族至少 1 台」的采样任务，不是一次实验。** 不要把两件事混成一句「已支持」。

## 三、复盘：本轮做对了什么

- 按 `ip_address` 精确定位（不用 `ssh_profile_id=151`——那是 **76 台共享**档案，
  2026-10-14 已因为按它定位而在一台生产设备上误进过 `system-view`）。
- sysname 护栏：连上先比 `241.26|4#3F_ICN`，不符立即断开。
- **三轮各取一次 running-config 哈希，三次逐字节相同** —— 只读探查没有副作用，这一条可证。
- 只发只读命令，不进 `system-view`，不 `save`。
- 口令不出现在输出、不落盘。

## 四、复查依据

- `probe_readonly.json` / `probe_readonly_2.json` / `probe_readonly_3.json`（三轮原文）
- `00_readonly_probe.py`（查库 + 第一轮）、`01_more_readonly.py`（第二轮）、`02_descriptions.py`（第三轮）
- `03_db_inventory.py`（库盘点）
- 计划见同目录 `PLAN.md`

## 五、档 A / 档 B 执行结果（2026-10-17 15:46 ~ 15:51）

### 5.1 进入实验前哈希就变了，先归因（护栏生效的一次实例）

15:26 的初测基线 `0b634be8…`（257 行），15:46 取到的是 `5ee91374…`（**258 行**）。
按「哈希清不掉就停止所有写动作」**没有立刻下发**，逐段比对 70 个非空配置段，定位到：

```
GE0/0/8  原：port link-type access  +  port default vlan 321
         现：port link-type trunk
             undo port trunk allow-pass vlan 1
             port trunk allow-pass vlan 93 177 179 189 to 193 195 241 300 to 301 321
```

**是用户为调通 `.27` 所做**，不是设备漂移也不是探针错。旁证：`display version` 显示
uptime 7h3m（20 分钟前是 6h41m），**期间没有重启**；`display logbuffer | include CONFIG` 无相关记录。

> **教训**：不查就直接下发，「哈希没回到基线」会被归因成实验失败，
> 而真正的原因在旁边。**护栏不是形式**——它拦住的是一次误判，不只是一次误操作。

**新基线：`5ee9137401ee58f9769859e92c31d15b9260b2cd11b902e04be0b94b0324c419`（258 行）**

### 5.2 档 A 的结果

| 项 | 结果 |
|---|---|
| A1 哈希 | 见 5.1，已归因 |
| A2 `.27` | **已调通**。sysname `test`，哈希 `dc87191d01820d7e9bd3aaf366e56a0e39ae87a0b6fe801f0a65226396a082ff`（275 行），**它自己的实验口 `GE0/0/1` 是 down/down 空口**（access + vlan 321） |
| A3 写前四份原文 | 已留在 `a_baseline.json`：端口配置 / FDB（1 条）/ LLDP / 接口详情 |
| A4 SNMP 基线 | **ifIndex = 13**；`sysUpTime=2557010`；`ifOper=1`；`ifAdmin=1`；**`ifLastChange=645589`** → 变化在 19114 秒前（≈5h18m），与 CLI 的 `Last physical up 10:32:47` **互相印证** |

### 5.3 档 B 的结果：15:50:59 → 15:51:53，54 秒，**16 项判据全过**

| 步 | 判据 | 实测 |
|---|---|---|
| B0 | 前置哈希 == 新基线 | `5ee91374…` ✓ |
| B0b | SNMP ifAdmin/ifOper = 1 | ✓ |
| B1 | `shutdown` 回显无 `Error:` | ✓ **首次下发无任何提示行** |
| B2 | 配置出现独立 ` shutdown` 行 | ✓ `admin_shutdown=True` / `link_type=access` / `access_vlan=321` |
| B3 | PHY = `*down` | ✓ `*down down` |
| B4a | LLDP 该口行消失 | ✓ |
| B4b | FDB 无 `002b-67cf-2452` | ✓（**用短名 `GE0/0/9` 匹配**） |
| B4c | SNMP `ifOper=2` | ✓ `ifAdmin=2` / `ifOper=2` / `ifLastChange=2555373` |
| B5 | 幂等 | ✓ `Info: Interface GigabitEthernet0/0/9 has already been shutdown.`（**`Info:` 级，不是 `Error:`**） |
| B6 | 哈希已变 | ✓ `eaf3c3dd16127307…` |
| B7 | `undo shutdown` 无 `Error:` | ✓ |
| B7b | 配置已无 `shutdown` | ✓ |
| **B8** | **四项恢复：PHY / SNMP / FDB / LLDP** | ✓✓✓✓ **首轮轮询（10 秒）即全过** |
| B9 | 哈希回到基线 | ✓ `5ee91374…` 逐字节 |
| B9b | 流量恢复 | ✓ in 4496 bps / out 7352 bps，2 pkt/s |

**兜底检查**：`final_admin_shutdown=False` / `final_sha_matches_base=True`。

**阻断时长 = 3078 ticks = 30.78 秒**（`2558451 − 2555373`）。TimeTicks 是 **1/100 秒**。

### 5.4 本轮新增的 3 条探针错（第 6~8 次同款）与 1 处纪律失误

1. **`walk_column` 的 `rows` 里第一项是完整 OID**（`1.3.6.1.2.1.2.2.1.2.13`），不是裸索引 `13`。
   拿它当索引再拼一次 OID → `No Such Instance`——**看着像设备没这列，其实是我拼错了**。
2. **PySNMP 的 varbind 是 `VarBind(oid, value)`：`vb[0]` 是 OID，`vb[1]` 才是值。**
   `int(vb[0])` 抛 `TypeError`，**若被 `except` 吞掉，四个值会一起变成 `null`，
   而设备回的是正常的 `= 1` / `= 645589`**——静默吞异常把「取值错」伪装成「没采到」。
   仓库里 `probe_fdb_getnext.varbind_value()` 早就写的是 `varBinds[0][1]`，**该先查没查**。
3. **同一台设备两张表两种端口名格式**：`display interface brief` 表头是**全名**，
   `display mac-address` 的 `Learned-From` 是**短名**。拿错格式得到的 **0 行与「表就是空的」无法区分**。
   本轮第一次写 `| include GE0/0/9` 查 brief 拿到空行，第二轮改回全名才有输出。
4. **纪律失误（自查）**：追查哈希时把 `display current-configuration` 全文原样落盘，
   **带着 4 行设备侧密文**（`radius-server shared-key cipher` / `local-user admin password irreversible-cipher`）。
   VRP 的 `cipher` 形态**可解密**。已补脱敏后重落盘并复验（`%^%#`、`$1a$` 出现 **0** 次）。
   **读回类证据落盘前一律过脱敏**，别等写完再想起来。

### 5.5 档 C 的结果：查出一处**必须订正的命令语法错误**

**§1.6 前置已查**（AGENTS.md 强制前置）：isolate 语义在 §1.6 表内十二个项目里唯一的可参照实现是
**PacketFence `_setVlan`（把 access VLAN 改成策略 VLAN）**，**借语义不拷源码（GPL-2.0）**；
其余项目要么只读、要么不碰设备配置。**「VRP 上的隔离 VLAN 命令」无现成做法，本档自写探测。**

| 探针 | 回显 | 判读 |
|---|---|---|
| 接口视图 `port ?` | 11 个 `port ` 关键字：`bridge` / **`default`** / `description` / `discard` / `link-flap` / `link-type` / `mux-vlan` / `negotiation` / `priority` / `vlan-mapping` / `vlan-stacking`。末尾 `Error:Incomplete command found at '^' position.` | **没有 `access`**；且该层确实不完整（**没有执行任何东西**，哈希 unchanged） |
| **用户视图 `display port-isolate ?`** | **`group  Port isolate group`** | 存在端口隔离组 |
| 用户视图 `display isolate ?` | `Error: Unrecognized command found` | 无 `isolate` 命令族 |
| 用户视图 `display qos ?` | 正常列出 6 个子命令 | **对照组**：证明 `?` 探针本身工作正常 |
| 接口视图 `port access ?` | **`Error: Unrecognized command found at '^' position.`** | **V7 §九 写的命令不存在** |
| 接口视图 `port default vlan ?` | **`INTEGER<1-4094>  VLAN ID`** | 正确命令 |

**★ 订正：V7 §九 写的 `isolate_vlan` 命令 `port access vlan N` 是**思科 IOS `switchport access vlan`
那一族的语法**，华为 VRP 的是 **`port default vlan N`**。
**之所以一直没被发现**：§七 快照解析、§5.6 字段名、设备上真实配置行**全都是 `port default vlan`**，
这一行与全文本来就自相矛盾，只是没人拿它上真机验过。
**后果不是笔误级别**——Netmiko 对不存在的命令**不抛异常**，照原句实现会把失败判成成功。

**C3 实测 `port default vlan 177`（已存在、FDB 0 条、无 SVI），17 项判据全过**：

| 步 | 判据 | 结果 |
|---|---|---|
| C3-1 | 回显无 `Error:` | ✓ |
| C3-2 | `access_vlan` = 177 | ✓ |
| **C3-3 ★** | **`ifOper=1`、`ifAdmin=1`、PHY 仍 `up`、配置里无 `shutdown`** | **✓ 四项全过** |
| C3-4 | 目标 MAC 的 FDB 条目换到 VLAN 177 | ✓ |
| C3-5 | 哈希已变 | ✓ `f45970ae…` |
| C3-6~8 | 改回 321 无 `Error:`、`access_vlan` 回 321、**哈希逐字节回基线** | ✓ |
| C3-9~10 | MAC 回 VLAN 321、`ifOper=up`、流量恢复 | ✓ |

**★ C3-3 是 `isolate_vlan` 存在的全部理由**：`shutdown` 是链路断（`ifOper=2`、PHY `*down`）；
改 PVID 是**链路保持 up** 而终端被挪进**没有三层网关的 VLAN**（本机 SVI 只有 `Vlanif241` / `Vlanif300`，
**无 `Vlanif177`**，已查实），**失去三层连通性、二层仍在同一广播域**。
若改完 PVID 端口也 down 了，它就等价于 `shutdown`，这个动作没有独立价值。

**⚠ 附带一个反例样本：FDB 为 0 的 VLAN 不一定是「空业务 VLAN」。**
`display vlan 177` 显示它是 common 类型，且被 **GE0/0/8（`.27` 接入口）与 GE0/0/52（上联）**
**两个 trunk 口 tagged 承载**。它当时 FDB 为 0 只是因为 `.27` 自己没在下挂终端。
**「当前没有 MAC」与「没有业务」是两回事** → 新增预检第 2 条。

**由此改掉一条会把路堵死的设计**：`ISOLATE_VLAN_CONFIRMED_FIRMWARES` 的入册条件原写
「找到隔离专用命令才入册」，而**华为 VRP 本来就没有这个命令**，按那个条件清单一永远填不满、
`isolate_vlan` 永远只能降级。**新条件：该固件上 `port default vlan` 的「下发→读回→恢复」三段都实测通过，
且实测确认链路保持 up。** 键仍是 `firmware_version` 精确串，**只解 1 台不是解一个族**（12 族 × 每族 1 台）。

### 5.6 档 C 的探针错与脚本错

1. **差点只凭 `port ?` 就下结论「本设备没有隔离命令」。**
   `port ?` **只列 `port ` 带空格的关键字族，连字符的 `port-isolate` 不在这一层**——
   而 `.27` 上恰恰有 `port-isolate enable`。**探针问错了问题，答案干净，结论却是错的。**
   正确做法是 `display` 侧反推 + 配对照探针。**`display` 是唯一可放心打 `?` 的命令族**。
2. **`dev.enable()` 没能让设备留在 system-view**：`admin` 已是 privilege level 15，
   Netmiko 认为已在特权态，`enable()` 直接返回而**并没有发 `system-view`**，
   紧随的 `interface` 在用户视图被判 `Unrecognized`。
   改用 `send_command_timing("system-view")` 并校验回显含 `Enter system view`。
   另：**视图内一律用 `send_command_timing`**——`send_command` 等的是用户视图提示符 `<sysname>`，
   `system-view` 一发出去就变 `[sysname]`，等不到抛 `ReadTimeout`。
3. **`"177" in display ip interface brief 的输出` 判成「VLAN 177 有网关」**——
   **被 `192.127.177.251/24` 里的 "177" 命中**。子串匹配 IP 会拿到一个看起来合理的错误结论。
   必须只匹配 `^Vlanif177` 开头的行。
4. **脚本错两处**：`parse_port_config` 的 `access_vlan` 是 **int 不是 str**，拿 `"321"` 比恒为假
   → 触发了一次不必要的回退（设备没坏，但白跑）；本机控制台 GBK，打 `⚠` 抛 `UnicodeEncodeError`
   把 `finally` 的汇总输出整个打掉，**设备已被正确回退却看不到最终状态**。
   开头加 `sys.stdout.reconfigure(encoding="utf-8", errors="replace")`。

### 5.7 档 E1：第三批 `Load` 测量（16:06–16:54，后台跑完）

77 台 × 20 轮 / **48.4 分钟**，`8/1`、并发 3、8 列含 `ifLastChange`，与前两批同参数。
产物 `test/2026-10-14-a-class-test-plan/a4_fleet_p95e1_20261017.json`。

| 批次 | Load(60) | ΣT_p95 | 慢台 | 慢台占 Σ | P95 中位 | max | 作废轮 | W_rec(60) |
|---|---|---|---|---|---|---|---|---|
| A4′ 10-15 | 19.020 | 1141.20 | 27 | 83% | 4.27 | 55.67 | 25 | 28 |
| 10-16 | 10.034 | 602.05 | 16 | 58% | 4.26 | 47.98 | 2 | 15 |
| **E1 10-17** | **12.810** | **768.60** | **19** | **68%** | **4.64** | **74.58** | **6** | **19** |

**★ K=3 批齐了，中位数 12.810 定案** → `W_rec` = **19 / 13 / 7**（P=60/90/180），
min 10.034 → 15、max 19.020 → 28，**极差仍是 1.90×**。

其他事实：整台作废 **0**、未满 20 轮的台 3 台、作废轮 6（`2874` 3 / `2886` 2 / `2875` 1）。
`2873` 在 10-16 那批丢包作废 2 轮，本批 **20/20 全有效**——只是很慢（P95 39.2s）。
**「采不到」与「采得慢」在慢台统计里会混成同一个现象，但成因不同。**
副产物：**4 台库内 `mac_source` 与实测不符**（`2877` / `2882` / `2885` / `2891`，库里 `snmp`、实测 `snmp_l2mam`）。

### 5.8 档 E1 又抓到三处错（本轮第 7~9 次「先查探针」）

1. **拿「P95 的 nearest-rank 定义」去算「全网 P95 的中位数」**，差一个数量级：
   `p95_nearest_rank(p95s)` 在 77 台时取排序后**第 74 位**（38.388s），而不是**第 39 位**（4.64s）。
   后果不只是数字错——它让慢台阈值变成 76.776s，于是算出「**慢台 0 台**」，
   而同一批日志里明明有 `2875` 的 **74.58s**。**一个自相矛盾的结论差点就这么通过了。**
   判别办法：与采集脚本自己输出的「中位 4.64s」对不上，先怀疑自己用错统计量，别急着怀疑数据。
2. **`Load(P)` 的 P 方向写反**：写成 `mid * p / 60`，而 `Load(P) = ΣT_p95 / P`，
   **Σ 与 P 无关，所以 P 越大 Load 越小**。对照既有容量表那行 `Load(90) = 19.020 × 60 / 90 = 12.680`。
3. **A4′ 的慢台数填成 13 台，真值 27 台。** 错因是把另一条记录里的
   「15 台已超 `COLLECT_TIMEOUT_SEC=30`」这个**绝对阈值**的数，
   与定案的**相对判据** `P95 > 2 × 本批中位` 混了——**量纲都不同**。
   **这个错已经写进了 V7 §2.5**，是接到 `design_numbers.py` 的原始输出才查出来的
   （2026-10-17 直接重跑该脚本：A4′ **27** 台 / 10-16 **16** 台，与现算一致；CHANGELOG 原本是对的，错的是本轮填的表）。

### 5.9 仍未做

档 F1（`sql/dm8/007_snmp_engine_id.sql` 未在开发库执行）、档 F2（`.26` 的 SNMP↔CLI FDB 对账）、
其余 11 种固件的 `isolate_vlan` 入册（12 族 × 每族 1 台的采样任务）。
见 `PLAN.md`。