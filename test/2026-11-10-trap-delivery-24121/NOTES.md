# `241.21` 的 trap 到底送到哪里（§30.18，2026-11-10）

**结论先行：这台设备上一条 `snmp-agent target-host` 都没有，trap 现在一条也送不到
192.127.32.11。** 预演说「无需下发」是**对的**（`snmp-link-trap` 只管 notify-view /
全局开关 / IFNET），但它说的不是「trap 通了」——这两件事在界面上从来不是同一句，
过去也没并排说，所以人登录设备找不到接收端是必然的。

## 现场读数（只读探测，2026-11-10 09:03 / 09:10 两次一致）

```
switch 319 241.21|4#1F_LT firmware=V100R006C05
  delivery.state = no_target_host   ok=False
  target-host 条目 = （一条都没有）
  接收地址（网页设置） = 192.127.32.11
  display snmp-agent target-host 行数 = 0
  link 包 plan：ok=True code=None noop=already_configured commands=[]
```

running config 的 `snmp-agent` 段（原文见 `24121-snmp-section.txt`，cipher 已打码、
管理 IP 与账号不落档）只有这些：

- `snmp-agent local-engineid 000007DB…`、`sys-info version v3`
- `snmp-agent group v3 nms01 privacy  read-view HWview notify-view HWview` ← notify-view 在
- `snmp-agent mib-view included HWview iso`
- `snmp-agent usm-user v3 u2 nms01 …`（u2 在 nms01 组里）
- 12 条 `snmp-agent trap enable feature-name IFNET trap-name …`（IFNET 已 on）
- **没有 target-host**；`display snmp-agent target-host` 输出为空

## 为什么会这样（三个都不假，合起来才误导）

1. `snmp-link-trap` 的判据里**本来就没有** target-host（§30.13：它不下发地址、
   界面也不显示地址框）⇒ 三块前置齐了就 `noop`，这是正确判定。
2. `:verify` 的三项 blocking（notify-view / 全局开关 / IFNET Current 列）同样
   不涉及 target-host ⇒「核对通过」也不假。
3. 而「trap 具备」（能力自检页的口径）= target-host 指向 NetPulse + notify-view
   覆盖 + 全局开关未 disable。这台在能力页上就是**缺 target-host**——两页说的
   其实是同一件事的两半，只是没人把它们放在一起。

## 怎么补（这台的具体路径）

`V100R006C05` **不在** `trap-target` 的白名单（`TRAP_TESTED_FIRMWARES` 只有
`V200R024C00SPC500`），所以：

- 交换机页「Trap 下发」→ 选 `trap-target` → 地址 `192.127.32.11`、
  securityname `u2` → 只读预演会被判 `firmware_not_tested`（**正确拒绝**）；
- 勾「确认风险，按例外通道重跑预演」→ 预演给出命令
  `snmp-agent target-host trap address udp-domain 192.127.32.11 params securityname u2 v3 privacy`；
- 勾确认下发 → 读回门禁比对 `display snmp-agent target-host` 三项；
- 结果页点「保存启动配置（save）」——**这台已经因为没 save 丢过一次配置**。

撤销形态（`undo snmp-agent target-host … params securityname u2`）在该固件上
**没有实测证据**，例外通道的确认就是接受这一点；审计会记 `risk_confirmed`。

## 本次改动（判据不动，只补「送达」这一维）

- `config_pack.trap_delivery_state()` / `delivery_warning()`：四态不猜；
- `LinkTrapPack.plan()` 的 `detail.delivery`、`dry_run` / `verify` 的每台 `warnings`；
- 预演页 / 结果页 warning 条、复核逐台「送达」tag；
- `noop` 那句改成「本包负责的项都已就绪（只代表本包）」；全被拒时不再说这句；
- `trap-target` 在 `firmware_not_tested` 之后出现**例外通道入口**（此前
  `risk_confirmed` 只发给 `snmp-link-trap`，pack 1 在界面无路可走）。

## 复核方式

```bash
cd backend && .venv/bin/python ../test/2026-11-10-trap-delivery-24121/probe.py --db 319
```

补完 target-host 后再跑一次，`delivery.state` 应变成 `ok`、`target-host 条目`
出现 `192.127.32.11`；那时 `link` 包的 `noop` 才真的等于「trap 会送到」。

真实收不收得到，最后仍以「trap 事件」页的计数为准（配置对 ≠ 链路通）。

## 闭环（09:26，用户拍板走例外通道）

```
dry-run(risk_confirmed=true) → planned
  snmp-agent target-host trap address udp-domain 192.127.32.11 params securityname u2 v3 privacy
apply → applied（before 0db3bb0b → after 79df24cd）
读回：ip-address 192.127.32.11 / security name u2 / version v3 / level Privacy / port 162 / type trap
复跑探针：delivery.state = ok，target-host 条目 = ['192.127.32.11']
```

- `V100R006C05` 的 **pack-1 正向形态可用**（已回写 `firmware_profiles.json` 的
  `notes`）；**撤销形态仍未实测**，白名单不放行。
- **启动配置未保存**：`save` 由用户在页面执行（预演页/结果页的
  「保存启动配置（save）」）。这台已因未 save 丢过一次配置，务必落一次。
- 之后要验「真收到」：在设备上对一条 `oper=up` 的接入口做 shutdown/undo，
  看「trap 事件」页是否出现 IFNET accepted（空口 shutdown 不产生 trap）。
