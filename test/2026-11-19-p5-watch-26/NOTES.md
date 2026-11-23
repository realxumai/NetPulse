# NOTES：`.26` 上让阶段 2 的恢复路径走真机（P5）

## 目的

让 2026-11-19 新增的**产品代码** `isolate_watch._restore` 在真机上跑一次：
VLAN 存在 → 设备侧护栏（`live_refusal_reason`）→ `port default vlan <授权 VLAN>` →
读回 PVID → 链路仍 up → 记录 `released=True`、看护态 `restored` → 写事件与审计。

不证明的部分（明确边界）：**自动升级 shutdown 未做真机**——它会让测试口断链，
风险大于收益；该路径由离线用例覆盖（固件白名单、`cmd_sent` 追加、`original_vlan` 保留、
失败保持隔离）。生产库不写：事件/审计走内存 recorder。

## 环境

| 项 | 值 |
|---|---|
| 设备 | `switches.id=111`，sysname `241.26\|4#3F_ICN`，`192.127.241.26` |
| 固件 | `V200R010C00SPC600`（在隔离与 shutdown 实测清单内） |
| 端口 | `GigabitEthernet0/0/9`（ifIndex 13），基线 PVID 321 |
| 隔离目标 | VLAN 3500（临时创建，跑完删除） |
| 安全 | per-host Redis 锁、先比 sysname、全程不 `save`、`finally` 恢复 PVID 并删 VLAN |

## 结论（2026-11-19 18:1x）

- 先从 CLI 造出隔离现场（`vlan batch 3500` + `port default vlan 3500`），读回 PVID=3500。
- 调 `_restore`：返回 `success / restored / vlan=321`；`record.released=True`、
  `released_by=system:isolate_restore`；看护 `state=restored, hold_enforce=True`；
  写入 `DetectionEvent` 与 `AuditLog` 各一行。
- 设备读回 PVID=321，`display interface brief` 该口 `up up`。
- 收尾恢复 321、`undo vlan batch 3500`（R010 有 `Continue?[Y/N]`，需应答），
  running-config sha256 `d7d03621…` 与基线逐字节相同，**未 `save`**。

## 计划复核（2026-11-19 18:48，六处 + 附带）

1. **求值改到结算之后**：`assemble_round` 新增 `isolate_fn` 回调，在 `run_round` 结算后调用；
   `suspect_cascade` 用本轮 `settled.cascade`、`mac_flap` 用本轮事件。初版在取数前算，两处都用旧数据。
2. **`mac_flap` 守卫**：抖动 MAC 本轮不升级（`reason=mac_flap`），计数照 +1。
3. **单台单轮升级配额**：`MAX_BLOCKS_PER_SWITCH_PER_ROUND`，超出 `skipped_quota`、保持隔离。
4. **策略停用即关闭自动动作**：`auto_restore/escalate_after` 只在 `enabled=1` 生效。
5. **看护行按端口复用**：初版按 `block_record_id` 查，同口旧记录释放后再隔离会 INSERT 同端口 →
   撞唯一约束、整个 poll 事务回滚。现重绑旧行并清零（`test_watch_row_rebinds_when_new_record_on_same_port`）。
6. **`manual_wait` 先于动作过滤**：升级后记录已是 `shutdown`，先按动作过滤会漏掉抑制承诺
   （人工 `undo shutdown` 后下一轮被再次关掉）。
7. 附带：`watch` 块补 `mac_count`；`reset` 对 shutdown 记录 `409 port_shutdown_manual`；
   释放清 `manual_wait`；审计 `detail` 改 JSON；准入摘要补 `isolate_applied`。

计划文档 D3 与恢复写路径同步纠正：**恢复不校验「无 SVI / 未被 trunk 承载」**（那是隔离预检，
业务 VLAN 有网关/被上联承载是常态）；「人工提前关闭」改为不提供（产品不提供手动阻断）。

## 真机前发现的判定错误（已修）

`_restore` 初版照抄了**隔离预检**的两条：`vlan_has_gateway` 与 `vlan_carried_by_trunk`。
这两条问的是「隔离 VLAN 是否真的隔离」；恢复到**业务 VLAN** 时，有 SVI 网关、被上游
trunk 承载都是常态，照抄会把正常业务 VLAN 全部拒掉。已从恢复路径移除，只保留
「VLAN 存在」与「不是 trunk/hybrid、无 voice VLAN」；回归用例
`test_business_vlan_with_gateway_and_trunk_is_restorable` 钉住。

## 二次复核（2026-11-19 19:51，五处）

1. **拿不到 per-host 锁时仍在写设备**：`execute_decisions` 把锁住的记录标 `skipped` 并清空
   `actionable`，但执行循环仍逐条调 `_restore/_escalate`——跨进程锁形同不存在。加 `allowed`
   集合把未入选记录挡在执行段外（用例 `test_host_lock_busy_never_touches_the_device`）。
2. **恢复/升级缺角色护栏**：原只校验记录动作，端口行被改成 `uplink/downlink` 或口变 trunk 后
   仍会写。现在先过 `role='user'` + `is_access_port`，不过则 `manual_wait`
   （`skipped_protected` / `skipped_not_access`）。
3. **白名单 MAC 抖动时也会被恢复**：抖动守卫原来只挡升级。设备可能只是短暂把 MAC 学到该口，
   此时恢复等于按一次假位置改 VLAN。现在白名单只剩且 MAC 在 `mac_flap` 集合内 → 不恢复、计数清零。
4. **trap 探测轮没有 held**：探测不求值，但升级后人工 `undo shutdown`，一次探测会立刻把口再关回去。
   现按 `isolate_watch.manual_wait_ports()` 读出并交给 `plan_round` 记 `held_by_isolate_watch`。
5. **释放清看护只覆盖 isolate 分支**：升级后 `action_taken='shutdown'`，人工解除时看护仍留着
   `manual_wait`，列表出现「已释放 + 人工处理中」。现两条动作都清 `restored/hold=False`；
   对 shutdown 记录的「复位看护」返回 409（`port_shutdown_manual`）。
   另收紧策略开关类型（字符串 `"false"` 不再被 `bool()` 当成开、`escalate_after` 拒绝布尔）、
   VLAN 读回空原文判 `vlan_unreadable`（不下发）、`watch.mac_count` 保留 NULL（不折成 0）。

## 证据

- `evidence/p5-restore-20261119-181016.log`（本次真机输出）。

## 回写

已回写 V7 §5.2.2 / §7.4.1 / §27.10 / §30.32 与 `CHANGELOG.md`（2026-11-19 18:16:10）；
计划状态同步到 `test/2026-11-19-plan/NOTES.md`。
