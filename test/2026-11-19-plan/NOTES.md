# NOTES：2026-11-19 改造计划

## 这个目录是什么

`NetPulse 隔离 VLAN 与白名单 VLAN 改造计划 2026-11-19.md` 是**执行计划，不是规格**。
它把 2026-11-19 评估得到的四件事按推荐顺序拆成 P1–P5，并列出每阶段的改动面、验收判据、
依赖与拍板结果。与 V7 冲突时以 V7 为准；执行中产生的新事实要回写 V7 与 `CHANGELOG.md`。

## 当前状态

- **已拍板（2026-11-19，D1–D10 全部按推荐值），复核后修订版；P1–P5 已实施，计划完成。**
- P1 已改产品代码与开发库（023 四列）；**未改设备配置、未写任何授权 VLAN 值**（初始化只读预演 685 可写）。
- P3 已改产品代码与开发库（024/025），8 条隔离证据重建并校验通过；`.26` 用产品执行器跑通
  「隔离 → SNMP PVID=3500 → PHY up → 恢复 → 哈希回基线」，未 save。**`.27` 未做写入**
  （其固件不在隔离白名单）；**`ENFORCE_MODE=off` 未改**。
- P4 已接 trap 按台探测（`TRAP_TRIGGERED_PROBE=0` 默认关）：请求 ZSET / 10 秒合并 /
  30 秒过期、`claim_probe` 不读写 due、`poll_switch(probe=True)` 不写周期样本。
  单测与真实 Redis 链路通过；**物理拔插未做**（`.26` 无安全空闲 up 口）。
- P5 已实施（026/027/028 迁移、`isolate_watch` 接线、准入摘要 `kinds`、界面看护列与复位端点）。
  `.26` 真机验过恢复路径（造隔离现场 → `_restore` success/restored → PVID 回 321 → 哈希回基线，未 save；
  证据 `test/2026-11-19-p5-watch-26/`）。**自动升级 shutdown 未上真机**（会让测试口断链），
  只由离线用例覆盖；`ENFORCE_MODE=off` 未改，所以周期轮不会触发起任何设备动作。
- 当前运行状态：`ENFORCE_MODE=off`、`isolate_vlan` 已恢复但默认不自动下发；
  **`/etc/netpulse.env` 里 `CONFIG_PUSH_ENABLED=1`（2026-11-19 15:32 复核）**，与 P1 条目里「未开」的记载不同，以本行为准。

## 复核修订（2026-11-19）

- 阻塞项已写进计划：隔离 `block_effect` 改用实时 `pvid`（新增 `switch_ports.pvid`/`pvid_observed_at`）；trap 探测新增 `claim_probe`，不走 `schedule.finish`；P5 改为按端口聚合状态；升级 shutdown 保留 `original_vlan` + `isolate_vlan_id`；`config_push` 为 VLAN 包解耦 address/user/trap 前置；P3 先重建 8 条固件证据。
- 复核还收口了：P1 的 `vlan_observed_at` / 角色谓词 / 外部幂等指纹；P2 的 `unknown` 态、`partial` 不可下发、复用独立 `:save`；P3 的 `policies.py` 入口、解除草稿、历史 isolate、`link_still_up`；P4 的 60 秒抑制与按台合并；P5 的 `manual_wait` 抑制、shutdown 固件闸、`alert_channels.kinds`。
- 明确边界：**shutdown 口没有 link trap/FDB，阶段 2 的自动恢复只对隔离 VLAN 口成立**；P5 自动动作默认关闭。

## 依据

- 2026-11-19 库内只读统计（白名单 912 条、695 条有位置、694 条可解析 VLAN）。**这是快照，实施前重跑 dry-run；`access_vlan` 只在配置备份时刷新。**
- `test/2026-11-19-isolate-vlan-26/` 的 .26 最小验证（链路保持 up、FDB 可见、trap 215/216）。
- 现有代码入口：`switch_capability.py`、`config_pack.py`、`config_push.py`、`enforce_*`、
  `release_service.py`、`trap_listener.py` 等（计划里逐条给了文件锚点）。
- 隔离固件证据：`test/2026-10-21-firmware-whitelist/evidence/` 有 8 份 `c3_*.txt`；`results.json` 当前只有 3 条，P3 前必须重建。

## 清理条件

- P1–P5 全部验收并回写 V7/CHANGELOG 后，本目录可按 `test/` 约定删除；
  结论以 V7 为准，不保留为交付物。
- 若计划被否决，也应删除，不留在 `test/` 里冒充待办。

## 是否已回写

- 计划本身不回写 V7（它是计划，不是规格）。
- P1 已回写 V7 §5.3.2 / §7.4 / §8.3 / §8.7 与 `CHANGELOG.md`（2026-11-19 14:11:01）。
- P2 已回写 V7 §5.5（SNMP 存在性判据更正）与 §30.29、`CHANGELOG.md`（2026-11-19 15:25:04）。
- **P2 实施中的口径偏离**：计划里「当场核对」按 SNMP 定点 GET 写；实测 `.26` 的 Q-BRIDGE 静态/current 表对不存在的 VLAN 也返回 `present`，改为 SSH 只读 `display vlan <vid>`（见 `test/2026-11-19-isolate-vlan-26/NOTES.md`）。
- P3 已回写 V7 §5.2/§5.5/§5.6.2/§7.4/§15.9.2/§30.30（2026-11-19 16:56:20）。
- P4 已回写 V7 §3.3/§30.31（2026-11-19 17:30:52）。
- P5 已回写 V7 §5.2.2 / §7.4.1 / §27.10 / §30.32 与 `CHANGELOG.md`（2026-11-19 18:16:10）。
- P5 复核（2026-11-19 18:53:58）：求值移到结算后、补 `mac_flap` 守卫与升级配额、
  策略停用关自动动作、看护行按端口复用、`manual_wait` 先于动作过滤；计划 D3 的
  「无 SVI / 未被 trunk 承载」两处判据纠正（那是隔离预检，不是恢复预检），
  「人工提前关闭」改为不提供。详见 `test/2026-11-19-p5-watch-26/NOTES.md`。
- P5 二次复核（2026-11-19 19:51:28）：锁忙时不再执行动作、恢复/升级补 `role='user'` + access 护栏、
  白名单 MAC 抖动不恢复、trap 探测轮也 held `manual_wait`、人工解除（含升级后）清看护；
  策略开关严格布尔、VLAN 空读判失败、`watch.mac_count` 保留 NULL。
- **P5 真机闭环（2026-11-20）**：`.26` 上隔离 → 白名单自动恢复 → 3 次扫描升级 shutdown →
  人工恢复全部走通；同时修掉 11-05 起的旧 token 栅栏（73/77 台静默冻结 15 天）与
  「升级换掉原配置快照导致解除永远 `config_differs`」。见
  `test/2026-11-20-p5-escalation-26/NOTES.md` 与 V7 §30.33。