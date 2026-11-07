# `notify-view` 单变量分离（2026-11-07 15:45–16:22，`.26` / `id=111`）

**结论：`notify-view` 是「出站」这一关的硬阻塞，V7 §15.10.1.4 的「未分离」已解除。
但这不等于「只补 group 一行就能让 76 台发链路 trap」——那条仍然不成立，理由见 §5。**

设备：`192.127.241.26` / sysname `241.26|4#3F_ICN` / **V200R010C00SPC600** /
`local-engineid=800007DB03C4B8B4546770`（与库一致）/ SNMP 档案 152（`u1`）。
判据与规格以 V7 §21.6、§15.10.1.4 为准；本文是执行记录。

---

## 1. 为什么换到 `.26`

`.27` 带着一条**不可再撤**的 `undo snmp-agent trap enable feature-name IFNET` 残留行
（V7 §21.6.3 / §十五），V7 明写「后续写入类实验应另找干净设备」。`.26` 是
§15.9.1 里 2026-10-17 做过 `shutdown` + `undo` 复测的第二固件，有「哈希逐字节回基线」留档；
且它的 `snmp-agent trap disable` 是**显式配置行**，没有 target-host、没有 notify-view，
是一台干净起点。

开工前 `display current-configuration | include snmp-agent` 只有 11 行：
`u1` / `group v3 nms01 privacy read-view HWview` / `mib-view included HWview internet`
（视图层够）/ `snmp-agent trap disable`。接收端 `recent` 里来自 `.26` 的包 **0 条**。

---

## 2. 实验设计（`single_var.py`）

**固定为「满足」的变量**：`target-host`（用产品模板 `TRAP_TARGET.commands()` 生成，
`192.127.32.11` / `u1` / v3 / Privacy / 162）+ 全局 `snmp-agent trap enable`。

**唯一变量**：group 行末尾逐字追加 ` notify-view HWview`，撤销是正向重下发原 group 行。
全局开关撤销也是**正向下发原值 `snmp-agent trap disable`**，不是 `undo` ⇒ 不会留
`.27` 那种不可撤销的残留行。

**出站探针**：一次 SSH 登录/登出（设备侧 trapbuffer 里是 `VTYUSERLOGIN` /
`VTYUSERLOGOUT`，OID `1.3.6.1.4.1.2011.5.25.207.2.2/.4`）。
**不下发 `shutdown`、不插拔网线、不选测试口、零业务中断、全程不 `save`。**

| 阶段 | notify-view | 动作 | `packets_seen` 增量 |
|---|---|---|---|
| C | 无 | 空等（背景噪声） | **0** |
| A | 无 | 一次 SSH 登录/登出 | **0** |
| B | **有** | 一次 SSH 登录/登出 | **+2** |
| D | 无（已回退） | 一次 SSH 登录/登出 | **0** |

`{C:0, A:0, B:2, D:0}` ⇒ `notify_view_required`。B 的 `+2` 与「一次登录产生
登录/登出各一条」逐条对应（B4 NOTES §4 在 `.27` 上实测过同样形状）。

### 设备侧硬证据（`display trapbuffer`，天然排除 `.27` 干扰）

```
16:19:37  VTYUSERLOGIN    16:19:41  VTYUSERLOGOUT    ← A（接收端 0 包）
16:20:33  VTYUSERLOGIN    16:20:37  VTYUSERLOGOUT    ← B（接收端 +2）
16:21:29  VTYUSERLOGIN    16:21:33  VTYUSERLOGOUT    ← D（接收端 0 包）
```

**三个阶段设备都产生了同样的两条通知**，只有补了 `notify-view` 的 B 到达接收端
⇒ 排除「A/D 设备没产生事件」，也排除「恰好是 `.27` 的包」这两个替代解释。

---

## 3. 两次判据失误（都写进代码注释，避免重犯）

1. **第一次/第二次实跑 `inconclusive`**：V200R010 的 `snmp-agent trap enable/disable`
   是**交互式**，回显 `Warning: All switches of SNMP trap/notification will be open.
   Continue? [Y/N]:`。产品 `NetmikoChannel.send_config_line()` 发完命令立刻两次
   `return` 退出视图，**答不了 `Y`** ⇒ 命令被静默取消，running config 一个字节没变，
   哈希还「回归成功」。脚本因此自己实现了一遍进/退视图，只为答那个 `Y`；
   并在预置后读回确认 `snmp-agent trap disable` 变成了 `snmp-agent trap enable`。

2. **按 `recent` 里源 IP 数包，从根上数不到**：`recent_push` 只在
   `TrapListener._remember()` 里，而它**仅 `accepted` 才调**；`ignored_type` 被
   `trap_events.should_persist()` 明确排除，只进全局计数。VTY 类通知正是
   `ignored_type` ⇒ 「设备发了」会被读成「设备没发」。
   改用 `packets_seen` 全局计数 + C 空白对照 + D 回退对照；计数快照每 10 秒
   发布一次，所以阶段两端各等 12 秒再取游标；写/撤配置触发的
   `DATASYNC_CFGCHANGE` 也靠这段等待排除在游标之外。

> **顺带定位一个产品可观测性缺口**：`ignored_type` 只有全局计数、没有按源 IP 的读数，
> 所以「某台设备到底发没发」在界面上答不了。本轮靠设备侧 trapbuffer 绕过，
> 但这不是通用判据。记为第二个指令包的待办，本轮不改生产代码。

---

## 4. 五次实跑的零残留

running config `sha256` 全程同一个基线：

```
ae6e9018bdf1f85b75de342a9af871872ef0d468a72a259757437e5d347eea39
```

| 文件 | 结果 |
|---|---|
| `result-20261107T075228Z.json` | 交互确认没答 ⇒ 开关没开，`inconclusive`（发现 §3.1） |
| `result-20261107T075653Z.json` | 同上，日志顺序修正 |
| （第三次） | 状态读回里 `display snmp-agent trap all` 有 853 行 ×4，拖过 120 秒被 SIGTERM；**事后独立核对哈希仍等于基线、零残留** |
| `result-20261107T080658Z.json` | 开关确认生效、target-host 在，但按 `recent` 判读仍 `inconclusive`（发现 §3.2） |
| `result-20261107T082214Z.json` | **C/A/B/D 四阶段成功，`notify_view_required`，哈希回归** |

最后一次撤销后独立再读一次设备：`sha == 基线`、SNMP 11 行、
`display snmp-agent target-host` 空、`snmp-agent trap disable` 在、group 行无 notify-view。
**启动配置从未保存。**

---

## 5. 结论边界（不许外推）

1. 只覆盖**出站这一关**，探针是 VTY 登录/登出通知（`ignored_type`），
   **不是链路事件**。全局 `trap enable` 在本实验中固定为满足，
   所以「全局开关是否也必要」**没有分离**，不许写成「只有 notify-view 必要」。
2. 只覆盖 **V200R010C00SPC600 一台**（全网 13 种固件里占 1 台）。
   这台 `display snmp-agent trap all` 的 `IFNET` feature 下 `linkDown`/`linkUp` 是
   **Default=off / Current=off**，且**根本没有** `FMRuMngRuPortLinkUp/Down`
   ⇒ 即使补了 `notify-view`，这台也不会发链路 trap。
3. 产品 `config_pack.LINK_FEATURES` 硬编码的正是 `FMRuMngRuPortLinkUp/Down`
   ⇒ 老固件上 `prerequisites()` 永远判 `missing_feature_trap_switch`，
   即使现场把链路 feature 打开也查不到。这是**第二个指令包的硬前置**，本轮未改。
4. `TRAP_TESTED_FIRMWARES` 仍只有 `V200R024C00SPC500`（**1/77**）。
5. ⇒ **第二个指令包仍不注册**。但理由从「归因未分离」升级为：
   `notify-view` 确实能解出站，可老固件还压着三道闸（交互式全局开关、
   代际不同的链路 feature、固件白名单 1/77）。所以要做的是**按固件代际的多行指令包**，
   不是「补一行」。

---

## 6. 用到的命令/文件

| 项 | 说明 |
|---|---|
| `single_var.py` | 默认只读预演；`--confirm YES` 才写；`finally` 强制逆序撤销 + 哈希回归 |
| `result-*.json` | 每次实跑的结构化留档（SNMP 行的 cipher 一律打码） |
| 产品模板 | `TRAP_TARGET.commands()` / `.undo_commands()`，不手抄命令 |
| 视图层 | `trap_readiness.read_view_of()` + `config_pack.view_covers_trap()` |

复跑：

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-trap-single-var/single_var.py             # 只读预演
.venv/bin/python ../test/2026-11-07-trap-single-var/single_var.py --confirm YES
```
