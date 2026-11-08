# `snmp-link-trap` 试点：`.26`（2026-11-07 晚，B 拍板后）

**状态：dry-run 已完成，停在 apply 前，等用户最终确认。**

- 试点台：`.26` = id 111 / `241.26|4#3F_ICN` / `V200R010C00SPC600` /
  engineID `800007DB03C4B8B4546770`（库与设备一致）
- 拍板：B（例外通道）+ 坚持 `.26`（三张底牌已摊明：pack-1 白名单不含 R010、
  交互式 Y、零残留基线 `ae6e9018…` 将永久消失）

## dry-run 结果（真机只读，未发一条写命令）

| 票据 | 包 | 结果 |
|---|---|---|
| `pilot-link-26-dryrun-1` | `snmp-link-trap` | **planned**，3 条命令 |
| `pilot-target-26-dryrun-1` | `trap-target` | **refused `missing_notify_view`**（预期——顺序约束的实证） |

`snmp-link-trap` 的 planned 命令（逐条，undo 只含 `.26` 实测过正向形态的条目）：

```
$ snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview
$ snmp-agent trap enable                     # 现有 trap disable 行翻转；交互式，通道按提示答 Y
$ snmp-agent trap enable feature-name IFNET  # 该代接受性未验证——readback 门禁兜底
(undo) snmp-agent trap disable
(undo) snmp-agent group v3 nms01 privacy read-view HWview
```

**顺序约束（真机证实）**：必须先 pack 2（`snmp-link-trap`）再 pack 1
（`trap-target`）——pack-1 的前置要求 notify-view 已在，先跑它必然 refused。

## apply 须知（执行前必读）

1. **基线消失**：apply 后 `.26` 的 running config 偏离 `ae6e9018…`，
   全网唯一零残留实验台不复存在（B 拍板已接受）。
2. **apply 走 ops 队列**：需要 api 与 ops-worker 都换新代码
   （`sudo systemctl restart netpulse-api netpulse-ops-worker`），旧代码的
   worker 不认识 `snmp-link-trap`。
3. **已知未验证点**（本次 apply 即验证）：
   - feature-name enable 在 V200R010 的接受性 / 是否交互 / 是否被全局
     `trap disable` 行压制——readback 会重读 `trap all`，Current 没变 on 就
     `failed readback_mismatch`（此时 notify-view/全局开关可能已生效，属部分应用，
     结果里如实记录）；
   - pack-1 `undo target-host` 在该代未实测（回滚凭据由本次 apply 建立）。
4. **每张票一台一包**：先 apply `pilot-link-26-dryrun-1`（pack 2），
   成功后再对 `.26` 重新 dry-run pack-1 并 apply（票据 planned 之后设备状态
   变了会 noop/refused，重跑 dry-run 拿新 digest）。
5. **成功判据**：pack 2 → `applied` 且 readback `all_configured=true`；
   pack 1 → `applied` 且读回三项一致；随后 `.26` 有真实插拔时
   `trap_events` 出现 `link_down`/`link_up`（listener 侧验证）。

## 留档

- `dry_run_26.py`：pack-2 dry-run 脚本（与 HTTP 端点同一函数路径）
- `dry-run-26.json`：pack-2 planned 票据原文
- `dry-run-26-target.json`：pack-1 refused 票据原文（顺序约束证据）

---

# 2026-11-08 上午：apply 闭环（接上文，状态更新：**不再停在 apply 前**）

用户宿主机 10:03 重启 api + ops-worker（新代码生效）。执行序列全部走产品代码
路径（会话端点 + ops worker），不是脚本直连设备：

## 一、执行序列与结果

| 步骤 | 票据 | 结果 |
|---|---|---|
| pack-2 dry-run（会话端点） | `pilot-link-26-dryrun-2` | planned；digest `c84cdb6d…` |
| pack-2 apply | 同上 | **applied**，48.9s，`risk_confirmed=true` 进票据与审计 |
| pack-1 dry-run（会话端点，豁免白名单） | `pilot-target-26-dryrun-2` | planned；detail 含 `firmware_gate_override: risk_confirmed` |
| pack-1 apply | 同上 | **applied**，读回 target-host 块匹配 |

（外部 HMAC 端点今晨暴露一个缺口：不认识请求体 `pack`/`risk_confirmed`，恒按
trap-target 判——已修（提交 `8b14366`），见 CHANGELOG 2026-11-08 10:12:02。
本试点改走会话端点，不受影响。）

三条下发命令（pack-2）：

```
snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview
snmp-agent trap enable                     ← R010 弹 [Y/N]，产品通道 confirm_prompt 实测答上
snmp-agent trap enable feature-name IFNET
```

undo（票据内记录，未执行）：`snmp-agent trap disable` + 原 group 行。

## 二、设备端复核（inspect_26.py，只读）

- `display snmp-agent target-host`：**192.127.32.11 / u1 / v3 Privacy 在位**；
- `display snmp-agent trap all`（本地解析 IFNET 段）：**linkDown/linkUp：Default=off，Current=on**；
- pack-2 读回门禁：`notify_view_present=true`、`global_switch=enable`、`feature_names_off=[]`；
- `display trapbuffer`：**空**。

## 三、listener 观测与一个未解之谜

- 重启后计数：`packets_seen=2 / decoded_ok=2 / ignored_type=2 / accepted=0`；
- `ignored_by_source`：`{"192.127.241.26": 2}`——**`.26` 的包到达 listener 且
  v3 解码成功**（USM / engineID / UDP 路径全通；端口疑虑解除：宿主机
  UDP/162 → 虚机:4162 的转发 V7 §21.6.9 早已存在）；
- **类型不可考**：`ignored_type` 按设计不落 `trap_events`/`recent`/无日志，
  设备端 trapbuffer 也是空 ⇒ 这 2 个包「从哪来、什么 OID」暂无法归因
  （时间窗在 pack-2 完成后、pack-1 之前，设备当时无 target-host 却发出
  可解码通知，反直觉）。
- **改进项（未做）**：listener 对 `ignored_type` 记最近 N 条 OID/来源明细
  （有界结构防刷屏），否则试点期每个 ignored 都是谜。

## 四、闭环判据与剩余动作

**已闭合**：配置面三件套 + target-host 全部在位（读回 + 设备端双确认）；
`[Y/N]` 交互应答、多命令 plan 化、例外通道、豁免审计全部真机工作。

**剩余动作**：
1. **真实链路事件验证**：需物理拔插 `.26` 任一在用网线（或指定可安全
   shutdown/undo shutdown 的端口）——预期 `link_down` + `link_up` 落
   `trap_events`（accepted）。未做，等现场。
2. **api 再重启一次**：外部端点修复 `8b14366` 未进 10:03 的服务；
   宿主机执行 `sudo systemctl restart netpulse-api`。

## 五、文件

- `dry-run-26-pilot2.json` / `apply-26-pack2-result.json` —— pack-2 票据；
- `dry-run-26-target2.json` / `apply-26-target-result.json` —— pack-1 票据；
- `inspect_26.py` / `inspect-26.json` —— 只读复核探针与结果。

---

# 2026-11-08 10:47：端到端闭环——真实链路事件落库 ✓

**前置**：用户 10:39 重启 api（外部端点修复 `8b14366` 生效，走 `ops_call.py` 实测
HTTP 200 且 pack 正确识别）；用户授权 access 口 shutdown/undo shutdown。

**选口**：唯一 oper=up 的 user 口 `GigabitEthernet0/0/48`（weixiujian，5 个 MAC，
PORT_IFINDEX=52）；空口 oper=down、shutdown 不改变链路状态、不产生 trap；
uplink（317 MAC）不碰。中断窗口 ~10 秒。

## 结果（link_event_26.py，留档 link-event-26.json）

- shutdown → **`trap_events` id=27：`link_down`，PORT_IFINDEX=52，
  PORT_NAME=GigabitEthernet0/0/48，accepted**；
- undo shutdown → **id=28：`link_up`，同口，accepted**；
- 口恢复 up/up（流量 14%→12%）；IFNET 开关全程 Current=on 未受影响。

**端到端链路完整**：设备（R010，notify-view + 全局开 + IFNET on + target-host）
→ 宿主机 162 → 虚机 4162 → USM 解码 → 白名单 accept → `trap_events`。

## ignored_type 模式钉死（谜包归因）

- 验证期间 `ignored_type` 8→10→12：**每次链路状态变化，`.26` 发 1 条 IFNET
  trap（accepted）+ 2 条其它类型（ignored）**——疑似华为链路变化伴生通知
  （如恢复原因类 / 扩展 IF MIB），listener 不记 OID 无法点名；
- 昨晚那 2 个谜包大概率同模式（当时 .26 无 target-host 的前提存疑，
  不再深挖）；**改进项确认成立且升级**：listener 对 ignored_type 记最近 N 条
  OID + 来源（有界结构），否则每次试点/排查都在猜。

## 试点结论

`snmp-link-trap` + `trap-target` 两包在 `.26`（V200R010）上全链路可用，
第二个指令包的「例外通道 + 交互应答 + 多命令读回门禁 + 顺序约束」全部真机验证。
推广到全网前待办：① ignored_type OID 明细；② R010 上 `undo target-host` 形态
仅由产品模板生成、未实测（pack-1 undo 在 R024 实测过）；③ 其余固件代际的
Y 交互 / 开关形态按字典逐代核。
