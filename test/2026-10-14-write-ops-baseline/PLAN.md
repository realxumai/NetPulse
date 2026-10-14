# 写入类操作测试计划（192.127.241.27）

**设备**：FutureMatrix S5735S-S48T4X-A，VRP 5.170 (S5735 V200R022C00SPC500)，sysname `test`
**Netmiko `device_type`**：`huawei_vrp`（step1 实测确认；**V7 §九记的是 `huawei`，待更正**）
**凭证**：`switches.ssh_profile_id` 指向的档案，SSH 用户 `admin`，端口 22

## 为什么要有这份计划

一期骨架里没有 enforce、没有解除阻断、没有 trunk（`guard.phase1_enforce_jobs()` 恒返回空，
`httpapi.py` 顶部注释写明「没有解除阻断，没有 trunk，没有 enforce」）。**这台是库里唯一
一台可以做写入实验的交换机**，而后续这些功能迟早要写——那时候如果已经没有设备可连，
开发就只能照文档拍脑袋。

所以这轮的目的不是「把功能做出来」，是**把写入类操作在真实 VRP 上的行为全部测出来、留档**，
让后续脱离设备也能开发。数据是这轮的产物，功能不是。

## 端口分配（安全边界，严格）

基线来自 `step2_config_baseline.py` 的 `display current-configuration` 逐字节存档。

| 端口 | 基线 | 用途 |
|---|---|---|
| GE0/0/2, GE0/0/3 | access + vlan 13，**无 shutdown**（管理 up / 物理 down） | T2 shutdown 实验 |
| GE0/0/4, GE0/0/5 | access + vlan 13，**无 shutdown** | T3 isolate_vlan 实验 |
| GE0/0/6 | access + vlan 13，**无 shutdown** | T7 重启动态验证 |
| GE0/0/10, 0/0/11, 0/0/12 | 仅 `shutdown`（默认 access + vlan 1） | T4 trunk 追加 VLAN |
| **GE0/0/1** | access + vlan 321，**`up/up`** | **禁碰**（下挂真实设备） |
| **GE0/0/48** | `description uplink-trunk-to-26` + trunk 177/241/321，**`up/up`** | **禁碰**（上联 .26） |
| Vlanif241 / NULL0 / MEth0/0/1 | 管理口与虚接口 | **禁碰** |

选 `GE0/0/2~6` 做 shutdown 的理由：它们**管理 up / 物理 down**，admin 状态变化看得见
（`down` → `*down`），而物理上本来就没链路，**不会误伤任何下挂设备**。
`GE0/0/7~46` 已是 `*down`，在它们身上做 shutdown 看不出任何变化，等于白测。

可用 VLAN：`1`（默认）、`13`、`177`、`241`、`321`。

## 不可回退的红线

1. **绝不执行保存命令**：不 `save`、不 `write memory`、不调 Netmiko `save_config()`。
   这是 V7 的硬约束，也是 T7 重启验证的前提——一旦保存，「重启后自动恢复」就无从验证。
2. **每个实验端口做完立即恢复到基线**，不留跨步骤的残留配置。
3. **禁碰组一个字节都不写。**
4. 每一步**前后都读回配置存档**：靠记忆回答不了「恢复干净了没有」，只能逐字节比对。

## 测试项

### T1 配置下发基础：视图与 driver（其余全部的前提）

Netmiko 的 `send_config_set` 会不会自动 `system-view`？V7 §4.3.2 只用它跑过 `send_command`
（只读），**写入路径一次都没验证过**。如果 driver 不自动切视图，写入会静默失败或报
「Unrecognized command」。

- T1.1 不手工进 `system-view`，直接 `send_config_set(["shutdown"])`，记录回显
- T1.2 确认命令是否真的进了 running-config
- T1.3 确认 session 当前视图状态

### T2 shutdown（阻断手段一）

- T2.1 下发 `shutdown` on GE0/0/2，记录回显原文
- T2.2 读回验证：running-config 出现 `shutdown`；`display interface` 的 PHY 变 `*down`
- T2.3 `undo shutdown` 恢复，读回确认与基线逐字节一致
- T2.4 **幂等性**：连续两次 `shutdown`，看是否报错、是否产生冗余配置行
  （关系到 §5.2 第 5 条「同一端口不另插第二条未释放成功记录」的判据）
- T2.5 **不保存的静态证明**：下发后不 save，确认 `display saved-configuration` 不含该 shutdown

### T3 isolate_vlan（阻断手段二）

**先确认命令名**：V7 通篇写的是语义 `isolate_vlan`，没有落到具体命令。
华为 VRP 上到底是 `isolate-port vlan <id>` 还是 `port isolate vlan <id>`，**必须实测**，
不许照网上抄（本仓库已经因为抄错过 5 次 OID）。

- T3.1 确认命令名与语法
- T3.2 下发 on GE0/0/4，记录回显
- T3.3 读回验证 running-config 出现什么行
- T3.4 `undo` 恢复，读回比对基线
- T3.5 与 `port default vlan` 的关系：隔离 VLAN 与 access VLAN 是否互相影响

### T4 trunk 追加 VLAN（V7 §二十一）

在 **GE0/0/10** 上做，**绝不碰 GE0/0/48**（那是到 `.26` 的真实上联）。

- T4.1 GE0/0/10 改 `port link-type trunk` + `port trunk allow-pass vlan 177`
- T4.2 **核心问题：`port trunk allow-pass vlan add 241` 是追加还是覆盖？**
  V7 §二十一 明确把这个不确定性写了出来，并要求「§15.8 确认是追加语义时，才允许只提交这一个
  VLAN；确认是替换语义时，提交的集合必须等于 读到的集合 ∪ {新 VLAN}；**确认不了的固件不得
  apply**」。这轮就在实机上把它确认掉。
- T4.3 读回 VLAN 集合，验证语义
- T4.4 `undo port trunk allow-pass vlan 241` 移除，验证集合回到原值
- T4.5 恢复 GE0/0/10 到基线（access + shutdown）

### T5 失败模式与边界（对「没有设备时」的开发价值最高）

正常路径可以照文档写，异常路径只能靠实测。

- T5.1 **对不存在的端口下发**：`GigabitEthernet0/0/99`，记录 VRP 报错原文与退出形态
  → 后续判定 enforce 成功/失败的依据
- T5.2 **视图外下发**（与 T1.1 呼应，确认幂等）
- T5.3 **大输出的分页与 read_timeout 边界**：记录 Netmiko 在 `huawei_vrp` 下
  `display current-configuration` 的耗时，供后续写 enforce 定超时参数
- T5.4 重复下发同一命令的幂等性（与 T2.4 合并观察）

### T6 快照字段的可解析性（V7 §5.6 的 7 个字段）

§5.6 要求阻断前把 `link_type` / `access_vlan` / `native_vlan` / `allowed_vlans`（文本）/
`voice_vlan` / `admin_status` / `port_role` 快照进 `port_config_snapshots`。
**表已建好**（`001_schema.sql:139`），但**字段能不能从 `display current-configuration interface`
解析出来，一次都没验证过**。

- T6.1 在 access 端口（GE0/0/3）与 trunk 端口（GE0/0/10，T4 之后临时保持 trunk）上各解析一次
- T6.2 记录哪些字段拿得到、哪些拿不到（`voice_vlan` / `native_vlan` 在未配置时根本不出现）
- T6.3 结论直接决定 `port_config_snapshots` 的落库策略：拿不到的字段存 NULL 还是存哨兵值

### T7 重启动态验证（最后兜底）

V7 硬约束：「准入的 `shutdown` 与 `isolate_vlan` 绝不下发保存命令。设备重启后端口必须自动
恢复——这是最后一道兜底。」目前只有 T2.5 的静态证明，**没有动态证明**。

- T7.1 在 GE0/0/6 下发 `shutdown`，**不保存**
- T7.2 `reboot`（用户已授权；期间设备不可达数分钟）
- T7.3 重启后读回 GE0/0/6，确认已自动回到基线（access + vlan 13 + 无 shutdown）
- T7.4 同时验证 saved-configuration 与 running-config 的一致性

## 执行顺序与产物

`step3`(T1+T5) → `step4`(T2) → `step5`(T3) → `step6`(T4) → `step7`(T6) → `step8`(T7)

每步产出：脚本 + 读回的配置存档 + 结论。全部跑完后写 `NOTES.md`，
**结论回写 V7 对应章节并记 `CHANGELOG.md`**（`test/` 的内容随时可清理，不是权威）。
