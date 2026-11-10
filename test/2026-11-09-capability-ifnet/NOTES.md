# §30.12 验收留档：`.27`「缺 IFNET 开关」与下发入口就地化

2026-11-09，**全程只读**：真达梦库 + 临时会话 GET 一次能力端点；
jsdom 真挂载前端；未连设备、未写库、未发起备份、未下发任何配置。

## 用户报的两件事

1. `.27` 之前实测发过 trap，为什么能力自检页判「缺 IFNET 开关」？
2. 点缺项弹出的抽屉把人指到「交换机」页做下发，为什么不放本页做？

## 真库读数（`.27` = switch 3172 / 192.127.241.27 / V200R024C00SPC500）

```
state / summary : partial / 缺 IFNET 开关
missing         : ['IFNET 开关']                ← 只有这一项
target_hosts    : ['192.127.32.11']
view_covers_trap: True | global_switch: enable （修 MULTILINE 之前读成 default）
ifnet 显式行    : False
push.order      : [] | uncovered: ['IFNET 开关']  ← 按闸门不放行下发
配置证据        : 版本=核实=2026-11-09T03:35:57Z，距核对 0.1 天，未超龄
归因            : never | 修复参考来源: config_templates
```

**不是读旧备份读出来的结论**：证据是一键备份刚核对过的，0.1 天。

## 结论一：两套判据被一个列头糊在一起

| | 决定什么 |
| --- | --- |
| `target-host` + `notify-view` 覆盖 + 全局 `snmp-agent trap enable` | trap **能否送到 NetPulse** |
| `IFNET` feature 段开关 | 只决定 `linkUp`/`linkDown`、CRC/流量阈值、端口名变更等**接口类通知** |

`.27` 最新备份的 14 行 snmp 配置里三件套齐全（`group … notify-view HWview`、
`target-host … 192.127.32.11`、`mib-view included HWview internet`、
裸 `snmp-agent trap enable`），**只缺一行显式 `feature-name IFNET`**。

设备真实开关不在配置备份里：13 种实测固件该 feature Default 全 off，但全局
`trap enable` 会把 `display snmp-agent trap all` 的 Current 列置 on；11-07
普查回读 `.27` 就是 `IFNET/linkDown`、`IFNET/linkUp` `default=off / current=on`。

历史实测反证 `test/2026-11-05-trap-retest/trap-decoded-C-20261106.ndjson`：
9 条 = 4 条链路 up/down + 2 条 MSTP + 2 条 VTY 登录 + 1 条 VTY 登出；
11-06 GE0/0/2 真实拔插的 `link_down`/`link_up` 进 `trap_events` id=4/5
accepted。**连链路 trap 都照发**，不只是「非链路类型不受影响」。

量化：**77/77 台 `missing` 都含「IFNET 开关」，77/77 台配置都没有显式
IFNET 行**，只缺这一项的仅 2 台。一项恒真的判据零区分度，却把全网标成
「残缺」，还引导人补一条在 R024 上有已实证不可撤销残留的写命令。

⇒ 判据读数没错、**语义错了**：`ifnet_feature_on` 是「配置里有没有显式行」，
不是「设备开关 off」；`partial` 是配置维度残缺，不是「整机发不出 trap」。

## 顺带修的真 bug

`_GLOBAL_TRAP_ON_RX` / `_GLOBAL_TRAP_OFF_RX` 带 `^…$` 却没 `re.MULTILINE`，
对整份多行文本 `.search()` 恒不匹配 ⇒ 77/77 台全读 `default`。修后：

```
global_switch 读数 : {'enable': 3, 'default': 74}
备份原文逐行统计   : 裸 trap enable=3 | 裸 trap disable=0 | 都没有=74 | 显式 IFNET 行=0
```

两处吻合。只影响读数，不改 `missing`（只有 disable 才算缺件，真库 0 台）。

## 结论二：跳页是组件位置约束，不是产品要求

`el-dialog` 是 `<section v-show="page === 'switches'">` 的子节点；Element Plus
2.x 在 `appendToBody=false`（默认）时把 Teleport 关掉（vendor 里
`disabled: appendTo === 'body' && !appendToBody`），弹层跟着隐藏 section
一起 `display:none`。给 dialog 加 `append-to-body` 即解。

改后：`capGotoTrapPush` 不切页、抽屉保持打开，点击就在能力自检页就地弹同一个
下发对话框；后端 3 个端点、dry-run → apply 闸门、审计全部一行未改。

白名单外的台（`.27` 的 R024 不在 `snmp-link-trap` 白名单）不再给指路文字，
改为「在此只读走查（不写设备）」+ `readonly` 双护栏：对话框顶部说明只连设备
读 running config / trap all / engineID（正好能读 IFNET Current 列），
`确认下发` disabled，`trapPushApply()` 再拦一道。**dry-run 不是下发。**

## 三层验收

| 层 | 脚本 | 结果 |
| --- | --- | --- |
| 真库只读 | `real_db_check.py` | 9 条全过 |
| 真 Vue/Element Plus 挂载 + 交互 | `render.mjs` | 22 条全过，0 渲染期异常 |
| 离线回归钉子 | `backend/tests/test_capability_ifnet.py` | 17 条全过 |
| 全量回归 | `scripts/run-regression.sh be` | 1426 OK / 0 FAIL（14 skip，惯例） |

`render.mjs` 覆盖的完整链路：点「缺 IFNET 开关（未证实）」→ 抽屉给出证据
边界说明 → 点「在此只读走查」→ `location.hash` 仍是 `#capabilities` →
对话框出现在 body 层（不在隐藏 section 内）→ 假 API 走到 preview →
`确认下发` `disabled=true` → 抽屉仍打开。

## 明确没做

- **不改四态判定结果**：把 IFNET 从必备缺件里拿掉会改变全网 77 台的
  `state`、`push_route`、`trap_remediation`，须另走一次口径拍板。
- **不改 `missing` 中文串**：`_TRAP_DRAFT_MAP`（逐字）与 `push_route`
  （前缀）两处映射共用它。
- **不给白名单外的台开下发**：只读走查不写设备；`risk_confirmed` /
  `skip_firmware_gate` 例外通道没有自动打开。
- 真浏览器（chrome）在本沙箱 4GB `ulimit -v` 下 core dump，故用 jsdom
  真编译真挂载代替；脚本可直接在无此限制的机器执行。
