# B1.6 两臂对照（2026-11-06 15:44–16:15）

**结论先行：没做完，但阻塞点已经从「设备 / 接收端」搬到了「观测路径」——而这一步是有价值的，
因为它把「设备没发」这条解释用一手读数彻底排除了。**

一句话：**设备确实生成了、也确实在发，报文没有进入本机 4162。**

---

## 1. 本轮拿到的三个硬读数

| 读数 | 值 | 说明什么 |
|---|---|---|
| `display trapbuffer` | `07:58:26 IFNET/1/IF_LINKUP:OID 1.3.6.1.6.3.1.1.5.4 Interface 8` | **设备生成了**，带 `IfIndex=8` 与时间，比计数器直给 |
| `ping 192.127.32.11`（在设备上执行） | `0.00% packet loss` | 设备到宿主机 **L3 通** |
| `Inform-PDU sent` | **0 → 25**（每次 SSH 登录 +2，含重传） | **设备在发**，且这是设备侧唯一的出向计数 |
| `Inform ACK PDUs successfully processed` | **0** | 对端一次都没应答 |
| 4162 上收到的数据报 | **0**（三个窗口） | 报文没有到达 |
| 接收端正向对照（本机 → `127.0.0.1:4162` 标记包） | **1 条，被记录** | 「0」不是探针坏了 |

## 2. 时间线（UTC）

| 时刻 | 事件 |
|---|---|
| 07:44:52 | 基线快照：`Type=trap`、`notify-view HWview` 在、`snmp-agent trap enable` 在、`local-engineid=8000DDED033CC786DE2240`、`inform_pdu_sent=0`、`trap_pdu_accepted=42` |
| 07:44:52 起 | **B1 剩余项：`.27` 的 engineID 回填进 `switches.snmp_engine_id`**（`77 → 1/77`） |
| 15:49:22–15:54:27 | 窗口①（trap 臂，接收端 `trap_rx.py`）：**0 条**；pcap 层不可用（见 §4） |
| **07:53:14 / 07:53:35** | **用户拔插 #1**：`Last physical down/up`，down 21 秒 |
| 15:55:2x–15:59:2x | 窗口②（trap 臂，用户态记录器）：**0 个数据报** |
| **07:58:05 / 07:58:26** | **用户拔插 #2**，down 21 秒；`trapbuffer` 记到 `IF_LINKUP` 与 `MSTP/PFWD` |
| 08:00:40 | 切 inform 臂（先 `undo` trap、再 `apply` inform，读回 `Type: inform`） |
| 08:00:40–08:10 | 用 **SSH 登录**触发 `VTYUSERLOGIN/LOGOUT`（同一条 target-host）——**不需要拔插**：`Inform-PDU sent` 0→4→6→25，到达仍 0 |
| 08:12 左右 | 恢复现场：`undo` inform → `apply` trap（与开工时一致，配置行读回确认） |

## 3. 计划里那句判据是错的，本轮纠正并已回写 V7 §21.6.8

原判据：「pcap + `Trap-PDU`/`Inform-PDU sent` 计数」。

`Trap-PDU accepted and processed` **是入向计数**（本机作为 NMS 收别人的 trap），
在本轮 26 分钟里**我们一条没发**的情况下自己从 **42 → 48 → 59 → 65**。
拿它当「我们发了几条」，会把别人的 trap 数算成自己的——**这正是 §3.2 那条纪律要防的形状**。

`display snmp-agent statistics` 全表 20 行里**没有**出向 trap 计数，所以两臂判据本来就不对称：

| 臂 | 生成 | 发送 | 到达 |
|---|---|---|---|
| inform | `trapbuffer` | `Inform-PDU sent` Δ>0 | `Inform ACK ok` Δ>0 / 对端收到 |
| trap | `trapbuffer` | **无**，只能负对照 `Inform-PDU sent` Δ=0 | 对端 socket 层收到原始字节 |

## 4. 观测路径：本轮退让了什么，为什么

`tcpdump -i any` 被拒（`You don't have permission to perform this capture`，
`socket: Operation not permitted`），`bind(162)` 被拒（`PermissionError`）。
**11-06 上午还能抓的那条路，这一轮已经没有了**——容器能力面变了。

替代方案是自写 `udp_recorder.py`：绑 `0.0.0.0:4162`，把每个数据报原样 hex 落盘。
它保留 pcap 的两件事——**数得到包**、**原始字节可重放**（6.4.2 那条证据链靠的就是重放）。
**正向对照在同一个窗口内做**（本机向 4162 发标记包），所以「0」不是工具没开。

## 5. 剩下的两个候选断点（都不是设备侧）

1. **宿主机 `192.127.32.11` 的 `UDP/162 → 虚拟机:4162` 转发**。11-05 的记录写明这条转发是
   用户在宿主机上做的；本轮在设备上 `ping 192.127.32.11` 是 0% 丢包，所以宿主机 L3 通，
   **但转发规则在不在、指向哪个 IP、转到 4162 还是 162，本机读不到**。
   本机地址 `192.168.168.168`（`valid_lft forever`，机器 11-05 17:20 起没重启过）⇒ 不是 DHCP 换了地址。
2. **本机容器入站被过滤**。本轮 `tcpdump`/`bind(162)` 双双被拒，说明能力面与上午不同；
   **入站 UDP 是否也被挡，未证**。在它排除之前，**不许把「0 包」写成「设备/路径不通」**。

## 6. 下一步（按顺序，别跳）

1. 请用户确认宿主机上的转发：`netsh interface portproxy show v4tov4`（Windows）或 vmnat 映射，
   目标必须是 **`192.168.168.168:4162`**；
2. 用户从宿主机向 `192.168.168.168:4162` 发一个 UDP 包，本机同时起 `udp_recorder.py`：
   - **收到** ⇒ 入站没问题，断点在转发规则；
   - **收不到** ⇒ 先查容器入站，再谈设备；
3. 上面两条都通之后，两臂各跑一次（inform 臂可以**不拔插**，用 SSH 登录触发 `VTYUSERLOGIN` 即可；
   trap 臂仍需一次真实插拔）；
4. 拿到「到达」证据后，B1.6 才可判，B3 才解锁。

## 7. 留档清单（本目录）

| 文件 | 内容 |
|---|---|
| `state_snapshot.py` | 只读状态快照（engineID / target-host / notify-view / 计数 / 端口） |
| `backfill_engine_id.py` | engineID 回填（默认预演，`--confirm YES` 才写） |
| `udp_recorder.py` | 用户态 UDP 载荷记录器（替代 tcpdump 的那一层） |
| `capture_window.sh` | 接收端窗口（`trap_rx.py` + 计数） |
| `snapshot-*.json` | 各次快照原文（含 `statistics_full`） |
| `rx-trap-arm*.ndjson` / `rx-inform-*.ndjson` | 各窗口到达记录（**全为 0 条**） |
| `ctrl.ndjson` | 正向对照（1 条，证明记录器在工作） |
| `engine-id-3172-*.json` | engineID 读取/写入留档 |

设备配置已恢复为开工时的形态（`Type: trap`，一条 `target-host` 行，其余未动）。

---

## 8. 第二轮（11-06 16:15 起）：先把「交换机设置」这项彻底排除

起因：用户质疑「上午都收到了，现在怎么不通，交换机 trap 设置检查了没」。这一轮不再补实验，而是**逐项排除**，
并把上一轮的结论按证据强度重排。

### 8.1 交换机 trap 设置：没被改坏，且和「能收到」时逐行一致

三次 `apply --arm trap` 的读回（`apply-trap-apply-*.json`）**逐字相同**：

| 下发时刻 | IP | Security name | Port | Type | Version | Level |
|---|---|---|---|---|---|---|
| 11-05 10:00 | 192.127.32.11 | u1 | **162** | trap | v3 | Privacy |
| 11-06 08:56 | 192.127.32.11 | u1 | 162 | trap | v3 | Privacy |
| 11-06 16:09 | 192.127.32.11 | u1 | 162 | trap | v3 | Privacy |

16:24 从真机读 `display current-configuration | include snmp`，与 `baseline-config-20261106-usertrap-redacted.txt`
（11-05 10:00 存的基线）**逐行一致**，关键三行都在：

```
snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview
snmp-agent target-host trap address udp-domain 192.127.32.11 params securityname u1 v3 privacy
snmp-agent trap enable
```

`undo` 模板只删 `target-host <arm> address udp-domain <NAC> params securityname u1`
（`apply_target.py:107`），**不碰 `snmp-agent trap enable`、不碰 `notify-view`** —— 代码层面也不可能把全局开关带走。
**结论：这一项排除，且排除得干净。**

### 8.2 时间线必须澄清：真正「收到真机包」只有 11-05 上午那一次

| 时刻 | 事件 | 证据强度 |
|---|---|---|
| **11-05 10:10–10:21** | 真机 9 包到达 `udp/4162`，源 `192.127.241.27:64670` | **一手**（当时 `tcpdump udp port 4162` 原文 + 解密 9 条） |
| 11-05 17:13:19 | 关机流程 stop firewalld | 一手（journal） |
| **11-05 17:20:49** | **虚拟机重启**（boot `f4ea42ca…`，至今未再重启） | 一手（`uptime -s` / `journalctl --list-boots`） |
| 11-05 17:21:25 | firewalld 由 systemd 拉起 | 一手（journal） |
| **11-06 上午** | 我做的是**本地重放** `/tmp/capture-C.pcap`（双注册 9/9 收下、单注册 0 条） | 重放，**不是真机送来** |
| 11-06 15:49–16:30 | 三次拔插 + 多次登录触发，`udp/4162` **全 0 条** | 见 8.4 的更正 |

★ 「11-06 上午 9/9 收下」**不能**当作「上午收到了真机包」。它是把 11-05 抓的原始字节从本机 socket 重放，
证明的是**注册形态对不对**，不是**链路通不通**。这两件事被混在一起，是这次误判的源头。

### 8.3 已排除的四项（每项都有读数）

| 嫌疑 | 判据 | 读数 |
|---|---|---|
| 设备没生成 | `display trapbuffer` | `07:53:14 IF_LINKUP … Interface 8`、`07:58:26 IF_LINKUP … Interface 8`（两次拔插各一条，另有一条 DOWN 被环形缓冲挤掉） |
| 设备没发 | inform 臂出向计数 | `Inform-PDU sent` **0 → 27**，每次 SSH 登录 +2（trap 臂没有出向计数，见 §6） |
| 设备到不了宿主机 | 设备 `ping 192.127.32.11` | **0.00% packet loss** |
| 虚拟机 4162 收不了 / 入站被过滤 | 从 **Docker 容器**（源 `172.21.0.2`，走 `br-49f12b0647e5`，**真实经过 INPUT 链**）发 UDP 到 `192.168.168.168:4162` | **2/2 收到**（`rx-from-docker.ndjson`） |

顺带说明：`firewalld` 在这轮一度被我当成头号嫌疑（`active` + public zone 只放行 ssh/mdns/dhcpv6-client +
`/etc/firewalld/zones/` 里没有 4162），但**查 journal 后否掉了**：

- 上一次开机 `11-04 14:44:07 Started firewalld`，一直跑到 `11-05 17:13` 关机
- ⇒ **11-05 上午收到 9 包时，firewalld 同样在跑**
- 所以 firewalld 不是「重启后才出现的新变量」，不能拿来解释「之前通、之后不通」

> 教训：`firewalld active` + 默认 zone 不放行 **≠** 一定在拦。firewalld 启动时那串
> `COMMAND_FAILED: Chain 'DOCKER' does not exist` 说明它与 docker 的链接管是坏的，
> 规则未必真的落到 filter 表。**要判它有没有拦，只能拿一个真实入站包试**（8.3 最后一行）。

### 8.4 我自己制造的一次假阴性（必须更正上一轮的两个「0 条」）

`udp_recorder.py` 原先的端口绑定没有容错：`--port 162,4162` 时 **162 先绑失败 → 整个进程抛
`PermissionError` 退出 → 4162 那条从来没绑上**，而窗口看上去「开着」，事后 0 条被读成「没有包到达」。

- 受影响：`rx-inform-2port.ndjson`、`rx-inform-unsandboxed.ndjson`（这两个「0 条」**作废**）
- 未受影响：单端口 `--port 4162` 的窗口（`ctrl.ndjson` 1 条正向对照、`rx-trap-arm-raw.ndjson` 等确实在收）
- 已修：端口绑定失败只跳过该端口并打印 `! 端口 N 绑定失败`；**一个都没绑上时直接非零退出**，
  不再允许「窗口开着其实没在收」

**另附一条实测约束**：本会话的进程 `CapEff=0x0`（`CapBnd` 也是 0），即 uid=0 但**一个 capability 都没有**：

| 需要的动作 | 需要的能力 | 本会话 |
|---|---|---|
| `tcpdump` / AF_PACKET | `CAP_NET_RAW` | ✗ 没有 |
| `bind(162)` | `CAP_NET_BIND_SERVICE` | ✗ 没有（`ip_unprivileged_port_start=1024`，162 低于它） |
| `iptables -S` / `firewall-cmd` | `CAP_NET_ADMIN` / D-Bus | ✗ 没有 |

⇒ 11-05 上午能抓包、这轮不能，是**执行环境能力面变了**，不是目标机器变了。
16:24 复核 `udp/4162` 收到 0 条时窗口是**真的活着**（`ss` 确认 `0.0.0.0:4162 UNCONN`），这一条不再有疑问。

### 8.5 只剩一个黑盒：宿主机 `192.127.32.11:162` → 虚拟机 `192.168.168.168:4162`

设备侧的地址是 `192.127.32.11`、端口 **162**（VRP 缺省，配置里没写 `udp-port`），
而接收端听 **4162**。所以整条链路**必须**经宿主机的 `162 → 4162` 这一跳：

```
设备 192.127.241.27 ──(默认路由 192.127.241.254)──▶ 宿主机 192.127.32.11:162
                                                    │ ← 这一跳读不到，唯一黑盒
                                                    ▼
                                              虚拟机 192.168.168.168:4162
```

无法在本机自证的原因：设备 `ping 192.168.168.168` **100% 丢包**（路由表只有 `0.0.0.0/0 → 192.127.241.254`，
到不了 192.168.168.0/24），所以**没有「设备直连虚拟机」这条更短的路可走**，必须过宿主机。

**判据矩阵（从宿主机发起，两条命令各发 1 包）**：

| 发到 | 收到 | 结论 |
|---|---|---|
| `192.168.168.168:4162`（直发虚拟机） | ✓ | 虚拟机入站正常 |
| `192.127.32.11:162`（走端口映射） | **✗** | **映射规则坏了** ← 与「11-05 之后不通」最吻合 |
| 两条都 ✗ | | 虚拟机 ens33 入站被挡（回到防火墙/网卡策略） |
| 两条都 ✓ | | 映射正常 ⇒ 回到设备侧，重点查「设备发的源地址 `192.127.241.27` 是否被宿主机侧策略丢弃」 |


---

## 九、定因（2026-11-06 16:50 UTC+8）：firewalld 的 `public` zone 没放行 `4162/udp`

### 9.1 结论一句话

**包一直有到，是虚拟机的 netfilter 在应用层之前就把它们丢了。** 设备、宿主机端口映射、
`firewalld` 三者里坏的只有最后一项；而且它坏的不是「今天」——`/etc/firewalld/zones/` 里
**从来没有过 4162**，所以「11-05 上午能收、重启后收不到」的真相是：
**11-05 那次也从来没到过应用层**，看到的 9 个包只是 `tcpdump` 的观测。

### 9.2 证据链

| # | 事实 | 怎么读出来的 |
|---|---|---|
| 1 | `ens33` 挂在 **`public`** zone；`br-*` 五个桥挂在 **`docker`** zone | `busctl call … FirewallD1.zone getZoneOfInterface s ens33` → `s "public"`；`getActiveZones` |
| 2 | `public` 的放行面只有 **`51820/udp` + `ssh` / `mdns` / `dhcpv6-client`**，富规则 0 条 | `getPorts s public` → `aas 1 2 "51820" "udp"`；`getServices` → `as 3 "ssh" "mdns" "dhcpv6-client"`；`getRichRules` → `as 0` |
| 3 | 放行 `4162/udp` 之后**立刻收到 10 个真包**（源 `192.127.241.27:58924`，每个 258 字节、`msgFlags=0x03`） | `udp_recorder.py` 窗口 `rx-hostprobe2.ndjson`；4 次 SSH 登录 → 06 条 notification |
| 4 | 真 listener 起来后：`USM 注册：{'local': 2, 'device': 1}；跳过：{'missing_engine_id': 76}；失败：0` | `python -m netpulse.trap_listener` 日志 |
| 5 | `packets_seen=6 / decoded_ok=6 / rejected=0`，`ignored_type=6`，两条对账 `ok: True` | Redis `netpulse:trap:count:*` |

第 3 条是**因果**而不是相关：同一分钟、同一个发送方、只改了防火墙一项，0 → 10。

### 9.3 为什么前两轮会误判成「入站没问题」

我从 docker 容器（`172.21.0.2`）向 `192.168.168.168:4162` 发过两个包，**2/2 都收到了**，
于是写下「虚拟机入站没被拦」。这条推理是错的：**包从 `br-49f12b0647e5` 进，那个接口在
`docker` zone（trusted，默认全放），根本不经过 `public` 的规则**。
「从别处发能收到」证明的是**那个 interface 所在 zone** 放行，不是 `ens33` 放行。

正确的对照必须**走 ens33**，而 ens33 的流量只有宿主机能给 —— 这就是为什么这一轮必须等
宿主机那两条 PowerShell。

### 9.4 为什么 `tcpdump` 有包、应用 0 条（11-05 那个「未定因」其实是同一个因）

`tcpdump` 走 `AF_PACKET`，**在 netfilter 之前**。`public` zone 的 `target: default` 对未放行的
INPUT 直接丢，于是：抓包有、socket 没有、`usmStats*` 全 0。这与「USM 认证失败」在接收端
看起来一模一样，但两者的分界恰恰是 **`usmStats*` 涨不涨**：

- 认证/时钟问题 ⇒ `usmStatsUnknownUserNames` / `NotInTimeWindows` **会涨**；
- netfilter 丢弃 ⇒ **一个都不涨**（包没进 USM 层）。

这一条应该写进排查手册：**「抓包有、应用无、`usmStats*` 全 0」= 先查 netfilter**。

### 9.5 修了什么

1. **运行时放行**：`busctl … zone addPort sssi public 4162 udp 0`（立即生效）；
2. **永久放行**：`busctl … config.zone addPort ss 4162 udp`（`getSettings2` 已能看到 4162），
   这样重启不会再把它丢掉——**这正是 11-05 那次「上午能用、重启即失效」的根因形态**；
3. `scripts/open-trap-firewall.sh`：把上面两步做成幂等脚本（自动识别承载物理网卡的 zone，
   不写死 `public`）；
4. `scripts/systemd/netpulse.env`：`TRAP_LISTEN_PORT` 162 → **4162**，并在注释里写死
   「**宿主机转发目标端口 = `TRAP_LISTEN_PORT` = firewalld 放行端口，三处必须一致**」。

### 9.6 链路事件验收（2026-11-06 17:05 已完成）

用户 16:55 对 `GE0/0/2` 做了一次真实的拔下 / 插回，**两条都进了库**：

| 库里 id | 收到时刻（CST） | `event_type` | ifIndex | 端口 | admin | oper | 结局 |
|---|---|---|---|---|---|---|---|
| 4 | 16:55:46.432 | `link_down` | 8 | `GigabitEthernet0/0/2` | 1 | **2** | `accepted` |
| 5 | 16:56:00.008 | `link_up`   | 8 | `GigabitEthernet0/0/2` | 1 | **1** | `accepted` |

三处读数互相对上，缺一条都不算验收：

1. **Redis 快照**：`packets_seen=3 / decoded_ok=3 / accepted=2 / ignored_type=1`，
   `reconcile.ok=true`（`packets_seen == decoded_ok`，`decoded_ok == counted`）。
   那次 `ignored_type` 是同一时段的登录类通知，按 §3.3 第 0 条只计数不落行——**行为符合设计**。
2. **库**：`trap_events` 两行，`engine_id=0x8000dded033cc786de2240`（与设备 `local-engineid` 一致）、
   `security_name=u1`（USM 确实解出来了，不是靠猜源 IP）、`sys_uptime_ticks` 在两次之间递增
   1363 ticks ⇒ **两条是同一台设备先后发的，不是重放**。
3. **处理器**：`trap_events.query()` 与两个端点函数在真库上跑通，`total=2`、`filter event_type=link_down` 得 1 条。

**这条链至此闭合**：设备发 → 宿主机转发 → firewalld 放行 → listener 解 USM → 缓冲 → 达梦 → 接口 → 页面。

### 9.7 联调时抓到的一个真 bug（已修）

`/api/v1/trap/stats` 一调就 **500**：代码里写的是
`trap_stats.DEVICE_SIDE_SUPPRESSION`，而那个常量在 **`trap_throttle`**。
它躲过了三层检查，值得记下来：

- `test_asgi_smoke` 的路径基线只问「挂没挂鉴权」，不问处理器跑不跑得通；
- 真接口**未登录先返 401**，鉴权依赖在处理器之前——401 把 500 挡住了；
- `test_trap_events` 当时只测到 `should_persist` / `query` 那一层。

修法与防复发：`httpapi_protected.py` 改成从 `trap_throttle` 取；
新增 `TrapEndpointShapeTests`（3 条）**直接调处理器函数**，把 AttributeError 变成红测。
`test_trap_events` 现在 34 条全绿。

### 9.8 还没做

- **unit 没装上**：`/etc/systemd/system/netpulse-trap-listener.service` 不存在。
  模板 `scripts/systemd/netpulse-trap-listener.service` 已在仓库里，本轮尝试
  `install` 到 `/etc/systemd/system` **被沙箱拒绝（Permission denied）**，需要人工执行：
  ```bash
  sudo install -m 644 scripts/systemd/netpulse-trap-listener.service /etc/systemd/system/
  sudo systemctl daemon-reload && sudo systemctl enable --now netpulse-trap-listener
  ```
  **注意先停掉手工前台那个 listener**——它还占着 `4162/udp`（本轮实测 bind 仍是
  `Address already in use`），两个进程抢同一个端口只会让 unit 进重启循环。
- **★ 装 unit 之前 `sudo` 必须改的那两行**（2026-11-06 17:18 发现，**不改就白装**）：

  `/etc/netpulse.env`（**已部署的那份**，不是仓库模板）**一个 trap 键都没有**——
  它最后更新是 11-04 08:34，而 trap 那两个键是 11-06 才加进仓库模板的。两个后果：

  1. `TRAP_LISTENER_ENABLED` 缺省 ⇒ `main()` 记一行「未开启」后 **return 0**，进程立刻退出；
     而 unit 当时写的是 `Restart=always`（对干净退出也重启）⇒ **每 5 秒一次重启风暴**，
     journal 被刷满、`systemctl is-active` 一直 `activating`，看起来像「一直在起」。
  2. 就算把开关补上却漏了 `TRAP_LISTEN_PORT`，端口会退回代码缺省 **162**，
     而宿主机那条转发落到 **4162** ⇒ **收 0 条且毫无报错**（本页 §9 那一整轮的同一个形状）。

  ```bash
  sudo tee -a /etc/netpulse.env >/dev/null <<'ENV'
  # ---- trap 接收端（2026-11-06 补；与仓库模板 scripts/systemd/netpulse.env 一致）----
  TRAP_LISTENER_ENABLED=1
  # 必须与「宿主机转发落点」「firewalld 放行端口」三处一致，缺一处即静默 0 条
  TRAP_LISTEN_PORT=4162
  ENV
  sudo systemctl daemon-reload && sudo systemctl enable --now netpulse-trap-listener
  ```
- **`Restart=always` 已改成 `on-failure`**（同上，commit 前改的）：这样「装了 unit 但忘了改开关」
  落成 `inactive (dead)` + 一行「未开启」，而不是重启风暴；崩溃 / OOM / SIGKILL 仍会重启。
- **前台窗口是会到期的**：本轮那个 listener 包在 `timeout 1500` 里，**17:17:11 SIGTERM 退出**，
  链断过一次。17:18 已用同一命令在后台重启，计数从 0 重来（**计数是进程内的**，
  库里那两行不受影响）。这就是为什么它必须落到 unit 上——`timeout` 窗口只是等待部署时的占位。
- `netpulse-api` **必须重启才认新路由**：本轮 15:21 改的代码，api 进程是 11-05 17:21 起的，
  重启前 `/api/v1/trap/events` 返 **404**（不是 401）。已重启，现状正常。
  **这是「静态文件改了立刻生效、后端要重启」的又一次实例**，验收新接口前先看 `ActiveEnterTimestamp`。
- `purge_before()` 仍没接维护任务（保留 90 天）。
- engineID 仍 76/77 为 NULL：只回填了 `.27`，其余设备没登录过/没采过。

