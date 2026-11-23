# P2/P3/P5 真机链路与自动升级 shutdown（.26，2026-11-20）

## 目的与边界

在 `.26`（`switches.id=111`，`241.26|4#3F_ICN`，`V200R010C00SPC600`）上走通
「隔离 VLAN 下发 → 未授权隔离 → 白名单自动恢复 → 连续 3 轮升级 shutdown → 人工恢复」。
**测试终端接在 `GigabitEthernet0/0/9`（ifIndex 13），MAC `24:97:ed:1b:d3:29`；全程不 `save`。**

- 时间：2026-11-20 00:22–01:07 UTC（本地 08:22–09:07）
- 开关：`ENFORCE_MODE=apply`（测完已恢复 `off`），`CONFIG_PUSH_ENABLED=1`
- 策略：临时 726（端口 111/13，`isolate_vlan` 3500、`auto_restore=1`、`escalate_after=3`）；
  `.27` 的 454 临时停用，测完恢复启用

## P2 隔离 VLAN 下发包（首次真正 apply）

| 项 | 结果 |
|---|---|
| dry-run | `state=planned`，VLAN 3500 不存在，命令 `vlan batch 3500` |
| apply | 票据 `ui-cfe97f5c393f4ff3b53f31fe`，`state=applied`，`readback.vlan.state=ok` |
| 快照 | `before_sha d9543045…` → `after_sha c516c098…`，`startup_saved=false` |
| 独立只读核对 | `display vlan 3500` 存在、Ports 列为空；`display saved-configuration \| include 3500` 为空 |

**首次 apply 失败并暴露一个部署问题**：`netpulse-ops-worker` 还是 P5 前的进程，模块缓存里的
`models` 没有 `IsolateWatch`，任务在 `main → httpapi → block_records` 导入时 `ImportError`，
票据永久停在 `applying`。重启 ops worker 后重投同一票据成功。**改代码后六个 unit 都要重启，
包括 ops worker**；`trap_target_apply` 任务目前没有「任务级异常 → 票据 failed」的兜底，
卡住的票只能重投。

## 发现并修复：11-05 起的幂等栅栏旧 token 问题

`.26` 每轮 `settle.applied=false`、`poll_seq` 冻在 462、`last_collect_time` 停在 11-05。
原因：11-05 B3-2 把 token 改成「13 位毫秒 + 后缀」并用字典序 `<` 比较，而旧的
`uuid4().hex`（32 位十六进制，如 `6f71c8…`）以 `6/f/9` 开头，**恒大于**新 token 的 `1` 开头 →
栅栏永远拒绝。全网实测 **73/77 台**是旧格式（4 台新格式），从 11-05 起台账、端口计数、
`poll_seq` 都没推进；检测靠内存仍出事件，所以现象是静默的。

修复：`collect_store.persist_switch` 的栅栏增加「长度不等于当前 token 长度 → 视为无可信 token」
（写一次新 token 后恢复单调比较）。用例 `test_legacy_token_format_does_not_block_forever`。
重启 worker 后 `.26` 当轮 `applied=true`、`poll_seq 462→463`；15 分钟内其余设备追平
（76/77 台 `last_collect_time` 新鲜，0 死锁、0 异常）。

## P3/P5 真机时间线（UTC）

| 时间 | 事件 |
|---|---|
| 00:27:28 | 普通阻断路径隔离成功：记录 553、`isolate_applied`、`port default vlan 3500`，`original_vlan=321` |
| 00:40:47 | 栅栏修复后看护开始计数：`isolate_keep / unauthorized_present`，扫描 1 |
| 00:43:27 | 加白 `authorized_vlan=321` 后自动恢复：记录 553 `released=true`（`system:isolate_restore`）、看护 `restored`、`isolate_restore` |
| 00:52–00:54 | 删除白名单条目 → 重新未授权 → 新记录 554 隔离成功（`isolate_applied`） |
| 00:56:47 | 扫描 1（`isolate_keep`） |
| 01:02:07 | 扫描 3 → **自动升级 shutdown**：记录 554 `action_taken=shutdown`、看护 `manual_wait`、`isolate_escalate_shutdown`；`cmd_sent` 同时保留隔离与 shutdown 两条 |
| 01:02（设备） | `display current-configuration interface GE0/0/9` 有 `shutdown`；`brief` 为 `*down down` |
| 01:05–01:06 | `undo shutdown` + `port default vlan 321`；设备 `up up`；解除记录 554 → `mark_released=true / released=true` |

## 真机抓到的第二个缺陷：升级换了原配置快照

升级时 `persist_for` 现拍了一份**隔离态**快照（`access_vlan=3500`）并写进记录，于是端口
恢复成 321 后解除仍报 `config_differs`、`released=false`（快照 609=3500 vs 当前 321）。
`block_records.snapshot_id` 的语义是「原配置」，升级只该改动作与 `cmd_sent`。
修复：`_escalate` 成功后把 `snapshot_id` 指回升级前那一份；用例
`test_escalate_apply_shutdown_succeeds` 新增断言。本次记录 554 手动指回 608 后解除成功。

## 清理（已核对）

- 策略 726 已停用；454 已恢复 `enabled=true`；`ENFORCE_MODE` 已回 `off` 并重启 api/worker
- `.26`：`undo vlan batch 3500`；端口配置回到 `port default vlan 321`、`up/up`；
  running-config sha256 `d7d03621…` = 11-19 P3/P5 基线（未 save）
- 临时白名单（4609）已删；无未释放阻断；看护 `restored`
- 记录 553/554 保留为证据（均已 `released=true`）；审计 `isolate.auto_restore` /
  `isolate.auto_shutdown` 各一条保留

## 未覆盖

- 未验证「升级失败保持隔离」的真机路径（会让日志/状态进入失败分支，本次没有造失败）。
- 未验证 `suspect_cascade` / 多 MAC 口转人工的真机现场（离线用例覆盖）。
