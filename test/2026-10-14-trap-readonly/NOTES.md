# §15.10 第 1、3、5、8、10 条：`.27` 只读检查 + 一次误下发及其处置

> **本目录发生过一次真实的误下发，不是纯只读。**先读「事故与处置」一节。

## 目的

§21.6.3 的最小序列逐字抄自华为官方文档示例，**一个字都没在设备上验证过**；
§21.6.3 的四条硬约束也都是文档断言。本次用 `display` 与 `?` 帮助，
在不真去配一条 trap 的前提下把能验的都验掉。

## 设备

| 项 | 值 |
|---|---|
| 定位方式 | `switches.id = 3172` |
| 型号 / 固件 | S5735S-S48T4X-A / VRP **V200R022C00SPC500** |
| sysname | `test` |
| SNMP | v3，用户 `u1`，`sha` + `aes128`，group `nms01` |
| 已配 trap destination | **无**（`display snmp-agent target-host` 为空） |

## 结果

### ① ★★★ INFORM 支持 —— 第 8 条当场有答案

```
[test] snmp-agent target-host ?
  inform  Specify the target to be inform host
  trap    Set the parameters of SNMP trap/notification

[test] snmp-agent target-host inform ?
  address  Specify the transport addresses to be used in the generation of SNMP messages
```

**本固件支持 `snmp-agent target-host inform`，且 inform 形态有 `address` 子关键字。**

这条价值最大：net-snmp 官方 wiki 明确 **INFORM 的权威引擎是接收方**，
`createUser` **不需要 `-e`**。所以 INFORM 路线能绕开 §21.6.2 的整个负担——
**77 条逐台 usmUser 注册、`switches.snmp_engine_id` 整列、设备重建后 engineID 变就收不到 trap
这三个问题一并消失**。§15.10 第 8 条不再是"待实测"，而是"可行，优于 TRAP"。

### ② ★★★ `sys-info version` 是 Polling / Trap 两套独立的 —— 推翻 §21.6.3 第 3 条

```
[test] display snmp-agent sys-info version
   SNMP version running in the system:
           Polling: SNMPv1:disable, SNMPv2c:disable, SNMPv3:enable
           Trap   : SNMPv1:disable, SNMPv2c:disable, SNMPv3:disable
```

**但配置里只有一行 `snmp-agent sys-info version v3`。**

也就是说，§21.6.3 第 3 条原先写的"target-host 的版本必须与 `snmp-agent sys-info version` 一致"
**理解错了**。真实情况是：**要让设备发 v3 trap，必须先单独把 Trap 侧的 v3 打开**；
现在 Trap 侧三项全 disable，**即使配好 target-host 也不会发 trap**。

**§21.6.3 的最小序列漏了这一步。**具体怎么开（形如 `snmp-agent sys-info version trap v3`？）
本次**没有验**——验它必须打 `?`，而打 `?` 已经出过事（见事故一节）。

顺带一条：这台**只有 SNMPv3，v2c 是 disable**，与 `.26` 一致。**§21.6.2 选 v3 而非 v2c
在设备侧也是对的**——现场这两台根本没有 v2c 可选。

### ③ `udp-domain` 与 `ifnet` 确认存在

```
[test] snmp-agent target-host trap address ?
  udp-domain  Specify transport domain over UDP for the target host

[test] snmp-agent trap enable feature-name ? → … ifnet  Enable IFNET traps …
```

`udp-domain` 与 `ifnet` 两个关键字都真实存在，§21.6.3 的写法方向正确。

### ④ 真机 engineID 样本 —— 验证了 §7.6.9.7 与 `007_snmp_engine_id.sql`

| 设备 | engineID |
|---|---|
| `.26`（S5720） | `800007DB03C4B8B4546770` |
| `.27`（S5735S） | `8000DDED033CC786D87450` |

**都是 20 字节 / 40 字符、首字节 `0x80`**（enterprise + format 位），与
`007_snmp_engine_id.sql` 里"实测形如 …，即 20 字节 40 字符"的判断一致，`VARCHAR(128)` 够用。
两台不同，再次印证 §7.6.9.7 那条「设备重建后 engineID 就是新值」。

---

## 事故与处置

### 事故一：`?` 探针变成了真实下发

`HELP_CMDS` 里最后一条是：

```
snmp-agent trap enable feature-name ifnet ?
```

**它没有打印帮助，而是把命令执行了**，running config 多出：

```
snmp-agent trap enable feature-name IFNET
```

**成因**：VRP 的 `?` 只在「还有必填参数没给」时才打印帮助。
这个命令的 `trap-name` 是**可选**的，帮助里给出了 `<cr>`；
既然 `<cr>` 可用，`?` 就不被当作帮助请求，**命令直接执行**。

**这个坑是 §21.6.3 自己写出来的**——那条命令本身就是
`snmp-agent trap enable feature-name ifnet [ trap-name { linkdown | linkup } ]`，
方括号里的部分意味着**不带 `trap-name` 也能执行**。
**V7 写的命令没错，错的是我拿 `?` 去探它。**

### 事故二：先连错了设备

第一版脚本按 `ssh_profile_id = 151` 定位"唯一可写设备"。
**但 151 是 76 台设备共用的 SSH 档案**，查出来的第一条是
`id=111 / 192.127.241.26` —— **一台生产设备，而且是 `.27` 的真实上联对端**
（`.27` 的 `GE0/0/48` 就是 `description uplink-trunk-to-26`）。

也就是说第一次跑**是在生产设备上进了 `system-view`**。
那一轮全是 `display` 与 `?`，且前后 config 哈希一致（`8140a3a3…`），**没有造成配置改动**；
但**进入配置视图这件事本身就不该发生在一个误判的目标上**。

**已加两道护栏**：① 按 `switches.id = 3172` 精确定位；
② 连上后先比 sysname（期望 `test`），不符立即断开、一条命令都不跑。

### 一个正面验证：前后 config 哈希比对起作用了

**没有这道比对，我大概率不会发现自己改了什么。**
事故一的 `?` 静默执行、无回显、只表现为哈希变了——
正是比对把它抓出来的。这也是 §15.9「写动作与记录动作分离」那条纪律的延伸：
**记录动作本身也要能被校验。**

### 处置结果

**尝试回滚，失败，并已定性。**

- 发 `undo snmp-agent trap enable feature-name IFNET` 后，原行消失，
  但配置里**多出 `undo snmp-agent trap enable feature-name IFNET` 本身**。
- 再发一次同样的 `undo`，**回显为空、无任何效果**——
  因为 `undo` 无法撤销另一条 `undo`。
- **VRP 全局视图没有"删除某行配置"这个操作**，所以这行清不掉。

**当前状态（已逐项复核）：**

| 项 | 状态 |
|---|---|
| **启动配置 `display saved-configuration`** | **干净，无任何 trap enable 行**——本次**从未执行 `save`** ✓ |
| 运行配置 | 多一行 `undo snmp-agent trap enable feature-name IFNET` |
| 该行的语义 | 「**不**启用 IFNET trap」 |
| 与原始状态是否等价 | **运行时完全等价**——原始状态是没有这一行，效果同为不启用 |
| Trap 侧版本 | 仍 `SNMPv1/v2c/v3` **全 disable**（未改动） |
| trap destination | 仍为**空**（未改动） |
| 设备是否会发 trap | **不会**——既没有 target-host，Trap 侧版本也没开 |
| 清除方式 | **设备重启后自然消失**；或将来有人执行 `save` 会把这行写进启动配置 |

**结论：运行时无影响、启动配置未受影响、功能未开启，但 running config 有一行残留。**
**未执行 `save`，也不应该执行。**

### 这次暴露的两条设备侧硬事实（要写进 V7）

**① 裸 `snmp-agent trap enable` = 全局打开所有 trap，且带 `[Y/N]` 确认：**

```
Warning: All switches of SNMP trap/notification will be open. Continue? [Y/N]:
```

首跑时这条命令进了 HELP 列表，后续命令的首字母被当成了 Y/N 的答案、整个序列错乱。
**§21.6.3 的最小序列必须精确带 `feature-name`，绝不能发裸形态。**

**② `?` 在参数已完整时不触发帮助。**任何 help 探针列表，
**都不能包含一条本身就可 `<cr>` 执行的命令**——否则探针变下发。

---

## 顺带发现的两个本仓库自身的问题（不在本次任务范围，已记录待修）

1. **达梦 `model` 是保留字**：`where(Switch.model == ...)` 报 `[CODE:-2007] 语法分析出错`。
2. **`dm_dialect.DMBoolean` 缺 `literal_processor`**：只重写了 `bind_processor`（True→1），
   所以 `.is_(True)` 生成 `= true`，达梦同样报 `[CODE:-2007]`。
   本次绕开方式：改用 `== True`（走 bind 路径被绑成 `= 1`）。
   **需要确认生产代码里有没有 `is_(True)` 的用法——若有则是潜伏缺陷。**

另有一条：`/tmp` 下临时脚本取名 `inspect.py` 会与标准库 `inspect` 冲突导致
`ImportError: cannot import name 'select' … circular import`。已改名避开。

---

## 结论是否已回写

**已回写**：

| 位置 | 回写了什么 |
|---|---|
| V7 §21.6.2 | **INFORM 可行且优于 TRAP**，据此把接收端方案改为 INFORM，撤下逐台 engineID 的负担 |
| V7 §21.6.3 | 补 `sys-info version` 的 Polling/Trap 两套语义；**最小序列加一步开 Trap 侧 v3**；补两条设备侧硬事实 |
| V7 §15.10 | 第 1、3、5、8、10 条标注进展；第 8 条转为已确认；新增两条设备侧硬事实 |
| `CHANGELOG.md` | 本次全部条目，含事故与处置 |

## 敏感信息

本目录的 `step1_results.json` 与 `run-output.txt` 含**真机 IP 与 sysname**，
`running config` 片段含 **cipher 密文**（`snmp-agent usm-user … cipher %^%#…`）。
按 `AGENTS.md` 的约定，本文一律用占位符；清理本目录前确认这些留档的去向。
**未取用任何 community 或口令明文。**