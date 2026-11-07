# 2026-11-07 `241.67`（id=2819）feature 开关零残留撤销实测

## 要回答的问题

`undo snmp-agent trap enable feature-name IFNET` 留不可再撤残留的结论，此前只有
10-14 一次**非受控事故**（`.27` / V200R024C00SPC500）支撑。本轮经用户授权第三台
干净设备做受控实测，覆盖第三个固件代际；同时验证「正向下发原值 `trap disable`」
这一撤销形态是否可用（V7 §21.6.10 原推荐的撤销纪律）。

- 设备：`241.67`（switches.id=2819，`S5735S-L48P4S-A1`，`V200R021C01SPC200`）
- 体检基线：`inspect_67.py` → `inspect-67.json`，`clean_baseline`
  （无 target-host / notify-view / 显式 trap disable 行，IFNET linkDown/linkUp
  均 off，running sha256 = `49a5f47ca654…`，saved 无 trap 行）
- 授权范围：该台可重启、维护窗口内；**不进接口视图、不 save、不写库、不入票据**

## 执行过程（三个脚本，为什么是三个）

| 脚本 | 结果 | 说明 |
|---|---|---|
| `write_67.py` | **被外层 `timeout 300` SIGTERM 打断** | 首跑每步读 7.7KB 全文 + 1309 行 `trap all`，5 步超 300s；打断点在第 4 候选之后、第 5 之前。SIGTERM 不给 `finally` 机会（与 `.26` 轮同一坑）。独立只读复核确认：被打断时无半条命令挂在设备上，被拒命令未改配置 |
| `finish_67.py` | `finish-67.json`：`no_zero_residue_form__feature_switch_excluded` | 补完 U1_repeat：`undo` 重发回显为空、哈希停在 `1bb335d5…` 不变 ⇒ **「undo 撤不掉 undo」在 R021C01 同样成立**。全程 1 条写命令 + 3 条快读 |
| `reboot_67.py` | `reboot-67.json`：`baseline_restored` | 恢复动作独立成脚本：五条护栏全过（哈希确为实验残留、saved 干净、无 target-host/notify-view）才发 `reboot fast`（不 save），答 `Y`，TCP 22 第 24 次探测恢复（299.3s）；重启后哈希**精确回** `49a5f47ca654…`、残留清零、IFNET 仍 off/off |

## 实测结论

1. **`undo … feature-name IFNET` 零残留不可用**：W1（enable，被接受）→ U1（undo）
   后哈希 `49a5f47c… → 1bb335d5…`，多出的正是那行 `undo …`；`undo` 重发回显为空。
   与 R024 事故同形 ⇒ **两个固件代际否证**，不是 R024 特例。
2. **正向下发原值 `snmp-agent trap disable feature-name IFNET`（U2）也未能恢复基线**
   ——V7 §21.6.10 原推荐「撤销全局开关用正向 `trap disable`」在 R021C01 上不成立。
3. **精确配对形态 W3（`… IFNET linkDown`）被设备拒绝**：`Too many parameters`
   ——IFNET 段不接受 trap-name 级配对写（该代）。
4. **恢复路径 = 不 save 重启**：启动配置全程无 trap 行（`saved_trap_lines` 空），
   重启后哈希逐字节回基线、残留清零、语义仍是不启用。代价是设备中断约 5 分钟。

## 已回写

- `backend/netpulse/firmware_profiles.json`（由 `build_profiles.py` 重建）：
  `undo_feature_switch_leaves_residue`（blocking）证据补第二固件代际 +
  恢复路径；`global_trap_enable_is_interactive` 的结论由「撤销一律正向下发
  原值」改为「撤销形态没有跨固件通用的安全解，必须逐固件实测」。
- V7 §21.6.10 风险台账与四条下发纪律同步更新。

## 纪律重申

- 写实验脚本外层 `timeout` 要大于最坏耗时（或分步落盘），SIGTERM 不给
  `finally` 机会；被打断后先只读复核再决定下一步。
- 结果 JSON 不落管理 IP、cipher 打码（本目录留档已按此处理）。
- 实验台候选判据：`clean_baseline` 体检 + 授权重启窗口，二者缺一不可。
