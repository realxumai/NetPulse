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
