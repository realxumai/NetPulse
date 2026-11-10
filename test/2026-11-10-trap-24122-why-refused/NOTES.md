# 2026-11-10 · 241.22 的 trap 下发预演为什么被拒

对应 V7 §30.25。用户问：「241.22 的固件与 241.21 一样，为什么点 trap 下发预演被拒绝？」

## 一句话答案

**固件一样不是充分条件。** pack-1（`trap-target`）在跑前置时会读**设备上的 group 行**，
而 241.22 的 group 行少一个 `notify-view`：

```
241.21   snmp-agent group v3 nms01 privacy  read-view HWview  notify-view HWview
241.22   snmp-agent group v3 nms01 privacy  read-view HWview        ← 缺
```

缺 `notify-view` 时 pack-1 直接 `refused / missing_notify_view`——**补它是改 group，
不是 pack-1 的动作**（改 group 需要 pack-2）。而 pack-2 的白名单里没有
`V100R006C05`（只有 R010 / R021C01）⇒ `refused / firmware_not_tested`。
两头都走不通，就是用户看到的那一下拒绝。

## 实测读数（两台同固件，只读一次登录）

| | 241.21（#319） | 241.22（#820） |
|---|---|---|
| 固件 | `V100R006C05` | `V100R006C05` |
| group 行 | `…read-view HWview **notify-view HWview**` | `…read-view HWview`（缺） |
| `mib-view` | `included HWview iso` | 同 |
| target-host | `192.127.32.11` | 无 |
| pack-1 | `ok`，`noop=target_present` | **`refused/missing_notify_view`** |
| pack-2 | `refused/firmware_not_tested` | 同 |

脚本 `probe_prereq.py`（只读：连一次设备读三份原文，不写库不写设备、不进 `system-view`），
留档 `probe_319.json` / `probe_820.json`。

## 顺带暴露的产品口径问题（比这一台更值得修）

能力自检页对 820 显示的是 **`pushable=true`（缺 target-host，可下发）**，
点下去却被 `missing_notify_view` 拒——**页面承诺了做不到的事**。

根因是同一个事实两把尺子（与 §30.15 同形）：

- 离线 `trap_capability()` 的 `view_covers_trap` 只看
  `snmp-agent mib-view` 覆盖不覆盖 trap OID（`iso` 一挂就过），
  **不看 group 行有没有 `notify-view`**；
- pack-1 的前置则硬性要求 group 行**已经**有 `notify-view`。

影响面（`survey_notify_view.py`，按最新备份离线算，77 台）：
`pushable` 只有 3 台（319/820/822，全是 `V100R006C05`），这 3 台**全部**在
「group 行缺 notify-view」之列 ⇒ `overpromised = 3`。
其中 319 今天已经补过 notify-view（实时 `ok`），**真正会被拒的是 820 与 822**，
备用份是 10-19 的旧数据，所以 319 也算进了统计。

> 修法方向：把「group 行有 read-view 但没有 notify-view」纳入离线 `missing`，
> 并且让 `push_route()` 在「前三项里有落在 uncovered 的项」时**不预选 pack-1**
> （pack-1 要求前三项就绪，否则必然 refused）。这两步都改判据，要同步 ratchet
> 测试与 V7，属于产品行为变更，等用户拍板再动。

## 决定与执行（用户选「先在真机上做 pack-2 实测入册」）

pack-2 在 #820 上本来会发**两条**：

```
snmp-agent group v3 nms01 privacy  read-view HWview notify-view HWview   ← 做了
snmp-agent trap enable feature-name IFNET                                ← 没做
```

第二条的撤销形态**两代固件都已否证**（`undo … feature-name IFNET` 留不可再撤的行，
正向还原也没回基线），零残留只靠「不 save 重启」——生产交换机不能随手重启，
按纪律**不在干净台上重跑已否证的撤销**。它的正向有效性由**同固件串**的 241.21 佐证：
那台 IFNET 已 on（`link_trap_features` 的 `feature_names_off: []`）且真机收到过
link_down / link_up（#62–#65）。所以不动它。

### 实测：group 行（两轮，都零残留）

| | 读数 |
|---|---|
| 基线 | uptime 3 周 3 天、running 哈希 `de27ac28…`、group 行无 notify-view |
| 正向 | `… read-view HWview notify-view HWview` → 哈希 `cd5dafb8…`，读回含 notify-view |
| 撤销 | 原样重下发原 group 行（**不是 `undo`**）→ 哈希**逐字节回 `de27ac28…`** |
| 其它 | 未 save、未重启（`rebooted_during_test: false`） |

留档 `run_group_820.json`（第二轮，判据已修正）。**两轮的 `forward_echo` / `undo_echo`
都是空串**——这代固件写 group 行**也没有回显**，判据只能是新登录读回 + 哈希比基线
（与 §30.21 撤销空回显同一现象）。

### 入册

`config_pack.LINK_TRAP_TESTED_FIRMWARES` 加 `V100R006C05`（2 条 → 3 条）。
**只**免除 `firmware_not_tested`，**不免除**风险确认（该包 `requires_risk_confirmation`
恒 True）。入册后实测：`pack-2 = ok（2 条命令）`、`pack-1 = 仍 missing_notify_view`
⇒ 「先 pack-2 后 pack-1」的顺序依赖在判据里本来就成立。

新增 3 条用例（`test_config_pack_link_trap` 28 OK）：白名单 ratchet 钉 3 条串、
老固件 plan 的 `undo_commands` 只有 group 行一条、入册不豁免风险确认。

**入册当天就翻了两条旧用例**（`test_trap_readback_gate`）：`FW_UNTESTED` 原本正是
`V100R006C05`，用来证明「不传豁免就永远被 `firmware_not_tested` 拦」——它一入册，
`assertFalse(ok)` 变成 `True is not false`、另一个用例 `KeyError: firmware_gate_override`。
改用 `V200R008C00SPC500`（两个 trap 包都不认、但确实在册）。**教训**：入册后要跑全量，
别只跑「看起来受影响」的那几个文件；反面样本的选串判据要写在常量上。
后端全量 **1568 OK / 14 skip**。

### 还没做的

能力页对 #820 仍显示 `pushable=true`（摘要「缺 target-host」），点进去
仍会被 `missing_notify_view` 拒——这个**口径虚报没修**（见上一节），
修它要动离线判据与页面预选，属产品行为变更。当前绕法是：手动选 pack-2 → 勾风险确认 →
apply → 再走 pack-1。

## 脚本

| 脚本 | 作用 |
|---|---|
| `compare_capability.py 319 820` | 离线判据对比（配置备份维度） |
| `probe_prereq.py 820 [--user u2]` | 实时判据：唯一连设备，只读一次，不写库 |
| `plan_pack2.py 820` | 只算 pack-2 会发哪些命令（豁免固件闸，不执行） |
| `precheck_820.py 820` | 实测前基线：uptime + 哈希 + group 行 + IFNET Current |
| `apply_group_notify_view.py 820 [--apply]` | group 行下发/撤销实测，默认只打印 |
| `survey_notify_view.py` | 影响面统计（77 台离线巡检） |

> 注意：`probe_prereq.py` / `plan_pack2.py` / `precheck_820.py` 会**连设备**（只读），
> `apply_group_notify_view.py` 带 `--apply` 才写。三份 JSON 留档
> （`probe_820.json` / `probe_319.json` / `probe_820_after.json` / `run_group_820.json`）
> 都在本目录。
