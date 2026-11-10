# `241.21` trap 下发「读回三项不一致」取证与修复（2026-11-10）

**结论先行：这台设备当时写成功了；票记 failed 是读回门禁的假否定。**

两条命令都被设备接受并落进 running config。判定失败的原因不是「命令执行有问题」，
而是**下发后的读回又用了一次固件白名单**——而这张票本来就是在白名单外、
凭 `risk_confirmed` 例外通道放行的。

## 1 现场事实（只读取证，未再下发）

台账：`switch_id=319`、`241.21|4#1F_LT`、`S2700-18TP-EI-AC`、
固件 `V100R006C05`、台账 v3 用户 `u2`。

失败票（`api_idempotency`）：

| 票号 | 时间(UTC) | 结果 | reason | `detail.readback` |
|---|---|---|---|---|
| #3396 | 11-09 23:58 | failed | `readback_mismatch` | `{"reason":"firmware_not_tested", …}` |
| #3397/#3398 | 11-10 00:03 / 00:05 | planned（dry-run） | 该台 `noop / already_configured` | — |
| #3399 | 11-10 00:14 | failed | `readback_mismatch` | 同 #3396 |

**一眼就能看出矛盾**：`readback_mismatch` 的详情里装的是 `firmware_not_tested`——
一次「三项比对」都没发生过，界面上那句「命令回显正常但读回三项不一致」没有一个字成立。

两张失败票的 `commands_sent` 都是：

```
snmp-agent group v3 nms01 privacy  read-view HWview notify-view HWview
snmp-agent trap enable feature-name IFNET
```

`before_sha=48179d6b…` → `after_sha=0db3bb0b…`（**设备配置真的变了**）。

## 2 设备此刻的真实状态（`probe.py --db --device`，只读）

```
cfg: snmp-agent group v3 nms01 privacy  read-view HWview notify-view HWview   ← notify-view 已补上
cfg: snmp-agent trap enable feature-name IFNET trap-name linkDown / linkUp …   ← 12 条 trap-name 行
display snmp-agent trap all → Feature name: IFNET, 12 条 Current 全 = on
plan(skip_firmware_gate=False): ok=False code=firmware_not_tested
plan(skip_firmware_gate=True) : ok=True  noop=already_configured  missing 三项全 False
```

10-19 的配置备份（写前基线）里：`notify-view` 无、IFNET 行 0 条。
所以**这两条命令确实把三块都补齐了**，写路径本身没有问题。

## 3 为什么 `00:05` 的 dry-run 说 noop、`00:14` 又说缺？

设备 `display version` 显示 **uptime 16 分钟**（探针执行时约 00:22 UTC）⇒
设备在 `00:05`～`00:14` 之间**重启过**。下发默认不 `save`（V7 §21.6.6 第 7 条），
重启即回到启动配置 ⇒ notify-view / IFNET 又没了。于是：

```
23:58 写成功 → 00:05 dry-run 看到「已就绪」= noop → ~00:06 设备重启（未保存，配置回滚）
→ 00:14 dry-run 又看到缺件 → 再写成功 → 读回再判 firmware_not_tested → 又记 failed
```

这条链还顺带说明一件事：**这台现在仍然没保存启动配置**，再重启一次还会回到基线。

## 4 根因（两处，互相独立）

1. **`LinkTrapPack.readback_ok()` 重跑 `plan()` 时没带写前的固件白名单豁免。**
   例外通道（`risk_confirmed`）的存在意义就是「白名单外也允许写」，写前豁免了、
   读回不豁免 ⇒ 这类票**永远**判不过。豁免是**票据级**决定，不是某一步的开关。
2. **任何读回不通过都被折成 `readback_mismatch`。**
   这个码的中文是 pack 1（target-host 三项）的说法；pack 2 的判据是「还有没有
   剩余动作」，而「读回为空/读不到/前置不通过」根本是「没判出结论」。
   把三者写成同一句话，人只会去查一个不存在的不一致。

## 5 修法（§30.17）

- `ConfigPack.readback_ok` / `LinkTrapPack.readback_ok` 增 `skip_firmware_gate`；
  `_apply_one` 把写前那次豁免原样带进读回（`gate_override`）。
  pack 1 收同签名但**不参与**（它的读回只比对 target-host 三项，不重跑前置）。
- 新增 `readback_blocked`：只有真的比对过（`fields_mismatch` / pack 2 的剩余动作）
  才叫 `readback_mismatch`；其余一律 `blocked`，并把**判定码**写进那句中文里
  （`（读回判定码：firmware_not_tested）`），人不必翻 detail 就知道该查什么。
- 豁免**不是放行**：写后还剩动作照旧判 failed（`test_pack2_still_fails_…`）。
- 前端：`noop` 也出现「保存启动配置（save）」，**并且在预演页**——这台预演就是
  `noop`，apply 会被 `nothing_to_apply` 拒掉，结果页永远不出现；只挂结果页等于没入口。
  本次没写不代表运行配置没落 flash（这台就是活例子）。

## 6 回归

- `backend/tests/test_trap_readback_gate.py` 10 条（含端到端：白名单外固件写成功要判 applied）。
- `tests/test_config_push.py` 拆成 `…_mismatch`（地址不同）+ `…_blocked`（读回为空）。
- `test/2026-11-09-trap-post-apply/render.mjs` 新增场景 ④（预演 noop → 页内保存 → 成功），共 40 条。

## 7 现场待办

1. 部署后**重启 `netpulse-api`**（`:verify`/`:save` 是 §30.16 新端点，旧进程 404/405）。
2. `241.21` 现在运行配置是对的、启动配置没存：用结果页的
   「保存启动配置（save）」（或 `POST /api/v1/ops/trap-target:save`）落一次。
3. 该固件 `V100R006C05` 仍在 pack 2 白名单外（例外通道），首次 `save` 建议挑
   非核心设备验一遍回显。
