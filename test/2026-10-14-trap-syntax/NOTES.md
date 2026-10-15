# §15.10 第 1 条：`.27` 上真配一条 `inform`，用报错信息反推完整语法

前置是 `step2_safe_probe_and_scan.py`（安全探针 + 全网扫描），本目录内一并留档。

## 结果：完整语法拿到了

```
snmp-agent target-host inform address udp-domain <IP> params securityname <user> v3 privacy
```

设备 `display snmp-agent target-host` 的完整回显：

```
Target-host NO. 1
  IP-address    : 192.0.2.100
  Domain        : -
  Source interface : -
  VPN instance  : -
  Security name : u1
  Port          : 162          ← 印证 §21.6.3 第 4 条「默认 162」
  Type          : inform
  Version       : v3
  Level         : Privacy
  NMS type      : NMS
  With ext-vb   : No
```

**§21.6.3 的骨架至此完整验证通过。**本轮未打开任何 trap feature、未触发任何通知。

## 三个发现

### ① `params` 是必填的，而报错信息就是答案

先发不带 `params` 的短命令：

```
snmp-agent target-host inform address udp-domain 192.0.2.100
                                                                   ^
Error:Incomplete command found at '^' position.
```

`^` 正好落在 IP 之后 → **后面还有必填项**。这就是**报错信息当答案**的价值：
比继续打 `?` 安全得多，因为 `?` 一旦参数够了就会执行命令。

### ② ★ Trap 侧版本与 target-host **联动**，不需要单独下 `sys-info version`

**这条推翻了 2026-10-14 上一轮写进 §21.6.3 的结论。**上一轮据「Trap 侧三项全 disable」
推断「必须先单独打开 Trap 侧 v3，否则配了 target-host 也不发」，实测是错的：

| 时刻 | `display snmp-agent sys-info version` 的 Trap 行 |
|---|---|
| 配 target-host 之前 | `SNMPv1:disable, SNMPv2c:disable, SNMPv3:disable` |
| 配 inform v3 **之后** | `SNMPv1:disable, SNMPv2c:disable, SNMPv3:enable` |
| **undo 掉 target-host 之后** | `SNMPv1:disable, SNMPv2c:disable, SNMPv3:disable` |

**配 target-host 会自动把 Trap 侧的对应版本置 enable，撤销后自动恢复 disable。**

所以那个 `disable` 只是「还没配 target-host」的外在表征，**不是独立开关**。
`sys-info version` 配置里始终只有一行 `snmp-agent sys-info version v3`（Polling 侧），
Trap 侧是由 target-host 带出来的。

**对本方案的影响**：§21.6.3 第 3 条原来那条「先下发打开 Trap 侧 v3 的命令」**删掉**——
本来就没有这条命令，版本与级别写在 target-host 的 `params` 里即可。

### ③ ★ `undo` 的参数规则与正向命令**不一样**

试了三个变体：

| 写法 | 结果 |
|---|---|
| `undo …udp-domain <IP>`（不带 `params`） | `Incomplete command found` |
| `undo …udp-domain <IP> params securityname u1 v3 privacy`（完整正向形式） | **`Too many parameters found`** |
| `undo …udp-domain <IP> params securityname u1` | **成功** |

**规则：`undo` 要写到 `params securityname <user>` 为止，版本和级别不能出现在 `undo` 里。**

这一条对 §21.6.5 的「撤销走 `no` 前缀、不为反向操作另写模板」是直接约束——
**照抄正向命令去撤销会直接失败**，必须写成截断形式。

**而且这次 `undo` 是干净移除、没有变成 `undo` 残留**——与上一轮 `trap enable` 那次不同。
说明 target-host 这类**带完整参数身份的配置**（IP + securityname 联合标识）可以正常撤销，
而被撤销后变成一条 `undo …` 记录的那种，发生在别的命令形态上。**不可外推。**

### ④ 安全探针判据成立

`?` 只打在「必填参数未满足」的层级，三次全部打印帮助、**无一次执行**，
配置哈希前后一致（`3963c5541a304e6a…`）。

逐层结果：

```
snmp-agent target-host inform ?                     →  address
snmp-agent target-host inform address ?             →  udp-domain
snmp-agent target-host inform address udp-domain ?  →  X.X.X.X  IP address of target host
```

**注意最后一层显示的是值格式而不是关键字列表**——这说明 `udp-domain` 是该层最后一个关键字，
后面只接值。所以「IP 之后还有没有别的关键字」这个问题，**`?` 答不了，只能靠真配一次看报错**。

### ⑤ 全网 77 台扫描：**0 台配过 target-host**

跑 `display current-configuration | include snmp-agent target-host` 扫全网在册设备，
**77 台全部成功、0 台有 target-host 配置**。

两个含义：
- **没有现成的真实语法样本可抄**，本节的语法只能靠真配获得。
- **现场没有任何设备配置了 trap 接收方** —— 也就是 NetPulse 现在**一条 trap 都收不到**，
  Trap 通道在现场完全关闭。**这反过来印证「轮询是唯一可用通道」是现状、不是理论偏好。**

## 清理结果：哈希回到基线

| 项 | 状态 |
|---|---|
| `display snmp-agent target-host` | **空** ✓ |
| running config sha256 | **`3963c5541a304e6a…`**，与本轮配之前基线**完全一致** ✓ |
| Trap 侧 v3 | 自动恢复 `disable` ✓ |
| `display saved-configuration` | **无任何 target-host / trap enable 行** —— 全程从未 `save` ✓ |

**本轮零残留。**唯一还在的 `undo snmp-agent trap enable feature-name IFNET`
是**上一轮**（`step1_snmp_readonly`）留下的，不属本轮。

## 目的 IP 为什么是 192.0.2.100

RFC 5737 把 `192.0.2.0/24`（TEST-NET-1）保留给文档示例。配它而不是网段内的真实地址，
是为了**万一设备真的尝试发包，也不会打扰任何真实设备**。本节只验语法，不需要可达的对端。

## 仍未覆盖

| 条 | 状态 |
|---|---|
| 第 2 条 不写版本默认 v1 | 未验（现在知道 `params` 必填，可以故意漏版本试） |
| 第 4 条 端口 162 可否改 | 未验（`display` 已确认默认是 162） |
| 第 5 条 配置模式下是否发 trap | 未验（需要打开 trap feature 并让对端应答） |
| 第 10 条 读回形态 | **本轮已拿到**：`display snmp-agent target-host` 的完整字段表 |
| INFORM 端到端 | 未验（需要一台可达的对端与 PySNMP listener 同网对接） |

## 敏感信息

`step3_results.json` / `run-output.txt` 含真机 IP 与 sysname，
本轮的 `display current-configuration` 片段含 usm-user 的 **cipher 密文**。
本文一律用占位符。**未取用任何 community 或口令明文。**
目的地址 `192.0.2.100` 是 RFC 保留的不可路由文档地址，不是真实设备。