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
