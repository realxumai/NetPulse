# §30.16 验收留档（2026-11-09）：安全名预填 / 确认下发 / 下发后核对与保存

用户现场（`192.127.241.22`，固件 `V100R006C05`，台账 v3 用户 `u2`）三个问题：

1. 预检表单 `securityname` 默认 `u1`，明明台账里记着 `u2`；
2. 只读预演通过、出现「待下发」，勾了确认，「确认下发」还是灰的，且不说为什么；
3. 下发完想「再核一遍」与「保存到启动配置」，没有任何入口。

## 结论（改了什么）

| 问题 | 改法 |
|---|---|
| ① | 能力端点行新增 `snmp_user` / `trap_users`；`openTrapPush()` 按「调用方 → 台账 → 上次值 → 空」预填，`u1` 不再是默认值；表单改 `el-select`（可选可填）+ 来源/大小写/预演核对说明 |
| ② | `:disabled="!trapPushAck"`，`trapPushApply()` 删掉 `trapPushReadonly` 判断；灰按钮只可能因为「没勾」，从核对进来时补一句「勾了才会真的写」 |
| ③ | 新增 `POST :verify`（只读重读、按包目标逐项核对）与 `POST :save`（执行 `save`，confirm + 审计 + 回写 `startup_saved`）；结果页两个按钮 |

## 证据（都不连设备、不写生产库）

```
backend/.venv/bin/python -m unittest tests.test_trap_post_apply      # 21 OK
backend/.venv/bin/python ../test/2026-11-09-trap-post-apply/backend_e2e.py   # 12 OK（真库只读）
node test/2026-11-09-trap-post-apply/render.mjs                      # 31 OK（jsdom 真 Vue）
backend/.venv/bin/python -m unittest discover -s tests -t tests      # 1486 OK / 14 skip
```

`backend_e2e.py` 的 12 条里有：

- `241.22` 的 `snmp_user` 是 `u2`（不是 `u1`），`trap_users` 候选里含 `u2`；
- 全库 76 台里过半数都能从最新备份给出候选；
- `:verify` 对不存在的票 → `404 ticket`（在连设备之前就拒绝）；
- `:save` 不带 `confirm` → `400 confirm`；设备不存在 → `404 switch`。

## jsdom 三场景（31 条）的关键断言

1. **① 安全名按台账预填**：表单出现 `u2`；文案写「已按交换机台账的 SNMPv3 用户名
   预填 u2」「区分大小写」「预演会核对」；候选下拉里有 `u2`。
2. **② 只读入口 + 待下发**：从「连设备核对（只读预演）」进入 → 勾风险确认 →
   预演回「待下发 1」→ **未勾时按钮 disabled、勾后按钮可点**；apply 请求带
   `confirm:true` 与 `dry_run_digest`。
3. **③ 核对 + 保存**：apply → 票状态 applied → 点「重读设备核对（只读）」拿到
   逐项 `通过` 与「期望 192.127.32.11；设备现有 …」→ 点「保存启动配置（save）」
   带 `confirm:true` + `switch_id=820` → 显示 `Save the configuration successfully.`
   → 「启动配置未保存」警示消失、按钮变「启动配置已保存」。

## 未做的事（边界）

- **没有连任何设备**：`save` 只在假通道上验证过（`[Y/N]` 应答、退系统视图、失败判定）。
  第一次真机 `save` 建议挑一台非核心设备，确认回显与启动配置确实更新。
- `trap_users` 是离线备份候选，备份之后新建的 usm-user 不会出现——以台账/现场为准手填。
- `save` 只写启动配置，不改变运行配置；撤销仍要手工下发撤销命令。
