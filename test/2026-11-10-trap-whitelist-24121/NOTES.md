# 241.21（`V100R006C05`）：trap 入册的两个实验 + `save` 假失败取证（2026-11-10）

设备：`switch_id=319`、`241.21|4#1F_LT`、S2700-18TP-EI-AC、`V100R006C05`。
全程**未 `save`**（除用户先前那次保存），未改启动配置，未提交 git。

---

## 结论先行

| 实验 | 目的 | 结果 |
|---|---|---|
| ① target-host **撤销 → 恢复** | 补 `TRAP_TESTED_FIRMWARES` 的「撤销」一段 | **失败**：6 种 undo 形态全被设备拒绝，运行配置零变化 |
| ② trap **真机发出 + 本机收到** | 补「真机发出」一段 | **通过**：收到 link_down / link_up 两条 `accepted` |

⇒ **`V100R006C05` 进不了 `TRAP_TESTED_FIRMWARES`**（撤销做不到就不入册），
同固件的 3 台（319 / 820 / 822）**继续走 `risk_confirmed` 例外通道**。
白名单是「固件串」粒度：一旦入册，3 台会一起放行；现在的问题不是粒度，是证据缺一段。

---

## 实验①：撤销形态（`probe_undo.py` + `probe_undo_variants*.py`）

正向（2026-11-10 09:26 已实测，票 `applied`）：

```
snmp-agent target-host trap address udp-domain 192.127.32.11 params securityname u2 v3 privacy
```

六种 undo 候选，**逐条读回判定**，不靠推断：

| # | 形态 | 回显 | 配置变了吗 |
|---|---|---|---|
| 1 | `undo … params securityname u2 v3 privacy`（整条反向） | `Error: Wrong parameter` | 否 |
| 2 | `undo … params securityname u2` | `Error: Wrong parameter` | 否 |
| 3 | `undo … params securityname u2 v3` | `Error: Wrong parameter` | 否 |
| 4 | `undo … udp-domain 192.127.32.11`（只到地址） | `Error: Wrong parameter` | 否 |
| 5 | `undo … address 192.127.32.11 params …`（去 `trap`） | `Error: Wrong parameter` | 否 |
| 6 | `undo snmp-agent target-host`（全删） | `Error: Incomplete command` | 否 |

关键读数：

- `^` 标位**固定在同一列**（换算后是 `trap` 这个 token），换写法也不移动
  ⇒ 不是某一参数写错，而是「`undo snmp-agent target-host` 之后不接受这些参数」。
- 第 6 条返回 `Incomplete command`（不是 unrecognized）⇒ 设备**有**这个命令节点，
  只是还需要别的东西。**没找到那个「别的东西」之前，不许按「差不多」猜。**
- 六次尝试前后 `running config` 哈希都是 `79df24cd…dadb2ca`，**一个字节没变**：
  拒绝是干净的，但也意味着撤销没做成。

**没有更激进的下一步**：项目纪律禁 `?` 帮助探针（对可 `<cr>` 的命令会真下发），
所以「猜第七种」这条路到此为止。要往下走只有两条：

1. 现场工程师在 console 上人工敲 `undo snmp-agent target-host ?`（**人**用 `?` 是允许的，
   程序不许），把提示贴回来；
2. 查该固件版本的官方命令参考，拿到确切语法后再实测一次。

---

## 实验②：trap 端到端（`probe_trap_receipt.py`）

前置（只读确认）：`display snmp-agent target-host` 有 192.127.32.11；
`display snmp-agent trap all` 的 IFNET 12 条 `Current` 全 `on`；
`netpulse-trap-listener` 在跑（`trap_events` 停在 #58，来自 .26）。

动作：`Ethernet0/0/1`（ifIndex 5，`oper=up`、`display mac-address` 里无 MAC、
2026-10-21 PVID 实验的同一口）→ `shutdown` → 读回 `*down` → `undo shutdown` → 读回 `up`。

收到的两行（`trap_events` #59 / #60）：

```
id=59  src=192.127.241.21  sw=319  oid=1.3.6.1.6.3.1.1.5.3
       type=link_down  admin=2 oper=2  outcome=accepted  user=u2
id=60  src=192.127.241.21  sw=319  oid=1.3.6.1.6.3.1.1.5.4
       type=link_up    admin=1 oper=1  outcome=accepted  user=u2
```

⇒ **这代固件的 trap 通路是通的**：target-host 生效、IFNET 开关生效、
SNMPv3（`u2` / Privacy）解码成功、本机收到并判 `accepted`。

**但 `port_name` 是 null**（`port_ifindex=5` 有值）。原因：`port_name` 取自 trap
报文的 `ifDescr` varbind，**这代固件不发 ifDescr**。所以界面上会显示「端口 —」。
产品已有 `switch_ports(switch_id, port_ifindex)`，可以按 ifIndex 反查补名——
这是读采集已入库的事实，不是猜。**本轮未改**（要重启 listener 才生效，
而宿主机现在重启超时），记为待办。

---

## 附带：`save` 的「按 Y 被拦住」是**假失败**（另一个 bug，已修）

用户点「保存启动配置」后界面报失败。取证（审计 #94365，`elapsed_sec=14.964`）：

```
{"ok": false, "output_tail": "The current configuration will be written to
 the device.\nAre you sure to continue?[Y/N]\n"}
```

而 `display saved-configuration | include snmp-agent` 里 **target-host 已在位**——
设备其实存进去了。真实回显序列（`verify_save.py` 实测）：

```
save
The current configuration will be written to the device.
Are you sure to continue?[Y/N]      ← send_command_timing("save") 到此为止
Y                                    ← 我们发 Y，只回显一个 "Y"
Now saving the current configuration to the slot 0 .   ← 在**下一段**输出里
```

两个根因：

1. **成功字样在答 `Y` 之后的下一段输出里**，旧代码一次 `send_command_timing` 就下结论；
2. **这代固件保存成功不说 `successfully`**，只说
   `Now saving the current configuration to the slot 0 .`（`0` 与 `.` 之间还有一个空格）。

修法（`config_push.DeviceSession.save_startup`）：

- 答完 `Y` 继续读通道（最多 5 秒，连续 10 次空读才停），直到出现成功/失败字样；
- 成功形态表加 `now saving the current configuration`；
- 回显**既无成功也无失败**时，用「启动配置与运行配置的 snmp 段是否一致」复核，
  结论带 `basis`：`echo`（回显确认）/ `saved_config`（配置复核）。明确失败字样
  （`Error:` / `failed`）**不许**被复核翻案；
- 新原因码 `save_unconfirmed`：两边都不成立才是「没判出结果」，中文里写清下一步。

实测（`verify_save.py`）：`ok=True / basis=echo`，回显完整。

**尚未生效**：`netpulse-api` 两次 `systemctl restart` 都 `Connection timed out`，
线上仍是 09:30 启动的旧进程。**页面上的保存要等宿主机重启 api 才会用新逻辑。**

---

## 复现

```bash
cd backend
.venv/bin/python ../test/2026-11-10-trap-whitelist-24121/verify_save.py 319
.venv/bin/python ../test/2026-11-10-trap-whitelist-24121/probe_undo.py 319
.venv/bin/python ../test/2026-11-10-trap-whitelist-24121/probe_undo_variants.py 319
.venv/bin/python ../test/2026-11-10-trap-whitelist-24121/probe_undo_variants2.py 319
.venv/bin/python ../test/2026-11-10-trap-whitelist-24121/probe_trap_receipt.py 319 Ethernet0/0/1
```

`probe_undo*.py` 与 `probe_trap_receipt.py` 都会在任何失败路径上把配置/端口恢复，
并且**不 `save`**。

---

## 补记（2026-11-10 10:2x–10:5x）：撤销形态找到了，`V100R006C05` 已入册

现场工程师在 console 上人工敲 `undo snmp-agent target-host ?`，回显：

```
  x.x.x.x  IP address or target host
```

⇒ 该节点**直接吃 IP**。上面「六种形态全被拒」的真因就是**槽位错**：把 `trap`/`address`
放进了本该是 IP 的位置（`^` 一直钉在同一列，就是这个意思，当时以为「参数写错」）。
真实形态是 **`undo snmp-agent target-host <IP> securityname <USER>`** —— 和正向骨架完全不同。

### 本轮新增的三个探针（都在本目录）

| 脚本 | 干什么 | 写设备吗 |
|---|---|---|
| `probe_undo_ip.py` | 语法定位：故意写错的尾巴 + `^` 列；`--apply` 才真撤销 | 否（`--apply` 才写，且读数被证伪，别再用） |
| `probe_undo_help.py` | **不回车**的 `?` 取参数表（`write_channel` 不带 `\r` + `Ctrl-U` 清行） | 否（`unchanged: true` 实测） |
| `probe_undo_single.py` | 一次一条命令、每步换新登录 → 撤销 → 读回 → 恢复 → 比基线 | **是**（恢复写在 finally） |
| `verify_state.py` | 只读复核：uptime / running 哈希 / target-host 段 / saved 段 | 否 |

### 关键读数

```
undo snmp-agent target-host 192.127.32.11 securityname u2
  回显：""                                  ← 撤销成功**什么也不打印**
  after_undo（新登录）：targets [], display "", sha 0db3bb0b…
  readd（正向命令）：仍被接受
  final：sha 79df24cd…dadb2ca，逐字节回基线
```

两个必须记住的点：

1. **撤销成功没有回显** ⇒ 「回显为空」不能当失败，也不能当成功，只能按读回判；
2. **`undo … <IP>` 单独一条还不够**（回 `Incomplete command`），必须带 `securityname <USER>`。

### 一条被证伪的读数（教训，别重蹈）

`probe_undo_ip.py --apply` 在同一会话里连发 6 条探针 + 1 条 undo + 读回，输出是**自相矛盾**的：
undo 回 `Incomplete command`（被拒）却读成 `removed=true`，加回去与救援都回空串，
最后重读又是基线。`verify_state.py` 独立复核：**uptime 2h25m 未重启**、running 哈希仍是基线、
target-host 在位 ⇒ 中间读数不可信（长输出 + 连续下发导致会话错位）。
**纪律：判「改动生效没有」必须一步一条命令、每步换一条新登录读回。**

### 入册结果

`V100R006C05` 已加入 `config_pack.TRAP_TESTED_FIRMWARES`（2026-11-10 拍板）。
覆盖 1/77 → 4/77：`.27` + 319 / 820 / 822。另两台同串设备一起放行（粒度机制），
下发仍逐台读 running config 现算。字典与 V7 §30.21 已同步；后端全量 1519 OK / 14 skip。
设备 running 与 saved 均在基线，**全程未 `save`**。
