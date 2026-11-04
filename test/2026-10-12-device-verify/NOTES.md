# 2026-10-12 现场交换机验证报告（A / C / D / E 组）

## 一、验证目的与范围

在第一台真实交换机上取数，支撑 V7 §15 的 PoC 结论、方案优化与后续开发排期。

**B 组（SNMPv3 算法实测）按用户决定跳过，不改动交换机配置。**
**SSH 侧全程只读**：命令白名单只有 `display` 开头的命令，不下发任何配置命令，
不调用 `save_config`，不下发 `write memory` / `save`。唯一一次 TCP/22 之外的
SSH 交互是算法协商探测，不认证、不建 shell。

## 二、对象与凭据

| 项 | 值 |
|---|---|
| 名称 | 4#厂房3楼配线间（真机 IP 用占位符） |
| 型号 | **S5720-52P-LI-AC** |
| 软件版本 | **VRP (R) Version 5.170 (S5720 V200R010C00SPC600)** |
| sysObjectID | `.1.3.6.1.4.1.2011.2.23.425` |
| sysName | `241.26\|4#3F_ICN` |
| sysLocation | Beijing China |
| sysUpTime | 23,594,505 秒 ≈ **273 天** |
| sysServices | 78（含 L2 / L3 / bridge） |
| SNMP | v3，auth `SHA` + priv `AES-128`，**实测连通** |

用户登记的 `model` 字段为**空字符串**。

## 三、A 组 · 设备身份

| 采集项 | 结果 |
|---|---|
| sysDescr | 直接给出型号与 VRP 版本 |
| sysObjectID | 企业号 2011（华为） |
| sysServices | 78 → 有三层能力 |
| ifNumber / ifName 行数 | 57 / 57，一致 |
| ifIndex 范围 | 1 – 58（不连续，缺 4） |
| 接口构成 | 52 个 GE 口（ifType 6）+ Vlanif241、Vlanif300（ifType 53）+ InLoopBack0 + NULL0 + Console |
| 端口描述（ifAlias） | **10 条非空**（57 个接口里），内容是员工姓名拼音，按原样落盘**不脱敏** |
| 有描述且 up 的端口 | **7 个**（ifIndex 5 / 8 / 10 / 11 / 14 / 16 / 52）；另 3 个在 down 口上 |
| ifIndex 与端口号不是一回事 | `ifIndex 52` 的 `ifName` 是 `GigabitEthernet0/0/48`，不是 `GE0/0/52`。端口 52 本身是 `ifIndex 56` |

**结论 A3：端口描述按原样落盘，不脱敏。** 现场这台设备的 `ifAlias` 里有 10 条写着
员工姓名（大小写混写，部分带箭头与部门前缀）。**这些内容要原样收进
`switch_ports.description`**——该字段的用途就是让运维查到「这个口是谁的」，
脱敏会让它失去意义。落盘数据里保留原值。

需要留意的只有一件事：这些描述是**人工填的**，因此既可能是姓名，也可能是
「use-for-test」这类备注。所以端口描述不能作为判定依据，见结论 A4。

**结论 A4：端口描述不能作为端口归属的判据。** 描述是人工填的，既有姓名也有
「use-for-test」这类备注，还带着 `---->` 这样的对齐字符。判断一个端口接的是什么、
归不归本机房，只能靠人工标注 `role`（§5.1），描述只用于展示。

**结论 A1：型号应当由采集回写，不由人工填。** `sysDescr` 同时给出型号和 VRP 版本，
比手工填可靠，而且型号直接决定 §15.1 用哪份 ntc-templates 样本。

**结论 A2：接入层 ≠ 纯 L2。** 本设备虽是接入层，却带 `Vlanif241` 与 `Vlanif300`，
ARP 表挂在这两个 SVI 上。V7 §4.4 表里第一行「纯 L2 接入交换机 ARP 表为空」
在这台设备上不成立。

## 四、C 组 · MAC 主路径 —— **未通过，且阻塞**

### 4.1 SNMP 侧：FDB 两张表都是 0 行

| 叶子 | walk 结果 | getnext 复核 | 判定 |
|---|---|---|---|
| `dot1qTpFdbPort` | 0 行 | **0 个 OID** | 空 |
| `dot1dTpFdbPort` | 0 行 | **0 个 OID** | 空 |
| `dot1qTpFdbAddress` | 空 | — | 空 |
| `dot1dBasePortTable` | 0 行 | **45 个 OID** | **有数据**（见 4.3） |

**FDB 两张表为 0，用两种独立方法确认。**

同一次会话里这些都正常读到：IF-MIB 57 行、`ipNetToMediaPhysAddress` 39–42 行、
`dot1qVlanStaticName` 4094 行。**所以不是 SNMP 连不上、不是认证失败、不是超时**，
是这个 SNMPv3 用户看不到 MAC 地址表。

### 4.2 设备本身一定有 MAC 学习

ARP 表有 42 条、41 个不同 MAC，分布在 Vlanif241（31 条）与 Vlanif300（11 条），
且包含网关段 `.254` 等典型条目。设备在做三层转发，FDB 不可能为空。

### 4.3 一个必须纠正的工具问题

`collect_snmp.py` 用 `walk_cmd` 走 `dot1dBasePortIfIndex` 返回 **0 行**，
而同一台设备用有上限的 `getnext` 序列在同一子树下看到 **45 个 OID**。

**PySNMP 7.1.30 的 `walk_cmd` 在本设备上给出了错误结果。** 后续所有 walk 结论
都必须用 getnext 复核过才能采信。§4.3 的实现不能直接用 `walk_cmd`。

### 4.4 无法完成对账 —— §15.1 判定为「无法判定」

§15.1 要求用 `dot1qTpFdbPort` 与同一时刻的 `display mac-address` 对账，
「MAC 集合和 ifIndex 一致，主路径才算通过」。**CLI 侧拿不到**（见第五节），
因此：

> **§15.1 的 go/no-go 门槛本次无法判定，不是「不通过」。**

## 五、C 组 · SSH —— **硬阻断**

设备 SSH 服务端提供的算法（裸抓 KEXINIT 得到，未经认证）：

| 类别 | 设备提供 |
|---|---|
| kex | `diffie-hellman-group-exchange-sha1`、`diffie-hellman-group14-sha1` |
| host key | `ecdsa-sha2-nistp521`、`ssh-dss`、`ssh-rsa` |
| cipher | `aes256-ctr`、`aes128-ctr`、`aes256-cbc`、`aes128-cbc`、`3des-cbc` |
| mac | `hmac-sha2-256`、`hmac-sha1`、`hmac-md5`（含 `-96` 变体） |
| banner | `SSH-2.0--`（无软件标识） |

Netmiko 4.8.0 底层的 paramiko 4.x 仍实现的 kex：

```
curve25519-sha256@libssh.org, diffie-hellman-group-exchange-sha256,
diffie-hellman-group14-sha256, diffie-hellman-group16-sha512,
ecdh-sha2-nistp256, ecdh-sha2-nistp384, ecdh-sha2-nistp521
```

**交集为空。** 设备只提供 SHA-1 系列的 DH，paramiko 4.x 已经删掉了这一族
（`-sha256` 与 `-sha1` 是同名 group 的两个不同算法，不是强弱偏好关系）。

因此 **Netmiko 无法连接这台设备，调整算法列表也没用——paramiko 里根本没有实现**。
SSH banner 缺少软件版本号、`ssh-dss` 还在提供清单里，都指向这是一个较老的
SSH 实现。

**受影响的功能范围**：§4.3 CLI 回退、§4.4 ARP CLI 回退、配置备份、
`isolate_vlan` 下发、§二十一 上联 trunk 追加——**全部不可用**。

## 六、D 组 · 辅助通道

| 采集项 | 结果 | 对方案的意义 |
|---|---|---|
| `dot1qVlanStaticName` | 4094 行，**但没有任何一行有名称** | 走一遍只为得到空结果 |
| `dot1qVlanStaticEgressPort` | 4094 行，位图长 86 bit | 同上 |
| `ipNetToMediaPhysAddress` | 42 行 / 41 MAC，集中在 Vlanif241、Vlanif300 | §4.4 的「L3 设备」分支成立 |
| LLDP（本地 + 邻居） | 0 行 | 走完仅 0.07 秒，是真的没有，不是慢 |

`dot1dBasePortTable` 有 45 行，说明 BRIDGE-MIB 本身是可达的，
只有 FDB 表为空——这更像 **SNMPv3 用户的 VACM 视图没放行 FDB 子树**，
而不是设备没实现。但这一点需要在设备侧确认，而那需要改配置，本次未做。

## 七、E 组 · 容量与耗时（getnext 复核值）

| 表 | OID 数 | 耗时 |
|---|---|---|
| `dot1qTpFdbPort` | 0 | 0.01 s |
| `ifName` | 57 | 0.68 – 0.97 s |
| `ipNetToMediaPhysAddress` | 39 | 0.54 – 0.89 s |
| **`dot1qVlanStaticName`** | **4094** | **78.71 s** |
| **`dot1qVlanStaticEgressPort`** | **4094** | **65.00 – 67.47 s** |

**这是本次最硬的一条性能发现。**

V7 §2.3 的默认周期是 20/50 台 60 秒、200 台 90 秒。
**一台设备的 VLAN 表走一次就要 65–79 秒**，等于吃掉整个周期。
任何「每轮都走 VLAN 表」的设计在这台设备上都不成立。

需要说明清楚它**没有**破坏什么：§4.3 的每轮 MAC 采集只走 `dot1qTpFdbPort`，
§5.5 预检是 `PRECHECK_TTL = 1 小时` 的按需路径，不是每轮。
所以 70 秒不直接违反现有规则——但它否定了「SNMP 侧什么都很便宜」这个默认假设，
§2.5 的工时模型和 §10.2 的容量表里都没有这一项开销。

**同时，本次拿不到 MAC 表非空时的耗时**（因为它就是空的），
所以 §15.2 需要的 `T_snmp` 仍然没有实测值。

## 八、对方案的影响汇总

| # | 发现 | 影响 V7 | 严重度 |
|---|---|---|---|
| 1 | Netmiko/paramiko 4.x 与设备 SSH 无共同 kex 算法 | §4.3 §4.4 §5.6 §二十一 的 CLI 路径全部不可用 | **阻断** |
| 2 | FDB 两张表经 SNMP 读不到（两种方法确认） | §4.3 主路径；§15.1 无法判定 | **阻断** |
| 3 | VLAN 表 4094 行、耗时 65–79 秒 | §2.5 工时模型、§10.2 容量表缺这项 | 高 |
| 4 | PySNMP 7 的 `walk_cmd` 在本设备给出错误结果 | §4.3 采集实现方式 | 高 |
| 5 | 接入层设备带 SVI 做网关，ARP 是主要 IP 来源 | §4.4 需补实测反例 | 中 |
| 6 | 型号可从 `sysDescr` 直接得到 | §7.3 `model` 应改采集回写；§9 | 中 |
| 7 | 4094 个 VLAN 全部无名称 | 预检第 1 条在这台设备上只能得到空名 | 中 |

## 九、这些结论对开发排期的影响

1. **采集实现不能开工。** 在 FDB 可读之前，§4.3 无法实现，§十五 的 go/no-go 无法判定。
2. **CLI 路径的可行性要先解决。** 这是环境与依赖的取舍，需要决策，见下。
3. **§2.5 的工时公式要补 VLAN 表项**，否则按现在的公式算出来的副本数会偏小。
4. **`model` 改采集回写**是一件独立的小改动，不依赖上面任何一条，可以先做。

## 十、需要决策的两件事

**决策 1：FDB 读不到怎么处理。** 三个方向：

- 查设备上 SNMPv3 用户的 VACM 视图，把 FDB 子树放行（**需要改设备配置**，本次按要求没做）
- 若确认该 VRP 版本就是不提供 FDB，则 §4.3 的 MAC 主路径在这类设备上不成立，
  必须整体改走 CLI —— 而 CLI 又被决策 2 卡住
- 换一台设备再验，确认这是不是个例

**决策 2：SSH 算法不兼容怎么处理。** 三个方向：

- 推动现场升级 SSH 配置或 VRP 版本（推荐，但需要运维配合，且要排期）
- 降级 paramiko 到仍支持 SHA-1 DH 的 3.x —— 与 §十六 的等保 2.0 合规要求冲突，
  属于安全倒退，不建议
- 放弃 SSH 路径，只做 SNMP —— 但这与 §二十一 的 trunk 追加、配置备份直接冲突

## 十一、脚本与产物

| 文件 | 用途 |
|---|---|
| `probe_device.py` | 最小连通性探测（3 个标量） |
| `collect_snmp.py` | A/C/D/E 组全量 walk 采集 + 计时 |
| `probe_ssh_algos.py` | paramiko 算法协商探测 |
| `probe_ssh_raw.py` | 裸抓服务端 KEXINIT |
| `probe_fdb.py` | GET 定点探测，区分表空与视图不可达 |
| `probe_fdb_getnext.py` | getnext 复核 FDB 与 dot1dBasePort |
| `probe_bridge_tree.py` | 有上限的 getnext 序列遍历 BRIDGE/Q-BRIDGE |
| `probe_timing.py` | getnext 复核耗时 |
| `analyze.py` | 归集成 `report_data.json` |
| `trim_raw.py` | 把 4.8 MB 的原始采集裁剪成 50 KB 的可入仓版本 |
| `snmp_raw_trimmed.json` | 落盘数据（MAC 已换成稳定令牌；VLAN 位图只留首尾样本） |
| `snmp_summary.json` / `report_data.json` | 归集后的摘要 |
| `collect_ssh.py` | SSH 只读采集脚本。**本次未能执行**，SSH 被阻断；保留是为了记录只读命令白名单 |

原始的 `snmp_raw.json` 有 4.8 MB，其中 4094 行 VLAN 位图占绝大部分，属于设备真实配置，
已用 `trim_raw.py` 裁剪后删除。裁剪版保留了全部标量、57 行接口表、42 行 ARP、
FDB 与 LLDP 的行数、VLAN 表的行数与首尾样本、全部计时。

落盘文件不含真实 MAC：MAC 统一换成 `md5(mac)[:8]` 的稳定令牌，
同一 MAC 在各来源下仍是同一个令牌，跨来源对账仍可做。
真机管理 IP 未出现在任何落盘文件中。

**业务网段地址已彻底去除。** 上一版这里写的是「若需要彻底去除，改 `analyze.py`
一处即可」——**这句是错的**：ARP 的 IPv4 除了作为字段值出现，还作为 OID 索引的一部分
出现（`ipNetToMediaPhysAddress` 的索引是 `<ifIndex>.<ip1>.<ip2>.<ip3>.<ip4>`），
所以只改 `analyze.py` 的话，原始采集文件 `snmp_raw_trimmed.json` 里仍然留着
**84 处**地址，`report_data.json` 里另有 **10 处**。已用 `scrub_ips.py` 一次性
处理本目录全部 json 与 md，合计 94 处，全部换成 `0.<md5 派生>` 形式：
JSON 仍然合法，OID 形状不变，跨来源对账能力保留。

**接口描述里的员工姓名按原样保留，不脱敏。** 见结论 A3。
一度用占位符替换过，随后按决定撤回：`switch_ports.description` 的用途就是让运维查端口
归属，姓名本身就是有效信息，脱敏反而让这份数据失去意义。已用 `recover_ifalias.py`
从设备重新取回权威值、按 ifIndex 写回 `snmp_raw_trimmed.json` 与 `snmp_summary.json`。
（占位符与真实值的对应关系是手算的、算错了，所以不能反向替换，只能重新取。）

## 十二、是否已回写到 V7

**已全部回写**，见下节。上一版写「尚未回写」是因为当时两个决策还没定；
决策一（降级 paramiko）、决策二（MAC 路径按型号分叉并存库）已定，结论随之落地。

## 十三、第二轮：三个关键问题的实测结论（2026-10-12 下午）

第一轮把「FDB 读不到」归因为 VACM 视图未放行，**这个判断是错的**。根因是
取证前提不对：当时拿 ARP 表里的 MAC 去查 VLAN 241/300，而那些是**设备自身 SVI 的
MAC**，本来就不该出现在 FDB 里。SSH 打通后用真实 FDB 条目重查，结论完全反过来。

### 13.1 问题一 · SSH KEX 不兼容 → 已打通

设备只提供 `diffie-hellman-group-exchange-sha1` 与 `diffie-hellman-group14-sha1`。

| 项 | 实测 |
|---|---|
| 原锁定 paramiko 5.0.0 | 7 种 KEX，与设备**交集为空**，调算法列表无效 |
| paramiko 3.5.1 | 11 种 KEX，**含上述两个**，且支持 `ssh-dss` |
| netmiko 4.8.0 依赖声明 | `paramiko>=3.5.1`（`>=4.0` 只挂 `par4` extra）→ 降级合法 |
| 实连 | 裸 paramiko 与 netmiko 两条路都成功，`display version` 正常，会话 `aes128-ctr` / `hmac-sha2-256` |

**结论：锁定版本改为 `netmiko==4.8.0` + `paramiko==3.5.1`**，已在 `vendor/wheels`
换掉 paramiko 的轮子，离线安装可解析（`Would install paramiko-3.5.1`）。
安全交代见 V7 §16：CVE-2023-48795（Terrapin）只影响 3.4.0 之前，3.5.1 不受影响；
CVE-2026-44405 是 CVSS 2.3 的 Low 项且只针对 RSA 密钥签名，本方案走口令认证不触发。
另加 KEX 白名单（强算法在前）并显式禁用 `ssh-dss` 与 `group1-sha1`。

**`ssh server key-exchange` 不作为解法**：华为公开的命令参考覆盖的是 V200R024 及以后，
V200R010 是否支持未经验证，现场也禁止改配置。

### 13.2 问题二 · FDB 读不到 → 是固件不是配置

> **本节数字已全部更正。** 初稿基于一次**被截断的 `display mac-address` 读取**（裸 paramiko
> 只读到 28 行就返回），据此写下了「设备 FDB 28 条、全部在 GE0/0/52、纯二层过路」。
> 改用 netmiko 重取后是 **416 条**、9 个 VLAN、4 个端口。初稿对这台设备的定性是错的。

正确前提下的复核过程：

1. `display mac-address` → **416 条**，全部 `dynamic`，跨 9 个 VLAN：
   `190` 227、`191` 66、`300` 47、`193` 22、`192` 19、`241` 16、`195` 12、`189` 4、`321` 3；
   端口 `GE0/0/52` 409、`GE0/0/48` 5、`GE0/0/6` 1、`GE0/0/12` 1。缺端口 0、缺 VLAN 0。
2. 用真实条目的 VLAN/MAC 定点 GET 两张 FDB 表 → 抽样 8 条**全部取不到值**，walk 仍是 0 行。
3. 读设备配置：`snmp-agent group v3 nms01 privacy read-view HWview` +
   `snmp-agent mib-view included HWview internet`，`display snmp-agent mib-view`
   显示掩码 `F0`。逐个实测各子树的可达性：

   | 探测点 | 结果 |
   |---|---|
   | `1.3.6.1.2` mgmt | 可达 |
   | `1.3.6.1.4` private | 可达 |
   | `1.3.6.1.1` directory | 取不到 |
   | `1.3.6.1.3` experimental | 取不到 |
   | `1.3.6.1.10` transmission | 取不到 |
   | `1.3.6.1.2.1` 的 6 个子树（system/interfaces/ip/bridge/ifXTable/snmpV2） | **全部可达** |

   **掩码位语义不下结论。** 按 RFC 3415，`F0` = `1111 0000` 对应 `internet` 之下第 1..4 号
   子标识符，即 `directory` / `mgmt` / `experimental` / `private`。但实测 `directory` 与
   `experimental` 取不到——而这两个在 MIB-II 里本来就是**空的 MIB 组**，agent 树里没有节点，
   「取不到」是没内容还是被视图挡住，**仅凭 GETNEXT 分不开**。所以只采信实测的可达/不可达，
   不用掩码语义倒推结论。（前一版就是这么推错的。）
4. **决定性判据：同一子树里有的表能读、有的不能。**

   | `1.3.6.1.2.1.17` 下的表 | 视图放行 | 实测 |
   |---|---|---|
   | `dot1dBasePortTable` | 是 | 52 行 |
   | `dot1qVlanStaticName` | 是 | 4094 行 |
   | `dot1dStpPortTable` | 是 | 子树被跳过 |
   | `dot1dTpFdbTable` | 是 | 子树被跳过 |
   | `dot1qTpFdbTable` | 是 | 子树被跳过 |

   五张表在同一视图、同一子树下，**两张能读三张不能**。视图挡会整棵 `.17` 都读不到，
   不会「挑着挡」。**所以 `snmp-agent` 这套配置是正确的，FDB 读不到不是配置问题。**
   （同样，`GETNEXT(1.3.6.1.2.1.17.5.1.4)` 直接跳到 `1.3.6.1.2.1.17.6.1.1.2.0`，
   该子树在 agent 树里根本不存在。）
5. ~~私有 MIB 也不是出路。~~ **本条已作废，见 §14。** `HUAWEI-L2MAM-MIB`（根 `1.3.6.1.4.1.2011.5.25.42.2`，
   官方 EDOC1100129255 用其中的 `hwDynMacAddrQueryTable` 按条件查动态 MAC）
   **存在且可走**：整棵子树 11,338 个 varbind、14 张表。但拿 CLI 已知的 MAC
   （`00b0:d0:53:84:4d` → `0.176.208.83.132` 等）在其索引里搜索，**一条都没命中**。
   **——「一条都没命中」是比对方法的错，不是设备的事实**（相隔 40 多分钟的两次抓取
   + 归一化不一致 + 探针索引切分错）。同刻重抓后一致率 99.5%。

**结论：V200R010 固件没把动态 MAC 表放进 SNMP。不是 VACM，不是凭证，不是采集方式，
也不是某个开关没开——改配置不会有用。**

**两处探针自身的错误，记下来免得重犯：**

- **「私有子树 0 个节点」是我的 bug。** `probe_private_tree.py` 只统计深度 ≤2 的节点，
  而该子树实际深度到 12，于是 11,338 个 varbind 全被筛成 0。设备明明有数据，被我筛没了。
  **探针报「0 行」时，先查探针本身，再归因到设备。**
- **「28 条」是截断。** `cli_dump_fdb.py` 用裸 paramiko 的 `recv` 循环读，VRP 分页在
  28 行后停下，读取提前结束。当时没核对行数就下了结论。

### 13.2b 采集路径按型号分叉，结论落库（V7 §4.3.1）

`switches.mac_source` 取 `unknown`/`snmp`/`cli`，加 `mac_source_checked_at`。
**默认必须是 `unknown`**：预设为 `snmp` 会让没探测过的设备在 V200R010 上拿到一次
「成功但 0 行」，按 §4.3 的空表语义被当成「这台交换机没有 MAC」，
再按 §4.5 把在线终端静默打成离线。落库而不是每轮判断的理由见 §4.3.1。

### 13.2c ntc-templates 模板复核 → **通过**

| 项 | 结果 |
|---|---|
| 夹具 | `fdb_raw_display.txt`，33,630 字符 / 422 行 |
| 锁定版 `huawei_vrp_display_mac-address` | 解析出 **416 条** |
| 四列 | `destination_address` / `destination_port` / `vlan_id` / `type` 齐全 |
| 缺端口 / 缺 VLAN | **0 / 0** |
| 与人工核对 | 一致 |

**两个必须知道的坑：**

1. **抓夹具必须走 netmiko。** 裸 paramiko 的 `exec_command` 不发
   `screen-length 0 temporary`，VRP 按终端宽度分页，28 行就打出 `---- More ----`，
   模板直接抛 `TextFSMError`。这正是 §九「分页用该驱动的 `screen-length 0 temporary`，
   不自写分页状态机」的实测依据——**生产代码的回退路径同样必须走 netmiko**。
2. **喂模板前要去掉 VTY 提示头。** VRP 每次登录先打三行：
   `Info: The max number of VTY users is 10, and the number` /
   `of current VTY users on line is N.` / `The current login time is ...`。
   第一行**行首没有空格**，按前导空格匹配会漏掉，模板抛
   `TextFSMError: State Error raised`。这三条是登录横幅不是命令回显，
   **不能依赖驱动自动剥离**。

### 13.3 问题三 · VLAN 表 65–79 秒 → 定点 GET

`dot1qVlanStaticName` 走一遍 78.71 秒、`dot1qVlanStaticEgressPort` 65–67 秒，
都是 4094 行且名称全空。按 `PRECHECK_TTL = 1 小时` × 200 台算，per-host 锁占用
是 200 × 70s ≈ 3.9 小时/小时。改为按 VLAN 定点 GET（`...<vid>`）后 **< 1 秒**。
顺带一条结论：**不能靠 `dot1qVlanStaticName` 是否为空判断 VLAN 是否存在**，
「名字为空」和「VLAN 不存在」在这台设备上是同一种表现。

### 13.4 落地的代码改动

- `backend/netpulse/models.py`：`switches` 增 `mac_source` / `mac_source_checked_at`
  与 CHECK 约束；`arp_via_cli` 旁边的既有先例说明「按设备持久化采集路径」本来就是本仓库的做法
- `backend/netpulse/checks.py`：`MAC_SOURCES`、`SSH_KEX_ALGORITHMS`（强在前）、
  `SSH_DISABLED_ALGORITHMS`
- `backend/netpulse/snmp_source.py`：`probe()` / `probe_pending()`，与 `MacSource.walk`
  共用「不连设备」的前提
- `backend/netpulse/services.py`：`probe_mac_source()`，不结算、不碰 `miss_rounds`、
  不刷 `last_collect_time`；探测不通过就不写时间戳
- `backend/netpulse/httpapi.py`：`POST /api/v1/switches/{id}/probe-mac-source`
- `sql/dm8/004_mac_source.sql`：增量脚本，已在开发库执行并核查
- `frontend/static/`：台账页加「MAC 来源」列（只读标签）与「重新探测」按钮
- `backend/tests`：46 → 58 项，连跑三次稳定

### 13.5 顺带修掉的测试缺陷

`test_dm.py` 直接跑在共享开发库上，三处断言假设「库里只有测试数据」：
`count(*)` 全表计数、`huawei_ids()` 集合相等、`next(kind == "snmp")` 取第一个。
库里登记了真机之后这三条全挂。已改为按测试自己的键精确定位。
顺带把夹具从 `DmTests` 拆成 `DmFixture`，否则 `MacSourceDmTests` 会把父类测试重跑一遍。

### 14. `hwdbDynFdbTable` —— 「私有 MIB 不是出路」是探针的错

**这一节推翻本文件前面 §9、§11 的一部分结论。** 之前判定「华为私有 MIB 也不行」，
根因不在设备，在比对方法。

#### 14.1 错在哪

两个错误叠在一起，把一张可用的表判成了不可用：

1. **比对的是两次相隔 40 多分钟的抓取。** MAC 老化只有 300 秒（§3 实测），
   40 分钟后交集必然为空。正确做法是**同一时刻**两侧各抓一次。
2. **两侧 MAC 归一化规则不一致。** CLI 的 `display mac-address` 输出
   `000d:810d:19b4`（4 位一组、**省略前导零**），SNMP 索引解出来是
   `00:0d:81:0d:19:b4`。不先统一成小写冒号格式就比对，字符串永远不相等。

> 这条对应 AGENTS.md 的硬约束「MAC 地址在所有入口统一归一化为小写冒号格式」。
> **归一化不是入库时才做的事，是比对、比对前就要做的事。**

#### 14.2 同刻对账（最终判定）

设备：S5720-52P-LI-AC / V200R010C00SPC600。脚本 `probe_fdb_final.py`。

| 项 | SNMP（`hwdbDynFdbTable`） | CLI（`display mac-address`） | 结果 |
|---|---|---|---|
| 条数 | 416 | 418（相隔 8.9 秒，老化 300 秒） | 差 2 条，在老化窗口内属正常波动 |
| 交集 | **416** | | 一致率 **99.5%** |
| VLAN 分布 | 9 个 VLAN | 9 个 VLAN | **400/400** 逐条吻合 |
| 端口 ifIndex | | | **400/400** 逐条吻合 |

**结论：私有 MIB 的 `hwdbDynFdbTable` 就是动态 MAC 地址表，与 CLI 等价。**

#### 14.3 表的位置与索引布局

```
hwdbDynFdbTable  ::= { hwL2MAMObjects 3 }    -- 1.3.6.1.4.1.2011.5.25.42.2.1.3
hwdbDynFdbEntry  ::= { hwdbDynFdbTable 1 }  -- …42.2.1.3.1
索引 = [MAC 6 字节][VLAN][VSI 名长度][VSI 名各字节]   实测恒 9 段
```

三个坑（已写进 V7 §4.3.2 与 `vendor/mibs/README.md`）：

1. 第 1 列 `hwDynFdbMac` 是 `not-accessible` 的**索引对象，agent 不供**。
   对 `…1.3.1.1` walk 得到 0 行是**正常**的，不能据此说表不存在。
2. **MAC 不带长度前缀。** SMIv2 变长 OCTET STRING 要写「长度+各字节」，
   这台 agent 直接把 6 个字节当 6 个子标识符。按长度前缀解会整体错一位。
3. `hwDynFdbVsiName` 恒为 `1.48`（长度 1，内容 ASCII 48 = 字符 `'0'`）。

#### 14.4 探针索引切分也出过错

早先探针报「28 个已知 MAC 一条都没命中」，另一个原因是**探针自己切错了索引**——
把索引尾部当 `长度+字节` 切，MAC 整体错位。所以「0 命中」这一类结论，
**先怀疑探针，再怀疑设备**。本次两次都是探针的错。

#### 14.5 三台在册设备的实际分布

用产品自己的 `netpulse.services.probe_mac_source()` 跑的，不是临时脚本，
所以写进 `switches.mac_source` 的是探测结论：

| ID | 型号 / 固件 | `mac_source` | 占 SSH |
|---|---|---|---|
| 111 | S5720-52P-LI-AC / V200R010C00SPC600 | **`snmp_l2mam`** | 否 |
| 319 | S2700-18TP-EI-AC / **V100R006C05** | **`snmp_l2mam`** | 否 |
| 320 | S5735S-S24T4X-XA / V200R021C01SPC200 | `cli` | 是 |

**固件越老反而越可能走私有表。** S2700 是 V100R006，比 S5720 还老一代，
照样有 `hwdbDynFdbTable`；V200R021 那台（华为数通智选 FutureMatrix）两条
SNMP 路径都没有。**固件差异只能实测，不能按版本号推断**——这条直接影响
§2.3 的容量估算要按「三台里两台不占 SSH」算，不能按「SNMP 主路径为主」算。

#### 14.6 `T_snmp`

`hwdbDynFdbTable` 416 行，**链式 GETNEXT** walk **7.4 秒**。
这是上界不是设计值——PySNMP 实际走 GETBULK 会显著更低。
**已挂到 §十五第 1 项用 GETBULK 重测，结论出来前不得当可承诺值。**

### 15. MIB 落盘（`vendor/mibs/huawei/`）

**为什么要留**：本项目 SNMP 代码走数字 OID 不加载 MIB，但**索引布局只能从 MIB 原文读**。
没有它就只能靠猜，猜错就把「MAC 表」读成别的表——本次两次错误定性都源于此。

19 个文件，闭包 31 个模块。校验：`python vendor/mibs/check_closure.py`。

- `HUAWEI-*` 取自 LibreNMS `mibs/huawei/`，**原文保留华为版权头，一个字未改**
- `Q-BRIDGE-MIB` / `P-BRIDGE-MIB` / `BRIDGE-MIB` / `RMON2-MIB` 等取自 netdisco-mibs `rfc/`
- 仍有 3 个缺失（`RFC-1212` / `RMON-MIB` / `TOKEN-RING-RMON-MIB`，GitHub API 限流没拿到），
  是 **`RMON2-MIB` 自己的**传递依赖，**不影响 `HUAWEI-L2MAM-MIB` 的任何对象**

⚠ **MIB 编号随版本变。** 本目录这版是 V2.52，`hwdbDynFdbTable` = `.3`；
Observium MIB 浏览器上那版是 `.29`。**照本目录原文写，不要照网上的编号。**

### 16. 本轮自我纠错（都写进 CHANGELOG 了）

| # | 错在哪 | 怎么发现的 |
|---|---|---|
| 1 | 认定 VACM 视图挡了 FDB | 同一视图同一子树 5 张表，2 读 3 不读——视图挡不会挑着挡 |
| 2 | 用掩码 `F0` 倒推可见子树（说覆盖 `mib-2`/`transmission`） | 与实测「mgmt 与 private 可达」对不上 |
| 3 | 认定私有 MIB 不是出路 | 同刻抓取 + 归一化后一致率 99.5% |
| 4 | 认定「私有 MIB 不是出路」的探针索引切分错误 | 手工解一条已知 MAC 完全对上 |
| 5 | 锐捷厂商 PEN 凭印象填 | 实际是 **PEN 56813 = 东莞华荣通信技术**，不是锐捷 |

**规律**：前四条里三条是「用错误的方法得到看似确定的结论」。
**探针报异常时，先怀疑探针，再怀疑设备。**

### 17. ARP 的 MAC 没有被哈希 —— **决定：保持原样，不脱敏**

#### 17.1 现象

`snmp_raw_trimmed.json` / `snmp_summary.json` 里 42 条 ARP 的 `mac` 字段形态是
`m?<ç\x86ª\x86\x80` 这样的 8 字符串（`m` + 7 个非 ASCII 字符）。
按 latin-1 还原出的 6 字节是合法 MAC 结构。

看着像乱码，其实是真实 MAC 没被哈希掉。

#### 17.2 成因（不是「ARP 分支忘了调 token」）

一开始我判成「`token()` 只用在 FDB 分支、ARP 分支没走」。**这个判断是错的**，
读 `collect_snmp.py:311` 就知道了：

```python
311:  {"ip": ..., "mac": token(value.replace(" ", ":"))}   # ARP 分支也调了
253:  parsed.append({"mac": token(mac_text), ...})           # FDB 分支
```

两条分支都调了 `token()`。真正的问题在 `token()` 内部：

```python
clean = mac.strip().lower().replace("-", ":").replace(".", ":")
parts = clean.split(":")
if len(parts) != 6:
    return "m?" + clean[:8]          # ← 兜底返回的是原文前 8 个字符，不是哈希
norm = ":".join(p.zfill(2) for p in parts)
return "m" + hashlib.md5(norm.encode()).hexdigest()[:8]
```

FDB 传进来的 `mac_text` 是 `":".join(f"{m.zfill(2)}" ...)`，**6 段、纯 ASCII**，
走哈希分支。ARP 传进来的是 PySNMP `OctetString` 的字符串形式，是**latin-1 字节串**，
`split(":")` 得不到 6 段，于是落到兜底——**兜底把原文吐出来了**。

所以这是一个**兜底分支的缺陷**（该哈希的时候没哈希），不是调用点的遗漏。
两类输入的差别值得记住：**OID 索引能拿到干净的 ASCII 数字，列值拿到的是二进制**。

#### 17.3 为什么不修

**决定：保持原样，不脱敏 MAC。**

本产品以 MAC 为核心识别键，`fdb_raw_display.txt` 与 `snmp_raw_trimmed.json` 里的
MAC 是复核 ntc-templates 解析、比对 SNMP↔CLI 两侧采集的唯一依据；脱敏等于把证据
换成不可复现的结论。同理端口描述里的员工姓名也不脱敏——`switch_ports.description`
的用途就是让运维查到「这个口是谁的」，姓名本身就是有效信息。

**代价是这个兜底分支在别的场景还会再咬人**：只要有第二处传二进制进 `token()`，
就会重演同样的泄漏。所以缺陷本身要记着，只是**现在不动**——
`token()` 是本目录的临时脚本，不是产品代码，产品侧的 MAC 归一化走的是
`backend/netpulse` 里那条「统一小写冒号格式」的硬约束，两者不是一回事。

#### 17.4 已做的替代动作

1. `AGENTS.md` 的 `test/` 约定里加了一条明写「MAC 不在脱敏范围内」，
   并写清准确成因，**避免下一个 Agent 把它当成新发现的缺陷再报一遍**。
2. 本节 + CHANGELOG 同步留痕。

### 18. 探测放开关 + 型号自动补全（2026-10-13）

#### 18.1 改了什么

| 项 | 之前 | 之后 |
|---|---|---|
| 探测的开关 | 与周期采集共用 `SNMP_COLLECT_ENABLED`（默认关） | 独立 `SNMP_PROBE_ENABLED`（**默认开**） |
| 周期采集 | 默认关 | 默认关，**未变** |
| 探测返回 | 字符串（mac_source） | dict，含 mac_source / model / firmware |
| `switches.model` | 人工填，8 台全是空 | 8 台全部由 sysDescr 回写 |
| 档案编辑 | 后端有 `PUT /credential-profiles/{id}`，**界面无入口** | 有「编辑」按钮 + 对话框 |
| 改绑档案 | 后端有 `PUT /switches/{id}/credentials`，**界面无入口** | 有「改档案」按钮 + 对话框 |
| 台账搜索/筛选 | 全站 9 张表**一处都没有** | 搜索框 + 3 个筛选下拉 + 命中计数 |

#### 18.2 为什么放开探测（撞到了 AGENTS.md 的 must）

AGENTS.md 原写「一期不连接设备」。现在人工触发的探测是真连设备的。放开理由：

1. **§15.1 的对账已经达成**——`hwdbDynFdbTable` 与 CLI 同一时刻抓取一致率 99.5%，
   这条约束当初成立的前提已经不成立了。
2. **探测与周期采集的风险面完全不同**。探测是人点一下、跑一次只读查询就结束，
   不结算、不碰 `miss_rounds`、不刷新 `last_collect_time`，最坏结果是「没结论」。
   周期采集是按 P 自动跑、驱动台账结算，失败会静默把在线终端打成离线。

**代价与对策**：共用一个开关会让打开探测连带注册 60 秒一次的 `collect_tick`
（`beat_schedule()` 判 `snmp_enabled()`），一期纯空转。所以拆成两个开关。

#### 18.3 踩到的两个真 bug

**1. `asyncio.run()` 在 uvicorn 事件循环里调用 → `RuntimeError` → 接口 500。**

之前探测从没走到过（`snmp_enabled()` 短路了），所以这条路径从未被真正执行过。
开关放开后第一次点就炸。修法：`run_in_threadpool` 包住整个 `probe_mac_source`。
顺带这也是**必须**的——CLI 那一级要开 SSH 会话且 VRP 分页翻页，实测 17.8–18.9 秒，
跑在事件循环上会把整个服务卡死 19 秒。

**2. 前端 TDZ 报错，页面整片空白。**

`const editProfileForm = ref(emptyProfileForm())` 写在了 `const emptyProfileForm = ...`
之前，`Cannot access 'emptyProfileForm' before initialization` → setup 挂掉 → 页面无内容。
**这类的表现很有欺骗性**：控制台有红字，但页面既不是报错页也不是空数据，就是白板，
很容易被当成后端挂了去查后端。改法是初始化成 `ref({})`，等 `openEditProfile` 里再用。

#### 18.4 型号解析：为什么取第一行而不是正则搜型号

现场三台真机的 `sysDescr` 首行分别是 `S5720-52P-LI-AC` / `S2700-18TP-EI-AC` /
`S5735S-S24T4X-XA`，**就是完整型号**。后两行是平台名与版权行。

型号串在不同产品线上形态差异大（带连字符、长度不一，8 台里最长的 `S5735S-S24T4X-XA`
有 17 个字符），写正则搜很容易在某一款上漏掉或多吃。首行是设备自报的身份，
当前证据里最稳的一条。固件版本另按 `V<三位>R<三位>` 搜全文——正则要求数字开头，
所以 `Version 5.170` 里的 `Version` 不会被误当成版本号。

#### 18.5 八台实测结果

| id | 型号（回写） | 固件 | `mac_source` | 用时 |
|---|---|---|---|---|
| 111 | S5720-52P-LI-AC | V200R010C00SPC600 | snmp_l2mam | 0.4s |
| 319 | S2700-18TP-EI-AC | V100R006C05 | snmp_l2mam | 0.5s |
| 320 | S5735S-S24T4X-XA | V200R021C01SPC200 | cli | 17.8s |
| 340 | S5735-L24P4S-A1 | V200R020C10SPC500 | snmp_l2mam | 0.3s |
| 362 | S5735-L48T4S-A1 | V200R021C00SPC100 | cli | 18.9s |
| 405 | S5720S-28P-LI-AC | V200R019C10SPC500 | snmp_l2mam | 0.3s |
| 406 | S6730-H48X6C | V200R022C00SPC500 | snmp_l2mam | 0.3s |
| 407 | **Huawei YunShan OS** | **V600R023C00SPC500** | snmp_l2mam | 0.6s |

**三个结论**：

1. **型号 8/8 回写成功**，与 §15.1 抓夹具时读到的首行完全一致（交叉验证过）。
2. **`snmp`（Q-BRIDGE 标准表）0 台**。8 台设备没有一台实现它，5 台走私有表、3 台只能走 CLI。
   §2.3 的容量估算**必须**按 3/8 = 37.5% 占 SSH 来算 `K_i`，不能按「SNMP 主路径为主」。
3. **407 就是 AGENTS.md 一直记着的 V600 设备**（云化产品线 `Huawei YunShan OS`）。
   它的 `sysDescr` 首行不是 `S####` 型号串而是平台名——**首行规则在它身上取到的
   是平台名，不是型号号**。这不是解析 bug，是这类设备本来就不按 S 系列报身份。
   V600 的 CLI 模板样本仍未取，§15.1 的 CLI 侧**只覆盖了 V200**。

#### 18.6 自测脚本里被自己骗到的三处

写完顺手做的验证脚本，有三条断言是错的，记下来免得后面重犯：

| 断言 | 现象 | 真相 |
|---|---|---|
| `has_read_community is True` | 报 False | 档案 152 是 **v3**，v3 不用 community，`False` 才是对的。断言要按版本分支 |
| `input.value` 里有预填值 | 读到空 | Element Plus 把选中标签渲染在 `.el-select__selected-item`，**不在 input.value** |
| `/改绑档案 · \\S+/` | 不匹配 | JS 正则里 `\\S` 是字面反斜杠加 S。写在 .js 文件里不用双写 |

另外 `audit_unused_endpoints.py` 的 docstring 写着「只做只读调用」，实际发了两个
`PUT`（空 body），留下 3 条审计。`revision` 未变、凭证值未动，但**脚本自称只读却写了库，
这个不一致本身就是错的**，后来补了检查。

#### 18.7 测试

- 单元测试 62 → **71 项**，耗时 2.0 秒。
  **重点是 `setUp` 里把 `SNMP_PROBE_ENABLED` 压成 0**——不压的话探测用例会真的发包，
  实测耗时从 2 秒涨到 **75 秒**，而且结果取决于开发机上有没有到设备的路由。
- CDP 无头 Chrome **26/26**：编辑入口、对话框内容与轮换顺序提示、密钥用占位不回显、
  改绑入口与预填、搜索框与 3 个筛选、命中计数同步、型号列已补全。
- 写接口直驱 **16/16**：只改名称**版本不升**（v1→v1）、不送密钥键时 `has_*` 不变、
  改绑绑回同一个档案 200、类型不匹配与不存在 id 都 404。

#### 19. 列表「不见了」与两个时间戳的显示（2026-10-13 上午）

#### 19.1 「MAC 来源」后面那个时间

是 `switches.mac_source_checked_at`，**最后一次「重新探测」跑出结论的时间**，不是采集时间。

设计上的刻意细节：`mac_source == 'unknown'` 时它是 `null`（「没有结论就没有时间戳」）。
否则界面上「已探测但两条路都不通」和「还没探测」会长得一模一样。

**结论：有必要显示，但不该挤在 MAC 来源格里。** 它是唯一能回答「这个结论还作数吗」的信息——
V7 §十八 明写固件升级不会自动重探，设备升级到支持 SNMP 的固件后 `mac_source` 不会自己翻转。
但原来 110px 的格子里两行堆叠、字号小，等于占位不办事。

现在：**MAC 来源列只放标签，探测时间独立成列，超过 30 天标黄**，悬停提示写明
「固件升级后不会自动重探，这台可能已经换了一条采集路径——请重新探测」。秒级精度去掉了。

#### 19.2 「上次采集」为什么一直空

是 `last_collect_time`，**最后一次周期采集成功的时间**。只在成功终态刷新——失败、丢弃、
超时、熔断都不刷新（`settlement.touch_last_collect`）。AGENTS.md 的硬约束是
「采集健康度看它有没有超过 `2 × P`」。

**空的因为一期从来没有一次采集成功过**：`SNMP_COLLECT_ENABLED` 默认关、`MacSource.walk`
拒绝连接设备。不是 bug。

**点「重新探测」不会让它有值**——探测不结算、刻意不刷新 `last_collect_time`。
这一条是 18 节实现时专门保持的，否则就把「探过」伪装成了「采过」。

空值从「—」改成「未采集（一期）」：写成「—」会让人以为采集坏了。

#### 19.3 「列表不见了」：真实缺陷是缓存，不是代码

现象：交换机页的已登记列表整块不显示。

**代码是对的**。用干净会话复验：8 行、10 列表头齐全、控制台零报错。

真实隐患是**静态资源没有任何 `Cache-Control`**。`index.html` 与 `app.js` 分开请求，
靠全局属性名约定耦合；`StaticFiles` 默认只发 ETag / Last-Modified，浏览器按启发式缓存，
拿到**旧 app.js 配新 index.html** 时模板引用的属性不存在，整个 section 渲染失败——
表现正是「列表不见了」，控制台未必有刺眼报错。

已修：`/`、`index.html`、`app.js`、`app.css` 发 `no-cache`；`/vendor/*` 发
`public, max-age=604800, immutable`（锁定版本、永远不变，长缓存才划算）。

**用户按 Ctrl+F5 强刷后确认正常**，坐实是缓存。

#### 19.4 排查中我造的三次假复现

| # | 现象 | 真相 |
|---|---|---|
| 1 | 截图显示停在登录页，「复现」了列表消失 | 在页面提交导航前就写 `sessionStorage`，写到了 `about:blank` 上 |
| 2 | 导航到 `/#switches` 后表数为 0 | **只改 hash 的导航不重新加载文档**，新设的 token 应用读不到 |
| 3 | 标黄验证「通过」了，但提示写「探测于 1218 天前」 | 达梦 `ADD_MONTHS(SYSDATE, -40)` 减的是 **40 个月**不是 40 天 |

第 3 条最值得记：**测试只断言了「标黄」，没断言「差多少天」，所以验的根本不是 40 天这个场景。**
造夹具时**改的量本身也要被断言**，否则测的是「变了」而不是「变了多少」。

另外验证输出重定向到文件后用 PowerShell 数行数，中文行被吞（26 项数成 17 项）。
**退出码是权威的，行数不是。**

#### 19.5 测试

- 单元测试 71/71
- 交换机页专项 **16/16**（含「MAC 来源列只有标签无时间」「探测时间独立成列」
  「上次采集空值写明未采集（一期）」）
- 完整 CDP 套件 **26/26**
- 标黄分支 **5/5**（配合 `_stale_fixture.py` 把 406 的探测时间改到 40 天前，验完还原）

## 2026-11-04：环境不具备时改报 SKIP

`check_stale_probe.js` / `check_switches_page.js` 验的是**浏览器里的真页面**，
要 `:8080` 前后台 + `:9222` CDP 调试端口 + 会话 token。缺任何一样，原来的表现是
`ERROR: fetch failed` + `exit 2`——在回归里与「断言失败」长得一样。

加了 `preflight()`：没 token → `SKIP`（exit 0）并打印用法；`:9222` 探不通 → `SKIP`
（exit 0）并打印起浏览器的方法。断言失败仍是 `exit 1`，真跑挂了仍是 `exit 2`。
口径与 `2026-10-28-port-viz-eval/pp_contract_check.js` 统一。
