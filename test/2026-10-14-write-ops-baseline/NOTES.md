# 写入类操作实测结论（192.127.241.27）

**测试计划**见 `PLAN.md`。本文件是**实测产物**，用途是：**后续在没有交换机可连的情况下，
写阻断 / 解除阻断 / trunk 追加 VLAN 时，有真实设备的行为数据可依**，不必拍脑袋。

> `test/` 内容随时可清理。**结论已回写 V7 并记入 `CHANGELOG.md`**，本文是过程留档。

## 一、设备与基线

| 项 | 值 |
|---|---|
| 设备 | FutureMatrix **S5735S-S48T4X-A** |
| 固件 | **VRP 5.170 (S5735 V200R022C00SPC500)** |
| sysname | `test` |
| Netmiko `device_type` | **`huawei_vrp`**（实测可用） |
| 凭证 | `switches.ssh_profile_id` 指向的档案，SSH 用户 `admin`，端口 22 |
| 上联 | `GE0/0/48` = `description uplink-trunk-to-26`，trunk 177/241/321，**全程禁碰** |

基线存档：`baseline_running_config.txt`、`display_interface_brief.txt`、
`port_GigabitEthernet0_0_*.txt`。

**⚠ `device_type` 与 V7 §九不一致**：§九写的是 `device_type = huawei`，
实际代码（`mac_probe.py:430`）与实测都是 **`huawei_vrp`**。已回写更正。

## 二、T1 配置下发基础：视图与 driver

**`send_config_set` 自动 `system-view`，不需要手工切视图。** 回显原文：

```
system-view
Enter system view, return user view with Ctrl+Z.
[test]interface GigabitEthernet0/0/2
[test-GigabitEthernet0/0/2]shutdown
[test-GigabitEthernet0/0/2]return
<test>
```

命令**真的进了 running-config**（读回确认，不是只看回显好看）。

> 会话结束时 driver 会发 `return` 回到用户视图。**不要在 send_config_set 之后
> 假设自己还在某个视图里**——每次都显式进 interface。

## 三、T2 shutdown（阻断手段一）

- 下发后 running-config 出现独立一行 ` shutdown`。
- `display interface brief` 的 PHY 列从 `down` 变 **`*down`**（星号 = administratively down）。
  **采集侧 `admin_status` 的判据就在这里**：`*down` → `admin_status='down'`。
- **幂等性有明确信号**：重复下发返回
  `Info: Interface GigabitEthernet0/0/2 has already been shutdown.`
  **配置行数仍是 1，不产生冗余行。**
  → 这意味着「同一端口重复投递 enforce」在设备侧是安全的，但**不能靠它判定首次是否成功**：
    幂等回显与首次回显不同，反而可以用来区分「本次是重复操作」。
- `undo shutdown` 后精确回到基线。

## 四、T2.5 / T7 「不保存 → 重启后自动恢复」（V7 硬约束）

### 静态证明

下发 shutdown 后（**不执行任何保存命令**）：

| 文件 | GE0/0/6 段落 |
|---|---|
| running-config | ` shutdown` + ` port link-type access` + ` port default vlan 13` |
| saved-configuration | ` port link-type access` + ` port default vlan 13`（**无 shutdown**） |

### 动态证明（真实重启）

```
reboot
Info: The system is now comparing the configuration, please wait..
Warning: The configuration has been modified, and it will be saved to the next
startup saved-configuration file flash:/vrpcfg.zip. Continue? [Y/N]:   → 答 N
Info: If want to reboot with saving diagnostic information, input 'N' and
then execute 'reboot save diagnostic-information'.
System will reboot! Continue?[Y/N]:                                     → 答 Y
Comparing the firmware versions
The latest firmware version is in use.
Info: System is rebooting, please wait...
```

**重启后读回：端口精确回到基线**（`shutdown` 消失，`port default vlan 13` 保留）。
SSH 约 **120 秒**恢复，Vlanif241 与上联 GE0/0/48 正常。

**⇒ V7 硬约束「准入的 shutdown / isolate_vlan 绝不下发保存命令，设备重启后端口必须自动恢复」
现在有了完整动态证明，不再是纸面推论。**

### ⚠ reboot 交互的两个坑

1. **提示文本不是 `save or not`**。第一次提问是
   `Warning: ...saved to the next startup saved-configuration file flash:/vrpcfg.zip. Continue? [Y/N]:`
   ——**第一次答 Y 就等于 `save_config()`**，会把 shutdown 写进启动配置，实验前提当场作废。
   **正确序列：第一次答 N（不保存），第二次答 Y（重启）。**
2. **不能用 Netmiko `send_command`**：它默认等 `<test>` prompt，而 reboot 一发出去设备就停在
   确认提示上、不返回 prompt，必然 `ReadTimeout`。必须用 `write_channel` + `read_channel`。

## 五、T3 隔离 VLAN（阻断手段二）——**发现一处语义错配**

逐条试候选命令，设备的真实反应：

| 命令 | 结果 |
|---|---|
| `isolate-port vlan <id>` | **Error: Wrong parameter** |
| `port isolate vlan <id>` | **Error: Wrong parameter** |
| `isolate-port enable` | **Error: Wrong parameter** |
| **`port-isolate enable`** | **被接受**，落配置为 **`port-isolate enable group 1`** |

**⚠ 这与 V7 的 `isolate_vlan` 语义不符。**

- V7 的 `isolate_vlan`（`switch_ports.isolate_vlan_id`）设想的是「把端口切到隔离 VLAN」。
- 这台设备上可用的是 **`port-isolate enable group <n>`**，即**二层隔离组**：
  组内端口互相隔离，**不涉及 VLAN**，`port default vlan 13` 保持不变（已验证）。
- `undo port-isolate enable` 可干净恢复。

**影响**：`isolate_vlan` 这条阻断手段在本固件上**没有对应命令**。
要么改用 `port-isolate enable group`（语义变为「隔离组」，`isolate_vlan_id` 列语义要改），
要么 `isolate_vlan` 只在支持该命令的固件上启用。**已回写 V7 §5.6 第 2 条待办。**

## 六、T4 trunk 追加 VLAN（V7 §二十一）——**语义已确认**

V7 §二十一 原文：「华为部分 VRP 上 `port trunk allow-pass vlan <id>` 会覆盖整表……§15.8
确认是追加语义时，才允许只提交这一个 VLAN；确认是替换语义时，提交的集合必须等于
『读到的集合 ∪ {新 VLAN}』。**确认不了的固件不得 apply**。」

**实测结论（V200R022C00SPC500）**：

| 操作 | 结果 |
|---|---|
| `port trunk allow-pass vlan add 13` | **`Error: Wrong parameter found at '^' position.`** —— **`add` 关键字不存在** |
| `port trunk allow-pass vlan 13`（无 add） | {177,241,321} → **{13,177,241,321}**，**是追加语义** |
| `undo port trunk allow-pass vlan 241` | [13,177,241,321] → **[13,177,321]**，**只移除指定 VLAN** |

**⇒ 与 V7 担心的「覆盖整表」相反，本固件是追加语义。**
所以 §二十一的 apply 可以**只提交这一个 VLAN**，不需要读改写整个集合。
**§15.8 该项已从「待确认」转为「已确认」（仅限本固件版本）。**

### ⚠ 三个操作层的坑

1. **`link-type` 的切换不是可逆的文本操作。** 端口原本是**默认 access（未显式配置）**，
   改成 trunk 再改回 `port link-type access` 后，设备记了一行**显式**配置，
   **与原始状态不逐字节相同**。要完全还原必须再发 **`undo port link-type`**。
   → **快照恢复不能靠「反向命令」，必须按快照逐字段比对后补偿。**
2. **`undo port trunk allow-pass vlan 177 241 321`（一次多个）会 `ReadTimeout`。**
   必须**逐个 undo**，每条之间读回确认。
3. `port link-type trunk` 与 `port trunk allow-pass` 都会返回
   `Info: This operation may take a few seconds. Please wait for a moment...done.`
   ——**这两条是耗时命令**，写入路径的 `read_timeout` 要留余量。

## 七、T5 失败模式（对「没有设备时」的开发价值最高）

### ⚠⚠ 最重要的一条：**Netmiko 对不存在的端口不抛异常**

```
[test]interface GigabitEthernet0/0/99
                ^
Error: Wrong parameter found at '^' position.
[test]shutdown
      ^
Error: Unrecognized command found at '^' position.
```

**机制**：`interface GigabitEthernet0/0/99` 失败后，driver **仍停在 `system-view`**，
于是下一条 `shutdown` 被当成系统视图命令，再次报错。

**⇒ 后续 enforce 判定成功/失败，绝不能只看「有没有抛异常」，必须解析回显文本。**
判据建议：回显中出现 `Error:` 或 `Wrong parameter` 即判失败。

### 视图外下发

`undo shutdown` 直接在 `system-view` 下发 → `Error: Unrecognized command found at '^' position.`
（无副作用，但说明**不进 interface 的写入必然失败**。）

### 耗时基准（定 `read_timeout` 用）

| 命令 | 耗时 | 输出 |
|---|---|---|
| `display current-configuration` | **2.09s** | 5782 字符 / 275 行 |
| `display interface brief` | **4.27s** | 4692 字符 / 69 行 |
| `display mac-address` | 0.51s | 908 字符 / 13 行 |

**`display interface brief` 最慢**（要汇总全部 69 个接口）。

## 八、T6 `port_config_snapshots` 的 7 个字段能否解析

表已建好（`001_schema.sql:139`），**实测字段可得性**：

| 字段 | access 端口 | trunk 端口 | 说明 |
|---|---|---|---|
| `link_type` | `access` | `trunk` | 未配置时**不出现该行**，需判为 `access(default)` |
| `access_vlan` | **13** | `None` | `port default vlan` |
| `native_vlan` | `None` | **`None`** | **trunk 未配 PVID 时读不到**（VRP 默认 PVID=1 但不写进配置） |
| `allowed_vlans` | `None` | **`'177 241 321'`** | **原始文本**，符合 V7「文本，不用数组」 |
| `voice_vlan` | `None` | `None` | 未配置即读不到 |
| `admin_status` | `down` | `down` | `display interface brief` 的 PHY 列，`*down` → `down` |
| `port_role` | — | — | **不是设备字段**，来自本产品台账 `switch_ports.role` |

**三条落库结论**：

1. **`port_role` 不能从设备读**——它是我们的台账列。快照时必须由**应用层从库里取**，
   与设备配置一起写进快照，否则恢复时不知道该把端口设回什么角色。
2. **读不到的字段存 `NULL`，不要填默认值。** 快照的唯一用途是事后恢复，
   一个编造的值会让恢复把端口配到错误的 VLAN 上。
3. **`link_type` 要区分「显式 access」与「默认 access」**（见 §六 坑 1），
   否则恢复后配置文本与原始不一致。建议快照记原始行、恢复时比对后决定是否 `undo port link-type`。

## 九、踩坑记录：本轮 3 次「先查探针」

按 AGENTS.md 的纪律，**探针报的数字在归因到设备之前先查探针**。本轮三次：

1. **SSH 登录失败 `No authentication methods available`** —— 看着像「设备不支持这种认证」，
   实际是 `_switch_probe_credentials()` 的第 4 个参数 `ssh_profile` 传了 `None`，
   `ssh_username` 是 None，**探针根本没提供认证**。
2. **「shutdown 也进了 saved-configuration」（FAIL）** —— `segment()` 用 `return` 当段落边界，
   而整份配置**只在最末尾有一个 `return`**，于是从目标端口一路抓到文件末尾，
   把 `XGigabitEthernet0/0/1~4` 的 shutdown 算到了目标端口头上。**设备是无辜的。**
3. **`expect_string="save or not"` 抓不到** —— 不是设备的问题，是**提示文本与我预期的不同**。
   用 `write_channel` + `read_channel` 把真实文本读出来才定下来。

**共同点**：三次都是「探针的说法」被直接当成了「设备的事实」。
**特别是第 2 条**，差点把「设备把 shutdown 写进了启动配置」这种严重错误结论写进文档——
而那会直接推翻 V7 的一条硬约束。

## 十、后续开发可以直接拿走的东西

1. **下发**：`send_config_set([f"interface {port}", cmd])`，driver 自动 `system-view`。
2. **判成败**：**解析回显找 `Error:` / `Wrong parameter`**，不看异常。
3. **判幂等**：首次无 `Info:` 行，重复下发返回 `Info: Interface X has already been shutdown.`
4. **判生效**：`display current-configuration interface {port}` 是否出现 ` shutdown`；
   `display interface brief` 的 PHY 是否变 `*down`。
5. **快照**：7 字段中 4 个可从 CLI 取，`port_role` 从台账取，读不到的存 NULL。
6. **恢复**：**逐字段比对补偿**，不是简单反向命令；`link-type` 要 `undo port link-type`。
7. **trunk 追加**：本固件是**追加语义且无 `add` 关键字**，直接 `port trunk allow-pass vlan <新>`。
8. **超时**：`display current-configuration` 2.1s、`display interface brief` 4.3s；
   `port link-type trunk` / `allow-pass` 是耗时命令，写入超时要留余量。
9. **reboot（如需）**：`write_channel`，第一次答 N、第二次答 Y，约 120 秒恢复。

## 十一、仍未做

- **`isolate_vlan` 的语义错配未定案**（§五）：是改用隔离组，还是限定固件版本，需要设计决策。
- **没有测「阻断已生效后再下发」的幂等**：`block_records` 未释放成功记录的判据需要这个场景。
- **没有测 trunk 追加在**有真实邻居**的链路上的行为**（GE0/0/48 全程禁碰）。
- **没有测 `display current-configuration` 大输出时的分页边界**（本设备仅 275 行）。
- **换固件版本需重测**：本轮全部结论限 **V200R022C00SPC500**。
  特别是 T4 的追加语义与 T3 的命令名，**不同 VRP 版本可能不同**。
