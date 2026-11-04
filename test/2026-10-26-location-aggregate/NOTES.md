# 白名单「所在交换机 IP」落到汇聚/网关 —— 根因与修复验证（2026-10-26）

## 结论（一句话）

**汇聚交换机上的聚合口（`Eth-Trunk<N>`）从来没有进过端口表**，`role` 只能读成 `unknown`，
`settle` 的「非上行口」判据（只看 `role`）因此把它当成终端接入口，干道上的 MAC 被写成
「这个终端就在这台汇聚交换机上」。改法是把逻辑口纳入判断、并按名字排除。

## 现场证据（全部来自只读 SNMP walk 与库内查询）

### 1. 白名单落点分布（修复前，2026-10-26 16:2x）

| 落点 | 条数 | 说明 |
|---|---|---|
| 汇聚交换机 2895 `241.254\|XH-HX\|KeBao`（`is_top=1`） | **102** | 其中 **98 条**指向 `ifIndex 42`，另 4 条在 `GE0/0/1~12` 的 `trusted` 接入口（这 4 条是对的） |
| 落在 `uplink`/`downlink` 口 | 2 | 角色后改留下的历史值 |
| 未登记端口（`switch_ports` 无行） | **100** | 2895/42 共 98 条 + 819/65 共 2 条 |
| 无定位（空白，答案正确） | 356 | — |

### 2. `ifIndex 42` 到底是什么（活体 walk，switch 2895）

```
ifName        rows=45 completed=True
ifIndex=42 -> Eth-Trunk1
FDB(私有 L2MAM) rows=222，其中 if=42 共 218 条；其余 4 个物理口各 1 条
switch_ports  max(port_ifindex)=34（只有物理口，没有 Eth-Trunk）
```

即：**一条干道上 218 个 MAC，端口表里连这一行都没有。**

### 3. 全网点同款（一次只读 walk，6 台交换机 / 290 个 MAC）

| 交换机 | 未登记端口 | 该口 MAC |
|---|---|---|
| 2895 `241.254\|XH-HX\|KeBao`（top） | `Eth-Trunk1` | 214 |
| 3173 `6.62\|10-1#APP` | `Eth-Trunk1` / `2` / `3` | 24 / 2 / 4 |
| 406 `241.254\|10-1#HJ`（top） | `Eth-Trunk2` / `3` | 11 / 7 |
| 819 `8.26\|DataCenter` | `Eth-Trunk2` | 11 |
| 2894 `241.253\|XH-HJ\|301#` | `Eth-Trunk1` | 10 |
| 818 `8.2\|Router` | `Eth-Trunk1~4` | 各 1 |

### 4. 为什么写错一次就再也不改（这条最要紧）

`settle` 的 `mac_flap` 分支**刻意「不改 `current_port_*`」**（不知道在哪时不能瞎写）。
而「接入口 + 干道两处都看到」恰好每天都判 `mac_flap`，于是**那个错值一整周没被覆盖**。
修复前 `detection_events` 里 `mac_flap` 累计 34227 条、涉及 838 个 MAC（其中 649 个在白名单里），
最近几轮每轮 131~633 条。

### 5. 抽样反例（说明「本该定位到接入口」）

| MAC | 干道上的落点 | 真正的接入口 |
|---|---|---|
| `bc:5e:33:c3:be:78` | 2895 `Eth-Trunk1` | 407 `GE1/0/8`（`user`/`access`） |
| `24:97:ed:1b:d8:02` | 2895 `Eth-Trunk1` | 2890 `GE0/0/11`（`user`） |
| `24:32:ae:e4:6a:7b` | 2895 `Eth-Trunk1` | 2889 `GE0/0/2`（`user`） |

## 改了什么

1. **`netpulse/portname.py`（新增）**：`is_aggregate_port()`，认 `Eth-Trunk<N>` /
   `Bridge-Aggregation<N>` / `Ip-Trunk<N>` / `Vbdif<N>`。单独成文件是为了让
   `settlement`（纯判定）与 `collect_columns`（SNMP 解析）共用一份正则而不互相依赖。
2. **`collect_columns.port_kind()`** 增加 `aggregate`：聚合口进端口表。
3. **`collect_worker._update_ports()`**：`aggregate` 与 `port` 一样建行/刷新，
   **`role` 仍是 `unknown`**（「采集可以给出建议，但不能写 `role`」）。
4. **`settlement.is_terminal_place(role, port_name)`**：`uplink`/`downlink`/**`management`**
   /聚合口 → 不是终端位置。`management` 是顺手补的（`MEth` 上的 MAC 本来也被当终端位置）。
   `unknown` **仍然算**终端位置——纳管新设备第一轮一个角色都没标，按 `unknown` 拒绝等于
   把 766 个 `link_type IS NULL` 的默认 access 口一起废掉。
5. **`settlement` 自愈**：台账当前位置指向「已被证明不是终端口」的口 → 清空三列 + 写一行
   `device_location_history(change_type='unlocated')`。`persist_round` 为此加了一支
   `location_cleared`（不能靠 `None` 表达：`None` 在那边是 `mac_flap` 的「别动旧值」）。
6. **`enforce_plan.is_access_port()`**：聚合口永不下发（第二道保险；`Eth-Trunk` 的
   `link_type` 我们从来没采过，原来的 trunk 判据对它完全失效）。
7. **`frontend/static/app.js`**：聚合口不进「标为用户」候选；建议列显示
   「聚合口：N 个 MAC，不做准入，也不作终端位置」。

## 验证

### 单测 / 页面校验

| 套件 | 结果 |
|---|---|
| 后端全量（`python -m unittest tests.test_*`，28 个模块） | **602 通过 / 0 失败**（改前 592，新增 10） |
| `check_page_structure.js` | 16 通过 |
| `test_whitelist_list.js` | 38 通过 |
| `check_port_guard.js`（本次新增） | 3 通过 |

> 跑法注意：这台机器的 Python 3.14 里 `unittest discover -s tests` 会报
> `Start directory is not importable`（`tests/` 没有 `__init__.py`，命名空间包不再被
> discover 接受）。按模块枚举同样能跑全量：
> `python -m unittest $(ls tests/test_*.py | sed 's|/|.|g; s|\.py$||')`

### 真机两轮（`ENFORCE_MODE=off`，只读设备 + 写库）

第 1 轮（16:31，77/77 成功）用的还是**上一轮**的端口表（干道行是这一轮旁路列才建的），
所以它体现的是「修复前」的判定；第 2 轮（16:33，77/77 成功）才用上新表：

| 指标 | 修复前最近一轮 | 第 1 轮 | 第 2 轮 |
|---|---|---|---|
| 白名单落在 `is_top=1` 的交换机 | 102 | 102 | **5** |
| 白名单落在 `uplink`/`downlink`/`management` | 2 | 0 | **0** |
| 白名单落在未登记端口 | 100 | 0 | **0** |
| 白名单无定位（空白） | 347 | 347 | **253** |
| `mac_flap` 事件数 | 574 | 574 | **329** |

第 2 轮的位置历史：`move` 105 条、`unlocated` 86 条、`disappear` 3 条。
抽样复核：`bc:5e:33…:78` → 407 `GE1/0/8`；`24:97:ed:1b:d8:02` → 2890 `GE0/0/11`；
`24:32:ae:e4:6a:7b` → 2889 `GE0/0/2`。

剩下的 5 条仍落在 2895 上，逐条核对**都是对的**：`GE0/0/1`/`GE0/0/3`/`GE0/0/11`/`GE0/0/12`
（`trusted`）与 `GE0/0/16`（`user`）是这台汇聚机自己机柜里的终端。

## 剩余 329 条 `mac_flap` 的成因（已定位，待人工拍板）

不是聚合口，是**一个没标角色的上联口**：

```
2797  241.51|17-2#_BZJ3  GigabitEthernet0/0/23  role=unknown  link_type=NULL  mac_count=345
      LLDP 对端：853  241.37|17-2#_ZL  GigabitEthernet0/0/1
```

它同时学到 320 `GE0/0/18`、821 `GE0/0/14` 等真实接入口上的 MAC（LLDP 证明对端在册），
于是这些 MAC 每轮都是「两个终端口」→ `mac_flap` → 不定位、不准阻断。

两条路，都是人工动作（**采集不写 `role`**）：
- 端口角色页把 `2797 / GE0/0/23` 标成 `uplink` 或 `downlink`（两者都不作终端位置，效果相同；
  它是朝 853 的链路，按朝向选）；
- 或者点一次「按 LLDP 梳理上联和下联」，让它按顶层距离自己标（`2797` 现在只有 1 个
  `unknown` 口，`mark_clear_link_roles` 会处理它）。

标完再跑一轮，预期 `mac_flap` 从 329 降到接近 0。**本次没有替用户改这个 `role`**：
「哪个口朝上、哪个口朝下」是现场事实，判错的方向是「把该阻断的口放过」。

## 遗留 / 已知影响

- **端口表会多出 `Eth-Trunk` 行**（全网 16 行）。它们 `role=unknown`、`mac_count` 是干道上
  的真实 MAC 数，端口页会显示——这是有意的可见性。`mark_access_ports_user` 与
  `is_access_user_port` 按 `port_kind=='port'` 过滤，不会把它们标成用户。
- **`unlocated` 是 `device_location_history.change_type` 的新取值**。目前没有代码按
  `change_type` 分支（只有 `disappear` 会另写一条 `offline` 事件），加值不影响旧逻辑。
- 修复只解决「位置写错」。**「先放行后定位」那 253 条空白**没有变化：它们要么在未纳管交换机
  后面，要么只出现在干道上。空白是答案（V7 §5.1 末）。

## 2026-11-04：这三条断言其实早就没在守东西了（已重写）

起因是当天做全量回归，发现这个脚本从仓库迁到 Linux 起就一直在 `ENOENT`
（路径写死 `D:/test/NetPulse`，见本节末尾）。修好路径后它立刻「全绿」，
于是顺手做了一次反向验证——**绿得可疑**。

### 原版三条断言的问题

| 原断言 | 问题 |
|---|---|
| `plainUserCandidates` 里有聚合口的排除分支 | 只查源码文本里有没有 `Eth-Trunk`。而这段里正好有一句注释「MAC（2895 的 **Eth-Trunk1** 上是 248 个）」——**注释替代码把断言喂饱了** |
| `suggestionText` 对聚合口给的是「不做准入…」 | 同上，只查文本 |
| 聚合口判据：带编号的才算 | **测试自己第 40 行又抄了一份正则**再拿它做断言。`app.js` 里那份删掉也不会红 |

实测：把候选排除分支改成 `if (false) return false;`，脚本**依然 3/3 全绿**。

### 现在怎么测

三条全改成**把 `app.js` 里的真函数抠出来跑**：

- `isCandidate = new Function("row", <从 plainUserCandidates 里抠出的函数体>)`，
  用真行数据判排除 / 保留；
- `suggestionText` 抠出来真调，断言文案里带 MAC 数、「不做准入」「不作终端位置」；
- 正则通过 `new Function("return " + <从源码里找出的字面量>)()` 取，**测的是 app.js 那一份**，
  并且断言这同一份字面量在「候选排除」与「建议列」两处都出现（判据必须同源）。

**夹具特意反着设**：聚合口那条给 `link_type: "access"`、无 suggestion，也就是
「除了名字像聚合口，它满足成为用户口的一切条件」。否则它会因为 `link_type === "trunk"`
被排除，**断言照样通过而真正守的那条分支删掉也不红**——与 `2026-10-30-status-list`
里「夹具恰好落在断言能通过的那一侧」是同一个坑。

### 三条反向验证（都做了）

| 变异 | 结果 |
|---|---|
| 候选排除分支 → `if (false) return false` | 红 3 条 |
| `suggestionText` 聚合口分支 → `if (false)` | 红 2 条 |
| 正则漏掉 `Vbdif`（两处同改） | 红 2 条 |

### 附：路径

`SRC` 原写死 `D:/test/NetPulse/frontend/static/app.js`。迁到 Linux 后脚本一跑就
`ENOENT`——**脚本自己坏了，报的错却像是「聚合口护栏没了」**。改成按脚本位置反推
仓库根。同批修掉的还有 `2026-10-14-comma-ip-list`、`2026-10-26-port-shutdown`。
